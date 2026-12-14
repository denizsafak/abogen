"""Audio8 TTS 0.6B optional engine implementation (Apache-2.0, 44.1 kHz multilingual cloning)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed
from abogen.tts_plugin.precision import cuda_half_dtype
from abogen.tts_plugin.seeding import apply_seed

AUDIO8_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Reference Voice Required", tags=("multilingual",)),
)
AUDIO8_DEFAULT_MODEL = "Edge0/Audio8-TTS-Preview-0.6b"
AUDIO8_SAMPLE_RATE = 44100


def is_available() -> bool:
    """Return True when the Transformers runtime and torch are installed."""
    return is_package_installed("transformers") and is_package_installed("torch")


def _default_runtime_factory(
    model_id: str,
    device: str,
    model_path: Optional[Path] = None,
) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "Audio8 TTS runtime is not installed. Install it from Settings > Providers & Models."
        )
    if model_path is None and is_offline_mode():
        raise ModelNotFoundError(
            "Audio8 TTS weights are not installed. Install them from Models; "
            "Strict Offline Mode stops model downloads."
        )
    target = str(model_path or model_id)
    is_local = model_path is not None and Path(model_path).expanduser().exists()
    try:
        import torch
        from transformers import AutoModel, AutoProcessor  # type: ignore[import-not-found]

        # Native half precision on CUDA: bfloat16 only on Ampere or newer,
        # float16 on Turing and older (their bfloat16 is software emulation).
        if str(device).startswith("cuda"):
            dtype = cuda_half_dtype(torch) or torch.float16
        else:
            dtype = torch.float32
        processor = AutoProcessor.from_pretrained(
            target, trust_remote_code=True, local_files_only=is_local
        )
        model = (
            AutoModel.from_pretrained(
                target,
                trust_remote_code=True,
                dtype=dtype,
                local_files_only=is_local,
            )
            .eval()
            .to(device)
        )
        return {"processor": processor, "model": model, "device": device}
    except Exception as exc:
        raise ModelLoadError(f"Failed to load Audio8 TTS '{target}': {exc}") from exc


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
