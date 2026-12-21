"""Voice loading and caching utilities shared by PyQt and the core."""

from __future__ import annotations

from typing import Any, Dict, Optional


class VoiceCache:
    """Thread-safe voice cache for resolved voice specifications."""

    def __init__(self):
        self._cache: Dict[str, Any] = {}

    def get(self, voice_spec: str) -> Optional[Any]:
        """Get cached voice by spec."""
        return self._cache.get(voice_spec)

    def set(self, voice_spec: str, voice: Any) -> None:
        """Cache a loaded voice."""
        self._cache[voice_spec] = voice

    def contains(self, voice_spec: str) -> bool:
        """Check if voice is in cache."""
        return voice_spec in self._cache

    def clear(self) -> None:
        """Clear all cached voices."""
        self._cache.clear()

    def keys(self):
        """Return cached voice specs."""
        return self._cache.keys()

    def __contains__(self, voice_spec: str) -> bool:
        return self.contains(voice_spec)


def validate_voice_spec(voice_spec: Any) -> Any:
    """Reject voice specs that would be treated as local file paths.

    Voice names arriving over the HTTP API must be catalog names, native
    ``voice(weight)+voice(weight)`` Kokoro mixes, or mixed catalog names, never
    filesystem paths.
    """
    if not isinstance(voice_spec, str):
        return voice_spec
    spec = str(voice_spec or "")
    if "*" in spec and "(" not in spec and "+" not in spec:
        raise ValueError("Voice mixes use the voice(weight) expression syntax")
    if "(" in spec or "+" in spec:
        if any(marker in spec for marker in ("/", "\\", "..")) or ".pt" in spec.lower() or ".pth" in spec.lower():
            raise ValueError("Voice blends are catalog names, not file paths")
        from abogen.domain.voice_mixer import parse_voice_expression
        from abogen.tts_plugin.utils import get_voices

        parse_voice_expression(spec, allowed_voices=get_voices("kokoro"))
        return spec
    for token in spec.split(","):
        name = token.strip()
        if not name:
            continue
        if (
            "/" in name
            or "\\" in name
            or ".." in name
            or name.lower().endswith((".pt", ".pth", ".json"))
        ):
            raise ValueError(
                f"Invalid voice name {name!r}: voices are catalog names, not file paths"
            )
    return spec


def _resolve_for_pipeline(voice_spec: str, pipeline: Any) -> Any:
    if "(" in voice_spec or "+" in voice_spec:
        resolver = getattr(pipeline, "resolve_voice", None)
        if callable(resolver):
            return resolver(voice_spec)
    return voice_spec


def resolve_voice(
    voice_spec: str,
    pipeline: Any,
    use_gpu: bool,
    cache: Optional[VoiceCache] = None,
) -> Any:
    """Validate and resolve a voice spec against a TTS pipeline."""
    del use_gpu
    validate_voice_spec(voice_spec)
    if cache and cache.contains(voice_spec):
        return cache.get(voice_spec)
    loaded_voice = _resolve_for_pipeline(voice_spec, pipeline)
    if cache:
        cache.set(voice_spec, loaded_voice)
    return loaded_voice


def load_voice_cached(
    voice_name: str,
    pipeline: Any,
    use_gpu: bool,
    cache: Any = None,
) -> Any:
    """Load and cache a voice spec for PyQt callers."""
    del use_gpu
    if cache is not None:
        if isinstance(cache, VoiceCache):
            if cache.contains(voice_name):
                return cache.get(voice_name)
        elif voice_name in cache:
            return cache[voice_name]

    validate_voice_spec(voice_name)
    loaded_voice = _resolve_for_pipeline(voice_name, pipeline)
    if cache is not None:
        if isinstance(cache, VoiceCache):
            cache.set(voice_name, loaded_voice)
        else:
            cache[voice_name] = loaded_voice
    return loaded_voice
