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
    assert current["output_format"] == "wav"
    assert current["speed"] == 1.0
    assert current["integrations"]["audiobookshelf"]["api_token"] == "secret-token-123"

    # Update setting + integration without overwriting api_token when empty
    updated = svc.update({
        "output_format": "mp3",
        "speed": 1.25,
        "integrations": {
            "audiobookshelf": {
                "base_url": "https://abs.new",
                "api_token": "",
            }
        },
    })
    assert updated["output_format"] == "mp3"
    assert updated["speed"] == 1.25
    assert updated["integrations"]["audiobookshelf"]["base_url"] == "https://abs.new"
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

    # Reset restores defaults
    reset = svc.reset()
    assert reset["output_format"] == "wav"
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
