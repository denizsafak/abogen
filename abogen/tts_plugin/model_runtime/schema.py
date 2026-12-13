"""Strict manifest schema & security validation for drop-in TTS models."""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ALLOWED_RUNTIMES: Tuple[str, ...] = ("onnx", "safetensors_torch", "gguf", "http")

FORBIDDEN_EXTENSIONS: Tuple[str, ...] = (
    ".pkl",
    ".pickle",
    ".pt",
    ".pth",
    ".bin",
    ".ckpt",
    ".py",
    ".pyc",
    ".so",
    ".dll",
    ".dylib",
    ".exe",
    ".sh",
)

FORBIDDEN_KEYS = frozenset(
    {
        "exec",
        "eval",
        "python_code",
        "module",
        "entrypoint",
        "command",
        "shell",
        "script",
        "trust_remote_code",
    }
)

_MODEL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ManifestValidationError(ValueError):
    """Raised when a model manifest violates schema or security constraints."""


@dataclass(frozen=True)
class ModelFileSpec:
    """Declared local weight or config file inside a model manifest."""

    path: str
    sha256: str
    role: str = "weights"


@dataclass(frozen=True)
class ModelDefinitionManifest:
    """Validated declarative definition for a manifest-driven model."""

    id: str
    name: str
    runtime: str
    sample_rate: int
    languages: Tuple[str, ...]
    voices: Tuple[str, ...]
    license: str
    files: Tuple[ModelFileSpec, ...] = field(default_factory=tuple)
    endpoint: str = ""
    speed_supported: bool = True
    gpu_supported: bool = True
    max_chars: int = 500
    text_preprocessing: str = "none"
    version: str = "1.0.0"
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "runtime": self.runtime,
            "sample_rate": self.sample_rate,
            "languages": list(self.languages),
            "voices": list(self.voices),
            "license": self.license,
            "files": [asdict(item) for item in self.files],
            "endpoint": self.endpoint,
            "speed_supported": self.speed_supported,
            "gpu_supported": self.gpu_supported,
            "max_chars": self.max_chars,
            "text_preprocessing": self.text_preprocessing,
            "version": self.version,
            "description": self.description,
        }


def _scan_forbidden_keys(node: Any) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            key_lower = str(key).strip().lower()
            if key_lower in FORBIDDEN_KEYS:
                raise ManifestValidationError(
                    f"Manifest contains forbidden code-execution key: '{key}'"
                )
            _scan_forbidden_keys(value)
    elif isinstance(node, list):
        for item in node:
            _scan_forbidden_keys(item)


