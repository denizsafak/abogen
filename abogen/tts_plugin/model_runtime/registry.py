"""Manifest model discovery, SHA-256 verification, import/export, and Engine wrapper."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from abogen.domain.model_paths import resolve_models_dir
from abogen.tts_plugin.capabilities import VoiceLister
from abogen.tts_plugin.engine import Engine, EngineSession
from abogen.tts_plugin.errors import EngineError, ModelNotFoundError
from abogen.tts_plugin.manifest import (
    AudioFormatManifest,
    EngineManifest,
    PluginManifest,
    RequirementManifest,
    VoiceManifest,
)
from abogen.tts_plugin.model_runtime.backends import RuntimeBackend, get_backend
from abogen.tts_plugin.model_runtime.hardware import HardwareProfile, detect_hardware
from abogen.tts_plugin.model_runtime.schema import (
    ManifestValidationError,
    ModelDefinitionManifest,
    load_manifest,
)
from abogen.tts_plugin.optional_engine import encode_wav_and_segment
from abogen.tts_plugin.speed import (
    GLOBAL_SPEED_MAX,
    GLOBAL_SPEED_MIN,
    apply_tempo,
    clamp_speed,
)
from abogen.tts_plugin.types import (
    AudioFormat,
    Duration,
    SynthesisRequest,
    SynthesizedAudio,
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().lower()


def verify_manifest_files(
    manifest: ModelDefinitionManifest,
    models_dir: Path,
) -> Dict[str, Path]:
    """Verify every declared local file exists and matches its SHA-256 digest."""
    if manifest.runtime == "http":
        return {}
    model_root = (Path(models_dir) / manifest.id).resolve()
    verified: Dict[str, Path] = {}
    for file_spec in manifest.files:
        candidate = (model_root / file_spec.path).resolve()
        try:
            candidate.relative_to(model_root)
        except ValueError as exc:
            raise ManifestValidationError(
                f"Resolved path escapes model directory: {file_spec.path}"
            ) from exc
        if not candidate.is_file():
            raise ModelNotFoundError(
                f"Missing model file '{file_spec.path}' for manifest '{manifest.id}' "
                f"(expected in {model_root})"
            )
        actual_sha = _sha256_file(candidate)
        if actual_sha != file_spec.sha256.lower():
            raise ValueError(
                f"Checksum mismatch for '{file_spec.path}' in '{manifest.id}': "
                f"expected {file_spec.sha256[:12]}..., got {actual_sha[:12]}..."
            )
        verified[file_spec.role if file_spec.role not in verified else file_spec.path] = candidate
    return verified


def build_plugin_manifest(manifest: ModelDefinitionManifest) -> PluginManifest:
    """Adapt a validated drop-in model manifest into Abogen's PluginManifest."""
    voices = tuple(
        VoiceManifest(id=v, name=v, tags=manifest.languages)
        for v in manifest.voices
    )
    caps: List[str] = ["voice_list", "languages"]
    if manifest.speed_supported:
        caps.append("speed")
    return PluginManifest(
        id=f"manifest:{manifest.id}",
        name=manifest.name,
        version=manifest.version,
        api_version="1.0",
        description=manifest.description or f"{manifest.name} ({manifest.runtime} manifest model)",
        author=manifest.license,
        capabilities=tuple(caps),
        requires=RequirementManifest(),
        engine=EngineManifest(
            audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
        ),
        voices=voices,
    )


class ManifestDrivenSession(EngineSession):
    """Session backed by a ``RuntimeBackend`` and SHA-256 verified files."""

    def __init__(self, engine: "ManifestDrivenEngine") -> None:
        self._engine = engine
        self._disposed = False

    def synthesize(self, request: SynthesisRequest) -> SynthesizedAudio:
        if self._disposed or self._engine._disposed:
            raise EngineError("Manifest session or engine has been disposed")
        text = str(request.text or "").strip()
        if not text:
            raise EngineError("Synthesis text must not be empty")

        handle = self._engine._ensure_loaded()
        params = (
            request.parameters.values
            if hasattr(request.parameters, "values")
            else (request.parameters or {})
        )
        voice_key = str(
            (request.voice.key if hasattr(request.voice, "key") else request.voice)
            or self._engine.definition.voices[0]
        )
        language = str(params.get("language") or self._engine.definition.languages[0])
        requested_speed = clamp_speed(
            float(params.get("speed", 1.0) or 1.0),
            GLOBAL_SPEED_MIN,
            GLOBAL_SPEED_MAX,
        )
        native_speed = requested_speed if self._engine.definition.speed_supported else 1.0
        pcm, sr = self._engine.backend.synthesize(
            handle,
            self._engine.definition,
            text,
            voice_key,
            language,
            native_speed,
        )
        if not self._engine.definition.speed_supported and abs(requested_speed - 1.0) >= 0.01:
            pcm = apply_tempo(pcm, requested_speed, sr)
        wav_bytes, segment, duration = encode_wav_and_segment(pcm, sr, text)
        return SynthesizedAudio(
            data=wav_bytes,
            format=AudioFormat(mime="audio/wav", extension="wav"),
            duration=Duration(seconds=duration),
            segments=(segment,),
        )

    def dispose(self) -> None:
        self._disposed = True


