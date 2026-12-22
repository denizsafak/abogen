"""Per-voice delivery directions for local TTS engines.

Some local engines accept a free-text delivery or emotion instruction. That
instruction belongs to the voice, not to the engine:

- cloned and designed voices store their own instruction in their record;
- built-in preset voices store theirs in the ``voice_directions`` setting as
  ``{provider_id: {voice_id: instruction}}``.

The model-wide "Voice Direction" parameter must not appear in a model's
settings popup when the engine already supports per-voice directions, because
a single global direction would leak into every cloned, designed and preset
voice.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Mapping, Optional

#: Engines that accept a per-voice direction prompt at synthesis time.
VOICE_DIRECTION_ENGINES = frozenset(
    {
        "breeze_tts_2",
        "cosyvoice",
        "index_tts",
        "voxcpm",
        "qwen3_tts",
        "omnivoice",
        "irodori_tts",
        "irodori_tts_v5",
        "m5_tts",
        "ming3_tts",
        "moss_tts_v15",
        "moss_ttsd",
    }
)

#: Provider-parameter ids that represent a model-wide voice direction.
DIRECTION_PARAMETER_IDS = frozenset({"instruct", "emo_text"})

#: Longest accepted direction prompt, matching the cloned-voice limit.
VOICE_DIRECTION_MAX_CHARS = 500


def engine_supports_voice_direction(
    engine_id: str, *, variant_supports: bool = False
) -> bool:
    """True when ``engine_id`` can take per-voice directions."""
    if variant_supports:
        return True
    return str(engine_id or "").strip().lower() in VOICE_DIRECTION_ENGINES


def clean_voice_direction(value: Any) -> str:
    """Trim and cap one direction prompt."""
    text = str(value or "").strip()
    if not text:
        return ""
    return text[:VOICE_DIRECTION_MAX_CHARS].strip()


def normalize_voice_directions(raw: Any) -> Dict[str, Dict[str, str]]:
    """Return a clean ``{provider: {voice: direction}}`` mapping."""
    if not isinstance(raw, Mapping):
        return {}
    result: Dict[str, Dict[str, str]] = {}
    for provider_id, voices in raw.items():
        provider = str(provider_id or "").strip().lower()
        if not provider or not isinstance(voices, Mapping):
            continue
        clean_voices: Dict[str, str] = {}
        for voice_id, direction in voices.items():
            voice = str(voice_id or "").strip()
            cleaned = clean_voice_direction(direction)
            if voice and cleaned:
                clean_voices[voice] = cleaned
        if clean_voices:
            result[provider] = clean_voices
    return result


def saved_voice_direction(
    provider_id: str,
    voice_id: str,
    raw_settings: Any,
) -> str:
    """Look up the saved direction for one provider preset voice."""
    values = raw_settings if isinstance(raw_settings, Mapping) else {}
    all_directions = normalize_voice_directions(values.get("voice_directions"))
    provider = str(provider_id or "").strip().lower()
    return all_directions.get(provider, {}).get(str(voice_id or "").strip(), "")


def filter_provider_direction_params(
    engine_id: str,
    params: Optional[Mapping[str, Any]],
    *,
    variant_supports: bool = False,
) -> Dict[str, Any]:
    """Drop model-wide direction keys for engines with per-voice direction.

    Saved model options may carry a model-wide ``instruct`` or ``emo_text``
    from before per-voice directions existed. Those keys are ignored for
    direction-capable engines so they cannot override every voice's own
    setting.
    """
    output: Dict[str, Any] = dict(params or {})
    if not engine_supports_voice_direction(
        engine_id, variant_supports=variant_supports
    ):
        return output
    for key in DIRECTION_PARAMETER_IDS:
        output.pop(key, None)
    return output


def preset_direction_variants(engine_id: str, parameters: Iterable[Any]) -> bool:
    """True when a plugin manifest exposes a model-wide direction parameter."""
    if engine_supports_voice_direction(engine_id):
        return True
    for parameter in parameters:
        parameter_id = str(getattr(parameter, "id", "") or "").strip().lower()
        if parameter_id in DIRECTION_PARAMETER_IDS:
            return True
    return False


__all__ = [
    "DIRECTION_PARAMETER_IDS",
    "VOICE_DIRECTION_ENGINES",
    "VOICE_DIRECTION_MAX_CHARS",
    "clean_voice_direction",
    "engine_supports_voice_direction",
    "filter_provider_direction_params",
    "normalize_voice_directions",
    "preset_direction_variants",
    "saved_voice_direction",
]
