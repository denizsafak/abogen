"""Local designed voice profiles and validated engine prompt builders."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_VALID_DESIGN_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")

#: Official OmniVoice English attribute groups (must match omnivoice._INSTRUCT_VALID_EN)
OMNIVOICE_ATTRIBUTE_GROUPS_EN: Dict[str, Tuple[str, ...]] = {
    "gender": ("female", "male"),
    "age": ("child", "teenager", "young adult", "middle-aged", "elderly"),
    "pitch": ("very low pitch", "low pitch", "moderate pitch", "high pitch", "very high pitch"),
    "accent": (
        "american accent",
        "australian accent",
        "british accent",
        "canadian accent",
        "chinese accent",
        "indian accent",
        "japanese accent",
        "korean accent",
        "portuguese accent",
        "russian accent",
    ),
    "style": ("whisper",),
}

OMNIVOICE_VALID_EN: frozenset[str] = frozenset(
    token for tokens in OMNIVOICE_ATTRIBUTE_GROUPS_EN.values() for token in tokens
)

OMNIVOICE_ATTRIBUTE_GROUPS_ZH: Dict[str, Tuple[str, ...]] = {
    "gender": ("女", "男"),
    "age": ("儿童", "少年", "青年", "中年", "老年"),
    "pitch": ("极低音调", "低音调", "中音调", "高音调", "极高音调"),
    "style": ("耳语",),
    "dialect": (
        "东北话",
        "云南话",
        "四川话",
        "宁夏话",
        "桂林话",
        "河南话",
        "济南话",
        "甘肃话",
        "石家庄话",
        "贵州话",
        "陕西话",
        "青岛话",
    ),
}

OMNIVOICE_VALID_ZH: frozenset[str] = frozenset(
    token for tokens in OMNIVOICE_ATTRIBUTE_GROUPS_ZH.values() for token in tokens
)

AUDIOBOOK_STYLE_PRESETS: Tuple[Dict[str, str], ...] = (
    {
        "id": "warm_narrator",
        "label": "Warm Audiobook Narrator",
        "prompt": "Warm, steady, intimate studio storytelling voice with crisp diction and gentle pacing.",
    },
    {
        "id": "documentary_clear",
        "label": "Documentary & Non-Fiction",
        "prompt": "Clear, authoritative, measured documentary narrator with calm academic resonance.",
    },
    {
        "id": "dramatic_fiction",
        "label": "Dramatic Fiction",
        "prompt": "Expressive theatrical storyteller with dynamic cadence and rich emotional depth.",
    },
    {
        "id": "bedtime_calm",
        "label": "Calm Evening Read",
        "prompt": "Soft, soothing, relaxed late-night voice with gentle pauses and low vocal tension.",
    },
)


def validate_omnivoice_instruct(raw_instruct: str) -> str:
    """Validate and normalize an OmniVoice instruct prompt against valid tokens."""
    cleaned = (raw_instruct or "").strip()
    if not cleaned:
        return ""
    if "，" in cleaned or any("\u4e00" <= ch <= "\u9fff" for ch in cleaned):
        parts = [p.strip() for p in re.split(r"[，,]+", cleaned) if p.strip()]
        invalid = [p for p in parts if p not in OMNIVOICE_VALID_ZH]
        if invalid:
            raise ValueError(
                f"Unsupported OmniVoice Chinese instruct token(s): {', '.join(invalid)}."
            )
        return "，".join(parts)

    parts = [p.strip().lower() for p in cleaned.split(",") if p.strip()]
    invalid = [p for p in parts if p not in OMNIVOICE_VALID_EN]
    if invalid:
        raise ValueError(
            f"Unsupported OmniVoice instruct token(s): {', '.join(invalid)}. "
            f"Choose only valid attributes ({', '.join(sorted(OMNIVOICE_VALID_EN))})."
        )
    return ", ".join(parts)


def resolve_designed_voices_path(base_dir: Optional[Path] = None) -> Path:
    """Return path to ``designed_voices.json`` inside Abogen's settings directory."""
    if base_dir is not None:
        p = Path(base_dir).expanduser().resolve()
        return p / "designed_voices.json" if p.is_dir() or p.suffix != ".json" else p
    env_path = os.environ.get("ABOGEN_DESIGNED_VOICES_PATH", "").strip()
    if env_path:
        return Path(env_path).expanduser().resolve()
    try:
        from abogen.utils import get_user_settings_dir

        return (Path(get_user_settings_dir()) / "designed_voices.json").resolve()
    except Exception:
        return (Path.home() / ".abogen" / "designed_voices.json").resolve()


@dataclass(frozen=True)
class DesignedVoiceRecord:
    """Metadata for a user-designed voice profile."""

    id: str
    provider_id: str
    name: str
    instruct: str
    language_mode: str = "en"
    attributes: Dict[str, str] = field(default_factory=dict)
    created_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "DesignedVoiceRecord":
        return cls(
            id=str(raw.get("id") or "").strip(),
            provider_id=str(raw.get("provider_id") or "").strip().lower(),
            name=str(raw.get("name") or "").strip(),
            instruct=str(raw.get("instruct") or "").strip(),
            language_mode=str(raw.get("language_mode") or "en").strip() or "en",
            attributes=dict(raw.get("attributes") or {}),
            created_at=str(raw.get("created_at") or ""),
        )


