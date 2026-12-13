"""Dot.TTS optional engine implementation (Apache-2.0, 48 kHz cloning)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed
from abogen.tts_plugin.seeding import apply_seed

DOTS_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Reference Voice Required", tags=("multilingual",)),
)
DOTS_DEFAULT_MODEL = "rednote-hilab/dots.tts-soar"
DOTS_SAMPLE_RATE = 48000


def is_available() -> bool:
    """Return True when ``dots_tts`` is installed."""
    return is_package_installed("dots_tts") and is_package_installed("torch")


def _default_runtime_factory(
    model_id: str,
    device: str,
    model_path: Optional[Path] = None,
) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "Dot.TTS runtime is not installed. Install it from Settings > Providers & Models."
        )
    if model_path is None and is_offline_mode():
        raise ModelNotFoundError(
            "Dot.TTS weights are not installed. Install them from Models; "
            "Strict Offline Mode stops model downloads."
        )
    target = str(model_path or model_id)
    is_local = model_path is not None and Path(model_path).expanduser().exists()
    precision = "bfloat16" if str(device or "").startswith("cuda") else "float32"
    try:
        from dots_tts.runtime import DotsTtsRuntime  # type: ignore[import-not-found]

        kwargs: dict[str, Any] = {"precision": precision}
        if is_local:
            # Keep the Hub out of the load path for a recorded local snapshot.
            kwargs["local_files_only"] = True
        try:
            return DotsTtsRuntime.from_pretrained(target, **kwargs)
        except TypeError:
            # Older runtime releases do not declare local_files_only.
            if not kwargs.pop("local_files_only", None):
                raise
            return DotsTtsRuntime.from_pretrained(target, **kwargs)
    except Exception as exc:
        raise ModelLoadError(f"Failed to load Dot.TTS '{target}': {exc}") from exc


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
        model_path: Optional[Path] = None,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.device = device or "cpu"
        self.model_id = model_id
        self.model_path = model_path
        super().__init__(
            voices=DOTS_VOICES,
            runtime_factory=runtime_factory
            or (
                lambda: _default_runtime_factory(
                    self.model_id, self.device, self.model_path
                )
            ),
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
        del voice_key, speed
        apply_seed(parameters.get("seed"), self.device)
        if clone_wav is None:
            raise InvalidInputError("Dot.TTS requires a cloned reference voice.")
        result = runtime.generate(
            text=text,
            prompt_audio_path=str(clone_wav),
            prompt_text=clone_transcript,
            language=language.split("-")[0].lower(),
        )
        if isinstance(result, dict):
            audio = result.get("audio")
            sample_rate = int(result.get("sample_rate") or DOTS_SAMPLE_RATE)
        else:
            audio = result
            sample_rate = DOTS_SAMPLE_RATE
        if hasattr(audio, "detach"):
            audio = audio.detach().cpu().numpy()
        return np.asarray(audio, dtype=np.float32).reshape(-1), sample_rate
