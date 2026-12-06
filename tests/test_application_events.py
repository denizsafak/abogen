"""Tests for abogen.application.events (EventBus, coalescing, replay, async)."""

from __future__ import annotations

import asyncio
import json

from abogen.application.events import (
    EventBus,
    LogEvent,
    ProgressEvent,
    StatusEvent,
)


def test_event_bus_monotonic_seq_and_replay_since() -> None:
    bus = EventBus(max_history=3, max_progress_hz=0)
    e1 = bus.publish(LogEvent(job_id="j1", message="one"))
    e2 = bus.publish(LogEvent(job_id="j1", message="two"))
    e3 = bus.publish(LogEvent(job_id="j1", message="three"))
    e4 = bus.publish(LogEvent(job_id="j1", message="four"))

    assert [e1.seq, e2.seq, e3.seq, e4.seq] == [1, 2, 3, 4]
    replayed = bus.replay_since(2)
    assert [e.seq for e in replayed] == [3, 4]
    assert bus.current_seq == 4

    sse = e4.to_sse()
    assert sse.startswith("id: 4\nevent: job.log\ndata: ")
    payload = json.loads(sse.split("data: ", 1)[1])
    assert payload["data"]["message"] == "four"


def test_event_bus_coalesces_progress_at_4hz_and_flushes_terminal() -> None:
    now = [100.0]
    bus = EventBus(max_progress_hz=4.0, clock=lambda: now[0])

    first = bus.publish(ProgressEvent(job_id="j1", percent=10, etr="00:01:00"))
    now[0] = 100.10  # < 0.25s: coalesced
    dropped = bus.publish(ProgressEvent(job_id="j1", percent=20, etr="00:00:50"))
    now[0] = 100.15  # 100% must NEVER be coalesced
    done_pct = bus.publish(ProgressEvent(job_id="j1", percent=100, etr="00:00:00"))
    status = bus.publish(StatusEvent(job_id="j1", status="completed"))

    assert first is not None and first.seq == 1
    assert dropped is None
    assert done_pct is not None and done_pct.seq == 2
    assert status is not None and status.seq == 3

    # Different job is not throttled by j1; after StatusEvent j1 throttle resets too
    now[0] = 100.16
    after_reset = bus.publish(ProgressEvent(job_id="j1", percent=5, etr="00:00:10"))
    assert after_reset is not None and after_reset.seq == 4


def test_event_bus_subscribe_async_delivers_to_event_loop() -> None:
    async def _run() -> list[int]:
        loop = asyncio.get_running_loop()
        bus = EventBus(max_progress_hz=0)
        q, unsubscribe = bus.subscribe_async(loop, maxsize=2)
        try:
            bus.publish(LogEvent(job_id="j1", message="a"))
            bus.publish(LogEvent(job_id="j1", message="b"))
            bus.publish(LogEvent(job_id="j1", message="c"))  # drops oldest ("a")
            await asyncio.sleep(0)
            items = []
            while not q.empty():
                items.append(q.get_nowait().seq)
            return items
        finally:
            unsubscribe()

    seqs = asyncio.run(_run())
    assert seqs == [2, 3]
