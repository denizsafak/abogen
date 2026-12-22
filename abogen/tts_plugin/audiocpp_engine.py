"""Unified audio.cpp TTS engine/session for every built-in local model.

All engines (Kokoro, Supertonic, Pocket TTS, KittenTTS, Chatterbox, Qwen3-TTS,
VoxCPM 2, Audio8, Dot.TTS, IndexTTS, Breeze-TTS-2, OmniVoice, CosyVoice 3 and
MOSS-TTS-Nano) run through the same manager and sidecar server. Requests are
built from the declarative GGUF registry capabilities; voice blending uses the
native ``voiceA(w1)+voiceB(w2)`` expression format; word timestamps come from
the shared Qwen3 Forced Aligner with a graceful chunk-level fallback.
"""

from __future__ import annotations

import gc
import json
import logging
import os
import re
import sys
import tempfile
import threading
import wave
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from abogen.application.engines.audiocpp_manager import AudioCppEngineManager
from abogen.application.engines.audiocpp_server import (
    AudioCppModelLoadError,
    AudioCppOutOfMemoryError,
    AudioCppRequestCancelled,
    AudioCppRequestTimeout,
    AudioCppServerBusyError,
    AudioCppServerCrashed,
    AudioCppServerError,
    AudioCppTaskResult,
    AudioCppUnsupportedModelError,
    decode_wav_pcm,
    wav_info,
)
from abogen.application.engines.forced_alignment import (
    AlignerNotInstalledError,
    ForcedAlignmentCoordinator,
    fallback_chunk_tokens,
    phoneme_words_to_tokens,
)
from abogen.domain import gguf_registry
from abogen.domain.audiocpp_specs import family_rule_for, map_family_language
from abogen.domain.audio_helpers import to_float32
from abogen.domain.engine_manifest import get_engine
from abogen.domain.japanese_g2p import (
    japanese_text_to_kokoro_phonemes,
    split_kokoro_phoneme_chunks,
)
from abogen.domain.model_config_schema import option_map
from abogen.domain.enums import Language
from abogen.domain.voice_direction import normalize_voice_directions
from abogen.domain.voice_mixer import (
    canonical_kokoro_language,
    coerce_legacy_mix_expression,
    expression_language,
    serialize_mix_expression,
    validate_first_voice_language,
)
from abogen.tts_plugin.capabilities import BatchSynthesizer, StreamingSynthesizer
from abogen.tts_plugin.engine import Engine, EngineSession
from abogen.tts_plugin.errors import (
    CancelledError,
    EngineError,
    InvalidInputError,
    ModelLoadError,
    ModelNotFoundError,
    OutOfMemoryError,
)
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.utils import encode_wav_and_segment
from abogen.tts_plugin.speed import SpeedRange, apply_tempo, split_speed
from abogen.tts_plugin.types import (
    AudioFormat,
    AudioSegment,
    Duration,
    SynthesisRequest,
    SynthesizedAudio,
    TokenTiming,
)

_log = logging.getLogger("abogen.audiocpp.engine")

def _model_spec_for_family(family: str) -> Optional[Any]:
    try:
        from abogen.application.engines.audiocpp_specs import (
            get_audiocpp_spec_provider,
        )

        return get_audiocpp_spec_provider().get_spec(family)
    except Exception:
        return None


def _allowed_request_options(family: str) -> set[str]:
    """Return request option names declared by the resolved audio.cpp spec."""
    spec = _model_spec_for_family(family)
    if spec is not None:
        return set(spec.request_option_names())
    return set()


def _native_speed_range(family: str) -> Optional[SpeedRange]:
    """Return the model-declared native speed range from the JSON spec."""
    spec = _model_spec_for_family(family)
    if spec is None or spec.request_option("speed") is None:
        return None
    option = spec.request_option("speed") or {}
    try:
        low = float(option.get("min", 0.5))
        high = float(option.get("max", 2.0))
    except (TypeError, ValueError):
        low, high = 0.5, 2.0
    if low <= 0 or high <= low:
        low, high = 0.5, 2.0
    return (low, high)


def _direction_payload_key(spec: gguf_registry.GgufModelSpec) -> Optional[str]:
    """Return the exact request wire key for a free-form direction."""
    allowed = _allowed_request_options(spec.family)
    if spec.family == "index_tts2":
        # IndexTTS 2.5 uses options.emotion_text + options.use_emotion_text.
        return None
    for key in ("instruct", "instruction", "emotion", "emotion_text"):
        if key in allowed:
            return key
    return None


#: Families whose design path is selected by an explicit request template
#: rather than by the loaded task, so the model actually uses its voice
#: design weights and template formatting.
_DESIGN_TEMPLATE_FAMILIES: Dict[str, str] = {
    "firered_audio": "voice_design",
    "fireredtts3": "voice_design",
    "ming3_tts": "voice_design",
}


def _requires_reference_text(spec: gguf_registry.GgufModelSpec) -> bool:
    spec_obj = _model_spec_for_family(spec.family)
    rule = family_rule_for(spec.family, spec_obj)
    if rule.ref_text == "required" and not rule.ref_fallback_options:
        return True
    for key in ("reference_text", "prompt_text"):
        option = spec_obj.request_option(key) if spec_obj is not None else None
        if option is not None and bool(option.get("required")) and not rule.ref_fallback_options:
            return True
    return False


_RUNAWAY_AR_MARKERS: Tuple[str, ...] = (
    "reached max_tokens",
    "failed to select a codebook token",
)
_REF_CACHE_LOCK = threading.RLock()
_REF_CACHE: Dict[Tuple[str, int, int, float, float], Path] = {}


def _split_chunk_halves(text: str) -> Optional[List[str]]:
    """Split a chunk near its midpoint on a natural boundary for runaway AR recovery."""
    if len(text.split()) < 4:
        return None
    middle = len(text) / 2.0
    for pattern, band in ((r"[.!?…;:]+\s+", True), (r"[,—–]+\s+", True), (r"\s+", False)):
        cuts = [m.end() for m in re.finditer(pattern, text) if m.start() > 0 and m.end() < len(text)]
        if band:
            cuts = [cut for cut in cuts if len(text) / 4 <= cut <= len(text) * 3 / 4]
        if cuts:
            cut = min(cuts, key=lambda c: abs(c - middle))
            left, right = text[:cut].strip(), text[cut:].strip()
            if left and right:
                return [left, right]
    return None


