"""Centralized cache and temporary file lifecycle service for Abogen.

Owns every temporary staging folder, cache directory, reference-audio cache,
sidecar log directory, startup/post-operation/shutdown sweep, and explicit
cache clear operation. All operations emit structured terminal logs via the
``abogen.cache`` logger.
"""

from __future__ import annotations

import contextlib
import fnmatch
import logging
import os
import re
import shutil
import stat
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from abogen.domain.model_paths import (
    format_size_bytes,
    load_configured_model_folders,
    resolve_active_model_folder,
    resolve_gguf_models_dir,
    resolve_runtimes_dir,
)
from abogen.domain.path_utils import (
    is_path_within,
    normalize_path_key,
    resolve_settings_dir,
    safe_resolve,
)

_log = logging.getLogger("abogen.cache")

#: Only these app-owned ephemeral directories may be cleared inside the user
#: cache root. User outputs (``outputs/``), downloaded models, uploads
#: (``web/``) and any other folder in the cache root are preserved.
CLEARABLE_CACHE_DIRS = frozenset(
    {
        "preview_cache",
        "tts_preview_cache",
        "voice_previews",
        "ephemeral",
        "ephemeral_cache",
        "tmp",
        "temp",
    }
)
CLEARABLE_CACHE_FILE_PATTERNS: Tuple[str, ...] = (
    "*.tmp",
    "*.part",
    "cover_*.jpg",
    "cover_*.jpeg",
    "cover_*.png",
    "cover_*.webp",
)

#: System temp directory prefixes owned by Abogen processes.
SYSTEM_TEMP_PREFIXES: Tuple[str, ...] = (
    "abogen-ref-cache-",
    "abogen-audiocpp-",
    "abogen-whisper-",
    "abogen-draft-clone-",
)

#: Atomic-swap leftover name patterns created inside model/runtime folders.
_SWAP_LEFTOVER_RE = re.compile(r"^\.(?:.*\.)?(?:tmp|old)-[0-9a-f]{6,12}$", re.IGNORECASE)
_PID_TOKEN_RE = re.compile(r"-pid(\d+)-")

DEFAULT_REF_CACHE_MAX_BYTES = 256 * 1024 * 1024  # 256 MB
DEFAULT_LOG_MAX_BYTES = 5 * 1024 * 1024  # 5 MB
DEFAULT_STALE_TEMP_SECONDS = 3600.0  # 1 hour


def _safe_component(value: str) -> str:
    text = "".join(ch if (ch.isalnum() or ch in "._-") else "-" for ch in str(value or ""))
    text = text.strip(".-")
    return text or "item"


def _entry_size_bytes(path: Path) -> int:
    """Best-effort byte size for a file or directory (never follows symlinks)."""
    try:
        info = path.lstat()
    except OSError:
        return 0
    if stat.S_ISLNK(info.st_mode):
        return 0
    if stat.S_ISREG(info.st_mode):
        return max(0, int(info.st_size))
    if not stat.S_ISDIR(info.st_mode):
        return 0
    total = 0
    stack: List[Path] = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_file(follow_symlinks=False):
                            total += max(0, int(entry.stat(follow_symlinks=False).st_size))
                        elif entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _remove_path(path: Path) -> Tuple[bool, int]:
    """Delete a file, symlink, or directory tree without following symlinks."""
    size = _entry_size_bytes(path)
    try:
        if path.is_symlink() or path.is_file():
            path.unlink(missing_ok=True)
            return True, size
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=False)
            return True, size
        return False, 0
    except OSError as exc:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
            if not path.exists():
                return True, size
        _log.debug("Failed to remove %s: %s", path, exc)
        return False, 0


def _prune_empty_dir(directory: Path) -> bool:
    """Remove ``directory`` only if it exists and is empty."""
    try:
        if not directory.is_dir() or directory.is_symlink():
            return False
        with os.scandir(directory) as entries:
            if any(True for _ in entries):
                return False
        directory.rmdir()
        return True
    except OSError:
        return False


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == 259  # STILL_ACTIVE
                return True
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True


def _is_owned_by_current_user(path: Path) -> bool:
    if os.name == "nt" or not hasattr(os, "getuid"):
        return True
    try:
        return path.lstat().st_uid == os.getuid()
    except OSError:
        return False


