"""UI-agnostic voice and speaker preview WAV synthesis."""

from __future__ import annotations

from collections import OrderedDict
import logging
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

import numpy as np

from abogen.application.memory_audio import encode_pcm_to_wav_bytes

from abogen.domain.audio_helpers import to_float32
from abogen.domain.device import select_device as _select_device
from abogen.domain.enums import Language
from abogen.domain.pronunciation import (
    apply_pronunciation_rules,
    compile_pronunciation_rules,
    merge_pronunciation_overrides,
)
from abogen.domain.split_pattern import get_split_pattern
from abogen.domain.voice_utils import resolve_voice_target, split_speaker_reference
from abogen.domain.voice_profiles import load_profiles, normalize_profile_entry

SAMPLE_RATE = 24000

_logger = logging.getLogger("abogen.preview")
_preview_pipelines: "OrderedDict[Tuple[Language, str], Any]" = OrderedDict()
_other_preview_pipelines: "OrderedDict[Tuple[str, str, Any, str], Any]" = OrderedDict()
_preview_pipeline_lock = threading.Lock()
_MAX_CACHED_OTHER_PIPELINES = 2
_MAX_CACHED_KOKORO_PIPELINES = 4

_variant_selection_cache: "OrderedDict[Tuple[Any, ...], Any]" = OrderedDict()
_variant_selection_lock = threading.Lock()
_MAX_CACHED_VARIANT_SELECTIONS = 128
_profile_cache_lock = threading.Lock()
_profile_cache: Optional[Tuple[Any, Dict[str, Dict[str, Any]]]] = None

_PREVIEW_CACHE_MAX_ENTRIES = 32
_PREVIEW_CACHE_MAX_BYTES = 32 * 1024 * 1024
_PREVIEW_CACHE_TTL_SECONDS = 600.0

#: Errors that mean "the requested capability cannot run at all". Previews
#: must surface them instead of quietly trying another variant or the CPU.
_NO_FALLBACK_ERRORS: Tuple[type, ...] = ()


def _no_fallback_errors() -> Tuple[type, ...]:
    global _NO_FALLBACK_ERRORS
    if _NO_FALLBACK_ERRORS:
        return _NO_FALLBACK_ERRORS
    from abogen.tts_plugin.errors import (
        InvalidInputError,
        KernelMissingError,
        ModelNotFoundError,
    )

    try:
        from abogen.application.engines.selection import CapabilityUnavailableError

        capability_error: Tuple[type, ...] = (CapabilityUnavailableError,)
    except Exception:  # pragma: no cover - selection is always importable
        capability_error = ()
    _NO_FALLBACK_ERRORS = (
        capability_error
        + (ModelNotFoundError, InvalidInputError, KernelMissingError)
    )
    return _NO_FALLBACK_ERRORS


