"""Kokoro voice mixer serialization for audio.cpp voice blend expressions.

audio.cpp accepts blended Kokoro voices as ``voiceA(w1)+voiceB(w2)+...``.
Weights must be finite, nonnegative and sum to a value greater than zero; the
server normalizes them by their sum. The first voice determines the phonemizer
language, so an explicit language must match that voice's language prefix.

Profiles store only the native audio.cpp ``voice(weight)+voice(weight)``
spelling.
"""

from __future__ import annotations

import math
import re
from typing import Any, Iterable, List, Mapping, Optional, Sequence, Tuple

from abogen.domain.enums import Language

#: Kokoro voice-id prefix -> canonical audio.cpp language code.
VOICE_PREFIX_LANGUAGES: dict[str, str] = {
    "af": "en-us",
    "am": "en-us",
    "bf": "en-gb",
    "bm": "en-gb",
    "ef": "es",
    "em": "es",
    "ff": "fr",
    "hf": "hi",
    "hm": "hi",
    "if": "it",
    "im": "it",
    "jf": "ja",
    "jm": "ja",
    "pf": "pt-br",
    "pm": "pt-br",
    "zf": "zh",
    "zm": "zh",
}

#: Abogen Language enum / ISO code -> audio.cpp Kokoro language code.
_LANGUAGE_TO_KOKORO: dict[str, str] = {
    "en-us": "en-us",
    "en_us": "en-us",
    "en": "en-us",
    "en-gb": "en-gb",
    "en_gb": "en-gb",
    "es": "es",
    "fr": "fr",
    "hi": "hi",
    "it": "it",
    "ja": "ja",
    "pt-br": "pt-br",
    "pt_br": "pt-br",
    "pt": "pt-br",
    "zh": "zh",
    "zh-cn": "zh",
    "z": "zh",
}

_WEIGHTED_EXPR_RE = re.compile(
    r"^\s*(?P<voice>[A-Za-z0-9_\-]+)\s*\((?P<weight>[^()]+)\)\s*$"
)
_LEGACY_STAR_EXPR_RE = re.compile(
    r"^\s*(?P<voice>[A-Za-z0-9_\-]+)\s*\*\s*(?P<weight>[^*+()]+)\s*$"
)
_PLAIN_VOICE_RE = re.compile(r"^\s*([A-Za-z0-9_\-]+)\s*$")


def _format_weight(value: float) -> str:
    """Format a normalized weight compactly without scientific notation."""
    if value == 0:
        return "0"
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text or "0"


def _as_pairs(values: Any) -> List[Tuple[str, float]]:
    """Normalize accepted mixer payload shapes into ``(voice, weight)`` pairs."""
    if isinstance(values, str):
        return parse_voice_expression(values)

    output: List[Tuple[str, float]] = []
    items: Iterable[Any]
    if isinstance(values, Mapping):
        items = values.items()
    elif isinstance(values, Sequence) and not isinstance(values, (bytes, bytearray)):
        items = values
    else:
        raise ValueError("Voice mix must be a voice expression, mapping or list of pairs")

    for item in items:
        if isinstance(item, Mapping):
            voice = item.get("id") or item.get("voice") or item.get("name")
            weight = item.get("weight", 1.0)
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            voice, weight = item[0], item[1]
        elif isinstance(item, str):
            voice, weight = item, 1.0
        else:
            continue
        name = str(voice or "").strip()
        if not name:
            continue
        try:
            numeric = float(weight)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid weight for {name}") from exc
        output.append((name, numeric))
    return output


