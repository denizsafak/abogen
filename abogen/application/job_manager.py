"""Core JobManager for queueing, executing, pausing, cancelling, and persisting jobs.

UI-agnostic replacement for ``webui/service.py``'s ``ConversionService`` and
PyQt's ``QueueManager``. Persists state in :class:`SQLiteStore` and publishes
typed events to :class:`EventBus`.
"""

from __future__ import annotations

import logging
import tempfile
import threading
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional

from abogen.application.conversion_ports import ConversionCancelled, ConversionEvents
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.conversion_service import run_conversion
from abogen.application.events import (
    ArtifactEvent,
    EventBus,
    LibraryChangedEvent,
    LiveChunkEvent,
    LogEvent,
    ProgressEvent,
    StatusEvent,
)
from abogen.application.live_stream import (
    LiveStreamRecorder,
    cleanup_live_dir,
    load_live_manifest_from_disk,
)
from abogen.application.storage import (
    SQLiteStore,
    request_from_dict,
    request_to_dict,
)

_logger = logging.getLogger("abogen.job_manager")


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_STATUSES = frozenset({
    JobStatus.COMPLETED,
    JobStatus.FAILED,
    JobStatus.CANCELLED,
})


@dataclass
class JobState:
    status: JobStatus = JobStatus.PENDING
    progress: float = 0.0
    processed_chars: int = 0
    total_chars: int = 0
    etr_str: str = ""
    current_chapter: str = ""
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    error: Optional[str] = None
    cancel_requested: bool = False
    pause_requested: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status.value,
            "progress": self.progress,
            "processed_chars": self.processed_chars,
            "total_chars": self.total_chars,
            "etr_str": self.etr_str,
            "current_chapter": self.current_chapter,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
            "cancel_requested": self.cancel_requested,
            "pause_requested": self.pause_requested,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "JobState":
        raw_status = str(data.get("status", JobStatus.PENDING.value)).lower()
        try:
            status = JobStatus(raw_status)
        except ValueError:
            status = JobStatus.PENDING
        return cls(
            status=status,
            progress=float(data.get("progress", 0.0)),
            processed_chars=int(data.get("processed_chars", 0)),
            total_chars=int(data.get("total_chars", 0)),
            etr_str=str(data.get("etr_str", "")),
            current_chapter=str(data.get("current_chapter", "")),
            started_at=data.get("started_at"),
            finished_at=data.get("finished_at"),
            error=data.get("error"),
            cancel_requested=bool(data.get("cancel_requested", False)),
            pause_requested=bool(data.get("pause_requested", False)),
        )


@dataclass
class JobResultRecord:
    audio_path: Optional[Path] = None
    subtitle_paths: List[Path] = field(default_factory=list)
    chapter_paths: List[Path] = field(default_factory=list)
    epub_path: Optional[Path] = None
    artifacts: Dict[str, Path] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "audio_path": str(self.audio_path) if self.audio_path else None,
            "subtitle_paths": [str(p) for p in self.subtitle_paths],
            "chapter_paths": [str(p) for p in self.chapter_paths],
            "epub_path": str(self.epub_path) if self.epub_path else None,
            "artifacts": {k: str(v) for k, v in self.artifacts.items()},
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "JobResultRecord":
        audio_raw = data.get("audio_path")
        epub_raw = data.get("epub_path")
        return cls(
            audio_path=Path(audio_raw) if audio_raw else None,
            subtitle_paths=[Path(p) for p in data.get("subtitle_paths", []) if p],
            chapter_paths=[Path(p) for p in data.get("chapter_paths", []) if p],
            epub_path=Path(epub_raw) if epub_raw else None,
            artifacts={
                str(k): Path(v)
                for k, v in (data.get("artifacts") or {}).items()
                if v
            },
        )


@dataclass
class ManagedJob:
    id: str
    created_at: float
    queue_position: Optional[int]
    request: ConversionRequest
    state: JobState = field(default_factory=JobState)
    result: JobResultRecord = field(default_factory=JobResultRecord)
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False, compare=False)
    pause_event: threading.Event = field(default_factory=threading.Event, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.state.status != JobStatus.PAUSED and not self.state.pause_requested:
            self.pause_event.set()
        if self.state.cancel_requested:
            self.cancel_event.set()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "queue_position": self.queue_position,
            "original_filename": self.request.original_filename,
            "request": request_to_dict(self.request),
            "state": self.state.to_dict(),
            "result": self.result.to_dict(),
        }


