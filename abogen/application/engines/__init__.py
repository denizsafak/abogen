"""Engine runtime services: model store, isolated runtimes and capability routing."""

from .model_store import (
    BrokenVariantError,
    InstallRecord,
    ModelStore,
    VariantNotInstalledError,
    get_model_store,
    reset_model_store,
)
from .runtime_manager import (
    CompatibilityReport,
    RuntimeManager,
    RuntimeStatus,
    get_runtime_manager,
)
from .selection import (
    CapabilityUnavailableError,
    VariantSelection,
    ensure_local_weights,
    resolve_variant_for_capability,
    voice_capability,
)

__all__ = [
    "BrokenVariantError",
    "CapabilityUnavailableError",
    "CompatibilityReport",
    "InstallRecord",
    "ModelStore",
    "RuntimeManager",
    "RuntimeStatus",
    "VariantNotInstalledError",
    "VariantSelection",
    "ensure_local_weights",
    "get_model_store",
    "get_runtime_manager",
    "reset_model_store",
    "resolve_variant_for_capability",
    "voice_capability",
]
