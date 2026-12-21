"""Engine runtime services: model store, audio.cpp runtime and capability routing."""

from .model_store import (
    BrokenVariantError,
    InstallRecord,
    ModelStore,
    VariantNotInstalledError,
    get_model_store,
    reset_model_store,
)
from .audiocpp_manager import (
    AudioCppEngineManager,
    CompatibilityReport,
    RuntimeStatus,
    get_audiocpp_manager,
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
    "AudioCppEngineManager",
    "RuntimeStatus",
    "VariantNotInstalledError",
    "VariantSelection",
    "ensure_local_weights",
    "get_model_store",
    "get_audiocpp_manager",
    "reset_model_store",
    "resolve_variant_for_capability",
    "voice_capability",
]
