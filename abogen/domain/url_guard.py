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
import re
import socket
from typing import Dict, Iterable, Mapping, Optional, Tuple
from urllib.parse import urljoin, urlparse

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
    return value.rstrip(".")


_ALT_IPV4_RE = re.compile(r"^(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+)){0,3}$")


def _parse_ip_address(bare: str) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        return ipaddress.ip_address(bare)
    except ValueError:
        pass
    # Normalize decimal (2852039166), hex (0xa9fea9fe), octal, and shorthand
    # IPv4 notations that OS resolvers accept.
    if _ALT_IPV4_RE.fullmatch(bare):
        try:
            return ipaddress.IPv4Address(socket.inet_aton(bare))
        except OSError:
            return None
    return None


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_blocked_ip(ip.ipv4_mapped)
    if str(ip) in _BLOCKED_IPS:
        return True
    if ip.is_unspecified:
        return True
    # Link-local unicast (169.254.0.0/16, fe80::/10): where metadata
    # services and link-local chatter live, never a TTS/LLM/catalogue.
    return ip.is_link_local


def is_blocked_host(host: str) -> bool:
    """True for link-local/metadata hosts no integration may call."""
    bare = _bare_host(host)
    if not bare or bare in _BLOCKED_HOSTNAMES or bare in _BLOCKED_IPS:
        return True
    ip = _parse_ip_address(bare)
    if ip is None:
        return False
    return _is_blocked_ip(ip)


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


def origin_changed(old_url: Optional[str], new_url: Optional[str]) -> bool:
    """True when a credential bound to ``old_url`` must not follow ``new_url``.

    Two empty URLs are not a change. Any missing/invalid origin on either side
    counts as a change so an unbound or malformed stored secret is never
    reused for a newly configured origin.
    """
    old = (old_url or "").strip()
    new = (new_url or "").strip()
    if not old and not new:
        return False
    old_origin = origin_of(old)
    return old_origin is None or old_origin != origin_of(new)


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


def join_api_url(base_url: str, path: str) -> str:
    """Join an API base URL and endpoint path without duplicating ``/v1``.

    Bases already ending in ``/v1`` keep that prefix and callers may still
    pass ``v1/...`` paths; the duplicate prefix is removed instead of being
    appended twice.
    """
    trimmed = (base_url or "").strip()
    if not trimmed:
        raise ValueError("Base URL is required")
    if not trimmed.endswith("/"):
        trimmed += "/"
    trimmed_path = (path or "").lstrip("/")
    parsed = urlparse(trimmed)
    if parsed.path.rstrip("/").lower().endswith("/v1") and trimmed_path.startswith(
        "v1/"
    ):
        trimmed_path = trimmed_path[len("v1/") :]
    return urljoin(trimmed, trimmed_path)


def with_bearer_auth(
    headers: Mapping[str, str],
    api_key: str,
    *,
    skip_tokens: Iterable[str] = (),
) -> Dict[str, str]:
    """Return a header copy with ``Authorization: Bearer`` added when needed.

    An existing Authorization header (any casing) is preserved. Empty tokens
    and tokens listed in ``skip_tokens`` (for example local ``ollama``)
    leave the headers unchanged.
    """
    result = dict(headers)
    token = (api_key or "").strip()
    if not token:
        return result
    skipped = {
        str(item).strip().lower()
        for item in skip_tokens
        if str(item).strip()
    }
    if token.lower() in skipped:
        return result
    if any(str(key).lower() == "authorization" for key in result):
        return result
    result["Authorization"] = f"Bearer {token}"
    return result


_URL_USERINFO_RE = re.compile(r"(?i)(https?://)([^/@\s]+)@")


def strip_userinfo(url: str) -> str:
    """Strip embedded URL credentials from a URL or prose error message."""
    text = url or ""
    if not text:
        return ""
    if "@" not in text:
        return text
    return _URL_USERINFO_RE.sub(r"\1", text)


__all__ = [
    "_bare_host",
    "assert_fetch_url",
    "is_blocked_host",
    "join_api_url",
    "origin_changed",
    "origin_of",
    "same_origin",
    "strip_userinfo",
    "validate_base_url",
    "with_bearer_auth",
]
