"""Unified error hierarchy for engine runtime and model storage operations."""

from __future__ import annotations


class EngineOperationCancelled(RuntimeError):
    """Base error raised when a user cancels an engine/model operation."""


class DownloadCancelled(EngineOperationCancelled):
    """Raised when a model weight download or verification is cancelled."""


class RuntimeInstallCancelled(EngineOperationCancelled):
    """Raised when a native runtime install is cancelled."""


class AudioCppInstallCancelled(RuntimeInstallCancelled):
    """Raised when a native audio.cpp archive install is cancelled."""


class VariantNotInstalledError(RuntimeError):
    """Raised when a feature needs weights that are not installed."""

    def __init__(
        self,
        *,
        engine_id: str,
        variant_id: str,
        capability: str = "",
        message: str = "",
    ) -> None:
        self.engine_id = engine_id
        self.variant_id = variant_id
        self.capability = capability
        super().__init__(
            message
            or (
                f"{variant_id} is required for {capability.replace('_', ' ') or 'this feature'} "
                "but is not installed. Install it from Models."
            )
        )


class BrokenVariantError(RuntimeError):
    """Raised when installed weights fail verification."""

    def __init__(self, *, engine_id: str, variant_id: str, reason: str) -> None:
        self.engine_id = engine_id
        self.variant_id = variant_id
        self.reason = reason
        super().__init__(
            f"{variant_id} is installed but its files are incomplete ({reason}). "
            "Reinstall this model from Models."
        )


__all__ = [
    "AudioCppInstallCancelled",
    "BrokenVariantError",
    "DownloadCancelled",
    "EngineOperationCancelled",
    "RuntimeInstallCancelled",
    "VariantNotInstalledError",
]
