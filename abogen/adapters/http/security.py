"""HTTP security middleware and filesystem jail checks."""

from __future__ import annotations

import hmac
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Set
from urllib.parse import urlparse

from fastapi import HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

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


def _is_host_allowed(host_header: str, allowed_hosts: Set[str]) -> bool:
    if not host_header:
        return False
    normalized = host_header.strip().lower()
    if normalized in allowed_hosts:
        return True
    bare_host = normalized.split(":", 1)[0]
    return bare_host in allowed_hosts


class AbogenSecurityMiddleware(BaseHTTPMiddleware):
    """Enforces Host validation, token-to-cookie auth, and CSRF protections."""

    def __init__(self, app, config: SecurityConfig) -> None:
        super().__init__(app)
        self._config = config

    async def dispatch(self, request: Request, call_next) -> Response:
        host_header = (request.headers.get("host") or "").strip()

        if self._config.enforce_host and not _is_host_allowed(host_header, self._config.allowed_hosts):
            return JSONResponse({"detail": "Invalid Host header"}, status_code=400)

        # Exchange ?t=<token> query parameter on / for an HttpOnly SameSite=Lax cookie
        token_param = request.query_params.get("t")
        if (
            self._config.auth_token
            and request.method in ("GET", "HEAD")
            and request.url.path == "/"
            and token_param is not None
        ):
            if not hmac.compare_digest(token_param, self._config.auth_token):
                return JSONResponse({"detail": "Invalid launch token"}, status_code=401)
            target = _safe_next_redirect(request.query_params.get("next"))
            redirect = RedirectResponse(url=target, status_code=303)
            redirect.set_cookie(
                key=self._config.cookie_name,
                value=self._config.auth_token,
                httponly=True,
                samesite="lax",
                path="/",
            )
            redirect.headers["Referrer-Policy"] = "no-referrer"
            return redirect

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
                return JSONResponse({"detail": "Authentication required"}, status_code=401)

        if is_api and request.method in _MUTATING_METHODS:
            origin = (request.headers.get("origin") or "").strip()
            if origin:
                if origin.lower() == "null":
                    return JSONResponse({"detail": "Origin rejected"}, status_code=403)
                origin_netloc = urlparse(origin).netloc.lower()
                if origin_netloc != host_header.lower():
                    return JSONResponse({"detail": "Origin mismatch"}, status_code=403)

            if self._config.auth_token and used_cookie_auth:
                if request.headers.get("x-abogen-client") != "1":
                    return JSONResponse({"detail": "Missing X-Abogen-Client header"}, status_code=403)

        response = await call_next(request)
        if "Referrer-Policy" not in response.headers:
            response.headers["Referrer-Policy"] = "no-referrer"
        return response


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
