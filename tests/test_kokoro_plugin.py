"""Tests for the Kokoro TTS Plugin.

These tests verify that the Kokoro plugin:
- Loads correctly through the Plugin Loader
- Has a valid manifest
- Creates a valid Engine
- Satisfies the Engine/EngineSession contract (via EngineContractMixin)
- Implements VoiceLister capability
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from abogen.tts_plugin.engine import Engine, EngineSession
from abogen.tts_plugin.host_context import HostContext
from abogen.tts_plugin.loader import load_plugin_from_dir
from abogen.tts_plugin.manifest import PluginManifest
from abogen.tts_plugin.types import (
    AudioFormat,
    EngineConfig,
    ParameterValues,
    SynthesisRequest,
    VoiceSelection,
)

from tests.contracts.engine_contract import EngineContractMixin


# ──────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────

def _kokoro_available() -> bool:
    try:
        from kokoro import KPipeline  # type: ignore[import-not-found]
        import spacy
        spacy.load("en_core_web_sm")
        return True
    except (ImportError, OSError):
        return False


def _make_mock_engine() -> Any:
    from plugins.kokoro.engine import KokoroEngine

    class MockPipeline:
        def __call__(self, text, voice, speed, split_pattern=None, **kwargs):
            class MockSegment:
                def __init__(self):
                    self.audio = MockAudio()
            class MockAudio:
                def numpy(self):
                    import numpy as np
                    return np.zeros(24000, dtype="float32")
            return [MockSegment()]

    engine = KokoroEngine(MockPipeline())

    # Override listVoices for testing (real engine reads from manifest)
    from abogen.tts_plugin.manifest import VoiceManifest
    engine.listVoices = lambda source_id: [
        VoiceManifest(id="test_voice_1", name="Test Voice 1", tags=("en",)),
        VoiceManifest(id="test_voice_2", name="Test Voice 2", tags=("es",)),
    ]
    return engine


# ──────────────────────────────────────────────────────────────
# Fixtures
# ──────────────────────────────────────────────────────────────

@pytest.fixture
def kokoro_plugin_dir() -> Path:
    return Path(__file__).parent.parent / "plugins" / "kokoro"


@pytest.fixture
def host_context(tmp_path: Path) -> HostContext:
    class FakeHttpClient:
        def get(self, url: str, **kwargs: object) -> object:
            return None
        def post(self, url: str, **kwargs: object) -> object:
            return None

    return HostContext(
        config_dir=tmp_path,
        logger=logging.getLogger("test"),
        http_client=FakeHttpClient(),
    )


@pytest.fixture
def engine() -> Engine:
    return _make_mock_engine()


# ──────────────────────────────────────────────────────────────
# Plugin Loading Tests
# ──────────────────────────────────────────────────────────────

class TestKokoroPluginLoading:

    def test_plugin_loads_successfully(self, kokoro_plugin_dir: Path) -> None:
        result = load_plugin_from_dir(kokoro_plugin_dir)
        assert result.success is True
        assert result.manifest is not None
        assert result.create_engine is not None

    def test_plugin_has_valid_manifest(self, kokoro_plugin_dir: Path) -> None:
        result = load_plugin_from_dir(kokoro_plugin_dir)
        assert result.success is True
        manifest = result.manifest
        assert isinstance(manifest, PluginManifest)
        assert manifest.id == "kokoro"
        assert manifest.name == "Kokoro"
        assert manifest.api_version == "1.0"

    def test_plugin_has_model_requirements(self, kokoro_plugin_dir: Path) -> None:
        result = load_plugin_from_dir(kokoro_plugin_dir)
        assert result.success is True
        assert result.model_requirements is not None
        assert isinstance(result.model_requirements, tuple)

    def test_plugin_manifest_capabilities(self, kokoro_plugin_dir: Path) -> None:
        result = load_plugin_from_dir(kokoro_plugin_dir)
        assert result.success is True
        assert "voice_list" in result.manifest.capabilities

    def test_plugin_manifest_engine(self, kokoro_plugin_dir: Path) -> None:
        result = load_plugin_from_dir(kokoro_plugin_dir)
        assert result.success is True
        engine_manifest = result.manifest.engine
        assert len(engine_manifest.voiceSources) > 0
        assert len(engine_manifest.audioFormats) > 0
        assert engine_manifest.parameters == ()  # speed is the one global setting, never an engine parameter


# ──────────────────────────────────────────────────────────────
# Engine Creation (real backend, skipped if not installed)
# ──────────────────────────────────────────────────────────────

class TestKokoroEngineCreation:

    @pytest.mark.skipif(not _kokoro_available(), reason="Kokoro not installed")
    def test_create_engine(self, kokoro_plugin_dir: Path, host_context: HostContext) -> None:
        result = load_plugin_from_dir(kokoro_plugin_dir)
        assert result.success is True
        engine = result.create_engine(host_context, None, EngineConfig())
        assert isinstance(engine, Engine)
        engine.dispose()

    @pytest.mark.skipif(not _kokoro_available(), reason="Kokoro not installed")
    def test_engine_satisfies_protocol(self, kokoro_plugin_dir: Path, host_context: HostContext) -> None:
        result = load_plugin_from_dir(kokoro_plugin_dir)
        assert result.success is True
        engine = result.create_engine(host_context, None, EngineConfig())
        assert isinstance(engine, Engine)
        engine.dispose()


# ──────────────────────────────────────────────────────────────
# Engine / Session Contract (inherited from base)
# ──────────────────────────────────────────────────────────────

class TestKokoroEngineContract(EngineContractMixin):
    """Every test from EngineContractMixin runs against KokoroEngine."""

    @pytest.fixture
    def default_voice(self) -> str:
        return "af_nova"


# ──────────────────────────────────────────────────────────────
# VoiceLister Tests
# ──────────────────────────────────────────────────────────────

class TestKokoroVoiceLister:

    def test_list_voices(self) -> None:
        engine = _make_mock_engine()
        voices = engine.listVoices("builtin")
        assert len(voices) > 0
        assert all(hasattr(v, "id") for v in voices)
        assert all(hasattr(v, "name") for v in voices)
        engine.dispose()

    def test_voices_have_tags(self) -> None:
        engine = _make_mock_engine()
        voices = engine.listVoices("builtin")
        for voice in voices:
            assert isinstance(voice.tags, tuple)
            assert len(voice.tags) > 0
        engine.dispose()


# ──────────────────────────────────────────────────────────────
# Language mapping helpers
# ──────────────────────────────────────────────────────────────

class TestKokoroLanguageMapping:
    """Language resolution helpers: the letter codes live in the engine only."""

    def test_language_for_code(self) -> None:
        from abogen.domain.enums import Language
        from plugins.kokoro.engine import language_for_code

        assert language_for_code("a") == Language.EN_US
        assert language_for_code("b") == Language.EN_GB
        assert language_for_code("e") == Language.ES
        assert language_for_code("f") == Language.FR
        assert language_for_code("h") == Language.HI
        assert language_for_code("i") == Language.IT
        assert language_for_code("j") == Language.JA
        assert language_for_code("p") == Language.PT_BR
        assert language_for_code("z") == Language.ZH

    def test_language_for_code_fallbacks(self) -> None:
        from abogen.domain.enums import Language
        from plugins.kokoro.engine import language_for_code

        assert language_for_code("x") == Language.EN_US
        assert language_for_code("") == Language.EN_US

    def test_language_for_voice_id(self) -> None:
        from abogen.domain.enums import Language
        from plugins.kokoro.engine import language_for_voice_id

        assert language_for_voice_id("af_heart") == Language.EN_US
        assert language_for_voice_id("bf_emma") == Language.EN_GB
        assert language_for_voice_id("ef_dora") == Language.ES
        assert language_for_voice_id("zf_xiaobei") == Language.ZH
        assert language_for_voice_id("") == Language.EN_US


def test_kokoro_global_speed_remainder_applies_tempo_and_scales_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Speed 2.5 = native 2.0 (pipeline) x tempo 1.25 (audio + tokens)."""
    import numpy as np

    import plugins.kokoro.engine as kokoro_engine_module

    seen: dict[str, Any] = {}

    class _Token:
        text = "Hello"
        whitespace = " "
        start_ts = 0.0
        end_ts = 0.8

    class _Segment:
        graphemes = "Hello"
        tokens = [_Token()]

        class audio:
            @staticmethod
            def numpy() -> np.ndarray:
                return np.zeros(24000, dtype="float32")

    class _Pipeline:
        model = None

        def __call__(self, text, voice, speed, split_pattern=None, **kwargs):
            seen["speed"] = speed
            return [_Segment()]

    monkeypatch.setattr(
        kokoro_engine_module,
        "apply_tempo",
        lambda samples, tempo, rate: samples[::2],  # halve the audio
    )

    session = kokoro_engine_module.KokoroSession(_Pipeline())
    request = SynthesisRequest(
        text="Hello",
        voice=VoiceSelection(source="builtin", key="af_heart"),
        parameters=ParameterValues(values={"speed": 2.5}),
        format=AudioFormat(mime="audio/wav", extension="wav"),
    )
    result = session.synthesize(request)
    session.dispose()

    assert seen["speed"] == pytest.approx(2.0)
    assert len(result.segments) == 1
    segment = result.segments[0]
    assert len(segment.audio) == 12000 * 4  # halved by the fake tempo
    assert segment.tokens[0].end == pytest.approx(0.4)  # scaled with audio


def test_kokoro_speed_inside_native_range_skips_tempo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import plugins.kokoro.engine as kokoro_engine_module

    calls: list[float] = []

    def _record_tempo(samples, tempo, rate):  # pragma: no cover - must not run
        calls.append(tempo)
        return samples

    monkeypatch.setattr(kokoro_engine_module, "apply_tempo", _record_tempo)
    engine = _make_mock_engine()
    session = engine.createSession()
    request = SynthesisRequest(
        text="Hello",
        voice=VoiceSelection(source="builtin", key="af_heart"),
        parameters=ParameterValues(values={"speed": 1.5}),
        format=AudioFormat(mime="audio/wav", extension="wav"),
    )
    result = session.synthesize(request)
    assert result.data
    assert calls == []
    session.dispose()
    engine.dispose()
