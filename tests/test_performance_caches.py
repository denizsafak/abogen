"""Performance cache contracts for model state, catalogues, settings and status."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from abogen.application.engines import model_store as model_store_module
from abogen.application.engines import runtime_manager as runtime_module
from abogen.application.engines.model_store import (
    INSTALL_STATE_BROKEN,
    INSTALL_STATE_INSTALLED,
    INSTALL_STATE_NOT_INSTALLED,
    BrokenVariantError,
    ModelStore,
)
from abogen.application.engines.runtime_manager import HardwareReport, RuntimeManager
from abogen.application.engines.service import EngineService
from abogen.application.events import EventBus
from abogen.application.model_manager import ModelManager
from abogen.application.settings_service import SettingsService
from abogen.domain import model_paths, settings_core
from abogen.domain.normalization import normalization_settings
from abogen.domain.engine_manifest import get_engine, get_variant


@pytest.fixture(autouse=True)
def _isolated_performance_caches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = tmp_path / "settings"
    settings.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hf" / "hub"))
    monkeypatch.setenv("ABOGEN_HF_HOME_AUTO", str(tmp_path / "hf"))
    for key in (
        "ABOGEN_HF_HOME",
        "ABOGEN_TEMP_DIR",
        "ABOGEN_RUNTIMES_DIR",
        "ABOGEN_DATA",
        "ABOGEN_DATA_DIR",
        "XDG_CACHE_HOME",
        "SUPERTONIC_CACHE_DIR",
    ):
        monkeypatch.delenv(key, raising=False)
    model_paths.clear_model_storage_cache()
    settings_core.clear_settings_cache()
    normalization_settings.clear_cached_settings()
    runtime_module.reset_hardware_cache()
    model_store_module.reset_model_store()
    runtime_module.reset_runtime_manager()
    yield
    model_paths.clear_model_storage_cache()
    settings_core.clear_settings_cache()
    normalization_settings.clear_cached_settings()
    runtime_module.reset_hardware_cache()
    model_store_module.reset_model_store()
    runtime_module.reset_runtime_manager()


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


def _write_variant(root: Path, files: dict[str, bytes]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, payload in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    return root


def test_model_store_caches_verified_state_size_and_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    variant_id = "pocket-tts-b6369a24"
    payload = b"cached weights" * 64
    downloaded = _write_variant(
        tmp_path / "models" / "download", {"model.safetensors": payload}
    )

    def downloader(repo_id, revision, patterns, token, cache_dir, progress, cancel):
        del repo_id, revision, patterns, token, cache_dir, progress, cancel
        return downloaded

    store = ModelStore(
        models_dir=tmp_path / "models",
        downloader=downloader,
        hash_on_install=True,
    )
    state = store.install(variant_id)
    assert state.state == INSTALL_STATE_INSTALLED
    assert state.size_on_disk == len(payload)

    persisted = json.loads(
        (tmp_path / "models" / "abogen" / "installs.json").read_text(
            encoding="utf-8"
        )
    )
    assert persisted["installs"][0]["size_on_disk"] == len(payload)

    verify_calls = 0
    original_verify = store._verify_record

    def counting_verify(record, *, full_hash: bool = False):
        nonlocal verify_calls
        verify_calls += 1
        return original_verify(record, full_hash=full_hash)

    iter_calls = 0
    original_iter = model_store_module._iter_files

    def counting_iter(path: Path):
        nonlocal iter_calls
        iter_calls += 1
        return original_iter(path)

    monkeypatch.setattr(store, "_verify_record", counting_verify)
    monkeypatch.setattr(model_store_module, "_iter_files", counting_iter)

    engine = get_engine("pocket_tts")
    variant = get_variant(variant_id)[1]
    assert engine is not None and variant is not None

    first = store.state_for(engine, variant)
    assert first.installed is True
    assert verify_calls == 0
    assert iter_calls == 0

    for _ in range(3):
        assert store.state_for(engine, variant).size_on_disk == len(payload)
        record = store.get_record(variant_id)
        assert record is not None
        assert store.state_for_record(record).installed is True
    assert verify_calls == 0
    assert iter_calls == 0

    # Explicit verification always runs and invalidates the cached state.
    (downloaded / "model.safetensors").write_bytes(b"tampered")
    broken = store.verify(variant_id, full_hash=True)
    assert broken.state == INSTALL_STATE_BROKEN
    assert verify_calls == 1
    assert store.state_for(engine, variant).state == INSTALL_STATE_BROKEN
    assert verify_calls == 1
    assert iter_calls == 0
    with pytest.raises(BrokenVariantError):
        store.resolve_path("pocket_tts", variant_id)

    # Removal clears the state/path caches and the variant is gone.
    assert store.remove(variant_id) is True
    assert store.state_for(engine, variant).state == INSTALL_STATE_NOT_INSTALLED


def test_selection_caches_resolved_paths_per_store_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines.selection import resolve_variant_for_capability

    store = ModelStore(models_dir=tmp_path / "models")
    monkeypatch.setattr(model_store_module, "_STORE", store)
    weights = _write_variant(
        tmp_path / "weights" / "qwen-base", {"model.safetensors": b"base"}
    )
    engine = get_engine("qwen3_tts")
    variant = get_variant("qwen3-tts-1.7b-base")[1]
    assert engine is not None and variant is not None
    store._record_legacy(engine, variant, weights)
    monkeypatch.setattr(settings_core, "load_settings", lambda: {})

    state_calls = 0
    original_state = store.state_for_record

    def counting_state(record):
        nonlocal state_calls
        state_calls += 1
        return original_state(record)

    monkeypatch.setattr(store, "state_for_record", counting_state)
    first = resolve_variant_for_capability("qwen3_tts", "voice_cloning")
    second = resolve_variant_for_capability("qwen3_tts", "voice_cloning")
    assert first.path == second.path == weights.resolve()
    assert state_calls == 1

    # A store mutation changes the revision and forces a fresh check.
    store.invalidate_variant(variant.id)
    third = resolve_variant_for_capability("qwen3_tts", "voice_cloning")
    assert third.path == weights.resolve()
    assert state_calls == 2


def test_hardware_detection_is_single_flight_and_globally_cached(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    disk_holder = {"free": 123_456}

    def fake_probe() -> HardwareReport:
        calls.append("probe")
        report = _hardware(tmp_path)
        return HardwareReport(**{**report.to_dict(), "disk_free_bytes": 0})

    monkeypatch.setattr(runtime_module, "_probe_hardware_base", fake_probe)
    monkeypatch.setattr(
        runtime_module, "_probe_disk_free", lambda path: disk_holder["free"]
    )
    runtime_module.reset_hardware_cache()

    first = runtime_module.detect_hardware(disk_probe=tmp_path)
    second = runtime_module.detect_hardware(disk_probe=tmp_path)
    assert calls == ["probe"]
    assert first.disk_free_bytes == second.disk_free_bytes == 123_456
    assert first == second

    disk_holder["free"] = 999
    live = runtime_module.detect_hardware(disk_probe=tmp_path)
    assert live.disk_free_bytes == 999
    assert calls == ["probe"]

    runtime_module.detect_hardware(disk_probe=tmp_path, refresh=True)
    assert calls == ["probe", "probe"]

    # Concurrent cold calls share one probe.
    runtime_module.reset_hardware_cache()
    calls.clear()
    entered = threading.Event()
    release = threading.Event()
    original_probe = fake_probe

    def slow_probe() -> HardwareReport:
        calls.append("slow")
        entered.set()
        release.wait(2)
        return original_probe()

    monkeypatch.setattr(runtime_module, "_probe_hardware_base", slow_probe)
    results: list[HardwareReport] = []
    threads = [
        threading.Thread(
            target=lambda: results.append(
                runtime_module.detect_hardware(disk_probe=tmp_path)
            )
        )
        for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    assert entered.wait(2)
    time.sleep(0.05)
    release.set()
    for thread in threads:
        thread.join(2)
    assert len(results) == 4
    # One slow probe plus the initial uncached probe by slow_probe itself
    # (which calls fake_probe internally): the accelerator work was not
    # duplicated across threads.
    assert calls.count("slow") == 1


def test_runtime_compatibility_and_catalog_do_not_reprobe_per_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hardware = _hardware(tmp_path)
    runtime = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=hardware,
    )
    refresh_calls: list[bool] = []
    original_hardware = runtime.hardware

    def spy_hardware(*, refresh: bool = False):
        refresh_calls.append(refresh)
        return original_hardware(refresh=refresh)

    monkeypatch.setattr(runtime, "hardware", spy_hardware)
    previous_probe = runtime_module._probe_hardware_base
    probe_calls = 0

    def counting_probe() -> HardwareReport:
        nonlocal probe_calls
        probe_calls += 1
        return _hardware(tmp_path)

    monkeypatch.setattr(runtime_module, "_probe_hardware_base", counting_probe)
    runtime_module.reset_hardware_cache()
    try:
        for engine_id in ("kokoro", "qwen3_tts", "pocket_tts"):
            runtime.compatibility(engine_id)
        assert all(refresh is False for refresh in refresh_calls)
        assert probe_calls == 0  # injected hardware is reused, no subprocess probe
    finally:
        monkeypatch.setattr(runtime_module, "_probe_hardware_base", previous_probe)

    store = ModelStore(models_dir=tmp_path / "models")
    values: dict[str, Any] = {
        "engine_models": {"kokoro": "kokoro-82m"},
        "engine_variant_preferences": {},
    }
    service = EngineService(
        model_store=store,
        runtime_manager=runtime,
        settings_provider=lambda: dict(values),
        settings_updater=lambda patch: values.update(patch),
        compatibility_ttl=30.0,
    )
    state_calls = 0
    original_state_for = store.state_for

    def counting_state_for(engine, variant):
        nonlocal state_calls
        state_calls += 1
        return original_state_for(engine, variant)

    compat_calls = 0
    original_compat = runtime.compatibility

    def counting_compat(engine_id, *, refresh: bool = False):
        nonlocal compat_calls
        compat_calls += 1
        return original_compat(engine_id, refresh=refresh)

    monkeypatch.setattr(store, "state_for", counting_state_for)
    monkeypatch.setattr(runtime, "compatibility", counting_compat)

    first = service.catalog()
    first_state_calls = state_calls
    first_compat_calls = compat_calls
    assert first_state_calls > 0 and first_compat_calls > 0

    second = service.catalog()
    assert state_calls == first_state_calls
    assert compat_calls == first_compat_calls
    assert second["active_models"] == {"kokoro": "kokoro-82m"}

    # A settings change invalidates the catalogue immediately.
    values["engine_models"] = {"kokoro": "kokoro-82m", "pocket_tts": "pocket-tts-b6369a24"}
    third = service.catalog()
    assert third["active_models"] == values["engine_models"]
    assert state_calls > first_state_calls

    # Explicit refresh rebuilds even without a settings change.
    before_refresh_states = state_calls
    service.catalog(refresh=True)
    assert state_calls > before_refresh_states


def test_settings_service_caches_and_invalidates_on_update_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backing: dict[str, Any] = {"speed": 1.0}
    loads = 0
    saves: list[dict[str, Any]] = []

    def load():
        nonlocal loads
        loads += 1
        return dict(backing)

    def save(cfg: dict[str, Any]) -> None:
        saves.append(dict(cfg))
        backing.clear()
        backing.update(cfg)

    cleared: list[str] = []
    monkeypatch.setattr(
        normalization_settings,
        "clear_cached_settings",
        lambda: cleared.append("clear"),
    )
    svc = SettingsService(load_fn=load, save_fn=save)
    first = svc.get_all()
    second = svc.get_all()
    assert loads == 1
    assert first == second
    assert first is not second
    first["speed"] = 9.0
    assert svc.get_all()["speed"] == 1.0

    updated = svc.update({"speed": 1.25})
    assert updated["speed"] == 1.25
    assert saves and saves[-1]["speed"] == 1.25
    assert cleared == ["clear"]
    assert loads == 2  # one reload after the save, then cached again
    assert svc.get_all()["speed"] == 1.25
    assert loads == 2

    reset = svc.reset()
    assert reset["speed"] == 1.0
    assert cleared == ["clear", "clear"]
    loaded_after_reset = loads
    assert svc.get_all()["speed"] == 1.0
    assert loads == loaded_after_reset


def test_settings_and_model_paths_observe_external_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "settings" / "config.json"
    monkeypatch.setattr(
        "abogen.utils.get_user_config_path", lambda: str(config_path)
    )
    config_path.write_text(json.dumps({"speed": 1.25}), encoding="utf-8")
    settings_core.clear_settings_cache()
    svc = SettingsService()
    assert svc.get_all()["speed"] == 1.25
    time.sleep(0.01)
    config_path.write_text(json.dumps({"speed": 1.5}), encoding="utf-8")
    assert svc.get_all()["speed"] == 1.5
    settings_core.clear_settings_cache()
    assert settings_core.load_settings()["speed"] == 1.5

    active_a = tmp_path / "drive-a"
    active_b = tmp_path / "drive-b"
    model_paths.clear_model_storage_cache()
    config_path.write_text(
        json.dumps(
            {
                "active_model_folder": str(active_a),
                "model_folders": [str(active_a)],
            }
        ),
        encoding="utf-8",
    )
    parse_calls = 0
    original_loads = model_paths.json.loads

    def counting_loads(text: str, *args: Any, **kwargs: Any):
        nonlocal parse_calls
        parse_calls += 1
        return original_loads(text, *args, **kwargs)

    monkeypatch.setattr(model_paths.json, "loads", counting_loads)
    assert model_paths.configured_model_folder() == active_a
    assert model_paths.configured_model_folder() == active_a
    parse_calls_after_first = parse_calls

    time.sleep(0.01)
    config_path.write_text(
        json.dumps(
            {
                "active_model_folder": str(active_b),
                "model_folders": [str(active_b)],
            }
        ),
        encoding="utf-8",
    )
    assert model_paths.configured_model_folder() == active_b
    assert parse_calls > parse_calls_after_first


def test_normalization_settings_update_after_save_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen import utils

    config_path = tmp_path / "settings" / "config.json"
    monkeypatch.setattr(utils, "get_user_config_path", lambda: str(config_path))
    utils._clear_settings_dependent_caches()
    utils.save_config({"normalization_numbers": False})
    assert normalization_settings.get_runtime_settings()["normalization_numbers"] is False
    utils.save_config({"normalization_numbers": True})
    assert normalization_settings.get_runtime_settings()["normalization_numbers"] is True


def test_model_manager_status_and_catalog_caches_invalidate_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bus = EventBus(max_progress_hz=0)
    hf_calls: list[str] = []
    spacy_calls: list[str] = []
    downloaded: list[str] = []

    def cache_check(repo: str, fname: str) -> bool:
        hf_calls.append(fname)
        return fname in downloaded

    def download(repo: str, fname: str) -> None:
        downloaded.append(fname)

    def spacy_check(name: str) -> bool:
        spacy_calls.append(name)
        return True

    manager = ModelManager(
        bus,
        hf_cache_check=cache_check,
        hf_download=download,
        spacy_installed_check=spacy_check,
        voices_provider=lambda: ["af_heart"],
    )
    first = manager.get_status()
    first_hf = len(hf_calls)
    first_spacy = len(spacy_calls)
    second = manager.get_status()
    assert first == second
    assert len(hf_calls) == first_hf
    assert len(spacy_calls) == first_spacy

    catalog_first = manager.list_catalog(active_models={"kokoro": "kokoro-82m"})
    catalog_hf = len(hf_calls)
    catalog_spacy = len(spacy_calls)
    catalog_second = manager.list_catalog(active_models={"kokoro": "other"})
    assert len(hf_calls) == catalog_hf
    assert len(spacy_calls) == catalog_spacy
    assert catalog_second["active_models"] == {"kokoro": "other"}
    catalog_first["models"][0]["name"] = "mutated"
    assert manager.list_catalog()["models"][0]["name"] != "mutated"

    # Starting a download invalidates the cache, and live flags stay current.
    assert manager.start_download(categories=["voices"]) is True
    assert manager.is_downloading is True
    manager.wait(timeout=5.0)
    assert manager.is_downloading is False
    live = manager.get_status()
    assert live.kokoro_voices[0].installed is True
    assert len(hf_calls) > catalog_hf

    # Short TTL expiry refreshes the status probe.
    clock = {"now": 100.0}
    monkeypatch.setattr(
        "abogen.application.model_manager.time.monotonic",
        lambda: clock["now"],
    )
    ttl_manager = ModelManager(
        bus,
        hf_cache_check=cache_check,
        spacy_installed_check=spacy_check,
        voices_provider=lambda: ["af_heart"],
        cache_ttl=1.0,
    )
    hf_calls.clear()
    ttl_manager.get_status()
    assert len(hf_calls) > 0
    calls_before = len(hf_calls)
    clock["now"] += 0.5
    ttl_manager.get_status()
    assert len(hf_calls) == calls_before
    clock["now"] += 1.0
    ttl_manager.get_status()
    assert len(hf_calls) > calls_before
