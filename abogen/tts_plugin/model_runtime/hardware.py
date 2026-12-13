"""Hardware detection and execution-provider fallback selection."""

from __future__ import annotations

import importlib.util
import os
from dataclasses import dataclass
from typing import List, Optional, Tuple


@dataclass(frozen=True)
class HardwareProfile:
    """Detected compute capabilities and ordered ONNX/Torch execution backends."""

    cpu_count: int
    cuda_available: bool
    cuda_device_name: Optional[str]
    directml_available: bool
    mps_available: bool
    execution_providers: Tuple[str, ...]

    @property
    def preferred_device(self) -> str:
        if self.cuda_available:
            return "cuda"
        if self.directml_available:
            return "dml"
        if self.mps_available:
            return "mps"
        return "cpu"


def detect_hardware() -> HardwareProfile:
    """Probe CPU, CUDA, DirectML, and Apple MPS safely without hard dependencies."""
    cpu_count = max(1, int(os.cpu_count() or 1))
    cuda_available = False
    cuda_device_name: Optional[str] = None
    directml_available = False
    mps_available = False
    providers: List[str] = []

    if importlib.util.find_spec("torch") is not None:
        try:
            import torch  # type: ignore

            if torch.cuda.is_available():
                cuda_available = True
                cuda_device_name = str(torch.cuda.get_device_name(0))
            mps_backend = getattr(getattr(torch, "backends", None), "mps", None)
            if mps_backend is not None and bool(mps_backend.is_available()):
                mps_available = True
        except Exception:
            pass

    if importlib.util.find_spec("onnxruntime") is not None:
        try:
            import onnxruntime as ort  # type: ignore

            available_ort = list(ort.get_available_providers())
            if "CUDAExecutionProvider" in available_ort:
                cuda_available = True
                providers.append("CUDAExecutionProvider")
            if "DmlExecutionProvider" in available_ort:
                directml_available = True
                providers.append("DmlExecutionProvider")
            if "CoreMLExecutionProvider" in available_ort:
                mps_available = True
                providers.append("CoreMLExecutionProvider")
        except Exception:
            pass
    else:
        if cuda_available:
            providers.append("CUDAExecutionProvider")
        if directml_available:
            providers.append("DmlExecutionProvider")
        if mps_available:
            providers.append("CoreMLExecutionProvider")

    if "CPUExecutionProvider" not in providers:
        providers.append("CPUExecutionProvider")

    return HardwareProfile(
        cpu_count=cpu_count,
        cuda_available=cuda_available,
        cuda_device_name=cuda_device_name,
        directml_available=directml_available,
        mps_available=mps_available,
        execution_providers=tuple(providers),
    )
