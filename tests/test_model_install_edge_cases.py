"""Regression tests for model install edge cases, language lists and logs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from abogen.adapters.http.routers.providers import _provider_supported_languages
from abogen.application.activity import ActivityRegistry
from abogen.application.events import EventBus
from abogen.application.model_manager import ModelManager
from abogen.domain.engine_manifest import (
    AUDIO8_LANGUAGES,
    CHATTERBOX_MULTILINGUAL_LANGUAGES,
    DOTS_LANGUAGES,
    MOSS_TTS_NANO_LANGUAGES,
    SUPERTONIC_LANGUAGES,
    get_engine,
)


def test_language_lists_are_complete_for_every_model_family() -> None:
    chatterbox = get_engine("chatterbox")
    assert chatterbox is not None
    multilingual = chatterbox.variant("chatterbox-multilingual")
    assert multilingual is not None
    assert len(CHATTERBOX_MULTILINGUAL_LANGUAGES) == 23
    assert set(multilingual.languages) == set(CHATTERBOX_MULTILINGUAL_LANGUAGES)
    for code in ("ar", "da", "de", "el", "en", "es", "fi", "fr", "he", "hi", "it", "ja", "ko", "ms", "nl", "no", "pl", "pt", "ru", "sv", "sw", "tr", "zh"):
        assert code in multilingual.languages

    supertonic = get_engine("supertonic")
    assert supertonic is not None
    assert len(SUPERTONIC_LANGUAGES) == 31
    assert supertonic.variants[0].languages == SUPERTONIC_LANGUAGES

    audio8 = get_engine("audio8_tts")
    assert audio8 is not None
    assert set(AUDIO8_LANGUAGES) == set(audio8.variants[0].languages)
    assert "yue" in audio8.variants[0].languages
    assert len(AUDIO8_LANGUAGES) == 11

    dots = get_engine("dots_tts")
    assert dots is not None
    assert len(DOTS_LANGUAGES) == 24
    assert dots.variants[0].languages == DOTS_LANGUAGES

    moss = get_engine("moss_tts_nano")
    assert moss is not None
    assert len(MOSS_TTS_NANO_LANGUAGES) == 20
    assert moss.variants[0].languages == MOSS_TTS_NANO_LANGUAGES

    # Providers expose the complete manifest language list too, not a
    # hard-coded subset from an earlier release.
    for plugin_id, expected in (
        ("chatterbox", 23),
        ("supertonic", 31),
        ("audio8_tts", 11),
        ("moss_tts_nano", 20),
        ("voxcpm", 30),
    ):
        languages = _provider_supported_languages(plugin_id, [])
        assert len(languages) == expected








def test_spacy_install_reports_activity_progress_and_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    monkeypatch.setattr(
        "abogen.application.model_manager.resolve_active_model_folder",
        lambda: models_dir,
    )

    class _FakeProcess:
        def __init__(self, cmd, stdout=None, stderr=None, text=None):
            del cmd, stdout, stderr, text
            self.stdout = iter(
                [
                    "Collecting es_core_news_sm\n",
                    "Successfully installed es-core-news-sm\n",
                ]
            )

        def wait(self, timeout=None):
            del timeout
            return 0

        def terminate(self) -> None:
            return None

        def kill(self) -> None:
            return None

    registry = ActivityRegistry(
        path=tmp_path / "activity.json", persist=False
    )
    manager = ModelManager(
        EventBus(),
        spacy_installed_check=lambda name: False,
        activity=registry,
    )
    monkeypatch.setattr(
        "abogen.application.model_manager.subprocess.Popen", _FakeProcess
    )

    started = manager.start_spacy_model_install("es_core_news_sm")
    manager.wait(timeout=5.0)

    activity_id = started["activity_id"]
    record = registry.get(activity_id)
    assert record is not None
    assert record.kind == "model_download"
    assert record.state == "completed"
    assert record.metadata["engine_id"] == "spacy"
    assert record.metadata["model_id"] == "es_core_news_sm"
    assert record.progress == 1.0
    log_path = Path(record.log_path)
    assert log_path.is_file()
    log_text = log_path.read_text(encoding="utf-8")
    assert "Collecting es_core_news_sm" in log_text
    assert "Installed spaCy model es_core_news_sm." in log_text