class _PreviewMemoryCache:
    """Small in-memory LRU of finished preview WAV bytes.

    Nothing is ever written to disk: the cache exists so replaying the same
    preview text with the same voice and settings is instant. Entries are
    bounded by count and by total bytes, and entry timestamps let transient
    preview audio expire even when the runtime stays open for a long time.
    """

    def __init__(
        self,
        *,
        max_entries: int = _PREVIEW_CACHE_MAX_ENTRIES,
        max_bytes: int = _PREVIEW_CACHE_MAX_BYTES,
        ttl_seconds: float = _PREVIEW_CACHE_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_entries = max(1, int(max_entries))
        self._max_bytes = max(1, int(max_bytes))
        self._ttl_seconds = float(ttl_seconds)
        self._clock = clock
        self._items: "OrderedDict[Tuple[Any, ...], Tuple[float, bytes]]" = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()

    def _prune_locked(self, now: float) -> None:
        if self._ttl_seconds < 0:
            return
        expired = [
            key
            for key, (stored_at, _value) in self._items.items()
            if now - stored_at >= self._ttl_seconds
        ]
        for key in expired:
            _stored_at, value = self._items.pop(key)
            self._bytes -= len(value)

    def get(self, key: Tuple[Any, ...]) -> Optional[bytes]:
        with self._lock:
            now = self._clock()
            self._prune_locked(now)
            entry = self._items.get(key)
            if entry is None:
                return None
            self._items.move_to_end(key)
            return entry[1]

    def set(self, key: Tuple[Any, ...], value: bytes) -> None:
        if not value:
            return
        with self._lock:
            now = self._clock()
            self._prune_locked(now)
            previous = self._items.pop(key, None)
            if previous is not None:
                self._bytes -= len(previous[1])
            self._items[key] = (now, value)
            self._bytes += len(value)
            while len(self._items) > self._max_entries or self._bytes > self._max_bytes:
                if len(self._items) <= 1:
                    break
                _, evicted = self._items.popitem(last=False)
                self._bytes -= len(evicted[1])

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._bytes = 0

    def __len__(self) -> int:
        with self._lock:
            self._prune_locked(self._clock())
            return len(self._items)


_preview_cache = _PreviewMemoryCache()

_preview_state_lock = threading.Lock()
_preview_generation = 0
_preview_cancel_event = threading.Event()
_preview_active_id = ""


def _freeze_cache_value(value: Any) -> Any:
    """Turn one provider parameter into a hashable, comparable value."""
    if isinstance(value, Mapping):
        return tuple(
            sorted(
                (str(key), _freeze_cache_value(item))
                for key, item in value.items()
            )
        )
    if isinstance(value, (list, tuple, set, frozenset)):
        return tuple(_freeze_cache_value(item) for item in value)
    try:
        hash(value)
    except TypeError:
        return repr(value)
    return value


def _synth_params_cache_key(params: Mapping[str, Any]) -> Tuple[Any, ...]:
    """Fingerprint every engine knob that changes synthesized audio.

    Temperature, exaggeration, cfg_weight, num_step, guidance_scale, top_p and
    friends must all invalidate a cached preview: a slider change that still
    returns the previous WAV looks like a broken control.
    """
    return tuple(
        sorted(
            (str(key), _freeze_cache_value(value))
            for key, value in params.items()
        )
    )


def _clear_variant_selection_cache() -> None:
    with _variant_selection_lock:
        _variant_selection_cache.clear()


def _clear_profile_cache() -> None:
    global _profile_cache
    with _profile_cache_lock:
        _profile_cache = None


def clear_preview_cache() -> None:
    """Drop every cached preview WAV and ephemeral designed take in memory."""
    _preview_cache.clear()
    _clear_variant_selection_cache()
    _clear_profile_cache()
    try:
        from abogen.application.voice_design_service import clear_take_cache

        clear_take_cache()
    except Exception:
        pass


def cancel_preview(preview_id: str = "") -> bool:
    """Abort the running preview so a newer request wins immediately."""
    with _preview_state_lock:
        _preview_cancel_event.set()
    return True


def _begin_preview(preview_id: str) -> Tuple[int, threading.Event]:
    global _preview_generation, _preview_cancel_event, _preview_active_id
    with _preview_state_lock:
        _preview_generation += 1
        # Any preview that is still running is now superseded.
        _preview_cancel_event.set()
        event = threading.Event()
        _preview_cancel_event = event
        _preview_active_id = str(preview_id or "")
        return _preview_generation, event


def _ensure_preview_active(event: threading.Event) -> None:
    if event.is_set():
        from abogen.tts_plugin.errors import CancelledError

        raise CancelledError("The preview was superseded by a newer request.")


def clear_preview_pipelines() -> None:
    """Dispose all cached preview pipelines and clear the cache."""
    with _preview_pipeline_lock:
        for pipeline in _preview_pipelines.values():
            try:
                pipeline.dispose()
            except Exception:
                pass
        _preview_pipelines.clear()
        for pipeline in _other_preview_pipelines.values():
            try:
                pipeline.dispose()
            except Exception:
                pass
        _other_preview_pipelines.clear()
    _clear_variant_selection_cache()
    _clear_profile_cache()


def _other_pipeline_key(
    provider: str, language: Language, device: str, tts_model: str
) -> Tuple[Any, ...]:
    language_value = language.value if hasattr(language, "value") else str(language)
    return (provider, language_value, device, tts_model)


def _get_or_create_other_pipeline(
    provider: str,
    *,
    language: Language,
    device: str,
    tts_model: str,
) -> Any:
    key = _other_pipeline_key(provider, language, device, tts_model)
    with _preview_pipeline_lock:
        cached = _other_preview_pipelines.get(key)
        if cached is not None:
            _other_preview_pipelines.move_to_end(key)
            return cached

    from abogen.tts_plugin.utils import create_pipeline

    _logger.info(
        "Creating preview pipeline: provider=%s language=%s model=%s device=%s",
        provider,
        getattr(language, "value", language),
        tts_model or "default",
        device,
    )
    pipeline = create_pipeline(
        provider,
        language=language,
        device=device,
        model=tts_model or None,
    )
    with _preview_pipeline_lock:
        _other_preview_pipelines[key] = pipeline
        _other_preview_pipelines.move_to_end(key)
        while len(_other_preview_pipelines) > _MAX_CACHED_OTHER_PIPELINES:
            _, evicted = _other_preview_pipelines.popitem(last=False)
            try:
                evicted.dispose()
            except Exception:
                pass
    return pipeline


def _drop_other_pipeline(
    provider: str,
    *,
    language: Language,
    device: str,
    tts_model: str,
) -> None:
    key = _other_pipeline_key(provider, language, device, tts_model)
    with _preview_pipeline_lock:
        failed = _other_preview_pipelines.pop(key, None)
    if failed is not None:
        try:
            failed.dispose()
        except Exception:
            pass


def get_preview_pipeline(language: Language, device: str) -> Any:
    key = (language, device)
    with _preview_pipeline_lock:
        pipeline = _preview_pipelines.get(key)
        if pipeline is not None:
            _preview_pipelines.move_to_end(key)
            return pipeline
        from abogen.tts_plugin.utils import create_pipeline

        _logger.info("Creating preview pipeline: provider=kokoro language=%s device=%s", language, device)
        pipeline = create_pipeline("kokoro", language=language, device=device)
        _preview_pipelines[key] = pipeline
        _preview_pipelines.move_to_end(key)
        while len(_preview_pipelines) > _MAX_CACHED_KOKORO_PIPELINES:
            _, evicted = _preview_pipelines.popitem(last=False)
            try:
                evicted.dispose()
            except Exception:
                pass
        return pipeline


def _resolve_pipeline(language: Language, use_gpu: bool) -> Tuple[Any, bool]:
    devices: List[str] = ["cpu"]
    if use_gpu:
        preferred = _select_device()
        if preferred != "cpu":
            devices.insert(0, preferred)

    last_error: Optional[Exception] = None
    for device in devices:
        try:
            return get_preview_pipeline(language, device), device != "cpu"
        except Exception as exc:
            last_error = exc
            _logger.warning("Preview device %s failed: %s", device, exc)

    raise RuntimeError("Preview pipeline is unavailable") from last_error


#: A test or caller may replace ``_resolve_pipeline`` to inject an in-process
#: pipeline. The original identity tells the Kokoro branch to honour that
#: injection instead of silently starting an isolated worker.
_DEFAULT_RESOLVE_PIPELINE = _resolve_pipeline


def _has_cached_preview_pipeline(language: Language) -> bool:
    """True when an in-process Kokoro pipeline was injected or cached."""
    with _preview_pipeline_lock:
        return any(key[0] == language for key in _preview_pipelines)


def _load_normalized_profiles() -> Dict[str, Dict[str, Any]]:
    """Load normalized voice profiles, cached by the profiles file signature."""
    global _profile_cache
    import os

    stamp: Optional[Tuple[int, int]] = None
    try:
        from abogen.domain import voice_profiles as profiles_module

        path = profiles_module._get_profiles_path()
        info = os.stat(path)
        stamp = (int(info.st_mtime_ns), int(info.st_size))
    except Exception:
        stamp = None
    with _profile_cache_lock:
        if stamp is not None and _profile_cache is not None:
            cached_stamp, cached_profiles = _profile_cache
            if cached_stamp == stamp:
                return cached_profiles
    raw_profiles = load_profiles() or {}
    normalized_profiles: Dict[str, Dict[str, Any]] = {}
    for pname, pentry in raw_profiles.items():
        norm = normalize_profile_entry(pentry)
        if norm:
            normalized_profiles[str(pname)] = norm
    if stamp is not None:
        with _profile_cache_lock:
            _profile_cache = (stamp, normalized_profiles)
    return normalized_profiles


def _resolve_preview_selection(
    provider: str,
    voice_spec: str,
    tts_model: str,
    *,
    clone_audio_path: str = "",
    design_prompt: str = "",
    language: Any = None,
) -> Any:
    language_value = (
        language.value if hasattr(language, "value") else str(language or "")
    )
    key = (
        provider,
        str(voice_spec or ""),
        str(tts_model or ""),
        str(clone_audio_path or ""),
        str(design_prompt or ""),
        language_value,
    )
    with _variant_selection_lock:
        cached = _variant_selection_cache.get(key)
        if cached is not None:
            _variant_selection_cache.move_to_end(key)
            return cached
    from abogen.application.engines.selection import resolve_variant_for_voice

    selection = resolve_variant_for_voice(
        provider,
        voice_spec,
        tts_model,
        clone_audio_path=clone_audio_path,
        design_prompt=design_prompt,
        language=language_value or None,
    )
    with _variant_selection_lock:
        _variant_selection_cache[key] = selection
        _variant_selection_cache.move_to_end(key)
        while len(_variant_selection_cache) > _MAX_CACHED_VARIANT_SELECTIONS:
            _variant_selection_cache.popitem(last=False)
    return selection


def _manifest_engine(provider: str) -> Any:
    try:
        from abogen.domain.engine_manifest import get_engine

        return get_engine(provider)
    except Exception:
        return None


def _runtime_installed(provider: str) -> bool:
    try:
        from abogen.application.engines.audiocpp_manager import get_audiocpp_manager

        return bool(get_audiocpp_manager().status(provider).installed)
    except Exception:
        return False


def _emit_stage(
    stage_callback: Optional[Callable[[str, Optional[float], str], None]],
    event_bus: Any,
    preview_id: str,
    provider: str,
    stage: str,
    progress: Optional[float] = None,
    message: str = "",
) -> None:
    if stage_callback is not None:
        try:
            stage_callback(stage, progress, message)
        except Exception:
            pass
    if event_bus is not None:
        try:
            from abogen.application.events import PreviewStageEvent

            event_bus.publish(
                PreviewStageEvent(
                    preview_id=str(preview_id or ""),
                    provider_id=str(provider or ""),
                    stage=stage,
                    progress=progress,
                    message=message,
                )
            )
        except Exception:
            pass


def _gpu_fallback_policy() -> str:
    try:
        from abogen.domain.settings_core import load_settings

        raw = str((load_settings() or {}).get("gpu_fallback_policy") or "ask").strip().lower()
    except Exception:
        raw = "ask"
    return raw if raw in {"ask", "notify", "never"} else "ask"


def _is_gpu_failure(exc: BaseException) -> bool:
    """True when the failure is a GPU/CUDA/load problem a CPU can survive."""
    from abogen.tts_plugin.errors import (
        GpuBusyError,
        InvalidInputError,
        ModelLoadError,
    )
    from abogen.tts_plugin.seeding import is_oom_error

    text = f"{type(exc).__name__}: {exc}".lower()
    # Python API/signature errors are programming bugs, not GPU failures. They
    # must surface honestly instead of offering a CPU retry that fails again.
    if (
        "unexpected keyword argument" in text
        or "required positional argument" in text
        or "has no attribute" in text
        or ("takes " in text and "positional argument" in text)
    ):
        return False
    if isinstance(exc, _no_fallback_errors()):
        return False
    # Programming and input errors are never a reason to switch devices.
    if isinstance(exc, (AttributeError, ValueError, TypeError, InvalidInputError)):
        return False
    if is_oom_error(exc) or isinstance(exc, (GpuBusyError, ModelLoadError)):
        return True
    # Specific accelerator phrases only. Bare words like "device" or "driver"
    # appear in ordinary file, audio and plugin errors, and matching them sent
    # unrelated failures down the CPU-fallback path.
    markers = (
        "cuda",
        "cudnn",
        "cublas",
        "hip error",
        "rocm",
        "mps",
        "xpu",
        "vulkan",
        "out of memory",
        "cuda driver",
        "gpu driver",
        "no kernel image",
        "device-side assert",
    )
    return any(marker in text for marker in markers)


def _estimate_cpu_seconds(text: str) -> float:
    """Rough CPU synthesis estimate so the fallback prompt is honest."""
    words = max(1, len((text or "").split()))
    return round(max(6.0, words * 0.35), 1)


def _preview_activity_kind(voice_spec: str, params: Mapping[str, Any]) -> str:
    raw = str(voice_spec or "").strip().lower()
    if raw.startswith("clone:") or str(params.get("clone_audio_path") or "").strip():
        return "voice_clone"
    if raw.startswith("design:") or str(params.get("design") or "").strip():
        return "voice_design"
    return "voice_preview"


def _start_preview_activity(
    registry: Any,
    *,
    provider: str,
    voice_spec: str,
    params: Mapping[str, Any],
    variant_id: str,
) -> Optional[str]:
    if registry is None:
        return None
    start = getattr(registry, "start", None)
    if not callable(start):
        return None
    metadata = {
        "engine_id": str(provider or ""),
        "variant_id": str(variant_id or ""),
        "voice_id": str(voice_spec or ""),
        "provider_id": str(provider or ""),
    }
    try:
        record = start(
            kind=_preview_activity_kind(voice_spec, params),
            title="Voice preview",
            subtitle="Generating a short sample",
            route="/voices",
            actions=["cancel"],
            metadata=metadata,
            ephemeral=True,
        )
    except TypeError:
        try:
            record = start(
                kind=_preview_activity_kind(voice_spec, params),
                title="Voice preview",
                subtitle="Generating a short sample",
                route="/voices",
                actions=["cancel"],
                metadata=metadata,
            )
        except Exception:
            return None
    except Exception:
        return None
    if isinstance(record, str):
        return record
    activity_id = getattr(record, "id", None)
    if activity_id is None and isinstance(record, Mapping):
        activity_id = record.get("id")
    return str(activity_id) if activity_id else None


def _finish_preview_activity(
    registry: Any, activity_id: Optional[str], *, failed: bool, error: str = ""
) -> None:
    if registry is None or not activity_id:
        return
    try:
        if failed:
            fail = getattr(registry, "fail", None)
            if callable(fail):
                fail(activity_id, message="Preview failed", error=error[:400])
        else:
            complete = getattr(registry, "complete", None)
            if callable(complete):
                complete(
                    activity_id,
                    message="Preview ready",
                    result_summary="Sample generated",
                )
    except Exception:
        pass


def warmup_voice_engine(
    provider_id: str,
    *,
    variant_id: str = "",
    use_gpu: bool = True,
    language: Language = Language.EN_US,
) -> Dict[str, Any]:
    """Preload a provider's weights in the background without ever failing.

    A tight GPU or an uninstalled runtime simply reports ``warmed: False``;
    the caller can start the real preview later.
    """
    provider = str(provider_id or "").strip().lower()
    result: Dict[str, Any] = {
        "warmed": False,
        "engine_id": provider,
        "variant_id": str(variant_id or ""),
        "device": "cpu",
        "reason": "",
    }
    engine = _manifest_engine(provider)
    if engine is None:
        result["reason"] = "This provider does not use downloadable weights."
        return result
    try:
        from abogen.application.engines.selection import resolve_variant_for_capability

        language_value = (
            language.value if hasattr(language, "value") else str(language or "")
        )
        try:
            selection = _resolve_preview_selection(
                provider, "", variant_id, language=language_value
            )
        except Exception:
            capabilities = list(getattr(engine, "capabilities", ()) or ())
            if not capabilities:
                result["reason"] = "No installed weights to warm up."
                return result
            selection = resolve_variant_for_capability(
                provider,
                capabilities[0],
                language=language_value or None,
            )
        result["variant_id"] = selection.variant.id
    except Exception as exc:
        result["reason"] = str(exc)
        return result

    device = "cpu"
    if use_gpu:
        try:
            device = _select_device()
        except Exception:
            device = "cpu"
    result["device"] = device

    try:
        from abogen.application.engines.residency import get_residency_manager

        language_value = (
            language.value if hasattr(language, "value") else str(language)
        )
        with get_residency_manager().acquire(
            provider,
            selection.variant.id,
            selection.path,
            selection.capability,
            device,
            priority="warmup",
            language=language_value,
            # Warm-up must never block or cancel a preview: when weights are
            # already loading, soon-arriving previews take over that same
            # entry, and this short budget simply bows out.
            timeout=1.0,
        ) as loaded:
            if loaded is None:
                result["reason"] = (
                    "Not enough free memory to keep this model loaded right now."
                )
                return result
        result["warmed"] = True
        return result
    except Exception as exc:
        result["reason"] = str(exc)
        return result


def generate_preview_wav(
    text: str,
    voice_spec: str,
    language: Language,
    speed: float = 1.0,
    use_gpu: bool = True,
    *,
    tts_provider: str = "kokoro",
    tts_model: str = "",
    supertonic_total_steps: int = 8,
    max_seconds: float = 8.0,
    pronunciation_overrides: Optional[Iterable[Mapping[str, Any]]] = None,
    manual_overrides: Optional[Iterable[Mapping[str, Any]]] = None,
    speakers: Optional[Mapping[str, Any]] = None,
    provider_params: Optional[Mapping[str, Any]] = None,
    seed: Optional[int] = None,
    instruct: str = "",
    allow_cpu_fallback: bool = False,
    preview_id: str = "",
    stage_callback: Optional[Callable[[str, Optional[float], str], None]] = None,
    activity_registry: Any = None,
    event_bus: Any = None,
) -> bytes:
    """Synthesize a short WAV preview clip and return its raw WAV bytes."""
    if not text or not text.strip():
        raise ValueError("Preview text is required")

    _generation, cancel_event = _begin_preview(preview_id)
    provider = (tts_provider or "kokoro").strip().lower()
    language_value = language.value if hasattr(language, "value") else str(language)
    preview_split = get_split_pattern(language, "Disabled")
    profile_name, _ = split_speaker_reference(voice_spec)
    if profile_name:
        normalized_profiles = _load_normalized_profiles()
        if profile_name not in normalized_profiles:
            raise ValueError(f"Voice profile '{profile_name}' was not found")
        res_provider, res_spec, res_speed, res_steps = resolve_voice_target(
            voice_spec,
            normalized_profiles,
            job_voice=voice_spec,
            job_tts_provider=provider,
            job_supertonic_total_steps=supertonic_total_steps,
            job_speed=speed,
        )
        provider = res_provider or provider
        voice_spec = res_spec
        if res_speed is not None:
            speed = res_speed
        if res_steps is not None:
            supertonic_total_steps = res_steps

    # Designed voices carry their identity in the saved record: its seed and
    # prompt (or its locked anchor clip). Resolve the saved seed before the
    # cache key and synthesis so a saved design voice sounds the same every
    # time it is previewed, unless the caller explicitly requested a seed.
    design_signature = ""
    try:
        from abogen.domain.designed_voices import resolve_designed_voice_generation

        design_generation = resolve_designed_voice_generation(str(voice_spec or ""))
    except Exception:
        design_generation = None
    if design_generation is not None:
        saved_seed = design_generation.get("seed")
        if seed is None and saved_seed is not None:
            seed = int(saved_seed)
        record = design_generation.get("record")
        anchor_path = str(design_generation.get("anchor_audio_path") or "")
        anchor_stamp = ""
        if anchor_path:
            try:
                from pathlib import Path

                stat = Path(anchor_path).stat()
                anchor_stamp = f"{stat.st_mtime_ns}:{stat.st_size}"
            except OSError:
                anchor_stamp = anchor_path
        design_signature = "|".join(
            [
                str(getattr(record, "instruct", "") or ""),
                str(getattr(record, "seed", "") or ""),
                str(getattr(record, "consistency_method", "") or ""),
                str(getattr(record, "anchor_audio_filename", "") or ""),
                anchor_stamp,
            ]
        )

    extra_params = dict(provider_params or {})
    configured_steps = (
        extra_params.get("num_inference_steps")
        or extra_params.get("num_step")
        or extra_params.get("total_steps")
    )
    if isinstance(configured_steps, (int, float)) and not isinstance(configured_steps, bool):
        supertonic_total_steps = int(configured_steps)
    extra_params["language"] = language_value
    if instruct and instruct.strip():
        extra_params["instruct"] = instruct.strip()
    if seed is not None:
        extra_params["seed"] = seed

    _ensure_preview_active(cancel_event)

    # Resolve the exact weights this voice needs BEFORE anything loads. A
    # preset speaker must never pick up the VoiceDesign checkpoint, and a
    # locked design voice must use its anchor's cloning weights.
    manifest_engine = _manifest_engine(provider)
    selection: Any = None
    if manifest_engine is not None:
        selection = _resolve_preview_selection(
            provider,
            voice_spec,
            tts_model,
            clone_audio_path=str(extra_params.get("clone_audio_path") or ""),
            design_prompt=str(extra_params.get("design") or ""),
            language=language_value,
        )

    variant_id = (
        selection.variant.id
        if selection is not None
        else str(tts_model or "")
    )
    cache_key = (
        provider,
        variant_id,
        str(voice_spec or ""),
        str(text or ""),
        round(float(speed), 3),
        language_value,
        seed,
        int(supertonic_total_steps),
        design_signature,
        _synth_params_cache_key(extra_params),
    )
    # Replaying the same preview is the common path: return the cached WAV
    # before compiling overrides, normalizing text or loading any weights.
    cached = _preview_cache.get(cache_key)
    if cached is not None:
        _emit_stage(stage_callback, event_bus, preview_id, provider, "playing", 1.0, "")
        return cached

    source_text = text
    if pronunciation_overrides or manual_overrides or speakers:
        try:
            class _PreviewJob:
                def __init__(self) -> None:
                    self.language = language
                    self.voice = voice_spec
                    self.speakers = speakers
                    self.manual_overrides = list(manual_overrides or [])
                    self.pronunciation_overrides = list(pronunciation_overrides or [])

            merged = merge_pronunciation_overrides(_PreviewJob())
            rules = compile_pronunciation_rules(merged)
            source_text = apply_pronunciation_rules(source_text, rules)
        except Exception:
            _logger.exception("Preview override application failed; using raw text")
            source_text = text

    normalized_text = source_text
    if provider == "kokoro":
        try:
            from abogen.domain.normalization.kokoro_text_normalization import normalize_for_pipeline

            normalized_text = normalize_for_pipeline(source_text)
        except Exception as exc:
            from abogen.integrations.llm import LLMClientError

            if isinstance(exc, LLMClientError):
                # LLM mode selected but not configured (or the endpoint
                # failed): a preview must never fail - or spam the log
                # with a traceback - for that. Use standard normalization.
                _logger.warning(
                    "Preview skipped LLM normalization (%s); using standard normalization",
                    exc,
                )
                try:
                    from abogen.domain.normalization.normalization_settings import get_runtime_settings

                    fallback_settings = {
                        **get_runtime_settings(),
                        "normalization_apostrophe_mode": "spacy",
                    }
                    normalized_text = normalize_for_pipeline(
                        source_text, settings=fallback_settings
                    )
                except Exception:
                    normalized_text = source_text
            else:
                _logger.exception("Preview normalization failed; using raw text")
                normalized_text = source_text

    _ensure_preview_active(cancel_event)
    activity_id = _start_preview_activity(
        activity_registry,
        provider=provider,
        voice_spec=voice_spec,
        params=extra_params,
        variant_id=variant_id,
    )

    primary_device = "cpu"
    if use_gpu:
        try:
            primary_device = _select_device()
        except Exception:
            primary_device = "cpu"

    def _worker_progress(stage: str, progress: Optional[float]) -> None:
        _ensure_preview_active(cancel_event)
        _emit_stage(
            stage_callback,
            event_bus,
            preview_id,
            provider,
            str(stage or "loading_weights"),
            progress,
            "",
        )

    engine_label = (
        str(getattr(getattr(selection, "engine", None), "name", "") or "")
        if selection is not None
        else ""
    ) or provider

    def _run_cpu(runner: Callable[[str], Iterable[Any]]) -> Iterable[Any]:
        from abogen.application.engines.residency import get_residency_manager
        from abogen.tts_plugin.errors import EngineError, GpuBusyError

        # Unload any idle GPU worker for this provider before loading on CPU so
        # its weights release system RAM immediately.
        try:
            get_residency_manager().unload(provider, force=False)
        except Exception:
            pass
        try:
            return runner("cpu")
        except GpuBusyError as exc:
            # CPU and GPU requests never compete, so a CPU preview must never
            # surface a "GPU is busy" error.
            raise EngineError(
                f"{engine_label} could not start on the CPU. Close other apps "
                "that use a lot of memory and try again."
            ) from exc

    def _run_with_gpu_fallback(
        runner: Callable[[str], Iterable[Any]],
    ) -> Iterable[Any]:
        if primary_device == "cpu" or allow_cpu_fallback:
            return _run_cpu(runner)
        _emit_stage(
            stage_callback,
            event_bus,
            preview_id,
            provider,
            "loading_weights",
            None,
            "",
        )
        try:
            return runner(primary_device)
        except Exception as exc:
            # Capability and input errors must never silently switch variant
            # or device; only a GPU/CUDA/load failure may.
            if isinstance(exc, _no_fallback_errors()) or not _is_gpu_failure(exc):
                raise
            policy = _gpu_fallback_policy()
            if policy == "never":
                raise
            reason = (
                str(getattr(exc, "gpu_error", "") or "")
                or str(exc)
                or type(exc).__name__
            ).strip()
            estimate = _estimate_cpu_seconds(text)
            if policy == "ask" and not allow_cpu_fallback:
                from abogen.tts_plugin.errors import GpuFallbackRequiredError

                raise GpuFallbackRequiredError(
                    f"{engine_label} could not start on the GPU: {reason} "
                    "It can run on the CPU instead.",
                    engine_id=provider,
                    variant_id=variant_id,
                    gpu_error=reason,
                    estimated_cpu_seconds=estimate,
                    fix_action={
                        "type": "retry_on_cpu",
                        "estimated_cpu_seconds": estimate,
                    },
                ) from exc
            _emit_stage(
                stage_callback,
                event_bus,
                preview_id,
                provider,
                "loading_weights",
                None,
                "GPU unavailable; switching to CPU",
            )
            _logger.warning(
                "Preview device %s failed for %s: %s",
                primary_device,
                provider,
                exc,
            )
            return _run_cpu(runner)

    def _run_resident_engine(
        device: str,
        invoke: Callable[[Any, str], Iterable[Any]],
    ) -> List[Any]:
        from abogen.application.engines.residency import (
            LOADING_WAIT_TIMEOUT_SECONDS,
            get_residency_manager,
        )
        from abogen.tts_plugin.utils import Pipeline

        if selection is None:
            raise RuntimeError("No installed weights were selected for this preview.")
        manager = get_residency_manager()
        with manager.acquire(
            provider,
            selection.variant.id,
            selection.path,
            selection.capability,
            device,
            priority="preview",
            language=language_value,
            # A warm-up (or another preview) may already be loading these
            # weights. Wait the full cold-load budget instead of failing after
            # the short preview timeout while a 5 GB model is still loading.
            timeout=LOADING_WAIT_TIMEOUT_SECONDS,
            progress_cb=_worker_progress,
            cancel_event=cancel_event,
        ) as engine:
            _ensure_preview_active(cancel_event)
            if engine is None:
                raise RuntimeError("The preview model could not be loaded right now.")
            return list(invoke(Pipeline(engine), device))

    try:
        segments: Iterable[Any]

        if provider == "supertonic":
            pipeline = _get_or_create_other_pipeline(
                "supertonic",
                language=language,
                device="cpu",
                tts_model=tts_model.strip(),
            )
            supertonic_kwargs: Dict[str, Any] = {
                "voice": voice_spec,
                "speed": speed,
                "split_pattern": preview_split,
                "total_steps": supertonic_total_steps,
            }
            if seed is not None:
                supertonic_kwargs["seed"] = seed
            if provider_params:
                supertonic_kwargs.update(
                    {
                        key: value
                        for key, value in dict(provider_params).items()
                        if key not in {"num_inference_steps", "num_step", "total_steps"}
                    }
                )
            try:
                segments = pipeline(normalized_text, **supertonic_kwargs)
            except Exception:
                _drop_other_pipeline(
                    "supertonic",
                    language=language,
                    device="cpu",
                    tts_model=tts_model.strip(),
                )
                raise
        elif provider == "kokoro":
            # Kokoro keeps its worker warm through the residency manager too,
            # but an injected or already cached in-process pipeline wins so
            # tests and embedders keep their explicit override.
            resident_kokoro = (
                selection is not None
                and _runtime_installed(provider)
                and not _has_cached_preview_pipeline(language)
                and _resolve_pipeline is _DEFAULT_RESOLVE_PIPELINE
            )
            if resident_kokoro:

                def _invoke_kokoro(pipeline: Any, device: str) -> Iterable[Any]:
                    voice_choice: Any = voice_spec
                    if voice_spec and ("(" in voice_spec or "+" in voice_spec):
                        from abogen.domain.voice_loader import resolve_voice

                        voice_choice = resolve_voice(
                            voice_spec, pipeline, device != "cpu"
                        )
                    return pipeline(
                        normalized_text,
                        voice=voice_choice,
                        speed=speed,
                        split_pattern=preview_split,
                    )

                segments = _run_with_gpu_fallback(
                    lambda device: _run_resident_engine(device, _invoke_kokoro)
                )
            else:
                pipeline, pipeline_uses_gpu = _resolve_pipeline(language, use_gpu)
                if pipeline is None:
                    raise RuntimeError("Preview pipeline is unavailable")

                voice_choice = voice_spec
                if voice_spec and ("(" in voice_spec or "+" in voice_spec):
                    from abogen.domain.voice_loader import resolve_voice

                    voice_choice = resolve_voice(
                        voice_spec, pipeline, pipeline_uses_gpu
                    )

                segments = pipeline(
                    normalized_text,
                    voice=voice_choice,
                    speed=speed,
                    split_pattern=preview_split,
                )
        else:
            # Manifest engines with an isolated runtime keep their worker warm
            # through the residency manager, so a second preview is instant.
            resident = selection is not None and _runtime_installed(provider)
            extra = dict(extra_params)

            def _run_generic(device: str) -> List[Any]:
                pipeline = _get_or_create_other_pipeline(
                    provider,
                    language=language,
                    device=device,
                    tts_model=tts_model.strip(),
                )
                try:
                    return list(
                        pipeline(
                            normalized_text,
                            voice=voice_spec,
                            speed=speed,
                            split_pattern=preview_split,
                            **extra,
                        )
                    )
                except Exception:
                    _drop_other_pipeline(
                        provider,
                        language=language,
                        device=device,
                        tts_model=tts_model.strip(),
                    )
                    raise

            def _run_resident(device: str) -> List[Any]:
                def _invoke(pipeline: Any, _device: str) -> Iterable[Any]:
                    return pipeline(
                        normalized_text,
                        voice=voice_spec,
                        speed=speed,
                        split_pattern=preview_split,
                        **extra,
                    )

                return _run_resident_engine(device, _invoke)

            runner = _run_resident if resident else _run_generic
            segments = _run_with_gpu_fallback(runner)


        _ensure_preview_active(cancel_event)
        _emit_stage(
            stage_callback, event_bus, preview_id, provider, "generating", None, ""
        )

        audio_chunks: List[np.ndarray] = []
        accumulated = 0
        output_rate = 44100 if provider == "supertonic" else SAMPLE_RATE
        rate_locked = False
        max_samples = int(max(1.0, max_seconds) * output_rate)

        for segment in segments:
            _ensure_preview_active(cancel_event)
            if not rate_locked:
                seg_rate = int(getattr(segment, "sample_rate", 0) or 0)
                if seg_rate > 0:
                    output_rate = seg_rate
                    max_samples = int(max(1.0, max_seconds) * output_rate)
                rate_locked = True
            graphemes = getattr(segment, "graphemes", "").strip()
            if not graphemes:
                continue
            seg_rate = int(getattr(segment, "sample_rate", 0) or output_rate)
            if not audio_chunks and seg_rate > 0:
                output_rate = seg_rate
                max_samples = int(max(1.0, max_seconds) * output_rate)
            audio = to_float32(getattr(segment, "audio", None))
            if audio.size == 0:
                continue
            remaining = max_samples - accumulated
            if remaining <= 0:
                break
            if audio.shape[0] > remaining:
                audio = audio[:remaining]
            audio_chunks.append(audio)
            accumulated += audio.shape[0]
            if accumulated >= max_samples:
                break

        if not audio_chunks:
            raise RuntimeError("Preview could not be generated")

        audio_data = np.concatenate(audio_chunks)
        wav_bytes = encode_pcm_to_wav_bytes(audio_data, output_rate)
        _preview_cache.set(cache_key, wav_bytes)
        _finish_preview_activity(activity_registry, activity_id, failed=False)
        _emit_stage(
            stage_callback, event_bus, preview_id, provider, "playing", 1.0, ""
        )
        return wav_bytes
    except Exception as exc:
        from abogen.tts_plugin.errors import CancelledError, GpuFallbackRequiredError

        if isinstance(exc, GpuFallbackRequiredError):
            # A GPU->CPU confirmation modal is about to be shown to the user;
            # remove the transient preview activity so the Activity drawer does
            # not show a misleading "Cancelled" or "Failed" entry.
            if activity_registry is not None and activity_id:
                try:
                    cancel_fn = getattr(activity_registry, "cancel", None)
                    if callable(cancel_fn):
                        cancel_fn(activity_id)
                    dismiss_fn = getattr(activity_registry, "dismiss", None)
                    if callable(dismiss_fn):
                        dismiss_fn(activity_id)
                except Exception:
                    pass
        elif isinstance(exc, CancelledError):
            if activity_registry is not None and activity_id:
                try:
                    cancel_fn = getattr(activity_registry, "cancel", None)
                    if callable(cancel_fn):
                        cancel_fn(activity_id)
                except Exception:
                    pass
        else:
            _finish_preview_activity(
                activity_registry, activity_id, failed=True, error=str(exc)
            )
        raise


__all__ = [
    "SAMPLE_RATE",
    "cancel_preview",
    "clear_preview_cache",
    "clear_preview_pipelines",
    "generate_preview_wav",
    "warmup_voice_engine",
]
