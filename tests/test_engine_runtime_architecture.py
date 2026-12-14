"""Contracts for engine manifests, verified installs, capability routing and activity."""

from __future__ import annotations

import io
import json
import os
import subprocess
import tarfile
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from abogen.application.activity import (
    ActivityRecord,
    ActivityRegistry,
    STATE_CANCELLED,
    STATE_COMPLETED,
    STATE_FAILED,
    STATE_NEEDS_ATTENTION,
    STATE_PAUSED,
    STATE_QUEUED,
    STATE_RUNNING,
)
from abogen.application.engines.model_store import (
    INSTALL_STATE_BROKEN,
    INSTALL_STATE_INSTALLED,
    BrokenVariantError,
    ModelStore,
)
from abogen.application.engines.runtime_manager import (
    CompatibilityReport,
    HardwareReport,
    RuntimeManager,
    RUNTIME_STATE_BROKEN,
    RUNTIME_STATE_INSTALLED,
)
from abogen.application.engines.selection import (
    CapabilityUnavailableError,
    resolve_variant_for_capability,
    resolve_variant_path,
)
from abogen.application.engines.service import EngineService
from abogen.domain import huggingface_token
from abogen.domain.engine_manifest import (
    ENGINE_MANIFESTS,
    get_engine,
    get_variant,
    iter_variants,
)
from abogen.domain.settings_core import (
    LLM_STATE_FAILING,
    LLM_STATE_INCOMPLETE,
    LLM_STATE_NOT_CONFIGURED,
    LLM_STATE_UNTESTED,
    LLM_STATE_WORKING,
    LLMNotConfiguredError,
    llm_preflight,
    llm_state,
    record_llm_test,
)


def _hardware(tmp_path: Path) -> HardwareReport:
    return HardwareReport(
        system="linux",
        machine="x86_64",
        python_version="3.12.8",
        cpu_count=8,
        ram_gb=32.0,
        disk_free_bytes=10**12,
        uv_available=True,
    )


def _store(tmp_path: Path, *, downloader=None) -> ModelStore:
    return ModelStore(
        models_dir=tmp_path / "models",
        downloader=downloader,
        hash_on_install=True,
    )


def _write_variant(root: Path, files: dict[str, bytes]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, payload in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    return root


def test_manifest_variant_and_capability_contract() -> None:
    ids = [variant.id for _, variant in iter_variants()]
    assert len(ids) == len(set(ids))
    assert len(ENGINE_MANIFESTS) >= 10
    for engine in ENGINE_MANIFESTS:
        assert engine.variants
        assert engine.version
        for variant in engine.variants:
            assert variant.capabilities
            assert set(variant.capabilities) <= {
                "preset_voices",
                "voice_cloning",
                "voice_design",
                "voice_blend",
            }
            if variant.requires_license_acceptance:
                assert variant.acceptance_key

    qwen = get_engine("qwen3_tts")
    assert qwen is not None
    custom = qwen.variant("qwen3-tts-1.7b-customvoice")
    design = qwen.variant("qwen3-tts-1.7b-voicedesign")
    base = qwen.variant("qwen3-tts-1.7b-base")
    assert custom is not None and custom.capabilities == ("preset_voices",)
    assert design is not None and design.capabilities == ("voice_design",)
    assert base is not None and base.capabilities == ("voice_cloning",)


def test_store_install_verify_and_tamper_detection(tmp_path: Path) -> None:
    payload = b"verified weights" * 128
    downloaded = _write_variant(tmp_path / "download", {"model.safetensors": payload})

    def downloader(repo_id, revision, patterns, token, cache_dir, progress, cancel):
        del repo_id, revision, patterns, token, cache_dir
        progress(0.5, "Downloading")
        return downloaded

    store = _store(tmp_path, downloader=downloader)
    state = store.install("pocket-tts-b6369a24")
    assert state.state == INSTALL_STATE_INSTALLED
    assert state.installed
    record = store.get_record("pocket-tts-b6369a24")
    assert record is not None
    assert Path(record.installed_path) == downloaded.resolve()
    assert store.resolve_path("pocket_tts", "pocket-tts-b6369a24") == downloaded.resolve()

    (downloaded / "model.safetensors").write_bytes(b"tampered")
    broken = store.verify("pocket-tts-b6369a24", full_hash=True)
    assert broken.state == INSTALL_STATE_BROKEN
    assert not broken.installed
    with pytest.raises(BrokenVariantError):
        store.resolve_path("pocket_tts", "pocket-tts-b6369a24")


def test_legacy_hf_cache_is_recorded_in_place(tmp_path: Path, monkeypatch) -> None:
    models = tmp_path / "models"
    hf_cache = models / "hub"
    monkeypatch.setenv("HF_HOME", str(models))
    monkeypatch.setenv("HF_HUB_CACHE", str(hf_cache))
    snapshot = (
        hf_cache
        / "models--kyutai--pocket-tts"
        / "snapshots"
        / "39592ff23c9ef80098bb74895d104c26275fe2c9"
    )
    _write_variant(snapshot, {"model.safetensors": b"legacy"})

    store = _store(tmp_path)
    state = store.state_for(
        get_engine("pocket_tts"),  # type: ignore[arg-type]
        get_variant("pocket-tts-b6369a24")[1],  # type: ignore[index]
    )
    assert state.state == INSTALL_STATE_INSTALLED
    assert state.legacy is True
    assert snapshot.is_dir()
    assert (snapshot / "model.safetensors").read_bytes() == b"legacy"

    # A second catalogue pass must reuse the record, not duplicate it.
    records = store.list_records()
    assert [record.variant_id for record in records].count("pocket-tts-b6369a24") == 1


def test_capability_selection_rejects_preset_only_weights(tmp_path: Path, monkeypatch) -> None:
    models = tmp_path / "models"
    monkeypatch.setenv("HF_HOME", str(models))
    monkeypatch.setenv("HF_HUB_CACHE", str(models / "hub"))
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "settings"))
    (tmp_path / "settings").mkdir()

    store = _store(tmp_path)
    import abogen.application.engines.model_store as store_module

    monkeypatch.setattr(store_module, "_STORE", store)
    custom_weights = _write_variant(tmp_path / "customvoice", {"model.safetensors": b"cv"})
    store._record_legacy(
        get_engine("qwen3_tts"),  # type: ignore[arg-type]
        get_engine("qwen3_tts").variant("qwen3-tts-1.7b-customvoice"),  # type: ignore[union-attr]
        custom_weights,
    )

    with pytest.raises(CapabilityUnavailableError) as exc:
        resolve_variant_for_capability("qwen3_tts", "voice_design")
    assert "qwen3-tts-1.7b-voicedesign" in str(exc.value)
    assert "qwen3-tts-1.7b-customvoice" not in exc.value.required_variant_ids

    design_weights = _write_variant(tmp_path / "design", {"model.safetensors": b"design"})
    store._record_legacy(
        get_engine("qwen3_tts"),  # type: ignore[arg-type]
        get_engine("qwen3_tts").variant("qwen3-tts-1.7b-voicedesign"),  # type: ignore[union-attr]
        design_weights,
    )
    selection = resolve_variant_for_capability("qwen3_tts", "voice_design")
    assert selection.variant.id == "qwen3-tts-1.7b-voicedesign"
    assert selection.path == design_weights.resolve()


