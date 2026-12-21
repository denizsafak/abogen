"""Canonical language-code mapping shared across providers and models.

Model manifests and API providers use slightly different codes for the same
spoken language (for example Kokoro's ``en-US``/``pt-BR`` versus the
``en``/``pt`` used by most other engines). This module provides the backend
half of the unified language system: normalize codes, compare equivalent
base languages and map a selected language to a provider-supported code
instead of leaving a stale unsupported value behind.
"""

from __future__ import annotations

import csv
from functools import lru_cache
from pathlib import Path
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from abogen.constants import LANGUAGE_LABELS

_LANGUAGE_CODE_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})*$")
_MULTILINGUAL_COUNT_RE = re.compile(r"^\d+\+?\s*languages?$", re.IGNORECASE)
_ZH_DIALECT_LABELS: Dict[str, str] = {
    "anhui": "Anhui Chinese",
    "fujian": "Fujian Chinese",
    "gansu": "Gansu Chinese",
    "guizhou": "Guizhou Chinese",
    "hebei": "Hebei Chinese",
    "henan": "Henan Chinese",
    "hubei": "Hubei Chinese",
    "hunan": "Hunan Chinese",
    "jiangxi": "Jiangxi Chinese",
    "liaoning": "Liaoning Chinese",
    "minnan": "Minnan Chinese",
    "ningxia": "Ningxia Chinese",
    "shaanxi": "Shaanxi Chinese",
    "shandong": "Shandong Chinese",
    "shanghai": "Shanghainese Chinese",
    "shanxi": "Shanxi Chinese",
    "sichuan": "Sichuanese Chinese",
    "tianjin": "Tianjin Chinese",
    "wenzhou": "Wenzhou Chinese",
    "wu": "Wu Chinese",
    "yunnan": "Yunnan Chinese",
}

# Full English language names mapped to canonical ISO codes (used by specs
# like fireredtts3 that declare "Chinese", "English", etc.).
LANGUAGE_NAME_ALIASES: dict[str, str] = {
    "english": "en",
    "american english": "en-US",
    "british english": "en-GB",
    "spanish": "es",
    "french": "fr",
    "german": "de",
    "italian": "it",
    "japanese": "ja",
    "korean": "ko",
    "portuguese": "pt",
    "brazilian portuguese": "pt-BR",
    "russian": "ru",
    "arabic": "ar",
    "hindi": "hi",
    "turkish": "tr",
    "chinese": "zh",
    "mandarin": "zh",
    "mandarin chinese": "zh",
    "cantonese": "yue",
    "dutch": "nl",
    "polish": "pl",
    "swedish": "sv",
    "ukrainian": "uk",
    "vietnamese": "vi",
    "indonesian": "id",
    "czech": "cs",
    "danish": "da",
    "finnish": "fi",
    "greek": "el",
    "hungarian": "hu",
    "norwegian": "no",
    "norwegian bokmal": "nb",
    "romanian": "ro",
    "slovak": "sk",
    "slovenian": "sl",
    "bulgarian": "bg",
    "croatian": "hr",
    "serbian": "sr",
    "estonian": "et",
    "latvian": "lv",
    "lithuanian": "lt",
    "hebrew": "he",
    "malay": "ms",
    "swahili": "sw",
    "thai": "th",
    "persian": "fa",
    "farsi": "fa",
    "urdu": "ur",
    "bengali": "bn",
    "tamil": "ta",
    "burmese": "my",
    "khmer": "km",
    "lao": "lo",
    "tagalog": "tl",
    "filipino": "tl",
    "catalan": "ca",
    "belarusian": "be",
    "georgian": "ka",
    "macedonian": "mk",
    "nepali": "ne",
    "punjabi": "pa",
}

