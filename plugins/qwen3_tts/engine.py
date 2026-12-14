"""Qwen3-TTS optional engine implementation (Apache-2.0, 10 languages, CustomVoice + Base cloning)."""

from __future__ import annotations

import importlib.util
import inspect
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

import numpy as np

from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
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
from abogen.tts_plugin.precision import (
    cuda_supports_native_bf16,
    select_runtime_dtype,
)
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


def _declares_keyword(func: Any, name: str) -> bool:
    """Return True only when a callable declares ``name`` explicitly.

    Unlike :func:`_accepts_keyword` this ignores ``**kwargs``: a keyword the
    loader only forwards blindly is not proof that it reaches the model.
    """
    try:
        parameters = inspect.signature(func).parameters
    except (TypeError, ValueError):
        return False
    return name in parameters


def _attn_implementation(loader: Any) -> str:
    """Return the attention backend to request from the model loader.

    Flash-attention is only requested when installed; otherwise PyTorch's
    native scaled dot-product attention is used, which is far faster than the
    eager fallback and needs no extra wheel. An empty string keeps the loader
    default when the signature does not expose the keyword.
    """
    try:
        if importlib.util.find_spec("flash_attn") is not None:
            return ""
    except Exception:
        pass
    if _accepts_keyword(loader, "attn_implementation"):
        return "sdpa"
    return ""


def _inference_context() -> Any:
    """Return ``torch.inference_mode()`` (no autograd) or a no-op context."""
    try:
        import torch

        return torch.inference_mode()
    except Exception:
        return nullcontext()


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


def _to_float32_audio(audio: Any) -> np.ndarray:
    """Convert a generated tensor or array into mono float32 samples.

    The conversion happens inside the inference context so nothing tries to
    attach the result to an autograd graph.
    """
    if hasattr(audio, "detach"):
        try:
            audio = audio.detach().to("cpu").float().numpy()
        except Exception:
            audio = audio.detach().cpu()
    return np.asarray(audio, dtype=np.float32).reshape(-1)


def _cuda_supports_native_bf16(torch_mod: Any) -> bool:
    """Return True only when the CUDA card has native bfloat16 tensor cores.

    Turing (sm_75) and older cards emulate bfloat16 in software, which is far
    slower than their native float16 tensor cores even though PyTorch 2.5+
    reports bf16 as "supported" through emulation.
    """
    return cuda_supports_native_bf16(torch_mod)


def _cuda_dtype() -> Any:
    """Pick the native half-precision CUDA dtype for this card.

    ``float32`` is never used on CUDA: a 1.7B autoregressive model in float32
    both exceeds a 6 GB card and generates far slower than the 300 s budget.
    Ampere and newer keep bfloat16; Turing, Volta and Pascal get float16,
    which their tensor cores run natively instead of the 50x slower emulated
    bfloat16 path.
    """
    try:
        import torch

        if _cuda_supports_native_bf16(torch):
            return torch.bfloat16
        return torch.float16
    except Exception:
        return None


def _select_dtype(device: str) -> Any:
    """Return the universal load dtype for ``device``.

    Delegates to the shared runtime helper: ``bfloat16`` only where the
    accelerator has native bfloat16 cores (Ampere and newer NVIDIA, RDNA3+
    and CDNA2+ AMD, Intel Arc), ``float16`` on Turing, AMD RDNA1/RDNA2 and
    Apple Silicon MPS, and ``float32`` on the CPU.
    """
    target = _resolve_device(device)
    try:
        import torch

        return select_runtime_dtype(torch, target)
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
    # Offloaded weights live on disk; delete the folder before dropping the
    # model so the shards never outlive the runtime that reads them.
    release_offload_dir(runtime)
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


def _load_qwen_model(loader: Any, model_path: str, kwargs: dict) -> Any:
    """Call the loader, retrying once without an unsupported kwarg.

    Only the ``low_cpu_mem_usage`` argument is retried: a ``TypeError`` raised
    by tokenizer or config loading must surface instead of hiding a real load
    failure.
    """
    try:
        return loader(model_path, **kwargs)
    except TypeError as exc:
        if "low_cpu_mem_usage" not in str(exc) or "low_cpu_mem_usage" not in kwargs:
            raise
        kwargs.pop("low_cpu_mem_usage", None)
        return loader(model_path, **kwargs)


