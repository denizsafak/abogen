"""HTTP security middleware and filesystem jail checks."""

from __future__ import annotations

import hmac
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Set
from urllib.parse import urlparse

from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from abogen.adapters.http.runtime import AppRuntime

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _safe_next_redirect(raw_next: Optional[str]) -> str:
    """Validate an optional post-login relative redirect target (prevents open redirects)."""
    if not raw_next:
        return "/"
    if "\r" in raw_next or "\n" in raw_next:
        return "/"
    if not raw_next.startswith("/") or raw_next.startswith("//") or raw_next.startswith("/\\"):
        return "/"
    parsed = urlparse(raw_next)
    if parsed.scheme or parsed.netloc:
        return "/"
    return raw_next


@dataclass
class SecurityConfig:
    local_machine: bool = True
    auth_token: Optional[str] = None
    allowed_hosts: Set[str] = field(default_factory=lambda: {"127.0.0.1", "localhost", "testserver"})
    enforce_host: bool = True
    cookie_name: str = "abogen_session"
    # When True (default), a same-machine browser loading the app via a
    # loopback address is signed in automatically. Set False (CLI
    # --no-loopback-auto-login / ABOGEN_LOOPBACK_AUTO_LOGIN=0) to
    # require the launch token in every browser, including fresh
    # same-machine profiles.
    loopback_auto_login: bool = True


def _is_loopback_client(scope) -> bool:
    """True when the ASGI client address is this machine's loopback."""
    client = scope.get("client") or []
    host = str(client[0]).lower() if client else ""
    return (
        host in {"127.0.0.1", "::1", "localhost"}
        or host.startswith("127.")
        or host.startswith("::ffff:127.")
    )


def _is_loopback_host(host_header: str) -> bool:
    """True when the Host header names this machine (127.0.0.1/localhost/::1)."""
    normalized = (host_header or "").strip().lower()
    if normalized.startswith("["):
        bare = normalized[1:].split("]", 1)[0]
    else:
        bare = normalized.split(":", 1)[0]
    return bare in {"127.0.0.1", "localhost", "::1"} or bare.startswith("127.")


def _is_host_allowed(host_header: str, allowed_hosts: Set[str]) -> bool:
    if not host_header:
        return False
    normalized = host_header.strip().lower()
    if normalized in allowed_hosts:
        return True
    bare_host = normalized.split(":", 1)[0]
    return bare_host in allowed_hosts


