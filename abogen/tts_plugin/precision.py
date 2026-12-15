"""Runtime precision helpers shared by optional local TTS engines.

The helpers answer one question without importing a heavy wheel themselves (the
caller passes the imported ``torch`` module): which dtype should this engine
load its weights in? The answer depends on the accelerator, not on PyTorch's
optimistic feature probes.

NVIDIA CUDA: Turing (compute capability 7.5) and older cards have no native
``bfloat16`` tensor cores. PyTorch 2.5+ started reporting ``bfloat16`` as
supported on those cards because ``torch.cuda.is_bf16_supported()`` counts
software emulation, which stays roughly 50 times slower than the native
``float16`` tensor cores Turing does have. Engines that asked only that probe
therefore loaded ``bfloat16`` on an RTX 20xx card and crawled. Ampere (major 8)
and newer keep bfloat16.

AMD ROCm: ``torch.version.hip`` marks a HIP build. There
``get_device_capability()`` returns a numeric pair that says nothing about the
architecture, and ``is_bf16_supported()`` is unreliable. The honest answer
comes from the device's ``gcnArchName``: CDNA2/CDNA3 (``gfx90a``, ``gfx94x``,
``gfx950``) and RDNA3/RDNA4 (``gfx11xx``, ``gfx12xx``) have native bfloat16
matrix cores, while RDNA1/RDNA2 (``gfx101x``, ``gfx103x``) do not, and bfloat16
weights there crash or crawl in rocBLAS.

Intel XPU (Arc) runs bfloat16 natively in its XMX units. Apple Silicon MPS has
no bfloat16 path, so ``float16`` there halves the unified memory a model needs.
CPU has no tensor cores at all and stays ``float32``.
"""

from __future__ import annotations

from typing import Any, Optional

#: First compute capability major with native bfloat16 tensor cores (Ampere).
NATIVE_BF16_MIN_MAJOR = 8

#: AMD architectures with native bfloat16 matrix cores. CDNA2/CDNA3 report a
#: plain name; RDNA3 and newer share the ``gfx11``/``gfx12`` prefixes.
ROCM_NATIVE_BF16_ARCHES = (
    "gfx90a",
    "gfx940",
    "gfx941",
    "gfx942",
    "gfx950",
)

#: Prefixes covering RDNA3 (gfx1100..gfx1103) and RDNA4 (gfx1200, gfx1201).
ROCM_NATIVE_BF16_PREFIXES = ("gfx11", "gfx12")


def device_index(device: Any = None) -> int:
    """Return the CUDA/ROCm device ordinal encoded in ``device``.

    ``"cuda:1"``, ``"cuda:1,0"`` and ``1`` all describe the second device.
    Anything else (``None``, ``"cuda"``, ``"mps"``, ``"xpu"``) means the first.
    """
    if isinstance(device, int) and not isinstance(device, bool):
        return max(0, device)
    try:
        text = str(device or "").strip().lower()
    except Exception:
        return 0
    if ":" not in text:
        return 0
    _, _, tail = text.partition(":")
    try:
        return max(0, int(tail.split(",")[0].strip()))
    except (TypeError, ValueError):
        return 0


def _is_rocm(torch_mod: Any) -> bool:
    """Return True when ``torch`` is a HIP/ROCm build (AMD GPUs)."""
    try:
        version = getattr(torch_mod, "version", None)
        return getattr(version, "hip", None) is not None
    except Exception:
        return False


def _rocm_supports_native_bf16(torch_mod: Any, device_index: int = 0) -> bool:
    """Return True only for AMD architectures with native bfloat16 cores.

    ``gcnArchName`` looks like ``gfx1030:sramecc+:xnack-``; the flags after
    the colon describe the build, so only the leading architecture name is
    compared. Unknown or unreadable architectures report False: a wrong True
    crashes or stalls rocBLAS, while a wrong False only costs a supported
    float16 path.
    """
    try:
        props = torch_mod.cuda.get_device_properties(int(device_index))
    except Exception:
        return False
    try:
        arch = str(getattr(props, "gcnArchName", "") or "")
    except Exception:
        return False
    arch = arch.split(":")[0].strip().lower()
    if not arch.startswith("gfx"):
        return False
    if arch in ROCM_NATIVE_BF16_ARCHES:
        return True
    return arch.startswith(ROCM_NATIVE_BF16_PREFIXES)


def cuda_supports_native_bf16(torch_mod: Any, device: Any = None) -> bool:
    """Return True only when the target accelerator runs bfloat16 in hardware.

    ``torch_mod`` is the imported ``torch`` module, passed in so the helpers
    never import a heavy wheel themselves. ``device`` selects the card on a
    multi-GPU machine (``"cuda:1"``). Any query failure reports False, which
    selects the universally supported ``float16`` path.
    """
    cuda = getattr(torch_mod, "cuda", None)
    if cuda is None:
        return False
    index = device_index(device)
    if _is_rocm(torch_mod):
        return _rocm_supports_native_bf16(torch_mod, index)
    try:
        capability = cuda.get_device_capability(index)
    except TypeError:
        # A torch build whose probe takes no index argument.
        try:
            capability = cuda.get_device_capability()
        except Exception:
            return False
    except Exception:
        return False
    try:
        major = int(capability[0])
    except (IndexError, TypeError, ValueError):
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


def cuda_half_dtype(torch_mod: Any, device: Any = None) -> Optional[Any]:
    """Return the native half-precision dtype, or None when unavailable.

    ``bfloat16`` on Ampere and newer NVIDIA cards, RDNA3+ and CDNA2+ AMD cards,
    ``float16`` on Turing, RDNA1/RDNA2 and unknown accelerators. Both are real
    tensor-core paths, unlike the emulated ``bfloat16`` fallback.
    """
    try:
        if cuda_supports_native_bf16(torch_mod, device):
            return torch_mod.bfloat16
        return torch_mod.float16
    except Exception:
        return None


def cuda_precision_name(torch_mod: Any, device: Any = None) -> str:
    """Return the native half-precision name for the accelerator."""
    if cuda_supports_native_bf16(torch_mod, device):
        return "bfloat16"
    return "float16"


def select_runtime_dtype(torch_mod: Any, device: str) -> Optional[Any]:
    """Return the dtype an engine should load its weights in on ``device``.

    This is the single source of truth for every optional engine:

    - ``cuda`` / ``cuda:N``: native card precision (``bfloat16`` on Ampere+,
      RDNA3+, CDNA2+; ``float16`` on Turing, RDNA1/RDNA2 and unknown cards).
    - ``xpu`` / ``xpu:N``: ``bfloat16``, the native Intel Arc XMX precision.
    - ``mps``: ``float16``, which halves the unified memory a model needs.
    - ``cpu`` or anything else: ``float32``.
    """
    target = str(device or "cpu").strip().lower()
    try:
        if target.startswith(("cuda", "gpu")):
            return cuda_half_dtype(torch_mod, target) or torch_mod.float16
        if target.startswith("xpu"):
            return getattr(torch_mod, "bfloat16", None) or torch_mod.float32
        if target.startswith("mps"):
            return getattr(torch_mod, "float16", None) or torch_mod.float32
        return torch_mod.float32
    except Exception:
        return None


__all__ = [
    "NATIVE_BF16_MIN_MAJOR",
    "ROCM_NATIVE_BF16_ARCHES",
    "ROCM_NATIVE_BF16_PREFIXES",
    "cuda_half_dtype",
    "cuda_precision_name",
    "cuda_supports_native_bf16",
    "device_index",
    "select_runtime_dtype",
]
