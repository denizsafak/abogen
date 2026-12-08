"""Regression test: SSE streams end cleanly on server shutdown (Ctrl+C).

Previously the infinite SSE stream outlived uvicorn's graceful-shutdown
timeout, its task was cancelled through ``BaseHTTPMiddleware``, and the
cancellation escaped as a full "Exception in ASGI application" traceback.
The stream now watches a per-runtime shutdown event that the server
signals first, so it completes normally.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from abogen.adapters.http.runtime import create_default_runtime
from abogen.adapters.http.sse import format_sse_stream_events, signal_sse_shutdown


def _make_runtime(tmp_path: Path):
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    return create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        auto_start_worker=False,
        register_shutdown=False,
    )


def test_sse_stream_ends_cleanly_on_shutdown_signal(tmp_path: Path) -> None:
    runtime = _make_runtime(tmp_path)
    try:
        async def scenario() -> list[str]:
            stream = format_sse_stream_events(runtime, heartbeat_seconds=0.05)
            first = await asyncio.wait_for(stream.__anext__(), timeout=3)
            assert first == ": heartbeat\n\n"

            signal_sse_shutdown(runtime)

            async def collect_rest() -> list[str]:
                return [chunk async for chunk in stream]

            # Must terminate on its own (no cancellation, no hang).
            return await asyncio.wait_for(collect_rest(), timeout=3)

        remaining = asyncio.run(scenario())
        # At most one already-due heartbeat may slip out before the loop
        # re-checks the shutdown flag; the stream must then end.
        assert all(chunk == ": heartbeat\n\n" for chunk in remaining)
        # The stream unsubscribed itself from the event bus.
        assert runtime.event_bus._async_subs == []
    finally:
        runtime.close()
