"""Regression test: SSE streams end cleanly on server shutdown (Ctrl+C).

Previously the infinite SSE stream outlived uvicorn's graceful-shutdown
timeout, its task was cancelled through ``BaseHTTPMiddleware``, and the
cancellation escaped as a full "Exception in ASGI application" traceback.
The stream now watches a per-runtime shutdown event that the server
signals first, so it completes normally.
"""

from __future__ import annotations

import asyncio
import logging
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import uvicorn
from fastapi.routing import APIRoute

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.adapters.http.server import _AbogenServer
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


def test_shutdown_turns_slow_request_cancellation_into_clean_503(
    tmp_path: Path,
) -> None:
    """Ctrl+C must not log ASGI CancelledError tracebacks for slow sync endpoints."""

    class _Collect(logging.Handler):
        def __init__(self) -> None:
            super().__init__()
            self.messages: list[tuple[str, str, bool]] = []

        def emit(self, record: logging.LogRecord) -> None:
            self.messages.append(
                (record.levelname, record.getMessage(), bool(record.exc_info))
            )

    collector = _Collect()
    uvicorn_log = logging.getLogger("uvicorn.error")
    old_level = uvicorn_log.level
    uvicorn_log.setLevel(logging.DEBUG)
    uvicorn_log.addHandler(collector)

    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir()
    outputs.mkdir()
    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        auto_start_worker=False,
        register_shutdown=False,
    )
    server = None
    thread = None
    request_thread = None
    try:
        app = create_api_app(
            runtime, static_dir=tmp_path / "no_static", own_runtime=False
        )
        app.router.routes.insert(
            0,
            APIRoute(
                "/api/slow-test",
                lambda: time.sleep(5.0) or {"ok": True},
                methods=["GET"],
            ),
        )
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
        sock.close()

        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="info",
            log_config=None,
            access_log=False,
            timeout_graceful_shutdown=2.0,
            proxy_headers=False,
            forwarded_allow_ips="",
        )
        server = _AbogenServer(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 5.0
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started

        result: dict[str, object] = {}

        def request_slow() -> None:
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/slow-test", timeout=10
                ) as response:
                    result["status"] = response.status
            except urllib.error.HTTPError as exc:
                result["status"] = exc.code
            except Exception as exc:  # pragma: no cover - diagnostic only
                result["error"] = repr(exc)

        request_thread = threading.Thread(target=request_slow, daemon=True)
        request_thread.start()
        time.sleep(0.4)

        started = time.monotonic()
        server.should_exit = True
        thread.join(timeout=6.0)
        elapsed = time.monotonic() - started
        request_thread.join(timeout=2.0)

        assert not thread.is_alive(), "server did not finish shutdown promptly"
        assert elapsed < 5.0, "slow request was not cancelled promptly"
        assert result.get("status") == 503
        errors = [
            message
            for level, message, has_exc in collector.messages
            if level == "ERROR" or has_exc or "Exception in ASGI" in message
        ]
        assert errors == []
    finally:
        if server is not None:
            server.should_exit = True
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)
        if request_thread is not None and request_thread.is_alive():
            request_thread.join(timeout=1.0)
        uvicorn_log.removeHandler(collector)
        uvicorn_log.setLevel(old_level)
        runtime.close()