class _ManagedJobEvents:
    """Bridges ConversionService callbacks into JobManager, SQLiteStore, and EventBus."""

    def __init__(
        self,
        manager: "JobManager",
        job: ManagedJob,
        live_recorder: Optional[LiveStreamRecorder] = None,
    ) -> None:
        self._manager = manager
        self._job = job
        self._live_recorder = live_recorder

    def log(self, message: str, level: str = "info") -> None:
        self._manager._record_log(self._job.id, message, level=level)

    def on_live_plan(self, chapters: List[Dict[str, Any]]) -> None:
        if self._live_recorder is not None:
            self._live_recorder.set_planned_chapters(chapters)

    def on_live_chapter(
        self,
        chapter_index: int,
        title: str,
        start_time: float,
        total_chapters: int = 1,
    ) -> None:
        self._job.state.current_chapter = str(title or "")
        pct_clamped = max(0, min(99, int(round(self._job.state.progress * 100))))
        self._manager._bus.publish(
            ProgressEvent(
                job_id=self._job.id,
                percent=pct_clamped,
                etr=self._job.state.etr_str,
                processed_chars=self._job.state.processed_chars,
                total_chars=self._job.state.total_chars,
                current_chapter=self._job.state.current_chapter,
            )
        )
        if self._live_recorder is not None:
            self._live_recorder.start_chapter(
                chapter_index, title, start_time, total_chapters=total_chapters
            )

    def on_live_segment(
        self,
        chapter_index: int,
        text: str,
        audio: Any,
        tokens: List[Any],
        start_time: float,
        duration: float,
        *,
        is_heading: bool = False,
    ) -> None:
        if self._job.cancel_event.is_set() or self._job.state.cancel_requested:
            return
        if self._live_recorder is not None:
            self._live_recorder.add_segment(
                chapter_index,
                text,
                audio,
                tokens,
                start_time,
                duration,
                is_heading=is_heading,
            )

    def on_live_silence(
        self,
        duration_sec: float,
        chapter_index: Optional[int] = None,
        start_time: Optional[float] = None,
    ) -> None:
        if self._job.cancel_event.is_set() or self._job.state.cancel_requested:
            return
        if self._live_recorder is not None:
            self._live_recorder.add_silence(
                duration_sec,
                chapter_index=chapter_index,
                start_time=start_time,
            )

    def on_live_flush(self, mark_complete: bool = False) -> None:
        if self._job.cancel_event.is_set() or self._job.state.cancel_requested:
            return
        if self._live_recorder is not None:
            self._live_recorder.flush(mark_complete=mark_complete)

    def register_cancel_hook(self, callback: Callable[[], None]) -> None:
        self._manager.register_cancel_hook(self._job.id, callback)

    def clear_cancel_hooks(self) -> None:
        self._manager.clear_cancel_hooks(self._job.id)

    def progress(self, pct: int, etr: str) -> None:
        if self._job.cancel_event.is_set() or self._job.state.cancel_requested:
            return
        pct_clamped = max(0, min(100, int(pct)))
        self._job.state.progress = min(pct_clamped / 100.0, 0.999) if pct_clamped < 100 else 1.0
        self._job.state.etr_str = str(etr)
        self._manager._bus.publish(
            ProgressEvent(
                job_id=self._job.id,
                percent=pct_clamped,
                etr=str(etr),
                processed_chars=self._job.state.processed_chars,
                total_chars=self._job.state.total_chars,
                current_chapter=self._job.state.current_chapter,
            )
        )

    def check_cancelled(self) -> None:
        if self._job.cancel_event.is_set() or self._job.state.cancel_requested:
            raise ConversionCancelled("Job cancelled")

    def wait_if_paused(self) -> None:
        job = self._job
        if not (job.state.pause_requested or job.state.status == JobStatus.PAUSED or not job.pause_event.is_set()):
            return

        with self._manager._lock:
            if job.cancel_event.is_set():
                raise ConversionCancelled("Job cancelled")
            if job.state.status != JobStatus.PAUSED:
                job.state.status = JobStatus.PAUSED
                job.pause_event.clear()
                self._manager._persist_job_locked(job)
                self._manager._publish_status(job.id, JobStatus.PAUSED)
                self._manager._record_log(job.id, "Job paused", level="warning")

        while not job.pause_event.wait(timeout=0.05):
            if job.cancel_event.is_set() or self._manager._stop_event.is_set():
                break

        with self._manager._lock:
            if job.cancel_event.is_set():
                raise ConversionCancelled("Job cancelled")
            if job.state.status == JobStatus.PAUSED:
                job.state.pause_requested = False
                job.state.status = JobStatus.RUNNING
                self._manager._persist_job_locked(job)
                self._manager._publish_status(job.id, JobStatus.RUNNING)
                self._manager._record_log(job.id, "Job resumed", level="info")


