import json
import os
from typing import Any, Dict, Iterable, List, Tuple

from abogen.domain.enums import Language
from abogen.tts_plugin.utils import get_voices, is_plugin_registered
from abogen.utils import get_user_config_path


def _get_profiles_path():
    config_path = get_user_config_path()
    config_dir = os.path.dirname(config_path)
    return os.path.join(config_dir, "voice_profiles.json")


def load_profiles():
    """Load all voice profiles from JSON file."""
    path = _get_profiles_path()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                # always expect abogen_voice_profiles wrapper
                if isinstance(data, dict) and "abogen_voice_profiles" in data:
                    return data["abogen_voice_profiles"]
                # fallback: treat as profiles dict
                if isinstance(data, dict):
                    return data
        except Exception:
            return {}
    return {}


def save_profiles(profiles):
    """Save all voice profiles to JSON file."""
    path = _get_profiles_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        # always save with abogen_voice_profiles wrapper
        json.dump({"abogen_voice_profiles": profiles}, f, indent=2)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def delete_profile(name):
    """Remove a profile by name."""
    profiles = load_profiles()
    if name in profiles:
        del profiles[name]
        save_profiles(profiles)


def reorder_profiles(ordered_names):
    """Rewrite the profiles file with ``ordered_names`` first, in that order.

    The saved-mixes list order is the key order of the JSON object itself
    (no separate numbering/order field): names not mentioned keep their
    relative order after the mentioned ones. Unknown names are ignored.
    Returns the reordered profiles dict.
    """
    profiles = load_profiles()
    if not profiles:
        return profiles
    reordered = {}
    for name in ordered_names or []:
        if name in profiles and name not in reordered:
            reordered[name] = profiles[name]
    for key, value in profiles.items():
        if key not in reordered:
            reordered[key] = value
    if list(reordered.keys()) != list(profiles.keys()):
        save_profiles(reordered)
    return reordered


def duplicate_profile(src, dest):
    """Duplicate an existing profile."""
    profiles = load_profiles()
    if src in profiles and dest:
        profiles[dest] = profiles[src]
        save_profiles(profiles)


def export_profiles(export_path):
    """Export all profiles to specified JSON file."""
    profiles = load_profiles()
    with open(export_path, "w", encoding="utf-8") as f:
        json.dump({"abogen_voice_profiles": profiles}, f, indent=2)


def serialize_profiles() -> Dict[str, Dict[str, Iterable[Tuple[str, float]]]]:
    """Return profiles in canonical dictionary form."""
    return load_profiles()


def _normalize_supertonic_voice(value: Any) -> str:
    raw = str(value or "").strip().upper()
    supertonic_voices = get_voices("supertonic")
    return raw if raw in supertonic_voices else "M1"


def _coerce_supertonic_steps(value: Any) -> int:
    try:
        steps = int(value)
    except (TypeError, ValueError):
        return 8
    return max(2, min(15, steps))


def _coerce_profile_speed(value: Any) -> float:
    try:
        speed = float(value)
    except (TypeError, ValueError):
        return 1.05
    return max(0.7, min(2.0, speed))


def normalize_profile_entry(entry: Any) -> Dict[str, Any]:
    """Normalize a stored profile entry.

    Backwards compatible:
    - Legacy/PyQt Kokoro entries: {language, voices} (preserves language if present)
    - Web UI Kokoro mixes: {provider, voices} (omits language when not provided)
    - Supertonic entries: include provider + voice + steps + speed.
    """

    if not isinstance(entry, dict):
        return {}

    provider = str(entry.get("provider") or "kokoro").strip().lower()
    if not is_plugin_registered(provider):
        provider = "kokoro"

    raw_language = entry.get("language")
    language = str(raw_language).strip().lower() if isinstance(raw_language, str) else ""

    if provider == "supertonic":
        out: Dict[str, Any] = {
            "provider": "supertonic",
            "language": language or "a",
            "voice": _normalize_supertonic_voice(
                entry.get("voice") or entry.get("voice_name") or entry.get("name")
            ),
            "total_steps": _coerce_supertonic_steps(
                entry.get("total_steps")
                or entry.get("supertonic_total_steps")
                or entry.get("quality")
            ),
            # Legacy profiles may carry "supertonic_speed"; it is the
            # per-profile speed, unrelated to the retired global setting.
            "speed": _coerce_profile_speed(
                entry.get("speed") or entry.get("supertonic_speed")
            ),
        }
        return out

    voices = _normalize_voice_entries(entry.get("voices", []))
    if not voices:
        return {}
    result: Dict[str, Any] = {
        "provider": "kokoro",
        "voices": voices,
    }
    if language:
        result["language"] = language
    return result


def _normalize_voice_entries(entries: Iterable) -> List[Tuple[str, float]]:
    normalized: List[Tuple[str, float]] = []
    kokoro_voices = get_voices("kokoro")
    for item in entries or []:
        if isinstance(item, dict):
            voice = item.get("id") or item.get("voice")
            weight = item.get("weight")
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            voice, weight = item[0], item[1]
        else:
            continue
        if voice not in kokoro_voices:
            continue
        if weight is None:
            continue
        try:
            weight_val = float(weight)
        except (TypeError, ValueError):
            continue
        if weight_val <= 0:
            continue
        normalized.append((voice, weight_val))
    return normalized


