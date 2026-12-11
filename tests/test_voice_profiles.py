"""Tests for voice profile language resolution."""

from __future__ import annotations

from abogen.domain.enums import Language
from abogen.voice_profiles import resolve_profile_language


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

        from abogen.voice_profiles import load_profiles, reorder_profiles, save_profiles

        path = tmp_path / "voice_profiles.json"
        monkeypatch.setattr(
            "abogen.voice_profiles._get_profiles_path", lambda: str(path)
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
        from abogen.voice_profiles import reorder_profiles, save_profiles

        path = tmp_path / "voice_profiles.json"
        monkeypatch.setattr(
            "abogen.voice_profiles._get_profiles_path", lambda: str(path)
        )
        save_profiles({"a": {"v": 1}, "b": {"v": 2}})

        result = reorder_profiles(["missing", "b", "b"])

        assert list(result.keys()) == ["b", "a"]
