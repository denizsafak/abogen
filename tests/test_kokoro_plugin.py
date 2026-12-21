"""Kokoro dynamic engine metadata, voice mapping and lifecycle contracts."""

from __future__ import annotations

import pytest

from abogen.application.engines.audiocpp_registry import AudioCppEngineRegistry
from abogen.domain.enums import Language
from abogen.domain.kokoro_voices import (
    language_for_code,
    language_for_voice_id,
    supported_languages,
)
from abogen.tts_plugin.engine import Engine, EngineSession
from abogen.tts_plugin.errors import EngineError


def _registry() -> AudioCppEngineRegistry:
    return AudioCppEngineRegistry()


def test_kokoro_manifest_is_built_from_audio_cpp_spec() -> None:
    manifest = _registry().manifest("kokoro")
    assert manifest is not None
    assert manifest.id == "kokoro"
    assert manifest.name == "Kokoro 82M"
    assert manifest.api_version == "1.0"
    assert "voice_list" in manifest.capabilities
    assert len(manifest.voices or ()) == 54
    assert manifest.engine.parameters == ()
    assert manifest.engine.audioFormats[0].extension == "wav"
    assert manifest.engine.voiceSources[0].type == "list"


def test_kokoro_voice_manifests_have_language_and_gender_tags() -> None:
    manifest = _registry().manifest("kokoro")
    assert manifest is not None
    voices = {voice.id: voice for voice in (manifest.voices or ())}
    assert voices["af_heart"].name == "Heart"
    assert voices["af_heart"].tags == ("en", "female")
    assert voices["am_adam"].tags == ("en", "male")
    assert voices["bf_emma"].tags == ("en", "female")
    assert voices["zf_xiaobei"].tags == ("zh", "female")


def test_kokoro_engine_factory_creates_engine_and_lists_voices() -> None:
    engine = _registry().create_engine("kokoro")
    assert isinstance(engine, Engine)
    voices = engine.listVoices("builtin")
    assert len(voices) == 54
    assert all(voice.id and voice.name for voice in voices)
    assert all(voice.tags for voice in voices)
    session = engine.createSession()
    assert isinstance(session, EngineSession)
    session.dispose()
    engine.dispose()
    engine.dispose()
    with pytest.raises(EngineError):
        engine.createSession()


def test_kokoro_language_mapping_helpers() -> None:
    assert language_for_code("a") == Language.EN_US
    assert language_for_code("b") == Language.EN_GB
    assert language_for_code("e") == Language.ES
    assert language_for_code("f") == Language.FR
    assert language_for_code("h") == Language.HI
    assert language_for_code("i") == Language.IT
    assert language_for_code("j") == Language.JA
    assert language_for_code("p") == Language.PT_BR
    assert language_for_code("z") == Language.ZH
    assert language_for_code("x") == Language.EN_US
    assert language_for_code("") == Language.EN_US

    assert language_for_voice_id("af_heart") == Language.EN_US
    assert language_for_voice_id("bf_emma") == Language.EN_GB
    assert language_for_voice_id("ef_dora") == Language.ES
    assert language_for_voice_id("zf_xiaobei") == Language.ZH
    assert language_for_voice_id("") == Language.EN_US
    assert Language.EN_US in supported_languages()
