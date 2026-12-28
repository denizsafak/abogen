"""HTTP security middleware and filesystem jail checks."""

from __future__ import annotations

import hashlib
import hmac
import os
import shutil
import stat
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set
from urllib.parse import unquote, urlparse

from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse

from abogen.adapters.http.runtime import AppRuntime
from abogen.domain.path_utils import is_path_within, resolve_path, same_path
from abogen.domain.url_guard import _bare_host

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Applied to every HTTP response unless the handler set its own value.
# ``img-src``/``media-src`` allow ``blob:`` for reader-generated object
# URLs (EPUB contents, audio previews) but no remote http(s) origins, so
# book content cannot phone home to third-party trackers and scripts can
# only load from this origin (clickjacking via ``frame-ancestors`` and
# MIME sniffing via ``nosniff`` are covered too).
_SECURITY_HEADERS = (
    (b"referrer-policy", b"no-referrer"),
    (
        b"content-security-policy",
        (
            b"default-src 'self'; script-src 'self'; "
            b"style-src 'self' 'unsafe-inline'; "
            b"img-src 'self' data: blob:; media-src 'self' blob: data:; "
            b"font-src 'self' data:; connect-src 'self'; "
            b"worker-src 'self' blob:; object-src 'none'; "
            b"base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
        ),
    ),
    (b"x-frame-options", b"DENY"),
    (b"x-content-type-options", b"nosniff"),
    (b"permissions-policy", b"camera=(), microphone=(self), geolocation=()"),
)


def derive_session_value(auth_token: str) -> str:
    """Derive the browser session-cookie value from the launch token.

    The cookie never carries the master token itself: a leaked or
    intercepted cookie (or one minted by loopback auto-login) cannot be
    replayed as the bearer token and does not disclose the long-term
    credential. Rotating the launch token invalidates every cookie.
    """
    return hmac.new(
        auth_token.encode("utf-8"), b"abogen-session-v1", hashlib.sha256
    ).hexdigest()


def _session_cookie_valid(value: str, auth_token: str) -> bool:
    """Accept the derived session value (and, for upgrade compatibility
    with cookies minted before derivation existed, the raw token)."""
    if not value:
        return False
    if hmac.compare_digest(value, derive_session_value(auth_token)):
        return True
    return hmac.compare_digest(value, auth_token)


def _safe_next_redirect(raw_next: Optional[str]) -> str:
    """Validate an optional post-login relative redirect target (prevents open redirects)."""
    if not raw_next:
        return "/"
    # Validate the percent-decoded form as well: ``/%2fevil.com`` must not
    # slip a protocol-relative target past the checks below.
    decoded = unquote(raw_next)
    for candidate in (raw_next, decoded):
        if "\r" in candidate or "\n" in candidate or "\\" in candidate:
            return "/"
        if not candidate.startswith("/") or candidate.startswith("//"):
            return "/"
        parsed = urlparse(candidate)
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


def _host_header_name(host_header: str) -> str:
    """Extract a normalized bare hostname from an HTTP Host header (stripping port)."""
    normalized = (host_header or "").strip().lower()
    if normalized.startswith("["):
        bare = normalized[1:].split("]", 1)[0]
    else:
        bare = normalized.split(":", 1)[0]
    return _bare_host(bare)


def _is_loopback_host(host_header: str) -> bool:
    """True when the Host header names this machine (127.0.0.1/localhost/::1)."""
    bare = _host_header_name(host_header)
    return bare in {"127.0.0.1", "localhost", "::1"} or bare.startswith("127.")


