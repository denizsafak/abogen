"""Application-layer cleanup - global resource disposal.

Handles:
- Residency-managed models parked in memory between requests
- Voice preview pipelines and preview caches
- TTS engine disposal (PluginManager)
- Temporary directories created by this process (via CacheTempService)
- UI-specific cleanup callbacks (registered by entry points)

Called by shutdown.py at process exit and by run_conversion() per-conversion.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from abogen.application.cache_temp_service import get_cache_temp_service

_UI_CLEANUPS: list[Callable[[], None]] = []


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


def register_temp_dir(path: Path | str) -> None:
    """Track a temporary directory so shutdown can remove it."""
    get_cache_temp_service().register_temp_dir(path)


def unregister_temp_dir(path: Path | str) -> None:
    """Stop tracking a temporary directory after explicit removal."""
    get_cache_temp_service().unregister_temp_dir(path)


def cleanup_temp_dirs() -> None:
    """Remove temporary directories created during this process."""
    get_cache_temp_service().cleanup_shutdown()


def register_ui_cleanup(fn: Callable[[], None]) -> None:
    """Register a UI-specific cleanup callback (e.g. preview threads, temp files)."""
    _UI_CLEANUPS.append(fn)


def close_audiocpp_servers() -> None:
    """Stop the shared audio.cpp sidecar and clear its managed temp config."""
    try:
        from abogen.application.engines.audiocpp_manager import get_audiocpp_manager
    except Exception:
        return
    try:
        get_audiocpp_manager().close()
    except Exception:
        pass


def cleanup() -> None:
    """Run all application-level cleanups. Idempotent and cheap when unused."""
    unload_residency_models()
    close_audiocpp_servers()
    clear_preview_resources()
    dispose_engines()
    cleanup_temp_dirs()

    for fn in _UI_CLEANUPS:
        try:
            fn()
        except Exception:
            pass
    _UI_CLEANUPS.clear()


__all__ = [
    "dispose_engines",
    "unload_residency_models",
    "clear_preview_resources",
    "register_temp_dir",
    "unregister_temp_dir",
    "cleanup_temp_dirs",
    "register_ui_cleanup",
    "cleanup",
    "close_audiocpp_servers",
]
