"""Kokoro language/voice helpers shared across hosts.

Kokoro's voice ids encode their language and gender in a short prefix, while
the engine runtime accepts single-letter language codes. These helpers live in
the domain so PyQt, the web UI and generated engine metadata share one mapping
without importing a built-in plugin package.
"""

from __future__ import annotations

from typing import Any, List

from abogen.domain.enums import Language

_LANG_MAP = {
    "en-US": "a",
    "en-GB": "b",
    "es": "e",
    "fr": "f",
    "hi": "h",
    "it": "i",
    "ja": "j",
    "pt-BR": "p",
    "zh": "z",
}
_CODE_MAP = {value: key for key, value in _LANG_MAP.items()}


def engine_language(lang: Any) -> str:
    """Return Kokoro's single-letter language code for a Language value."""
    raw = lang.value if hasattr(lang, "value") else str(lang or "")
    return _LANG_MAP.get(raw, "a")


def language_for_code(code: Any) -> Language:
    """Return the Language enum for a Kokoro single-letter language code."""
    value = _CODE_MAP.get(str(code or "").strip()[:1].lower(), "en-US")
    try:
        return Language.from_str(value)
    except Exception:
        return Language.EN_US


def language_for_voice_id(voice_id: Any) -> Language:
    """Infer a Kokoro voice's language from its voice-id prefix."""
    return language_for_code(str(voice_id or "")[:1])


def supported_languages() -> List[Language]:
    """Return every Kokoro language in display order."""
    return [Language.from_str(value) for value in _LANG_MAP]


def voice_gender(voice_id: Any) -> str:
    """Return ``female``, ``male`` or ``""`` from a Kokoro voice-id prefix."""
    text = str(voice_id or "").strip()
    prefix = text.split("_", 1)[0]
    if len(prefix) < 2:
        return ""
    marker = prefix[1].lower()
    if marker == "f":
        return "female"
    if marker == "m":
        return "male"
    return ""


def voice_tags(voice_id: Any) -> tuple[str, ...]:
    """Return the language and gender tags used by the voice catalog."""
    lang = language_for_voice_id(voice_id)
    tags: list[str] = [lang.value.split("-", 1)[0]]
    gender = voice_gender(voice_id)
    if gender:
        tags.append(gender)
    return tuple(tags)


__all__ = [
    "engine_language",
    "language_for_code",
    "language_for_voice_id",
    "supported_languages",
    "voice_gender",
    "voice_tags",
]
