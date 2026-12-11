"""Guards for the single-source settings contract (Phase B).

One registry definition per setting; no "Default ..." keys or labels;
saved legacy values migrate to the canonical keys; the frontend renders
sections/categories from the registry instead of defining its own.
"""

from __future__ import annotations

import json
from pathlib import Path

from abogen.application.settings_service import SettingsService
from abogen.domain.settings_core import (
    SETTINGS_CATEGORIES,
    SETTINGS_REGISTRY,
    SETTINGS_SECTIONS,
    get_setting,
)

ROOT = Path(__file__).resolve().parent.parent


def test_registry_keys_are_unique_and_never_default_prefixed() -> None:
    keys = [setting.key for setting in SETTINGS_REGISTRY]
    assert len(keys) == len(set(keys)), "a setting key is defined twice"
    assert not [key for key in keys if key.startswith("default_")]
    assert get_setting("supertonic_speed") is None


def test_no_default_prefixed_labels() -> None:
    offenders = [
        setting.key
        for setting in SETTINGS_REGISTRY
        if setting.label.lower().startswith("default")
    ]
    assert offenders == []


def test_sections_and_categories_defined_once_in_registry() -> None:
    section_ids = [section["id"] for section in SETTINGS_SECTIONS]
    assert len(section_ids) == len(set(section_ids))
    labels = {section["label"] for section in SETTINGS_SECTIONS}
    assert "Audio" in labels
    assert "Audio & Defaults" not in labels
    for section in SETTINGS_SECTIONS:
        for category in section["categories"]:
            assert category in SETTINGS_CATEGORIES


def test_speed_is_the_one_global_setting() -> None:
    speed = get_setting("speed")
    assert speed is not None
    assert speed.label == "Speech Speed"
    assert (speed.min_value, speed.max_value, speed.step) == (0.5, 3.0, 0.05)
    steps = get_setting("supertonic_total_steps")
    assert steps is not None and steps.hidden_in_settings


def test_legacy_saved_values_migrate_to_canonical_keys(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.json"
    cfg_file.write_text(
        json.dumps(
            {
                "default_tts_provider": "supertonic",
                "default_tts_model": "supertonic-3",
                "default_voice": "M2",
                "default_language": "es",
                "default_output_folder": "/tmp/out",
                "supertonic_speed": 1.4,
            }
        ),
        encoding="utf-8",
    )

    def _load() -> dict:
        return json.loads(cfg_file.read_text(encoding="utf-8"))

    def _save(data: dict) -> None:
        cfg_file.write_text(json.dumps(data), encoding="utf-8")

    svc = SettingsService(load_fn=_load, save_fn=_save)
    values = svc.get_all()
    assert values["tts_provider"] == "supertonic"
    assert values["tts_model"] == "supertonic-3"
    assert values["voice"] == "M2"
    assert values["language"] == "es"
    assert values["output_folder"] == "/tmp/out"
    # Supertonic-only speed folds into the one global speed.
    assert values["speed"] == 1.4

    # A later save drops the retired keys from storage entirely.
    svc.update({"language": "fr"})
    raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    for retired in (
        "default_tts_provider",
        "default_voice",
        "default_language",
        "default_output_folder",
        "supertonic_speed",
    ):
        assert retired not in raw


def test_legacy_patch_keys_are_canonicalized(tmp_path: Path) -> None:
    cfg_file = tmp_path / "config.json"

    def _load() -> dict:
        if not cfg_file.is_file():
            return {}
        return json.loads(cfg_file.read_text(encoding="utf-8"))

    def _save(data: dict) -> None:
        cfg_file.write_text(json.dumps(data), encoding="utf-8")

    svc = SettingsService(load_fn=_load, save_fn=_save)
    svc.update({"default_voice": "af_bella", "default_output_folder": "/tmp/x"})
    assert svc.get_all()["voice"] == "af_bella"
    assert svc.get_all()["output_folder"] == "/tmp/x"


def test_frontend_defines_no_setting_twice() -> None:
    settings_page = (ROOT / "frontend/src/pages/SettingsPage.tsx").read_text(
        encoding="utf-8"
    )
    assert "const SETTINGS_SECTIONS" not in settings_page
    assert "CATEGORY_LABELS" not in settings_page
    assert "Audio & Defaults" not in settings_page
    field = (
        ROOT / "frontend/src/components/settings/SettingsField.tsx"
    ).read_text(encoding="utf-8")
    assert "NUMERIC_SLIDERS" not in field
    assert "DEFAULT_LANGUAGE_OPTIONS" not in field
    for src in (
        ROOT / "frontend/src/pages/NewAudiobookPage.tsx",
        ROOT / "frontend/src/pages/VoicesPage.tsx",
        ROOT / "frontend/src/components/studio/BookSettingsPanel.tsx",
    ):
        text = src.read_text(encoding="utf-8")
        for retired in ("default_tts_provider", "default_voice", "default_language"):
            assert retired not in text, f"{src.name} still uses {retired}"
