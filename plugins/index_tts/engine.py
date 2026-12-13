"""IndexTTS 2 / 2.5 optional engine implementation (Apache-2.0, multilingual cloning)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed

INDEX_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Reference Voice Required", tags=("multilingual",)),
)
INDEX_SAMPLE_RATE = 22050


def is_available() -> bool:
    """Return True when ``indextts`` and ``torch`` are installed."""
    return is_package_installed("indextts") and is_package_installed("torch")


def _default_runtime_factory(model_dir: Optional[Path], device: str) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "IndexTTS runtime is not installed. Install it from Settings > Providers & Models."
        )
    if model_dir is None and is_offline_mode():
        raise ModelNotFoundError(
            "IndexTTS weights are not installed. Install them from Models; "
            "Strict Offline Mode stops model downloads."
        )
    if model_dir is not None and not (model_dir / "config.yaml").is_file():
        raise ModelNotFoundError(
            f"IndexTTS config.yaml is missing from {model_dir}. Reinstall the model from Models."
        )
    try:
        from indextts.infer_v2 import IndexTTS2  # type: ignore[import-not-found]

        cfg = str((model_dir / "config.yaml") if model_dir else "checkpoints/config.yaml")
        return IndexTTS2(cfg_path=cfg, model_dir=str(model_dir or "checkpoints"), device=device)
    except Exception as exc:
        raise ModelLoadError(f"Failed to load IndexTTS: {exc}") from exc


class IndexTTSEngine(OptionalLocalEngine):
    """IndexTTS 2/2.5 optional multilingual cloning engine."""

    plugin_id = "index_tts"
    default_voice = "default"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        device: str = "cpu",
        model_dir: Optional[Path] = None,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.device = device or "cpu"
        self.model_dir = model_dir
        super().__init__(
            voices=INDEX_VOICES,
            runtime_factory=runtime_factory or (lambda: _default_runtime_factory(self.model_dir, self.device)),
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
        del voice_key, language, speed, clone_transcript
        if clone_wav is None:
            raise InvalidInputError("IndexTTS requires a cloned reference voice.")
        emo_alpha = float(parameters.get("emotion_strength", 0.6) or 0.6)
        audio = runtime.infer(
            spk_audio_prompt=str(clone_wav),
            text=text,
            emo_alpha=emo_alpha,
        )
        sr = int(getattr(runtime, "sample_rate", INDEX_SAMPLE_RATE) or INDEX_SAMPLE_RATE)
        return np.asarray(audio, dtype=np.float32), sr
