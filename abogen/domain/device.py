from __future__ import annotations

import platform as _platform  # noqa: F401 - module seam kept for tests


def select_device() -> str:
    """Return the best available compute device.

    Checks ``torch`` at runtime so this works without importing it at module
    load time. CUDA covers NVIDIA and AMD ROCm builds, ``xpu`` covers Intel
    Arc, and ``mps`` covers Apple Metal. MPS availability is read from torch
    itself: gating on ``platform.processor()`` reported ``arm`` incorrectly
    under Rosetta and missed Metal on Intel Macs with an AMD GPU.
    """
    try:
        import torch  # type: ignore[import-not-found]
    except Exception:
        return "cpu"

    try:
        if torch.cuda.is_available():  # type: ignore[union-attr]
            return "cuda"
    except Exception:
        pass

    try:
        xpu = getattr(torch, "xpu", None)
        # Only a real boolean True counts. A patched/mock torch attribute is
        # truthy but must not claim Intel acceleration it does not have.
        if xpu is not None and xpu.is_available() is True:
            return "xpu"
    except Exception:
        pass

    try:
        mps = getattr(getattr(torch, "backends", None), "mps", None)
        if mps is not None and mps.is_available():
            return "mps"
    except Exception:
        pass

    return "cpu"