def _is_clearable_cache_entry(entry: Path) -> bool:
    if entry.name in CLEARABLE_CACHE_DIRS:
        return True
    if entry.is_symlink() or entry.is_file():
        return any(
            fnmatch.fnmatch(entry.name, pattern)
            for pattern in CLEARABLE_CACHE_FILE_PATTERNS
        )
    return False


def _chmod_private_dir(path: Path) -> None:
    if os.name == "nt":
        return
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


@dataclass
class CleanupReport:
    """Structured summary of a cache/temp cleanup pass."""

    scope: str = "cleanup"
    cleared: List[str] = field(default_factory=list)
    freed_bytes: int = 0
    categories: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    @property
    def cleared_entries(self) -> int:
        return len(self.cleared)

    def add(self, category: str, label: str, freed: int) -> None:
        self.cleared.append(label)
        bytes_freed = max(0, int(freed))
        self.freed_bytes += bytes_freed
        bucket = self.categories.setdefault(category, {"count": 0, "bytes": 0})
        bucket["count"] += 1
        bucket["bytes"] += bytes_freed

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scope": self.scope,
            "cleared_entries": self.cleared_entries,
            "cleared": list(self.cleared),
            "cleared_paths": list(self.cleared),
            "freed_bytes": self.freed_bytes,
            "freed_label": format_size_bytes(self.freed_bytes),
            "categories": {
                key: {
                    "count": val["count"],
                    "bytes": val["bytes"],
                    "size_label": format_size_bytes(val["bytes"]),
                }
                for key, val in self.categories.items()
            },
        }


@dataclass
class _Lease:
    path: Path
    tmp_root: Path
    owner: str
    category: str
    created_at: float