def _trim_reference_wav_to_pause(
    src_wav: Path,
    dst_wav: Path,
    *,
    min_seconds: float = 3.2,
    max_seconds: float = 10.0,
) -> float:
    """Trim a long mono PCM16 WAV from first voiced frame to latest pause in [min, max]."""
    import array
    import math

    with wave.open(str(src_wav), "rb") as handle:
        sr = int(handle.getframerate() or 24000)
        channels = max(1, int(handle.getnchannels() or 1))
        width = int(handle.getsampwidth() or 2)
        frames = handle.readframes(handle.getnframes())
    if width != 2 or channels != 1 or not frames:
        return _audio_duration_seconds(src_wav)
    pcm = array.array("h")
    pcm.frombytes(frames)
    if sys.byteorder == "big":
        pcm.byteswap()
    win = max(1, sr // 100)
    db: List[float] = []
    for idx in range(0, len(pcm) - win + 1, win):
        chunk = pcm[idx : idx + win]
        energy = sum(s * s for s in chunk) / float(win)
        db.append(10.0 * math.log10(max(energy, 1e-3) / 1073741824.0))
    if not db:
        return _audio_duration_seconds(src_wav)
    peak = max(db)
    voiced = [i for i, d in enumerate(db) if d > peak - 35.0]
    if not voiced:
        return _audio_duration_seconds(src_wav)
    first = max(0, voiced[0] - 5)
    last = min(len(db), voiced[-1] + 5)
    lo = first + int(max(0.5, min_seconds) * 100)
    hi = min(len(db), first + int(max(min_seconds + 0.5, max_seconds) * 100))
    if last <= hi or lo >= hi:
        end = min(last, hi)
    else:
        floor = min(db[lo:hi])
        end = max(i for i in range(lo, hi) if db[i] <= floor + 6.0)
    clip = pcm[first * win : end * win]
    if not clip:
        return _audio_duration_seconds(src_wav)
    fade = min(len(clip), win)
    for i in range(fade):
        clip[len(clip) - fade + i] = int(clip[len(clip) - fade + i] * (fade - 1 - i) / fade)
    if sys.byteorder == "big":
        clip.byteswap()
    with wave.open(str(dst_wav), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sr)
        handle.writeframes(clip.tobytes())
    return len(clip) / float(sr)


def _normalize_language_value(language: Any) -> str:
    if isinstance(language, Language):
        return language.value
    return str(language or "").strip() or "en-US"


def _provider_languages(spec: gguf_registry.GgufModelSpec) -> set[str]:
    values: set[str] = set()
    for item in spec.languages:
        low = str(item or "").strip().lower()
        if low:
            values.add(low)
            values.add(low.split("-", 1)[0])
    return values


def audiocpp_language_for(
    family: str,
    language: Any,
    spec: Optional[gguf_registry.GgufModelSpec] = None,
) -> str:
    """Map an Abogen language value to the audio.cpp family's code."""
    raw = _normalize_language_value(language)
    if raw.strip().lower() in {"na", "auto", "multilingual"}:
        return ""
    if family == "kokoro_tts":
        return canonical_kokoro_language(language)
    if family == "omnivoice":
        from abogen.domain.languages import resolve_omnivoice_language

        return resolve_omnivoice_language(raw)
    spec_obj = _model_spec_for_family(family)
    mapped = map_family_language(family, raw, spec_obj)
    if not mapped:
        return ""
    base = raw.lower().replace("_", "-").split("-", 1)[0]
    if family in {
        "supertonic",
        "qwen3_tts",
        "kitten_tts",
        "chatterbox",
        "chatterbox_turbo",
        "chotu_tts",
        "voxcpm2",
        "audio8_tts",
        "dots_tts",
        "index_tts2",
        "irodori_tts_v5",
        "omnivoice",
        "cosyvoice3",
        "moss_tts_nano",
        "pocket_tts",
    }:
        if spec is not None:
            languages = _provider_languages(spec)
            if (
                languages
                and base not in languages
                and raw.lower() not in languages
                and mapped.lower() not in languages
            ):
                if "600+ languages" in str(spec.languages) or family == "omnivoice":
                    return mapped
                return ""
    return mapped


def _sanitize_saved_params(params: Any) -> Dict[str, Any]:
    if not isinstance(params, Mapping):
        return {}
    blocked = {
        "clone_audio_path",
        "clone_transcript",
        "model_path",
        "model_dir",
        "weights_path",
        "reference_audio_path",
        "ref_audio",
        "audio_path",
        "anchor_audio_path",
        "voice_path",
        "design_path",
        "config_path",
    }
    result: Dict[str, Any] = {}
    for key, value in params.items():
        lowered = str(key or "").strip().lower()
        if not lowered or lowered in blocked:
            continue
        if lowered.endswith(("_path", "_dir", "_file", "_directory")):
            continue
        result[str(key)] = value
    return result


def _audio_duration_seconds(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as handle:
            rate = int(handle.getframerate() or 0)
            frames = int(handle.getnframes() or 0)
        if rate > 0:
            return frames / float(rate)
    except Exception:
        pass
    try:
        import soundfile as sf

        info = sf.info(str(path))
        if info.samplerate:
            return float(info.frames) / float(info.samplerate)
    except Exception:
        pass
    return 0.0


def _prepare_reference_audio(
    path: Path,
    *,
    temp_dir: Optional[Path] = None,
    min_seconds: float = 0.5,
    max_seconds: float = 60.0,
    trim_min_seconds: float = 3.2,
    trim_max_seconds: float = 10.0,
) -> Tuple[Path, float, Optional[Path]]:
    """Validate, convert, and trim a reference clip to a local WAV for audio.cpp.

    Clips longer than ``trim_max_seconds`` are trimmed at the latest quiet pause
    between ``trim_min_seconds`` and ``trim_max_seconds`` and cached by file
    signature so long recordings never cut mid-word or blow up cloning VRAM.
    Returns ``(wav_path, duration_seconds, temp_dir_to_clean)``.
    """
    global _REF_CACHE_DIR
    source = Path(path).expanduser()
    if not source.is_file():
        raise ModelNotFoundError(f"Reference audio was not found: {source.name}")
    try:
        stat = source.stat()
        cache_key = (
            str(source.resolve()),
            int(stat.st_size),
            int(stat.st_mtime_ns),
            round(float(trim_min_seconds), 2),
            round(float(trim_max_seconds), 2),
        )
    except OSError:
        cache_key = None
    if cache_key is not None:
        with _REF_CACHE_LOCK:
            cached_path = _REF_CACHE.get(cache_key)
            if cached_path is not None and cached_path.is_file():
                cached_dur = _audio_duration_seconds(cached_path)
                if cached_dur >= min_seconds:
                    return cached_path, cached_dur, None
                _REF_CACHE.pop(cache_key, None)

    cleanup_dir: Optional[Path] = None
    wav_path = source
    needs_convert = source.suffix.lower() != ".wav" or _audio_duration_seconds(source) <= 0
    raw_duration = 0.0 if needs_convert else _audio_duration_seconds(source)
    needs_trim = raw_duration > max(trim_max_seconds + 0.5, max_seconds)
    if needs_convert or needs_trim:
        if cache_key is not None and temp_dir is None:
            from abogen.application.cache_temp_service import get_cache_temp_service

            root = get_cache_temp_service().ref_audio_cache_dir()
        else:
            root = temp_dir or Path(tempfile.mkdtemp(prefix="abogen-ref-"))
            if temp_dir is None:
                cleanup_dir = root
            else:
                root.mkdir(parents=True, exist_ok=True)
        key_hash = abs(hash(cache_key or str(source))) % 10_000_000
        target = root / f"reference-{key_hash}.wav"
        try:
            from abogen.domain.audio_decode import decode_audio_to_mono
            from abogen.domain.path_utils import atomic_write_bytes
            from abogen.application.memory_audio import encode_pcm_to_wav_bytes

            samples = decode_audio_to_mono(source, 24000, ffmpeg_fallback=True)
            atomic_write_bytes(target, encode_pcm_to_wav_bytes(samples, 24000), mode=0o600)
            wav_path = target
            raw_duration = _audio_duration_seconds(wav_path)
            if raw_duration > max(trim_max_seconds + 0.5, 10.5) and raw_duration > max_seconds:
                trimmed = root / f"reference-{key_hash}-trim.wav"
                _trim_reference_wav_to_pause(
                    wav_path,
                    trimmed,
                    min_seconds=trim_min_seconds,
                    max_seconds=min(trim_max_seconds, max_seconds),
                )
                if trimmed.is_file() and _audio_duration_seconds(trimmed) >= min_seconds:
                    wav_path = trimmed
            if cache_key is not None and temp_dir is None:
                from abogen.application.cache_temp_service import get_cache_temp_service

                get_cache_temp_service().enforce_ref_audio_budget()
        except Exception as exc:
            if cleanup_dir is not None:
                import shutil

                shutil.rmtree(cleanup_dir, ignore_errors=True)
            raise InvalidInputError(
                f"Could not convert reference audio {source.name} to WAV: {exc}"
            ) from exc
    duration = _audio_duration_seconds(wav_path)
    if duration <= 0:
        if cleanup_dir is not None:
            import shutil

            shutil.rmtree(cleanup_dir, ignore_errors=True)
        raise InvalidInputError(
            f"Reference audio {source.name} could not be read as audio."
        )
    if duration < min_seconds:
        if cleanup_dir is not None:
            import shutil

            shutil.rmtree(cleanup_dir, ignore_errors=True)
        raise InvalidInputError(
            f"Reference audio {source.name} is too short ({duration:.2f}s). "
            f"Use a clip at least {min_seconds:.1f} seconds long."
        )
    if duration > max_seconds:
        if cleanup_dir is not None:
            import shutil

            shutil.rmtree(cleanup_dir, ignore_errors=True)
        raise InvalidInputError(
            f"Reference audio {source.name} is too long ({duration:.2f}s). "
            f"Use a clip up to {max_seconds:.0f} seconds long."
        )
    if cache_key is not None and cleanup_dir is None and wav_path != source:
        with _REF_CACHE_LOCK:
            _REF_CACHE[cache_key] = wav_path
    return wav_path, duration, cleanup_dir


def _detect_transcript_best_effort(plugin_id: str, wav_path: Path) -> str:
    try:
        from abogen.application.whisper_transcribe import transcribe_audio_file

        result = transcribe_audio_file(wav_path)
        return str((result or {}).get("text") or "").strip()
    except Exception:
        return ""


def _scale_timed_words(
    words: Sequence[Mapping[str, Any]],
    tempo_scale: float,
) -> List[Dict[str, Any]]:
    """Scale Kokoro phoneme timestamps after residual tempo changes duration."""
    scale = float(tempo_scale or 1.0)
    scaled: List[Dict[str, Any]] = []
    for item in words or ():
        if not isinstance(item, Mapping):
            continue
        entry = dict(item)
        if abs(scale - 1.0) >= 1e-6:
            if entry.get("start") is not None:
                try:
                    entry["start"] = float(entry["start"]) * scale
                except (TypeError, ValueError):
                    pass
            if entry.get("end") is not None:
                try:
                    entry["end"] = float(entry["end"]) * scale
                except (TypeError, ValueError):
                    pass
            if entry.get("start_sample") is not None:
                try:
                    entry["start_sample"] = float(entry["start_sample"]) * scale
                except (TypeError, ValueError):
                    pass
            if entry.get("end_sample") is not None:
                try:
                    entry["end_sample"] = float(entry["end_sample"]) * scale
                except (TypeError, ValueError):
                    pass
        scaled.append(entry)
    return scaled


def _build_token_timings(tokens: Sequence[Mapping[str, Any]]) -> Tuple[TokenTiming, ...]:
    result: List[TokenTiming] = []
    for token in tokens:
        text = str(token.get("text") or token.get("word") or "")
        if not text:
            continue
        start = float(token.get("start") or 0.0)
        end = max(start, float(token.get("end") or start))
        result.append(
            TokenTiming(
                text=text,
                whitespace=str(token.get("whitespace") or ""),
                start=start,
                end=end,
            )
        )
    return tuple(result)


class AudioCppSession(EngineSession, BatchSynthesizer, StreamingSynthesizer):
    """One session of the unified audio.cpp engine."""

    def __init__(self, engine: "AudioCppEngine") -> None:
        self._engine = engine
        self._disposed = False
        self._cancel_event = threading.Event()
        self._active_requests: List[Any] = []

    def cancel(self) -> None:
        if self._disposed:
            raise EngineError("Session disposed")
        self._cancel_event.set()
        for event in self._active_requests:
            try:
                event.set()
            except Exception:
                pass

    # -- helpers --------------------------------------------------------

    def _merge_parameters(self, request: SynthesisRequest) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        req_params = (
            request.parameters.values
            if hasattr(request.parameters, "values")
            else (request.parameters or {})
        )
        req_params = dict(req_params)
        merged: Dict[str, Any] = {}
        saved_directions: Dict[str, Dict[str, str]] = {}
        try:
            from abogen.domain.model_config_schema import (
                config_schema,
                filter_config_values,
                is_host_managed_option_key,
                model_config_for,
            )
            from abogen.utils import load_config

            saved_cfg = load_config() or {}
            spec = getattr(self._engine, "spec", None)
            saved = model_config_for(
                saved_cfg.get("model_configs"),
                variant_id=str(getattr(spec, "id", "") or ""),
                engine_id=self._engine.plugin_id,
                family=str(getattr(spec, "family", "") or ""),
            )
            saved_request = saved.get("request_options")
            if isinstance(saved_request, Mapping):
                schema = getattr(self._engine, "model_schema", None)
                if isinstance(schema, Mapping):
                    saved_request = filter_config_values(
                        config_schema(schema), "request", saved_request
                    )
                else:
                    saved_request = {
                        key: value
                        for key, value in saved_request.items()
                        if not is_host_managed_option_key(str(key), "request")
                    }
                merged.update(_sanitize_saved_params(saved_request))
            saved_directions = normalize_voice_directions(saved_cfg.get("voice_directions"))
        except Exception:
            pass
        merged.update(req_params)
        for key in ("clone_audio_path", "clone_transcript"):
            merged.pop(key, None)
        return merged, req_params | {"_saved_directions": saved_directions}

    def _resolve_voice_inputs(
        self,
        raw_voice: str,
        req_params: Mapping[str, Any],
        merged: Dict[str, Any],
    ) -> Dict[str, Any]:
        clone_wav: Optional[Path] = None
        clone_transcript = ""
        clone_instruct = ""
        design_instruct = ""
        design_seed: Optional[int] = None
        design_is_draft = False
        raw_lower = raw_voice.lower()

        explicit_clone = str(req_params.get("clone_audio_path") or "").strip()
        explicit_design = str(req_params.get("design") or "").strip()
        if explicit_clone:
            clone_wav = Path(explicit_clone).expanduser()
            clone_transcript = str(req_params.get("clone_transcript") or "")
        elif raw_lower.startswith("clone:"):
            from abogen.domain.cloned_voices import get_cloned_voice

            resolved = get_cloned_voice(raw_voice)
            if resolved is None:
                raise ModelNotFoundError(f"Cloned reference voice not found: {raw_voice}")
            record, clone_wav = resolved
            clone_transcript = str(record.transcript or "")
            clone_instruct = str(record.instruct or "").strip()
            if not clone_transcript.strip():
                detected = _detect_transcript_best_effort(self._engine.plugin_id, clone_wav)
                if detected:
                    clone_transcript = detected
                    try:
                        from abogen.domain.cloned_voices import update_cloned_voice

                        update_cloned_voice(record.id, transcript=detected)
                    except Exception:
                        pass
        elif raw_lower in {"design:__draft__", "design:__preload__"} or explicit_design:
            design_is_draft = True
            design_instruct = (
                str(req_params.get("instruct") or "").strip()
                or (explicit_design if explicit_design not in {"", "1"} else "")
            )
        elif raw_lower.startswith("design:"):
            from abogen.domain.designed_voices import resolve_designed_voice_generation

            generation = resolve_designed_voice_generation(raw_voice)
            if generation is None:
                raise ModelNotFoundError(f"Designed voice not found: {raw_voice}")
            design_seed = generation.get("seed")
            anchor_path = str(generation.get("anchor_audio_path") or "").strip()
            if anchor_path:
                candidate = Path(anchor_path).expanduser()
                if candidate.is_file():
                    clone_wav = candidate
                    clone_transcript = str(generation.get("anchor_transcript") or "")
            if clone_wav is None:
                design_instruct = str(generation.get("instruct") or "").strip()

        explicit_instruct = str(
            req_params.get("instruct") or req_params.get("instruction") or ""
        ).strip()
        if (
            not clone_wav
            and not design_instruct
            and not raw_lower.startswith(("clone:", "design:"))
            and not explicit_instruct
        ):
            saved_directions = req_params.get("_saved_directions") or {}
            if isinstance(saved_directions, Mapping):
                preset_direction = (
                    saved_directions.get(self._engine.plugin_id, {}) or {}
                ).get(raw_voice.strip(), "")
                if preset_direction:
                    merged["instruct"] = preset_direction
        if clone_instruct and not explicit_instruct:
            merged["instruct"] = clone_instruct
        if design_instruct and not merged.get("instruct"):
            merged["instruct"] = design_instruct
        if design_seed is not None and req_params.get("seed") is None:
            merged["seed"] = design_seed
        return {
            "clone_wav": clone_wav,
            "clone_transcript": clone_transcript.strip(),
            "design_instruct": design_instruct.strip(),
            "design_is_draft": design_is_draft,
        }

    # -- request building ----------------------------------------------

    def _options_payload(
        self,
        spec: gguf_registry.GgufModelSpec,
        merged: Mapping[str, Any],
        *,
        native_speed: float,
        include_speed: bool,
    ) -> Dict[str, Any]:
        allowed = _allowed_request_options(spec.family)
        options: Dict[str, Any] = {}
        for key, value in dict(spec.default_request_options).items():
            if key in allowed and value is not None:
                options[key] = value
        if include_speed and abs(native_speed - 1.0) >= 0.005 and "speed" in allowed:
            options["speed"] = float(native_speed)

        # Parameter aliases used by older callers. A canonical value already
        # present in model_configs or the request always takes precedence.
        translated: Dict[str, Any] = {}
        if "num_inference_steps" not in merged:
            for alias in (
                "supertonic_total_steps",
                "total_steps",
                "num_step",
                "inference_timesteps",
                "num_steps",
            ):
                if alias in merged:
                    translated["num_inference_steps"] = merged[alias]
                    break
        if "guidance_scale" not in merged:
            for alias in ("cfg_value", "cfg_weight"):
                if alias in merged:
                    translated["guidance_scale"] = merged[alias]
                    break
        if "shift" not in merged and "t_shift" in merged:
            translated["shift"] = merged["t_shift"]
        if "emotion_text" not in merged and "emo_text" in merged:
            translated["emotion_text"] = merged["emo_text"]
        if "use_emotion_text" not in merged and "use_emo_text" in merged:
            translated["use_emotion_text"] = merged["use_emo_text"]
        if "emotion_alpha" not in merged:
            if "emo_alpha" in merged:
                translated["emotion_alpha"] = merged["emo_alpha"]
            elif "emotion_strength" in merged:
                translated["emotion_alpha"] = merged["emotion_strength"]
        if "emotion_vector" not in merged and "emo_vector" in merged:
            translated["emotion_vector"] = merged["emo_vector"]
        # Copy translated aliases first, then explicit/saved parameters so
        # user settings and per-request overrides ALWAYS beat spec defaults.
        for key, value in translated.items():
            if key in allowed and value is not None:
                options[key] = value
        for key, value in merged.items():
            if value is None or key in {"_saved_directions"}:
                continue
            if key in allowed:
                options[key] = value
        descriptors = {}
        try:
            schema = getattr(self._engine, "model_schema", None)
            if schema:
                descriptors = option_map(schema, "request")
        except Exception:
            descriptors = {}
        # Serialize values according to the model JSON option types. List
        # options (Kokoro phonemes) stay lists, JSON options become strings.
        clean: Dict[str, Any] = {}
        for key, value in options.items():
            descriptor = descriptors.get(key) or {}
            raw_type = str(descriptor.get("raw_type") or "")
            normalized_type = str(descriptor.get("type") or "")
            if isinstance(value, (list, tuple)) and raw_type.endswith("_list"):
                clean[key] = [str(item) for item in value]
            elif isinstance(value, (Mapping, list, tuple)):
                clean[key] = json.dumps(value, ensure_ascii=False)
            elif isinstance(value, (str, int, float, bool)):
                clean[key] = value
            elif normalized_type == "json":
                clean[key] = str(value)
            else:
                clean[key] = str(value)
        return clean

    def _language_for_spec(
        self,
        spec: gguf_registry.GgufModelSpec,
        language: Any,
        voice_expression: str,
    ) -> str:
        if spec.family == "kokoro_tts":
            raw_lang = str(language or "").strip()
            if not raw_lang:
                inferred = expression_language(voice_expression)
                return inferred or "en-us"
            ok, message = validate_first_voice_language(
                voice_expression, raw_lang, allowed_voices=spec.voice_ids
            )
            if not ok:
                # Reorder was handled before this call; if the language still
                # cannot match this is a clear user error.
                raise InvalidInputError(message)
            return canonical_kokoro_language(raw_lang)
        return audiocpp_language_for(spec.family, language, spec)

    def _prepare_kokoro_voice(
        self,
        raw_voice: str,
        merged: Mapping[str, Any],
    ) -> Tuple[str, str]:
        spec = self._engine.spec
        allowed = spec.voice_ids or gguf_registry.KOKORO_VOICES
        voice_text = str(raw_voice or "").strip()
        if not voice_text or voice_text.lower() == "default" or voice_text == "__custom_mix":
            voice_text = allowed[0]
        try:
            if "+" not in voice_text and "(" not in voice_text and "*" not in voice_text and voice_text in allowed:
                expression = voice_text
            else:
                expression = serialize_mix_expression(
                    coerce_legacy_mix_expression(voice_text),
                    allowed_voices=allowed,
                )
        except ValueError as exc:
            raise InvalidInputError(str(exc)) from exc
        raw_language = str(merged.get("language") or "").strip()
        if raw_language:
            ok, message = validate_first_voice_language(
                expression, raw_language, allowed_voices=allowed
            )
            if not ok:
                raise InvalidInputError(message)
            return expression, canonical_kokoro_language(raw_language)
        return expression, expression_language(expression) or "en-us"

    @staticmethod
    def _split_text_chunks(text: str, split_pattern: Any) -> List[str]:
        cleaned = str(text or "").strip()
        if not cleaned:
            return []
        pattern = str(split_pattern or "")
        if not pattern:
            return [cleaned]
        try:
            parts = [
                part.strip()
                for part in re.split(pattern, cleaned)
                if part and part.strip()
            ]
        except re.error:
            parts = [part.strip() for part in cleaned.splitlines() if part.strip()]
        return parts or [cleaned]

    def _run_chunk_with_recovery(
        self,
        *,
        spec: gguf_registry.GgufModelSpec,
        rule: Any,
        chunk_text: str,
        payload: Dict[str, Any],
        client: Any,
        model_id: str,
        active_spec: Any,
        use_stream: bool,
        design_instruct: str,
        instruct: str,
        clone_wav: Optional[Path],
        japanese_fallback: bool,
        request_cancel: Any,
        on_pcm_chunk: Optional[Callable[[bytes], None]] = None,
    ) -> Tuple[Any, str, Any, np.ndarray, int, int, List[Dict[str, Any]], float, bool]:
        """Synthesize one text chunk with OOM mem_saver retry and runaway AR splitting."""
        low_mem_retried = False
        pending: List[Tuple[str, int]] = [(chunk_text, 0)]
        pcm_parts: List[np.ndarray] = []
        collected_words: List[Dict[str, Any]] = []
        out_rate = 0
        out_observed_rate = 0
        sampled = (
            "seed" not in payload
            and not (isinstance(payload.get("options"), Mapping) and "seed" in payload["options"])
        )
        max_ar_tries = 3 if sampled else 1
        while pending:
            piece_text, splits = pending.pop(0)
            piece_payload = dict(payload)
            if isinstance(payload.get("options"), Mapping):
                piece_payload["options"] = dict(payload["options"])
            wire_text = piece_text
            if spec.family == "voxcpm2" and (design_instruct or instruct):
                tag = (design_instruct or instruct).strip()
                if tag:
                    wire_text = f"({tag}){piece_text}"
            elif rule.speaker_label_prefix and not piece_text.lstrip().startswith("Speaker "):
                wire_text = f"{rule.speaker_label_prefix}{' '.join(piece_text.split())}"
            piece_payload["text"] = wire_text

            if japanese_fallback and not (
                isinstance(piece_payload.get("options"), Mapping)
                and piece_payload["options"].get("phonemes")
            ):
                phonemes_text = japanese_text_to_kokoro_phonemes(piece_text)
                phoneme_chunks = split_kokoro_phoneme_chunks(
                    phonemes_text, max_symbols=510
                )
                if phoneme_chunks:
                    chunk_options = dict(piece_payload.get("options") or {})
                    chunk_options["phonemes"] = phoneme_chunks
                    piece_payload["options"] = chunk_options

            piece_samples: Optional[np.ndarray] = None
            piece_rate = 0
            piece_words: List[Dict[str, Any]] = []
            piece_stream_ok = False
            split_needed = False

            for ar_try in range(1, max_ar_tries + 1):
                if request_cancel.is_set() or self._cancel_event.is_set():
                    raise CancelledError("Synthesis cancelled")
                try:
                    if use_stream and active_spec.supports_streaming:
                        try:
                            stream_audio: List[bytes] = []
                            stream_event_words: List[Dict[str, Any]] = []
                            stream_final_words: List[Dict[str, Any]] = []
                            for event in client.stream_task(
                                model_id,
                                piece_payload,
                                cancel_event=request_cancel,
                            ):
                                if request_cancel.is_set() or self._cancel_event.is_set():
                                    raise AudioCppRequestCancelled("Synthesis cancelled")
                                if event.words:
                                    stream_event_words = [
                                        dict(item)
                                        for item in event.words
                                        if isinstance(item, Mapping)
                                    ]
                                if isinstance(event.result, Mapping):
                                    raw_result_words = event.result.get("words")
                                    if isinstance(raw_result_words, list) and raw_result_words:
                                        stream_final_words = [
                                            dict(item)
                                            for item in raw_result_words
                                            if isinstance(item, Mapping)
                                        ]
                                if event.audio:
                                    stream_audio.append(event.audio)
                                    if on_pcm_chunk is not None:
                                        try:
                                            ev_pcm, _ev_rate = decode_wav_pcm(event.audio)
                                            if ev_pcm.size:
                                                on_pcm_chunk(to_float32(ev_pcm).reshape(-1).astype("<f4", copy=False).tobytes())
                                        except Exception:
                                            pass
                            if stream_audio:
                                for wav_chunk in stream_audio:
                                    pcm_chunk, rate_chunk = decode_wav_pcm(wav_chunk)
                                    if not rate_chunk:
                                        rate_chunk = spec.sample_rate or 24000
                                    if not piece_rate:
                                        piece_rate = rate_chunk
                                    if rate_chunk != piece_rate:
                                        from abogen.domain.audio_buffer import resample_audio_array

                                        pcm_chunk = resample_audio_array(
                                            pcm_chunk, rate_chunk, piece_rate
                                        )
                                    if piece_samples is None:
                                        piece_samples = pcm_chunk
                                    else:
                                        piece_samples = np.concatenate([piece_samples, pcm_chunk])
                                piece_stream_ok = True
                                piece_words = stream_final_words or stream_event_words
                            else:
                                raise AudioCppServerError("Streaming returned no audio.")
                        except AudioCppRequestCancelled:
                            raise
                        except AudioCppOutOfMemoryError:
                            raise
                        except AudioCppServerError as exc:
                            if on_pcm_chunk is not None and stream_audio:
                                raise
                            _log.warning(
                                "Streaming synthesis failed; retrying offline: %s", exc
                            )
                            client, model_id, _path, active_spec = (
                                self._engine.manager.prepare_model(
                                    variant_id=spec.id,
                                    engine_id=self._engine.plugin_id,
                                    path=self._engine.model_path,
                                    cancel_event=request_cancel,
                                    mode="offline",
                                    device=self._engine.device,
                                    low_memory=low_mem_retried,
                                )
                            )
                            use_stream = False

                    if not piece_stream_ok:
                        task_result: AudioCppTaskResult = client.run_task(
                            model_id,
                            piece_payload,
                            cancel_event=request_cancel,
                        )
                        pcm, _rate = decode_wav_pcm(task_result.audio)
                        header_rate, _channels, _duration = wav_info(task_result.audio)
                        piece_rate = (
                            header_rate
                            or task_result.sample_rate
                            or spec.sample_rate
                            or 24000
                        )
                        piece_samples = pcm
                        piece_words = [
                            dict(item)
                            for item in (task_result.words or [])
                            if isinstance(item, Mapping)
                        ]
                        if on_pcm_chunk is not None and piece_samples.size:
                            on_pcm_chunk(to_float32(piece_samples).reshape(-1).astype("<f4", copy=False).tobytes())
                    break
                except AudioCppOutOfMemoryError:
                    if not low_mem_retried and rule.low_memory_session_options:
                        low_mem_retried = True
                        _log.warning(
                            "%s ran out of memory; retrying once with low-memory mode.",
                            spec.id,
                        )
                        client, model_id, _path, active_spec = (
                            self._engine.manager.prepare_model(
                                variant_id=spec.id,
                                engine_id=self._engine.plugin_id,
                                path=self._engine.model_path,
                                cancel_event=request_cancel,
                                mode="streaming" if use_stream else "offline",
                                device=self._engine.device,
                                low_memory=True,
                            )
                        )
                        continue
                    raise
                except AudioCppServerError as exc:
                    err_lower = str(exc).lower()
                    is_runaway = any(mark in err_lower for mark in _RUNAWAY_AR_MARKERS)
                    if not is_runaway:
                        raise
                    if ar_try < max_ar_tries:
                        _log.warning(
                            "%s sampling went astray (%d/%d), retrying with a fresh seed: %s",
                            spec.family,
                            ar_try,
                            max_ar_tries,
                            str(exc)[:120],
                        )
                        continue
                    halves = _split_chunk_halves(piece_text) if splits < 2 else None
                    if halves:
                        _log.warning(
                            "%s did not reach end of speech; splitting chunk into %d halves.",
                            spec.family,
                            len(halves),
                        )
                        pending[0:0] = [(half, splits + 1) for half in halves]
                        split_needed = True
                        break
                    raise

            if split_needed:
                continue
            if piece_samples is None or piece_samples.size == 0:
                raise EngineError("The audio.cpp server returned empty audio.")
            if not piece_rate:
                piece_rate = int(spec.sample_rate or 24000)
            arr = to_float32(piece_samples).reshape(-1)
            if not out_rate:
                out_rate = piece_rate
                out_observed_rate = piece_rate
            elif piece_rate != out_rate:
                from abogen.domain.audio_buffer import resample_audio_array

                arr = resample_audio_array(arr, piece_rate, out_rate)
            pcm_parts.append(arr)
            if len(pcm_parts) == 1:
                collected_words.extend(piece_words)
            else:
                collected_words = []  # multi-half split falls back cleanly

        merged_samples = pcm_parts[0] if len(pcm_parts) == 1 else np.concatenate(pcm_parts)
        return (
            client,
            model_id,
            active_spec,
            merged_samples,
            out_rate,
            out_observed_rate or out_rate,
            collected_words,
            1.0,
            use_stream,
        )

    def _synthesize_request(
        self,
        request: SynthesisRequest,
        *,
        stream: bool = False,
        on_pcm_chunk: Optional[Callable[[bytes], None]] = None,
    ) -> SynthesizedAudio:
        if self._disposed or self._engine._disposed:
            raise EngineError("Session or engine has been disposed")
        text = str(request.text or "").strip()
        if not text:
            raise EngineError("Synthesis text must not be empty")
        if self._cancel_event.is_set():
            raise CancelledError("Synthesis cancelled")

        spec = self._engine.spec
        merged, req_context = self._merge_parameters(request)
        raw_voice = str(
            request.voice.key
            if hasattr(request.voice, "key")
            else request.voice
            or self._engine.default_voice
        )
        # Resolve profile:<name> if a direct caller bypassed the UI resolver.
        if raw_voice.lower().startswith(("profile:", "speaker:")):
            try:
                from abogen.domain.voice_resolution import resolve_profile_voice

                formula, language = resolve_profile_voice(raw_voice.split(":", 1)[1])
                if formula:
                    raw_voice = formula
                if language and not merged.get("language"):
                    merged["language"] = language
            except Exception:
                pass
        voice_inputs = self._resolve_voice_inputs(raw_voice, req_context, merged)
        clone_wav: Optional[Path] = voice_inputs["clone_wav"]
        clone_transcript = str(voice_inputs["clone_transcript"] or "")
        design_instruct = str(voice_inputs["design_instruct"] or "")
        design_is_draft = bool(voice_inputs["design_is_draft"])
        instruct = str(
            merged.get("instruct")
            or merged.get("emo_text")
            or merged.get("emotion_text")
            or ""
        ).strip()
        from abogen.domain.designed_voices import (
            normalize_design_instruct,
            normalize_runtime_instruct,
        )

        if design_instruct:
            # Normalize every design description for the family that consumes
            # it (Maya1/VoxCPM2 embed it in delimiters; free-form templates
            # still lose pasted wrappers, newlines and control markers).
            design_instruct = normalize_design_instruct(
                spec.family or self._engine.plugin_id, design_instruct
            )
        if instruct:
            # Preset/cloned directions and saved voice instructions follow the
            # same delimiter-safe rules without altering exact enum values.
            instruct = normalize_runtime_instruct(
                spec.family or self._engine.plugin_id, instruct
            )

        # Capability checks against the selected GGUF variant.
        if clone_wav is not None and not spec.supports_cloning:
            raise InvalidInputError(
                f"{spec.name} does not support voice cloning. Choose a cloning-capable "
                "variant from Models, or use a preset voice."
            )
        if design_instruct and not clone_wav and not spec.supports_voice_design:
            # Some families take an instruct direction without separate design
            # weights; the JSON schema declares the exact direction option.
            if _direction_payload_key(spec) is None:
                raise InvalidInputError(
                    f"{spec.name} does not support voice design. Choose a design-capable "
                    "variant from Models."
                )

        # Validate reference audio and transcript requirements.
        temp_ref_dir: Optional[Path] = None
        voice_ref_path: Optional[Path] = None
        coordinator: Optional[ForcedAlignmentCoordinator] = None
        try:
            family_spec = _model_spec_for_family(spec.family)
            rule = family_rule_for(spec.family, family_spec)
            allowed_options = _allowed_request_options(spec.family)
            if clone_wav is not None:
                if not clone_wav.is_file():
                    raise ModelNotFoundError(
                        f"Reference audio file was not found: {clone_wav}"
                    )
                voice_ref_path, _duration, temp_ref_dir = _prepare_reference_audio(
                    clone_wav,
                    trim_min_seconds=rule.ref_min_seconds,
                    trim_max_seconds=rule.ref_max_seconds,
                )
                requires_transcript = bool(
                    (spec.requires_ref_transcript and not rule.ref_fallback_options)
                    or _requires_reference_text(spec)
                )
                if requires_transcript and not clone_transcript:
                    raise InvalidInputError(
                        f"{spec.name} needs the exact transcript of the reference "
                        "audio. Add the transcript in the voice cloner and try again."
                    )

            language_value = merged.get("language") or self._engine.default_language
            kokoro_expression = ""
            if spec.family == "kokoro_tts" and clone_wav is None and not design_instruct:
                kokoro_expression, resolved_kokoro_language = self._prepare_kokoro_voice(
                    raw_voice, merged
                )
                language_value = merged.get("language") or resolved_kokoro_language
                language = resolved_kokoro_language
            else:
                language = self._language_for_spec(
                    spec, language_value, kokoro_expression
                )
            if spec.family == "kokoro_tts" and not language:
                language = expression_language(kokoro_expression) or "en-us"

            requested_speed = float(merged.get("speed", 1.0) or 1.0)
            native_range = _native_speed_range(spec.family)
            native_speed, residual_tempo = split_speed(requested_speed, native_range)
            include_native_speed = bool(native_range and abs(native_speed - 1.0) >= 0.005)

            align_requested = bool(
                merged.get("align_words")
                or merged.get("return_word_timings")
                or merged.get("word_timestamps")
                or (
                    spec.family == "kokoro_tts"
                    and bool(merged.get("return_timestamps"))
                )
            )
            options = self._options_payload(
                spec,
                merged,
                native_speed=native_speed,
                include_speed=include_native_speed,
            )
            if spec.family == "kokoro_tts" and align_requested:
                allowed_options = _allowed_request_options(spec.family)
                if not allowed_options or "return_timestamps" in allowed_options:
                    # Kokoro reports frame-accurate phoneme groups only when
                    # asked; written-word alignment is derived from them.
                    options["return_timestamps"] = True

            # Japanese Kokoro may need the client-side G2P supplied-phoneme
            # path when native libmecab or the multilingual UniDic GGUF is not
            # available. The manager reports the active backend clearly.
            japanese_fallback = False
            japanese_backend = ""
            if spec.family == "kokoro_tts" and str(language or "").strip().lower().startswith("ja"):
                status = None
                manager = getattr(self._engine, "manager", None)
                status_method = getattr(manager, "japanese_status", None)
                if callable(status_method):
                    try:
                        status = status_method(
                            model_path=getattr(self._engine, "model_path", None),
                            variant_id=spec.id,
                        )
                    except TypeError:
                        try:
                            status = status_method()
                        except Exception:
                            status = None
                    except Exception:
                        status = None
                if isinstance(status, Mapping):
                    japanese_backend = str(status.get("backend") or "")
                    japanese_fallback = japanese_backend == "client-phonemes-fallback"
                    if japanese_backend:
                        _log.info(
                            "Kokoro Japanese backend for %s: %s",
                            spec.id,
                            japanese_backend,
                        )
                if japanese_fallback:
                    explicit_phonemes = merged.get("phonemes") or options.get("phonemes")
                    if not explicit_phonemes and (
                        not _allowed_request_options(spec.family)
                        or "phonemes" not in _allowed_request_options(spec.family)
                    ):
                        # Older package contracts can still receive supplied
                        # phonemes; audio.cpp handles this compatibility.
                        japanese_fallback = True

            base_payload: Dict[str, Any] = {}
            if language:
                base_payload["language"] = language
                if rule.language_in_options:
                    options.setdefault("language", language)
            if merged.get("seed") is not None and spec.supports_seed and (
                not allowed_options or "seed" in allowed_options
            ):
                base_payload["seed"] = merged.get("seed")
            if spec.family == "index_tts2" and instruct:
                if "emotion_text" not in options and "emo_text" not in merged:
                    options["emotion_text"] = instruct
                options.setdefault("use_emotion_text", True)
            if design_instruct and clone_wav is None:
                design_template = _DESIGN_TEMPLATE_FAMILIES.get(spec.family)
                if design_template:
                    options["template_name"] = design_template
            if spec.family == "cosyvoice3" and instruct:
                # CosyVoice3 ignores its instruction unless the instruct
                # template is selected; keep an explicit user template if set.
                options.setdefault("template_name", "instruct")
            if options:
                base_payload["options"] = options

            # Voice selection / cloning / design fields.
            if clone_wav is not None and voice_ref_path is not None:
                base_payload["voice_ref"] = str(voice_ref_path)
                if spec.family == "voxcpm2":
                    # With a direction the wire text carries ({instruct});
                    # without a direction, transcript enables continuation cloning
                    # via options.ultimate_clone + options.prompt_text.
                    if clone_transcript and not instruct:
                        base_payload["reference_text"] = clone_transcript
                        options["ultimate_clone"] = True
                        options["prompt_text"] = clone_transcript
                elif clone_transcript:
                    base_payload["reference_text"] = clone_transcript
                elif rule.ref_fallback_options:
                    # Graceful audio-only cloning (e.g. qwen3_tts x_vector_only_mode,
                    # cosyvoice3 cross_lingual) instead of hallucinated ICL output.
                    for opt_key, opt_val in rule.ref_fallback_options.items():
                        options.setdefault(opt_key, opt_val)
                if instruct and rule.instruct_options:
                    for opt_key, opt_val in rule.instruct_options.items():
                        options[opt_key] = opt_val
                if spec.family == "irodori_tts_v5":
                    # Irodori-TTS v5 rejects voice captions (instruct) when a
                    # speaker reference is supplied; style_instruct carries
                    # delivery/style direction for both RF and MeanFlow.
                    options.pop("instruct", None)
                    explicit_style = str(req_context.get("style_instruct") or "").strip()
                    if instruct and not explicit_style:
                        options["style_instruct"] = instruct
                else:
                    direction_key = _direction_payload_key(spec)
                    if instruct and direction_key:
                        base_payload[direction_key] = instruct
            elif design_instruct:
                if spec.family != "voxcpm2":
                    direction_key = _direction_payload_key(spec) or "instruct"
                    base_payload[direction_key] = design_instruct
            else:
                # Preset voice selection - only send voice_id when the family accepts it.
                accepts_voice_id = (
                    spec.family == "kokoro_tts"
                    or bool(spec.voice_ids)
                    or "voice_id" in allowed_options
                )
                if spec.family == "kokoro_tts":
                    base_payload["voice_id"] = kokoro_expression
                elif spec.voice_ids:
                    candidate = raw_voice.strip()
                    if (
                        not candidate
                        or candidate.startswith(("profile:", "speaker:", "clone:", "design:"))
                        or candidate == "__custom_mix"
                    ):
                        candidate = spec.voice_ids[0]
                    if spec.family == "pocket_tts" and candidate.lower() == "default":
                        candidate = spec.voice_ids[0]
                    base_payload["voice_id"] = candidate
                elif accepts_voice_id and raw_voice.strip() and raw_voice.strip() != "default":
                    base_payload["voice_id"] = raw_voice.strip()
                # Voice direction / instruct for preset narration.
                if instruct:
                    if rule.instruct_options:
                        for opt_key, opt_val in rule.instruct_options.items():
                            options[opt_key] = opt_val
                    direction_key = _direction_payload_key(spec)
                    if direction_key:
                        base_payload[direction_key] = instruct

            # Model JSONs also declare top-level request fields (language,
            # voice_id, seed, directions) as request options. Send each value
            # once at the top level so audio.cpp does not reject conflicting
            # duplicates - except for families that require options.language
            # (e.g. index_tts2).
            managed_top_level = {
                "text",
                "voice_id",
                "seed",
                "voice_ref",
                "reference_text",
            }
            if not rule.language_in_options:
                managed_top_level.add("language")
            for key in list(options):
                if key in managed_top_level or (
                    key in base_payload
                    and key != "options"
                    and not (key == "language" and rule.language_in_options)
                ):
                    options.pop(key, None)
            if options:
                base_payload["options"] = options
            else:
                base_payload.pop("options", None)

            # Validate Kokoro language/voice pairing once more before network.
            if spec.family == "kokoro_tts" and base_payload.get("voice_id") and language:
                ok, message = validate_first_voice_language(
                    str(base_payload["voice_id"]),
                    language,
                    allowed_voices=spec.voice_ids,
                )
                if not ok:
                    raise InvalidInputError(message)

            # Prepare the model on the shared sidecar and execute. Text is
            # split with the caller's split_pattern so each TTS chunk gets its
            # own request, forced alignment and returned segment.
            use_stream = bool(stream and spec.supports_streaming)

            allow_alignment_fallback = not bool(merged.get("strict_alignment"))
            align_language = language_value if spec.family != "kokoro_tts" else language
            chunks = self._split_text_chunks(text, merged.get("split_pattern"))
            if not chunks:
                raise EngineError("Synthesis text must not be empty")
            result_segments: List[AudioSegment] = []
            result_parts: List[np.ndarray] = []
            result_rate = 0
            pending_align: List[Dict[str, Any]] = []
            request_cancel = threading.Event()
            if self._cancel_event.is_set():
                request_cancel.set()
            self._active_requests.append(request_cancel)
            last_client: Any = None

            # Phase 1: synthesize ALL chunks while the TTS model stays resident.
            # This eliminates catastrophic per-chunk TTS <-> aligner VRAM thrashing.
            try:
                client, model_id, _path, active_spec = self._engine.manager.prepare_model(
                    variant_id=spec.id,
                    engine_id=self._engine.plugin_id,
                    path=self._engine.model_path,
                    cancel_event=request_cancel,
                    mode="streaming" if use_stream else "offline",
                    device=self._engine.device,
                )
            except TypeError:
                client, model_id, _path, active_spec = self._engine.manager.prepare_model(
                    variant_id=spec.id,
                    engine_id=self._engine.plugin_id,
                    path=self._engine.model_path,
                    cancel_event=request_cancel,
                    mode="streaming" if use_stream else "offline",
                )
            last_client = client

            for chunk_text in chunks:
                if self._cancel_event.is_set() or request_cancel.is_set():
                    raise CancelledError("Synthesis cancelled")
                payload = dict(base_payload)
                if isinstance(payload.get("options"), Mapping):
                    payload["options"] = dict(payload["options"])

                (
                    client,
                    model_id,
                    active_spec,
                    chunk_samples,
                    chunk_rate,
                    observed_rate,
                    observed_words,
                    _ignored_scale,
                    use_stream,
                ) = self._run_chunk_with_recovery(
                    spec=spec,
                    rule=rule,
                    chunk_text=chunk_text,
                    payload=payload,
                    client=client,
                    model_id=model_id,
                    active_spec=active_spec,
                    use_stream=use_stream,
                    design_instruct=design_instruct,
                    instruct=instruct,
                    clone_wav=clone_wav,
                    japanese_fallback=japanese_fallback,
                    request_cancel=request_cancel,
                    on_pcm_chunk=on_pcm_chunk,
                )
                last_client = client

                chunk_samples = to_float32(chunk_samples).reshape(-1)
                tempo_scale = 1.0
                if abs(residual_tempo - 1.0) >= 0.01:
                    before_tempo_samples = int(chunk_samples.shape[0])
                    tempoed = apply_tempo(chunk_samples, residual_tempo, chunk_rate)
                    if tempoed.size:
                        chunk_samples = to_float32(tempoed).reshape(-1)
                        if before_tempo_samples > 0:
                            tempo_scale = chunk_samples.shape[0] / float(
                                before_tempo_samples
                            )
                if result_rate and chunk_rate != result_rate:
                    from abogen.domain.audio_buffer import resample_audio_array

                    chunk_samples = resample_audio_array(
                        chunk_samples, chunk_rate, result_rate
                    )
                    chunk_rate = result_rate
                elif not result_rate:
                    result_rate = chunk_rate
                else:
                    chunk_rate = result_rate
                chunk_duration = (
                    float(chunk_samples.shape[0]) / float(chunk_rate)
                    if chunk_rate > 0
                    else 0.0
                )

                align_tokens: List[Dict[str, Any]] = []
                if align_requested and spec.family == "kokoro_tts":
                    scaled_words = _scale_timed_words(observed_words, tempo_scale)
                    align_tokens = phoneme_words_to_tokens(
                        scaled_words,
                        chunk_text,
                        sample_rate=observed_rate or chunk_rate,
                        language=align_language,
                        duration=chunk_duration,
                    )
                    if not align_tokens:
                        align_tokens = fallback_chunk_tokens(
                            chunk_text,
                            start=0.0,
                            end=chunk_duration,
                        )
                chunk_pcm = chunk_samples.astype("<f4", copy=False)
                if align_requested and spec.family != "kokoro_tts":
                    pending_align.append(
                        {
                            "index": len(result_segments),
                            "samples": chunk_samples,
                            "text": chunk_text,
                            "sample_rate": chunk_rate,
                            "duration": chunk_duration,
                        }
                    )
                result_segments.append(
                    AudioSegment(
                        graphemes=chunk_text,
                        audio=chunk_pcm.tobytes(),
                        sample_rate=chunk_rate,
                        tokens=_build_token_timings(align_tokens),
                    )
                )
                result_parts.append(chunk_pcm)

            # Phase 2: align all non-Kokoro chunks in ONE single aligner load/unload cycle.
            if pending_align and last_client is not None:
                coordinator = ForcedAlignmentCoordinator(
                    client=last_client,
                    manager=self._engine.manager,
                    allow_fallback=allow_alignment_fallback,
                )
                try:
                    for item in pending_align:
                        if self._cancel_event.is_set() or request_cancel.is_set():
                            raise CancelledError("Synthesis cancelled")
                        alignment = coordinator.align(
                            item["samples"],
                            item["text"],
                            align_language,
                            sample_rate=item["sample_rate"],
                            cancel_event=request_cancel,
                            fallback=allow_alignment_fallback,
                        )
                        if alignment.warning:
                            _log.warning("%s alignment: %s", spec.id, alignment.warning)
                        idx = int(item["index"])
                        old_seg = result_segments[idx]
                        result_segments[idx] = AudioSegment(
                            graphemes=old_seg.graphemes,
                            audio=old_seg.audio,
                            sample_rate=old_seg.sample_rate,
                            tokens=_build_token_timings(alignment.tokens),
                        )
                finally:
                    try:
                        coordinator.unload()
                    finally:
                        coordinator = None

            if not result_parts or all(part.size == 0 for part in result_parts):
                raise EngineError("The audio.cpp server returned empty audio.")
            samples = (
                result_parts[0]
                if len(result_parts) == 1
                else np.concatenate(result_parts)
            )
            rate = int(result_rate or spec.sample_rate or 24000)
            wav_bytes, _merged, duration = encode_wav_and_segment(samples, rate, text)
            return SynthesizedAudio(
                data=wav_bytes,
                format=AudioFormat(mime="audio/wav", extension="wav"),
                duration=Duration(seconds=duration),
                segments=tuple(result_segments),
            )
        except (CancelledError, AudioCppRequestCancelled):
            raise CancelledError("Synthesis cancelled")
        except AlignerNotInstalledError as exc:
            raise ModelLoadError(
                str(exc),
                engine_id=self._engine.plugin_id,
                variant_id=spec.id,
                fix_action=exc.action,
            ) from exc
        except AudioCppOutOfMemoryError as exc:
            raise OutOfMemoryError(
                f"{spec.name} ran out of memory. Try a smaller quantization, close "
                f"other GPU apps, or switch the backend to CPU. Details: {exc}",
                engine_id=self._engine.plugin_id,
                variant_id=spec.id,
                gpu_error=str(exc),
                fix_action={"type": "select_smaller_quant", "engine_id": self._engine.plugin_id},
            ) from exc
        except AudioCppUnsupportedModelError as exc:
            raise ModelLoadError(
                str(exc),
                engine_id=self._engine.plugin_id,
                variant_id=spec.id,
                fix_action={"type": "repair_runtime", "engine_id": self._engine.plugin_id},
            ) from exc
        except AudioCppServerCrashed as exc:
            raise ModelLoadError(
                f"The audio.cpp server crashed while running {spec.name}. "
                f"{exc}",
                engine_id=self._engine.plugin_id,
                variant_id=spec.id,
                fix_action={"type": "repair_runtime", "engine_id": self._engine.plugin_id},
            ) from exc
        except AudioCppModelLoadError as exc:
            message = str(exc)
            lowered = message.lower()
            action: Dict[str, Any] = {"type": "open_models"}
            if "espeak" in lowered:
                action = {"type": "install_espeak", "engine_id": self._engine.plugin_id}
            elif "memory" in lowered or "oom" in lowered:
                action = {"type": "select_smaller_quant", "engine_id": self._engine.plugin_id}
            raise ModelLoadError(
                message,
                engine_id=self._engine.plugin_id,
                variant_id=spec.id,
                fix_action=action,
            ) from exc
        except AudioCppServerBusyError as exc:
            raise EngineError(
                f"The audio.cpp server is busy: {exc}. Try again in a moment."
            ) from exc
        except AudioCppRequestTimeout as exc:
            raise EngineError(f"Synthesis timed out: {exc}") from exc
        except AudioCppServerError as exc:
            if exc.status_code == 400:
                raise InvalidInputError(f"audio.cpp rejected the request: {exc}") from exc
            raise EngineError(f"audio.cpp synthesis failed: {exc}") from exc
        except (ModelNotFoundError, InvalidInputError, EngineError, OutOfMemoryError, ModelLoadError):
            raise
        except Exception as exc:
            raise EngineError(f"Synthesis failed: {exc}") from exc
        finally:
            if "request_cancel" in locals():
                try:
                    self._active_requests.remove(request_cancel)
                except ValueError:
                    pass
            if coordinator is not None:
                coordinator.unload()
            if temp_ref_dir is not None:
                try:
                    import shutil

                    shutil.rmtree(temp_ref_dir, ignore_errors=True)
                except Exception:
                    pass

    def synthesize(self, request: SynthesisRequest) -> SynthesizedAudio:
        if self._disposed:
            raise EngineError("Session disposed")
        params = (
            request.parameters.values
            if hasattr(request.parameters, "values")
            else (request.parameters or {})
        )
        stream = bool(params.get("stream") or params.get("streaming") or params.get("use_streaming"))
        try:
            return self._synthesize_request(request, stream=stream)
        except CancelledError:
            # Cancellation applies to one request; keep the session usable.
            self._cancel_event.clear()
            raise

    def synthesizeBatch(
        self, requests: Iterable[SynthesisRequest]
    ) -> Iterator[tuple[int, AudioSegment]]:
        if self._disposed:
            raise EngineError("Session disposed")
        for index, request in enumerate(requests):
            if self._cancel_event.is_set():
                self._cancel_event.clear()
                raise CancelledError("Synthesis cancelled")
            try:
                result = self.synthesize(request)
            except CancelledError:
                raise
            if result.segments:
                for segment in result.segments:
                    yield index, segment

    def synthesizeStream(self, request: SynthesisRequest) -> Iterator[bytes]:
        if self._disposed:
            raise EngineError("Session disposed")
        import queue
        import threading

        out_queue: "queue.Queue[Optional[bytes]]" = queue.Queue()
        error_box: List[BaseException] = []

        def _producer() -> None:
            try:
                self._synthesize_request(
                    request,
                    stream=True,
                    on_pcm_chunk=lambda chunk: out_queue.put(chunk) if chunk else None,
                )
            except BaseException as exc:
                error_box.append(exc)
            finally:
                out_queue.put(None)

        thread = threading.Thread(
            target=_producer,
            name="abogen-audiocpp-stream",
            daemon=True,
        )
        thread.start()
        try:
            while True:
                item = out_queue.get()
                if item is None:
                    break
                yield item
        finally:
            thread.join(timeout=2.0)
        if error_box:
            exc = error_box[0]
            if isinstance(exc, CancelledError):
                self._cancel_event.clear()
            raise exc

    def dispose(self) -> None:
        self._disposed = True
        self._cancel_event.set()


class AudioCppEngine(Engine):
    """Engine factory backed by the unified audio.cpp runner."""

    def __init__(
        self,
        engine_id: str,
        *,
        model_path: Optional[Path | str] = None,
        variant_id: str = "",
        model_id: str = "",
        device: str = "",
        language: Any = "en-US",
        config: Any = None,
        manager: Optional[AudioCppEngineManager] = None,
        client: Any = None,
        **kwargs: Any,
    ) -> None:
        self.plugin_id = str(engine_id or "").strip().lower()
        self.engine_id = self.plugin_id
        self._disposed = False
        self._lock = threading.RLock()
        config_variant = str(getattr(config, "variant_id", "") or "").strip()
        config_model = str(getattr(config, "model", "") or "").strip()
        self.requested_variant_id = str(
            variant_id or config_variant or model_id or ""
        ).strip()
        if not self.requested_variant_id and config_model:
            spec = gguf_registry.get_model(config_model)
            if spec is not None and spec.engine_id == self.plugin_id:
                self.requested_variant_id = spec.id
        self.model_path = (
            Path(model_path).expanduser()
            if model_path is not None and str(model_path).strip()
            else None
        )
        self.language = _normalize_language_value(language)
        self.device = str(device or getattr(config, "device", "") or "")
        if manager is not None:
            self.manager = manager
        else:
            from abogen.application.engines.audiocpp_manager import get_audiocpp_manager

            self.manager = get_audiocpp_manager()
        self.client = client
        # Resolve the selected spec.
        spec: Optional[gguf_registry.GgufModelSpec] = None
        if self.requested_variant_id:
            spec = gguf_registry.get_model(self.requested_variant_id)
        if spec is None:
            engine_specs = gguf_registry.get_model_by_engine(self.plugin_id)
            if engine_specs:
                spec = next((item for item in engine_specs if item.is_default), engine_specs[0])
                # config.model may be a repository id or filename rather than a
                # registry variant id. Match known fields before defaulting.
                raw_hint = str(getattr(config, "model", "") or model_id or "").strip()
                if raw_hint:
                    direct = gguf_registry.get_model(raw_hint)
                    if direct is not None and direct.engine_id == self.plugin_id:
                        spec = direct
                    else:
                        for item in engine_specs:
                            if raw_hint.lower() in {item.repo_id.lower(), item.id.lower(), item.filename.lower()}:
                                spec = item
                                break
                # If an explicit local path names a different variant's GGUF,
                # try to match its filename.
                if self.model_path is not None:
                    for item in engine_specs:
                        wanted = Path(item.filename).name.lower()
                        text = str(self.model_path).lower()
                        if wanted and (text.endswith(wanted) or wanted in self.model_path.name.lower()):
                            spec = item
                            break
        if spec is None and self.plugin_id in {"qwen3_forced_aligner", "qwen3-forced-aligner"}:
            spec = gguf_registry.aligner_model()
        if spec is None:
            raise ModelNotFoundError(f"Unknown audio.cpp engine: {self.plugin_id}")
        self.spec = spec
        self.variant_id = spec.id
        self.model_schema: Optional[Dict[str, Any]] = None
        try:
            from abogen.application.engines.model_schema_service import (
                get_model_schema_service,
            )

            self.model_schema = get_model_schema_service().schema_for(
                spec.id, family=spec.family
            )
        except Exception:
            self.model_schema = None
        manifest = get_engine(self.plugin_id)
        self._manifest = manifest
        voice_manifests: Tuple[VoiceManifest, ...] = ()
        try:
            from abogen.application.engines.audiocpp_registry import (
                get_audiocpp_engine_registry,
            )

            voice_manifests = get_audiocpp_engine_registry().voices_for_engine(
                self.plugin_id, variant_id=spec.id
            )
        except Exception:
            voice_manifests = ()
        if voice_manifests:
            self._voice_manifests = voice_manifests
            self._voices = tuple(item.id for item in voice_manifests)
        else:
            voices = spec.voice_ids
            if not voices and manifest is not None:
                variant = manifest.variant(spec.id)
                if variant is not None:
                    voices = variant.voice_ids
            self._voices = voices or ("default",)
            self._voice_manifests = tuple(
                VoiceManifest(id=voice, name=voice.replace("_", " ").title())
                for voice in self._voices
            )
        self.default_voice = self._voices[0]
        self.default_language = self.language or "en-US"
        self.speed_range: Optional[SpeedRange] = _native_speed_range(spec.family)

    @property
    def faces(self) -> Any:
        return self

    @property
    def alive(self) -> bool:
        client = getattr(self.manager, "_client", None) if self.manager is not None else None
        if client is None:
            return True
        if getattr(client, "_crashed", False):
            return False
        if getattr(client, "_proc", None) is None and getattr(client, "_started", False) is False:
            return True
        return bool(client.is_running)

    @property
    def has_exited(self) -> bool:
        return not self.alive

    @property
    def last_memory_stats(self) -> Dict[str, int]:
        client = getattr(self.manager, "_client", None) if self.manager is not None else None
        pid = int(getattr(client, "pid", 0) or 0) if client is not None else 0
        rss = 0
        if pid:
            try:
                if sys.platform.startswith("linux"):
                    try:
                        with open(f"/proc/{pid}/statm", "r", encoding="ascii") as handle:
                            fields = handle.read().split()
                        if len(fields) >= 2:
                            rss = int(fields[1]) * int(os.sysconf("SC_PAGE_SIZE"))
                    except Exception:
                        rss = 0
                if not rss:
                    try:
                        import psutil  # type: ignore[import-not-found]

                        rss = int(psutil.Process(pid).memory_info().rss)
                    except Exception:
                        rss = 0
            except Exception:
                rss = 0
        return {"vram_bytes": 0, "rss_bytes": max(0, rss)}

    def listVoices(self, sourceId: str = "builtin") -> List[VoiceManifest]:
        del sourceId
        return list(self._voice_manifests)

    def resolve_voice(self, voice_spec: Any) -> Any:
        """Normalize a native Kokoro mix expression."""
        if not isinstance(voice_spec, str):
            return voice_spec
        raw = str(voice_spec or "").strip()
        if not raw:
            return raw
        if self.spec.family != "kokoro_tts":
            return raw
        if "(" not in raw and "+" not in raw and "*" not in raw:
            return raw
        allowed = self.spec.voice_ids or gguf_registry.KOKORO_VOICES
        try:
            return serialize_mix_expression(
                coerce_legacy_mix_expression(raw),
                allowed_voices=allowed,
            )
        except ValueError as exc:
            raise EngineError(str(exc)) from exc

    def ensure_loaded(
        self,
        variant_id: str = "",
        model_path: Any = None,
        capability: str = "",
    ) -> None:
        """Warm the selected model on the shared audio.cpp sidecar."""
        del capability
        if self._disposed or self.manager is None:
            return
        target_variant = str(variant_id or "").strip() or self.spec.id
        raw_path = str(model_path).strip() if model_path is not None else ""
        target_path = (
            model_path
            if raw_path and raw_path != "."
            else self.model_path
        )
        try:
            self.manager.prepare_model(
                variant_id=target_variant,
                engine_id=self.plugin_id,
                path=target_path,
                device=self.device,
            )
        except TypeError:
            self.manager.prepare_model(
                variant_id=target_variant,
                engine_id=self.plugin_id,
                path=target_path,
            )

    def unload(self) -> None:
        """Unload this engine's model from the shared audio.cpp sidecar."""
        if self.manager is None:
            return
        try:
            current = getattr(self.manager, "_active_variant_id", "")
            if current == self.spec.id:
                self.manager.unload_active_model()
        except Exception:
            pass

    def cancel_active(self) -> None:
        """Best-effort abort of any active server-side request."""
        client = getattr(self.manager, "_client", None) if self.manager is not None else None
        if client is not None:
            cancel_fn = getattr(client, "request_server_cancel", None)
            if callable(cancel_fn):
                try:
                    cancel_fn(self.spec.id)
                except Exception:
                    pass

    def createSession(self) -> AudioCppSession:
        with self._lock:
            if self._disposed:
                raise EngineError("Engine disposed")
            return AudioCppSession(self)

    def dispose(self) -> None:
        with self._lock:
            if self._disposed:
                return
            self._disposed = True
        try:
            if self.manager is not None:
                current = self.manager._active_variant_id
                if current == self.spec.id:
                    self.manager.unload_active_model()
        except Exception:
            pass
        try:
            gc.collect()
        except Exception:
            pass


def create_audiocpp_engine(engine_id: str, **kwargs: Any) -> AudioCppEngine:
    """Factory used by PluginManager for every built-in manifest engine."""
    return AudioCppEngine(engine_id, **kwargs)


def create_engine_from_config(
    engine_id: str,
    *args: Any,
    context: Any = None,
    model_path: Any = None,
    config: Any = None,
    **kwargs: Any,
) -> AudioCppEngine:
    """Shared built-in plugin ``create_engine`` implementation.

    Accepts the plugin entry-point signature ``(context, model_path, config)``
    positionally as well as keyword callers. Existing paths pointing at a GGUF
    file are matched to their registry variant; config ids are forwarded.
    """
    args = tuple(args)
    if args:
        # Entry-point call: (context, model_path, config)
        if len(args) >= 1 and context is None:
            context = args[0]
        if len(args) >= 2 and model_path is None:
            model_path = args[1]
        if len(args) >= 3 and config is None:
            config = args[2]
    variant_id = str(kwargs.pop("variant_id", "") or getattr(config, "variant_id", "") or "").strip()
    raw_model = kwargs.pop("model_id", None)
    if raw_model is None:
        raw_model = getattr(config, "model", None)
    raw_model = str(raw_model or "").strip()
    if not variant_id and raw_model:
        spec = gguf_registry.get_model(raw_model)
        if spec is not None and spec.engine_id == str(engine_id).strip().lower():
            variant_id = spec.id
    path_value = model_path if model_path is not None else kwargs.pop("model_path", None)
    if not variant_id and path_value is not None and str(path_value).strip():
        try:
            spec = gguf_registry.spec_for_path(str(path_value), str(engine_id))
            if spec is not None:
                variant_id = spec.id
        except Exception:
            pass
    return AudioCppEngine(
        engine_id,
        model_path=path_value,
        variant_id=variant_id,
        model_id=raw_model,
        device=str(getattr(config, "device", "") or kwargs.pop("device", "") or ""),
        language=getattr(config, "language", None) or kwargs.pop("language", "en-US"),
        config=config,
        capability=str(getattr(config, "capability", "") or ""),
        **kwargs,
    )


__all__ = [
    "AudioCppEngine",
    "AudioCppSession",
    "audiocpp_language_for",
    "create_audiocpp_engine",
]