def _validate_relative_file_path(raw_path: str) -> str:
    cleaned = str(raw_path or "").strip()
    if not cleaned:
        raise ManifestValidationError("Manifest file path must not be empty")
    if "\\" in cleaned or cleaned.startswith("/") or ":" in cleaned:
        raise ManifestValidationError(f"Unsafe file path in manifest: '{cleaned}'")
    parts = [part for part in cleaned.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        raise ManifestValidationError(f"Path traversal is forbidden in manifest: '{cleaned}'")
    lowered = cleaned.lower()
    for ext in FORBIDDEN_EXTENSIONS:
        if lowered.endswith(ext):
            raise ManifestValidationError(
                f"Disallowed file extension '{ext}' in manifest file '{cleaned}'"
            )
    return "/".join(parts)


def _coerce_non_empty_tuple(raw: Any, field_name: str) -> Tuple[str, ...]:
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ManifestValidationError(f"Manifest '{field_name}' must be a non-empty list")
    items = tuple(str(v).strip() for v in raw if str(v).strip())
    if not items:
        raise ManifestValidationError(f"Manifest '{field_name}' must contain valid entries")
    return items


def validate_manifest_dict(data: Dict[str, Any]) -> ModelDefinitionManifest:
    """Validate an untrusted manifest dictionary and return an immutable spec."""
    if not isinstance(data, dict):
        raise ManifestValidationError("Manifest root must be a JSON/TOML object")

    _scan_forbidden_keys(data)

    model_id = str(data.get("id") or "").strip().lower()
    if not _MODEL_ID_RE.match(model_id):
        raise ManifestValidationError(
            "Manifest 'id' must match ^[a-z0-9][a-z0-9_-]{1,47}$"
        )

    name = str(data.get("name") or "").strip()
    if not name:
        raise ManifestValidationError("Manifest 'name' is required")

    runtime = str(data.get("runtime") or "").strip().lower()
    if runtime not in ALLOWED_RUNTIMES:
        raise ManifestValidationError(
            f"Unsupported runtime '{runtime}'. Allowed: {', '.join(ALLOWED_RUNTIMES)}"
        )

    try:
        sample_rate = int(data.get("sample_rate"))
    except (TypeError, ValueError) as exc:
        raise ManifestValidationError("Manifest 'sample_rate' must be an integer") from exc
    if not (8000 <= sample_rate <= 96000):
        raise ManifestValidationError("Manifest 'sample_rate' must be between 8000 and 96000 Hz")

    languages = _coerce_non_empty_tuple(data.get("languages"), "languages")
    voices = _coerce_non_empty_tuple(data.get("voices"), "voices")

    license_name = str(data.get("license") or "").strip()
    if not license_name:
        raise ManifestValidationError("Manifest 'license' is required")

    endpoint = str(data.get("endpoint") or "").strip()
    raw_files = data.get("files") or []
    if runtime == "http":
        if not endpoint.startswith(("http://", "https://")):
            raise ManifestValidationError(
                "HTTP runtime manifest requires an http:// or https:// 'endpoint'"
            )
    else:
        if not isinstance(raw_files, list) or not raw_files:
            raise ManifestValidationError(
                f"Runtime '{runtime}' requires a non-empty 'files' list with sha256 checksums"
            )

    files: List[ModelFileSpec] = []
    if isinstance(raw_files, Iterable) and not isinstance(raw_files, (str, bytes, dict)):
        for entry in raw_files:
            if not isinstance(entry, dict):
                raise ManifestValidationError("Each entry in 'files' must be an object")
            rel_path = _validate_relative_file_path(str(entry.get("path") or ""))
            sha = str(entry.get("sha256") or "").strip().lower()
            if not _SHA256_RE.match(sha):
                raise ManifestValidationError(
                    f"File '{rel_path}' requires a valid 64-character hex sha256 checksum"
                )
            role = str(entry.get("role") or "weights").strip() or "weights"
            files.append(ModelFileSpec(path=rel_path, sha256=sha, role=role))

    max_chars_raw = data.get("max_chars", 500)
    try:
        max_chars = max(50, min(10000, int(max_chars_raw)))
    except (TypeError, ValueError) as exc:
        raise ManifestValidationError("Manifest 'max_chars' must be an integer") from exc

    return ModelDefinitionManifest(
        id=model_id,
        name=name,
        runtime=runtime,
        sample_rate=sample_rate,
        languages=languages,
        voices=voices,
        license=license_name,
        files=tuple(files),
        endpoint=endpoint,
        speed_supported=bool(data.get("speed_supported", True)),
        gpu_supported=bool(data.get("gpu_supported", True)),
        max_chars=max_chars,
        text_preprocessing=str(data.get("text_preprocessing") or "none").strip(),
        version=str(data.get("version") or "1.0.0").strip(),
        description=str(data.get("description") or "").strip(),
    )


def load_manifest(path: Path) -> ModelDefinitionManifest:
    """Load and strictly validate a `.json` or `.toml` model manifest file."""
    manifest_path = Path(path)
    suffix = manifest_path.suffix.lower()
    raw_bytes = manifest_path.read_bytes()
    if suffix == ".json":
        parsed = json.loads(raw_bytes.decode("utf-8"))
    elif suffix == ".toml":
        parsed = tomllib.loads(raw_bytes.decode("utf-8"))
    else:
        raise ManifestValidationError(
            f"Unsupported manifest format '{suffix}'. Expected .json or .toml"
        )
    return validate_manifest_dict(parsed)
