"""Shared hardware, GPU, RAM, Vulkan, ROCm and AVX-512 probing helpers.

Centralizes system probes that were previously duplicated between
``audiocpp_manager.py``, ``residency.py``, ``memory_budget.py`` and
``native_runtime.py``. Static hardware detection is cached for 60 seconds and
dynamic memory snapshots for 5 seconds, both under thread-safe locks.
"""

from __future__ import annotations

import ctypes.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from abogen.domain.path_utils import disk_free_bytes

_MIB = 1024 * 1024

SOFTWARE_VULKAN_MARKERS: Tuple[str, ...] = ("llvmpipe", "lavapipe", "swiftshader")

_HARDWARE_CACHE_LOCK = threading.RLock()
_HARDWARE_CACHE: Optional[Tuple[Tuple[Any, ...], float, "HardwareReport"]] = None
_HARDWARE_CACHE_TTL_SECONDS = 60.0

_GPU_MEM_LOCK = threading.RLock()
_GPU_MEM_CACHE: Optional[Tuple[float, Tuple[bool, str, int, int, int]]] = None
_GPU_MEM_CACHE_TTL_SECONDS = 5.0

_ROCM_TOTAL_RE = re.compile(r"VRAM Total Memory \(B\)\s*[:|]?\s*(\d+)", re.IGNORECASE)
_ROCM_USED_RE = re.compile(
    r"VRAM Total Used Memory \(B\)\s*[:|]?\s*(\d+)", re.IGNORECASE
)
_XPU_TOTAL_RE = re.compile(
    r"GPU Memory Total\s*\(MiB\)\s*[|:]?\s*([\d.]+)", re.IGNORECASE
)
_XPU_USED_RE = re.compile(
    r"GPU Memory Used\s*\(MiB\)\s*[|:]?\s*([\d.]+)", re.IGNORECASE
)


@dataclass(frozen=True)
class HardwareReport:
    """Detected hardware relevant to audio.cpp backend selection."""

    system: str
    machine: str
    cpu_count: int
    ram_gb: float
    disk_free_bytes: int
    cuda_available: bool = False
    cuda_device_name: str = ""
    cuda_driver_version: str = ""
    cuda_vram_gb: float = 0.0
    cuda_compute_capability: str = ""
    apple_silicon: bool = False
    rocm_available: bool = False
    rocm_device_name: str = ""
    xpu_available: bool = False
    xpu_device_name: str = ""
    vulkan_available: bool = False
    avx512_supported: bool = False
    rocm_runtime_available: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "system": self.system,
            "machine": self.machine,
            "cpu_count": self.cpu_count,
            "ram_gb": self.ram_gb,
            "disk_free_bytes": self.disk_free_bytes,
            "cuda_available": self.cuda_available,
            "cuda_device_name": self.cuda_device_name,
            "cuda_driver_version": self.cuda_driver_version,
            "cuda_vram_gb": self.cuda_vram_gb,
            "cuda_compute_capability": self.cuda_compute_capability,
            "apple_silicon": self.apple_silicon,
            "rocm_available": self.rocm_available,
            "rocm_device_name": self.rocm_device_name,
            "rocm_runtime_available": self.rocm_runtime_available,
            "xpu_available": self.xpu_available,
            "xpu_device_name": self.xpu_device_name,
            "vulkan_available": self.vulkan_available,
            "avx512_supported": self.avx512_supported,
        }


def is_gpu_device(device: str) -> bool:
    """True when ``device`` refers to a GPU / unified-memory accelerator."""
    return str(device or "").strip().lower().startswith(
        ("cuda", "gpu", "mps", "xpu")
    )


def is_mps_device(device: str) -> bool:
    """True for Apple Silicon Metal, which shares system RAM as its VRAM."""
    return str(device or "").strip().lower().startswith("mps")


def device_family(device: str) -> str:
    target = (device or "cpu").strip().lower()
    if target.startswith("cuda"):
        return "cuda"
    if target.startswith(("gpu", "xpu", "mps")):
        return "gpu"
    return "cpu"


def _visible_cuda_index() -> Optional[str]:
    raw = (os.environ.get("CUDA_VISIBLE_DEVICES") or "").strip()
    if not raw:
        return None
    first = raw.split(",", 1)[0].strip()
    return first if first.isdigit() else None


def _coerce_bytes(value: Any) -> int:
    try:
        return max(0, int(float(str(value).strip())))
    except (TypeError, ValueError):
        return 0


def _run_query(cmd: List[str], *, timeout: float = 5.0) -> str:
    """Run a hardware probe command and return stdout (empty on failure)."""
    try:
        completed = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except Exception:
        return ""
    if completed.returncode != 0:
        return ""
    return completed.stdout or ""


