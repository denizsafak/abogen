"""Live-memory budgeting for local model loading (llama.cpp style).

A model's real memory need is mostly its weight files plus a runtime working
set (activations, KV/codec buffers, CUDA context). Reading the installed
weights' actual on-disk size is far more accurate than a static manifest
guess made before quantization, variant selection or downloads existed. The
same idea drives llama.cpp's memory planning: sum the model's tensor buffers,
add the context/compute buffers, compare against the memory that is actually
free right now, and let a failed real allocation trigger reclamation.

For engines whose weights are read through ``mmap`` (GGUF/native runtimes) the
mapped file pages are still the model's footprint while in use, so the file
size is the right budget figure. The residency manager then replaces this
estimate with the measured VRAM/RSS of the loaded worker for later admissions
in the same session.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

_MIB = 1024 * 1024

#: File suffixes that carry model weights rather than metadata or audio assets.
_WEIGHT_SUFFIXES = frozenset(
    {
        ".gguf",
        ".safetensors",
        ".bin",
        ".pth",
        ".pt",
        ".onnx",
        ".npz",
        ".ckpt",
        ".pkl",
        ".msgpack",
    }
)

#: Non-weight suffixes skipped when a folder has no recognised weight files.
_METADATA_SUFFIXES = frozenset(
    {
        ".json",
        ".txt",
        ".md",
        ".yaml",
        ".yml",
        ".toml",
        ".lock",
        ".py",
        ".pyc",
        ".wav",
        ".mp3",
        ".flac",
        ".ogg",
        ".png",
        ".jpg",
        ".jpeg",
        ".csv",
    }
)

#: Working-set budgets per device class: (minimum bytes, fraction of weights).
_GPU_OVERHEAD = (512 * _MIB, 0.20)
_MPS_OVERHEAD = (384 * _MIB, 0.15)
_CPU_OVERHEAD = (192 * _MIB, 0.10)


@dataclass(frozen=True)
class MemoryPlan:
    """The memory budget for one model on one device."""

    weights_bytes: int
    overhead_bytes: int
    total_bytes: int
    source: str

    def to_dict(self) -> dict:
        return {
            "weights_bytes": int(self.weights_bytes),
            "overhead_bytes": int(self.overhead_bytes),
            "total_bytes": int(self.total_bytes),
            "source": self.source,
        }


def _is_gpu_device(device: str) -> bool:
    return str(device or "").strip().lower().startswith(
        ("cuda", "gpu", "mps", "xpu")
    )


def _is_unified_memory(device: str) -> bool:
    return str(device or "").strip().lower().startswith("mps")


def installed_weight_bytes(model_path: Any) -> int:
    """Return the actual size of installed weight files at ``model_path``.

    ``model_path`` may be a single weight file (a GGUF) or an install folder
    with one or several shards. Anything that is not a recognised weight file
    is ignored unless the folder has no recognised weights at all, in which
    case all non-metadata regular files are counted. The probe never raises:
    a missing path or an unreadable file simply yields 0 and the caller falls
    back to the manifest estimate.
    """
    if not model_path:
        return 0
    try:
        path = Path(str(model_path)).expanduser()
        if path.is_file():
            return max(0, int(path.stat().st_size))
        if not path.is_dir():
            return 0
    except OSError:
        return 0

    total_weights = 0
    total_other = 0
    total_files = 0
    # Weight folders can contain several paths to the same bytes: HF snapshot
    # symlinks point at blob files, and the native audio.cpp materializer adds
    # a hidden hardlink alias beside a GGUF file. Count each real file once so
    # the memory plan never doubles the model size.
    seen_inodes: set[tuple[int, int]] = set()
    seen_paths: set[str] = set()
    try:
        for child in path.rglob("*"):
            try:
                if not child.is_file() or child.name.endswith(".part"):
                    continue
                if child.name.startswith(".") and child.name.endswith(".audiocpp.gguf"):
                    continue
                stat_result = child.stat()
                size = int(stat_result.st_size)
            except OSError:
                continue
            if size <= 0:
                continue
            inode_key = (
                int(getattr(stat_result, "st_dev", 0) or 0),
                int(getattr(stat_result, "st_ino", 0) or 0),
            )
            if inode_key != (0, 0):
                if inode_key in seen_inodes:
                    continue
                seen_inodes.add(inode_key)
            try:
                resolved_path = str(child.resolve())
            except OSError:
                resolved_path = str(child)
            if resolved_path in seen_paths:
                continue
            seen_paths.add(resolved_path)
            total_files += size
            suffix = child.suffix.lower()
            if suffix in _WEIGHT_SUFFIXES:
                total_weights += size
            elif suffix not in _METADATA_SUFFIXES:
                total_other += size
    except OSError:
        return 0
    if total_weights > 0:
        return total_weights
    if total_other > 0:
        return total_other
    return total_files


def _overhead_for(device: str, weights_bytes: int) -> int:
    if _is_unified_memory(device):
        floor, ratio = _MPS_OVERHEAD
    elif _is_gpu_device(device):
        floor, ratio = _GPU_OVERHEAD
    else:
        floor, ratio = _CPU_OVERHEAD
    return max(int(floor), int(weights_bytes * ratio))


def estimate_working_set_bytes(
    variant: Any,
    device: str,
    model_path: Any = None,
) -> MemoryPlan:
    """Plan the memory budget for one installed variant on ``device``.

    The installed weight files win when they exist. A CPU-only variant asked
    for an accelerated device reserves no GPU memory (its loader stays on the
    CPU). Only when no install path is available does the static manifest
    estimate remain as a last-resort fallback.
    """
    cpu_only = bool(getattr(variant, "cpu_only", False))
    required = (
        variant.required_memory_bytes(device)
        if hasattr(variant, "required_memory_bytes")
        else 0
    )
    if _is_gpu_device(device) and cpu_only:
        return MemoryPlan(0, 0, 0, "cpu-only")

    weights = installed_weight_bytes(model_path)
    if weights > 0:
        overhead = _overhead_for(device, weights)
        return MemoryPlan(
            weights_bytes=weights,
            overhead_bytes=overhead,
            total_bytes=weights + overhead,
            source="installed-files",
        )
    total = max(0, int(required))
    return MemoryPlan(
        weights_bytes=max(0, int(getattr(variant, "size_bytes", 0) or 0)),
        overhead_bytes=max(0, total - int(getattr(variant, "size_bytes", 0) or 0)),
        total_bytes=total,
        source="manifest",
    )


__all__ = [
    "MemoryPlan",
    "estimate_working_set_bytes",
    "installed_weight_bytes",
]
