"""Cover-image type detection from magic bytes.

Client-declared content types are never trusted for cover uploads or
served covers: a crafted ``text/html`` cover opened by direct
navigation would otherwise execute script in the app origin. The type
is always derived from the bytes themselves.
"""

from __future__ import annotations

from typing import Optional

COVER_MEDIA_TYPES = frozenset({
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
    "image/avif",
})


def sniff_cover_media_type(data: bytes) -> Optional[str]:
    """Image media type for ``data`` by magic bytes, else None."""
    if len(data) >= 3 and data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if len(data) >= 6 and data[:6] in {b"GIF87a", b"GIF89a"}:
        return "image/gif"
    if len(data) >= 12 and data[4:8] == b"ftyp" and data[8:12] in {b"avif", b"avis"}:
        return "image/avif"
    return None


def safe_cover_media_type(declared: Optional[str], data: bytes = b"") -> str:
    """Sniffed type when recognizable; otherwise the declared type only
    when allowlisted, else ``application/octet-stream``."""
    sniffed = sniff_cover_media_type(data) if data else None
    if sniffed:
        return sniffed
    normalized = (declared or "").lower()
    if normalized in COVER_MEDIA_TYPES:
        return normalized
    return "application/octet-stream"


__all__ = [
    "COVER_MEDIA_TYPES",
    "safe_cover_media_type",
    "sniff_cover_media_type",
]
