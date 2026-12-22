"""Typed application events and thread-safe EventBus.

Pure Python (no web or GUI imports). Provides a single event contract that
synchronous conversion/download workers publish into and both sync observers
and async SSE endpoints subscribe to.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple, Union


# ─── Typed Event Payloads ────────────────────────────────────────────


@dataclass(frozen=True)
class LogEvent:
    job_id: str
    message: str
    level: str = "info"

    EVENT_TYPE = "job.log"


@dataclass(frozen=True)
class ProgressEvent:
    job_id: str
    percent: int
    etr: str = ""
    processed_chars: int = 0
    total_chars: int = 0
    current_chapter: str = ""

    EVENT_TYPE = "job.progress"


@dataclass(frozen=True)
class ChapterEvent:
    job_id: str
    chapter_index: int
    total_chapters: int
    title: str

    EVENT_TYPE = "job.chapter"


@dataclass(frozen=True)
class StatusEvent:
    job_id: str
    status: str
    error: Optional[str] = None

    EVENT_TYPE = "job.status"


@dataclass(frozen=True)
class ArtifactEvent:
    job_id: str
    kind: str
    path: str

    EVENT_TYPE = "job.artifact"


@dataclass(frozen=True)
class ModelDownloadEvent:
    category: str
    status: str
    message: str
    progress: Optional[float] = None

    EVENT_TYPE = "model.progress"


@dataclass(frozen=True)
class LiveChunkEvent:
    job_id: str
    chunk_index: int
    chapter_index: int
    chapter_title: str
    start: float
    end: float
    duration: float
    cues: List[Dict[str, Any]]

    EVENT_TYPE = "job.live_chunk"


@dataclass(frozen=True)
class LibraryChangedEvent:
    reason: str = "updated"

    EVENT_TYPE = "library.changed"


@dataclass(frozen=True)
class ActivityEvent:
    activity_id: str
    kind: str
    state: str
    title: str = ""
    progress: Optional[float] = None

    EVENT_TYPE = "activity.changed"


@dataclass(frozen=True)
class EphemeralSentenceEvent:
    session_id: str
    sentence_id: int
    status: str
    chapter_index: int = 0
    duration: Optional[float] = None
    words: Optional[List[Dict[str, Any]]] = None
    error: Optional[str] = None

    EVENT_TYPE = "ephemeral.sentence_state"


@dataclass(frozen=True)
class EphemeralSessionEvent:
    session_id: str
    paused: bool
    cursor_index: int = 0
    reason: str = ""
    tts_provider: str = ""
    tts_model: str = ""
    voice: str = ""
    language: str = ""
    speed: Optional[float] = None

    EVENT_TYPE = "ephemeral.session_state"


@dataclass(frozen=True)
class MemoryChangedEvent:
    reason: str = "updated"

    EVENT_TYPE = "memory.changed"


@dataclass(frozen=True)
class PreviewStageEvent:
    """One voice-preview stage update streamed to the UI."""

    preview_id: str
    provider_id: str
    stage: str
    progress: Optional[float] = None
    message: str = ""

    EVENT_TYPE = "preview.stage"


CoreEvent = Union[
    ActivityEvent,
    LogEvent,
    ProgressEvent,
    ChapterEvent,
    StatusEvent,
    ArtifactEvent,
    ModelDownloadEvent,
    LiveChunkEvent,
    LibraryChangedEvent,
    EphemeralSentenceEvent,
    EphemeralSessionEvent,
    MemoryChangedEvent,
    PreviewStageEvent,
]


@dataclass(frozen=True)
class EventEnvelope:
    """Sequenced event wrapper ready for JSON / SSE transport."""

    seq: int
    type: str
    timestamp: float
    job_id: Optional[str]
    data: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "seq": self.seq,
            "type": self.type,
            "timestamp": self.timestamp,
            "job_id": self.job_id,
            "data": dict(self.data),
        }

    def to_sse(self) -> str:
        payload = json.dumps(self.to_dict(), ensure_ascii=False)
        return f"id: {self.seq}\nevent: {self.type}\ndata: {payload}\n\n"


def _event_to_parts(event: CoreEvent) -> Tuple[str, Optional[str], Dict[str, Any]]:
    event_type = getattr(event, "EVENT_TYPE", type(event).__name__)
    data = asdict(event)
    job_id = data.pop("job_id", None)
    return event_type, job_id, data


class EventBus:
    """Thread-safe publish/subscribe bus with replay buffer and progress coalescing."""

    def __init__(
        self,
        *,
        max_history: int = 2000,
        max_progress_hz: float = 4.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.RLock()
        self._seq = 0
        self._history: Deque[EventEnvelope] = deque(maxlen=max(1, max_history))
        self._sync_subs: List[Callable[[EventEnvelope], None]] = []
        self._async_subs: List[Tuple[asyncio.AbstractEventLoop, asyncio.Queue[EventEnvelope]]] = []
        self._min_progress_interval = (1.0 / max_progress_hz) if max_progress_hz > 0 else 0.0
        self._last_progress_emit: Dict[str, float] = {}
        self._clock = clock

    def publish(self, event: CoreEvent) -> Optional[EventEnvelope]:
        """Publish an event to all subscribers.

        ProgressEvent updates for the same job are coalesced to at most
        ``max_progress_hz`` unless ``percent >= 100``. Terminal ``StatusEvent``
        updates clear throttle state and always flush immediately.

        Returns the published :class:`EventEnvelope`, or ``None`` if coalesced.
        """
        event_type, job_id, data = _event_to_parts(event)
        now_mono = self._clock()

        with self._lock:
            if isinstance(event, ProgressEvent):
                if event.percent < 100 and self._min_progress_interval > 0:
                    last_emit = self._last_progress_emit.get(event.job_id)
                    if last_emit is not None and (now_mono - last_emit) < self._min_progress_interval:
                        return None
                self._last_progress_emit[event.job_id] = now_mono
            elif isinstance(event, StatusEvent):
                self._last_progress_emit.pop(event.job_id, None)

            self._seq += 1
            envelope = EventEnvelope(
                seq=self._seq,
                type=event_type,
                timestamp=time.time(),
                job_id=job_id,
                data=data,
            )
            self._history.append(envelope)
            sync_subs = list(self._sync_subs)
            async_subs = list(self._async_subs)

        for cb in sync_subs:
            try:
                cb(envelope)
            except Exception:
                pass

        for loop, q in async_subs:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(_enqueue_dropping_oldest, q, envelope)
            except RuntimeError:
                pass

        return envelope

    def replay_since(self, last_seq: int) -> List[EventEnvelope]:
        """Return all buffered envelopes with ``seq > last_seq``."""
        with self._lock:
            return [env for env in self._history if env.seq > last_seq]

    @property
    def current_seq(self) -> int:
        with self._lock:
            return self._seq

    def subscribe(self, callback: Callable[[EventEnvelope], None]) -> Callable[[], None]:
        """Subscribe a synchronous callback. Returns an unsubscribe callable."""
        with self._lock:
            self._sync_subs.append(callback)

        def _unsubscribe() -> None:
            with self._lock:
                try:
                    self._sync_subs.remove(callback)
                except ValueError:
                    pass

        return _unsubscribe

    def subscribe_async(
        self,
        loop: asyncio.AbstractEventLoop,
        *,
        maxsize: int = 256,
    ) -> Tuple[asyncio.Queue[EventEnvelope], Callable[[], None]]:
        """Subscribe an asyncio Queue bound to ``loop``. Returns ``(queue, unsubscribe)``."""
        q: asyncio.Queue[EventEnvelope] = asyncio.Queue(maxsize=max(1, maxsize))
        entry = (loop, q)
        with self._lock:
            self._async_subs.append(entry)

        def _unsubscribe() -> None:
            with self._lock:
                try:
                    self._async_subs.remove(entry)
                except ValueError:
                    pass

        return q, _unsubscribe


def _enqueue_dropping_oldest(q: asyncio.Queue[EventEnvelope], envelope: EventEnvelope) -> None:
    if q.full():
        try:
            q.get_nowait()
        except asyncio.QueueEmpty:
            pass
    try:
        q.put_nowait(envelope)
    except asyncio.QueueFull:
        pass


__all__ = [
    "ActivityEvent",
    "ArtifactEvent",
    "ChapterEvent",
    "CoreEvent",
    "EventBus",
    "EventEnvelope",
    "EphemeralSentenceEvent",
    "EphemeralSessionEvent",
    "LibraryChangedEvent",
    "LiveChunkEvent",
    "LogEvent",
    "MemoryChangedEvent",
    "ModelDownloadEvent",
    "PreviewStageEvent",
    "ProgressEvent",
    "StatusEvent",
]
