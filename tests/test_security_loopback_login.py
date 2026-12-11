"""Loopback auto-login: clearing cookies must not lock the user out.

Regression: after clearing cookies and refreshing, the SPA loaded but
every API call returned 401 (settings/providers/SSE broken) because the
session cookie was gone and there was no way to re-authenticate.
A local-machine server now re-issues the session cookie when a loopback
browser loads the app entry page; remote clients still need the token.
"""

from __future__ import annotations

import asyncio
from typing import List, Optional, Tuple

from abogen.adapters.http.security import (
    AbogenSecurityMiddleware,
    SecurityConfig,
    derive_session_value,
)

TOKEN = "test-launch-token-0123456789abcdef"


async def _ok_app(scope, receive, send) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"text/plain")],
        }
    )
    await send({"type": "http.response.body", "body": b"ok"})


def _scope(
    path: str,
    *,
    client_host: str = "127.0.0.1",
    cookie: Optional[str] = None,
    method: str = "GET",
    host_header: str = "127.0.0.1:8808",
) -> dict:
    headers: List[Tuple[bytes, bytes]] = [(b"host", host_header.encode())]
    if cookie is not None:
        headers.append((b"cookie", f"abogen_session={cookie}".encode()))
    return {
        "type": "http",
        "method": method,
        "path": path,
        "headers": headers,
        "query_string": b"",
        "scheme": "http",
        "server": ("127.0.0.1", 8808),
        "client": (client_host, 50000),
        "root_path": "",
    }


async def _call(middleware: AbogenSecurityMiddleware, scope: dict) -> Tuple[int, List[Tuple[bytes, bytes]]]:
    messages: List[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b""}

    async def send(message: dict) -> None:
        messages.append(message)

    await middleware(scope, receive, send)
    start = next(m for m in messages if m["type"] == "http.response.start")
    return int(start["status"]), list(start.get("headers") or [])


def _set_cookie(headers: List[Tuple[bytes, bytes]]) -> Optional[str]:
    for key, value in headers:
        if key.lower() == b"set-cookie":
            return value.decode("latin-1")
    return None


def _run(
    scope: dict,
    *,
    local_machine: bool = True,
    allowed_hosts: Optional[set] = None,
    loopback_auto_login: bool = True,
) -> Tuple[int, List[Tuple[bytes, bytes]]]:
    middleware = AbogenSecurityMiddleware(
        _ok_app,
        SecurityConfig(
            local_machine=local_machine,
            auth_token=TOKEN,
            allowed_hosts=allowed_hosts
            or {"127.0.0.1", "localhost", "testserver"},
            loopback_auto_login=loopback_auto_login,
        ),
    )
    return asyncio.run(_call(middleware, scope))


def test_loopback_entry_reissues_cookie_after_clear() -> None:
    status, headers = _run(_scope("/"))
    assert status == 200
    cookie = _set_cookie(headers)
    assert cookie is not None
    # The minted cookie carries the derived session value, never the
    # master launch token itself.
    assert cookie.startswith(f"abogen_session={derive_session_value(TOKEN)}")
    assert f"abogen_session={TOKEN}" not in cookie
    assert "Max-Age=31536000" in cookie
    assert "HttpOnly" in cookie


def test_loopback_deep_link_and_stale_cookie_self_heal() -> None:
    # Deep-link entry (SPA route) also re-issues.
    status, headers = _run(_scope("/settings"))
    assert status == 200 and _set_cookie(headers) is not None

    # A stale cookie from a previous token is overwritten with the current one.
    status, headers = _run(_scope("/", cookie="stale-old-token"))
    assert status == 200
    cookie = _set_cookie(headers)
    assert cookie is not None and cookie.startswith(
        f"abogen_session={derive_session_value(TOKEN)}"
    )


def test_loopback_valid_cookie_is_not_reissued() -> None:
    status, headers = _run(_scope("/", cookie=TOKEN))
    assert status == 200
    assert _set_cookie(headers) is None


def test_non_loopback_and_remote_mode_get_no_auto_login() -> None:
    # Remote client IP: no cookie minted on the entry page.
    status, headers = _run(_scope("/", client_host="10.0.0.5"))
    assert status == 200 and _set_cookie(headers) is None

    # LAN Host header: even a loopback client arrived via the LAN
    # address, which is indistinguishable from another LAN device.
    status, headers = _run(
        _scope("/", host_header="192.168.1.50:8808"),
        allowed_hosts={"192.168.1.50", "192.168.1.50:8808"},
    )
    assert status == 200 and _set_cookie(headers) is None


def test_remote_bind_still_auto_logins_loopback_browser() -> None:
    # Standalone servers bind 0.0.0.0 (local_machine=False), yet a
    # same-machine browser on 127.0.0.1 must not be locked out: trust
    # keys on loopback client + loopback Host, not the bind mode. This
    # is the fresh-Firefox-next-to-the-desktop-app case.
    status, headers = _run(_scope("/"), local_machine=False)
    assert status == 200 and _set_cookie(headers) is not None

    status, headers = _run(
        _scope("/", host_header="localhost:8808"), local_machine=False
    )
    assert status == 200 and _set_cookie(headers) is not None


def test_loopback_auto_login_can_be_disabled() -> None:
    # Strict mode (--no-loopback-auto-login): even a same-machine
    # loopback browser gets no cookie from the entry page and must
    # present the launch token explicitly.
    status, headers = _run(_scope("/"), loopback_auto_login=False)
    assert status == 200 and _set_cookie(headers) is None

    status, headers = _run(_scope("/settings"), loopback_auto_login=False)
    assert status == 200 and _set_cookie(headers) is None


def test_api_still_requires_cookie_without_entry_visit() -> None:
    # Direct API access from loopback without a cookie stays 401: recovery
    # happens by loading the app entry page first (as a browser refresh does).
    status, headers = _run(_scope("/api/settings"))
    assert status == 401
    assert _set_cookie(headers) is None

    status, _headers = _run(_scope("/api/settings", cookie=TOKEN))
    assert status == 200
