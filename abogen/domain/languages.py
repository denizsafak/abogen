"""Canonical language-code mapping shared across providers and models.

Model manifests and API providers use slightly different codes for the same
spoken language (for example Kokoro's ``en-US``/``pt-BR`` versus the
``en``/``pt`` used by most other engines). This module provides the backend
half of the unified language system: normalize codes, compare equivalent
base languages and map a selected language to a provider-supported code
instead of leaving a stale unsupported value behind.
"""

from __future__ import annotations

import re
from typing import Iterable, List

_LANGUAGE_CODE_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})*$")

# ISO 639-2 and legacy aliases mapped to the canonical base language code.
LANGUAGE_BASE_ALIASES: dict[str, str] = {
    "eng": "en",
    "spa": "es",
    "fra": "fr",
    "fre": "fr",
    "deu": "de",
    "ger": "de",
    "ita": "it",
    "jpn": "ja",
    "kor": "ko",
    "por": "pt",
    "rus": "ru",
    "ara": "ar",
    "hin": "hi",
    "tur": "tr",
    "zho": "zh",
    "chi": "zh",
    "cmn": "zh",
    "nld": "nl",
    "dut": "nl",
    "pol": "pl",
    "swe": "sv",
    "ukr": "uk",
    "vie": "vi",
    "ind": "id",
    "in": "id",
    "ces": "cs",
    "cze": "cs",
    "dan": "da",
    "fin": "fi",
    "ell": "el",
    "gre": "el",
    "hun": "hu",
    "nor": "no",
    "nb": "no",
    "nn": "no",
    "ron": "ro",
    "rum": "ro",
    "slk": "sk",
    "slo": "sk",
    "slv": "sl",
    "bul": "bg",
    "hrv": "hr",
    "est": "et",
    "lav": "lv",
    "lit": "lt",
    "heb": "he",
    "iw": "he",
    "msa": "ms",
    "may": "ms",
    "swa": "sw",
    "tha": "th",
    "fas": "fa",
    "per": "fa",
    "urd": "ur",
    "ben": "bn",
    "tam": "ta",
    "mya": "my",
    "bur": "my",
    "khm": "km",
    "lao": "lo",
    "tgl": "tl",
    "fil": "tl",
    "ji": "yi",
}


def normalize_language_code(raw: object) -> str:
    """Normalize a language code (case, underscores and aliases)."""
    text = str(raw or "").strip().replace("_", "-")
    if not text:
        return ""
    lower = text.lower()
    if lower in {"auto", "na", "multilingual"}:
        return "na"
    if not _LANGUAGE_CODE_RE.match(lower):
        return ""
    first, *rest = lower.split("-")
    base = LANGUAGE_BASE_ALIASES.get(first, first)
    if not base:
        return ""
    if not rest:
        return base
    regions = [part.upper() if len(part) == 2 else part for part in rest]
    return "-".join([base, *regions])


def language_base_key(code: object) -> str:
    """Canonical base language key (``en-US``/``en-GB``/``en`` -> ``en``)."""
    normalized = normalize_language_code(code)
    if not normalized or normalized == "na":
        return normalized
    return normalized.split("-")[0]


def resolve_supported_language(
    current_language: object,
    supported_codes: Iterable[object],
    *,
    default: str = "en-US",
) -> str:
    """Map ``current_language`` onto one supported provider language code.

    Exact code matches win, then the equivalent base language (so ``en-US``
    maps to ``en`` and vice versa). A language the provider does not support
    falls back to that provider's English option, or its first language.
    """
    codes: List[str] = []
    seen: set[str] = set()
    for raw in supported_codes:
        normalized = normalize_language_code(raw)
        if not normalized or normalized == "na":
            continue
        key = normalized.lower()
        if key in seen:
            continue
        seen.add(key)
        codes.append(normalized)
    if not codes:
        return normalize_language_code(current_language) or default

    wanted = normalize_language_code(current_language)
    if wanted and wanted != "na":
        exact = next((code for code in codes if code.lower() == wanted.lower()), None)
        if exact:
            return exact
        base = language_base_key(wanted)
        same_base = [code for code in codes if language_base_key(code) == base]
        if same_base:
            generic = next(
                (code for code in same_base if "-" not in code),
                None,
            )
            return generic or same_base[0]
    english = next((code for code in codes if language_base_key(code) == "en"), None)
    return english or codes[0]
