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
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from abogen.domain.engine_manifest import (
    order_capabilities,
    EngineManifest,
    VariantManifest,
    get_engine,
    get_variant,
    iter_variants,
)
from abogen.domain.model_paths import (
    find_cached_hf_file,
    find_cached_supertonic_dir,
    format_size_bytes,
    resolve_hf_hub_cache,
    resolve_models_dir,
    resolve_supertonic_cache_dir,
)

INSTALL_STATE_NOT_INSTALLED = "not_installed"
INSTALL_STATE_DOWNLOADING = "downloading"
INSTALL_STATE_INSTALLED = "installed"
INSTALL_STATE_UPDATE_AVAILABLE = "update_available"
INSTALL_STATE_BROKEN = "broken"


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


def _find_hf_snapshot(repo_id: str, revision: Optional[str]) -> Optional[Path]:
    """Return an existing Hugging Face snapshot directory without network."""
    cache = resolve_hf_hub_cache()
    repo_dir = cache / f"models--{repo_id.replace('/', '--')}"
    if not repo_dir.is_dir():
        return None
    snapshots = repo_dir / "snapshots"
    if not snapshots.is_dir():
        return None
    candidates: List[Path] = []
    if revision:
        candidates.append(snapshots / revision)
    ref = repo_dir / "refs" / "main"
    if ref.is_file():
        try:
            candidates.append(snapshots / ref.read_text(encoding="utf-8").strip())
        except OSError:
            pass
    candidates.extend(sorted((p for p in snapshots.iterdir() if p.is_dir()), reverse=True))
    for candidate in candidates:
        try:
            if candidate.is_dir() and any(candidate.iterdir()):
                # Refuse empty snapshot shells that Hugging Face leaves behind.
                if any(child.is_file() for child in candidate.rglob("*") if child.is_file()):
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

    def variant_dir(self, engine_id: str, variant_id: str) -> Path:
        """Canonical app-owned directory for weights not hosted on HF."""
        safe_engine = "".join(ch for ch in engine_id if ch.isalnum() or ch in "_-")
        safe_variant = "".join(ch for ch in variant_id if ch.isalnum() or ch in "_-")
        return self.store_dir / "models" / safe_engine / safe_variant

    # -- records -------------------------------------------------------

    def _load_records(self) -> Dict[str, InstallRecord]:
        with self._lock:
            if self._records is not None:
                return self._records
            records: Dict[str, InstallRecord] = {}
            if self.record_path.is_file():
                try:
                    raw = json.loads(self.record_path.read_text(encoding="utf-8"))
                    for item in raw.get("installs") or []:
                        if isinstance(item, dict):
                            record = InstallRecord.from_dict(item)
                            if record.variant_id:
                                records[record.variant_id] = record
                except Exception:
                    # A corrupt index must not hide installs; fall back to
                    # filesystem discovery and rewrite it on the next install.
                    records = {}
            self._records = records
            return records

    def _write_records(self) -> None:
        with self._lock:
            self.store_dir.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "updated_at": self._clock(),
                "installs": [r.to_dict() for r in self._load_records().values()],
            }
            tmp = self.record_path.with_name(f".{self.record_path.name}.tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, self.record_path)
            try:
                os.chmod(self.record_path, 0o600)
            except OSError:
                pass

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

    def _record_state(self, record: InstallRecord) -> VariantState:
        if record.source == "huggingface" and not record.installed_path:
            return VariantState(
                engine_id=record.engine_id,
                variant_id=record.variant_id,
                state=INSTALL_STATE_NOT_INSTALLED,
                installed=False,
                custom=record.custom,
                legacy=record.legacy,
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
        snapshot = _find_hf_snapshot(variant.repo_id, variant.revision)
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
    ) -> Path:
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

    def install(
        self,
        variant_id: str,
        *,
        progress: Optional[Callable[[float, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        token: Optional[str] = None,
    ) -> VariantState:
        """Download, verify and record a variant. Raises on cancel or failure."""
        pair = get_variant(variant_id)
        if pair is None:
            record = self.get_record(variant_id)
            if record is None:
                raise KeyError(f"Unknown variant: {variant_id}")
            # A registered custom variant resolves through its own record.
            return self._reinstall_custom(record, progress=progress, cancel_event=cancel_event)
        engine, variant = pair
        if variant.source == "local":
            raise ValueError("Local weights are already installed by path.")
        if variant.source == "supertonic":
            return self._install_supertonic(engine, variant, progress=progress, cancel_event=cancel_event)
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
    ) -> VariantState:
        """Shared Hugging Face download and verification path."""
        if not repo_id:
            raise ValueError(f"{name} has no download source configured.")
        total = max(1, int(size_bytes))
        reporter = progress or (lambda ratio, message: None)
        reporter(0.01, f"Preparing {name}")

        probe = Path(self.models_dir).expanduser()
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        free = shutil.disk_usage(probe).free
        needed = int(total * 1.15)
        if free < needed:
            raise OSError(
                f"Not enough disk space for {name}: need about "
                f"{format_size_bytes(needed)}, only {format_size_bytes(free)} free."
            )

        downloader = self._downloader or self._default_downloader
        cache_dir = resolve_hf_hub_cache()
        reporter(0.03, "Starting download")
        try:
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
            raise
        except Exception as exc:
            raise RuntimeError(f"Could not download {name}: {exc}") from exc

        if not downloaded.exists():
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
        )
        with self._lock:
            self._load_records()[variant_id] = record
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
        )

    def install_hf_for(
        self,
        engine: EngineManifest,
        variant: VariantManifest,
        *,
        progress: Optional[Callable[[float, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        token: Optional[str] = None,
    ) -> VariantState:
        """Install the Hugging Face snapshot of a variant regardless of source."""
        return self.install(variant.id, progress=progress, cancel_event=cancel_event, token=token)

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
        )

    def remove(self, variant_id: str) -> bool:
        """Remove Abogen's install record and app-owned files.

        Files inside the shared Hugging Face cache are deleted only when no
        other recorded variant uses the same repository. Local user folders are
        never deleted, only unregistered.
        """
        record = self.get_record(variant_id)
        if record is None:
            return False
        if not record.installed_path.strip():
            # Registered but never downloaded: only the registration is removed.
            with self._lock:
                self._load_records().pop(variant_id, None)
                self._write_records()
            return True
        path = Path(record.installed_path).expanduser()
        inside_models = _path_is_inside(path, self.models_dir)
        if record.source == "local":
            with self._lock:
                self._load_records().pop(variant_id, None)
                self._write_records()
            return True
        if inside_models:
            # HF cache repository folder or app-owned directory.
            repo_root = path
            if "snapshots" in path.parts:
                repo_root = path
                while repo_root.name != "snapshots" and repo_root.parent != repo_root:
                    repo_root = repo_root.parent
                repo_root = repo_root.parent
            if repo_root.is_dir():
                shared = any(
                    other.variant_id != variant_id
                    and _path_is_inside(Path(other.installed_path), repo_root)
                    for other in self._load_records().values()
                )
                if shared:
                    for entry in path.iterdir() if path.is_dir() else []:
                        if entry.is_file():
                            entry.unlink(missing_ok=True)
                else:
                    shutil.rmtree(repo_root, ignore_errors=True)
        # Support repositories are only deleted when nothing else uses them.
        for extra in record.extra_repos:
            extra_path = Path(str(extra.get("path") or "")).expanduser()
            if not str(extra.get("path") or "").strip():
                continue
            if not extra_path.exists() or not _path_is_inside(extra_path, self.models_dir):
                continue
            extra_root = extra_path
            if "snapshots" in extra_path.parts:
                while extra_root.name != "snapshots" and extra_root.parent != extra_root:
                    extra_root = extra_root.parent
                extra_root = extra_root.parent
            if not extra_root.is_dir():
                continue
            shared_extra = any(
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
            if not shared_extra:
                shutil.rmtree(extra_root, ignore_errors=True)
        with self._lock:
            self._load_records().pop(variant_id, None)
            self._write_records()
        return True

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
    "INSTALL_STATE_UPDATE_AVAILABLE",
    "InstallFile",
    "InstallRecord",
    "ModelStore",
    "VariantNotInstalledError",
    "VariantState",
    "get_model_store",
    "reset_model_store",
    "sha256_file",
]
