"""VoxCPM optional engine implementation (Apache-2.0, EN/ZH voice cloning)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.tts_plugin.errors import ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed

VOXCPM_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Default Narrator", tags=("en", "zh")),
)
VOXCPM_DEFAULT_MODEL = "openbmb/VoxCPM1.5"
VOXCPM_SAMPLE_RATE = 44100


def is_available() -> bool:
    """Return True when ``voxcpm`` and ``torch`` are installed."""
    return is_package_installed("voxcpm") and is_package_installed("torch")


def _default_runtime_factory(model_id: str) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "VoxCPM runtime is not installed. Install it from Settings > Providers & Models."
        )
    try:
        from voxcpm import VoxCPM  # type: ignore[import-not-found]

        return VoxCPM.from_pretrained(model_id)
    except Exception as exc:
        raise ModelLoadError(f"Failed to load VoxCPM '{model_id}': {exc}") from exc


class VoxCPMEngine(OptionalLocalEngine):
    """OpenBMB VoxCPM optional local engine."""

    plugin_id = "voxcpm"
    default_voice = "default"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        model_id: str = VOXCPM_DEFAULT_MODEL,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.model_id = model_id
        super().__init__(
            voices=VOXCPM_VOICES,
            runtime_factory=runtime_factory or (lambda: _default_runtime_factory(self.model_id)),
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
        del voice_key, language, speed
        prompt_text = text
        design_instruct = str(parameters.get("instruct") or "").strip()
        if clone_wav is None and design_instruct:
            prompt_text = f"({design_instruct}) {text}"
        kwargs: dict[str, Any] = {"text": prompt_text}
        if clone_wav is not None:
            kwargs["prompt_wav_path"] = str(clone_wav)
            if clone_transcript:
                kwargs["prompt_text"] = clone_transcript
        if parameters.get("cfg_value") is not None:
            kwargs["cfg_value"] = float(parameters["cfg_value"])
        if parameters.get("inference_timesteps") is not None:
            kwargs["inference_timesteps"] = int(parameters["inference_timesteps"])
        if parameters.get("denoise") is not None:
            kwargs["denoise"] = bool(parameters["denoise"])
        audio = runtime.generate(**kwargs)
        sr = int(getattr(getattr(runtime, "tts_model", None), "sample_rate", VOXCPM_SAMPLE_RATE) or VOXCPM_SAMPLE_RATE)
        return np.asarray(audio, dtype=np.float32), sr
