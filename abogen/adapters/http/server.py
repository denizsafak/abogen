"""Uvicorn server runner and Rich terminal logging integration."""

from __future__ import annotations

import argparse
import logging
import os
import threading
from pathlib import Path
from typing import Optional, Sequence, Set

import uvicorn

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.console_log import (
    ScrubTokenAccessFilter,
    attach_event_bus_logger,
    configure_server_logging,
    print_startup_banner,
)
from abogen.adapters.http.runtime import AppRuntime, create_default_runtime
from abogen.bootstrap import bootstrap_process
from abogen.domain.device import select_device
from abogen.tts_plugin.plugin_manager import get_plugin_manager
from abogen.utils import get_user_settings_dir


def run_http_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8808,
    runtime: Optional[AppRuntime] = None,
    enforce_host: bool = True,
    verbose: bool = False,
) -> None:
    """Run the FastAPI HTTP server synchronously (blocking)."""
    bootstrap_process()
    configure_server_logging(verbose=verbose)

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

    unsubscribe = attach_event_bus_logger(runtime.event_bus)
    try:
        try:
            device = select_device().upper()
        except Exception:
            device = "CPU"
        try:
            providers = [m.name for m in get_plugin_manager().list_plugins()]
        except Exception:
            providers = ["kokoro"]

        settings_dir = Path(
            os.environ.get("ABOGEN_SETTINGS_DIR") or get_user_settings_dir()
        )
        display_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
        print_startup_banner(
            mode="Standalone Web Server",
            host_shell=None,
            url=f"http://{display_host}:{port}/",
            device=device,
            providers=providers,
            outputs_dir=runtime.outputs_dir,
            settings_dir=settings_dir,
        )
        if host == "0.0.0.0":
            logging.getLogger("abogen.runtime").info(
                "Listening on all interfaces (0.0.0.0:%d)", port
            )

        app = create_api_app(runtime, enforce_host=enforce_host, own_runtime=own_runtime)
        config = uvicorn.Config(
            app,
            host=host,
            port=port,
            log_level="debug" if verbose else "info",
            log_config=None,
            access_log=verbose,
        )
        server = uvicorn.Server(config)
        server.run()
    finally:
        unsubscribe()


def start_background_server(
    *,
    host: str,
    port: int,
    runtime: AppRuntime,
    enforce_host: bool = True,
    verbose: bool = False,
) -> tuple[uvicorn.Server, threading.Thread]:
    """Start Uvicorn in a background daemon thread (used by DesktopHost)."""
    configure_server_logging(verbose=verbose)
    app = create_api_app(runtime, enforce_host=enforce_host, own_runtime=False)
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="debug" if verbose else "warning",
        log_config=None,
        access_log=verbose,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="abogen-http", daemon=True)
    thread.start()
    return server, thread


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(
        prog="abogen-web",
        description="Start the standalone Abogen web server for browsers, LAN, or Docker.",
        epilog=(
            "Examples:\n"
            "  abogen-web --host 127.0.0.1 --port 8808   Local browser only\n"
            "  abogen-web --host 0.0.0.0 --port 8808     Share on your local network"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("ABOGEN_HOST", "0.0.0.0"),
        help="Network address to listen on (default: $ABOGEN_HOST or 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("ABOGEN_PORT", "8808")),
        help="HTTP port number (default: $ABOGEN_PORT or 8808)",
    )
    parser.add_argument(
        "--no-host-check",
        action="store_true",
        help="Allow requests with any HTTP Host header (for reverse proxies)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Show detailed debug and HTTP access logs in the terminal",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    run_http_server(
        host=args.host,
        port=args.port,
        enforce_host=not args.no_host_check,
        verbose=bool(args.verbose),
    )


__all__ = [
    "ScrubTokenAccessFilter",
    "main",
    "run_http_server",
    "start_background_server",
]
