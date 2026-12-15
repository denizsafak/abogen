"""Model residency management: one warm engine by default.

The residency manager is the single owner of loaded voice engines. Jobs,
the Listen-Only reader, previews and warm-ups all ask it for a lease instead
of creating and disposing an engine each time. It measures free memory before
loading, releases unrelated idle models before a new load (and evicts idle
models in least-recently-used order under memory pressure), never touches a
model with an active lease, and reuses a loaded model across requests so a
second preview never pays the load cost again. An explicit
``max_loaded_models`` above one opts back into keeping several warm models.

The module is deliberately engine agnostic. The default engine factory builds
a :class:`~abogen.tts_plugin.worker_client.WorkerEngine`, but tests (and any
future in-process engine) can inject their own factory, clock and memory
probe.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from abogen.application.engines.memory_budget import estimate_working_set_bytes
from abogen.domain.engine_manifest import get_variant
from abogen.tts_plugin.errors import (
    EngineError,
    GpuBusyError,
    OutOfMemoryError,
)
from abogen.tts_plugin.seeding import is_oom_error

_log = logging.getLogger("abogen.residency")

#: Priority ranks. A higher rank may wait for lower ranks to finish, a lower
#: rank never blocks a higher one.
PRIORITY_RANKS: Dict[str, int] = {
    "job": 30,
    "reader": 20,
    "preview": 10,
    "warmup": 0,
}

#: Extra headroom kept free on the GPU so a load does not fill memory to the
#: last byte (CUDA itself needs working memory for the load).
GPU_SAFETY_MARGIN_BYTES = 512 * 1024 * 1024

#: How long previews and the reader wait for a busy GPU before giving up.
BUSY_WAIT_SECONDS = 2.0

#: A caller with a real (>= 5 s) timeout waits this long for a model that is
#: already loading. Cold-loading a multi-gigabyte model into an isolated worker
#: can easily take minutes, so a 30 s preview budget must not abandon it. CPU
#: and disk-offloaded loads are slower than a pure GPU load, so the budget
#: covers them too.
LOADING_WAIT_TIMEOUT_SECONDS = 300.0


def _loading_wait_budget(timeout: float) -> float:
    """How long a caller may wait for a model that is already loading.

    A real caller timeout (5 s or more, e.g. the 30 s preview budget) is a UI
    budget, not a load budget, so it stretches to
    :data:`LOADING_WAIT_TIMEOUT_SECONDS`. Tiny timeouts (tests, probes) are
    honoured exactly so a timeout test stays fast.
    """
    requested = max(0.0, float(timeout))
    if requested >= 5.0:
        return max(requested, LOADING_WAIT_TIMEOUT_SECONDS)
    return requested

#: A reservation that stays in the "loading" state longer than this is treated
#: as dead (the loading thread died or the worker never answered) and pruned.
#: CPU and disk-offloaded cold loads can take many minutes, so this must stay
#: well above the longest realistic load instead of reaping a live load.
STALE_LOADING_SECONDS = 900.0

#: How long the idle reaper sleeps between checks.
REAPER_INTERVAL_SECONDS = 30.0

_MIB = 1024 * 1024


@dataclass
class MemorySnapshot:
    """One reading of GPU and system memory."""

    gpu_total_bytes: int = 0
    gpu_free_bytes: int = 0
    gpu_used_bytes: int = 0
    gpu_available: bool = False
    gpu_name: str = ""
    ram_total_bytes: int = 0
    ram_free_bytes: int = 0
    ram_used_bytes: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "gpu_available": self.gpu_available,
            "gpu_name": self.gpu_name,
            "gpu_total_bytes": self.gpu_total_bytes,
            "gpu_free_bytes": self.gpu_free_bytes,
            "gpu_used_bytes": self.gpu_used_bytes,
            "ram_total_bytes": self.ram_total_bytes,
            "ram_free_bytes": self.ram_free_bytes,
            "ram_used_bytes": self.ram_used_bytes,
        }

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            "MemorySnapshot(gpu_available=%r, gpu_name=%r, gpu_free_bytes=%r, "
            "ram_free_bytes=%r)"
            % (
                self.gpu_available,
                self.gpu_name,
                self.gpu_free_bytes,
                self.ram_free_bytes,
            )
        )


def _visible_cuda_index() -> Optional[str]:
    """Return the first numeric entry of ``CUDA_VISIBLE_DEVICES``, if any.

    When the user or the app restricts CUDA to one device, memory accounting
    must read that device, not GPU 0.
    """
    raw = str(os.environ.get("CUDA_VISIBLE_DEVICES", "") or "").strip()
    if not raw:
        return None
    first = raw.split(",", 1)[0].strip()
    return first if first.isdigit() else None


def _run_gpu_query(cmd: List[str], *, timeout: float = 3.0) -> str:
    """Run a GPU tool and return stdout, or an empty string on any failure."""
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except Exception:
        return ""
    if completed.returncode != 0:
        return ""
    return completed.stdout or ""


def _read_nvidia_gpu() -> Tuple[bool, str, int, int, int]:
    """Read one NVIDIA GPU through ``nvidia-smi``."""
    cmd = [
        "nvidia-smi",
        "--query-gpu=name,memory.total,memory.free,memory.used",
        "--format=csv,noheader,nounits",
    ]
    index = _visible_cuda_index()
    if index is not None:
        cmd[1:1] = ["-i", index]
    output = _run_gpu_query(cmd)
    if not output.strip():
        return False, "", 0, 0, 0
    parts = [part.strip() for part in output.strip().splitlines()[0].split(",")]
    if len(parts) < 4:
        return False, "", 0, 0, 0
    name = parts[0]
    try:
        total = int(float(parts[1]) * _MIB)
        free = int(float(parts[2]) * _MIB)
        used = int(float(parts[3]) * _MIB)
    except (TypeError, ValueError):
        return False, "", 0, 0, 0
    return True, name, total, free, used


def _rocm_device_name() -> str:
    """Return the first AMD GPU name from ``rocm-smi`` (best effort)."""
    output = _run_gpu_query(["rocm-smi", "--showproductname"])
    for line in output.splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        lowered = key.strip().lower()
        if "card" in lowered and ("series" in lowered or "model" in lowered):
            value = value.strip()
            if value:
                return value
    return ""


def _parse_rocm_json(output: str) -> Optional[Tuple[int, int, int]]:
    """Parse ``rocm-smi --showmeminfo vram --json`` into byte counts."""
    try:
        payload = json.loads(output)
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    for record in payload.values():
        if not isinstance(record, dict):
            continue
        total = 0
        used = 0
        for key, value in record.items():
            lowered = str(key).strip().lower()
            if "vram" not in lowered or "memory" not in lowered:
                continue
            if "used" in lowered:
                used = _coerce_bytes(value)
            elif "total" in lowered:
                total = _coerce_bytes(value)
        if total > 0:
            used = min(max(0, used), total)
            return total, max(0, total - used), used
    return None


def _coerce_bytes(value: Any) -> int:
    try:
        return max(0, int(float(str(value).strip())))
    except (TypeError, ValueError):
        return 0


_ROCM_TOTAL_RE = re.compile(r"VRAM Total Memory \(B\)\s*[:|]?\s*(\d+)", re.IGNORECASE)
_ROCM_USED_RE = re.compile(
    r"VRAM Total Used Memory \(B\)\s*[:|]?\s*(\d+)", re.IGNORECASE
)


def _parse_rocm_text(output: str) -> Optional[Tuple[int, int, int]]:
    """Parse the plain ``rocm-smi --showmeminfo vram`` text output."""
    total_match = _ROCM_TOTAL_RE.search(output or "")
    used_match = _ROCM_USED_RE.search(output or "")
    if total_match is None:
        return None
    total = _coerce_bytes(total_match.group(1))
    used = _coerce_bytes(used_match.group(1)) if used_match is not None else 0
    if total <= 0:
        return None
    used = min(used, total)
    return total, max(0, total - used), used


def _read_rocm_gpu() -> Tuple[bool, str, int, int, int]:
    """Read AMD GPU memory through ``rocm-smi`` when NVIDIA is absent."""
    if shutil.which("rocm-smi") is None:
        return False, "", 0, 0, 0
    parsed = _parse_rocm_json(_run_gpu_query(["rocm-smi", "--showmeminfo", "vram", "--json"]))
    if parsed is None:
        parsed = _parse_rocm_text(_run_gpu_query(["rocm-smi", "--showmeminfo", "vram"]))
    if parsed is None:
        return False, "", 0, 0, 0
    total, free, used = parsed
    return True, _rocm_device_name() or "AMD GPU", total, free, used


_XPU_TOTAL_RE = re.compile(
    r"GPU Memory Total\s*\(MiB\)\s*[|:]?\s*([\d.]+)", re.IGNORECASE
)
_XPU_USED_RE = re.compile(
    r"GPU Memory Used\s*\(MiB\)\s*[|:]?\s*([\d.]+)", re.IGNORECASE
)


def _read_xpu_gpu() -> Tuple[bool, str, int, int, int]:
    """Read Intel GPU memory through ``xpu-smi`` (best effort)."""
    if shutil.which("xpu-smi") is None:
        return False, "", 0, 0, 0
    output = _run_gpu_query(["xpu-smi", "stats", "-d", "0"])
    total_match = _XPU_TOTAL_RE.search(output or "")
    if total_match is None:
        return False, "", 0, 0, 0
    total = _coerce_bytes(float(total_match.group(1)) * _MIB)
    used_match = _XPU_USED_RE.search(output or "")
    used = _coerce_bytes(float(used_match.group(1)) * _MIB) if used_match else 0
    if total <= 0:
        return False, "", 0, 0, 0
    used = min(max(0, used), total)
    return True, "Intel GPU", total, max(0, total - used), used


def _read_gpu() -> Tuple[bool, str, int, int, int]:
    """Read the primary GPU on NVIDIA, AMD ROCm and Intel XPU systems.

    Returns ``(available, name, total_bytes, free_bytes, used_bytes)``. The
    probe order matches driver prevalence: ``nvidia-smi`` first, then
    ``rocm-smi`` (AMD), then ``xpu-smi`` (Intel). Any failure reports
    unavailable so the next probe can answer.
    """
    for reader in (_read_nvidia_gpu, _read_rocm_gpu, _read_xpu_gpu):
        reading = reader()
        if reading[0]:
            return reading
    return False, "", 0, 0, 0


def _read_ram() -> Tuple[int, int, int]:
    """Return ``(total_bytes, free_bytes, used_bytes)`` for system memory."""
    try:
        import psutil  # type: ignore[import-not-found]

        memory = psutil.virtual_memory()
        total = int(memory.total)
        available = int(getattr(memory, "available", memory.free))
        used = max(0, total - available)
        return total, available, used
    except Exception:
        pass

    try:
        values: Dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="ascii") as handle:
            for line in handle:
                key, _, rest = line.partition(":")
                field_name = key.strip()
                value = rest.strip().split(" ")[0] if rest.strip() else "0"
                try:
                    values[field_name] = int(value)
                except ValueError:
                    continue
        total = int(values.get("MemTotal", 0)) * 1024
        # MemAvailable is the closest match to psutil's "available"; fall back
        # to MemFree on very old kernels.
        available = int(
            values.get("MemAvailable", values.get("MemFree", 0))
        ) * 1024
        return total, available, max(0, total - available)
    except Exception:
        return 0, 0, 0


def memory_probe() -> MemorySnapshot:
    """Default memory probe: NVIDIA GPU through nvidia-smi, RAM through psutil.

    ``nvidia-smi`` only exists for NVIDIA drivers. AMD ROCm and some container
    images expose a usable CUDA device without it, so a torch reading that is
    already available (torch lives in the worker, never imported here) is used
    as a fallback instead of reporting the GPU as missing.
    """
    available, name, total, free, used = _read_gpu()
    if not available:
        torch_reading = _read_torch_gpu()
        if torch_reading is not None:
            available = True
            name, total, free, used = torch_reading
    ram_total, ram_free, ram_used = _read_ram()
    return MemorySnapshot(
        gpu_total_bytes=total,
        gpu_free_bytes=free,
        gpu_used_bytes=used,
        gpu_available=available,
        gpu_name=name,
        ram_total_bytes=ram_total,
        ram_free_bytes=ram_free,
        ram_used_bytes=ram_used,
    )


def _read_torch_gpu() -> Optional[Tuple[str, int, int, int]]:
    """Read the current CUDA device through torch when it is already loaded.

    Never imports torch: the host process must stay light, and the worker owns
    the engine packages. Returns ``(name, total, free, used)`` or ``None``.
    """
    torch = sys.modules.get("torch")
    if torch is None:
        return None
    try:
        cuda = getattr(torch, "cuda", None)
        if cuda is None or not cuda.is_available():
            return None
        free, total = cuda.mem_get_info()
        free = int(free)
        total = int(total)
        name = ""
        try:
            name = str(cuda.get_device_name(0) or "")
        except Exception:
            name = ""
    except Exception:
        return None
    return name, total, free, max(0, total - free)


def _torch_gpu_free_bytes() -> Optional[int]:
    """Free bytes reported by torch, or ``None`` when torch cannot tell."""
    reading = _read_torch_gpu()
    if reading is None:
        return None
    return int(reading[2])


#: Bound at import time so a constructor parameter named ``memory_probe``
#: cannot shadow the module-level probe.
_DEFAULT_MEMORY_PROBE = memory_probe


def _is_gpu_device(device: str) -> bool:
    target = (device or "cpu").strip().lower()
    return target.startswith(("cuda", "gpu", "mps", "xpu"))


def _is_mps_device(device: str) -> bool:
    """True for Apple Silicon Metal, which shares system RAM as its VRAM."""
    return (device or "").strip().lower().startswith("mps")


def _device_family(device: str) -> str:
    target = (device or "cpu").strip().lower()
    if target.startswith("cuda"):
        return "cuda"
    if target.startswith(("gpu", "xpu", "mps")):
        return "gpu"
    return "cpu"


def _cancel_requested(cancel_event: Any) -> bool:
    """Return True when an optional cancel event is set (never raises)."""
    if cancel_event is None:
        return False
    is_set = getattr(cancel_event, "is_set", None)
    if not callable(is_set):
        return False
    try:
        return bool(is_set())
    except Exception:
        return False


@dataclass
class LoadedModelEntry:
    """One loaded or loading model owned by the residency manager."""

    key: Tuple[str, str, str]
    engine_id: str
    variant_id: str
    variant_name: str = ""
    device: str = "cpu"
    estimated_bytes: int = 0
    measured_bytes: int = 0
    #: Where ``estimated_bytes`` came from: installed-files, manifest, measured.
    estimate_source: str = ""
    loaded_at: float = 0.0
    last_used_at: float = 0.0
    active_leases: int = 0
    priority: int = 0
    worker_pid: int = 0
    engine: Any = None
    state: str = "loading"
    loading_since: float = 0.0
    #: Language the warm engine was loaded for. Kokoro and Supertonic build
    #: their G2P from it, so reusing the entry for a different language would
    #: synthesize with the wrong pronunciation rules.
    language: str = ""
    #: Set by the loading thread when the load failed, so callers waiting on
    #: this entry can raise the real error instead of a generic message.
    load_error: Optional[BaseException] = None

    def memory_bytes(self) -> int:
        """Best known footprint of this entry."""
        return int(self.measured_bytes or self.estimated_bytes or 0)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "engine_id": self.engine_id,
            "variant_id": self.variant_id,
            "variant_name": self.variant_name,
            "device": self.device,
            "estimated_bytes": int(self.estimated_bytes),
            "measured_bytes": int(self.measured_bytes),
            "memory_bytes": int(self.memory_bytes()),
            "estimate_source": self.estimate_source,
            "loaded_at": float(self.loaded_at),
            "last_used_at": float(self.last_used_at),
            "active_leases": int(self.active_leases),
            "priority": int(self.priority),
            "worker_pid": int(self.worker_pid),
            "state": self.state,
            "language": self.language,
        }


class ModelResidencyManager:
    """Owns loaded models, admits new ones and evicts idle ones."""

    def __init__(
        self,
        *,
        engine_factory: Optional[Callable[..., Any]] = None,
        memory_probe: Optional[Callable[[], MemorySnapshot]] = None,
        clock: Callable[[], float] = time.monotonic,
        settings_provider: Optional[Callable[[], Any]] = None,
        start_reaper: bool = True,
        reaper_interval: float = REAPER_INTERVAL_SECONDS,
    ) -> None:
        self._uses_default_engine_factory = engine_factory is None
        self._engine_factory = engine_factory or self._default_engine_factory
        self._probe = memory_probe if memory_probe is not None else _DEFAULT_MEMORY_PROBE
        self._clock = clock
        self._settings_provider = settings_provider
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._entries: Dict[Tuple[str, str, str], LoadedModelEntry] = {}
        #: VRAM actually measured after a successful dedicated-GPU load, keyed
        #: by ``(engine_id, variant_id)``. A real measurement beats the weight
        #: size estimate for every later admission in this session.
        self._measured_vram: Dict[Tuple[str, str], int] = {}
        #: RSS actually measured for CPU and unified-memory (MPS) loads.
        self._measured_ram: Dict[Tuple[str, str], int] = {}
        self._snapshot_cache: Optional[MemorySnapshot] = None
        self._snapshot_at = 0.0
        self._snapshot_ttl = 2.0
        self._closed = False
        self._reaper_interval = max(1.0, float(reaper_interval))
        self._reaper_stop = threading.Event()
        self._reaper: Optional[threading.Thread] = None
        if start_reaper:
            self._start_reaper()

    # -- engine creation ------------------------------------------------

    @staticmethod
    def _default_engine_factory(
        engine_id: str,
        *,
        device: str = "cpu",
        language: str = "en-US",
        variant_id: str = "",
        model_path: Any = None,
    ) -> Any:
        from abogen.domain.engine_manifest import get_engine

        manifest = get_engine(engine_id)
        native_runtime = (
            str(getattr(manifest.runtime, "native_runtime", "") or "").strip()
            if manifest is not None
            else ""
        )
        if manifest is not None and native_runtime:
            return ModelResidencyManager._create_native_engine(
                engine_id,
                device=device,
                language=language,
                variant_id=variant_id,
                model_path=model_path,
            )
        from abogen.tts_plugin.worker_client import WorkerEngine

        return WorkerEngine(engine_id, device=device, default_language=language)

    @staticmethod
    def _create_native_engine(
        engine_id: str,
        *,
        device: str = "cpu",
        language: str = "en-US",
        variant_id: str = "",
        model_path: Any = None,
    ) -> Any:
        """Create an in-process plugin for an engine with no Python runtime."""
        import logging
        import tempfile
        from pathlib import Path

        from abogen.application.engines.selection import ensure_local_weights
        from abogen.application.model_manager import resolve_model_target
        from abogen.tts_plugin.host_context import HostContext
        from abogen.tts_plugin.plugin_manager import get_plugin_manager
        from abogen.tts_plugin.types import EngineConfig

        resolved_model, resolved_path = resolve_model_target(engine_id, None)
        try:
            local = ensure_local_weights(engine_id, variant_id or "")
        except Exception:
            local = None
        if local:
            resolved_model = local
            resolved_path = Path(local)
        if model_path is not None and str(model_path).strip():
            candidate_path = Path(str(model_path)).expanduser()
            if candidate_path.exists():
                resolved_path = candidate_path
                resolved_model = str(candidate_path)
        ctx = HostContext(
            config_dir=Path(tempfile.gettempdir()),
            logger=logging.getLogger(f"abogen.residency.{engine_id}"),
            http_client=type(
                "_StubHttpClient",
                (),
                {
                    "get": staticmethod(lambda url, **kw: None),
                    "post": staticmethod(lambda url, **kw: None),
                },
            )(),
        )
        config = EngineConfig(
            device=device,
            language=language,
            model=resolved_model,
        )
        return get_plugin_manager().create_engine(
            engine_id,
            context=ctx,
            model_path=resolved_path,
            config=config,
        )

    # -- settings -------------------------------------------------------

    def _settings(self) -> Dict[str, Any]:
        if self._settings_provider is not None:
            try:
                raw = self._settings_provider() or {}
            except Exception:
                raw = {}
            return raw if isinstance(raw, dict) else {}
        try:
            from abogen.domain.settings_core import load_settings

            raw = load_settings() or {}
        except Exception:
            raw = {}
        return raw if isinstance(raw, dict) else {}

    def _max_loaded_models(self, device: str, estimated_bytes: int) -> Optional[int]:
        raw = self._settings().get("max_loaded_models")
        if raw is not None:
            try:
                value = int(raw)
            except (TypeError, ValueError):
                value = 0
            if value > 0:
                return value
        # Heavy GPU models keep an explicit one-model admission limit; other
        # loads still release unrelated idle models in
        # _evict_idle_before_load_locked unless max_loaded_models opts in.
        if _is_gpu_device(device) and estimated_bytes >= 1024**3:
            return 1
        return None

    def _idle_minutes(self) -> float:
        raw = self._settings().get("model_idle_unload_minutes", 10)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 10.0
        return max(0.0, value)

    # -- memory ---------------------------------------------------------

    def snapshot(self, *, fresh: bool = False) -> MemorySnapshot:
        now = self._clock()
        with self._lock:
            cached = self._snapshot_cache
            if (
                not fresh
                and cached is not None
                and (now - self._snapshot_at) < self._snapshot_ttl
            ):
                return cached
        reading = self._probe()
        if not isinstance(reading, MemorySnapshot):
            reading = MemorySnapshot()
        with self._lock:
            self._snapshot_cache = reading
            self._snapshot_at = self._clock()
        return reading

    def _invalidate_snapshot(self) -> None:
        with self._lock:
            self._snapshot_cache = None

    def _free_bytes(self, device: str, reading: MemorySnapshot) -> int:
        if _is_mps_device(device):
            # Apple Silicon uses unified memory, so the GPU shares system RAM.
            return int(reading.ram_free_bytes)
        if _is_gpu_device(device):
            return int(reading.gpu_free_bytes) if reading.gpu_available else 0
        return int(reading.ram_free_bytes)

    def _reserved_bytes_locked(self, device: str) -> int:
        family = _device_family(device)
        total = 0
        for entry in self._entries.values():
            if _device_family(entry.device) == family and entry.state == "loading":
                total += entry.memory_bytes()
        return total

    def _fits_locked(
        self, device: str, needed: int, reading: MemorySnapshot
    ) -> bool:
        if needed <= 0:
            # No memory reservation at all (for example a CPU-only loader that
            # was asked for an accelerated device) always fits and must not
            # evict an idle model to make room.
            return True
        margin = GPU_SAFETY_MARGIN_BYTES if _is_gpu_device(device) else 0
        if _is_mps_device(device):
            # Apple Silicon has no separate VRAM and no nvidia-smi: unified
            # memory is judged by the RAM actually available right now.
            if int(reading.ram_total_bytes) <= 0:
                return True
            available = (
                int(reading.ram_free_bytes)
                - margin
                - self._reserved_bytes_locked(device)
            )
            return available >= max(0, int(needed))
        if _is_gpu_device(device):
            free = int(reading.gpu_free_bytes)
            if not reading.gpu_available:
                # nvidia-smi is absent on AMD ROCm and in some containers while
                # CUDA itself still works. Ask torch when it is already loaded;
                # with no reading at all, admit and let the engine report the
                # real allocation failure instead of refusing a usable device.
                torch_free = _torch_gpu_free_bytes()
                if torch_free is None:
                    return True
                free = int(torch_free)
            available = free - margin - self._reserved_bytes_locked(device)
            return available >= max(0, int(needed))
        if int(reading.ram_total_bytes) <= 0:
            # Without any RAM telemetry, refusing every CPU load would be
            # worse than letting the engine fail on its own allocation.
            return True
        available = (
            self._free_bytes(device, reading)
            - self._reserved_bytes_locked(device)
        )
        return available >= max(0, int(needed))

    def _admit_tight_gpu_locked(
        self,
        *,
        engine_id: str,
        variant_id: str,
        device: str,
        needed: int,
        reading: MemorySnapshot,
    ) -> bool:
        """Admit a GPU load on an otherwise idle GPU despite a tight estimate.

        The static manifest estimate is deliberately conservative and is still
        used to evict idle models and to protect a busy device. Once every
        idle model has been evicted, nothing else is resident on this GPU and
        the card still has working memory free, a load can succeed with native
        half precision or RAM offload. Refusing it up front on the static
        estimate blocks cards that can actually run the model.

        A GPU that is genuinely saturated (below the safety margin, for
        example because a game or another app holds it) still fails fast with
        an out-of-memory error instead of starting a load that cannot finish.
        """
        if not _is_gpu_device(device) or _is_mps_device(device):
            return False
        # Another Abogen model is loaded or loading here: keep the strict
        # budget and the busy-device protection instead of overcommitting.
        if self._device_entries_locked(device):
            return False
        if needed <= 0:
            return True
        if reading.gpu_available:
            free = int(reading.gpu_free_bytes)
        else:
            torch_free = _torch_gpu_free_bytes()
            if torch_free is None:
                return False
            free = int(torch_free)
        if free < GPU_SAFETY_MARGIN_BYTES:
            return False
        # Require at least 2 GB free or half of the estimate, whichever is
        # smaller. A 5.6 GB card therefore admits 5-10 GB models, while a card
        # with almost no free memory still fails fast.
        floor = min(2 * 1024**3, max(GPU_SAFETY_MARGIN_BYTES, needed // 2))
        if free < floor:
            return False
        _log.warning(
            "Admitting %s/%s on %s with tight VRAM (%.1f GB free vs %.1f GB "
            "est.); relying on native half precision / RAM offload",
            engine_id,
            variant_id,
            device,
            self._gb(free),
            self._gb(needed),
        )
        return True

    def _admit_tight_cpu_locked(
        self,
        *,
        engine_id: str,
        variant_id: str,
        device: str,
        needed: int,
        reading: MemorySnapshot,
    ) -> bool:
        """Admit a CPU load on an otherwise idle CPU when OS memory can back it."""
        if _is_gpu_device(device):
            return False
        if self._device_entries_locked(device):
            return False
        if needed <= 0 or int(reading.ram_total_bytes) <= 0:
            return True
        if needed > int(reading.ram_total_bytes):
            return False
        free = int(reading.ram_free_bytes)
        floor = min(2 * 1024**3, max(GPU_SAFETY_MARGIN_BYTES, needed // 2))
        if free < floor:
            return False
        _log.warning(
            "Admitting %s/%s on %s with tight RAM (%.1f GB free vs %.1f GB est.)",
            engine_id,
            variant_id,
            device,
            self._gb(free),
            self._gb(needed),
        )
        return True

    def _evict_any_idle_locked(self, preferred_device: str) -> bool:
        """Evict an idle entry on ``preferred_device`` first, else any idle entry."""
        if self._evict_idle_locked(preferred_device):
            return True
        for entry in list(self._entries.values()):
            if entry.active_leases <= 0:
                self._dispose_entry_locked(entry)
                return True
        return False

    def _model_limit_blocked_locked(self, device: str, needed: int) -> bool:
        max_loaded = self._max_loaded_models(device, needed)
        return (
            max_loaded is not None
            and len(self._device_entries_locked(device)) >= max_loaded
        )

    def _evict_idle_before_load_locked(
        self,
        *,
        device: str,
        needed: int,
        keep_key: Optional[Tuple[str, str, str]],
    ) -> int:
        """Unload idle models that are not the one being loaded.

        Residency is single-model by default: a new job or preview first
        releases every model that is only warm (no active lease), even when
        the new model would still fit beside it. Idle workers can hold
        gigabytes of VRAM or RAM that the next model needs, and keeping a
        second idle model offers no reuse benefit for sequential work. Active
        leases are never touched. An explicit ``max_loaded_models`` above one
        opts back into sharing several warm models, and a zero-memory
        CPU-only loader leaves idle models alone.
        """
        if needed <= 0:
            return 0
        max_loaded = self._max_loaded_models(device, needed)
        if max_loaded is not None and max_loaded > 1:
            return 0
        keep = keep_key or ("", "", "")
        removed = self._evict_all_idle_except_locked(keep)
        if removed:
            self._condition.notify_all()
        return removed

    def _device_entries_locked(self, device: str) -> List[LoadedModelEntry]:
        family = _device_family(device)
        return [
            entry
            for entry in self._entries.values()
            if _device_family(entry.device) == family
        ]

    def _busy_entries_locked(self, device: str) -> List[LoadedModelEntry]:
        return [
            entry
            for entry in self._device_entries_locked(device)
            if entry.active_leases > 0
        ]

    def _idle_entries_locked(self, device: str) -> List[LoadedModelEntry]:
        entries = [
            entry
            for entry in self._device_entries_locked(device)
            if entry.active_leases <= 0
        ]
        entries.sort(key=lambda item: (item.last_used_at, item.loaded_at))
        return entries

    # -- stale reservation recovery -------------------------------------

    def _entry_is_stale(self, entry: LoadedModelEntry) -> str:
        """Return a short reason when an entry no longer owns real memory."""
        if entry.state == "loading":
            # A load can attach its engine before worker.start() spawns the
            # child process. Only drop a loading reservation when a spawned
            # worker actually exited (has_exited is True), never pre-spawn.
            if entry.engine is not None and self._engine_died_while_loading(entry.engine):
                return "its worker process died while loading"
            since = entry.loading_since or 0.0
            if since > 0 and (time.monotonic() - since) > STALE_LOADING_SECONDS:
                return "it stayed in the loading state for too long"
            return ""
        engine = entry.engine
        if engine is None:
            return "its engine is gone"
        if self._engine_alive_state(engine) is False:
            return "its worker process is gone"
        return ""

    @classmethod
    def _engine_died_while_loading(cls, engine: Any) -> bool:
        """True when a loading engine's spawned worker process actually exited."""
        worker = getattr(engine, "worker", None)
        exited = getattr(worker, "has_exited", None)
        if exited is None:
            exited = getattr(engine, "has_exited", None)
        if exited is not None:
            try:
                return bool(exited() if callable(exited) else exited)
            except Exception:
                return False
        # Fallback for test doubles that only expose ``alive``: treat False as dead.
        return cls._engine_alive_state(engine) is False

    @staticmethod
    def _engine_alive_state(engine: Any) -> Optional[bool]:
        """Return the engine's liveness, or None when it cannot report it."""
        alive = getattr(engine, "alive", None)
        if alive is None:
            # WorkerEngine exposes the process through its worker.
            worker = getattr(engine, "worker", None)
            alive = getattr(worker, "alive", None)
        if alive is None:
            return None
        try:
            return bool(alive() if callable(alive) else alive)
        except Exception:
            return False

    def _prune_stale_entries_locked(self) -> int:
        """Drop dead workers and stuck loads so they stop blocking admission."""
        removed = 0
        for entry in list(self._entries.values()):
            reason = self._entry_is_stale(entry)
            if not reason:
                continue
            if entry.state == "loading" and entry.load_error is None and entry.active_leases > 0:
                # A freshly created load reservation can briefly look dead
                # between engine construction and the worker entering its
                # loading state. Let the loader publish its real result or
                # failure before reclaiming the slot as an orphan.
                since = entry.loading_since or 0.0
                if since > 0 and (time.monotonic() - since) < 2.0:
                    continue
            _log.warning(
                "Dropping stale model reservation %s/%s on %s because %s",
                entry.engine_id,
                entry.variant_id,
                entry.device,
                reason,
            )
            self._dispose_entry_locked(entry)
            removed += 1
        if removed:
            self._invalidate_snapshot()
            self._condition.notify_all()
        return removed

    # -- human readable admission failures ------------------------------

    @staticmethod
    def _gb(value: int) -> float:
        return max(0, int(value)) / float(1024**3)

    def _holder_names(self, entries: List[LoadedModelEntry]) -> str:
        names: List[str] = []
        for entry in entries:
            name = entry.variant_name or entry.variant_id or entry.engine_id
            if name and name not in names:
                names.append(name)
        return ", ".join(names) or "another model"

    def _gpu_busy_error(
        self,
        entries: List[LoadedModelEntry],
        *,
        engine_id: str,
        variant_id: str,
    ) -> GpuBusyError:
        names = self._holder_names(entries)
        loading = any(entry.state == "loading" for entry in entries)
        if loading:
            message = f"The GPU is busy loading {names}. Try again in a moment."
        else:
            message = f"The GPU is busy with {names}. Try again in a moment."
        _log.info(
            "GPU admission rejected for %s/%s: %s",
            engine_id,
            variant_id,
            message,
        )
        return GpuBusyError(message, engine_id=engine_id, variant_id=variant_id)

    def _gpu_oom_error(
        self,
        *,
        engine_id: str,
        variant_id: str,
        variant_name: str,
        needed: int,
        reading: MemorySnapshot,
        device: str = "",
    ) -> OutOfMemoryError:
        label = variant_name or variant_id or engine_id
        if _is_mps_device(device):
            message = (
                f"{label} needs about {self._gb(needed):.1f} GB of unified "
                f"memory, but only {self._gb(reading.ram_free_bytes):.1f} GB of "
                "system RAM is free. Close other apps or choose a smaller "
                "variant."
            )
        elif not reading.gpu_available:
            message = (
                f"{label} needs about {self._gb(needed):.1f} GB of GPU memory, "
                "but this computer's GPU memory could not be measured. Close "
                "other GPU apps or choose a smaller variant / the CPU."
            )
        else:
            message = (
                f"{label} needs about {self._gb(needed):.1f} GB of GPU memory, "
                f"but only {self._gb(reading.gpu_free_bytes):.1f} GB is free on "
                f"{reading.gpu_name or 'the GPU'}. Close other GPU apps or choose "
                "a smaller variant / the CPU."
            )
        _log.warning("GPU out of memory for %s/%s: %s", engine_id, variant_id, message)
        return OutOfMemoryError(
            message, engine_id=engine_id, variant_id=variant_id
        )

    def _cpu_oom_error(
        self,
        *,
        engine_id: str,
        variant_id: str,
        variant_name: str,
        needed: int,
        reading: MemorySnapshot,
    ) -> OutOfMemoryError:
        label = variant_name or variant_id or engine_id
        if reading.ram_total_bytes > 0 and needed > reading.ram_total_bytes:
            message = (
                f"{label} needs about {self._gb(needed):.1f} GB of RAM, but this "
                f"computer has only {self._gb(reading.ram_total_bytes):.1f} GB "
                "in total. Use a smaller model or install more memory."
            )
        else:
            message = (
                f"{label} needs about {self._gb(needed):.1f} GB of RAM, but only "
                f"{self._gb(reading.ram_free_bytes):.1f} GB is free. Close other "
                "apps or use a smaller model."
            )
        _log.warning("CPU out of memory for %s/%s: %s", engine_id, variant_id, message)
        return OutOfMemoryError(
            message, engine_id=engine_id, variant_id=variant_id
        )

    # -- entry lifecycle ------------------------------------------------

    def _dispose_engine(self, engine: Any, *, soft_unload: bool = True) -> None:
        """Release one engine (and its worker) without touching the registry."""
        if engine is None:
            return
        unload = getattr(engine, "unload", None)
        if soft_unload and callable(unload):
            try:
                unload()
            except Exception:
                pass
        dispose = getattr(engine, "dispose", None)
        if callable(dispose):
            try:
                dispose()
            except Exception:
                pass

    def _dispose_entry_locked(
        self, entry: LoadedModelEntry, *, soft_unload: bool = True
    ) -> None:
        """Stop one engine and drop it from the registry (lock held).

        ``soft_unload=False`` skips the polite "release weights" RPC and goes
        straight to ``dispose()``. A wedged worker would never answer that RPC,
        so only a dispose (which terminates or kills the subprocess) frees its
        VRAM.
        """
        self._entries.pop(entry.key, None)
        engine = entry.engine
        entry.engine = None
        entry.state = "unloaded"
        self._dispose_engine(engine, soft_unload=soft_unload)

    def _evict_idle_locked(self, device: str) -> int:
        removed = 0
        for entry in self._idle_entries_locked(device):
            _log.info(
                "Evicting idle model %s/%s from %s",
                entry.engine_id,
                entry.variant_id,
                entry.device,
            )
            self._dispose_entry_locked(entry)
            removed += 1
        if removed:
            self._invalidate_snapshot()
        return removed

    def _evict_all_idle_except_locked(self, keep_key: Tuple[str, str, str]) -> int:
        removed = 0
        for key, entry in list(self._entries.items()):
            if key == keep_key or entry.active_leases > 0:
                continue
            self._dispose_entry_locked(entry)
            removed += 1
        if removed:
            self._invalidate_snapshot()
        return removed

    def _flush_cuda_locked(self) -> None:
        """Ask every remaining worker to drop its CUDA cache."""
        for entry in list(self._entries.values()):
            engine = entry.engine
            flusher = getattr(engine, "flush_cuda", None)
            if callable(flusher):
                try:
                    flusher()
                except Exception:
                    pass

    # -- admission ------------------------------------------------------

    def _make_room_locked(
        self,
        *,
        engine_id: str,
        variant_id: str,
        device: str,
        needed: int,
        priority: str,
        timeout: float,
        cancel_event: Any = None,
        variant_name: str = "",
        keep_key: Optional[Tuple[str, str, str]] = None,
    ) -> bool:
        """Try to make space; returns False when warm-up should skip.

        CPU and GPU devices have separate arbitration. A CPU load never waits on
        a GPU lease and never raises :class:`GpuBusyError`: it either fits after
        evicting idle models or reports a plain RAM shortage. A GPU load only
        reports busy when something really holds the device; otherwise a
        shortfall is a plain out-of-memory error.

        Before either device is checked, unrelated idle models are released so
        only the model needed by this job stays warm.
        """
        rank = PRIORITY_RANKS.get(priority, PRIORITY_RANKS["preview"])
        # These are wall-clock waits, so they must use time.monotonic() rather
        # than self._clock(): the configured clock may be a deterministic test
        # clock that only moves when it is advanced explicitly.
        deadline = time.monotonic() + max(0.0, float(timeout))
        self._evict_idle_before_load_locked(
            device=device,
            needed=needed,
            keep_key=keep_key,
        )
        if not _is_gpu_device(device):
            return self._make_room_cpu_locked(
                engine_id=engine_id,
                variant_id=variant_id,
                variant_name=variant_name,
                device=device,
                needed=needed,
                rank=rank,
                cancel_event=cancel_event,
            )
        while True:
            if _cancel_requested(cancel_event):
                return False
            # Dead workers and stuck loads must not block a new model.
            self._prune_stale_entries_locked()
            # A model limit applies even when memory would fit: heavy GPU
            # models stay limited to one at a time so the card does not get
            # fragmented by several partially free weight sets.
            limit_blocked = False
            if self._model_limit_blocked_locked(device, needed):
                if self._evict_idle_locked(device):
                    continue
                limit_blocked = True

            reading = self.snapshot(fresh=True)
            if not limit_blocked and self._fits_locked(device, needed, reading):
                return True

            if self._evict_idle_locked(device):
                continue

            # Everything left on this device is busy. Warm-ups never block or
            # raise; they simply do not load.
            if rank <= PRIORITY_RANKS["warmup"]:
                return False

            busy = self._busy_entries_locked(device)
            loading = [
                entry
                for entry in self._device_entries_locked(device)
                if entry.state == "loading"
            ]

            if rank < PRIORITY_RANKS["job"]:
                # Preview/reader: wait briefly, then report a busy GPU instead
                # of queueing behind a long conversion.
                busy_deadline = time.monotonic() + max(0.0, float(BUSY_WAIT_SECONDS))
                while busy or loading:
                    if _cancel_requested(cancel_event):
                        return False
                    now = time.monotonic()
                    if now >= busy_deadline:
                        break
                    self._condition.wait(timeout=max(0.01, busy_deadline - now))
                    self._prune_stale_entries_locked()
                    limit_blocked = self._model_limit_blocked_locked(device, needed)
                    if limit_blocked:
                        if self._evict_idle_locked(device):
                            busy = self._busy_entries_locked(device)
                            loading = [
                                entry
                                for entry in self._device_entries_locked(device)
                                if entry.state == "loading"
                            ]
                            continue
                    else:
                        reading = self.snapshot(fresh=True)
                        if self._fits_locked(device, needed, reading):
                            return True
                    busy = self._busy_entries_locked(device)
                    loading = [
                        entry
                        for entry in self._device_entries_locked(device)
                        if entry.state == "loading"
                    ]
                if busy or loading:
                    raise self._gpu_busy_error(
                        busy or loading,
                        engine_id=engine_id,
                        variant_id=variant_id,
                    )
                # Nothing holds the GPU any more. If it still does not fit, the
                # problem is VRAM, not a busy device. A tight estimate on an
                # otherwise idle GPU is admitted and the engine reports a real
                # allocation failure if it cannot fit.
                reading = self.snapshot(fresh=True)
                if self._fits_locked(
                    device, needed, reading
                ) or self._admit_tight_gpu_locked(
                    engine_id=engine_id,
                    variant_id=variant_id,
                    device=device,
                    needed=needed,
                    reading=reading,
                ):
                    return True
                raise self._gpu_oom_error(
                    engine_id=engine_id,
                    variant_id=variant_id,
                    variant_name=variant_name,
                    needed=needed,
                    reading=reading,
                    device=device,
                )

            # Job priority: wait for lower-priority leases to finish.
            if not busy and not loading:
                reading = self.snapshot(fresh=True)
                if self._fits_locked(
                    device, needed, reading
                ) or self._admit_tight_gpu_locked(
                    engine_id=engine_id,
                    variant_id=variant_id,
                    device=device,
                    needed=needed,
                    reading=reading,
                ):
                    return True
                raise self._gpu_oom_error(
                    engine_id=engine_id,
                    variant_id=variant_id,
                    variant_name=variant_name,
                    needed=needed,
                    reading=reading,
                    device=device,
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise self._gpu_busy_error(
                    busy or loading,
                    engine_id=engine_id,
                    variant_id=variant_id,
                )
            self._condition.wait(timeout=min(remaining, 1.0))
            if _cancel_requested(cancel_event):
                return False
            if time.monotonic() >= deadline:
                busy = self._busy_entries_locked(device)
                loading = [
                    entry
                    for entry in self._device_entries_locked(device)
                    if entry.state == "loading"
                ]
                if busy or loading:
                    raise self._gpu_busy_error(
                        busy or loading,
                        engine_id=engine_id,
                        variant_id=variant_id,
                    )

    def _make_room_cpu_locked(
        self,
        *,
        engine_id: str,
        variant_id: str,
        variant_name: str,
        device: str,
        needed: int,
        rank: int,
        cancel_event: Any,
    ) -> bool:
        """Admit a CPU model without touching GPU arbitration.

        CPU models only compete for RAM. Idle models are evicted first; a short
        wait is allowed only while another CPU model is actively leased and
        letting it go idle would make the new model fit. A shortfall that cannot
        be fixed by releasing a lease is an out-of-memory error, never a busy
        GPU error.
        """
        busy_deadline = time.monotonic() + max(0.0, float(BUSY_WAIT_SECONDS))
        while True:
            if _cancel_requested(cancel_event):
                return False
            self._prune_stale_entries_locked()
            limit_blocked = False
            if self._model_limit_blocked_locked(device, needed):
                if self._evict_idle_locked(device):
                    continue
                limit_blocked = True

            reading = self.snapshot(fresh=True)
            if not limit_blocked and self._fits_locked(device, needed, reading):
                return True

            if self._evict_any_idle_locked(device):
                continue

            if rank <= PRIORITY_RANKS["warmup"]:
                return False

            busy = self._busy_entries_locked(device)
            if not busy:
                if not limit_blocked and self._admit_tight_cpu_locked(
                    engine_id=engine_id,
                    variant_id=variant_id,
                    device=device,
                    needed=needed,
                    reading=reading,
                ):
                    return True
                raise self._cpu_oom_error(
                    engine_id=engine_id,
                    variant_id=variant_id,
                    variant_name=variant_name,
                    needed=needed,
                    reading=reading,
                )

            # Waiting is only worthwhile when letting a busy CPU model finish
            # would let this one fit. Otherwise the shortage is real now.
            if reading.ram_total_bytes > 0 and needed > 0:
                reclaimable = sum(entry.memory_bytes() for entry in busy)
                if reading.ram_free_bytes + reclaimable < needed:
                    raise self._cpu_oom_error(
                        engine_id=engine_id,
                        variant_id=variant_id,
                        variant_name=variant_name,
                        needed=needed,
                        reading=reading,
                    )
            now = time.monotonic()
            if now >= busy_deadline:
                raise self._cpu_oom_error(
                    engine_id=engine_id,
                    variant_id=variant_id,
                    variant_name=variant_name,
                    needed=needed,
                    reading=reading,
                )
            self._condition.wait(timeout=max(0.01, min(busy_deadline - now, 0.2)))

    # -- loading --------------------------------------------------------

    #: Engines whose loaded pipeline/G2P is bound to the load-time language
    #: and therefore must reload when a request arrives in another language.
    #: All other engines are multilingual and accept the language per call.
    _LANGUAGE_BOUND_ENGINES: frozenset[str] = frozenset({"kokoro", "supertonic"})

    @classmethod
    def _engine_needs_language_reload(cls, engine_id: str, engine: Any) -> bool:
        """True only when ``engine_id`` binds its G2P/pipeline to load language."""
        if (engine_id or "").strip().lower() not in cls._LANGUAGE_BOUND_ENGINES:
            return False
        return cls._engine_accepts_language(engine)

    @staticmethod
    def _engine_accepts_language(engine: Any) -> bool:
        """True when the engine's ``ensure_loaded`` takes a ``language``."""
        ensure_loaded = getattr(engine, "ensure_loaded", None)
        if not callable(ensure_loaded):
            return False
        try:
            signature = inspect.signature(ensure_loaded)
        except (TypeError, ValueError):
            return False
        parameters = signature.parameters
        if "language" in parameters:
            return True
        return any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        )

    def _ensure_loaded_engine(
        self,
        engine: Any,
        variant_id: str,
        model_path: Any,
        capability: str,
        language: str,
    ) -> None:
        """Call ``ensure_loaded`` with the language when the engine accepts it."""
        ensure_loaded = getattr(engine, "ensure_loaded", None)
        if not callable(ensure_loaded):
            return
        path = Path(str(model_path)) if model_path else Path("")
        if self._engine_accepts_language(engine):
            ensure_loaded(variant_id, path, capability, language)
        else:
            ensure_loaded(variant_id, path, capability)

    def _ensure_entry_language_unlocked(
        self,
        entry: LoadedModelEntry,
        *,
        model_path: Any,
        capability: str,
        language: str,
    ) -> None:
        """Reload a warm language-bound engine outside ``self._condition``.

        Only Kokoro and Supertonic derive their grapheme-to-phoneme rules from
        the load language; multilingual engines (VoxCPM, Qwen3-TTS, Breeze,
        CosyVoice, etc.) accept language per synthesis call and stay warm.

        Running the reload outside ``self._condition`` prevents a slow reload
        from blocking ``status()`` / ``/api/models/memory`` polls and starving
        browser HTTP connections.
        """
        if not language:
            return
        with self._condition:
            engine = entry.engine
            if engine is None:
                return
            if entry.language == language:
                return
            if not self._engine_needs_language_reload(entry.engine_id, engine):
                entry.language = language
                return
            prev_language = entry.language or "unknown"
            entry.state = "loading"
            entry.loading_since = time.monotonic()
        _log.info(
            "Reloading %s/%s for language %s (was %s)",
            entry.engine_id,
            entry.variant_id,
            language,
            prev_language,
        )
        try:
            self._ensure_loaded_engine(
                engine, entry.variant_id, model_path, capability, language
            )
        except BaseException:
            with self._condition:
                entry.state = "loaded"
                self._condition.notify_all()
            raise
        with self._condition:
            entry.language = language
            entry.state = "loaded"
            entry.load_error = None
            self._condition.notify_all()

    def _load_engine(
        self,
        entry: LoadedModelEntry,
        model_path: Path,
        capability: str,
        language: str,
        progress_cb: Optional[Callable[..., Any]],
        cancel_event: Any,
    ) -> None:
        factory_kwargs: Dict[str, Any] = {
            "device": entry.device,
            "language": language,
        }
        if self._uses_default_engine_factory:
            # Native/in-process engines resolve their weights during creation,
            # so hand the exact requested variant instead of re-resolving the
            # active/default one.
            factory_kwargs["variant_id"] = entry.variant_id
            factory_kwargs["model_path"] = model_path
        engine = self._engine_factory(entry.engine_id, **factory_kwargs)
        entry.engine = engine
        if progress_cb is not None:
            # Optional worker-level progress forwarding.
            setter = getattr(engine, "set_progress_callback", None)
            if callable(setter):
                try:
                    setter(progress_cb)
                except Exception:
                    pass
        self._ensure_loaded_engine(
            engine, entry.variant_id, model_path, capability, language
        )
        entry.language = str(language or "")
        pid = getattr(engine, "pid", 0)
        try:
            entry.worker_pid = int(pid or 0)
        except (TypeError, ValueError):
            entry.worker_pid = 0

    def _refine_measurement(
        self,
        entry: LoadedModelEntry,
        before: MemorySnapshot,
        after: MemorySnapshot,
    ) -> None:
        engine = entry.engine
        stats = getattr(engine, "last_memory_stats", None)
        unified = _is_mps_device(entry.device)
        dedicated_gpu = _is_gpu_device(entry.device) and not unified
        measured = 0
        if isinstance(stats, dict):
            key = "vram_bytes" if dedicated_gpu else "rss_bytes"
            try:
                measured = int(stats.get(key) or 0)
            except (TypeError, ValueError):
                measured = 0
        if measured <= 0:
            if dedicated_gpu:
                delta = int(after.gpu_used_bytes) - int(before.gpu_used_bytes)
            else:
                # CPU workers and unified-memory hosts use system RAM. The
                # live free-RAM delta also captures native child servers that
                # do not self-report RSS.
                delta = int(before.ram_free_bytes) - int(after.ram_free_bytes)
            if delta > 0:
                measured = delta
        if measured > 0:
            entry.measured_bytes = measured
            if dedicated_gpu:
                # Remember the real footprint for this session so repeat loads
                # use the measured size instead of the pre-load estimate.
                self._measured_vram[(entry.engine_id, entry.variant_id)] = int(
                    measured
                )
            else:
                self._measured_ram[(entry.engine_id, entry.variant_id)] = int(
                    measured
                )

    # -- public API -----------------------------------------------------

    def acquire(
        self,
        engine_id: str,
        variant_id: str,
        model_path: Any,
        capability: str,
        device: str,
        *,
        priority: str = "preview",
        language: str = "en-US",
        timeout: float = 30.0,
        progress_cb: Optional[Callable[..., Any]] = None,
        cancel_event: Any = None,
    ):
        """Context manager yielding a loaded engine (or None for warm-up).

        Raises:
            GpuBusyError: a job holds the GPU and this lease may not wait.
            OutOfMemoryError: the weights cannot fit even after eviction.
        """
        return _ResidencyLease(
            self,
            engine_id=engine_id,
            variant_id=variant_id,
            model_path=model_path,
            capability=capability,
            device=device,
            priority=priority,
            language=language,
            timeout=timeout,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
        )

    def _acquire_engine(
        self,
        *,
        engine_id: str,
        variant_id: str,
        model_path: Any,
        capability: str,
        device: str,
        priority: str,
        language: str,
        timeout: float,
        progress_cb: Optional[Callable[..., Any]],
        cancel_event: Any,
    ) -> Optional[LoadedModelEntry]:
        device = (device or "cpu").strip() or "cpu"
        rank = PRIORITY_RANKS.get(priority, PRIORITY_RANKS["preview"])
        key = (engine_id, variant_id, device)

        warm_entry: Optional[LoadedModelEntry] = None
        with self._condition:
            if self._closed:
                raise EngineError("The model residency manager is closed.")
            self._prune_stale_entries_locked()
            existing = self._entries.get(key)
            if existing is not None and existing.state == "loaded" and existing.engine is not None:
                existing.active_leases += 1
                existing.priority = max(existing.priority, rank)
                existing.last_used_at = self._clock()
                warm_entry = existing
        if warm_entry is not None:
            try:
                self._ensure_entry_language_unlocked(
                    warm_entry,
                    model_path=model_path,
                    capability=capability,
                    language=language,
                )
            except BaseException:
                with self._condition:
                    warm_entry.active_leases = max(0, warm_entry.active_leases - 1)
                    self._condition.notify_all()
                raise
            return warm_entry

        variant = get_variant(variant_id) if variant_id else None
        variant_name = variant[1].name if variant is not None else variant_id
        path = Path(str(model_path)) if model_path else Path("")
        estimated = 0
        estimate_source = "unknown"
        if variant is not None:
            plan = estimate_working_set_bytes(variant[1], device, path)
            estimated = int(plan.total_bytes)
            estimate_source = plan.source

        while True:
            waited_entry: Optional[LoadedModelEntry] = None
            with self._condition:
                if self._closed:
                    raise EngineError("The model residency manager is closed.")
                self._prune_stale_entries_locked()
                existing = self._entries.get(key)
                if existing is not None:
                    existing.active_leases += 1
                    existing.priority = max(existing.priority, rank)
                    existing.last_used_at = self._clock()
                    if existing.state == "loaded" and existing.engine is not None:
                        waited_entry = existing
                    else:
                        # Someone else is already loading these weights: wait for it.
                        # A real caller timeout (>= 5 s) is a UI budget, not a load
                        # budget, so it waits the longer loading budget instead.
                        # Wall-clock wait, so time.monotonic() (not self._clock()).
                        requested_timeout = float(timeout)
                        wait_budget = _loading_wait_budget(requested_timeout)
                        deadline = time.monotonic() + max(0.0, wait_budget)
                        stale_wait_until = 0.0
                        try:
                            while existing.state == "loading" and time.monotonic() < deadline:
                                if _cancel_requested(cancel_event):
                                    break
                                if existing.load_error is not None:
                                    break
                                if self._entry_is_stale(existing):
                                    # A dying worker may be unwinding and about to
                                    # publish its real load error on this same entry.
                                    # Give that handler a short grace period to record
                                    # it before pruning the reservation as an orphan.
                                    if stale_wait_until <= 0.0:
                                        stale_wait_until = time.monotonic() + 0.5
                                    if time.monotonic() < stale_wait_until:
                                        self._condition.wait(timeout=0.05)
                                        continue
                                    self._prune_stale_entries_locked()
                                    if (
                                        self._entries.get(key) is existing
                                        and existing.state == "loading"
                                    ):
                                        # Still inside the loader start/unwind
                                        # grace window; keep waiting for its real
                                        # result instead of failing generically.
                                        self._condition.wait(timeout=0.05)
                                        continue
                                    break
                                self._condition.wait(timeout=0.05)
                            if existing.state == "loaded" and existing.engine is not None:
                                waited_entry = existing
                        except BaseException:
                            existing.active_leases = max(0, existing.active_leases - 1)
                            self._condition.notify_all()
                            raise
                    if waited_entry is None:
                        existing.active_leases = max(0, existing.active_leases - 1)
                        self._condition.notify_all()
                        if existing.load_error is not None:
                            # The load failed while we waited: surface the real cause
                            # (OOM, CUDA error, missing weights) to this caller too.
                            raise existing.load_error
                        if priority == "warmup" and existing.state == "loading":
                            # Another caller is already warming these exact weights;
                            # bow out quietly instead of logging a false warning.
                            return None
                        _log.warning(
                            "Model %s/%s on %s did not finish loading (state=%s); try again.",
                            engine_id,
                            variant_id,
                            device,
                            existing.state,
                        )
                        raise EngineError(
                            f"{variant_name or variant_id} did not finish loading. Try again."
                        )
                else:
                    # No existing entry: reserve a new loading slot atomically
                    # while still holding self._condition.
                    measured = (
                        self._measured_vram.get((engine_id, variant_id))
                        if _is_gpu_device(device) and not _is_mps_device(device)
                        else self._measured_ram.get((engine_id, variant_id))
                    )
                    if measured:
                        # A real measurement from an earlier successful load is
                        # more accurate than the weight-size estimate.
                        estimated = int(measured)
                        estimate_source = "measured"
                    ready = self._make_room_locked(
                        engine_id=engine_id,
                        variant_id=variant_id,
                        variant_name=variant_name,
                        device=device,
                        needed=estimated,
                        priority=priority,
                        timeout=timeout,
                        cancel_event=cancel_event,
                        keep_key=key,
                    )
                    if not ready:
                        # Warm-up on a tight device: never wait, never raise.
                        return None
                    entry = LoadedModelEntry(
                        key=key,
                        engine_id=engine_id,
                        variant_id=variant_id,
                        variant_name=variant_name,
                        device=device,
                        estimated_bytes=estimated,
                        estimate_source=estimate_source,
                        loaded_at=self._clock(),
                        last_used_at=self._clock(),
                        active_leases=1,
                        priority=rank,
                        state="loading",
                        loading_since=time.monotonic(),
                    )
                    self._entries[key] = entry
                    try:
                        before = self.snapshot(fresh=True)
                    except BaseException:
                        self._dispose_entry_locked(entry)
                        self._condition.notify_all()
                        raise
                    break
            if waited_entry is not None:
                try:
                    self._ensure_entry_language_unlocked(
                        waited_entry,
                        model_path=model_path,
                        capability=capability,
                        language=language,
                    )
                except BaseException:
                    with self._condition:
                        waited_entry.active_leases = max(0, waited_entry.active_leases - 1)
                        self._condition.notify_all()
                    raise
                return waited_entry

        try:
            try:
                self._load_engine(
                    entry, path, capability, language, progress_cb, cancel_event
                )
            except Exception as exc:
                if is_oom_error(exc):
                    with self._condition:
                        self._evict_all_idle_except_locked(key)
                        self._flush_cuda_locked()
                        self._invalidate_snapshot()
                        # The failed worker still owns its (partial) VRAM. Stop
                        # it BEFORE the retry allocates again, otherwise two
                        # workers hold memory at once on a tight GPU.
                        failed_engine = entry.engine
                        entry.engine = None
                    self._dispose_engine(failed_engine)
                    try:
                        self._load_engine(
                            entry, path, capability, language, progress_cb, cancel_event
                        )
                    except Exception as retry_exc:
                        if is_oom_error(retry_exc):
                            raise OutOfMemoryError(
                                f"Not enough GPU memory for {variant_name or variant_id}. "
                                "Unload other models or switch to a smaller variant / CPU.",
                                engine_id=engine_id,
                                variant_id=variant_id,
                                gpu_error=str(retry_exc),
                            ) from retry_exc
                        raise
                else:
                    raise

            after = self.snapshot(fresh=True)
            with self._condition:
                self._refine_measurement(entry, before, after)
                entry.state = "loaded"
                entry.loading_since = 0.0
                entry.loaded_at = self._clock()
                entry.last_used_at = self._clock()
                self._condition.notify_all()
            return entry
        except BaseException as exc:
            # A failed load or a broken measurement must never leave a ghost
            # "loading" reservation holding leases or memory estimates.
            _log.warning(
                "Model %s/%s on %s failed to load: %s: %s",
                engine_id,
                variant_id,
                device,
                type(exc).__name__,
                exc,
            )
            with self._condition:
                # Record the real failure first: callers waiting on this entry
                # must raise the true cause, not "did not finish loading".
                entry.load_error = exc
                current = self._entries.get(key)
                if current is entry:
                    self._dispose_entry_locked(entry)
                else:
                    entry.active_leases = 0
                self._condition.notify_all()
            raise

    def _release(self, entry: LoadedModelEntry) -> None:
        with self._condition:
            current = self._entries.get(entry.key)
            if current is entry:
                current.active_leases = max(0, current.active_leases - 1)
                current.last_used_at = self._clock()
            else:
                entry.active_leases = max(0, entry.active_leases - 1)
            self._condition.notify_all()

    def reap_idle(self) -> int:
        """Unload models idle for longer than ``model_idle_unload_minutes``."""
        minutes = self._idle_minutes()
        if minutes <= 0:
            return 0
        cutoff = self._clock() - (minutes * 60.0)
        removed = 0
        with self._condition:
            for entry in list(self._entries.values()):
                if entry.active_leases > 0:
                    continue
                if entry.last_used_at > cutoff:
                    continue
                _log.info(
                    "Unloading idle model %s/%s after %.0f minutes",
                    entry.engine_id,
                    entry.variant_id,
                    minutes,
                )
                self._dispose_entry_locked(entry)
                removed += 1
            if removed:
                self._invalidate_snapshot()
                self._condition.notify_all()
        return removed

    def unload(
        self,
        engine_id: Optional[str] = None,
        variant_id: Optional[str] = None,
        *,
        force: bool = False,
    ) -> int:
        """Unload models matching the filters.

        By default only idle models are unloaded (never a model with an active
        lease). ``force=True`` also takes entries that are still leased or
        loading, cancels their in-flight worker request and disposes the
        engine, which terminates the worker subprocess and frees its VRAM
        immediately. That is the only way to release memory held by a wedged
        or timed-out worker.
        """
        removed = 0
        with self._condition:
            for entry in list(self._entries.values()):
                if not force:
                    if entry.active_leases > 0:
                        continue
                if engine_id and entry.engine_id != engine_id:
                    continue
                if variant_id and entry.variant_id != variant_id:
                    continue
                if force:
                    _log.info(
                        "Force-unloading %s/%s on %s (leases=%d, state=%s)",
                        entry.engine_id,
                        entry.variant_id,
                        entry.device,
                        entry.active_leases,
                        entry.state,
                    )
                    cancel = getattr(entry.engine, "cancel_active", None)
                    if callable(cancel):
                        try:
                            cancel()
                        except Exception:
                            pass
                self._dispose_entry_locked(entry, soft_unload=not force)
                removed += 1
            if removed:
                self._invalidate_snapshot()
                self._condition.notify_all()
        return removed

    def unload_all(self, *, force: bool = False) -> int:
        """Unload every model. Models in use are left untouched unless forced."""
        return self.unload(force=force)

    def status(self) -> Dict[str, Any]:
        """Return a memory and loaded-model snapshot for the Models page."""
        reading = self.snapshot()
        with self._lock:
            self._prune_stale_entries_locked()
            entries = list(self._entries.values())
            loaded = [entry.to_dict() for entry in entries]
            holders = [
                entry.to_dict()
                for entry in entries
                if _is_gpu_device(entry.device)
                and (entry.active_leases > 0 or entry.state == "loading")
            ]
            used_by_abogen = sum(
                entry.memory_bytes()
                for entry in entries
                if _is_gpu_device(entry.device)
            )
        if reading.gpu_available and reading.gpu_total_bytes > 0:
            # Estimates can be conservative or a model can fail allocation
            # after its reservation is created. Never show Abogen using more
            # GPU memory than the device is actually using.
            live_used = max(
                0, int(reading.gpu_total_bytes) - int(reading.gpu_free_bytes)
            )
            used_by_abogen = min(max(0, used_by_abogen), live_used)
        return {
            "gpu_available": bool(reading.gpu_available),
            "gpu_name": reading.gpu_name,
            "gpu_total_bytes": int(reading.gpu_total_bytes),
            "gpu_used_bytes": int(reading.gpu_used_bytes),
            "gpu_used_by_abogen_bytes": int(used_by_abogen),
            "gpu_free_bytes": int(reading.gpu_free_bytes),
            "ram_total_bytes": int(reading.ram_total_bytes),
            "ram_used_bytes": int(reading.ram_used_bytes),
            "ram_free_bytes": int(reading.ram_free_bytes),
            "loaded_models": loaded,
            "gpu_holders": holders,
        }

    # -- lifecycle ------------------------------------------------------

    def _start_reaper(self) -> None:
        thread = threading.Thread(
            target=self._reaper_loop,
            name="abogen-residency-reaper",
            daemon=True,
        )
        self._reaper = thread
        thread.start()

    def _reaper_loop(self) -> None:
        while not self._reaper_stop.wait(self._reaper_interval):
            try:
                self.reap_idle()
            except Exception:
                _log.debug("Idle model reaper failed", exc_info=True)

    def close(self) -> None:
        """Stop the reaper and release every model, including leased ones."""
        self._closed = True
        self._reaper_stop.set()
        self.unload_all(force=True)
        with self._condition:
            self._condition.notify_all()


