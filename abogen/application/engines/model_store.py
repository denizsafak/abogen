"""Verified local storage for engine weight variants.

The store is the only component allowed to download model weights. A variant is
``installed`` only when every required file exists at a recorded absolute path
and has the recorded size (and, when a full verification is requested, the
recorded SHA-256). Loading resolves the recorded path; it never receives a
Hugging Face repository id and never downloads.

Existing Hugging Face cache entries and legacy Supertonic/Kokoro layouts are
detected and recorded in place, so upgrades do not download weights twice and
the legacy PyQt app continues to find the same files.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

from abogen.domain.engine_manifest import (
    order_capabilities,
    EngineManifest,
    VariantManifest,
    get_engine,
    get_variant,
    iter_variants,
)
from abogen.domain.model_paths import (
    KOKORO_REPO_ID,
    find_cached_hf_file,
    find_cached_supertonic_dir,
    format_size_bytes,
    iter_hf_hub_cache_dirs,
    iter_supertonic_cache_dirs,
    load_configured_model_folders,
    resolve_active_model_folder,
    resolve_models_dir,
    resolve_supertonic_cache_dir,
    standard_hf_hub_cache_dirs,
    validate_model_folder,
)

INSTALL_STATE_NOT_INSTALLED = "not_installed"
INSTALL_STATE_DOWNLOADING = "downloading"
INSTALL_STATE_INSTALLED = "installed"
INSTALL_STATE_UPDATE_AVAILABLE = "update_available"
INSTALL_STATE_BROKEN = "broken"
INSTALL_STATE_UNAVAILABLE = "unavailable"

UNAVAILABLE_FOLDER_REASON = (
    "Storage folder is unavailable. Reconnect the drive to use this model."
)

# ``os.environ`` is process-global, so two concurrent downloads must not
# interleave their cache/temp overrides. Downloads hold this lock while the
# override context is active.
_DOWNLOAD_ENV_LOCK = threading.RLock()


class DownloadCancelled(RuntimeError):
    """Raised by the downloader when the user cancels an install."""


class VariantNotInstalledError(RuntimeError):
    """Raised when a feature needs weights that are not installed."""

    def __init__(
        self,
        *,
        engine_id: str,
        variant_id: str,
        capability: str = "",
        message: str = "",
    ) -> None:
        self.engine_id = engine_id
        self.variant_id = variant_id
        self.capability = capability
        super().__init__(
            message
            or (
                f"{variant_id} is required for {capability.replace('_', ' ') or 'this feature'} "
                "but is not installed. Install it from Models."
            )
        )


class BrokenVariantError(RuntimeError):
    """Raised when installed weights fail verification."""

    def __init__(self, *, engine_id: str, variant_id: str, reason: str) -> None:
        self.engine_id = engine_id
        self.variant_id = variant_id
        self.reason = reason
        super().__init__(
            f"{variant_id} is installed but its files are incomplete ({reason}). "
            "Reinstall this model from Models."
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
    files: List[InstallFile] = field(default_factory=list)
    revision: str = ""
    source: str = "huggingface"
    custom: bool = False
    custom_name: str = ""
    custom_capabilities: List[str] = field(default_factory=list)
    manifest_version: str = ""
    storage: str = "folder"
    legacy: bool = False
    repo_id: str = ""
    download_patterns: List[str] = field(default_factory=list)
    extra_repos: List[Dict[str, Any]] = field(default_factory=list)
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
        extra_repos = []
        for extra in raw.get("extra_repos") or []:
            if not isinstance(extra, dict) or not extra.get("repo_id"):
                continue
            extra_files = []
            for item in extra.get("files") or []:
                if isinstance(item, dict) and item.get("path"):
                    extra_files.append(
                        {
                            "path": str(item.get("path")),
                            "size": int(item.get("size") or 0),
                            "sha256": str(item.get("sha256") or ""),
                        }
                    )
            extra_repos.append(
                {
                    "repo_id": str(extra.get("repo_id")),
                    "path": str(extra.get("path") or ""),
                    "revision": str(extra.get("revision") or ""),
                    "files": extra_files,
                }
            )
        return cls(
            engine_id=str(raw.get("engine_id") or ""),
            variant_id=str(raw.get("variant_id") or ""),
            installed_path=str(raw.get("installed_path") or ""),
            installed_at=float(raw.get("installed_at") or 0.0),
            verified_at=float(raw.get("verified_at") or 0.0),
            files=files,
            revision=str(raw.get("revision") or ""),
            source=str(raw.get("source") or "huggingface"),
            custom=bool(raw.get("custom", False)),
            custom_name=str(raw.get("custom_name") or ""),
            custom_capabilities=list(raw.get("custom_capabilities") or []),
            manifest_version=str(raw.get("manifest_version") or ""),
            storage=str(raw.get("storage") or "folder"),
            legacy=bool(raw.get("legacy", False)),
            repo_id=str(raw.get("repo_id") or ""),
            download_patterns=list(raw.get("download_patterns") or []),
            extra_repos=extra_repos,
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
    custom: bool = False
    legacy: bool = False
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
            "custom": self.custom,
            "legacy": self.legacy,
            "storage_folder": self.storage_folder,
        }


def sha256_file(path: Path, *, cancel_event: Optional[threading.Event] = None) -> str:
    """Hash a file in streaming chunks; raise DownloadCancelled on cancel."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelled("Hashing cancelled.")
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _iter_files(path: Path) -> Iterable[Path]:
    if path.is_file():
        yield path
        return
    for child in sorted(path.rglob("*")):
        if child.is_file() and not child.name.endswith(".part"):
            yield child


def _path_is_inside(path: Path, root: Path) -> bool:
    try:
        resolved = path.resolve()
        base = root.resolve()
    except OSError:
        return False
    return resolved == base or resolved.is_relative_to(base)


def _safe_component(value: str) -> str:
    safe = "".join(ch for ch in str(value) if ch.isalnum() or ch in "_-")
    return safe or "model"


