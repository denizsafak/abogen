"""Local designed voice profiles and validated engine prompt builders.

The OmniVoice attribute vocabulary lives in the engine manifest, which is the
single source of truth for every engine capability. This module derives its
exported token tables from that manifest so the designer UI, the validator and
the engine plugins can never drift apart.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from abogen.domain.path_utils import atomic_write_bytes, atomic_write_text
from abogen.domain.engine_manifest import (
    CAPABILITY_VOICE_DESIGN,
    ENGINE_MANIFESTS,
    VoiceDesignSpec,
    get_engine,
    variant_supports,
)

_VALID_DESIGN_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")

ANCHOR_AUDIO_FILENAME = "anchor.wav"
ANCHOR_META_FILENAME = "anchor.json"


def _design_spec(engine_id: str) -> Optional[VoiceDesignSpec]:
    """Return the manifest design spec for ``engine_id`` when it has one."""
    engine = get_engine(engine_id)
    return engine.design_spec if engine is not None else None


def _attribute_groups(engine_id: str, language: str) -> Dict[str, Tuple[str, ...]]:
    spec = _design_spec(engine_id)
    if spec is None:
        return {}
    groups = spec.attribute_groups.get(language) or {}
    return {name: tuple(tokens) for name, tokens in groups.items()}


def _valid_tokens(engine_id: str, language: str) -> frozenset[str]:
    return frozenset(
        token
        for tokens in _attribute_groups(engine_id, language).values()
        for token in tokens
    )


def _group_by_token(engine_id: str, language: str) -> Dict[str, str]:
    return {
        token: group
        for group, tokens in _attribute_groups(engine_id, language).items()
        for token in tokens
    }


def _separator(engine_id: str, language: str) -> str:
    spec = _design_spec(engine_id)
    if spec is not None:
        separator = spec.separators.get(language)
        if separator:
            return separator
    return ", " if language == "en" else "\uff0c"


#: OmniVoice English attribute groups, derived from the engine manifest.
OMNIVOICE_ATTRIBUTE_GROUPS_EN: Dict[str, Tuple[str, ...]] = _attribute_groups(
    "omnivoice", "en"
)

#: OmniVoice Chinese attribute groups, derived from the engine manifest.
OMNIVOICE_ATTRIBUTE_GROUPS_ZH: Dict[str, Tuple[str, ...]] = _attribute_groups(
    "omnivoice", "zh"
)

OMNIVOICE_VALID_EN: frozenset[str] = _valid_tokens("omnivoice", "en")
OMNIVOICE_VALID_ZH: frozenset[str] = _valid_tokens("omnivoice", "zh")

_OMNIVOICE_GROUP_BY_TOKEN: Dict[str, Dict[str, str]] = {
    "en": _group_by_token("omnivoice", "en"),
    "zh": _group_by_token("omnivoice", "zh"),
}


def _style_presets() -> Tuple[Dict[str, str], ...]:
    """Return the audiobook style presets published by the design manifest."""
    spec = _design_spec("qwen3_tts")
    if spec is None:
        return ()
    return tuple(dict(preset) for preset in spec.presets)


#: Ready-made audiobook prompts, derived from the engine manifest presets.
AUDIOBOOK_STYLE_PRESETS: Tuple[Dict[str, str], ...] = _style_presets()


def _instruct_language(raw: str) -> str:
    """Return ``zh`` when the prompt uses Chinese characters or its comma."""
    if "\uff0c" in raw:
        return "zh"
    if any("\u4e00" <= ch <= "\u9fff" for ch in raw):
        return "zh"
    return "en"


def _split_tokens(raw: str) -> List[str]:
    return [part.strip() for part in re.split(r"[\uff0c,]+", raw) if part.strip()]


def validate_omnivoice_instruct(raw_instruct: str) -> str:
    """Validate and normalize an OmniVoice instruct prompt.

    Rules, all backed by the manifest token tables:

    - one language only (English and Chinese tokens must never be mixed);
    - every token must be a published attribute;
    - at most one token per attribute group (mutually exclusive tokens).

    Raises:
        ValueError: when any rule is broken, naming the offending tokens or
            the conflicting attribute category.
    """
    cleaned = (raw_instruct or "").strip()
    if not cleaned:
        return ""

    language = _instruct_language(cleaned)
    valid = OMNIVOICE_VALID_ZH if language == "zh" else OMNIVOICE_VALID_EN
    other_valid = OMNIVOICE_VALID_EN if language == "zh" else OMNIVOICE_VALID_ZH

    parts = _split_tokens(cleaned)
    if language == "en":
        parts = [part.lower() for part in parts]

    mixed = [part for part in parts if part in other_valid]
    if mixed:
        raise ValueError(
            "OmniVoice instruct must use either English or Chinese attributes, "
            f"not both (mixed token(s): {', '.join(mixed)})."
        )

    invalid = [part for part in parts if part not in valid]
    if invalid:
        raise ValueError(
            f"Unsupported OmniVoice instruct token(s): {', '.join(invalid)}. "
            f"Choose only valid attributes ({', '.join(sorted(valid))})."
        )

    group_by_token = _OMNIVOICE_GROUP_BY_TOKEN[language]
    seen: Dict[str, str] = {}
    ordered: List[str] = []
    for token in parts:
        group = group_by_token.get(token, "")
        if group and group in seen:
            previous = seen[group]
            if previous != token:
                raise ValueError(
                    f"OmniVoice instruct has conflicting {group} attributes: "
                    f"'{previous}' and '{token}'. Choose only one {group}."
                )
        if token not in ordered:
            ordered.append(token)
        if group:
            seen[group] = token

    return _separator("omnivoice", language).join(ordered)


_DESCRIPTION_TAG_RE = re.compile(
    r'^\s*<\s*description\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^>]*))\s*>\s*$',
    re.IGNORECASE | re.DOTALL,
)
_EMBEDDED_DESCRIPTION_TAG_RE = re.compile(
    r"<\s*/?\s*description\b[^>]*>",
    re.IGNORECASE,
)
_CONTROL_MARKER_RE = re.compile(r"<\|[^|>]*\|>")
_CJK_TEXT_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
_DESIGN_FAMILY_ALIASES = {
    "voxcpm": "voxcpm2",
    "voxcpm2": "voxcpm2",
    "breeze_tts": "breeze_tts",
    "breeze_tts_2": "breeze_tts",
}


def _unwrapped_instruct(raw_instruct: str) -> str:
    """Strip pasted wrappers and prompt-control markers from one prompt."""
    text = str(raw_instruct or "").strip()
    if not text:
        return ""
    while True:
        wrapped = _DESCRIPTION_TAG_RE.match(text)
        if not wrapped:
            break
        text = next(
            (group for group in wrapped.groups() if group is not None), ""
        ).strip()
        if not text:
            return ""
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    text = _EMBEDDED_DESCRIPTION_TAG_RE.sub(" ", text)
    return _CONTROL_MARKER_RE.sub(" ", text)


def _collapse_instruct_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _finish_instruct_sentence(text: str, *, force_ascii_period: bool = False) -> str:
    if not text:
        return ""
    text = re.sub(r"\s+([,.!?;:])", r"\1", text).strip()
    if text[-1] in ".!?。！？…":
        return text
    cleaned = text.rstrip(" ,;:-，；：")
    if not cleaned:
        return text
    if force_ascii_period or not _CJK_TEXT_RE.search(cleaned):
        return cleaned + "."
    return cleaned + "。"


def normalize_maya1_instruct(raw_instruct: str) -> str:
    """Normalize a Maya1 voice description for its inline prompt tag.

    Maya1 embeds the description as ``<description="..."> text``. The model
    can read the description aloud before the utterance when the description
    is unterminated or contains raw quotes/newlines that break that tag
    (huggingface.co/maya-research/maya1/discussions/25). Collapse whitespace,
    unwrap pasted description tags, neutralize raw quotes and close the
    description with sentence punctuation.
    """
    cleaned = _collapse_instruct_text(_unwrapped_instruct(raw_instruct))
    if not cleaned:
        return ""
    cleaned = (
        cleaned.replace('"', "'")
        .replace("\u201c", "'")
        .replace("\u201d", "'")
    )
    return _finish_instruct_sentence(cleaned, force_ascii_period=True)


def normalize_voxcpm2_instruct(raw_instruct: str) -> str:
    """Normalize a VoxCPM2 style description for its leading ``(...)`` tag.

    VoxCPM2 expects the style description in parentheses at the start of the
    spoken text. An unmatched or embedded closing parenthesis ends the tag
    early and turns the rest of the description into spoken words, so remove
    parentheses from the description and collapse newlines/whitespace.
    """
    cleaned = _collapse_instruct_text(_unwrapped_instruct(raw_instruct))
    while len(cleaned) >= 2 and cleaned[0] == "(" and cleaned[-1] == ")":
        cleaned = cleaned[1:-1].strip()
    if not cleaned:
        return ""
    cleaned = cleaned.replace("(", " ").replace(")", " ")
    cleaned = _collapse_instruct_text(cleaned)
    return cleaned.rstrip(" ,;:")


def normalize_freeform_instruct(raw_instruct: str) -> str:
    """Normalize a free-form voice description for any design engine.

    Newlines, pasted wrapper tags and raw prompt-control markers can break the
    model-specific prompt template or leak into speech. Collapse them while
    keeping the user's wording intact.
    """
    cleaned = _collapse_instruct_text(_unwrapped_instruct(raw_instruct))
    return cleaned


def _instruct_family(provider_id: str) -> str:
    pid = (provider_id or "").strip().lower()
    engine = get_engine(pid)
    family = str(getattr(engine, "family", "") or "").strip().lower()
    if not family:
        family = _DESIGN_FAMILY_ALIASES.get(pid, pid)
    if family in {"voxcpm", "voxcpm2"}:
        return "voxcpm2"
    return family


def normalize_design_instruct(provider_id: str, raw_instruct: str) -> str:
    """Normalize a design prompt for the engine that will synthesize it."""
    cleaned = str(raw_instruct or "").strip()
    if not cleaned:
        return ""
    family = _instruct_family(provider_id)
    if family == "omnivoice":
        return validate_omnivoice_instruct(cleaned)
    if family == "maya1":
        return normalize_maya1_instruct(cleaned)
    if family == "voxcpm2":
        return normalize_voxcpm2_instruct(cleaned)
    return normalize_freeform_instruct(cleaned)


def normalize_runtime_instruct(provider_id: str, raw_instruct: str) -> str:
    """Normalize a runtime direction/instruction without changing enums.

    Maya1 and VoxCPM2 place the instruction inside delimiters in the prompt,
    so they get the full delimiter-safe normalizers. Other engines only lose
    pasted wrappers, control markers and newlines so exact style names and
    enum values such as ``happy`` stay untouched.
    """
    cleaned = str(raw_instruct or "").strip()
    if not cleaned:
        return ""
    family = _instruct_family(provider_id)
    if family == "maya1":
        return normalize_maya1_instruct(cleaned)
    if family == "voxcpm2":
        return normalize_voxcpm2_instruct(cleaned)
    return _collapse_instruct_text(_unwrapped_instruct(cleaned))


def _attributes_from_tokens(language: str, tokens: List[str]) -> Dict[str, str]:
    group_by_token = _OMNIVOICE_GROUP_BY_TOKEN.get(language, {})
    attributes: Dict[str, str] = {}
    for token in tokens:
        group = group_by_token.get(token)
        if group:
            attributes[group] = token
    return attributes


def _repair_omnivoice_instruct(
    raw_instruct: str,
    stored_attributes: Optional[Dict[str, str]] = None,
) -> Tuple[str, Dict[str, str], List[str]]:
    """Best-effort repair that never deletes a saved voice.

    Invalid and conflicting tokens are dropped, keeping the first valid token
    of every category. Every drop is reported so the UI can ask the user to
    confirm a replacement prompt instead of silently changing the voice.
    """
    issues: List[str] = []
    cleaned = (raw_instruct or "").strip()
    attributes = dict(stored_attributes or {})

    if not cleaned:
        # A legacy record may carry only attribute selections.
        language = "zh" if any(
            any("\u4e00" <= ch <= "\u9fff" for ch in str(value))
            for value in attributes.values()
        ) else "en"
        valid = OMNIVOICE_VALID_ZH if language == "zh" else OMNIVOICE_VALID_EN
        group_by_token = _OMNIVOICE_GROUP_BY_TOKEN[language]
        tokens: List[str] = []
        for group, value in attributes.items():
            token = str(value).strip()
            if language == "en":
                token = token.lower()
            if token in valid and group_by_token.get(token) == group:
                tokens.append(token)
            else:
                issues.append(
                    f"Stored '{group}' attribute '{value}' is not a valid OmniVoice token."
                )
        instruct = _separator("omnivoice", language).join(tokens)
        return instruct, _attributes_from_tokens(language, tokens), issues

    language = _instruct_language(cleaned)
    other_valid = OMNIVOICE_VALID_EN if language == "zh" else OMNIVOICE_VALID_ZH
    valid = OMNIVOICE_VALID_ZH if language == "zh" else OMNIVOICE_VALID_EN
    group_by_token = _OMNIVOICE_GROUP_BY_TOKEN[language]

    parts = _split_tokens(cleaned)
    if language == "en":
        parts = [part.lower() for part in parts]

    kept: List[str] = []
    seen_groups: Dict[str, str] = {}
    dropped_invalid: List[str] = []
    dropped_conflicts: List[str] = []
    dropped_mixed: List[str] = []

    for token in parts:
        if token in other_valid:
            dropped_mixed.append(token)
            continue
        if token not in valid:
            dropped_invalid.append(token)
            continue
        group = group_by_token.get(token, "")
        if group and group in seen_groups:
            previous = seen_groups[group]
            if previous != token:
                dropped_conflicts.append(token)
                continue
        if token not in kept:
            kept.append(token)
        if group:
            seen_groups[group] = token

    if dropped_mixed:
        issues.append(
            "Mixed English and Chinese attributes; dropped the other language "
            f"token(s): {', '.join(dict.fromkeys(dropped_mixed))}."
        )
    if dropped_invalid:
        issues.append(
            "Dropped unsupported OmniVoice token(s): "
            f"{', '.join(dict.fromkeys(dropped_invalid))}."
        )
    for token in dict.fromkeys(dropped_conflicts):
        group = group_by_token.get(token, "")
        kept_token = seen_groups.get(group, "")
        issues.append(
            f"Removed conflicting {group} attribute '{token}'"
            + (f" and kept '{kept_token}'." if kept_token else ".")
        )

    repaired_attributes = _attributes_from_tokens(language, kept)
    if not kept:
        issues.append(
            "No valid OmniVoice attributes remain; give this voice a new "
            "design prompt or attribute selection."
        )
    return _separator("omnivoice", language).join(kept), repaired_attributes, issues


def audit_designed_voice(rec: "DesignedVoiceRecord") -> Dict[str, Any]:
    """Audit a stored designed voice without modifying it.

    Legacy OmniVoice voices may hold tokens that the current manifest does not
    accept, or two mutually exclusive tokens. The audit reports every issue and
    returns a suggested repair so the UI can offer a one-click fix. Nothing is
    deleted here.

    Returns:
        A dict with ``valid``, ``issues``, ``repaired_instruct`` and
        ``repaired_attributes``.
    """
    repaired_instruct = (rec.instruct or "").strip()
    repaired_attributes = dict(rec.attributes or {})
    issues: List[str] = []

    if rec.provider_id != "omnivoice":
        if rec.consistency_method == "anchor" and not rec.anchor_audio_filename:
            issues.append(
                "This voice is marked as anchored but no anchor recording is "
                "recorded; it falls back to seed consistency."
            )
        return {
            "valid": not issues,
            "issues": issues,
            "repaired_instruct": repaired_instruct,
            "repaired_attributes": repaired_attributes,
        }

    try:
        normalized = validate_omnivoice_instruct(repaired_instruct)
    except ValueError as exc:
        issues.append(str(exc))
        repaired, attributes, repair_issues = _repair_omnivoice_instruct(
            repaired_instruct, rec.attributes
        )
        issues.extend(repair_issues)
        return {
            "valid": False,
            "issues": issues,
            "repaired_instruct": repaired,
            "repaired_attributes": attributes,
        }

    if not repaired_instruct:
        repaired, attributes, repair_issues = _repair_omnivoice_instruct(
            "", rec.attributes
        )
        issues.append("This voice has no design prompt.")
        issues.extend(repair_issues)
        if not repaired:
            issues.append(
                "No valid OmniVoice attributes are stored; give this voice a "
                "new design prompt or attribute selection."
            )
        return {
            "valid": False,
            "issues": issues,
            "repaired_instruct": repaired,
            "repaired_attributes": attributes,
        }

    language = _instruct_language(normalized) if normalized else rec.language_mode
    valid = OMNIVOICE_VALID_ZH if language == "zh" else OMNIVOICE_VALID_EN
    group_by_token = _OMNIVOICE_GROUP_BY_TOKEN.get(language, {})

    invalid_attributes: List[str] = []
    for group, value in dict(rec.attributes or {}).items():
        token = str(value).strip()
        if language == "en":
            token = token.lower()
        if token not in valid or group_by_token.get(token) != group:
            invalid_attributes.append(f"{group}={value}")
    if invalid_attributes:
        issues.append(
            "Stored attributes do not match the current OmniVoice token list: "
            f"{', '.join(invalid_attributes)}."
        )

    derived = _attributes_from_tokens(language, _split_tokens(normalized)) if normalized else {}
    if derived and rec.attributes:
        for group, token in derived.items():
            stored = str(rec.attributes.get(group) or "").strip()
            if stored and stored.lower() != token.lower():
                issues.append(
                    f"Stored {group} attribute '{stored}' does not match the "
                    f"prompt token '{token}'."
                )

    if rec.consistency_method == "anchor" and not rec.anchor_audio_filename:
        issues.append(
            "This voice is marked as anchored but no anchor recording is "
            "recorded; it falls back to seed consistency."
        )

    return {
        "valid": not issues,
        "issues": issues,
        "repaired_instruct": normalized if normalized else repaired_instruct,
        "repaired_attributes": derived or repaired_attributes,
    }


# ─── Storage paths ───────────────────────────────────────────────────


def _chmod_private(path: Path, mode: int = 0o600) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _ensure_private_dir(path: Path) -> Path:
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    _chmod_private(path, 0o700)
    return path


def resolve_designed_voices_path(base_dir: Optional[Path] = None) -> Path:
    """Return path to ``designed_voices.json`` inside Abogen's settings directory."""
    if base_dir is not None:
        p = Path(base_dir).expanduser().resolve()
        return p / "designed_voices.json" if p.is_dir() or p.suffix != ".json" else p
    env_path = os.environ.get("ABOGEN_DESIGNED_VOICES_PATH", "").strip()
    if env_path:
        return Path(env_path).expanduser().resolve()
    from abogen.domain.model_paths import resolve_settings_dir

    return (resolve_settings_dir() / "designed_voices.json").resolve()


