"""Resolution of the web-server launch token.

The token is the one credential that signs a browser in: presented
once as ``?t=<token>`` on the entry page it is exchanged for a
year-long HttpOnly cookie. How a token is obtained is configurable,
in decreasing precedence:

1. an explicit token passed by the caller (CLI ``--auth-token``),
2. the ``ABOGEN_AUTH_TOKEN`` environment variable,
3. a token file (``--auth-token-file PATH`` or ``ABOGEN_AUTH_TOKEN_FILE``),
4. a generated-and-persisted token in ``<settings_dir>/auth_token``,
   only when the caller opts in (``--random-auth-token`` on either
   launcher) so the token survives restarts without having to manage
   an env var.

With none of these the server runs **without authentication** - this
is the default for both launchers: no token is invented, generated,
or required unless the user configured one. An explicit token file
that is missing or empty is
a hard error: silently falling back to no-auth (or to a different
token than the operator configured) would be a security footgun.
"""

from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path
from typing import Mapping, Optional, Union

TOKEN_FILENAME = "auth_token"
_log = logging.getLogger("abogen.http.auth_token")


def _clean(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def read_auth_token_file(path: Union[str, Path]) -> str:
    """Read a token from ``path``, raising ValueError if unusable."""
    file_path = Path(path).expanduser()
    try:
        content = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Could not read auth token file {file_path}: {exc}") from exc
    token = _clean(content)
    if token is None:
        raise ValueError(f"Auth token file {file_path} is empty.")
    return token


def load_or_create_auth_token(settings_dir: Optional[Path] = None) -> str:
    """Return the persistent generated token, creating it once.

    Stored owner-only (0600) in the user settings directory so the
    browser's session cookie survives app restarts.
    """
    if settings_dir is None:
        from abogen.utils import get_user_settings_dir

        directory = Path(get_user_settings_dir())
    else:
        directory = Path(settings_dir)
    token_path = directory / TOKEN_FILENAME
    try:
        existing = token_path.read_text(encoding="utf-8").strip()
        if len(existing) >= 32:
            return existing
    except OSError:
        pass

    token = secrets.token_urlsafe(32)
    try:
        directory.mkdir(parents=True, exist_ok=True)
        fd = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(token + "\n")
        try:
            os.chmod(token_path, 0o600)
        except OSError:
            pass
    except OSError as exc:
        _log.warning("Could not persist the auth token (%s); using a one-time token", exc)
    return token


_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}


def resolve_loopback_auto_login(
    explicit: Optional[bool] = None,
    *,
    environ: Optional[Mapping[str, str]] = None,
) -> bool:
    """Whether same-machine loopback browsers are signed in automatically.

    Default True (convenience: a fresh local browser/profile loads the
    app via 127.0.0.1 and is issued the session cookie by the entry
    page). Set ``ABOGEN_LOOPBACK_AUTO_LOGIN=0`` (or pass
    ``--no-loopback-auto-login``) to require the token in *every*
    browser, including fresh same-machine ones; the printed launch URL
    then becomes the way in.
    """
    if explicit is not None:
        return bool(explicit)
    env = os.environ if environ is None else environ
    raw = _clean(env.get("ABOGEN_LOOPBACK_AUTO_LOGIN"))
    if raw is None:
        return True
    lowered = raw.lower()
    if lowered in _TRUE_VALUES:
        return True
    if lowered in _FALSE_VALUES:
        return False
    raise ValueError(
        f"Invalid ABOGEN_LOOPBACK_AUTO_LOGIN value: {raw!r} (expected 1/0, true/false, yes/no, or on/off)."
    )


def resolve_auth_token(
    *,
    explicit_token: Optional[str] = None,
    token_file: Optional[Union[str, Path]] = None,
    settings_dir: Optional[Path] = None,
    generate_random_token: bool = False,
    disable_auth: bool = False,
    environ: Optional[Mapping[str, str]] = None,
) -> Optional[str]:
    """Resolve the effective auth token following the precedence rules.

    Returns None when authentication is disabled (``disable_auth`` or
    no token configured anywhere). Raises ValueError for a configured
    but unreadable/empty token file.
    """
    if disable_auth:
        return None

    explicit = _clean(explicit_token)
    if explicit:
        return explicit

    env = os.environ if environ is None else environ
    from_env = _clean(env.get("ABOGEN_AUTH_TOKEN"))
    if from_env:
        return from_env

    file_value = token_file if token_file is not None else env.get("ABOGEN_AUTH_TOKEN_FILE")
    if file_value:
        return read_auth_token_file(file_value)

    if generate_random_token:
        return load_or_create_auth_token(settings_dir)

    return None


__all__ = [
    "TOKEN_FILENAME",
    "load_or_create_auth_token",
    "read_auth_token_file",
    "resolve_auth_token",
    "resolve_loopback_auto_login",
]