def test_runtime_status_and_marker_validation(tmp_path: Path) -> None:
    manager = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=_hardware(tmp_path),
    )
    root = manager.runtime_dir("pocket_tts")
    python = manager._venv_python(root)
    python.parent.mkdir(parents=True)
    python.write_text("#!/usr/bin/env python\n", encoding="utf-8")
    engine = get_engine("pocket_tts")
    assert engine is not None
    manager.marker_path("pocket_tts").write_text(
        json.dumps(
            {
                "engine_id": "pocket_tts",
                "engine_version": engine.version,
                "python_path": str(python),
                "python_version": "3.12",
            }
        ),
        encoding="utf-8",
    )
    status = manager.status("pocket_tts")
    assert status.state == RUNTIME_STATE_INSTALLED
    assert status.python_path == str(python)

    manager.marker_path("pocket_tts").write_text(
        json.dumps(
            {
                "engine_id": "pocket_tts",
                "engine_version": "0",
                "python_path": str(python),
            }
        ),
        encoding="utf-8",
    )
    assert manager.status("pocket_tts").state == RUNTIME_STATE_BROKEN


def test_activity_persistence_restart_and_cancel(tmp_path: Path) -> None:
    path = tmp_path / "activity.json"
    registry = ActivityRegistry(path=path)
    record = registry.start(
        kind="model_download",
        title="Installing Pocket TTS",
        metadata={"engine_id": "pocket_tts", "variant_id": "pocket-tts-b6369a24"},
        activity_id="model:pocket-tts-b6369a24",
    )
    registry.update(record.id, progress=0.4, message="Downloading")
    assert path.is_file()

    restarted = ActivityRegistry(path=path)
    item = restarted.get(record.id)
    assert item is not None
    assert item.state == STATE_NEEDS_ATTENTION
    assert item.actions == ["retry", "dismiss", "open"]

    cancelled = {"value": False}
    second = restarted.start(
        kind="runtime_install",
        title="Installing a runtime",
        activity_id="runtime:pocket_tts",
    )
    restarted.register_cancel(second.id, lambda: cancelled.update(value=True))
    assert restarted.cancel(second.id) is True
    assert cancelled["value"] is True
    assert restarted.get(second.id).state == "cancelled"  # type: ignore[union-attr]

    restarted.update(second.id, state=STATE_COMPLETED, result_summary="Done")
    assert restarted.summary()["badge"] >= 1


def test_activity_clear_finished_clears_all_inactive_states() -> None:
    from abogen.application.events import EventBus

    bus = EventBus(max_progress_hz=1000)
    seen: list[dict] = []
    unsubscribe = bus.subscribe(lambda envelope: seen.append(envelope.to_dict()))
    registry = ActivityRegistry(persist=False, event_bus=bus)
    inactive = {
        "done": STATE_COMPLETED,
        "cancelled": STATE_CANCELLED,
        "failed": STATE_FAILED,
        "attention": STATE_NEEDS_ATTENTION,
    }
    for name, state in inactive.items():
        registry.start(kind="system", title=name, activity_id=name, state=state)
    for name, state in {
        "running": STATE_RUNNING,
        "queued": STATE_QUEUED,
        "paused": STATE_PAUSED,
    }.items():
        registry.start(kind="system", title=name, activity_id=name, state=state)

    seen.clear()
    assert registry.clear_finished() == 4
    remaining = {item["id"] for item in registry.list()}
    assert remaining == {"running", "queued", "paused"}
    assert registry.summary()["total"] == 3

    changed = [event for event in seen if event["type"] == "activity.changed"]
    assert {event["data"]["activity_id"] for event in changed} == set(inactive)
    assert all(event["data"]["state"] in inactive.values() for event in changed)
    unsubscribe()