def resolve_designed_voices_dir(base_dir: Optional[Path] = None) -> Path:
    """Return the folder that stores per-voice designed voice anchors."""
    return resolve_designed_voices_path(base_dir).parent / "designed_voices"


def _anchor_dir(voice_id: str, base_dir: Optional[Path] = None) -> Optional[Path]:
    cleaned = (voice_id or "").strip().lower()
    if cleaned.startswith("design:"):
        cleaned = cleaned[len("design:") :].strip()
    if not _VALID_DESIGN_ID_RE.match(cleaned):
        return None
    root = resolve_designed_voices_dir(base_dir)
    target = (root / cleaned).resolve()
    if target.parent != root:
        return None
    return target


def get_designed_voice_anchor_path(
    voice_id: str,
    base_dir: Optional[Path] = None,
) -> Optional[Path]:
    """Return the anchor WAV path for a designed voice when it exists."""
    folder = _anchor_dir(voice_id, base_dir)
    if folder is None:
        return None
    anchor = folder / ANCHOR_AUDIO_FILENAME
    return anchor if anchor.is_file() else None


def save_designed_voice_anchor(
    voice_id: str,
    wav_bytes: bytes,
    transcript: str,
    anchor_variant_id: str,
    duration_seconds: float,
    quality_warning: str = "",
    base_dir: Optional[Path] = None,
) -> Path:
    """Persist the anchor reference clip for a designed voice."""
    if not wav_bytes:
        raise ValueError("Anchor audio is empty.")
    folder = _anchor_dir(voice_id, base_dir)
    if folder is None:
        raise ValueError("Invalid designed voice identifier.")
    _ensure_private_dir(resolve_designed_voices_dir(base_dir))
    _ensure_private_dir(folder)
    anchor_path = folder / ANCHOR_AUDIO_FILENAME
    atomic_write_bytes(anchor_path, bytes(wav_bytes), fsync=True)
    meta = {
        "transcript": (transcript or "").strip(),
        "anchor_variant_id": (anchor_variant_id or "").strip(),
        "duration_seconds": round(float(duration_seconds or 0.0), 2),
        "quality_warning": (quality_warning or "").strip(),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    meta_path = folder / ANCHOR_META_FILENAME
    atomic_write_text(
        meta_path,
        json.dumps(meta, indent=2, ensure_ascii=False),
        fsync=True,
    )
    return anchor_path


# ─── Records ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class DesignedVoiceRecord:
    """Metadata for a user-designed voice profile.

    The consistency fields are append-only additions: older
    ``designed_voices.json`` files load cleanly with seed consistency and no
    anchor, and new saves always write the full shape.
    """

    id: str
    provider_id: str
    name: str
    instruct: str
    language_mode: str = "en"
    attributes: Dict[str, str] = field(default_factory=dict)
    created_at: str = ""
    variant_id: str = ""
    seed: Optional[int] = None
    locked: bool = False
    consistency_method: str = "seed"
    anchor_audio_filename: str = ""
    anchor_transcript: str = ""
    anchor_variant_id: str = ""
    anchor_duration_seconds: float = 0.0
    anchor_quality_warning: str = ""
    takes_history: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "DesignedVoiceRecord":
        raw_seed = raw.get("seed")
        seed: Optional[int]
        if raw_seed is None or str(raw_seed).strip() == "":
            seed = None
        else:
            try:
                seed = int(raw_seed)
            except (TypeError, ValueError):
                seed = None
        history = raw.get("takes_history")
        takes_history = (
            [dict(item) for item in history if isinstance(item, dict)]
            if isinstance(history, list)
            else []
        )
        raw_attributes = raw.get("attributes")
        attributes = (
            {str(key): str(value) for key, value in raw_attributes.items()}
            if isinstance(raw_attributes, dict)
            else {}
        )
        try:
            anchor_duration = float(raw.get("anchor_duration_seconds") or 0.0)
        except (TypeError, ValueError):
            anchor_duration = 0.0
        consistency = str(raw.get("consistency_method") or "seed").strip().lower()
        if consistency not in {"seed", "anchor"}:
            consistency = "seed"
        return cls(
            id=str(raw.get("id") or "").strip(),
            provider_id=str(raw.get("provider_id") or "").strip().lower(),
            name=str(raw.get("name") or "").strip(),
            instruct=str(raw.get("instruct") or "").strip(),
            language_mode=str(raw.get("language_mode") or "en").strip() or "en",
            attributes=attributes,
            created_at=str(raw.get("created_at") or ""),
            variant_id=str(raw.get("variant_id") or "").strip(),
            seed=seed,
            locked=bool(raw.get("locked", False)),
            consistency_method=consistency,
            anchor_audio_filename=str(raw.get("anchor_audio_filename") or "").strip(),
            anchor_transcript=str(raw.get("anchor_transcript") or "").strip(),
            anchor_variant_id=str(raw.get("anchor_variant_id") or "").strip(),
            anchor_duration_seconds=round(anchor_duration, 2),
            anchor_quality_warning=str(raw.get("anchor_quality_warning") or "").strip(),
            takes_history=takes_history,
        )


def serialize_designed_voice(
    rec: DesignedVoiceRecord,
    *,
    base_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Return a record dict plus validation and anchor status for the API."""
    data = rec.to_dict()
    audit = audit_designed_voice(rec)
    data["validation_status"] = "valid" if audit["valid"] else "needs_repair"
    data["validation_issues"] = list(audit["issues"])
    data["suggested_repair_instruct"] = audit["repaired_instruct"]
    data["suggested_repair_attributes"] = dict(audit["repaired_attributes"])
    data["has_anchor"] = get_designed_voice_anchor_path(rec.id, base_dir) is not None
    return data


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
    atomic_write_text(
        path,
        json.dumps(
            {"version": 1, "voices": [r.to_dict() for r in records]}, indent=2
        ),
        fsync=True,
    )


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


def resolve_designed_voice_generation(
    voice_spec: str,
    *,
    base_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Resolve one saved designed voice into stable synthesis parameters.

    A designed voice's identity is its saved seed (or, when locked, its anchor
    reference clip). Preview, take generation and conversion all read this one
    helper so a saved designed voice sounds the same everywhere it is played.
    Draft placeholders (``design:__draft__`` / ``design:__preload__``) carry
    no saved record and return ``None``.
    """
    raw = str(voice_spec or "").strip().lower()
    if not raw.startswith("design:"):
        return None
    if raw in {"design:__draft__", "design:__preload__"}:
        return None
    record = get_designed_voice(raw, base_dir=base_dir)
    if record is None:
        return None

    anchor_path: Optional[Path] = None
    if (record.consistency_method or "").strip().lower() == "anchor":
        anchor_path = get_designed_voice_anchor_path(record.id, base_dir=base_dir)

    seed = record.seed
    if seed is not None:
        try:
            seed = int(seed) & 0xFFFFFFFF
        except (TypeError, ValueError):
            seed = None

    return {
        "record": record,
        "instruct": (record.instruct or "").strip(),
        "seed": seed,
        "anchor_audio_path": str(anchor_path) if anchor_path is not None else "",
        "anchor_transcript": (
            str(record.anchor_transcript or "") if anchor_path is not None else ""
        ),
    }


def save_designed_voice(
    *,
    provider_id: str,
    name: str,
    instruct: str,
    language_mode: str = "en",
    attributes: Optional[Dict[str, str]] = None,
    voice_id: Optional[str] = None,
    base_dir: Optional[Path] = None,
    variant_id: Optional[str] = None,
    seed: Optional[int] = None,
    locked: Optional[bool] = None,
    consistency_method: Optional[str] = None,
    anchor_audio_filename: Optional[str] = None,
    anchor_transcript: Optional[str] = None,
    anchor_variant_id: Optional[str] = None,
    anchor_duration_seconds: Optional[float] = None,
    anchor_quality_warning: Optional[str] = None,
    takes_history: Optional[List[Dict[str, Any]]] = None,
) -> DesignedVoiceRecord:
    """Validate and save a designed voice prompt for ``provider_id``.

    Option values left as ``None`` keep an existing voice's stored value when
    ``voice_id`` updates a record, so editing a prompt never silently drops a
    seed, a lock or an anchor.
    """
    pid = (provider_id or "").strip().lower()
    clean_name = (name or "").strip()
    if not pid:
        raise ValueError("Provider ID is required.")
    if not clean_name:
        raise ValueError("Voice name is required.")

    clean_instruct = normalize_design_instruct(pid, instruct)
    if not clean_instruct:
        raise ValueError("Design prompt or attributes must not be empty.")

    if seed is not None:
        try:
            seed = int(seed)
        except (TypeError, ValueError) as exc:
            raise ValueError("Design seed must be an integer.") from exc

    path = resolve_designed_voices_path(base_dir)
    records = _read_all(path)

    existing_ids = {r.id for r in records}
    previous: Optional[DesignedVoiceRecord] = None
    if voice_id:
        target_id = voice_id.strip().lower()
        if target_id.startswith("design:"):
            target_id = target_id[len("design:") :].strip()
        if not _VALID_DESIGN_ID_RE.match(target_id):
            raise ValueError("Invalid designed voice identifier.")
        previous = next((r for r in records if r.id == target_id), None)
        records = [r for r in records if r.id != target_id]
    else:
        base_slug = _slugify(clean_name, pid)
        target_id = base_slug
        suffix = 2
        while target_id in existing_ids:
            target_id = f"{base_slug[:42]}_{suffix}"
            suffix += 1

    def _inherited(value: Any, attribute: str, default: Any) -> Any:
        if value is not None:
            return value
        if previous is not None:
            return getattr(previous, attribute)
        return default

    method = _inherited(consistency_method, "consistency_method", "seed")
    method = str(method or "seed").strip().lower()
    if method not in {"seed", "anchor"}:
        method = "seed"

    rec = DesignedVoiceRecord(
        id=target_id,
        provider_id=pid,
        name=clean_name,
        instruct=clean_instruct,
        language_mode=language_mode or "en",
        attributes=dict(attributes or {}),
        created_at=(
            previous.created_at
            if previous is not None and previous.created_at
            else datetime.now(timezone.utc).isoformat()
        ),
        variant_id=str(_inherited(variant_id, "variant_id", "") or "").strip(),
        seed=seed if seed is not None else (previous.seed if previous is not None else None),
        locked=bool(_inherited(locked, "locked", False)),
        consistency_method=method,
        anchor_audio_filename=str(
            _inherited(anchor_audio_filename, "anchor_audio_filename", "") or ""
        ).strip(),
        anchor_transcript=str(
            _inherited(anchor_transcript, "anchor_transcript", "") or ""
        ).strip(),
        anchor_variant_id=str(
            _inherited(anchor_variant_id, "anchor_variant_id", "") or ""
        ).strip(),
        anchor_duration_seconds=round(
            float(_inherited(anchor_duration_seconds, "anchor_duration_seconds", 0.0) or 0.0),
            2,
        ),
        anchor_quality_warning=str(
            _inherited(anchor_quality_warning, "anchor_quality_warning", "") or ""
        ).strip(),
        takes_history=[
            dict(item)
            for item in _inherited(takes_history, "takes_history", [])
        ],
    )
    records.append(rec)
    _write_all(path, records)
    return rec


def duplicate_designed_voice(
    voice_id: str,
    *,
    name: Optional[str] = None,
    base_dir: Optional[Path] = None,
) -> Optional[DesignedVoiceRecord]:
    """Copy a saved designed voice prompt (and its anchor) under a new name."""
    cleaned = (voice_id or "").strip().lower()
    if cleaned.startswith("design:"):
        cleaned = cleaned[len("design:") :].strip()
    records = _read_all(resolve_designed_voices_path(base_dir))
    source = next((record for record in records if record.id == cleaned), None)
    if source is None:
        return None
    duplicate = save_designed_voice(
        provider_id=source.provider_id,
        name=(name or f"{source.name} copy"),
        instruct=source.instruct,
        language_mode=source.language_mode,
        attributes=source.attributes,
        base_dir=base_dir,
        variant_id=source.variant_id,
        seed=source.seed,
        locked=source.locked,
        consistency_method=source.consistency_method,
        anchor_audio_filename=source.anchor_audio_filename,
        anchor_transcript=source.anchor_transcript,
        anchor_variant_id=source.anchor_variant_id,
        anchor_duration_seconds=source.anchor_duration_seconds,
        anchor_quality_warning=source.anchor_quality_warning,
        takes_history=source.takes_history,
    )
    source_anchor = get_designed_voice_anchor_path(source.id, base_dir)
    if source_anchor is not None:
        target_folder = _anchor_dir(duplicate.id, base_dir)
        if target_folder is not None:
            _ensure_private_dir(resolve_designed_voices_dir(base_dir))
            _ensure_private_dir(target_folder)
            target = target_folder / source_anchor.name
            atomic_write_bytes(target, source_anchor.read_bytes(), fsync=True)
            source_meta = source_anchor.parent / ANCHOR_META_FILENAME
            if source_meta.is_file():
                meta_target = target_folder / ANCHOR_META_FILENAME
                atomic_write_bytes(meta_target, source_meta.read_bytes(), fsync=True)
    return duplicate


def delete_designed_voice(voice_id: str, *, base_dir: Optional[Path] = None) -> bool:
    """Delete a saved designed voice by ID and remove its anchor folder."""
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
    folder = _anchor_dir(cleaned, base_dir)
    if folder is not None and folder.is_dir():
        try:
            shutil.rmtree(folder)
        except OSError:
            pass
    return True


def _engine_design_entry(engine) -> Optional[Dict[str, Any]]:
    design_variants = [
        variant
        for variant in engine.variants
        if variant_supports(variant, CAPABILITY_VOICE_DESIGN)
    ]
    if engine.design_spec is None and not design_variants:
        return None

    entry: Dict[str, Any] = (
        engine.design_spec.to_dict()
        if engine.design_spec is not None
        else {
            "mode": "unsupported",
            "attribute_groups": {},
            "group_labels": {},
            "separators": {},
            "mutually_exclusive_groups": False,
            "presets": [],
        }
    )
    anchor_variant_id = next(
        (variant.anchor_variant_id for variant in design_variants if variant.anchor_variant_id),
        "",
    )
    anchor_variant = engine.variant(anchor_variant_id) if anchor_variant_id else None
    entry.update(
        {
            "engine_id": engine.id,
            "engine_name": engine.name,
            "variants": [
                {
                    "id": variant.id,
                    "name": variant.name,
                    "supports_seed": variant.supports_seed,
                    "supports_reference_anchor": variant.supports_reference_anchor,
                    "anchor_variant_id": variant.anchor_variant_id,
                    "anchor_variant_name": (
                        engine.variant(variant.anchor_variant_id).name
                        if variant.anchor_variant_id
                        and engine.variant(variant.anchor_variant_id) is not None
                        else ""
                    ),
                }
                for variant in design_variants
            ],
            "supports_seed": any(variant.supports_seed for variant in design_variants),
            "supports_reference_anchor": any(
                variant.supports_reference_anchor for variant in design_variants
            ),
            "anchor_variant_id": anchor_variant_id,
            "anchor_variant_name": anchor_variant.name if anchor_variant else "",
        }
    )
    return entry


def get_design_schema() -> Dict[str, Any]:
    """Return structured validation options for Voice Designer UI controls.

    The ``omnivoice`` and ``presets`` keys stay for the existing designer
    widgets. ``engines`` carries every design-capable engine straight from the
    manifest, including its variants, seed support and anchor variant.
    """
    engines: Dict[str, Any] = {}
    for engine in ENGINE_MANIFESTS:
        entry = _engine_design_entry(engine)
        if entry is not None:
            engines[engine.id] = entry
    return {
        "omnivoice": {
            "en": {name: list(tokens) for name, tokens in OMNIVOICE_ATTRIBUTE_GROUPS_EN.items()},
            "zh": {name: list(tokens) for name, tokens in OMNIVOICE_ATTRIBUTE_GROUPS_ZH.items()},
        },
        "presets": [dict(preset) for preset in AUDIOBOOK_STYLE_PRESETS],
        "engines": engines,
    }


__all__ = [
    "ANCHOR_AUDIO_FILENAME",
    "ANCHOR_META_FILENAME",
    "AUDIOBOOK_STYLE_PRESETS",
    "DesignedVoiceRecord",
    "OMNIVOICE_ATTRIBUTE_GROUPS_EN",
    "OMNIVOICE_ATTRIBUTE_GROUPS_ZH",
    "OMNIVOICE_VALID_EN",
    "OMNIVOICE_VALID_ZH",
    "audit_designed_voice",
    "delete_designed_voice",
    "duplicate_designed_voice",
    "get_design_schema",
    "get_designed_voice",
    "get_designed_voice_anchor_path",
    "list_designed_voices",
    "normalize_design_instruct",
    "normalize_freeform_instruct",
    "normalize_maya1_instruct",
    "normalize_runtime_instruct",
    "normalize_voxcpm2_instruct",
    "resolve_designed_voice_generation",
    "resolve_designed_voices_dir",
    "resolve_designed_voices_path",
    "save_designed_voice",
    "save_designed_voice_anchor",
    "serialize_designed_voice",
    "validate_omnivoice_instruct",
]