def parse_voice_expression(
    expression: str,
    *,
    allowed_voices: Optional[Iterable[str]] = None,
) -> List[Tuple[str, float]]:
    """Parse a native ``voice(w)+voice(w)`` expression.

    A plain voice id is returned as a single component with weight ``1.0``.
    Raises ``ValueError`` for malformed expressions, unknown voices (when an
    allowlist is provided) and non-finite or negative weights.
    """
    raw = str(expression or "").strip()
    if not raw:
        raise ValueError("Empty voice expression")

    allow = {str(v).strip().lower() for v in (allowed_voices or ()) if str(v).strip()}
    if re.search(r"\.(?:pt|pth)(?=[\s(),*+\]]|$)", raw, re.IGNORECASE):
        raise ValueError(
            "Custom .pt voice tensors are not supported by audio.cpp. "
            "Use one of the packaged Kokoro voices instead."
        )

    # Plain single voice id.
    plain = _PLAIN_VOICE_RE.match(raw)
    if plain:
        name = plain.group(1)
        if allow and name.lower() not in allow:
            raise ValueError(f"Unknown voice: {name}")
        return [(name, 1.0)]

    pairs: List[Tuple[str, float]] = []
    for segment in raw.split("+"):
        part = segment.strip()
        if not part:
            continue
        match = _WEIGHTED_EXPR_RE.match(part)
        if match is None:
            raise ValueError(
                f"Invalid voice mix component '{part}'. Use voice(weight)."
            )
        name = match.group("voice").strip()
        if allow and name.lower() not in allow:
            raise ValueError(f"Unknown voice: {name}")
        raw_weight = (match.group("weight") or "").strip()
        try:
            weight = float(raw_weight)
        except ValueError as exc:
            raise ValueError(f"Invalid weight for {name}") from exc
        _validate_weight(name, weight)
        pairs.append((name, weight))

    if not pairs:
        raise ValueError("Voice mix must contain at least one voice")
    return pairs


def _validate_weight(name: str, weight: float) -> None:
    if not math.isfinite(weight):
        raise ValueError(f"Weight for {name} must be finite")
    if weight < 0:
        raise ValueError(f"Weight for {name} must be nonnegative")


def normalize_weights(
    pairs: Iterable[Tuple[str, float]],
) -> List[Tuple[str, float]]:
    """Validate and normalize weights so they sum to exactly 1.0.

    Zero-weight components are allowed by audio.cpp but are dropped here so
    the emitted expression stays concise. The total must be finite and > 0.
    """
    cleaned: List[Tuple[str, float]] = []
    for voice, raw_weight in pairs:
        name = str(voice or "").strip()
        if not name:
            continue
        try:
            weight = float(raw_weight)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid weight for {name}") from exc
        _validate_weight(name, weight)
        if weight > 0:
            cleaned.append((name, weight))
    if not cleaned:
        raise ValueError("Voice weights must sum to a positive value")
    total = math.fsum(weight for _, weight in cleaned)
    if not math.isfinite(total) or total <= 0:
        raise ValueError("Voice weights must sum to a positive value")
    return [(name, weight / total) for name, weight in cleaned]


def serialize_mix_expression(
    values: Any,
    *,
    language: Any = None,
    allowed_voices: Optional[Iterable[str]] = None,
    reorder_for_language: bool = False,
) -> str:
    """Serialize a mix to audio.cpp's ``voice(w)+voice(w)`` syntax.

    Args:
        values: Expression string, mapping or sequence of ``(voice, weight)``.
        language: Optional explicit language. When provided it is validated
            against the first voice's language prefix. With
            ``reorder_for_language=True`` a matching component is moved first
            and a ``ValueError`` is raised only when no component matches.
        allowed_voices: Optional Kokoro voice-id allowlist.
        reorder_for_language: Reorder components to satisfy ``language``.

    Returns:
        Canonical expression with weights normalized by their sum.
    """
    if isinstance(values, str):
        pairs = parse_voice_expression(values, allowed_voices=allowed_voices)
    else:
        pairs = _as_pairs(values)
        if allowed_voices is not None:
            allow = {str(v).strip().lower() for v in allowed_voices if str(v).strip()}
            if allow:
                for voice, _weight in pairs:
                    if voice.lower() not in allow:
                        raise ValueError(f"Unknown voice: {voice}")
    normalized = normalize_weights(pairs)
    if language is not None and str(language).strip():
        expected = canonical_kokoro_language(language)
        first_language = voice_language_code(normalized[0][0])
        if first_language != expected:
            if reorder_for_language:
                match_index = next(
                    (
                        index
                        for index, (voice, _weight) in enumerate(normalized)
                        if voice_language_code(voice) == expected
                    ),
                    None,
                )
                if match_index is None:
                    raise ValueError(
                        f"Language '{language}' does not match any voice in the mix."
                    )
                chosen = normalized[match_index]
                normalized = [chosen, *normalized[:match_index], *normalized[match_index + 1 :]]
            else:
                raise ValueError(
                    f"Language '{language}' does not match the first voice "
                    f"'{normalized[0][0]}' ({first_language}). The first voice "
                    "determines the Kokoro phonemizer language; put a matching "
                    "voice first or change the language."
                )
    return "+".join(
        f"{voice}({_format_weight(weight)})" for voice, weight in normalized
    )


