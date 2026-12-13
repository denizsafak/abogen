"""Dot.TTS optional engine implementation (Apache-2.0, 48 kHz cloning)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed

DOTS_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Reference Voice Required", tags=("multilingual",)),
)
DOTS_DEFAULT_MODEL = "rednote-hilab/dots.tts-soar"
DOTS_SAMPLE_RATE = 48000


def is_available() -> bool:
    """Return True when ``dots_tts`` is installed."""
    return is_package_installed("dots_tts") and is_package_installed("torch")


def _default_runtime_factory(model_id: str, device: str) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "Dot.TTS runtime is not installed. Install it from Settings > Providers & Models."
        )
    try:
        import dots_tts  # type: ignore[import-not-found]

        return dots_tts.load_model(model_id, device=device)
    except Exception as exc:
        raise ModelLoadError(f"Failed to load Dot.TTS '{model_id}': {exc}") from exc


class DotsTTSEngine(OptionalLocalEngine):
    """Dot.TTS 48 kHz optional cloning engine."""

    plugin_id = "dots_tts"
    default_voice = "default"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        device: str = "cpu",
        model_id: str = DOTS_DEFAULT_MODEL,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.device = device or "cpu"
        self.model_id = model_id
        super().__init__(
            voices=DOTS_VOICES,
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
        if clone_wav is None:
            raise InvalidInputError("Dot.TTS requires a cloned reference voice.")
        audio = runtime.generate(
            text=text,
            prompt_wav=str(clone_wav),
            prompt_text=clone_transcript,
            language=language.split("-")[0].lower(),
        )
        return np.asarray(audio, dtype=np.float32), DOTS_SAMPLE_RATE
