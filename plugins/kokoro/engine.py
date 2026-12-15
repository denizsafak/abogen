"""Kokoro Engine adapter for the TTS Plugin Architecture.

This module adapts the existing Kokoro backend to the new Engine/EngineSession
protocol. It wraps the KokoroBackend without modifying it.

Language mapping: this is the engine's responsibility. The engine knows
which languages it supports and converts Language enum → internal format.
Callers outside this module never see engine-specific codes.
"""

from __future__ import annotations

import logging
from typing import Any, Iterable, Iterator

import numpy as np

from abogen.domain.enums import Language
from abogen.tts_plugin.capabilities import VoiceLister
from abogen.tts_plugin.engine import Engine, EngineSession
from abogen.tts_plugin.errors import EngineError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.speed import apply_tempo, split_speed
from abogen.tts_plugin.types import (
    AudioFormat,
    AudioSegment,
    Duration,
    SynthesisRequest,
    SynthesizedAudio,
    TokenTiming,
)

logger = logging.getLogger(__name__)

# Real limits of Kokoro's native speed control. The global speed is
# split: the native part goes to the pipeline, any remainder is applied
# as a tempo change on the synthesized audio (see `split_speed`).
KOKORO_SPEED_RANGE = (0.5, 2.0)

# Sample rate for Kokoro audio
_KOKORO_SAMPLE_RATE = 24000

# Engine-internal language mapping: Language enum → kokoro code.
# ONLY visible inside this module - callers never see kokoro codes.
_KOKORO_LANG_MAP: dict[Language, str] = {
    Language.EN_US: "a",
    Language.EN_GB: "b",
    Language.ES: "e",
    Language.FR: "f",
    Language.HI: "h",
    Language.IT: "i",
    Language.JA: "j",
    Language.PT_BR: "p",
    Language.ZH: "z",
}

# Reverse mapping: engine-internal code → Language enum.
# Used by voice catalog and other places that need to convert
# engine codes back to Language enum (e.g. voice ID prefix extraction).
_CODE_TO_LANGUAGE: dict[str, Language] = {v: k for k, v in _KOKORO_LANG_MAP.items()}


def supported_languages() -> list[Language]:
    """Return the list of Language enum values this engine supports.

    This is the engine's responsibility - the engine knows which
    languages it supports and exposes them as Language enum values.
    UI layers query this to populate language selectors.
    """
    return list(_KOKORO_LANG_MAP.keys())


def engine_language(lang: Language) -> str:
    """Map a Language enum to the engine's internal code.

    This is the engine's responsibility - the engine owns the mapping
    between Language enum and its internal format. Callers pass Language
    enum; the engine converts internally. The returned string is ONLY
    used inside the engine implementation.
    """
    return _KOKORO_LANG_MAP.get(lang, "a")


def language_for_code(code: str | None) -> Language:
    """Map a kokoro engine language code (single letter) to a Language enum.

    Used to resolve legacy data such as old profile files that stored
    kokoro letter codes. This is kokoro-specific knowledge that stays
    inside the engine. Unparseable values fall back to EN_US.
    """
    letter = str(code or "").strip()[:1].lower()
    if letter in _CODE_TO_LANGUAGE:
        return _CODE_TO_LANGUAGE[letter]
    return Language.EN_US


def language_for_voice_id(voice_id: str | None) -> Language:
    """Determine which Language a voice belongs to from its voice ID.

    Kokoro voice IDs encode language as a prefix (e.g. "af_heart" → "a" → EN_US).
    This is kokoro-specific knowledge that stays inside the engine.
    Callers pass a voice ID string; the engine returns a Language enum.
    """
    return language_for_code(voice_id)


def _resolve_formula_voice(
    pipeline: Any, voice_spec: Any, cache: dict[str, Any]
) -> Any:
    """Resolve a Kokoro voice formula to its weighted tensor, cached by spec.

    Plain voice names and already-resolved tensors pass through untouched, so
    the caller can always hand the result straight to ``KPipeline``.
    """
    if not isinstance(voice_spec, str):
        return voice_spec
    spec = str(voice_spec)
    if "*" not in spec:
        return spec
    cached = cache.get(spec)
    if cached is not None:
        return cached
    from abogen.domain.voice_formulas import get_new_voice

    tensor = get_new_voice(pipeline, spec, False)
    cache[spec] = tensor
    return tensor


