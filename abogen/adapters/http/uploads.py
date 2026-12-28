"""Shared streaming upload helpers for HTTP routers."""

from __future__ import annotations

import os
from functools import partial
from pathlib import Path

from fastapi import HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool


def env_cap_mb(name: str, default_mb: int) -> int:
    """Read a positive MiB upload limit from the environment."""
    try:
        return max(1, int(os.environ.get(name, "") or default_mb))
    except (TypeError, ValueError):
        return default_mb


async def stream_upload_to_path(
    upload: UploadFile, dest: Path, max_bytes: int
) -> int:
    """Stream an upload to disk in 1 MiB chunks with a strict byte cap."""
    await run_in_threadpool(partial(dest.parent.mkdir, parents=True, exist_ok=True))
    handle = await run_in_threadpool(dest.open, "wb")
    total = 0
    try:
        while True:
            chunk = await upload.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(status_code=413, detail="Uploaded file is too large")
            await run_in_threadpool(handle.write, chunk)
        await run_in_threadpool(handle.flush)
        return total
    finally:
        await run_in_threadpool(handle.close)


__all__ = ["env_cap_mb", "stream_upload_to_path"]
