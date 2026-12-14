"""VoxCPM 2 optional engine implementation (Apache-2.0, EN/ZH cloning & voice design)."""

from __future__ import annotations

import inspect
import json
import platform
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.offload import (
    clear_cuda_cache,
    cuda_parameter_dtype_hook,
)
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed
from abogen.tts_plugin.precision import select_runtime_dtype
from abogen.tts_plugin.seeding import apply_seed

VOXCPM_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Default Narrator", tags=("en", "zh")),
)
VOXCPM_DEFAULT_MODEL = "openbmb/VoxCPM2"
VOXCPM_SAMPLE_RATE = 48000

#: Config key an MLX quantized checkpoint records its quantization under.
_MLX_QUANTIZATION_KEY = "quantization"

#: Smallest and largest value accepted for the ``max_len`` token ceiling.
_VOXCPM_MIN_MAX_LEN = 2
_VOXCPM_MAX_MAX_LEN = 4096


def is_available() -> bool:
    """Return True when ``voxcpm`` and ``torch`` are installed."""
    return is_package_installed("voxcpm") and is_package_installed("torch")


def _select_dtype(torch_mod: Any, device: str) -> Any:
    """Return the load dtype for ``device`` through the shared precision helper.

    ``bfloat16`` only on accelerators with native bfloat16 cores (Ampere and
    newer NVIDIA, RDNA3+ and CDNA2+ AMD, Intel Arc), ``float16`` on Turing and
    AMD RDNA1/RDNA2, ``float16`` on Apple Silicon unified memory, and
    ``float32`` on the CPU, which has no tensor cores and where VoxCPM is
    float32-trained.
    """
    try:
        return select_runtime_dtype(torch_mod, device)
    except Exception:
        return None


def _is_apple_silicon() -> bool:
    """Return True on macOS running an arm64 (Apple Silicon) interpreter."""
    try:
        return (
            platform.system() == "Darwin"
            and platform.machine().strip().lower() in {"arm64", "aarch64"}
        )
    except Exception:
        return False


def _is_mlx_checkpoint(model_path: Optional[Path]) -> bool:
    """Return True when these weights are an MLX (quantized) VoxCPM 2 repo.

    The MLX community repositories carry ``mlx`` in the folder name, and their
    ``config.json`` records a ``quantization`` block. Either marker is enough,
    so a renamed local folder is still recognised.
    """
    if model_path is None:
        return False
    target = Path(model_path).expanduser()
    if "mlx" in str(target).lower():
        return True
    try:
        data = json.loads((target / "config.json").read_text(encoding="utf-8"))
    except Exception:
        return False
    return isinstance(data, dict) and bool(data.get(_MLX_QUANTIZATION_KEY))


def _mlx_audio_loader() -> Optional[Callable[[str], Any]]:
    """Return ``mlx_audio``'s model loader, or None when it is not installed."""
    try:
        from mlx_audio.tts import load_model  # type: ignore[import-not-found]

        return load_model
    except ImportError:
        pass
    try:
        from mlx_audio.tts.utils import (  # type: ignore[import-not-found]
            load_model,
        )

        return load_model
    except ImportError:
        return None


def _to_mono_float32(value: Any) -> np.ndarray:
    """Convert an MLX, torch or NumPy waveform into mono float32 samples."""
    if value is None:
        return np.zeros(0, dtype=np.float32)
    if hasattr(value, "detach"):
        try:
            value = value.detach().to("cpu").float().numpy()
        except Exception:
            pass
    if not isinstance(value, np.ndarray) and hasattr(value, "tolist"):
        # MLX arrays expose tolist() but not always the NumPy buffer protocol.
        try:
            value = value.tolist()
        except Exception:
            pass
    try:
        array = np.asarray(value, dtype=np.float32)
    except Exception:
        return np.zeros(0, dtype=np.float32)
    array = np.squeeze(array)
    if array.ndim > 1:
        # Channels first ([2, samples]) or channels last ([samples, 2]).
        array = array.mean(axis=0 if array.shape[0] <= 2 else -1)
    return np.ascontiguousarray(array.reshape(-1), dtype=np.float32)


def _extract_mlx_result(result: Any) -> Tuple[np.ndarray, int]:
    """Return ``(mono float32 samples, sample_rate)`` from an MLX generation."""
    value = result
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    sample_rate = 0
    for attribute in ("sample_rate", "sampling_rate", "sr"):
        try:
            rate = int(getattr(value, attribute, 0) or 0)
        except (TypeError, ValueError):
            rate = 0
        if rate > 0:
            sample_rate = rate
            break
    return _to_mono_float32(getattr(value, "audio", value)), sample_rate


