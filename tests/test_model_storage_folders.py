"""Configurable model storage folders: install, move, unavailable drives, jail.

Each test uses temporary folders and a fake downloader. No network access and
no real model weights are involved.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from collections import namedtuple
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import AppRuntime, create_default_runtime
from abogen.adapters.http.security import derive_session_value
from abogen.application.engines.model_store import (
    INSTALL_STATE_INSTALLED,
    INSTALL_STATE_UNAVAILABLE,
    UNAVAILABLE_FOLDER_REASON,
    DownloadCancelled,
    ModelStore,
)
from abogen.application.engines.runtime_manager import (
    HardwareReport,
    RuntimeManager,
)
from abogen.application.engines.service import LOCK_REASON, EngineService
from abogen.application.settings_service import SettingsService
from abogen.domain.engine_manifest import get_engine, get_variant
from abogen.domain.model_paths import (
    format_size_bytes,
    resolve_hf_home,
    resolve_models_dir,
    resolve_runtimes_dir,
    validate_model_folder,
)

VARIANT_ID = "pocket-tts-b6369a24"
TOKEN = "storage-test-token-0123456789abcdef"


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep settings and Hugging Face homes inside the test folder."""
    settings = tmp_path / "settings"
    settings.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hf" / "hub"))
    # Mark the test cache as an automatic value so a configured models folder
    # can take precedence, exactly like the bootstrap does in a real process.
    monkeypatch.setenv("ABOGEN_HF_HOME_AUTO", str(tmp_path / "hf"))
    monkeypatch.delenv("ABOGEN_HF_HOME", raising=False)
    monkeypatch.delenv("ABOGEN_RUNTIMES_DIR", raising=False)
    return settings


def _hardware(tmp_path: Path) -> HardwareReport:
    return HardwareReport(
        system="linux",
        machine="x86_64",
        python_version="3.12.8",
        cpu_count=8,
        ram_gb=32.0,
        disk_free_bytes=10**13,
        uv_available=True,
    )


def _symlink_downloader(tmp_path: Path) -> Any:
    """Fake downloader that returns a snapshot containing a symlink."""
    counter = {"value": 0}

    def downloader(
        repo_id: str,
        revision: Any,
        patterns: Any,
        token: Any,
        cache_dir: Path,
        progress: Any,
        cancel: Any,
    ) -> Path:
        del repo_id, revision, patterns, token, cache_dir, cancel
        counter["value"] += 1
        root = tmp_path / "downloads" / f"snapshot-{counter['value']}"
        root.mkdir(parents=True, exist_ok=True)
        (root / "model.safetensors").write_bytes(b"verified weights")
        real = root / "real.bin"
        real.write_bytes(b"linked payload")
        (root / "linked.bin").symlink_to(real)
        if progress is not None:
            progress(0.5, "Downloading")
        return root

    return downloader


def _store(tmp_path: Path, downloader: Any = None) -> ModelStore:
    return ModelStore(
        models_dir=tmp_path / "models",
        downloader=downloader,
        hash_on_install=True,
    )


def _iter_symlinks(root: Path) -> List[Path]:
    return [path for path in root.rglob("*") if path.is_symlink()]


def _write_settings_config(settings: Path, **values: Any) -> None:
    (settings / "config.json").write_text(json.dumps(values), encoding="utf-8")


