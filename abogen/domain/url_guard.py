"""Outbound URL validation shared by every server-side fetch.

Abogen is local-first: talking to ``localhost`` TTS/LLM servers and LAN
Calibre/Audiobookshelf instances is a headline feature, so private
addresses are allowed. What is never legitimate for a TTS/LLM/catalogue
endpoint, however, is a cloud-metadata address, and URLs must always be
plain ``http``/``https``. Saved credentials must additionally only ever
be attached to the origin they were configured for.

DNS rebinding (a public hostname resolving to a private address at
connect time) is not addressed here: the address is resolved by the
HTTP library at connect time, so closing it would require validating
inside a custom transport. Literal-host checks below still block the
well-known metadata endpoints, which are the realistic SSRF targets.
"""

from __future__ import annotations

import ipaddress
from typing import Optional, Tuple
from urllib.parse import urlparse

_BLOCKED_HOSTNAMES = frozenset({
    "metadata.google.internal",
    "metadata",
    "instance-data",
})

# Well-known cloud metadata addresses (AWS/GCP/Azure/Alibaba/ECS).
_BLOCKED_IPS = frozenset({
    "169.254.169.254",
    "169.254.170.2",
    "100.100.100.200",
    "fd00:ec2::254",
})


def _bare_host(host: str) -> str:
    value = (host or "").strip().lower()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return value


def is_blocked_host(host: str) -> bool:
    """True for link-local/metadata hosts no integration may call."""
    bare = _bare_host(host)
    if not bare or bare in _BLOCKED_HOSTNAMES or bare in _BLOCKED_IPS:
        return True
    try:
        ip = ipaddress.ip_address(bare)
    except ValueError:
        return False
    if ip.is_unspecified:
        return True
    # Link-local unicast (169.254.0.0/16, fe80::/10): where metadata
    # services and link-local chatter live, never a TTS/LLM/catalogue.
    return ip.is_link_local


def origin_of(url: str) -> Optional[Tuple[str, str, Optional[int]]]:
    """``(scheme, host, port)`` with default ports filled in, or None."""
    try:
        parsed = urlparse(url or "")
        host = _bare_host(parsed.hostname or "")
        if not parsed.scheme or not host:
            return None
        port = parsed.port
        if port is None:
            port = 443 if parsed.scheme.lower() == "https" else 80
        return (parsed.scheme.lower(), host, port)
    except (ValueError, AttributeError):
        return None


def same_origin(first: str, second: str) -> bool:
    first_origin = origin_of(first)
    return first_origin is not None and first_origin == origin_of(second)


def validate_base_url(url: str, *, field: str = "Base URL") -> str:
    """Return ``url`` stripped, raising ValueError when it is not a
    fetchable http(s) URL to an allowed host."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError(f"{field} is required")
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError(f"{field} must not contain whitespace or control characters")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError(f"{field} must start with http:// or https://")
    if not parsed.hostname:
        raise ValueError(f"{field} must include a host")
    if is_blocked_host(parsed.hostname):
        raise ValueError(f"{field} points to a blocked metadata/link-local address")
    return cleaned


def assert_fetch_url(url: str, base_url: Optional[str] = None) -> str:
    """Validate a concrete fetch target.

    When ``base_url`` is given the target must stay on that origin, so a
    catalogue/feed (or a caller-supplied href) cannot steer the server
    to a different host.
    """
    cleaned = validate_base_url(url, field="URL")
    if base_url and not same_origin(cleaned, base_url):
        raise ValueError("URL is outside the configured server origin")
    return cleaned


def strip_userinfo(url: str) -> str:
    """URL without embedded credentials, safe to put in error messages."""
    try:
        parsed = urlparse(url or "")
    except ValueError:
        return url or ""
    if not parsed.username and not parsed.password:
        return url or ""
    host = parsed.hostname or ""
    netloc = f"[{host}]" if ":" in host else host
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return parsed._replace(netloc=netloc).geturl()


__all__ = [
    "assert_fetch_url",
    "is_blocked_host",
    "origin_of",
    "same_origin",
    "strip_userinfo",
    "validate_base_url",
]