class _MlxVoxCPMRuntime:
    """VoxCPM 2 through the MLX audio runtime on Apple Silicon.

    MLX keeps the quantized weights in unified memory and runs them on the
    Metal GPU, so there is no CUDA device, no torch dtype and no
    half-precision probe. The engine only needs ``generate()`` and a sample
    rate, exactly like the PyTorch runtime.
    """

    def __init__(
        self,
        model_path: Path,
        sample_rate: int = VOXCPM_SAMPLE_RATE,
    ) -> None:
        if not _is_apple_silicon():
            raise ModelLoadError(
                "This VoxCPM 2 MLX checkpoint runs only on Apple Silicon Macs "
                "(macOS on arm64). Install the standard VoxCPM 2 weights on "
                "this machine instead."
            )
        loader = _mlx_audio_loader()
        if loader is None:
            raise ModelNotFoundError(
                "The MLX audio runtime is not installed. Repair the VoxCPM "
                "runtime from Models, then try again."
            )
        self.model_path = str(model_path)
        self.model = loader(str(model_path))
        # The engine reads ``sample_rate``/``tts_model`` from either runtime.
        self.tts_model = self.model
        self.device = "mps"
        self.sample_rate = int(getattr(self.model, "sample_rate", 0) or sample_rate)

    def generate(self, **kwargs: Any) -> np.ndarray:
        """Synthesize one passage and return mono float32 samples."""
        text = str(kwargs.get("text") or "")
        reference = kwargs.get("reference_wav_path") or kwargs.get("prompt_wav_path")
        reference_text = kwargs.get("prompt_text")
        call: dict[str, Any] = {"text": text}
        instruct = str(kwargs.get("instruct") or "").strip()
        if instruct:
            call["instruct"] = instruct
        if reference:
            call["ref_audio"] = str(reference)
        if reference_text:
            call["ref_text"] = str(reference_text)
        cfg_value = kwargs.get("cfg_value")
        if cfg_value is not None:
            call["cfg_value"] = float(cfg_value)
        timesteps = kwargs.get("inference_timesteps")
        if timesteps is not None:
            call["inference_timesteps"] = int(timesteps)
        audio, rate = _extract_mlx_result(self.model.generate(**call))
        if rate > 0:
            self.sample_rate = int(rate)
        return audio


def _inference_context() -> Any:
    """Return ``torch.inference_mode()`` (no autograd) or a no-op context."""
    try:
        import torch

        return torch.inference_mode()
    except Exception:
        return nullcontext()


def _bounded_max_len(value: Any) -> int:
    """Clamp a requested ``max_len`` into the sampler's supported window.

    ``max_len`` is the hard token ceiling of one generation. A saved value of 0,
    a negative number or a huge number would either cut every sentence off or
    let a runaway decode hold the GPU for minutes, so it is always bounded.
    """
    if value is None:
        return _VOXCPM_MAX_MAX_LEN
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return _VOXCPM_MAX_MAX_LEN
    return max(_VOXCPM_MIN_MAX_LEN, min(_VOXCPM_MAX_MAX_LEN, parsed))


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
    if _is_mlx_checkpoint(model_path):
        # MLX weights carry their own runtime; PyTorch is never involved.
        return _MlxVoxCPMRuntime(Path(model_path).expanduser())  # type: ignore[arg-type]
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
        import torch
        from voxcpm import VoxCPM  # type: ignore[import-not-found]

        loader = VoxCPM.from_pretrained
        dtype = _select_dtype(torch, device)
        load_kwargs: dict[str, Any] = {
            "local_files_only": is_local or is_offline_mode(),
        }
        if _accepts_keyword(loader, "load_denoiser"):
            # The ZipEnhancer denoiser costs VRAM and RAM we need for weights,
            # and synthesis never uses it.
            load_kwargs["load_denoiser"] = False
        if _accepts_keyword(loader, "optimize"):
            load_kwargs["optimize"] = False
        if device and _accepts_keyword(loader, "device"):
            load_kwargs["device"] = str(device)
        # Never pass dtype= to from_pretrained: it forwards **kwargs straight
        # into VoxCPM.__init__, which does not accept dtype. Weights are cast at
        # registration time instead, so the model is never built as a complete
        # float32 copy before being halved. That transient copy is what pushed
        # a 4.7 GB model past 6 GB of VRAM on the cold load.
        with cuda_parameter_dtype_hook(torch, dtype):
            return loader(target, **load_kwargs)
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

    def dispose(self) -> None:
        """Release the weights, then drop every cached CUDA block."""
        super().dispose()
        clear_cuda_cache()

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
        kwargs["max_len"] = _bounded_max_len(parameters.get("max_len"))
        kwargs["retry_badcase"] = False

        generate = runtime.generate
        # Only forward the optional knobs when the installed runtime declares
        # them; a keyword it only swallows blindly is not proof it is honoured.
        for name in ("max_len", "retry_badcase"):
            if not _accepts_keyword(generate, name):
                kwargs.pop(name, None)

        # An autoregressive decode builds an autograd graph for every step
        # unless inference mode is on, which costs VRAM and time for no gain.
        with _inference_context():
            audio = generate(**kwargs)
        sample_rate = getattr(runtime, "sample_rate", None) or getattr(
            getattr(runtime, "tts_model", None), "sample_rate", None
        )
        return np.asarray(audio, dtype=np.float32), int(
            sample_rate or VOXCPM_SAMPLE_RATE
        )
