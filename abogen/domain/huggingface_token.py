"""Hugging Face access-token storage.

Gated repositories and higher rate limits need a token. Abogen stores one
token locally with owner-only permissions, masks it in every response and only
uses it for model downloads. The ``HF_TOKEN`` / ``HUGGING_FACE_HUB_TOKEN``
environment variables keep working and take precedence, so existing setups do
not have to paste the token again.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

import httpx

from abogen.domain.path_utils import atomic_write_bytes

_TOKEN_ENV_KEYS = ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN")
_MASK = "hf_****************"

#: Last username Hugging Face confirmed for the saved token. Never a secret:
#: only the account name is kept so the Models page can show who is connected.
_last_username = ""


def _settings_dir() -> Path:
    from abogen.domain.model_paths import resolve_settings_dir

    return resolve_settings_dir()


def token_path() -> Path:
    override = os.environ.get("ABOGEN_HF_TOKEN_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    return _settings_dir() / "huggingface_token.json"


def _read_file() -> str:
    path = token_path()
    if not path.is_file():
        return ""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return ""
    if isinstance(raw, dict):
        return str(raw.get("token") or "").strip()
    return ""


def read_token() -> str:
    """Return the effective token: environment first, then the saved file."""
    for key in _TOKEN_ENV_KEYS:
        value = os.environ.get(key, "").strip()
        if value:
            return value
    return _read_file()


def token_source() -> str:
    for key in _TOKEN_ENV_KEYS:
        if os.environ.get(key, "").strip():
            return f"environment ({key})"
    return "saved token" if _read_file() else ""


def mask_token(token: str) -> str:
    raw = str(token or "").strip()
    if not raw:
        return ""
    if len(raw) <= 8:
        return "*" * len(raw)
    return f"{raw[:5]}...{raw[-4:]}"


def status(*, local_machine: bool = False) -> Dict[str, Any]:
    """Describe token configuration without revealing the secret.

    ``username`` is the account Hugging Face confirmed during the last test
    (or an empty string when unknown). Only the name is cached, never the
    token itself. The host path is only returned for explicit local callers;
    remote API responses receive just the relative file name.
    """
    token = read_token()
    path = token_path()
    return {
        "configured": bool(token),
        "source": token_source(),
        "masked": mask_token(token),
        "path": str(path) if local_machine else path.name,
        "username": _last_username if token else "",
    }


def save_token(token: str, *, local_machine: bool = False) -> Dict[str, Any]:
    """Persist or clear the token and return the public status."""
    global _last_username
    raw = str(token or "").strip()
    path = token_path()
    # A new or cleared token has an unknown account until it is tested again.
    _last_username = ""
    if not raw:
        path.unlink(missing_ok=True)
        return status(local_machine=local_machine)
    atomic_write_bytes(
        path,
        json.dumps({"token": raw}).encode("utf-8"),
        fsync=True,
    )
    return status(local_machine=local_machine)


def test_token(token: Optional[str] = None, *, timeout: float = 15.0) -> Dict[str, Any]:
    """Ask Hugging Face who the token belongs to.

    An empty token tests anonymous access, which is useful to prove the network
    works before blaming gated weights.
    """
    candidate = read_token() if token is None else str(token or "").strip()
    headers = {"Authorization": f"Bearer {candidate}"} if candidate else {}
    try:
        response = httpx.get(
            "https://huggingface.co/api/whoami-v2",
            headers=headers,
            timeout=timeout,
        )
    except httpx.HTTPError as exc:
        return {
            "ok": False,
            "message": f"Could not reach Hugging Face: {exc}",
            "name": "",
        }
    if response.status_code == 401:
        return {
            "ok": False,
            "message": "Hugging Face rejected this token. Create a new read token and save it again.",
            "name": "",
        }
    if response.status_code >= 400:
        return {
            "ok": False,
            "message": f"Hugging Face returned HTTP {response.status_code}.",
            "name": "",
        }
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    name = str(payload.get("name") or payload.get("fullname") or "")
    if candidate:
        global _last_username
        if name:
            _last_username = name
        message = f"Token works for {name}." if name else "Token works."
    else:
        message = "Anonymous access works. Gated models still need a token."
    return {"ok": True, "message": message, "name": name}


__all__ = [
    "mask_token",
    "read_token",
    "save_token",
    "status",
    "test_token",
    "token_path",
    "token_source",
]
