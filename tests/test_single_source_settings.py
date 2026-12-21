"""Guards for the single-source settings contract (Phase B).

One registry definition per setting; no "Default ..." keys or labels;
the frontend renders sections/categories from the registry instead of
defining its own.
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
    configs = get_setting("model_configs")
    assert configs is not None and configs.hidden_in_settings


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
