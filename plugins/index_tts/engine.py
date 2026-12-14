"""IndexTTS 2.5 optional engine implementation (Bilibili license, multilingual cloning)."""

from __future__ import annotations

import inspect
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed
from abogen.tts_plugin.precision import cuda_supports_native_bf16

INDEX_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Reference Voice Required", tags=("multilingual",)),
)
INDEX_SAMPLE_RATE = 24000

#: Languages the IndexTTS 2.5 tokenizer declares. Anything else is narrated as
#: English instead of failing deep inside the model.
_INDEX_LANGUAGES = {"en", "zh", "ja", "es", "ar"}

_CONFIG_NAMES = ("config_v2_5.yaml", "config.yaml")


def is_available() -> bool:
    """Return True when ``indextts`` and ``torch`` are installed."""
    return is_package_installed("indextts") and is_package_installed("torch")


def _resolve_config_path(model_dir: Path) -> Optional[Path]:
    """Prefer the v2.5 config and fall back to the v2 name."""
    for name in _CONFIG_NAMES:
        candidate = model_dir / name
        if candidate.is_file():
            return candidate
    return None


def _import_index_tts() -> Any:
    """Import the v2.5 entry point, falling back to v2 when it is absent."""
    try:
        from indextts.infer_v2_5 import IndexTTS2  # type: ignore[import-not-found]

        return IndexTTS2
    except ImportError:
        from indextts.infer_v2 import IndexTTS2  # type: ignore[import-not-found]

        return IndexTTS2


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


def _use_bf16(device: str) -> bool:
    """Return True only when the requested card runs bfloat16 natively.

    IndexTTS with bf16 on a Turing card (RTX 20xx) takes the software
    emulation path, and AMD RDNA1/RDNA2 cards crash or crawl in rocBLAS with
    bfloat16 weights; float16 keeps the native tensor cores instead.
    """
    if not str(device or "").startswith("cuda"):
        return False
    try:
        import torch

        return cuda_supports_native_bf16(torch, device)
    except Exception:
        return False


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
    root = Path(model_dir) if model_dir is not None else Path("checkpoints")
    cfg = _resolve_config_path(root)
    if model_dir is not None and cfg is None:
        names = " or ".join(_CONFIG_NAMES)
        raise ModelNotFoundError(
            f"IndexTTS {names} is missing from {model_dir}. Reinstall the model from Models."
        )
    cfg_path = str(cfg if cfg is not None else root / _CONFIG_NAMES[-1])
    try:
        IndexTTS2 = _import_index_tts()

        kwargs: Dict[str, Any] = {
            "cfg_path": cfg_path,
            "model_dir": str(root),
            "device": device,
            "use_cuda_kernel": False,
            "use_deepspeed": False,
            "use_bf16": _use_bf16(device),
            "use_qwen_emo": True,
        }
        return IndexTTS2(**_supported_kwargs(IndexTTS2.__init__, kwargs))
    except ModelNotFoundError:
        raise
    except Exception as exc:
        raise ModelLoadError(f"Failed to load IndexTTS: {exc}") from exc


def _language_code(language: str) -> str:
    base = str(language or "en").split("-")[0].strip().lower()
    return base if base in _INDEX_LANGUAGES else "en"


def _read_wav(path: Path) -> Tuple[np.ndarray, int]:
    import soundfile as sf  # type: ignore[import-not-found]

    audio, sample_rate = sf.read(str(path), dtype="float32")
    array = np.asarray(audio, dtype=np.float32)
    if array.ndim > 1:
        array = np.mean(array, axis=1)
    return array.reshape(-1), int(sample_rate)


class IndexTTSEngine(OptionalLocalEngine):
    """IndexTTS 2.5 optional multilingual cloning engine."""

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
        del voice_key, speed, clone_transcript
        if clone_wav is None:
            raise InvalidInputError("IndexTTS requires a cloned reference voice.")
        infer = getattr(runtime, "infer", None)
        if not callable(infer):
            raise ModelLoadError("IndexTTS runtime does not expose an infer() entry point.")

        emo_text = parameters.get("emo_text") or parameters.get("instruct")
        emo_alpha = parameters.get("emotion_strength")
        if emo_alpha is None:
            emo_alpha = parameters.get("emo_alpha")
        emo_vector = parameters.get("emo_vector")

        handle = tempfile.NamedTemporaryFile(
            prefix="abogen-indextts-", suffix=".wav", delete=False
        )
        tmp_wav = Path(handle.name)
        handle.close()
        try:
            kwargs: Dict[str, Any] = {
                "spk_audio_prompt": str(clone_wav),
                "text": text,
                "output_path": str(tmp_wav),
                "lang": _language_code(language),
                "verbose": False,
            }
            if emo_text:
                kwargs["use_emo_text"] = True
                kwargs["emo_text"] = str(emo_text)
            if emo_alpha is not None:
                kwargs["emo_alpha"] = float(emo_alpha)
            if emo_vector is not None:
                kwargs["emo_vector"] = list(emo_vector)
            result = infer(**_supported_kwargs(infer, kwargs))

            if tmp_wav.is_file() and tmp_wav.stat().st_size > 0:
                audio, sample_rate = _read_wav(tmp_wav)
                return np.asarray(audio, dtype=np.float32), sample_rate
            if isinstance(result, (str, Path)) and Path(result).is_file():
                audio, sample_rate = _read_wav(Path(result))
                return np.asarray(audio, dtype=np.float32), sample_rate
            if isinstance(result, tuple) and len(result) == 2:
                first, second = result
                if isinstance(first, (int, float)) and not isinstance(first, bool):
                    sample_rate, audio = int(first), second
                else:
                    audio, sample_rate = first, int(second)
                return np.asarray(audio, dtype=np.float32).reshape(-1), int(sample_rate)
            if result is not None:
                if hasattr(result, "detach"):
                    result = result.detach().cpu().numpy()
                sample_rate = int(
                    getattr(runtime, "sample_rate", INDEX_SAMPLE_RATE)
                    or INDEX_SAMPLE_RATE
                )
                return np.asarray(result, dtype=np.float32).reshape(-1), sample_rate
        except InvalidInputError:
            raise
        except Exception as exc:
            raise ModelLoadError(f"IndexTTS synthesis failed: {exc}") from exc
        finally:
            try:
                tmp_wav.unlink()
            except OSError:
                pass
        raise ModelLoadError(
            "IndexTTS produced no audio for this passage. Try a shorter line "
            "or reinstall the model from Models."
        )
