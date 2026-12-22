"""Configurable model storage folders, verified GGUF installs, move and remove."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List

import pytest

from abogen.application.engines.audiocpp_manager import AudioCppEngineManager, HardwareReport
from abogen.application.engines.model_store import (
    INSTALL_STATE_INSTALLED,
    INSTALL_STATE_UNAVAILABLE,
    UNAVAILABLE_FOLDER_REASON,
    DownloadCancelled,
    ModelStore,
)
from abogen.application.engines.service import LOCK_REASON, EngineService
from abogen.domain.engine_manifest import get_engine, get_variant
from abogen.domain.model_paths import (
    format_size_bytes,
    resolve_models_dir,
    resolve_runtimes_dir,
)

VARIANT_ID = "pocket-tts-b6369a24"


def _hardware() -> HardwareReport:
    return HardwareReport(
        system="linux",
        machine="x86_64",
        cpu_count=8,
        ram_gb=32.0,
        disk_free_bytes=10**13,
    )


def _downloader(tmp_path: Path, calls: List[Path] | None = None) -> Any:
    counter = {"value": 0}

    def download(
        repo_id: str,
        revision: Any,
        patterns: Any,
        token: Any,
        cache_dir: Path,
        progress: Any,
        cancel: Any,
    ) -> Path:
        del repo_id, revision, patterns, token, cancel
        counter["value"] += 1
        if calls is not None:
            calls.append(Path(cache_dir))
        root = tmp_path / "downloads" / f"snapshot-{counter['value']}"
        root.mkdir(parents=True, exist_ok=True)
        (root / "model.gguf").write_bytes(b"verified weights")
        real = root / "real.bin"
        real.write_bytes(b"linked payload")
        (root / "linked.bin").symlink_to(real)
        if progress is not None:
            progress(0.5, "Downloading")
        return root

    return download


def _store(tmp_path: Path, downloader: Any = None) -> ModelStore:
    return ModelStore(models_dir=tmp_path / "models", downloader=downloader)


def _write_settings_config(settings: Path, **values: Any) -> None:
    (settings / "config.json").write_text(json.dumps(values), encoding="utf-8")


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    settings = tmp_path / "settings"
    settings.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("ABOGEN_AUDIOCPP_MODELS_DIR", raising=False)
    monkeypatch.delenv("ABOGEN_RUNTIMES_DIR", raising=False)
    monkeypatch.delenv("ABOGEN_DATA", raising=False)
    return settings


def test_install_into_chosen_folder_is_recorded_and_symlink_free(tmp_path: Path) -> None:
    folder = tmp_path / "Second Drive"
    store = _store(tmp_path, downloader=_downloader(tmp_path))

    state = store.install(VARIANT_ID, target_folder=folder)

    assert state.state == INSTALL_STATE_INSTALLED
    assert state.installed is True
    assert Path(state.storage_folder) == folder.resolve()
    record = store.get_record(VARIANT_ID)
    assert record is not None
    assert Path(record.folder_root) == folder.resolve()
    installed = Path(record.installed_path)
    assert installed.is_relative_to(folder.resolve() / "gguf")
    assert not [path for path in installed.rglob("*") if path.is_symlink()]
    assert (installed / "linked.bin").read_bytes() == b"linked payload"
    assert store.resolve_path("pocket_tts", VARIANT_ID) == installed
    payload = json.loads((folder / "abogen" / "installs.json").read_text(encoding="utf-8"))
    assert [item["variant_id"] for item in payload["installs"]] == [VARIANT_ID]


def test_install_without_target_writes_into_the_active_folder(
    tmp_path: Path, isolated_storage: Path
) -> None:
    active = tmp_path / "external-drive"
    _write_settings_config(
        isolated_storage,
        model_folders=[str(active)],
        active_model_folder=str(active),
        model_storage_configured=True,
    )
    calls: List[Path] = []
    store = ModelStore(downloader=_downloader(tmp_path, calls))

    state = store.install(VARIANT_ID)

    assert state.installed is True
    assert calls and calls[0].is_relative_to(active.resolve())
    record = store.get_record(VARIANT_ID)
    assert record is not None
    assert Path(record.installed_path).is_relative_to(active.resolve())
    assert not (isolated_storage / "huggingface").exists()


def test_move_variant_copies_verifies_and_removes_old_copy(tmp_path: Path) -> None:
    source = tmp_path / "source"
    target = tmp_path / "target"
    store = _store(tmp_path, downloader=_downloader(tmp_path))
    store.install(VARIANT_ID, target_folder=source)
    record = store.get_record(VARIANT_ID)
    assert record is not None
    old_path = Path(record.installed_path)

    progress: List[float] = []
    state = store.move_variant(
        VARIANT_ID, target, progress=lambda ratio, message: progress.append(ratio)
    )

    assert state.installed is True
    moved = store.get_record(VARIANT_ID)
    assert moved is not None
    assert Path(moved.folder_root) == target.resolve()
    assert Path(moved.installed_path).is_relative_to(target.resolve() / "gguf")
    assert (Path(moved.installed_path) / "model.gguf").read_bytes() == b"verified weights"
    assert not old_path.exists()
    assert progress and progress[-1] == pytest.approx(1.0)


def test_cancelled_move_leaves_the_original_install_intact(tmp_path: Path) -> None:
    source = tmp_path / "source"
    store = _store(tmp_path, downloader=_downloader(tmp_path))
    store.install(VARIANT_ID, target_folder=source)
    record = store.get_record(VARIANT_ID)
    assert record is not None
    old_path = Path(record.installed_path)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(DownloadCancelled):
        store.move_variant(VARIANT_ID, tmp_path / "target", cancel_event=cancel)
    unchanged = store.get_record(VARIANT_ID)
    assert unchanged is not None and Path(unchanged.installed_path) == old_path
    assert (old_path / "model.gguf").is_file()


def test_unplugged_folder_is_unavailable_then_recovers(tmp_path: Path) -> None:
    folder = tmp_path / "removable-drive"
    store = _store(tmp_path, downloader=_downloader(tmp_path))
    store.install(VARIANT_ID, target_folder=folder)
    engine = get_engine("pocket_tts")
    variant = get_variant(VARIANT_ID)[1]  # type: ignore[index]
    assert store.state_for(engine, variant).installed  # type: ignore[arg-type]

    restarted = _store(tmp_path)
    away = tmp_path / "drive-unplugged"
    folder.rename(away)
    unavailable = restarted.state_for(engine, variant)  # type: ignore[arg-type]
    assert unavailable.state == INSTALL_STATE_UNAVAILABLE
    assert unavailable.broken_reason == UNAVAILABLE_FOLDER_REASON
    assert restarted.get_record(VARIANT_ID) is not None
    away.rename(folder)
    assert restarted.state_for(engine, variant).installed  # type: ignore[arg-type]


def test_remove_deletes_files_and_state_does_not_resurrect(tmp_path: Path) -> None:
    active = tmp_path / "external-drive"
    store = _store(tmp_path, downloader=_downloader(tmp_path))
    store.install(VARIANT_ID, target_folder=active)
    record = store.get_record(VARIANT_ID)
    assert record is not None
    installed = Path(record.installed_path)
    report = store.remove_variant(VARIANT_ID)
    assert report["removed"] is True
    assert report["freed_bytes"] > 0
    assert not installed.exists()
    assert store.state_for(
        get_engine("pocket_tts"),  # type: ignore[arg-type]
        get_variant(VARIANT_ID)[1],  # type: ignore[index]
    ).installed is False


def test_changing_storage_folder_is_locked_until_models_are_removed(tmp_path: Path) -> None:
    store = _store(tmp_path, downloader=_downloader(tmp_path))
    runtime = AudioCppEngineManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=store.models_dir,
        hardware=_hardware(),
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
    assert locked is True and count >= 1
    rejected = service.set_active_storage_folder(str(second))
    assert rejected["ok"] is False and rejected["message"] == LOCK_REASON
    assert service.remove_variant(VARIANT_ID)["removed"] is True
    assert service.has_installed_models() == (False, 0)
    assert service.set_active_storage_folder(str(second))["ok"] is True
    listed = service.list_storage_folders()
    assert listed["active_model_folder"] == str(second.resolve())
    assert listed["folders"][0]["used_bytes"] >= 0


def test_model_paths_never_resolve_into_the_config_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "paths-home"
    settings = home / ".config" / "abogen"
    settings.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    for key in (
        "ABOGEN_SETTINGS_DIR",
        "ABOGEN_RUNTIMES_DIR",
        "ABOGEN_DATA",
        "ABOGEN_AUDIOCPP_MODELS_DIR",
    ):
        monkeypatch.delenv(key, raising=False)
    assert ".config" not in str(resolve_models_dir())
    assert resolve_runtimes_dir() == tmp_path / "cache" / "abogen" / "runtimes"
    assert resolve_models_dir() == tmp_path / "cache" / "abogen" / "models"
    assert format_size_bytes(1024) == "1 KB"


def test_real_gguf_downloader_install_uses_variant_manifest_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines.gguf_downloader import GgufDownloader

    captured: Dict[str, Any] = {}

    def fake_download_patterns(
        self: Any,
        repo_id: str,
        patterns: Any,
        destination: Path,
        *,
        revision: Any = None,
        token: Any = None,
        progress: Any = None,
        cancel_event: Any = None,
        pause_event: Any = None,
        known_sizes: Any = None,
    ) -> List[Path]:
        del self, repo_id, revision, token, cancel_event, pause_event
        captured["patterns"] = tuple(patterns)
        captured["known_sizes"] = dict(known_sizes or {})
        destination = Path(destination)
        destination.mkdir(parents=True, exist_ok=True)
        target = destination / "weights.gguf"
        target.write_bytes(b"verified weights")
        if progress is not None:
            progress(0.5, "Downloading")
        return [target]

    monkeypatch.setattr(
        GgufDownloader, "download_patterns", fake_download_patterns
    )
    store = ModelStore(models_dir=tmp_path / "models")
    variant = get_variant("kokoro-82m-bf16")
    assert variant is not None
    _engine, manifest = variant
    assert manifest.filename == manifest.gguf
    assert manifest.all_download_patterns
    assert manifest.all_download_patterns[0] == manifest.gguf

    state = store.install("kokoro-82m-bf16", target_folder=tmp_path / "models")

    assert state.installed is True
    assert captured["patterns"] == manifest.all_download_patterns
    assert captured["known_sizes"] == {
        manifest.filename.rsplit("/", 1)[-1]: manifest.size_bytes
    }
    record = store.get_record("kokoro-82m-bf16")
    assert record is not None
    assert record.variant_id == "kokoro-82m-bf16"


def test_multi_file_package_does_not_pin_total_size_to_single_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: Dict[str, Any] = {}

    def _fake_download_patterns(
        self: Any,
        repo_id: str,
        patterns: Any,
        destination: Path,
        *,
        revision: Any = None,
        token: Any = None,
        progress: Any = None,
        cancel_event: Any = None,
        pause_event: Any = None,
        known_sizes: Any = None,
    ) -> List[Path]:
        del self, repo_id, revision, token, progress, cancel_event, pause_event
        captured["patterns"] = tuple(patterns)
        captured["known_sizes"] = dict(known_sizes or {})
        destination = Path(destination)
        destination.mkdir(parents=True, exist_ok=True)
        out: List[Path] = []
        for pat in patterns:
            p = destination / Path(pat).name
            p.write_bytes(b"ok")
            out.append(p)
        return out

    monkeypatch.setattr(
        "abogen.application.engines.gguf_downloader.GgufDownloader.download_patterns",
        _fake_download_patterns,
    )
    store = ModelStore(models_dir=tmp_path / "models")
    found = get_variant("gradium_phonon_31m_en_q8_0")
    assert found is not None
    _engine, manifest = found
    assert len(manifest.all_download_patterns) > 1

    state = store.install("gradium_phonon_31m_en_q8_0", target_folder=tmp_path / "models")
    assert state.installed is True
    assert captured["patterns"] == manifest.all_download_patterns
    assert captured["known_sizes"] == {}