def test_install_into_chosen_folder_is_symlink_free_and_recorded(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "Second Drive"
    store = _store(tmp_path, downloader=_symlink_downloader(tmp_path))

    state = store.install(VARIANT_ID, target_folder=folder)

    assert state.state == INSTALL_STATE_INSTALLED
    assert state.installed is True
    assert Path(state.storage_folder) == folder.resolve()

    record = store.get_record(VARIANT_ID)
    assert record is not None
    assert Path(record.folder_root) == folder.resolve()
    assert Path(record.installed_path).is_relative_to(folder.resolve() / "weights")
    assert Path(record.installed_path).is_relative_to(folder.resolve())

    installs = folder / "abogen" / "installs.json"
    assert installs.is_file()
    payload = json.loads(installs.read_text(encoding="utf-8"))
    assert [item["variant_id"] for item in payload["installs"]] == [VARIANT_ID]
    assert payload["installs"][0]["folder_root"] == str(folder.resolve())

    weights = folder / "weights"
    assert _iter_symlinks(weights) == []
    assert (Path(record.installed_path) / "linked.bin").read_bytes() == b"linked payload"
    assert store.resolve_path("pocket_tts", VARIANT_ID) == Path(record.installed_path)
    assert (folder / "tmp").is_dir()
    assert state.to_dict()["storage_folder"] == str(folder.resolve())


def test_single_storage_folder_setup_succeeds_with_no_models(
    tmp_path: Path, isolated_storage: Path
) -> None:
    store = _store(tmp_path)
    runtime = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=store.models_dir,
        hardware=_hardware(tmp_path),
    )
    values: Dict[str, Any] = {}
    service = EngineService(
        model_store=store,
        runtime_manager=runtime,
        settings_provider=lambda: dict(values),
        settings_updater=lambda patch: values.update(patch),
    )

    listed = service.list_storage_folders()
    assert listed["folder"] is None
    assert listed["folders"] == []
    assert listed["model_storage_configured"] is False
    assert listed["locked"] is False
    assert listed["installed_model_count"] == 0
    assert listed["lock_reason"] == ""
    assert listed["disk_free_bytes"] > 0

    folder = tmp_path / "first drive"
    chosen = service.set_active_storage_folder(str(folder))
    assert chosen["ok"] is True
    assert chosen["locked"] is False
    assert chosen["folders"] == [str(folder.resolve())]
    assert values["model_folders"] == [str(folder.resolve())]
    assert values["active_model_folder"] == str(folder.resolve())
    assert values["model_storage_configured"] is True

    listed = service.list_storage_folders()
    assert listed["folder"] is not None
    assert listed["folder"]["path"] == str(folder.resolve())
    assert len(listed["folders"]) == 1
    assert listed["active_model_folder"] == str(folder.resolve())
    assert listed["model_storage_configured"] is True
    assert listed["locked"] is False

    catalog = service.catalog()
    assert catalog["active_model_folder"] == str(folder.resolve())
    assert catalog["model_storage_configured"] is True
    assert catalog["storage_folders"] == [str(folder.resolve())]
    assert catalog["models"]
    assert all("storage_folder" in item for item in catalog["models"])


def test_changing_storage_folder_is_locked_until_models_are_removed(
    tmp_path: Path, isolated_storage: Path
) -> None:
    store = _store(tmp_path, downloader=_symlink_downloader(tmp_path))
    runtime = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=store.models_dir,
        hardware=_hardware(tmp_path),
    )
    values: Dict[str, Any] = {}
    service = EngineService(
        model_store=store,
        runtime_manager=runtime,
        settings_provider=lambda: dict(values),
        settings_updater=lambda patch: values.update(patch),
    )

    first = tmp_path / "first drive"
    second = tmp_path / "second-drive"
    assert service.set_active_storage_folder(str(first))["ok"] is True
    store.install(VARIANT_ID, target_folder=first)

    locked, count = service.has_installed_models()
    assert locked is True
    assert count >= 1
    assert service.list_storage_folders()["locked"] is True
    assert service.list_storage_folders()["lock_reason"] == LOCK_REASON

    rejected = service.set_active_storage_folder(str(second))
    assert rejected["ok"] is False
    assert rejected["locked"] is True
    assert rejected["message"] == LOCK_REASON
    assert values["active_model_folder"] == str(first.resolve())
    assert values["model_folders"] == [str(first.resolve())]

    removed = service.remove_variant(VARIANT_ID)
    assert removed["removed"] is True
    assert service.has_installed_models() == (False, 0)
    assert service.list_storage_folders()["locked"] is False

    switched = service.set_active_storage_folder(str(second))
    assert switched["ok"] is True
    assert values["model_folders"] == [str(second.resolve())]
    assert values["active_model_folder"] == str(second.resolve())
    assert second.exists(), "switching folders must not create or delete user data"


