"""Dot.TTS optional engine implementation (Apache-2.0, 48 kHz cloning)."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed
from abogen.tts_plugin.precision import cuda_precision_name, select_runtime_dtype
from abogen.tts_plugin.seeding import apply_seed

DOTS_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Reference Voice Required", tags=("multilingual",)),
)
DOTS_DEFAULT_MODEL = "rednote-hilab/dots.tts-soar"
DOTS_SAMPLE_RATE = 48000

#: Markers for a broken isolated runtime rather than a problem with the weights.
_RUNTIME_MISMATCH_MARKERS = (
    "torchaudio",
    "libtorch",
    "undefined symbol",
    "version mismatch",
    "incompatible version",
    "torch and torchaudio",
    "dll load failed",
)


def is_available() -> bool:
    """Return True when ``dots_tts`` is installed."""
    return is_package_installed("dots_tts") and is_package_installed("torch")


def _is_cpu_device(device: str) -> bool:
    return not str(device or "").strip().lower().startswith(
        ("cuda", "gpu", "mps", "xpu")
    )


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


def _select_cuda_precision(device: Optional[str] = None) -> str:
    """Pick the native precision for the requested GPU.

    Turing and earlier NVIDIA cards (for example sm_75) have no native
    bfloat16 tensor cores, and AMD RDNA1/RDNA2 cards (for example gfx1030)
    crash or crawl in rocBLAS with bfloat16 weights, so both use float16. Only
    accelerators with native bfloat16 cores (Ampere and newer NVIDIA, RDNA3+
    and CDNA2+ AMD) get bfloat16. ``device`` selects the card on a multi-GPU
    machine.
    """
    try:
        import torch  # type: ignore[import-not-found]

        return cuda_precision_name(torch, device or "cuda")
    except Exception:
        # Unknown support: keep the previous default rather than guessing.
        return "bfloat16"


def _select_precision(device: str) -> str:
    """Return the runtime precision name for any device.

    CUDA cards use their native half precision, Intel XPU gets bfloat16, Apple
    Silicon gets float16, and the CPU stays float32.
    """
    target = str(device or "cpu").strip().lower()
    if target.startswith(("cuda", "gpu")):
        return _select_cuda_precision(target)
    try:
        import torch  # type: ignore[import-not-found]

        dtype = select_runtime_dtype(torch, target)
    except Exception:
        return "float32"
    if dtype is None:
        return "float32"
    return str(dtype).replace("torch.", "").strip() or "float32"


def _is_runtime_mismatch(exc: BaseException) -> bool:
    text = f"{type(exc).__name__}: {exc}".lower()
    if "torch" not in text:
        return False
    return any(marker in text for marker in _RUNTIME_MISMATCH_MARKERS)


def _load_error(target: str, exc: BaseException) -> ModelLoadError:
    """Turn a load failure into a message a person can act on."""
    if _is_runtime_mismatch(exc):
        error = ModelLoadError(
            "Dot.TTS could not load because torch and torchaudio do not match in "
            "its runtime. Repair the Dot.TTS runtime from Settings > Providers "
            "& Models, then try again.",
            engine_id="dots_tts",
            gpu_error=str(exc),
            fix_action={"type": "repair_runtime", "engine_id": "dots_tts"},
        )
    else:
        error = ModelLoadError(f"Failed to load Dot.TTS '{target}': {exc}")
    error.__cause__ = exc
    return error


def _force_runtime_cpu(runtime: Any) -> None:
    """Keep a CPU request on the CPU when the runtime auto-selects CUDA.

    ``DotsTtsRuntime.from_pretrained`` picks CUDA whenever torch reports one,
    even for a CPU worker. Leaving the weights on the GPU would silently break
    CPU isolation and hold VRAM that the user did not ask to use.
    """
    current = getattr(runtime, "device", None)
    if current is not None and str(current).strip().lower() == "cpu":
        return
    if not hasattr(runtime, "model"):
        return
    try:
        import torch  # type: ignore[import-not-found]
    except Exception as exc:  # pragma: no cover - torch is installed with dots
        raise ModelLoadError(
            "Dot.TTS could not be moved to the CPU because torch is not "
            "importable. Repair the Dot.TTS runtime from Settings > Providers "
            "& Models, then try again.",
            engine_id="dots_tts",
            gpu_error=str(exc),
            fix_action={"type": "repair_runtime", "engine_id": "dots_tts"},
        ) from exc
    model = getattr(runtime, "model", None)
    mover = getattr(model, "to", None)
    if callable(mover):
        try:
            mover(torch.device("cpu"))
        except Exception as exc:
            raise ModelLoadError(
                "Dot.TTS loaded on the GPU but could not be moved to the CPU. "
                "Repair the Dot.TTS runtime or run this engine on the GPU instead.",
                engine_id="dots_tts",
                gpu_error=str(exc),
            ) from exc
    try:
        runtime.device = torch.device("cpu")
    except Exception:
        try:
            runtime.device = "cpu"
        except Exception:
            pass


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
    precision = _select_precision(device)
    try:
        from dots_tts.runtime import DotsTtsRuntime  # type: ignore[import-not-found]

        kwargs: dict[str, Any] = {"precision": precision}
        if is_local and _accepts_keyword(
            DotsTtsRuntime.from_pretrained, "local_files_only"
        ):
            # Keep the Hub out of the load path for a recorded local snapshot.
            kwargs["local_files_only"] = True
        runtime = DotsTtsRuntime.from_pretrained(target, **kwargs)
    except Exception as exc:
        raise _load_error(target, exc)

    if _is_cpu_device(device):
        _force_runtime_cpu(runtime)
    return runtime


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
            raise InvalidInputError(
                "Dot.TTS needs a reference recording to clone. Add or select a "
                "cloned voice in the Voice Studio, then try again."
            )
        clone_path = Path(clone_wav).expanduser()
        if not clone_path.is_file():
            raise InvalidInputError(
                f"Dot.TTS reference recording was not found: {clone_path.name}. "
                "Choose another cloned voice or re-add the reference audio."
            )
        result = runtime.generate(
            text=text,
            prompt_audio_path=str(clone_path),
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