def pairs_to_expression(
    pairs: Iterable[Tuple[str, float]],
    *,
    language: Any = None,
    allowed_voices: Optional[Iterable[str]] = None,
    reorder_for_language: bool = False,
) -> str:
    """Convenience wrapper around :func:`serialize_mix_expression`."""
    return serialize_mix_expression(
        list(pairs),
        language=language,
        allowed_voices=allowed_voices,
        reorder_for_language=reorder_for_language,
    )


def canonical_kokoro_language(language: Any) -> str:
    """Return the canonical audio.cpp Kokoro language code for ``language``."""
    if isinstance(language, Language):
        raw = language.value
    else:
        raw = str(language or "").strip()
    lowered = raw.lower().replace("-", "-")
    if lowered in _LANGUAGE_TO_KOKORO:
        return _LANGUAGE_TO_KOKORO[lowered]
    base = lowered.split("-", 1)[0].split("_", 1)[0]
    return _LANGUAGE_TO_KOKORO.get(base, base or "en-us")


def voice_language_code(voice_id: str) -> str:
    """Return the language code implied by a Kokoro voice-id prefix."""
    raw = str(voice_id or "").strip().lower()
    prefix = raw[:2]
    return VOICE_PREFIX_LANGUAGES.get(prefix, "")


def validate_first_voice_language(
    values: Any,
    language: Any,
    *,
    allowed_voices: Optional[Iterable[str]] = None,
) -> Tuple[bool, str]:
    """Validate that a mix's first voice matches an explicit language.

    Returns ``(ok, message)``. Empty language is always accepted because the
    first voice then selects the language itself.
    """
    if language is None or not str(language).strip():
        return True, ""
    pairs = parse_voice_expression(values, allowed_voices=allowed_voices) if isinstance(values, str) else _as_pairs(values)
    normalized = normalize_weights(pairs)
    expected = canonical_kokoro_language(language)
    actual = voice_language_code(normalized[0][0])
    if actual and actual != expected:
        return False, (
            f"Language '{language}' ({expected}) does not match the first voice "
            f"'{normalized[0][0]}' ({actual or 'unknown'}). Reorder the mix so a "
            f"'{expected}' voice comes first, or change the language."
        )
    return True, ""


def coerce_legacy_mix_expression(expression: str) -> str:
    """Convert legacy ``voice*weight`` blend strings into native ``voice(weight)``.

    Returns ``expression`` unchanged if it does not contain ``*``, already uses
    parenthesized weights, or has any segment that does not cleanly match.
    """
    raw = str(expression or "").strip()
    if not raw or "*" not in raw or "(" in raw:
        return raw
    converted: List[str] = []
    for segment in raw.split("+"):
        part = segment.strip()
        if not part:
            continue
        match = _LEGACY_STAR_EXPR_RE.match(part)
        if match is not None:
            name = match.group("voice").strip()
            weight = match.group("weight").strip()
            converted.append(f"{name}({weight})")
            continue
        plain = _PLAIN_VOICE_RE.match(part)
        if plain is not None:
            converted.append(plain.group(1))
            continue
        return raw
    return "+".join(converted) if converted else raw


def expression_language(values: Any) -> str:
    """Return the language code of the first voice in a mix expression."""
    pairs = parse_voice_expression(values) if isinstance(values, str) else _as_pairs(values)
    normalized = normalize_weights(pairs)
    return voice_language_code(normalized[0][0])


__all__ = [
    "VOICE_PREFIX_LANGUAGES",
    "canonical_kokoro_language",
    "coerce_legacy_mix_expression",
    "expression_language",
    "normalize_weights",
    "pairs_to_expression",
    "parse_voice_expression",
    "serialize_mix_expression",
    "validate_first_voice_language",
    "voice_language_code",
]