def test_activity_to_dict_marks_failed_and_attention_as_finished() -> None:
    for state in (STATE_COMPLETED, STATE_CANCELLED, STATE_FAILED, STATE_NEEDS_ATTENTION):
        record = ActivityRecord(id=state, kind="system", title=state, state=state)
        payload = record.to_dict()
        assert payload["finished"] is True
        assert payload["active"] is False
    for state in (STATE_QUEUED, STATE_RUNNING, STATE_PAUSED):
        record = ActivityRecord(id=state, kind="system", title=state, state=state)
        payload = record.to_dict()
        assert payload["finished"] is False
        assert payload["active"] is True


def test_activity_dismiss_emits_changed_event() -> None:
    from abogen.application.events import EventBus

    bus = EventBus(max_progress_hz=1000)
    seen: list[dict] = []
    unsubscribe = bus.subscribe(lambda envelope: seen.append(envelope.to_dict()))
    registry = ActivityRegistry(persist=False, event_bus=bus)
    registry.start(
        kind="system", title="done", activity_id="done", state=STATE_COMPLETED
    )
    seen.clear()
    assert registry.dismiss("done") is True
    assert registry.get("done") is None
    assert [event["type"] for event in seen] == ["activity.changed"]
    assert seen[0]["data"]["activity_id"] == "done"
    unsubscribe()


def test_hf_token_storage_masking_and_env_override(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ABOGEN_HF_TOKEN_PATH", str(tmp_path / "hf.json"))
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGING_FACE_HUB_TOKEN", raising=False)

    assert huggingface_token.status()["configured"] is False
    saved = huggingface_token.save_token("hf_abcdefghijklmnop")
    assert saved["configured"] is True
    assert "abcdefghijklmnop" not in json.dumps(saved)
    mode = os.stat(tmp_path / "hf.json").st_mode & 0o777
    assert mode == 0o600

    monkeypatch.setenv("HF_TOKEN", "hf_environment_token")
    assert huggingface_token.read_token() == "hf_environment_token"
    assert "environment" in huggingface_token.status()["source"]

    huggingface_token.save_token("")
    assert not (tmp_path / "hf.json").exists()


def test_llm_state_machine_and_preflight() -> None:
    base = {"normalization_apostrophe_mode": "llm"}
    assert llm_state(base)["state"] == LLM_STATE_NOT_CONFIGURED
    with pytest.raises(LLMNotConfiguredError):
        llm_preflight(base)

    configured = {**base, "llm_base_url": "http://127.0.0.1:11434/v1"}
    assert llm_state(configured)["state"] == LLM_STATE_INCOMPLETE

    complete = {**configured, "llm_model": "llama3"}
    assert llm_state(complete)["state"] == LLM_STATE_UNTESTED
    with pytest.raises(LLMNotConfiguredError):
        llm_preflight(complete)

    working = {**complete, **record_llm_test(complete, ok=True, message="Ready")}
    assert llm_state(working)["state"] == LLM_STATE_WORKING
    llm_preflight(working)

    failing = {**complete, **record_llm_test(complete, ok=False, message="HTTP 500")}
    assert llm_state(failing)["state"] == LLM_STATE_FAILING
    with pytest.raises(LLMNotConfiguredError):
        llm_preflight(failing)

    # Changing the endpoint invalidates the old test result.
    changed = {**working, "llm_model": "another-model"}
    assert llm_state(changed)["state"] == LLM_STATE_UNTESTED


def test_engine_catalog_exposes_variant_and_runtime_state(tmp_path: Path, monkeypatch) -> None:
    models = tmp_path / "models"
    monkeypatch.setenv("HF_HOME", str(models))
    monkeypatch.setenv("HF_HUB_CACHE", str(models / "hub"))
    settings = tmp_path / "settings"
    settings.mkdir()
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings))

    store = _store(tmp_path)
    runtime = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=models,
        hardware=_hardware(tmp_path),
    )
    values: dict = {}
    service = EngineService(
        model_store=store,
        runtime_manager=runtime,
        settings_provider=lambda: dict(values),
        settings_updater=lambda patch: values.update(patch),
    )
    catalog = service.catalog()
    engines = {engine["id"]: engine for engine in catalog["engines"]}
    assert "qwen3_tts" in engines
    qwen = engines["qwen3_tts"]
    variants = {variant["id"]: variant for variant in qwen["variants"]}
    assert variants["qwen3-tts-1.7b-customvoice"]["capabilities"] == ["preset_voices"]
    assert variants["qwen3-tts-1.7b-voicedesign"]["capabilities"] == ["voice_design"]
    assert qwen["runtime"]["state"] in {"not_installed", "broken"}
    assert catalog["hf_token"]["configured"] in {True, False}
    assert catalog["models"]

    # Active selection refuses uninstalled variants instead of pretending.
    result = service.set_active_variant("qwen3_tts", "qwen3-tts-1.7b-base")
    assert result["ok"] is False

    # Installing one variant records its verified path and makes selection work.
    weights = _write_variant(tmp_path / "base", {"model.safetensors": b"base"})
    store._record_legacy(get_engine("qwen3_tts"), get_engine("qwen3_tts").variant("qwen3-tts-1.7b-base"), weights)  # type: ignore[arg-type,union-attr]
    result = service.set_active_variant("qwen3_tts", "qwen3-tts-1.7b-base")
    assert result["ok"] is True
    assert values["engine_models"]["qwen3_tts"] == "qwen3-tts-1.7b-base"


