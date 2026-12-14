"""GPU -> system RAM -> disk offload helpers for optional local TTS engines.

Engines built on ``transformers``/``accelerate`` (Qwen3-TTS, OmniVoice, Audio8
TTS) normally load every weight straight onto the GPU. That is the fastest
path, and it is the right first attempt whenever the model fits. On a 6 GB
card a larger model raises CUDA OOM halfway through the load, which used to
abort synthesis with a hard failure. ``accelerate`` can instead keep part of
the model in system RAM and page the rest from disk, so the same load succeeds
with a small speed penalty.

This module keeps those helpers free of a hard ``accelerate`` or ``psutil``
import: every optional dependency is probed at call time, so a plain install
that only ships ``torch`` keeps working and simply never takes the offload
path.

Nothing here creates state under the user's config directory. Offload folders
live under the managed Abogen temp root when that layer is available, and
otherwise inside the system temp directory, and shut down removes them.
"""

from __future__ import annotations

import gc
import importlib.util
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Tuple

#: Attribute (or runtime dict key) holding an engine's offload folder.
OFFLOAD_DIR_ATTR = "_abogen_offload_dir"

#: Leave this much of the reported free VRAM unused for the CUDA context,
#: allocator fragmentation and the engine's own activations.
DEFAULT_GPU_HEADROOM_MIB = 768
#: Leave this much system RAM unused for the interpreter and audio buffers.
DEFAULT_RAM_HEADROOM_MIB = 2048
#: A GPU slice smaller than this cannot hold a single transformer block.
MIN_GPU_BUDGET_MIB = 1024
#: A CPU slice smaller than this cannot hold the offloaded remainder.
MIN_RAM_BUDGET_MIB = 2048


def accelerate_available() -> bool:
    """Return True when ``accelerate`` is importable, without importing it."""
    try:
        return importlib.util.find_spec("accelerate") is not None
    except Exception:
        return False


def _safe_label(engine_id: str) -> str:
    """Filesystem-safe prefix for one engine's offload folder."""
    raw = str(engine_id or "engine").strip() or "engine"
    label = "".join(
        character if character.isalnum() or character in "-_" else "-"
        for character in raw
    )
    return label.strip("-_") or "engine"


def _managed_temp_root() -> Optional[Path]:
    """Return the managed Abogen temp root, or None when it does not exist."""
    try:
        from abogen.application.engines import storage  # type: ignore[attr-defined]
    except Exception:
        return None
    getter = getattr(storage, "temp_dir", None)
    if not callable(getter):
        return None
    try:
        root = Path(getter()).expanduser()
    except Exception:
        return None
    try:
        root.mkdir(parents=True, exist_ok=True)
    except Exception:
        return None
    return root


def _register_temp_dir(path: Path) -> None:
    """Track an offload folder so shutdown removes it even after a crash."""
    try:
        from abogen.application.cleanup import register_worker_temp_dir

        register_worker_temp_dir(path)
    except Exception:
        pass


def managed_offload_dir(engine_id: str) -> Path:
    """Create a clean offload folder for ``engine_id``.

    The folder always lives under the managed Abogen temp root when that layer
    is present, and otherwise in the system temp directory. It is never created
    inside ``~/.config``: offloaded weights are shard files, not settings.
    """
    prefix = f"abogen-offload-{_safe_label(engine_id)}-"
    root = _managed_temp_root()
    path: Optional[Path] = None
    if root is not None:
        try:
            path = Path(tempfile.mkdtemp(prefix=prefix, dir=str(root)))
        except Exception:
            path = None
    if path is None:
        path = Path(tempfile.mkdtemp(prefix=prefix))
    _register_temp_dir(path)
    return path


def cleanup_offload_dir(path: Optional[Path]) -> None:
    """Remove an offload folder and everything accelerate wrote into it."""
    if path is None:
        return
    try:
        target = Path(path)
    except Exception:
        return
    try:
        if not target.is_dir():
            return
    except Exception:
        return
    shutil.rmtree(target, ignore_errors=True)