def _is_host_allowed(host_header: str, allowed_hosts: Set[str]) -> bool:
    if not host_header:
        return False
    normalized = host_header.strip().lower()
    allowed_lower = {entry.strip().lower() for entry in allowed_hosts}
    if normalized in allowed_lower:
        return True
    bare = _host_header_name(normalized)
    return bare in allowed_lower or bare in {_host_header_name(e) for e in allowed_lower}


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

    # Token-exchange brute-force guard: at most this many failed
    # attempts per client address inside the window, then HTTP 429.
    _TOKEN_FAIL_LIMIT = 10
    _TOKEN_FAIL_WINDOW_SEC = 60.0

    def __init__(self, app, config: SecurityConfig) -> None:
        self.app = app
        self._config = config
        self._token_failures: Dict[str, List[float]] = {}

    def _token_attempt_blocked(self, client_key: str) -> bool:
        now = time.monotonic()
        if len(self._token_failures) > 1000:
            stale = [
                key
                for key, times in self._token_failures.items()
                if not any(now - t < self._TOKEN_FAIL_WINDOW_SEC for t in times)
            ]
            for key in stale:
                self._token_failures.pop(key, None)
        attempts = [
            t for t in self._token_failures.get(client_key, [])
            if now - t < self._TOKEN_FAIL_WINDOW_SEC
        ]
        if attempts:
            self._token_failures[client_key] = attempts
        else:
            self._token_failures.pop(client_key, None)
        return len(attempts) >= self._TOKEN_FAIL_LIMIT

    def _record_token_failure(self, client_key: str) -> None:
        self._token_failures.setdefault(client_key, []).append(time.monotonic())

    def _session_cookie_header(self, *, secure: bool = False) -> str:
        """Set-Cookie value matching the token-exchange cookie attributes.

        Carries the derived session value, never the master token.
        """
        from http.cookies import SimpleCookie

        cookie = SimpleCookie()
        cookie[self._config.cookie_name] = derive_session_value(
            self._config.auth_token or ""
        )
        morsel = cookie[self._config.cookie_name]
        morsel["httponly"] = ""
        morsel["max-age"] = str(365 * 24 * 3600)
        morsel["path"] = "/"
        morsel["samesite"] = "Lax"
        if secure:
            morsel["secure"] = ""
        header = cookie.output(header="").strip()
        # SimpleCookie omits valueless flags in some Python versions.
        suffix = "; Secure" if secure else ""
        if "httponly" not in header.lower():
            header += "; HttpOnly" + suffix
        elif secure and "secure" not in header.lower():
            header += suffix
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
            client = scope.get("client") or []
            client_key = str(client[0]) if client else "unknown"
            if self._token_attempt_blocked(client_key):
                await JSONResponse({"detail": "Too many failed sign-in attempts"}, status_code=429)(scope, receive, send)
                return
            if not hmac.compare_digest(token_param, self._config.auth_token):
                self._record_token_failure(client_key)
                await JSONResponse({"detail": "Invalid launch token"}, status_code=401)(scope, receive, send)
                return
            self._token_failures.pop(client_key, None)
            target = _safe_next_redirect(request.query_params.get("next"))
            redirect = RedirectResponse(url=target, status_code=303)
            redirect.set_cookie(
                key=self._config.cookie_name,
                value=derive_session_value(self._config.auth_token),
                max_age=365 * 24 * 3600,
                httponly=True,
                samesite="lax",
                path="/",
                secure=request.url.scheme == "https",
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
            elif cookie_val and _session_cookie_valid(cookie_val, self._config.auth_token):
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
        # fresh browser profile, e.g. Firefox next to the local launcher)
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
        _AUTO_LOGIN_EXCLUDED_PATHS = ("/favicon.ico", "/icon.png", "/theme-bootstrap.js")
        if (
            self._config.auth_token
            and self._config.loopback_auto_login
            and request.method in ("GET", "HEAD")
            and not is_api
            and not path.startswith("/assets/")
            and path not in _AUTO_LOGIN_EXCLUDED_PATHS
            and _is_loopback_client(scope)
            and _is_loopback_host(host_header)
            and not _session_cookie_valid(
                request.cookies.get(self._config.cookie_name, ""),
                self._config.auth_token,
            )
        ):
            auto_login_cookie = self._session_cookie_header(
                secure=scope.get("scheme") == "https"
            )

        async def send_with_headers(message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                present = {k.lower() for k, _v in headers}
                for name, value in _SECURITY_HEADERS:
                    if name.lower() not in present:
                        headers.append((name, value))
                if auto_login_cookie:
                    headers.append((b"set-cookie", auto_login_cookie.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


_ephemeral_dir_lock = threading.Lock()
_ephemeral_dir_cache: Optional[Path] = None
_EPHEMERAL_UPLOAD_PREFIX = "abogen-uploads-"
_STALE_EPHEMERAL_UPLOAD_SECONDS = 24 * 60 * 60.0


def get_ephemeral_upload_dir() -> Path:
    """Per-process private (0700) directory for ephemeral uploads.

    ``tempfile.mkdtemp`` creates a uniquely-named 0700 directory, so a
    pre-planted symlink in the shared temp dir cannot redirect writes
    and other local users cannot read uploaded books while a draft or
    OPDS import exists.
    """
    global _ephemeral_dir_cache
    with _ephemeral_dir_lock:
        if _ephemeral_dir_cache is None or not _ephemeral_dir_cache.is_dir():
            directory = Path(tempfile.mkdtemp(prefix=_EPHEMERAL_UPLOAD_PREFIX))
            try:
                os.chmod(directory, 0o700)
            except OSError:
                pass
            _ephemeral_dir_cache = directory
        return _ephemeral_dir_cache


def _is_safe_private_directory(path: Path) -> bool:
    """True when ``path`` is a real directory owned by us with no group/other bits."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if not stat.S_ISDIR(info.st_mode):
        return False
    if hasattr(os, "getuid"):
        try:
            if info.st_uid != os.getuid():
                return False
        except OSError:
            return False
    try:
        if stat.S_IMODE(info.st_mode) & 0o077:
            return False
    except OSError:
        return False
    return True


def cleanup_ephemeral_upload_dir() -> None:
    """Remove this process's ephemeral upload directory and all its files."""
    global _ephemeral_dir_cache
    with _ephemeral_dir_lock:
        directory = _ephemeral_dir_cache
        _ephemeral_dir_cache = None
    if directory is None:
        return
    try:
        if not _is_safe_private_directory(directory):
            return
        shutil.rmtree(directory, ignore_errors=True)
    except OSError:
        pass


def sweep_stale_ephemeral_upload_dirs(
    max_age_seconds: float = _STALE_EPHEMERAL_UPLOAD_SECONDS,
    *,
    temp_root: Optional[Path] = None,
    now: Optional[float] = None,
) -> int:
    """Remove stale ``abogen-uploads-*`` directories left by crashed runs.

    Only private directories (0700, no group/other bits) owned by the
    current user are touched, symlinks are never followed, and the active
    process directory is skipped.
    """
    root = Path(temp_root) if temp_root is not None else Path(tempfile.gettempdir())
    current_time = time.time() if now is None else float(now)
    with _ephemeral_dir_lock:
        active = _ephemeral_dir_cache
    try:
        entries = list(os.scandir(root))
    except OSError:
        return 0
    removed = 0
    for entry in entries:
        if not str(entry.name).startswith(_EPHEMERAL_UPLOAD_PREFIX):
            continue
        candidate = Path(entry.path)
        if active is not None and same_path(candidate, active):
            continue
        try:
            info = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        if not stat.S_ISDIR(info.st_mode):
            continue
        if hasattr(os, "getuid"):
            try:
                if info.st_uid != os.getuid():
                    continue
            except OSError:
                continue
        if stat.S_IMODE(info.st_mode) & 0o077:
            continue
        if current_time - float(info.st_mtime) < float(max_age_seconds):
            continue
        if not _is_safe_private_directory(candidate):
            continue
        try:
            shutil.rmtree(candidate, ignore_errors=True)
        except OSError:
            continue
        removed += 1
    return removed


def resolve_allowed_path(raw_path: str, runtime: AppRuntime) -> Path:
    """Resolve ``raw_path`` and enforce ``fs_roots`` jailing when non-local."""
    if not raw_path or not str(raw_path).strip():
        raise HTTPException(status_code=400, detail="Path is required")

    candidate = resolve_path(str(raw_path))

    if not runtime.local_machine:
        roots = [resolve_path(r) for r in runtime.fs_roots]
        if not any(is_path_within(candidate, root) for root in roots):
            raise HTTPException(status_code=403, detail="Path outside allowed roots")

    return candidate


__all__ = [
    "AbogenSecurityMiddleware",
    "SecurityConfig",
    "cleanup_ephemeral_upload_dir",
    "derive_session_value",
    "get_ephemeral_upload_dir",
    "resolve_allowed_path",
    "sweep_stale_ephemeral_upload_dirs",
]