def test_activity_job_binding_reports_progress() -> None:
    from abogen.application.events import EventBus, ProgressEvent, StatusEvent

    bus = EventBus(max_progress_hz=1000)
    registry = ActivityRegistry(persist=False, event_bus=bus)
    unsubscribe = registry.bind_job_events(bus)
    try:
        bus.publish(StatusEvent(job_id="job1", status="running"))
        bus.publish(
            ProgressEvent(
                job_id="job1",
                percent=42,
                etr="00:05",
                current_chapter="Chapter 2",
            )
        )
        item = registry.get("job:job1")
        assert item is not None
        assert item.state == STATE_RUNNING
        assert item.progress == pytest.approx(0.42)
        assert item.eta_seconds == 5.0

        bus.publish(StatusEvent(job_id="job1", status="completed"))
        item = registry.get("job:job1")
        assert item is not None
        assert item.state == STATE_COMPLETED
    finally:
        unsubscribe()


def test_create_pipeline_never_downloads_missing_weights(monkeypatch) -> None:
    from types import SimpleNamespace

    import abogen.tts_plugin.utils as utils
    from abogen.tts_plugin.errors import ModelNotFoundError

    monkeypatch.setattr(
        "abogen.application.engines.runtime_manager.get_runtime_manager",
        lambda: SimpleNamespace(
            status=lambda engine_id: SimpleNamespace(installed=False)
        ),
    )
    monkeypatch.setattr(
        "abogen.application.model_manager.resolve_model_target",
        lambda engine_id, model_id: ("KittenML/kitten-tts-mini-0.8", None),
    )
    monkeypatch.setattr(
        "abogen.application.engines.selection.ensure_local_weights",
        lambda *args, **kwargs: None,
    )

    with pytest.raises(ModelNotFoundError):
        utils.create_pipeline("kitten_tts")


def test_extract_tarball_safely_skips_links(tmp_path: Path) -> None:
    """Upstream repositories ship benign links that must never fail an install."""
    from abogen.application.engines.runtime_manager import _extract_tarball_safely

    archive = tmp_path / "source-part-0.tar.gz"
    with tarfile.open(archive, "w:gz") as bundle:
        def add_file(name: str, data: bytes = b"") -> None:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))

        add_file("Matcha-TTS-main/README.md", b"hello")
        add_file("Matcha-TTS-main/matcha/requirements.txt", b"torch\n")
        symlink = tarfile.TarInfo("Matcha-TTS-main/data")
        symlink.type = tarfile.SYMTYPE
        symlink.linkname = "matcha/data"
        bundle.addfile(symlink)
        hardlink = tarfile.TarInfo("Matcha-TTS-main/README-copy.md")
        hardlink.type = tarfile.LNKTYPE
        hardlink.linkname = "Matcha-TTS-main/README.md"
        bundle.addfile(hardlink)

    destination = tmp_path / "source"
    _extract_tarball_safely(archive, destination)

    assert (destination / "README.md").read_text(encoding="utf-8") == "hello"
    assert (destination / "matcha" / "requirements.txt").is_file()
    assert not (destination / "data").exists()
    assert not (destination / "README-copy.md").exists()
    assert destination.is_dir()
    assert [item for item in destination.iterdir() if item.is_symlink()] == []


def test_extract_tarball_safely_rejects_traversal_and_absolute_paths(
    tmp_path: Path,
) -> None:
    from abogen.application.engines.runtime_manager import _extract_tarball_safely

    traversal = tmp_path / "traversal.tar.gz"
    with tarfile.open(traversal, "w:gz") as bundle:
        info = tarfile.TarInfo("../escape.txt")
        info.size = len(b"nope")
        bundle.addfile(info, io.BytesIO(b"nope"))

    with pytest.raises(RuntimeError, match="traversal"):
        _extract_tarball_safely(traversal, tmp_path / "traversal-out")
    assert not (tmp_path / "escape.txt").exists()

    absolute = tmp_path / "absolute.tar.gz"
    with tarfile.open(absolute, "w:gz") as bundle:
        info = tarfile.TarInfo("/etc/abogen-escape.txt")
        info.size = len(b"nope")
        bundle.addfile(info, io.BytesIO(b"nope"))

    with pytest.raises(RuntimeError, match="absolute path"):
        _extract_tarball_safely(absolute, tmp_path / "absolute-out")
    assert not Path("/etc/abogen-escape.txt").exists()


