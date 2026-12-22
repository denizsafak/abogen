"""Verified local storage for audio.cpp GGUF model variants.

The store is the only component allowed to download model weights. A variant is
``installed`` only when every required file exists at a recorded absolute path
and has the recorded size (and, when full verification is requested, the
recorded SHA-256). Loading resolves the recorded path; it never downloads.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from abogen.application.cache_temp_service import get_cache_temp_service
from abogen.application.engines.errors import (
    BrokenVariantError,
    DownloadCancelled,
    VariantNotInstalledError,
)
from abogen.domain.engine_manifest import EngineManifest, VariantManifest, get_variant
from abogen.domain.model_paths import (
    format_size_bytes,
    load_configured_model_folders,
    resolve_active_model_folder,
    resolve_gguf_models_dir,
    validate_model_folder,
)
from abogen.domain.path_utils import (
    atomic_swap_dir,
    is_path_within,
    normalize_path_key,
    same_path,
    sha256_file as _shared_sha256_file,
)
from abogen.infrastructure.json_store import write_json

_log = logging.getLogger("abogen.runtime")

INSTALL_STATE_NOT_INSTALLED = "not_installed"
INSTALL_STATE_DOWNLOADING = "downloading"
INSTALL_STATE_INSTALLED = "installed"
INSTALL_STATE_UPDATE_AVAILABLE = "update_available"
INSTALL_STATE_BROKEN = "broken"
INSTALL_STATE_UNAVAILABLE = "unavailable"

UNAVAILABLE_FOLDER_REASON = (
    "Storage folder is unavailable. Reconnect the drive to use this model."
)


@dataclass
class InstallFile:
    """One verified file inside an installed variant directory."""

    path: str
    size: int
    sha256: str = ""


@dataclass
class InstallRecord:
    """Persistent record written after a verified install."""

    engine_id: str
    variant_id: str
    installed_path: str
    installed_at: float
    verified_at: float = 0.0
    size_on_disk: int = 0
    files: List[InstallFile] = field(default_factory=list)
    revision: str = ""
    manifest_version: str = ""
    folder_root: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "InstallRecord":
        files = []
        for item in raw.get("files") or []:
            if isinstance(item, dict) and item.get("path"):
                files.append(
                    InstallFile(
                        path=str(item.get("path")),
                        size=int(item.get("size") or 0),
                        sha256=str(item.get("sha256") or ""),
                    )
                )
        return cls(
            engine_id=str(raw.get("engine_id") or ""),
            variant_id=str(raw.get("variant_id") or ""),
            installed_path=str(raw.get("installed_path") or ""),
            installed_at=float(raw.get("installed_at") or 0.0),
            verified_at=float(raw.get("verified_at") or 0.0),
            size_on_disk=int(raw.get("size_on_disk") or 0),
            files=files,
            revision=str(raw.get("revision") or ""),
            manifest_version=str(raw.get("manifest_version") or ""),
            folder_root=str(raw.get("folder_root") or ""),
        )


@dataclass(frozen=True)
class VariantState:
    """Derived install state returned to the API."""

    engine_id: str
    variant_id: str
    state: str
    installed: bool
    broken_reason: str = ""
    installed_path: str = ""
    size_on_disk: int = 0
    installed_at: float = 0.0
    verified_at: float = 0.0
    storage_folder: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "engine_id": self.engine_id,
            "variant_id": self.variant_id,
            "state": self.state,
            "installed": self.installed,
            "broken_reason": self.broken_reason,
            "installed_path": self.installed_path,
            "size_on_disk": self.size_on_disk,
            "size_label": format_size_bytes(self.size_on_disk),
            "installed_at": self.installed_at,
            "verified_at": self.verified_at,
            "storage_folder": self.storage_folder,
        }


def sha256_file(path: Path, *, cancel_event: Optional[threading.Event] = None) -> str:
    return _shared_sha256_file(
        path,
        cancel_event=cancel_event,
        cancel_error=lambda: DownloadCancelled("Verification cancelled by the user."),
    )


def _iter_files(path: Path) -> Iterable[Path]:
    root = Path(path).expanduser()
    if root.is_file():
        yield root
        return
    if not root.is_dir():
        return
    for child in sorted(root.rglob("*")):
        if child.is_file():
            yield child


def _path_is_inside(path: Path, root: Path) -> bool:
    return is_path_within(path, root)


def _safe_component(value: str) -> str:
    text = "".join(ch if (ch.isalnum() or ch in "._-") else "-" for ch in str(value or ""))
    text = text.strip(".-")
    return text or "model"


def _same_path(first: Path, second: Path) -> bool:
    try:
        return same_path(Path(first), Path(second))
    except Exception:
        return str(first) == str(second)


def _mount_root_missing(path: Path) -> bool:
    target = Path(path).expanduser()
    if target.exists():
        return False
    # Check whether the path sits under a common removable-media mount root
    # whose immediate mount point directory is currently absent.
    parts = target.parts
    if len(parts) >= 3:
        mount_prefixes = {
            ("/", "media"),
            ("/", "mnt"),
            ("/", "Volumes"),
        }
        if (parts[0], parts[1]) in mount_prefixes:
            mount_point = Path(parts[0], parts[1], parts[2])
            if not mount_point.exists():
                return True
        if len(parts) >= 4 and (parts[0], parts[1], parts[2]) == ("/", "run", "media"):
            mount_point = Path(parts[0], parts[1], parts[2], parts[3])
            if not mount_point.exists():
                return True
    if os.name == "nt" and target.drive and not Path(target.drive + "\\").exists():
        return True
    return False


def _copy_tree_dereferenced(source: Path, destination: Path) -> None:
    """Copy a tree without keeping symlinks, so the copy is self-contained."""
    if destination.exists():
        shutil.rmtree(destination, ignore_errors=True)
    shutil.copytree(source, destination, symlinks=False)
    for child in sorted(destination.rglob("*")):
        if not child.is_symlink():
            continue
        real = child.resolve()
        child.unlink()
        if real.is_dir():
            shutil.copytree(real, child, symlinks=False)
        else:
            shutil.copy2(real, child)


class ModelStore:
    """Install, verify, remove and resolve local GGUF variants."""

    def __init__(
        self,
        *,
        models_dir: Optional[Path] = None,
        downloader: Optional[Callable[..., Path]] = None,
        event_sink: Optional[Callable[[Dict[str, Any]], None]] = None,
        hash_on_install: bool = True,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._models_dir = Path(models_dir) if models_dir is not None else None
        self._downloader = downloader
        self._event_sink = event_sink
        self._hash_on_install = bool(hash_on_install)
        self._clock = clock
        self._lock = threading.RLock()
        self._records: Optional[Dict[str, InstallRecord]] = None
        self._known_roots: set[Path] = set()
        self._state_cache: Dict[str, Tuple[Tuple[Any, ...], VariantState]] = {}
        self._path_cache: Dict[str, Path] = {}
        self._cache_revision = 0

    @property
    def cache_revision(self) -> int:
        """Monotonic cache generation used by callers that cache projections."""
        with self._lock:
            return self._cache_revision

    def _record_cache_key(self, record: InstallRecord) -> Tuple[Any, ...]:
        return (
            id(record),
            record.variant_id,
            record.engine_id,
            record.installed_path,
            record.folder_root,
            record.installed_at,
            record.verified_at,
            record.size_on_disk,
            record.manifest_version,
            len(record.files),
        )

    def _invalidate_variant_cache_locked(self, variant_id: str) -> None:
        self._state_cache.pop(variant_id, None)
        self._path_cache.pop(variant_id, None)

    def invalidate_cache(self, *, reload_records: bool = False) -> None:
        """Drop cached states/paths after an external storage change."""
        with self._lock:
            if reload_records:
                self._records = None
            self._state_cache.clear()
            self._path_cache.clear()
            self._cache_revision += 1

    def invalidate_variant(self, variant_id: str) -> None:
        """Force the next state/path read for one variant to check the disk."""
        with self._lock:
            self._invalidate_variant_cache_locked(variant_id)
            self._cache_revision += 1

    def _invalidate_variant(self, variant_id: str) -> None:
        self.invalidate_variant(variant_id)

    # -- paths ---------------------------------------------------------

    @property
    def models_dir(self) -> Path:
        return self._models_dir if self._models_dir is not None else resolve_gguf_models_dir()

    @property
    def store_dir(self) -> Path:
        return self.models_dir / "abogen"

    @property
    def record_path(self) -> Path:
        return self.store_dir / "installs.json"

    def folder_roots(self) -> List[Path]:
        """Return every storage folder that may hold install records."""
        candidates: List[Path] = [self.models_dir]
        try:
            candidates.append(resolve_active_model_folder())
        except Exception:
            pass
        try:
            candidates.extend(load_configured_model_folders())
        except Exception:
            pass
        roots: List[Path] = []
        seen: set[str] = set()
        for root in candidates:
            try:
                key = normalize_path_key(root)
            except OSError:
                key = str(root)
            if key in seen:
                continue
            seen.add(key)
            roots.append(Path(root).expanduser())
        return roots

    def _record_root(self, record: InstallRecord) -> Path:
        raw = (record.folder_root or "").strip()
        if raw:
            try:
                return Path(raw).expanduser()
            except OSError:
                pass
        return self.models_dir

    def _record_path_for(self, root: Path) -> Path:
        return Path(root).expanduser() / "abogen" / "installs.json"

    def weights_dir(self, folder: Path, engine_id: str, variant_id: str) -> Path:
        """Destination for a verified install inside a storage folder."""
        return (
            Path(folder).expanduser()
            / "gguf"
            / _safe_component(engine_id)
            / _safe_component(variant_id)
        )

    # -- records -------------------------------------------------------

    def _read_record_file(self, path: Path) -> List[InstallRecord]:
        records: List[InstallRecord] = []
        if not path.is_file():
            return records
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return records
        for item in raw.get("installs") or []:
            if isinstance(item, dict):
                record = InstallRecord.from_dict(item)
                if record.variant_id:
                    records.append(record)
        return records

    def _load_records(self) -> Dict[str, InstallRecord]:
        with self._lock:
            if self._records is not None:
                return self._records
            records: Dict[str, InstallRecord] = {}
            for root in self.folder_roots():
                self._known_roots.add(root)
                for record in self._read_record_file(self._record_path_for(root)):
                    if not record.folder_root:
                        record.folder_root = str(root)
                    records.setdefault(record.variant_id, record)
            self._records = records
            return records

    def _write_record_file(self, root: Path, records: List[InstallRecord]) -> None:
        root = Path(root).expanduser()
        if not root.exists() and not _same_path(root, self.models_dir):
            return
        store_dir = root / "abogen"
        store_dir.mkdir(parents=True, exist_ok=True)
        path = store_dir / "installs.json"
        payload = {
            "version": 1,
            "updated_at": self._clock(),
            "installs": [record.to_dict() for record in records],
        }
        write_json(path, payload, indent=2)

    def _write_records(self) -> None:
        with self._lock:
            records = self._load_records()
            groups: Dict[str, Tuple[Path, List[InstallRecord]]] = {}
            for record in records.values():
                root = self._record_root(record)
                try:
                    key = normalize_path_key(root)
                except OSError:
                    key = str(root)
                groups.setdefault(key, (root, []))[1].append(record)
            roots = {Path(root).expanduser() for root in self._known_roots}
            roots.add(self.models_dir)
            for root in roots:
                try:
                    key = normalize_path_key(root)
                except OSError:
                    key = str(root)
                if _same_path(root, self.models_dir):
                    items = list(records.values())
                else:
                    group = groups.get(key)
                    items = group[1] if group else []
                self._write_record_file(root, items)

    def get_record(self, variant_id: str) -> Optional[InstallRecord]:
        return self._load_records().get(variant_id)

    def list_records(self) -> List[InstallRecord]:
        return list(self._load_records().values())

    # -- verification --------------------------------------------------

    def _verify_record(
        self,
        record: InstallRecord,
        *,
        full_hash: bool = False,
    ) -> Tuple[bool, str]:
        root = Path(record.installed_path).expanduser()
        if not root.exists():
            return False, f"missing path {root}"
        if not record.files:
            if root.is_dir() and not any(root.iterdir()):
                return False, "empty weight directory"
            if root.is_file() and root.stat().st_size <= 0:
                return False, "empty weight file"
            return True, ""
        for item in record.files:
            target = root / item.path if root.is_dir() else root
            if not target.is_file():
                return False, f"missing file {item.path}"
            try:
                size = target.stat().st_size
            except OSError as exc:
                return False, f"cannot read {item.path}: {exc}"
            if item.size and size != item.size:
                return False, f"size mismatch for {item.path}"
            if full_hash and item.sha256:
                try:
                    if sha256_file(target) != item.sha256:
                        return False, f"checksum mismatch for {item.path}"
                except OSError as exc:
                    return False, f"cannot hash {item.path}: {exc}"
        return True, ""

    def _record_folder_unavailable(self, record: InstallRecord) -> bool:
        """True when the record's whole storage folder or mount is away."""
        root = self._record_root(record)
        try:
            root_exists = root.exists()
        except OSError:
            root_exists = False
        if not root_exists:
            return True
        installed = Path(record.installed_path).expanduser()
        try:
            if installed.exists():
                return False
        except OSError:
            return True
        if not _path_is_inside(installed, root):
            for folder in self.folder_roots():
                try:
                    if _path_is_inside(installed, folder) and not folder.exists():
                        return True
                except OSError:
                    continue
        return _mount_root_missing(installed)

    def _record_size(self, record: InstallRecord) -> int:
        if record.size_on_disk > 0:
            return int(record.size_on_disk)
        if record.files:
            return int(sum(int(item.size or 0) for item in record.files))
        return self._tree_size(Path(record.installed_path))

    def _record_state(
        self,
        record: InstallRecord,
        *,
        _verified: Optional[Tuple[bool, str]] = None,
    ) -> VariantState:
        variant_id = record.variant_id
        cache_key = self._record_cache_key(record)
        with self._lock:
            cached = self._state_cache.get(variant_id)
            if cached is not None and cached[0] == cache_key:
                state = cached[1]
                if not state.installed_path or Path(
                    state.installed_path
                ).expanduser().exists():
                    return state
                self._invalidate_variant_cache_locked(variant_id)

        folder = str(self._record_root(record))
        if not record.installed_path:
            return VariantState(
                engine_id=record.engine_id,
                variant_id=record.variant_id,
                state=INSTALL_STATE_NOT_INSTALLED,
                installed=False,
                storage_folder=folder,
            )
        if self._record_folder_unavailable(record):
            return VariantState(
                engine_id=record.engine_id,
                variant_id=record.variant_id,
                state=INSTALL_STATE_UNAVAILABLE,
                installed=False,
                broken_reason=UNAVAILABLE_FOLDER_REASON,
                installed_path=record.installed_path,
                installed_at=record.installed_at,
                verified_at=record.verified_at,
                storage_folder=folder,
            )
        if _verified is None:
            ok, reason = self._verify_record(record)
        else:
            ok, reason = _verified
        size = self._record_size(record)
        pair = get_variant(record.variant_id)
        if pair is not None:
            engine, _variant = pair
            if record.manifest_version and record.manifest_version != engine.version:
                state = VariantState(
                    engine_id=record.engine_id,
                    variant_id=record.variant_id,
                    state=INSTALL_STATE_UPDATE_AVAILABLE,
                    installed=True,
                    installed_path=record.installed_path,
                    size_on_disk=size,
                    installed_at=record.installed_at,
                    verified_at=record.verified_at,
                    storage_folder=folder,
                )
                with self._lock:
                    self._state_cache[variant_id] = (cache_key, state)
                return state
        if not ok:
            state = VariantState(
                engine_id=record.engine_id,
                variant_id=record.variant_id,
                state=INSTALL_STATE_BROKEN,
                installed=False,
                broken_reason=reason,
                installed_path=record.installed_path,
                size_on_disk=size,
                installed_at=record.installed_at,
                verified_at=record.verified_at,
                storage_folder=folder,
            )
            with self._lock:
                self._state_cache[variant_id] = (cache_key, state)
            return state
        state = VariantState(
            engine_id=record.engine_id,
            variant_id=record.variant_id,
            state=INSTALL_STATE_INSTALLED,
            installed=True,
            installed_path=record.installed_path,
            size_on_disk=size,
            installed_at=record.installed_at,
            verified_at=record.verified_at,
            storage_folder=folder,
        )
        with self._lock:
            self._state_cache[variant_id] = (cache_key, state)
        return state

    def state_for_record(self, record: InstallRecord) -> VariantState:
        """Return the verified state of an already recorded install."""
        return self._record_state(record)

    def state_for(self, engine: EngineManifest, variant: VariantManifest) -> VariantState:
        record = self.get_record(variant.id)
        if record is not None:
            return self._record_state(record)
        return VariantState(
            engine_id=engine.id,
            variant_id=variant.id,
            state=INSTALL_STATE_NOT_INSTALLED,
            installed=False,
        )

    def verify(self, variant_id: str, *, full_hash: bool = True) -> VariantState:
        """Re-run verification and update the record timestamp."""
        pair = get_variant(variant_id)
        if pair is None:
            record = self.get_record(variant_id)
            if record is None:
                raise KeyError(f"Unknown variant: {variant_id}")
            self._invalidate_variant(variant_id)
            return self._record_state(record)
        engine, variant = pair
        record = self.get_record(variant_id)
        if record is None:
            return self.state_for(engine, variant)
        ok, reason = self._verify_record(record, full_hash=full_hash)
        record.size_on_disk = self._tree_size(Path(record.installed_path))
        if ok:
            record.verified_at = self._clock()
            self._write_records()
        self._invalidate_variant(variant_id)
        return self._record_state(record, _verified=(ok, reason))

    # -- resolution ----------------------------------------------------

    def resolve_path(self, engine_id: str, variant_id: str) -> Path:
        """Return the local installed path, or raise a structured error."""
        pair = get_variant(variant_id)
        if pair is None:
            raise VariantNotInstalledError(
                engine_id=engine_id,
                variant_id=variant_id,
                message=f"Unknown weights '{variant_id}' for {engine_id}.",
            )
        engine, variant = pair
        with self._lock:
            cached_path = self._path_cache.get(variant_id)
        if cached_path is not None and cached_path.exists():
            return cached_path
        record = self.get_record(variant_id)
        if record is None:
            raise VariantNotInstalledError(
                engine_id=engine.id,
                variant_id=variant.id,
                message=(
                    f"{variant.name} is not installed. Install it from Models; "
                    "Abogen never downloads weights while loading."
                ),
            )
        state = self._record_state(record)
        if state.state == INSTALL_STATE_UNAVAILABLE:
            raise VariantNotInstalledError(
                engine_id=engine.id,
                variant_id=variant.id,
                message=UNAVAILABLE_FOLDER_REASON,
            )
        if state.state == INSTALL_STATE_BROKEN:
            raise BrokenVariantError(
                engine_id=engine.id,
                variant_id=variant.id,
                reason=state.broken_reason,
            )
        path = Path(record.installed_path)
        if not path.exists():
            raise BrokenVariantError(
                engine_id=engine.id,
                variant_id=variant.id,
                reason="installed folder is missing",
            )
        with self._lock:
            self._path_cache[variant_id] = path
        return path

    # -- install / move / remove --------------------------------------

    def _place_copy(self, source: Path, destination: Path) -> None:
        """Copy a downloaded file/tree into ``destination`` transactionally."""
        source = Path(source).expanduser()
        destination.parent.mkdir(parents=True, exist_ok=True)
        cache_svc = get_cache_temp_service()
        with cache_svc.acquire_staging_dir(
            destination.parent,
            f"copy-{_safe_component(destination.name)}",
            deterministic=False,
            owner=destination.name,
            category="model_copy",
        ) as staging:
            if source.is_file():
                shutil.copy2(source, staging / source.name)
            else:
                _copy_tree_dereferenced(source, staging)
            atomic_swap_dir(staging, destination)

    def install(
        self,
        variant_id: str,
        *,
        progress: Optional[Callable[[float, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        token: Optional[str] = None,
        target_folder: Optional[Path] = None,
    ) -> VariantState:
        """Download, verify and record a GGUF variant."""
        pair = get_variant(variant_id)
        if pair is None:
            raise KeyError(f"Unknown variant: {variant_id}")
        engine, variant = pair
        if variant.source != "gguf":
            raise ValueError(f"{variant.name} is not an audio.cpp GGUF variant.")
        from abogen.application.engines.gguf_downloader import (
            GgufDownloadCancelled,
            GgufDownloader,
        )

        reporter = progress or (lambda ratio, message: None)
        folder = (
            Path(target_folder).expanduser().resolve()
            if target_folder is not None
            else Path(self.models_dir).expanduser()
        )
        total = max(1, int(variant.size_bytes or 0))
        validation = validate_model_folder(str(folder), required_bytes=int(total * 1.1))
        if not validation["ok"]:
            raise OSError(
                validation["error"] or f"Not enough disk space for {variant.name} in {folder}."
            )
        folder = Path(validation["path"])
        folder.mkdir(parents=True, exist_ok=True)
        destination = self.weights_dir(folder, engine.id, variant.id)
        reporter(0.01, f"Preparing {variant.name}")
        cache_svc = get_cache_temp_service()
        lease = cache_svc.acquire_staging_dir(
            folder,
            f"gguf-{_safe_component(variant_id)}",
            deterministic=True,
            owner=variant_id,
            category="model_download",
        )
        staging = lease.path

        try:
            if self._downloader is not None:
                cache_dir = folder / "tmp"
                cache_dir.mkdir(parents=True, exist_ok=True)
                downloaded = Path(
                    self._downloader(
                        variant.repo_id,
                        variant.revision,
                        tuple(variant.download_patterns or ()),
                        token,
                        cache_dir,
                        reporter,
                        cancel_event,
                    )
                )
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelled("GGUF install cancelled.")
                if not downloaded.exists():
                    raise RuntimeError(f"Download of {variant.name} produced no files.")
                self._place_copy(downloaded, destination)
            else:
                downloader = GgufDownloader(models_dir=folder)

                def _download_progress(ratio: float, message: str, **kwargs: Any) -> None:
                    speed = float(kwargs.get("speed_bps") or 0.0)
                    suffix = f" [{format_size_bytes(speed)}/s]" if speed > 0 else ""
                    reporter(
                        min(0.97, 0.03 + max(0.0, min(1.0, float(ratio))) * 0.86),
                        f"{message}{suffix}",
                    )

                patterns = tuple(variant.all_download_patterns or ())
                # variant.size_bytes is the total package size, so only pin it
                # as a single file's expected size when the package downloads
                # that one exact file (not multi-file or glob packages).
                is_single_exact_file = (
                    len(patterns) == 1
                    and not any(ch in patterns[0] for ch in "*?[")
                    and Path(patterns[0]).name == Path(variant.filename).name
                )
                known_sizes = (
                    {Path(variant.filename).name: int(variant.size_bytes)}
                    if is_single_exact_file and int(variant.size_bytes or 0) > 0
                    else {}
                )
                downloader.download_patterns(
                    variant.repo_id,
                    patterns,
                    staging,
                    revision=variant.revision,
                    token=token,
                    progress=_download_progress if progress is not None else None,
                    cancel_event=cancel_event,
                    known_sizes=known_sizes,
                )
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelled("GGUF install cancelled.")
                atomic_swap_dir(staging, destination)
        except GgufDownloadCancelled as exc:
            lease.release(cleanup=True)
            raise DownloadCancelled(str(exc)) from exc
        except DownloadCancelled:
            lease.release(cleanup=True)
            raise
        except Exception:
            lease.release(cleanup=True)
            raise
        else:
            lease.release(cleanup=True)
            cache_svc.sweep_after_operation("model_install", folder)

        files = self._collect_files(
            destination,
            variant.name,
            progress=reporter,
            cancel_event=cancel_event,
        )
        if not files:
            raise RuntimeError(f"Download of {variant.name} produced no files.")
        record = InstallRecord(
            engine_id=engine.id,
            variant_id=variant.id,
            installed_path=str(destination.resolve()),
            installed_at=self._clock(),
            verified_at=self._clock(),
            size_on_disk=int(sum(item.size for item in files)),
            files=files,
            revision=variant.revision or "",
            manifest_version=engine.version,
            folder_root=str(folder),
        )
        with self._lock:
            self._load_records()[variant.id] = record
            self._known_roots.add(folder)
            self._write_records()
        self._invalidate_variant(variant.id)
        reporter(1.0, f"{variant.name} is installed")
        self._emit(
            {
                "engine_id": engine.id,
                "variant_id": variant.id,
                "message": f"{variant.name} is installed",
                "progress": 1.0,
            }
        )
        return self.state_for_record(record)

    def _collect_files(
        self,
        root: Path,
        name: str,
        *,
        progress: Callable[[float, str], None],
        cancel_event: Optional[threading.Event],
    ) -> List[InstallFile]:
        paths = list(_iter_files(root))
        total = sum(p.stat().st_size for p in paths) or 1
        done = 0
        files: List[InstallFile] = []
        for index, path in enumerate(paths, start=1):
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelled("Verification cancelled by the user.")
            try:
                size = path.stat().st_size
            except OSError as exc:
                raise RuntimeError(f"Cannot read downloaded file {path.name}: {exc}") from exc
            relative = str(path.relative_to(root)) if root.is_dir() else path.name
            checksum = ""
            if self._hash_on_install:
                checksum = sha256_file(path, cancel_event=cancel_event)
            done += size
            ratio = 0.90 + 0.09 * (done / total)
            progress(min(0.99, ratio), f"Verifying {name} ({index}/{len(paths)})")
            files.append(InstallFile(path=relative, size=size, sha256=checksum))
        return files

    def move_variant(
        self,
        variant_id: str,
        target_folder: Path,
        *,
        progress: Optional[Callable[[float, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> VariantState:
        """Move a verified install to another storage folder safely."""
        record = self.get_record(variant_id)
        if record is None:
            raise KeyError(f"Unknown variant: {variant_id}")
        reporter = progress or (lambda ratio, message: None)
        target = Path(target_folder).expanduser().resolve()
        old_root = self._record_root(record).expanduser()
        source = Path(record.installed_path).expanduser()
        if _same_path(target, old_root) and _path_is_inside(source, target):
            return self._record_state(record)
        if not source.exists():
            raise BrokenVariantError(
                engine_id=record.engine_id,
                variant_id=record.variant_id,
                reason="installed folder is missing",
            )

        source_files = list(_iter_files(source))
        total = sum(file.stat().st_size for file in source_files)
        required = int(total * 1.1)
        validation = validate_model_folder(str(target), required_bytes=required)
        if not validation["ok"]:
            raise OSError(validation["error"] or "The target folder is not usable.")
        target = Path(validation["path"])

        destination = self.weights_dir(target, record.engine_id, record.variant_id)
        if source.is_file():
            destination = destination / source.name
        cache_svc = get_cache_temp_service()
        lease = cache_svc.acquire_staging_dir(
            target,
            f"move-{_safe_component(record.variant_id)}",
            deterministic=True,
            owner=record.variant_id,
            category="model_move",
        )
        staging_root = lease.path

        def _check_cancel() -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelled("Moving the model was cancelled.")

        try:
            reporter(0.05, "Copying model files")
            _check_cancel()
            if source.is_file():
                staged = staging_root / source.name
                shutil.copy2(source, staged)
                stage_root = staging_root
            else:
                _copy_tree_dereferenced(source, staging_root)
                staged = staging_root
                stage_root = staging_root
            reporter(0.55, "Verifying copied files")
            _check_cancel()

            expected = list(record.files)
            if not expected:
                expected = [
                    InstallFile(
                        path=str(file.relative_to(source)) if source.is_dir() else file.name,
                        size=file.stat().st_size,
                    )
                    for file in source_files
                ]
            for item in expected:
                copied = stage_root / item.path
                if not is_path_within(copied, stage_root):
                    raise RuntimeError(f"Unsafe file path in install record: {item.path!r}")
                if not copied.is_file():
                    raise RuntimeError(f"Copied file {item.path} is missing.")
                if item.size and copied.stat().st_size != item.size:
                    raise RuntimeError(f"Copied file {item.path} has the wrong size.")
                if item.sha256 and sha256_file(copied, cancel_event=cancel_event) != item.sha256:
                    raise RuntimeError(f"Copied file {item.path} failed its checksum.")
                _check_cancel()

            reporter(0.92, "Switching storage folder")
            atomic_swap_dir(staged, destination)

            new_record = replace(
                record,
                installed_path=str(destination.resolve()),
                folder_root=str(target),
                verified_at=self._clock(),
                size_on_disk=int(
                    record.size_on_disk
                    or sum(int(item.size or 0) for item in expected)
                ),
            )
            with self._lock:
                records = self._load_records()
                records[variant_id] = new_record
                self._known_roots.add(target)
                self._known_roots.add(old_root)
                self._write_records()
            self._invalidate_variant(variant_id)
            reporter(1.0, "Model moved")

            owned_roots = (old_root / "gguf", old_root / "weights")
            if any(_path_is_inside(source, root) for root in owned_roots):
                if source.is_dir():
                    shutil.rmtree(source, ignore_errors=True)
                else:
                    source.unlink(missing_ok=True)
            return self._record_state(new_record)
        finally:
            lease.release(cleanup=True)

    @staticmethod
    def _tree_size(path: Path) -> int:
        """Bytes that deleting ``path`` reclaims (0 when unreadable)."""
        try:
            root = Path(path).expanduser()
            if root.is_file():
                return int(root.stat().st_size)
            if not root.is_dir():
                return 0
            total = 0
            for child in root.rglob("*"):
                try:
                    if child.is_file():
                        total += int(child.stat().st_size)
                except OSError:
                    continue
            return total
        except OSError:
            return 0

    def _removal_roots(self, record: Optional[InstallRecord]) -> List[Path]:
        base: List[Path] = [self.models_dir]
        if record is not None:
            base.append(self._record_root(record))
        base.extend(self._known_roots)
        base.extend(self.folder_roots())
        result: List[Path] = []
        seen: set[str] = set()
        for root in base:
            try:
                key = str(root.expanduser().resolve())
            except OSError:
                key = str(root)
            if key in seen:
                continue
            seen.add(key)
            result.append(root.expanduser())
        return result

    @staticmethod
    def _unload_variant(record: InstallRecord) -> None:
        try:
            from abogen.application.engines.residency import get_residency_manager

            get_residency_manager().unload(
                engine_id=record.engine_id, variant_id=record.variant_id
            )
        except Exception:
            pass

    @staticmethod
    def _delete_install_tree(path: Path) -> Optional[str]:
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            elif path.exists() or path.is_symlink():
                path.unlink()
        except OSError as exc:
            return str(exc)
        return None

    def remove(self, variant_id: str) -> bool:
        """Remove Abogen's install record and owned GGUF files."""
        return bool(self.remove_variant(variant_id)["removed"])

    def remove_variant(self, variant_id: str) -> Dict[str, Any]:
        """Remove a variant and report what was actually freed."""
        report: Dict[str, Any] = {"removed": False, "freed_bytes": 0, "shared": False}
        record = self.get_record(variant_id)
        if record is None:
            return report
        path = Path(record.installed_path).expanduser()
        if record.installed_path.strip():
            roots = self._removal_roots(record)
            if not any(_path_is_inside(path, root) for root in roots):
                report["message"] = (
                    f"Could not remove {record.variant_id}: its files at {path} are "
                    "outside every allowed model storage folder. Move the model or "
                    "delete that folder manually."
                )
                return report
            if path.exists():
                self._unload_variant(record)
                freed = self._tree_size(path)
                error = self._delete_install_tree(path)
                if error:
                    report["message"] = f"Could not delete {path}: {error}"
                    return report
                report["freed_bytes"] = freed
            # Remove the empty parent variant folder if the install was a file.
            if path.parent.name == _safe_component(record.variant_id):
                try:
                    path.parent.rmdir()
                except OSError:
                    pass
        with self._lock:
            self._load_records().pop(variant_id, None)
            self._write_records()
        self._invalidate_variant(variant_id)
        report["removed"] = True
        return report

    def _emit(self, payload: Dict[str, Any]) -> None:
        if self._event_sink is not None:
            try:
                self._event_sink(payload)
            except Exception:
                pass


_STORE: Optional[ModelStore] = None
_STORE_LOCK = threading.Lock()


def get_model_store() -> ModelStore:
    """Return the process-wide model store."""
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            _STORE = ModelStore()
        return _STORE


def reset_model_store() -> None:
    """Reset the process-wide store (tests)."""
    global _STORE
    with _STORE_LOCK:
        _STORE = None


def invalidate_model_store_cache(*, reload_records: bool = False) -> None:
    """Invalidate the process-wide store cache after a storage config change."""
    with _STORE_LOCK:
        store = _STORE
    if store is not None:
        store.invalidate_cache(reload_records=reload_records)
