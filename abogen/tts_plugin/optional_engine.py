"""Shared base classes for optional local TTS engine plugins.

Handles lazy optional-dependency loading, Strict Offline Mode guards,
thread-safe session/engine disposal, global speed mapping (``split_speed``
+ ``apply_tempo``), and local cloned voice resolution without pulling any
heavy ML wheels into Abogen's default installation.
"""

from __future__ import annotations

import importlib.util
import io
import threading
import wave
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import numpy as np

from abogen.domain.audio_helpers import to_float32
from abogen.tts_plugin.capabilities import VoiceLister
from abogen.tts_plugin.engine import Engine, EngineSession
from abogen.tts_plugin.errors import EngineError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.speed import SpeedRange, apply_tempo, split_speed
from abogen.tts_plugin.types import (
    AudioFormat,
    AudioSegment,
    Duration,
    SynthesisRequest,
    SynthesizedAudio,
)


def is_package_installed(module_name: str) -> bool:
    """Return True when ``module_name`` is importable without importing it."""
    try:
        return importlib.util.find_spec(module_name) is not None
    except Exception:
        return False


def encode_wav_and_segment(
    samples: np.ndarray,
    sample_rate: int,
    text: str,
) -> Tuple[bytes, AudioSegment, float]:
    """Package mono float32 ``samples`` into WAV bytes + AudioSegment + duration."""
    pcm = to_float32(samples).reshape(-1)
    if pcm.size == 0:
        raise EngineError("Engine produced empty audio")
    buf = io.BytesIO()
    try:
        import soundfile as sf

        sf.write(buf, pcm, int(sample_rate), format="WAV", subtype="PCM_16")
    except ImportError:
        pcm_i16 = np.clip(np.round(pcm * 32767.0), -32768, 32767).astype("<i2")
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(int(sample_rate))
            wav.writeframes(pcm_i16.tobytes())
    wav_bytes = buf.getvalue()
    duration = float(pcm.shape[0]) / float(sample_rate)
    segment = AudioSegment(
        graphemes=text,
        audio=pcm.tobytes(),
        sample_rate=int(sample_rate),
        tokens=(),
    )
    return wav_bytes, segment, duration


class OptionalLocalSession(EngineSession):
    """Session wrapper delegating synthesis to a lazily loaded local runtime."""

    def __init__(self, engine: "OptionalLocalEngine") -> None:
        self._engine = engine
        self._disposed = False

    def synthesize(self, request: SynthesisRequest) -> SynthesizedAudio:
        if self._disposed or self._engine._disposed:
            raise EngineError("Session or engine has been disposed")

        text = str(request.text or "").strip()
        if not text:
            raise EngineError("Synthesis text must not be empty")

        raw_voice = str(request.voice.key or self._engine.default_voice)
        req_params_early = (
            request.parameters.values
            if hasattr(request.parameters, "values")
            else (request.parameters or {})
        )
        explicit_clone = str(req_params_early.get("clone_audio_path") or "").strip()
        clone_wav: Optional[Path] = None
        clone_transcript: str = ""
        design_instruct: str = ""
        if explicit_clone:
            candidate = Path(explicit_clone).expanduser()
            if not candidate.is_file():
                raise ModelNotFoundError(f"Reference audio was not found: {candidate.name}")
            clone_wav = candidate
            clone_transcript = str(req_params_early.get("clone_transcript") or "")
        elif raw_voice.lower().startswith("clone:"):
            from abogen.domain.cloned_voices import get_cloned_voice

            resolved = get_cloned_voice(raw_voice)
            if resolved is None:
                raise ModelNotFoundError(f"Cloned reference voice not found: {raw_voice}")
            record, clone_wav = resolved
            clone_transcript = record.transcript
        elif raw_voice.lower().startswith("design:"):
            from abogen.domain.designed_voices import get_designed_voice

            designed = get_designed_voice(raw_voice)
            if designed is None:
                raise ModelNotFoundError(f"Designed voice not found: {raw_voice}")
            design_instruct = designed.instruct

        # An explicit reference clip is a cloning request even when the voice
        # key itself is neutral, so select cloning weights before loading.
        selection_key = raw_voice
        if clone_wav is not None and not raw_voice.lower().startswith("clone:"):
            selection_key = "clone:__explicit__"
        runtime = self._engine.ensure_runtime_for_voice(selection_key)

        merged_params: dict[str, Any] = {}
        try:
            from abogen.utils import load_config

            saved_cfg = load_config()
            saved_all = (saved_cfg or {}).get("provider_params")
            if isinstance(saved_all, dict):
                saved_engine = saved_all.get(self._engine.plugin_id)
                if isinstance(saved_engine, dict):
                    merged_params.update(saved_engine)
        except Exception:
            pass

        req_params = (
            request.parameters.values
            if hasattr(request.parameters, "values")
            else (request.parameters or {})
        )
        merged_params.update(dict(req_params))
        if design_instruct and not merged_params.get("instruct"):
            merged_params["instruct"] = design_instruct

        requested_speed = float(merged_params.get("speed", 1.0) or 1.0)
        native_speed, residual_tempo = split_speed(requested_speed, self._engine.speed_range)
        language = str(merged_params.get("language") or self._engine.default_language)

        audio, sr = self._engine.synthesize_with_runtime(
            runtime,
            text=text,
            voice_key=raw_voice,
            language=language,
            speed=native_speed,
            clone_wav=clone_wav,
            clone_transcript=clone_transcript,
            parameters=merged_params,
        )
        pcm = to_float32(audio).reshape(-1)
        if abs(residual_tempo - 1.0) >= 0.01:
            pcm = apply_tempo(pcm, residual_tempo, int(sr))
        wav_bytes, segment, duration = encode_wav_and_segment(pcm, int(sr), text)
        return SynthesizedAudio(
            data=wav_bytes,
            format=AudioFormat(mime="audio/wav", extension="wav"),
            duration=Duration(seconds=duration),
            segments=(segment,),
        )

    def dispose(self) -> None:
        self._disposed = True