LANGUAGE_DEFAULT_COUNTRY: dict[str, str] = {
    "na": "na",
    "auto": "na",
    "en": "us",
    "en-US": "us",
    "en-GB": "gb",
    "es": "es",
    "es-ES": "es",
    "es-MX": "mx",
    "fr": "fr",
    "fr-FR": "fr",
    "de": "de",
    "it": "it",
    "pt": "pt",
    "pt-PT": "pt",
    "pt-BR": "br",
    "zh": "cn",
    "zh-CN": "cn",
    "zh-TW": "tw",
    "zh-HK": "hk",
    "zh-Sichuan": "cn",
    "yue": "hk",
    "ja": "jp",
    "ko": "kr",
    "hi": "in",
    "pa": "in",
    "ta": "in",
    "bn": "bd",
    "ur": "pk",
    "ne": "np",
    "be": "by",
    "ka": "ge",
    "mk": "mk",
    "sr": "rs",
    "hr": "hr",
    "sl": "si",
    "sk": "sk",
    "cs": "cz",
    "et": "ee",
    "lt": "lt",
    "lv": "lv",
    "bg": "bg",
    "ro": "ro",
    "hu": "hu",
    "el": "gr",
    "he": "il",
    "fa": "ir",
    "ar": "sa",
    "arb": "sa",
    "ar-SA": "sa",
    "ar-AE": "ae",
    "ar-MSA": "sa",
    "cmn": "cn",
    "fil": "ph",
    "tr": "tr",
    "uk": "ua",
    "ru": "ru",
    "pl": "pl",
    "nl": "nl",
    "sv": "se",
    "da": "dk",
    "fi": "fi",
    "no": "no",
    "nb": "no",
    "id": "id",
    "ms": "my",
    "th": "th",
    "vi": "vn",
    "my": "mm",
    "km": "kh",
    "lo": "la",
    "tl": "ph",
    "sw": "ke",
    "ca": "es",
}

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
    """Normalize a language code or English language name (case, underscores, aliases)."""
    text = str(raw or "").strip()
    if not text:
        return ""
    lower_raw = text.lower()
    if lower_raw in {"auto", "na", "multilingual"}:
        return "na"
    if lower_raw in LANGUAGE_NAME_ALIASES:
        return LANGUAGE_NAME_ALIASES[lower_raw]
    text = text.replace("_", "-")
    lower = text.lower()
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


def country_for_language(code: object) -> str:
    """Return the canonical flag country key (or ``"na"`` for multilingual)."""
    raw = str(code or "").strip()
    if not raw:
        return "na"
    normalized = normalize_language_code(raw)
    if not normalized or normalized == "na":
        return "na"
    if normalized in LANGUAGE_DEFAULT_COUNTRY:
        return LANGUAGE_DEFAULT_COUNTRY[normalized]
    lower_map = {k.lower(): v for k, v in LANGUAGE_DEFAULT_COUNTRY.items()}
    if normalized.lower() in lower_map:
        return lower_map[normalized.lower()]
    base = normalized.split("-", 1)[0]
    if base in LANGUAGE_DEFAULT_COUNTRY:
        return LANGUAGE_DEFAULT_COUNTRY[base]
    parts = normalized.split("-")
    if len(parts) > 1 and len(parts[1]) == 2 and parts[1].isalpha():
        return parts[1].lower()
    return "na"


_OMNIVOICE_LANGUAGES_TSV = (
    Path(__file__).resolve().parents[1] / "resources" / "omnivoice_languages.tsv"
)

#: Cross-code equivalences where one engine uses an ISO 639-3 macrolanguage or
#: regional code (e.g. OmniVoice ``arb`` / ``fil``) while others use ISO 639-1.
_EQUIVALENT_BASE_GROUPS: Dict[str, str] = {
    "arb": "ar",
    "ar": "ar",
    "fil": "tl",
    "tl": "tl",
    "nb": "no",
    "nn": "no",
    "no": "no",
}


@lru_cache(maxsize=1)
def load_omnivoice_languages() -> Tuple[Dict[str, Any], ...]:
    """Load the bundled 646-language OmniVoice catalog (Apache-2.0 upstream metadata)."""
    if not _OMNIVOICE_LANGUAGES_TSV.is_file():
        return ()
    entries: List[Dict[str, Any]] = []
    seen: set[str] = set()
    try:
        with _OMNIVOICE_LANGUAGES_TSV.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle, delimiter="\t")
            for row in reader:
                code = str(row.get("language_id") or "").strip()
                label = str(row.get("language_name") or "").strip()
                iso3 = str(row.get("iso_639_3_id") or "").strip()
                dur_raw = str(row.get("train_data_duration") or "0").strip()
                native = str(row.get("native_name") or "").strip() or label
                if not code or not label:
                    continue
                key = code.lower()
                if key in seen:
                    continue
                seen.add(key)
                try:
                    duration = float(dur_raw)
                except ValueError:
                    duration = 0.0
                entries.append(
                    {
                        "code": code,
                        "label": label,
                        "native_name": native,
                        "iso639_3": iso3 or code,
                        "duration_hours": duration,
                    }
                )
    except OSError:
        return ()
    entries.sort(key=lambda item: (item["label"].lower(), item["code"].lower()))
    return tuple(entries)