class _ResidencyLease:
    """Context manager returned by :meth:`ModelResidencyManager.acquire`."""

    def __init__(
        self,
        manager: ModelResidencyManager,
        *,
        engine_id: str,
        variant_id: str,
        model_path: Any,
        capability: str,
        device: str,
        priority: str,
        language: str,
        timeout: float,
        progress_cb: Optional[Callable[..., Any]],
        cancel_event: Any,
    ) -> None:
        self._manager = manager
        self._engine_id = engine_id
        self._variant_id = variant_id
        self._model_path = model_path
        self._capability = capability
        self._device = device
        self._priority = priority
        self._language = language
        self._timeout = timeout
        self._progress_cb = progress_cb
        self._cancel_event = cancel_event
        self._entry: Optional[LoadedModelEntry] = None
        self._engine: Any = None

    def __enter__(self) -> Any:
        entry = self._manager._acquire_engine(
            engine_id=self._engine_id,
            variant_id=self._variant_id,
            model_path=self._model_path,
            capability=self._capability,
            device=self._device,
            priority=self._priority,
            language=self._language,
            timeout=self._timeout,
            progress_cb=self._progress_cb,
            cancel_event=self._cancel_event,
        )
        self._entry = entry
        self._engine = entry.engine if entry is not None else None
        return self._engine

    def __exit__(self, exc_type, exc, tb) -> bool:
        entry = self._entry
        self._entry = None
        self._engine = None
        try:
            if exc is not None and is_oom_error(exc):
                variant_name = (
                    entry.variant_name if entry is not None else self._variant_id
                )
                try:
                    with self._manager._condition:
                        self._manager._evict_all_idle_except_locked(
                            entry.key if entry is not None else ("", "", "")
                        )
                        if entry is not None:
                            current = self._manager._entries.get(entry.key)
                            if current is entry and entry.active_leases <= 1:
                                # A request that failed to allocate (for example
                                # a native server's step graph) may leave a
                                # partially allocated server behind. Dispose it
                                # so the retry starts from clean memory.
                                self._manager._dispose_entry_locked(
                                    entry, soft_unload=False
                                )
                        self._manager._flush_cuda_locked()
                        self._manager._invalidate_snapshot()
                except Exception:
                    pass
                raise OutOfMemoryError(
                    f"Not enough GPU memory for {variant_name or self._variant_id}. "
                    "Unload other models or switch to a smaller variant / CPU.",
                    engine_id=self._engine_id,
                    variant_id=self._variant_id,
                    gpu_error=str(exc),
                ) from exc
            return False
        finally:
            # Whatever happened, the lease must be returned so a failed request
            # can never keep a warm model marked as busy.
            if entry is not None:
                try:
                    self._manager._release(entry)
                except Exception:
                    _log.warning("Failed to release a residency lease", exc_info=True)


_default_manager: Optional[ModelResidencyManager] = None
_default_lock = threading.Lock()


def get_residency_manager() -> ModelResidencyManager:
    """Return the process-wide residency manager, creating it on first use."""
    global _default_manager
    with _default_lock:
        if _default_manager is None:
            _default_manager = ModelResidencyManager()
        return _default_manager


def reset_residency_manager() -> None:
    """Drop the process-wide manager (tests and full shutdown)."""
    global _default_manager
    with _default_lock:
        manager = _default_manager
        _default_manager = None
    if manager is not None:
        try:
            manager.close()
        except Exception:
            pass


__all__ = [
    "GPU_SAFETY_MARGIN_BYTES",
    "LoadedModelEntry",
    "MemorySnapshot",
    "ModelResidencyManager",
    "PRIORITY_RANKS",
    "get_residency_manager",
    "memory_probe",
    "reset_residency_manager",
]
