"""Single multiplexed Server-Sent Events (SSE) endpoint with replay."""

from __future__ import annotations

import asyncio
from typing import AsyncIterator, Optional

from fastapi import APIRouter, Query, Request
from starlette.responses import StreamingResponse

from abogen.adapters.http.runtime import AppRuntime

router = APIRouter(tags=["events"])

# How often an idle stream wakes up to check for server shutdown. Kept well
# below uvicorn's graceful-shutdown timeout so Ctrl+C ends SSE streams
# cleanly instead of the server cancelling their tasks after a timeout
# (which surfaced as a full "Exception in ASGI application" traceback).
_SHUTDOWN_POLL_SECONDS = 0.25


def _shutdown_event(runtime: AppRuntime) -> asyncio.Event:
    """Return (creating on first use) this loop's SSE shutdown event."""
    loop = asyncio.get_running_loop()
    events = runtime.sse_shutdown_events
    event = events.get(loop)
    if event is None:
        event = asyncio.Event()
        events[loop] = event
    return event


def signal_sse_shutdown(runtime: AppRuntime) -> None:
    """Ask every live SSE stream on this runtime to finish cleanly.

    Safe to call from any thread: the event is set via
    ``call_soon_threadsafe`` on each loop that has served streams.
    """
    for loop, event in list(runtime.sse_shutdown_events.items()):
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:
            # Loop already closed; nothing left to signal.
            pass


def format_sse_stream_events(
    runtime: AppRuntime,
    *,
    last_event_id: Optional[int] = None,
    heartbeat_seconds: float = 15.0,
) -> AsyncIterator[str]:
    """Build an async SSE generator yielding replayed then live events."""

    async def _gen() -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        shutdown = _shutdown_event(runtime)
        queue, unsubscribe = runtime.event_bus.subscribe_async(loop, maxsize=512)
        sent_seqs: set[int] = set()
        try:
            if last_event_id is not None and last_event_id >= 0 and not shutdown.is_set():
                for env in runtime.event_bus.replay_since(last_event_id):
                    sent_seqs.add(env.seq)
                    yield env.to_sse()

            next_heartbeat = loop.time() + heartbeat_seconds
            while not shutdown.is_set():
                try:
                    env = await asyncio.wait_for(
                        queue.get(), timeout=_SHUTDOWN_POLL_SECONDS
                    )
                except asyncio.TimeoutError:
                    if loop.time() >= next_heartbeat:
                        yield ": heartbeat\n\n"
                        next_heartbeat = loop.time() + heartbeat_seconds
                    continue
                if env.seq in sent_seqs:
                    continue
                yield env.to_sse()
        finally:
            unsubscribe()

    return _gen()


@router.get("/api/events")
async def stream_events(
    request: Request,
    last_event_id: Optional[int] = Query(default=None, ge=0),
) -> StreamingResponse:
    runtime: AppRuntime = request.app.state.runtime
    header_id = request.headers.get("last-event-id")
    effective_last_id = last_event_id
    if effective_last_id is None and header_id is not None:
        try:
            effective_last_id = int(header_id.strip())
        except ValueError:
            effective_last_id = None

    return StreamingResponse(
        format_sse_stream_events(runtime, last_event_id=effective_last_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