class StagingLease:
    """Context-managed lease protecting an active staging directory from sweeps."""

    def __init__(
        self,
        service: "CacheTempService",
        path: Path,
        tmp_root: Path,
        *,
        owner: str = "",
        category: str = "staging",
    ) -> None:
        self._service = service
        self.path = path
        self.tmp_root = tmp_root
        self.owner = owner
        self.category = category
        self._released = False

    def release(self, *, cleanup: bool = True) -> int:
        if self._released:
            return 0
        self._released = True
        return self._service._release_lease(self.path, self.tmp_root, cleanup=cleanup)

    def __enter__(self) -> Path:
        return self.path

    def __exit__(self, exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.release(cleanup=True)


class CacheTempService:
    """Centralized, thread-safe manager for Abogen cache and temporary files."""

    def __init__(
        self,
        *,
        ref_cache_max_bytes: int = DEFAULT_REF_CACHE_MAX_BYTES,
        log_max_bytes: int = DEFAULT_LOG_MAX_BYTES,
    ) -> None:
        self._lock = threading.RLock()
        self._leases: Dict[str, _Lease] = {}
        self._registered_temp_dirs: Dict[str, Tuple[Path, str]] = {}
        self._ref_cache_dir: Optional[Path] = None
        self._sidecar_log_dir: Optional[Path] = None
        self._ref_cache_max_bytes = max(16 * 1024 * 1024, int(ref_cache_max_bytes))
        self._log_max_bytes = max(256 * 1024, int(log_max_bytes))

    # -- lease & temp-dir management -------------------------------------

    def _is_leased(self, path: Path) -> bool:
        key = normalize_path_key(path)
        with self._lock:
            if key in self._leases:
                return True
            for lease in self._leases.values():
                if is_path_within(path, lease.path) or is_path_within(lease.path, path):
                    return True
        return False

    def acquire_staging_dir(
        self,
        root: Path,
        name: str,
        *,
        deterministic: bool = True,
        owner: str = "",
        category: str = "staging",
        private: bool = False,
    ) -> StagingLease:
        """Allocate a leased staging folder under ``<root>/tmp/<name>``."""
        base = Path(root).expanduser()
        tmp_root = base / "tmp"
        clean_name = _safe_component(name)
        if not deterministic:
            clean_name = f"{clean_name}-{uuid.uuid4().hex[:8]}"
        staging = tmp_root / clean_name
        staging.mkdir(parents=True, exist_ok=True)
        if private:
            _chmod_private_dir(staging)
        key = normalize_path_key(staging)
        with self._lock:
            self._leases[key] = _Lease(
                path=staging,
                tmp_root=tmp_root,
                owner=owner or category,
                category=category,
                created_at=time.monotonic(),
            )
        _log.debug(
            "Allocated %s staging dir %s (owner=%s)",
            category,
            staging,
            owner or category,
        )
        return StagingLease(self, staging, tmp_root, owner=owner, category=category)

    def _release_lease(self, path: Path, tmp_root: Path, *, cleanup: bool) -> int:
        key = normalize_path_key(path)
        with self._lock:
            lease = self._leases.pop(key, None)
        freed = 0
        if cleanup and (path.exists() or path.is_symlink()):
            removed, freed = _remove_path(path)
            if removed and freed > 0:
                _log.info(
                    "Cleaned %s staging %s (freed %s)",
                    lease.category if lease else "temp",
                    path.name,
                    format_size_bytes(freed),
                )
        if _prune_empty_dir(tmp_root):
            _log.debug("Pruned empty temp directory %s", tmp_root)
        return freed

    def register_temp_dir(self, path: Path | str, *, category: str = "temp") -> None:
        """Track a process-owned temporary directory for shutdown cleanup."""
        try:
            resolved = Path(path)
            key = normalize_path_key(resolved)
        except Exception:
            return
        with self._lock:
            self._registered_temp_dirs[key] = (resolved, category)

    def unregister_temp_dir(self, path: Path | str) -> None:
        """Stop tracking a temporary directory after it has been removed."""
        try:
            key = normalize_path_key(Path(path))
        except Exception:
            return
        with self._lock:
            self._registered_temp_dirs.pop(key, None)

    @contextlib.contextmanager
    def managed_temp_dir(self, prefix: str, *, category: str = "temp", private: bool = True):
        """Create a tracked temp directory and always delete it on exit."""
        clean_prefix = f"abogen-{_safe_component(prefix)}-pid{os.getpid()}-"
        path = Path(tempfile.mkdtemp(prefix=clean_prefix))
        if private:
            _chmod_private_dir(path)
        self.register_temp_dir(path, category=category)
        try:
            yield path
        finally:
            removed, freed = _remove_path(path)
            self.unregister_temp_dir(path)
            if removed and freed > 0:
                _log.debug("Removed %s temp dir %s (freed %s)", category, path.name, format_size_bytes(freed))

    # -- managed private directories -------------------------------------

    def ref_audio_cache_dir(self) -> Path:
        """Return the process-private reference audio cache directory (0700)."""
        with self._lock:
            if self._ref_cache_dir is not None and self._ref_cache_dir.is_dir():
                return self._ref_cache_dir
            prefix = f"abogen-ref-cache-pid{os.getpid()}-"
            path = Path(tempfile.mkdtemp(prefix=prefix))
            _chmod_private_dir(path)
            self._ref_cache_dir = path
            self._registered_temp_dirs[normalize_path_key(path)] = (path, "ref_audio_cache")
            _log.debug("Created private ref-audio cache dir %s", path)
            return path

    def enforce_ref_audio_budget(self, max_bytes: Optional[int] = None) -> int:
        """Evict oldest cached reference WAVs when over the byte budget."""
        budget = self._ref_cache_max_bytes if max_bytes is None else max(0, int(max_bytes))
        with self._lock:
            cache_dir = self._ref_cache_dir
        if cache_dir is None or not cache_dir.is_dir():
            return 0
        entries: List[Tuple[float, int, Path]] = []
        total = 0
        try:
            for item in cache_dir.iterdir():
                if not item.is_file() or item.is_symlink():
                    continue
                try:
                    info = item.stat()
                except OSError:
                    continue
                entries.append((info.st_mtime, int(info.st_size), item))
                total += int(info.st_size)
        except OSError:
            return 0
        if total <= budget:
            return 0
        entries.sort(key=lambda row: row[0])
        freed = 0
        removed_count = 0
        for _mtime, size, path in entries:
            if total <= budget:
                break
            try:
                path.unlink(missing_ok=True)
                total -= size
                freed += size
                removed_count += 1
            except OSError:
                continue
        if removed_count > 0:
            _log.info(
                "Evicted %d old ref-audio cache file(s) (freed %s)",
                removed_count,
                format_size_bytes(freed),
            )
        return freed

    def sidecar_log_dir(self) -> Path:
        """Return the private (0700) directory for audio.cpp server logs."""
        with self._lock:
            if self._sidecar_log_dir is not None and self._sidecar_log_dir.is_dir():
                return self._sidecar_log_dir
            try:
                candidate = resolve_settings_dir() / "logs" / "audiocpp"
                candidate.mkdir(parents=True, exist_ok=True)
                _chmod_private_dir(candidate)
                self._sidecar_log_dir = candidate
                return candidate
            except OSError:
                prefix = f"abogen-audiocpp-logs-pid{os.getpid()}-"
                candidate = Path(tempfile.mkdtemp(prefix=prefix))
                _chmod_private_dir(candidate)
                self._sidecar_log_dir = candidate
                self._registered_temp_dirs[normalize_path_key(candidate)] = (candidate, "sidecar_logs")
                return candidate

    def rotate_log_if_needed(self, log_path: Path, *, max_bytes: Optional[int] = None) -> bool:
        """Rotate ``log_path`` to ``.1`` when larger than ``max_bytes``."""
        limit = self._log_max_bytes if max_bytes is None else max(1024, int(max_bytes))
        try:
            if not log_path.is_file() or log_path.is_symlink():
                return False
            if log_path.stat().st_size <= limit:
                return False
            backup = log_path.with_name(log_path.name + ".1")
            os.replace(log_path, backup)
            _log.info("Rotated log file %s (exceeded %s)", log_path.name, format_size_bytes(limit))
            return True
        except OSError:
            return False

    # -- discovery helpers -----------------------------------------------

    @staticmethod
    def _default_storage_roots() -> Tuple[List[Path], List[Path]]:
        model_roots: List[Path] = []
        runtime_roots: List[Path] = []
        seen_models: set[str] = set()
        seen_runtimes: set[str] = set()
        for folder in (
            *load_configured_model_folders(),
            resolve_active_model_folder(),
            resolve_gguf_models_dir(),
        ):
            try:
                resolved = safe_resolve(folder)
                key = normalize_path_key(resolved)
                if key not in seen_models:
                    seen_models.add(key)
                    model_roots.append(resolved)
                rt = safe_resolve(resolved / "runtimes")
                rt_key = normalize_path_key(rt)
                if rt_key not in seen_runtimes:
                    seen_runtimes.add(rt_key)
                    runtime_roots.append(rt)
            except Exception:
                continue
        try:
            primary_rt = safe_resolve(resolve_runtimes_dir())
            rt_key = normalize_path_key(primary_rt)
            if rt_key not in seen_runtimes:
                seen_runtimes.add(rt_key)
                runtime_roots.append(primary_rt)
        except Exception:
            pass
        return model_roots, runtime_roots

    def _sweep_tmp_dir(
        self,
        tmp_dir: Path,
        report: CleanupReport,
        *,
        category: str,
        min_age_seconds: float = 0.0,
    ) -> None:
        if not tmp_dir.is_dir() or tmp_dir.is_symlink():
            return
        now = time.time()
        try:
            entries = sorted(tmp_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for entry in entries:
            if self._is_leased(entry):
                continue
            if min_age_seconds > 0:
                try:
                    age = now - entry.lstat().st_mtime
                except OSError:
                    continue
                if age < min_age_seconds:
                    continue
            removed, freed = _remove_path(entry)
            if removed:
                report.add(category, f"{tmp_dir.name}/{entry.name}", freed)
        _prune_empty_dir(tmp_dir)

    def _sweep_swap_leftovers(self, parent: Path, report: CleanupReport, *, category: str) -> None:
        if not parent.is_dir() or parent.is_symlink():
            return
        try:
            for root_dir, dirnames, filenames in os.walk(parent, followlinks=False):
                root_path = Path(root_dir)
                for name in list(dirnames):
                    if _SWAP_LEFTOVER_RE.match(name):
                        target = root_path / name
                        if self._is_leased(target):
                            dirnames.remove(name)
                            continue
                        removed, freed = _remove_path(target)
                        if removed:
                            report.add(category, name, freed)
                        dirnames.remove(name)
                for name in filenames:
                    if _SWAP_LEFTOVER_RE.match(name):
                        target = root_path / name
                        if self._is_leased(target):
                            continue
                        removed, freed = _remove_path(target)
                        if removed:
                            report.add(category, name, freed)
        except OSError:
            return

    def _sweep_system_temp(
        self,
        report: CleanupReport,
        *,
        stale_seconds: float = DEFAULT_STALE_TEMP_SECONDS,
    ) -> None:
        temp_root = Path(tempfile.gettempdir())
        if not temp_root.is_dir():
            return
        now = time.time()
        my_pid = os.getpid()
        with self._lock:
            own_keys = set(self._registered_temp_dirs.keys())
        try:
            entries = sorted(temp_root.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for entry in entries:
            if not entry.name.startswith(SYSTEM_TEMP_PREFIXES):
                continue
            if entry.is_symlink() or not _is_owned_by_current_user(entry):
                continue
            if normalize_path_key(entry) in own_keys:
                continue
            pid_match = _PID_TOKEN_RE.search(entry.name)
            should_remove = False
            if pid_match is not None:
                pid = int(pid_match.group(1))
                if pid != my_pid and not _pid_is_alive(pid):
                    should_remove = True
            else:
                try:
                    age = now - entry.lstat().st_mtime
                    if age >= stale_seconds:
                        should_remove = True
                except OSError:
                    continue
            if not should_remove:
                continue
            removed, freed = _remove_path(entry)
            if removed:
                report.add("system_temp", entry.name, freed)

    # -- public lifecycle operations -------------------------------------

    def sweep_startup(
        self,
        *,
        model_folders: Optional[Sequence[Path]] = None,
        runtimes_dirs: Optional[Sequence[Path]] = None,
        stale_temp_seconds: float = DEFAULT_STALE_TEMP_SECONDS,
    ) -> CleanupReport:
        """Remove stale temp/staging leftovers across model, runtime and system temp dirs."""
        report = CleanupReport(scope="startup_sweep")
        default_models, default_runtimes = (
            ([], [])
            if model_folders is not None and runtimes_dirs is not None
            else self._default_storage_roots()
        )
        m_roots = list(model_folders) if model_folders is not None else default_models
        r_roots = list(runtimes_dirs) if runtimes_dirs is not None else default_runtimes

        for folder in m_roots:
            self._sweep_tmp_dir(Path(folder) / "tmp", report, category="model_tmp")
            self._sweep_swap_leftovers(Path(folder) / "gguf", report, category="model_swap_leftover")
        for rt_dir in r_roots:
            self._sweep_tmp_dir(Path(rt_dir) / "tmp", report, category="runtime_tmp")
            self._sweep_swap_leftovers(Path(rt_dir) / "audio-cpp", report, category="runtime_swap_leftover")
        self._sweep_system_temp(report, stale_seconds=stale_temp_seconds)

        if report.cleared_entries > 0:
            _log.info(
                "Startup cache/temp sweep removed %d stale item(s), freed %s",
                report.cleared_entries,
                format_size_bytes(report.freed_bytes),
            )
        else:
            _log.debug("Startup cache/temp sweep: clean (0 stale items)")
        return report

    def sweep_after_operation(
        self,
        scope: str,
        root: Path,
        *,
        check_swap_subdirs: Sequence[str] = (),
    ) -> CleanupReport:
        """Clean unleased leftovers under ``<root>/tmp`` and prune if empty."""
        report = CleanupReport(scope=scope)
        base = Path(root)
        self._sweep_tmp_dir(base / "tmp", report, category=f"{scope}_tmp")
        for sub in check_swap_subdirs:
            self._sweep_swap_leftovers(base / sub, report, category=f"{scope}_swap_leftover")
        if report.cleared_entries > 0:
            _log.info(
                "Post-%s cleanup removed %d leftover item(s) in %s (freed %s)",
                scope,
                report.cleared_entries,
                base,
                format_size_bytes(report.freed_bytes),
            )
        return report

    def clear_caches(
        self,
        *,
        cache_dir: Optional[Path] = None,
        include_model_storage: Optional[bool] = None,
        clear_in_memory: Optional[Callable[[], None]] = None,
    ) -> CleanupReport:
        """Clear app-owned ephemeral caches and (when targeting the live root) model/runtime tmp."""
        from abogen.utils import get_user_cache_root

        real_cache_root = safe_resolve(Path(get_user_cache_root()))
        target_cache = safe_resolve(cache_dir) if cache_dir is not None else real_cache_root
        is_real_root = normalize_path_key(target_cache) == normalize_path_key(real_cache_root)
        sweep_storage = is_real_root if include_model_storage is None else bool(include_model_storage)

        report = CleanupReport(scope="clear_caches")
        if target_cache.exists():
            try:
                entries = sorted(target_cache.iterdir(), key=lambda p: p.name)
            except OSError:
                entries = []
            for entry in entries:
                if not _is_clearable_cache_entry(entry):
                    continue
                if self._is_leased(entry):
                    continue
                removed, freed = _remove_path(entry)
                if removed:
                    report.add("user_cache", entry.name, freed)

        if sweep_storage:
            model_roots, runtime_roots = self._default_storage_roots()
            for folder in model_roots:
                self._sweep_tmp_dir(folder / "tmp", report, category="model_tmp")
                self._sweep_tmp_dir(folder / "cache", report, category="model_cache")
                self._sweep_swap_leftovers(folder / "gguf", report, category="model_swap_leftover")
            for rt_dir in runtime_roots:
                self._sweep_tmp_dir(rt_dir / "tmp", report, category="runtime_tmp")
                self._sweep_swap_leftovers(rt_dir / "audio-cpp", report, category="runtime_swap_leftover")
            with self._lock:
                ref_dir = self._ref_cache_dir
            if ref_dir is not None and ref_dir.is_dir():
                for item in list(ref_dir.iterdir()):
                    removed, freed = _remove_path(item)
                    if removed:
                        report.add("ref_audio_cache", f"ref-cache/{item.name}", freed)
            log_dir = self._sidecar_log_dir
            if log_dir is not None and log_dir.is_dir():
                for log_file in log_dir.glob("*.log*"):
                    self.rotate_log_if_needed(log_file)

        if clear_in_memory is not None:
            try:
                clear_in_memory()
            except Exception:
                pass
        else:
            try:
                from abogen.application.voice_preview import clear_preview_cache

                clear_preview_cache()
            except Exception:
                pass
            try:
                from abogen.application.voice_design_service import clear_take_cache

                clear_take_cache()
            except Exception:
                pass

        _log.info(
            "Cache clear completed: removed %d item(s), freed %s",
            report.cleared_entries,
            format_size_bytes(report.freed_bytes),
        )
        return report

    def cleanup_shutdown(self) -> CleanupReport:
        """Remove all process-registered temp directories and prune empty tmp roots."""
        report = CleanupReport(scope="shutdown")
        with self._lock:
            items = list(self._registered_temp_dirs.values())
            self._registered_temp_dirs.clear()
            self._ref_cache_dir = None
        for path, category in items:
            if path.exists() or path.is_symlink():
                removed, freed = _remove_path(path)
                if removed:
                    report.add(category, path.name, freed)
        with self._lock:
            tmp_roots = list({lease.tmp_root for lease in self._leases.values()})
        for tmp_root in tmp_roots:
            _prune_empty_dir(tmp_root)
        if report.cleared_entries > 0:
            _log.info(
                "Shutdown temp cleanup removed %d dir(s), freed %s",
                report.cleared_entries,
                format_size_bytes(report.freed_bytes),
            )
        return report

    def usage_summary(self, folder: Path) -> Dict[str, Any]:
        """Measure bytes currently used by ``tmp/`` and ``cache/`` under ``folder``."""
        base = Path(folder).expanduser()
        tmp_bytes = _entry_size_bytes(base / "tmp")
        cache_bytes = _entry_size_bytes(base / "cache")
        total = tmp_bytes + cache_bytes
        return {
            "tmp_bytes": tmp_bytes,
            "cache_bytes": cache_bytes,
            "total_bytes": total,
            "total_label": format_size_bytes(total),
        }


_DEFAULT_SERVICE: Optional[CacheTempService] = None
_DEFAULT_LOCK = threading.RLock()


def get_cache_temp_service() -> CacheTempService:
    global _DEFAULT_SERVICE
    with _DEFAULT_LOCK:
        if _DEFAULT_SERVICE is None:
            _DEFAULT_SERVICE = CacheTempService()
        return _DEFAULT_SERVICE


def reset_cache_temp_service() -> None:
    global _DEFAULT_SERVICE
    with _DEFAULT_LOCK:
        _DEFAULT_SERVICE = None


__all__ = [
    "CLEARABLE_CACHE_DIRS",
    "CLEARABLE_CACHE_FILE_PATTERNS",
    "CacheTempService",
    "CleanupReport",
    "DEFAULT_LOG_MAX_BYTES",
    "DEFAULT_REF_CACHE_MAX_BYTES",
    "DEFAULT_STALE_TEMP_SECONDS",
    "SYSTEM_TEMP_PREFIXES",
    "StagingLease",
    "get_cache_temp_service",
    "reset_cache_temp_service",
]