def _read_nvidia_info(
    nvidia_smi: Optional[str] = None,
) -> Tuple[bool, str, int, int, int, str, str]:
    """Query NVIDIA GPU specs and memory in a single ``nvidia-smi`` call.

    Returns ``(available, name, total_bytes, free_bytes, used_bytes,
    driver_version, compute_capability)``.
    """
    exe = nvidia_smi or shutil.which("nvidia-smi")
    if not exe:
        return False, "", 0, 0, 0, "", ""
    cmd = [
        exe,
        "--query-gpu=name,memory.total,memory.free,memory.used,driver_version,compute_cap",
        "--format=csv,noheader,nounits",
    ]
    index = _visible_cuda_index()
    if index is not None:
        cmd[1:1] = ["-i", index]
    output = _run_query(cmd, timeout=8.0)
    if not output.strip():
        return False, "", 0, 0, 0, "", ""
    parts = [part.strip() for part in output.strip().splitlines()[0].split(",")]
    if len(parts) < 4:
        return False, "", 0, 0, 0, "", ""
    name = parts[0]
    try:
        total = int(float(parts[1]) * _MIB)
        free = int(float(parts[2]) * _MIB)
        used = int(float(parts[3]) * _MIB)
    except (TypeError, ValueError):
        return False, "", 0, 0, 0, "", ""
    driver = parts[4] if len(parts) >= 5 else ""
    raw_cap = parts[5] if len(parts) >= 6 else ""
    compute_cap = raw_cap if re.fullmatch(r"\d+\.\d+", raw_cap) else ""
    return True, name, total, free, used, driver, compute_cap


def _read_nvidia_gpu() -> Tuple[bool, str, int, int, int]:
    available, name, total, free, used, _driver, _cap = _read_nvidia_info()
    return available, name, total, free, used


def _rocm_device_name() -> str:
    rocm_smi = shutil.which("rocm-smi")
    if not rocm_smi:
        return ""
    output = _run_query([rocm_smi, "--showproductname"], timeout=8.0)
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


def _parse_rocm_text(output: str) -> Optional[Tuple[int, int, int]]:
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
    if shutil.which("rocm-smi") is None:
        return False, "", 0, 0, 0
    parsed = _parse_rocm_json(
        _run_query(["rocm-smi", "--showmeminfo", "vram", "--json"], timeout=3.0)
    )
    if parsed is None:
        parsed = _parse_rocm_text(
            _run_query(["rocm-smi", "--showmeminfo", "vram"], timeout=3.0)
        )
    if parsed is None:
        return False, "", 0, 0, 0
    total, free, used = parsed
    return True, _rocm_device_name() or "AMD GPU", total, free, used


def _read_xpu_gpu() -> Tuple[bool, str, int, int, int]:
    if shutil.which("xpu-smi") is None:
        return False, "", 0, 0, 0
    output = _run_query(["xpu-smi", "stats", "-d", "0"], timeout=3.0)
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


def read_gpu_memory(*, use_cache: bool = True) -> Tuple[bool, str, int, int, int]:
    """Read primary GPU memory ``(available, name, total, free, used)``."""
    now = time.monotonic()
    if use_cache:
        with _GPU_MEM_LOCK:
            if _GPU_MEM_CACHE is not None and (now - _GPU_MEM_CACHE[0]) < _GPU_MEM_CACHE_TTL_SECONDS:
                return _GPU_MEM_CACHE[1]
    result: Tuple[bool, str, int, int, int] = (False, "", 0, 0, 0)
    for reader in (_read_nvidia_gpu, _read_rocm_gpu, _read_xpu_gpu):
        reading = reader()
        if reading[0]:
            result = reading
            break
    with _GPU_MEM_LOCK:
        globals()["_GPU_MEM_CACHE"] = (time.monotonic(), result)
    return result


def read_ram() -> Tuple[int, int, int]:
    """Return ``(total_bytes, available_bytes, used_bytes)`` for system memory."""
    try:
        import psutil  # type: ignore[import-not-found]

        memory = psutil.virtual_memory()
        total = int(memory.total)
        available = int(getattr(memory, "available", memory.free))
        return total, available, max(0, total - available)
    except Exception:
        pass
    try:
        values: Dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="ascii") as handle:
            for line in handle:
                key, _, rest = line.partition(":")
                value = rest.strip().split(" ")[0] if rest.strip() else "0"
                try:
                    values[key.strip()] = int(value)
                except ValueError:
                    continue
        total = int(values.get("MemTotal", 0)) * 1024
        available = int(values.get("MemAvailable", values.get("MemFree", 0))) * 1024
        if total > 0:
            return total, available, max(0, total - available)
    except Exception:
        pass
    try:
        pages = int(os.sysconf("SC_PHYS_PAGES"))
        page_size = int(os.sysconf("SC_PAGE_SIZE"))
        total = pages * page_size
        return total, 0, 0
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes

            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MemoryStatusEx()
            status.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                total = int(status.ullTotalPhys)
                avail = int(status.ullAvailPhys)
                return total, avail, max(0, total - avail)
        except Exception:
            pass
    return 0, 0, 0