def test_runtime_pip_install_uses_the_installer_supported_flag(
    tmp_path: Path, monkeypatch
) -> None:
    """uv rejects pip's --progress-bar flag, which failed every runtime install."""
    engine = get_engine("kokoro")
    manager = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=_hardware(tmp_path),
    )
    calls: list[list[str]] = []

    def fake_run(engine_id, args, **kwargs):
        calls.append(list(args))
        return 0

    log_path = tmp_path / "install.log"
    with log_path.open("w", encoding="utf-8") as handle:
        monkeypatch.setattr(manager, "_uv", lambda: "/usr/bin/uv")
        monkeypatch.setattr(manager, "_run", fake_run)
        manager._pip_install(
            engine,
            tmp_path / "python",
            ["kokoro==0.9.4"],
            index_url="",
            constraints=None,
            cwd=None,
            env={},
            log_handle=handle,
            progress=lambda *_: None,
            cancel_event=None,
            start=0.0,
            span=1.0,
        )
        monkeypatch.setattr(manager, "_uv", lambda: None)
        manager._pip_install(
            engine,
            tmp_path / "python",
            ["kokoro==0.9.4"],
            index_url="",
            constraints=None,
            cwd=None,
            env={},
            log_handle=handle,
            progress=lambda *_: None,
            cancel_event=None,
            start=0.0,
            span=1.0,
        )

    assert "--no-progress" in calls[0]
    assert "--progress-bar" not in calls[0]
    assert calls[1][1:4] == ["-m", "pip", "install"]
    assert "--progress-bar" in calls[1] and "off" in calls[1]


def test_runtime_install_errors_include_the_log_tail(tmp_path: Path) -> None:
    engine = get_engine("kokoro")
    manager = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=_hardware(tmp_path),
    )
    log_path = tmp_path / "install.log"
    log_path.write_text(
        "=== 2026-12-13 06:57:50 installing Kokoro 82M 1.0.0 ===\n"
        "error: unexpected argument '--progress-bar' found\n"
        "Usage: uv pip install ...\n",
        encoding="utf-8",
    )
    tail = manager._log_tail(log_path)
    assert "unexpected argument" in tail
    assert "Usage: uv pip install" in tail
    assert "installing Kokoro" not in tail


def test_runtime_install_failure_reports_the_log_tail(tmp_path: Path, monkeypatch) -> None:
    manager = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=_hardware(tmp_path),
    )

    def fail_to_create(*args, **kwargs):
        with manager.log_path("kokoro").open("a", encoding="utf-8") as handle:
            handle.write("error: unexpected argument '--progress-bar' found\n")
        raise RuntimeError("Could not create the environment")

    monkeypatch.setattr(manager, "_create_venv", fail_to_create)
    with pytest.raises(RuntimeError) as excinfo:
        manager.install("kokoro")
    message = str(excinfo.value)
    assert "Could not create the environment" in message
    assert "Last log lines" in message
    assert "unexpected argument" in message


def test_runtime_install_failure_cleans_up_temporary_artifacts(
    tmp_path: Path, monkeypatch
) -> None:
    """A failed install keeps only logs/install.log, never temp dirs or archives."""
    manager = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=_hardware(tmp_path),
    )
    monkeypatch.setattr(
        manager,
        "compatibility",
        lambda engine_id: CompatibilityReport(
            engine_id=engine_id, compatible=True, reasons=[]
        ),
    )

    def fail_to_create(engine, root, *, env, **kwargs):
        root.mkdir(parents=True, exist_ok=True)
        (root / "source").mkdir(parents=True, exist_ok=True)
        (root / "source" / "requirements.txt").write_text("torch\n", encoding="utf-8")
        (root / "source-part-0.tar.gz").write_bytes(b"archive")
        raise RuntimeError("Could not create the environment")

    monkeypatch.setattr(manager, "_create_venv", fail_to_create)
    with pytest.raises(RuntimeError):
        manager.install("kokoro")

    temp_root = tmp_path / "models" / "tmp"
    assert temp_root.is_dir()
    assert list(temp_root.iterdir()) == []
    log_text = manager.log_path("kokoro").read_text(encoding="utf-8")
    assert "installing Kokoro" in log_text


def test_engine_service_queues_multiple_selected_models(
    tmp_path: Path, monkeypatch
) -> None:
    store = _store(tmp_path)
    runtime = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=_hardware(tmp_path),
    )
    values: dict = {}
    activity = ActivityRegistry(
        path=tmp_path / "activity.json", persist=False
    )
    service = EngineService(
        activity=activity,
        model_store=store,
        runtime_manager=runtime,
        settings_provider=lambda: dict(values),
        settings_updater=lambda patch: values.update(patch),
    )

    entered = threading.Event()
    release = threading.Event()
    runtime_calls: list[str] = []

    def fake_runtime_install(engine_id: str, **kwargs) -> None:
        runtime_calls.append(engine_id)
        if len(runtime_calls) == 1:
            entered.set()
            release.wait(3)

    def fake_store_install(variant_id: str, **kwargs) -> None:
        return None

    monkeypatch.setattr(runtime, "install", fake_runtime_install)
    monkeypatch.setattr(store, "install", fake_store_install)

    first = service.start_install("qwen3-tts-1.7b-customvoice")
    assert first["started"] is True
    assert entered.wait(2) is True

    second = service.start_install("qwen3-tts-1.7b-base")
    assert second["started"] is True
    assert second["queued"] is True
    assert service.is_busy("qwen3_tts") is True

    queued = [item for item in activity.list() if item["state"] == "queued"]
    assert [item["metadata"]["variant_id"] for item in queued] == [
        "qwen3-tts-1.7b-base"
    ]

    release.set()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        states = {
            item["metadata"].get("variant_id"): item["state"]
            for item in activity.list()
            if item["metadata"].get("variant_id")
        }
        if (
            states.get("qwen3-tts-1.7b-customvoice") == "completed"
            and states.get("qwen3-tts-1.7b-base") == "completed"
        ):
            break
        time.sleep(0.02)
    assert states.get("qwen3-tts-1.7b-customvoice") == "completed"
    assert states.get("qwen3-tts-1.7b-base") == "completed"
    assert service.is_busy("qwen3_tts") is False


