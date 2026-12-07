"""FastAPI application factory for Abogen HTTP + SPA delivery."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from abogen.adapters.http.routers import (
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
) -> FastAPI:
    """Create and configure the FastAPI app bound to ``runtime``."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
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
    _api_log = logging.getLogger("abogen.http")

    @app.exception_handler(Exception)
    async def _log_unhandled_exception(request: Request, exc: Exception):
        _api_log.exception(
            "Unhandled error on %s %s",
            request.method,
            request.url.path,
            exc_info=exc,
        )
        return JSONResponse({"detail": str(exc) or "Internal server error"}, status_code=500)

    @app.middleware("http")
    async def _log_server_errors(request: Request, call_next):
        response = await call_next(request)
        if response.status_code >= 500:
            _api_log.error(
                "HTTP %s on %s %s",
                response.status_code,
                request.method,
                request.url.path,
            )
        return response

    app.add_middleware(
        AbogenSecurityMiddleware,
        config=SecurityConfig(
            local_machine=runtime.local_machine,
            auth_token=runtime.auth_token,
            allowed_hosts=runtime.allowed_hosts,
            enforce_host=enforce_host,
        ),
    )

    app.include_router(system.router)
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
                and candidate.is_relative_to(resolved_static.resolve())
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