@lru_cache(maxsize=1)
def _omnivoice_indexes() -> Tuple[Dict[str, str], Dict[str, str], Dict[str, str], Dict[str, str]]:
    """Return ``(label_by_code, code_by_iso3, code_by_name, native_by_code)`` for OmniVoice."""
    label_by_code: Dict[str, str] = {}
    code_by_iso3: Dict[str, str] = {}
    code_by_name: Dict[str, str] = {}
    native_by_code: Dict[str, str] = {}
    for item in load_omnivoice_languages():
        code = str(item["code"])
        label = str(item["label"])
        native = str(item.get("native_name") or label)
        iso3 = str(item["iso639_3"])
        label_by_code[code.lower()] = label
        native_by_code[code.lower()] = native
        if iso3:
            label_by_code.setdefault(iso3.lower(), label)
            native_by_code.setdefault(iso3.lower(), native)
            code_by_iso3.setdefault(iso3.lower(), code)
        code_by_name.setdefault(label.lower(), code)
        if native:
            code_by_name.setdefault(native.lower(), code)
    # Alias ISO 639-1 equivalents so ar/tl resolve to Standard Arabic / Filipino native names.
    if "arb" in native_by_code:
        native_by_code.setdefault("ar", "العربية")
    if "fil" in native_by_code:
        native_by_code.setdefault("tl", "Tagalog")
    return label_by_code, code_by_iso3, code_by_name, native_by_code


@lru_cache(maxsize=1)
def omnivoice_language_codes() -> frozenset[str]:
    """Return the set of all 646 OmniVoice language IDs."""
    return frozenset(str(item["code"]).lower() for item in load_omnivoice_languages())


def omnivoice_label_for_code(code: object) -> str:
    """Look up a human-readable language name from the 646-language OmniVoice table."""
    key = str(code or "").strip().lower().replace("_", "-")
    if not key:
        return ""
    label_by_code, _, _, _ = _omnivoice_indexes()
    return label_by_code.get(key) or label_by_code.get(key.split("-", 1)[0]) or ""


def native_name_for_code(code: object) -> str:
    """Return the native endonym for a language code from the single language catalog."""
    key = str(code or "").strip().lower().replace("_", "-")
    if not key or key in {"na", "auto", "all"}:
        return ""
    _, _, _, native_by_code = _omnivoice_indexes()
    base = key.split("-", 1)[0]
    return native_by_code.get(key) or native_by_code.get(base) or ""


def language_label(code: object) -> str:
    """Single source of truth for resolving any language code to a human-readable name."""
    raw = str(code or "").strip()
    if not raw:
        return ""
    normalized = normalize_language_code(raw) or raw
    return _label_for_code(normalized, raw)


def language_equivalence_key(code: object) -> str:
    """Canonical equivalence group key (``ar``/``arb`` -> ``ar``, ``tl``/``fil`` -> ``tl``)."""
    base = language_base_key(code)
    return _EQUIVALENT_BASE_GROUPS.get(base, base)


def resolve_omnivoice_language(raw: object) -> str:
    """Resolve an Abogen language code, ISO 639-3 code, or name to an OmniVoice ID."""
    text = str(raw or "").strip()
    if not text:
        return ""
    lower = text.lower().replace("_", "-")
    if lower in {"auto", "na", "multilingual"}:
        return ""
    _, code_by_iso3, code_by_name, _ = _omnivoice_indexes()
    # Direct OmniVoice language_id match (covers all 646 IDs including arb, fil, kab, arz, yue)
    if lower in omnivoice_language_codes():
        return lower
    # Exact English name match from the 646-language catalog
    if lower in code_by_name:
        return code_by_name[lower]
    # Explicit Abogen -> OmniVoice cross-code overrides
    base = lower.split("-", 1)[0]
    if base in {"ar", "ara"}:
        return "arb"
    if base in {"tl", "tgl", "fil"}:
        return "fil"
    if base in {"zlm", "msa", "may", "ms"}:
        return "ms"
    if base in {"zh", "zho", "chi", "cmn"}:
        return "zh"
    if base in code_by_iso3:
        return code_by_iso3[base]
    normalized = normalize_language_code(text)
    norm_base = normalized.split("-", 1)[0].lower() if normalized else base
    if norm_base in {"ar"}:
        return "arb"
    if norm_base in {"tl"}:
        return "fil"
    if norm_base in code_by_iso3:
        return code_by_iso3[norm_base]
    return norm_base or lower


