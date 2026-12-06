"""Tests for core JobManager (queueing, batch, pause/resume, cancel, retry, persistence)."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import List

from abogen.application.conversion_ports import ConversionCancelled, ConversionEvents, check_conversion_control
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.events import EventBus
from abogen.application.job_manager import JobManager, JobStatus
from abogen.application.storage import SQLiteStore


def test_job_manager_enqueue_batch_runs_and_persists(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "abogen.db")
    bus = EventBus(max_progress_hz=0)
    seen: List[str] = []

    def fake_runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
        seen.append(req.original_filename)
        events.log(f"Running {req.original_filename}")
        events.progress(50, "00:00:01")
        out_path = tmp_path / f"{req.original_filename}.wav"
        out_path.write_bytes(b"RIFF")
        return ConversionResult(audio_path=out_path)

    mgr = JobManager(store, bus, runner=fake_runner, poll_interval=0.02, register_shutdown=False)
    try:
        jobs = mgr.enqueue_batch([
            ConversionRequest(direct_text="one", original_filename="one.txt"),
            ConversionRequest(direct_text="two", original_filename="two.txt"),
        ])
        assert len(jobs) == 2

        deadline = time.time() + 5.0
        while time.time() < deadline:
            if all(mgr.get_job(j.id).state.status == JobStatus.COMPLETED for j in jobs):
                break
            time.sleep(0.02)

        assert seen == ["one.txt", "two.txt"]
        j1 = mgr.get_job(jobs[0].id)
        assert j1.state.status == JobStatus.COMPLETED
        assert j1.result.audio_path == tmp_path / "one.txt.wav"
        assert not mgr.has_active_jobs()

        # Persisted events include logs, statuses, and artifact
        events = mgr.get_job_events(j1.id)
        types = {e["type"] for e in events}
        assert {"job.status", "job.log", "job.artifact"}.issubset(types)

        # Retry clones and re-runs
        retried = mgr.retry(j1.id)
        assert retried is not None and retried.id != j1.id
        deadline = time.time() + 5.0
        while time.time() < deadline:
            if mgr.get_job(retried.id).state.status == JobStatus.COMPLETED:
                break
            time.sleep(0.02)
        assert mgr.get_job(retried.id).state.status == JobStatus.COMPLETED

        # Clear finished removes completed jobs
        cleared = mgr.clear_finished()
        assert cleared == 3
        assert mgr.list_jobs() == []
    finally:
        mgr.shutdown()
        store.close()


def test_job_manager_pause_resume_and_cancel_while_paused(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "abogen.db")
    bus = EventBus(max_progress_hz=0)
    entered_seg1 = threading.Event()
    entered_seg2 = threading.Event()

    def pausable_runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
        entered_seg1.set()
        check_conversion_control(events)
        # Wait until pause has been requested, then check control again
        for _ in range(100):
            if getattr(events._job.state, "pause_requested", False):
                break
            time.sleep(0.01)
        check_conversion_control(events)
        entered_seg2.set()
        return ConversionResult()

    mgr = JobManager(store, bus, runner=pausable_runner, poll_interval=0.02, register_shutdown=False)
    try:
        # Pause & resume a queued (unstarted) job
        gate = threading.Event()

        def blocking_runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
            gate.wait(timeout=2.0)
            return ConversionResult()

        # Test running job pause -> resume -> complete
        job1 = mgr.enqueue(ConversionRequest(direct_text="a", original_filename="a.txt"))
        assert entered_seg1.wait(timeout=2.0)
        assert mgr.pause(job1.id) is True

        deadline = time.time() + 3.0
        while time.time() < deadline:
            if mgr.get_job(job1.id).state.status == JobStatus.PAUSED:
                break
            time.sleep(0.01)
        assert mgr.get_job(job1.id).state.status == JobStatus.PAUSED
        assert not entered_seg2.is_set()

        assert mgr.resume(job1.id) is True
        assert entered_seg2.wait(timeout=2.0)
        deadline = time.time() + 3.0
        while time.time() < deadline:
            if mgr.get_job(job1.id).state.status == JobStatus.COMPLETED:
                break
            time.sleep(0.01)
        assert mgr.get_job(job1.id).state.status == JobStatus.COMPLETED

        # Cancel while paused must unblock immediately and mark CANCELLED
        entered_seg1.clear()
        entered_seg2.clear()
        job2 = mgr.enqueue(ConversionRequest(direct_text="b", original_filename="b.txt"))
        assert entered_seg1.wait(timeout=2.0)
        assert mgr.pause(job2.id) is True
        deadline = time.time() + 3.0
        while time.time() < deadline:
            if mgr.get_job(job2.id).state.status == JobStatus.PAUSED:
                break
            time.sleep(0.01)
        assert mgr.cancel(job2.id) is True
        deadline = time.time() + 3.0
        while time.time() < deadline:
            if mgr.get_job(job2.id).state.status == JobStatus.CANCELLED:
                break
            time.sleep(0.01)
        assert mgr.get_job(job2.id).state.status == JobStatus.CANCELLED
        assert not entered_seg2.is_set()
    finally:
        mgr.shutdown()
        store.close()


def test_job_manager_pending_pause_resume_and_delete(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "abogen.db")
    bus = EventBus(max_progress_hz=0)

    def noop_runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
        return ConversionResult()

    # auto_start=False lets us inspect queued pending pause/resume/delete deterministically
    mgr = JobManager(store, bus, runner=noop_runner, auto_start=False, register_shutdown=False)
    try:
        j = mgr.enqueue(ConversionRequest(direct_text="x", original_filename="x.txt"))
        assert mgr.has_active_jobs() is True
        assert mgr.pause(j.id) is True
        assert mgr.get_job(j.id).state.status == JobStatus.PAUSED
        assert mgr.resume(j.id) is True
        assert mgr.get_job(j.id).state.status == JobStatus.PENDING
        assert mgr.delete(j.id) is True
        assert mgr.get_job(j.id) is None
    finally:
        mgr.shutdown()
        store.close()
