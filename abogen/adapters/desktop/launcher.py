"""Unified desktop application launcher backed by the FastAPI HTTP/SPA server."""

from __future__ import annotations

import argparse
import logging
import os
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
from abogen.adapters.http.auth_token import (
    load_or_create_auth_token,
    resolve_auth_token,
    resolve_loopback_auto_login,
)
from abogen.adapters.http.console_log import (
    attach_event_bus_logger,
    configure_server_logging,
    print_cli_error,
    print_startup_banner,
)
from abogen.adapters.http.runtime import AppRuntime, create_default_runtime
from abogen.adapters.http.server import DEFAULT_WEB_PORT, resolve_server_port, start_background_server
from abogen.bootstrap import bootstrap_process
from abogen.domain.device import select_device
from abogen.tts_plugin.plugin_manager import get_plugin_manager
from abogen.utils import get_user_settings_dir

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


# load_or_create_auth_token / resolve_auth_token live in
# abogen.adapters.http.auth_token and are re-exported here for
# backward compatibility (tests import them from this module).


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
    port: Optional[int] = None,
    open_browser: bool = True,
    verbose: bool = False,
    desktop_host: Optional[DesktopHost] = None,
    runtime: Optional[AppRuntime] = None,
    auth_token: Optional[str] = None,
    random_auth_token: bool = False,
    loopback_auto_login: Optional[bool] = None,
) -> int:
    """Start loopback FastAPI server, open the selected DesktopHost, and shut down cleanly."""
    bootstrap_process()
    configure_server_logging(verbose=verbose)

    resolved_host = "127.0.0.1"
    if port == 0:
        resolved_port = find_free_port(resolved_host)
    else:
        settings_port = (
            int(runtime.settings_service.get_all().get("web_port", DEFAULT_WEB_PORT))
            if runtime is not None
            else None
        )
        resolved_port = resolve_server_port(
            resolved_host,
            port,
            settings_port=settings_port,
        )
    host_obj = desktop_host or select_desktop_host(host_pref, open_browser=open_browser)
    shutdown_event = threading.Event()

    own_runtime = runtime is None
    if runtime is None:
        # No token unless the user configured one. Precedence:
        # explicit --auth-token > ABOGEN_AUTH_TOKEN >
        # ABOGEN_AUTH_TOKEN_FILE > generated persistent token, but the
        # last one only when the user opts in with
        # --random-auth-token. By default `abogen` runs without the
        # token system (loopback-only desktop server, plain launch URL).
        token = resolve_auth_token(
            explicit_token=auth_token,
            generate_random_token=random_auth_token,
        )
        runtime = create_default_runtime(
            local_machine=True,
            host_mode="desktop",
            auth_token=token,
            loopback_auto_login=resolve_loopback_auto_login(loopback_auto_login),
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

    unsubscribe_events = attach_event_bus_logger(runtime.event_bus)
    next_path = register_initial_files(runtime, files or [])
    server, thread = start_background_server(
        host=resolved_host,
        port=resolved_port,
        runtime=runtime,
        verbose=verbose,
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

        # Printed so the user can sign in from a regular browser (or recover
        # after clearing cookies) by opening this URL once.
        _log.info("Launch URL: %s", launch_url)
        if not runtime.auth_token:
            _log.info(
                "No auth token configured; sign-in is not required. "
                "Pass --auth-token or --random-auth-token (or set ABOGEN_AUTH_TOKEN) to enable it."
            )
        if runtime.auth_token:
            _log.info(
                (
                    "Same-machine browsers via 127.0.0.1 are signed in automatically "
                    "(no token prompt); use --no-loopback-auto-login to require "
                    "the token in every fresh browser."
                    if getattr(runtime, "loopback_auto_login", True)
                    else "Loopback auto-login is OFF: every fresh browser must open the Launch URL (or paste the token) first."
                )
            )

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
        print_startup_banner(
            mode="Desktop App",
            host_shell=host_obj.host_name,
            url=f"http://{resolved_host}:{resolved_port}/",
            device=device,
            providers=providers,
            outputs_dir=runtime.outputs_dir,
            settings_dir=settings_dir,
        )

        host_obj.start(
            launch_url,
            title="abogen",
            has_active_jobs=runtime.job_manager.has_active_jobs,
            shutdown_event=shutdown_event,
        )
        return 0
    finally:
        shutdown_event.set()
        unsubscribe_events()
        server.should_exit = True
        thread.join(timeout=5.0)
        if own_runtime:
            runtime.close()
        abogen_shutdown.request_shutdown()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="abogen",
        description="Launch Abogen with a single unified UI (desktop window or browser).",
        epilog=(
            "Window modes (--window / --host):\n"
            "  auto     Best option for this OS (Chromium app window on Linux; WebView if available)\n"
            "  webview  Built-in desktop window (requires optional 'abogen[desktop]')\n"
            "  app      Standalone borderless window via Chrome/Edge/Chromium\n"
            "  browser  Open in your default web browser tab\n\n"
            "Other commands:\n"
            "  abogen-web                 Start standalone HTTP server (Docker/LAN)\n"
            "  abogen-cli convert book.epub   Convert headless in terminal\n"
            "  abogen-pyqt                Launch legacy PyQt6 GUI (abogen[pyqt])"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--window",
        "--host",
        dest="host",
        choices=("auto", "webview", "app", "browser"),
        default=None,
        help="How to open the UI window (auto, webview, app, browser)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help=f"Local port to bind on 127.0.0.1 (default: {DEFAULT_WEB_PORT} or $ABOGEN_PORT)",
    )
    parser.add_argument(
        "--auth-token",
        default=None,
        help=(
            "Browser sign-in token for this launch (default: $ABOGEN_AUTH_TOKEN "
            "or $ABOGEN_AUTH_TOKEN_FILE; no token = sign-in disabled)"
        ),
    )
    parser.add_argument(
        "--random-auth-token",
        "--persist-auth-token",
        action="store_true",
        help=(
            "Generate (once) and reuse a sign-in token stored in the settings "
            "directory (auth_token file) instead of running without sign-in"
        ),
    )
    parser.add_argument(
        "--no-loopback-auto-login",
        action="store_true",
        help=(
            "Require the launch token in every browser, including fresh "
            "same-machine ones via 127.0.0.1 (default: $ABOGEN_LOOPBACK_AUTO_LOGIN "
            "or automatic sign-in on loopback)"
        ),
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Start the backend without opening a browser window automatically",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Show detailed debug and HTTP access logs in the terminal",
    )
    parser.add_argument(
        "files",
        nargs="*",
        help="Optional book, text, or subtitle files to open right away",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        return launch_desktop(
            files=args.files,
            host_pref=args.host,
            port=args.port,
            open_browser=not args.no_browser,
            verbose=bool(args.verbose),
            auth_token=args.auth_token,
            random_auth_token=bool(args.random_auth_token),
            loopback_auto_login=False if args.no_loopback_auto_login else None,
        )
    except (RuntimeError, ValueError) as exc:
        configure_server_logging(verbose=bool(args.verbose))
        print_cli_error("Failed to launch Abogen", str(exc))
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())


__all__ = [
    "build_launch_url",
    "find_free_port",
    "launch_desktop",
    "load_or_create_auth_token",
    "main",
    "register_initial_files",
    "resolve_auth_token",
    "resolve_loopback_auto_login",
    "wait_for_server_ready",
]
