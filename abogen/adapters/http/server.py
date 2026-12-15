"""Uvicorn server runner and Rich terminal logging integration."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import socket
import threading
from pathlib import Path
from typing import Optional, Sequence, Set
from urllib.parse import quote

import uvicorn

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.auth_token import resolve_auth_token, resolve_loopback_auto_login
from abogen.adapters.http.sse import signal_sse_shutdown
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


DEFAULT_WEB_PORT = 8808
DEFAULT_BIND_HOST = "127.0.0.1"

_LOOPBACK_BIND_HOSTS = {"127.0.0.1", "::1", "localhost"}


def normalize_bind_host(host: Optional[str]) -> str:
    """Normalize an empty/whitespace bind host to loopback, never wildcard."""
    normalized = str(host or "").strip()
    return normalized or DEFAULT_BIND_HOST


def is_loopback_bind_host(host: str) -> bool:
    """True when ``host`` binds only this machine (loopback).

    An empty host is deliberately NOT loopback: empty values normalize to
    ``DEFAULT_BIND_HOST`` in server entry points, and treating blank as
    loopback previously let an empty ``ABOGEN_HOST``/``--host`` bypass the
    non-loopback auth check while Uvicorn bound all interfaces.
    """
    normalized = str(host or "").strip().lower()
    if not normalized:
        return False
    return normalized in _LOOPBACK_BIND_HOSTS or normalized.startswith("127.")


def is_port_available(host: str, port: int) -> bool:
    """Return True if ``(host, port)`` can be bound cleanly."""
    bind_host = "127.0.0.1" if host in {"", "0.0.0.0"} else ("::1" if host == "::" else host)
    family = socket.AF_INET6 if ":" in bind_host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        # Match Uvicorn's SO_REUSEADDR bind behavior on POSIX so TIME_WAIT sockets
        # left behind by a recently terminated client/SSE session do not falsely
        # block immediate restarts after Ctrl+C.
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host if host in {"0.0.0.0", "::"} else bind_host, int(port)))
            return True
        except OSError:
            return False


def resolve_server_port(
    host: str,
    requested_port: Optional[int] = None,
    *,
    settings_port: Optional[int] = None,
    check_available: bool = True,
) -> int:
    """Resolve the deterministic server port from CLI, env, settings, or default 8808.

    Raises ``RuntimeError`` with an actionable message if the port is already occupied.
    """
    host = normalize_bind_host(host)
    if requested_port is not None and int(requested_port) > 0:
        port = int(requested_port)
    else:
        env_raw = (os.environ.get("ABOGEN_PORT") or "").strip()
        if env_raw:
            try:
                port = int(env_raw)
            except ValueError as exc:
                raise ValueError(f"Invalid ABOGEN_PORT value: {env_raw!r}") from exc
        elif settings_port is not None and int(settings_port) > 0:
            port = int(settings_port)
        else:
            try:
                from abogen.application.settings_service import SettingsService

                saved = SettingsService().get_all().get("web_port", DEFAULT_WEB_PORT)
                port = int(saved or DEFAULT_WEB_PORT)
            except Exception:
                port = DEFAULT_WEB_PORT

    if not (1 <= port <= 65535):
        raise ValueError(f"Port must be between 1 and 65535, got {port}")

    if check_available and not is_port_available(host, port):
        display_host = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
        raise RuntimeError(
            f"Port {port} on {display_host} is already in use. "
            f"Another Abogen instance or service may be running. "
            f"Pass --port <port> or set ABOGEN_PORT to choose a different port."
        )
    return port


class _AbogenServer(uvicorn.Server):
    """Uvicorn server that ends live SSE streams cleanly on shutdown.

    Uvicorn's graceful shutdown waits ``timeout_graceful_shutdown`` for
    connections to finish, then cancels remaining tasks. An SSE stream
    never finishes on its own, so every Ctrl+C with a browser connected
    timed out and the cancelled task escaped as a full
    "Exception in ASGI application" traceback. Signalling the SSE
    generators first lets each response complete normally - no timeout,
    no cancellation, no traceback.
    """

    async def shutdown(self, sockets=None) -> None:
        runtime = None
        try:
            runtime = getattr(getattr(self.config.app, "state", None), "runtime", None)
            if runtime is not None:
                runtime.http_shutting_down = True
                signal_sse_shutdown(runtime)
        except Exception:
            pass
        # Let SSE streams observe the shutdown flag and finish their response
        # normally before cancelling leftover requests. The poll interval in
        # the SSE generator is 0.25s; a short grace also lets quick requests
        # complete on their own.
        try:
            await asyncio.sleep(0.35)
        except asyncio.CancelledError:
            pass
        # Slow sync endpoints cannot be interrupted in their worker thread,
        # but cancelling their ASGI tasks lets the shutdown middleware return
        # a clean 503 instead of Uvicorn logging a timeout traceback.
        pending = [
            task
            for task in list(self.server_state.tasks)
            if not task.done()
        ]
        for task in pending:
            task.cancel("Server shutting down")
        if pending:
            try:
                await asyncio.wait(pending, timeout=0.75)
            except Exception:
                pass
        await super().shutdown(sockets)


def run_http_server(
    *,
    host: str = "127.0.0.1",
    port: Optional[int] = None,
    runtime: Optional[AppRuntime] = None,
    enforce_host: bool = True,
    verbose: bool = False,
    auth_token: Optional[str] = None,
    auth_token_file: Optional[str] = None,
    random_auth_token: bool = False,
    disable_auth: bool = False,
    loopback_auto_login: Optional[bool] = None,
) -> None:
    """Run the FastAPI HTTP server synchronously (blocking).

    Auth token resolution (when no runtime is supplied): explicit
    ``auth_token`` > ``ABOGEN_AUTH_TOKEN`` > token file
    (``auth_token_file`` / ``ABOGEN_AUTH_TOKEN_FILE``) > generated
    random token when ``random_auth_token`` is set. With none of
    these (and ``disable_auth`` unset) the server runs without
    authentication, suitable for trusted local-only setups.
    """
    bootstrap_process()
    configure_server_logging(verbose=verbose)

    host = normalize_bind_host(host)
    is_loopback = is_loopback_bind_host(host)
    resolved_port = resolve_server_port(
        host,
        port,
        settings_port=(
            int(runtime.settings_service.get_all().get("web_port", DEFAULT_WEB_PORT))
            if runtime is not None
            else None
        ),
    )

    own_runtime = runtime is None
    resolved_auth_token: Optional[str] = None
    if runtime is None:
        settings_dir_for_token = Path(
            os.environ.get("ABOGEN_SETTINGS_DIR") or get_user_settings_dir()
        )
        resolved_auth_token = resolve_auth_token(
            explicit_token=auth_token,
            token_file=auth_token_file,
            settings_dir=settings_dir_for_token,
            generate_random_token=random_auth_token,
            disable_auth=disable_auth,
        )
        auth_token = resolved_auth_token
        if auth_token and len(auth_token) < 16:
            logging.getLogger("abogen.runtime").warning(
                "Auth token is short (%d chars); use at least 16 characters for LAN exposure.",
                len(auth_token),
            )
        allowed: Set[str] = {
            f"127.0.0.1:{resolved_port}",
            f"localhost:{resolved_port}",
            "127.0.0.1",
            "localhost",
        }
        # The bind address is a legitimate Host value only when it names
        # a specific interface; wildcard binds (0.0.0.0/::) must not make
        # "Host: 0.0.0.0" requests pass validation.
        if host not in {"0.0.0.0", "::"}:
            allowed.add(host)
            allowed.add(f"{host}:{resolved_port}")
        extra = os.environ.get("ABOGEN_ALLOWED_HOSTS", "")
        for item in extra.split(","):
            if item.strip():
                allowed.add(item.strip().lower())
        runtime = create_default_runtime(
            local_machine=is_loopback,
            host_mode="web",
            auth_token=auth_token,
            loopback_auto_login=resolve_loopback_auto_login(loopback_auto_login),
            allowed_hosts=allowed,
        )

    # Fail closed: a server reachable from other machines must never
    # silently run without authentication. Loopback binds are exempt
    # (local launcher, local-only use); off-loopback binds require a
    # sign-in token unless the operator explicitly passed --no-auth,
    # and short tokens are rejected outright instead of warned about.
    _effective_token = resolved_auth_token if own_runtime else runtime.auth_token
    if not is_loopback:
        if _effective_token and len(_effective_token) < 16:
            raise ValueError(
                f"Auth token is too short ({len(_effective_token)} chars) for a "
                f"non-loopback bind ({host}). Use at least 16 characters "
                "(32+ recommended), e.g. --random-auth-token or ABOGEN_AUTH_TOKEN."
            )
        if not _effective_token and not disable_auth:
            raise ValueError(
                f"Refusing to bind {host} without authentication: anyone who can "
                "reach this server could use it. Configure a sign-in token "
                "(--auth-token, ABOGEN_AUTH_TOKEN, --auth-token-file, or "
                "--random-auth-token), bind 127.0.0.1 for local-only use, or "
                "pass --no-auth to explicitly accept the risk."
            )
        if disable_auth:
            logging.getLogger("abogen.runtime").warning(
                "WARNING: authentication explicitly disabled (--no-auth) while "
                "binding %s - anyone who can reach this server has full control.",
                host,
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
            mode="Standalone Server",
            host_shell=None,
            url=f"http://{display_host}:{resolved_port}/",
            device=device,
            providers=providers,
            outputs_dir=runtime.outputs_dir,
            settings_dir=settings_dir,
        )
        if host == "0.0.0.0":
            logging.getLogger("abogen.runtime").info(
                "Listening on all interfaces (0.0.0.0:%d)", resolved_port
            )
        if resolved_auth_token:
            # Opened once per browser/device, this exchanges the token
            # for a year-long HttpOnly cookie (see security middleware).
            # Access logs redact the token value.
            logging.getLogger("abogen.runtime").info(
                "Sign-in URL (open once in each browser): http://%s:%d/?t=%s",
                display_host,
                resolved_port,
                quote(resolved_auth_token, safe=""),
            )
            logging.getLogger("abogen.runtime").info(
                (
                    "Browsers on this machine via 127.0.0.1 are signed in automatically; "
                    "use --no-loopback-auto-login to require the token in every browser."
                    if runtime.loopback_auto_login
                    else "Loopback auto-login is OFF: every fresh browser must open the sign-in URL (or paste the token) first."
                )
            )

        app = create_api_app(runtime, enforce_host=enforce_host, own_runtime=own_runtime)
        config = uvicorn.Config(
            app,
            host=host,
            port=resolved_port,
            log_level="debug" if verbose else "info",
            log_config=None,
            access_log=verbose,
            timeout_graceful_shutdown=2.0,
            # Never trust X-Forwarded-* by default: a same-host reverse
            # proxy would otherwise make every remote visitor look like
            # a loopback client (auto-login / local-machine trust).
            proxy_headers=False,
            forwarded_allow_ips="",
        )
        server = _AbogenServer(config)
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
    """Start Uvicorn in a background daemon thread (used by the local launcher)."""
    configure_server_logging(verbose=verbose)
    host = normalize_bind_host(host)
    app = create_api_app(runtime, enforce_host=enforce_host, own_runtime=False)
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="debug" if verbose else "warning",
        log_config=None,
        access_log=verbose,
        timeout_graceful_shutdown=2.0,
        proxy_headers=False,
        forwarded_allow_ips="",
    )
    server = _AbogenServer(config)
    thread = threading.Thread(target=server.run, name="abogen-http", daemon=True)
    thread.start()
    return server, thread


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(
        prog="abogen-server",
        description="Start the standalone Abogen server for browsers, LAN, or Docker.",
        epilog=(
            "Examples:\n"
            "  abogen-server --host 127.0.0.1 --port 8808   Local browser only\n"
            "  abogen-server --host 0.0.0.0 --port 8808     Share on your local network"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("ABOGEN_HOST", "127.0.0.1"),
        help="Network address to listen on (default: $ABOGEN_HOST or 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help=f"HTTP port number (default: $ABOGEN_PORT, saved setting, or {DEFAULT_WEB_PORT})",
    )
    auth_group = parser.add_mutually_exclusive_group()
    auth_group.add_argument(
        "--auth-token",
        default=None,
        help=(
            "Browser sign-in token (default: $ABOGEN_AUTH_TOKEN, then "
            "$ABOGEN_AUTH_TOKEN_FILE, then none = auth disabled)"
        ),
    )
    auth_group.add_argument(
        "--no-auth",
        action="store_true",
        help="Disable token sign-in even if ABOGEN_AUTH_TOKEN is set",
    )
    parser.add_argument(
        "--auth-token-file",
        default=None,
        help="Read the sign-in token from this file (default: $ABOGEN_AUTH_TOKEN_FILE)",
    )
    parser.add_argument(
        "--random-auth-token",
        "--persist-auth-token",
        action="store_true",
        help=(
            "Generate (once) and reuse a sign-in token stored in the settings "
            "directory (auth_token file), so LAN browsers can sign in with "
            "the printed sign-in URL without managing an env var"
        ),
    )
    parser.add_argument(
        "--no-loopback-auto-login",
        action="store_true",
        help=(
            "Require the sign-in token in every browser, including fresh "
            "same-machine ones via 127.0.0.1 (default: $ABOGEN_LOOPBACK_AUTO_LOGIN "
            "or auto sign-in on loopback)"
        ),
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
    # Import here to keep module import light for CLI help paths.
    from abogen.adapters.http.console_log import print_cli_error

    try:
        run_http_server(
            host=normalize_bind_host(args.host),
            port=args.port,
            enforce_host=not args.no_host_check,
            verbose=bool(args.verbose),
            auth_token=args.auth_token,
            auth_token_file=args.auth_token_file,
            random_auth_token=bool(args.random_auth_token),
            disable_auth=bool(args.no_auth),
            loopback_auto_login=False if args.no_loopback_auto_login else None,
        )
    except (RuntimeError, ValueError) as exc:
        print_cli_error("Failed to start Abogen server", str(exc))
        raise SystemExit(1) from exc


__all__ = [
    "DEFAULT_BIND_HOST",
    "DEFAULT_WEB_PORT",
    "ScrubTokenAccessFilter",
    "is_loopback_bind_host",
    "is_port_available",
    "main",
    "normalize_bind_host",
    "resolve_server_port",
    "run_http_server",
    "start_background_server",
]