def test_installed_runtime_locks_the_storage_folder(tmp_path: Path) -> None:
    store = _store(tmp_path)
    runtime = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=store.models_dir,
        hardware=_hardware(tmp_path),
    )
    values: Dict[str, Any] = {}
    service = EngineService(
        model_store=store,
        runtime_manager=runtime,
        settings_provider=lambda: dict(values),
        settings_updater=lambda patch: values.update(patch),
    )
    first = tmp_path / "first"
    second = tmp_path / "second"
    service.set_active_storage_folder(str(first))

    engine = get_engine("pocket_tts")
    root = runtime.runtime_dir("pocket_tts")
    python = runtime._venv_python(root)
    python.parent.mkdir(parents=True)
    python.write_text("#!/usr/bin/env python\n", encoding="utf-8")
    runtime.marker_path("pocket_tts").write_text(
        json.dumps(
            {
                "engine_id": "pocket_tts",
                "engine_version": engine.version if engine is not None else "",
                "python_path": str(python),
                "python_version": "3.12",
            }
        ),
        encoding="utf-8",
    )

    assert service.has_installed_models()[0] is True
    rejected = service.set_active_storage_folder(str(second))
    assert rejected["locked"] is True
    assert values["active_model_folder"] == str(first.resolve())

    assert service.remove_runtime("pocket_tts")["removed"] is True
    assert service.has_installed_models() == (False, 0)
    assert service.set_active_storage_folder(str(second))["ok"] is True