def _walk_exception_chain(exc: BaseException) -> Iterator[BaseException]:
    """Yield ``exc`` and its cause/context chain once each."""
    seen: set[int] = set()
    current: Optional[BaseException] = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def _is_torch_cuda_oom(exc: BaseException) -> bool:
    """Return True for ``torch.cuda.OutOfMemoryError`` instances."""
    name = type(exc).__name__
    module = type(exc).__module__ or ""
    if name == "OutOfMemoryError" and module.split(".")[0] == "torch":
        return True
    try:
        import torch

        oom_type = getattr(getattr(torch, "cuda", None), "OutOfMemoryError", None)
        if isinstance(oom_type, type) and isinstance(exc, oom_type):
            return True
    except Exception:
        pass
    return False


def is_cuda_oom(exc: BaseException) -> bool:
    """Return True when ``exc`` (or anything it wraps) is a CUDA OOM.

    Torch raises the dedicated ``torch.cuda.OutOfMemoryError``, but engine
    wrappers and accelerate hooks often re-raise a plain ``RuntimeError`` or
    ``ValueError`` whose text still carries the original message, so the whole
    chain and its message are checked.
    """
    for current in _walk_exception_chain(exc):
        if _is_torch_cuda_oom(current):
            return True
        try:
            message = str(current).lower()
        except Exception:
            message = ""
        if "out of memory" in message or "cuda error: out of memory" in message:
            return True
    return False


def clear_cuda_cache() -> None:
    """Collect garbage and release cached CUDA blocks before a retry."""
    try:
        gc.collect()
    except Exception:
        pass
    try:
        import torch

        cuda = getattr(torch, "cuda", None)
        if cuda is not None and cuda.is_available():
            cuda.empty_cache()
    except Exception:
        pass


def _device_index(target_device: str) -> int:
    """Return the CUDA index named by ``target_device`` (0 when unqualified)."""
    try:
        text = str(target_device or "").strip().lower()
    except Exception:
        return 0
    if ":" not in text:
        return 0
    try:
        return max(0, int(text.split(":", 1)[1]))
    except (TypeError, ValueError):
        return 0


