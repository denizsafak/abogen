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
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from abogen.domain.engine_manifest import EngineManifest, RuntimeManifest, get_engine
from abogen.domain.model_paths import (
    format_size_bytes,
    has_configured_model_folder,
    load_configured_model_folders,
    resolve_active_model_folder,
    resolve_hf_home,
    resolve_hf_hub_cache,
    resolve_runtimes_dir,
    resolve_settings_dir,
)

RUNTIME_STATE_NOT_INSTALLED = "not_installed"
RUNTIME_STATE_INSTALLING = "installing"
RUNTIME_STATE_INSTALLED = "installed"
RUNTIME_STATE_BROKEN = "broken"

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _same_runtime_path(first: Path, second: Path) -> bool:
    try:
        return Path(first).expanduser().resolve() == Path(second).expanduser().resolve()
    except OSError:
        return str(first) == str(second)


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
    apple_silicon: bool = False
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


def detect_hardware(*, disk_probe: Optional[Path] = None) -> HardwareReport:
    """Detect OS, memory, disk and NVIDIA/Apple accelerator details safely."""
    system = sys.platform
    machine = platform.machine().lower()
    cpu_count = max(1, int(os.cpu_count() or 1))
    ram_gb = 0.0
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        ram_gb = round(float(pages * page_size) / (1024**3), 1)
    except (ValueError, OSError, AttributeError):
        ram_gb = 0.0
    disk_free = _probe_disk_free(Path(disk_probe or resolve_active_model_folder()))

    cuda_available = False
    cuda_name = ""
    driver = ""
    vram = 0.0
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

    apple = system == "darwin" and machine in {"arm64", "aarch64"}
    return HardwareReport(
        system=system,
        machine=machine,
        python_version=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        cpu_count=cpu_count,
        ram_gb=ram_gb,
        disk_free_bytes=disk_free,
        cuda_available=cuda_available,
        cuda_device_name=cuda_name,
        cuda_driver_version=driver,
        cuda_vram_gb=vram,
        apple_silicon=apple,
        uv_available=shutil.which("uv") is not None,
    )