def _create_batched_pipeline(pipeline: Any) -> Any:
    """Return a BatchedPipeline for CUDA pipelines, else None."""
    if getattr(pipeline, "model", None) is None:
        return None
    try:
        from plugins.kokoro.batching import BatchedPipeline

        return BatchedPipeline.create(pipeline)
    except Exception:
        logger.warning("Kokoro batching unavailable; using the slower path", exc_info=True)
        return None


def _to_audio_segment(result: Any) -> AudioSegment | None:
    """Convert a Kokoro result, or return None if it has no audio."""
    audio = result.audio
    if hasattr(audio, "numpy"):
        audio = audio.numpy()
    audio = np.asarray(audio, dtype="float32")
    if audio.size == 0:
        return None
    return AudioSegment(
        graphemes=str(getattr(result, "graphemes", "") or ""),
        audio=audio.tobytes(),
        sample_rate=_KOKORO_SAMPLE_RATE,
        tokens=tuple(
            TokenTiming(
                text=str(tok.text),
                whitespace=str(tok.whitespace or ""),
                start=float(tok.start_ts or 0.0),
                end=float(tok.end_ts or 0.0),
            )
            for tok in (getattr(result, "tokens", None) or [])
        ),
    )


def _apply_residual_tempo(segment: AudioSegment, residual_tempo: float) -> AudioSegment:
    """Apply the out-of-native-range part of the global speed to a segment.

    Scales token timings by the actual duration ratio so subtitles stay
    in sync with the tempo-changed audio. No-op when the requested speed
    was fully inside Kokoro's native range.
    """
    if abs(residual_tempo - 1.0) < 0.01 or not segment.audio:
        return segment
    samples = np.frombuffer(segment.audio, dtype="<f4")
    if samples.size == 0:
        return segment
    tempoed = apply_tempo(samples.copy(), residual_tempo, segment.sample_rate)
    if tempoed.size == 0 or tempoed.size == samples.size:
        return segment
    ratio = tempoed.size / samples.size
    tokens = tuple(
        TokenTiming(
            text=token.text,
            whitespace=token.whitespace,
            start=token.start * ratio,
            end=token.end * ratio,
        )
        for token in segment.tokens
    )
    return AudioSegment(
        graphemes=segment.graphemes,
        audio=np.asarray(tempoed, dtype="float32").tobytes(),
        sample_rate=segment.sample_rate,
        tokens=tokens,
    )


