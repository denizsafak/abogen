"""Shared forced word-level alignment for every Abogen TTS engine.

After a chunk is synthesized, the exact input text and generated audio are
sent to ``POST /v1/audio/alignments`` on the shared ``qwen3_forced_aligner``
model. Timestamps are accumulated across chunks with sample-accurate offsets
and a defensive sample-rate sanity guard retries suspicious responses with a
temporary 16 kHz WAV.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import io
import logging
import re
import threading
import unicodedata
import wave
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from abogen.application.engines.audiocpp_server import (
    AudioCppAlignmentResult,
    AudioCppRequestCancelled,
    AudioCppServerClient,
    AudioCppServerError,
    decode_wav_pcm,
    sanitize_model_id,
    wav_info,
)
from abogen.domain.gguf_registry import (
    ALIGNER_VARIANT_ID,
    aligner_model,
)
from abogen.domain.audio_buffer import resample_audio_array
from abogen.domain.audio_helpers import to_float32
from abogen.domain.enums import Language
from abogen.tts_plugin.errors import ModelNotFoundError

_log = logging.getLogger("abogen.alignment")

#: tmp fallback rate used when a sample-domain response looks wrong.
ALIGNMENT_RETRY_SAMPLE_RATE = 16000

#: Tolerance in seconds for timestamps landing just before the WAV boundary.
ALIGNMENT_BOUNDARY_TOLERANCE = 0.08

_ALIGNER_LANGUAGE_CODES: Dict[str, str] = {
    "en": "en",
    "en-us": "en",
    "en_us": "en",
    "en-gb": "en",
    "en_gb": "en",
    "es": "es",
    "fr": "fr",
    "de": "de",
    "it": "it",
    "ja": "ja",
    "ko": "ko",
    "pt": "pt",
    "pt-br": "pt",
    "pt_br": "pt",
    "ru": "ru",
    "zh": "zh",
    "zh-cn": "zh",
    "yue": "yue",
}

_PUNCT_AFTER_WORD = set(".,!?;:%)\\]}\u3002\uff0c\uff01\uff1f\uff1b\uff1a\u300d\u300f\u3001)]}»”’…")


class AlignmentError(RuntimeError):
    """Base error for forced alignment failures."""


class AlignerNotInstalledError(AlignmentError):
    """Raised when the shared Qwen3 Forced Aligner GGUF is not downloaded."""

    def __init__(
        self,
        message: str,
        *,
        variant_id: str = ALIGNER_VARIANT_ID,
    ) -> None:
        super().__init__(message)
        self.variant_id = variant_id
        self.action = {
            "type": "install_model",
            "variant_id": variant_id,
            "label": "Download Qwen3 Forced Aligner 0.6B",
        }


@dataclass
class AlignmentResult:
    """Aligned tokens plus diagnostic metadata for one chunk."""

    tokens: List[Dict[str, Any]] = field(default_factory=list)
    words: List[Dict[str, Any]] = field(default_factory=list)
    mode: str = "aligned"  # aligned | chunk_fallback | phoneme_fallback
    warning: str = ""
    language: str = ""
    resampled_to_16k: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tokens": [dict(item) for item in self.tokens],
            "words": [dict(item) for item in self.words],
            "mode": self.mode,
            "warning": self.warning,
            "language": self.language,
            "resampled_to_16k": self.resampled_to_16k,
        }


@dataclass
class AlignmentSequenceResult:
    """Result for a sequence of chunks with cumulative timestamps."""

    tokens: List[Dict[str, Any]] = field(default_factory=list)
    chunk_offsets: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    mode: str = "aligned"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tokens": [dict(item) for item in self.tokens],
            "chunk_offsets": [dict(item) for item in self.chunk_offsets],
            "warnings": list(self.warnings),
            "mode": self.mode,
        }


def aligner_language_code(language: Any) -> str:
    """Map an Abogen language enum/value to an aligner language code."""
    if isinstance(language, Language):
        raw = language.value
    else:
        raw = str(language or "").strip()
    lowered = raw.lower()
    if lowered in _ALIGNER_LANGUAGE_CODES:
        return _ALIGNER_LANGUAGE_CODES[lowered]
    base = re.split(r"[-_]", lowered)[0] if lowered else "en"
    return _ALIGNER_LANGUAGE_CODES.get(base, base or "en")


def encode_wav_samples(samples: Any, sample_rate: int) -> bytes:
    """Encode mono float32 samples to PCM16 WAV bytes."""
    pcm = to_float32(samples).reshape(-1)
    rate = int(sample_rate or 0)
    if rate <= 0:
        raise ValueError("A positive sample rate is required to encode WAV audio.")
    buffer = io.BytesIO()
    pcm_i16 = np.clip(np.round(pcm * 32767.0), -32768, 32767).astype("<i2")
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(pcm_i16.tobytes())
    return buffer.getvalue()


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if np.isfinite(parsed) else default


def _extract_words_seconds(
    result: AudioCppAlignmentResult,
    *,
    input_sample_rate: int,
) -> List[Dict[str, Any]]:
    words: List[Dict[str, Any]] = []
    for item in result.words:
        if not isinstance(item, Mapping):
            continue
        text = str(item.get("word") or item.get("text") or "").strip()
        if not text:
            continue
        start_raw = item.get("start")
        end_raw = item.get("end")
        try:
            if start_raw is not None and end_raw is not None:
                start = float(start_raw)
                end = float(end_raw)
            else:
                start_sample = float(item.get("start_sample") or 0.0)
                end_sample = float(item.get("end_sample") or start_sample)
                rate = int(input_sample_rate or 0)
                if rate <= 0:
                    continue
                start = start_sample / float(rate)
                end = end_sample / float(rate)
        except (TypeError, ValueError):
            continue
        if not (np.isfinite(start) and np.isfinite(end)):
            continue
        words.append(
            {
                "word": text,
                "text": text,
                "start": start,
                "end": max(start, end),
                "confidence": _safe_float(item.get("confidence"), 0.0),
                "start_sample": item.get("start_sample"),
                "end_sample": item.get("end_sample"),
            }
        )
    return words


def _timestamps_look_wrong(words: List[Dict[str, Any]], duration: float) -> Tuple[bool, str]:
    if not words:
        return False, ""
    if duration <= 0:
        return False, ""
    max_end = max(float(item.get("end") or 0.0) for item in words)
    min_start = min(float(item.get("start") or 0.0) for item in words)
    if max_end > duration + ALIGNMENT_BOUNDARY_TOLERANCE:
        return True, (
            f"aligned end {max_end:.3f}s exceeds WAV duration {duration:.3f}s"
        )
    if max_end < -ALIGNMENT_BOUNDARY_TOLERANCE or min_start < -ALIGNMENT_BOUNDARY_TOLERANCE:
        return True, "aligned timestamps contain negative values"
    if (duration >= 1.0 and max_end < duration * 0.25) or (
        duration >= 0.25 and max_end < duration * 0.05
    ):
        return True, (
            f"aligned end {max_end:.3f}s is far shorter than WAV duration {duration:.3f}s"
        )
    return False, ""


def _clamp_words(
    words: List[Dict[str, Any]],
    *,
    duration: float,
    offset: float = 0.0,
) -> List[Dict[str, Any]]:
    clamped: List[Dict[str, Any]] = []
    floor_value = 0.0
    ceiling = duration if duration > 0 else None
    for item in words:
        start = max(0.0, _safe_float(item.get("start"), 0.0))
        end = max(start, _safe_float(item.get("end"), start))
        if ceiling is not None:
            start = min(start, ceiling)
            end = min(max(start, end), ceiling)
        clamped.append(
            {
                **dict(item),
                "start": round(start + offset, 4),
                "end": round(max(start, end) + offset, 4),
            }
        )
    return clamped


def words_to_tokens(
    words: Sequence[Mapping[str, Any]],
    text: str,
    *,
    offset: float = 0.0,
) -> List[Dict[str, Any]]:
    """Convert aligned words to subtitle tokens with original text spacing."""
    source = str(text or "")
    tokens: List[Dict[str, Any]] = []
    cursor = 0
    for index, item in enumerate(words):
        word = str(item.get("word") or item.get("text") or "").strip()
        if not word:
            continue
        start = max(0.0, _safe_float(item.get("start"), 0.0))
        end = max(start, _safe_float(item.get("end"), start))
        matched_text = word
        ws = " " if index < len(words) - 1 else ""
        if source:
            # Prefer whole-word boundary matching so short words ("a", "in")
            # never collide inside longer words after normalization differences.
            def _find_match(needle: str) -> Optional[re.Match[str]]:
                escaped = re.escape(needle)
                if needle and needle[0].isalnum() and needle[-1].isalnum():
                    bounded = re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE)
                    hit = bounded.search(source, cursor)
                    if hit is not None:
                        return hit
                return re.compile(escaped, re.IGNORECASE).search(source, cursor)

            match = _find_match(word)
            if match is None:
                stripped = word.strip("".join(_PUNCT_AFTER_WORD))
                if stripped and stripped != word:
                    match = _find_match(stripped)
            if match is not None:
                end_pos = match.end()
                # Absorb punctuation that follows a word in the transcript.
                while end_pos < len(source) and source[end_pos] in _PUNCT_AFTER_WORD:
                    end_pos += 1
                matched_text = source[match.start():end_pos]
                ws_start = end_pos
                while ws_start < len(source) and source[ws_start].isspace():
                    ws_start += 1
                ws = source[end_pos:ws_start]
                cursor = ws_start
        tokens.append(
            {
                "text": matched_text,
                "word": word,
                "whitespace": ws,
                "start": round(max(0.0, start) + offset, 4),
                "end": round(max(start, end) + offset, 4),
                "confidence": _safe_float(item.get("confidence"), 0.0),
                "source": "forced_aligner",
            }
        )
    return tokens


def fallback_chunk_tokens(text: str, *, start: float = 0.0, end: Optional[float] = None) -> List[Dict[str, Any]]:
    """Return a single chunk-level token used when no aligner is available."""
    clean = str(text or "").strip()
    if not clean:
        return []
    finish = float(end if end is not None else start + max(0.5, len(clean) * 0.05))
    return [
        {
            "text": clean,
            "whitespace": "",
            "start": round(max(0.0, float(start)), 4),
            "end": round(max(float(start), finish), 4),
            "confidence": 0.0,
            "source": "chunk_fallback",
        }
    ]


_IPA_STRIP_CHARS = set("ˈˌːˑ˘'’`\"\"«»()[]{}<>.,!?;:…/\\|-_=+*&^%$#@~`")
_IPA_REPLACEMENTS: Tuple[Tuple[str, str], ...] = (
    ("t͡ʃ", "tʃ"),
    ("d͡ʒ", "dʒ"),
    ("t͜ʃ", "tʃ"),
    ("d͜ʒ", "dʒ"),
    ("tʃ", "tʃ"),
    ("dʒ", "dʒ"),
    ("ᵻ", "i"),
    ("ᵿ", "u"),
    ("ɪ", "i"),
    ("ɨ", "i"),
    ("ʊ", "u"),
    ("ɛ", "e"),
    ("ɜ", "ə"),
    ("ɚ", "ə"),
    ("ɝ", "ə"),
    ("ʌ", "ə"),
    ("ɐ", "ə"),
    ("ᵊ", "ə"),
    ("ɑ", "a"),
    ("ɒ", "a"),
    ("æ", "a"),
    ("ɔ", "o"),
    ("ɡ", "g"),
    ("ɹ", "r"),
    ("ʀ", "r"),
    ("ʁ", "r"),
    ("ɾ", "r"),
    ("ɽ", "r"),
    ("ɻ", "r"),
    ("ʧ", "tʃ"),
    ("ʤ", "dʒ"),
    ("ʨ", "tɕ"),
    ("ʥ", "dʑ"),
    ("ɬ", "l"),
    ("ɫ", "l"),
    ("ʔ", "t"),
)

_ESPEAK_VOICE_BY_LANGUAGE: Dict[str, str] = {
    "en": "en-us",
    "en-us": "en-us",
    "en-gb": "en-gb",
    "es": "es",
    "fr": "fr",
    "de": "de",
    "it": "it",
    "pt": "pt",
    "pt-br": "pt-br",
    "ru": "ru",
    "ja": "ja",
    "ko": "ko",
    "zh": "cmn",
    "zh-cn": "cmn",
    "cmn": "cmn",
    "yue": "yue",
    "hi": "hi",
}

_IPA_PROVIDER_LOCK = threading.RLock()
_IPA_HINTS_CACHE: Dict[Tuple[str, str], str] = {}
_ESPEAK_HANDLE: Any = None
_ESPEAK_DATA_PATH: str = ""
_ESPEAK_VOICE: str = ""
_ESPEAK_LOAD_FAILED = False


def normalize_ipa(text: Any) -> str:
    """Normalize IPA labels from eSpeak, Kokoro or Japanese G2P for matching."""
    raw = str(text or "")
    if not raw:
        return ""
    normalized = unicodedata.normalize("NFKD", raw)
    for source, target in _IPA_REPLACEMENTS:
        normalized = normalized.replace(source, target)
    out: List[str] = []
    for char in normalized:
        if char in _IPA_STRIP_CHARS:
            continue
        if unicodedata.category(char).startswith("M"):
            continue
        if char.isalpha():
            out.append(char)
    return "".join(out).lower()


def _espeak_voice_for(language: Any) -> str:
    if isinstance(language, Language):
        raw = language.value
    else:
        raw = str(language or "").strip()
    key = raw.lower().replace("_", "-")
    if key in _ESPEAK_VOICE_BY_LANGUAGE:
        return _ESPEAK_VOICE_BY_LANGUAGE[key]
    base = key.split("-", 1)[0]
    return _ESPEAK_VOICE_BY_LANGUAGE.get(base, "en-us")


def _resolve_python_espeak_paths() -> Tuple[str, str]:
    try:
        from abogen.application.engines.phonemizer_environment import resolve_espeak

        resolution = resolve_espeak()
        if resolution.available:
            return str(resolution.library_path or ""), str(resolution.data_path or "")
    except Exception:
        pass
    return "", ""


_ESPEAK_FAILED_KEY: Optional[Tuple[str, str]] = None


def _load_espeak_handle() -> Any:
    global _ESPEAK_HANDLE, _ESPEAK_DATA_PATH, _ESPEAK_VOICE, _ESPEAK_LOAD_FAILED, _ESPEAK_FAILED_KEY
    library_path, data_path = _resolve_python_espeak_paths()
    if not library_path or not data_path:
        _ESPEAK_FAILED_KEY = (library_path, data_path)
        _ESPEAK_LOAD_FAILED = True
        return None
    cache_key = (library_path, data_path)
    if _ESPEAK_HANDLE is not None and _ESPEAK_DATA_PATH == data_path:
        return _ESPEAK_HANDLE
    if _ESPEAK_FAILED_KEY == cache_key:
        return None
    try:
        handle = ctypes.CDLL(library_path)
        handle.espeak_Initialize.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
        ]
        handle.espeak_Initialize.restype = ctypes.c_int
        handle.espeak_SetVoiceByName.argtypes = [ctypes.c_char_p]
        handle.espeak_SetVoiceByName.restype = ctypes.c_int
        handle.espeak_TextToPhonemes.argtypes = [
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_int,
            ctypes.c_int,
        ]
        handle.espeak_TextToPhonemes.restype = ctypes.c_char_p
        # 2 = AUDIO_OUTPUT_SYNCHRONOUS (avoids spawning retrieval callbacks).
        initialized = int(
            handle.espeak_Initialize(2, 0, str(data_path).encode("utf-8"), 0)
        )
        if initialized <= 0:
            _ESPEAK_FAILED_KEY = cache_key
            _ESPEAK_LOAD_FAILED = True
            return None
    except Exception:
        _ESPEAK_FAILED_KEY = cache_key
        _ESPEAK_LOAD_FAILED = True
        return None
    _ESPEAK_HANDLE = handle
    _ESPEAK_DATA_PATH = data_path
    _ESPEAK_VOICE = ""
    _ESPEAK_FAILED_KEY = None
    _ESPEAK_LOAD_FAILED = False
    return handle


def _espeak_set_voice(handle: Any, voice: str) -> bool:
    global _ESPEAK_VOICE
    if _ESPEAK_VOICE == voice:
        return True
    candidates = [voice]
    if voice != "en-us":
        candidates.append("en-us")
    for candidate in candidates:
        try:
            result = int(handle.espeak_SetVoiceByName(candidate.encode("utf-8")))
        except Exception:
            continue
        if result == 0:
            _ESPEAK_VOICE = candidate
            return True
    return False


def _espeak_text_to_ipa(handle: Any, text: str) -> str:
    if not text:
        return ""
    buffer = ctypes.create_string_buffer(text.encode("utf-8"))
    address = ctypes.cast(buffer, ctypes.c_void_p)
    pointer = ctypes.c_void_p(address.value)
    parts: List[str] = []
    guard = 0
    while pointer.value and guard < 64:
        guard += 1
        previous = pointer.value
        result = handle.espeak_TextToPhonemes(ctypes.byref(pointer), 0, 0x02)
        if not result:
            break
        piece = result.decode("utf-8", "replace")
        if piece:
            parts.append(piece)
        if pointer.value == previous:
            break
    return " ".join(parts)


def local_ipa_hints(words: Sequence[Any], language: Any = "en-US") -> List[str]:
    """Return local IPA pronunciation hints for ``words`` without subprocesses.

    Japanese Kokoro inputs use the cached fugashi/UniDic G2P when available.
    Everything else uses one in-process eSpeak NG handle (``espeakng-loader``
    or the system library), reusing a single initialized voice per language.
    Any failure returns empty hints so callers can use proportional timing.
    """
    tokens = [str(word or "") for word in (words or ())]
    if not tokens:
        return []
    raw_language = (
        language.value if isinstance(language, Language) else str(language or "")
    ).strip().lower()
    if raw_language.startswith("ja"):
        try:
            from abogen.domain.japanese_g2p import (
                _dict_dir,
                _get_tagger,
                japanese_text_to_kokoro_phonemes,
            )

            with _IPA_PROVIDER_LOCK:
                tagger = _get_tagger(_dict_dir())
                japanese = [
                    japanese_text_to_kokoro_phonemes(token, tagger=tagger)
                    if token.strip()
                    else ""
                    for token in tokens
                ]
            if any(japanese):
                return japanese
        except Exception:
            pass
    with _IPA_PROVIDER_LOCK:
        handle = _load_espeak_handle()
        if handle is None:
            return [""] * len(tokens)
        voice = _espeak_voice_for(language)
        if not _espeak_set_voice(handle, voice):
            return [""] * len(tokens)
        results: List[str] = []
        for token in tokens:
            key = (voice, token)
            cached = _IPA_HINTS_CACHE.get(key)
            if cached is not None:
                results.append(cached)
                continue
            pronunciation = ""
            if token.strip():
                try:
                    pronunciation = _espeak_text_to_ipa(handle, token)
                except Exception:
                    pronunciation = ""
            if len(_IPA_HINTS_CACHE) > 4096:
                _IPA_HINTS_CACHE.clear()
            _IPA_HINTS_CACHE[key] = pronunciation
            results.append(pronunciation)
        return results


_CJK_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]+|[A-Za-z0-9]+|[^\s]")


def _word_matches(source_text: str, language: Any = "") -> List[re.Match[str]]:
    raw_lang = (
        language.value if isinstance(language, Language) else str(language or "")
    ).strip().lower()
    if (
        source_text
        and not any(ch.isspace() for ch in source_text)
        and (
            raw_lang.startswith(("ja", "zh", "yue"))
            or any("\u3040" <= ch <= "\u9fff" for ch in source_text)
        )
    ):
        # For spaceless CJK text, split into word-like character runs rather than
        # collapsing the entire sentence into one token.
        return list(_CJK_CHAR_RE.finditer(source_text))
    return list(re.finditer(r"\S+", source_text))


def _span_from_item(
    item: Mapping[str, Any],
    *,
    sample_rate: int,
) -> Optional[Tuple[float, float]]:
    start_raw = item.get("start")
    end_raw = item.get("end")
    try:
        if start_raw is not None and end_raw is not None:
            start = float(start_raw)
            end = float(end_raw)
        else:
            start_sample = item.get("start_sample")
            end_sample = item.get("end_sample")
            if start_sample is None:
                return None
            rate = int(item.get("sample_rate") or sample_rate or 0)
            if rate <= 0:
                return None
            start = float(start_sample) / float(rate)
            end = (
                float(end_sample) / float(rate)
                if end_sample is not None
                else start
            )
    except (TypeError, ValueError):
        return None
    if not (np.isfinite(start) and np.isfinite(end)):
        return None
    start = max(0.0, start)
    end = max(start, end)
    return start, end


def _map_boundaries(expected: str, observed: str) -> Tuple[List[float], float]:
    matcher = SequenceMatcher(None, expected, observed, autojunk=False)
    boundaries: List[Optional[float]] = [None] * (len(expected) + 1)
    boundaries[0] = 0.0
    boundaries[len(expected)] = float(len(observed))
    matched = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            matched += i2 - i1
            count = i2 - i1
            for offset in range(count + 1):
                boundaries[i1 + offset] = float(j1 + offset)
        elif tag == "replace":
            span = i2 - i1
            if span > 0:
                for offset in range(span + 1):
                    boundaries[i1 + offset] = j1 + (j2 - j1) * (offset / span)
        elif tag == "delete":
            for position in range(i1, i2 + 1):
                boundaries[position] = float(j1)
        elif tag == "insert":
            if i1 > 0:
                boundaries[i1] = float(j2)
    last = 0.0
    for index, value in enumerate(boundaries):
        current = float(value) if value is not None else last
        if current < last:
            current = last
        if current > len(observed):
            current = float(len(observed))
        boundaries[index] = current
        last = current
    boundaries[0] = 0.0
    boundaries[len(expected)] = float(len(observed))
    ratio = matched / float(max(1, len(expected)))
    return [float(value) for value in boundaries], ratio


def _observed_time_start(
    boundary: float,
    char_start: Sequence[float],
    char_end: Sequence[float],
    total_start: float,
    total_end: float,
) -> float:
    count = len(char_start)
    if count == 0 or boundary >= count:
        return total_end
    if boundary <= 0:
        return total_start
    index = int(boundary)
    fraction = boundary - index
    if fraction <= 1e-9:
        return char_start[index]
    return char_start[index] + (char_end[index] - char_start[index]) * fraction


def _observed_time_end(
    boundary: float,
    char_start: Sequence[float],
    char_end: Sequence[float],
    total_start: float,
    total_end: float,
) -> float:
    count = len(char_start)
    if count == 0 or boundary <= 0:
        return total_start
    if boundary >= count:
        return total_end
    index = int(boundary)
    fraction = boundary - index
    if fraction <= 1e-9:
        return char_end[index - 1]
    return char_start[index] + (char_end[index] - char_start[index]) * fraction


def _fill_token_gaps(
    intervals: List[Optional[Tuple[float, float]]],
    weights: Sequence[float],
    *,
    total_start: float,
    total_end: float,
) -> List[Tuple[float, float]]:
    result: List[Optional[Tuple[float, float]]] = list(intervals)
    assigned = [index for index, value in enumerate(result) if value is not None]
    if not assigned:
        return _proportional_intervals(weights, total_start, total_end)
    # Clamp mapped intervals to stay monotonic and inside the audio span.
    previous_end = total_start
    for index in assigned:
        value = result[index]
        assert value is not None
        start = max(previous_end, min(total_end, value[0]))
        end = max(start, min(total_end, value[1]))
        result[index] = (start, end)
        previous_end = end
    # Fill unassigned runs using the surrounding assigned boundaries.
    index = 0
    total_words = len(result)
    while index < total_words:
        if result[index] is not None:
            index += 1
            continue
        run_start = index
        while index < total_words and result[index] is None:
            index += 1
        run_end = index
        prev_end = total_start
        for back in range(run_start - 1, -1, -1):
            if result[back] is not None:
                prev_end = result[back][1]  # type: ignore[index]
                break
        next_start = total_end
        for forward in range(run_end, total_words):
            if result[forward] is not None:
                next_start = result[forward][0]  # type: ignore[index]
                break
        if next_start < prev_end:
            next_start = prev_end
        run_weights = [
            max(1.0, float(weights[item])) for item in range(run_start, run_end)
        ]
        distributed = _proportional_intervals(run_weights, prev_end, next_start)
        for offset, interval in enumerate(distributed):
            result[run_start + offset] = interval
    return [value if value is not None else (total_start, total_start) for value in result]


def _proportional_intervals(
    weights: Sequence[float],
    start: float,
    end: float,
) -> List[Tuple[float, float]]:
    total_weight = float(sum(max(1e-6, float(weight)) for weight in weights)) or 1.0
    duration = max(0.0, float(end) - float(start))
    cursor = 0.0
    intervals: List[Tuple[float, float]] = []
    for weight in weights:
        token_weight = max(1e-6, float(weight))
        token_start = start + duration * (cursor / total_weight)
        cursor += token_weight
        token_end = start + duration * (cursor / total_weight)
        intervals.append((token_start, token_end))
    return intervals


_MIN_ALIGNMENT_CONFIDENCE = 0.35


def phoneme_words_to_tokens(
    words: Sequence[Mapping[str, Any]],
    text: str,
    *,
    offset: float = 0.0,
    sample_rate: int = 0,
    language: Any = "en-US",
    g2p_hints: Optional[Any] = None,
    require_g2p: bool = False,
    duration: float = 0.0,
) -> List[Dict[str, Any]]:
    """Map Kokoro phoneme timings onto written-word tokens for ``text``.

    Kokoro ``return_timestamps`` reports phoneme groups, not written words, so
    the group labels must never be emitted as user-visible token text.  Local
    G2P hints (eSpeak NG or Japanese fugashi/UniDic) are aligned to the observed
    phoneme groups with a monotonic sequence alignment, then the resulting
    character boundaries are converted back to each written word's span.
    Unmatched words are interpolated between neighbours.  When hints are
    unavailable or alignment is not confident, the observed span is distributed
    proportionally across the written words.
    """
    source_text = str(text or "")
    matches = _word_matches(source_text, language)
    if not matches:
        return []
    spans: List[Tuple[str, float, float]] = []
    for item in words or ():
        if not isinstance(item, Mapping):
            continue
        span = _span_from_item(item, sample_rate=int(sample_rate or 0))
        if span is None:
            continue
        label = str(item.get("word") or item.get("text") or "").strip()
        spans.append((label, span[0], span[1]))
    if not spans:
        if duration <= 0:
            return []
        spans = [("", 0.0, float(duration))]
    raw_intervals = [(start, end) for _label, start, end in spans]
    span_start = min(start for start, _end in raw_intervals)
    span_end = max(end for _start, end in raw_intervals)
    total_duration = max(0.0, span_end - span_start)
    if total_duration <= 1e-6:
        return fallback_chunk_tokens(
            source_text,
            start=span_start + offset,
            end=span_end + offset + max(0.5, len(source_text) * 0.05),
        )

    words_text = [match.group(0) for match in matches]
    weights = [max(1.0, len(word)) for word in words_text]

    # Normalize observed phoneme groups into timed character intervals.
    observed_chars: List[str] = []
    char_start: List[float] = []
    char_end: List[float] = []
    for label, start, end in spans:
        normalized = normalize_ipa(label)
        if not normalized:
            continue
        span_duration = max(0.0, end - start)
        count = len(normalized)
        for index, char in enumerate(normalized):
            observed_chars.append(char)
            char_start.append(start + span_duration * (index / count))
            char_end.append(start + span_duration * ((index + 1) / count))
    observed = "".join(observed_chars)

    hints: Optional[List[str]] = None
    if g2p_hints is not None:
        if callable(g2p_hints):
            raw_hints = g2p_hints(words_text)
        elif isinstance(g2p_hints, Mapping):
            raw_hints = [
                g2p_hints.get(index, g2p_hints.get(word, ""))
                for index, word in enumerate(words_text)
            ]
        else:
            raw_hints = list(g2p_hints)
        hints = [str(value or "") for value in raw_hints]
    elif not require_g2p:
        hints = local_ipa_hints(words_text, language)
    if hints is not None:
        if len(hints) < len(words_text):
            hints = hints + [""] * (len(words_text) - len(hints))
        elif len(hints) > len(words_text):
            hints = hints[: len(words_text)]
    expected_parts: List[str] = []
    ranges: List[Tuple[int, int]] = []
    cursor = 0
    for hint in hints or []:
        part = normalize_ipa(hint)
        ranges.append((cursor, cursor + len(part)))
        expected_parts.append(part)
        cursor += len(part)
    expected = "".join(expected_parts)

    aligned_intervals: Optional[List[Tuple[float, float]]] = None
    confidence = 0.0
    if expected and observed:
        boundaries, ratio = _map_boundaries(expected, observed)
        if ratio >= _MIN_ALIGNMENT_CONFIDENCE:
            total_start = char_start[0]
            total_end = char_end[-1]
            mapped: List[Optional[Tuple[float, float]]] = []
            for start_pos, end_pos in ranges:
                if end_pos <= start_pos:
                    mapped.append(None)
                    continue
                q_start = boundaries[start_pos]
                q_end = boundaries[end_pos]
                if q_end <= q_start + 1e-9:
                    mapped.append(None)
                    continue
                start_time = _observed_time_start(
                    q_start, char_start, char_end, total_start, total_end
                )
                end_time = _observed_time_end(
                    q_end, char_start, char_end, total_start, total_end
                )
                if end_time <= start_time:
                    mapped.append(None)
                else:
                    mapped.append((start_time, end_time))
            if any(value is not None for value in mapped):
                aligned_intervals = _fill_token_gaps(
                    mapped,
                    weights,
                    total_start=total_start,
                    total_end=total_end,
                )
                confidence = round(min(1.0, max(0.0, ratio)), 3)

    if aligned_intervals is not None:
        intervals = aligned_intervals
        source = "kokoro_phoneme_aligned"
    else:
        if len(raw_intervals) == len(matches):
            intervals = raw_intervals
        else:
            intervals = _proportional_intervals(weights, span_start, span_end)
        source = "kokoro_phoneme_fallback"
        confidence = 0.0

    tokens: List[Dict[str, Any]] = []
    previous_end = 0.0
    for index, match in enumerate(matches):
        start, end = intervals[index]
        start = max(previous_end, start)
        end = max(start, end)
        previous_end = end
        next_start = (
            matches[index + 1].start() if index + 1 < len(matches) else len(source_text)
        )
        whitespace = source_text[match.end():next_start]
        word = match.group(0)
        tokens.append(
            {
                "text": word,
                "word": word,
                "whitespace": whitespace,
                "start": round(max(0.0, start) + offset, 4),
                "end": round(max(start, end) + offset, 4),
                "confidence": confidence,
                "source": source,
            }
        )
    return tokens


def accumulate_timestamp_offsets(
    chunks: Sequence[Sequence[Mapping[str, Any]]],
    durations: Sequence[float],
    pauses: Optional[Sequence[float]] = None,
) -> List[Dict[str, Any]]:
    """Shift per-chunk tokens by cumulative durations and pauses.

    ``chunks`` is a sequence of token lists whose times are relative to the
    start of their own chunk. ``durations`` holds each chunk's duration in
    seconds and ``pauses`` optional silence inserted after each chunk.
    """
    result: List[Dict[str, Any]] = []
    cursor = 0.0
    for index, tokens in enumerate(chunks):
        duration = float(durations[index]) if index < len(durations) else 0.0
        for token in tokens:
            start = float(token.get("start") or 0.0)
            end = max(start, float(token.get("end") or start))
            result.append(
                {
                    **dict(token),
                    "start": round(cursor + start, 4),
                    "end": round(cursor + end, 4),
                }
            )
        cursor += max(0.0, duration)
        pause = float(pauses[index]) if pauses is not None and index < len(pauses) else 0.0
        cursor += max(0.0, pause)
    return result


class ForcedAlignmentCoordinator:
    """Run Qwen3 Forced Aligner alignments through the shared sidecar."""

    def __init__(
        self,
        *,
        client: Optional[AudioCppServerClient] = None,
        manager: Any = None,
        aligner_variant_id: str = ALIGNER_VARIANT_ID,
        aligner_path: Optional[Path | str] = None,
        aligner_model_id: Optional[str] = None,
        allow_fallback: bool = True,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self._client = client
        self._manager = manager
        self.aligner_variant_id = aligner_variant_id or ALIGNER_VARIANT_ID
        self.aligner_path = aligner_path
        self._model_id = aligner_model_id or ""
        self.allow_fallback = bool(allow_fallback)
        self._logger = logger or _log
        self._loaded = bool(client is not None and aligner_model_id)
        self._warnings: List[str] = []

    @property
    def warnings(self) -> List[str]:
        return list(self._warnings)

    def _sanitize(self, value: str) -> str:
        return sanitize_model_id(value)

    def ensure_loaded(self, *, cancel_event: Any = None) -> Tuple[AudioCppServerClient, str]:
        """Resolve/load the shared aligner model, or raise a clear action."""
        return self._load_aligner(cancel_event=cancel_event)

    def _not_installed_error(self, exc: BaseException) -> AlignerNotInstalledError:
        spec = aligner_model()
        return AlignerNotInstalledError(
            f"Word-level alignment needs the shared {spec.name} model, which is not "
            f"downloaded yet. Download {spec.id} from Models (one click), or "
            "continue with sentence-level subtitles.",
            variant_id=spec.id,
        )

    def _load_aligner(self, *, cancel_event: Any = None) -> Tuple[AudioCppServerClient, str]:
        if self._client is not None and self._model_id:
            return self._client, self._model_id
        if self._manager is None:
            try:
                from abogen.application.engines.audiocpp_manager import get_audiocpp_manager

                self._manager = get_audiocpp_manager()
            except Exception as exc:
                raise AlignerNotInstalledError(
                    "The shared Qwen3 Forced Aligner is not available. "
                    f"Download {self.aligner_variant_id} from Models."
                ) from exc
        try:
            client, model_id, _path, _spec = self._manager.prepare_model(
                engine_id="qwen3_forced_aligner",
                variant_id=self.aligner_variant_id,
                path=self.aligner_path,
                cancel_event=cancel_event,
                mode="offline",
            )
        except ModelNotFoundError as exc:
            raise self._not_installed_error(exc) from exc
        except AudioCppRequestCancelled:
            raise
        except AudioCppServerError as exc:
            lowered = str(exc).lower()
            if any(token in lowered for token in ("not installed", "not found", "no .gguf", "weights")):
                raise self._not_installed_error(exc) from exc
            raise AlignmentError(str(exc)) from exc
        except Exception as exc:
            lowered = str(exc).lower()
            if any(token in lowered for token in ("not installed", "not found", "weights")):
                raise self._not_installed_error(exc) from exc
            raise AlignmentError(str(exc)) from exc
        self._client = client
        self._model_id = model_id or self._sanitize(self.aligner_variant_id)
        self._loaded = True
        return client, self._model_id

    def unload(self, *, cancel_event: Any = None) -> None:
        """Release the forced aligner from VRAM so it never stays idle or with TTS.

        Unloading is best effort: cleanup must not mask a synthesis error or a
        cancellation. The coordinator's cached client state is cleared even
        when the server request fails.
        """
        client = self._client
        model_id = self._model_id
        manager = self._manager
        try:
            active_info_fn = getattr(manager, "active_model_info", None) if manager is not None else None
            if callable(active_info_fn):
                active_spec, active_variant = active_info_fn()
                active_variant = str(active_variant or "")
            else:
                active_spec = getattr(manager, "_active_spec", None) if manager is not None else None
                active_variant = (
                    str(getattr(manager, "_active_variant_id", "") or "")
                    if manager is not None
                    else ""
                )
            aligner_active = bool(
                getattr(active_spec, "is_aligner", False)
                or (
                    active_variant
                    and active_variant in {self.aligner_variant_id, model_id}
                )
            )
            if manager is not None and aligner_active:
                unload_active = getattr(manager, "unload_active_model", None)
                if callable(unload_active):
                    unload_active()
            elif client is not None and model_id:
                unload_models = getattr(client, "unload_models", None)
                if callable(unload_models):
                    try:
                        unload_models([model_id], cancel_event=cancel_event)
                    except TypeError:
                        unload_models([model_id])
        except Exception as exc:
            self._logger.warning("Could not unload the forced aligner: %s", exc)
        finally:
            self._client = None
            self._model_id = ""
            self._loaded = False

    def _call_align(
        self,
        audio: bytes,
        text: str,
        language: str,
        *,
        cancel_event: Any = None,
    ) -> AudioCppAlignmentResult:
        client, model_id = self._load_aligner(cancel_event=cancel_event)
        try:
            return client.align(
                model_id,
                audio,
                text,
                aligner_language_code(language),
                cancel_event=cancel_event,
            )
        except AudioCppRequestCancelled:
            raise
        except AudioCppServerError as exc:
            lowered = str(exc).lower()
            if int(getattr(exc, "status_code", 0) or 0) == 404 or any(
                token in lowered for token in ("not installed", "not found", "unknown model")
            ):
                raise self._not_installed_error(exc) from exc
            raise AlignmentError(str(exc)) from exc

    def _align_bytes(
        self,
        audio_bytes: bytes,
        text: str,
        language: Any,
        *,
        offset: float = 0.0,
        cancel_event: Any = None,
        retry_with_16k: bool = True,
    ) -> AlignmentResult:
        sample_rate, _channels, duration = wav_info(audio_bytes)
        if sample_rate <= 0:
            samples, sample_rate = decode_wav_pcm(audio_bytes)
            duration = len(samples) / float(sample_rate or 1)
        result = self._call_align(audio_bytes, text, language, cancel_event=cancel_event)
        words = _extract_words_seconds(result, input_sample_rate=sample_rate)
        invalid, reason = _timestamps_look_wrong(words, duration)
        resampled = False
        warning = ""
        if invalid and retry_with_16k and sample_rate != ALIGNMENT_RETRY_SAMPLE_RATE:
            warning = (
                f"Alignment timestamps looked inconsistent with the WAV duration "
                f"({reason}); retrying with a {ALIGNMENT_RETRY_SAMPLE_RATE} Hz temporary input."
            )
            self._logger.warning(warning)
            self._warnings.append(warning)
            samples, _rate = decode_wav_pcm(audio_bytes)
            target_rate = ALIGNMENT_RETRY_SAMPLE_RATE
            if len(samples) and sample_rate != target_rate:
                resampled_samples = resample_audio_array(samples, sample_rate, target_rate)
            else:
                resampled_samples = samples
            retry_bytes = encode_wav_samples(resampled_samples, target_rate)
            retry_result = self._call_align(retry_bytes, text, language, cancel_event=cancel_event)
            words = _extract_words_seconds(retry_result, input_sample_rate=target_rate)
            invalid, retry_reason = _timestamps_look_wrong(words, duration)
            resampled = True
            if invalid:
                warning = (
                    f"Alignment timestamps still looked inconsistent after resampling "
                    f"to {target_rate} Hz ({retry_reason}); clamping to the audio duration."
                )
                self._logger.warning(warning)
                self._warnings.append(warning)
            else:
                warning = (
                    "Aligner timestamps exceeded or undershot the WAV duration; "
                    "automatically retried with a 16 kHz temporary input."
                )
        elif invalid:
            warning = (
                f"Alignment timestamps looked inconsistent with the WAV duration "
                f"({reason}); clamping timestamps to the audio duration."
            )
            self._logger.warning(warning)
            self._warnings.append(warning)
        clamped = _clamp_words(words, duration=duration, offset=offset)
        # Clamped words already carry the global offset.
        tokens = words_to_tokens(clamped, text, offset=0.0)
        return AlignmentResult(
            tokens=tokens,
            words=clamped,
            mode="aligned",
            warning=warning,
            language=aligner_language_code(language),
            resampled_to_16k=resampled,
        )

    def align(
        self,
        audio: Any,
        text: str,
        language: Any = "en-US",
        *,
        sample_rate: int = 0,
        offset: float = 0.0,
        cancel_event: Any = None,
        fallback: Optional[bool] = None,
    ) -> AlignmentResult:
        """Align ``audio`` (WAV bytes or sample array) to ``text``.

        Raises :class:`AlignerNotInstalledError` unless ``fallback`` (or the
        coordinator's ``allow_fallback``) requests chunk-level fallback.
        """
        use_fallback = self.allow_fallback if fallback is None else bool(fallback)
        clean_text = str(text or "").strip()
        if not clean_text:
            return AlignmentResult(tokens=[], words=[], mode="aligned")
        if cancel_event is not None and getattr(cancel_event, "is_set", lambda: False)():
            raise AudioCppRequestCancelled("The audio.cpp request was cancelled.")
        try:
            if isinstance(audio, (bytes, bytearray)):
                audio_bytes = bytes(audio)
                duration = wav_info(audio_bytes)[2]
            else:
                samples = to_float32(audio).reshape(-1)
                rate = int(sample_rate or 0)
                if rate <= 0:
                    raise AlignmentError("A positive sample rate is required for alignment.")
                audio_bytes = encode_wav_samples(samples, rate)
                duration = len(samples) / float(rate)
            return self._align_bytes(
                audio_bytes,
                clean_text,
                language,
                offset=offset,
                cancel_event=cancel_event,
            )
        except AlignerNotInstalledError as exc:
            if not use_fallback:
                raise
            warning = str(exc)
            self._warnings.append(warning)
            self._logger.warning("Falling back to chunk-level subtitles: %s", warning)
            return AlignmentResult(
                tokens=fallback_chunk_tokens(
                    clean_text,
                    start=offset,
                    end=offset + max(0.5, self._audio_duration(audio, sample_rate)),
                ),
                words=[],
                mode="chunk_fallback",
                warning=warning,
                language=aligner_language_code(language),
            )
        except AlignmentError as exc:
            if not use_fallback:
                raise
            warning = f"Forced alignment failed; using chunk-level subtitles: {exc}"
            self._warnings.append(warning)
            self._logger.warning(warning)
            return AlignmentResult(
                tokens=fallback_chunk_tokens(
                    clean_text,
                    start=offset,
                    end=offset + max(0.5, self._audio_duration(audio, sample_rate)),
                ),
                words=[],
                mode="chunk_fallback",
                warning=warning,
                language=aligner_language_code(language),
            )

    @staticmethod
    def _audio_duration(audio: Any, sample_rate: int = 0) -> float:
        if isinstance(audio, (bytes, bytearray)):
            try:
                return float(wav_info(bytes(audio))[2])
            except Exception:
                return 0.0
        if audio is None:
            return 0.0
        rate = int(sample_rate or sample_rate_from_audio(audio) or 0)
        if rate <= 0:
            return 0.0
        try:
            return len(to_float32(audio).reshape(-1)) / float(rate)
        except Exception:
            return 0.0

    def align_chunk(
        self,
        audio: Any,
        sample_rate: int,
        text: str,
        language: Any = "en-US",
        *,
        offset: float = 0.0,
        cancel_event: Any = None,
        fallback: Optional[bool] = None,
    ) -> List[Dict[str, Any]]:
        """Return aligned tokens for one chunk, shifted by ``offset`` seconds."""
        return self.align(
            audio,
            text,
            language,
            sample_rate=sample_rate,
            offset=offset,
            cancel_event=cancel_event,
            fallback=fallback,
        ).tokens

    def align_sequence(
        self,
        segments: Sequence[Any],
        language: Any = "en-US",
        *,
        cancel_event: Any = None,
        fallback: Optional[bool] = None,
        vad_pauses: Optional[Sequence[float]] = None,
    ) -> AlignmentSequenceResult:
        """Align multiple synthesized chunks, accumulating global offsets."""
        result = AlignmentSequenceResult()
        cursor = 0.0
        for index, segment in enumerate(segments):
            if isinstance(segment, Mapping):
                audio = segment.get("audio")
                rate = int(
                    segment.get("sample_rate")
                    or segment.get("rate")
                    or sample_rate_from_audio(audio)
                    or 0
                )
                text = str(segment.get("text") or segment.get("graphemes") or "")
                pause_after = float(segment.get("pause_after") or segment.get("silence_after") or 0.0)
                explicit_offset = segment.get("offset")
            elif isinstance(segment, (tuple, list)) and len(segment) >= 3:
                audio, rate, text = segment[0], int(segment[1] or 0), str(segment[2])
                pause_after = float(segment[3]) if len(segment) > 3 else 0.0
                explicit_offset = None
            else:
                audio = getattr(segment, "audio", None)
                rate = int(getattr(segment, "sample_rate", 0) or sample_rate_from_audio(audio) or 0)
                text = str(getattr(segment, "graphemes", "") or getattr(segment, "text", "") or "")
                pause_after = float(getattr(segment, "pause_after", 0.0) or 0.0)
                explicit_offset = getattr(segment, "offset", None)
            if vad_pauses is not None and index < len(vad_pauses):
                pause_after = max(pause_after, float(vad_pauses[index] or 0.0))
            chunk_offset = float(explicit_offset) if explicit_offset is not None else cursor
            if isinstance(audio, (bytes, bytearray)):
                duration = wav_info(bytes(audio))[2]
                if not rate:
                    rate = wav_info(bytes(audio))[0]
            elif audio is not None:
                samples = to_float32(audio).reshape(-1)
                duration = len(samples) / float(rate or 1)
            else:
                duration = 0.0
                samples = None
            if not str(text or "").strip() or audio is None:
                cursor = max(cursor, chunk_offset + duration + pause_after)
                continue
            alignment = self.align(
                audio,
                text,
                language,
                sample_rate=rate,
                offset=chunk_offset,
                cancel_event=cancel_event,
                fallback=fallback,
            )
            result.tokens.extend(alignment.tokens)
            result.chunk_offsets.append(
                {
                    "index": index,
                    "offset": round(chunk_offset, 4),
                    "duration": round(duration, 4),
                    "next_offset": round(chunk_offset + duration + pause_after, 4),
                    "mode": alignment.mode,
                }
            )
            if alignment.warning:
                result.warnings.append(alignment.warning)
            if alignment.mode != "aligned" and result.mode == "aligned":
                result.mode = alignment.mode
            cursor = max(chunk_offset + duration + pause_after, cursor)
        return result


def sample_rate_from_audio(audio: Any) -> int:
    """Return the sample rate encoded on a WAV payload or audio wrapper."""
    if isinstance(audio, (bytes, bytearray)):
        try:
            return int(wav_info(bytes(audio))[0])
        except Exception:
            return 0
    if isinstance(audio, Mapping):
        for key in ("sample_rate", "rate", "sr"):
            value = audio.get(key)
            if isinstance(value, (int, float)) and value > 0:
                return int(value)
    for attribute in ("sample_rate", "rate", "sr"):
        try:
            value = getattr(audio, attribute, None)
        except Exception:
            continue
        if isinstance(value, (int, float)) and value > 0:
            return int(value)
    return 0


def project_tokens_to_display_text(
    timed_words: Sequence[Mapping[str, Any]],
    display_text: str,
    *,
    total_duration: float = 0.0,
) -> List[Dict[str, Any]]:
    """Map word timings from normalized spoken text back onto original display prose.

    Preserves exact display tokens (e.g. ``"Dr."``, ``"$12.50"``) while keeping
    real audio-synced boundaries on matching anchors and interpolating smoothly
    across expanded abbreviations or numbers.
    """
    source = str(display_text or "").strip()
    if not source:
        return []
    display_matches = list(re.finditer(r"\S+", source))
    if not display_matches:
        return []
    display_words = [m.group(0) for m in display_matches]
    weights = [max(1.0, len(w)) for w in display_words]

    clean_timed: List[Tuple[str, float, float]] = []
    for item in timed_words or ():
        if not isinstance(item, Mapping):
            continue
        text = str(item.get("text") or item.get("word") or "").strip()
        if not text:
            continue
        s = max(0.0, _safe_float(item.get("start"), 0.0))
        e = max(s, _safe_float(item.get("end"), s))
        clean_timed.append((text, s, e))

    if not clean_timed:
        end_time = max(0.0, float(total_duration or 0.0))
        intervals = _proportional_intervals(weights, 0.0, end_time)
        return [
            {"text": word, "start": round(s, 3), "end": round(max(s, e), 3)}
            for word, (s, e) in zip(display_words, intervals)
        ]

    span_start = clean_timed[0][1]
    span_end = max(clean_timed[-1][2], float(total_duration or 0.0) if total_duration else clean_timed[-1][2])

    def _norm_word(token: str) -> str:
        return re.sub(r"[^\w]+", "", token, flags=re.UNICODE).lower()

    disp_norm = [_norm_word(w) for w in display_words]
    timed_norm = [_norm_word(w) for w, _s, _e in clean_timed]

    if disp_norm == timed_norm:
        return [
            {"text": word, "start": round(s, 3), "end": round(max(s, e), 3)}
            for word, (_tw, s, e) in zip(display_words, clean_timed)
        ]

    # Monotonic anchor alignment from display words -> spoken words.
    intervals_opt: List[Optional[Tuple[float, float]]] = [None] * len(display_words)
    matcher = SequenceMatcher(None, disp_norm, timed_norm, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                intervals_opt[i1 + offset] = (
                    clean_timed[j1 + offset][1],
                    clean_timed[j1 + offset][2],
                )
        elif tag == "replace" and (i2 - i1) > 0 and (j2 - j1) > 0:
            rep_start = clean_timed[j1][1]
            rep_end = max(rep_start, clean_timed[j2 - 1][2])
            rep_weights = weights[i1:i2]
            for offset, pair in enumerate(
                _proportional_intervals(rep_weights, rep_start, rep_end)
            ):
                intervals_opt[i1 + offset] = pair

    filled = _fill_token_gaps(
        intervals_opt,
        weights,
        total_start=span_start,
        total_end=max(span_start, span_end),
    )
    out: List[Dict[str, Any]] = []
    prev_end = 0.0
    for word, (s, e) in zip(display_words, filled):
        s_clamped = max(prev_end, s)
        e_clamped = max(s_clamped, e)
        prev_end = e_clamped
        out.append({"text": word, "start": round(s_clamped, 3), "end": round(e_clamped, 3)})
    return out


__all__ = [
    "ALIGNER_VARIANT_ID",
    "ALIGNMENT_RETRY_SAMPLE_RATE",
    "AlignmentError",
    "AlignmentResult",
    "AlignmentSequenceResult",
    "AlignerNotInstalledError",
    "ForcedAlignmentCoordinator",
    "accumulate_timestamp_offsets",
    "aligner_language_code",
    "encode_wav_samples",
    "fallback_chunk_tokens",
    "local_ipa_hints",
    "normalize_ipa",
    "phoneme_words_to_tokens",
    "project_tokens_to_display_text",
    "sample_rate_from_audio",
    "words_to_tokens",
]