def _load_qwen_model_with_offload(
    loader: Any,
    model_path: str,
    kwargs: dict,
    *,
    target: str,
) -> Tuple[Any, Optional[Path]]:
    """Load on the full GPU, falling back to accelerate RAM/disk offload.

    The full-GPU attempt stays first: when the model fits it is the fastest
    path and costs nothing extra. Only a CUDA OOM takes the fallback, and only
    when accelerate is installed and the target is a CUDA device.
    """
    try:
        return _load_qwen_model(loader, model_path, kwargs), None
    except Exception as exc:
        if not (
            is_cuda_oom(exc)
            and str(target).startswith("cuda")
            and accelerate_available()
        ):
            raise
        clear_cuda_cache()
        print(
            "[qwen3_tts] Full GPU load exceeded free VRAM; "
            "retrying with GPU -> RAM -> disk offload...",
            file=sys.stderr,
            flush=True,
        )
        offload_kwargs, offload_dir = build_accelerate_offload_kwargs(
            target, engine_id="qwen3_tts"
        )
        kwargs.pop("device_map", None)
        kwargs.update(offload_kwargs)
        try:
            runtime = loader(model_path, **kwargs)
        except Exception:
            # A failed offload retry must not leave shards behind on disk.
            cleanup_offload_dir(offload_dir)
            raise
        attach_offload_dir(runtime, offload_dir)
        return runtime, offload_dir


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
    load_dtype: Any = None
    offload_dir: Optional[Path] = None
    try:
        from qwen_tts import Qwen3TTSModel  # type: ignore[import-not-found]

        loader = Qwen3TTSModel.from_pretrained
        # Load CUDA models directly onto the target GPU device (not "auto"
        # sharding) so both the talker model and speech_tokenizer stay on GPU
        # instead of leaving speech_tokenizer on CPU. Keep CPU/MPS loads on
        # CPU first, then move explicitly.
        cuda_device_map = ("cuda:0" if target == "cuda" else target) if target.startswith("cuda") else None
        kwargs: dict[str, Any] = {
            "device_map": cuda_device_map,
            "local_files_only": is_local,
            "low_cpu_mem_usage": True,
        }
        # Never float32 on CUDA: bfloat16 on native cards (Ampere or newer),
        # float16 on Turing and older, so the 1.7B model fits a 6 GB GPU and
        # keeps generating. CPU loads stay float32.
        load_dtype = _select_dtype(target)
        if load_dtype is not None:
            kwargs["dtype"] = load_dtype
        attn_implementation = _attn_implementation(loader)
        if attn_implementation:
            kwargs["attn_implementation"] = attn_implementation
        if not _accepts_keyword(loader, "low_cpu_mem_usage"):
            kwargs.pop("low_cpu_mem_usage", None)
        runtime, offload_dir = _load_qwen_model_with_offload(
            loader, model_path, kwargs, target=target
        )
        model = getattr(runtime, "model", None)
        # accelerate intentionally keeps offloaded weights on disk; those
        # submodules hold meta tensors that its hooks materialise on demand, so
        # they are not the broken meta-tensor load this check guards against.
        offloaded = bool(
            offload_dir is not None
            or getattr(runtime, "hf_device_map", None)
            or (model is not None and getattr(model, "hf_device_map", None))
        )
        if model is not None and _has_meta_parameters(model) and not offloaded:
            raise ModelLoadError(
                "Qwen3-TTS was created with empty (meta) tensors. Repair the "
                "Qwen3-TTS runtime from Models, then try again."
            )
        if (
            model is not None
            and target != "cpu"
            and not offloaded
            and hasattr(model, "to")
        ):
            if cuda_device_map is None:
                model.to(target)
            # Ensure speech_tokenizer is also on the target device (it is not
            # always moved by model.to(target) when loaded with device_map=None).
            speech_tok = getattr(model, "speech_tokenizer", None)
            speech_tok_model = getattr(speech_tok, "model", None)
            if speech_tok is not None and str(getattr(speech_tok, "device", "")) != target:
                try:
                    if speech_tok_model is not None and hasattr(speech_tok_model, "to"):
                        speech_tok_model.to(target)
                    import torch

                    speech_tok.device = torch.device(target)
                except Exception:
                    pass
            # Qwen3TTSModel caches self.device from load time; keep it aligned
            # so tokenized prompt tensors are created on the active GPU device.
            try:
                import torch

                runtime.device = getattr(model, "device", None) or torch.device(target)
            except Exception:
                runtime.device = target
        elif offloaded:
            # accelerate placed every layer itself; ``model.to`` would move the
            # whole model back onto one device and defeat the offload. Inputs
            # are still created on the requested CUDA device.
            try:
                runtime.device = target
            except Exception:
                pass
        dtype_label = _model_dtype_name(model) or _dtype_name(load_dtype) or "auto"
        placement = "GPU -> RAM -> disk offload" if offloaded else target
        print(
            f"[qwen3_tts] Loaded on {placement} (dtype={dtype_label})",
            file=sys.stderr,
            flush=True,
        )
        return runtime
    except ModelLoadError:
        cleanup_offload_dir(offload_dir)
        raise
    except Exception as exc:
        cleanup_offload_dir(offload_dir)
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

        # Generation runs with autograd disabled: a 1.7B autoregressive decode
        # would otherwise build a graph for every step and waste VRAM/time.
        with _inference_context():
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
            return _to_float32_audio(audio), int(sr or QWEN3_SAMPLE_RATE)
