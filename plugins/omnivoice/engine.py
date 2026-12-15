"""OmniVoice Local optional engine implementation (600+ languages, cloning & design)."""

from __future__ import annotations

import os
import sys
from collections import OrderedDict
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

import numpy as np

from abogen.domain.designed_voices import validate_omnivoice_instruct
from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.offload import (
    accelerate_available,
    attach_offload_dir,
    build_accelerate_offload_kwargs,
    cleanup_offload_dir,
    clear_cuda_cache,
    is_cuda_oom,
    release_offload_dir,
)
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed
from abogen.tts_plugin.utils import (
    packages_installed,
    raise_model_load_error,
    require_runtime_available,
    require_weights_or_offline,
)
from abogen.tts_plugin.precision import select_runtime_dtype
from abogen.tts_plugin.seeding import apply_seed

OMNIVOICE_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="OmniVoice Balanced", tags=("multilingual", "neutral")),
    VoiceManifest(id="female_young", name="OmniVoice Female Studio", tags=("multilingual", "female")),
    VoiceManifest(id="male_calm", name="OmniVoice Male Deep", tags=("multilingual", "male")),
    VoiceManifest(id="female_british", name="OmniVoice Female British", tags=("en-GB", "female")),
    VoiceManifest(id="male_british", name="OmniVoice Male British", tags=("en-GB", "male")),
    VoiceManifest(id="female_whisper", name="OmniVoice Soft Whisper", tags=("multilingual", "female")),
)

_PRESET_INSTRUCTS: dict[str, str] = {
    "default": "",
    "female_young": "female, young adult, moderate pitch",
    "male_calm": "male, middle-aged, low pitch",
    "female_british": "female, british accent, moderate pitch",
    "male_british": "male, british accent, low pitch",
    "female_whisper": "female, whisper",
}

OMNIVOICE_DEFAULT_MODEL = "k2-fsa/OmniVoice"
OMNIVOICE_SAMPLE_RATE = 24000

#: Speaker conditioning tensors are large; keep only the most recent clones.
_CLONE_PROMPT_CACHE_SIZE = 16


def _generation_config(cfg_fields: Dict[str, Any]) -> Any:
    """Build a generation config without breaking on upstream field renames.

    Only fields the installed runtime actually declares are forwarded, and a
    runtime that renamed them simply receives the plain defaults instead of
    raising in the middle of synthesis.
    """
    try:
        from omnivoice.models.omnivoice import (  # type: ignore[import-not-found]
            OmniVoiceGenerationConfig,
        )
    except (ImportError, AttributeError):
        return None
    builder = getattr(OmniVoiceGenerationConfig, "from_dict", None)
    if callable(builder):
        try:
            return builder(cfg_fields)
        except (TypeError, ValueError):
            pass
    if not is_dataclass(OmniVoiceGenerationConfig):
        return None
    valid = {item.name for item in fields(OmniVoiceGenerationConfig)}
    filtered = {key: value for key, value in cfg_fields.items() if key in valid}
    if not filtered:
        return None
    try:
        return OmniVoiceGenerationConfig(**filtered)
    except TypeError:
        return None


def _resolve_device_map(requested: str) -> str:
    """Return the loader device map for a requested device.

    CUDA and Intel XPU are pinned to one device so every layer lands on the
    same accelerator, Apple Silicon maps to ``mps``, and anything else falls
    back to the CPU.
    """
    dev = (requested or "").strip().lower()
    if dev.startswith(("cuda", "xpu")):
        return dev if ":" in dev else f"{dev}:0"
    if dev.startswith("mps"):
        return "mps"
    return "cpu"


def is_available() -> bool:
    """Return True when ``omnivoice`` and ``torch`` are installed."""
    return packages_installed(is_package_installed, "omnivoice", "torch")