def _same_path(first: Path, second: Path) -> bool:
    try:
        return first.expanduser().resolve() == second.expanduser().resolve()
    except OSError:
        return str(first) == str(second)


def _mount_root_missing(path: Path) -> bool:
    """True when a missing install path lost its whole drive or mount point.

    Walking up to the nearest existing ancestor distinguishes "the drive was
    unplugged" from "one file inside the folder is missing": if only a shared
    mount parent (``/media``, ``/mnt``, a drive root) still exists, the whole
    storage folder is away.
    """
    probe = Path(path).expanduser()
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    if probe.exists():
        return False
    return str(probe) in {"/", "/media", "/mnt", "/run/media", "/Volumes"}


def _copy_tree_dereferenced(source: Path, destination: Path) -> None:
    """Copy a tree without keeping symlinks, so the copy is self-contained."""
    if destination.exists():
        shutil.rmtree(destination, ignore_errors=True)
    shutil.copytree(source, destination, symlinks=False)
    # copytree already follows links; this also repairs a platform that kept one.
    for child in sorted(destination.rglob("*")):
        if not child.is_symlink():
            continue
        real = child.resolve()
        child.unlink()
        if real.is_dir():
            shutil.copytree(real, child, symlinks=False)
        else:
            shutil.copy2(real, child)


#: Core weight files that must exist in a snapshot before it counts as an
#: install. A lone voice sample or an empty repository shell must never make a
#: model look installed again after the user removed it.
_MANIFEST_CORE_FILES: Dict[str, Tuple[str, ...]] = {
    KOKORO_REPO_ID: ("config.json", "kokoro-v1_0.pth"),
}


def _manifest_expected_files(variant: VariantManifest) -> Tuple[str, ...]:
    """Return manifest-declared filenames that an install must contain.

    ``download_patterns`` is the manifest allow-list; wildcard patterns cannot
    be checked as exact files and are skipped. A manifest may also expose an
    explicit ``files`` tuple.
    """
    declared = getattr(variant, "files", None) or variant.download_patterns or ()
    files: List[str] = []
    for item in declared:
        text = str(item or "").strip().replace("\\", "/")
        if not text or any(char in text for char in "*?["):
            continue
        parts = Path(text).parts
        if text.startswith("/") or ".." in parts:
            continue
        files.append(text)
    if files:
        return tuple(files)
    return _MANIFEST_CORE_FILES.get(variant.repo_id, ())


def _find_hf_snapshot(
    repo_id: str,
    revision: Optional[str],
    *,
    required_files: Iterable[str] = (),
) -> Optional[Path]:
    """Return an existing Hugging Face snapshot directory without network.

    A pinned revision is honored exactly: only ``snapshots/<revision>`` (and
    the matching ``refs/<revision>`` value for a branch or tag) is accepted.
    Falling back to an arbitrary snapshot would silently load different
    weights than the manifest requested, so the latest-snapshot fallback is
    used only when no revision is given.

    When ``required_files`` is non-empty, every listed file must exist in the
    snapshot. Without a manifest list, a snapshot must at least contain a
    top-level file outside ``voices/``; a single stray voice sample is not an
    installation.
    """
    required = tuple(str(item) for item in required_files if str(item or "").strip())
    pinned = str(revision or "").strip()
    for cache in iter_hf_hub_cache_dirs():
        repo_dir = cache / f"models--{repo_id.replace('/', '--')}"
        if not repo_dir.is_dir():
            continue
        snapshots = repo_dir / "snapshots"
        if not snapshots.is_dir():
            continue
        candidates: List[Path] = []
        if pinned:
            candidates.append(snapshots / pinned)
            ref = repo_dir / "refs" / pinned
            if ref.is_file():
                try:
                    resolved = ref.read_text(encoding="utf-8").strip()
                except OSError:
                    resolved = ""
                if resolved:
                    candidates.append(snapshots / resolved)
        else:
            ref = repo_dir / "refs" / "main"
            if ref.is_file():
                try:
                    resolved = ref.read_text(encoding="utf-8").strip()
                except OSError:
                    resolved = ""
                if resolved:
                    candidates.append(snapshots / resolved)
            candidates.extend(
                sorted((p for p in snapshots.iterdir() if p.is_dir()), reverse=True)
            )
        for candidate in candidates:
            try:
                if not candidate.is_dir():
                    continue
                if required:
                    if not all((candidate / name).is_file() for name in required):
                        continue
                    return candidate
                # Refuse empty snapshot shells that Hugging Face leaves behind,
                # and repositories that only hold a voice sample directory.
                if any(
                    child.is_file()
                    for child in candidate.iterdir()
                    if child.name != "voices"
                ):
                    return candidate
            except OSError:
                continue
    return None