def _cuda_free_mib() -> Optional[int]:
    """Return free VRAM in MiB, or None when it cannot be probed."""
    try:
        import torch

        cuda = getattr(torch, "cuda", None)
        probe = getattr(cuda, "mem_get_info", None)
        if not callable(probe):
            return None
        free_bytes, _total_bytes = probe()
        return int(int(free_bytes) // (1024 * 1024))
    except Exception:
        return None


def _available_ram_mib() -> Optional[int]:
    """Return available system RAM in MiB, or None when it cannot be probed."""
    try:
        import psutil

        return int(int(psutil.virtual_memory().available) // (1024 * 1024))
    except Exception:
        pass
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except Exception:
        return None
    return None


def build_accelerate_offload_kwargs(
    target_device: str,
    *,
    engine_id: str,
    gpu_headroom_mib: int = DEFAULT_GPU_HEADROOM_MIB,
    ram_headroom_mib: int = DEFAULT_RAM_HEADROOM_MIB,
) -> Tuple[Dict[str, Any], Optional[Path]]:
    """Build ``from_pretrained`` kwargs that spill from GPU to RAM to disk.

    The GPU slice is the free VRAM minus ``gpu_headroom_mib`` (never below
    ``MIN_GPU_BUDGET_MIB``); the CPU slice is available RAM minus
    ``ram_headroom_mib`` (never below ``MIN_RAM_BUDGET_MIB``). ``accelerate``
    then places as many layers on the GPU as fit, keeps the next tier in system
    RAM and pages the remainder from ``offload_folder``.

    Returns the kwargs and the created folder, which the caller must free with
    :func:`cleanup_offload_dir` when the runtime is disposed.
    """
    index = _device_index(target_device)
    free_gpu = _cuda_free_mib()
    if free_gpu is None:
        gpu_budget = MIN_GPU_BUDGET_MIB
    else:
        gpu_budget = max(MIN_GPU_BUDGET_MIB, int(free_gpu - int(gpu_headroom_mib)))
    free_ram = _available_ram_mib()
    if free_ram is None:
        ram_budget = MIN_RAM_BUDGET_MIB
    else:
        ram_budget = max(MIN_RAM_BUDGET_MIB, int(free_ram - int(ram_headroom_mib)))
    offload_dir = managed_offload_dir(engine_id)
    kwargs: Dict[str, Any] = {
        "device_map": "auto",
        "max_memory": {
            index: f"{gpu_budget}MiB",
            "cpu": f"{ram_budget}MiB",
        },
        "offload_folder": str(offload_dir),
        "offload_state_dict": True,
    }
    return kwargs, offload_dir


@contextmanager
def cuda_parameter_dtype_hook(torch_mod: Any, dtype: Any) -> Iterator[None]:
    """Materialize ``Linear``/``Embedding`` weights directly in ``dtype``.

    A cold load normally creates every weight as float32 and only casts it
    afterwards, which doubles the peak load footprint: on a 4.7 GB model that
    transient copy alone can exceed a 6 GB card. Torch's parameter registration
    hook fires at the moment a module receives a parameter, so the cast happens
    per weight instead of after the whole model exists.

    The hook is a no-op when torch is missing, ``dtype`` is None, or the
    installed torch predates the registration hook.
    """
    if torch_mod is None or dtype is None:
        yield
        return
    register = None
    try:
        register = torch_mod.nn.modules.module.register_module_parameter_registration_hook
    except Exception:
        register = None
    if not callable(register):
        yield
        return

    cast_types = {"Linear", "Embedding", "EmbeddingBag"}
    parameter_type = getattr(getattr(torch_mod, "nn", None), "Parameter", None)

    def _hook(module: Any, name: str, parameter: Any) -> Any:
        try:
            if type(module).__name__ not in cast_types:
                return None
            if parameter_type is not None and not isinstance(parameter, parameter_type):
                return None
            is_floating = getattr(parameter, "is_floating_point", None)
            if callable(is_floating) and not is_floating():
                return None
            if getattr(parameter, "dtype", None) == dtype:
                return None
            cast = parameter.to(dtype)
            if parameter_type is None:
                return cast
            return parameter_type(cast, requires_grad=bool(parameter.requires_grad))
        except Exception:
            # A failed cast must never break the loader: keep the original.
            return None

    handle = None
    try:
        handle = register(_hook)
    except Exception:
        yield
        return
    try:
        yield
    finally:
        try:
            if handle is not None:
                handle.remove()
        except Exception:
            pass


def attach_offload_dir(runtime: Any, path: Optional[Path]) -> None:
    """Record an offload folder on a runtime (attribute or dict key)."""
    if runtime is None or path is None:
        return
    try:
        if isinstance(runtime, dict):
            runtime[OFFLOAD_DIR_ATTR] = path
        else:
            setattr(runtime, OFFLOAD_DIR_ATTR, path)
    except Exception:
        pass


def release_offload_dir(runtime: Any) -> None:
    """Remove a runtime's offload folder, if it recorded one."""
    if runtime is None:
        return
    path: Optional[Path] = None
    try:
        if isinstance(runtime, dict):
            path = runtime.pop(OFFLOAD_DIR_ATTR, None)
        else:
            path = getattr(runtime, OFFLOAD_DIR_ATTR, None)
            setattr(runtime, OFFLOAD_DIR_ATTR, None)
    except Exception:
        path = None
    cleanup_offload_dir(path)


__all__ = [
    "DEFAULT_GPU_HEADROOM_MIB",
    "DEFAULT_RAM_HEADROOM_MIB",
    "MIN_GPU_BUDGET_MIB",
    "MIN_RAM_BUDGET_MIB",
    "OFFLOAD_DIR_ATTR",
    "accelerate_available",
    "attach_offload_dir",
    "build_accelerate_offload_kwargs",
    "cleanup_offload_dir",
    "clear_cuda_cache",
    "cuda_parameter_dtype_hook",
    "is_cuda_oom",
    "managed_offload_dir",
    "release_offload_dir",
]
