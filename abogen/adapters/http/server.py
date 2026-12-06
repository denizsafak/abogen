"""Uvicorn server runner and token-scrubbing logging filter."""

from __future__ import annotations

import argparse
import logging
import os
import re
import threading
from typing import Optional, Sequence, Set

import uvicorn

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import AppRuntime, create_default_runtime
from abogen.bootstrap import bootstrap_process
from abogen.utils import setup_console_logging

_TOKEN_QUERY_RE = re.compile(r"([?&]t=)[^&\s\"']+")


class ScrubTokenAccessFilter(logging.Filter):
    """Redacts ``?t=<token>`` from Uvicorn access log messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str) and "t=" in record.msg:
                record.msg = _TOKEN_QUERY_RE.sub(r"\1<redacted>", record.msg)
            if record.args:
                if isinstance(record.args, tuple):
                    record.args = tuple(
                        _TOKEN_QUERY_RE.sub(r"\1<redacted>", arg)
                        if isinstance(arg, str) and "t=" in arg
                        else arg
                        for arg in record.args
                    )
        except Exception:
            pass
        return True


def run_http_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8808,
    runtime: Optional[AppRuntime] = None,
    enforce_host: bool = True,
) -> None:
    """Run the FastAPI HTTP server synchronously (blocking)."""
    bootstrap_process()
    setup_console_logging()

    access_logger = logging.getLogger("uvicorn.access")
    access_logger.addFilter(ScrubTokenAccessFilter())

    own_runtime = runtime is None
    if runtime is None:
        is_loopback = host in {"127.0.0.1", "::1", "localhost"}
        auth_token = os.environ.get("ABOGEN_AUTH_TOKEN") or None
        allowed: Set[str] = {
            f"{host}:{port}",
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            host,
            "127.0.0.1",
            "localhost",
        }
        extra = os.environ.get("ABOGEN_ALLOWED_HOSTS", "")
        for item in extra.split(","):
            if item.strip():
                allowed.add(item.strip().lower())
        runtime = create_default_runtime(
            local_machine=is_loopback,
            host_mode="web",
            auth_token=auth_token,
            allowed_hosts=allowed,
        )

    app = create_api_app(runtime, enforce_host=enforce_host, own_runtime=own_runtime)
    config = uvicorn.Config(app, host=host, port=port, log_level="info")
    server = uvicorn.Server(config)
    server.run()


def start_background_server(
    *,
    host: str,
    port: int,
    runtime: AppRuntime,
    enforce_host: bool = True,
) -> tuple[uvicorn.Server, threading.Thread]:
    """Start Uvicorn in a background daemon thread (used by DesktopHost)."""
    logging.getLogger("uvicorn.access").addFilter(ScrubTokenAccessFilter())
    app = create_api_app(runtime, enforce_host=enforce_host, own_runtime=False)
    config = uvicorn.Config(app, host=host, port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="abogen-http", daemon=True)
    thread.start()
    return server, thread


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(prog="abogen-web", description="Run the Abogen HTTP server.")
    parser.add_argument(
        "--host",
        default=os.environ.get("ABOGEN_HOST", "0.0.0.0"),
        help="Bind host address (default: $ABOGEN_HOST or 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("ABOGEN_PORT", "8808")),
        help="Listen port (default: $ABOGEN_PORT or 8808)",
    )
    parser.add_argument(
        "--no-host-check",
        action="store_true",
        help="Disable HTTP Host header validation",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    run_http_server(
        host=args.host,
        port=args.port,
        enforce_host=not args.no_host_check,
    )


__all__ = [
    "ScrubTokenAccessFilter",
    "main",
    "run_http_server",
    "start_background_server",
]