def normalize_voice_entries(entries: Iterable) -> List[Tuple[str, float]]:
    """Public helper to normalize voice-weight pairs from arbitrary payloads."""

    return _normalize_voice_entries(entries)


def save_profile(name: str, *, language: str | None = None, voices: Iterable) -> None:
    """Persist a single profile after validating its data."""

    name = (name or "").strip()
    if not name:
        raise ValueError("Profile name is required")

    normalized = _normalize_voice_entries(voices)
    if not normalized:
        raise ValueError("At least one voice with a weight above zero is required")

    profiles = load_profiles()
    entry: Dict[str, Any] = {"provider": "kokoro", "voices": normalized}
    if isinstance(language, Language):
        entry["language"] = language.value
    elif isinstance(language, str) and language.strip():
        entry["language"] = language.strip()
    profiles[name] = entry
    save_profiles(profiles)


def resolve_web_effective_language(
    requested_language: Any,
    app_language: Any = None,
) -> str:
    """Single backend rule for web/API synthesis, preview, and Reader.

    Custom mixes never override the spoken language in the web UI; every
    call uses the explicitly requested language or falls back to the
    current app ``language`` setting (never a mix's stored ``language``).
    """
    if isinstance(requested_language, Language):
        return requested_language.value
    req = str(requested_language or "").strip()
    if req:
        return req
    if isinstance(app_language, Language):
        return app_language.value
    app_lang = str(app_language or "").strip()
    return app_lang or Language.EN_US.value


def resolve_profile_language(entry: Any) -> Language:
    """Resolve a profile's stored language to a Language enum.

    New profiles store ISO codes (Language enum values); legacy profiles may
    store kokoro letter codes ("a", "b", ...). Unparseable values fall back
    to EN_US.
    """

    raw = entry.get("language") if isinstance(entry, dict) else None
    if isinstance(raw, Language):
        return raw
    text = str(raw or "").strip()
    if not text:
        return Language.EN_US
    try:
        return Language.from_str(text)
    except ValueError:
        from plugins.kokoro.engine import language_for_code

        return language_for_code(text)


def remove_profile(name: str) -> None:
    delete_profile(name)


def import_profiles_detailed(
    data: Any,
    *,
    replace_existing: bool = False,
) -> Dict[str, Any]:
    """Validate and merge profiles from wrapped, flat, or single-profile JSON payloads.

    Returns ``{"imported": [...], "skipped": [...], "conflicts": [...], "errors": [...]}``.
    Raises ``ValueError`` when the payload is malformed or contains zero valid profiles.
    """
    if not isinstance(data, dict):
        raise ValueError("Voice mix file must contain a JSON object.")

    raw_map: Any = data
    if "abogen_voice_profiles" in data:
        raw_map = data["abogen_voice_profiles"]
    elif "voices" in data and ("name" in data or "language" in data or "provider" in data):
        # Single-profile object form: {"name": "...", "language": "a", "voices": [...]}
        single_name = str(data.get("name") or "Imported Mix").strip()
        raw_map = {single_name: data}

    if not isinstance(raw_map, dict) or not raw_map:
        raise ValueError("No voice mixes found in this file.")

    current = load_profiles()
    imported: List[str] = []
    skipped: List[str] = []
    conflicts: List[str] = []
    errors: List[str] = []
    candidates: Dict[str, Dict[str, Any]] = {}

    for raw_name, entry in raw_map.items():
        name = str(raw_name or "").strip()
        if not name:
            errors.append("Skipped an entry with an empty mix name.")
            continue
        normalized = normalize_profile_entry(entry)
        if not normalized:
            errors.append(f"Mix '{name}' has no valid voice weights.")
            continue
        if name in current and not replace_existing:
            conflicts.append(name)
            skipped.append(name)
            continue
        candidates[name] = normalized

    if not candidates and not conflicts:
        raise ValueError(errors[0] if errors else "No valid Kokoro voice mixes were found.")

    if candidates:
        current.update(candidates)
        save_profiles(current)
        imported.extend(candidates.keys())

    return {
        "imported": imported,
        "skipped": skipped,
        "conflicts": conflicts,
        "errors": errors,
    }


def import_profiles_data(data: Dict, *, replace_existing: bool = False) -> List[str]:
    """Merge profiles from a dictionary structure and persist them.

    Returns the list of profile names that were added or updated.
    """
    result = import_profiles_detailed(data, replace_existing=replace_existing)
    return list(result["imported"])


def export_profiles_payload(names: Iterable[str] | None = None) -> Dict[str, Dict]:
    """Return profiles limited to the provided names for download/export."""

    profiles = load_profiles()
    if names is None:
        subset = profiles
    else:
        subset = {name: profiles[name] for name in names if name in profiles}
    return {"abogen_voice_profiles": subset}