def test_capability_display_order_is_canonical() -> None:
    from abogen.domain.engine_manifest import (
        CAPABILITIES,
        CAPABILITY_VOICE_BLEND,
        CAPABILITY_VOICE_CLONING,
        CAPABILITY_VOICE_DESIGN,
        CAPABILITY_PRESET_VOICES,
    )

    assert CAPABILITIES == (
        CAPABILITY_VOICE_CLONING,
        CAPABILITY_VOICE_DESIGN,
        CAPABILITY_PRESET_VOICES,
        CAPABILITY_VOICE_BLEND,
    )

    pocket = get_engine("pocket_tts")
    pocket_variant = pocket.variants[0]  # type: ignore[union-attr]
    assert pocket_variant.capabilities == (
        CAPABILITY_VOICE_CLONING,
        CAPABILITY_PRESET_VOICES,
    )
    assert pocket.capabilities == (  # type: ignore[union-attr]
        CAPABILITY_VOICE_CLONING,
        CAPABILITY_PRESET_VOICES,
    )
    assert pocket_variant.to_dict()["capabilities"] == [
        CAPABILITY_VOICE_CLONING,
        CAPABILITY_PRESET_VOICES,
    ]

    kokoro = get_engine("kokoro")
    assert kokoro.capabilities == (  # type: ignore[union-attr]
        CAPABILITY_PRESET_VOICES,
        CAPABILITY_VOICE_BLEND,
    )


def test_manifest_records_seed_anchor_and_support_repositories() -> None:
    """Design consistency and extra repositories are declared per variant."""
    qwen = get_engine("qwen3_tts")
    assert qwen is not None
    design = qwen.variant("qwen3-tts-1.7b-voicedesign")
    base = qwen.variant("qwen3-tts-1.7b-base")
    assert design is not None and base is not None
    assert design.supports_seed is True
    assert design.supports_reference_anchor is True
    assert design.anchor_variant_id == "qwen3-tts-1.7b-base"
    assert base.supports_reference_anchor is False
    assert base.clone_requires_transcript is True

    omnivoice = get_engine("omnivoice")
    assert omnivoice is not None
    omni_variant = omnivoice.variant("omnivoice-0.6b")
    assert omni_variant is not None
    assert omni_variant.supports_seed is True
    assert omni_variant.supports_reference_anchor is True
    assert omni_variant.anchor_variant_id == "omnivoice-0.6b"

    breeze = get_engine("breeze_tts_2")
    assert breeze is not None
    breeze_variant = breeze.variant("breeze-tts-2-q8")
    assert breeze_variant is not None
    assert breeze_variant.supports_seed is True
    assert breeze_variant.supports_reference_anchor is True

    # The extra repository list is part of the manifest contract, so the
    # store has one place to read support repositories from.
    assert design.extra_repos == ()
    assert design.to_dict()["extra_repos"] == []


def test_default_downloader_progress_bar_supports_tqdm_concurrency(
    tmp_path: Path, monkeypatch
) -> None:
    """The downloader's bar must work where huggingface_hub uses it.

    huggingface_hub hands ``tqdm_class`` to ``tqdm.contrib.concurrent``, which
    calls ``get_lock()`` on the class. A duck-typed bar fails with
    "type object '_ProgressBar' has no attribute 'get_lock'".
    """
    import huggingface_hub
    from tqdm.contrib.concurrent import thread_map

    store = _store(tmp_path)
    snapshot_dir = tmp_path / "snapshot"
    snapshot_dir.mkdir()
    (snapshot_dir / "config.json").write_text("{}", encoding="utf-8")
    reported: list[float] = []

    def fake_snapshot_download(**kwargs: object) -> str:
        bar_class = kwargs["tqdm_class"]
        assert bar_class.get_lock() is not None  # type: ignore[attr-defined]

        def work(index: int) -> None:
            bar = bar_class(total=10, desc=f"file-{index}")  # type: ignore[operator]
            bar.update(10)
            bar.close()

        thread_map(work, range(3), tqdm_class=bar_class, max_workers=2)
        return str(snapshot_dir)

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_snapshot_download)

    path = store._default_downloader(
        "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
        None,
        (),
        None,
        tmp_path / "cache",
        lambda ratio, message: reported.append(ratio),
        None,
    )

    assert path == snapshot_dir
    assert reported, "download progress reached the activity callback"
    assert all(0.0 <= ratio <= 0.99 for ratio in reported)


