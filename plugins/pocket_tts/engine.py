"""Kyutai Pocket TTS optional engine implementation (CPU-first + voice cloning)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed

POCKET_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="alba", name="Alba", tags=("en", "female")),
    VoiceManifest(id="marius", name="Marius", tags=("en", "male")),
    VoiceManifest(id="javert", name="Javert", tags=("en", "male")),
    VoiceManifest(id="jean", name="Jean", tags=("en", "male")),
    VoiceManifest(id="fantine", name="Fantine", tags=("en", "female")),
    VoiceManifest(id="cosette", name="Cosette", tags=("en", "female")),
    VoiceManifest(id="eponine", name="Eponine", tags=("en", "female")),
    VoiceManifest(id="azelma", name="Azelma", tags=("en", "female")),
)

POCKET_DEFAULT_VARIANT = "b6369a24"
POCKET_SAMPLE_RATE = 24000


def is_available() -> bool:
    """Return True when ``pocket_tts`` and ``torch`` are installed."""
    return is_package_installed("pocket_tts") and is_package_installed("torch")


def _default_runtime_factory(variant: str) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "Pocket TTS runtime is not installed. Install it from Settings > Providers & Models."
        )
    if is_offline_mode():
        # Allow local HF cache use; huggingface_hub respects HF_HUB_OFFLINE when set.
        pass
    try:
        from pocket_tts import TTSModel  # type: ignore[import-not-found]

        return TTSModel.load_model(variant=variant)
    except Exception as exc:
        raise ModelLoadError(f"Failed to load Pocket TTS model '{variant}': {exc}") from exc


class PocketTTSEngine(OptionalLocalEngine):
    """Kyutai Pocket TTS 100M local CPU-first engine with zero-shot cloning."""

    plugin_id = "pocket_tts"
    default_voice = "alba"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        variant: str = POCKET_DEFAULT_VARIANT,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.variant = variant
        self._state_cache: dict[str, Any] = {}
        super().__init__(
            voices=POCKET_VOICES,
            runtime_factory=runtime_factory or (lambda: _default_runtime_factory(self.variant)),
        )

    def _voice_state(self, runtime: Any, voice_key: str, clone_wav: Optional[Path]) -> Any:
        cache_key = str(clone_wav) if clone_wav is not None else f"builtin:{voice_key}"
        if cache_key in self._state_cache:
            return self._state_cache[cache_key]
        if clone_wav is not None:
            if not clone_wav.is_file():
                raise InvalidInputError(f"Cloned reference audio missing: {clone_wav}")
            state = runtime.get_state_for_audio_prompt(str(clone_wav))
        else:
            valid = {v.id for v in POCKET_VOICES}
            prompt_name = voice_key if voice_key in valid else self.default_voice
            state = runtime.get_state_for_audio_prompt(prompt_name)
        self._state_cache[cache_key] = state
        return state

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
        del language, speed, clone_transcript
        state = self._voice_state(runtime, voice_key, clone_wav)
        kwargs: dict[str, Any] = {}
        if parameters.get("lsd_decode_steps") is not None:
            kwargs["lsd_decode_steps"] = int(parameters["lsd_decode_steps"])
        if parameters.get("temperature") is not None:
            kwargs["temp"] = float(parameters["temperature"])
        try:
            tensor = runtime.generate_audio(state, text, **kwargs)
        except TypeError:
            tensor = runtime.generate_audio(state, text)
        if hasattr(tensor, "detach"):
            audio = tensor.detach().cpu().numpy()
        else:
            audio = np.asarray(tensor)
        sr = int(getattr(runtime, "sample_rate", POCKET_SAMPLE_RATE) or POCKET_SAMPLE_RATE)
        return np.asarray(audio, dtype=np.float32), sr
