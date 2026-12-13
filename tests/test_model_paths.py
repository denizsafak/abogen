"""Tests for unified canonical + legacy model cache path resolution (Task B1)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from abogen.domain.model_paths import (
    find_cached_hf_file,
    find_cached_supertonic_dir,
    iter_hf_hub_cache_dirs,
    iter_supertonic_cache_dirs,
    resolve_hf_home,
    resolve_hf_hub_cache,
    resolve_models_dir,
    resolve_supertonic_cache_dir,
    sync_hf_env_for_active_folder,
)


@pytest.fixture(autouse=True)
def _clear_model_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "ABOGEN_HF_HOME",
        "HF_HOME",
        "ABOGEN_HF_HOME_AUTO",
        "HF_HUB_CACHE",
        "HUGGINGFACE_HUB_CACHE",
        "ABOGEN_TEMP_DIR",
        "ABOGEN_SETTINGS_DIR",
        "ABOGEN_DATA",
        "ABOGEN_DATA_DIR",
        "XDG_CACHE_HOME",
        "SUPERTONIC_CACHE_DIR",
    ):
        monkeypatch.delenv(var, raising=False)


def test_resolve_hf_home_prefers_canonical_settings_dir(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("ABOGEN_HF_HOME", raising=False)
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("ABOGEN_HF_HOME_AUTO", raising=False)
    settings_dir = tmp_path / "settings"
    settings_dir.mkdir()
    assert resolve_hf_home(settings_dir) == settings_dir / "huggingface"
    assert resolve_hf_hub_cache(settings_dir) == settings_dir / "huggingface" / "hub"


def test_resolve_hf_home_overrides_auto_hf_home_for_unified_location(
    tmp_path: Path, monkeypatch
) -> None:
    auto_dir = tmp_path / "legacy_auto"
    settings_dir = tmp_path / "app_settings"
    settings_dir.mkdir()
    monkeypatch.setenv("HF_HOME", str(auto_dir))
    monkeypatch.setenv("ABOGEN_HF_HOME_AUTO", str(auto_dir))
    # Auto-set legacy HF_HOME must not mask the canonical settings-dir cache
    assert resolve_hf_home(settings_dir) == settings_dir / "huggingface"


def test_find_cached_hf_file_detects_legacy_and_ignores_sentinel(
    tmp_path: Path, monkeypatch
) -> None:
    fake_home = tmp_path / "home"
    legacy_hub = fake_home / ".cache" / "huggingface" / "hub"
    snap_dir = legacy_hub / "models--hexgrad--Kokoro-82M" / "snapshots" / "rev123"
    snap_dir.mkdir(parents=True)
    model_file = snap_dir / "kokoro-v1_0.pth"
    model_file.write_bytes(b"weights")

    settings_dir = tmp_path / "settings"
    settings_dir.mkdir()

    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("ABOGEN_HF_HOME", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)

    # Simulate _CACHED_NO_EXIST sentinel object (non-str) returned by huggingface_hub
    sentinel = object()
    with patch("huggingface_hub.try_to_load_from_cache", return_value=sentinel):
        found = find_cached_hf_file(
            "hexgrad/Kokoro-82M",
            "kokoro-v1_0.pth",
            settings_dir=settings_dir,
        )
    assert found == model_file


def test_resolve_supertonic_cache_dir_reuses_populated_legacy_install(
    tmp_path: Path, monkeypatch
) -> None:
    fake_home = tmp_path / "home"
    legacy_supertonic = fake_home / ".cache" / "supertonic3"
    onnx_dir = legacy_supertonic / "onnx"
    onnx_dir.mkdir(parents=True)
    (onnx_dir / "tts.onnx").write_bytes(b"onnx")

    settings_dir = tmp_path / "settings"
    settings_dir.mkdir()

    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("SUPERTONIC_CACHE_DIR", raising=False)
    monkeypatch.delenv("HF_HOME", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)

    assert find_cached_supertonic_dir(settings_dir=settings_dir) == legacy_supertonic
    assert resolve_supertonic_cache_dir(settings_dir=settings_dir) == legacy_supertonic


def _write_config(settings: Path, **values: object) -> None:
    (settings / "config.json").write_text(json.dumps(values), encoding="utf-8")


def test_configured_model_folder_owns_the_huggingface_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = tmp_path / "settings"
    settings.mkdir()
    models = tmp_path / "external-drive"
    _write_config(
        settings,
        model_folders=[str(models)],
        active_model_folder=str(models),
    )
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings))

    assert resolve_hf_home() == models / "huggingface"
    assert resolve_hf_hub_cache() == models / "huggingface" / "hub"
    assert resolve_models_dir() == models
    assert resolve_supertonic_cache_dir() == models / "huggingface" / "supertonic"
    assert iter_hf_hub_cache_dirs()[0] == models / "huggingface" / "hub"
    assert iter_supertonic_cache_dirs()[0] == models / "huggingface" / "supertonic"


def test_no_configured_folder_keeps_the_settings_cache_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = tmp_path / "settings"
    settings.mkdir()
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings))

    assert resolve_hf_home() == settings / "huggingface"
    assert resolve_hf_hub_cache() == settings / "huggingface" / "hub"
    assert resolve_models_dir() == settings / "huggingface"


def test_sync_hf_env_for_active_folder_updates_automatic_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = tmp_path / "settings"
    settings.mkdir()
    models = tmp_path / "external-drive"
    _write_config(
        settings,
        model_folders=[str(models)],
        active_model_folder=str(models),
    )
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings))

    synced = sync_hf_env_for_active_folder()

    assert synced == models / "huggingface"
    assert os.environ["HF_HOME"] == str(models / "huggingface")
    assert os.environ["HF_HUB_CACHE"] == str(models / "huggingface" / "hub")
    assert os.environ["HUGGINGFACE_HUB_CACHE"] == str(
        models / "huggingface" / "hub"
    )
    assert os.environ["TRANSFORMERS_CACHE"] == str(models / "huggingface" / "hub")
    assert os.environ["ABOGEN_HF_HOME_AUTO"] == str(models / "huggingface")


def test_sync_hf_env_respects_an_explicit_external_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = tmp_path / "settings"
    settings.mkdir()
    models = tmp_path / "external-drive"
    _write_config(
        settings,
        model_folders=[str(models)],
        active_model_folder=str(models),
    )
    explicit = tmp_path / "user-hf-home"
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings))
    monkeypatch.setenv("HF_HOME", str(explicit))

    synced = sync_hf_env_for_active_folder()

    assert synced == explicit
    assert os.environ["HF_HOME"] == str(explicit)