def _load_omnivoice(loader: Any, target: str, kwargs: dict) -> Any:
    """Call the loader, retrying once without an unsupported kwarg."""
    try:
        return loader(target, **kwargs)
    except TypeError:
        # Older runtime without the transformers local_files_only flag.
        if "local_files_only" not in kwargs:
            raise
        kwargs.pop("local_files_only", None)
        return loader(target, **kwargs)


def _dispose_omnivoice_runtime(runtime: Any) -> None:
    """Drop an offload folder and cached CUDA blocks for one runtime."""
    release_offload_dir(runtime)
    clear_cuda_cache()


def _default_runtime_factory(
    model_id: str,
    device: str,
    model_path: Optional[Path] = None,
) -> Any:
    require_runtime_available(
        is_available(),
        "OmniVoice runtime is not installed. Install it from Models in the sidebar "
        "and accept its Non-Commercial CC-BY-NC-4.0 license.",
    )
    require_weights_or_offline(
        model_path,
        "OmniVoice weights are not installed. Install them from Models; "
        "Strict Offline Mode stops model downloads.",
        is_offline=is_offline_mode,
    )
    target = str(model_path or model_id)
    if is_offline_mode():
        # Avoid the kernels-community rotary kernel fetch; the standard
        # PyTorch rotary implementation loads fine without network access.
        os.environ["USE_HUB_KERNELS"] = "OFF"
    try:
        from omnivoice import OmniVoice  # type: ignore[import-not-found]

        loader = OmniVoice.from_pretrained
        device_map = _resolve_device_map(device)
        kwargs: dict[str, Any] = {"device_map": device_map}
        if model_path is not None:
            # A recorded local snapshot must never trigger a Hub lookup.
            kwargs["local_files_only"] = True
        try:
            import torch

            # Universal precision: native bfloat16 where the accelerator has
            # native bfloat16 cores, float16 on Turing, AMD RDNA1/RDNA2 and
            # Apple Silicon, float32 on the CPU.
            dtype = select_runtime_dtype(torch, device_map)
            if dtype is not None:
                kwargs["dtype"] = dtype
        except Exception:
            pass
        try:
            runtime = _load_omnivoice(loader, target, kwargs)
        except Exception as exc:
            if not (
                is_cuda_oom(exc)
                and device_map.startswith("cuda")
                and accelerate_available()
            ):
                raise
            clear_cuda_cache()
            print(
                "[omnivoice] Full GPU load exceeded free VRAM; "
                "retrying with GPU -> RAM -> disk offload...",
                file=sys.stderr,
                flush=True,
            )
            offload_kwargs, offload_dir = build_accelerate_offload_kwargs(
                device_map, engine_id="omnivoice"
            )
            kwargs.pop("device_map", None)
            kwargs.update(offload_kwargs)
            try:
                runtime = loader(target, **kwargs)
            except Exception:
                # A failed offload retry must not leave shards behind on disk.
                cleanup_offload_dir(offload_dir)
                raise
            attach_offload_dir(runtime, offload_dir)
        return runtime
    except Exception as exc:
        raise_model_load_error("OmniVoice", exc, target=target)


