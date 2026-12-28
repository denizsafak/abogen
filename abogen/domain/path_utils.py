"""Shared filesystem path, containment, and atomic file replacement helpers.

This module depends only on the Python standard library (plus optional
``platformdirs`` when installed) so it can be imported by isolated engine
workers that do not install Abogen's own dependencies. All path comparisons
resolve symlinks first and apply ``os.path.normcase`` so Windows drive and
case differences compare correctly. All atomic writes create a unique 0600
temp file in the target directory, apply the final mode before ``os.replace``
(no chmod-after-replace window), and clean up the temp file on failure.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable, List, Optional, Union

PathLike = Union[str, os.PathLike[str]]

DEFAULT_PRIVATE_FILE_MODE = 0o600
_TEMP_SUFFIX = ".tmp"


def _is_blank_path(value: Any) -> bool:
    if value is None:
        return True
    try:
        text = os.fspath(value)
    except TypeError:
        return True
    return not str(text).strip()


def expand_user_path(value: PathLike) -> Path:
    """Return ``value`` as a Path with a leading ``~`` expanded."""
    if isinstance(value, Path):
        return value.expanduser()
    return Path(os.fspath(value)).expanduser()


def safe_resolve(value: PathLike) -> Path:
    """Resolve symlinks and make absolute, falling back without raising.

    ``Path.resolve`` can raise ``OSError`` or ``RuntimeError`` for broken
    symlink loops or invalid platform paths. Callers that need to classify
    untrusted paths should still get a stable absolute Path instead of an
    exception.
    """
    path = expand_user_path(value)
    try:
        return path.resolve()
    except (OSError, RuntimeError, ValueError):
        try:
            return Path(os.path.abspath(os.fspath(path)))
        except (OSError, ValueError):
            return path


def resolve_path(value: PathLike) -> Path:
    """Resolve ``value`` eagerly (strict=False) and raise on invalid input."""
    return expand_user_path(value).resolve()


def _comparison_key(value: PathLike) -> str:
    return os.path.normcase(os.path.normpath(os.fspath(safe_resolve(value))))


def normalize_path_key(value: PathLike) -> str:
    """Return a stable, symlink- and case-aware key for path deduplication."""
    return _comparison_key(value)


def same_path(first: Optional[PathLike], second: Optional[PathLike]) -> bool:
    """True when two paths refer to the same location after symlink resolution."""
    if _is_blank_path(first) or _is_blank_path(second):
        return False
    try:
        return _comparison_key(first) == _comparison_key(second)  # type: ignore[arg-type]
    except (OSError, ValueError, TypeError):
        return str(first) == str(second)


def path_relative_to(path: PathLike, root: PathLike) -> Optional[Path]:
    """Return ``path`` relative to ``root``, or None when it is outside.

    Symlinks are resolved and Windows comparisons are case-insensitive.
    """
    if _is_blank_path(path) or _is_blank_path(root):
        return None
    try:
        resolved_path = safe_resolve(path)
        resolved_root = safe_resolve(root)
    except (OSError, ValueError, TypeError):
        return None
    try:
        return resolved_path.relative_to(resolved_root)
    except ValueError:
        pass
    path_key = _comparison_key(resolved_path)
    root_key = _comparison_key(resolved_root)
    if path_key == root_key:
        return Path(".")
    try:
        common = os.path.commonpath([path_key, root_key])
    except ValueError:
        return None
    if common != root_key:
        return None
    path_parts = resolved_path.parts
    root_parts = resolved_root.parts
    if len(path_parts) < len(root_parts):
        return None
    if len(path_parts) == len(root_parts):
        return Path(".")
    return Path(*path_parts[len(root_parts) :])


def is_path_within(path: PathLike, root: PathLike) -> bool:
    """True when ``path`` equals ``root`` or lives below it (symlinks resolved)."""
    return path_relative_to(path, root) is not None


def is_path_within_any(path: PathLike, roots: Iterable[PathLike]) -> bool:
    """True when ``path`` is inside any root in ``roots``."""
    for root in roots:
        if is_path_within(path, root):
            return True
    return False


def dedupe_paths(paths: Iterable[PathLike]) -> List[Path]:
    """Return paths in order, dropping symlink/case-equivalent duplicates."""
    result: List[Path] = []
    seen: set[str] = set()
    for raw in paths:
        try:
            candidate = expand_user_path(raw)
            key = normalize_path_key(candidate)
        except (OSError, ValueError, TypeError):
            candidate = Path(str(raw))
            key = str(raw)
        if key in seen:
            continue
        seen.add(key)
        result.append(candidate)
    return result


def resolve_settings_dir() -> Path:
    """Return Abogen's settings directory using only stdlib plus platformdirs.

    Resolution order:
    1. ``ABOGEN_SETTINGS_DIR``
    2. ``<ABOGEN_DATA>/settings``
    3. ``/data/settings`` when ``/data`` exists
    4. platformdirs user config directory (``%APPDATA%/abogen`` fallback)

    The directory is created when possible and the resolved absolute Path is
    returned. This is the single source used by both ``abogen.utils`` and
    ``abogen.domain.model_paths``.
    """
    override = os.environ.get("ABOGEN_SETTINGS_DIR", "").strip()
    if override:
        path = Path(override).expanduser()
    else:
        data_root = os.environ.get("ABOGEN_DATA", "").strip()
        if data_root:
            path = Path(data_root).expanduser() / "settings"
        elif os.path.isdir("/data"):
            path = Path("/data/settings")
        else:
            try:
                from platformdirs import user_config_dir

                path = Path(
                    user_config_dir(
                        "abogen", appauthor=False, roaming=True, ensure_exists=True
                    )
                )
            except Exception:
                if os.name == "nt":
                    path = Path(
                        os.environ.get("APPDATA")
                        or (Path.home() / "AppData" / "Roaming")
                    ) / "abogen"
                else:
                    path = Path.home() / ".config" / "abogen"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return safe_resolve(path)


def _effective_mode(target: Path, mode: int, preserve_mode: bool) -> int:
    if preserve_mode:
        try:
            return stat.S_IMODE(target.stat().st_mode)
        except OSError:
            pass
    return int(mode)


def atomic_write_bytes(
    path: PathLike,
    data: bytes,
    *,
    mode: int = DEFAULT_PRIVATE_FILE_MODE,
    fsync: bool = False,
    preserve_mode: bool = False,
) -> Path:
    """Atomically replace ``path`` with ``data``.

    The temp file is uniquely named in the target directory, created with
    owner-only permissions, and chmodded to the final mode before the atomic
    replace so there is no window where the target has wider permissions. On
    any failure the temp file is removed and the original target is untouched.
    """
    target = Path(path)
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    effective_mode = _effective_mode(target, mode, preserve_mode)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=_TEMP_SUFFIX,
        dir=str(parent),
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(data)
            handle.flush()
            if fsync:
                try:
                    os.fsync(handle.fileno())
                except OSError:
                    pass
        try:
            os.chmod(tmp, effective_mode)
        except OSError:
            pass
        os.replace(tmp, target)
        return target
    except BaseException:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def atomic_write_text(
    path: PathLike,
    text: str,
    *,
    encoding: str = "utf-8",
    mode: int = DEFAULT_PRIVATE_FILE_MODE,
    fsync: bool = False,
    preserve_mode: bool = False,
) -> Path:
    """Atomically replace ``path`` with encoded ``text``."""
    return atomic_write_bytes(
        path,
        str(text).encode(encoding),
        mode=mode,
        fsync=fsync,
        preserve_mode=preserve_mode,
    )


def cleanup_temp_files(target: PathLike) -> None:
    """Remove leftover atomic temp files for ``target``."""
    path = Path(target)
    prefix = f".{path.name}."
    try:
        with os.scandir(path.parent) as entries:
            for entry in entries:
                name = entry.name
                if name.startswith(prefix) and name.endswith(_TEMP_SUFFIX):
                    try:
                        os.unlink(entry.path)
                    except OSError:
                        pass
    except OSError:
        pass


def sha256_file(
    path: PathLike,
    *,
    cancel_event: Optional[threading.Event] = None,
    cancel_error: Optional[Callable[[], Exception]] = None,
    chunk_size: int = 1024 * 1024,
) -> str:
    """Compute the SHA-256 hex digest of ``path`` with optional cancellation."""
    digest = hashlib.sha256()
    with open(Path(path), "rb") as handle:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                if cancel_error is not None:
                    raise cancel_error()
                raise RuntimeError("Hashing cancelled.")
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def disk_free_bytes(path: PathLike) -> int:
    """Return free bytes on the filesystem containing ``path`` (0 on error)."""
    probe = expand_user_path(path)
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        return int(shutil.disk_usage(probe).free)
    except OSError:
        return 0


def atomic_swap_dir(
    staging: PathLike,
    destination: PathLike,
    *,
    backup_prefix: str = ".old-",
) -> None:
    """Transactionally publish ``staging`` to ``destination`` with rollback.

    If ``destination`` already exists it is moved to a sibling backup before
    replacing it with ``staging``. On any error, the previous destination is
    restored before re-raising so a failed install or move never destroys an
    existing working directory.
    """
    src = Path(staging)
    dst = Path(destination)
    dst.parent.mkdir(parents=True, exist_ok=True)
    backup: Optional[Path] = None
    if dst.exists() or dst.is_symlink():
        backup = dst.parent / f".{dst.name}{backup_prefix}{uuid.uuid4().hex[:8]}"
        os.replace(dst, backup)
    try:
        try:
            os.replace(src, dst)
        except OSError:
            shutil.copytree(src, dst, symlinks=True)
            shutil.rmtree(src, ignore_errors=True)
    except BaseException:
        if dst.exists() or dst.is_symlink():
            if dst.is_dir() and not dst.is_symlink():
                shutil.rmtree(dst, ignore_errors=True)
            else:
                try:
                    dst.unlink(missing_ok=True)
                except OSError:
                    pass
        if backup is not None and (backup.exists() or backup.is_symlink()):
            try:
                os.replace(backup, dst)
            except OSError:
                pass
        raise
    else:
        if backup is not None and (backup.exists() or backup.is_symlink()):
            if backup.is_dir() and not backup.is_symlink():
                shutil.rmtree(backup, ignore_errors=True)
            else:
                try:
                    backup.unlink(missing_ok=True)
                except OSError:
                    pass


def chmod_private(path: PathLike, mode: int = DEFAULT_PRIVATE_FILE_MODE) -> None:
    """Best-effort chmod to owner-only permissions."""
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def ensure_private_dir(path: PathLike, mode: int = 0o700) -> Path:
    """Create ``path`` (with parents) and apply owner-only directory permissions."""
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    chmod_private(target, mode)
    return target


def safe_component(value: str, fallback: str = "item") -> str:
    """Sanitize a single path segment using ASCII alphanumerics, dot, underscore, hyphen."""
    text = "".join(ch if (ch.isalnum() or ch in "._-") else "-" for ch in str(value or ""))
    text = text.strip(".-")
    return text or fallback


__all__ = [
    "DEFAULT_PRIVATE_FILE_MODE",
    "atomic_swap_dir",
    "atomic_write_bytes",
    "atomic_write_text",
    "chmod_private",
    "cleanup_temp_files",
    "dedupe_paths",
    "disk_free_bytes",
    "ensure_private_dir",
    "expand_user_path",
    "is_path_within",
    "is_path_within_any",
    "normalize_path_key",
    "path_relative_to",
    "resolve_path",
    "resolve_settings_dir",
    "safe_component",
    "safe_resolve",
    "same_path",
    "sha256_file",
]