class AbogenSecurityMiddleware:
    """Enforces Host validation, token-to-cookie auth, and CSRF protections.

    A browser on this machine loading the app via a loopback address is
    automatically (re-)issued the session cookie, so clearing cookies
    (or using a second browser/profile) never locks the user out;
    clients via LAN addresses always need the token exchange.

    Pure ASGI middleware (not ``BaseHTTPMiddleware``): the SSE stream is
    long-lived and streaming, and ``BaseHTTPMiddleware`` wraps response
    bodies in a memory-stream task group that mishandles cancellation -
    on Ctrl+C the cancelled stream surfaced as a full ASGI traceback
    ("timeout graceful shutdown exceeded"). Pure ASGI pass-through lets
    cancellation and disconnects propagate cleanly.
    """

    def __init__(self, app, config: SecurityConfig) -> None:
        self.app = app
        self._config = config

    def _session_cookie_header(self) -> str:
        """Set-Cookie value matching the token-exchange cookie attributes."""
        from http.cookies import SimpleCookie

        cookie = SimpleCookie()
        cookie[self._config.cookie_name] = self._config.auth_token or ""
        morsel = cookie[self._config.cookie_name]
        morsel["httponly"] = ""
        morsel["max-age"] = str(365 * 24 * 3600)
        morsel["path"] = "/"
        morsel["samesite"] = "Lax"
        header = cookie.output(header="").strip()
        # SimpleCookie omits valueless flags in some Python versions.
        if "httponly" not in header.lower():
            header += "; HttpOnly"
        return header

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Read-only request parsing from the scope; the body is never read.
        request = Request(scope)
        host_header = (request.headers.get("host") or "").strip()

        if self._config.enforce_host and not _is_host_allowed(host_header, self._config.allowed_hosts):
            await JSONResponse({"detail": "Invalid Host header"}, status_code=400)(scope, receive, send)
            return

        # Exchange ?t=<token> query parameter on / for an HttpOnly SameSite=Lax cookie
        token_param = request.query_params.get("t")
        if (
            self._config.auth_token
            and request.method in ("GET", "HEAD")
            and request.url.path == "/"
            and token_param is not None
        ):
            if not hmac.compare_digest(token_param, self._config.auth_token):
                await JSONResponse({"detail": "Invalid launch token"}, status_code=401)(scope, receive, send)
                return
            target = _safe_next_redirect(request.query_params.get("next"))
            redirect = RedirectResponse(url=target, status_code=303)
            redirect.set_cookie(
                key=self._config.cookie_name,
                value=self._config.auth_token,
                max_age=365 * 24 * 3600,
                httponly=True,
                samesite="lax",
                path="/",
            )
            redirect.headers["Referrer-Policy"] = "no-referrer"
            await redirect(scope, receive, send)
            return

        path = request.url.path
        is_api = path.startswith("/api/")
        is_health = path == "/api/health"

        used_cookie_auth = False
        if is_api and not is_health and self._config.auth_token:
            cookie_val = request.cookies.get(self._config.cookie_name, "")
            auth_header = request.headers.get("authorization", "")
            bearer_val = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""

            if bearer_val and hmac.compare_digest(bearer_val, self._config.auth_token):
                used_cookie_auth = False
            elif cookie_val and hmac.compare_digest(cookie_val, self._config.auth_token):
                used_cookie_auth = True
            else:
                await JSONResponse({"detail": "Authentication required"}, status_code=401)(scope, receive, send)
                return

        if is_api and request.method in _MUTATING_METHODS:
            origin = (request.headers.get("origin") or "").strip()
            if origin:
                if origin.lower() == "null":
                    await JSONResponse({"detail": "Origin rejected"}, status_code=403)(scope, receive, send)
                    return
                origin_netloc = urlparse(origin).netloc.lower()
                if origin_netloc != host_header.lower():
                    await JSONResponse({"detail": "Origin mismatch"}, status_code=403)(scope, receive, send)
                    return

            if self._config.auth_token and used_cookie_auth:
                if request.headers.get("x-abogen-client") != "1":
                    await JSONResponse({"detail": "Missing X-Abogen-Client header"}, status_code=403)(scope, receive, send)
                    return

        # Loopback auto-login: when this same machine loads the app via a
        # loopback address (127.0.0.1/localhost), (re-)issue the session
        # cookie if missing/stale. Without this, clearing cookies (or a
        # fresh browser profile, e.g. Firefox next to the desktop app)
        # left the UI loaded but every API call at 401. Trust is keyed
        # on the loopback client AND loopback Host header, not on how
        # the server is bound: a 0.0.0.0 standalone server still signs
        # in same-machine 127.0.0.1 browsers, while visits via the LAN
        # IP (client and/or Host non-loopback) still need the token
        # exchange above. Direct API calls still require the cookie, and
        # a malicious cross-origin page cannot use the minted cookie
        # (mutating cookie-auth requests need the X-Abogen-Client header
        # and a matching Origin, which cross-origin pages cannot forge).
        auto_login_cookie: Optional[str] = None
        if (
            self._config.auth_token
            and self._config.loopback_auto_login
            and request.method in ("GET", "HEAD")
            and not is_api
            and not path.startswith("/assets/")
            and _is_loopback_client(scope)
            and _is_loopback_host(host_header)
            and not hmac.compare_digest(
                request.cookies.get(self._config.cookie_name, ""),
                self._config.auth_token,
            )
        ):
            auto_login_cookie = self._session_cookie_header()

        async def send_with_headers(message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                if not any(k.lower() == b"referrer-policy" for k, _v in headers):
                    headers.append((b"referrer-policy", b"no-referrer"))
                if auto_login_cookie:
                    headers.append((b"set-cookie", auto_login_cookie.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def resolve_allowed_path(raw_path: str, runtime: AppRuntime) -> Path:
    """Resolve ``raw_path`` and enforce ``fs_roots`` jailing when non-local."""
    if not raw_path or not str(raw_path).strip():
        raise HTTPException(status_code=400, detail="Path is required")

    candidate = Path(str(raw_path)).expanduser().resolve()

    if not runtime.local_machine:
        roots = [Path(r).resolve() for r in runtime.fs_roots]
        if not any(candidate == root or candidate.is_relative_to(root) for root in roots):
            raise HTTPException(status_code=403, detail="Path outside allowed roots")

    return candidate


__all__ = [
    "AbogenSecurityMiddleware",
    "SecurityConfig",
    "resolve_allowed_path",
]
