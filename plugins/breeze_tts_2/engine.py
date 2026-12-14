"""Breeze-TTS-2 Local optional engine (PyTorch ``breeze_infer`` runtime)."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed

BREEZE_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Breeze Narrator", tags=("en", "zh")),
    VoiceManifest(id="narrator_warm", name="Breeze Warm Studio", tags=("en", "zh", "warm")),
    VoiceManifest(id="narrator_clear", name="Breeze Crisp Documentary", tags=("en", "zh", "clear")),
)

BREEZE_SAMPLE_RATE = 24000
BREEZE_DEFAULT_MODEL = "BreezeBlue/breeze-tts-2"


def is_available() -> bool:
    """Return True when the official ``breeze_infer`` runtime is installed."""
    return is_package_installed("breeze_infer") and is_package_installed("torch")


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


def _supported_kwargs(func: Any, kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Drop keyword arguments a callable does not declare."""
    try:
        parameters = inspect.signature(func).parameters
    except (TypeError, ValueError):
        return dict(kwargs)
    if any(
        item.kind is inspect.Parameter.VAR_KEYWORD for item in parameters.values()
    ):
        return dict(kwargs)
    return {key: value for key, value in kwargs.items() if key in parameters}


def _instruction_keyword(func: Any) -> str:
    """Match the runtime's own spelling for the voice-design instruction."""
    try:
        parameters = inspect.signature(func).parameters
    except (TypeError, ValueError):
        return "instruct"
    if "instruct" in parameters and "instruction" not in parameters:
        return "instruct"
    if "instruction" in parameters:
        return "instruction"
    return "instruct"


class _BreezeInferRuntime:
    """Adapter exposing ``generate()`` over the official inference package.

    ``breeze_infer`` ships inference code rather than a ready-made pipeline:
    ``load_runtime()`` returns a tokenizer, the model and the bundled audio
    tokenizer, and prompts are assembled with ``prepare_inputs()``. This thin
    wrapper keeps that knowledge inside the plugin and gives the engine the
    same ``generate()`` contract every other local plugin uses.
    """

    def __init__(self, target: str, device: str) -> None:
        from breeze_infer.runtime import load_runtime  # type: ignore[import-not-found]

        self.device = device or "cpu"
        tokenizer, model, audio_tokenizer = load_runtime(
            Path(target),
            device=self.device,
            attn_implementation="eager",
        )
        self.tokenizer = tokenizer
        self.model = model
        self.audio_tokenizer = audio_tokenizer
        self.sample_rate = int(
            getattr(getattr(model, "config", None), "codec_sample_rate", None)
            or BREEZE_SAMPLE_RATE
        )

    def generate(
        self,
        *,
        text: str,
        instruction: Optional[str] = None,
        cfg_scale: float = 1.0,
        seed: Optional[int] = None,
        ref_audio: Optional[str] = None,
        ref_text: str = "",
    ) -> np.ndarray:
        from breeze_infer.runtime import set_all_seeds  # type: ignore[import-not-found]
        from breeze_infer.templates import (  # type: ignore[import-not-found]
            get_template,
            prepare_inputs,
            select_template_name,
        )

        request: Dict[str, Any] = {"id": "abogen", "text": text, "speaker": "S0"}
        if instruction:
            request["instruction"] = str(instruction)
        if ref_audio:
            request["ref_audio_path"] = str(ref_audio)
            request["ref_text"] = str(ref_text or "")
        if seed is not None:
            set_all_seeds(int(seed))
        inputs = prepare_inputs(
            self.tokenizer,
            self.audio_tokenizer,
            self.model,
            [request],
            get_template(select_template_name(request)),
            guidance_scale=float(cfg_scale or 1.0),
            guidance_scale_ref=None,
            guidance_scale_ins=None,
        )
        import torch

        with torch.inference_mode():
            audio = self.model.generate(
                **inputs,
                output_audio=True,
                audio_tokenizer=self.audio_tokenizer,
            )
        if hasattr(audio, "detach"):
            audio = audio.detach().cpu().numpy()
        return np.asarray(audio, dtype=np.float32)


def _resolve_model_dir(model_id: str, model_path: Optional[Path]) -> str:
    """Return a local checkpoint directory for the inference package."""
    if model_path is not None:
        if model_path.is_dir():
            return str(model_path)
        raise ModelNotFoundError(
            f"Breeze-TTS-2 checkpoint folder was not found: {model_path}. "
            "Install the model from Models."
        )
    target = (model_id or BREEZE_DEFAULT_MODEL).partition("::")[0].strip()
    candidate = Path(target).expanduser()
    if candidate.is_dir():
        return str(candidate)
    if is_offline_mode():
        raise ModelNotFoundError(
            "Breeze-TTS-2 weights are not installed. Install them from Models; "
            "Strict Offline Mode stops model downloads."
        )
    try:
        from huggingface_hub import snapshot_download

        return snapshot_download(repo_id=target)
    except Exception as exc:
        raise ModelLoadError(f"Failed to fetch Breeze-TTS-2 '{target}': {exc}") from exc


def _default_runtime_factory(
    model_id: str,
    model_path: Optional[Path] = None,
    device: str = "cpu",
) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "Breeze-TTS-2 runtime is not installed. Install it from Models in the sidebar "
            "and accept its Personal / Non-Commercial license."
        )
    try:
        target = _resolve_model_dir(model_id, model_path)
        return _BreezeInferRuntime(target, device)
    except ModelNotFoundError:
        raise
    except Exception as exc:
        raise ModelLoadError(f"Failed to load Breeze-TTS-2 runtime: {exc}") from exc


class BreezeTTS2Engine(OptionalLocalEngine):
    """Breeze-TTS-2 Local optional engine (Non-Commercial v1.1 weights)."""

    plugin_id = "breeze_tts_2"
    default_voice = "default"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        model_id: str = BREEZE_DEFAULT_MODEL,
        model_path: Optional[Path] = None,
        device: str = "cpu",
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.model_id = model_id
        self.model_path = model_path
        self.device = device or "cpu"
        super().__init__(
            voices=BREEZE_VOICES,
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
        generate = getattr(runtime, "generate", None)
        if not callable(generate):
            raise ModelLoadError("Breeze-TTS-2 runtime does not expose a generate() entry point.")
        instruct = str(parameters.get("instruct") or "").strip()
        cfg_scale = parameters.get("cfg_scale")
        seed = parameters.get("seed")
        kwargs: Dict[str, Any] = {
            "text": text,
            _instruction_keyword(generate): instruct or None,
            "cfg_scale": float(cfg_scale) if cfg_scale is not None else None,
            "seed": int(seed) if seed is not None else None,
            "ref_audio": str(clone_wav) if clone_wav is not None else None,
            "ref_text": str(clone_transcript or ""),
        }
        kwargs = {
            key: value
            for key, value in _supported_kwargs(generate, kwargs).items()
            if value is not None
        }
        result = generate(**kwargs)
        if isinstance(result, tuple) and len(result) == 2:
            first, second = result
            if isinstance(first, (int, float)) and not isinstance(first, bool):
                return np.asarray(second, dtype=np.float32), int(first)
            return np.asarray(first, dtype=np.float32), int(second)
        return np.asarray(result, dtype=np.float32), int(
            getattr(runtime, "sample_rate", BREEZE_SAMPLE_RATE) or BREEZE_SAMPLE_RATE
        )