def test_worker_environment_uses_the_active_models_folder(
    tmp_path: Path, monkeypatch
) -> None:
    settings = tmp_path / "settings"
    settings.mkdir()
    models = tmp_path / "external-drive"
    (settings / "config.json").write_text(
        json.dumps(
            {
                "model_folders": [str(models)],
                "active_model_folder": str(models),
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings))
    for key in (
        "ABOGEN_HF_HOME",
        "HF_HOME",
        "ABOGEN_HF_HOME_AUTO",
        "HF_HUB_CACHE",
        "HUGGINGFACE_HUB_CACHE",
        "TRANSFORMERS_CACHE",
    ):
        monkeypatch.delenv(key, raising=False)

    manager = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        hardware=_hardware(tmp_path),
    )
    env = manager.worker_environment("pocket_tts", offline=False)

    assert env["HF_HOME"] == str(models / "huggingface")
    assert env["HF_HUB_CACHE"] == str(models / "huggingface" / "hub")
    assert env["HUGGINGFACE_HUB_CACHE"] == str(models / "huggingface" / "hub")
    assert env["TRANSFORMERS_CACHE"] == str(models / "huggingface" / "hub")


def _cuda_hardware(tmp_path: Path, system: str = "linux") -> HardwareReport:
    return replace(
        _hardware(tmp_path),
        system=system,
        cuda_available=True,
        cuda_device_name="Test GPU",
        cuda_driver_version="550.54.14",
        cuda_vram_gb=16.0,
    )


def test_torch_index_matches_the_pinned_torch_version(tmp_path: Path) -> None:
    """torch 2.6 has no cu128 wheels, so the index must follow the pin."""
    manager = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=_cuda_hardware(tmp_path),
    )
    linux = _cuda_hardware(tmp_path)
    assert manager._torch_index(linux, "2.6.0")[0] == (
        "https://download.pytorch.org/whl/cu126"
    )
    assert manager._torch_index(linux, "2.6.0")[1] == "CUDA 12.6"
    assert manager._torch_index(linux, "2.9.1")[0] == (
        "https://download.pytorch.org/whl/cu128"
    )
    assert manager._torch_index(linux, "2.9.1")[1] == "CUDA 12.8"
    # An unspecified pin keeps the historical Linux default.
    assert manager._torch_index(linux, "")[0] == (
        "https://download.pytorch.org/whl/cu128"
    )

    windows = _cuda_hardware(tmp_path, system="win32")
    assert manager._torch_index(windows, "2.6.0")[0] == (
        "https://download.pytorch.org/whl/cu126"
    )
    # Windows moved to cu128 from torch 2.8 on, same as Linux from 2.7.
    assert manager._torch_index(windows, "2.9.1")[0] == (
        "https://download.pytorch.org/whl/cu128"
    )
    assert manager._torch_index(windows, "2.11.0")[0] == (
        "https://download.pytorch.org/whl/cu128"
    )


def test_uv_subprocesses_disable_host_config(tmp_path: Path, monkeypatch) -> None:
    engine = get_engine("kokoro")
    assert engine is not None
    manager = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=_hardware(tmp_path),
    )
    calls: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(engine_id, args, **kwargs):
        calls.append((list(args), dict(kwargs["env"])))
        return 0

    monkeypatch.setattr(manager, "_run", fake_run)
    monkeypatch.setattr(manager, "_uv", lambda: "/usr/bin/uv")
    root = tmp_path / "venv"
    python = manager._venv_python(root)
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    with (tmp_path / "install.log").open("w", encoding="utf-8") as handle:
        manager._create_venv(
            engine,
            root,
            env={},
            log_handle=handle,
            progress=lambda *_: None,
            cancel_event=None,
            start=0.0,
            span=1.0,
        )
        manager._pip_install(
            engine,
            python,
            ["kokoro==0.9.4"],
            index_url="",
            constraints=None,
            cwd=None,
            env={},
            log_handle=handle,
            progress=lambda *_: None,
            cancel_event=None,
            start=0.0,
            span=1.0,
        )

    assert len(calls) == 2
    assert all(call[0][0] == "/usr/bin/uv" for call in calls)
    assert all(call[1].get("UV_NO_CONFIG") == "1" for call in calls)


def test_run_terminates_a_timed_out_process(tmp_path: Path, monkeypatch) -> None:
    manager = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=_hardware(tmp_path),
    )

    class _TimedOutProcess:
        pid = 4242

        def __init__(self) -> None:
            self.stdout = iter(["still working\n"])
            self.killed = False

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired(cmd="uv", timeout=timeout)

        def kill(self) -> None:
            self.killed = True

    proc = _TimedOutProcess()
    terminated: list[object] = []
    monkeypatch.setattr(manager, "_popen", lambda *args, **kwargs: proc)
    monkeypatch.setattr(manager, "_terminate", lambda item: terminated.append(item))

    log_path = tmp_path / "install.log"
    with log_path.open("w", encoding="utf-8") as handle, pytest.raises(
        RuntimeError
    ) as excinfo:
        manager._run(
            "kokoro",
            ["/usr/bin/uv", "pip", "install", "kokoro==0.9.4"],
            cwd=None,
            env={},
            log_handle=handle,
            progress=lambda *_: None,
            cancel_event=None,
            start=0.0,
            span=1.0,
        )

    assert terminated == [proc]
    assert proc.killed is True
    assert "timed out" in str(excinfo.value)
    assert manager._processes == {}


