"""User-registered custom model weights and drop-in local manifests.

Supports two ways for users to load alternative model weights onto an
existing Abogen TTS engine without duplicating plugins:
1. Custom Hugging Face repositories (quantizations, fine-tunes, or variants),
   validated strictly and stored in ``custom_models.json``.
2. Local weight files or directories (or drop-in ``model.json`` manifests
   under ``<models_dir>/custom/<name>/model.json``), never deleting user files
   and never executing code from model manifests.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from abogen.domain.model_paths import resolve_models_dir

_VALID_CUSTOM_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,79}$")
_VALID_HF_REPO_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"
)
_VALID_REVISION_RE = re.compile(r"^[A-Za-z0-9._/-]{1,80}$")
_ALLOWED_WEIGHT_EXTS = frozenset(
    {
        ".safetensors",
        ".onnx",
        ".gguf",
        ".bin",
        ".pth",
        ".pt",
        ".json",
        ".yaml",
        ".yml",
        ".txt",
        ".model",
    }
)


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def resolve_custom_models_path(base_dir: Optional[Path] = None) -> Path:
    """Return path to ``custom_models.json`` inside Abogen's settings directory."""
    if base_dir is not None:
        p = Path(base_dir).expanduser().resolve()
        return p / "custom_models.json" if p.suffix != ".json" else p
    env_path = os.environ.get("ABOGEN_CUSTOM_MODELS_PATH", "").strip()
    if env_path:
        return Path(env_path).expanduser().resolve()
    try:
        from abogen.utils import get_user_settings_dir

        return (Path(get_user_settings_dir()) / "custom_models.json").resolve()
    except Exception:
        return (Path.home() / ".abogen" / "custom_models.json").resolve()


def validate_hf_repo_id(repo_id: str) -> str:
    """Validate an ``owner/repo`` Hugging Face identifier."""
    cleaned = (repo_id or "").strip()
    if not cleaned or ".." in cleaned or not _VALID_HF_REPO_RE.match(cleaned):
        raise ValueError("Hugging Face repository must use 'owner/repo' format.")
    return cleaned


def validate_hf_revision(revision: Optional[str]) -> Optional[str]:
    """Validate an optional Hugging Face branch/tag/commit revision."""
    if revision is None:
        return None
    cleaned = revision.strip()
    if not cleaned:
        return None
    if ".." in cleaned or cleaned.startswith("/") or cleaned.endswith("/") or not _VALID_REVISION_RE.match(cleaned):
        raise ValueError("Invalid Hugging Face revision specifier.")
    return cleaned


def validate_weight_files(files: Iterable[str]) -> tuple[str, ...]:
    """Validate optional relative filenames for targeted HF downloads."""
    cleaned: List[str] = []
    for raw in files:
        item = str(raw or "").strip()
        if not item:
            continue
        if (
            item.startswith("/")
            or "\\" in item
            or ".." in item.split("/")
            or "\x00" in item
        ):
            raise ValueError(f"Unsafe weight filename: {item}")
        ext = Path(item).suffix.lower()
        if ext and ext not in _ALLOWED_WEIGHT_EXTS:
            raise ValueError(
                f"Unsupported weight file extension '{ext}' in '{item}'."
            )
        if item not in cleaned:
            cleaned.append(item)
    return tuple(cleaned)


def _slugify_custom_id(engine_id: str, name: str) -> str:
    base = re.sub(r"[^a-z0-9_-]+", "-", f"custom-{engine_id}-{name}".strip().lower()).strip("-")
    base = re.sub(r"-{2,}", "-", base)[:72].strip("-")
    if not base or not base[0].isalpha():
        base = f"custom-{engine_id}"
    return base


