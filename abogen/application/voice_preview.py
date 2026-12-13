"""UI-agnostic voice and speaker preview WAV synthesis."""

from __future__ import annotations

from collections import OrderedDict
import logging
import threading
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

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
from abogen.voice_profiles import load_profiles, normalize_profile_entry

SAMPLE_RATE = 24000

_logger = logging.getLogger("abogen.preview")
_preview_pipelines: Dict[Tuple[Language, str], Any] = {}
_other_preview_pipelines: "OrderedDict[Tuple[str, str, str], Any]" = OrderedDict()
_preview_pipeline_lock = threading.Lock()
_MAX_CACHED_OTHER_PIPELINES = 2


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


def _get_or_create_other_pipeline(
    provider: str,
    *,
    language: Language,
    device: str,
    tts_model: str,
) -> Any:
    key = (provider, device, tts_model)
    with _preview_pipeline_lock:
        cached = _other_preview_pipelines.get(key)
        if cached is not None:
            _other_preview_pipelines.move_to_end(key)
            return cached

    from abogen.tts_plugin.utils import create_pipeline

    _logger.info(
        "Creating preview pipeline: provider=%s model=%s device=%s",
        provider,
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


def get_preview_pipeline(language: Language, device: str) -> Any:
    key = (language, device)
    with _preview_pipeline_lock:
        pipeline = _preview_pipelines.get(key)
        if pipeline is not None:
            return pipeline
        from abogen.tts_plugin.utils import create_pipeline

        _logger.info("Creating preview pipeline: provider=kokoro language=%s device=%s", language, device)
        pipeline = create_pipeline("kokoro", language=language, device=device)
        _preview_pipelines[key] = pipeline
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
) -> bytes:
    """Synthesize a short WAV preview clip and return its raw WAV bytes."""
    if not text or not text.strip():
        raise ValueError("Preview text is required")

    provider = (tts_provider or "kokoro").strip().lower()
    profile_name, _ = split_speaker_reference(voice_spec)
    if profile_name:
        raw_profiles = load_profiles() or {}
        normalized_profiles: Dict[str, Dict[str, Any]] = {}
        for pname, pentry in raw_profiles.items():
            norm = normalize_profile_entry(pentry)
            if norm:
                normalized_profiles[str(pname)] = norm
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
            from abogen.kokoro_text_normalization import normalize_for_pipeline

            normalized_text = normalize_for_pipeline(source_text)
        except Exception as exc:
            from abogen.llm_client import LLMClientError

            if isinstance(exc, LLMClientError):
                # LLM mode selected but not configured (or the endpoint
                # failed): a preview must never fail - or spam the log
                # with a traceback - for that. Use standard normalization.
                _logger.warning(
                    "Preview skipped LLM normalization (%s); using standard normalization",
                    exc,
                )
                try:
                    from abogen.normalization_settings import get_runtime_settings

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

    preview_split = get_split_pattern(language, "Disabled")

    if provider == "supertonic":
        from abogen.tts_plugin.utils import create_pipeline

        pipeline = create_pipeline("supertonic", language=language)
        segments = pipeline(
            normalized_text,
            voice=voice_spec,
            speed=speed,
            split_pattern=preview_split,
            total_steps=supertonic_total_steps,
        )
    elif provider == "kokoro":
        pipeline, pipeline_uses_gpu = _resolve_pipeline(language, use_gpu)
        if pipeline is None:
            raise RuntimeError("Preview pipeline is unavailable")

        voice_choice: Any = voice_spec
        if voice_spec and "*" in voice_spec:
            from abogen.domain.voice_loader import resolve_voice

            voice_choice = resolve_voice(voice_spec, pipeline, pipeline_uses_gpu)

        segments = pipeline(
            normalized_text,
            voice=voice_choice,
            speed=speed,
            split_pattern=preview_split,
        )
    else:
        devices: List[str] = ["cpu"]
        if use_gpu:
            preferred = _select_device()
            if preferred != "cpu":
                devices.insert(0, preferred)
        last_exc: Optional[Exception] = None
        segments = None
        extra_params = dict(provider_params or {})
        extra_params["language"] = language.value if hasattr(language, "value") else str(language)
        for dev in devices:
            try:
                pipeline = _get_or_create_other_pipeline(
                    provider,
                    language=language,
                    device=dev,
                    tts_model=tts_model.strip(),
                )
                segments = list(
                    pipeline(
                        normalized_text,
                        voice=voice_spec,
                        speed=speed,
                        split_pattern=preview_split,
                        **extra_params,
                    )
                )
                break
            except Exception as exc:
                last_exc = exc
                with _preview_pipeline_lock:
                    _other_preview_pipelines.pop((provider, dev, tts_model.strip()), None)
                if dev == devices[-1]:
                    raise
                _logger.warning("Preview device %s failed for %s: %s", dev, provider, exc)
        if segments is None and last_exc is not None:
            raise last_exc

    audio_chunks: List[np.ndarray] = []
    accumulated = 0
    output_rate = 44100 if provider == "supertonic" else SAMPLE_RATE
    max_samples = int(max(1.0, max_seconds) * output_rate)

    for segment in segments:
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
    return encode_pcm_to_wav_bytes(audio_data, output_rate)


__all__ = [
    "SAMPLE_RATE",
    "clear_preview_pipelines",
    "generate_preview_wav",
]
