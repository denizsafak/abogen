"""Deterministic seeding and error classification for optional engines.

Optional engines run in isolated runtimes, so each one needs the same small
set of helpers without importing a shared engine package. This module keeps
seeding and the OOM/kernel classification in one place so plugins do not
reimplement them with slightly different rules.
"""

from __future__ import annotations

import random
from typing import Any, Optional

#: Seeds are limited to 32 bits because several engines and NumPy accept only
#: non-negative 32-bit values. The same saved seed therefore gives the same
#: audio on every engine.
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

_KERNEL_MARKERS = (
    "no kernel image is available",
    "kernel image is available for execution on the device",
    "kernels-community",
    "hub kernel",
    "custom kernel",
    "could not find kernel",
    "kernel not found",
    "rotary kernel",
    "does not support the current device",
    "no matching kernel",
    "cuda kernel launch failure",
)


def normalize_seed(seed: Optional[int]) -> Optional[int]:
    """Normalize a requested seed to a 32-bit unsigned integer, or None."""
    if seed is None:
        return None
    try:
        return int(seed) & SEED_MASK
    except (TypeError, ValueError):
        return None


def _generator_device(device: str) -> str:
    """Return the torch device name a generator should be created on.

    ``"gpu"`` is the app's old shorthand for CUDA, and indexed names such as
    ``"cuda:1"`` or ``"xpu:0"`` are kept as-is so the generator lands on the
    exact accelerator the engine uses.
    """
    target = (device or "cpu").strip().lower()
    if target.startswith("gpu"):
        return "cuda"
    for prefix in ("cuda", "xpu", "mps"):
        if target.startswith(prefix):
            return target
    return "cpu"


def apply_seed(seed: Optional[int], device: str = "cpu") -> Optional[Any]:
    """Seed every random source the engines use and return a torch Generator.

    The seed is normalized to a 32-bit unsigned integer. Python's ``random``,
    NumPy (when installed) and torch are seeded when available. The returned
    generator can be passed to sampling calls; ``None`` means no seed was
    requested or torch is not installed.
    """
    value = normalize_seed(seed)
    if value is None:
        return None

    random.seed(value)

    try:
        import numpy as np  # type: ignore[import-not-found]

        np.random.seed(value)
    except Exception:
        pass

    try:
        import torch  # type: ignore[import-not-found]
    except Exception:
        return None

    try:
        torch.manual_seed(value)
    except Exception:
        pass
    try:
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(value)
    except Exception:
        pass
    # Metal Performance Shaders keeps its own RNG on Apple Silicon, and Intel
    # XPU keeps one per device; neither follows torch.manual_seed().
    try:
        mps = getattr(torch, "mps", None)
        seed_mps = getattr(mps, "manual_seed", None)
        if callable(seed_mps) and mps.is_available():
            seed_mps(value)
    except Exception:
        pass
    try:
        xpu = getattr(torch, "xpu", None)
        seed_xpu = getattr(xpu, "manual_seed_all", None)
        if callable(seed_xpu) and xpu.is_available():
            seed_xpu(value)
    except Exception:
        pass

    target = _generator_device(device)
    # MPS and XPU sampling needs a generator on that same device. A CPU
    # generator would raise (or silently draw the wrong sequence) when passed
    # to an accelerator sampler, so those devices get None instead.
    candidates = [target]
    if target in {"cpu", "cuda"}:
        candidates.append("cpu")
    for candidate in candidates:
        try:
            generator = torch.Generator(device=candidate)
            generator.manual_seed(value)
            return generator
        except Exception:
            continue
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
    try:
        import torch  # type: ignore[import-not-found]

        if isinstance(exc, torch.OutOfMemoryError):
            return True
    except Exception:
        pass
    text = _message(exc)
    return any(marker in text for marker in _OOM_MARKERS)


def is_kernel_error(exc: BaseException) -> bool:
    """Return True when ``exc`` is a missing or incompatible GPU kernel.

    OmniVoice asks transformers for the kernels-community rotary kernel. That
    path tries to fetch a compiled kernel from the Hub and fails offline. The
    worker environment sets ``USE_HUB_KERNELS=OFF`` to avoid it, and this
    helper classifies the failure when an engine still hits it.
    """
    if exc is None:
        return False
    text = _message(exc)
    return any(marker in text for marker in _KERNEL_MARKERS)


__all__ = [
    "SEED_MASK",
    "apply_seed",
    "is_kernel_error",
    "is_oom_error",
    "normalize_seed",
]