class OmniVoiceEngine(OptionalLocalEngine):
    """k2-fsa OmniVoice 0.6B optional engine (CC-BY-NC-4.0 weights)."""

    plugin_id = "omnivoice"
    default_voice = "default"
    default_language = "en-US"
    speed_range = (0.7, 1.5)

    def __init__(
        self,
        *,
        device: str = "cpu",
        model_id: str = OMNIVOICE_DEFAULT_MODEL,
        model_path: Optional[Path] = None,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.device = _resolve_device_map(device)
        self.model_id = model_id
        self.model_path = model_path
        self._clone_prompt_cache: "OrderedDict[Tuple[str, str], Any]" = OrderedDict()
        self._clone_prompt_runtime: Any = None
        super().__init__(
            voices=OMNIVOICE_VOICES,
            runtime_factory=runtime_factory
            or (
                lambda: _default_runtime_factory(
                    self.model_id, self.device, self.model_path
                )
            ),
            dispose_runtime=_dispose_omnivoice_runtime,
        )

    def _voice_clone_prompt(
        self,
        runtime: Any,
        clone_wav: Path,
        clone_transcript: str,
    ) -> Any:
        """Return a cached clone prompt, or None when the runtime lacks it."""
        create = getattr(runtime, "create_voice_clone_prompt", None)
        if not callable(create):
            return None
        with self._lock:
            if self._clone_prompt_runtime is not runtime:
                self._clone_prompt_cache.clear()
                self._clone_prompt_runtime = runtime
            key = (str(clone_wav), (clone_transcript or "").strip())
            cached = self._clone_prompt_cache.get(key)
            if cached is not None:
                self._clone_prompt_cache.move_to_end(key)
                return cached
        # An empty transcript (never None) tells OmniVoice to clone straight
        # from the audio tokens. None makes it download Whisper ASR to
        # transcribe the reference, which fails in offline workers.
        prompt = create(
            ref_audio=str(clone_wav), ref_text=(clone_transcript or "").strip()
        )
        with self._lock:
            self._clone_prompt_cache[key] = prompt
            self._clone_prompt_cache.move_to_end(key)
            # One cached prompt per reference clip; cap the LRU so a library of
            # cloned voices cannot grow conditioning tensors without bound.
            while len(self._clone_prompt_cache) > _CLONE_PROMPT_CACHE_SIZE:
                self._clone_prompt_cache.popitem(last=False)
        return prompt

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
        raw_instruct = str(parameters.get("instruct") or "").strip()
        if not raw_instruct and clone_wav is None:
            raw_instruct = _PRESET_INSTRUCTS.get(voice_key, "")

        validated_instruct = ""
        if raw_instruct:
            try:
                validated_instruct = validate_omnivoice_instruct(raw_instruct)
            except ValueError as exc:
                raise InvalidInputError(str(exc)) from exc

        kwargs: dict[str, Any] = {
            "text": text,
            "language": (language or "en").split("-")[0].lower(),
            "speed": float(speed),
        }
        apply_seed(parameters.get("seed"), self.device)
        if clone_wav is not None:
            prompt = self._voice_clone_prompt(runtime, clone_wav, clone_transcript)
            if prompt is not None:
                kwargs["voice_clone_prompt"] = prompt
            else:
                kwargs["ref_audio"] = str(clone_wav)
                # Same rule as the clone prompt: an empty string keeps
                # generate() offline instead of triggering Whisper ASR.
                kwargs["ref_text"] = (clone_transcript or "").strip()
        elif validated_instruct:
            kwargs["instruct"] = validated_instruct

        cfg_fields: dict[str, Any] = {}
        for key in ("num_step", "guidance_scale", "t_shift", "denoise"):
            if key in parameters and parameters[key] is not None:
                cfg_fields[key] = parameters[key]
        if cfg_fields:
            generation_config = _generation_config(cfg_fields)
            if generation_config is not None:
                kwargs["generation_config"] = generation_config

        if callable(getattr(runtime, "generate", None)):
            result = runtime.generate(**kwargs)
            if isinstance(result, tuple) and len(result) == 2:
                return np.asarray(result[0], dtype=np.float32), int(result[1])
            tensor = result[0] if isinstance(result, list) else result
            if hasattr(tensor, "detach"):
                audio = tensor.detach().cpu().numpy()
            else:
                audio = np.asarray(tensor)
            sample_rate = getattr(runtime, "sampling_rate", None) or getattr(
                runtime, "sample_rate", None
            )
            sr = int(sample_rate or OMNIVOICE_SAMPLE_RATE)
            return np.asarray(audio, dtype=np.float32), sr

        raise ModelLoadError("OmniVoice runtime does not expose a generate() entry point.")

    def dispose(self) -> None:
        super().dispose()
        with self._lock:
            self._clone_prompt_cache.clear()
