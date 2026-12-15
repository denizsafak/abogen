"""Tests for voice profile language resolution."""

from __future__ import annotations

from abogen.domain.enums import Language
from abogen.domain.voice_profiles import resolve_profile_language


class TestResolveProfileLanguage:

    def test_iso_code(self) -> None:
        assert resolve_profile_language({"language": "en-US"}) == Language.EN_US
        assert resolve_profile_language({"language": "es"}) == Language.ES

    def test_enum_value(self) -> None:
        assert resolve_profile_language({"language": Language.ZH}) == Language.ZH

    def test_legacy_kokoro_letter(self) -> None:
        assert resolve_profile_language({"language": "a"}) == Language.EN_US
        assert resolve_profile_language({"language": "e"}) == Language.ES
        assert resolve_profile_language({"language": "z"}) == Language.ZH

    def test_missing_or_unparseable_falls_back(self) -> None:
        assert resolve_profile_language({}) == Language.EN_US
        assert resolve_profile_language({"language": ""}) == Language.EN_US
        assert resolve_profile_language({"language": "xx"}) == Language.EN_US
        assert resolve_profile_language(None) == Language.EN_US
        assert resolve_profile_language([]) == Language.EN_US

class TestReorderProfiles:
    def test_reorder_writes_key_order_into_file(self, tmp_path, monkeypatch) -> None:
        import json

        from abogen.domain.voice_profiles import load_profiles, reorder_profiles, save_profiles

        path = tmp_path / "voice_profiles.json"
        monkeypatch.setattr(
            "abogen.domain.voice_profiles._get_profiles_path", lambda: str(path)
        )
        save_profiles({"a": {"v": 1}, "b": {"v": 2}, "c": {"v": 3}})

        result = reorder_profiles(["c", "a"])

        assert list(result.keys()) == ["c", "a", "b"]
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert list(raw["abogen_voice_profiles"].keys()) == ["c", "a", "b"]
        assert list(load_profiles().keys()) == ["c", "a", "b"]

    def test_reorder_ignores_unknown_and_duplicate_names(
        self, tmp_path, monkeypatch
    ) -> None:
        from abogen.domain.voice_profiles import reorder_profiles, save_profiles

        path = tmp_path / "voice_profiles.json"
        monkeypatch.setattr(
            "abogen.domain.voice_profiles._get_profiles_path", lambda: str(path)
        )
        save_profiles({"a": {"v": 1}, "b": {"v": 2}})

        result = reorder_profiles(["missing", "b", "b"])

        assert list(result.keys()) == ["b", "a"]


class TestPyQtAndWebMixInteroperability:
    def test_pyqt_mix_language_preserved_on_disk_and_ignored_in_web_ui(
        self, tmp_path, monkeypatch
    ) -> None:
        from unittest.mock import patch
        from fastapi.testclient import TestClient
        from abogen.adapters.http.app import create_api_app
        from abogen.adapters.http.runtime import create_default_runtime
        from abogen.application.settings_service import SettingsService
        from abogen.domain.voice_profiles import load_profiles, save_profiles

        profiles_path = tmp_path / "voice_profiles.json"
        monkeypatch.setattr(
            "abogen.domain.voice_profiles._get_profiles_path", lambda: str(profiles_path)
        )
        # PyQt writes a mix with a legacy Kokoro language code ("e" = Spanish).
        save_profiles({"PyQtMix": {"language": "e", "voices": [["af_heart", 0.7], ["af_bella", 0.3]]}})

        uploads = tmp_path / "uploads"
        outputs = tmp_path / "outputs"
        uploads.mkdir()
        outputs.mkdir()
        backing = {"language": "fr", "speed": 1.25}
        rt = create_default_runtime(
            db_path=tmp_path / "abogen.db",
            uploads_dir=uploads,
            outputs_dir=outputs,
            fs_roots=[uploads, outputs],
            local_machine=True,
            host_mode="desktop",
            auto_start_worker=False,
            register_shutdown=False,
        )
        rt.settings_service = SettingsService(
            load_fn=lambda: dict(backing),
            save_fn=lambda cfg: backing.clear() or backing.update(cfg),
        )
        app = create_api_app(runtime=rt)
        client = TestClient(app)

        # Web UI preview ignores mix stored language ("e") and uses app language ("fr").
        captured: dict = {}

        def _fake_preview(**kwargs):
            captured.update(kwargs)
            return b"RIFFfakewav"

        with patch("abogen.adapters.http.routers.voices.generate_preview_wav", side_effect=_fake_preview):
            resp = client.post(
                "/api/voices/preview",
                json={"text": "Bonjour", "voice": "profile:PyQtMix", "tts_provider": "kokoro"},
            )
            assert resp.status_code == 200
        assert captured["language"] == Language.FR
        assert captured["speed"] == 1.25

        # Editing/renaming from the web UI preserves PyQtMix's stored language field.
        resp = client.post(
            "/api/voices/profiles",
            json={
                "name": "PyQtMixRenamed",
                "original_name": "PyQtMix",
                "provider": "kokoro",
                "voices": [["af_heart", 0.8], ["af_bella", 0.2]],
            },
        )
        assert resp.status_code == 200
        on_disk = load_profiles()
        assert on_disk["PyQtMixRenamed"]["language"] == "e"

        # Creating a brand-new mix from the web UI omits language completely.
        resp = client.post(
            "/api/voices/profiles",
            json={
                "name": "WebMix",
                "provider": "kokoro",
                "voices": [["af_bella", 1.0]],
            },
        )
        assert resp.status_code == 200
        on_disk = load_profiles()
        assert "language" not in on_disk["WebMix"]
        # PyQt can still read WebMix cleanly via resolve_profile_language.
        assert resolve_profile_language(on_disk["WebMix"]) == Language.EN_US

        # Export & re-import preserve language when present and omit when absent.
        exported = client.get("/api/voices/profiles/export").json()
        assert exported["abogen_voice_profiles"]["PyQtMixRenamed"]["language"] == "e"
        assert "language" not in exported["abogen_voice_profiles"]["WebMix"]

        save_profiles({})
        imp = client.post("/api/voices/profiles/import", json={"data": exported}).json()
        assert set(imp["imported"]) == {"PyQtMixRenamed", "WebMix"}
        reimported = load_profiles()
        assert reimported["PyQtMixRenamed"]["language"] == "e"
        assert "language" not in reimported["WebMix"]
