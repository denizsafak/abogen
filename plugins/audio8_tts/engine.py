"""Audio8 TTS 0.6B optional engine implementation (Apache-2.0, 44.1 kHz multilingual cloning)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed

AUDIO8_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Reference Voice Required", tags=("multilingual",)),
)
AUDIO8_DEFAULT_MODEL = "Edge0/Audio8-TTS-Preview-0.6b"
AUDIO8_SAMPLE_RATE = 44100


def is_available() -> bool:
    """Return True when ``audio8_tts`` (or ``transformers`` + ``torch`` + marker) is installed."""
    return is_package_installed("audio8_tts")


def _default_runtime_factory(model_id: str, device: str) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "Audio8 TTS runtime is not installed. Install it from Settings > Providers & Models."
        )
    try:
        from transformers import AutoModel, AutoProcessor  # type: ignore[import-not-found]

        processor = AutoProcessor.from_pretrained(model_id, trust_remote_code=True)
        model = AutoModel.from_pretrained(model_id, trust_remote_code=True).eval().to(device)
        return {"processor": processor, "model": model}
    except Exception as exc:
        raise ModelLoadError(f"Failed to load Audio8 TTS '{model_id}': {exc}") from exc


class Audio8TTSEngine(OptionalLocalEngine):
    """Audio8 0.6B 44.1 kHz multilingual zero-shot cloning engine."""

    plugin_id = "audio8_tts"
    default_voice = "default"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        device: str = "cpu",
        model_id: str = AUDIO8_DEFAULT_MODEL,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.device = device or "cpu"
        self.model_id = model_id
        super().__init__(
            voices=AUDIO8_VOICES,
            runtime_factory=runtime_factory or (lambda: _default_runtime_factory(self.model_id, self.device)),
        )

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
        del voice_key, speed, parameters
        if clone_wav is None or not clone_transcript:
            raise InvalidInputError(
                "Audio8 TTS requires a cloned reference voice with an exact transcript."
            )
        if callable(getattr(runtime, "generate", None)):
            audio = runtime.generate(
                text=text,
                language=language.split("-")[0].lower(),
                ref_audio=str(clone_wav),
                ref_text=clone_transcript,
            )
            return np.asarray(audio, dtype=np.float32), AUDIO8_SAMPLE_RATE
        raise ModelLoadError("Audio8 TTS runtime does not expose a generate() entry point.")