class ModelStore:
    """Install, verify, remove and resolve local variants.

    Args:
        models_dir: Root models folder (shared with legacy PyQt).
        downloader: Optional injection used by tests. Signature:
            ``(repo_id, revision, patterns, token, cache_dir, progress, cancel)
            -> Path``.
        event_sink: Optional callable receiving progress dictionaries.
        hash_on_install: Compute full SHA-256 for every file during install.
    """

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

    # -- paths ---------------------------------------------------------

    @property
    def models_dir(self) -> Path:
        return self._models_dir if self._models_dir is not None else resolve_models_dir()

    @property
    def store_dir(self) -> Path:
        return self.models_dir / "abogen"

    @property
    def record_path(self) -> Path:
        return self.store_dir / "installs.json"

    def folder_roots(self) -> List[Path]:
        """Return every storage folder that may hold install records.

        The primary (legacy) folder comes first, then the active folder, then
        every configured folder. Records found in any of them are scanned, so
        an install is never downloaded twice just because it lives on another
        drive.
        """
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
                key = str(Path(root).expanduser().resolve())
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

    def variant_dir(self, engine_id: str, variant_id: str) -> Path:
        """Canonical app-owned directory for weights not hosted on HF."""
        return (
            self.store_dir
            / "models"
            / _safe_component(engine_id)
            / _safe_component(variant_id)
        )

    def weights_dir(self, folder: Path, engine_id: str, variant_id: str) -> Path:
        """Destination for a verified install inside a storage folder."""
        return (
            Path(folder).expanduser()
            / "weights"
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
            # A corrupt index must not hide installs; fall back to filesystem
            # discovery and rewrite it on the next install.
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
                    # Primary folder wins when the same variant appears twice.
                    records.setdefault(record.variant_id, record)
            self._records = records
            return records

    def _write_record_file(self, root: Path, records: List[InstallRecord]) -> None:
        root = Path(root).expanduser()
        if not root.exists() and not _same_path(root, self.models_dir):
            # Never recreate an unplugged drive with an empty index.
            return
        store_dir = root / "abogen"
        store_dir.mkdir(parents=True, exist_ok=True)
        path = store_dir / "installs.json"
        payload = {
            "version": 1,
            "updated_at": self._clock(),
            "installs": [record.to_dict() for record in records],
        }
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def _write_records(self) -> None:
        with self._lock:
            records = self._load_records()
            groups: Dict[str, Tuple[Path, List[InstallRecord]]] = {}
            for record in records.values():
                root = self._record_root(record)
                try:
                    key = str(root.expanduser().resolve())
                except OSError:
                    key = str(root)
                groups.setdefault(key, (root, []))[1].append(record)
            roots = {Path(root).expanduser() for root in self._known_roots}
            roots.add(self.models_dir)
            for root in roots:
                try:
                    key = str(Path(root).expanduser().resolve())
                except OSError:
                    key = str(root)
                if _same_path(root, self.models_dir):
                    # The primary folder keeps a mirror of every record, so a
                    # record for an unplugged drive is still known after a
                    # restart and reports "unavailable" instead of vanishing.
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
            # Legacy record created from an existing cache without a file list.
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
        for extra in record.extra_repos:
            extra_root = Path(str(extra.get("path") or "")).expanduser()
            if not extra_root.exists():
                return False, f"missing support repository {extra.get('repo_id') or extra_root}"
            for item in extra.get("files") or []:
                if not isinstance(item, dict) or not item.get("path"):
                    continue
                target = extra_root / str(item["path"])
                if not target.is_file():
                    return False, f"missing file {item['path']} in {extra.get('repo_id')}"
                if item.get("size") and target.stat().st_size != int(item["size"]):
                    return False, f"size mismatch for {item['path']} in {extra.get('repo_id')}"
                if full_hash and item.get("sha256"):
                    try:
                        if sha256_file(target) != str(item["sha256"]):
                            return False, (
                                f"checksum mismatch for {item['path']} in "
                                f"{extra.get('repo_id')}"
                            )
                    except OSError as exc:
                        return False, f"cannot hash {item['path']}: {exc}"
        return True, ""

    def _record_folder_unavailable(self, record: InstallRecord) -> bool:
        """True when the record's whole storage folder or mount is away.

        The record is deliberately kept and the variant is reported as
        ``unavailable`` instead of ``broken`` or ``not_installed``, so
        reconnecting the drive restores the verified install untouched.
        """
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

    def _record_state(self, record: InstallRecord) -> VariantState:
        folder = str(self._record_root(record))
        if record.source == "huggingface" and not record.installed_path:
            return VariantState(
                engine_id=record.engine_id,
                variant_id=record.variant_id,
                state=INSTALL_STATE_NOT_INSTALLED,
                installed=False,
                custom=record.custom,
                legacy=record.legacy,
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
                custom=record.custom,
                legacy=record.legacy,
                storage_folder=folder,
            )
        ok, reason = self._verify_record(record)
        size = 0
        try:
            for file in _iter_files(Path(record.installed_path)):
                size += file.stat().st_size
        except OSError:
            pass
        pair = get_variant(record.variant_id)
        if pair is not None:
            engine, variant = pair
            if record.manifest_version and record.manifest_version != engine.version:
                return VariantState(
                    engine_id=record.engine_id,
                    variant_id=record.variant_id,
                    state=INSTALL_STATE_UPDATE_AVAILABLE,
                    installed=True,
                    installed_path=record.installed_path,
                    size_on_disk=size,
                    installed_at=record.installed_at,
                    verified_at=record.verified_at,
                    custom=record.custom,
                    legacy=record.legacy,
                    storage_folder=folder,
                )
        if not ok:
            return VariantState(
                engine_id=record.engine_id,
                variant_id=record.variant_id,
                state=INSTALL_STATE_BROKEN,
                installed=False,
                broken_reason=reason,
                installed_path=record.installed_path,
                size_on_disk=size,
                installed_at=record.installed_at,
                verified_at=record.verified_at,
                custom=record.custom,
                legacy=record.legacy,
                storage_folder=folder,
            )
        return VariantState(
            engine_id=record.engine_id,
            variant_id=record.variant_id,
            state=INSTALL_STATE_INSTALLED,
            installed=True,
            installed_path=record.installed_path,
            size_on_disk=size,
            installed_at=record.installed_at,
            verified_at=record.verified_at,
            custom=record.custom,
            legacy=record.legacy,
            storage_folder=folder,
        )

    def detect_existing(self, engine: EngineManifest, variant: VariantManifest) -> Optional[Path]:
        """Find weights already present in a legacy cache without downloading."""
        if variant.source == "supertonic":
            return find_cached_supertonic_dir()
        if not variant.repo_id:
            return None
        if variant.storage == "file":
            cached = find_cached_hf_file(variant.repo_id, variant.download_patterns[0] if variant.download_patterns else "", revision=variant.revision)
            if cached is not None and cached.is_file():
                return cached
            return None
        snapshot = _find_hf_snapshot(
            variant.repo_id,
            variant.revision,
            required_files=_manifest_expected_files(variant),
        )
        if snapshot is not None:
            return snapshot
        # Legacy Supertonic installations can live outside the HF cache.
        if engine.id == "supertonic":
            return find_cached_supertonic_dir()
        return None

    def state_for_record(self, record: InstallRecord) -> VariantState:
        """Return the verified state of an already recorded install."""
        return self._record_state(record)

    def state_for(self, engine: EngineManifest, variant: VariantManifest) -> VariantState:
        record = self.get_record(variant.id)
        if record is not None:
            return self._record_state(record)
        existing = self.detect_existing(engine, variant)
        if existing is not None:
            # Migrate state in place: record the existing directory but never
            # move or copy the user's files. Hash lazily on the next verify.
            self._record_legacy(engine, variant, existing)
            migrated = self.get_record(variant.id)
            if migrated is not None:
                return self._record_state(migrated)
        return VariantState(
            engine_id=engine.id,
            variant_id=variant.id,
            state=INSTALL_STATE_NOT_INSTALLED,
            installed=False,
        )

    def _record_legacy(
        self,
        engine: EngineManifest,
        variant: VariantManifest,
        path: Path,
    ) -> InstallRecord:
        files: List[InstallFile] = []
        try:
            for file in _iter_files(path):
                rel = str(file.relative_to(path)) if path.is_dir() else file.name
                files.append(InstallFile(path=rel, size=file.stat().st_size, sha256=""))
        except OSError:
            files = []
        now = self._clock()
        record = InstallRecord(
            engine_id=engine.id,
            variant_id=variant.id,
            installed_path=str(path.resolve()),
            installed_at=now,
            verified_at=now,
            files=files,
            revision=variant.revision or "",
            source=variant.source,
            manifest_version=engine.version,
            storage=variant.storage,
            legacy=True,
            folder_root=str(self.models_dir),
        )
        with self._lock:
            self._load_records()[variant.id] = record
            self._write_records()
        return record

    def verify(self, variant_id: str, *, full_hash: bool = True) -> VariantState:
        """Re-run verification and update the record timestamp."""
        pair = get_variant(variant_id)
        if pair is None:
            record = self.get_record(variant_id)
            if record is None:
                raise KeyError(f"Unknown variant: {variant_id}")
            return self._record_state(record)
        engine, variant = pair
        record = self.get_record(variant_id)
        if record is None:
            return self.state_for(engine, variant)
        ok, reason = self._verify_record(record, full_hash=full_hash)
        if ok:
            record.verified_at = self._clock()
            self._write_records()
        return self._record_state(record)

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
        record = self.get_record(variant_id)
        if record is None:
            existing = self.detect_existing(engine, variant)
            if existing is not None:
                record = self._record_legacy(engine, variant, existing)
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
        return path

    # -- download ------------------------------------------------------

    def _default_downloader(
        self,
        repo_id: str,
        revision: Optional[str],
        patterns: Tuple[str, ...],
        token: Optional[str],
        cache_dir: Path,
        progress: Callable[[float, str], None],
        cancel_event: Optional[threading.Event],
        *,
        local_dir: Optional[Path] = None,
    ) -> Path:
        import inspect

        from huggingface_hub import snapshot_download

        # huggingface_hub hands this class to tqdm.contrib.concurrent, which
        # calls class-level helpers such as get_lock(); a duck-typed stand-in
        # fails there with "type object '_ProgressBar' has no attribute
        # 'get_lock'". Subclass the real bar instead, hide its terminal
        # output, and report progress through the activity callback.
        from tqdm.auto import tqdm as _tqdm

        class _ProgressBar(_tqdm):  # type: ignore[misc,valid-type]
            """tqdm bar that reports progress and supports cancellation."""

            def __init__(self, *args: Any, **kwargs: Any) -> None:
                kwargs.setdefault("disable", True)
                super().__init__(*args, **kwargs)
                self._last_report = 0.0

            def update(self, n: int = 1) -> None:  # type: ignore[override]
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelled("Download cancelled by the user.")
                super().update(n)
                now = time.monotonic()
                if now - self._last_report < 0.35:
                    return
                self._last_report = now
                total = int(self.total or 0)
                ratio = (self.n / total) if total > 0 else 0.0
                progress(
                    min(0.99, max(0.0, ratio)),
                    f"Downloading {repo_id}",
                )

        kwargs: Dict[str, Any] = {
            "repo_id": repo_id,
            "cache_dir": str(cache_dir),
            "tqdm_class": _ProgressBar,
        }
        if revision:
            kwargs["revision"] = revision
        if token:
            kwargs["token"] = token
        if patterns:
            kwargs["allow_patterns"] = list(patterns)
        if local_dir is not None:
            kwargs["local_dir"] = str(local_dir)
            try:
                parameters = inspect.signature(snapshot_download).parameters
            except (TypeError, ValueError):
                parameters = {}
            if "local_dir_use_symlinks" in parameters:
                kwargs["local_dir_use_symlinks"] = False
        return Path(snapshot_download(**kwargs))

    def _download_extra_repos(
        self,
        *,
        name: str,
        repo_ids: Tuple[str, ...],
        primary_repo_id: str,
        downloader: Callable[..., Path],
        cache_dir: Path,
        token: Optional[str],
        reporter: Callable[[float, str], None],
        cancel_event: Optional[threading.Event],
    ) -> List[Dict[str, Any]]:
        """Download and verify support repositories next to the main weights.

        Some engines split code and weights across repositories (a tokenizer,
        an audio codec, a helper checkpoint). They must land in the same Hugging
        Face cache during the online install so no engine fetches anything at
        load time. Each entry records its repository, snapshot path, revision
        and verified files.
        """
        records: List[Dict[str, Any]] = []
        for repo in repo_ids:
            repo_id = str(repo or "").strip()
            if not repo_id or repo_id == primary_repo_id:
                continue
            if any(str(item.get("repo_id")) == repo_id for item in records):
                continue
            reporter(0.06, f"Downloading {name} support files ({repo_id})")
            try:
                extra_path = Path(
                    downloader(
                        repo_id,
                        None,
                        (),
                        token,
                        cache_dir,
                        reporter,
                        cancel_event,
                    )
                )
            except DownloadCancelled:
                raise
            except Exception as exc:
                raise RuntimeError(
                    f"Could not download the support repository {repo_id} for "
                    f"{name}: {exc}"
                ) from exc
            if not extra_path.exists():
                raise RuntimeError(
                    f"Download of the support repository {repo_id} for {name} "
                    "produced no files."
                )
            extra_files = self._collect_files(
                extra_path,
                f"{name} ({repo_id})",
                progress=reporter,
                cancel_event=cancel_event,
            )
            records.append(
                {
                    "repo_id": repo_id,
                    "path": str(extra_path.resolve()),
                    "revision": "",
                    "files": [asdict(item) for item in extra_files],
                }
            )
        return records

    @contextmanager
    def _download_env(self, folder: Optional[Path]) -> Iterator[None]:
        """Point caches and temp files at a storage folder during a download.

        The change touches process-global environment variables, so the lock is
        held for the whole download: a second thread cannot restore its own
        values over this one and leave the first download writing elsewhere.
        """
        if folder is None:
            yield
            return
        tmp = Path(folder).expanduser() / "tmp"
        try:
            tmp.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        values = {
            "HF_HOME": str(Path(folder).expanduser() / "huggingface"),
            "HF_HUB_CACHE": str(Path(folder).expanduser() / "huggingface" / "hub"),
            "HF_HUB_DISABLE_SYMLINKS": "1",
            "UV_CACHE_DIR": str(tmp),
            "PIP_CACHE_DIR": str(tmp),
            "TMPDIR": str(tmp),
            "TEMP": str(tmp),
            "TMP": str(tmp),
        }
        with _DOWNLOAD_ENV_LOCK:
            saved: Dict[str, Optional[str]] = {key: os.environ.get(key) for key in values}
            os.environ.update(values)
            try:
                yield
            finally:
                for key, previous in saved.items():
                    if previous is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = previous

    def _place_download(
        self,
        downloaded: Path,
        folder: Path,
        engine_id: str,
        variant_id: str,
    ) -> Path:
        """Copy a download into ``<folder>/weights`` without symlinks.

        Hugging Face snapshots are trees of symlinks into ``blobs``. A storage
        folder that may be on a removable drive must be self-contained, so the
        files are copied (links dereferenced) before the install record is
        written.
        """
        source = Path(downloaded).expanduser()
        destination = self.weights_dir(folder, engine_id, variant_id)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.is_file():
            if destination.exists():
                shutil.rmtree(destination, ignore_errors=True)
            destination.mkdir(parents=True, exist_ok=True)
            final = destination / source.name
            shutil.copy2(source, final)
            return final
        _copy_tree_dereferenced(source, destination)
        return destination

    def install(
        self,
        variant_id: str,
        *,
        progress: Optional[Callable[[float, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        token: Optional[str] = None,
        target_folder: Optional[Path] = None,
    ) -> VariantState:
        """Download, verify and record a variant. Raises on cancel or failure."""
        pair = get_variant(variant_id)
        if pair is None:
            record = self.get_record(variant_id)
            if record is None:
                raise KeyError(f"Unknown variant: {variant_id}")
            # A registered custom variant resolves through its own record.
            return self._reinstall_custom(
                record,
                progress=progress,
                cancel_event=cancel_event,
                target_folder=target_folder,
            )
        engine, variant = pair
        if variant.source == "local":
            raise ValueError("Local weights are already installed by path.")
        if variant.source == "supertonic":
            return self._install_supertonic(
                engine,
                variant,
                progress=progress,
                cancel_event=cancel_event,
                target_folder=target_folder,
            )
        return self._install_hf(
            engine_id=engine.id,
            variant_id=variant.id,
            name=variant.name,
            repo_id=variant.repo_id,
            revision=variant.revision,
            patterns=variant.download_patterns,
            storage=variant.storage,
            source=variant.source,
            size_bytes=variant.size_bytes,
            manifest_version=engine.version,
            progress=progress,
            cancel_event=cancel_event,
            token=token,
            extra_repos=variant.extra_repos,
            target_folder=target_folder,
        )

    def _install_hf(
        self,
        *,
        engine_id: str,
        variant_id: str,
        name: str,
        repo_id: str,
        revision: Optional[str],
        patterns: Tuple[str, ...],
        storage: str,
        source: str,
        size_bytes: int,
        manifest_version: str,
        progress: Optional[Callable[[float, str], None]],
        cancel_event: Optional[threading.Event],
        token: Optional[str],
        extra_repos: Tuple[str, ...] = (),
        target_folder: Optional[Path] = None,
    ) -> VariantState:
        """Shared Hugging Face download and verification path."""
        if not repo_id:
            raise ValueError(f"{name} has no download source configured.")
        # The manifest is authoritative for the file allow-list: a variant that
        # declares download patterns must never pull the whole repository.
        pair = get_variant(variant_id)
        if pair is not None and pair[1].download_patterns:
            patterns = tuple(pair[1].download_patterns)
        total = max(1, int(size_bytes))
        reporter = progress or (lambda ratio, message: None)
        reporter(0.01, f"Preparing {name}")

        folder = (
            Path(target_folder).expanduser().resolve()
            if target_folder is not None
            else Path(self.models_dir).expanduser()
        )
        needed = int(total * 1.15)
        validation = validate_model_folder(str(folder), required_bytes=needed)
        if not validation["ok"]:
            raise OSError(
                validation["error"]
                or f"Not enough disk space for {name} in {folder}."
            )
        folder = Path(validation["path"])

        downloader = self._downloader or self._default_downloader
        # Always keep downloads inside the selected storage folder. Resolving
        # the cache from ``HF_HUB_CACHE`` here would point an install at
        # ``~/.config/abogen`` or ``~/.cache/huggingface`` whenever the folder
        # changed after ``huggingface_hub`` was imported.
        cache_dir = folder / "huggingface" / "hub"
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        staging = (
            folder
            / "tmp"
            / f".download-{_safe_component(variant_id)}-{uuid.uuid4().hex[:8]}"
        )
        reporter(0.03, "Starting download")
        try:
            with self._download_env(folder):
                if self._downloader is None and target_folder is not None:
                    downloaded = Path(
                        self._default_downloader(
                            repo_id,
                            revision,
                            tuple(patterns or ()),
                            token,
                            cache_dir,
                            reporter,
                            cancel_event,
                            local_dir=staging,
                        )
                    )
                else:
                    downloaded = Path(
                        downloader(
                            repo_id,
                            revision,
                            tuple(patterns or ()),
                            token,
                            cache_dir,
                            reporter,
                            cancel_event,
                        )
                    )
        except DownloadCancelled:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        except Exception as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise RuntimeError(f"Could not download {name}: {exc}") from exc

        if not downloaded.exists():
            shutil.rmtree(staging, ignore_errors=True)
            raise RuntimeError(f"Download of {name} produced no files.")

        extra_records = self._download_extra_repos(
            name=name,
            repo_ids=extra_repos,
            primary_repo_id=repo_id,
            downloader=downloader,
            cache_dir=cache_dir,
            token=token,
            reporter=reporter,
            cancel_event=cancel_event,
        )

        folder_root = ""
        if target_folder is not None:
            reporter(0.88, f"Copying {name} into {folder}")
            downloaded = self._place_download(
                downloaded, folder, engine_id, variant_id
            )
            shutil.rmtree(staging, ignore_errors=True)
            folder_root = str(folder)

        # Single-file variants (community GGUF quantizations) are recorded with
        # their file as the root so loading can pass the exact file path.
        files = self._collect_files(
            downloaded,
            name,
            progress=reporter,
            cancel_event=cancel_event,
        )
        record = InstallRecord(
            engine_id=engine_id,
            variant_id=variant_id,
            installed_path=str(downloaded.resolve()),
            installed_at=self._clock(),
            verified_at=self._clock(),
            files=files,
            revision=revision or "",
            source=source,
            manifest_version=manifest_version,
            storage=storage,
            repo_id=repo_id,
            download_patterns=list(patterns or ()),
            extra_repos=extra_records,
            folder_root=folder_root,
        )
        with self._lock:
            self._load_records()[variant_id] = record
            self._known_roots.add(Path(folder))
            self._write_records()
        reporter(1.0, f"{name} is installed")
        self._emit(
            {
                "engine_id": engine_id,
                "variant_id": variant_id,
                "message": f"{name} is installed",
                "progress": 1.0,
            }
        )
        return self._record_state(record)

    def _install_supertonic(
        self,
        engine: EngineManifest,
        variant: VariantManifest,
        *,
        progress: Optional[Callable[[float, str], None]],
        cancel_event: Optional[threading.Event],
        target_folder: Optional[Path] = None,
    ) -> VariantState:
        """Install Supertonic weights as a plain Hugging Face snapshot.

        The Supertonic SDK reads a model directory with the same layout as the
        pinned repository, so this stays independent of the SDK being present
        in the host environment and works with Hugging Face tokens.
        """
        return self._install_hf(
            engine_id=engine.id,
            variant_id=variant.id,
            name=variant.name,
            repo_id=variant.repo_id,
            revision=variant.revision,
            patterns=variant.download_patterns,
            storage=variant.storage,
            source=variant.source,
            size_bytes=variant.size_bytes,
            manifest_version=engine.version,
            progress=progress,
            cancel_event=cancel_event,
            token=None,
            target_folder=target_folder,
        )

    def install_hf_for(
        self,
        engine: EngineManifest,
        variant: VariantManifest,
        *,
        progress: Optional[Callable[[float, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        token: Optional[str] = None,
        target_folder: Optional[Path] = None,
    ) -> VariantState:
        """Install the Hugging Face snapshot of a variant regardless of source."""
        return self.install(
            variant.id,
            progress=progress,
            cancel_event=cancel_event,
            token=token,
            target_folder=target_folder,
        )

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

    def _reinstall_custom(
        self,
        record: InstallRecord,
        *,
        progress: Optional[Callable[[float, str], None]],
        cancel_event: Optional[threading.Event],
        target_folder: Optional[Path] = None,
    ) -> VariantState:
        if record.source == "local":
            path = Path(record.installed_path)
            if not path.exists():
                raise BrokenVariantError(
                    engine_id=record.engine_id,
                    variant_id=record.variant_id,
                    reason="local weights were moved or deleted",
                )
            return self._record_state(record)
        pair = get_variant(record.variant_id)
        size = pair[1].size_bytes if pair is not None else 0
        engine = get_engine(record.engine_id)
        return self._install_hf(
            engine_id=record.engine_id,
            variant_id=record.variant_id,
            name=record.custom_name or record.variant_id,
            repo_id=record.repo_id,
            revision=record.revision or None,
            patterns=tuple(record.download_patterns),
            storage=record.storage,
            source=record.source,
            size_bytes=size,
            manifest_version=engine.version if engine is not None else record.manifest_version,
            progress=progress,
            cancel_event=cancel_event,
            token=None,
            target_folder=target_folder,
        )

    def move_variant(
        self,
        variant_id: str,
        target_folder: Path,
        *,
        progress: Optional[Callable[[float, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> VariantState:
        """Move a verified install to another storage folder safely.

        The files are copied to ``<target>/tmp/.move-<id>``, every recorded
        size and checksum is verified there, and only then is the directory
        placed in ``<target>/weights`` and recorded. The old record and the old
        app-owned copy are removed last. A cancel or failure only removes the
        staging copy; the original install is never touched.
        """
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
        staging_root = target / "tmp" / f".move-{_safe_component(record.variant_id)}"
        staging_root.parent.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(staging_root, ignore_errors=True)

        def _check_cancel() -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelled("Moving the model was cancelled.")

        try:
            reporter(0.05, "Copying model files")
            _check_cancel()
            if source.is_file():
                staging_root.mkdir(parents=True, exist_ok=True)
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
                if not copied.is_file():
                    raise RuntimeError(f"Copied file {item.path} is missing.")
                if item.size and copied.stat().st_size != item.size:
                    raise RuntimeError(f"Copied file {item.path} has the wrong size.")
                if item.sha256 and sha256_file(copied, cancel_event=cancel_event) != item.sha256:
                    raise RuntimeError(f"Copied file {item.path} failed its checksum.")
                _check_cancel()

            reporter(0.92, "Switching storage folder")
            if destination.exists():
                if destination.is_dir():
                    shutil.rmtree(destination)
                else:
                    destination.unlink()
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged, destination)

            new_record = replace(
                record,
                installed_path=str(destination.resolve()),
                folder_root=str(target),
                verified_at=self._clock(),
                legacy=False,
            )
            with self._lock:
                records = self._load_records()
                records[variant_id] = new_record
                self._known_roots.add(target)
                self._known_roots.add(old_root)
                self._write_records()
            reporter(1.0, "Model moved")

            # Old copy is removed only after the new record is verified.
            if record.source != "local":
                owned_roots = (
                    old_root / "abogen",
                    old_root / "weights",
                )
                if any(_path_is_inside(source, root) for root in owned_roots):
                    if source.is_dir():
                        shutil.rmtree(source, ignore_errors=True)
                    else:
                        source.unlink(missing_ok=True)
            shutil.rmtree(staging_root, ignore_errors=True)
            return self._record_state(new_record)
        except DownloadCancelled:
            shutil.rmtree(staging_root, ignore_errors=True)
            raise
        except Exception:
            shutil.rmtree(staging_root, ignore_errors=True)
            raise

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

    @staticmethod
    def _snapshot_repo_root(path: Path) -> Path:
        """Return the repository folder that owns a snapshot or weights path."""
        root = Path(path).expanduser()
        if "snapshots" in root.parts:
            while root.name != "snapshots" and root.parent != root:
                root = root.parent
            return root.parent
        return root

    def _repo_is_shared(self, repo_root: Path, *, exclude_variant_id: str) -> bool:
        """True when another record still points inside ``repo_root``."""
        for other in self._load_records().values():
            if other.variant_id == exclude_variant_id:
                continue
            candidates = [str(other.installed_path or "").strip()]
            candidates.extend(
                str(item.get("path") or "").strip() for item in other.extra_repos
            )
            for candidate in candidates:
                if candidate and _path_is_inside(Path(candidate), repo_root):
                    return True
        return False

    def _removal_roots(self, record: Optional[InstallRecord]) -> List[Path]:
        """Return every folder removal is allowed to delete from.

        A record can point at the storage folder's ``huggingface/hub`` cache,
        at an app-owned ``weights`` folder, or at a cache recorded by an older
        release (including the standard Hugging Face home). Legacy records also
        allow the standard Hub caches so a migrated install can actually be
        deleted instead of resurrecting on the next catalogue refresh.
        """
        base: List[Path] = [self.models_dir]
        if record is not None:
            base.append(self._record_root(record))
        base.extend(self._known_roots)
        expanded: List[Path] = []
        for root in base:
            expanded.append(Path(root).expanduser())
            expanded.append(Path(root).expanduser() / "huggingface" / "hub")
        if record is None or record.legacy:
            expanded.extend(iter_hf_hub_cache_dirs())
            expanded.extend(standard_hf_hub_cache_dirs())
        if record is not None and (
            record.source == "supertonic" or record.engine_id == "supertonic"
        ):
            expanded.extend(iter_supertonic_cache_dirs())
        result: List[Path] = []
        seen: set[str] = set()
        for root in expanded:
            try:
                key = str(root.resolve())
            except OSError:
                key = str(root)
            if key in seen:
                continue
            seen.add(key)
            result.append(root)
        return result

    @staticmethod
    def _unload_variant_worker(record: InstallRecord) -> None:
        """Release a resident worker so its mapped weight files can be deleted.

        Best effort only: a missing residency manager or a worker that never
        loaded these weights must not block removal.
        """
        try:
            from abogen.application.engines.residency import get_residency_manager

            get_residency_manager().unload(
                engine_id=record.engine_id, variant_id=record.variant_id
            )
        except Exception:
            pass

    @staticmethod
    def _delete_install_tree(path: Path) -> Optional[str]:
        """Delete a file or directory tree, returning an error message on failure."""
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            elif path.exists() or path.is_symlink():
                path.unlink()
        except OSError as exc:
            return str(exc)
        return None

    def remove(self, variant_id: str) -> bool:
        """Remove Abogen's install record and app-owned files.

        Files inside the shared Hugging Face cache are deleted only when no
        other recorded variant uses the same repository. Legacy Supertonic cache
        directories are also removed when owned by a Supertonic variant. Local
        user folders are never deleted, only unregistered.
        """
        return bool(self.remove_variant(variant_id)["removed"])

    def remove_variant(self, variant_id: str) -> Dict[str, Any]:
        """Remove a variant and report what was actually freed.

        Returns:
            ``{"removed": bool, "freed_bytes": int, "shared": bool}``. When two
            variants share one snapshot repository, ``shared`` is True and no
            files are deleted: the sibling variant must keep working. When the
            files cannot be deleted because they sit outside every allowed
            storage root, ``removed`` is False with a ``message`` and the
            record is kept, so the model is never silently resurrected.
        """
        report: Dict[str, Any] = {"removed": False, "freed_bytes": 0, "shared": False}
        record = self.get_record(variant_id)
        pair = get_variant(variant_id)
        if record is None:
            if pair is None:
                return report
            engine, variant = pair
            existing = self.detect_existing(engine, variant)
            if existing is None or variant.source == "local":
                return report
            roots = self._removal_roots(None)
            if not any(_path_is_inside(existing, root) for root in roots):
                report["message"] = (
                    f"Could not remove {variant_id}: its files are outside the "
                    "configured model storage folder."
                )
                return report
            repo_root = self._snapshot_repo_root(existing)
            report["shared"] = self._repo_is_shared(
                repo_root, exclude_variant_id=variant_id
            )
            if not report["shared"]:
                try:
                    from abogen.application.engines.residency import (
                        get_residency_manager,
                    )

                    get_residency_manager().unload(
                        engine_id=engine.id, variant_id=variant_id
                    )
                except Exception:
                    pass
                report["freed_bytes"] = self._tree_size(repo_root)
                error = self._delete_install_tree(repo_root)
                if error:
                    report["freed_bytes"] = 0
                    report["message"] = (
                        f"Could not delete {repo_root}: {error}"
                    )
                    return report
            report["removed"] = True
            return report

        if not record.installed_path.strip():
            # Registered but never downloaded: only the registration is removed.
            with self._lock:
                self._load_records().pop(variant_id, None)
                self._write_records()
            report["removed"] = True
            return report
        path = Path(record.installed_path).expanduser()
        roots = self._removal_roots(record)
        if record.source == "local":
            with self._lock:
                self._load_records().pop(variant_id, None)
                self._write_records()
            report["removed"] = True
            return report

        repo_root = self._snapshot_repo_root(path)
        shared = self._repo_is_shared(repo_root, exclude_variant_id=variant_id)
        report["shared"] = shared
        if not shared and repo_root.exists():
            # Never touch files inside a snapshot another variant uses.
            if not any(_path_is_inside(path, root) for root in roots):
                report["message"] = (
                    f"Could not remove {record.variant_id}: its files at "
                    f"{repo_root} are outside every allowed model storage "
                    "folder. Move the model or delete that folder manually."
                )
                return report
            # A resident worker maps these files; release it before deleting so
            # Windows and Linux handles do not block the removal.
            self._unload_variant_worker(record)
            freed = self._tree_size(repo_root)
            error = self._delete_install_tree(repo_root)
            if error:
                report["message"] = f"Could not delete {repo_root}: {error}"
                return report
            report["freed_bytes"] = freed
        # Support repositories are only deleted when nothing else uses them.
        for extra in record.extra_repos:
            extra_path = Path(str(extra.get("path") or "")).expanduser()
            if not str(extra.get("path") or "").strip():
                continue
            if not extra_path.exists() or not any(
                _path_is_inside(extra_path, root) for root in roots
            ):
                continue
            extra_root = self._snapshot_repo_root(extra_path)
            if not extra_root.is_dir():
                continue
            extra_shared = any(
                other.variant_id != variant_id
                and (
                    (
                        str(other.installed_path or "").strip()
                        and _path_is_inside(Path(other.installed_path), extra_root)
                    )
                    or any(
                        str(item.get("path") or "").strip()
                        and _path_is_inside(Path(str(item.get("path"))), extra_root)
                        for item in other.extra_repos
                    )
                )
                for other in self._load_records().values()
            )
            if extra_shared:
                report["shared"] = True
                continue
            report["freed_bytes"] += self._tree_size(extra_root)
            shutil.rmtree(extra_root, ignore_errors=True)
        with self._lock:
            self._load_records().pop(variant_id, None)
            self._write_records()
        report["removed"] = True
        return report

    def register_custom(
        self,
        *,
        engine_id: str,
        variant_id: str,
        name: str,
        source: str,
        local_path: str = "",
        repo_id: str = "",
        capabilities: Iterable[str] = (),
        size_bytes: int = 0,
        revision: str = "",
        download_patterns: Iterable[str] = (),
    ) -> InstallRecord:
        """Register a user-selected local folder/file or HF repo as a variant."""
        engine = get_engine(engine_id)
        if engine is None:
            raise ValueError(f"Unknown engine: {engine_id}")
        if source not in {"local", "huggingface"}:
            raise ValueError("Custom weights must be a local folder or a Hugging Face repository.")
        if source == "local":
            path = Path(local_path).expanduser()
            if not path.exists():
                raise ValueError("The selected local weights path does not exist.")
            if path.is_file():
                if path.stat().st_size <= 0:
                    raise ValueError("The selected weights file is empty.")
                files = [InstallFile(path=path.name, size=path.stat().st_size, sha256=sha256_file(path))]
            else:
                files = []
                total = 0
                for child in _iter_files(path):
                    size = child.stat().st_size
                    total += size
                    files.append(
                        InstallFile(
                            path=str(child.relative_to(path)),
                            size=size,
                            sha256="",
                        )
                    )
                if not files:
                    raise ValueError("The selected folder contains no weight files.")
                size_bytes = total
            installed_path = str(path.resolve())
        else:
            installed_path = ""
            files = []
            if not repo_id.strip():
                raise ValueError("A Hugging Face repository id is required.")
        now = self._clock()
        record = InstallRecord(
            engine_id=engine.id,
            variant_id=variant_id,
            installed_path=installed_path,
            installed_at=now,
            verified_at=now if source == "local" else 0.0,
            files=files,
            revision=str(revision or ""),
            source=source,
            custom=True,
            custom_name=name.strip() or variant_id,
            custom_capabilities=list(order_capabilities(capabilities)),
            manifest_version=engine.version,
            repo_id=repo_id.strip(),
            download_patterns=list(download_patterns),
            folder_root=str(self.models_dir),
        )
        with self._lock:
            self._load_records()[variant_id] = record
            self._write_records()
        return record

    def custom_variants(self) -> List[Tuple[str, str, str, List[str], str]]:
        """Return ``(engine_id, variant_id, name, capabilities, source)`` entries."""
        return [
            (
                record.engine_id,
                record.variant_id,
                record.custom_name or record.variant_id,
                list(record.custom_capabilities),
                record.source,
            )
            for record in self._load_records().values()
            if record.custom
        ]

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


__all__ = [
    "BrokenVariantError",
    "DownloadCancelled",
    "INSTALL_STATE_BROKEN",
    "INSTALL_STATE_DOWNLOADING",
    "INSTALL_STATE_INSTALLED",
    "INSTALL_STATE_NOT_INSTALLED",
    "INSTALL_STATE_UNAVAILABLE",
    "INSTALL_STATE_UPDATE_AVAILABLE",
    "InstallFile",
    "InstallRecord",
    "ModelStore",
    "UNAVAILABLE_FOLDER_REASON",
    "VariantNotInstalledError",
    "VariantState",
    "get_model_store",
    "reset_model_store",
    "sha256_file",
]
