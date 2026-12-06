"""Single multiplexed Server-Sent Events (SSE) endpoint with replay."""

from __future__ import annotations

import asyncio
from typing import AsyncIterator, Optional

from fastapi import APIRouter, Query, Request
from starlette.responses import StreamingResponse

from abogen.adapters.http.runtime import AppRuntime

router = APIRouter(tags=["events"])


def format_sse_stream_events(
    runtime: AppRuntime,
    *,
    last_event_id: Optional[int] = None,
    heartbeat_seconds: float = 15.0,
) -> AsyncIterator[str]:
    """Build an async SSE generator yielding replayed then live events."""

    async def _gen() -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        queue, unsubscribe = runtime.event_bus.subscribe_async(loop, maxsize=512)
        sent_seqs: set[int] = set()
        try:
            if last_event_id is not None and last_event_id >= 0:
                for env in runtime.event_bus.replay_since(last_event_id):
                    sent_seqs.add(env.seq)
                    yield env.to_sse()

            while True:
                try:
                    env = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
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