class JobManager:
    """Single-worker conversion queue manager backed by SQLiteStore and EventBus."""

    def __init__(
        self,
        store: Optional[SQLiteStore],
        event_bus: EventBus,
        *,
        runner: Callable[[ConversionRequest, ConversionEvents], ConversionResult] = run_conversion,
        poll_interval: float = 0.25,
        auto_start: bool = True,
        register_shutdown: bool = True,
        live_dir: Optional[Path] = None,
        persist_jobs: bool = True,
    ) -> None:
        self._store = store if persist_jobs else None
        self._persist_jobs = bool(persist_jobs and store is not None)
        self._bus = event_bus
        self._runner = runner
        self._poll_interval = poll_interval
        self._lock = threading.RLock()
        self._jobs: Dict[str, ManagedJob] = {}
        self._queue: List[str] = []
        self._live_recorders: Dict[str, LiveStreamRecorder] = {}
        self._cancel_hooks: Dict[str, List[Callable[[], None]]] = {}
        self._final_live_manifests: Dict[str, Dict[str, Any]] = {}
        self._ephemeral_sources: Dict[str, Path] = {}
        self._memory_events: Dict[str, Deque[Dict[str, Any]]] = {}
        self._memory_event_seq = 0
        self._live_root: Optional[Path] = Path(live_dir) if live_dir is not None else None
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None

        if self._persist_jobs:
            self._load_from_store()

        if register_shutdown:
            try:
                from abogen.shutdown import register_cleanup

                register_cleanup(self.shutdown)
            except Exception:
                pass

        if auto_start:
            self.start()

    # ── Lifecycle ────────────────────────────────────────────────────

    def start(self) -> None:
        with self._lock:
            if self._worker_thread is not None and self._worker_thread.is_alive():
                return
            self._stop_event.clear()
            self._worker_thread = threading.Thread(
                target=self._worker_loop,
                name="abogen-job-worker",
                daemon=True,
            )
            self._worker_thread.start()

    def shutdown(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        with self._lock:
            for job in self._jobs.values():
                if job.state.status in {JobStatus.RUNNING, JobStatus.PAUSED}:
                    job.cancel_event.set()
                    job.pause_event.set()
            worker = self._worker_thread
        self._wake_event.set()
        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=timeout)
        with self._lock:
            unique_paths = list(dict.fromkeys(self._ephemeral_sources.values()))
            self._ephemeral_sources.clear()
            for path in unique_paths:
                self._cleanup_ephemeral_file(path)
            for rec in self._live_recorders.values():
                rec.clear_audio()
            self._final_live_manifests.clear()

    def _load_from_store(self) -> None:
        if not self._persist_jobs or self._store is None:
            return
        rows = self._store.list_jobs(limit=10000, offset=0)
        pending_jobs: List[ManagedJob] = []
        with self._lock:
            for row in rows:
                req = request_from_dict(row["request"])
                state = JobState.from_dict(row["state"])
                result = JobResultRecord.from_dict(row["result"])
                job = ManagedJob(
                    id=row["id"],
                    created_at=float(row["created_at"]),
                    queue_position=row["queue_position"],
                    request=req,
                    state=state,
                    result=result,
                )
                if job.state.status == JobStatus.RUNNING:
                    job.state.status = JobStatus.FAILED
                    job.state.error = job.state.error or "Interrupted by restart"
                    job.state.finished_at = job.state.finished_at or time.time()
                    job.queue_position = None
                    self._persist_job_locked(job)
                elif job.state.status == JobStatus.PAUSED and job.state.started_at is not None:
                    job.state.status = JobStatus.FAILED
                    job.state.error = job.state.error or "Interrupted while paused by restart"
                    job.state.finished_at = job.state.finished_at or time.time()
                    job.state.pause_requested = False
                    job.pause_event.set()
                    job.queue_position = None
                    self._persist_job_locked(job)
                elif job.state.status == JobStatus.PENDING:
                    pending_jobs.append(job)

                self._jobs[job.id] = job

            pending_jobs.sort(
                key=lambda j: (
                    j.queue_position if j.queue_position is not None else 10**9,
                    j.created_at,
                )
            )
            self._queue = [j.id for j in pending_jobs]
            self._update_queue_positions_locked()

    # ── Queue & CRUD Operations ──────────────────────────────────────

    @staticmethod
    def _paths_equal(left: Optional[Path], right: Optional[Path]) -> bool:
        if left is None or right is None:
            return False
        try:
            if Path(left) == Path(right):
                return True
        except TypeError:
            return False
        try:
            return Path(left).resolve() == Path(right).resolve()
        except OSError:
            return False

    def _owned_ephemeral_source_locked(self, request: ConversionRequest) -> Optional[Path]:
        """Return the existing ephemeral path backing a cloned request, if any."""
        source = getattr(request, "source_path", None)
        if source is None:
            return None
        for owned in self._ephemeral_sources.values():
            if self._paths_equal(Path(source), owned):
                return owned
        return None

    def enqueue(
        self,
        request: ConversionRequest,
        *,
        ephemeral_source_path: Optional[Path] = None,
    ) -> ManagedJob:
        explicit = Path(ephemeral_source_path) if ephemeral_source_path is not None else None
        return self._enqueue_many([request], [explicit])[0]

    def enqueue_batch(self, requests: List[ConversionRequest]) -> List[ManagedJob]:
        return self._enqueue_many(requests, [None] * len(requests))

    def _enqueue_many(
        self,
        requests: List[ConversionRequest],
        explicit_ephemeral: List[Optional[Path]],
    ) -> List[ManagedJob]:
        if not requests:
            return []
        created: List[ManagedJob] = []
        with self._lock:
            now = time.time()
            for idx, req in enumerate(requests):
                job_id = uuid.uuid4().hex
                job = ManagedJob(
                    id=job_id,
                    created_at=now + idx * 1e-6,
                    queue_position=len(self._queue) + 1,
                    request=req,
                    state=JobState(status=JobStatus.PENDING),
                )
                self._jobs[job_id] = job
                self._queue.append(job_id)
                owned_path = explicit_ephemeral[idx] if idx < len(explicit_ephemeral) else None
                if owned_path is None:
                    # Retried/regenerated jobs share the source file of the
                    # original job; register the new job as a co-owner so
                    # deleting either job never unlinks a still-needed file.
                    owned_path = self._owned_ephemeral_source_locked(req)
                if owned_path is not None:
                    self._ephemeral_sources[job_id] = Path(owned_path)
                self._persist_job_locked(job)
                created.append(job)
            self._update_queue_positions_locked()
            self._wake_event.set()

        for job in created:
            self._publish_status(job.id, JobStatus.PENDING)
            self._record_log(job.id, f"Enqueued {job.request.original_filename or 'conversion'}")
        return created

    def list_jobs(
        self,
        *,
        status: Optional[JobStatus] = None,
        limit: int = 200,
        offset: int = 0,
    ) -> List[ManagedJob]:
        with self._lock:
            jobs = list(self._jobs.values())
            if status is not None:
                jobs = [j for j in jobs if j.state.status == status]
            jobs.sort(key=lambda j: j.created_at, reverse=True)
            return jobs[offset : offset + limit]

    def get_job(self, job_id: str) -> Optional[ManagedJob]:
        with self._lock:
            return self._jobs.get(job_id)

    def get_job_events(
        self,
        job_id: str,
        *,
        since_seq: int = 0,
        limit: int = 500,
    ) -> List[Dict[str, Any]]:
        if not self._persist_jobs or self._store is None:
            with self._lock:
                events = list(self._memory_events.get(job_id) or [])
            return [e for e in events if int(e.get("seq", 0)) > since_seq][:limit]
        return self._store.get_events(job_id=job_id, since_seq=since_seq, limit=limit)

    def pause(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state.status in TERMINAL_STATUSES:
                return False
            if job.state.status == JobStatus.PAUSED or job.state.pause_requested:
                return True

            job.state.pause_requested = True
            job.pause_event.clear()

            if job.state.status == JobStatus.PENDING:
                if job_id in self._queue:
                    self._queue.remove(job_id)
                    self._update_queue_positions_locked()
                job.state.status = JobStatus.PAUSED
                self._persist_job_locked(job)
                self._publish_status(job_id, JobStatus.PAUSED)
                self._record_log(job_id, "Job paused while queued", level="warning")
            else:
                self._persist_job_locked(job)
                self._record_log(
                    job_id,
                    "Pause requested; pausing at next segment boundary.",
                    level="warning",
                )
            return True

    def resume(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state.status in TERMINAL_STATUSES:
                return False

            if job.state.status == JobStatus.PENDING:
                return True

            job.state.pause_requested = False

            if job.state.status == JobStatus.PAUSED and job.state.started_at is None:
                job.state.status = JobStatus.PENDING
                job.pause_event.set()
                if job_id not in self._queue:
                    self._queue.insert(0, job_id)
                self._update_queue_positions_locked()
                self._persist_job_locked(job)
                self._wake_event.set()
                self._publish_status(job_id, JobStatus.PENDING)
                self._record_log(job_id, "Job resumed; returned to queue", level="info")
                return True

            job.pause_event.set()
            if job.state.status == JobStatus.PAUSED:
                job.state.status = JobStatus.RUNNING
                self._persist_job_locked(job)
                self._publish_status(job_id, JobStatus.RUNNING)
            else:
                self._persist_job_locked(job)
            self._record_log(job_id, "Resume requested", level="info")
            return True

    def register_cancel_hook(self, job_id: str, callback: Callable[[], None]) -> None:
        with self._lock:
            self._cancel_hooks.setdefault(job_id, []).append(callback)
            job = self._jobs.get(job_id)
            already_cancelled = bool(job is not None and job.cancel_event.is_set())
        if already_cancelled:
            try:
                callback()
            except Exception:
                pass

    def clear_cancel_hooks(self, job_id: str) -> None:
        with self._lock:
            self._cancel_hooks.pop(job_id, None)

    def cancel(self, job_id: str) -> bool:
        hooks: List[Callable[[], None]] = []
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state.status in TERMINAL_STATUSES:
                return False

            job.state.cancel_requested = True
            job.state.pause_requested = False
            job.cancel_event.set()
            job.pause_event.set()  # Unblock paused worker immediately
            hooks = list(self._cancel_hooks.get(job_id, ()))

            if job.state.status == JobStatus.PENDING or (
                job.state.status == JobStatus.PAUSED and job.state.started_at is None
            ):
                if job_id in self._queue:
                    self._queue.remove(job_id)
                    self._update_queue_positions_locked()
                job.state.status = JobStatus.CANCELLED
                job.state.finished_at = time.time()
                job.queue_position = None
                self._persist_job_locked(job)
                self._publish_status(job_id, JobStatus.CANCELLED)
                self._record_log(job_id, "Job cancelled", level="warning")
                return True

            self._persist_job_locked(job)
            self._publish_status(job_id, JobStatus.CANCELLED)
            self._record_log(job_id, "Cancellation requested", level="warning")

        for hook in hooks:
            try:
                hook()
            except Exception:
                pass
        return True

    def retry(self, job_id: str) -> Optional[ManagedJob]:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.state.status not in TERMINAL_STATUSES:
                return None

            req = job.request
            if req.source_path is not None and req.direct_text is None:
                if not Path(req.source_path).exists():
                    self._record_log(
                        job_id,
                        f"Retry failed: source file missing ({req.source_path})",
                        level="error",
                    )
                    return None

            cloned_request = request_from_dict(request_to_dict(req))
            ephemeral_path = self._ephemeral_sources.get(job_id)
        return self.enqueue(cloned_request, ephemeral_source_path=ephemeral_path)

    @staticmethod
    def _cleanup_ephemeral_file(path: Optional[Path]) -> None:
        if path is None:
            return
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass

    def _release_ephemeral_source_locked(self, job_id: str) -> Optional[Path]:
        """Detach one job's ownership; unlink only when no job needs the file."""
        path = self._ephemeral_sources.pop(job_id, None)
        if path is None:
            return None
        still_needed = any(
            self._paths_equal(owned, path)
            for owned in self._ephemeral_sources.values()
        )
        if still_needed:
            return None
        return path

    def delete(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            if job.state.status == JobStatus.RUNNING or (
                job.state.status == JobStatus.PAUSED and job.state.started_at is not None
            ):
                return False
            if job_id in self._queue:
                self._queue.remove(job_id)
                self._update_queue_positions_locked()
            self._jobs.pop(job_id, None)
            self._final_live_manifests.pop(job_id, None)
            rec = self._live_recorders.pop(job_id, None)
            if rec is not None:
                rec.clear_audio()
            self._memory_events.pop(job_id, None)
            ephemeral_path = self._release_ephemeral_source_locked(job_id)
            self._cleanup_ephemeral_file(ephemeral_path)
            if self._persist_jobs and self._store is not None:
                self._store.delete_job(job_id)
            if self._live_root is not None:
                cleanup_live_dir(self._live_root / job_id)
            return True

    def clear_finished(self) -> int:
        removed = 0
        with self._lock:
            finished_ids = [
                jid for jid, job in self._jobs.items() if job.state.status in TERMINAL_STATUSES
            ]
            for jid in finished_ids:
                self._jobs.pop(jid, None)
                self._final_live_manifests.pop(jid, None)
                rec = self._live_recorders.pop(jid, None)
                if rec is not None:
                    rec.clear_audio()
                self._memory_events.pop(jid, None)
                ephemeral_path = self._release_ephemeral_source_locked(jid)
                self._cleanup_ephemeral_file(ephemeral_path)
                if self._persist_jobs and self._store is not None:
                    self._store.delete_job(jid)
                if self._live_root is not None:
                    cleanup_live_dir(self._live_root / jid)
                removed += 1
        return removed

    def reorder_pending(self, job_id: str, direction: str) -> bool:
        """Move a pending job one slot up or down in the queue."""
        with self._lock:
            if job_id not in self._queue:
                return False
            idx = self._queue.index(job_id)
            if direction == "up" and idx > 0:
                self._queue[idx - 1], self._queue[idx] = self._queue[idx], self._queue[idx - 1]
            elif direction == "down" and idx < len(self._queue) - 1:
                self._queue[idx + 1], self._queue[idx] = self._queue[idx], self._queue[idx + 1]
            else:
                return False
            self._update_queue_positions_locked()
            return True

    def get_live_manifest(self, job_id: str) -> Dict[str, Any]:
        with self._lock:
            snapshot = self._final_live_manifests.get(job_id)
            rec = self._live_recorders.get(job_id)
        # Completed jobs reuse the immutable final snapshot instead of
        # rebuilding and copying every chapter, chunk, and cue on each read.
        if snapshot is not None:
            return snapshot
        if rec is not None:
            return rec.get_manifest()
        if self._live_root is not None:
            return load_live_manifest_from_disk(self._live_root / job_id)
        return {"chapters": [], "chunks": [], "cues": []}

    def get_live_chunk_bytes(self, job_id: str, chunk_index: int) -> Optional[bytes]:
        with self._lock:
            rec = self._live_recorders.get(job_id)
        if rec is not None:
            data = rec.get_chunk_bytes(chunk_index)
            if data is not None:
                return data
        disk_path = self.get_live_chunk_path(job_id, chunk_index)
        if disk_path is not None and disk_path.is_file():
            return disk_path.read_bytes()
        return None

    def get_live_chunk_path(self, job_id: str, chunk_index: int) -> Optional[Path]:
        with self._lock:
            rec = self._live_recorders.get(job_id)
            snapshot = self._final_live_manifests.get(job_id)
        if rec is not None:
            rec_path = rec.get_chunk_path(chunk_index)
            if rec_path is not None:
                return rec_path
        if self._live_root is not None:
            manifest = (
                snapshot
                if snapshot is not None
                else load_live_manifest_from_disk(self._live_root / job_id)
            )
            chunks = manifest.get("chunks") or []
            if 0 <= chunk_index < len(chunks):
                p = self._live_root / job_id / str(chunks[chunk_index].get("filename") or "")
                return p if p.is_file() else None
        return None

    def has_active_jobs(self) -> bool:
        with self._lock:
            return any(
                j.state.status in {JobStatus.PENDING, JobStatus.RUNNING, JobStatus.PAUSED}
                for j in self._jobs.values()
            )

    # ── Worker Execution ─────────────────────────────────────────────

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            job: Optional[ManagedJob] = None
            with self._lock:
                self._wake_event.clear()
                while self._queue:
                    candidate_id = self._queue[0]
                    candidate = self._jobs.get(candidate_id)
                    if candidate is None or candidate.state.status != JobStatus.PENDING:
                        self._queue.pop(0)
                        continue
                    job = self._jobs[self._queue.pop(0)]
                    self._update_queue_positions_locked()
                    break

            if job is None:
                self._wake_event.wait(timeout=self._poll_interval)
                continue

            if job.cancel_event.is_set():
                with self._lock:
                    job.state.status = JobStatus.CANCELLED
                    job.state.finished_at = time.time()
                    self._persist_job_locked(job)
                self._publish_status(job.id, JobStatus.CANCELLED)
                continue

            self._execute_job(job)

    def _execute_job(self, job: ManagedJob) -> None:
        with self._lock:
            job.pause_event.set()
            job.state.pause_requested = False
            job.state.status = JobStatus.RUNNING
            job.state.started_at = time.time()
            job.queue_position = None
            self._persist_job_locked(job)

        self._publish_status(job.id, JobStatus.RUNNING)
        self._record_log(job.id, "Job started", level="info")

        def _publish_live_chunk(payload: Dict[str, Any]) -> None:
            if job.cancel_event.is_set() or job.state.cancel_requested:
                return
            self._bus.publish(
                LiveChunkEvent(
                    job_id=str(payload["job_id"]),
                    chunk_index=int(payload["chunk_index"]),
                    chapter_index=int(payload["chapter_index"]),
                    chapter_title=str(payload["chapter_title"]),
                    start=float(payload["start"]),
                    end=float(payload["end"]),
                    duration=float(payload["duration"]),
                    cues=list(payload.get("cues") or []),
                )
            )

        from abogen.domain.gguf_registry import sample_rate_for_engine

        live_provider = (job.request.tts_provider or "").strip().lower()
        live_model = (getattr(job.request, "tts_model", "") or "").strip()
        live_voice_profile = getattr(job.request, "voice_profile", None)
        if isinstance(live_voice_profile, dict) and live_voice_profile.get("provider"):
            live_provider = str(live_voice_profile["provider"]).strip().lower() or live_provider
        live_sample_rate = sample_rate_for_engine(live_provider, live_model) or 24000
        live_job_dir = (self._live_root / job.id) if self._live_root is not None else None
        recorder = LiveStreamRecorder(
            job.id,
            live_job_dir,
            sample_rate=live_sample_rate,
            on_chunk_flushed=_publish_live_chunk,
        )
        with self._lock:
            self._live_recorders[job.id] = recorder

        events = _ManagedJobEvents(self, job, live_recorder=recorder)
        try:
            res = self._runner(job.request, events)
        except ConversionCancelled:
            recorder.flush(mark_complete=False)
            with self._lock:
                job.state.status = JobStatus.CANCELLED
                job.state.finished_at = time.time()
                self._persist_job_locked(job)
            self._publish_status(job.id, JobStatus.CANCELLED)
            self._record_log(job.id, "Job cancelled", level="warning")
        except Exception as exc:
            _logger.exception("[job %s] conversion failed: %s", job.id, exc)
            with self._lock:
                job.state.status = JobStatus.FAILED
                job.state.error = str(exc)
                job.state.finished_at = time.time()
                self._persist_job_locked(job)
            self._publish_status(job.id, JobStatus.FAILED, error=str(exc))
            self._record_log(job.id, f"Job failed: {exc}", level="error")
        else:
            with self._lock:
                if job.cancel_event.is_set():
                    job.state.status = JobStatus.CANCELLED
                    job.state.finished_at = time.time()
                    self._persist_job_locked(job)
                    status = JobStatus.CANCELLED
                else:
                    job.result = JobResultRecord(
                        audio_path=res.audio_path,
                        subtitle_paths=list(res.subtitle_paths),
                        chapter_paths=list(res.chapter_paths),
                        epub_path=res.epub_path,
                        artifacts=dict(res.artifacts),
                    )
                    job.state.progress = 1.0
                    job.state.etr_str = "00:00:00"
                    job.state.status = JobStatus.COMPLETED
                    job.state.finished_at = time.time()
                    self._persist_job_locked(job)
                    status = JobStatus.COMPLETED

            if status == JobStatus.COMPLETED:
                self._emit_artifacts(job)
                self._bus.publish(ProgressEvent(job_id=job.id, percent=100, etr="00:00:00", current_chapter=job.state.current_chapter))
                self._publish_status(job.id, JobStatus.COMPLETED)
                self._bus.publish(LibraryChangedEvent(reason="job_completed"))
                try:
                    from abogen.application.book_folders import invalidate_library_scan_cache

                    invalidate_library_scan_cache()
                except Exception:
                    pass
                self._record_log(job.id, "Job completed", level="success")
            else:
                self._publish_status(job.id, JobStatus.CANCELLED)
                self._record_log(job.id, "Job cancelled", level="warning")
        finally:
            try:
                recorder.flush(mark_complete=(job.state.status == JobStatus.COMPLETED))
            except Exception:
                pass
            if job.state.status in TERMINAL_STATUSES:
                try:
                    final_manifest = recorder.get_manifest()
                except Exception:
                    final_manifest = None
                with self._lock:
                    if final_manifest is not None and (
                        final_manifest.get("chapters")
                        or final_manifest.get("chunks")
                        or final_manifest.get("cues")
                    ):
                        self._final_live_manifests[job.id] = final_manifest
                    else:
                        self._final_live_manifests.pop(job.id, None)
                recorder.clear_audio()
            job.pause_event.set()

    # ── Internal Helpers ─────────────────────────────────────────────

    def _emit_artifacts(self, job: ManagedJob) -> None:
        if job.result.audio_path:
            self._record_artifact(job.id, "audio", str(job.result.audio_path))
        for sub_path in job.result.subtitle_paths:
            self._record_artifact(job.id, "subtitle", str(sub_path))
        if job.result.epub_path:
            self._record_artifact(job.id, "epub3", str(job.result.epub_path))
        for kind, path in job.result.artifacts.items():
            self._record_artifact(job.id, kind, str(path))

    def _append_event(self, job_id: str, event_type: str, data: Dict[str, Any]) -> None:
        ts = time.time()
        if not self._persist_jobs or self._store is None:
            with self._lock:
                self._memory_event_seq += 1
                buf = self._memory_events.setdefault(job_id, deque(maxlen=1000))
                buf.append(
                    {
                        "seq": self._memory_event_seq,
                        "job_id": job_id,
                        "type": event_type,
                        "timestamp": ts,
                        "data": data,
                    }
                )
            return
        self._store.append_event(
            job_id=job_id,
            event_type=event_type,
            timestamp=ts,
            data=data,
        )

    def _record_artifact(self, job_id: str, kind: str, path: str) -> None:
        self._bus.publish(ArtifactEvent(job_id=job_id, kind=kind, path=path))
        self._append_event(job_id, ArtifactEvent.EVENT_TYPE, {"kind": kind, "path": path})

    def _record_log(self, job_id: str, message: str, *, level: str = "info") -> None:
        self._bus.publish(LogEvent(job_id=job_id, message=message, level=level))
        self._append_event(job_id, LogEvent.EVENT_TYPE, {"message": message, "level": level})

    def _publish_status(
        self,
        job_id: str,
        status: JobStatus,
        *,
        error: Optional[str] = None,
    ) -> None:
        self._bus.publish(StatusEvent(job_id=job_id, status=status.value, error=error))
        self._append_event(job_id, StatusEvent.EVENT_TYPE, {"status": status.value, "error": error})

    def _update_queue_positions_locked(self) -> None:
        for pos, jid in enumerate(self._queue, start=1):
            job = self._jobs.get(jid)
            if job is not None and job.queue_position != pos:
                job.queue_position = pos
                self._persist_job_locked(job)

    def _persist_job_locked(self, job: ManagedJob) -> None:
        if not self._persist_jobs or self._store is None:
            return
        self._store.upsert_job(
            job.id,
            created_at=job.created_at,
            updated_at=time.time(),
            status=job.state.status.value,
            queue_position=job.queue_position,
            original_filename=job.request.original_filename,
            request_dict=request_to_dict(job.request),
            state_dict=job.state.to_dict(),
            result_dict=job.result.to_dict(),
        )


__all__ = [
    "JobManager",
    "JobResultRecord",
    "JobState",
    "JobStatus",
    "ManagedJob",
    "TERMINAL_STATUSES",
]
