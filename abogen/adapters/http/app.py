"""FastAPI application factory for Abogen HTTP + SPA delivery."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from abogen.adapters.http.routers import (
    activity,
    drafts,
    integrations,
    jobs,
    library,
    listen_only,
    models,
    overrides,
    progress,
    providers,
    settings,
    system,
    voices,
)
from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.security import AbogenSecurityMiddleware, SecurityConfig
from abogen.adapters.http.sse import router as sse_router
from abogen.constants import VERSION
from abogen.domain.path_utils import is_path_within

DEFAULT_STATIC_DIR = Path(__file__).resolve().parent / "static"

_DEV_HELPER_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>abogen · frontend not built</title>
  <style>
    body { font-family: system-ui, sans-serif; max-width: 640px; margin: 4rem auto; padding: 0 1.5rem; color: #1e293b; line-height: 1.6; }
    code, pre { background: #f1f5f9; padding: 0.2rem 0.4rem; border-radius: 6px; font-size: 0.9rem; }
    pre { padding: 1rem; overflow-x: auto; }
  </style>
</head>
<body>
  <h1>Abogen API server is running</h1>
  <p>The compiled frontend assets were not found in <code>abogen/adapters/http/static/</code>.</p>
  <p>During development, run the Vite dev server alongside this backend:</p>
  <pre>cd frontend &amp;&amp; npm install &amp;&amp; npm run dev</pre>
  <p>Or inspect the API documentation at <a href="/api/docs">/api/docs</a> and OpenAPI schema at <a href="/api/openapi.json">/api/openapi.json</a>.</p>
</body>
</html>
"""


