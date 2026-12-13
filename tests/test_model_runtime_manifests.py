"""Tests for B5 manifest-driven model schema, hardware probe, registry, and PluginManager."""

from __future__ import annotations

import hashlib
import json

import numpy as np
import pytest

from abogen.tts_plugin.model_runtime import (
    ManifestModelRegistry,
    ManifestValidationError,
    ModelDefinitionManifest,
    RuntimeBackend,
    detect_hardware,
    load_manifest,
    validate_manifest_dict,
)
from abogen.tts_plugin.plugin_manager import PluginManager
from abogen.tts_plugin.types import (
    AudioFormat,
    ParameterValues,
    SynthesisRequest,
    VoiceSelection,
)


def _valid_manifest_dict(sha256: str) -> dict:
    return {
        "id": "custom_onnx_demo",
        "name": "Custom ONNX Narrator",
        "runtime": "onnx",
        "sample_rate": 24000,
        "languages": ["en-US", "fr-FR"],
        "voices": ["narrator_a", "narrator_b"],
        "license": "Apache-2.0",
        "speed_supported": True,
        "gpu_supported": True,
        "files": [{"path": "model.onnx", "sha256": sha256, "role": "weights"}],
    }


def test_schema_rejects_unsafe_files_traversal_and_code_keys() -> None:
    good_sha = "a" * 64
    valid = validate_manifest_dict(_valid_manifest_dict(good_sha))
    assert valid.id == "custom_onnx_demo"

    # Rejects pickle / PyTorch legacy / executable extensions
    for bad_file in ("weights.pkl", "model.pt", "model.pth", "plugin.py", "native.so"):
        bad = _valid_manifest_dict(good_sha)
        bad["files"] = [{"path": bad_file, "sha256": good_sha}]
        with pytest.raises(ManifestValidationError):
            validate_manifest_dict(bad)

    # Rejects path traversal
    traversal = _valid_manifest_dict(good_sha)
    traversal["files"] = [{"path": "../../etc/passwd.onnx", "sha256": good_sha}]
    with pytest.raises(ManifestValidationError):
        validate_manifest_dict(traversal)

    # Rejects code-execution keys anywhere in the manifest
    for key in ("exec", "eval", "trust_remote_code", "python_code", "command"):
        evil = _valid_manifest_dict(good_sha)
        evil[key] = "import os"
        with pytest.raises(ManifestValidationError):
            validate_manifest_dict(evil)


def test_toml_manifest_and_sha256_verification_and_mock_backend(tmp_path) -> None:
    models_dir = tmp_path / "models"
    model_files = models_dir / "custom_onnx_demo"
    manifests_dir = models_dir / "manifests"
    model_files.mkdir(parents=True)
    manifests_dir.mkdir(parents=True)

    weight_bytes = b"ONNX-DUMMY-PAYLOAD"
    good_sha = hashlib.sha256(weight_bytes).hexdigest()
    (model_files / "model.onnx").write_bytes(weight_bytes)

    toml_path = manifests_dir / "custom_onnx_demo.toml"
    toml_path.write_text(
        f"""
id = "custom_onnx_demo"
name = "Custom ONNX Narrator"
runtime = "onnx"
sample_rate = 24000
languages = ["en-US"]
voices = ["narrator_a"]
license = "Apache-2.0"

[[files]]
path = "model.onnx"
sha256 = "{good_sha}"
role = "weights"
""",
        encoding="utf-8",
    )
    loaded = load_manifest(toml_path)
    assert isinstance(loaded, ModelDefinitionManifest)

    registry = ManifestModelRegistry(models_dir=models_dir)
    discovery = registry.discover()
    assert len(discovery.manifests) == 1
    assert discovery.errors == ()

    class _MockBackend(RuntimeBackend):
        runtime_id = "onnx"

        def is_available(self) -> bool:
            return True

        def load(self, manifest, verified_files, hardware):
            assert "weights" in verified_files
            assert "CPUExecutionProvider" in hardware.execution_providers
            return {"loaded": manifest.id}

        def synthesize(self, handle, manifest, text, voice, language, speed):
            del handle, manifest, text, voice, language, speed
            return np.full(4800, 0.1, dtype=np.float32), 24000

    factory = registry.create_engine_factory(loaded, backend=_MockBackend())
    engine = factory()
    assert [v.id for v in engine.listVoices()] == ["narrator_a"]
    session = engine.createSession()
    audio = session.synthesize(
        SynthesisRequest(
            text="Hello manifest",
            voice=VoiceSelection(source="builtin", key="narrator_a"),
            parameters=ParameterValues(values={"speed": 1.0, "language": "en-US"}),
            format=AudioFormat(mime="audio/wav", extension="wav"),
        )
    )
    assert audio.data.startswith(b"RIFF")
    session.dispose()
    engine.dispose()

    # Checksum mismatch rejects model before loading backend
    (model_files / "model.onnx").write_bytes(b"TAMPERED")
    tampered_engine = factory()
    tampered_session = tampered_engine.createSession()
    with pytest.raises(ValueError, match="Checksum mismatch"):
        tampered_session.synthesize(
            SynthesisRequest(
                text="Should fail",
                voice=VoiceSelection(source="builtin", key="narrator_a"),
                parameters=ParameterValues(values={}),
                format=AudioFormat(mime="audio/wav", extension="wav"),
            )
        )
    tampered_session.dispose()
    tampered_engine.dispose()


def test_export_import_hardware_and_plugin_manager(monkeypatch, tmp_path) -> None:
    hw = detect_hardware()
    assert hw.cpu_count >= 1
    assert "CPUExecutionProvider" in hw.execution_providers

    models_dir = tmp_path / "models"
    registry = ManifestModelRegistry(models_dir=models_dir)
    manifest = validate_manifest_dict(_valid_manifest_dict("b" * 64))
    exported = registry.export_manifest(manifest, tmp_path / "share" / "demo.json")
    assert json.loads(exported.read_text(encoding="utf-8"))["id"] == "custom_onnx_demo"

    imported = registry.import_manifest(exported)
    assert imported.id == "custom_onnx_demo"

    monkeypatch.setenv("HF_HOME", str(models_dir))
    mgr = PluginManager()
    mgr.discover()
    ids = {p.id for p in mgr.list_plugins()}
    assert "manifest:custom_onnx_demo" in ids
