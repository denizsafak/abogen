"""VoxCPM 2 optional engine implementation (Apache-2.0, EN/ZH cloning & voice design)."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed
from abogen.tts_plugin.seeding import apply_seed

VOXCPM_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Default Narrator", tags=("en", "zh")),
)
VOXCPM_DEFAULT_MODEL = "openbmb/VoxCPM2"
VOXCPM_SAMPLE_RATE = 48000


def is_available() -> bool:
    """Return True when ``voxcpm`` and ``torch`` are installed."""
    return is_package_installed("voxcpm") and is_package_installed("torch")


def _accepts_keyword(func: Any, name: str) -> bool:
    """Return True when a callable declares ``name`` (or takes ``**kwargs``)."""
    try:
        parameters = inspect.signature(func).parameters
    except (TypeError, ValueError):
        return True
    if name in parameters:
        return True
    return any(
        item.kind is inspect.Parameter.VAR_KEYWORD for item in parameters.values()
    )


def _default_runtime_factory(
    model_id: str,
    model_path: Optional[Path] = None,
    device: str = "cpu",
) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "VoxCPM runtime is not installed. Install it from Settings > Providers & Models."
        )
    if model_path is None and is_offline_mode():
        raise ModelNotFoundError(
            "VoxCPM weights are not installed. Install them from Models; "
            "Strict Offline Mode stops model downloads."
        )
    target = str(model_path or model_id)
    is_local = model_path is not None and Path(model_path).expanduser().exists()
    try:
        from voxcpm import VoxCPM  # type: ignore[import-not-found]

        loader = VoxCPM.from_pretrained
        kwargs: dict[str, Any] = {
            "load_denoiser": False,
            "optimize": False,
            "local_files_only": is_local or is_offline_mode(),
        }
        if device and _accepts_keyword(loader, "device"):
            kwargs["device"] = str(device)
        return loader(target, **kwargs)
    except Exception as exc:
        raise ModelLoadError(f"Failed to load VoxCPM '{target}': {exc}") from exc


class VoxCPMEngine(OptionalLocalEngine):
    """OpenBMB VoxCPM 2 optional local engine."""

    plugin_id = "voxcpm"
    default_voice = "default"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        model_id: str = VOXCPM_DEFAULT_MODEL,
        model_path: Optional[Path] = None,
        device: str = "cpu",
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.model_id = model_id
        self.model_path = model_path
        self.device = device or "cpu"
        super().__init__(
            voices=VOXCPM_VOICES,
            runtime_factory=runtime_factory
            or (
                lambda: _default_runtime_factory(
                    self.model_id, self.model_path, self.device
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
        del voice_key, language, speed
        apply_seed(
            parameters.get("seed"),
            str(getattr(runtime, "device", "cpu") or "cpu"),
        )
        control = str(parameters.get("instruct") or "").strip()
        prompt_text = f"({control}){text}" if control else text
        reference = str(clone_wav) if clone_wav is not None else None
        ref_text = (clone_transcript or "").strip()

        kwargs: dict[str, Any] = {"text": prompt_text}
        if clone_wav is None:
            # Voice design: the description in the text is the only condition.
            kwargs["reference_wav_path"] = None
            kwargs["prompt_wav_path"] = None
            kwargs["prompt_text"] = None
        elif control:
            # Controllable cloning: keep the speaker but follow the direction.
            kwargs["reference_wav_path"] = reference
            kwargs["prompt_wav_path"] = None
            kwargs["prompt_text"] = None
        elif ref_text:
            # Continuation cloning: the reference transcript guides prosody.
            kwargs["reference_wav_path"] = reference
            kwargs["prompt_wav_path"] = reference
            kwargs["prompt_text"] = ref_text
        else:
            # Reference-only cloning: timbre from the reference clip alone.
            kwargs["reference_wav_path"] = reference
            kwargs["prompt_wav_path"] = None
            kwargs["prompt_text"] = None

        cfg_value = parameters.get("cfg_value")
        kwargs["cfg_value"] = float(cfg_value) if cfg_value is not None else 2.0
        timesteps = parameters.get("inference_timesteps")
        kwargs["inference_timesteps"] = int(timesteps) if timesteps is not None else 10
        max_len = parameters.get("max_len")
        kwargs["max_len"] = (
            max(2, min(4096, int(max_len))) if max_len is not None else 4096
        )
        kwargs["retry_badcase"] = False

        audio = runtime.generate(**kwargs)
        sample_rate = getattr(runtime, "sample_rate", None) or getattr(
            getattr(runtime, "tts_model", None), "sample_rate", None
        )
        return np.asarray(audio, dtype=np.float32), int(
            sample_rate or VOXCPM_SAMPLE_RATE
        )
