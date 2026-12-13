"""Structured HTTP errors for TTS engine failures.

Engines and the model store raise typed exceptions. The API must not leak raw
message strings that the frontend cannot act on, so this module maps each
exception to a status code and a stable payload:

``{"detail": str, "error": {"code", "message", "engine_id", "variant_ids",
"action", "estimated_cpu_seconds"}}``

``action`` is a small dict the UI can turn into a button (install a variant,
retry on the CPU). Unknown exceptions are raised by the caller as before.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from abogen.application.engines.model_store import VariantNotInstalledError
from abogen.application.engines.selection import CapabilityUnavailableError
from abogen.tts_plugin.errors import (
    EngineError,
    GpuBusyError,
    GpuFallbackRequiredError,
    InvalidInputError,
    KernelMissingError,
    ModelLoadError,
    ModelNotFoundError,
    OutOfMemoryError,
)

VARIANT_NOT_INSTALLED = "variant_not_installed"
MODEL_NOT_INSTALLED = "model_not_installed"
OUT_OF_MEMORY = "out_of_memory"
GPU_FALLBACK_REQUIRED = "gpu_fallback_required"
GPU_BUSY = "gpu_busy"
KERNEL_MISSING = "kernel_missing"
INVALID_INPUT = "invalid_input"
ENGINE_ERROR = "engine_error"


def _variant_ids(exc: BaseException) -> List[str]:
    required = getattr(exc, "required_variant_ids", None)
    if required:
        return [str(item) for item in required if str(item)]
    variant_id = str(getattr(exc, "variant_id", "") or "")
    return [variant_id] if variant_id else []


def _payload(
    exc: BaseException,
    *,
    code: str,
    message: str,
    action: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    engine_id = str(getattr(exc, "engine_id", "") or "")
    estimated = getattr(exc, "estimated_cpu_seconds", None)
    gpu_error = str(getattr(exc, "gpu_error", "") or "")
    return {
        "detail": message,
        "error": {
            "code": code,
            "message": message,
            "engine_id": engine_id,
            "variant_ids": _variant_ids(exc),
            "action": action,
            "estimated_cpu_seconds": (
                float(estimated) if estimated is not None else None
            ),
            "gpu_error": gpu_error or None,
        },
    }


def _install_action(engine_id: str, variant_ids: List[str]) -> Dict[str, Any]:
    action: Dict[str, Any] = {"type": "install_variant"}
    if engine_id:
        action["engine_id"] = engine_id
    action["variant_ids"] = list(variant_ids)
    return action


_RUNTIME_MISMATCH_MARKERS = (
    "torchaudio",
    "libtorch",
    "undefined symbol",
    "version mismatch",
    "incompatible version",
    "torch version",
    "torch and torchaudio",
    "no module named 'torch",
    'no module named "torch',
    "cannot import name",
    "dll load failed",
)


def _repair_action(
    exc: BaseException, message: str
) -> Optional[Dict[str, Any]]:
    """Offer a runtime repair button for torch / torchaudio import breakage."""
    custom = getattr(exc, "fix_action", None)
    if isinstance(custom, dict) and custom:
        return custom
    text = f"{message} {getattr(exc, 'gpu_error', '') or ''}".lower()
    if not any(marker in text for marker in _RUNTIME_MISMATCH_MARKERS):
        return None
    action: Dict[str, Any] = {"type": "repair_runtime"}
    engine_id = str(getattr(exc, "engine_id", "") or "")
    if engine_id:
        action["engine_id"] = engine_id
    return action


def _retry_on_cpu_action(exc: BaseException) -> Dict[str, Any]:
    """Build the CPU retry action, keeping the honest time estimate."""
    custom = getattr(exc, "fix_action", None)
    action: Dict[str, Any] = (
        dict(custom) if isinstance(custom, dict) and custom else {"type": "retry_on_cpu"}
    )
    estimated = getattr(exc, "estimated_cpu_seconds", None)
    if estimated is not None:
        action.setdefault("estimated_cpu_seconds", float(estimated))
    return action


def map_tts_exception(exc: BaseException) -> Tuple[int, Dict[str, Any]]:
    """Return ``(status_code, payload)`` for a TTS engine exception.

    The caller decides how to raise; this function only classifies. Order
    matters: typed subclasses are matched before their generic bases.
    """
    message = str(exc) or type(exc).__name__

    if isinstance(exc, CapabilityUnavailableError):
        variant_ids = _variant_ids(exc)
        return 422, _payload(
            exc,
            code=VARIANT_NOT_INSTALLED,
            message=message,
            action=_install_action(str(getattr(exc, "engine_id", "") or ""), variant_ids),
        )

    if isinstance(exc, VariantNotInstalledError):
        variant_ids = _variant_ids(exc)
        return 422, _payload(
            exc,
            code=VARIANT_NOT_INSTALLED,
            message=message,
            action=_install_action(str(getattr(exc, "engine_id", "") or ""), variant_ids),
        )

    if isinstance(exc, ModelNotFoundError):
        return 422, _payload(
            exc,
            code=MODEL_NOT_INSTALLED,
            message=message,
            action={"type": "install_model"},
        )

    if isinstance(exc, KernelMissingError):
        return 422, _payload(exc, code=KERNEL_MISSING, message=message)

    if isinstance(exc, OutOfMemoryError):
        return 503, _payload(
            exc,
            code=OUT_OF_MEMORY,
            message=message,
            action=_retry_on_cpu_action(exc),
        )

    if isinstance(exc, GpuFallbackRequiredError):
        return 409, _payload(
            exc,
            code=GPU_FALLBACK_REQUIRED,
            message=message,
            action=_retry_on_cpu_action(exc),
        )

    if isinstance(exc, GpuBusyError):
        return 503, _payload(exc, code=GPU_BUSY, message=message)

    if isinstance(exc, ModelLoadError):
        return 422, _payload(
            exc,
            code=ENGINE_ERROR,
            message=message,
            action=_repair_action(exc, message),
        )

    if isinstance(exc, InvalidInputError) or isinstance(exc, ValueError):
        return 400, _payload(exc, code=INVALID_INPUT, message=message)

    if isinstance(exc, EngineError):
        return 422, _payload(exc, code=ENGINE_ERROR, message=message)

    raise exc


__all__ = [
    "ENGINE_ERROR",
    "GPU_BUSY",
    "GPU_FALLBACK_REQUIRED",
    "INVALID_INPUT",
    "KERNEL_MISSING",
    "MODEL_NOT_INSTALLED",
    "OUT_OF_MEMORY",
    "VARIANT_NOT_INSTALLED",
    "map_tts_exception",
]