def _label_for_code(code: str, raw: str = "") -> str:
    if code in LANGUAGE_LABELS:
        return LANGUAGE_LABELS[code]
    lower_labels = {k.lower(): v for k, v in LANGUAGE_LABELS.items()}
    if code.lower() in lower_labels:
        return lower_labels[code.lower()]
    omni_label = omnivoice_label_for_code(code)
    if omni_label:
        return omni_label
    if code.lower().startswith("zh-"):
        sub = code.split("-", 1)[1].lower()
        if sub in _ZH_DIALECT_LABELS:
            return _ZH_DIALECT_LABELS[sub]
        return f"Chinese ({code.split('-', 1)[1].title()})"
    base = code.split("-", 1)[0]
    if base in LANGUAGE_LABELS:
        if "-" in code:
            region = code.split("-", 1)[1]
            return f"{LANGUAGE_LABELS[base]} ({region})"
        return LANGUAGE_LABELS[base]
    cleaned = str(raw or code).strip()
    if cleaned and len(cleaned) > 3 and cleaned.lower() != code.lower():
        return cleaned.title()
    return code.upper() if len(code) <= 3 else code


def describe_language(raw: object) -> Optional[Dict[str, Any]]:
    """Return a structured display record ``{code, label, country, multilingual}``."""
    text = str(raw or "").strip()
    if not text:
        return None
    lower = text.lower()
    if _MULTILINGUAL_COUNT_RE.match(lower):
        omni_count = len(load_omnivoice_languages())
        label = (
            f"{omni_count} languages"
            if lower.startswith("600+") and omni_count >= 600
            else text
        )
        return {
            "code": "na",
            "label": label,
            "country": "na",
            "multilingual": True,
        }
    if lower == "auto":
        return {
            "code": "na",
            "label": "Auto-detect (multilingual)",
            "country": "na",
            "multilingual": True,
        }
    if lower in {"na", "multilingual"}:
        return {
            "code": "na",
            "label": "Multilingual",
            "country": "na",
            "multilingual": True,
        }
    if lower == "zh dialects":
        return {
            "code": "zh",
            "label": "Chinese (dialects)",
            "country": "cn",
            "multilingual": False,
        }
    normalized = normalize_language_code(text)
    if not normalized:
        return {
            "code": lower,
            "label": text,
            "country": "na",
            "multilingual": True if "language" in lower else False,
        }
    label = _label_for_code(normalized, text)
    native = native_name_for_code(normalized)
    record: Dict[str, Any] = {
        "code": normalized,
        "label": label,
        "country": country_for_language(normalized),
        "multilingual": normalized == "na",
    }
    if native and native.lower() != label.lower():
        record["native_name"] = native
    return record


def describe_languages(
    raw_items: Iterable[object],
    *,
    collapse_dialects: bool = True,
) -> List[Dict[str, Any]]:
    """Normalize, deduplicate and label a model's declared languages."""
    items: List[Dict[str, Any]] = []
    seen_codes: Dict[str, int] = {}
    dialect_count = 0
    has_base_zh = False
    raw_list = [str(item or "").strip() for item in (raw_items or ()) if str(item or "").strip()]
    for raw in raw_list:
        lower = raw.lower().replace("_", "-")
        if lower == "zh" or lower == "chinese" or lower == "mandarin" or lower == "zh-cn":
            has_base_zh = True
            break
    for raw in raw_list:
        entry = describe_language(raw)
        if entry is None:
            continue
        code = str(entry["code"])
        code_lower = code.lower()
        if collapse_dialects and has_base_zh and code_lower.startswith("zh-"):
            sub = code_lower.split("-", 1)[1]
            if sub in _ZH_DIALECT_LABELS or sub not in {"cn", "tw", "hk"}:
                dialect_count += 1
                continue
        if code_lower == "na":
            key = f"na:{entry['label'].lower()}"
        else:
            key = code_lower
        if key in seen_codes:
            continue
        seen_codes[key] = len(items)
        items.append(entry)
    if dialect_count > 0:
        for entry in items:
            if entry["code"].lower() in {"zh", "zh-cn"}:
                entry["dialects_count"] = dialect_count
                break
    return items


