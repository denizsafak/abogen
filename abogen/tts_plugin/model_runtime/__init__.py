"""Extensible manifest-driven model runtime architecture."""

from abogen.tts_plugin.model_runtime.backends import (
    GgufBackend,
    HttpRuntimeBackend,
    OnnxRuntimeBackend,
    RuntimeBackend,
    SafetensorsTorchBackend,
    get_backend,
)
from abogen.tts_plugin.model_runtime.hardware import HardwareProfile, detect_hardware
from abogen.tts_plugin.model_runtime.registry import (
    ManifestDiscoveryResult,
    ManifestDrivenEngine,
    ManifestDrivenSession,
    ManifestModelRegistry,
    build_plugin_manifest,
    verify_manifest_files,
)
from abogen.tts_plugin.model_runtime.schema import (
    ALLOWED_RUNTIMES,
    FORBIDDEN_EXTENSIONS,
    FORBIDDEN_KEYS,
    ManifestValidationError,
    ModelDefinitionManifest,
    ModelFileSpec,
    load_manifest,
    validate_manifest_dict,
)

__all__ = [
    "ALLOWED_RUNTIMES",
    "FORBIDDEN_EXTENSIONS",
    "FORBIDDEN_KEYS",
    "GgufBackend",
    "HardwareProfile",
    "HttpRuntimeBackend",
    "ManifestDiscoveryResult",
    "ManifestDrivenEngine",
    "ManifestDrivenSession",
    "ManifestModelRegistry",
    "ManifestValidationError",
    "ModelDefinitionManifest",
    "ModelFileSpec",
    "OnnxRuntimeBackend",
    "RuntimeBackend",
    "SafetensorsTorchBackend",
    "build_plugin_manifest",
    "detect_hardware",
    "get_backend",
    "load_manifest",
    "validate_manifest_dict",
    "verify_manifest_files",
]