def _driver_major(version: str) -> int:
    try:
        return int(str(version).split(".")[0])
    except (TypeError, ValueError):
        return 0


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
                key = str(candidate.expanduser().resolve())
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
        if self._hardware is None or refresh:
            report = detect_hardware(disk_probe=probe)
            self._hardware = report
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
        python_path = Path(str(data.get("python_path") or ""))
        if not python_path.is_file():
            return RuntimeStatus(
                engine_id=engine.id,
                state=RUNTIME_STATE_BROKEN,
                installed=False,
                python_path=str(python_path),
                log_path=str(log) if log.is_file() else "",
                reason="Runtime interpreter is missing. Use Repair.",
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

    # -- compatibility -------------------------------------------------

    def _torch_index(self, hardware: HardwareReport) -> Tuple[str, str]:
        """Return ``(index_url, label)`` for the matching PyTorch build."""
        if hardware.apple_silicon:
            return "", "Apple Silicon (default wheel)"
        if hardware.cuda_available:
            major = _driver_major(hardware.cuda_driver_version)
            if major and major < 525:
                return "", "CPU (NVIDIA driver is too old)"
            if hardware.system == "win32":
                return "https://download.pytorch.org/whl/cu126", "CUDA 12.6"
            return "https://download.pytorch.org/whl/cu128", "CUDA 12.8"
        if hardware.system == "linux" or hardware.system == "win32":
            return "https://download.pytorch.org/whl/cpu", "CPU"
        return "", "CPU"

    def compatibility(self, engine_id: str) -> CompatibilityReport:
        engine = get_engine(engine_id)
        if engine is None:
            return CompatibilityReport(
                engine_id=engine_id,
                compatible=False,
                reasons=["Unknown engine."],
            )
        runtime = engine.runtime
        hardware = self.hardware(refresh=True)
        reasons: List[str] = []
        warnings: List[str] = []
        index_url, torch_label = self._torch_index(hardware)

        if runtime.platforms and hardware.system not in runtime.platforms:
            reasons.append(
                f"{engine.name} supports {', '.join(runtime.platforms)} only; "
                f"this computer runs {hardware.system}."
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
        if runtime.optional_packages:
            warnings.append(
                "Optional speed-ups are not installed automatically: "
                + ", ".join(runtime.optional_packages)
                + "."
            )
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
                        index += 1
                        progress(min(0.97, start + span * (1.0 - 0.9 / (index + 2))), line[:180])
                    if cancel_event is not None and cancel_event.is_set():
                        self._terminate(proc)
                        raise RuntimeInstallCancelled("Runtime install cancelled.")
            return int(proc.wait(timeout=1800))
        finally:
            with self._lock:
                self._processes.pop(engine_id, None)

    def _terminate(self, proc: subprocess.Popen[str]) -> None:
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
        if not python_path.is_file():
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
    ) -> None:
        if not packages:
            return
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
        if constraints is not None:
            args.extend(["-c", str(constraints)])
        for package in packages:
            # Requirement-file entries are stored as "-r <path>"; pip needs the
            # flag and the path as separate arguments.
            text = str(package).strip()
            if text.startswith("-r "):
                args.extend(["-r", text[3:].strip()])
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
        if target is not None:
            final_dir = target / "runtimes" / "".join(
                ch for ch in engine.id if ch.isalnum() or ch in "_-"
            )
            temp_root = target / "tmp"
            self._extra_runtime_roots.add(target / "runtimes")
        else:
            final_dir = self.runtime_dir(engine.id)
            temp_root = self.runtimes_dir
        temp_dir = temp_root / f".{engine.id}.tmp-{uuid.uuid4().hex[:8]}"
        final_dir.mkdir(parents=True, exist_ok=True)
        log_path = final_dir / "logs" / "install.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env.setdefault("PIP_DISABLE_PIP_VERSION_CHECK", "1")
        env.setdefault("UV_LINK_MODE", "copy")
        env.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        if target is not None:
            # Nothing large may land on the system drive when a removable or
            # secondary drive was chosen for model storage.
            try:
                temp_root.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            env["UV_CACHE_DIR"] = str(target / "uv-cache")
            env["PIP_CACHE_DIR"] = str(target / "uv-cache")
            env["TMPDIR"] = str(temp_root)
            env["TEMP"] = str(temp_root)
            env["TMP"] = str(temp_root)
            hf_home = target / "huggingface"
            hf_hub_cache = hf_home / "hub"
        else:
            if has_configured_model_folder():
                uv_cache = resolve_active_model_folder() / "uv-cache"
                env["UV_CACHE_DIR"] = str(uv_cache)
                env["PIP_CACHE_DIR"] = str(uv_cache)
            hf_home = resolve_hf_home()
            hf_hub_cache = resolve_hf_hub_cache()
        env["HF_HOME"] = str(hf_home)
        env["HF_HUB_CACHE"] = str(hf_hub_cache)
        env["HUGGINGFACE_HUB_CACHE"] = str(hf_hub_cache)
        env["TRANSFORMERS_CACHE"] = str(hf_hub_cache)
        try:
            with open(log_path, "a", encoding="utf-8") as log_handle:
                log_handle.write(
                    f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} installing "
                    f"{engine.name} {engine.version} ===\n"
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

                constraints = None
                if engine.runtime.torch:
                    constraints = temp_dir / "constraints.txt"
                    constraints.write_text(
                        f"torch=={engine.runtime.torch}\n"
                        f"torchaudio=={engine.runtime.torch}\n",
                        encoding="utf-8",
                    )
                    reporter(0.14, f"Installing PyTorch {engine.runtime.torch} ({report.preferred_torch_index})")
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
                    )

                source_dir: Optional[Path] = None
                if engine.runtime.git_url:
                    git = shutil.which("git")
                    if not git:
                        raise RuntimeError(
                            f"Git is required to install {engine.name}, but git was not found."
                        )
                    source_dir = temp_dir / "source"
                    reporter(0.45, f"Downloading {engine.name} inference code")
                    rc = self._run(
                        engine.id,
                        [git, "clone", "--depth", "1", engine.runtime.git_url, str(source_dir)],
                        cwd=None,
                        env=env,
                        log_handle=log_handle,
                        progress=reporter,
                        cancel_event=cancel_event,
                        start=0.45,
                        span=0.10,
                    )
                    if rc != 0:
                        raise RuntimeError(
                            f"Could not download {engine.name} from {engine.runtime.git_url}."
                        )

                packages = list(engine.runtime.packages)
                for requirements in engine.runtime.requirements_files:
                    if source_dir is None:
                        continue
                    requirement_path = source_dir / requirements
                    if requirement_path.is_file():
                        packages.append(f"-r {requirement_path}")
                if source_dir is not None and not engine.runtime.packages and not engine.runtime.requirements_files:
                    packages.append(str(source_dir))
                if packages:
                    reporter(0.58, f"Installing pinned packages for {engine.name}")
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
                        span=0.30,
                    )

                reporter(0.90, "Running runtime self-test")
                self._self_test(engine, python_path, temp_dir, env, log_handle)
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeInstallCancelled("Runtime install cancelled.")

                marker = {
                    "engine_id": engine.id,
                    "engine_version": engine.version,
                    "python_path": str(self._venv_python(final_dir)),
                    "source_dir": str(final_dir / "source") if source_dir is not None else "",
                    "python_version": engine.runtime.python,
                    "installed_at": time.time(),
                    "packages": [p for p in engine.runtime.packages],
                    "torch": engine.runtime.torch,
                    "self_test": {"ok": True, "duration_seconds": round(time.monotonic() - started, 1)},
                }
                (temp_dir / "abogen-runtime.json").write_text(
                    json.dumps(marker, indent=2), encoding="utf-8"
                )

            # Activate atomically. The weights folder is never touched here.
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
            reporter(1.0, f"{engine.name} runtime is ready")
            return self.status(engine.id)
        except RuntimeInstallCancelled:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise
        except Exception as exc:
            shutil.rmtree(temp_dir, ignore_errors=True)
            tail = self._log_tail(log_path)
            if tail and tail not in str(exc):
                raise RuntimeError(f"{exc} Last log lines: {tail}") from exc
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
    ) -> None:
        """Import the pinned modules and run a tiny operation in the runtime."""
        test_env = dict(env)
        test_env["PYTHONPATH"] = self._python_path(root, test_env)
        args = [str(python_path), "-m", "abogen.tts_plugin.worker", "--self-test", "--engine", engine.id]
        proc = self._popen(
            args,
            cwd=str(_REPO_ROOT),
            env=test_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        output = ""
        try:
            output, _ = proc.communicate(timeout=600)
        except subprocess.TimeoutExpired:
            self._terminate(proc)
            output = "self-test timed out"
        log_handle.write(output + "\n")
        log_handle.flush()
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
        env["TOKENIZERS_PARALLELISM"] = "false"
        env["HF_HUB_DISABLE_TELEMETRY"] = "1"
        env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
        env["TQDM_DISABLE"] = "1"
        env["TRANSFORMERS_VERBOSITY"] = "error"
        # Some engines (OmniVoice) ask transformers for the kernels-community
        # rotary implementation, which tries to fetch a custom kernel from the
        # Hub. The standard PyTorch rotary path works offline, so keep it on.
        env["USE_HUB_KERNELS"] = "OFF"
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

    def remove(self, engine_id: str) -> bool:
        """Remove only the runtime directory; weights stay installed."""
        with self._lock:
            proc = self._processes.get(engine_id)
            if proc is not None:
                self._terminate(proc)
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
            marker.write_text(json.dumps(data, indent=2), encoding="utf-8")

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
    "reset_runtime_manager",
]
