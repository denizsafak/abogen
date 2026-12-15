"""Tests for unified SettingsService and extended SETTINGS_REGISTRY schema."""

from __future__ import annotations

import pytest

from abogen.application.settings_service import SettingsService, SettingsValidationError


def test_settings_service_get_update_secret_preservation_and_reset() -> None:
    backing_store = {
        "integrations": {
            "audiobookshelf": {
                "enabled": True,
                "base_url": "https://abs.local",
                "api_token": "secret-token-123",
            }
        }
    }

    svc = SettingsService(
        load_fn=lambda: dict(backing_store),
        save_fn=lambda cfg: backing_store.clear() or backing_store.update(cfg),
    )

    current = svc.get_all()
    # New shared defaults apply only to settings the user never saved.
    assert current["output_format"] == "m4b"
    assert current["subtitle_mode"] == "Sentence + Comma"
    assert current["subtitle_format"] == "ass_centered_narrow"
    assert current["replace_single_newlines"] is True
    assert current["speed"] == 1.0
    assert current["integrations"]["audiobookshelf"]["api_token"] == "secret-token-123"

    # Update setting + integration without overwriting api_token when empty
    updated = svc.update({
        "output_format": "mp3",
        "speed": 1.25,
        "integrations": {
            "audiobookshelf": {
                "base_url": "https://abs.local/v2",
                "api_token": "",
            }
        },
    })
    assert updated["output_format"] == "mp3"
    assert updated["speed"] == 1.25
    assert updated["integrations"]["audiobookshelf"]["base_url"] == "https://abs.local/v2"
    assert updated["integrations"]["audiobookshelf"]["api_token"] == "secret-token-123"

    # Explicit clear removes secret
    cleared = svc.update({
        "integrations": {
            "audiobookshelf": {
                "api_token": "",
                "clear_api_token": True,
            }
        }
    })
    assert cleared["integrations"]["audiobookshelf"]["api_token"] == ""

    # Validation errors reject invalid keys/values
    with pytest.raises(SettingsValidationError) as exc_info:
        svc.update({"unknown_key": 1, "output_format": "invalid_fmt"})
    assert "unknown_key" in exc_info.value.errors
    assert "output_format" in exc_info.value.errors

    # Saved values are never overwritten by a default change: the mp3
    # saved above survives until an explicit reset.
    assert svc.get_all()["output_format"] == "mp3"

    # Reset restores the (new) defaults
    reset = svc.reset()
    assert reset["output_format"] == "m4b"
    assert reset["subtitle_mode"] == "Sentence + Comma"
    assert reset["subtitle_format"] == "ass_centered_narrow"
    assert reset["replace_single_newlines"] is True
    assert reset["integrations"]["audiobookshelf"]["enabled"] is False


def test_settings_service_schema_scopes() -> None:
    svc = SettingsService(load_fn=lambda: {}, save_fn=lambda cfg: None)
    all_schema = svc.get_schema()
    server_schema = svc.get_schema(scope="server")
    desktop_schema = svc.get_schema(scope="desktop")

    all_keys = {entry["key"] for entry in all_schema}
    server_keys = {entry["key"] for entry in server_schema}
    desktop_keys = {entry["key"] for entry in desktop_schema}

    assert "check_updates" in all_keys
    assert "check_updates" in desktop_keys
    assert "check_updates" not in server_keys
    assert "speed" in server_keys
    assert "llm_api_key" in all_keys
    llm_entry = next(e for e in all_schema if e["key"] == "llm_api_key")
    assert llm_entry["widget"] == "secret"
    assert llm_entry["category"] == "llm"


def test_visible_when_dependency_rules_are_in_shared_schema() -> None:
    from abogen.domain.settings_core import is_setting_visible

    svc = SettingsService(load_fn=lambda: {}, save_fn=lambda cfg: None)
    schema = {entry["key"]: entry for entry in svc.get_schema()}

    # Child settings carry the shared rule; parents carry none.
    assert schema["merge_chapters_at_end"]["visible_when"] == {
        "key": "save_chapters_separately",
        "equals": True,
    }
    assert schema["separate_chapters_format"]["visible_when"] == {
        "key": "save_chapters_separately",
        "equals": True,
    }
    assert schema["save_chapters_separately"]["visible_when"] is None
    assert schema["subtitle_format"]["visible_when"] == {
        "key": "subtitle_mode",
        "not_equals": "Disabled",
    }

    assert is_setting_visible("merge_chapters_at_end", {"save_chapters_separately": True}) is True
    assert is_setting_visible("merge_chapters_at_end", {"save_chapters_separately": False}) is False
    assert is_setting_visible("subtitle_format", {"subtitle_mode": "Disabled"}) is False
    assert is_setting_visible("subtitle_format", {"subtitle_mode": "Sentence + Comma"}) is True
    assert is_setting_visible("output_format", {}) is True


def test_legacy_kokoro_gpu_key_migrates_to_global_use_gpu_once() -> None:
    backing: dict = {"kokoro_use_gpu": False}
    svc = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    assert svc.get_all()["use_gpu"] is False

    # An explicitly saved global value always wins over the legacy key.
    backing2: dict = {"kokoro_use_gpu": False, "use_gpu": True}
    svc2 = SettingsService(
        load_fn=lambda: dict(backing2),
        save_fn=lambda cfg: backing2.clear() or backing2.update(cfg),
    )
    assert svc2.get_all()["use_gpu"] is True