class ManifestDrivenEngine(Engine, VoiceLister):
    """Generic TTS plugin engine powered cleanly by a model manifest + backend."""

    def __init__(
        self,
        definition: ModelDefinitionManifest,
        models_dir: Path,
        *,
        backend: Optional[RuntimeBackend] = None,
        hardware: Optional[HardwareProfile] = None,
    ) -> None:
        self.definition = definition
        self.models_dir = Path(models_dir)
        self.backend = backend or get_backend(definition.runtime)
        self.hardware = hardware
        self._plugin_manifest = build_plugin_manifest(definition)
        self._handle: Any = None
        self._disposed = False

    @property
    def manifest(self) -> PluginManifest:
        return self._plugin_manifest

    def listVoices(self, sourceId: str = "builtin") -> List[VoiceManifest]:
        del sourceId
        return list(self._plugin_manifest.voices or ())

    def _ensure_loaded(self) -> Any:
        if self._handle is not None:
            return self._handle
        verified = verify_manifest_files(self.definition, self.models_dir)
        hw = self.hardware or detect_hardware()
        self._handle = self.backend.load(self.definition, verified, hw)
        return self._handle

    def createSession(self) -> EngineSession:
        if self._disposed:
            raise EngineError("Engine has been disposed")
        return ManifestDrivenSession(self)

    def dispose(self) -> None:
        self._disposed = True
        if self._handle is not None:
            self.backend.dispose(self._handle)
            self._handle = None


@dataclass(frozen=True)
class ManifestDiscoveryResult:
    """Result from scanning the drop-in manifests directory."""

    manifests: tuple[ModelDefinitionManifest, ...]
    errors: tuple[Dict[str, str], ...]


class ManifestModelRegistry:
    """Registry managing drop-in `.json`/`.toml` model definitions under `<models_dir>/manifests`."""

    def __init__(self, models_dir: Optional[Path] = None) -> None:
        self.models_dir = Path(models_dir).expanduser().resolve() if models_dir else resolve_models_dir()
        self.manifests_dir = self.models_dir / "manifests"

    def discover(self) -> ManifestDiscoveryResult:
        if not self.manifests_dir.is_dir():
            return ManifestDiscoveryResult(manifests=(), errors=())
        loaded: List[ModelDefinitionManifest] = []
        errors: List[Dict[str, str]] = []
        for candidate in sorted(self.manifests_dir.iterdir()):
            if not candidate.is_file() or candidate.suffix.lower() not in (".json", ".toml"):
                continue
            try:
                loaded.append(load_manifest(candidate))
            except Exception as exc:
                errors.append({"file": str(candidate), "error": str(exc)})
        return ManifestDiscoveryResult(manifests=tuple(loaded), errors=tuple(errors))

    def create_engine_factory(
        self,
        manifest: ModelDefinitionManifest,
        *,
        backend: Optional[RuntimeBackend] = None,
    ) -> Callable[..., Engine]:
        models_dir = self.models_dir

        def _factory(**_kwargs: Any) -> Engine:
            return ManifestDrivenEngine(manifest, models_dir, backend=backend)

        return _factory

    @staticmethod
    def export_manifest(manifest: ModelDefinitionManifest, dest_path: Path) -> Path:
        """Write a validated manifest to a portable `.json` definition file."""
        out = Path(dest_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(manifest.to_dict(), indent=2) + "\n", encoding="utf-8")
        return out

    def import_manifest(self, source_path: Path, *, overwrite: bool = False) -> ModelDefinitionManifest:
        """Strictly validate an external manifest file before copying it into ``manifests_dir``."""
        manifest = load_manifest(source_path)
        self.manifests_dir.mkdir(parents=True, exist_ok=True)
        dest = self.manifests_dir / f"{manifest.id}.json"
        if dest.exists() and not overwrite:
            raise FileExistsError(f"Manifest '{manifest.id}' already exists in {self.manifests_dir}")
        self.export_manifest(manifest, dest)
        return manifest
