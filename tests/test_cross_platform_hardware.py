"""Cross-platform hardware probes, accelerator routing and worker isolation.

These contracts cover the platforms that are easy to regress because they are
not the developer's machine: Windows RAM reporting, Blackwell (``sm_120``)
wheels, AMD ROCm, Intel XPU, Apple Silicon, and CPU workers on a GPU box.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from abogen.application.engines import residency as residency_module
from abogen.application.engines import runtime_manager as runtime_module
from abogen.application.engines.runtime_manager import (
    RUNTIME_STATE_INSTALLED,
    CompatibilityReport,
    HardwareReport,
    RuntimeManager,
)
from abogen.application.engines.service import _compute_routing, _variant_runs_here
from abogen.domain.device import select_device
from abogen.domain.engine_manifest import get_engine
from abogen.tts_plugin import worker_client
from abogen.tts_plugin.worker_client import WorkerProcess

_MIB = 1024 * 1024


def _hardware(**overrides: Any) -> HardwareReport:
    values: dict[str, Any] = {
        "system": "linux",
        "machine": "x86_64",
        "python_version": "3.12.8",
        "cpu_count": 8,
        "ram_gb": 32.0,
        "disk_free_bytes": 10**12,
        "uv_available": True,
    }
    values.update(overrides)
    return HardwareReport(**values)


def _manager(tmp_path: Path, hardware: HardwareReport | None = None) -> RuntimeManager:
    return RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=hardware or _hardware(),
    )


def _compat(engine_id: str = "kokoro") -> CompatibilityReport:
    return CompatibilityReport(engine_id=engine_id, compatible=True)


# ---------------------------------------------------------------------------
# Hardware report fields and RAM detection
# ---------------------------------------------------------------------------


def test_hardware_report_serializes_accelerator_fields() -> None:
    report = _hardware(
        cuda_compute_capability="12.0",
        rocm_available=True,
        rocm_device_name="AMD Radeon RX 7900 XTX",
        xpu_available=True,
        xpu_device_name="Intel Arc A770",
        vulkan_available=True,
    )
    payload = report.to_dict()
    assert payload["cuda_compute_capability"] == "12.0"
    assert payload["rocm_device_name"] == "AMD Radeon RX 7900 XTX"
    assert payload["xpu_available"] is True
    assert payload["xpu_device_name"] == "Intel Arc A770"
    assert payload["vulkan_available"] is True


def test_windows_ram_detection_never_reports_zero(monkeypatch) -> None:
    """Windows has no os.sysconf; the Windows API must fill in the RAM total."""
    monkeypatch.setattr(runtime_module, "_ram_from_psutil", lambda: 0)

    class _Kernel32:
        def GlobalMemoryStatusEx(self, pointer):  # noqa: N802 - Windows API name
            pointer._obj.ullTotalPhys = 32 * 1024**3
            return 1

    import ctypes

    monkeypatch.setattr(
        ctypes,
        "windll",
        SimpleNamespace(kernel32=_Kernel32()),
        raising=False,
    )
    monkeypatch.delattr(runtime_module.os, "sysconf", raising=False)

    assert runtime_module._detect_ram_gb() == pytest.approx(32.0)


def test_detect_hardware_windows_reports_nonzero_ram(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(runtime_module.sys, "platform", "win32")
    monkeypatch.setattr(runtime_module.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(runtime_module.shutil, "which", lambda name: None)
    monkeypatch.setattr(runtime_module, "_ram_from_psutil", lambda: 0)
    monkeypatch.setattr(runtime_module, "_ram_from_windows_api", lambda: 16 * 1024**3)
    monkeypatch.delattr(runtime_module.os, "sysconf", raising=False)

    report = runtime_module.detect_hardware(disk_probe=tmp_path)

    assert report.system == "win32"
    assert report.ram_gb == pytest.approx(16.0)
    assert report.ram_gb > 0


def test_windows_api_reader_is_used_before_sysconf(monkeypatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        runtime_module, "_ram_from_psutil", lambda: calls.append("psutil") or 0
    )
    monkeypatch.setattr(
        runtime_module,
        "_ram_from_windows_api",
        lambda: calls.append("windows") or 8 * 1024**3,
    )
    monkeypatch.setattr(
        runtime_module, "_ram_from_sysconf", lambda: calls.append("sysconf") or 0
    )

    assert runtime_module._detect_ram_gb() == pytest.approx(8.0)
    assert calls == ["psutil", "windows"]


# ---------------------------------------------------------------------------
# PyTorch wheel index per accelerator
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("system", ["linux", "win32"])
def test_blackwell_picks_cu128_on_every_platform(
    tmp_path: Path, system: str
) -> None:
    hardware = _hardware(
        system=system,
        cuda_available=True,
        cuda_device_name="NVIDIA GeForce RTX 5090",
        cuda_driver_version="570.86.10",
        cuda_vram_gb=32.0,
        cuda_compute_capability="12.0",
    )
    manager = _manager(tmp_path, hardware)

    # Blackwell sm_120 kernels only exist from cu128 on, even for a torch pin
    # that otherwise maps to cu126.
    assert manager._torch_index(hardware, "2.6.0")[0] == (
        "https://download.pytorch.org/whl/cu128"
    )
    assert manager._torch_index(hardware, "2.6.0")[1] == "CUDA 12.8"
    assert manager._torch_index(hardware, "")[0] == (
        "https://download.pytorch.org/whl/cu128"
    )


def test_pre_blackwell_windows_follows_the_torch_pin(tmp_path: Path) -> None:
    hardware = _hardware(
        system="win32",
        cuda_available=True,
        cuda_device_name="NVIDIA GeForce RTX 4090",
        cuda_driver_version="560.94",
        cuda_vram_gb=24.0,
        cuda_compute_capability="8.9",
    )
    manager = _manager(tmp_path, hardware)

    assert manager._torch_index(hardware, "2.6.0")[0].endswith("/cu126")
    assert manager._torch_index(hardware, "2.9.1")[0].endswith("/cu128")


@pytest.mark.parametrize("system", ["linux", "win32"])
def test_intel_xpu_picks_the_xpu_index(tmp_path: Path, system: str) -> None:
    hardware = _hardware(
        system=system,
        xpu_available=True,
        xpu_device_name="Intel(R) Arc(TM) A770 Graphics",
        vulkan_available=True,
    )
    manager = _manager(tmp_path, hardware)

    assert manager._torch_index(hardware, "2.9.1") == (
        "https://download.pytorch.org/whl/xpu",
        "Intel XPU",
    )


def test_amd_rocm_picks_the_rocm_index(tmp_path: Path) -> None:
    hardware = _hardware(
        rocm_available=True,
        rocm_device_name="AMD Radeon RX 7900 XTX",
        vulkan_available=True,
    )
    manager = _manager(tmp_path, hardware)

    assert manager._torch_index(hardware, "2.9.1") == (
        "https://download.pytorch.org/whl/rocm6.3",
        "AMD ROCm 6.3",
    )
    assert manager._torch_index(hardware, "2.6.0")[0] == (
        "https://download.pytorch.org/whl/rocm6.2"
    )


def test_apple_silicon_uses_the_default_wheel(tmp_path: Path) -> None:
    hardware = _hardware(system="darwin", machine="arm64", apple_silicon=True)
    manager = _manager(tmp_path, hardware)

    assert manager._torch_index(hardware, "2.9.1") == (
        "",
        "Apple Silicon (default wheel)",
    )


def test_cpu_only_machine_uses_the_cpu_index(tmp_path: Path) -> None:
    hardware = _hardware()
    manager = _manager(tmp_path, hardware)

    assert manager._torch_index(hardware, "2.9.1") == (
        "https://download.pytorch.org/whl/cpu",
        "CPU",
    )


def test_xpu_probe_reads_xpu_smi_discovery(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "torch", None)
    monkeypatch.setattr(
        runtime_module.shutil,
        "which",
        lambda name: "/usr/bin/xpu-smi" if name == "xpu-smi" else None,
    )
    output = (
        "+---------------------+-----------------------------+\n"
        "| Device ID           | 0                           |\n"
        "| Device Name         | Intel(R) Arc(TM) A770       |\n"
        "+---------------------+-----------------------------+\n"
    )
    monkeypatch.setattr(
        runtime_module.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=output),
    )

    available, name = runtime_module._probe_xpu()

    assert available is True
    assert name == "Intel(R) Arc(TM) A770"


def test_xpu_probe_falls_back_to_torch(monkeypatch) -> None:
    class _Xpu:
        @staticmethod
        def is_available() -> bool:
            return True

        @staticmethod
        def get_device_name(index: int) -> str:
            return "Intel(R) Arc(TM) B580 Graphics"

    monkeypatch.setitem(
        sys.modules,
        "torch",
        SimpleNamespace(xpu=_Xpu()),
    )
    monkeypatch.setattr(runtime_module.shutil, "which", lambda name: None)

    assert runtime_module._probe_xpu() == (
        True,
        "Intel(R) Arc(TM) B580 Graphics",
    )


def test_vulkan_probe_ignores_software_adapters(monkeypatch) -> None:
    monkeypatch.setattr(
        runtime_module.shutil, "which", lambda name: "/usr/bin/vulkaninfo"
    )

    def _software(*args, **kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout="deviceName = llvmpipe (LLVM 15.0.7, 256 bits)\n",
        )

    monkeypatch.setattr(runtime_module.subprocess, "run", _software)
    assert runtime_module._probe_vulkan() is False

    def _hardware_and_software(*args, **kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout=(
                "deviceName = llvmpipe (LLVM 15.0.7, 256 bits)\n"
                "deviceName = NVIDIA GeForce RTX 4090\n"
            ),
        )

    monkeypatch.setattr(runtime_module.subprocess, "run", _hardware_and_software)
    assert runtime_module._probe_vulkan() is True


def test_vulkan_probe_uses_gpu_presence_without_vulkaninfo(monkeypatch) -> None:
    monkeypatch.setattr(runtime_module.shutil, "which", lambda name: None)

    assert runtime_module._probe_vulkan(cuda_available=True) is True
    assert runtime_module._probe_vulkan(rocm_available=True) is True
    assert runtime_module._probe_vulkan(xpu_available=True) is True
    assert runtime_module._probe_vulkan() is False


# ---------------------------------------------------------------------------
# Routing labels
# ---------------------------------------------------------------------------


def _routing(hardware: HardwareReport, engine_id: str = "kokoro") -> dict[str, str]:
    engine = get_engine(engine_id)
    assert engine is not None
    return _compute_routing(engine, hardware, _compat(engine_id))


def test_routing_reports_cuda() -> None:
    routing = _routing(
        _hardware(cuda_available=True, cuda_device_name="NVIDIA RTX 4090")
    )
    assert routing["label"] == "CUDA"
    assert routing["effective_device"] == "cuda"
    assert routing["status"] == "accelerated"


def test_routing_never_labels_rocm_as_cuda() -> None:
    # A machine can expose both probe results; ROCm must win the label.
    routing = _routing(
        _hardware(
            cuda_available=True,
            cuda_device_name="AMD Radeon RX 7900 XTX",
            rocm_available=True,
            rocm_device_name="AMD Radeon RX 7900 XTX",
        )
    )
    assert routing["label"] == "AMD ROCm"
    assert routing["effective_device"] == "rocm"
    assert routing["status"] == "accelerated"


def test_routing_reports_intel_xpu() -> None:
    routing = _routing(
        _hardware(xpu_available=True, xpu_device_name="Intel Arc A770")
    )
    assert routing["label"] == "Intel XPU"
    assert routing["effective_device"] == "xpu"
    assert routing["status"] == "accelerated"


def test_routing_reports_apple_silicon_mps() -> None:
    routing = _routing(
        _hardware(system="darwin", machine="arm64", apple_silicon=True)
    )
    assert routing["label"] == "Apple Silicon (MPS)"
    assert routing["effective_device"] == "mps"


def test_routing_reports_vulkan_for_the_native_runtime() -> None:
    routing = _routing(
        _hardware(
            rocm_available=True,
            rocm_device_name="AMD Radeon RX 7900 XTX",
            vulkan_available=True,
        ),
        "breeze_tts_2",
    )
    assert routing["label"] == "Vulkan"
    assert routing["effective_device"] == "vulkan"
    assert "AMD Radeon RX 7900 XTX" in routing["reason"]


def test_routing_reports_apple_metal_for_the_native_runtime() -> None:
    routing = _routing(
        _hardware(system="darwin", machine="arm64", apple_silicon=True),
        "breeze_tts_2",
    )
    assert routing["label"] == "Apple Metal"
    assert routing["effective_device"] == "mps"


def test_routing_reports_cpu_on_a_plain_machine() -> None:
    assert _routing(_hardware())["label"] == "CPU"
    assert _routing(_hardware(), "breeze_tts_2")["label"] == "CPU"


# ---------------------------------------------------------------------------
# Variant platform / architecture gating
# ---------------------------------------------------------------------------


def test_variant_runs_here_rejects_other_platforms() -> None:
    variant = SimpleNamespace(
        name="MLX weights", platforms=("darwin",), architectures=("arm64",)
    )
    ok, reason = _variant_runs_here(variant, "linux", "x86_64")
    assert ok is False
    assert "darwin" in reason

    ok, reason = _variant_runs_here(variant, "darwin", "arm64")
    assert ok is True
    assert reason == ""


def test_variant_runs_here_rejects_other_architectures() -> None:
    variant = SimpleNamespace(
        name="Apple Silicon MLX", platforms=(), architectures=("arm64",)
    )
    ok, reason = _variant_runs_here(variant, "darwin", "x86_64")
    assert ok is False
    assert "arm64" in reason

    universal = SimpleNamespace(name="Universal", architectures=("universal2",))
    assert _variant_runs_here(universal, "linux", "x86_64")[0] is True


# ---------------------------------------------------------------------------
# Intel Mac PyTorch compatibility
# ---------------------------------------------------------------------------


def test_intel_mac_pytorch_runtime_is_rejected_but_native_is_allowed(
    tmp_path: Path, monkeypatch
) -> None:
    report = _hardware(system="darwin", machine="x86_64", apple_silicon=False)
    monkeypatch.setattr(
        runtime_module, "detect_hardware", lambda disk_probe=None: report
    )
    monkeypatch.setattr(runtime_module, "_probe_disk_free", lambda path: 10**12)
    monkeypatch.setattr(
        runtime_module, "current_platform_slug", lambda: "darwin-x64"
    )
    manager = _manager(tmp_path, report)

    pytorch = manager.compatibility("kokoro")
    assert pytorch.compatible is False
    assert any("Apple Silicon" in reason for reason in pytorch.reasons)

    native = manager.compatibility("breeze_tts_2")
    assert native.compatible is True


# ---------------------------------------------------------------------------
# Portable runtime marker
# ---------------------------------------------------------------------------


def test_runtime_status_recovers_a_moved_python_path(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    engine = get_engine("pocket_tts")
    assert engine is not None
    root = manager.runtime_dir("pocket_tts")
    python = root / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/usr/bin/env python\n", encoding="utf-8")
    manager.marker_path("pocket_tts").write_text(
        json.dumps(
            {
                "engine_id": "pocket_tts",
                "engine_version": engine.version,
                "python_path": str(
                    tmp_path / "old-drive" / "runtimes" / "pocket_tts" / "bin" / "python"
                ),
                "python_relpath": "bin/python",
                "torch_index": "https://download.pytorch.org/whl/cpu",
                "python_version": "3.12",
            }
        ),
        encoding="utf-8",
    )

    status = manager.status("pocket_tts")

    assert status.state == RUNTIME_STATE_INSTALLED
    assert status.python_path == str(python)


def test_runtime_status_recovers_the_standard_venv_layout(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    engine = get_engine("pocket_tts")
    assert engine is not None
    root = manager.runtime_dir("pocket_tts")
    python = root / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/usr/bin/env python\n", encoding="utf-8")
    manager.marker_path("pocket_tts").write_text(
        json.dumps(
            {
                "engine_id": "pocket_tts",
                "engine_version": engine.version,
                "python_path": str(tmp_path / "gone" / "python"),
            }
        ),
        encoding="utf-8",
    )

    assert manager.status("pocket_tts").state == RUNTIME_STATE_INSTALLED


# ---------------------------------------------------------------------------
# GPU memory probes for every vendor
# ---------------------------------------------------------------------------


def test_read_gpu_parses_rocm_smi_json(monkeypatch) -> None:
    total = 17_163_091_968
    used = 1_717_986_918
    payload = json.dumps(
        {
            "card0": {
                "VRAM Total Memory (B)": str(total),
                "VRAM Total Used Memory (B)": str(used),
            }
        }
    )

    def _which(name: str) -> str | None:
        return "rocm-smi" if name == "rocm-smi" else None

    monkeypatch.setattr(residency_module.shutil, "which", _which)
    monkeypatch.setattr(
        residency_module.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=payload),
    )

    available, _name, total_bytes, free_bytes, used_bytes = residency_module._read_gpu()

    assert available is True
    assert total_bytes == total
    assert used_bytes == used
    assert free_bytes == total - used


def test_parse_rocm_plain_text_fallback() -> None:
    output = (
        "GPU[0] : VRAM Total Memory (B): 8589934592\n"
        "GPU[0] : VRAM Total Used Memory (B): 1073741824\n"
    )
    parsed = residency_module._parse_rocm_text(output)
    assert parsed == (8_589_934_592, 7_516_192_768, 1_073_741_824)


def test_read_gpu_respects_the_first_visible_cuda_device(monkeypatch) -> None:
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "2,3")
    seen: list[list[str]] = []

    def _run(cmd, **kwargs):
        seen.append(list(cmd))
        return SimpleNamespace(
            returncode=0, stdout="NVIDIA GeForce RTX 4090, 24576, 20000, 4576\n"
        )

    monkeypatch.setattr(residency_module.subprocess, "run", _run)
    monkeypatch.setattr(
        residency_module.shutil, "which", lambda name: "/usr/bin/nvidia-smi"
    )

    available, name, total, free, used = residency_module._read_gpu()

    assert available is True
    assert name == "NVIDIA GeForce RTX 4090"
    assert seen[0][1:3] == ["-i", "2"]
    assert total == 24576 * _MIB
    assert free == 20000 * _MIB
    assert used == 4576 * _MIB


# ---------------------------------------------------------------------------
# CPU worker isolation and timeout scaling
# ---------------------------------------------------------------------------


class _FakeStream:
    def __init__(self, lines: list[str] | None = None) -> None:
        self._lines = list(lines or [])

    def __iter__(self):
        return iter(self._lines)

    def readline(self) -> str:
        return self._lines.pop(0) if self._lines else ""

    def close(self) -> None:
        return None


class _FakeProc:
    def __init__(self, stdout_lines: list[str]) -> None:
        self.pid = 4242
        self.stdout = _FakeStream(stdout_lines)
        self.stderr = _FakeStream([])
        self.stdin = _FakeStream([])
        self._returncode: int | None = None

    def poll(self) -> int | None:
        return self._returncode

    def terminate(self) -> None:
        self._returncode = -15

    def wait(self, timeout: float | None = None) -> int | None:
        return self._returncode

    def kill(self) -> None:
        self._returncode = -9


class _RuntimeStatus:
    installed = True
    reason = ""
    source_dir = "/tmp/fake-runtime"
    python_path = "/usr/bin/python3"


class _RuntimeManager:
    def status(self, engine_id: str) -> _RuntimeStatus:
        return _RuntimeStatus()

    def worker_environment(self, engine_id: str, offline: bool = True) -> dict:
        return {"CUDA_VISIBLE_DEVICES": "0"}


def _start_worker(monkeypatch, device: str) -> dict:
    captured: dict[str, Any] = {}
    proc = _FakeProc(['{"event": "ready", "protocol": "1.1", "pid": 4242}\n'])
    monkeypatch.setattr(
        "abogen.application.engines.runtime_manager.get_runtime_manager",
        lambda: _RuntimeManager(),
    )

    def _popen(*args, **kwargs):
        captured["env"] = dict(kwargs.get("env") or {})
        return proc

    monkeypatch.setattr(worker_client.subprocess, "Popen", _popen)
    worker = WorkerProcess("kokoro")
    try:
        worker.start(device)
    finally:
        worker.stop()
    return captured["env"]


@pytest.mark.parametrize("device", ["cpu", "cpu:0", "CPU"])
def test_cpu_worker_masks_every_accelerator(monkeypatch, device: str) -> None:
    env = _start_worker(monkeypatch, device)

    for name in (
        "CUDA_VISIBLE_DEVICES",
        "HIP_VISIBLE_DEVICES",
        "ROCR_VISIBLE_DEVICES",
        "ZE_AFFINITY_MASK",
    ):
        assert env[name] == ""
    assert env["ONEAPI_DEVICE_SELECTOR"] == "opencl:cpu"


def test_gpu_worker_keeps_the_accelerator_environment(monkeypatch) -> None:
    env = _start_worker(monkeypatch, "cuda")

    assert env["CUDA_VISIBLE_DEVICES"] == "0"
    assert "HIP_VISIBLE_DEVICES" not in env
    assert "ONEAPI_DEVICE_SELECTOR" not in env


def test_synthesis_timeout_gives_cpu_a_larger_budget() -> None:
    text = "word " * 200

    cpu_budget = worker_client.synthesis_timeout_seconds(text, "cpu")
    gpu_budget = worker_client.synthesis_timeout_seconds(text, "cuda")

    assert worker_client.is_cpu_device("cpu:0") is True
    assert cpu_budget > gpu_budget
    assert cpu_budget >= 600.0
    assert gpu_budget >= 300.0
    assert worker_client.synthesis_timeout_seconds("", "cpu") == 600.0
    assert worker_client.synthesis_timeout_seconds("", "cuda") == 300.0


# ---------------------------------------------------------------------------
# Device selection without platform.processor gating
# ---------------------------------------------------------------------------


def _install_fake_torch(
    monkeypatch,
    *,
    cuda: bool = False,
    xpu: bool = False,
    mps: bool = False,
) -> None:
    fake = SimpleNamespace(
        cuda=SimpleNamespace(is_available=lambda: cuda),
        xpu=SimpleNamespace(is_available=lambda: xpu),
        backends=SimpleNamespace(mps=SimpleNamespace(is_available=lambda: mps)),
    )
    monkeypatch.setitem(sys.modules, "torch", fake)


def test_select_device_prefers_cuda(monkeypatch) -> None:
    _install_fake_torch(monkeypatch, cuda=True, xpu=True, mps=True)
    assert select_device() == "cuda"


def test_select_device_detects_intel_xpu(monkeypatch) -> None:
    _install_fake_torch(monkeypatch, xpu=True)
    assert select_device() == "xpu"


def test_select_device_detects_mps_without_platform_processor(monkeypatch) -> None:
    _install_fake_torch(monkeypatch, mps=True)
    assert select_device() == "mps"


def test_select_device_falls_back_to_cpu(monkeypatch) -> None:
    _install_fake_torch(monkeypatch)
    assert select_device() == "cpu"