#: Concrete major-language catalog (100 world languages) used for broad
#: multilingual auto-detect engines (Higgs Audio v3 TTS: 100, Fish Audio S2 Pro: 80)
#: so every engine exposes real searchable languages instead of vague "80+" labels.
MAJOR_MULTILINGUAL_100: Tuple[str, ...] = (
    "en", "zh", "es", "fr", "de", "it", "pt", "ja", "ko", "arb",
    "hi", "ru", "tr", "nl", "pl", "uk", "vi", "id", "th", "sv",
    "da", "fi", "no", "cs", "el", "he", "hu", "ro", "sk", "bg",
    "hr", "sr", "sl", "et", "lt", "lv", "ca", "gl", "eu", "be",
    "ka", "mk", "sq", "bs", "is", "ga", "cy", "mt", "lb", "hy",
    "az", "kk", "ky", "uz", "tg", "tk", "mn", "fa", "ur", "ps",
    "bn", "ta", "te", "ml", "kn", "mr", "gu", "pa", "ory", "as",
    "ne", "si", "my", "km", "lo", "ms", "fil", "jv", "oc", "ceb",
    "yue", "sw", "am", "so", "ha", "yo", "ig", "zu", "xh", "af",
    "sn", "rw", "plt", "ht", "mi", "eo", "yi", "bo", "ug", "tt",
)

#: Documented concrete languages for engines whose upstream spec declares only
#: ``["auto"]`` or ``["80+ languages"]`` / ``["100+ languages"]``.
#: Mirrors how reference projects (ebook2audiobook / VoiceStudio) expose
#: concrete searchable language lists instead of static "80+" / "Multilingual" badges.
MULTILINGUAL_ENGINE_PROFILES: Dict[str, Tuple[str, ...]] = {
    "fish_audio": MAJOR_MULTILINGUAL_100[:80],
    "higgs_audio_tts": MAJOR_MULTILINGUAL_100,
    "fish_drama3": MAJOR_MULTILINGUAL_100[:30],
    "auk": ("en", "zh", "ja", "ko", "es", "fr", "de", "it", "pt", "ru"),
}

_OMNIVOICE_PREVIEW_LANGUAGES: Tuple[str, ...] = (
    "en", "zh", "es", "fr", "de", "ja", "ko", "arb", "hi", "ru", "pt", "tr",
)


def engine_language_count(engine_id: str, raw_items: Iterable[object]) -> int:
    """Return the concrete total number of languages supported by one engine."""
    eid = str(engine_id or "").strip().lower()
    if eid == "omnivoice":
        return len(load_omnivoice_languages()) or len(MAJOR_MULTILINGUAL_100)
    profile = MULTILINGUAL_ENGINE_PROFILES.get(eid)
    if profile:
        return len(profile)
    return len(describe_languages(raw_items))


def describe_engine_languages(
    engine_id: str,
    raw_items: Iterable[object],
    *,
    collapse_dialects: bool = True,
) -> List[Dict[str, Any]]:
    """Describe one engine's languages with concrete full names (never vague '80+')."""
    eid = str(engine_id or "").strip().lower()
    if eid == "omnivoice":
        return describe_languages(_OMNIVOICE_PREVIEW_LANGUAGES, collapse_dialects=collapse_dialects)
    base_items = describe_languages(raw_items, collapse_dialects=collapse_dialects)
    profile = MULTILINGUAL_ENGINE_PROFILES.get(eid)
    if profile and (not base_items or all(bool(item.get("multilingual")) for item in base_items)):
        # Keep catalog payload compact (top 12 preview items); full list lives in
        # /api/providers supported_languages and LanguageBadgeList merges it.
        return describe_languages(profile[:12], collapse_dialects=collapse_dialects)
    return base_items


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
        raw_str = str(raw or "").strip()
        if not raw_str:
            continue
        normalized = normalize_language_code(raw_str)
        if not normalized or normalized == "na":
            continue
        # Preserve provider-specific exact IDs like OmniVoice ``fil`` / ``arb``
        # when the raw code itself is a valid short language tag.
        chosen = raw_str.lower() if raw_str.lower() in {"fil", "arb"} else normalized
        key = chosen.lower()
        if key in seen:
            continue
        seen.add(key)
        codes.append(chosen)
    if not codes:
        return normalize_language_code(current_language) or default

    raw_wanted = str(current_language or "").strip().lower()
    wanted = raw_wanted if raw_wanted in {"fil", "arb"} else normalize_language_code(current_language)
    if wanted and wanted != "na":
        exact = next((code for code in codes if code.lower() == wanted.lower()), None)
        if exact:
            return exact
        base = language_base_key(wanted)
        equiv_base = _EQUIVALENT_BASE_GROUPS.get(base, base)
        same_base = [
            code
            for code in codes
            if _EQUIVALENT_BASE_GROUPS.get(language_base_key(code), language_base_key(code))
            == equiv_base
        ]
        if same_base:
            generic = next(
                (code for code in same_base if "-" not in code),
                None,
            )
            return generic or same_base[0]
    english = next((code for code in codes if language_base_key(code) == "en"), None)
    return english or codes[0]