def _slugify(name: str, provider_id: str) -> str:
    raw = re.sub(r"[^a-z0-9_-]+", "_", f"{provider_id}_{name}".strip().lower()).strip("_-")
    if not raw or not raw[0].isalpha():
        raw = f"design_{raw}" if raw else "design_voice"
    slug = raw[:48].strip("_-")
    if not _VALID_DESIGN_ID_RE.match(slug):
        raise ValueError("Voice name must contain letters or digits.")
    return slug


def _read_all(path: Path) -> List[DesignedVoiceRecord]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    raw_list = data.get("voices") if isinstance(data, dict) else data
    if not isinstance(raw_list, list):
        return []
    records: List[DesignedVoiceRecord] = []
    for item in raw_list:
        if isinstance(item, dict):
            rec = DesignedVoiceRecord.from_dict(item)
            if rec.id and rec.provider_id and rec.name:
                records.append(rec)
    return records


def _write_all(path: Path, records: List[DesignedVoiceRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"version": 1, "voices": [r.to_dict() for r in records]}, indent=2),
        encoding="utf-8",
    )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def list_designed_voices(
    provider_id: Optional[str] = None,
    *,
    base_dir: Optional[Path] = None,
) -> List[DesignedVoiceRecord]:
    """Return locally stored designed voices, optionally filtered by ``provider_id``."""
    records = _read_all(resolve_designed_voices_path(base_dir))
    if provider_id:
        pid = provider_id.strip().lower()
        return [r for r in records if r.provider_id == pid]
    return records


def get_designed_voice(
    voice_id: str,
    *,
    base_dir: Optional[Path] = None,
) -> Optional[DesignedVoiceRecord]:
    """Resolve a ``design:<id>`` or raw ID to a stored :class:`DesignedVoiceRecord`."""
    cleaned = (voice_id or "").strip().lower()
    if cleaned.startswith("design:"):
        cleaned = cleaned[len("design:") :].strip()
    if not _VALID_DESIGN_ID_RE.match(cleaned):
        return None
    for rec in _read_all(resolve_designed_voices_path(base_dir)):
        if rec.id == cleaned:
            return rec
    return None


def save_designed_voice(
    *,
    provider_id: str,
    name: str,
    instruct: str,
    language_mode: str = "en",
    attributes: Optional[Dict[str, str]] = None,
    voice_id: Optional[str] = None,
    base_dir: Optional[Path] = None,
) -> DesignedVoiceRecord:
    """Validate and save a designed voice prompt for ``provider_id``."""
    pid = (provider_id or "").strip().lower()
    clean_name = (name or "").strip()
    if not pid:
        raise ValueError("Provider ID is required.")
    if not clean_name:
        raise ValueError("Voice name is required.")

    clean_instruct = (instruct or "").strip()
    if pid == "omnivoice":
        clean_instruct = validate_omnivoice_instruct(clean_instruct)
    if not clean_instruct:
        raise ValueError("Design prompt or attributes must not be empty.")

    path = resolve_designed_voices_path(base_dir)
    records = _read_all(path)

    existing_ids = {r.id for r in records}
    if voice_id:
        target_id = voice_id.strip().lower()
        if target_id.startswith("design:"):
            target_id = target_id[len("design:") :].strip()
        if not _VALID_DESIGN_ID_RE.match(target_id):
            raise ValueError("Invalid designed voice identifier.")
        records = [r for r in records if r.id != target_id]
    else:
        base_slug = _slugify(clean_name, pid)
        target_id = base_slug
        suffix = 2
        while target_id in existing_ids:
            target_id = f"{base_slug[:42]}_{suffix}"
            suffix += 1

    rec = DesignedVoiceRecord(
        id=target_id,
        provider_id=pid,
        name=clean_name,
        instruct=clean_instruct,
        language_mode=language_mode or "en",
        attributes=dict(attributes or {}),
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    records.append(rec)
    _write_all(path, records)
    return rec


def delete_designed_voice(voice_id: str, *, base_dir: Optional[Path] = None) -> bool:
    """Delete a saved designed voice by ID."""
    cleaned = (voice_id or "").strip().lower()
    if cleaned.startswith("design:"):
        cleaned = cleaned[len("design:") :].strip()
    if not _VALID_DESIGN_ID_RE.match(cleaned):
        return False
    path = resolve_designed_voices_path(base_dir)
    records = _read_all(path)
    filtered = [r for r in records if r.id != cleaned]
    if len(filtered) == len(records):
        return False
    _write_all(path, filtered)
    return True


def get_design_schema() -> Dict[str, Any]:
    """Return structured validation options for Voice Designer UI controls."""
    return {
        "omnivoice": {
            "en": {k: list(v) for k, v in OMNIVOICE_ATTRIBUTE_GROUPS_EN.items()},
            "zh": {k: list(v) for k, v in OMNIVOICE_ATTRIBUTE_GROUPS_ZH.items()},
        },
        "presets": list(AUDIOBOOK_STYLE_PRESETS),
    }


__all__ = [
    "AUDIOBOOK_STYLE_PRESETS",
    "DesignedVoiceRecord",
    "OMNIVOICE_ATTRIBUTE_GROUPS_EN",
    "OMNIVOICE_ATTRIBUTE_GROUPS_ZH",
    "OMNIVOICE_VALID_EN",
    "OMNIVOICE_VALID_ZH",
    "delete_designed_voice",
    "get_design_schema",
    "get_designed_voice",
    "list_designed_voices",
    "save_designed_voice",
    "validate_omnivoice_instruct",
]
