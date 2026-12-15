"""Application-layer cleanup - global resource disposal.

Handles:
- Residency-managed models parked in memory between requests
- Voice preview pipelines and preview caches
- GPU/CUDA memory flush
- TTS engine disposal (PluginManager)
- Worker temp directories created by this process
- UI-specific cleanup callbacks (registered by entry points)

Called by shutdown.py at process exit and by run_conversion() per-conversion.
"""

from __future__ import annotations

import contextlib
import gc
import sys
from pathlib import Path
from typing import Callable

_UI_CLEANUPS: list[Callable[[], None]] = []
_WORKER_TEMP_DIRS: set[Path] = set()


def flush_cuda() -> None:
    """Run GC and release CUDA cache. Safe to call multiple times."""
    gc.collect()
    # Skip entirely if torch was never imported - importing it here just to
    # check would add several seconds to shutdown with nothing to flush.
    if "torch" not in sys.modules:
        return
    try:
        torch = sys.modules["torch"]
        if torch.cuda.is_available():
            with contextlib.suppress(Exception):
                torch.cuda.synchronize()
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception:
        pass


def dispose_engines() -> None:
    """Dispose all cached TTS engines via PluginManager."""
    try:
        from abogen.tts_plugin.plugin_manager import get_plugin_manager
        get_plugin_manager().dispose_all()
    except Exception:
        pass


def unload_residency_models() -> None:
    """Drop models parked by the residency manager, when that layer exists."""
    try:
        from abogen.application.engines.residency import get_residency_manager
    except Exception:
        return
    try:
        get_residency_manager().unload_all(force=True)
    except Exception:
        pass


def clear_preview_resources() -> None:
    """Release voice preview pipelines and their cached audio."""
    try:
        from abogen.application import voice_preview
    except Exception:
        return
    for name in ("clear_preview_pipelines", "clear_preview_cache"):
        fn = getattr(voice_preview, name, None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass


def register_worker_temp_dir(path: Path | str) -> None:
    """Track a worker temp directory so shutdown can remove it."""
    try:
        _WORKER_TEMP_DIRS.add(Path(path))
    except Exception:
        pass


def cleanup_worker_temp_dirs() -> None:
    """Remove worker temp directories created during this process."""
    for directory in list(_WORKER_TEMP_DIRS):
        try:
            if directory.is_dir():
                for leftover in directory.glob("*"):
                    with contextlib.suppress(OSError):
                        leftover.unlink()
                with contextlib.suppress(OSError):
                    directory.rmdir()
        except Exception:
            pass
    _WORKER_TEMP_DIRS.clear()


def _clear_global_voice_cache() -> None:
    """Reset the global voice download cache state."""
    try:
        from abogen.domain.voice_cache import clear_voice_cache
        clear_voice_cache()
    except Exception:
        pass


def register_ui_cleanup(fn: Callable[[], None]) -> None:
    """Register a UI-specific cleanup callback (e.g. preview threads, temp files)."""
    _UI_CLEANUPS.append(fn)


def cleanup() -> None:
    """Run all application-level cleanups. Idempotent and cheap when unused."""
    unload_residency_models()
    clear_preview_resources()
    dispose_engines()
    flush_cuda()
    cleanup_worker_temp_dirs()
    _clear_global_voice_cache()

    for fn in _UI_CLEANUPS:
        try:
            fn()
        except Exception:
            pass
    _UI_CLEANUPS.clear()


__all__ = [
    "flush_cuda",
    "dispose_engines",
    "unload_residency_models",
    "clear_preview_resources",
    "register_worker_temp_dir",
    "cleanup_worker_temp_dirs",
    "register_ui_cleanup",
    "cleanup",
]
