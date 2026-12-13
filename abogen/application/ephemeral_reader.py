"""In-memory Listen-Only reader session manager with 3-sentence lookahead synthesis.

Never writes audio, text, cache files, database records, library entries,
or ``.abogen.json`` sidecars. All synthesized WAV buffers and playback cursor
state live strictly in RAM for the duration of the active Reader session.
"""

from __future__ import annotations

import logging
import re
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from abogen.application.engines.selection import resolve_variant_for_voice
from abogen.application.events import EphemeralSentenceEvent, EventBus
from abogen.application.live_stream import _extract_words
from abogen.domain.engine_manifest import get_engine
from abogen.application.memory_audio import encode_pcm_to_wav_bytes
from abogen.domain.audio_helpers import to_float32
from abogen.domain.device import select_device as _select_device
from abogen.domain.enums import Language
from abogen.domain.split_pattern import get_split_pattern
from abogen.domain.voice_utils import resolve_voice_target, split_speaker_reference
from abogen.voice_profiles import load_profiles, normalize_profile_entry

LOOKAHEAD_SENTENCES = 3
_MAX_SENTENCE_CHARS = 360

_logger = logging.getLogger("abogen.listen_only")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…。！？])\s+")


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


def split_chapter_into_sentences(text: str) -> List[str]:
    """Split chapter prose into playable sentences without losing text order."""
    sentences: List[str] = []
    for raw_para in (text or "").splitlines():
        para = " ".join(raw_para.split())
        if not para:
            continue
        for piece in _SENTENCE_SPLIT_RE.split(para):
            sentences.extend(_split_long_sentence(piece))
    return sentences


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
    status: str = "pending"  # pending | generating | ready | error
    duration: Optional[float] = None
    words: Optional[List[Dict[str, Any]]] = None
    error: Optional[str] = None
    audio_bytes: Optional[bytes] = field(default=None, repr=False)

    def to_dto(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "chapter_index": self.chapter_index,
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
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def to_manifest(self) -> Dict[str, Any]:
        with self.lock:
            return {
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


def _synthesize_sentence_default(
    sentence: EphemeralSentence,
    session: EphemeralSession,
    cancel_event: threading.Event,
) -> Tuple[bytes, float, Optional[List[Dict[str, Any]]]]:
    if cancel_event.is_set():
        raise InterruptedError("Synthesis cancelled")

    provider = (session.tts_provider or "kokoro").strip().lower()
    voice_spec = session.voice or "af_heart"
    lang = _parse_language(session.language)
    speed = float(session.speed or 1.0)
    steps = int(session.supertonic_total_steps or 8)
    tts_model = (session.tts_model or "").strip()

    profile_name, _ = split_speaker_reference(voice_spec)
    if profile_name:
        raw_profiles = load_profiles() or {}
        normalized_profiles: Dict[str, Dict[str, Any]] = {}
        for pname, pentry in raw_profiles.items():
            norm = normalize_profile_entry(pentry)
            if norm:
                normalized_profiles[str(pname)] = norm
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

    source_text = sentence.text
    if provider == "kokoro":
        try:
            from abogen.kokoro_text_normalization import normalize_for_pipeline

            source_text = normalize_for_pipeline(source_text)
        except Exception:
            source_text = sentence.text

    split_pattern = get_split_pattern(lang, "Disabled")

    if provider == "kokoro":
        from abogen.application.voice_preview import get_preview_pipeline

        preferred = _select_device()
        try:
            pipeline = get_preview_pipeline(lang, preferred)
            uses_gpu = preferred != "cpu"
        except Exception:
            pipeline = get_preview_pipeline(lang, "cpu")
            uses_gpu = False
        voice_choice: Any = voice_spec
        if voice_spec and "*" in voice_spec:
            from abogen.domain.voice_loader import resolve_voice

            voice_choice = resolve_voice(voice_spec, pipeline, uses_gpu)
        segments = pipeline(
            source_text,
            voice=voice_choice,
            speed=speed,
            split_pattern=split_pattern,
        )
    elif provider == "supertonic":
        from abogen.tts_plugin.utils import create_pipeline

        pipeline = create_pipeline("supertonic", language=lang)
        segments = pipeline(
            source_text,
            voice=voice_spec,
            speed=speed,
            split_pattern=split_pattern,
            total_steps=steps,
        )
    else:
        device = "cpu"
        if session.use_gpu:
            try:
                device = _select_device()
            except Exception:
                device = "cpu"

        # Manifest engines share the residency-managed warm worker with jobs
        # and previews. The reader holds it at reader priority.
        selection = None
        resident = False
        if get_engine(provider) is not None:
            try:
                selection = resolve_variant_for_voice(
                    provider, voice_spec, tts_model
                )
                from abogen.application.engines.runtime_manager import (
                    get_runtime_manager,
                )

                resident = bool(get_runtime_manager().status(provider).installed)
            except Exception:
                selection = None
                resident = False

        if resident and selection is not None:
            from abogen.application.engines.residency import get_residency_manager
            from abogen.tts_plugin.utils import Pipeline

            with get_residency_manager().acquire(
                provider,
                selection.variant.id,
                selection.path,
                selection.capability,
                device,
                priority="reader",
                language=lang.value if hasattr(lang, "value") else str(lang),
                timeout=30.0,
                cancel_event=cancel_event,
            ) as engine:
                if cancel_event.is_set():
                    raise InterruptedError("Synthesis cancelled")
                if engine is None:
                    raise RuntimeError(
                        f"{provider} could not be loaded for the reader right now."
                    )
                pipeline = Pipeline(engine)
                segments = list(
                    pipeline(
                        source_text,
                        voice=voice_spec,
                        speed=speed,
                        split_pattern=split_pattern,
                    )
                )
        else:
            from abogen.tts_plugin.utils import create_pipeline

            pipeline = create_pipeline(
                provider,
                language=lang,
                device=device,
                model=tts_model or None,
            )
            segments = pipeline(
                source_text,
                voice=voice_spec,
                speed=speed,
                split_pattern=split_pattern,
            )

    audio_parts: List[np.ndarray] = []
    words_out: List[Dict[str, Any]] = []
    sample_rate = 44100 if provider == "supertonic" else 24000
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
        seg_dur = seg_audio.shape[0] / float(sample_rate)
        seg_tokens = list(getattr(seg, "tokens", []) or [])
        if seg_tokens:
            extracted = _extract_words(
                [
                    {
                        "text": getattr(t, "text", ""),
                        "start": (
                            cursor_time + float(t.start_ts)
                            if getattr(t, "start_ts", None) is not None
                            else cursor_time
                        ),
                        "end": (
                            cursor_time + float(t.end_ts)
                            if getattr(t, "end_ts", None) is not None
                            else cursor_time + seg_dur
                        ),
                        "whitespace": getattr(t, "whitespace", None),
                    }
                    for t in seg_tokens
                ],
                global_start=cursor_time,
                global_end=cursor_time + seg_dur,
            )
            if extracted:
                words_out.extend(extracted)
        audio_parts.append(seg_audio)
        cursor_time += seg_dur

    if cancel_event.is_set():
        raise InterruptedError("Synthesis cancelled")
    if not audio_parts:
        raise RuntimeError("No audio synthesized for sentence")

    merged = audio_parts[0] if len(audio_parts) == 1 else np.concatenate(audio_parts)
    wav_bytes = encode_pcm_to_wav_bytes(merged, sample_rate)
    duration = round(merged.shape[0] / float(sample_rate), 3)
    return wav_bytes, duration, (words_out or None)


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
    ) -> None:
        self._bus = event_bus
        self._synthesizer = synthesizer or _synthesize_sentence_default
        self._lookahead = max(1, int(lookahead))
        self._sessions: Dict[str, EphemeralSession] = {}
        self._workers: Dict[str, threading.Thread] = {}
        self._lock = threading.RLock()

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
    ) -> EphemeralSession:
        session_id = uuid.uuid4().hex
        norm_chapters: List[Dict[str, Any]] = []
        sentences: List[EphemeralSentence] = []

        for ch_idx, raw_ch in enumerate(chapters):
            ch_title = str(raw_ch.get("title") or f"Chapter {ch_idx + 1}")
            ch_text = str(raw_ch.get("text") or "")
            split = split_chapter_into_sentences(ch_text)
            if not split and ch_title.strip():
                split = [ch_title.strip()]
            first_id = len(sentences)
            for sent_text in split:
                sentences.append(
                    EphemeralSentence(
                        id=len(sentences),
                        chapter_index=ch_idx,
                        text=sent_text,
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
            cursor_index=0,
            paused=not auto_start,
            use_gpu=bool(use_gpu),
        )
        with self._lock:
            self._sessions[session_id] = session
        if auto_start and sentences:
            self._schedule_lookahead(session)
        return session

    def get_session(self, session_id: str) -> Optional[EphemeralSession]:
        with self._lock:
            return self._sessions.get(session_id)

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
                    if sent.status != "pending":
                        sent.status = "pending"
                        sent.error = None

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
            should_run = not session.paused and len(session.sentences) > 0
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
                should_run = len(session.sentences) > 0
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
        if should_run:
            self._schedule_lookahead(session)
        return session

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
            self._workers.pop(session_id, None)
        if session is None:
            return False
        with session.lock:
            session.closed = True
            session.paused = True
            self._bump_epoch_locked(session)
            for sent in session.sentences:
                sent.audio_bytes = None
                sent.words = None
        return True

    def close_all(self) -> None:
        with self._lock:
            ids = list(self._sessions.keys())
        for sid in ids:
            self.close_session(sid)

    def _schedule_lookahead(self, session: EphemeralSession) -> None:
        with session.lock:
            if session.closed or session.paused:
                return
            epoch = session.generation_epoch
            cancel_event = session.cancel_event

        def _worker() -> None:
            while True:
                with session.lock:
                    if (
                        session.closed
                        or session.paused
                        or session.generation_epoch != epoch
                        or cancel_event.is_set()
                    ):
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
                    wav_bytes, duration, words = self._synthesizer(next_sent, session, cancel_event)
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
                        if session.closed or session.generation_epoch != epoch or cancel_event.is_set():
                            next_sent.status = "pending"
                            self._emit_sentence_state(session.session_id, next_sent)
                            return
                        next_sent.status = "error"
                        next_sent.error = str(exc)
                        self._emit_sentence_state(session.session_id, next_sent)
                    continue

                with session.lock:
                    if session.closed or session.generation_epoch != epoch or cancel_event.is_set():
                        next_sent.status = "pending"
                        next_sent.audio_bytes = None
                        self._emit_sentence_state(session.session_id, next_sent)
                        return
                    next_sent.audio_bytes = wav_bytes
                    next_sent.duration = duration
                    next_sent.words = words
                    next_sent.status = "ready"
                    self._emit_sentence_state(session.session_id, next_sent)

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
    "split_chapter_into_sentences",
]