def create_api_app(
    runtime: AppRuntime,
    *,
    static_dir: Optional[Path] = None,
    enforce_host: bool = True,
    own_runtime: bool = False,
    auto_update_runtime: Optional[bool] = None,
) -> FastAPI:
    """Create and configure the FastAPI app bound to ``runtime``."""

    _api_log = logging.getLogger("abogen.http")

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        should_auto_update = (
            auto_update_runtime
            if auto_update_runtime is not None
            else not bool(os.environ.get("PYTEST_CURRENT_TEST"))
        )
        if should_auto_update:
            def _startup_runtime_check() -> None:
                try:
                    runtime.engine_service.start_runtime_update(automatic=True)
                except Exception as exc:
                    _api_log.debug("audio.cpp startup update check skipped: %s", exc)

            threading.Thread(
                target=_startup_runtime_check,
                name="abogen-audiocpp-startup-check",
                daemon=True,
            ).start()
        try:
            yield
        finally:
            if own_runtime:
                runtime.close()

    app = FastAPI(
        title="Abogen API",
        version=VERSION,
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.runtime = runtime

    @app.exception_handler(Exception)
    async def _log_unhandled_exception(request: Request, exc: Exception):
        # Details (paths, upstream bodies) stay in the server log; the
        # client gets a generic message that cannot leak internals.
        _api_log.exception(
            "Unhandled error on %s %s",
            request.method,
            request.url.path,
            exc_info=exc,
        )
        return JSONResponse({"detail": "Internal server error"}, status_code=500)

    class _LogServerErrorsMiddleware:
        """Pure-ASGI 5xx logger.

        Deliberately not ``BaseHTTPMiddleware``: that wrapper buffers
        streaming bodies through a memory stream and breaks cancellation
        of long-lived responses such as the SSE stream (on shutdown the
        cancelled stream escaped as a full ASGI traceback).
        """

        def __init__(self, asgi_app) -> None:
            self._app = asgi_app

        async def __call__(self, scope, receive, send) -> None:
            if scope["type"] != "http":
                await self._app(scope, receive, send)
                return

            async def send_wrapper(message) -> None:
                if message["type"] == "http.response.start" and message["status"] >= 500:
                    _api_log.error(
                        "HTTP %s on %s %s",
                        message["status"],
                        scope["method"],
                        scope["path"],
                    )
                await send(message)

            await self._app(scope, receive, send_wrapper)

    app.add_middleware(_LogServerErrorsMiddleware)

    class _StaticCacheHeadersMiddleware:
        """Standard cache policy for the built SPA (sector-standard split):

        - HTML (the entry document that references hashed bundles):
          ``no-cache`` - always revalidate (cheap ETag/304 when unchanged),
          so a rebuild's new bundle is picked up immediately with no
          cookie/data clearing and no hard refresh.
        - Hashed assets under ``/assets/`` (Vite content-hashed filenames):
          ``public, max-age=31536000, immutable`` - safe to cache forever
          because any content change produces a new filename. This is
          also where the theme CSS lives, so theme changes from a rebuild
          arrive with the new bundle instead of a stale cached one.
        - Other static files (unhashed icons): short ``max-age``.
        - ``/api/*`` responses are left untouched (routers set their own
          ``no-store`` where needed).
        """

        def __init__(self, asgi_app) -> None:
            self._app = asgi_app

        async def __call__(self, scope, receive, send) -> None:
            if scope["type"] != "http":
                await self._app(scope, receive, send)
                return
            path = scope.get("path", "")
            if path.startswith("/api/"):
                await self._app(scope, receive, send)
                return

            async def send_wrapper(message) -> None:
                if message["type"] == "http.response.start":
                    headers = [
                        (k, v)
                        for k, v in (message.get("headers") or [])
                        if k.lower() != b"cache-control"
                    ]
                    content_type = next(
                        (v.decode("latin-1") for k, v in headers if k.lower() == b"content-type"),
                        "",
                    )
                    if path.startswith("/assets/"):
                        cache_value = "public, max-age=31536000, immutable"
                    elif "text/html" in content_type:
                        cache_value = "no-cache"
                    else:
                        cache_value = "public, max-age=3600"
                    message = {
                        **message,
                        "headers": [*headers, (b"cache-control", cache_value.encode("latin-1"))],
                    }
                await send(message)

            await self._app(scope, receive, send_wrapper)

    app.add_middleware(_StaticCacheHeadersMiddleware)

    app.add_middleware(
        AbogenSecurityMiddleware,
        config=SecurityConfig(
            local_machine=runtime.local_machine,
            auth_token=runtime.auth_token,
            allowed_hosts=runtime.allowed_hosts,
            enforce_host=enforce_host,
            loopback_auto_login=getattr(runtime, "loopback_auto_login", True),
        ),
    )

    class _ShutdownCancellationMiddleware:
        """Finish requests cleanly when Uvicorn cancels them on shutdown.

        Sync endpoints run in anyio worker threads. During Ctrl+C a slow
        request can outlive the graceful-shutdown window, and Uvicorn then
        cancels its ASGI task. Without this guard the CancelledError escapes
        to Uvicorn's generic handler and logs a full "Exception in ASGI
        application" traceback even though shutdown is proceeding normally.
        """

        def __init__(self, asgi_app) -> None:
            self._app = asgi_app

        async def __call__(self, scope, receive, send) -> None:
            if scope["type"] != "http":
                await self._app(scope, receive, send)
                return

            started = False
            completed = False

            async def tracked_send(message) -> None:
                nonlocal started, completed
                if message["type"] == "http.response.start":
                    started = True
                elif message["type"] == "http.response.body" and not message.get(
                    "more_body", False
                ):
                    completed = True
                await send(message)

            try:
                await self._app(scope, receive, tracked_send)
            except asyncio.CancelledError:
                if not getattr(runtime, "http_shutting_down", False):
                    raise
                try:
                    if not started:
                        body = b'{"detail":"Server is shutting down"}'
                        await send(
                            {
                                "type": "http.response.start",
                                "status": 503,
                                "headers": [
                                    (b"content-type", b"application/json"),
                                    (b"content-length", str(len(body)).encode("ascii")),
                                    (b"connection", b"close"),
                                ],
                            }
                        )
                        await send(
                            {
                                "type": "http.response.body",
                                "body": body,
                                "more_body": False,
                            }
                        )
                    elif not completed:
                        await send(
                            {
                                "type": "http.response.body",
                                "body": b"",
                                "more_body": False,
                            }
                        )
                except BaseException:
                    # The client may already be gone; shutdown still proceeds.
                    pass

    app.add_middleware(_ShutdownCancellationMiddleware)

    app.include_router(system.router)
    app.include_router(activity.router)
    app.include_router(library.router)
    app.include_router(jobs.router)
    app.include_router(drafts.router)
    app.include_router(listen_only.router)
    app.include_router(voices.router)
    app.include_router(overrides.router)
    app.include_router(integrations.router)
    app.include_router(models.router)
    app.include_router(providers.router)
    app.include_router(settings.router)
    app.include_router(progress.router)
    app.include_router(sse_router)

    resolved_static = Path(static_dir) if static_dir is not None else DEFAULT_STATIC_DIR
    resolved_static_root = resolved_static.resolve()
    index_file = resolved_static / "index.html"

    if index_file.exists():
        assets_dir = resolved_static / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str):
            if full_path.startswith("api/") or full_path == "api":
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (resolved_static / full_path).resolve()
            if (
                full_path
                and candidate.is_file()
                and is_path_within(candidate, resolved_static_root)
            ):
                return FileResponse(candidate)
            return FileResponse(index_file)
    else:

        @app.get("/", include_in_schema=False)
        @app.get("/{full_path:path}", include_in_schema=False)
        def dev_helper(full_path: str = ""):
            if full_path.startswith("api/") or full_path == "api":
                raise HTTPException(status_code=404, detail="Not found")
            return HTMLResponse(_DEV_HELPER_HTML, status_code=200)

    return app


__all__ = ["DEFAULT_STATIC_DIR", "create_api_app"]
