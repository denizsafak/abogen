"""Unified desktop application launcher backed by the FastAPI HTTP/SPA server."""

from __future__ import annotations

import argparse
import logging
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import List, Optional, Sequence
from urllib.parse import quote

import abogen.shutdown as abogen_shutdown
from abogen.adapters.desktop.hosts import DesktopHost, select_desktop_host
from abogen.adapters.http.runtime import AppRuntime, create_default_runtime
from abogen.adapters.http.server import start_background_server
from abogen.bootstrap import bootstrap_process
from abogen.utils import setup_console_logging

_log = logging.getLogger("abogen.desktop.launcher")


def find_free_port(host: str = "127.0.0.1") -> int:
    """Bind an ephemeral TCP socket on ``host`` and return an available port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def wait_for_server_ready(
    host: str,
    port: int,
    *,
    timeout: float = 15.0,
    interval: float = 0.05,
) -> bool:
    """Poll ``/api/health`` until HTTP 200 or ``timeout`` seconds elapse."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = f"http://{host}:{port}/api/health"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with opener.open(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, OSError, ValueError):
            pass
        time.sleep(interval)
    return False


def build_launch_url(
    host: str,
    port: int,
    token: str,
    next_path: Optional[str] = None,
) -> str:
    """Construct the tokenized launch URL exchanged for an HttpOnly session cookie."""
    base = f"http://{host}:{port}/?t={quote(token, safe='')}"
    if next_path:
        base += f"&next={quote(next_path, safe='/')}"
    return base


def register_initial_files(runtime: AppRuntime, files: Sequence[str]) -> Optional[str]:
    """Create initial drafts for CLI file arguments and return studio route if any succeeded."""
    created_ids: List[str] = []
    for raw in files:
        if not raw or not str(raw).strip():
            continue
        candidate = Path(raw).expanduser()
        if not candidate.is_file():
            _log.warning("Ignoring non-existent input file: %s", candidate)
            continue
        try:
            draft = runtime.draft_service.create_from_path(candidate.resolve())
            created_ids.append(draft.id)
        except Exception as exc:
            _log.warning("Failed to open initial file %s: %s", candidate, exc)
    if created_ids:
        return f"/studio/{created_ids[0]}"
    return None


def launch_desktop(
    files: Optional[Sequence[str]] = None,
    *,
    host_pref: Optional[str] = None,
    port: int = 0,
    open_browser: bool = True,
    desktop_host: Optional[DesktopHost] = None,
    runtime: Optional[AppRuntime] = None,
) -> int:
    """Start loopback FastAPI server, open the selected DesktopHost, and shut down cleanly."""
    bootstrap_process()
    setup_console_logging()

    resolved_host = "127.0.0.1"
    resolved_port = port or find_free_port(resolved_host)
    host_obj = desktop_host or select_desktop_host(host_pref, open_browser=open_browser)
    shutdown_event = threading.Event()

    own_runtime = runtime is None
    if runtime is None:
        token = secrets.token_urlsafe(32)
        runtime = create_default_runtime(
            local_machine=True,
            host_mode="desktop",
            auth_token=token,
            allowed_hosts={
                f"{resolved_host}:{resolved_port}",
                f"localhost:{resolved_port}",
                resolved_host,
                "localhost",
            },
            shutdown_callback=shutdown_event.set,
        )
    else:
        runtime.allowed_hosts.update(
            {
                f"{resolved_host}:{resolved_port}",
                f"localhost:{resolved_port}",
                resolved_host,
                "localhost",
            }
        )
        if runtime.shutdown_callback is None:
            runtime.shutdown_callback = shutdown_event.set

    next_path = register_initial_files(runtime, files or [])
    server, thread = start_background_server(
        host=resolved_host,
        port=resolved_port,
        runtime=runtime,
    )

    try:
        if not wait_for_server_ready(resolved_host, resolved_port):
            _log.error("Abogen HTTP server failed to become ready on port %s", resolved_port)
            return 1

        if runtime.auth_token:
            launch_url = build_launch_url(
                resolved_host,
                resolved_port,
                runtime.auth_token,
                next_path=next_path,
            )
        else:
            launch_url = f"http://{resolved_host}:{resolved_port}{next_path or '/'}"

        host_obj.start(
            launch_url,
            title="abogen",
            has_active_jobs=runtime.job_manager.has_active_jobs,
            shutdown_event=shutdown_event,
        )
        return 0
    finally:
        shutdown_event.set()
        server.should_exit = True
        thread.join(timeout=5.0)
        if own_runtime:
            runtime.close()
        abogen_shutdown.request_shutdown()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="abogen",
        description="Launch the Abogen desktop application.",
    )
    parser.add_argument(
        "--host",
        choices=("auto", "webview", "app", "browser"),
        default=None,
        help="Desktop shell preference (default: auto or $ABOGEN_DESKTOP_HOST)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Loopback HTTP port (default: ephemeral free port)",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open a browser window in browser fallback mode",
    )
    parser.add_argument(
        "files",
        nargs="*",
        help="Optional book or text files to open in Studio on launch",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    return launch_desktop(
        files=args.files,
        host_pref=args.host,
        port=args.port,
        open_browser=not args.no_browser,
    )


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())


__all__ = [
    "build_launch_url",
    "find_free_port",
    "launch_desktop",
    "main",
    "register_initial_files",
    "wait_for_server_ready",
]
