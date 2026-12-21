"""Pure device selection interface with dependency inversion.

Domain code must never import ``abogen.application.*`` directly. The engine
manager registers its hardware backend selector at startup via
:func:`register_backend_selector`.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

_BACKEND_SELECTOR: Optional[Callable[[], Any]] = None


def register_backend_selector(selector: Optional[Callable[[], Any]]) -> None:
    """Register the callable used to select the best available compute backend."""
    global _BACKEND_SELECTOR
    _BACKEND_SELECTOR = selector


def _select_backend() -> Any:
    selector = _BACKEND_SELECTOR
    if selector is None:
        return None
    return selector()


def select_device() -> str:
    """Return the best available compute device using the registered backend probe.

    ``cuda`` covers NVIDIA/AMD GPUs, ``mps`` Apple Metal and ``xpu`` Intel Arc.
    The native runner also supports Vulkan; callers that only understand the
    classic device names receive ``cuda`` for any discrete GPU backend.
    """
    try:
        selected = _select_backend()
        backend = str(getattr(selected, "backend", "") or "").strip().lower()
    except Exception:
        return "cpu"
    if backend == "metal":
        return "mps"
    if backend in {"cuda", "hip", "rocm"}:
        return "cuda"
    if backend == "xpu":
        return "xpu"
    if backend == "vulkan":
        return "gpu"
    return "cpu"


__all__ = ["register_backend_selector", "select_device"]
