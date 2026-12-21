"""Error hierarchy for the TTS Plugin Architecture.

This module defines typed exceptions that engines raise.
Engines should never raise raw exceptions; they must use EngineError or its subtypes.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


class EngineError(Exception):
    """Base exception for all engine errors.

    All engine operations that can fail should raise EngineError or one of its subtypes.
    After dispose(), all methods except dispose() raise EngineError.

    ``fix_action`` is an optional small dict the UI can turn into a button, for
    example ``{"type": "retry_on_cpu"}`` or ``{"type": "repair_runtime"}``. The
    HTTP error mapper uses it when present and derives one otherwise.
    """

    fix_action: Optional[Dict[str, Any]] = None


class ModelNotFoundError(EngineError):
    """Raised when a required model is not found."""

    def __init__(
        self,
        message: str = "",
        *,
        engine_id: Optional[str] = None,
        variant_id: Optional[str] = None,
        fix_action: Optional[Dict[str, Any]] = None,
    ) -> None:
        if engine_id is not None or not hasattr(self, "engine_id"):
            self.engine_id = engine_id or ""
        if variant_id is not None or not hasattr(self, "variant_id"):
            self.variant_id = variant_id or ""
        if fix_action is not None:
            self.fix_action = fix_action
        super().__init__(message or "A required model was not found.")


class ModelLoadError(EngineError):
    """Raised when a model fails to load.

    ``fix_action`` may name a repair step such as ``repair_runtime``.
    Subclasses that set their own attributes before calling
    ``super().__init__`` keep them, because the defaults here are placeholders
    rather than resets.
    """

    def __init__(
        self,
        message: str = "",
        *,
        engine_id: Optional[str] = None,
        variant_id: Optional[str] = None,
        gpu_error: Optional[str] = None,
        estimated_cpu_seconds: Optional[float] = None,
        fix_action: Optional[Dict[str, Any]] = None,
    ) -> None:
        if engine_id is not None or not hasattr(self, "engine_id"):
            self.engine_id = engine_id or ""
        if variant_id is not None or not hasattr(self, "variant_id"):
            self.variant_id = variant_id or ""
        if gpu_error is not None or not hasattr(self, "gpu_error"):
            self.gpu_error = gpu_error or str(message or "")
        if estimated_cpu_seconds is not None or not hasattr(
            self, "estimated_cpu_seconds"
        ):
            self.estimated_cpu_seconds = estimated_cpu_seconds
        if fix_action is not None:
            self.fix_action = fix_action
        super().__init__(message or "This voice engine failed to load.")


class NetworkError(EngineError):
    """Raised when a network operation fails."""

    pass


class InvalidInputError(EngineError):
    """Raised when invalid input is provided to the engine."""

    pass


class ConfigurationError(EngineError):
    """Raised when there is a configuration error."""

    pass


class CancelledError(EngineError):
    """Raised when an operation is cancelled.

    This is raised by synthesize() when cancel() is called during synthesis.
    """

    pass


class InternalError(EngineError):
    """Raised when an internal engine error occurs."""

    pass


class OutOfMemoryError(EngineError):
    """Raised when a GPU or system allocation ran out of memory.

    Carries the engine and variant so the UI can offer a CPU retry with a
    realistic time estimate instead of showing a raw CUDA message.
    """

    def __init__(
        self,
        message: str = "",
        *,
        engine_id: str = "",
        variant_id: str = "",
        gpu_error: str = "",
        estimated_cpu_seconds: Optional[float] = None,
        fix_action: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.engine_id = engine_id
        self.variant_id = variant_id
        self.gpu_error = gpu_error or str(message or "")
        self.estimated_cpu_seconds = estimated_cpu_seconds
        self.fix_action = fix_action
        super().__init__(message or "The GPU ran out of memory while loading this voice engine.")


class KernelMissingError(ModelLoadError):
    """Raised when a compiled GPU kernel is missing or incompatible."""

    def __init__(
        self,
        message: str = "",
        *,
        engine_id: str = "",
        variant_id: str = "",
        gpu_error: str = "",
        estimated_cpu_seconds: Optional[float] = None,
    ) -> None:
        self.engine_id = engine_id
        self.variant_id = variant_id
        self.gpu_error = gpu_error or str(message or "")
        self.estimated_cpu_seconds = estimated_cpu_seconds
        super().__init__(
            message
            or "This engine needs a GPU kernel that is not available on this computer."
        )


class GpuBusyError(EngineError):
    """Raised when another process holds the GPU this engine needs."""

    def __init__(
        self,
        message: str = "",
        *,
        engine_id: str = "",
        variant_id: str = "",
        gpu_error: str = "",
        estimated_cpu_seconds: Optional[float] = None,
    ) -> None:
        self.engine_id = engine_id
        self.variant_id = variant_id
        self.gpu_error = gpu_error or str(message or "")
        self.estimated_cpu_seconds = estimated_cpu_seconds
        super().__init__(
            message or "The GPU is busy in another program, so this engine cannot start."
        )


class GpuFallbackRequiredError(EngineError):
    """Raised when an engine cannot load on the GPU and can use the CPU."""

    def __init__(
        self,
        message: str = "",
        *,
        engine_id: str = "",
        variant_id: str = "",
        gpu_error: str = "",
        estimated_cpu_seconds: Optional[float] = None,
        fix_action: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.engine_id = engine_id
        self.variant_id = variant_id
        self.gpu_error = gpu_error or str(message or "")
        self.estimated_cpu_seconds = estimated_cpu_seconds
        self.fix_action = fix_action
        super().__init__(
            message
            or "This voice engine could not start on the GPU. It can run on the CPU instead."
        )


__all__ = [
    "CancelledError",
    "ConfigurationError",
    "EngineError",
    "GpuBusyError",
    "GpuFallbackRequiredError",
    "InternalError",
    "InvalidInputError",
    "KernelMissingError",
    "ModelLoadError",
    "ModelNotFoundError",
    "NetworkError",
    "OutOfMemoryError",
]
