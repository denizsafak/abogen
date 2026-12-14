"""Qwen3-TTS optional engine implementation (Apache-2.0, 10 languages, CustomVoice + Base cloning)."""

from __future__ import annotations

import inspect
import sys
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

import numpy as np

from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed
from abogen.tts_plugin.seeding import apply_seed

QWEN3_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="Vivian", name="Vivian", tags=("multilingual", "female")),
    VoiceManifest(id="Serena", name="Serena", tags=("multilingual", "female")),
    VoiceManifest(id="Uncle_Fu", name="Uncle Fu", tags=("multilingual", "male")),
    VoiceManifest(id="Dylan", name="Dylan", tags=("multilingual", "male")),
    VoiceManifest(id="Eric", name="Eric", tags=("multilingual", "male")),
    VoiceManifest(id="Ryan", name="Ryan", tags=("multilingual", "male")),
    VoiceManifest(id="Aiden", name="Aiden", tags=("multilingual", "male")),
    VoiceManifest(id="Ono_Anna", name="Ono Anna", tags=("ja", "female")),
    VoiceManifest(id="Sohee", name="Sohee", tags=("ko", "female")),
)

QWEN3_CUSTOM_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
QWEN3_BASE_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
QWEN3_SAMPLE_RATE = 24000

_LANG_MAP = {
    "en": "English",
    "zh": "Chinese",
    "ja": "Japanese",
    "ko": "Korean",
    "de": "German",
    "fr": "French",
    "ru": "Russian",
    "pt": "Portuguese",
    "es": "Spanish",
    "it": "Italian",
}


def is_available() -> bool:
    """Return True when ``qwen_tts`` and ``torch`` are installed."""
    return is_package_installed("qwen_tts") and is_package_installed("torch")


def _resolve_device(device: str) -> str:
    value = (device or "cpu").strip().lower()
    if value.startswith("cuda") or value.startswith("mps") or value.startswith("xpu"):
        return value
    return "cpu"


def _has_meta_parameters(module: Any) -> bool:
    """Return True when a model still holds unmaterialised meta tensors."""
    try:
        for _, parameter in module.named_parameters():
            if getattr(parameter, "is_meta", False):
                return True
    except Exception:
        return False
    return False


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


def _dtype_name(dtype: Any) -> str:
    """Human readable name for a torch dtype (``float16``, ``bfloat16``, ...)."""
    if dtype is None:
        return ""
    return str(dtype).replace("torch.", "").strip()


def _model_dtype_name(model: Any) -> str:
    """Best known dtype of a loaded model, or ``""`` when it cannot be read."""
    try:
        for _, parameter in model.named_parameters():
            return _dtype_name(getattr(parameter, "dtype", None))
    except Exception:
        return ""
    return ""


def _cuda_dtype() -> Any:
    """Pick a half-precision CUDA dtype.

    ``float32`` is never used on CUDA: a 1.7B autoregressive model in float32
    both exceeds a 6 GB card and generates far slower than the 300 s budget.
    """
    try:
        import torch

        if torch.cuda.is_bf16_supported():
            return torch.bfloat16
        return torch.float16
    except Exception:
        return None


def _max_new_tokens_cap(text: str, parameters: Any) -> int:
    """Bound the number of generated audio tokens for one synthesis.

    An autoregressive TTS run without a cap can loop for minutes on a short
    sentence. The cap grows with the text but always stays inside a small,
    safe window.
    """
    explicit = None
    try:
        explicit = parameters.get("max_new_tokens")
    except Exception:
        explicit = None
    if explicit is not None:
        try:
            return max(1, int(explicit))
        except (TypeError, ValueError):
            pass
    return min(2048, max(256, len(text or "") * 18))


