"""Shared FFmpeg bootstrap with Strict Offline Mode awareness."""

from __future__ import annotations

import os
import shutil
import sys

from abogen.offline_mode import is_offline_mode


def get_ffmpeg_cache_root() -> str:
    from abogen.utils import get_internal_cache_path

    return get_internal_cache_path("ffmpeg")


def _cached_ffmpeg_dir() -> str | None:
    """Return a directory that already contains downloaded FFmpeg binaries."""
    roots: list[str] = []
    try:
        import static_ffmpeg.run as static_ffmpeg_run  # type: ignore

        roots.append(static_ffmpeg_run.get_platform_dir())
    except Exception:
        pass
    roots.append(os.path.join(get_ffmpeg_cache_root(), sys.platform))
    for root in roots:
        if os.path.exists(os.path.join(root, "installed.crumb")):
            return root
    return None


def ensure_ffmpeg(*, allow_download: bool = True) -> None:
    """Ensure ``ffmpeg`` and ``ffprobe`` are available.

    Prefers binaries already on PATH or in Abogen's local cache. Downloads the
    static build only when needed, allowed, and Strict Offline Mode is off.
    """
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        return

    cache_root = get_ffmpeg_cache_root()
    platform_cache = os.path.join(cache_root, sys.platform)
    cached_dir = _cached_ffmpeg_dir()

    if cached_dir is None and (is_offline_mode() or not allow_download):
        raise RuntimeError(
            "FFmpeg is required for this output format but was not found on PATH "
            "or in the local cache. Strict Offline Mode is enabled, so Abogen will "
            "not download it. Install ffmpeg and make sure both 'ffmpeg' and "
            "'ffprobe' are on PATH, or disable Strict Offline Mode once to let "
            "Abogen download its bundled binaries."
        )

    import static_ffmpeg  # type: ignore

    os.makedirs(platform_cache, exist_ok=True)
    try:
        import static_ffmpeg.run as static_ffmpeg_run  # type: ignore

        static_ffmpeg_run.LOCK_FILE = os.path.join(cache_root, "lock.file")
    except Exception:
        pass

    if cached_dir is not None and cached_dir != platform_cache:
        static_ffmpeg.add_paths(weak=True)
    else:
        static_ffmpeg.add_paths(weak=True, download_dir=platform_cache)


__all__ = ["ensure_ffmpeg", "get_ffmpeg_cache_root"]
