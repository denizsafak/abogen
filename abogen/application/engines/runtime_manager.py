"""Isolated per-engine Python runtimes.

Each engine gets its own virtual environment, its own Python version and its
own pinned dependency set. The main app never imports engine packages. A
runtime is built in a temporary directory, self-tested, and only then moved to
its final location, so a failed install never leaves a half-usable runtime.

``uv`` is preferred because it can download the exact Python version an engine
requires (for example IndexTTS needs Python 3.10 or 3.11). A standard ``venv``
is used as a fallback when the running interpreter already matches.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from abogen.domain.engine_manifest import EngineManifest, RuntimeManifest, get_engine
from abogen.domain.path_utils import normalize_path_key, same_path
from abogen.domain.model_paths import (
    format_size_bytes,
    load_configured_model_folders,
    resolve_active_model_folder,
    resolve_hf_home,
    resolve_hf_hub_cache,
    resolve_runtimes_dir,
    resolve_settings_dir,
)
from abogen.application.engines import native_runtime
from abogen.application.engines.native_runtime import AudioCppInstallCancelled
from abogen.infrastructure.json_store import write_json


def current_platform_slug() -> Optional[str]:
    """Return the native runtime platform slug (module seam for tests)."""
    return native_runtime.current_platform_slug()


def find_installed_audiocpp_binary(runtime_root: Path) -> Optional[Path]:
    return native_runtime.find_installed_audiocpp_binary(runtime_root)


def install_audiocpp_runtime(
    target_root: Path,
    *,
    temp_root: Path,
    progress: Optional[Callable[[float, str], None]] = None,
    cancel_event: Any = None,
    log_handle: Any = None,
) -> Path:
    return native_runtime.install_audiocpp_runtime(
        target_root,
        temp_root=temp_root,
        progress=progress,
        cancel_event=cancel_event,
        log_handle=log_handle,
    )


def probe_audiocpp_devices(server_bin: Path) -> List[Dict[str, Any]]:
    return native_runtime.probe_audiocpp_devices(server_bin)


def select_audiocpp_device(
    devices: List[Dict[str, Any]], *, prefer_gpu: bool = True
) -> Tuple[str, int, str]:
    return native_runtime.select_audiocpp_device(devices, prefer_gpu=prefer_gpu)


RUNTIME_STATE_NOT_INSTALLED = "not_installed"
RUNTIME_STATE_INSTALLING = "installing"
RUNTIME_STATE_INSTALLED = "installed"
RUNTIME_STATE_BROKEN = "broken"

_REPO_ROOT = Path(__file__).resolve().parents[3]
_log = logging.getLogger("abogen.runtime")

# Legacy source builds (for example openai-whisper 20231117) import
# ``pkg_resources`` at build time. Setuptools removed it from recent
# releases, so pin a build-compatible setuptools in isolated build
# environments instead of failing after a long dependency install.
_BUILD_CONSTRAINTS = "setuptools<81\nwheel\n"


def _same_runtime_path(first: Path, second: Path) -> bool:
    return same_path(first, second)


class RuntimeInstallCancelled(RuntimeError):
    """Raised when the user cancels a runtime install."""


@dataclass(frozen=True)
class HardwareReport:
    """Detected hardware relevant to engine compatibility."""

    system: str
    machine: str
    python_version: str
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
    uv_available: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CompatibilityReport:
    """Result of checking an engine runtime against the current machine."""

    engine_id: str
    compatible: bool
    reasons: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    hardware: Dict[str, Any] = field(default_factory=dict)
    preferred_torch_index: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "engine_id": self.engine_id,
            "compatible": self.compatible,
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
            "hardware": dict(self.hardware),
            "preferred_torch_index": self.preferred_torch_index,
        }


@dataclass(frozen=True)
class RuntimeStatus:
    """Derived runtime state for one engine."""

    engine_id: str
    state: str
    installed: bool
    python_path: str = ""
    binary_path: str = ""
    source_dir: str = ""
    version: str = ""
    python_version: str = ""
    log_path: str = ""
    self_test: Dict[str, Any] = field(default_factory=dict)
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "engine_id": self.engine_id,
            "state": self.state,
            "installed": self.installed,
            "python_path": self.python_path,
            "binary_path": self.binary_path,
            "source_dir": self.source_dir,
            "version": self.version,
            "python_version": self.python_version,
            "log_path": self.log_path,
            "self_test": dict(self.self_test),
            "reason": self.reason,
        }


def _probe_disk_free(path: Path) -> int:
    """Return live free bytes for ``path``, walking up to an existing parent."""
    probe = Path(path).expanduser()
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        return int(shutil.disk_usage(probe).free)
    except OSError:
        return 0


def _ram_from_psutil() -> int:
    """Total physical memory from psutil, or 0 when it is unavailable."""
    try:
        import psutil  # type: ignore[import-not-found]

        return int(psutil.virtual_memory().total or 0)
    except Exception:
        return 0


def _ram_from_windows_api() -> int:
    """Total physical memory through the Windows API, or 0 off Windows.

    ``os.sysconf`` does not exist on Windows, which used to make every Windows
    machine report ``0 GB`` RAM. ``GlobalMemoryStatusEx`` is the documented
    replacement and works on every supported Windows version.
    """
    try:
        import ctypes
    except Exception:
        return 0
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return 0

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

    try:
        status = _MemoryStatusEx()
        status.dwLength = ctypes.sizeof(_MemoryStatusEx)
        if not windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return 0
        return int(status.ullTotalPhys or 0)
    except Exception:
        return 0


def _ram_from_sysconf() -> int:
    """Total physical memory from ``os.sysconf`` on Unix-like systems."""
    try:
        pages = int(os.sysconf("SC_PHYS_PAGES"))
        page_size = int(os.sysconf("SC_PAGE_SIZE"))
    except (AttributeError, ValueError, OSError):
        return 0
    return max(0, pages * page_size)


def _detect_ram_gb() -> float:
    """Detect total system RAM in GB, never trusting a single platform API.

    psutil is the most portable source; the Windows API covers machines where
    psutil is missing, and ``os.sysconf`` is the Unix fallback.
    """
    for reader in (_ram_from_psutil, _ram_from_windows_api, _ram_from_sysconf):
        try:
            total = int(reader() or 0)
        except Exception:
            total = 0
        if total > 0:
            return round(float(total) / (1024**3), 1)
    return 0.0


_XPU_NAME_RE = re.compile(r"Device Name\s*[|:]\s*([^|\n]+)", re.IGNORECASE)


def _parse_xpu_smi_name(output: str) -> str:
    """Return the first device name in ``xpu-smi`` output (best effort)."""
    match = _XPU_NAME_RE.search(output or "")
    if match is None:
        return ""
    return match.group(1).strip()


def _intel_xpu_from_drm() -> Tuple[bool, str]:
    """Detect an Intel XPU through Linux DRM nodes.

    A vendor id of ``0x8086`` alone is not enough: an Intel iGPU that only
    drives the display has no compute render node. XPU support needs a render
    node, which is what the Intel compute stack exposes.
    """
    base = Path("/sys/class/drm")
    intel = False
    try:
        vendor_files = list(base.glob("card*/device/vendor"))
    except OSError:
        return False, ""
    for vendor in vendor_files:
        try:
            value = vendor.read_text(encoding="ascii", errors="replace").strip().lower()
        except OSError:
            continue
        if value in {"0x8086", "8086"}:
            intel = True
            break
    if not intel:
        return False, ""
    try:
        render_nodes = list(base.glob("renderD*")) + list(
            base.glob("card*/device/drm/renderD*")
        )
    except OSError:
        render_nodes = []
    if not render_nodes:
        return False, ""
    return True, "Intel Graphics"


def _probe_xpu() -> Tuple[bool, str]:
    """Detect an Intel XPU (Arc / integrated compute) and return its name."""
    torch = sys.modules.get("torch")
    if torch is not None:
        try:
            xpu = getattr(torch, "xpu", None)
            if xpu is not None and xpu.is_available():
                name = ""
                try:
                    name = str(xpu.get_device_name(0) or "")
                except Exception:
                    name = ""
                return True, name
        except Exception:
            pass
    xpu_smi = shutil.which("xpu-smi")
    if xpu_smi:
        try:
            proc = subprocess.run(
                [xpu_smi, "discovery"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            output = (proc.stdout or "") + (getattr(proc, "stderr", "") or "")
            if proc.returncode == 0 and output.strip():
                return True, _parse_xpu_smi_name(output) or "Intel XPU"
        except (OSError, subprocess.TimeoutExpired):
            pass
    if sys.platform.startswith("linux"):
        return _intel_xpu_from_drm()
    return False, ""


_SOFTWARE_VULKAN_MARKERS = ("llvmpipe", "lavapipe", "swiftshader")


def _probe_vulkan(
    *,
    cuda_available: bool = False,
    rocm_available: bool = False,
    xpu_available: bool = False,
) -> bool:
    """Detect a usable Vulkan device, ignoring software rasterisers."""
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
            output = (
                (proc.stdout or "") + (getattr(proc, "stderr", "") or "")
            ).strip()
            if proc.returncode == 0 and output:
                names = re.findall(
                    r"deviceName\s*=\s*([^\r\n]+)", output, re.IGNORECASE
                )
                if names:
                    # Report a real adapter when at least one enumerated device
                    # is not CPU emulation, even if a software adapter is also
                    # listed alongside it.
                    return any(
                        not any(
                            marker in name.lower()
                            for marker in _SOFTWARE_VULKAN_MARKERS
                        )
                        for name in names
                    )
                # llvmpipe / lavapipe / swiftshader are CPU emulation, not a
                # real GPU adapter, so they never count as Vulkan acceleration.
                lowered = output.lower()
                return not any(marker in lowered for marker in _SOFTWARE_VULKAN_MARKERS)
        except (OSError, subprocess.TimeoutExpired):
            pass
        return False
    # No Vulkan inspection tool: a detected NVIDIA, ROCm or Intel XPU GPU is
    # a Vulkan-capable adapter on Linux and Windows.
    return bool(cuda_available or rocm_available or xpu_available)


def _probe_rocm_device_name() -> str:
    """Return the first AMD GPU name reported by ``rocm-smi``."""
    rocm_smi = shutil.which("rocm-smi")
    if not rocm_smi:
        return ""
    try:
        proc = subprocess.run(
            [rocm_smi, "--showproductname"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    for line in (proc.stdout or "").splitlines():
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        lowered = key.strip().lower()
        if "card" not in lowered:
            continue
        if "series" not in lowered and "model" not in lowered:
            continue
        value = value.strip()
        if value:
            return value
    return ""


def _read_nvidia_compute_capability(nvidia_smi: str) -> str:
    """Return the first GPU compute capability (``12.0`` for Blackwell)."""
    try:
        proc = subprocess.run(
            [nvidia_smi, "--query-gpu=compute_cap", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    for line in (proc.stdout or "").splitlines():
        value = line.strip()
        # Older drivers answer with an error string instead of a capability.
        if re.fullmatch(r"\d+\.\d+", value):
            return value
    return ""


_HARDWARE_CACHE_LOCK = threading.RLock()
_HARDWARE_CACHE: Optional[Tuple[Tuple[Any, ...], float, HardwareReport]] = None
_HARDWARE_CACHE_TTL_SECONDS = 60.0


def reset_hardware_cache() -> None:
    """Drop the process-wide hardware probe cache (tests and diagnostics)."""
    global _HARDWARE_CACHE
    with _HARDWARE_CACHE_LOCK:
        _HARDWARE_CACHE = None


def _probe_hardware_base() -> HardwareReport:
    """Run the expensive CPU/GPU probes once; disk is filled in per call."""
    system = sys.platform
    machine = platform.machine().lower()
    cpu_count = max(1, int(os.cpu_count() or 1))
    ram_gb = _detect_ram_gb()

    cuda_available = False
    cuda_name = ""
    driver = ""
    vram = 0.0
    compute_capability = ""
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            proc = subprocess.run(
                [
                    nvidia_smi,
                    "--query-gpu=name,memory.total,driver_version",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            first = (proc.stdout or "").strip().splitlines()[0] if proc.stdout.strip() else ""
            parts = [part.strip() for part in first.split(",")]
            if len(parts) >= 3:
                cuda_available = True
                cuda_name = parts[0]
                vram = round(float(parts[1]) / 1024.0, 1)
                driver = parts[2]
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
            pass
        if cuda_available:
            compute_capability = _read_nvidia_compute_capability(nvidia_smi)

    apple = system == "darwin" and machine in {"arm64", "aarch64"}
    # AMD's ROCm stack ships ``rocm-smi`` alongside the driver; a plain
    # ``/opt/rocm`` install is also enough to know the machine is ROCm-capable.
    # Only Linux can use it, so other systems skip both probes.
    rocm = False
    rocm_name = ""
    if system == "linux":
        rocm = shutil.which("rocm-smi") is not None or Path("/opt/rocm").is_dir()
        if rocm:
            rocm_name = _probe_rocm_device_name()
    xpu_available, xpu_name = _probe_xpu()
    vulkan = _probe_vulkan(
        cuda_available=cuda_available,
        rocm_available=rocm,
        xpu_available=xpu_available,
    )
    return HardwareReport(
        system=system,
        machine=machine,
        python_version=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        cpu_count=cpu_count,
        ram_gb=ram_gb,
        disk_free_bytes=0,
        cuda_available=cuda_available,
        cuda_device_name=cuda_name,
        cuda_driver_version=driver,
        cuda_vram_gb=vram,
        cuda_compute_capability=compute_capability,
        apple_silicon=apple,
        rocm_available=rocm,
        rocm_device_name=rocm_name,
        xpu_available=xpu_available,
        xpu_device_name=xpu_name,
        vulkan_available=vulkan,
        uv_available=shutil.which("uv") is not None,
    )


def detect_hardware(
    *,
    disk_probe: Optional[Path] = None,
    refresh: bool = False,
    ttl: Optional[float] = None,
) -> HardwareReport:
    """Detect OS, memory, disk and accelerator details safely.

    Every probe is best effort: a missing tool or driver must never raise, it
    only leaves the matching field empty. The slow accelerator/RAM probes are
    cached process-wide for a short TTL and guarded by one lock so concurrent
    catalogue requests do not spawn duplicate subprocesses; disk free space is
    always read live for the requested folder.
    """
    global _HARDWARE_CACHE
    probe_path = Path(disk_probe or resolve_active_model_folder())
    key = (sys.platform, platform.machine().lower())
    max_age = _HARDWARE_CACHE_TTL_SECONDS if ttl is None else float(ttl)
    with _HARDWARE_CACHE_LOCK:
        now = time.monotonic()
        cached = _HARDWARE_CACHE
        if (
            not refresh
            and cached is not None
            and cached[0] == key
            and now - cached[1] < max_age
        ):
            base = cached[2]
        else:
            base = _probe_hardware_base()
            _HARDWARE_CACHE = (key, now, base)
    disk_free = _probe_disk_free(probe_path)
    if disk_free != base.disk_free_bytes:
        return replace(base, disk_free_bytes=disk_free)
    return base


def _driver_major(version: str) -> int:
    try:
        return int(str(version).split(".")[0])
    except (TypeError, ValueError):
        return 0


def _compute_capability_major(value: str) -> int:
    """Return the major compute capability (``12`` for Blackwell ``12.0``)."""
    text = str(value or "").strip()
    if not text:
        return 0
    head = text.split(".", 1)[0]
    digits = "".join(ch for ch in head if ch.isdigit())
    return int(digits) if digits else 0


def _torch_version_tuple(torch_version: str) -> Tuple[int, int]:
    """Return ``(major, minor)`` for a pinned torch version, or ``(0, 0)``."""
    text = str(torch_version or "").strip()
    if not text:
        return (0, 0)
    # Local builds look like ``2.6.0+cu126``; the tag after ``+`` is not part
    # of the version comparison.
    head = text.split("+", 1)[0]
    numbers: List[int] = []
    for part in head.split(".")[:2]:
        digits = "".join(ch for ch in part if ch.isdigit())
        numbers.append(int(digits) if digits else 0)
    while len(numbers) < 2:
        numbers.append(0)
    return (numbers[0], numbers[1])


def _interpreter_usable(path: Path) -> bool:
    """True when an interpreter exists and is not an empty placeholder."""
    try:
        return Path(path).is_file() and Path(path).stat().st_size > 0
    except OSError:
        return False


def _extract_tarball_safely(archive_path: Path, destination: Path) -> None:
    """Extract a source archive into ``destination`` without trusting it.

    Git host tarballs wrap the tree in a single top-level folder, which is
    stripped so ``source/requirements.txt`` is where the manifest expects it.
    Absolute member paths, ``..`` traversal and device entries are refused:
    a runtime install must never write outside the temporary runtime directory.
    Symbolic and hard links are skipped entirely instead of being extracted,
    so upstream repositories that ship benign links (for example a ``data``
    directory in a training repository) still extract without any link
    traversal risk.
    """
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, "r:*") as bundle:
        members: List[tarfile.TarInfo] = []
        for member in bundle.getmembers():
            name = member.name.replace("\\", "/")
            if name.startswith("/") or (len(name) > 1 and name[1] == ":"):
                raise RuntimeError(
                    f"Refusing an absolute path in {Path(archive_path).name}: {member.name}"
                )
            parts = Path(name).parts
            if ".." in parts:
                raise RuntimeError(
                    f"Refusing a path traversal in {Path(archive_path).name}: {member.name}"
                )
            if member.issym() or member.islnk():
                # Never create links: they could point outside the runtime.
                continue
            if member.isdev():
                raise RuntimeError(
                    f"Refusing a device entry in {Path(archive_path).name}: {member.name}"
                )
            members.append(member)
        roots = {
            Path(member.name.replace("\\", "/")).parts[0]
            for member in members
            if member.name.strip("./")
        }
        extract_args: Dict[str, Any] = {"members": members, "path": destination}
        try:
            # Python 3.12+ applies the standard data filter as a second guard.
            bundle.extractall(**extract_args, filter="data")
        except TypeError:
            # Older tarfile has no extraction filter; the checks above remain.
            bundle.extractall(**extract_args)

    if len(roots) != 1:
        return
    wrapper = destination / next(iter(roots))
    if not wrapper.is_dir():
        return
    for child in list(wrapper.iterdir()):
        target = destination / child.name
        if target.exists():
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink(missing_ok=True)
        os.replace(child, target)
    try:
        wrapper.rmdir()
    except OSError:
        pass


def _discover_host_spacy_models() -> Dict[str, str]:
    """Return ``{model_name: model_data_dir}`` for spaCy models in the host venv.

    Isolated engine runtimes (such as Kokoro's venv running ``misaki``) do not
    install their own copies of host-managed spaCy models. Passing their data
    directories lets ``spacy.load`` resolve them offline without touching the
    network or sharing full ``site-packages`` across incompatible environments.
    """
    try:
        import spacy.util as spacy_util

        names = spacy_util.get_installed_models()
    except Exception:
        return {}
    discovered: Dict[str, str] = {}
    for name in names or ():
        try:
            pkg_path = Path(spacy_util.get_package_path(name))
        except Exception:
            continue
        if (pkg_path / "config.cfg").is_file():
            discovered[str(name)] = str(pkg_path)
            continue
        match = next((p.parent for p in pkg_path.rglob("config.cfg") if p.is_file()), None)
        if match is not None:
            discovered[str(name)] = str(match)
    return discovered


class RuntimeManager:
    """Create, verify, repair and remove isolated engine runtimes."""

    def __init__(
        self,
        *,
        runtimes_dir: Optional[Path] = None,
        models_dir: Optional[Path] = None,
        python_executable: Optional[str] = None,
        popen_factory: Optional[Callable[..., "subprocess.Popen[str]"]] = None,
        hardware: Optional[HardwareReport] = None,
    ) -> None:
        self._runtimes_dir = Path(runtimes_dir) if runtimes_dir is not None else None
        self._models_dir = Path(models_dir) if models_dir is not None else None
        self._python = python_executable or sys.executable
        self._popen = popen_factory or subprocess.Popen
        self._hardware = hardware
        self._hardware_from_probe = hardware is None
        self._hardware_probed_at = 0.0
        self._lock = threading.RLock()
        self._installing: set[str] = set()
        self._processes: Dict[str, subprocess.Popen[str]] = {}
        self._extra_runtime_roots: set[Path] = set()

    # -- paths ---------------------------------------------------------

    @property
    def runtimes_dir(self) -> Path:
        if self._runtimes_dir is not None:
            return self._runtimes_dir
        env = os.environ.get("ABOGEN_RUNTIMES_DIR", "").strip()
        if env:
            return Path(env).expanduser()
        return resolve_runtimes_dir()

    def runtimes_dirs(self) -> List[Path]:
        """Return every folder that may already contain engine runtimes.

        Configured model folders come first, then the primary folder, then the
        legacy ``<settings>/runtimes`` location. Detection scans all of them so
        an existing runtime is never re-downloaded after a storage change.
        """
        candidates: List[Path] = []
        if self._runtimes_dir is not None:
            candidates.append(self._runtimes_dir)
        candidates.extend(sorted(self._extra_runtime_roots, key=str))
        env = os.environ.get("ABOGEN_RUNTIMES_DIR", "").strip()
        if env:
            candidates.append(Path(env).expanduser())
        candidates.append(self.runtimes_dir)
        try:
            for folder in load_configured_model_folders():
                candidates.append(Path(folder).expanduser() / "runtimes")
        except Exception:
            pass
        if self._models_dir is not None:
            candidates.append(Path(self._models_dir).expanduser() / "runtimes")
        candidates.append(resolve_settings_dir() / "runtimes")
        result: List[Path] = []
        seen: set[str] = set()
        for candidate in candidates:
            try:
                key = normalize_path_key(candidate)
            except OSError:
                key = str(candidate)
            if key in seen:
                continue
            seen.add(key)
            result.append(candidate.expanduser())
        return result

    def runtime_dir(self, engine_id: str) -> Path:
        safe = "".join(ch for ch in engine_id if ch.isalnum() or ch in "_-")
        return self.runtimes_dir / safe

    def locate_runtime_dir(self, engine_id: str) -> Optional[Path]:
        """Return the folder that holds this engine's runtime, wherever it is."""
        for root in self.runtimes_dirs():
            candidate = root / "".join(
                ch for ch in engine_id if ch.isalnum() or ch in "_-"
            )
            if (candidate / "abogen-runtime.json").is_file():
                return candidate
        return None

    def marker_path(self, engine_id: str) -> Path:
        return self.runtime_dir(engine_id) / "abogen-runtime.json"

    def logs_dir(self, engine_id: str) -> Path:
        return self.runtime_dir(engine_id) / "logs"

    def log_path(self, engine_id: str) -> Path:
        return self.logs_dir(engine_id) / "install.log"

    def source_dir(self, engine_id: str) -> Path:
        return self.runtime_dir(engine_id) / "source"

    @staticmethod
    def _log_tail(path: Path, *, max_lines: int = 4, max_chars: int = 700) -> str:
        """Return the last meaningful lines of an installation log.

        Installer failures often explain themselves only in the log. Putting
        the tail into the raised error lets the Activity drawer show and copy
        the real cause instead of a generic "see the log" line.
        """
        try:
            lines = [
                line.strip()
                for line in path.read_text(encoding="utf-8", errors="replace").splitlines()
                if line.strip() and not line.startswith("=== ")
            ]
        except OSError:
            return ""
        tail = " | ".join(lines[-max_lines:])
        return tail[-max_chars:] if tail else ""

    def hardware(self, *, refresh: bool = False) -> HardwareReport:
        probe = self._models_dir or resolve_active_model_folder()
        stale = (
            self._hardware_from_probe
            and self._hardware_probed_at > 0.0
            and time.monotonic() - self._hardware_probed_at
            >= _HARDWARE_CACHE_TTL_SECONDS
        )
        if self._hardware is None or refresh or stale:
            if refresh:
                report = detect_hardware(disk_probe=probe, refresh=True)
            else:
                report = detect_hardware(disk_probe=probe)
            self._hardware = report
            self._hardware_from_probe = True
            self._hardware_probed_at = time.monotonic()
        else:
            report = self._hardware
        # Disk usage changes whenever models are installed, removed or the
        # storage folder switches, so it is always read live even when the
        # slower CPU/GPU details come from the cached report.
        live_free = _probe_disk_free(probe)
        if live_free != report.disk_free_bytes:
            report = replace(report, disk_free_bytes=live_free)
            self._hardware = report
        return report

    # -- status --------------------------------------------------------

    def status(self, engine_id: str) -> RuntimeStatus:
        engine = get_engine(engine_id)
        if engine is None:
            return RuntimeStatus(
                engine_id=engine_id,
                state=RUNTIME_STATE_NOT_INSTALLED,
                installed=False,
                reason="Unknown engine.",
            )
        safe = "".join(ch for ch in engine.id if ch.isalnum() or ch in "_-")
        first_broken: Optional[RuntimeStatus] = None
        for root in self.runtimes_dirs():
            candidate = root / safe
            if not (candidate / "abogen-runtime.json").is_file():
                continue
            status = self._status_at(engine, candidate)
            if status.installed:
                return status
            if first_broken is None:
                first_broken = status
        if first_broken is not None:
            return first_broken
        log = self.log_path(engine.id)
        return RuntimeStatus(
            engine_id=engine.id,
            state=RUNTIME_STATE_NOT_INSTALLED,
            installed=False,
            log_path=str(log) if log.is_file() else "",
        )

    def _status_at(self, engine: EngineManifest, root: Path) -> RuntimeStatus:
        marker = root / "abogen-runtime.json"
        log = root / "logs" / "install.log"
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
        except Exception as exc:
            return RuntimeStatus(
                engine_id=engine.id,
                state=RUNTIME_STATE_BROKEN,
                installed=False,
                log_path=str(log) if log.is_file() else "",
                reason=f"Runtime marker is unreadable: {exc}",
            )
        native_runtime = str(getattr(engine.runtime, "native_runtime", "") or "").strip()
        if native_runtime:
            binary = find_installed_audiocpp_binary(root)
            if binary is None:
                return RuntimeStatus(
                    engine_id=engine.id,
                    state=RUNTIME_STATE_BROKEN,
                    installed=False,
                    binary_path=str(data.get("binary_path") or ""),
                    log_path=str(log) if log.is_file() else "",
                    reason="The native runtime binary is missing. Use Repair.",
                )
            if str(data.get("engine_version") or "") != engine.version:
                return RuntimeStatus(
                    engine_id=engine.id,
                    state=RUNTIME_STATE_BROKEN,
                    installed=False,
                    binary_path=str(binary),
                    version=str(data.get("engine_version") or ""),
                    log_path=str(log) if log.is_file() else "",
                    reason="Engine manifest changed since this runtime was installed. Use Repair.",
                )
            return RuntimeStatus(
                engine_id=engine.id,
                state=RUNTIME_STATE_INSTALLED,
                installed=True,
                binary_path=str(binary),
                version=str(data.get("engine_version") or ""),
                log_path=str(log) if log.is_file() else "",
                self_test=dict(data.get("self_test") or {}),
                reason=str(data.get("reason") or ""),
            )
        python_path = Path(str(data.get("python_path") or ""))
        if not _interpreter_usable(python_path):
            # The models folder may have moved to another drive, which leaves
            # the recorded absolute path stale. Recover the interpreter from
            # its runtime-relative location before reporting a broken runtime.
            recovered = self._recover_python_path(root, data)
            if recovered is not None:
                python_path = recovered
        if not _interpreter_usable(python_path):
            return RuntimeStatus(
                engine_id=engine.id,
                state=RUNTIME_STATE_BROKEN,
                installed=False,
                python_path=str(python_path),
                log_path=str(log) if log.is_file() else "",
                reason="Runtime interpreter is missing or empty. Use Repair.",
            )
        if str(data.get("engine_version") or "") != engine.version:
            return RuntimeStatus(
                engine_id=engine.id,
                state=RUNTIME_STATE_BROKEN,
                installed=False,
                python_path=str(python_path),
                version=str(data.get("engine_version") or ""),
                python_version=str(data.get("python_version") or ""),
                log_path=str(log) if log.is_file() else "",
                reason="Engine manifest changed since this runtime was installed. Use Repair.",
            )
        recorded_packages = data.get("packages")
        if isinstance(recorded_packages, list) and list(recorded_packages) != list(
            engine.runtime.packages
        ):
            return RuntimeStatus(
                engine_id=engine.id,
                state=RUNTIME_STATE_BROKEN,
                installed=False,
                python_path=str(python_path),
                version=str(data.get("engine_version") or ""),
                python_version=str(data.get("python_version") or ""),
                log_path=str(log) if log.is_file() else "",
                reason="Runtime dependencies changed since this runtime was installed. Use Repair.",
            )
        return RuntimeStatus(
            engine_id=engine.id,
            state=RUNTIME_STATE_INSTALLED,
            installed=True,
            python_path=str(python_path),
            source_dir=str(data.get("source_dir") or ""),
            version=str(data.get("engine_version") or ""),
            python_version=str(data.get("python_version") or ""),
            log_path=str(log) if log.is_file() else "",
            self_test=dict(data.get("self_test") or {}),
            reason=str(data.get("reason") or ""),
        )

    def is_installing(self, engine_id: str) -> bool:
        with self._lock:
            return engine_id in self._installing

    def _recover_python_path(self, root: Path, data: Dict[str, Any]) -> Optional[Path]:
        """Find an interpreter inside ``root`` when the recorded path is stale.

        A runtime marker records the absolute interpreter path for diagnostics,
        but moving the models folder to another drive invalidates it. The
        relative path and the standard venv layouts keep the runtime usable.
        """
        candidates: List[Path] = []
        relative = str(data.get("python_relpath") or "").strip()
        if relative:
            recorded = Path(relative)
            if not recorded.is_absolute() and ".." not in recorded.parts:
                candidates.append(Path(root) / recorded)
        candidates.append(Path(root) / "bin" / "python")
        candidates.append(Path(root) / "Scripts" / "python.exe")
        for candidate in candidates:
            if _interpreter_usable(candidate):
                return candidate
        return None

    # -- compatibility -------------------------------------------------

    def _torch_index(
        self, hardware: HardwareReport, torch_version: str = ""
    ) -> Tuple[str, str]:
        """Return ``(index_url, label)`` for the matching PyTorch build.

        The wheel tag must both exist for the pinned torch version and contain
        kernels for the installed GPU:

        * Blackwell (compute capability 12.x, RTX 50xx) has ``sm_120`` kernels
          only from ``cu128`` on, so it always takes ``cu128`` on Windows and
          Linux regardless of the torch pin.
        * Pre-Blackwell NVIDIA uses ``cu128`` for torch >= 2.7 (Linux) / 2.8
          (Windows) and ``cu126`` for older pins. torch 2.6 has no ``cu128``
          wheels, so asking for cu128 made isolated installs fail.
        * AMD ROCm on Linux takes ``rocm6.3`` for torch >= 2.7, ``rocm6.2``
          for older pins.
        * Intel XPU takes the ``xpu`` index on Linux and Windows.
        * Apple Silicon uses the standard PyPI wheel, which ships MPS.
        * CPU-only machines take the CPU index on Linux and Windows.
        """
        if hardware.apple_silicon:
            return "", "Apple Silicon (default wheel)"
        version = _torch_version_tuple(torch_version)
        has_version = bool(str(torch_version or "").strip())
        # ROCm machines may expose a CUDA-compatible runtime; ROCm wheels are
        # the correct build there, never an NVIDIA CUDA wheel.
        if hardware.cuda_available and not hardware.rocm_available:
            major = _driver_major(hardware.cuda_driver_version)
            if major and major < 525:
                return "", "CPU (NVIDIA driver is too old)"
            blackwell = _compute_capability_major(hardware.cuda_compute_capability) >= 12
            if blackwell:
                return "https://download.pytorch.org/whl/cu128", "CUDA 12.8"
            if hardware.system == "win32":
                if has_version and version >= (2, 8):
                    return "https://download.pytorch.org/whl/cu128", "CUDA 12.8"
                return "https://download.pytorch.org/whl/cu126", "CUDA 12.6"
            if has_version and version < (2, 7):
                return "https://download.pytorch.org/whl/cu126", "CUDA 12.6"
            return "https://download.pytorch.org/whl/cu128", "CUDA 12.8"
        if hardware.rocm_available and hardware.system == "linux":
            # ROCm wheels are not CUDA builds; newer torch needs a newer ROCm.
            if has_version and version >= (2, 7):
                return "https://download.pytorch.org/whl/rocm6.3", "AMD ROCm 6.3"
            return "https://download.pytorch.org/whl/rocm6.2", "AMD ROCm 6.2"
        if hardware.xpu_available and hardware.system in {"linux", "win32"}:
            return "https://download.pytorch.org/whl/xpu", "Intel XPU"
        if hardware.system == "linux" or hardware.system == "win32":
            return "https://download.pytorch.org/whl/cpu", "CPU"
        return "", "CPU"

    def compatibility(
        self, engine_id: str, *, refresh: bool = False
    ) -> CompatibilityReport:
        engine = get_engine(engine_id)
        if engine is None:
            return CompatibilityReport(
                engine_id=engine_id,
                compatible=False,
                reasons=["Unknown engine."],
            )
        runtime = engine.runtime
        # Compatibility is called once per engine during a catalogue pass; do
        # not force a fresh subprocess hardware probe for every engine.
        hardware = self.hardware(refresh=True) if refresh else self.hardware()
        reasons: List[str] = []
        warnings: List[str] = []
        index_url, torch_label = self._torch_index(hardware, engine.runtime.torch)

        if runtime.platforms and hardware.system not in runtime.platforms:
            reasons.append(
                f"{engine.name} supports {', '.join(runtime.platforms)} only; "
                f"this computer runs {hardware.system}."
            )
        native_runtime = str(getattr(runtime, "native_runtime", "") or "").strip()
        if (
            hardware.system == "darwin"
            and not hardware.apple_silicon
            and not native_runtime
            and _torch_version_tuple(runtime.torch) >= (2, 3)
        ):
            reasons.append(
                f"{engine.name} installs a PyTorch runtime that requires Apple "
                "Silicon on macOS. Engines that ship the native audio.cpp "
                "runtime still run on an Intel Mac."
            )
        if native_runtime:
            if current_platform_slug() is None:
                reasons.append(
                    f"{engine.name} has no native {native_runtime} build for this "
                    f"computer ({hardware.system}/{hardware.machine})."
                )
            if runtime.min_ram_gb and hardware.ram_gb:
                if hardware.ram_gb + 0.05 < runtime.min_ram_gb:
                    warnings.append(
                        f"{runtime.min_ram_gb:.0f} GB system memory is recommended; "
                        f"this computer reports {hardware.ram_gb:.0f} GB."
                    )
            install_estimate = self.estimated_runtime_bytes(engine)
            if hardware.disk_free_bytes and hardware.disk_free_bytes < install_estimate:
                reasons.append(
                    f"Not enough disk space: this runtime needs about "
                    f"{format_size_bytes(install_estimate)}, "
                    f"only {format_size_bytes(hardware.disk_free_bytes)} free."
                )
            return CompatibilityReport(
                engine_id=engine.id,
                compatible=not reasons,
                reasons=reasons,
                warnings=warnings,
                hardware=hardware.to_dict(),
                preferred_torch_index="CPU",
            )
        if runtime.requires_gpu and not hardware.cuda_available:
            reasons.append(
                f"{engine.name} requires an NVIDIA GPU with CUDA. No NVIDIA GPU was detected."
            )
        if runtime.min_vram_gb and hardware.cuda_available and hardware.cuda_vram_gb:
            if hardware.cuda_vram_gb + 0.05 < runtime.min_vram_gb:
                warnings.append(
                    f"{runtime.min_vram_gb:.0f} GB GPU memory is recommended; "
                    f"this GPU has {hardware.cuda_vram_gb:.0f} GB."
                )
        if runtime.min_ram_gb and hardware.ram_gb:
            if hardware.ram_gb + 0.05 < runtime.min_ram_gb:
                warnings.append(
                    f"{runtime.min_ram_gb:.0f} GB system memory is recommended; "
                    f"this computer reports {hardware.ram_gb:.0f} GB."
                )
        if not hardware.uv_available:
            requirements = [runtime.python]
            if runtime.git_url:
                warnings.append(
                    "uv is not installed. The runtime will be created with the "
                    "standard venv module; install uv to get an automatic "
                    "matching Python when the system interpreter differs."
                )
                if runtime.python and not hardware.python_version.startswith(runtime.python + "."):
                    reasons.append(
                        f"{engine.name} needs Python {runtime.python}; this app runs "
                        f"Python {hardware.python_version} and uv is unavailable to "
                        "provide another interpreter."
                    )
            if runtime.git_url and shutil.which("git") is None:
                reasons.append("Git is required to install this engine, but git was not found.")
            if runtime.requirements_files and runtime.git_url and shutil.which("git") is None:
                reasons.append("Git is required to install this engine, but git was not found.")

        install_estimate = self.estimated_runtime_bytes(engine)
        if hardware.disk_free_bytes and hardware.disk_free_bytes < install_estimate:
            reasons.append(
                f"Not enough disk space: this runtime needs about "
                f"{format_size_bytes(install_estimate)}, "
                f"only {format_size_bytes(hardware.disk_free_bytes)} free."
            )
        if runtime.requires_gpu and hardware.cuda_available and hardware.cuda_vram_gb:
            if hardware.cuda_vram_gb < 4:
                warnings.append("Very small GPU memory; CPU may be faster for this engine.")
        return CompatibilityReport(
            engine_id=engine.id,
            compatible=not reasons,
            reasons=reasons,
            warnings=warnings,
            hardware=hardware.to_dict(),
            preferred_torch_index=index_url or torch_label,
        )

    def estimated_runtime_bytes(self, engine: EngineManifest) -> int:
        """Approximate runtime size (interpreter, torch and packages)."""
        if str(getattr(engine.runtime, "native_runtime", "") or "").strip():
            # The native archive is the only runtime artifact (no interpreter).
            return 180_000_000
        size = 350_000_000
        if engine.runtime.torch:
            size += 2_600_000_000
        if engine.runtime.git_url:
            size += 800_000_000
        return size

    # -- install -------------------------------------------------------

    def _run(
        self,
        engine_id: str,
        args: List[str],
        *,
        cwd: Optional[Path],
        env: Dict[str, str],
        log_handle: Any,
        progress: Callable[[float, str], None],
        cancel_event: Optional[threading.Event],
        start: float,
        span: float,
    ) -> int:
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeInstallCancelled("Runtime install cancelled.")
        proc = self._popen(
            args,
            cwd=str(cwd) if cwd is not None else None,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            start_new_session=os.name != "nt",
        )
        with self._lock:
            self._processes[engine_id] = proc
        index = 0
        try:
            if proc.stdout is not None:
                for raw_line in proc.stdout:
                    line = raw_line.rstrip()
                    if line:
                        log_handle.write(line + "\n")
                        log_handle.flush()
                        _log.info("[%s] %s", engine_id, line)
                        index += 1
                        progress(min(0.97, start + span * (1.0 - 0.9 / (index + 2))), line[:180])
                    if cancel_event is not None and cancel_event.is_set():
                        self._terminate(proc)
                        self._reap(proc)
                        raise RuntimeInstallCancelled("Runtime install cancelled.")
            if cancel_event is not None and cancel_event.is_set():
                # The process may have exited from ``RuntimeManager.cancel``
                # between two output lines. Treat that as a cancellation, not
                # as a failed package install.
                self._terminate(proc)
                self._reap(proc)
                raise RuntimeInstallCancelled("Runtime install cancelled.")
            try:
                rc = int(proc.wait(timeout=1800))
            except subprocess.TimeoutExpired as exc:
                # A timed-out installer must not survive its deleted temporary
                # directory, so terminate the whole process group and reap it
                # before reporting the failure.
                self._terminate(proc)
                self._reap(proc)
                _log.error(
                    "Runtime install timed out for %s after 30 minutes", engine_id
                )
                raise RuntimeError(
                    f"An installation step for {engine_id} timed out after "
                    "30 minutes and was terminated. See the installation log."
                ) from exc
            if cancel_event is not None and cancel_event.is_set():
                _log.warning("Runtime install cancelled for %s", engine_id)
                raise RuntimeInstallCancelled("Runtime install cancelled.")
            return rc
        finally:
            with self._lock:
                self._processes.pop(engine_id, None)

    @staticmethod
    def _reap(proc: subprocess.Popen[str], *, timeout: float = 10.0) -> None:
        """Wait for a terminated process, escalating to kill if it hangs."""
        try:
            proc.wait(timeout=timeout)
            return
        except subprocess.TimeoutExpired:
            pass
        except Exception:
            return
        try:
            proc.kill()
        except Exception:
            pass
        try:
            proc.wait(timeout=timeout)
        except Exception:
            pass

    def _terminate(self, proc: subprocess.Popen[str]) -> None:
        if sys.platform == "win32":
            # proc.terminate() only kills the launcher process. Installers and
            # engine runtimes spawn children (pip, uv, compilers), so cancel
            # must take down the whole tree or the temporary directory stays
            # locked and the cancel looks ignored.
            pid = getattr(proc, "pid", 0)
            if pid:
                try:
                    completed = subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(pid)],
                        capture_output=True,
                        timeout=15,
                        check=False,
                    )
                    if completed.returncode == 0:
                        return
                except Exception:
                    pass
        try:
            if os.name != "nt":
                os.killpg(os.getpgid(proc.pid), 15)
            else:
                proc.terminate()
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass

    def _venv_python(self, root: Path) -> Path:
        if os.name == "nt":
            return root / "Scripts" / "python.exe"
        return root / "bin" / "python"

    def _uv(self) -> Optional[str]:
        return shutil.which("uv")

    def _create_venv(
        self,
        engine: EngineManifest,
        root: Path,
        *,
        env: Dict[str, str],
        log_handle: Any,
        progress: Callable[[float, str], None],
        cancel_event: Optional[threading.Event],
        start: float,
        span: float,
    ) -> Path:
        uv = self._uv()
        # Never let a host pyproject.toml / uv config leak constraints into an
        # isolated engine environment; the manifest pins are authoritative.
        env = {**env, "UV_NO_CONFIG": "1"}
        requested = engine.runtime.python
        if uv:
            args = [uv, "venv", "--python", requested or f"{sys.version_info.major}.{sys.version_info.minor}", str(root)]
            rc = self._run(
                engine.id,
                args,
                cwd=None,
                env=env,
                log_handle=log_handle,
                progress=progress,
                cancel_event=cancel_event,
                start=start,
                span=span,
            )
            if rc != 0:
                raise RuntimeError(
                    f"Could not create the Python {requested} environment for {engine.name} "
                    f"(uv exited with {rc}). See the installation log."
                )
        else:
            current = f"{sys.version_info.major}.{sys.version_info.minor}"
            if requested and requested != current:
                raise RuntimeError(
                    f"{engine.name} needs Python {requested}, but this Abogen installation "
                    f"runs Python {current} and uv is not available. Install uv "
                    "(https://docs.astral.sh/uv/) and try again."
                )
            rc = self._run(
                engine.id,
                [self._python, "-m", "venv", str(root)],
                cwd=None,
                env=env,
                log_handle=log_handle,
                progress=progress,
                cancel_event=cancel_event,
                start=start,
                span=span,
            )
            if rc != 0:
                raise RuntimeError(
                    f"Could not create a virtual environment for {engine.name}. "
                    "See the installation log."
                )
        python_path = self._venv_python(root)
        if not _interpreter_usable(python_path):
            raise RuntimeError("The new virtual environment has no Python interpreter.")
        return python_path

    def _pip_install(
        self,
        engine: EngineManifest,
        python_path: Path,
        packages: List[str],
        *,
        index_url: str,
        constraints: Optional[Path],
        cwd: Optional[Path],
        env: Dict[str, str],
        log_handle: Any,
        progress: Callable[[float, str], None],
        cancel_event: Optional[threading.Event],
        start: float,
        span: float,
        build_constraints: Optional[Path] = None,
    ) -> None:
        if not packages:
            return
        # See _create_venv: the isolated environment must ignore host config.
        env = {**env, "UV_NO_CONFIG": "1"}
        uv = self._uv()
        if uv:
            # uv has no ``--progress-bar`` flag (pip does); it spells the same
            # option ``--no-progress``. Passing the pip flag made every
            # isolated runtime install fail immediately with exit code 2.
            args = [uv, "pip", "install", "--python", str(python_path), "--no-progress"]
            if index_url:
                args.extend(["--index-url", index_url])
                if "pytorch.org" in index_url:
                    args.extend(["--extra-index-url", "https://pypi.org/simple"])
            if build_constraints is not None:
                args.extend(["--build-constraints", str(build_constraints)])
        else:
            args = [
                str(python_path),
                "-m",
                "pip",
                "install",
                "--progress-bar",
                "off",
                "--disable-pip-version-check",
            ]
            if index_url:
                args.extend(["--index-url", index_url])
                if "pytorch.org" in index_url:
                    args.extend(["--extra-index-url", "https://pypi.org/simple"])
            if build_constraints is not None:
                args.extend(["--build-constraint", str(build_constraints)])
        if constraints is not None:
            args.extend(["-c", str(constraints)])
        # Optional installer flags declared by the manifest (for example
        # ``--only-binary kaldifst`` when no wheel-less build can succeed).
        for extra in getattr(engine.runtime, "pip_args", ()) or ():
            text = str(extra).strip()
            if text:
                args.append(text)
        for package in packages:
            # Requirement-file and editable entries are stored as "-r <path>"
            # and "-e <path>"; pip needs the flag and path as separate args.
            text = str(package).strip()
            if text.startswith("-r "):
                args.extend(["-r", text[3:].strip()])
            elif text.startswith("-e "):
                args.extend(["-e", text[3:].strip()])
            else:
                args.append(text)
        rc = self._run(
            engine.id,
            args,
            cwd=cwd,
            env=env,
            log_handle=log_handle,
            progress=progress,
            cancel_event=cancel_event,
            start=start,
            span=span,
        )
        if rc != 0:
            raise RuntimeError(
                f"Installing the pinned packages for {engine.name} failed "
                f"(exit code {rc}). See the installation log."
            )

    def _source_option(self, engine: EngineManifest, name: str, default: Any) -> Any:
        """Read an optional runtime field that older manifest code lacks."""
        return getattr(engine.runtime, name, default)

    def _checkout_revision(
        self,
        engine: EngineManifest,
        source_dir: Path,
        revision: str,
        *,
        env: Dict[str, str],
        log_handle: Any,
        progress: Callable[[float, str], None],
        cancel_event: Optional[threading.Event],
    ) -> None:
        """Check out the exact pinned commit, fetching when it is unknown."""
        git = shutil.which("git")
        if not git:
            raise RuntimeError(
                f"Git is required to install {engine.name}, but git was not found."
            )
        rc = self._run(
            engine.id,
            [git, "-C", str(source_dir), "checkout", "--quiet", revision],
            cwd=None,
            env=env,
            log_handle=log_handle,
            progress=progress,
            cancel_event=cancel_event,
            start=0.50,
            span=0.03,
        )
        if rc != 0:
            # A full clone normally knows the commit; fetching covers a tag or
            # a commit that only exists on a remote branch.
            self._run(
                engine.id,
                [git, "-C", str(source_dir), "fetch", "--quiet", "origin"],
                cwd=None,
                env=env,
                log_handle=log_handle,
                progress=progress,
                cancel_event=cancel_event,
                start=0.52,
                span=0.02,
            )
            rc = self._run(
                engine.id,
                [git, "-C", str(source_dir), "checkout", "--quiet", revision],
                cwd=None,
                env=env,
                log_handle=log_handle,
                progress=progress,
                cancel_event=cancel_event,
                start=0.53,
                span=0.02,
            )
        if rc != 0:
            raise RuntimeError(
                f"Could not check out the pinned revision {revision[:12]} of "
                f"{engine.name}. See the installation log."
            )

    def _download_tarball(
        self,
        engine: EngineManifest,
        url: str,
        archive: Path,
        *,
        progress: Callable[[float, str], None],
        cancel_event: Optional[threading.Event],
    ) -> Path:
        """Stream a source archive to ``archive``, honouring cancellation."""
        archive.parent.mkdir(parents=True, exist_ok=True)
        progress(0.47, f"Downloading {engine.name} source archive")
        try:
            with urllib.request.urlopen(url, timeout=120) as response, open(
                archive, "wb"
            ) as handle:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise RuntimeInstallCancelled("Runtime install cancelled.")
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
        except RuntimeInstallCancelled:
            archive.unlink(missing_ok=True)
            raise
        except Exception as exc:
            archive.unlink(missing_ok=True)
            raise RuntimeError(
                f"Could not download the {engine.name} source archive {url}: {exc}"
            ) from exc
        if not archive.is_file() or archive.stat().st_size <= 0:
            archive.unlink(missing_ok=True)
            raise RuntimeError(
                f"The {engine.name} source archive {url} was empty."
            )
        return archive

    def _clone_source(
        self,
        engine: EngineManifest,
        source_dir: Path,
        *,
        env: Dict[str, str],
        log_handle: Any,
        progress: Callable[[float, str], None],
        cancel_event: Optional[threading.Event],
    ) -> None:
        """Fetch the engine sources by git, or from a tarball as a fallback."""
        git = shutil.which("git")
        branch = str(self._source_option(engine, "git_branch", "") or "").strip()
        revision = str(self._source_option(engine, "git_revision", "") or "").strip()
        tarball_url = str(self._source_option(engine, "tarball_url", "") or "").strip()
        cloned = False
        if git:
            args = [git, "clone"]
            if branch:
                args.extend(["--branch", branch])
            # A shallow clone cannot resolve an arbitrary pinned commit, so a
            # revision forces the full history.
            if not revision:
                args.extend(["--depth", "1"])
            args.extend([engine.runtime.git_url, str(source_dir)])
            rc = self._run(
                engine.id,
                args,
                cwd=None,
                env=env,
                log_handle=log_handle,
                progress=progress,
                cancel_event=cancel_event,
                start=0.45,
                span=0.05,
            )
            cloned = rc == 0
            if cloned and revision:
                self._checkout_revision(
                    engine,
                    source_dir,
                    revision,
                    env=env,
                    log_handle=log_handle,
                    progress=progress,
                    cancel_event=cancel_event,
                )
        if cloned:
            return
        if not tarball_url:
            if not git:
                raise RuntimeError(
                    f"Git is required to install {engine.name}, but git was not found."
                )
            raise RuntimeError(
                f"Could not download {engine.name} from {engine.runtime.git_url}."
            )
        shutil.rmtree(source_dir, ignore_errors=True)
        archive = source_dir.parent / "source-archive.tar.gz"
        self._download_tarball(
            engine,
            tarball_url,
            archive,
            progress=progress,
            cancel_event=cancel_event,
        )
        progress(0.50, f"Extracting {engine.name} source archive")
        try:
            _extract_tarball_safely(archive, source_dir)
        except Exception as exc:
            shutil.rmtree(source_dir, ignore_errors=True)
            raise RuntimeError(
                f"Could not extract the {engine.name} source archive: {exc}"
            ) from exc
        finally:
            archive.unlink(missing_ok=True)

    def _fetch_extra_sources(
        self,
        engine: EngineManifest,
        source_dir: Path,
        temp_dir: Path,
        *,
        progress: Callable[[float, str], None],
        cancel_event: Optional[threading.Event],
    ) -> None:
        """Fetch submodule source tarballs the engine's code needs at run time."""
        extras = self._source_option(engine, "extra_sources", ()) or ()
        for index, item in enumerate(extras):
            if isinstance(item, dict):
                relative = str(item.get("path") or "").strip()
                url = str(item.get("tarball_url") or "").strip()
                required = str(item.get("required_path") or "").strip()
            else:
                relative = str(getattr(item, "path", "") or "").strip()
                url = str(getattr(item, "tarball_url", "") or "").strip()
                required = str(getattr(item, "required_path", "") or "").strip()
            if not url:
                continue
            if relative:
                relative_path = Path(relative)
                if relative_path.is_absolute() or ".." in relative_path.parts:
                    raise RuntimeError(
                        f"Refusing the support source path {relative!r} for {engine.name}."
                    )
            target = source_dir / relative if relative else source_dir
            if required and (target / required).exists():
                continue
            progress(0.55, f"Downloading {engine.name} support sources")
            archive = temp_dir / f"source-part-{index}.tar.gz"
            self._download_tarball(
                engine,
                url,
                archive,
                progress=progress,
                cancel_event=cancel_event,
            )
            staging = temp_dir / f"source-part-{index}"
            shutil.rmtree(staging, ignore_errors=True)
            try:
                _extract_tarball_safely(archive, staging)
                if _same_runtime_path(target, source_dir):
                    # Merging into the main checkout keeps its top-level files.
                    for child in list(staging.iterdir()):
                        destination = source_dir / child.name
                        if destination.exists():
                            if destination.is_dir():
                                shutil.rmtree(destination, ignore_errors=True)
                            else:
                                destination.unlink(missing_ok=True)
                        os.replace(child, destination)
                else:
                    if target.exists():
                        shutil.rmtree(target, ignore_errors=True)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(staging, target)
            except Exception as exc:
                shutil.rmtree(staging, ignore_errors=True)
                raise RuntimeError(
                    f"Could not extract the {engine.name} support archive {url}: {exc}"
                ) from exc
            finally:
                archive.unlink(missing_ok=True)
                shutil.rmtree(staging, ignore_errors=True)

    def install(
        self,
        engine_id: str,
        *,
        progress: Optional[Callable[[float, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
        target_folder: Optional[Path] = None,
    ) -> RuntimeStatus:
        """Build, self-test and atomically activate an isolated runtime."""
        engine = get_engine(engine_id)
        if engine is None:
            raise ValueError(f"Unknown engine: {engine_id}")
        report = self.compatibility(engine.id)
        if not report.compatible:
            raise RuntimeError(" ".join(report.reasons))
        with self._lock:
            if engine.id in self._installing:
                raise RuntimeError(f"A runtime install for {engine.name} is already running.")
            self._installing.add(engine.id)
        reporter = progress or (lambda ratio, message: None)
        started = time.monotonic()
        target = (
            Path(target_folder).expanduser().resolve()
            if target_folder is not None
            else None
        )
        # The active model folder owns every large or temporary artifact: the
        # runtime itself, the Hugging Face cache, the uv/pip cache and temp
        # files. A runtime install must never write into ``~/.config/abogen``.
        if target is not None:
            final_dir = target / "runtimes" / "".join(
                ch for ch in engine.id if ch.isalnum() or ch in "_-"
            )
            storage_folder = target
            temp_root = target / "tmp"
            self._extra_runtime_roots.add(target / "runtimes")
        else:
            final_dir = self.runtime_dir(engine.id)
            runtime_root = final_dir.parent
            if self._models_dir is not None:
                storage_folder = Path(self._models_dir).expanduser()
                temp_root = storage_folder / "tmp"
            elif runtime_root.name == "runtimes":
                # ``<folder>/runtimes`` keeps caches and temp files in <folder>.
                storage_folder = runtime_root.parent
                temp_root = storage_folder / "tmp"
            else:
                storage_folder = Path(resolve_active_model_folder()).expanduser()
                # An explicit runtimes folder on another drive keeps its temp
                # files beside it so the final atomic move stays on one device.
                temp_root = runtime_root / ".tmp"
        temp_dir = temp_root / f".{engine.id}.tmp-{uuid.uuid4().hex[:8]}"
        final_dir.mkdir(parents=True, exist_ok=True)
        log_path = final_dir / "logs" / "install.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")
        env.setdefault("UV_LINK_MODE", "copy")
        env.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        try:
            temp_root.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        uv_cache = storage_folder / "cache" / "uv"
        hf_home = storage_folder / "huggingface"
        hf_hub_cache = hf_home / "hub"
        env["UV_CACHE_DIR"] = str(uv_cache)
        env["PIP_CACHE_DIR"] = str(uv_cache)
        env["TMPDIR"] = str(temp_root)
        env["TEMP"] = str(temp_root)
        env["TMP"] = str(temp_root)
        env["HF_HOME"] = str(hf_home)
        env["HF_HUB_CACHE"] = str(hf_hub_cache)
        env["HUGGINGFACE_HUB_CACHE"] = str(hf_hub_cache)
        env["TRANSFORMERS_CACHE"] = str(hf_hub_cache)
        # A host pyproject.toml must never constrain an isolated engine venv.
        env["UV_NO_CONFIG"] = "1"
        native_runtime = str(getattr(engine.runtime, "native_runtime", "") or "").strip()
        if native_runtime:
            return self._install_native_runtime(
                engine,
                final_dir=final_dir,
                temp_root=temp_root,
                log_path=log_path,
                progress=reporter,
                cancel_event=cancel_event,
                started=started,
            )
        try:
            with open(log_path, "a", encoding="utf-8") as log_handle:
                log_handle.write(
                    f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} installing "
                    f"{engine.name} {engine.version} ===\n"
                )
                _log.info(
                    "Installing %s %s runtime (Python %s)",
                    engine.name,
                    engine.version,
                    engine.runtime.python,
                )
                temp_dir.mkdir(parents=True, exist_ok=False)
                reporter(0.02, f"Creating isolated Python {engine.runtime.python}")
                python_path = self._create_venv(
                    engine,
                    temp_dir,
                    env=env,
                    log_handle=log_handle,
                    progress=reporter,
                    cancel_event=cancel_event,
                    start=0.02,
                    span=0.10,
                )

                build_constraints = temp_dir / "build-constraints.txt"
                build_constraints.write_text(_BUILD_CONSTRAINTS, encoding="utf-8")
                constraints = None
                if engine.runtime.torch:
                    constraints = temp_dir / "constraints.txt"
                    constraints.write_text(
                        f"torch=={engine.runtime.torch}\n"
                        f"torchaudio=={engine.runtime.torch}\n",
                        encoding="utf-8",
                    )
                    reporter(0.14, f"Installing PyTorch {engine.runtime.torch} ({report.preferred_torch_index})")
                    _log.info(
                        "Installing PyTorch %s (%s) for %s",
                        engine.runtime.torch,
                        report.preferred_torch_index,
                        engine.name,
                    )
                    self._pip_install(
                        engine,
                        python_path,
                        [f"torch=={engine.runtime.torch}", f"torchaudio=={engine.runtime.torch}"],
                        index_url=report.preferred_torch_index
                        if report.preferred_torch_index.startswith("http")
                        else "",
                        constraints=constraints,
                        cwd=None,
                        env=env,
                        log_handle=log_handle,
                        progress=reporter,
                        cancel_event=cancel_event,
                        start=0.14,
                        span=0.28,
                        build_constraints=build_constraints,
                    )

                source_dir: Optional[Path] = None
                if engine.runtime.git_url:
                    source_dir = temp_dir / "source"
                    reporter(0.45, f"Downloading {engine.name} inference code")
                    self._clone_source(
                        engine,
                        source_dir,
                        env=env,
                        log_handle=log_handle,
                        progress=reporter,
                        cancel_event=cancel_event,
                    )
                    self._fetch_extra_sources(
                        engine,
                        source_dir,
                        temp_dir,
                        progress=reporter,
                        cancel_event=cancel_event,
                    )

                packages = list(engine.runtime.packages)
                for requirements in engine.runtime.requirements_files:
                    if source_dir is None:
                        continue
                    requirement_path = source_dir / requirements
                    if requirement_path.is_file():
                        packages.append(f"-r {requirement_path}")
                if source_dir is not None and bool(
                    self._source_option(engine, "editable_install", False)
                ):
                    packages.append(f"-e {source_dir}")
                elif (
                    source_dir is not None
                    and not engine.runtime.packages
                    and not engine.runtime.requirements_files
                ):
                    packages.append(str(source_dir))
                if packages:
                    reporter(0.58, f"Installing pinned packages for {engine.name}")
                    _log.info("Installing pinned packages for %s", engine.name)
                    self._pip_install(
                        engine,
                        python_path,
                        packages,
                        index_url="",
                        constraints=constraints,
                        cwd=source_dir,
                        env=env,
                        log_handle=log_handle,
                        progress=reporter,
                        cancel_event=cancel_event,
                        start=0.58,
                        span=0.28,
                        build_constraints=build_constraints,
                    )

                if engine.runtime.optional_packages and hardware.cuda_available:
                    for optional_pkg in engine.runtime.optional_packages:
                        if cancel_event is not None and cancel_event.is_set():
                            raise RuntimeInstallCancelled("Runtime install cancelled.")
                        try:
                            log_handle.write(
                                f"Trying optional prebuilt wheel: {optional_pkg}\n"
                            )
                            log_handle.flush()
                            self._pip_install(
                                engine,
                                python_path,
                                ["--only-binary", ":all:", optional_pkg],
                                index_url="",
                                constraints=constraints,
                                cwd=source_dir,
                                env=env,
                                log_handle=log_handle,
                                progress=reporter,
                                cancel_event=cancel_event,
                                start=0.86,
                                span=0.03,
                                build_constraints=build_constraints,
                            )
                        except RuntimeInstallCancelled:
                            raise
                        except Exception as exc:
                            log_handle.write(
                                f"Optional package {optional_pkg} skipped "
                                f"(no prebuilt wheel available: {exc}). "
                                f"PyTorch built-in attention will be used.\n"
                            )
                            log_handle.flush()

                reporter(0.90, "Running runtime self-test")
                _log.info("Running runtime self-test for %s", engine.name)
                self._self_test(
                    engine,
                    python_path,
                    temp_dir,
                    env,
                    log_handle,
                    cancel_event=cancel_event,
                )
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeInstallCancelled("Runtime install cancelled.")

                marker = {
                    "engine_id": engine.id,
                    "engine_version": engine.version,
                    "python_path": str(self._venv_python(final_dir)),
                    # The relative location keeps the runtime usable after the
                    # models folder moves to another drive.
                    "python_relpath": os.path.relpath(
                        self._venv_python(final_dir), final_dir
                    ),
                    "torch_index": report.preferred_torch_index,
                    "source_dir": str(final_dir / "source") if source_dir is not None else "",
                    "python_version": engine.runtime.python,
                    "installed_at": time.time(),
                    "packages": [p for p in engine.runtime.packages],
                    "torch": engine.runtime.torch,
                    "self_test": {"ok": True, "duration_seconds": round(time.monotonic() - started, 1)},
                }
                write_json(temp_dir / "abogen-runtime.json", marker, indent=2)

            # Activate atomically. The weights folder is never touched here.
            # Any resident worker still has files mapped from the old runtime,
            # so unload it before the directory is replaced.
            self._release_engine_workers(engine.id)
            backup = final_dir.with_name(f".{engine.id}.old-{uuid.uuid4().hex[:6]}")
            if final_dir.exists():
                os.replace(final_dir, backup)
            try:
                os.replace(temp_dir, final_dir)
            except Exception:
                if backup.exists():
                    os.replace(backup, final_dir)
                raise
            shutil.rmtree(backup, ignore_errors=True)
            _log.info("%s runtime is ready", engine.name)
            reporter(1.0, f"{engine.name} runtime is ready")
            return self.status(engine.id)
        except RuntimeInstallCancelled:
            _log.warning("Runtime install cancelled for %s", engine.name)
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise
        except Exception as exc:
            shutil.rmtree(temp_dir, ignore_errors=True)
            tail = self._log_tail(log_path)
            _log.error("Runtime install failed for %s: %s", engine.name, exc)
            if tail:
                _log.error("Last log lines for %s: %s", engine.name, tail)
            if tail and tail not in str(exc):
                raise RuntimeError(f"{exc} Last log lines: {tail}") from exc
            raise
        finally:
            # Every temporary artifact lives inside ``temp_dir``: the partially
            # built venv, the checkout and the ``source-part-*.tar.gz``
            # archives. On success it was moved to ``final_dir``, so this only
            # removes leftovers after a failure, cancellation or interruption.
            # ``logs/install.log`` stays behind for diagnostics.
            shutil.rmtree(temp_dir, ignore_errors=True)
            with self._lock:
                self._installing.discard(engine.id)

    def _install_native_runtime(
        self,
        engine: EngineManifest,
        *,
        final_dir: Path,
        temp_root: Path,
        log_path: Path,
        progress: Callable[[float, str], None],
        cancel_event: Optional[threading.Event],
        started: float,
    ) -> RuntimeStatus:
        """Install a prebuilt native runtime and write its marker file."""
        last_message = {"value": ""}

        def _native_progress(ratio: float, message: str) -> None:
            progress(ratio, message)
            text = str(message or "").strip()
            if text and text != last_message["value"]:
                last_message["value"] = text
                _log.info("Models [%s] %s", engine.id, text)

        try:
            _log.info(
                "Installing %s %s native runtime",
                engine.name,
                engine.version,
            )
            with open(log_path, "a", encoding="utf-8") as log_handle:
                log_handle.write(
                    f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} installing "
                    f"{engine.name} {engine.version} native runtime ===\n"
                )
                _native_progress(0.02, f"Downloading the {engine.name} native runtime")
                try:
                    binary = install_audiocpp_runtime(
                        final_dir,
                        temp_root=temp_root,
                        progress=_native_progress,
                        cancel_event=cancel_event,
                        log_handle=log_handle,
                    )
                except AudioCppInstallCancelled as exc:
                    raise RuntimeInstallCancelled(str(exc)) from exc
                devices: List[Dict[str, Any]] = []
                try:
                    devices = probe_audiocpp_devices(binary)
                except Exception as exc:
                    log_handle.write(f"Device probe failed: {exc}\n")
                    log_handle.flush()
                    _log.warning(
                        "Device probe failed for %s: %s", engine.name, exc
                    )
                selection: Dict[str, Any] = {}
                if devices:
                    backend, index, name = select_audiocpp_device(devices)
                    selection = {"backend": backend, "device": index, "name": name}
                marker = {
                    "engine_id": engine.id,
                    "engine_version": engine.version,
                    "native_runtime": "audiocpp",
                    "binary_path": str(binary),
                    "devices": devices,
                    "device": selection,
                    "installed_at": time.time(),
                    "self_test": {
                        "ok": True,
                        "duration_seconds": round(time.monotonic() - started, 1),
                    },
                }
                write_json(final_dir / "abogen-runtime.json", marker, indent=2)
            _log.info("%s runtime is ready", engine.name)
            progress(1.0, f"{engine.name} runtime is ready")
            return self.status(engine.id)
        except RuntimeInstallCancelled:
            _log.warning("Runtime install cancelled for %s", engine.name)
            raise
        except Exception as exc:
            _log.error("Runtime install failed for %s: %s", engine.name, exc)
            raise
        finally:
            with self._lock:
                self._installing.discard(engine.id)

    def _self_test(
        self,
        engine: EngineManifest,
        python_path: Path,
        root: Path,
        env: Dict[str, str],
        log_handle: Any,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        """Import the pinned modules and run a tiny operation in the runtime."""
        if not _interpreter_usable(Path(python_path)):
            # A zero-byte interpreter would fail with a confusing OSError from
            # the OS; report the real problem instead.
            raise RuntimeError(
                f"The Python interpreter for {engine.name} is missing or empty. "
                "Repair the runtime."
            )
        test_env = dict(env)
        test_env["PYTHONPATH"] = self._python_path(root, test_env)
        args = [str(python_path), "-m", "abogen.tts_plugin.worker", "--self-test", "--engine", engine.id]
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeInstallCancelled("Runtime install cancelled.")
        proc = self._popen(
            args,
            cwd=str(_REPO_ROOT),
            env=test_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        with self._lock:
            self._processes[engine.id] = proc
        output = ""
        deadline = time.monotonic() + 600.0
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    self._terminate(proc)
                    self._reap(proc)
                    raise RuntimeInstallCancelled("Runtime install cancelled.")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._terminate(proc)
                    self._reap(proc)
                    output = "self-test timed out"
                    break
                try:
                    output, _ = proc.communicate(timeout=min(0.5, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            with self._lock:
                if self._processes.get(engine.id) is proc:
                    self._processes.pop(engine.id, None)
        output = output or ""
        log_handle.write(output + "\n")
        log_handle.flush()
        for line in output.splitlines():
            if line.strip():
                _log.info("[%s self-test] %s", engine.id, line.strip())
        if proc.returncode != 0:
            tail = "\n".join(output.strip().splitlines()[-8:])
            raise RuntimeError(
                f"The self-test for {engine.name} failed. The runtime was not activated. "
                f"Details: {tail or 'see the installation log'}"
            )

    def _python_path(self, runtime_root: Path, env: Optional[Dict[str, str]] = None) -> str:
        parts = [str(_REPO_ROOT)]
        source = runtime_root / "source"
        if source.is_dir():
            parts.append(str(source))
        existing = (env or {}).get("PYTHONPATH", "")
        if existing:
            parts.append(existing)
        return os.pathsep.join(parts)

    def worker_environment(self, engine_id: str, *, offline: bool = True) -> Dict[str, str]:
        """Return the environment for a worker process, offline by default."""
        root = self.locate_runtime_dir(engine_id) or self.runtime_dir(engine_id)
        env = dict(os.environ)
        env["PYTHONPATH"] = self._python_path(root, env)
        # The worker runs in an isolated venv without the app's dependencies;
        # pin the settings directory so designed/cloned voices resolve to the
        # same folder the UI writes, never a fallback home directory.
        from abogen.domain.model_paths import resolve_settings_dir

        env.setdefault("ABOGEN_SETTINGS_DIR", str(resolve_settings_dir()))
        hf_home = resolve_hf_home()
        hf_hub_cache = resolve_hf_hub_cache()
        env["HF_HOME"] = str(hf_home)
        env["HF_HUB_CACHE"] = str(hf_hub_cache)
        env["HUGGINGFACE_HUB_CACHE"] = str(hf_hub_cache)
        env["TRANSFORMERS_CACHE"] = str(hf_hub_cache)
        env["PYTHONUNBUFFERED"] = "1"
        # Keep glibc's allocator arenas bounded so a disposed worker returns
        # its host RAM promptly instead of holding per-thread arenas.
        if sys.platform.startswith("linux"):
            env.setdefault("MALLOC_ARENA_MAX", "2")
        env["TOKENIZERS_PARALLELISM"] = "false"
        env["HF_HUB_DISABLE_TELEMETRY"] = "1"
        env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
        env["TQDM_DISABLE"] = "1"
        env["TRANSFORMERS_VERBOSITY"] = "error"
        # Some engines (OmniVoice) ask transformers for the kernels-community
        # rotary implementation, which tries to fetch a custom kernel from the
        # Hub. The standard PyTorch rotary path works offline, so keep it on.
        env["USE_HUB_KERNELS"] = "OFF"
        # Reduce PyTorch CUDA allocator fragmentation on Linux CUDA workers
        # (unsupported on Windows and ROCm, so guard strictly).
        if (
            sys.platform.startswith("linux")
            and not env.get("ROCM_HOME")
            and not env.get("HIP_VISIBLE_DEVICES")
        ):
            env.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
        # Workers outlive a crashed app; let them notice their parent is gone
        # instead of holding GPU memory forever.
        env["ABOGEN_PARENT_PID"] = str(os.getpid())
        host_spacy = _discover_host_spacy_models()
        if host_spacy:
            env["ABOGEN_HOST_SPACY_MODELS"] = json.dumps(host_spacy)
        if offline:
            env["HF_HUB_OFFLINE"] = "1"
            env["TRANSFORMERS_OFFLINE"] = "1"
            env["HF_DATASETS_OFFLINE"] = "1"
        return env

    def repair(
        self,
        engine_id: str,
        *,
        progress: Optional[Callable[[float, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> RuntimeStatus:
        """Reinstall the runtime without touching downloaded weights."""
        return self.install(engine_id, progress=progress, cancel_event=cancel_event)

    @staticmethod
    def _release_engine_workers(engine_id: str) -> bool:
        """Unload resident models for ``engine_id`` before touching its files.

        A worker keeps the runtime's modules mapped, so replacing or deleting
        the directory under it leaves a live process running from a deleted
        tree. Residency is optional (unit tests install runtimes without it),
        so any import or inspection failure counts as nothing to unload.
        Returns False only when a loaded entry is still held by an active
        lease, which is the caller's signal to refuse a removal.
        """
        try:
            from abogen.application.engines.residency import get_residency_manager

            manager = get_residency_manager()
            manager.unload(engine_id=engine_id)
            status = manager.status()
        except Exception:
            return True
        entries = status.get("loaded_models") if isinstance(status, dict) else None
        for entry in entries or ():
            if isinstance(entry, dict):
                entry_engine = entry.get("engine_id")
            else:
                entry_engine = getattr(entry, "engine_id", "")
            if str(entry_engine or "") == engine_id:
                return False
        return True

    def remove(self, engine_id: str) -> bool:
        """Remove only the runtime directory; weights stay installed."""
        with self._lock:
            proc = self._processes.get(engine_id)
            if proc is not None:
                self._terminate(proc)
        if not self._release_engine_workers(engine_id):
            # A model is still in use; deleting the runtime would break it.
            return False
        targets: List[Path] = []
        located = self.locate_runtime_dir(engine_id)
        if located is not None:
            targets.append(located)
        primary = self.runtime_dir(engine_id)
        if not any(_same_runtime_path(primary, item) for item in targets):
            targets.append(primary)
        removed = False
        for target in targets:
            if not target.exists():
                continue
            # Keep the last installation log for the user, outside the removed tree.
            log_dir = target.parent / "logs"
            try:
                log_dir.mkdir(parents=True, exist_ok=True)
                log = target / "logs" / "install.log"
                if log.is_file():
                    shutil.copy2(log, log_dir / f"{engine_id}-install.log")
            except OSError:
                pass
            shutil.rmtree(target, ignore_errors=True)
            removed = removed or not target.exists()
        return removed

    def move_runtime(
        self,
        engine_id: str,
        target_folder: Path,
        *,
        progress: Optional[Callable[[float, str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> RuntimeStatus:
        """Move an installed runtime to ``<target_folder>/runtimes`` safely."""
        engine = get_engine(engine_id)
        if engine is None:
            raise ValueError(f"Unknown engine: {engine_id}")
        source = self.locate_runtime_dir(engine.id) or self.runtime_dir(engine.id)
        if not source.exists():
            raise RuntimeError(f"No installed runtime was found for {engine.name}.")
        target = Path(target_folder).expanduser().resolve()
        target_root = target / "runtimes"
        destination = target_root / "".join(
            ch for ch in engine.id if ch.isalnum() or ch in "_-"
        )
        if _same_runtime_path(source, destination):
            return self.status(engine.id)

        reporter = progress or (lambda ratio, message: None)
        staging = target / "tmp" / f".move-runtime-{engine.id}"
        shutil.rmtree(staging, ignore_errors=True)
        staging.parent.mkdir(parents=True, exist_ok=True)
        try:
            reporter(0.1, "Copying runtime")
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeInstallCancelled("Moving the runtime was cancelled.")
            shutil.copytree(source, staging, symlinks=False)
            reporter(0.7, "Verifying runtime")
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeInstallCancelled("Moving the runtime was cancelled.")
            marker = staging / "abogen-runtime.json"
            if not marker.is_file():
                raise RuntimeError("The copied runtime has no marker file.")
            try:
                data = json.loads(marker.read_text(encoding="utf-8"))
            except Exception as exc:
                raise RuntimeError(f"The copied runtime marker is unreadable: {exc}") from exc
            python_path = Path(str(data.get("python_path") or ""))
            # The interpreter path is inside the moved tree; check the staged
            # copy, then rewrite the marker to the final location.
            relative = None
            try:
                relative = python_path.relative_to(source)
            except ValueError:
                relative = None
            staged_python = staging / relative if relative is not None else python_path
            if not staged_python.is_file():
                raise RuntimeError("The copied runtime has no Python interpreter.")
            if relative is not None:
                python_path = destination / relative
            data["python_path"] = str(python_path)
            source_dir = str(data.get("source_dir") or "")
            if source_dir:
                try:
                    rel_source = Path(source_dir).relative_to(source)
                    data["source_dir"] = str(destination / rel_source)
                except ValueError:
                    pass
            write_json(marker, data, indent=2)

            if destination.exists():
                shutil.rmtree(destination, ignore_errors=True)
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging, destination)
            self._extra_runtime_roots.add(target_root)
            if not _same_runtime_path(source, destination):
                shutil.rmtree(source, ignore_errors=True)
            reporter(1.0, "Runtime moved")
            return self.status(engine.id)
        except RuntimeInstallCancelled:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        except Exception:
            shutil.rmtree(staging, ignore_errors=True)
            raise

    def cancel(self, engine_id: str) -> bool:
        """Terminate an in-progress runtime install."""
        with self._lock:
            proc = self._processes.get(engine_id)
        if proc is None:
            return False
        self._terminate(proc)
        return True

    def probe(self, engine_id: str) -> Dict[str, Any]:
        """Run the import self-test against an already installed runtime."""
        status = self.status(engine_id)
        if not status.installed:
            return {"ok": False, "message": status.reason or "Runtime is not installed."}
        engine = get_engine(engine_id)
        if engine is None:
            return {"ok": False, "message": "Unknown engine."}
        native_runtime = str(getattr(engine.runtime, "native_runtime", "") or "").strip()
        if native_runtime:
            binary: Optional[Path] = None
            if status.binary_path:
                binary = Path(status.binary_path)
            if binary is None or not binary.is_file():
                root = self.locate_runtime_dir(engine.id) or self.runtime_dir(engine.id)
                binary = find_installed_audiocpp_binary(root)
            if binary is None or not binary.is_file():
                return {"ok": False, "message": "The native runtime binary is missing. Use Repair."}
            try:
                devices = probe_audiocpp_devices(binary)
            except Exception as exc:
                return {"ok": False, "message": str(exc) or "The native runtime probe failed."}
            backend, index, name = select_audiocpp_device(devices)
            if devices:
                message = (
                    f"Native runtime is working. Using {backend.upper()} device "
                    f"{index} ({name})."
                )
            else:
                message = "Native runtime is working. No GPU device was listed; the CPU will be used."
            return {"ok": True, "message": message, "devices": devices}
        env = self.worker_environment(engine.id, offline=False)
        args = [
            status.python_path,
            "-m",
            "abogen.tts_plugin.worker",
            "--self-test",
            "--engine",
            engine.id,
        ]
        proc = self._popen(
            args,
            cwd=str(_REPO_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            output, _ = proc.communicate(timeout=300)
        except subprocess.TimeoutExpired:
            self._terminate(proc)
            return {"ok": False, "message": "Runtime self-test timed out."}
        if proc.returncode != 0:
            return {
                "ok": False,
                "message": (output or "Self-test failed.").strip().splitlines()[-1][:400],
                "log": str(self.log_path(engine.id)),
            }
        return {"ok": True, "message": "Runtime imports and tiny operations succeeded."}


_MANAGER: Optional[RuntimeManager] = None
_MANAGER_LOCK = threading.Lock()


def get_runtime_manager() -> RuntimeManager:
    """Return the process-wide runtime manager."""
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = RuntimeManager()
        return _MANAGER


def reset_runtime_manager() -> None:
    """Reset the process-wide manager (tests)."""
    global _MANAGER
    with _MANAGER_LOCK:
        _MANAGER = None


__all__ = [
    "CompatibilityReport",
    "HardwareReport",
    "RUNTIME_STATE_BROKEN",
    "RUNTIME_STATE_INSTALLED",
    "RUNTIME_STATE_INSTALLING",
    "RUNTIME_STATE_NOT_INSTALLED",
    "RuntimeInstallCancelled",
    "RuntimeManager",
    "RuntimeStatus",
    "detect_hardware",
    "get_runtime_manager",
    "reset_hardware_cache",
    "reset_runtime_manager",
]