def _dispose_qwen_runtime(runtime: Any) -> None:
    """Drop a released runtime's model references and free CUDA memory."""
    model = getattr(runtime, "model", None)
    if model is not None:
        try:
            runtime.model = None
        except Exception:
            pass
    for attr in ("processor", "tokenizer", "feature_extractor", "text_tokenizer"):
        if hasattr(runtime, attr):
            try:
                setattr(runtime, attr, None)
            except Exception:
                pass
    try:
        prompts = getattr(runtime, "voice_clone_prompt_cache", None)
        if hasattr(prompts, "clear"):
            prompts.clear()
    except Exception:
        pass
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def load_qwen_runtime(model_path: str, device: str) -> Any:
    """Load Qwen3-TTS without the meta-tensor device-map trap.

    The model is materialised on CPU first (no ``device_map``, no lazy meta
    initialisation), checked for meta parameters, and only then moved to the
    requested device. The pinned ``qwen-tts``/``transformers`` pair in the
    engine manifest is required; any other combination is repaired from
    Models instead of failing during synthesis.
    """
    if not is_available():
        raise ModelNotFoundError(
            "Qwen3-TTS runtime is not installed. Install it from Models."
        )
    target = _resolve_device(device)
    is_local = Path(model_path).expanduser().exists()
    cuda_dtype: Any = None
    try:
        from qwen_tts import Qwen3TTSModel  # type: ignore[import-not-found]

        kwargs: dict[str, Any] = {
            "device_map": None,
            "local_files_only": is_local,
            "low_cpu_mem_usage": True,
        }
        if target.startswith("cuda"):
            # Never float32 on CUDA: bfloat16 when the card supports it, else
            # float16, so the 1.7B model fits a 6 GB GPU and keeps generating.
            cuda_dtype = _cuda_dtype()
            if cuda_dtype is not None:
                kwargs["dtype"] = cuda_dtype
        if not _accepts_keyword(Qwen3TTSModel.from_pretrained, "low_cpu_mem_usage"):
            kwargs.pop("low_cpu_mem_usage", None)
        try:
            runtime = Qwen3TTSModel.from_pretrained(model_path, **kwargs)
        except TypeError as exc:
            # Only retry when the failure is the argument this runtime does not
            # declare; a TypeError from tokenizer or config loading must surface.
            if "low_cpu_mem_usage" not in str(exc) or "low_cpu_mem_usage" not in kwargs:
                raise
            kwargs.pop("low_cpu_mem_usage", None)
            runtime = Qwen3TTSModel.from_pretrained(model_path, **kwargs)
        model = getattr(runtime, "model", None)
        if model is not None and _has_meta_parameters(model):
            raise ModelLoadError(
                "Qwen3-TTS was created with empty (meta) tensors. Repair the "
                "Qwen3-TTS runtime from Models, then try again."
            )
        if model is not None and target != "cpu" and hasattr(model, "to"):
            model.to(target)
            # Qwen3TTSModel caches self.device from CPU load time; update it so
            # tokenized prompt tensors are created on the moved CUDA device.
            try:
                import torch

                runtime.device = getattr(model, "device", None) or torch.device(target)
            except Exception:
                runtime.device = target
        dtype_label = _model_dtype_name(model) or _dtype_name(cuda_dtype) or "auto"
        print(
            f"[qwen3_tts] Loaded on {target} (dtype={dtype_label})",
            file=sys.stderr,
            flush=True,
        )
        return runtime
    except ModelLoadError:
        raise
    except Exception as exc:
        raise ModelLoadError(f"Failed to load Qwen3-TTS '{model_path}': {exc}") from exc


