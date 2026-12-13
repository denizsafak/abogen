"""Lazy optional runtime backends for manifest-driven TTS models."""

from __future__ import annotations

import importlib.util
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import numpy as np

from abogen.tts_plugin.errors import EngineError, ModelLoadError
from abogen.tts_plugin.model_runtime.hardware import HardwareProfile
from abogen.tts_plugin.model_runtime.schema import ModelDefinitionManifest


class RuntimeBackend(ABC):
    """Unified execution interface for ONNX, Safetensors/Torch, GGUF, and HTTP runtimes."""

    runtime_id: str

    @abstractmethod
    def is_available(self) -> bool:
        """Return True when runtime dependencies exist in the environment."""

    @abstractmethod
    def load(
        self,
        manifest: ModelDefinitionManifest,
        verified_files: Dict[str, Path],
        hardware: HardwareProfile,
    ) -> Any:
        """Initialize runtime handle from pre-verified files."""

    @abstractmethod
    def synthesize(
        self,
        handle: Any,
        manifest: ModelDefinitionManifest,
        text: str,
        voice: str,
        language: str,
        speed: float,
    ) -> Tuple[np.ndarray, int]:
        """Generate mono float32 waveform and sample rate."""

    def dispose(self, handle: Any) -> None:
        """Release resources held by ``handle``."""
        _ = handle


class OnnxRuntimeBackend(RuntimeBackend):
    """ONNX Runtime backend choosing hardware providers from ``HardwareProfile``."""

    runtime_id = "onnx"

    def is_available(self) -> bool:
        return importlib.util.find_spec("onnxruntime") is not None

    def load(
        self,
        manifest: ModelDefinitionManifest,
        verified_files: Dict[str, Path],
        hardware: HardwareProfile,
    ) -> Any:
        if not self.is_available():
            raise ModelLoadError(
                "onnxruntime is required for ONNX manifest models. Install onnxruntime."
            )
        import onnxruntime as ort  # type: ignore

        weight_path = next(
            (p for role, p in verified_files.items() if role == "weights"),
            next(iter(verified_files.values()), None),
        )
        if weight_path is None:
            raise EngineError(f"No ONNX model file verified for '{manifest.id}'")
        providers = list(hardware.execution_providers) if manifest.gpu_supported else ["CPUExecutionProvider"]
        return ort.InferenceSession(str(weight_path), providers=providers)

    def synthesize(
        self,
        handle: Any,
        manifest: ModelDefinitionManifest,
        text: str,
        voice: str,
        language: str,
        speed: float,
    ) -> Tuple[np.ndarray, int]:
        raise EngineError(
            f"Manifest model '{manifest.id}' loaded ONNX session ({type(handle).__name__}); "
            "custom tokenizer adapters are required for direct raw-graph synthesis."
        )


class SafetensorsTorchBackend(RuntimeBackend):
    """PyTorch + safetensors backend rejecting pickle checkpoints by schema."""

    runtime_id = "safetensors_torch"

    def is_available(self) -> bool:
        return (
            importlib.util.find_spec("torch") is not None
            and importlib.util.find_spec("safetensors") is not None
        )

    def load(
        self,
        manifest: ModelDefinitionManifest,
        verified_files: Dict[str, Path],
        hardware: HardwareProfile,
    ) -> Any:
        if not self.is_available():
            raise ModelLoadError(
                "torch and safetensors are required for safetensors manifest models."
            )
        from safetensors import safe_open  # type: ignore

        weight_path = next(iter(verified_files.values()), None)
        if weight_path is None:
            raise EngineError(f"No safetensors file verified for '{manifest.id}'")
        device = hardware.preferred_device if manifest.gpu_supported and hardware.cuda_available else "cpu"
        with safe_open(str(weight_path), framework="pt", device=device) as handle:
            keys = list(handle.keys())
        return {"path": weight_path, "tensor_keys": keys, "device": device}

    def synthesize(
        self,
        handle: Any,
        manifest: ModelDefinitionManifest,
        text: str,
        voice: str,
        language: str,
        speed: float,
    ) -> Tuple[np.ndarray, int]:
        raise EngineError(
            f"Safetensors archive for '{manifest.id}' verified ({len(handle.get('tensor_keys', []))} tensors); "
            "pair with a model architecture adapter to synthesize audio."
        )


class GgufBackend(RuntimeBackend):
    """GGUF / llama.cpp runtime backend."""

    runtime_id = "gguf"

    def is_available(self) -> bool:
        return importlib.util.find_spec("llama_cpp") is not None

    def load(
        self,
        manifest: ModelDefinitionManifest,
        verified_files: Dict[str, Path],
        hardware: HardwareProfile,
    ) -> Any:
        if not self.is_available():
            raise ModelLoadError(
                "llama-cpp-python is required for GGUF manifest models."
            )
        weight_path = next(iter(verified_files.values()), None)
        if weight_path is None:
            raise EngineError(f"No GGUF file verified for '{manifest.id}'")
        return {"path": weight_path, "device": hardware.preferred_device}

    def synthesize(
        self,
        handle: Any,
        manifest: ModelDefinitionManifest,
        text: str,
        voice: str,
        language: str,
        speed: float,
    ) -> Tuple[np.ndarray, int]:
        raise EngineError(
            f"GGUF model '{manifest.id}' at {handle.get('path')} requires a codec decoder backend."
        )


class HttpRuntimeBackend(RuntimeBackend):
    """Lightweight HTTP inference backend for remote or sidecar endpoints."""

    runtime_id = "http"

    def is_available(self) -> bool:
        return importlib.util.find_spec("httpx") is not None

    def load(
        self,
        manifest: ModelDefinitionManifest,
        verified_files: Dict[str, Path],
        hardware: HardwareProfile,
    ) -> Any:
        _ = (verified_files, hardware)
        if not manifest.endpoint:
            raise EngineError(f"HTTP manifest '{manifest.id}' has no endpoint configured")
        return {"endpoint": manifest.endpoint}

    def synthesize(
        self,
        handle: Any,
        manifest: ModelDefinitionManifest,
        text: str,
        voice: str,
        language: str,
        speed: float,
    ) -> Tuple[np.ndarray, int]:
        import io
        import httpx
        import soundfile as sf
        from abogen.domain.audio_helpers import to_float32

        resp = httpx.post(
            str(handle["endpoint"]),
            json={
                "text": text,
                "voice": voice or manifest.voices[0],
                "language": language,
                "speed": float(speed),
            },
            timeout=60.0,
        )
        resp.raise_for_status()
        samples, sr = sf.read(io.BytesIO(resp.content), dtype="float32")
        if samples.ndim > 1:
            samples = np.mean(samples, axis=1)
        return to_float32(samples), int(sr)


_BACKENDS: Dict[str, RuntimeBackend] = {
    "onnx": OnnxRuntimeBackend(),
    "safetensors_torch": SafetensorsTorchBackend(),
    "gguf": GgufBackend(),
    "http": HttpRuntimeBackend(),
}


def get_backend(runtime_name: str, custom_backends: Optional[Dict[str, RuntimeBackend]] = None) -> RuntimeBackend:
    """Resolve a runtime backend by identifier."""
    key = str(runtime_name or "").strip().lower()
    if custom_backends and key in custom_backends:
        return custom_backends[key]
    if key not in _BACKENDS:
        raise EngineError(f"Unknown model runtime backend: '{runtime_name}'")
    return _BACKENDS[key]