def test_catalog_and_storage_report_the_active_folder_disk(
    tmp_path: Path, isolated_storage: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    active = tmp_path / "external-drive"
    active.mkdir()
    _write_settings_config(
        isolated_storage,
        model_folders=[str(active)],
        active_model_folder=str(active),
        model_storage_configured=True,
    )
    holder = {"active_free": 262_000_000_000, "settings_free": 32_100_000_000}
    Usage = namedtuple("Usage", "total used free")

    def fake_disk_usage(path: Any) -> Any:
        text = str(path)
        if text == str(active) or text.startswith(str(active) + "/"):
            return Usage(0, 0, holder["active_free"])
        return Usage(0, 0, holder["settings_free"])

    monkeypatch.setattr(shutil, "disk_usage", fake_disk_usage)

    store = _store(tmp_path)
    runtime = RuntimeManager(runtimes_dir=tmp_path / "runtimes")
    values: Dict[str, Any] = {
        "model_folders": [str(active)],
        "active_model_folder": str(active),
        "model_storage_configured": True,
    }
    service = EngineService(
        model_store=store,
        runtime_manager=runtime,
        settings_provider=lambda: dict(values),
        settings_updater=lambda patch: values.update(patch),
    )

    catalog = service.catalog(refresh=True)
    assert catalog["disk_free_bytes"] == holder["active_free"]
    assert catalog["disk_free_label"] == format_size_bytes(holder["active_free"])
    assert catalog["hardware"]["disk_free_bytes"] == holder["active_free"]

    listed = service.list_storage_folders()
    assert listed["disk_free_bytes"] == holder["active_free"]
    assert listed["disk_free_label"] == format_size_bytes(holder["active_free"])
    assert listed["folder"]["free_bytes"] == holder["active_free"]

    # The runtime report is cached for expensive hardware details but its disk
    # fields are always re-read, so installs and removals show up immediately.
    assert runtime.hardware().disk_free_bytes == holder["active_free"]
    holder["active_free"] = 111_000_000_000
    assert runtime.hardware().disk_free_bytes == holder["active_free"]
    assert service.catalog(refresh=True)["disk_free_bytes"] == holder["active_free"]


def test_move_variant_copies_verifies_switches_and_cleans_old(
    tmp_path: Path,
) -> None:
    source_folder = tmp_path / "source Drive"
    target_folder = tmp_path / "target-drive"
    store = _store(tmp_path, downloader=_symlink_downloader(tmp_path))
    store.install(VARIANT_ID, target_folder=source_folder)
    record = store.get_record(VARIANT_ID)
    assert record is not None
    old_path = Path(record.installed_path)
    payload = (old_path / "model.safetensors").read_bytes()

    progress: List[float] = []
    state = store.move_variant(
        VARIANT_ID,
        target_folder,
        progress=lambda ratio, message: progress.append(ratio),
    )

    assert state.state == INSTALL_STATE_INSTALLED
    assert state.installed is True
    moved = store.get_record(VARIANT_ID)
    assert moved is not None
    assert Path(moved.folder_root) == target_folder.resolve()
    assert Path(moved.installed_path).is_relative_to(target_folder.resolve() / "weights")
    assert (Path(moved.installed_path) / "model.safetensors").read_bytes() == payload
    assert moved.files
    assert progress and progress[-1] == pytest.approx(1.0)

    source_records = json.loads(
        (source_folder / "abogen" / "installs.json").read_text(encoding="utf-8")
    )
    assert source_records["installs"] == []
    target_records = json.loads(
        (target_folder / "abogen" / "installs.json").read_text(encoding="utf-8")
    )
    assert [item["variant_id"] for item in target_records["installs"]] == [VARIANT_ID]
    assert not old_path.exists(), "the old app-owned copy is removed after verification"
    assert list((target_folder / "tmp").glob(".move-*")) == []
    assert store.resolve_path("pocket_tts", VARIANT_ID) == Path(moved.installed_path)
    assert store.state_for(
        get_engine("pocket_tts"),  # type: ignore[arg-type]
        get_variant(VARIANT_ID)[1],  # type: ignore[index]
    ).installed


def test_cancelled_move_leaves_the_original_install_intact(tmp_path: Path) -> None:
    source_folder = tmp_path / "source"
    target_folder = tmp_path / "target"
    store = _store(tmp_path, downloader=_symlink_downloader(tmp_path))
    store.install(VARIANT_ID, target_folder=source_folder)
    record = store.get_record(VARIANT_ID)
    assert record is not None
    old_path = Path(record.installed_path)

    cancel = threading.Event()
    cancel.set()
    with pytest.raises(DownloadCancelled):
        store.move_variant(
            VARIANT_ID, target_folder, cancel_event=cancel
        )

    unchanged = store.get_record(VARIANT_ID)
    assert unchanged is not None
    assert Path(unchanged.folder_root) == source_folder.resolve()
    assert Path(unchanged.installed_path) == old_path
    assert (old_path / "model.safetensors").is_file()
    assert not (target_folder / "weights" / "pocket_tts" / VARIANT_ID).exists()
    staging = target_folder / "tmp"
    assert not staging.exists() or list(staging.glob(".move-*")) == []


def test_unplugged_folder_is_unavailable_then_recovers(
    tmp_path: Path, isolated_storage: Path
) -> None:
    folder = tmp_path / "removable-drive"
    _write_settings_config(isolated_storage, model_folders=[str(folder)])
    store = _store(tmp_path, downloader=_symlink_downloader(tmp_path))
    store.install(VARIANT_ID, target_folder=folder)
    engine = get_engine("pocket_tts")
    variant = get_variant(VARIANT_ID)[1]  # type: ignore[index]
    assert store.state_for(engine, variant).installed  # type: ignore[arg-type]

    # A fresh store (simulating an app restart) knows the record from the
    # primary mirror even after the drive is gone.
    restarted = _store(tmp_path)
    away = tmp_path / "drive-unplugged"
    folder.rename(away)
    unavailable = restarted.state_for(engine, variant)  # type: ignore[arg-type]
    assert unavailable.state == INSTALL_STATE_UNAVAILABLE
    assert unavailable.installed is False
    assert unavailable.broken_reason == UNAVAILABLE_FOLDER_REASON
    assert restarted.get_record(VARIANT_ID) is not None, "the record must be kept"

    away.rename(folder)
    recovered = restarted.state_for(engine, variant)  # type: ignore[arg-type]
    assert recovered.state == INSTALL_STATE_INSTALLED
    assert recovered.installed is True


def test_free_space_check_rejects_a_too_small_target(tmp_path: Path) -> None:
    folder = tmp_path / "tiny-drive"
    result = validate_model_folder(str(folder), required_bytes=10**18)
    assert result["ok"] is False
    assert result["writable"] is True
    assert "Not enough free space" in result["error"]


def test_spaces_and_non_ascii_paths(tmp_path: Path) -> None:
    folder = tmp_path / "Model Weights Ünïcode Folder"
    store = _store(tmp_path, downloader=_symlink_downloader(tmp_path))

    state = store.install(VARIANT_ID, target_folder=folder)

    assert state.state == INSTALL_STATE_INSTALLED
    record = store.get_record(VARIANT_ID)
    assert record is not None
    assert Path(record.installed_path).is_relative_to(folder.resolve())
    assert (folder / "abogen" / "installs.json").is_file()
    assert (Path(record.installed_path) / "model.safetensors").is_file()


def _make_remote_runtime(
    tmp_path: Path,
) -> Tuple[AppRuntime, Dict[str, Any]]:
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    backing: Dict[str, Any] = {}

    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=False,
        host_mode="web",
        auth_token=TOKEN,
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    runtime.engine_service.set_settings_hooks(
        provider=lambda: dict(backing),
        updater=lambda patch: backing.update(patch),
    )
    return runtime, backing


def test_remote_mode_storage_paths_are_jailed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines.model_store import reset_model_store
    from abogen.application.engines.runtime_manager import reset_runtime_manager

    # The HTTP runtime resolves the process-wide store and runtime lazily; a
    # previous test may have populated them from the host configuration.
    reset_model_store()
    reset_runtime_manager()
    runtime, backing = _make_remote_runtime(tmp_path)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    outside = tmp_path / "outside-drive"
    outside.mkdir()
    inside = tmp_path / "uploads" / "models"
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            client.cookies.set("abogen_session", derive_session_value(TOKEN))
            headers = {"X-Abogen-Client": "1"}

            listed = client.get("/api/models/storage")
            assert listed.status_code == 200
            assert listed.json()["folder"] is None
            assert listed.json()["folders"] == []
            assert listed.json()["locked"] is False

            denied_active = client.put(
                "/api/models/storage/active",
                json={"path": str(outside)},
                headers=headers,
            )
            assert denied_active.status_code == 403

            allowed = client.put(
                "/api/models/storage/active",
                json={"path": str(inside)},
                headers=headers,
            )
            assert allowed.status_code == 200
            assert allowed.json()["folder"] == str(inside.resolve())
            assert allowed.json()["folders"] == [str(inside.resolve())]
            assert allowed.json()["locked"] is False

            listed = client.get("/api/models/storage")
            assert listed.status_code == 200
            assert listed.json()["active_model_folder"] == str(inside.resolve())
            assert listed.json()["model_storage_configured"] is True
            assert len(listed.json()["folders"]) == 1

            # The multi-folder API surface is gone, not deprecated.
            for method, path, payload in (
                ("POST", "/api/models/storage/folders", {"path": str(inside)}),
                ("DELETE", "/api/models/storage/folders", {"path": str(inside)}),
                ("POST", "/api/models/storage/move", {}),
            ):
                response = client.request(method, path, json=payload, headers=headers)
                assert response.status_code in {404, 405}

            # An installed model or runtime locks the single folder, with a
            # clear conflict response instead of silently switching storage.
            monkeypatch.setattr(
                runtime.engine_service, "has_installed_models", lambda: (True, 1)
            )
            other = tmp_path / "uploads" / "other-models"
            locked = client.put(
                "/api/models/storage/active",
                json={"path": str(other)},
                headers=headers,
            )
            assert locked.status_code == 409
            detail = locked.json()["detail"]
            assert detail["locked"] is True
            assert detail["message"] == LOCK_REASON

            same = client.put(
                "/api/models/storage/active",
                json={"path": str(inside)},
                headers=headers,
            )
            assert same.status_code == 200

            denied_setting = client.patch(
                "/api/settings",
                json={"values": {"model_folders": [str(outside)]}},
                headers=headers,
            )
            assert denied_setting.status_code == 403
            assert backing.get("model_folders", []) != [str(outside)]
    finally:
        runtime.close()
        reset_model_store()
        reset_runtime_manager()


def test_remove_deletes_legacy_supertonic_cache_outside_models_dir(
    tmp_path: Path, monkeypatch
) -> None:
    from abogen.application.engines.model_store import INSTALL_STATE_NOT_INSTALLED

    legacy_dir = tmp_path / "home" / ".cache" / "supertonic3"
    onnx_dir = legacy_dir / "onnx"
    onnx_dir.mkdir(parents=True)
    (onnx_dir / "vocoder.onnx").write_bytes(b"fake-onnx-weights")

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SUPERTONIC_CACHE_DIR", str(legacy_dir))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "home" / ".cache"))
    store = _store(tmp_path)

    engine = get_engine("supertonic")
    variant = get_variant("supertonic-3")[1]  # type: ignore[index]
    assert engine is not None

    # 1) Legacy cache detected even without an installs.json entry
    detected = store.state_for(engine, variant)
    assert detected.installed is True
    assert Path(detected.installed_path) == legacy_dir

    # 2) Removing without a record deletes the legacy directory cleanly
    assert store.remove("supertonic-3") is True
    assert not legacy_dir.exists()
    assert store.state_for(engine, variant).state == INSTALL_STATE_NOT_INSTALLED

    # 3) Removing when recorded with legacy=True + folder_root in models_dir also deletes legacy_dir
    onnx_dir.mkdir(parents=True)
    (onnx_dir / "vocoder.onnx").write_bytes(b"fake-onnx-weights")
    store._load_records()
    from abogen.application.engines.model_store import InstallRecord

    store._records["supertonic-3"] = InstallRecord(
        engine_id="supertonic",
        variant_id="supertonic-3",
        installed_path=str(legacy_dir),
        installed_at=1.0,
        verified_at=1.0,
        source="supertonic",
        legacy=True,
        folder_root=str(store.models_dir),
    )
    store._write_records()
    assert store.remove("supertonic-3") is True
    assert not legacy_dir.exists()
    assert store.get_record("supertonic-3") is None
    assert store.state_for(engine, variant).state == INSTALL_STATE_NOT_INSTALLED


def _write_active_folder(settings: Path, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    _write_settings_config(
        settings,
        model_folders=[str(folder)],
        active_model_folder=str(folder),
        model_storage_configured=True,
    )


def _cache_downloader(cache_dirs: List[Path], envs: List[Dict[str, str]]) -> Any:
    """Fake HF downloader that writes a snapshot inside the given cache dir."""

    def downloader(
        repo_id: str,
        revision: Any,
        patterns: Any,
        token: Any,
        cache_dir: Path,
        progress: Any,
        cancel: Any,
    ) -> Path:
        del revision, patterns, token, cancel
        cache_dirs.append(Path(cache_dir))
        envs.append(
            {
                "HF_HOME": os.environ.get("HF_HOME", ""),
                "HF_HUB_CACHE": os.environ.get("HF_HUB_CACHE", ""),
                "TMPDIR": os.environ.get("TMPDIR", ""),
            }
        )
        repo = Path(cache_dir) / f"models--{repo_id.replace('/', '--')}"
        snapshot = repo / "snapshots" / "rev1"
        snapshot.mkdir(parents=True, exist_ok=True)
        (snapshot / "model.safetensors").write_bytes(b"active folder weights")
        if progress is not None:
            progress(0.5, "Downloading")
        return snapshot

    return downloader


def test_install_without_target_writes_into_the_active_folder(
    tmp_path: Path, isolated_storage: Path
) -> None:
    active = tmp_path / "external-drive"
    _write_active_folder(isolated_storage, active)
    cache_dirs: List[Path] = []
    envs: List[Dict[str, str]] = []
    store = ModelStore(downloader=_cache_downloader(cache_dirs, envs))

    state = store.install(VARIANT_ID)

    assert state.installed is True
    assert state.state == INSTALL_STATE_INSTALLED
    assert cache_dirs == [active / "huggingface" / "hub"]
    assert envs[0]["HF_HOME"] == str(active / "huggingface")
    assert envs[0]["HF_HUB_CACHE"] == str(active / "huggingface" / "hub")
    assert envs[0]["TMPDIR"] == str(active / "tmp")
    record = store.get_record(VARIANT_ID)
    assert record is not None
    assert Path(record.installed_path).is_relative_to(
        active / "huggingface" / "hub"
    )
    # Downloads must not leak into the settings folder.
    assert not (isolated_storage / "huggingface").exists()


def test_remove_deletes_files_and_state_does_not_resurrect(
    tmp_path: Path, isolated_storage: Path
) -> None:
    active = tmp_path / "external-drive"
    _write_active_folder(isolated_storage, active)
    cache_dirs: List[Path] = []
    envs: List[Dict[str, str]] = []
    store = ModelStore(downloader=_cache_downloader(cache_dirs, envs))
    assert store.install(VARIANT_ID).installed is True
    engine = get_engine("pocket_tts")
    variant = get_variant(VARIANT_ID)[1]  # type: ignore[index]
    record = store.get_record(VARIANT_ID)
    assert record is not None
    snapshot = Path(record.installed_path)
    repo = active / "huggingface" / "hub" / "models--kyutai--pocket-tts"

    report = store.remove_variant(VARIANT_ID)

    assert report["removed"] is True
    assert report["freed_bytes"] > 0
    assert not snapshot.exists()
    assert not repo.exists()
    # No catalog refresh may find the deleted weights again.
    assert store.state_for(engine, variant).installed is False  # type: ignore[arg-type]
    assert store.state_for(engine, variant).state == "not_installed"  # type: ignore[arg-type]


def test_stray_voice_snapshot_is_not_an_installed_kokoro(
    tmp_path: Path, isolated_storage: Path
) -> None:
    active = tmp_path / "external-drive"
    _write_active_folder(isolated_storage, active)
    variant = get_variant("kokoro-82m")[1]  # type: ignore[index]
    snapshot = (
        active
        / "huggingface"
        / "hub"
        / "models--hexgrad--Kokoro-82M"
        / "snapshots"
        / (variant.revision or "rev1")
    )
    (snapshot / "voices").mkdir(parents=True)
    (snapshot / "voices" / "af_heart.pt").write_bytes(b"one stray voice")
    store = ModelStore()

    engine = get_engine("kokoro")
    assert engine is not None
    assert store.state_for(engine, variant).installed is False

    # A complete snapshot is still detected.
    (snapshot / "config.json").write_bytes(b"{}")
    (snapshot / "kokoro-v1_0.pth").write_bytes(b"weights")
    assert store.state_for(engine, variant).installed is True


def test_model_paths_never_resolve_into_the_config_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    settings = home / ".config" / "abogen"
    settings.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    for key in (
        "ABOGEN_SETTINGS_DIR",
        "ABOGEN_HF_HOME",
        "HF_HOME",
        "ABOGEN_HF_HOME_AUTO",
        "HF_HUB_CACHE",
        "HUGGINGFACE_HUB_CACHE",
        "ABOGEN_RUNTIMES_DIR",
        "ABOGEN_DATA",
        "ABOGEN_DATA_DIR",
    ):
        monkeypatch.delenv(key, raising=False)

    for resolved in (resolve_hf_home(), resolve_runtimes_dir(), resolve_models_dir()):
        assert ".config" not in str(resolved)
    assert resolve_hf_home() == tmp_path / "cache" / "abogen" / "huggingface"
    assert resolve_runtimes_dir() == tmp_path / "cache" / "abogen" / "runtimes"
    assert resolve_models_dir() == tmp_path / "cache" / "abogen" / "models"


def test_model_paths_follow_active_model_folder_without_a_folder_list(
    tmp_path: Path, isolated_storage: Path
) -> None:
    active = tmp_path / "external-drive"
    active.mkdir()
    _write_settings_config(
        isolated_storage,
        active_model_folder=str(active),
        model_storage_configured=True,
    )

    assert resolve_hf_home() == active / "huggingface"
    assert resolve_runtimes_dir() == active / "runtimes"
    assert resolve_models_dir() == active


def test_storage_endpoint_reports_availability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines.model_store import reset_model_store
    from abogen.application.engines.runtime_manager import reset_runtime_manager

    reset_model_store()
    reset_runtime_manager()
    runtime, _backing = _make_remote_runtime(tmp_path)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    healthy = tmp_path / "uploads" / "models"
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            client.cookies.set("abogen_session", derive_session_value(TOKEN))
            headers = {"X-Abogen-Client": "1"}
            chosen = client.put(
                "/api/models/storage/active",
                json={"path": str(healthy)},
                headers=headers,
            )
            assert chosen.status_code == 200

            listed = client.get("/api/models/storage")
            assert listed.status_code == 200
            folder = listed.json()["folder"]
            assert folder["available"] is True
            assert folder["model_count"] == 0
            assert folder["used_bytes"] == 0
            assert folder["used_label"]

            shutil.rmtree(healthy)
            missing = client.get("/api/models/storage")
            assert missing.status_code == 200
            assert missing.json()["folder"]["available"] is False
    finally:
        runtime.close()
        reset_model_store()
        reset_runtime_manager()


def test_storage_usage_includes_runtimes_and_caches_without_double_counting(
    tmp_path: Path, isolated_storage: Path
) -> None:
    active = tmp_path / "external-drive"
    _write_active_folder(isolated_storage, active)

    model_file = active / "weights" / "pocket_tts" / "demo" / "model.bin"
    model_file.parent.mkdir(parents=True)
    model_file.write_bytes(b"m" * 1000)

    runtime_file = active / "runtimes" / "pocket_tts" / "env.bin"
    runtime_file.parent.mkdir(parents=True)
    runtime_file.write_bytes(b"r" * 2000)

    blob = (
        active
        / "huggingface"
        / "hub"
        / "models--demo--weights"
        / "blobs"
        / "abc"
    )
    blob.parent.mkdir(parents=True)
    blob.write_bytes(b"w" * 3000)
    snapshot = (
        active
        / "huggingface"
        / "hub"
        / "models--demo--weights"
        / "snapshots"
        / "rev1"
    )
    snapshot.mkdir(parents=True)
    os.symlink(blob, snapshot / "model.bin")

    cache_file = active / "cache" / "uv" / "wheel.bin"
    cache_file.parent.mkdir(parents=True)
    cache_file.write_bytes(b"c" * 500)

    store = ModelStore()
    runtime = RuntimeManager(
        runtimes_dir=active / "runtimes",
        models_dir=store.models_dir,
        hardware=_hardware(tmp_path),
    )
    values: Dict[str, Any] = {
        "model_folders": [str(active)],
        "active_model_folder": str(active),
        "model_storage_configured": True,
    }
    service = EngineService(
        model_store=store,
        runtime_manager=runtime,
        settings_provider=lambda: dict(values),
        settings_updater=lambda patch: values.update(patch),
    )

    listed = service.list_storage_folders()
    folder = listed["folder"]
    assert folder["models_bytes"] == 4000
    assert folder["runtimes_bytes"] == 2000
    assert folder["related_bytes"] == 500
    assert folder["used_bytes"] == 6500
    assert folder["used_label"] == format_size_bytes(6500)
    assert listed["used_bytes"] == 6500
    assert listed["total_used_bytes"] == 6500
    assert {item["key"]: item["bytes"] for item in folder["breakdown"]} == {
        "models": 4000,
        "runtimes": 2000,
        "related": 500,
    }
    assert {item["key"]: item["bytes"] for item in listed["breakdown"]} == {
        "models": 4000,
        "runtimes": 2000,
        "related": 500,
    }


def test_healthy_and_missing_folder_payloads(
    tmp_path: Path, isolated_storage: Path
) -> None:
    healthy = tmp_path / "healthy-drive"
    healthy.mkdir()
    store = _store(tmp_path)
    runtime = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=store.models_dir,
        hardware=_hardware(tmp_path),
    )
    values: Dict[str, Any] = {}
    service = EngineService(
        model_store=store,
        runtime_manager=runtime,
        settings_provider=lambda: dict(values),
        settings_updater=lambda patch: values.update(patch),
    )

    assert validate_model_folder(str(healthy), create=False)["available"] is True
    assert service.set_active_storage_folder(str(healthy))["ok"] is True
    listed = service.list_storage_folders()
    assert listed["folder"]["available"] is True
    assert listed["folder"]["writable"] is True

    shutil.rmtree(healthy)
    missing = service.list_storage_folders()
    assert missing["folder"]["available"] is False
    assert missing["folder"]["writable"] is False