@dataclass(frozen=True)
class CustomModelRecord:
    """User-registered alternative checkpoint (HF repo or local path/manifest)."""

    id: str
    engine_id: str
    name: str
    source: str = "huggingface"
    repo_id: str = ""
    files: tuple[str, ...] = ()
    revision: Optional[str] = None
    local_path: str = ""
    quality_notes: str = ""
    license_name: str = "Custom / User-supplied"
    size_bytes: int = 0
    created_at: str = ""
    is_manifest: bool = False

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["files"] = list(self.files)
        return data

    @classmethod
    def from_dict(cls, raw: Dict[str, Any], *, is_manifest: bool = False) -> "CustomModelRecord":
        raw_files = raw.get("files") or ()
        if isinstance(raw_files, str):
            raw_files = [raw_files]
        return cls(
            id=str(raw.get("id") or "").strip().lower(),
            engine_id=str(raw.get("engine_id") or "").strip().lower(),
            name=str(raw.get("name") or "").strip(),
            source=str(raw.get("source") or "huggingface").strip().lower(),
            repo_id=str(raw.get("repo_id") or "").strip(),
            files=tuple(str(f).strip() for f in raw_files if str(f).strip()),
            revision=(str(raw.get("revision")).strip() if raw.get("revision") else None),
            local_path=str(raw.get("local_path") or "").strip(),
            quality_notes=str(raw.get("quality_notes") or "").strip(),
            license_name=str(raw.get("license_name") or "Custom / User-supplied").strip(),
            size_bytes=max(0, int(raw.get("size_bytes") or 0)),
            created_at=str(raw.get("created_at") or ""),
            is_manifest=bool(is_manifest),
        )


def _read_stored_custom_models(path: Path) -> List[CustomModelRecord]:
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    items = raw.get("models") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    records: List[CustomModelRecord] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        rec = CustomModelRecord.from_dict(item, is_manifest=False)
        if rec.id and rec.engine_id and rec.name and _VALID_CUSTOM_ID_RE.match(rec.id):
            records.append(rec)
    return records


