"""Server-side settings validation and voice-mix name guards.

The backend registry is the authority for every setting: unknown keys,
wrong types, out-of-range numbers, and not-allowed choice values must
be rejected with 422 instead of being silently coerced, and voice-mix
renames/duplicates onto existing names must conflict (409).
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.application.settings_service import SettingsService


def _make_app(tmp_path: Path):
    settings_path = tmp_path / "settings.json"
    state: dict = {}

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
    return rt, create_api_app(rt, static_dir=tmp_path / "no_static")


def test_patch_rejects_unknown_out_of_range_and_wrong_type_values(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "cfg_dir"))
    (tmp_path / "cfg_dir").mkdir()
    rt, app = _make_app(tmp_path)
    try:
        with TestClient(app) as client:
            # Unknown key
            r = client.patch("/api/settings", json={"values": {"no_such_setting": 1}})
            assert r.status_code == 422

            # Out of range (speed schema max is 3.0, silence max is 10.0)
            r = client.patch("/api/settings", json={"values": {"speed": 9.0}})
            assert r.status_code == 422
            r = client.patch("/api/settings", json={"values": {"silence_between_chapters": 99.0}})
            assert r.status_code == 422

            # Not-allowed choice values
            r = client.patch("/api/settings", json={"values": {"output_format": "xyz"}})
            assert r.status_code == 422
            r = client.patch("/api/settings", json={"values": {"subtitle_mode": "bogus"}})
            assert r.status_code == 422

            # Wrong types: bool must be a real bool, numbers must be numbers
            r = client.patch("/api/settings", json={"values": {"use_gpu": "yes"}})
            assert r.status_code == 422
            r = client.patch("/api/settings", json={"values": {"speed": "fast"}})
            assert r.status_code == 422
            r = client.patch("/api/settings", json={"values": {"web_port": 80}})
            assert r.status_code == 422

            # A valid value still applies and persists.
            r = client.patch("/api/settings", json={"values": {"speed": 1.25}})
            assert r.status_code == 200
            assert r.json()["settings"]["speed"] == 1.25
            assert rt.settings_service.get_all()["speed"] == 1.25
    finally:
        rt.close()


def test_voice_mix_rename_and_duplicate_conflict_on_existing_names(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "cfg_dir"))
    (tmp_path / "cfg_dir").mkdir()
    monkeypatch.setenv("ABOGEN_PROFILES_PATH", str(tmp_path / "profiles.yaml"))
    rt, app = _make_app(tmp_path)
    try:
        with TestClient(app) as client:
            for name in ("Alpha Mix", "Beta Mix"):
                r = client.post(
                    "/api/voices/profiles",
                    json={"name": name, "language": "a", "voices": [["af_heart", 1.0]]},
                )
                assert r.status_code == 200

            # Renaming Alpha onto Beta must conflict, not overwrite.
            r = client.post(
                "/api/voices/profiles",
                json={
                    "name": "Beta Mix",
                    "original_name": "Alpha Mix",
                    "language": "a",
                    "voices": [["af_heart", 1.0]],
                },
            )
            assert r.status_code == 409

            # Duplicating onto an existing name must conflict too.
            r = client.post(
                "/api/voices/profiles/Alpha%20Mix/duplicate",
                json={"name": "Beta Mix"},
            )
            assert r.status_code == 409

            # Invalid characters in a mix name are rejected.
            r = client.post(
                "/api/voices/profiles",
                json={"name": "Bad/Name!", "language": "a", "voices": [["af_heart", 1.0]]},
            )
            assert r.status_code == 400

            # Saving a mix under its own name (normal edit) still works.
            r = client.post(
                "/api/voices/profiles",
                json={"name": "Alpha Mix", "language": "a", "voices": [["af_bella", 1.0]]},
            )
            assert r.status_code == 200
    finally:
        rt.close()


def test_voice_mix_order_is_stable_across_save_and_rename(tmp_path, monkeypatch) -> None:
    """Saved mixes keep insertion order: edits and renames keep their slot,
    new mixes append at the end (the mixer never re-sorts alphabetically)."""
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "cfg_dir"))
    (tmp_path / "cfg_dir").mkdir()
    monkeypatch.setenv("ABOGEN_PROFILES_PATH", str(tmp_path / "profiles.yaml"))
    rt, app = _make_app(tmp_path)
    try:
        with TestClient(app) as client:
            def save(payload: dict) -> None:
                r = client.post("/api/voices/profiles", json=payload)
                assert r.status_code == 200

            def order() -> list:
                r = client.get("/api/voices/profiles")
                assert r.status_code == 200
                return list(r.json()["profiles"].keys())

            # Relative positions only: the shared profiles file may
            # already contain mixes from other tests in this process.
            def pos(name: str) -> int:
                return order().index(name)

            save({"name": "Zeta First-Made", "language": "a", "voices": [["af_heart", 1.0]]})
            save({"name": "Alpha Second-Made", "language": "a", "voices": [["af_heart", 1.0]]})
            save({"name": "Mid Third-Made", "language": "a", "voices": [["af_heart", 1.0]]})
            assert pos("Zeta First-Made") < pos("Alpha Second-Made") < pos("Mid Third-Made")

            # Editing an existing mix keeps its position.
            save({"name": "Alpha Second-Made", "language": "a", "voices": [["af_bella", 1.0]]})
            assert pos("Zeta First-Made") < pos("Alpha Second-Made") < pos("Mid Third-Made")

            # Renaming keeps the mix in its slot.
            save({
                "name": "Alpha Renamed",
                "original_name": "Alpha Second-Made",
                "language": "a",
                "voices": [["af_bella", 1.0]],
            })
            assert pos("Zeta First-Made") < pos("Alpha Renamed") < pos("Mid Third-Made")
            assert "Alpha Second-Made" not in order()

            # A brand-new mix appends after the existing ones.
            save({"name": "Aardvark New", "language": "a", "voices": [["af_heart", 1.0]]})
            assert pos("Mid Third-Made") < pos("Aardvark New")
    finally:
        rt.close()


def test_voice_mix_position_insert_and_duplicate_placement(tmp_path, monkeypatch) -> None:
    """Saving a new mix at an explicit position stores it there (so saving
    mixes out of order keeps creation order), and a duplicate lands
    directly under its original."""
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "cfg_dir"))
    (tmp_path / "cfg_dir").mkdir()
    monkeypatch.setenv("ABOGEN_PROFILES_PATH", str(tmp_path / "profiles.yaml"))
    rt, app = _make_app(tmp_path)
    try:
        with TestClient(app) as client:
            def save(payload: dict) -> None:
                r = client.post("/api/voices/profiles", json=payload)
                assert r.status_code == 200

            def order() -> list:
                r = client.get("/api/voices/profiles")
                assert r.status_code == 200
                return list(r.json()["profiles"].keys())

            def pos(name: str) -> int:
                return order().index(name)

            save({"name": "Pos Base One", "language": "a", "voices": [["af_heart", 1.0]]})
            save({"name": "Pos Base Two", "language": "a", "voices": [["af_heart", 1.0]]})

            # Insert between the two bases, then right after the first base.
            save({
                "name": "Pos Inserted",
                "language": "a",
                "voices": [["af_heart", 1.0]],
                "position": pos("Pos Base One") + 1,
            })
            assert pos("Pos Base One") < pos("Pos Inserted") < pos("Pos Base Two")

            # Duplicating lands directly under the original by default.
            r = client.post(
                "/api/voices/profiles/Pos%20Base%20Two/duplicate",
                json={"name": "Pos Base Two Copy"},
            )
            assert r.status_code == 200
            assert pos("Pos Base Two Copy") == pos("Pos Base Two") + 1
    finally:
        rt.close()
