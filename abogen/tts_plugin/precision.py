"""CUDA precision helpers shared by optional local TTS engines.

Turing (compute capability 7.5) and older CUDA cards have no native
``bfloat16`` tensor cores. PyTorch 2.5+ started reporting ``bfloat16`` as
supported on those cards because ``torch.cuda.is_bf16_supported()`` counts
software emulation, which stays roughly 50 times slower than the native
``float16`` tensor cores Turing does have. Engines that asked only that probe
therefore loaded ``bfloat16`` on an RTX 20xx card and crawled.

The helpers below answer whether the installed card runs ``bfloat16`` in
hardware. ``get_device_capability()`` must be Ampere (major 8) or newer AND the
explicit ``is_bf16_supported(including_emulation=False)`` probe must agree.
Older PyTorch without the keyword falls back to the compute capability check.
"""

from __future__ import annotations

from typing import Any, Optional

#: First compute capability major with native bfloat16 tensor cores (Ampere).
NATIVE_BF16_MIN_MAJOR = 8


def cuda_supports_native_bf16(torch_mod: Any) -> bool:
    """Return True only when the current CUDA card runs bfloat16 in hardware.

    ``torch_mod`` is the imported ``torch`` module, passed in so the helpers
    never import a heavy wheel themselves. Any CUDA query failure reports
    False, which selects the universally supported ``float16`` path.
    """
    cuda = getattr(torch_mod, "cuda", None)
    if cuda is None:
        return False
    try:
        capability = cuda.get_device_capability()
        major = int(capability[0])
    except Exception:
        return False
    if major < NATIVE_BF16_MIN_MAJOR:
        return False
    probe = getattr(cuda, "is_bf16_supported", None)
    if not callable(probe):
        # The compute capability already proves native support.
        return True
    try:
        return bool(probe(including_emulation=False))
    except TypeError:
        # Older PyTorch without the keyword: the capability check stands.
        return True
    except Exception:
        # A failed probe on an Ampere or newer card does not disprove the
        # hardware support that the compute capability already reported.
        return True


def cuda_half_dtype(torch_mod: Any) -> Optional[Any]:
    """Return the native half-precision CUDA dtype, or None when unavailable.

    ``bfloat16`` on Ampere and newer, ``float16`` on Turing and older. Both are
    real tensor-core paths, unlike the emulated ``bfloat16`` fallback.
    """
    try:
        if cuda_supports_native_bf16(torch_mod):
            return torch_mod.bfloat16
        return torch_mod.float16
    except Exception:
        return None


def cuda_precision_name(torch_mod: Any) -> str:
    """Return ``"bfloat16"`` or ``"float16"`` for the installed CUDA card."""
    if cuda_supports_native_bf16(torch_mod):
        return "bfloat16"
    return "float16"


__all__ = [
    "NATIVE_BF16_MIN_MAJOR",
    "cuda_half_dtype",
    "cuda_precision_name",
    "cuda_supports_native_bf16",
]