class Qwen3TTSEngine(OptionalLocalEngine):
    """Qwen3-TTS 12Hz 1.7B engine supporting CustomVoice presets and Base voice cloning."""

    plugin_id = "qwen3_tts"
    default_voice = "Vivian"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        device: str = "cpu",
        model_id: str = QWEN3_CUSTOM_MODEL,
        variant_id: str = "",
        capability: str = "",
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.device = device or "cpu"
        self.model_id = model_id
        self.variant_id = variant_id
        self.capability = capability
        self._clone_prompt_cache: Dict[Tuple[str, str], Any] = {}
        self._clone_prompt_runtime: Any = None
        if runtime_factory is not None:
            # Tests and callers that inject a runtime keep the original path.
            super().__init__(voices=QWEN3_VOICES, runtime_factory=runtime_factory)
        else:
            super().__init__(
                voices=QWEN3_VOICES,
                runtime_selector=self._select_runtime_for_voice,
                dispose_runtime=_dispose_qwen_runtime,
            )

    def _select_runtime_for_voice(self, voice_key: str) -> Tuple[Any, str]:
        """Select matching weights for a cloned, designed or preset voice.

        The capability check happens here, before any weights are loaded. The
        Voice Cloner therefore loads Base and the Voice Designer loads
        VoiceDesign even when another variant was the last one used.
        """
        from abogen.application.engines.selection import (
            resolve_variant_for_capability,
            voice_capability,
        )

        capability = voice_capability(voice_key)
        # An explicitly chosen variant (for example 0.6B CustomVoice instead of
        # the larger default) wins whenever it supports the requested
        # capability; otherwise the shared resolver picks the right weights
        # from installed variants.
        preferences: Optional[dict[str, dict[str, str]]] = None
        if self.variant_id:
            preferences = {"qwen3_tts": {capability: self.variant_id}}
        selection = resolve_variant_for_capability(
            "qwen3_tts", capability, preferences=preferences
        )
        if selection.variant.id == self.variant_id and self._runtime is not None:
            return self._runtime, selection.variant.id
        runtime = load_qwen_runtime(str(selection.path), self.device)
        with self._lock:
            # A new runtime invalidates cached clone prompts built from the old
            # model instance.
            self._clone_prompt_cache.clear()
            self._clone_prompt_runtime = runtime
        return runtime, selection.variant.id

    def _voice_clone_prompt(
        self,
        runtime: Any,
        clone_wav: Path,
        clone_transcript: str,
    ) -> Any:
        """Return a cached Qwen clone prompt, or None when unsupported."""
        create = getattr(runtime, "create_voice_clone_prompt", None)
        if not callable(create):
            return None
        with self._lock:
            if self._clone_prompt_runtime is not runtime:
                self._clone_prompt_cache.clear()
                self._clone_prompt_runtime = runtime
            key = (str(clone_wav), clone_transcript or "")
            if key in self._clone_prompt_cache:
                return self._clone_prompt_cache[key]
        prompt = create(ref_audio=str(clone_wav), ref_text=clone_transcript)
        with self._lock:
            self._clone_prompt_cache[key] = prompt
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
        del speed
        base_lang = (language or "en").split("-")[0].lower()
        qwen_lang = _LANG_MAP.get(base_lang, "Auto")
        instruct = str(parameters.get("instruct") or "").strip() or None
        apply_seed(parameters.get("seed"), self.device)
        extra: dict[str, Any] = {}
        if parameters.get("temperature") is not None:
            extra["temperature"] = float(parameters["temperature"])
        if parameters.get("top_p") is not None:
            extra["top_p"] = float(parameters["top_p"])
        max_new_tokens = _max_new_tokens_cap(text, parameters)

        def _call_kwargs(method: Any) -> dict[str, Any]:
            """Per-method kwargs, adding the generation cap when supported."""
            kwargs = dict(extra)
            if _accepts_keyword(method, "max_new_tokens"):
                kwargs["max_new_tokens"] = max_new_tokens
            return kwargs

        if clone_wav is not None:
            if not clone_transcript:
                raise InvalidInputError(
                    "Qwen3-TTS voice cloning requires a reference transcript on the cloned voice."
                )
            prompt = self._voice_clone_prompt(runtime, clone_wav, clone_transcript)
            if prompt is not None:
                wavs, sr = runtime.generate_voice_clone(
                    text=text,
                    language=qwen_lang,
                    voice_clone_prompt=prompt,
                    **_call_kwargs(runtime.generate_voice_clone),
                )
            else:
                wavs, sr = runtime.generate_voice_clone(
                    text=text,
                    language=qwen_lang,
                    ref_audio=str(clone_wav),
                    ref_text=clone_transcript,
                    **_call_kwargs(runtime.generate_voice_clone),
                )
        elif voice_key.lower().startswith("design:") and callable(getattr(runtime, "generate_voice_design", None)):
            design = runtime.generate_voice_design
            wavs, sr = design(
                text=text,
                language=qwen_lang,
                instruct=instruct or "Warm, clear audiobook narrator.",
                **_call_kwargs(design),
            )
        else:
            valid = {v.id for v in QWEN3_VOICES}
            speaker = voice_key if voice_key in valid else self.default_voice
            custom = runtime.generate_custom_voice
            wavs, sr = custom(
                text=text,
                language=qwen_lang,
                speaker=speaker,
                instruct=instruct,
                **_call_kwargs(custom),
            )
        audio = wavs[0] if isinstance(wavs, (list, tuple)) else wavs
        return np.asarray(audio, dtype=np.float32), int(sr or QWEN3_SAMPLE_RATE)