class KokoroSession:
    """EngineSession implementation for Kokoro.

    Owns mutable execution state for synthesis.
    NOT thread-safe.
    """

    def __init__(
        self, pipeline: Any, voice_cache: dict[str, Any] | None = None
    ) -> None:
        self._pipeline = pipeline
        self._batched = _create_batched_pipeline(pipeline)
        self._voice_cache = voice_cache if voice_cache is not None else {}
        self._disposed = False

    def resolve_voice(self, voice_spec: Any) -> Any:
        """Return a voice key the pipeline accepts.

        Formula specs (containing ``*``) become a weighted tensor and are
        cached, so the same mix is only loaded once per engine.
        """
        from abogen.domain.voice_loader import validate_voice_spec

        validate_voice_spec(voice_spec)
        return _resolve_formula_voice(self._pipeline, voice_spec, self._voice_cache)

    def synthesize(self, request: SynthesisRequest) -> SynthesizedAudio:
        """Synthesize audio from text using Kokoro."""
        segments = tuple(segment for _, segment in self.synthesizeBatch([request]))
        if len(segments) == 1:
            data = segments[0].audio
        elif segments:
            data = b"".join(segment.audio for segment in segments)
        else:
            data = b""
        samples = len(data) // np.dtype("float32").itemsize
        return SynthesizedAudio(
            data=data,
            format=AudioFormat(mime="audio/wav", extension="wav"),
            duration=Duration(seconds=samples / _KOKORO_SAMPLE_RATE),
            segments=segments,
        )

    def synthesizeBatch(
        self, requests: Iterable[SynthesisRequest]
    ) -> Iterator[tuple[int, AudioSegment]]:
        """Synthesize requests together. Implements BatchSynthesizer capability."""
        if self._disposed:
            raise EngineError("Session disposed")
        return self._stream(requests)

    def _stream(
        self, requests: Iterable[SynthesisRequest]
    ) -> Iterator[tuple[int, AudioSegment]]:
        request_list = list(requests)
        speed_parts = [
            split_speed(
                request.parameters.values.get("speed", 1.0), KOKORO_SPEED_RANGE
            )
            for request in request_list
        ]
        native_speeds = [part[0] for part in speed_parts]
        residuals = [part[1] for part in speed_parts]
        try:
            for index, result in self._results(request_list, native_speeds):
                segment = _to_audio_segment(result)
                if segment is not None:
                    yield index, _apply_residual_tempo(segment, residuals[index])
        except EngineError:
            raise
        except Exception as e:
            raise EngineError(f"Synthesis failed: {e}") from e

    def _results(
        self,
        requests: Iterable[SynthesisRequest],
        native_speeds: list[float] | None = None,
    ) -> Iterator[tuple[int, Any]]:
        """Yield (request index, Kokoro result), batched when possible."""
        from abogen.domain.voice_loader import validate_voice_spec

        requests = list(requests)
        if native_speeds is None:
            native_speeds = [
                split_speed(
                    request.parameters.values.get("speed", 1.0), KOKORO_SPEED_RANGE
                )[0]
                for request in requests
            ]
        voices: list[Any] = []
        for _request in requests:
            try:
                # ``voice.key`` may be a resolved tensor for formula
                # voices; validate_voice_spec passes those through
                # without evaluating them as booleans/strings.
                validate_voice_spec(_request.voice.key)
                # Resolve formula strings here, inside the process that owns
                # the pipeline. KPipeline cannot load a raw '*' spec.
                voices.append(
                    _resolve_formula_voice(
                        self._pipeline, _request.voice.key, self._voice_cache
                    )
                )
            except ValueError as exc:
                raise EngineError(str(exc)) from exc
        calls = (
            dict(
                text=request.text,
                voice=voices[index],
                speed=native_speeds[index],
                split_pattern=request.parameters.values.get("split_pattern", None),
            )
            for index, request in enumerate(requests)
        )
        if self._batched is not None:
            from plugins.kokoro.batching import SpeechCall

            yield from self._batched.stream(SpeechCall(**call) for call in calls)
            return
        for index, call in enumerate(calls):
            for result in self._pipeline(call.pop("text"), **call):
                yield index, result

    def dispose(self) -> None:
        """Release session resources. Idempotent."""
        self._disposed = True


class KokoroEngine:
    """Engine implementation for Kokoro.

    Factory for KokoroSession instances. Stateless and thread-safe.
    """

    def __init__(self, pipeline: Any) -> None:
        self._pipeline = pipeline
        # Formula tensors live as long as the engine (and are shared with its
        # sessions), so repeated previews of the same mix are free.
        self._voice_formula_cache: dict[str, Any] = {}
        self._disposed = False

    def resolve_voice(self, voice_spec: Any) -> Any:
        """Resolve a voice spec to what ``KPipeline`` accepts.

        Plain catalog names and already-resolved tensors are returned as-is;
        a ``*`` formula becomes a weighted tensor cached on this engine.
        """
        if self._disposed:
            raise EngineError("Engine disposed")
        from abogen.domain.voice_loader import validate_voice_spec

        validate_voice_spec(voice_spec)
        return _resolve_formula_voice(
            self._pipeline, voice_spec, self._voice_formula_cache
        )

    def createSession(self) -> KokoroSession:
        """Create a new KokoroSession."""
        if self._disposed:
            raise EngineError("Engine disposed")
        return KokoroSession(self._pipeline, voice_cache=self._voice_formula_cache)

    def dispose(self) -> None:
        """Release engine resources. Idempotent."""
        self._disposed = True

    def listVoices(self, sourceId: str) -> list[VoiceManifest]:
        """List available Kokoro voices. Implements VoiceLister capability.

        Note: Static voices are declared in the plugin manifest.
        This method is a fallback for dynamic plugins.
        """
        if self._disposed:
            raise EngineError("Engine disposed")
        return []