def test_store_remove_preserves_a_snapshot_shared_by_two_variants(
    tmp_path: Path, monkeypatch
) -> None:
    models = tmp_path / "models"
    hub = models / "hub"
    monkeypatch.setenv("HF_HOME", str(models))
    monkeypatch.setenv("HF_HUB_CACHE", str(hub))
    snapshot = (
        hub / "models--kyutai--pocket-tts" / "snapshots" / "rev1"
    )
    _write_variant(snapshot, {"model.safetensors": b"shared weights"})

    store = _store(tmp_path)
    engine = get_engine("qwen3_tts")
    assert engine is not None
    first = engine.variant("qwen3-tts-1.7b-base")
    second = engine.variant("qwen3-tts-1.7b-customvoice")
    assert first is not None and second is not None
    store._record_legacy(engine, first, snapshot)
    store._record_legacy(engine, second, snapshot)

    report = store.remove_variant(first.id)
    assert report["removed"] is True
    assert report["shared"] is True
    assert report["freed_bytes"] == 0
    # The sibling variant's files must survive untouched.
    assert (snapshot / "model.safetensors").read_bytes() == b"shared weights"
    assert store.get_record(first.id) is None
    assert store.state_for_record(store.get_record(second.id)).installed is True  # type: ignore[arg-type]

    # Removing the last owner deletes the repository and reports the space.
    final = store.remove_variant(second.id)
    assert final["removed"] is True
    assert final["shared"] is False
    assert final["freed_bytes"] > 0
    assert not snapshot.exists()


def test_find_hf_snapshot_refuses_a_different_snapshot_for_a_pinned_revision(
    tmp_path: Path, monkeypatch
) -> None:
    from abogen.application.engines.model_store import _find_hf_snapshot

    hub = tmp_path / "hub"
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setenv("HF_HUB_CACHE", str(hub))
    snapshot = (
        hub / "models--example--pinned-revision" / "snapshots" / "other-revision"
    )
    _write_variant(snapshot, {"model.safetensors": b"wrong revision"})

    assert _find_hf_snapshot("example/pinned-revision", "pinned-revision") is None
    # Without a pin the latest local snapshot is still usable.
    assert _find_hf_snapshot("example/pinned-revision", "") == snapshot


def test_runtime_install_pins_caches_into_the_active_folder(
    tmp_path: Path, monkeypatch
) -> None:
    settings = tmp_path / "settings"
    settings.mkdir()
    active = tmp_path / "external-drive"
    active.mkdir()
    (settings / "config.json").write_text(
        json.dumps(
            {
                "model_folders": [str(active)],
                "active_model_folder": str(active),
                "model_storage_configured": True,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings))
    for key in (
        "ABOGEN_RUNTIMES_DIR",
        "ABOGEN_HF_HOME",
        "HF_HOME",
        "ABOGEN_HF_HOME_AUTO",
        "HF_HUB_CACHE",
        "HUGGINGFACE_HUB_CACHE",
        "TRANSFORMERS_CACHE",
    ):
        monkeypatch.delenv(key, raising=False)

    manager = RuntimeManager(hardware=_hardware(tmp_path))
    captured: list[dict[str, str]] = []

    monkeypatch.setattr(
        manager,
        "compatibility",
        lambda engine_id: CompatibilityReport(
            engine_id=engine_id, compatible=True, reasons=[]
        ),
    )

    def fake_create(engine, root, *, env, **kwargs):
        captured.append(dict(env))
        root.mkdir(parents=True, exist_ok=True)
        python = manager._venv_python(root)
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        return python

    monkeypatch.setattr(manager, "_create_venv", fake_create)
    monkeypatch.setattr(manager, "_pip_install", lambda *args, **kwargs: None)
    monkeypatch.setattr(manager, "_self_test", lambda *args, **kwargs: None)

    status = manager.install("kokoro")

    assert status.installed is True
    env = captured[0]
    assert env["HF_HOME"] == str(active / "huggingface")
    assert env["HF_HUB_CACHE"] == str(active / "huggingface" / "hub")
    assert env["HUGGINGFACE_HUB_CACHE"] == str(active / "huggingface" / "hub")
    assert env["UV_CACHE_DIR"] == str(active / "cache" / "uv")
    assert env["PIP_CACHE_DIR"] == str(active / "cache" / "uv")
    assert env["TMPDIR"] == str(active / "tmp")
    assert env["TEMP"] == str(active / "tmp")
    assert env["TMP"] == str(active / "tmp")
    assert Path(status.python_path).is_relative_to(active / "runtimes")
    assert ".config" not in status.python_path


def test_selection_refuses_a_broken_variant_record(
    tmp_path: Path, monkeypatch
) -> None:
    import abogen.application.engines.model_store as store_module

    monkeypatch.setenv("HF_HOME", str(tmp_path / "models"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "models" / "hub"))
    store = _store(tmp_path)
    monkeypatch.setattr(store_module, "_STORE", store)
    engine = get_engine("pocket_tts")
    assert engine is not None
    variant = get_variant("pocket-tts-b6369a24")
    assert variant is not None
    weights = _write_variant(
        tmp_path / "weights", {"model.safetensors": b"healthy weights"}
    )
    store._record_legacy(engine, variant[1], weights)
    assert resolve_variant_path("pocket_tts", variant[1].id) == weights.resolve()

    # A size change makes the record fail verification; selection must not
    # return the half-broken path.
    (weights / "model.safetensors").write_bytes(b"tampered")
    with pytest.raises(BrokenVariantError):
        resolve_variant_path("pocket_tts", variant[1].id)
    with pytest.raises(CapabilityUnavailableError):
        resolve_variant_for_capability("pocket_tts", "voice_cloning")
