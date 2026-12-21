"""Tests for Settings backup/import (Task C4) and Kokoro Voice Mixer (Task C5)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.application.settings_service import SettingsService


def _make_app(tmp_path: Path, initial_settings: dict | None = None):
    settings_path = tmp_path / "settings.json"
    state = dict(initial_settings or {})

    def _load():
        return dict(state)

    def _save(updated):
        state.clear()
        state.update(updated)
        settings_path.write_text(json.dumps(updated), encoding="utf-8")

    rt = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=tmp_path / "uploads",
        outputs_dir=tmp_path / "outputs",
        fs_roots=[tmp_path],
        auto_start_worker=False,
        register_shutdown=False,
    )
    rt.settings_service = SettingsService(load_fn=_load, save_fn=_save)
    app = create_api_app(rt, static_dir=tmp_path / "no_static")
    return rt, app


def test_settings_export_excludes_secrets_and_import_rolls_back_on_error(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "cfg_dir"))
    (tmp_path / "cfg_dir").mkdir()

    rt, app = _make_app(
        tmp_path,
        {
            "speed": 1.15,
            "llm_api_key": "sk-secret-llm-key",
            "integrations": {
                "audiobookshelf": {
                    "enabled": True,
                    "base_url": "https://abs.local",
                    "api_token": "abs-secret-token",
                },
                "calibre_opds": {
                    "enabled": True,
                    "base_url": "http://calibre.local",
                    "username": "reader",
                    "password": "calibre-secret-password",
                },
            },
        },
    )
    try:
        with TestClient(app) as client:
            r_exp = client.get("/api/settings/export")
            assert r_exp.status_code == 200
            exported = r_exp.json()
            assert exported["settings"]["speed"] == 1.15
            assert not exported["settings"].get("llm_api_key")
            assert not exported["settings"]["integrations"]["audiobookshelf"].get("api_token")
            assert not exported["settings"]["integrations"]["calibre_opds"].get("password")

            # Invalid import must fail without mutating existing speed=1.15 or secrets
            r_bad = client.post(
                "/api/settings/import",
                json={"version": 1, "settings": {"speed": 99999, "theme": "dark"}},
            )
            assert r_bad.status_code == 400
            assert rt.settings_service.get_all().get("speed") == 1.15
            assert rt.settings_service.get_all().get("theme") != "dark"

            # Current backup format imports cleanly and preserves local secrets
            r_ok = client.post(
                "/api/settings/import",
                json={
                    "format": "abogen-settings-backup",
                    "schema_version": 2,
                    "settings": {
                        "silence_between_chapters": 3.5,
                        "speed": 1.35,
                        "reader_theme": "sepia",
                    },
                },
            )
            assert r_ok.status_code == 200
            body = r_ok.json()
            assert body["migrated_from_version"] == 2
            assert body["secrets_preserved"] is True
            assert rt.settings_service.get_all().get("silence_between_chapters") == 3.5
            assert rt.settings_service.get_all().get("speed") == 1.35
            assert rt.settings_service.get_all().get("llm_api_key") == "sk-secret-llm-key"
    finally:
        rt.close()


def test_voice_mixer_export_and_import_round_trip(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "cfg_dir"))
    (tmp_path / "cfg_dir").mkdir()
    monkeypatch.setenv("ABOGEN_PROFILES_PATH", str(tmp_path / "profiles.yaml"))

    rt, app = _make_app(tmp_path)
    try:
        with TestClient(app) as client:
            r_save = client.post(
                "/api/voices/profiles",
                json={
                    "name": "WarmNarrator",
                    "language": "a",
                    "voices": [["af_heart", 0.65], ["af_nicole", 0.35]],
                },
            )
            assert r_save.status_code == 200

            r_exp = client.get("/api/voices/profiles/export", params={"names": "WarmNarrator"})
            assert r_exp.status_code == 200
            exported = r_exp.json()
            assert "WarmNarrator" in exported["abogen_voice_profiles"]

            r_del = client.delete("/api/voices/profiles/WarmNarrator")
            assert r_del.status_code == 200

            r_imp = client.post(
                "/api/voices/profiles/import",
                json={"data": exported, "replace_existing": True},
            )
            assert r_imp.status_code == 200
            imp_data = r_imp.json()
            assert "WarmNarrator" in imp_data["imported"]

            r_list = client.get("/api/voices/profiles")
            assert r_list.status_code == 200
            restored = r_list.json()["profiles"]["WarmNarrator"]
            assert restored["language"] == "a"
            assert len(restored["voices"]) == 2

            # Invalid mix payload produces clear 400 error
            r_bad = client.post(
                "/api/voices/profiles/import",
                json={"data": {"profiles": {"BadMix": {"language": "a", "voices": []}}}},
            )
            assert r_bad.status_code == 400
    finally:
        rt.close()