def detect_ram_gb() -> float:
    total, _avail, _used = read_ram()
    if total > 0:
        return round(total / float(1024**3), 1)
    return 0.0


def detect_avx512_supported() -> bool:
    """Return True only when the CPU exposes the full AVX-512 baseline."""
    required = {"avx512f", "avx512bw", "avx512vl", "avx512dq"}
    if sys.platform.startswith("linux"):
        try:
            text = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return False
        for line in text.splitlines():
            key, separator, value = line.partition(":")
            if separator and key.strip().lower() in {"flags", "features"}:
                flags = {item.lower() for item in value.split()}
                return required.issubset(flags)
        return False
    if sys.platform == "darwin":
        output = _run_query(["sysctl", "-n", "machdep.cpu.leaf7_features"], timeout=5.0)
        if output:
            flags = {item.lower() for item in output.replace(",", " ").split()}
            return required.issubset(flags)
        return False
    if os.name == "nt":
        try:
            import ctypes

            return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(41))
        except Exception:
            return False
    return False


def _shared_lib_dirs() -> List[Path]:
    dirs: List[Path] = []
    for item in (os.environ.get("LD_LIBRARY_PATH") or "").split(os.pathsep):
        if item.strip():
            dirs.append(Path(item.strip()))
    dirs.extend(
        [
            Path("/opt/rocm/lib"),
            Path("/opt/rocm/lib64"),
            Path("/usr/lib/x86_64-linux-gnu"),
            Path("/usr/lib/aarch64-linux-gnu"),
            Path("/usr/lib64"),
            Path("/usr/lib"),
            Path("/usr/local/lib"),
        ]
    )
    return dirs


def probe_rocm_runtime() -> bool:
    """Return True when the ROCm HIP runtime is loadable on this host."""
    if sys.platform != "linux":
        return False
    # Check standard directories first to avoid spawning ldconfig/gcc via find_library.
    seen: set[str] = set()
    for directory in _shared_lib_dirs():
        key = str(directory)
        if key in seen or not directory.is_dir():
            continue
        seen.add(key)
        try:
            for entry in directory.iterdir():
                if entry.name.startswith(("libamdhip64.so", "libhiprtc.so")):
                    return True
        except OSError:
            continue
    try:
        return bool(ctypes.util.find_library("amdhip64"))
    except Exception:
        return False


def vulkan_loader_available() -> bool:
    candidates: List[Path] = []
    if sys.platform.startswith("linux"):
        candidates.extend(
            [
                Path("/usr/lib/x86_64-linux-gnu/libvulkan.so.1"),
                Path("/usr/lib/aarch64-linux-gnu/libvulkan.so.1"),
                Path("/usr/lib64/libvulkan.so.1"),
                Path("/usr/lib/libvulkan.so.1"),
                Path("/usr/local/lib/libvulkan.so.1"),
            ]
        )
    elif sys.platform == "darwin":
        candidates.extend(
            [
                Path("/usr/local/lib/libvulkan.dylib"),
                Path("/opt/homebrew/lib/libvulkan.dylib"),
            ]
        )
    elif os.name == "nt":
        for root in (os.environ.get("SystemRoot", ""), os.environ.get("WINDIR", "")):
            if root:
                candidates.append(Path(root) / "System32" / "vulkan-1.dll")
        for item in (os.environ.get("PATH") or "").split(os.pathsep):
            if item.strip():
                candidates.append(Path(item.strip()) / "vulkan-1.dll")
    if any(candidate.is_file() for candidate in candidates):
        return True
    try:
        return bool(ctypes.util.find_library("vulkan"))
    except Exception:
        return False


