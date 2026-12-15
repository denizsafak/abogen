"""SuperTonic Engine adapter for the TTS Plugin Architecture.

This module adapts the existing SuperTonic backend to the new Engine/EngineSession
protocol. It wraps the SupertonicPipeline without modifying it.
"""

from __future__ import annotations

import io
import logging
from typing import Any, Iterable, Iterator

import numpy as np

from abogen.domain.enums import Language
from abogen.tts_plugin.capabilities import VoiceLister
from abogen.tts_plugin.engine import Engine, EngineSession
from abogen.tts_plugin.errors import EngineError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.speed import apply_tempo, apply_tempo_many, split_speed
from abogen.tts_plugin.types import (
    AudioFormat,
    AudioSegment,
    Duration,
    SynthesisRequest,
    SynthesizedAudio,
)

logger = logging.getLogger(__name__)

# Native sample rate for Supertonic 3 audio
_SUPERTONIC_SAMPLE_RATE = 44100

# Engine-internal language mapping: Language enum -> Supertonic 3 ISO 639-1 code (31 languages + "na").
_SUPERTONIC_LANG_MAP: dict[Language, str] = {
    Language.EN_US: "en",
    Language.EN_GB: "en",
    Language.AR: "ar",
    Language.BG: "bg",
    Language.CS: "cs",
    Language.DA: "da",
    Language.DE: "de",
    Language.EL: "el",
    Language.ES: "es",
    Language.ET: "et",
    Language.FI: "fi",
    Language.FR: "fr",
    Language.HI: "hi",
    Language.HR: "hr",
    Language.HU: "hu",
    Language.ID: "id",
    Language.IT: "it",
    Language.JA: "ja",
    Language.KO: "ko",
    Language.LT: "lt",
    Language.LV: "lv",
    Language.NL: "nl",
    Language.PL: "pl",
    Language.PT_BR: "pt",
    Language.RO: "ro",
    Language.RU: "ru",
    Language.SK: "sk",
    Language.SL: "sl",
    Language.SV: "sv",
    Language.TR: "tr",
    Language.UK: "uk",
    Language.VI: "vi",
    Language.NA: "na",
}

SUPERTONIC_LANGUAGE_CODES: tuple[str, ...] = tuple(dict.fromkeys(_SUPERTONIC_LANG_MAP.values()))


def supported_languages() -> list[Language]:
    """Return the list of Language enum values this engine supports."""
    return list(_SUPERTONIC_LANG_MAP.keys())


def engine_language(lang: Language) -> str:
    """Map a Language enum to the engine's internal ISO 639-1 code.

    Raises ValueError for unsupported languages.
    """
    result = _SUPERTONIC_LANG_MAP.get(lang)
    if result is None:
        raise ValueError(
            f"Supertonic does not support language: {lang!r}. "
            f"Supported: {supported_languages()}"
        )
    return result


class SuperTonicSession:
    """EngineSession implementation for SuperTonic.

    Owns mutable execution state for synthesis.
    NOT thread-safe.
    """

    def __init__(self, pipeline: Any) -> None:
        self._pipeline = pipeline
        self._disposed = False

    def _iter_segments(self, request: SynthesisRequest) -> Iterator[AudioSegment]:
        if self._disposed:
            raise EngineError("Session disposed")
        try:
            voice = request.voice.key
            # Global speed: native part (0.7-2.0) here, remainder as tempo below.
            speed, residual_tempo = split_speed(
                request.parameters.values.get("speed", 1.0), (0.7, 2.0)
            )
            total_steps = request.parameters.values.get("total_steps", None)
            split_pattern = request.parameters.values.get("split_pattern", None)
            if total_steps is not None:
                total_steps = int(total_steps)

            sample_rate = int(self._pipeline.sample_rate)
            raw_parts: list[np.ndarray] = []
            graphemes: list[str] = []
            for segment in self._pipeline(
                request.text,
                voice=voice,
                speed=speed,
                split_pattern=split_pattern,
                total_steps=total_steps,
            ):
                audio = np.asarray(segment.audio, dtype="float32")
                if audio.size == 0:
                    continue
                raw_parts.append(audio)
                graphemes.append(str(getattr(segment, "graphemes", "") or ""))

            if not raw_parts:
                return
            if len(raw_parts) == 1:
                tempoed = [apply_tempo(raw_parts[0], residual_tempo, sample_rate)]
            elif abs(residual_tempo - 1.0) >= 0.01:
                tempoed = apply_tempo_many(raw_parts, residual_tempo, sample_rate)
            else:
                tempoed = raw_parts
            for text, audio in zip(graphemes, tempoed):
                yield AudioSegment(
                    graphemes=text,
                    audio=audio.tobytes(),
                    sample_rate=sample_rate,
                )
        except EngineError:
            raise
        except Exception as e:
            raise EngineError(f"Synthesis failed: {e}") from e

    def synthesize(self, request: SynthesisRequest) -> SynthesizedAudio:
        """Synthesize audio from text using SuperTonic."""
        if self._disposed:
            raise EngineError("Session disposed")
        try:
            import soundfile as sf

            segments = list(self._iter_segments(request))
            if not segments:
                return SynthesizedAudio(
                    data=b"",
                    format=AudioFormat(mime="audio/wav", extension="wav"),
                    duration=Duration(seconds=0.0),
                )
            sample_rate = segments[0].sample_rate
            pcm_bytes = (
                segments[0].audio
                if len(segments) == 1
                else b"".join(segment.audio for segment in segments)
            )
            combined = np.frombuffer(pcm_bytes, dtype=np.float32)
            buf = io.BytesIO()
            sf.write(buf, combined, sample_rate, format="WAV")
            audio_bytes = buf.getvalue()
            duration_seconds = combined.shape[0] / float(sample_rate)
            return SynthesizedAudio(
                data=audio_bytes,
                format=AudioFormat(mime="audio/wav", extension="wav"),
                duration=Duration(seconds=duration_seconds),
                segments=tuple(segments),
            )
        except EngineError:
            raise
        except Exception as e:
            raise EngineError(f"Synthesis failed: {e}") from e

    def synthesizeBatch(
        self, requests: Iterable[SynthesisRequest]
    ) -> Iterator[tuple[int, AudioSegment]]:
        """Synthesize requests sequentially in order with exact boundaries."""
        if self._disposed:
            raise EngineError("Session disposed")
        for index, request in enumerate(requests):
            for segment in self._iter_segments(request):
                yield index, segment

    def dispose(self) -> None:
        """Release session resources. Idempotent."""
        self._disposed = True


class SuperTonicEngine:
    """Engine implementation for SuperTonic.

    Factory for SuperTonicSession instances. Stateless and thread-safe.
    """

    def __init__(self, pipeline: Any) -> None:
        self._pipeline = pipeline
        self._disposed = False

    def createSession(self) -> SuperTonicSession:
        """Create a new SuperTonicSession."""
        if self._disposed:
            raise EngineError("Engine disposed")
        return SuperTonicSession(self._pipeline)

    def dispose(self) -> None:
        """Release engine resources. Idempotent."""
        self._disposed = True

    def listVoices(self, sourceId: str) -> list[VoiceManifest]:
        """List available Supertonic voices. Implements VoiceLister capability."""
        if self._disposed:
            raise EngineError("Engine disposed")
        from . import PLUGIN_MANIFEST

        return list(PLUGIN_MANIFEST.voices or ())
