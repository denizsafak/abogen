"""Atomic JSON persistence shared by application, adapter, and storage code.

Writes go through a uniquely named temp file in the target directory and
``os.replace`` so readers never observe partial JSON and fixed ``.tmp`` names
cannot collide. Files default to owner-only (0600) permissions, with an
optional fsync and an explicit preserve-mode switch for non-secret data.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from abogen.domain.path_utils import (
    DEFAULT_PRIVATE_FILE_MODE,
    atomic_write_bytes,
    atomic_write_text,
)

_UNSET = object()


def read_json(
    path: Path,
    *,
    default: Any = _UNSET,
    encoding: str = "utf-8",
) -> Any:
    """Read JSON from ``path``.

    When ``default`` is provided, missing, unreadable, and malformed files
    return it instead of raising.
    """
    try:
        return json.loads(Path(path).read_text(encoding=encoding))
    except (OSError, ValueError, UnicodeError):
        if default is _UNSET:
            raise
        return default


def write_json(
    path: str | Path,
    payload: Any,
    *,
    mode: int = DEFAULT_PRIVATE_FILE_MODE,
    indent: Optional[int] = None,
    ensure_ascii: bool = True,
    sort_keys: bool = False,
    separators: Optional[tuple[str, str]] = None,
    fsync: bool = False,
    preserve_mode: bool = False,
) -> Path:
    """Atomically serialize ``payload`` as JSON to ``path``."""
    text = json.dumps(
        payload,
        ensure_ascii=ensure_ascii,
        indent=indent,
        sort_keys=sort_keys,
        separators=separators,
    )
    return atomic_write_text(
        path,
        text,
        mode=mode,
        fsync=fsync,
        preserve_mode=preserve_mode,
    )


__all__ = [
    "DEFAULT_PRIVATE_FILE_MODE",
    "atomic_write_bytes",
    "atomic_write_text",
    "read_json",
    "write_json",
]
