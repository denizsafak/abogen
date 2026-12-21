"""Supertonic dynamic engine metadata, voices and lifecycle contracts."""

from __future__ import annotations

import pytest

from abogen.application.engines.audiocpp_registry import AudioCppEngineRegistry
from abogen.tts_plugin.engine import Engine, EngineSession
from abogen.tts_plugin.errors import EngineError


def _registry() -> AudioCppEngineRegistry:
    return AudioCppEngineRegistry()


def test_supertonic_manifest_is_built_from_audio_cpp_spec() -> None:
    manifest = _registry().manifest("supertonic")
    assert manifest is not None
    assert manifest.id == "supertonic"
    assert manifest.name == "Supertonic 3"
    assert manifest.api_version == "1.0"
    assert "voice_list" in manifest.capabilities
    assert len(manifest.voices or ()) == 10
    assert len(manifest.engine.parameters) > 0
    assert any(param.id == "total_steps" for param in manifest.engine.parameters)
    assert manifest.engine.audioFormats[0].extension == "wav"


def test_supertonic_voice_manifests_have_gender_and_multilingual_tags() -> None:
    manifest = _registry().manifest("supertonic")
    assert manifest is not None
    voices = manifest.voices or ()
    assert len(voices) == 10
    for voice in voices:
        assert isinstance(voice.tags, tuple)
        if voice.id.startswith("M"):
            assert "male" in voice.tags
        if voice.id.startswith("F"):
            assert "female" in voice.tags
        assert "multilingual" in voice.tags


def test_supertonic_engine_factory_lists_voices_and_disposes() -> None:
    engine = _registry().create_engine("supertonic")
    assert isinstance(engine, Engine)
    voices = engine.listVoices("builtin")
    assert len(voices) == 10
    for voice in voices:
        assert voice.id
        assert voice.name
        assert isinstance(voice.tags, tuple)
    session = engine.createSession()
    assert isinstance(session, EngineSession)
    session.dispose()
    session.dispose()
    engine.dispose()
    engine.dispose()
    with pytest.raises(EngineError):
        engine.createSession()
