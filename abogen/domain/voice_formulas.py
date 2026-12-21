"""Kokoro voice blend helpers for native audio.cpp expressions."""

from __future__ import annotations

from typing import Iterable, List, Optional, Tuple

from abogen.domain.voice_mixer import (
    normalize_weights,
    parse_voice_expression,
    serialize_mix_expression,
)
from abogen.tts_plugin.utils import get_voices


def parse_formula_terms(formula: str) -> List[Tuple[str, float]]:
    if not formula or not formula.strip():
        raise ValueError("Empty voice formula")
    kokoro_voices = get_voices("kokoro")
    terms = parse_voice_expression(formula, allowed_voices=kokoro_voices)
    if not terms:
        raise ValueError("Voice weights must sum to a positive value")
    return terms


def pairs_to_formula(pairs: Iterable[Tuple[str, float]]) -> Optional[str]:
    """Build a native ``voice(w)`` expression from ``(voice, weight)`` pairs.

    Weights are normalized to sum to 1.0. Zero-weight and missing-weight
    entries are filtered out. Returns ``None`` when no usable entries remain.
    """
    voices: List[Tuple[str, float]] = []
    for item in pairs or []:
        try:
            voice, raw_weight = item
        except (TypeError, ValueError):
            continue
        if raw_weight is None:
            continue
        try:
            weight = float(raw_weight)
        except (TypeError, ValueError):
            continue
        if not voice or weight <= 0:
            continue
        voices.append((str(voice), weight))
    if not voices:
        return None
    try:
        return serialize_mix_expression(voices)
    except ValueError:
        return None


def extract_voice_ids(formula: str) -> List[str]:
    return [voice for voice, _ in parse_formula_terms(formula)]


__all__ = [
    "extract_voice_ids",
    "pairs_to_formula",
    "parse_formula_terms",
]
