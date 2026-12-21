"""Contracts for hardware routing, install step reporting and verification."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from abogen.adapters.http.routers.models import router as models_router
from abogen.application.activity import ActivityRegistry
from abogen.application.engines.model_store import (
    INSTALL_STATE_BROKEN,
    INSTALL_STATE_INSTALLED,
    INSTALL_STATE_NOT_INSTALLED,
    ModelStore,
)
from abogen.application.engines.audiocpp_manager import (
    AudioCppEngineManager,
    CompatibilityReport,
    HardwareReport,
)
from abogen.application.engines.service import (
    EngineService,
    _compute_routing,
    classify_install_error,
)
from abogen.domain.engine_manifest import ENGINE_MANIFESTS, get_engine


def _hardware(**overrides) -> HardwareReport:
    values = {
        "system": "linux",
        "machine": "x86_64",
                "cpu_count": 8,
        "ram_gb": 32.0,
        "disk_free_bytes": 10**12,
    }
    values.update(overrides)
    return HardwareReport(**values)


def _compat(
    engine_id: str = "", *, compatible: bool = True, reasons=None
) -> CompatibilityReport:
    return CompatibilityReport(
        engine_id=engine_id,
        compatible=compatible,
        reasons=list(reasons or []),
    )


def _write_variant(root: Path, files: dict[str, bytes]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, payload in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    return root


@pytest.fixture()
def isolated_storage(tmp_path: Path, monkeypatch) -> Path:
    """Point every cache and settings lookup at the test folder."""
    models = tmp_path / "models"
    settings = tmp_path / "settings"
    settings.mkdir()
    monkeypatch.setenv("HF_HOME", str(models))
    monkeypatch.setenv("HF_HUB_CACHE", str(models / "hub"))
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings))
    monkeypatch.setenv("ABOGEN_RUNTIMES_DIR", str(tmp_path / "runtimes"))
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGING_FACE_HUB_TOKEN", raising=False)
    return models


def _service(
    tmp_path: Path,
    *,
    hardware: HardwareReport | None = None,
    activity: ActivityRegistry | None = None,
    settings: dict | None = None,
) -> EngineService:
    values = settings if settings is not None else {}
    store = ModelStore(models_dir=tmp_path / "models")
    runtime = AudioCppEngineManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=hardware or _hardware(),
    )
    return EngineService(
        activity=activity,
        model_store=store,
        runtime_manager=runtime,
        settings_provider=lambda: dict(values),
        settings_updater=lambda patch: values.update(patch),
    )


# -- hardware routing ------------------------------------------------------


def test_routing_reports_cuda_acceleration() -> None:
    routing = _compute_routing(
        get_engine("kokoro"),  # type: ignore[arg-type]
        _hardware(
            cuda_available=True,
            cuda_device_name="NVIDIA GeForce RTX 4090",
            cuda_driver_version="560.35",
            cuda_vram_gb=24.0,
        ),
        _compat("kokoro"),
    )
    assert routing["effective_device"] == "cuda"
    assert routing["status"] == "accelerated"
    assert routing["label"] == "CUDA"
    assert routing["reason"] == "Runs on NVIDIA GeForce RTX 4090"


def test_routing_reports_apple_silicon_mps() -> None:
    routing = _compute_routing(
        get_engine("kokoro"),  # type: ignore[arg-type]
        _hardware(system="darwin", machine="arm64", apple_silicon=True),
        _compat("kokoro"),
    )
    assert routing["effective_device"] == "mps"
    assert routing["status"] == "accelerated"
    assert routing["label"] == "Apple Silicon (MPS)"
    assert routing["reason"]


def test_routing_reports_cpu_only_engine() -> None:
    routing = _compute_routing(
        get_engine("kokoro"),  # type: ignore[arg-type]
        _hardware(),
        _compat("kokoro"),
    )
    assert routing["effective_device"] == "cpu"
    assert routing["status"] == "cpu_only"
    assert routing["label"] == "CPU"
    assert routing["reason"] == "Runs on CPU."


def test_routing_reports_cpu_fallback_for_gpu_recommended_engine() -> None:
    routing = _compute_routing(
        get_engine("qwen3_tts"),  # type: ignore[arg-type]
        _hardware(),
        _compat("qwen3_tts"),
    )
    assert routing["effective_device"] == "cpu"
    assert routing["status"] == "cpu_fallback"
    assert routing["label"] == "CPU fallback"
    assert routing["reason"] == "No compatible GPU detected; runs on CPU."


def test_routing_reports_unavailable_engine_with_reasons() -> None:
    reasons = [
        "Breeze-TTS-2 requires an NVIDIA GPU with CUDA.",
        "No NVIDIA GPU was detected.",
    ]
    routing = _compute_routing(
        get_engine("breeze_tts_2"),  # type: ignore[arg-type]
        _hardware(),
        _compat("breeze_tts_2", compatible=False, reasons=reasons),
    )
    assert routing["effective_device"] == "unavailable"
    assert routing["status"] == "unavailable"
    assert routing["label"] == "Unavailable"
    assert routing["reason"] == " ".join(reasons)


# -- install error classification ------------------------------------------


@pytest.mark.parametrize(
    ("message", "category", "action_hint"),
    [
        ("OSError: [Errno 28] No space left on device", "disk", "storage"),
        (
            "401 Client Error: access to model is gated. Unauthorized.",
            "gated",
            "hf_token",
        ),
        ("Connection reset: Remote end closed connection without response", "network", "retry"),
        ("CUDA out of memory. Tried to allocate 2.00 GiB", "memory", "memory"),
        (
            "audio.cpp runtime self-test failed",
            "runtime",
            "repair",
        ),
        ("This engine is not supported on this platform; requires CUDA", "hardware", ""),
        ("something entirely unexpected happened", "unknown", "retry"),
    ],
)
def test_classify_install_error_categories(
    message: str, category: str, action_hint: str
) -> None:
    result = classify_install_error(RuntimeError(message))
    assert result["category"] == category
    assert result["action_hint"] == action_hint
    assert result["remediation"]
    assert set(result) == {"category", "remediation", "action_hint"}


def test_classify_install_error_accepts_exception_without_message() -> None:
    class OddFailure(Exception):
        pass

    result = classify_install_error(OddFailure())
    assert result["category"] == "unknown"
    assert result["action_hint"] == "retry"

    # A bare timeout is still recognized by its exception type.
    assert classify_install_error(TimeoutError())["category"] == "network"


# -- catalogue -------------------------------------------------------------


def test_catalog_reports_routing_and_capability_preferences(
    tmp_path: Path, isolated_storage: Path
) -> None:
    hardware = _hardware(
        cuda_available=True,
        cuda_device_name="NVIDIA GeForce RTX 4090",
        cuda_vram_gb=24.0,
    )
    service = _service(
        tmp_path,
        hardware=hardware,
        settings={
            "engine_variant_preferences": {
                "qwen3_tts": {"voice_cloning": "qwen3-tts-1.7b-base"}
            }
        },
    )
    catalog = service.catalog()
    engines = {item["id"]: item for item in catalog["engines"]}
    assert set(engines) == {engine.id for engine in ENGINE_MANIFESTS}

    kokoro = engines["kokoro"]
    assert kokoro["routing"] == {
        "effective_device": "cuda",
        "status": "accelerated",
        "label": "CUDA",
        "reason": "Runs on NVIDIA GeForce RTX 4090",
    }
    assert kokoro["capability_preferences"] == {}

    qwen = engines["qwen3_tts"]
    assert qwen["capability_preferences"] == {
        "voice_cloning": "qwen3-tts-1.7b-base"
    }
    assert qwen["routing"]["effective_device"] == "cuda"

    # Every engine card carries both keys, always as plain dictionaries.
    for engine in catalog["engines"]:
        assert isinstance(engine["routing"], dict)
        assert set(engine["routing"]) == {
            "effective_device",
            "status",
            "label",
            "reason",
        }
        assert isinstance(engine["capability_preferences"], dict)


def test_catalog_routing_marks_incompatible_engines_unavailable(
    tmp_path: Path, isolated_storage: Path, monkeypatch
) -> None:
    service = _service(tmp_path)
    monkeypatch.setattr(
        service.runtime,
        "compatibility",
        lambda engine_id: _compat(
            engine_id,
            compatible=engine_id != "breeze_tts_2",
            reasons=["This engine needs a CUDA GPU."]
            if engine_id == "breeze_tts_2"
            else [],
        ),
    )
    catalog = service.catalog()
    engines = {item["id"]: item for item in catalog["engines"]}
    assert engines["breeze_tts_2"]["routing"] == {
        "effective_device": "unavailable",
        "status": "unavailable",
        "label": "Unavailable",
        "reason": "This engine needs a CUDA GPU.",
    }
    assert engines["kokoro"]["routing"]["status"] == "cpu_only"


# -- weight verification ---------------------------------------------------


def _write_install_record(store: ModelStore, tmp_path: Path) -> Path:
    from abogen.application.engines.model_store import InstallFile, InstallRecord, sha256_file

    engine = get_engine("pocket_tts")
    variant = engine.variant("pocket-tts-b6369a24")  # type: ignore[union-attr]
    weights = _write_variant(
        tmp_path / "weights" / "pocket",
        {"pocket-tts-english-q8_0.gguf": b"verified weights" * 64},
    )
    target = weights / "pocket-tts-english-q8_0.gguf"
    record = InstallRecord(
        engine_id=engine.id,  # type: ignore[union-attr]
        variant_id=variant.id,
        installed_path=str(weights),
        installed_at=1.0,
        verified_at=1.0,
        size_on_disk=target.stat().st_size,
        files=[InstallFile(path=target.name, size=target.stat().st_size, sha256=sha256_file(target))],
        manifest_version=engine.version,  # type: ignore[union-attr]
        folder_root=str(store.models_dir),
    )
    store._load_records()[variant.id] = record
    store._write_records()
    store.invalidate_variant(variant.id)
    return weights


def test_verify_variant_reports_installed_and_broken(
    tmp_path: Path, isolated_storage: Path
) -> None:
    service = _service(tmp_path)
    store = service.store
    weights = _write_install_record(store, tmp_path)

    result = service.verify_variant("pocket-tts-b6369a24", full_hash=True)
    assert result["ok"] is True
    assert result["known"] is True
    assert result["installed"] is True
    assert result["variant_id"] == "pocket-tts-b6369a24"
    assert result["engine_id"] == "pocket_tts"
    assert result["state"] == INSTALL_STATE_INSTALLED
    assert result["broken_reason"] == ""
    assert result["verified_at"] > 0
    assert result["message"]

    (weights / "pocket-tts-english-q8_0.gguf").write_bytes(b"tampered")
    broken = service.verify_variant("pocket-tts-b6369a24", full_hash=True)
    assert broken["ok"] is False
    assert broken["installed"] is False
    assert broken["state"] == INSTALL_STATE_BROKEN
    assert broken["broken_reason"]


def test_verify_variant_handles_unknown_and_uninstalled_models(
    tmp_path: Path, isolated_storage: Path, monkeypatch
) -> None:
    service = _service(tmp_path)

    unknown = service.verify_variant("not-a-real-variant")
    assert unknown["ok"] is False
    assert unknown["known"] is False
    assert unknown["engine_id"] == ""
    assert "Unknown model variant" in unknown["message"]

    missing = service.verify_variant("kokoro-82m")
    assert missing["ok"] is False
    assert missing["known"] is True
    assert missing["engine_id"] == "kokoro"
    assert missing["state"] == INSTALL_STATE_NOT_INSTALLED
    assert "not installed" in missing["message"]


def test_verify_variant_endpoint(
    tmp_path: Path, isolated_storage: Path, monkeypatch
) -> None:
    service = _service(tmp_path)
    app = FastAPI()
    app.include_router(models_router)
    app.state.runtime = SimpleNamespace(engine_service=service)
    client = TestClient(app)

    unknown = client.post("/api/models/variants/not-a-real-variant/verify")
    assert unknown.status_code == 404

    missing = client.post("/api/models/variants/kokoro-82m/verify")
    assert missing.status_code == 409
    assert missing.json()["detail"]["state"] == INSTALL_STATE_NOT_INSTALLED

    _write_install_record(service.store, tmp_path)
    verified = client.post("/api/models/variants/pocket-tts-b6369a24/verify")
    assert verified.status_code == 200
    payload = verified.json()
    assert payload["ok"] is True
    assert payload["state"] == INSTALL_STATE_INSTALLED
    assert payload["variant_id"] == "pocket-tts-b6369a24"


# -- install step reporting ------------------------------------------------


def _activity(tmp_path: Path, engine_id: str, variant_id: str) -> ActivityRegistry:
    registry = ActivityRegistry(path=tmp_path / "activity.json", persist=False)
    registry.start(
        kind="model_download",
        title="Installing a model",
        activity_id="model:test",
        metadata={"engine_id": engine_id, "variant_id": variant_id},
    )
    return registry


def test_install_failure_reports_classified_error_and_setup_steps(
    tmp_path: Path, isolated_storage: Path, monkeypatch
) -> None:
    activity = _activity(tmp_path, "qwen3_tts", "qwen3-tts-1.7b-customvoice")
    service = _service(tmp_path, activity=activity)

    def fail_runtime_install(engine_id: str, **kwargs) -> None:
        raise RuntimeError("No space left on device while creating the runtime")

    monkeypatch.setattr(service.runtime, "install", fail_runtime_install)

    engine = get_engine("qwen3_tts")
    variant = engine.variant("qwen3-tts-1.7b-customvoice")  # type: ignore[union-attr]
    service._run_install(  # type: ignore[arg-type]
        engine, variant, "model:test", threading.Event()
    )

    record = activity.get("model:test")
    assert record is not None
    assert record.state == "failed"
    metadata = record.metadata
    assert metadata["error_category"] == "disk"
    assert metadata["action_hint"] == "storage"
    assert "Free space" in metadata["remediation"]
    steps = {step["id"]: step for step in metadata["setup_steps"]}
    assert list(steps) == ["preflight", "runtime", "weights", "verify"]
    assert steps["preflight"]["state"] == "done"
    assert steps["runtime"]["state"] == "failed"
    assert "No space left" in steps["runtime"]["detail"]
    assert steps["weights"]["state"] == "skipped"
    assert steps["verify"]["state"] == "skipped"


def test_install_success_reports_completed_setup_steps(
    tmp_path: Path, isolated_storage: Path, monkeypatch
) -> None:
    activity = _activity(tmp_path, "kokoro", "kokoro-82m")
    service = _service(tmp_path, activity=activity)
    monkeypatch.setattr(
        service.runtime,
        "status",
        lambda engine_id: SimpleNamespace(installed=True, state="installed"),
    )
    monkeypatch.setattr(
        service.store,
        "install",
        lambda variant_id, **kwargs: SimpleNamespace(
            installed=True, broken_reason="", state="installed"
        ),
    )

    engine = get_engine("kokoro")
    variant = engine.variant("kokoro-82m")  # type: ignore[union-attr]
    service._run_install(  # type: ignore[arg-type]
        engine, variant, "model:test", threading.Event()
    )

    record = activity.get("model:test")
    assert record is not None
    assert record.state == "completed"
    steps = {step["id"]: step for step in record.metadata["setup_steps"]}
    assert steps["preflight"]["state"] == "done"
    assert steps["runtime"]["state"] == "skipped"
    assert steps["weights"]["state"] == "done"
    assert steps["verify"]["state"] == "done"
    assert "error_category" not in record.metadata


def test_runtime_install_failure_reports_setup_steps(
    tmp_path: Path, isolated_storage: Path, monkeypatch
) -> None:
    registry = ActivityRegistry(path=tmp_path / "activity.json", persist=False)
    registry.start(
        kind="runtime_install",
        title="Installing a runtime",
        activity_id="runtime:kokoro",
        metadata={"engine_id": "kokoro"},
    )
    service = _service(tmp_path, activity=registry)

    def fail_runtime_install(engine_id: str, **kwargs) -> None:
        raise RuntimeError("The self-test for Kokoro failed. Missing module.")

    monkeypatch.setattr(service.runtime, "install", fail_runtime_install)
    engine = get_engine("kokoro")
    service._run_runtime_install(  # type: ignore[arg-type]
        engine, "runtime:kokoro", threading.Event(), False
    )

    record = registry.get("runtime:kokoro")
    assert record is not None
    assert record.state == "failed"
    assert record.metadata["error_category"] == "runtime"
    assert record.metadata["action_hint"] == "repair"
    steps = {step["id"]: step for step in record.metadata["setup_steps"]}
    assert steps["preflight"]["state"] == "done"
    assert steps["runtime"]["state"] == "failed"
    assert steps["weights"]["state"] == "skipped"
    assert steps["verify"]["state"] == "skipped"