def probe_vulkan(*, any_gpu: bool) -> bool:
    vulkaninfo = shutil.which("vulkaninfo")
    if vulkaninfo:
        try:
            proc = subprocess.run(
                [vulkaninfo, "--summary"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            output = ((proc.stdout or "") + (proc.stderr or "")).strip()
            if proc.returncode == 0 and output:
                names = re.findall(r"deviceName\s*=\s*([^\r\n]+)", output, re.IGNORECASE)
                if names:
                    return any(
                        not any(marker in name.lower() for marker in SOFTWARE_VULKAN_MARKERS)
                        for name in names
                    )
                lowered = output.lower()
                return not any(marker in lowered for marker in SOFTWARE_VULKAN_MARKERS)
        except (OSError, subprocess.TimeoutExpired):
            pass
        return False
    return bool(any_gpu and vulkan_loader_available())


def _probe_hardware_base() -> HardwareReport:
    system = sys.platform
    machine = platform.machine().lower()
    cpu_count = max(1, int(os.cpu_count() or 1))
    ram_gb = detect_ram_gb()

    cuda_available, cuda_name, _total, _free, _used, driver, compute_cap = (
        _read_nvidia_info()
    )
    vram = round(_total / float(1024**3), 1) if cuda_available and _total > 0 else 0.0

    apple = system == "darwin" and machine in {"arm64", "aarch64"}
    rocm = False
    rocm_name = ""
    if system == "linux":
        rocm = shutil.which("rocm-smi") is not None or Path("/opt/rocm").is_dir()
        if rocm:
            rocm_name = _rocm_device_name()
    xpu_available = False
    xpu_name = ""
    xpu_smi = shutil.which("xpu-smi")
    if xpu_smi:
        output = _run_query([xpu_smi, "discovery"], timeout=8.0)
        if output.strip():
            xpu_available = True
            xpu_name = "Intel XPU"
    vulkan = probe_vulkan(any_gpu=cuda_available or rocm or xpu_available)
    avx512 = detect_avx512_supported()
    rocm_runtime = probe_rocm_runtime() if system == "linux" else False
    return HardwareReport(
        system=system,
        machine=machine,
        cpu_count=cpu_count,
        ram_gb=ram_gb,
        disk_free_bytes=0,
        cuda_available=cuda_available,
        cuda_device_name=cuda_name,
        cuda_driver_version=driver,
        cuda_vram_gb=vram,
        cuda_compute_capability=compute_cap,
        apple_silicon=apple,
        rocm_available=rocm,
        rocm_device_name=rocm_name,
        xpu_available=xpu_available,
        xpu_device_name=xpu_name,
        vulkan_available=vulkan,
        avx512_supported=avx512,
        rocm_runtime_available=rocm_runtime,
    )


def invalidate_hardware_cache() -> None:
    """Clear both static hardware and dynamic GPU memory caches."""
    global _HARDWARE_CACHE, _GPU_MEM_CACHE
    with _HARDWARE_CACHE_LOCK:
        _HARDWARE_CACHE = None
    with _GPU_MEM_LOCK:
        _GPU_MEM_CACHE = None


def invalidate_gpu_memory_cache() -> None:
    """Clear only the short-TTL GPU memory snapshot cache (e.g. after load/unload)."""
    global _GPU_MEM_CACHE
    with _GPU_MEM_LOCK:
        _GPU_MEM_CACHE = None


def _cache_signature() -> Tuple[Any, ...]:
    return (
        os.environ.get("CUDA_VISIBLE_DEVICES", ""),
        os.environ.get("LD_LIBRARY_PATH", ""),
        os.environ.get("PATH", ""),
    )


def detect_hardware(
    *,
    disk_probe: Optional[Path] = None,
    refresh: bool = False,
) -> HardwareReport:
    """Detect static host hardware with a 60s TTL cache plus live disk free bytes."""
    global _HARDWARE_CACHE
    sig = _cache_signature()
    now = time.monotonic()
    base: Optional[HardwareReport] = None
    if not refresh:
        with _HARDWARE_CACHE_LOCK:
            if (
                _HARDWARE_CACHE is not None
                and _HARDWARE_CACHE[0] == sig
                and (now - _HARDWARE_CACHE[1]) < _HARDWARE_CACHE_TTL_SECONDS
            ):
                base = _HARDWARE_CACHE[2]
    if base is None:
        base = _probe_hardware_base()
        with _HARDWARE_CACHE_LOCK:
            _HARDWARE_CACHE = (sig, time.monotonic(), base)
    free = disk_free_bytes(disk_probe) if disk_probe is not None else 0
    return replace(base, disk_free_bytes=free)


__all__ = [
    "HardwareReport",
    "SOFTWARE_VULKAN_MARKERS",
    "detect_avx512_supported",
    "detect_hardware",
    "detect_ram_gb",
    "device_family",
    "invalidate_gpu_memory_cache",
    "invalidate_hardware_cache",
    "is_gpu_device",
    "is_mps_device",
    "probe_rocm_runtime",
    "probe_vulkan",
    "read_gpu_memory",
    "read_ram",
    "vulkan_loader_available",
]
