"""Deterministic seed normalization and OOM error classification."""

from __future__ import annotations

from typing import Any, Optional

#: Seeds are limited to 32 bits because several engines and NumPy accept only
#: non-negative 32-bit values.
SEED_MASK = 0xFFFFFFFF

_OOM_MARKERS = (
    "out of memory",
    "outofmemoryerror",
    "outofdevicememory",
    "erroroutofdevicememory",
    "out of device memory",
    "cuda error: out of memory",
    "mps backend out of memory",
    "not enough memory",
    "not enough gpu memory",
    "not enough ram",
    "insufficient memory",
    "allocation on device",
    "cublas_status_alloc_failed",
    "failed to allocate",
    "device memory allocation",
    "alloc_tensor_range",
    "failed to allocate vulkan",
    "vk::device::allocatememory",
)


def normalize_seed(seed: Optional[int]) -> Optional[int]:
    """Normalize a requested seed to a 32-bit unsigned integer, or None."""
    if seed is None:
        return None
    try:
        return int(seed) & SEED_MASK
    except (TypeError, ValueError):
        return None


def _message(exc: BaseException) -> str:
    try:
        return f"{type(exc).__name__}: {exc}".lower()
    except Exception:
        return type(exc).__name__.lower()


def is_oom_error(exc: BaseException) -> bool:
    """Return True when ``exc`` means the model ran out of memory."""
    if exc is None:
        return False
    text = _message(exc)
    return any(marker in text for marker in _OOM_MARKERS)


__all__ = [
    "SEED_MASK",
    "is_oom_error",
    "normalize_seed",
]