class OptionalLocalEngine(Engine, VoiceLister):
    """Base Engine for optional local TTS engines with lazy runtime loading."""

    plugin_id: str = ""
    default_voice: str = "default"
    default_language: str = "en-US"
    speed_range: SpeedRange = None

    def __init__(
        self,
        *,
        voices: Iterable[VoiceManifest],
        runtime_factory: Optional[Callable[[], Any]] = None,
        runtime_selector: Optional[Callable[[str], Any]] = None,
        dispose_runtime: Optional[Callable[[Any], None]] = None,
    ) -> None:
        self._voices = tuple(voices)
        self._runtime_factory = runtime_factory
        self._runtime_selector = runtime_selector
        self._dispose_runtime = dispose_runtime
        self._runtime: Any = None
        self._runtime_key: str = ""
        self._lock = threading.RLock()
        self._disposed = False

    def listVoices(self, sourceId: str) -> List[VoiceManifest]:
        del sourceId
        return list(self._voices)

    def ensure_runtime(self) -> Any:
        with self._lock:
            if self._disposed:
                raise EngineError(f"{self.plugin_id} engine has been disposed")
            if self._runtime is None:
                if self._runtime_factory is None:
                    raise EngineError(
                        f"{self.plugin_id} has no runtime factory configured"
                    )
                self._runtime = self._runtime_factory()
                self._runtime_key = ""
            return self._runtime

    def ensure_runtime_for_voice(self, voice_key: str) -> Any:
        """Load the runtime matching a voice, switching variants when needed.

        Engines with several weight sets (Qwen3-TTS) override the selector so
        a cloned voice always loads the cloning weights and a designed voice
        always loads the design weights. Only one heavy runtime is kept loaded
        by default.
        """
        selector = self._runtime_selector
        if selector is None:
            return self.ensure_runtime()
        with self._lock:
            if self._disposed:
                raise EngineError(f"{self.plugin_id} engine has been disposed")
            runtime, key = selector(voice_key)
        with self._lock:
            if self._runtime is not None and key and key != self._runtime_key:
                previous = self._runtime
                self._runtime = None
                self._runtime_key = ""
                dispose = self._dispose_runtime
                if dispose is not None:
                    try:
                        dispose(previous)
                    except Exception:
                        pass
            self._runtime = runtime
            self._runtime_key = key
            return self._runtime

    def synthesize_with_runtime(
        self,
        runtime: Any,
        *,
        text: str,
        voice_key: str,
        language: str,
        speed: float,
        clone_wav: Optional[Path],
        clone_transcript: str,
        parameters: Any,
    ) -> Tuple[np.ndarray, int]:
        raise NotImplementedError

    def createSession(self) -> EngineSession:
        with self._lock:
            if self._disposed:
                raise EngineError(f"{self.plugin_id} engine has been disposed")
            return OptionalLocalSession(self)

    def dispose(self) -> None:
        with self._lock:
            if self._disposed:
                return
            self._disposed = True
            rt = self._runtime
            self._runtime = None
        if rt is not None and self._dispose_runtime is not None:
            try:
                self._dispose_runtime(rt)
            except Exception:
                pass


__all__ = [
    "OptionalLocalEngine",
    "OptionalLocalSession",
    "encode_wav_and_segment",
    "is_package_installed",
]