def _scan_manifest_models(models_dir: Optional[Path] = None) -> List[CustomModelRecord]:
    """Read drop-in ``model.json`` manifests from ``<models_dir>/custom/*/model.json``.

    Strict data-only JSON read; never imports or executes Python from manifests.
    """
    custom_root = (models_dir or resolve_models_dir()) / "custom"
    if not custom_root.is_dir():
        return []
    discovered: List[CustomModelRecord] = []
    try:
        children = sorted(custom_root.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    for entry_dir in children:
        if not entry_dir.is_dir():
            continue
        manifest_path = entry_dir / "model.json"
        if not manifest_path.is_file():
            continue
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        engine_id = str(data.get("engine_id") or "").strip().lower()
        name = str(data.get("name") or entry_dir.name).strip()
        if not engine_id or not name:
            continue
        rec_id = str(data.get("id") or "").strip().lower() or _slugify_custom_id(engine_id, entry_dir.name)
        if not _VALID_CUSTOM_ID_RE.match(rec_id):
            continue
        weights_rel = str(data.get("local_path") or data.get("weights_file") or "").strip()
        if weights_rel:
            resolved_local = (entry_dir / weights_rel).resolve()
            try:
                resolved_local.relative_to(entry_dir.resolve())
            except ValueError:
                continue
            target_path = resolved_local
        else:
            target_path = entry_dir.resolve()
        if not target_path.exists():
            continue
        size_bytes = 0
        if target_path.is_file():
            size_bytes = target_path.stat().st_size
        elif target_path.is_dir():
            size_bytes = sum(f.stat().st_size for f in target_path.rglob("*") if f.is_file())
        discovered.append(
            CustomModelRecord(
                id=rec_id,
                engine_id=engine_id,
                name=name,
                source="local",
                local_path=str(target_path),
                quality_notes=str(data.get("quality_notes") or "Drop-in local model manifest.").strip(),
                license_name=str(data.get("license_name") or "User-supplied local manifest").strip(),
                size_bytes=size_bytes,
                created_at="",
                is_manifest=True,
            )
        )
    return discovered


def list_custom_models(
    engine_id: Optional[str] = None,
    *,
    base_dir: Optional[Path] = None,
    models_dir: Optional[Path] = None,
) -> List[CustomModelRecord]:
    """Return user-registered custom models merged with drop-in local manifests."""
    stored = _read_stored_custom_models(resolve_custom_models_path(base_dir))
    manifest_items = _scan_manifest_models(models_dir) if base_dir is None else []
    merged: List[CustomModelRecord] = []
    seen: set[str] = set()
    for rec in stored + manifest_items:
        if rec.id in seen:
            continue
        seen.add(rec.id)
        if engine_id is None or rec.engine_id == engine_id.strip().lower():
            merged.append(rec)
    return merged


def get_custom_model(
    model_id: str,
    *,
    base_dir: Optional[Path] = None,
    models_dir: Optional[Path] = None,
) -> Optional[CustomModelRecord]:
    target = (model_id or "").strip().lower()
    if not target:
        return None
    for rec in list_custom_models(base_dir=base_dir, models_dir=models_dir):
        if rec.id == target:
            return rec
    return None


def save_custom_model(
    *,
    engine_id: str,
    name: str,
    source: str = "huggingface",
    repo_id: str = "",
    files: Iterable[str] = (),
    revision: Optional[str] = None,
    local_path: str = "",
    quality_notes: str = "",
    license_name: str = "",
    base_dir: Optional[Path] = None,
) -> CustomModelRecord:
    """Validate and store a custom Hugging Face or local disk weight entry."""
    clean_engine = (engine_id or "").strip().lower()
    clean_name = (name or "").strip()
    clean_source = (source or "huggingface").strip().lower()
    if not clean_engine:
        raise ValueError("Engine ID is required.")
    if not clean_name:
        raise ValueError("Model name is required.")
    if clean_source not in {"huggingface", "local"}:
        raise ValueError("Source must be 'huggingface' or 'local'.")

    clean_repo = ""
    clean_files: tuple[str, ...] = ()
    clean_rev: Optional[str] = None
    clean_local = ""
    size_bytes = 0

    if clean_source == "huggingface":
        clean_repo = validate_hf_repo_id(repo_id)
        clean_files = validate_weight_files(files)
        clean_rev = validate_hf_revision(revision)
        notes = (quality_notes or "").strip() or f"Custom Hugging Face weights ({clean_repo})."
    else:
        raw_local = (local_path or "").strip()
        if not raw_local:
            raise ValueError("Local file or folder path is required.")
        resolved = Path(raw_local).expanduser().resolve()
        if not resolved.exists():
            raise ValueError(f"Local path does not exist: {resolved}")
        if resolved.is_file():
            ext = resolved.suffix.lower()
            if ext and ext not in _ALLOWED_WEIGHT_EXTS:
                raise ValueError(f"Unsupported local weight file extension '{ext}'.")
            size_bytes = resolved.stat().st_size
        else:
            size_bytes = sum(f.stat().st_size for f in resolved.rglob("*") if f.is_file())
        clean_local = str(resolved)
        notes = (quality_notes or "").strip() or f"Local weights at {resolved}."

    path = resolve_custom_models_path(base_dir)
    records = _read_stored_custom_models(path)
    existing_ids = {r.id for r in records}

    base_slug = _slugify_custom_id(clean_engine, clean_name)
    model_id = base_slug
    idx = 2
    while model_id in existing_ids:
        model_id = f"{base_slug}-{idx}"
        idx += 1

    rec = CustomModelRecord(
        id=model_id,
        engine_id=clean_engine,
        name=clean_name,
        source=clean_source,
        repo_id=clean_repo,
        files=clean_files,
        revision=clean_rev,
        local_path=clean_local,
        quality_notes=notes,
        license_name=(license_name or "").strip() or "Custom / User-supplied",
        size_bytes=size_bytes,
        created_at=datetime.now(timezone.utc).isoformat(),
        is_manifest=False,
    )
    records.append(rec)
    _atomic_write_json(path, {"models": [r.to_dict() for r in records]})
    return rec


def delete_custom_model(
    model_id: str,
    *,
    base_dir: Optional[Path] = None,
) -> Optional[CustomModelRecord]:
    """Remove a user-registered custom model record without deleting local disk files."""
    target = (model_id or "").strip().lower()
    path = resolve_custom_models_path(base_dir)
    records = _read_stored_custom_models(path)
    removed: Optional[CustomModelRecord] = None
    remaining: List[CustomModelRecord] = []
    for rec in records:
        if rec.id == target:
            removed = rec
        else:
            remaining.append(rec)
    if removed is None:
        return None
    _atomic_write_json(path, {"models": [r.to_dict() for r in remaining]})
    return removed


__all__ = [
    "CustomModelRecord",
    "delete_custom_model",
    "get_custom_model",
    "list_custom_models",
    "resolve_custom_models_path",
    "save_custom_model",
    "validate_hf_repo_id",
    "validate_hf_revision",
    "validate_weight_files",
]
