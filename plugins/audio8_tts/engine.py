"""Audio8 TTS 0.6B optional engine implementation (Apache-2.0, 44.1 kHz multilingual cloning)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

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
    existing_local_path,
    packages_installed,
    raise_model_load_error,
    require_runtime_available,
    require_weights_or_offline,
)
from abogen.tts_plugin.precision import select_runtime_dtype
from abogen.tts_plugin.seeding import apply_seed

AUDIO8_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Reference Voice Required", tags=("multilingual",)),
)
AUDIO8_DEFAULT_MODEL = "Edge0/Audio8-TTS-Preview-0.6b"
AUDIO8_SAMPLE_RATE = 44100


def is_available() -> bool:
    """Return True when the Transformers runtime and torch are installed."""
    return packages_installed(is_package_installed, "transformers", "torch")


def _dispose_audio8_runtime(runtime: Any) -> None:
    """Drop an offload folder and the model reference for one runtime."""
    release_offload_dir(runtime)
    if isinstance(runtime, dict):
        try:
            runtime["model"] = None
            runtime["processor"] = None
        except Exception:
            pass
    clear_cuda_cache()


def _default_runtime_factory(
    model_id: str,
    device: str,
    model_path: Optional[Path] = None,
) -> Any:
    require_runtime_available(
        is_available(),
        "Audio8 TTS runtime is not installed. Install it from Settings > Providers & Models.",
    )
    require_weights_or_offline(
        model_path,
        "Audio8 TTS weights are not installed. Install them from Models; "
        "Strict Offline Mode stops model downloads.",
        is_offline=is_offline_mode,
    )
    target = str(model_path or model_id)
    is_local = existing_local_path(model_path)
    try:
        import torch
        from transformers import AutoModel, AutoProcessor  # type: ignore[import-not-found]

        # Universal precision: bfloat16 only where the accelerator has native
        # bfloat16 cores (Ampere+, RDNA3+, CDNA2+, Intel Arc), float16 on
        # Turing, AMD RDNA1/RDNA2 and Apple Silicon, float32 on the CPU.
        is_cuda = str(device).startswith("cuda")
        dtype = select_runtime_dtype(torch, str(device)) or torch.float32
        if is_cuda:
            # Place the weights straight on the GPU: it is the fastest path when
            # the model fits, and it saves a full CPU copy before the move.
            device_map: Optional[str] = (
                str(device) if ":" in str(device) else "cuda:0"
            )
            if not accelerate_available():
                # Without accelerate a device_map cannot be honoured; keep the
                # plain load-then-move path instead of failing the import.
                device_map = None
        else:
            device_map = None
        processor = AutoProcessor.from_pretrained(
            target, trust_remote_code=True, local_files_only=is_local
        )
        load_kwargs: dict[str, Any] = {
            "trust_remote_code": True,
            "dtype": dtype,
            "local_files_only": is_local,
        }
        if device_map is not None:
            load_kwargs["device_map"] = device_map
        offload_dir: Optional[Path] = None
        try:
            model = AutoModel.from_pretrained(target, **load_kwargs)
        except Exception as exc:
            if not (
                is_cuda_oom(exc)
                and is_cuda
                and accelerate_available()
            ):
                raise
            clear_cuda_cache()
            print(
                "[audio8_tts] Full GPU load exceeded free VRAM; "
                "retrying with GPU -> RAM -> disk offload...",
                file=sys.stderr,
                flush=True,
            )
            offload_kwargs, offload_dir = build_accelerate_offload_kwargs(
                str(device), engine_id="audio8_tts"
            )
            load_kwargs.pop("device_map", None)
            load_kwargs.update(offload_kwargs)
            try:
                model = AutoModel.from_pretrained(target, **load_kwargs)
            except Exception:
                # A failed offload retry must not leave shards behind on disk.
                cleanup_offload_dir(offload_dir)
                raise
        model = model.eval()
        if offload_dir is None and device_map is None:
            model = model.to(device)
        runtime: dict[str, Any] = {
            "processor": processor,
            "model": model,
            "device": device,
        }
        attach_offload_dir(runtime, offload_dir)
        return runtime
    except Exception as exc:
        raise_model_load_error("Audio8 TTS", exc, target=target)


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
        model_path: Optional[Path] = None,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.device = device or "cpu"
        self.model_id = model_id
        self.model_path = model_path
        super().__init__(
            voices=AUDIO8_VOICES,
            runtime_factory=runtime_factory
            or (
                lambda: _default_runtime_factory(
                    self.model_id, self.device, self.model_path
                )
            ),
            dispose_runtime=_dispose_audio8_runtime,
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
        apply_seed(parameters.get("seed") if isinstance(parameters, dict) else None, self.device)
        if clone_wav is None or not clone_transcript:
            raise InvalidInputError(
                "Audio8 TTS requires a cloned reference voice with an exact transcript."
            )
        if not isinstance(runtime, dict) and callable(getattr(runtime, "generate", None)):
            audio = runtime.generate(
                text=text,
                language=language.split("-")[0].lower(),
                ref_audio=str(clone_wav),
                ref_text=clone_transcript,
            )
            return np.asarray(audio, dtype=np.float32).reshape(-1), AUDIO8_SAMPLE_RATE
        if isinstance(runtime, dict):
            processor = runtime["processor"]
            model = runtime["model"]
            device = runtime.get("device") or self.device
        else:
            processor = runtime.processor
            model = runtime.model
            device = getattr(runtime, "device", None) or self.device
        try:
            import torch

            inputs = processor(
                text=[text],
                reference_audio=[str(clone_wav)],
                reference_text=[clone_transcript],
                return_tensors="pt",
            )
            inputs = {name: value.to(device) for name, value in inputs.items()}
            # 1024 tokens truncated long passages at roughly 47 seconds of
            # audio. The cap is configurable and clamped to the model's range.
            requested_tokens = (
                parameters.get("max_new_tokens")
                if hasattr(parameters, "get")
                else None
            )
            try:
                max_new_tokens = int(requested_tokens or 2048)
            except (TypeError, ValueError):
                max_new_tokens = 2048
            max_new_tokens = max(256, min(4096, max_new_tokens))
            with torch.inference_mode():
                output = model.generate(
                    **inputs,
                    max_new_tokens=max_new_tokens,
                    temperature=0.8,
                    top_p=0.95,
                    top_k=50,
                    do_sample=True,
                    return_dict_in_generate=True,
                )
                waveforms, waveform_lengths = model.decode_audio(output.codes)
            audio = waveforms[0, : int(waveform_lengths[0])].float().cpu().numpy()
        except InvalidInputError:
            raise
        except Exception as exc:
            raise ModelLoadError(f"Audio8 TTS synthesis failed: {exc}") from exc
        sample_rate = int(
            getattr(getattr(model, "config", None), "codec_sample_rate", AUDIO8_SAMPLE_RATE)
            or AUDIO8_SAMPLE_RATE
        )
        return np.asarray(audio, dtype=np.float32).reshape(-1), sample_rate
