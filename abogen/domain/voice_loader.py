"""Voice loading and caching utilities.

This module provides unified voice loading with caching support for both
PyQt and WebUI interfaces.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from abogen.domain.voice_formulas import get_new_voice


class VoiceCache:
    """Thread-safe voice cache for loaded voice tensors."""
    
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

    Upstream, a plain Kokoro voice ending in ``.pt`` is ``torch.load``ed
    from that path and a Supertonic voice ending in ``.json`` is read
    from disk. Voice names arriving over the HTTP API must be catalog
    names (or ``,``-mixed catalog names, or ``*`` formulas whose terms
    are allowlisted in voice_formulas), never filesystem paths.

    Non-string specs (already-resolved voice tensors from the formula
    path) pass through untouched: they were produced by our own
    allowlisted formula resolution, never named by a caller as a path.
    This check must never evaluate a tensor as a boolean/string.
    """
    if not isinstance(voice_spec, str):
        return voice_spec
    spec = str(voice_spec or "")
    if "*" in spec:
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


def resolve_voice(
    voice_spec: str,
    pipeline: Any,
    use_gpu: bool,
    cache: Optional[VoiceCache] = None,
) -> Any:
    """Resolve voice spec to actual voice tensor or name.
    
    If voice_spec contains '*' (formula), loads the voice using get_new_voice.
    Otherwise, returns the voice_spec as-is (it's a voice name).
    
    Uses optional cache to avoid reloading same voice multiple times.
    
    Args:
        voice_spec: Voice specification (name or formula string with '*').
        pipeline: TTS pipeline instance for loading formula voices.
        use_gpu: Whether to use GPU for voice loading.
        cache: Optional VoiceCache instance for caching loaded voices.
        
    Returns:
        Loaded voice tensor (for formulas) or voice name string.
    """
    validate_voice_spec(voice_spec)

    # Check cache first
    if cache and cache.contains(voice_spec):
        return cache.get(voice_spec)

    # Load voice
    if "*" in voice_spec:
        resolver = getattr(pipeline, "resolve_voice", None)
        if pipeline is not None and callable(resolver):
            # A worker engine must resolve the mix in its own process; it
            # returns the original spec and keeps the tensor cached there.
            loaded_voice = resolver(voice_spec, use_gpu)
        elif pipeline is None or not hasattr(pipeline, "load_single_voice"):
            return voice_spec
        else:
            loaded_voice = get_new_voice(pipeline, voice_spec, use_gpu)
    else:
        loaded_voice = voice_spec
    
    # Cache it
    if cache:
        cache.set(voice_spec, loaded_voice)
    
    return loaded_voice


def load_voice_cached(
    voice_name: str,
    pipeline: Any,
    use_gpu: bool,
    cache: Any = None,
) -> Any:
    """Load voice with caching (compatibility wrapper for PyQt).

    This function maintains backward compatibility with the PyQt interface
    while using the unified voice loading logic.

    Args:
        voice_name: Voice name or formula string.
        pipeline: TTS pipeline instance.
        use_gpu: Whether to use GPU.
        cache: Optional VoiceCache or dict to use as cache.

    Returns:
        Loaded voice tensor or voice name string.
    """
    # Check cache (supports both VoiceCache and plain dict)
    if cache is not None:
        if isinstance(cache, VoiceCache):
            if cache.contains(voice_name):
                return cache.get(voice_name)
        elif voice_name in cache:
            return cache[voice_name]

    validate_voice_spec(voice_name)

    # Load voice
    if "*" in voice_name:
        resolver = getattr(pipeline, "resolve_voice", None)
        if pipeline is not None and callable(resolver):
            loaded_voice = resolver(voice_name, use_gpu)
        elif pipeline is None or not hasattr(pipeline, "load_single_voice"):
            return voice_name
        else:
            loaded_voice = get_new_voice(pipeline, voice_name, use_gpu)
    else:
        loaded_voice = voice_name

    # Cache it
    if cache is not None:
        if isinstance(cache, VoiceCache):
            cache.set(voice_name, loaded_voice)
        else:
            cache[voice_name] = loaded_voice

    return loaded_voice
