"""Unified process-wide startup bootstrap for Abogen.

Consolidates early environment setup (Windows PyTorch DLL preloading,
Hugging Face Hub defaults / offline flag, AMD ROCm tuning, macOS MPS
fallback, and shutdown hook registration) so desktop, web, and CLI entry
points behave identically.
"""

from __future__ import annotations

import logging
import os
import platform

_logger = logging.getLogger("abogen.startup")
_BOOTSTRAPPED = False


def _preload_windows_torch_dll() -> None:
    """Preload PyTorch's c10.dll on Windows to avoid [WinError 1114]."""
    if platform.system() != "Windows":
        return

    import ctypes
    from importlib.util import find_spec

    try:
        spec = find_spec("torch")
        if spec and spec.origin:
            dll_path = os.path.join(os.path.dirname(spec.origin), "lib", "c10.dll")
            if os.path.exists(dll_path):
                ctypes.CDLL(os.path.normpath(dll_path))
    except Exception:
        pass


def _configure_huggingface_env() -> None:
    """Set Hugging Face Hub defaults and honour offline setting.

    This must run before ``huggingface_hub`` is imported: the library freezes
    its cache constants at import time, so setting ``HF_HOME`` later has no
    effect.
    """
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("HF_HUB_ETAG_TIMEOUT", "10")
    os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "10")
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

    try:
        from abogen.domain.model_paths import resolve_supertonic_cache_dir
        from abogen.utils import get_huggingface_home, load_config

        explicit_app = bool(os.environ.get("ABOGEN_HF_HOME", "").strip())
        env_hf = os.environ.get("HF_HOME", "").strip()
        auto_hf = os.environ.get("ABOGEN_HF_HOME_AUTO", "").strip()
        explicit_hf = bool(env_hf and env_hf != auto_hf)
        hf_home = get_huggingface_home()
        hub_cache = os.path.join(hf_home, "hub")
        os.environ["HF_HOME"] = hf_home
        os.environ["HF_HUB_CACHE"] = hub_cache
        os.environ["HUGGINGFACE_HUB_CACHE"] = hub_cache
        os.environ["TRANSFORMERS_CACHE"] = hub_cache
        if not explicit_app and not explicit_hf:
            # Remember the value Abogen chose so a models folder change can
            # move the cache without treating its own value as a user override.
            os.environ["ABOGEN_HF_HOME_AUTO"] = hf_home
        os.environ.setdefault("HF_XET_CACHE", os.path.join(hf_home, "xet"))
        supertonic_dir = resolve_supertonic_cache_dir()
        os.environ.setdefault("SUPERTONIC_CACHE_DIR", str(supertonic_dir))

        cfg = load_config() or {}
        if cfg.get("disable_kokoro_internet", False):
            _logger.info(
                "Kokoro's internet access is disabled (HF_HUB_OFFLINE=1, cache=%s).",
                hf_home,
            )
            os.environ["HF_HUB_OFFLINE"] = "1"
    except Exception:
        pass

    # Install the local-first download wrapper for every entry point. Import
    # after the environment above is set so huggingface_hub sees the app cache.
    try:
        from abogen.infrastructure import huggingface  # noqa: F401
    except Exception:
        pass


def _configure_accelerator_env() -> None:
    """Configure default environment variables for ROCm and macOS MPS."""
    os.environ.setdefault("MIOPEN_FIND_MODE", "FAST")
    os.environ.setdefault("MIOPEN_CONV_PRECISE_ROCM_TUNING", "0")

    if platform.system() == "Darwin" and platform.processor() == "arm":
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")


def bootstrap_process(*, register_shutdown: bool = True) -> None:
    """Run idempotent process-wide bootstrap initialization."""
    global _BOOTSTRAPPED
    if _BOOTSTRAPPED:
        return
    _BOOTSTRAPPED = True

    if register_shutdown:
        from abogen import shutdown

        shutdown.register_shutdown()

    _preload_windows_torch_dll()
    _configure_huggingface_env()
    _configure_accelerator_env()


def _reset_for_tests() -> None:
    """Reset bootstrap state (intended for unit tests only)."""
    global _BOOTSTRAPPED
    _BOOTSTRAPPED = False
