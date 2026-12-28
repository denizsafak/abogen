"""In-memory Listen-Only reader session manager with 3-sentence lookahead synthesis.

Never writes audio, text, cache files, database records, library entries,
or ``.abogen.json`` sidecars. All synthesized WAV buffers and playback cursor
state live strictly in RAM for the duration of the active Reader session.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

import numpy as np

from abogen.application.engines.selection import resolve_variant_for_voice
from abogen.application.events import (
    EphemeralSentenceEvent,
    EphemeralSessionEvent,
    EventBus,
)
from abogen.application.live_stream import _extract_words
from abogen.domain.engine_manifest import get_engine
from abogen.application.memory_audio import (
    _apply_cosine_fades,
    encode_pcm_to_wav_bytes,
    polish_sentence_pcm,
)
from abogen.domain.audio_helpers import to_float32
from abogen.domain.device import select_device as _select_device
from abogen.domain.enums import Language
from abogen.domain.split_pattern import get_split_pattern
from abogen.domain.voice_utils import resolve_voice_target, split_speaker_reference

LOOKAHEAD_SENTENCES = 3
_MAX_SENTENCE_CHARS = 360

#: Privacy/resource bounds for RAM-only sessions. Abandoned sessions are
#: closed after the idle TTL and new sessions are capped by count and text.
SESSION_IDLE_TTL_SECONDS = 30 * 60.0
MAX_ACTIVE_SESSIONS = 8
MAX_TOTAL_TEXT_CHARS = 2_000_000

_logger = logging.getLogger("abogen.listen_only")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…。！？])\s+")
_CJK_SENTENCE_END_RE = re.compile(r"(?<=[。！？…])")
_PUA_AND_CTRL_RE = re.compile(
    r"[\uE000-\uF8FF\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200d\ufeff]"
)
_BULLET_LINE_RE = re.compile(r"^[•●▪◦■‣⁃]\s+")
_BULLET_PREFIX_TTS_RE = re.compile(r"^[•●▪◦■‣⁃\*]+\s+")
_NUMBERED_HEADING_RE = re.compile(r"^\d+(?:\.\d+)*\.?\s+[A-Z]")
_SPEAKABLE_RE = re.compile(r"[^\W_]", flags=re.UNICODE)
_ABBREVIATIONS = frozenset(
    {
        "mr.",
        "mrs.",
        "ms.",
        "dr.",
        "prof.",
        "sr.",
        "jr.",
        "st.",
        "vs.",
        "etc.",
        "e.g.",
        "i.e.",
        "fig.",
        "no.",
        "vol.",
        "ch.",
        "p.",
        "pp.",
        "u.s.",
        "u.k.",
    }
)
_NUMBER_TOKEN_RE = re.compile(r"^\d+(?:\.\d+)*\.$")
_SINGLE_INITIAL_RE = re.compile(r"^[A-Z]\.$")


class ListenOnlyLimitError(ValueError):
    """Raised when a Listen-Only request exceeds a resource/privacy bound."""

    def __init__(self, message: str, *, status_code: int = 429) -> None:
        super().__init__(message)
        self.status_code = int(status_code)


def _clean_display_text(text: str) -> str:
    """Strip Private Use Area/control characters and normalize horizontal spaces."""
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    raw = _PUA_AND_CTRL_RE.sub("", raw)
    lines = [re.sub(r"[^\S\n]+", " ", line).strip() for line in raw.split("\n")]
    return "\n".join(lines)


def _has_speakable_content(text: str) -> bool:
    """Return True only when text contains at least one letter or digit."""
    return bool(text and _SPEAKABLE_RE.search(text))


def _strip_bullet_prefix_for_tts(text: str) -> str:
    """Remove stray glyphs and leading bullet symbols before speech synthesis."""
    cleaned = _PUA_AND_CTRL_RE.sub("", text or "")
    cleaned = re.sub(r"[^\S\n]+", " ", cleaned).strip()
    cleaned = _BULLET_PREFIX_TTS_RE.sub("", cleaned).strip()
    return cleaned


def _should_keep_together(token: str, *, is_start_of_buffer: bool = False) -> bool:
    """Return True when a period-terminated token should not end a sentence."""
    stripped = token.lstrip("\"'“”‘’([{").rstrip("\"'“”‘’)]}")
    if not stripped:
        return False
    lower = stripped.lower()
    if lower in _ABBREVIATIONS:
        return True
    if is_start_of_buffer and _NUMBER_TOKEN_RE.match(stripped):
        return True
    if _SINGLE_INITIAL_RE.match(stripped):
        return True
    return False


def _split_paragraph_sentences(paragraph: str) -> List[str]:
    """Split a paragraph into sentences without breaking numbering or abbreviations."""
    para = " ".join((paragraph or "").split())
    if not para:
        return []
    # First split strictly on CJK sentence terminators that do not require spaces.
    cjk_pieces: List[str] = []
    for piece in _CJK_SENTENCE_END_RE.split(para):
        cleaned = piece.strip()
        if cleaned:
            cjk_pieces.append(cleaned)

    out: List[str] = []
    for piece in cjk_pieces:
        raw_parts = _SENTENCE_SPLIT_RE.split(piece)
        buf = ""
        for part in raw_parts:
            seg = part.strip()
            if not seg:
                continue
            if not buf:
                buf = seg
                continue
            buf_tokens = buf.split(" ")
            last_token = buf_tokens[-1]
            if last_token.endswith(".") and _should_keep_together(
                last_token, is_start_of_buffer=(len(buf_tokens) == 1)
            ):
                buf = f"{buf} {seg}"
            else:
                out.append(buf)
                buf = seg
        if buf:
            out.append(buf)
    return out


def _split_long_sentence(text: str, limit: int = _MAX_SENTENCE_CHARS) -> List[str]:
    clean = " ".join(text.split())
    if not clean:
        return []
    if len(clean) <= limit:
        return [clean]
    parts: List[str] = []
    remaining = clean
    while len(remaining) > limit:
        window = remaining[:limit]
        split_at = max(
            window.rfind("; "),
            window.rfind(", "),
            window.rfind(" - "),
            window.rfind(" "),
        )
        if split_at < limit // 3:
            split_at = limit
        chunk = remaining[:split_at].strip()
        if chunk:
            parts.append(chunk)
        remaining = remaining[split_at:].strip()
    if remaining:
        parts.append(remaining)
    return parts


def split_chapter_into_paragraph_sentences(
    text: str, *, replace_single_newlines: bool = True
) -> List[Tuple[str, int]]:
    """Split chapter prose into ``(sentence, paragraph_index)`` pairs.

    Preserves paragraph boundaries across blank lines, bullet items, numbered
    headings, and colon-introduced lists while avoiding false breaks on list
    numbers and common abbreviations.
    """
    cleaned = _clean_display_text(text)
    if not cleaned:
        return []

    raw_blocks = re.split(r"\n\s*\n+", cleaned)
    logical_paragraphs: List[str] = []

    for block in raw_blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        if not replace_single_newlines:
            logical_paragraphs.extend(lines)
            continue
        current: List[str] = []
        for line in lines:
            is_bullet = bool(_BULLET_LINE_RE.match(line))
            is_heading = bool(_NUMBERED_HEADING_RE.match(line))
            if is_bullet or is_heading:
                if current:
                    logical_paragraphs.append(" ".join(current))
                    current.clear()
                current.append(line)
                if is_heading and len(line) <= 80 and not line.endswith((".", "!", "?", "…")):
                    logical_paragraphs.append(" ".join(current))
                    current.clear()
                continue
            if current and current[-1].endswith(":"):
                logical_paragraphs.append(" ".join(current))
                current.clear()
            current.append(line)
        if current:
            logical_paragraphs.append(" ".join(current))

    results: List[Tuple[str, int]] = []
    para_idx = 0
    for para in logical_paragraphs:
        emitted_in_para = False
        for piece in _split_paragraph_sentences(para):
            for chunk in _split_long_sentence(piece):
                if _has_speakable_content(chunk):
                    results.append((chunk, para_idx))
                    emitted_in_para = True
        if emitted_in_para:
            para_idx += 1
    return results


def split_chapter_into_sentences(text: str) -> List[str]:
    """Split chapter prose into playable sentences without losing text order."""
    return [sent for sent, _ in split_chapter_into_paragraph_sentences(text)]


def _parse_language(raw: str) -> Language:
    cleaned = (raw or "en-US").strip()
    for lang in Language:
        if lang.value.lower() == cleaned.lower() or lang.name.lower() == cleaned.lower():
            return lang
    short = cleaned.split("-")[0].lower()
    for lang in Language:
        if lang.value.lower().startswith(short):
            return lang
    return Language.EN_US


@dataclass
class EphemeralSentence:
    id: int
    chapter_index: int
    text: str
    paragraph_index: int = 0
    status: str = "pending"  # pending | generating | ready | error
    duration: Optional[float] = None
    words: Optional[List[Dict[str, Any]]] = None
    error: Optional[str] = None
    audio_bytes: Optional[bytes] = field(default=None, repr=False)

    def to_dto(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "chapter_index": self.chapter_index,
            "paragraph_index": self.paragraph_index,
            "text": self.text,
            "status": self.status,
            "duration": self.duration,
            "words": self.words,
            "error": self.error,
        }


@dataclass
class EphemeralSession:
    session_id: str
    title: str
    author: str
    tts_provider: str
    tts_model: str
    voice: str
    language: str
    speed: float
    supertonic_total_steps: int
    chapters: List[Dict[str, Any]]
    sentences: List[EphemeralSentence]
    cursor_index: int = 0
    paused: bool = False
    generation_epoch: int = 1
    closed: bool = False
    use_gpu: bool = True
    replace_single_newlines: bool = True
    word_substitutions: Optional[Dict[str, Any]] = None
    normalize_chapter_opening_caps: bool = False
    source_path: Optional[str] = None
    book_id: Optional[str] = None
    total_chars: int = 0
    last_activity_at: float = 0.0
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    runtime: Optional["_SessionRuntime"] = field(default=None, repr=False)
    runtime_lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def to_manifest(self) -> Dict[str, Any]:
        with self.lock:
            payload: Dict[str, Any] = {
                "session_id": self.session_id,
                "title": self.title,
                "author": self.author,
                "tts_provider": self.tts_provider,
                "tts_model": self.tts_model,
                "voice": self.voice,
                "language": self.language,
                "speed": self.speed,
                "cursor_index": self.cursor_index,
                "paused": self.paused,
                "chapters": [dict(c) for c in self.chapters],
                "sentences": [s.to_dto() for s in self.sentences],
            }
            if self.source_path is not None:
                payload["source_path"] = self.source_path
            if self.book_id is not None:
                payload["book_id"] = self.book_id
            return payload


@dataclass
class _SessionRuntime:
    """Resolved per-session synthesis runtime cached for listen-only playback."""

    signature: Tuple[Any, ...]
    provider: str
    voice_spec: str
    voice_choice: Any
    lang: Any
    lang_value: str
    speed: float
    steps: int
    tts_model: str
    split_pattern: str
    device: str
    kind: str  # kokoro | supertonic | direct | resident
    selection: Any = None
    resident: bool = False
    pipeline: Any = None
    shared_pipeline: bool = False
    tts_context: Optional[Any] = None


def _session_runtime_signature(session: EphemeralSession) -> Tuple[Any, ...]:
    return (
        session.tts_provider,
        session.tts_model,
        session.voice,
        session.language,
        session.speed,
        session.supertonic_total_steps,
        session.use_gpu,
    )


def _dispose_runtime(runtime: Optional[_SessionRuntime]) -> None:
    if runtime is None:
        return
    pipeline = runtime.pipeline
    if pipeline is None or runtime.shared_pipeline:
        return
    dispose = getattr(pipeline, "dispose", None)
    if callable(dispose):
        try:
            dispose()
        except Exception:
            pass


def _dispose_session_runtime(session: EphemeralSession) -> None:
    with session.runtime_lock:
        runtime = session.runtime
        session.runtime = None
    _dispose_runtime(runtime)


def _build_session_runtime(
    session: EphemeralSession, signature: Tuple[Any, ...]
) -> _SessionRuntime:
    provider = (session.tts_provider or "kokoro").strip().lower()
    voice_spec = session.voice or "af_heart"
    lang = _parse_language(session.language)
    speed = float(session.speed or 1.0)
    steps = int(session.supertonic_total_steps or 8)
    tts_model = (session.tts_model or "").strip()
    use_gpu = bool(session.use_gpu)

    profile_name, _ = split_speaker_reference(voice_spec)
    if profile_name:
        try:
            from abogen.application.voice_preview import _load_normalized_profiles

            normalized_profiles = _load_normalized_profiles()
        except Exception:
            normalized_profiles = {}
        if profile_name in normalized_profiles:
            res_provider, res_spec, res_speed, res_steps = resolve_voice_target(
                voice_spec,
                normalized_profiles,
                job_voice=voice_spec,
                job_tts_provider=provider,
                job_supertonic_total_steps=steps,
                job_speed=speed,
            )
            provider = res_provider or provider
            voice_spec = res_spec
            if res_speed is not None:
                speed = res_speed
            if res_steps is not None:
                steps = res_steps

    split_pattern = get_split_pattern(lang, "Disabled")
    lang_value = lang.value if hasattr(lang, "value") else str(lang)

    tts_context: Optional[Any] = None
    try:
        from abogen.domain.normalization import build_tts_context

        tts_context = build_tts_context(language=lang, subtitle="Disabled")
    except Exception:
        tts_context = None

    manifest_engine = get_engine(provider)
    if manifest_engine is not None:
        device = _select_device() if use_gpu else "cpu"
        voice_choice: Any = voice_spec
        if provider == "kokoro" and voice_spec and ("(" in voice_spec or "+" in voice_spec or "*" in voice_spec):
            try:
                from abogen.domain.voice_mixer import (
                    coerce_legacy_mix_expression,
                    serialize_mix_expression,
                )

                voice_choice = serialize_mix_expression(
                    coerce_legacy_mix_expression(voice_spec)
                )
            except Exception:
                voice_choice = voice_spec
        selection = resolve_variant_for_voice(
            provider, str(voice_choice), tts_model, language=lang
        )
        return _SessionRuntime(
            signature=signature,
            provider=provider,
            voice_spec=voice_spec,
            voice_choice=voice_choice,
            lang=lang,
            lang_value=lang_value,
            speed=speed,
            steps=steps,
            tts_model=tts_model,
            split_pattern=split_pattern,
            device=device,
            kind="resident",
            selection=selection,
            resident=True,
            tts_context=tts_context,
        )

    if provider == "kokoro":
        from abogen.application.voice_preview import get_preview_pipeline

        preferred = _select_device() if use_gpu else "cpu"
        try:
            pipeline = get_preview_pipeline(lang, preferred)
            uses_gpu = preferred != "cpu"
            device = preferred
        except Exception:
            pipeline = get_preview_pipeline(lang, "cpu")
            uses_gpu = False
            device = "cpu"
        voice_choice: Any = voice_spec
        if voice_spec and ("(" in voice_spec or "+" in voice_spec):
            from abogen.domain.voice_loader import resolve_voice

            voice_choice = resolve_voice(voice_spec, pipeline, uses_gpu)
        return _SessionRuntime(
            signature=signature,
            provider=provider,
            voice_spec=voice_spec,
            voice_choice=voice_choice,
            lang=lang,
            lang_value=lang_value,
            speed=speed,
            steps=steps,
            tts_model=tts_model,
            split_pattern=split_pattern,
            device=device,
            kind="kokoro",
            pipeline=pipeline,
            shared_pipeline=True,
            tts_context=tts_context,
        )

    if provider == "supertonic":
        from abogen.tts_plugin.utils import create_pipeline

        pipeline = create_pipeline("supertonic", language=lang)
        return _SessionRuntime(
            signature=signature,
            provider=provider,
            voice_spec=voice_spec,
            voice_choice=voice_spec,
            lang=lang,
            lang_value=lang_value,
            speed=speed,
            steps=steps,
            tts_model=tts_model,
            split_pattern=split_pattern,
            device="cpu",
            kind="supertonic",
            pipeline=pipeline,
            tts_context=tts_context,
        )

    device = "cpu"
    if use_gpu:
        try:
            device = _select_device()
        except Exception:
            device = "cpu"

    from abogen.tts_plugin.utils import create_pipeline

    pipeline = create_pipeline(
        provider,
        language=lang,
        device=device,
        model=tts_model or None,
    )
    return _SessionRuntime(
        signature=signature,
        provider=provider,
        voice_spec=voice_spec,
        voice_choice=voice_spec,
        lang=lang,
        lang_value=lang_value,
        speed=speed,
        steps=steps,
        tts_model=tts_model,
        split_pattern=split_pattern,
        device=device,
        kind="direct",
        pipeline=pipeline,
        tts_context=tts_context,
    )


def _resolve_session_runtime(session: EphemeralSession) -> _SessionRuntime:
    with session.runtime_lock:
        while True:
            with session.lock:
                if session.closed:
                    raise InterruptedError("Synthesis cancelled")
                signature = _session_runtime_signature(session)
                cached = session.runtime
            if cached is not None and cached.signature == signature:
                return cached
            runtime = _build_session_runtime(session, signature)
            with session.lock:
                if session.closed:
                    changed = True
                    closed = True
                else:
                    closed = False
                    changed = _session_runtime_signature(session) != signature
            if closed:
                _dispose_runtime(runtime)
                raise InterruptedError("Synthesis cancelled")
            if changed:
                _dispose_runtime(runtime)
                continue
            old = session.runtime
            session.runtime = runtime
            _dispose_runtime(old)
            return runtime


def _prepare_sentence_text(
    text: str, runtime: _SessionRuntime, cancel_event: threading.Event
) -> str:
    if cancel_event.is_set():
        raise InterruptedError("Synthesis cancelled")
    source_text = _strip_bullet_prefix_for_tts(text)
    if not _has_speakable_content(source_text):
        return ""
    if runtime.tts_context is not None:
        try:
            source_text = runtime.tts_context.normalize(source_text)
        except Exception:
            pass
    elif runtime.provider == "kokoro":
        try:
            from abogen.domain.normalization.kokoro_text_normalization import normalize_for_pipeline

            source_text = normalize_for_pipeline(source_text)
        except Exception:
            pass
    source_text = _PUA_AND_CTRL_RE.sub("", source_text).strip()
    if not _has_speakable_content(source_text):
        return ""
    return source_text


def _silent_sentence_result(
    provider: str, duration_s: float = 0.15
) -> Tuple[bytes, float, Optional[List[Dict[str, Any]]]]:
    from abogen.domain.gguf_registry import sample_rate_for_engine

    sample_rate = sample_rate_for_engine(provider) or 24000
    n_samples = max(1, int(round(sample_rate * max(0.05, duration_s))))
    wav_bytes = encode_pcm_to_wav_bytes(np.zeros(n_samples, dtype=np.float32), sample_rate)
    return wav_bytes, round(n_samples / float(sample_rate), 3), None


def _call_payload(runtime: _SessionRuntime, text: str) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "text": text,
        "voice": runtime.voice_choice,
        "speed": runtime.speed,
        "split_pattern": runtime.split_pattern,
    }
    if runtime.provider == "supertonic":
        payload["total_steps"] = runtime.steps
    if runtime.provider == "kokoro":
        payload["align_words"] = True
    return payload


def _run_pipeline_calls(
    pipeline: Any,
    calls: List[Dict[str, Any]],
    *,
    batch: bool,
    cancel_event: threading.Event,
) -> Dict[int, List[Any]]:
    grouped: Dict[int, List[Any]] = {}
    if batch and len(calls) > 1 and hasattr(pipeline, "stream_batch"):
        def _call_stream():
            for payload in calls:
                if cancel_event.is_set():
                    raise InterruptedError("Synthesis cancelled")
                yield dict(payload)

        for index, seg in pipeline.stream_batch(_call_stream()):
            if cancel_event.is_set():
                raise InterruptedError("Synthesis cancelled")
            grouped.setdefault(int(index), []).append(seg)
        return grouped
    for index, payload in enumerate(calls):
        if cancel_event.is_set():
            raise InterruptedError("Synthesis cancelled")
        call = dict(payload)
        text = call.pop("text")
        grouped[index] = list(pipeline(text, **call))
        if cancel_event.is_set():
            raise InterruptedError("Synthesis cancelled")
    return grouped


def _execute_runtime_calls(
    runtime: _SessionRuntime,
    calls: List[Dict[str, Any]],
    session: EphemeralSession,
    cancel_event: threading.Event,
    *,
    batch: bool,
) -> Dict[int, List[Any]]:
    if runtime.kind == "resident" and runtime.selection is not None:
        from abogen.application.engines.residency import get_residency_manager
        from abogen.tts_plugin.utils import Pipeline

        selection = runtime.selection
        with get_residency_manager().acquire(
            runtime.provider,
            selection.variant.id,
            selection.path,
            selection.capability,
            runtime.device,
            priority="reader",
            language=runtime.lang_value,
            timeout=30.0,
            cancel_event=cancel_event,
        ) as engine:
            if cancel_event.is_set():
                raise InterruptedError("Synthesis cancelled")
            if engine is None:
                raise RuntimeError(
                    f"{runtime.provider} could not be loaded for the reader right now."
                )
            pipeline = Pipeline(engine)
            try:
                return _run_pipeline_calls(
                    pipeline, calls, batch=batch, cancel_event=cancel_event
                )
            finally:
                dispose = getattr(pipeline, "dispose", None)
                if callable(dispose):
                    try:
                        dispose()
                    except Exception:
                        pass
    return _run_pipeline_calls(
        runtime.pipeline, calls, batch=batch, cancel_event=cancel_event
    )


def _segments_to_result(
    segments: List[Any],
    provider: str,
    cancel_event: threading.Event,
    *,
    display_text: str = "",
) -> Tuple[bytes, float, Optional[List[Dict[str, Any]]]]:
    audio_parts: List[np.ndarray] = []
    words_out: List[Dict[str, Any]] = []
    from abogen.domain.gguf_registry import sample_rate_for_engine

    sample_rate = sample_rate_for_engine(provider) or 24000
    cursor_time = 0.0

    for seg in segments:
        if cancel_event.is_set():
            raise InterruptedError("Synthesis cancelled")
        seg_audio = to_float32(getattr(seg, "audio", None))
        if seg_audio.size == 0:
            continue
        seg_rate = int(getattr(seg, "sample_rate", 0) or sample_rate)
        if not audio_parts and seg_rate > 0:
            sample_rate = seg_rate
        elif audio_parts and seg_rate > 0 and seg_rate != sample_rate:
            from abogen.domain.audio_buffer import resample_audio_array

            seg_audio = resample_audio_array(seg_audio, seg_rate, sample_rate)
        seg_dur = seg_audio.shape[0] / float(sample_rate)
        seg_gap = 0.04 if audio_parts else 0.0
        seg_start = cursor_time + seg_gap
        seg_tokens = list(getattr(seg, "tokens", []) or [])
        if seg_tokens:
            raw_tokens = [
                {
                    "text": getattr(t, "text", ""),
                    "start": (
                        seg_start + float(t.start_ts)
                        if getattr(t, "start_ts", None) is not None
                        else seg_start
                    ),
                    "end": (
                        seg_start + float(t.end_ts)
                        if getattr(t, "end_ts", None) is not None
                        else seg_start + seg_dur
                    ),
                    "whitespace": getattr(t, "whitespace", None),
                }
                for t in seg_tokens
            ]
            if len(raw_tokens) == 1:
                only_text = str(raw_tokens[0]["text"] or "").strip()
                if only_text:
                    words_out.append(
                        {
                            "text": only_text,
                            "start": round(float(raw_tokens[0]["start"]), 3),
                            "end": round(max(float(raw_tokens[0]["start"]), float(raw_tokens[0]["end"])), 3),
                        }
                    )
            else:
                extracted = _extract_words(
                    raw_tokens,
                    global_start=seg_start,
                    global_end=seg_start + seg_dur,
                )
                if extracted:
                    words_out.extend(extracted)
        audio_parts.append(seg_audio)
        cursor_time = seg_start + seg_dur

    if cancel_event.is_set():
        raise InterruptedError("Synthesis cancelled")
    if not audio_parts:
        raise RuntimeError("No audio synthesized for sentence")

    if len(audio_parts) == 1:
        merged = audio_parts[0]
    else:
        gap = np.zeros(max(1, int(round(sample_rate * 0.04))), dtype=np.float32)
        faded_parts: List[np.ndarray] = []
        for idx, part in enumerate(audio_parts):
            faded_parts.append(
                _apply_cosine_fades(part, sample_rate, fade_in_ms=4.0, fade_out_ms=4.0)
            )
            if idx + 1 < len(audio_parts):
                faded_parts.append(gap)
        merged = np.concatenate(faded_parts)

    merged = polish_sentence_pcm(merged, sample_rate)
    wav_bytes = encode_pcm_to_wav_bytes(merged, sample_rate)
    duration = round(merged.shape[0] / float(sample_rate), 3)
    if display_text and display_text.strip():
        try:
            from abogen.application.engines.forced_alignment import (
                project_tokens_to_display_text,
            )

            projected = project_tokens_to_display_text(
                words_out,
                display_text,
                total_duration=duration,
            )
            if projected:
                words_out = projected
        except Exception:
            pass
    return wav_bytes, duration, (words_out or None)


def _synthesize_single_runtime(
    runtime: _SessionRuntime,
    sentence: EphemeralSentence,
    session: EphemeralSession,
    cancel_event: threading.Event,
) -> Tuple[bytes, float, Optional[List[Dict[str, Any]]]]:
    source_text = _prepare_sentence_text(sentence.text, runtime, cancel_event)
    if not source_text:
        return _silent_sentence_result(runtime.provider)
    grouped = _execute_runtime_calls(
        runtime,
        [_call_payload(runtime, source_text)],
        session,
        cancel_event,
        batch=False,
    )
    return _segments_to_result(
        grouped.get(0, []),
        runtime.provider,
        cancel_event,
        display_text=sentence.text,
    )


def _synthesize_sentences_default(
    sentences: List[EphemeralSentence],
    session: EphemeralSession,
    cancel_event: threading.Event,
) -> List[Any]:
    """Synthesize a batch of sentences, returning one result/exception each."""
    if cancel_event.is_set():
        raise InterruptedError("Synthesis cancelled")
    try:
        runtime = _resolve_session_runtime(session)
    except InterruptedError:
        raise
    except Exception as exc:
        return [exc for _ in sentences]

    if len(sentences) > 1:
        try:
            prepared_texts = [
                _prepare_sentence_text(sent.text, runtime, cancel_event)
                for sent in sentences
            ]
            active_indices = [i for i, txt in enumerate(prepared_texts) if txt]
            grouped: Dict[int, List[Any]] = {}
            if active_indices:
                calls = [_call_payload(runtime, prepared_texts[i]) for i in active_indices]
                raw_grouped = _execute_runtime_calls(
                    runtime, calls, session, cancel_event, batch=True
                )
                for batch_pos, orig_idx in enumerate(active_indices):
                    grouped[orig_idx] = raw_grouped.get(batch_pos, [])
            outcomes: List[Any] = []
            for index, sent in enumerate(sentences):
                if not prepared_texts[index]:
                    outcomes.append(_silent_sentence_result(runtime.provider))
                    continue
                try:
                    outcomes.append(
                        _segments_to_result(
                            grouped.get(index, []),
                            runtime.provider,
                            cancel_event,
                            display_text=sent.text,
                        )
                    )
                except InterruptedError:
                    raise
                except Exception as exc:
                    outcomes.append(exc)
            return outcomes
        except InterruptedError:
            raise
        except Exception:
            # One bad sentence or an engine without working batching falls
            # back to per-sentence synthesis so other sentences still play.
            pass

    outcomes = []
    for sentence in sentences:
        if cancel_event.is_set():
            raise InterruptedError("Synthesis cancelled")
        try:
            outcomes.append(
                _synthesize_single_runtime(runtime, sentence, session, cancel_event)
            )
        except InterruptedError:
            raise
        except Exception as exc:
            outcomes.append(exc)
    return outcomes


def _synthesize_sentence_default(
    sentence: EphemeralSentence,
    session: EphemeralSession,
    cancel_event: threading.Event,
) -> Tuple[bytes, float, Optional[List[Dict[str, Any]]]]:
    if cancel_event.is_set():
        raise InterruptedError("Synthesis cancelled")
    outcome = _synthesize_sentences_default([sentence], session, cancel_event)[0]
    if isinstance(outcome, BaseException):
        raise outcome
    return outcome


SynthesizerFn = Callable[
    [EphemeralSentence, EphemeralSession, threading.Event],
    Tuple[bytes, float, Optional[List[Dict[str, Any]]]],
]


class EphemeralReaderManager:
    """Manages RAM-only Listen-Only sessions and background 3-sentence lookahead."""

    def __init__(
        self,
        event_bus: EventBus,
        *,
        synthesizer: Optional[SynthesizerFn] = None,
        lookahead: int = LOOKAHEAD_SENTENCES,
        idle_ttl_seconds: Optional[float] = None,
        max_sessions: Optional[int] = None,
        max_total_chars: Optional[int] = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self._bus = event_bus
        self._synthesizer = synthesizer or _synthesize_sentence_default
        self._lookahead = max(1, int(lookahead))
        self._idle_ttl_seconds = float(
            SESSION_IDLE_TTL_SECONDS
            if idle_ttl_seconds is None
            else idle_ttl_seconds
        )
        self._max_sessions = int(
            MAX_ACTIVE_SESSIONS if max_sessions is None else max_sessions
        )
        self._max_total_chars = int(
            MAX_TOTAL_TEXT_CHARS if max_total_chars is None else max_total_chars
        )
        self._clock = clock or time.monotonic
        self._sessions: Dict[str, EphemeralSession] = {}
        self._workers: Dict[str, threading.Thread] = {}
        self._lock = threading.RLock()
        self._residency: Any = None
        self._preempt_callback: Optional[Callable[[str, str, str, str], None]] = None

    def bind_residency(self, residency_manager: Any) -> None:
        """Register preemption hook so previews/jobs can pause Listen-Only cleanly."""
        self.unbind_residency()
        if residency_manager is None:
            return
        register = getattr(residency_manager, "register_preempt_hook", None)
        if not callable(register):
            return

        def _hook(
            priority: str,
            target_engine_id: str,
            target_variant_id: str,
            target_device: str,
        ) -> None:
            self.preempt_for_model_switch(
                priority=priority,
                target_engine_id=target_engine_id,
                target_variant_id=target_variant_id,
                target_device=target_device,
            )

        self._residency = residency_manager
        self._preempt_callback = _hook
        register(_hook)

    def unbind_residency(self) -> None:
        residency_manager = self._residency
        callback = self._preempt_callback
        self._residency = None
        self._preempt_callback = None
        if residency_manager is not None and callback is not None:
            unregister = getattr(residency_manager, "unregister_preempt_hook", None)
            if callable(unregister):
                try:
                    unregister(callback)
                except Exception:
                    pass

    def _best_effort_cancel_active_audiocpp(self, variant_id: str = "") -> None:
        try:
            from abogen.application.engines.audiocpp_manager import (
                get_audiocpp_manager,
            )

            manager = get_audiocpp_manager()
            client = getattr(manager, "_client", None)
            if client is not None:
                cancel_fn = getattr(client, "request_server_cancel", None)
                if callable(cancel_fn):
                    cancel_fn(variant_id or "")
        except Exception:
            pass

    def _emit_session_state(
        self, session: EphemeralSession, *, reason: str = ""
    ) -> None:
        self._bus.publish(
            EphemeralSessionEvent(
                session_id=session.session_id,
                paused=bool(session.paused),
                cursor_index=int(session.cursor_index),
                reason=str(reason or ""),
                tts_provider=str(session.tts_provider or ""),
                tts_model=str(session.tts_model or ""),
                voice=str(session.voice or ""),
                language=str(session.language or ""),
                speed=float(session.speed),
            )
        )

    def preempt_for_model_switch(
        self,
        *,
        priority: str,
        target_engine_id: str,
        target_variant_id: str,
        target_device: str = "",
    ) -> int:
        """Pause unpaused Listen-Only sessions when a preview/job needs another model."""
        if str(priority or "").strip().lower() not in {"preview", "job"}:
            return 0
        target_engine = str(target_engine_id or "").strip().lower()
        target_variant = str(target_variant_id or "").strip()
        del target_device
        with self._lock:
            sessions = list(self._sessions.values())
        paused_count = 0
        cancel_variant = ""
        for session in sessions:
            emit_event = False
            with session.lock:
                if session.closed or session.paused:
                    continue
                sess_provider = (session.tts_provider or "").strip().lower()
                sess_runtime = session.runtime
                sess_variant = (
                    str(getattr(getattr(sess_runtime, "selection", None), "variant", None).id)
                    if sess_runtime is not None
                    and getattr(getattr(sess_runtime, "selection", None), "variant", None) is not None
                    else ""
                )
                same_engine = bool(target_engine and sess_provider == target_engine)
                same_variant = bool(
                    target_variant and sess_variant and sess_variant == target_variant
                )
                if same_engine and (same_variant or not sess_variant):
                    continue
                session.paused = True
                self._bump_epoch_locked(session)
                emit_event = True
                paused_count += 1
                cancel_variant = sess_variant or ""
            if emit_event:
                self._emit_session_state(session, reason=f"preempted_by_{priority}")
        if paused_count:
            self._best_effort_cancel_active_audiocpp(cancel_variant)
        return paused_count

    def pause_all(
        self,
        *,
        engine_id: Optional[str] = None,
        reason: str = "model_unloaded",
    ) -> int:
        """Pause active Listen-Only sessions (optionally filtered by engine id)."""
        target = str(engine_id or "").strip().lower()
        with self._lock:
            sessions = list(self._sessions.values())
        paused_count = 0
        for session in sessions:
            emit_event = False
            with session.lock:
                if session.closed or session.paused:
                    continue
                if target and (session.tts_provider or "").strip().lower() != target:
                    continue
                session.paused = True
                self._bump_epoch_locked(session)
                emit_event = True
                paused_count += 1
            if emit_event:
                self._emit_session_state(session, reason=reason)
        return paused_count

    def _touch_locked(self, session: EphemeralSession) -> None:
        session.last_activity_at = self._clock()

    def _expired_session_ids(self, now: Optional[float] = None) -> List[str]:
        current = self._clock() if now is None else float(now)
        ttl = self._idle_ttl_seconds
        if ttl is None or ttl < 0:
            return []
        with self._lock:
            return [
                sid
                for sid, session in self._sessions.items()
                if current - float(session.last_activity_at or 0.0) >= ttl
            ]

    def cleanup_expired(self, now: Optional[float] = None) -> int:
        """Close sessions idle longer than the configured TTL."""
        expired = self._expired_session_ids(now)
        closed = 0
        for sid in expired:
            if self.close_session(sid):
                closed += 1
        return closed

    def active_text_chars(self) -> int:
        self.cleanup_expired()
        with self._lock:
            return sum(max(0, int(s.total_chars or 0)) for s in self._sessions.values())

    def session_count(self) -> int:
        self.cleanup_expired()
        with self._lock:
            return len(self._sessions)

    def create_session(
        self,
        *,
        title: str,
        chapters: List[Dict[str, Any]],
        author: str = "",
        tts_provider: str = "kokoro",
        tts_model: str = "",
        voice: str = "af_heart",
        language: str = "en-US",
        speed: float = 1.0,
        supertonic_total_steps: int = 8,
        auto_start: bool = True,
        use_gpu: bool = True,
        replace_single_newlines: bool = True,
        word_substitutions: Optional[Dict[str, Any]] = None,
        normalize_chapter_opening_caps: bool = False,
        source_path: Optional[str] = None,
        book_id: Optional[str] = None,
        start_cursor_index: int = 0,
    ) -> EphemeralSession:
        self.cleanup_expired()
        total_chars = sum(len(str(raw_ch.get("text") or "")) for raw_ch in chapters)
        if self._max_total_chars >= 0 and total_chars > self._max_total_chars:
            raise ListenOnlyLimitError(
                "Listen Only text is too long for an in-memory session.",
                status_code=413,
            )
        session_id = uuid.uuid4().hex
        norm_chapters: List[Dict[str, Any]] = []
        sentences: List[EphemeralSentence] = []

        ws_cfg = dict(word_substitutions) if isinstance(word_substitutions, Mapping) else None
        ws_enabled = bool(ws_cfg and ws_cfg.get("enabled"))

        for ch_idx, raw_ch in enumerate(chapters):
            ch_title = str(raw_ch.get("title") or f"Chapter {ch_idx + 1}")
            ch_text = str(raw_ch.get("text") or "")

            if ws_enabled and ws_cfg is not None and ch_text.strip():
                try:
                    from abogen.domain.normalization.word_substitution import (
                        apply_word_substitutions,
                    )

                    ch_text = apply_word_substitutions(
                        ch_text,
                        str(ws_cfg.get("substitutions_list") or ""),
                        bool(ws_cfg.get("case_sensitive", False)),
                        bool(ws_cfg.get("replace_caps", False)),
                        bool(ws_cfg.get("replace_numerals", False)),
                        bool(ws_cfg.get("fix_punctuation", False)),
                    )
                except Exception:
                    pass

            if ch_text.strip() and ch_title.strip():
                try:
                    from abogen.domain.chapter_titles import (
                        apply_chapter_text_transforms,
                        headings_equivalent,
                    )

                    first_line = next(
                        (ln.strip() for ln in ch_text.splitlines() if ln.strip()),
                        "",
                    )
                    should_strip = bool(first_line and headings_equivalent(first_line, ch_title))
                    if should_strip or normalize_chapter_opening_caps:
                        transformed, _removed, _caps = apply_chapter_text_transforms(
                            ch_text,
                            heading_text=ch_title,
                            raw_title=ch_title,
                            strip_heading=should_strip,
                            normalize_caps=bool(normalize_chapter_opening_caps),
                        )
                        if transformed.strip():
                            ch_text = transformed
                except Exception:
                    pass

            split = split_chapter_into_paragraph_sentences(
                ch_text,
                replace_single_newlines=bool(replace_single_newlines),
            )
            if not split and ch_title.strip() and _has_speakable_content(ch_title):
                split = [(ch_title.strip(), 0)]
            first_id = len(sentences)
            for sent_text, para_idx in split:
                sentences.append(
                    EphemeralSentence(
                        id=len(sentences),
                        chapter_index=ch_idx,
                        text=sent_text,
                        paragraph_index=para_idx,
                    )
                )
            norm_chapters.append(
                {
                    "index": ch_idx,
                    "title": ch_title,
                    "start_sentence": first_id,
                    "sentence_count": len(split),
                }
            )

        initial_cursor = (
            max(0, min(int(start_cursor_index or 0), len(sentences) - 1))
            if sentences
            else 0
        )
        session = EphemeralSession(
            session_id=session_id,
            title=str(title or "Listen Only"),
            author=str(author or ""),
            tts_provider=str(tts_provider or "kokoro"),
            tts_model=str(tts_model or ""),
            voice=str(voice or "af_heart"),
            language=str(language or "en-US"),
            speed=float(speed or 1.0),
            supertonic_total_steps=int(supertonic_total_steps or 8),
            chapters=norm_chapters,
            sentences=sentences,
            cursor_index=initial_cursor,
            paused=not auto_start,
            use_gpu=bool(use_gpu),
            replace_single_newlines=bool(replace_single_newlines),
            word_substitutions=ws_cfg,
            normalize_chapter_opening_caps=bool(normalize_chapter_opening_caps),
            source_path=source_path,
            book_id=book_id,
            total_chars=total_chars,
            last_activity_at=self._clock(),
        )
        with self._lock:
            self.cleanup_expired()
            if self._max_sessions >= 0 and len(self._sessions) >= self._max_sessions:
                raise ListenOnlyLimitError(
                    "Too many active Listen Only sessions. Close a session and try again.",
                    status_code=429,
                )
            if self._max_total_chars >= 0:
                current_chars = sum(
                    max(0, int(s.total_chars or 0))
                    for s in self._sessions.values()
                )
                if current_chars + total_chars > self._max_total_chars:
                    raise ListenOnlyLimitError(
                        "Listen Only text is too long for active in-memory sessions.",
                        status_code=413,
                    )
            self._sessions[session_id] = session
            self._touch_locked(session)
        if auto_start and sentences:
            self._schedule_lookahead(session)
        return session

    def get_session(self, session_id: str) -> Optional[EphemeralSession]:
        self.cleanup_expired()
        with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                self._touch_locked(session)
            return session

    def _window_range(self, session: EphemeralSession) -> range:
        total = len(session.sentences)
        if total == 0:
            return range(0, 0)
        start = max(0, min(session.cursor_index, total - 1))
        end = min(total, start + self._lookahead + 1)
        return range(start, end)

    def _evict_outside_window_locked(self, session: EphemeralSession) -> None:
        keep_start = max(0, session.cursor_index - 1)
        keep_end = session.cursor_index + self._lookahead + 1
        for sent in session.sentences:
            if sent.id < keep_start or sent.id >= keep_end:
                if sent.audio_bytes is not None or sent.status in {"ready", "generating", "error"}:
                    sent.audio_bytes = None
                    sent.duration = None
                    sent.words = None
                    if sent.status != "pending":
                        sent.status = "pending"
                        sent.error = None
                    self._emit_sentence_state(session.session_id, sent)

    def _bump_epoch_locked(self, session: EphemeralSession) -> threading.Event:
        session.generation_epoch += 1
        session.cancel_event.set()
        new_cancel = threading.Event()
        session.cancel_event = new_cancel
        for sent in session.sentences:
            if sent.status == "generating":
                sent.status = "pending"
                self._emit_sentence_state(session.session_id, sent)
        return new_cancel

    def _emit_sentence_state(self, session_id: str, sent: EphemeralSentence) -> None:
        self._bus.publish(
            EphemeralSentenceEvent(
                session_id=session_id,
                sentence_id=sent.id,
                chapter_index=sent.chapter_index,
                status=sent.status,
                duration=sent.duration,
                words=sent.words,
                error=sent.error,
            )
        )

    def seek(
        self,
        session_id: str,
        *,
        chapter_index: Optional[int] = None,
        sentence_id: Optional[int] = None,
        paused: Optional[bool] = None,
    ) -> Optional[EphemeralSession]:
        session = self.get_session(session_id)
        if session is None:
            return None
        with session.lock:
            if session.closed:
                return None
            target = session.cursor_index
            if sentence_id is not None and 0 <= sentence_id < len(session.sentences):
                target = int(sentence_id)
            elif chapter_index is not None:
                match = next(
                    (s.id for s in session.sentences if s.chapter_index == int(chapter_index)),
                    None,
                )
                if match is not None:
                    target = match
            session.cursor_index = max(0, min(target, max(0, len(session.sentences) - 1)))
            if paused is not None:
                session.paused = bool(paused)
            self._bump_epoch_locked(session)
            self._evict_outside_window_locked(session)
            if not session.paused:
                for idx in self._window_range(session):
                    sent = session.sentences[idx]
                    if sent.status == "error":
                        sent.status = "pending"
                        sent.error = None
                        sent.audio_bytes = None
                        self._emit_sentence_state(session.session_id, sent)
            should_run = not session.paused and len(session.sentences) > 0
        self._emit_session_state(session, reason="seek")
        if should_run:
            self._schedule_lookahead(session)
        return session

    def pause(self, session_id: str, *, paused: bool = True) -> Optional[EphemeralSession]:
        session = self.get_session(session_id)
        if session is None:
            return None
        with session.lock:
            if session.closed:
                return None
            session.paused = bool(paused)
            if session.paused:
                self._bump_epoch_locked(session)
                should_run = False
            else:
                for idx in self._window_range(session):
                    sent = session.sentences[idx]
                    if sent.status == "error":
                        sent.status = "pending"
                        sent.error = None
                        sent.audio_bytes = None
                        self._emit_sentence_state(session.session_id, sent)
                should_run = len(session.sentences) > 0
        self._emit_session_state(session, reason="paused" if session.paused else "resumed")
        if should_run:
            self._schedule_lookahead(session)
        return session

    def update_settings(
        self,
        session_id: str,
        *,
        tts_provider: Optional[str] = None,
        tts_model: Optional[str] = None,
        voice: Optional[str] = None,
        language: Optional[str] = None,
        speed: Optional[float] = None,
        supertonic_total_steps: Optional[int] = None,
    ) -> Optional[EphemeralSession]:
        session = self.get_session(session_id)
        if session is None:
            return None
        with session.lock:
            if session.closed:
                return None
            changed = False
            if tts_provider is not None and tts_provider != session.tts_provider:
                session.tts_provider = str(tts_provider)
                changed = True
            if tts_model is not None and tts_model != session.tts_model:
                session.tts_model = str(tts_model)
                changed = True
            if voice is not None and voice != session.voice:
                session.voice = str(voice)
                changed = True
            if language is not None and language != session.language:
                session.language = str(language)
                changed = True
            if speed is not None and abs(float(speed) - session.speed) > 1e-4:
                session.speed = float(speed)
                changed = True
            if supertonic_total_steps is not None and int(supertonic_total_steps) != session.supertonic_total_steps:
                session.supertonic_total_steps = int(supertonic_total_steps)
                changed = True
            if changed:
                self._bump_epoch_locked(session)
                for sent in session.sentences:
                    sent.audio_bytes = None
                    sent.duration = None
                    sent.words = None
                    sent.error = None
                    sent.status = "pending"
                    self._emit_sentence_state(session.session_id, sent)
            should_run = not session.paused and len(session.sentences) > 0
        if changed:
            self._emit_session_state(session, reason="settings_updated")
        if should_run:
            self._schedule_lookahead(session)
        return session

    def sync_narrator_settings(self, settings: Mapping[str, Any]) -> int:
        """Apply global narrator settings to every active Listen-Only session."""
        if not settings:
            return 0
        tts_provider = (
            str(settings["tts_provider"]) if "tts_provider" in settings and settings["tts_provider"] is not None else None
        )
        tts_model = (
            str(settings["tts_model"]) if "tts_model" in settings and settings["tts_model"] is not None else None
        )
        voice = (
            str(settings["voice"]) if "voice" in settings and settings["voice"] is not None else None
        )
        language = (
            str(settings["language"]) if "language" in settings and settings["language"] is not None else None
        )
        speed: Optional[float] = None
        if "speed" in settings and settings["speed"] is not None:
            try:
                speed = float(settings["speed"])
            except (TypeError, ValueError):
                speed = None
        with self._lock:
            session_ids = [
                sid for sid, sess in self._sessions.items() if not sess.closed
            ]
        synced = 0
        for sid in session_ids:
            updated = self.update_settings(
                sid,
                tts_provider=tts_provider,
                tts_model=tts_model,
                voice=voice,
                language=language,
                speed=speed,
            )
            if updated is not None:
                synced += 1
        return synced

    def get_sentence_audio(self, session_id: str, sentence_id: int) -> Optional[bytes]:
        session = self.get_session(session_id)
        if session is None:
            return None
        with session.lock:
            if session.closed or not (0 <= sentence_id < len(session.sentences)):
                return None
            return session.sentences[sentence_id].audio_bytes

    def close_session(self, session_id: str) -> bool:
        with self._lock:
            session = self._sessions.pop(session_id, None)
            worker = self._workers.pop(session_id, None)
        if session is None:
            return False
        with session.lock:
            session.closed = True
            session.paused = True
            self._bump_epoch_locked(session)
            for sent in session.sentences:
                sent.audio_bytes = None
                sent.words = None
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=2.0)
        if worker is None or not worker.is_alive():
            _dispose_session_runtime(session)
        return True

    def close_all(self) -> None:
        with self._lock:
            ids = list(self._sessions.keys())
        for sid in ids:
            self.close_session(sid)

    def _is_stale(self, session: EphemeralSession, epoch: int, cancel_event: threading.Event) -> bool:
        return (
            session.closed
            or session.paused
            or session.generation_epoch != epoch
            or cancel_event.is_set()
        )

    def _reset_generating_locked(
        self, session: EphemeralSession, sentences: List[EphemeralSentence]
    ) -> None:
        for sent in sentences:
            if sent.status == "generating":
                sent.status = "pending"
                sent.audio_bytes = None
                sent.error = None
                self._emit_sentence_state(session.session_id, sent)

    def _run_default_lookahead(
        self,
        session: EphemeralSession,
        epoch: int,
        cancel_event: threading.Event,
    ) -> None:
        """Synthesize one sentence per residency lease, cursor sentence first.

        Acquiring and releasing the lease per sentence keeps warm reuse instant
        while letting voice previews, seeks, pauses, and conversion jobs
        preempt cleanly between sentences without ever holding two models.
        """
        while True:
            with session.lock:
                if self._is_stale(session, epoch, cancel_event):
                    return
                window = list(self._window_range(session))
                next_sent = next(
                    (
                        session.sentences[idx]
                        for idx in window
                        if session.sentences[idx].status == "pending"
                    ),
                    None,
                )
                if next_sent is None:
                    return
                is_cursor = next_sent.id == session.cursor_index
                next_sent.status = "generating"
                next_sent.error = None
                self._emit_sentence_state(session.session_id, next_sent)

            try:
                outcome = _synthesize_sentences_default(
                    [next_sent], session, cancel_event
                )[0]
            except InterruptedError:
                with session.lock:
                    if next_sent.status == "generating":
                        next_sent.status = "pending"
                        next_sent.audio_bytes = None
                        self._emit_sentence_state(session.session_id, next_sent)
                return
            except Exception as exc:  # pragma: no cover - defensive
                outcome = exc

            auto_paused_reason = ""
            with session.lock:
                if self._is_stale(session, epoch, cancel_event):
                    if next_sent.status == "generating":
                        next_sent.status = "pending"
                        next_sent.audio_bytes = None
                        self._emit_sentence_state(session.session_id, next_sent)
                    return
                if isinstance(outcome, BaseException):
                    if isinstance(outcome, InterruptedError):
                        next_sent.status = "pending"
                        next_sent.audio_bytes = None
                        self._emit_sentence_state(session.session_id, next_sent)
                        return
                    _logger.warning(
                        "[listen-only %s] sentence %d synthesis failed: %s",
                        session.session_id,
                        next_sent.id,
                        outcome,
                    )
                    next_sent.status = "error"
                    next_sent.error = str(outcome)
                    next_sent.audio_bytes = None
                    self._emit_sentence_state(session.session_id, next_sent)
                    if is_cursor or next_sent.id == session.cursor_index:
                        session.paused = True
                        auto_paused_reason = str(outcome)
                else:
                    wav_bytes, duration, words = outcome
                    next_sent.audio_bytes = wav_bytes
                    next_sent.duration = duration
                    next_sent.words = words
                    next_sent.status = "ready"
                    next_sent.error = None
                    self._emit_sentence_state(session.session_id, next_sent)
            if auto_paused_reason:
                self._emit_session_state(session, reason=auto_paused_reason)
                return

    def _run_custom_lookahead(
        self,
        session: EphemeralSession,
        epoch: int,
        cancel_event: threading.Event,
    ) -> None:
        while True:
            with session.lock:
                if self._is_stale(session, epoch, cancel_event):
                    return
                window = list(self._window_range(session))
                next_sent = next(
                    (
                        session.sentences[idx]
                        for idx in window
                        if session.sentences[idx].status == "pending"
                    ),
                    None,
                )
                if next_sent is None:
                    return
                next_sent.status = "generating"
                next_sent.error = None
                self._emit_sentence_state(session.session_id, next_sent)

            try:
                wav_bytes, duration, words = self._synthesizer(
                    next_sent, session, cancel_event
                )
            except InterruptedError:
                with session.lock:
                    if next_sent.status == "generating":
                        next_sent.status = "pending"
                        self._emit_sentence_state(session.session_id, next_sent)
                return
            except Exception as exc:
                _logger.warning(
                    "[listen-only %s] sentence %d synthesis failed: %s",
                    session.session_id,
                    next_sent.id,
                    exc,
                )
                with session.lock:
                    if self._is_stale(session, epoch, cancel_event):
                        next_sent.status = "pending"
                        self._emit_sentence_state(session.session_id, next_sent)
                        return
                    next_sent.status = "error"
                    next_sent.error = str(exc)
                    self._emit_sentence_state(session.session_id, next_sent)
                continue

            with session.lock:
                if self._is_stale(session, epoch, cancel_event):
                    next_sent.status = "pending"
                    next_sent.audio_bytes = None
                    self._emit_sentence_state(session.session_id, next_sent)
                    return
                next_sent.audio_bytes = wav_bytes
                next_sent.duration = duration
                next_sent.words = words
                next_sent.status = "ready"
                next_sent.error = None
                self._emit_sentence_state(session.session_id, next_sent)

    def _schedule_lookahead(self, session: EphemeralSession) -> None:
        with session.lock:
            if session.closed or session.paused:
                return
            epoch = session.generation_epoch
            cancel_event = session.cancel_event

        with self._lock:
            previous = self._workers.get(session.session_id)
            if previous is not None and previous.ident == threading.get_ident():
                previous = None

        def _worker() -> None:
            # Cancel plus join the superseded worker before synthesizing so
            # old and new lookahead windows never duplicate work.
            if previous is not None and previous.is_alive():
                previous.join()
            try:
                if self._synthesizer is _synthesize_sentence_default:
                    self._run_default_lookahead(session, epoch, cancel_event)
                else:
                    self._run_custom_lookahead(session, epoch, cancel_event)
            finally:
                with session.lock:
                    closed = session.closed
                if closed:
                    _dispose_session_runtime(session)

        thread = threading.Thread(
            target=_worker,
            name=f"abogen-listen-only-{session.session_id[:8]}-{epoch}",
            daemon=True,
        )
        with self._lock:
            self._workers[session.session_id] = thread
        thread.start()


__all__ = [
    "EphemeralReaderManager",
    "EphemeralSentence",
    "EphemeralSession",
    "LOOKAHEAD_SENTENCES",
    "ListenOnlyLimitError",
    "MAX_ACTIVE_SESSIONS",
    "MAX_TOTAL_TEXT_CHARS",
    "SESSION_IDLE_TTL_SECONDS",
    "split_chapter_into_paragraph_sentences",
    "split_chapter_into_sentences",
]
