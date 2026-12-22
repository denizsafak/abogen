"""Behavioural tests for the unified AudioCppEngine/AudioCppSession.

No real server, binary or GGUF is used: a fake manager/client records request
payloads and returns tiny in-memory WAV clips so chunking, alignment offsets,
mixer validation, cloning/design payloads, streaming and fallback logic are
covered deterministically.
"""

from __future__ import annotations

import io
import wave
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

import numpy as np
import pytest

from abogen.application.engines.audiocpp_server import (
    AudioCppAlignmentResult,
    AudioCppServerError,
    AudioCppStreamChunk,
    AudioCppTaskResult,
    wav_info,
)
from abogen.domain import gguf_registry
from abogen.tts_plugin import audiocpp_engine as engine_module
from abogen.tts_plugin.audiocpp_engine import AudioCppEngine
from abogen.tts_plugin.errors import EngineError, InvalidInputError
from abogen.tts_plugin.types import (
    AudioFormat,
    ParameterValues,
    SynthesisRequest,
    VoiceSelection,
)


def _wav_bytes(rate: int = 24000, seconds: float = 0.5) -> bytes:
    frames = max(1, int(rate * seconds))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


def _request(
    text: str = "Hello world.",
    *,
    voice: str = "af_heart",
    params: Dict[str, Any] | None = None,
) -> SynthesisRequest:
    values: Dict[str, Any] = {"speed": 1.0, "language": "en-US"}
    values.update(params or {})
    return SynthesisRequest(
        text=text,
        voice=VoiceSelection(source="builtin", key=voice),
        parameters=ParameterValues(values=values),
        format=AudioFormat(mime="audio/wav", extension="wav"),
    )


class _FakeClient:
    active_model_id = "kokoro-82m"
    is_running = True

    def __init__(
        self,
        *,
        rate: int = 24000,
        seconds: float = 0.5,
        stream_fail: bool = False,
        words: List[Dict[str, Any]] | None = None,
        words_by_text: Dict[str, List[Dict[str, Any]]] | None = None,
        stream_words: List[Dict[str, Any]] | None = None,
    ) -> None:
        self.rate = rate
        self.seconds = seconds
        self.stream_fail = stream_fail
        self.words = words
        self.words_by_text = dict(words_by_text or {})
        self.stream_words = stream_words
        self.run_calls: List[Tuple[str, Dict[str, Any]]] = []
        self.align_calls: List[Tuple[str, str, str, int]] = []
        self.stream_calls: List[Tuple[str, Dict[str, Any]]] = []

    def run_task(
        self, model_id: str, request: Dict[str, Any], *, cancel_event: Any = None
    ) -> AudioCppTaskResult:
        del cancel_event
        self.run_calls.append((model_id, dict(request)))
        text = str(request.get("text") or "")
        words = self.words_by_text.get(text, self.words)
        if words is None:
            words = [{"word": "streamed", "start_sample": 0, "end_sample": 2400}]
        return AudioCppTaskResult(
            audio=_wav_bytes(self.rate, self.seconds),
            sample_rate=self.rate,
            text=text,
            words=[dict(item) for item in words],
        )

    def stream_task(
        self, model_id: str, request: Dict[str, Any], *, cancel_event: Any = None
    ) -> Iterable[AudioCppStreamChunk]:
        del cancel_event
        self.stream_calls.append((model_id, dict(request)))
        if self.stream_fail:
            raise AudioCppServerError("stream endpoint unavailable")
        half = _wav_bytes(self.rate, self.seconds / 2.0)
        words = self.stream_words
        if words is None:
            words = [{"word": "streamed", "start_sample": 0, "end_sample": 2400}]
        words = [dict(item) for item in words]
        yield AudioCppStreamChunk(audio=half, sample_rate=self.rate)
        yield AudioCppStreamChunk(
            audio=half,
            sample_rate=self.rate,
            is_final=True,
            words=words,
            result={"words": words},
        )

    def align(
        self,
        model_id: str,
        audio: bytes,
        text: str,
        language: str = "",
        *,
        cancel_event: Any = None,
        **kwargs: Any,
    ) -> AudioCppAlignmentResult:
        del cancel_event, kwargs
        rate, _channels, duration = wav_info(audio)
        self.align_calls.append((model_id, text, language, rate))
        words = text.split()
        step = duration / max(1, len(words))
        return AudioCppAlignmentResult(
            words=[
                {
                    "word": word,
                    "start": index * step,
                    "end": (index + 1) * step,
                    "confidence": 0.9,
                }
                for index, word in enumerate(words)
            ],
            text=text,
            language=language,
        )


class _FakeManager:
    def __init__(self, client: _FakeClient, *, rate: int = 24000) -> None:
        self._client = client
        self.rate = rate
        self.prepare_calls: List[Dict[str, Any]] = []
        self.unload_calls = 0
        self.unloaded_variants: List[str] = []
        self._active_variant_id = ""
        self._active_spec: Any = None

    def prepare_model(self, **kwargs: Any) -> Tuple[_FakeClient, str, Path, Any]:
        self.prepare_calls.append(dict(kwargs))
        engine_id = str(kwargs.get("engine_id") or "")
        variant_id = str(kwargs.get("variant_id") or "")
        if engine_id == "qwen3_forced_aligner" or "aligner" in variant_id:
            spec = gguf_registry.aligner_model()
            model_id = spec.id
        else:
            spec = gguf_registry.get_model(variant_id)
            if spec is None:
                specs = gguf_registry.get_model_by_engine(engine_id)
                spec = specs[0] if specs else gguf_registry.get_model("kokoro-82m")
            model_id = spec.id
        self._active_variant_id = spec.id
        self._active_spec = spec
        return self._client, model_id, Path("/tmp/fake.gguf"), spec

    def unload_active_model(self) -> Dict[str, Any]:
        self.unload_calls += 1
        if self._active_variant_id:
            self.unloaded_variants.append(self._active_variant_id)
        self._active_variant_id = ""
        self._active_spec = None
        return {"unloaded": []}


@pytest.fixture()
def harness():
    client = _FakeClient()
    manager = _FakeManager(client)
    return client, manager


def test_engine_kokoro_chunks_alignment_mixer_and_prepare_reload(
    harness, monkeypatch
) -> None:
    from abogen.application.engines import forced_alignment

    def fake_hints(words, language="en-US"):
        mapping = {
            "Hello": "həlˈoʊ",
            "world.": "wˈɜːld",
            "Second": "sˈɛkənd",
            "line": "lˈaɪn",
            "here.": "hˈɪɹ",
        }
        return [mapping.get(str(word), "") for word in words]

    monkeypatch.setattr(forced_alignment, "local_ipa_hints", fake_hints)
    client, manager = harness
    client.words_by_text = {
        "Hello world.": [
            {"word": "həlˈoʊ", "start_sample": 0, "end_sample": 6000},
            {"word": "wˈɜːld", "start_sample": 6000, "end_sample": 12000},
        ],
        "Second line here.": [
            {"word": "sˈɛkənd", "start_sample": 0, "end_sample": 4000},
            {"word": "lˈaɪn", "start_sample": 4000, "end_sample": 8000},
            {"word": "hˈɪɹ", "start_sample": 8000, "end_sample": 12000},
        ],
    }
    engine = AudioCppEngine("kokoro", manager=manager, language="en-US")
    session = engine.createSession()
    request = _request(
        "Hello world.\nSecond line here.",
        voice="af_heart(2)+af_bella(1)",
        params={
            "speed": 1.0,
            "language": "en-US",
            "split_pattern": "\n",
            "align_words": True,
        },
    )
    result = session.synthesize(request)
    assert [segment.graphemes for segment in result.segments] == [
        "Hello world.",
        "Second line here.",
    ]
    assert len(client.run_calls) == 2
    first_payload = client.run_calls[0][1]
    assert first_payload["text"] == "Hello world."
    assert first_payload["language"] == "en-us"
    assert first_payload["voice_id"] == "af_heart(0.666667)+af_bella(0.333333)"
    assert first_payload["options"]["speed"] == pytest.approx(1.0)
    # Kokoro alignment derives written-word timing from phoneme group
    # timestamps returned by return_timestamps. Top-level fields stay out of
    # options so audio.cpp does not report conflicting duplicate values.
    assert first_payload["options"]["return_timestamps"] is True
    assert "language" not in first_payload["options"]
    assert "voice_id" not in first_payload["options"]
    assert "seed" not in first_payload["options"]

    # Kokoro never loads the shared Qwen3 aligner.
    assert client.align_calls == []
    aligner_calls = [
        call for call in manager.prepare_calls if call.get("engine_id") == "qwen3_forced_aligner"
    ]
    assert aligner_calls == []

    first_tokens = result.segments[0].tokens
    assert [token.text for token in first_tokens] == ["Hello", "world."]
    assert first_tokens[0].start == pytest.approx(0.0)
    assert first_tokens[0].end == pytest.approx(0.25)
    assert first_tokens[1].start == pytest.approx(0.25)
    assert first_tokens[1].end == pytest.approx(0.5)
    assert first_tokens[0].whitespace == " "
    assert result.segments[1].tokens[1].text == "line"
    assert result.segments[1].tokens[1].start == pytest.approx(1 / 6, abs=1e-3)

    # TTS is prepared once per request (phased synthesis).
    tts_modes = [
        call.get("mode")
        for call in manager.prepare_calls
        if call.get("engine_id") == "kokoro"
    ]
    assert tts_modes == ["offline"]
    assert result.segments[0].sample_rate == 24000
    assert len(result.data) > 100
    session.dispose()
    engine.dispose()


def test_engine_kokoro_aligner_fallback_never_emits_phoneme_text() -> None:
    from abogen.tts_plugin.errors import ModelNotFoundError

    class _PhonemeWordsClient(_FakeClient):
        def run_task(
            self, model_id: str, request: Dict[str, Any], *, cancel_event: Any = None
        ) -> AudioCppTaskResult:
            del cancel_event
            self.run_calls.append((model_id, dict(request)))
            return AudioCppTaskResult(
                audio=_wav_bytes(self.rate, self.seconds),
                sample_rate=self.rate,
                text=str(request.get("text") or ""),
                words=[
                    {"word": "ᵻlˈɛktɹɑːn", "start_sample": 0, "end_sample": 4000},
                    {"word": "ɪz", "start_sample": 4000, "end_sample": 6000},
                    {"word": "ɹˈɛdi", "start_sample": 6000, "end_sample": 12000},
                ],
            )

    class _MissingAlignerManager(_FakeManager):
        def prepare_model(self, **kwargs: Any) -> Tuple[Any, str, Path, Any]:
            if kwargs.get("engine_id") == "qwen3_forced_aligner":
                raise ModelNotFoundError("aligner weights are not installed")
            return super().prepare_model(**kwargs)

    client = _PhonemeWordsClient()
    manager = _MissingAlignerManager(client)
    engine = AudioCppEngine("kokoro", manager=manager, language="en-US")
    session = engine.createSession()
    result = session.synthesize(
        _request(
            "Electron is ready.",
            params={
                "align_words": True,
                "return_timestamps": True,
                "language": "en-US",
            },
        )
    )
    tokens = result.segments[0].tokens
    assert [token.text for token in tokens] == ["Electron", "is", "ready."]
    assert "".join(token.text + token.whitespace for token in tokens) == "Electron is ready."
    assert all("ˈ" not in token.text and "ɪ" not in token.text for token in tokens)
    assert all(0.0 <= token.start <= token.end <= 0.5 for token in tokens)
    assert all(
        tokens[index].end <= tokens[index + 1].start + 1e-6
        for index in range(len(tokens) - 1)
    )
    assert result.segments[0].tokens
    assert not [
        call for call in manager.prepare_calls if call.get("engine_id") == "qwen3_forced_aligner"
    ]
    session.dispose()
    engine.dispose()


def test_engine_kokoro_alignment_without_server_words_uses_proportional_fallback() -> None:
    client = _FakeClient(words=[])
    manager = _FakeManager(client)
    engine = AudioCppEngine("kokoro", manager=manager, language="en-US")
    session = engine.createSession()
    result = session.synthesize(
        _request("Hello world.", params={"align_words": True, "language": "en-US"})
    )
    payload = client.run_calls[-1][1]
    assert payload["options"]["return_timestamps"] is True
    tokens = result.segments[0].tokens
    assert [token.text for token in tokens] == ["Hello", "world."]
    assert tokens[0].start == pytest.approx(0.0)
    assert tokens[-1].end == pytest.approx(0.5)
    assert tokens[0].end <= tokens[1].start
    assert not [
        call for call in manager.prepare_calls if call.get("engine_id") == "qwen3_forced_aligner"
    ]
    session.dispose()
    engine.dispose()


def _non_kokoro_request():
    return _request(
        "Hello.",
        voice="M1",
        params={"align_words": True, "language": "en"},
    )


def test_engine_non_kokoro_aligner_unloads_after_batch_success() -> None:
    client = _FakeClient()
    manager = _FakeManager(client)
    engine = AudioCppEngine("supertonic", variant_id="supertonic-3", manager=manager)
    session = engine.createSession()
    aligner_id = gguf_registry.aligner_model().id
    list(session.synthesizeBatch([_non_kokoro_request(), _non_kokoro_request()]))
    aligner_prepares = [
        call for call in manager.prepare_calls if call.get("engine_id") == "qwen3_forced_aligner"
    ]
    assert len(aligner_prepares) == 2
    assert manager.unloaded_variants.count(aligner_id) == 2
    assert manager._active_variant_id != aligner_id
    assert manager._active_spec is None or not getattr(manager._active_spec, "is_aligner", False)
    session.dispose()
    engine.dispose()


def test_engine_non_kokoro_aligner_unloads_on_alignment_error() -> None:
    class _FailingAlignClient(_FakeClient):
        def align(self, *args: Any, **kwargs: Any) -> Any:
            raise AudioCppServerError("alignment backend error")

    client = _FailingAlignClient()
    manager = _FakeManager(client)
    engine = AudioCppEngine("supertonic", variant_id="supertonic-3", manager=manager)
    session = engine.createSession()
    aligner_id = gguf_registry.aligner_model().id
    request = _non_kokoro_request()
    request.parameters.values["strict_alignment"] = True
    with pytest.raises(EngineError, match="alignment backend error"):
        session.synthesize(request)
    assert manager.unloaded_variants.count(aligner_id) == 1
    assert manager._active_variant_id != aligner_id
    session.dispose()
    engine.dispose()


def test_engine_non_kokoro_aligner_unloads_on_cancel() -> None:
    from abogen.application.engines.audiocpp_server import AudioCppRequestCancelled
    from abogen.tts_plugin.errors import CancelledError

    class _CancelledAlignClient(_FakeClient):
        def align(self, *args: Any, **kwargs: Any) -> Any:
            raise AudioCppRequestCancelled("cancelled during alignment")

    client = _CancelledAlignClient()
    manager = _FakeManager(client)
    engine = AudioCppEngine("supertonic", variant_id="supertonic-3", manager=manager)
    session = engine.createSession()
    aligner_id = gguf_registry.aligner_model().id
    with pytest.raises(CancelledError):
        session.synthesize(_non_kokoro_request())
    assert manager.unloaded_variants.count(aligner_id) == 1
    assert manager._active_variant_id != aligner_id
    session.dispose()
    engine.dispose()


def test_create_engine_from_config_accepts_positional_entry_point(harness) -> None:
    from types import SimpleNamespace

    _client, manager = harness
    config = SimpleNamespace(variant_id="kokoro-82m", model="", device="cpu", language="en-US")
    engine = engine_module.create_engine_from_config(
        "kokoro", None, None, config, manager=manager
    )
    assert engine.plugin_id == "kokoro"
    assert engine.variant_id == "kokoro-82m"
    engine.dispose()
    engine2 = engine_module.create_engine_from_config(
        "kokoro", None, None, None, manager=manager
    )
    assert engine2.plugin_id == "kokoro"
    engine2.dispose()


def test_engine_kokoro_validates_language_and_weights(harness) -> None:
    _client, manager = harness
    engine = AudioCppEngine("kokoro", manager=manager, language="en-US")
    session = engine.createSession()
    with pytest.raises(InvalidInputError, match="first voice"):
        session.synthesize(
            _request(
                "Hello",
                voice="jf_alpha(1)+af_heart(1)",
                params={"language": "en-US"},
            )
        )
    with pytest.raises(InvalidInputError, match="nonnegative"):
        session.synthesize(
            _request("Hello", voice="af_heart(-1)", params={"language": "en-US"})
        )
    with pytest.raises(InvalidInputError, match="positive"):
        session.synthesize(
            _request("Hello", voice="af_heart(0)", params={"language": "en-US"})
        )
    with pytest.raises(InvalidInputError, match="Unknown voice"):
        session.synthesize(
            _request("Hello", voice="not_a_voice(1)", params={"language": "en-US"})
        )
    session.dispose()
    engine.dispose()


def test_engine_rejects_negative_weight_in_formula_and_bad_language(harness) -> None:
    _client, manager = harness
    engine = AudioCppEngine("kokoro", manager=manager)
    session = engine.createSession()
    with pytest.raises(EngineError):
        session.synthesize(
            _request("Hello", voice="af_heart(1)+af_bella(-2)", params={"language": "en-US"})
        )
    # Language inferred from the first voice when omitted.
    client = _client
    result = session.synthesize(
        _request(
            "Hello",
            voice="jf_alpha(1)",
            params={"language": "", "speed": 1.0, "split_pattern": None},
        )
    )
    assert result.segments[0].graphemes == "Hello"
    assert client.run_calls[-1][1]["language"] == "ja"
    session.dispose()
    engine.dispose()


def test_engine_clone_transcript_requirement_and_payload(harness, tmp_path: Path) -> None:
    client, manager = harness
    wav = tmp_path / "reference.wav"
    wav.write_bytes(_wav_bytes(24000, 1.0))

    # Breeze TTS 2 strictly requires a reference transcript (no audio-only fallback).
    breeze = AudioCppEngine("breeze_tts_2", variant_id="breeze-tts-2-q8", manager=manager)
    breeze_session = breeze.createSession()
    with pytest.raises(InvalidInputError, match="exact transcript"):
        breeze_session.synthesize(
            _request(
                "Clone this.",
                voice="default",
                params={
                    "clone_audio_path": str(wav),
                    "clone_transcript": "",
                    "language": "en-US",
                },
            )
        )
    breeze_session.dispose()
    breeze.dispose()

    # Qwen3-TTS supports audio-only fallback via x_vector_only_mode when transcript is omitted.
    engine = AudioCppEngine("qwen3_tts", variant_id="qwen3-tts-1.7b-base", manager=manager)
    session = engine.createSession()
    session.synthesize(
        _request(
            "Clone this.",
            voice="default",
            params={
                "clone_audio_path": str(wav),
                "clone_transcript": "",
                "language": "en-US",
            },
        )
    )
    fallback_payload = client.run_calls[-1][1]
    assert fallback_payload["voice_ref"] == str(wav)
    assert fallback_payload["options"]["x_vector_only_mode"] is True

    session.synthesize(
        _request(
            "Clone this.",
            voice="default",
            params={
                "clone_audio_path": str(wav),
                "clone_transcript": "Hello there.",
                "language": "en-US",
            },
        )
    )
    payload = client.run_calls[-1][1]
    assert payload["voice_ref"] == str(wav)
    assert payload["reference_text"] == "Hello there."
    assert "x_vector_only_mode" not in (payload.get("options") or {})
    session.dispose()
    engine.dispose()


def test_engine_turbo_rejects_custom_cloning(harness, tmp_path: Path) -> None:
    _client, manager = harness
    wav = tmp_path / "reference.wav"
    wav.write_bytes(_wav_bytes(24000, 1.0))
    engine = AudioCppEngine(
        "chatterbox", variant_id="chatterbox-turbo", manager=manager
    )
    session = engine.createSession()
    with pytest.raises(InvalidInputError, match="does not support voice cloning"):
        session.synthesize(
            _request(
                "Hello.",
                voice="default",
                params={
                    "clone_audio_path": str(wav),
                    "clone_transcript": "Hello there.",
                    "language": "en-US",
                },
            )
        )
    session.dispose()
    engine.dispose()


def test_engine_design_and_emotion_payloads(harness) -> None:
    client, manager = harness
    # VoxCPM 2 voice design prepends the description in parentheses per chunk.
    vox = AudioCppEngine("voxcpm", variant_id="voxcpm-2-q8", manager=manager)
    vox_session = vox.createSession()
    vox_session.synthesize(
        _request(
            "Hello there.\nSecond part.",
            voice="design:__draft__",
            params={
                "instruct": "warm narrator",
                "language": "en-US",
                "split_pattern": "\n",
            },
        )
    )
    assert [call[1]["text"] for call in client.run_calls[-2:]] == [
        "(warm narrator)Hello there.",
        "(warm narrator)Second part.",
    ]
    vox_session.dispose()
    vox.dispose()

    # IndexTTS 2.5 uses options.emotion_text + options.use_emotion_text.
    index = AudioCppEngine("index_tts", variant_id="indextts-2.5", manager=manager)
    index_session = index.createSession()
    index_session.synthesize(
        _request("Sad line.", voice="default", params={"instruct": "sad", "language": "en-US"})
    )
    assert client.run_calls[-1][1]["options"]["emotion_text"] == "sad"
    assert client.run_calls[-1][1]["options"]["use_emotion_text"] is True
    index_session.dispose()
    index.dispose()

    # Qwen3 VoiceDesign uses instruct for its design description.
    qwen = AudioCppEngine(
        "qwen3_tts", variant_id="qwen3-tts-1.7b-voicedesign", manager=manager
    )
    qwen_session = qwen.createSession()
    qwen_session.synthesize(
        _request(
            "Calm line.",
            voice="design:__draft__",
            params={"instruct": "calm librarian", "language": "en-US"},
        )
    )
    assert client.run_calls[-1][1]["instruct"] == "calm librarian"
    qwen_session.dispose()
    qwen.dispose()

    # Maya1 embeds the description in its inline tag; normalize punctuation
    # and quotes so the model does not read the prompt aloud.
    maya = AudioCppEngine("maya1", variant_id="maya1_q8_0", manager=manager)
    maya_session = maya.createSession()
    maya_session.synthesize(
        _request(
            "Hello there.",
            voice="design:__draft__",
            params={"instruct": 'A "warm"\nvoice,', "language": "en-US"},
        )
    )
    maya_payload = client.run_calls[-1][1]
    assert maya_payload["instruct"] == "A 'warm' voice."
    assert "instruct" not in (maya_payload.get("options") or {})

    # Inline emotion tags stay untouched in the spoken text.
    maya_session.synthesize(
        _request(
            "Welcome back. <laugh> Today is going to be interesting.",
            voice="design:__draft__",
            params={"instruct": "Warm voice", "language": "en-US"},
        )
    )
    tagged_maya = client.run_calls[-1][1]
    assert tagged_maya["text"] == (
        "Welcome back. <laugh> Today is going to be interesting."
    )
    assert tagged_maya["instruct"] == "Warm voice."
    maya_session.dispose()
    maya.dispose()

    # Design templates select the real voice-design path on families whose
    # session defaults to cloning/plain TTS.
    for engine_id, variant_id in (
        ("firered_audio", "firered_audio_q8_0"),
        ("fireredtts3", "fireredtts3_instruct_q8_0"),
        ("ming3_tts", "ming_3_0_tts_0_5b_q8_0"),
    ):
        design_engine = AudioCppEngine(engine_id, variant_id=variant_id, manager=manager)
        design_session = design_engine.createSession()
        design_session.synthesize(
            _request(
                "Hello there.",
                voice="design:__draft__",
                params={"instruct": "Warm\n narrator", "language": "en-US"},
            )
        )
        design_payload = client.run_calls[-1][1]
        assert design_payload["options"]["template_name"] == "voice_design"
        assert design_payload["instruct"] == "Warm narrator"
        design_session.dispose()
        design_engine.dispose()

    # OmniVoice supports non-verbal tags directly in the text and validates
    # its attribute-token design prompt.
    omni = AudioCppEngine("omnivoice", variant_id="omnivoice-0.6b", manager=manager)
    omni_session = omni.createSession()
    omni_session.synthesize(
        _request(
            "[laughter] That was a great story.",
            voice="design:__draft__",
            params={
                "instruct": "female, young adult, moderate pitch, british accent",
                "language": "en-US",
            },
        )
    )
    omni_payload = client.run_calls[-1][1]
    assert omni_payload["text"] == "[laughter] That was a great story."
    assert omni_payload["instruct"] == (
        "female, young adult, moderate pitch, british accent"
    )
    omni_session.dispose()
    omni.dispose()

    # VoxCPM2 descriptions with parentheses/newlines cannot break out of the
    # leading style tag and leak into the spoken text.
    vox_breakout = AudioCppEngine("voxcpm", variant_id="voxcpm-2-q8", manager=manager)
    vox_breakout_session = vox_breakout.createSession()
    vox_breakout_session.synthesize(
        _request(
            "Hello there.",
            voice="design:__draft__",
            params={"instruct": "A warm (gentle)\nvoice)", "language": "en-US"},
        )
    )
    assert client.run_calls[-1][1]["text"] == "(A warm gentle voice)Hello there."
    vox_breakout_session.dispose()
    vox_breakout.dispose()


def test_engine_streaming_and_offline_fallback(harness) -> None:
    client, manager = harness
    client.stream_words = [
        {"word": "həlˈoʊ", "start_sample": 0, "end_sample": 12000}
    ]
    engine = AudioCppEngine("kokoro", manager=manager)
    session = engine.createSession()
    req = _request(
        "Hello.",
        params={"stream": True, "align_words": True, "language": "en-US"},
    )
    result = session.synthesize(req)
    assert len(client.stream_calls) == 1
    assert client.stream_calls[0][1]["options"]["return_timestamps"] is True
    assert result.segments[0].graphemes == "Hello."
    tokens = result.segments[0].tokens
    assert [token.text for token in tokens] == ["Hello."]
    assert tokens[0].start == pytest.approx(0.0)
    assert tokens[0].end == pytest.approx(0.5)
    assert not [
        call for call in manager.prepare_calls if call.get("engine_id") == "qwen3_forced_aligner"
    ]
    session.dispose()
    engine.dispose()

    # A failing stream retries offline through prepare_model(mode="offline").
    client2 = _FakeClient(stream_fail=True)
    manager2 = _FakeManager(client2)
    engine2 = AudioCppEngine("kokoro", manager=manager2)
    session2 = engine2.createSession()
    result2 = session2.synthesize(
        _request("Fallback.", params={"stream": True, "language": "en-US"})
    )
    assert result2.segments[0].graphemes == "Fallback."
    assert len(client2.run_calls) == 1
    assert any(call.get("mode") == "offline" for call in manager2.prepare_calls)
    session2.dispose()
    engine2.dispose()


def test_engine_speed_native_vs_tempo_fallback(harness, monkeypatch) -> None:
    client, manager = harness
    tempo_calls: List[Tuple[float, int]] = []

    def fake_tempo(samples: Any, tempo: float, rate: int) -> Any:
        tempo_calls.append((tempo, rate))
        return samples

    monkeypatch.setattr(engine_module, "apply_tempo", fake_tempo)
    # Supertonic supports native speed 0.7-2.0, so 1.5 is sent in options only.
    supertonic = AudioCppEngine(
        "supertonic", variant_id="supertonic-3", manager=manager
    )
    session = supertonic.createSession()
    session.synthesize(
        _request("Hi.", voice="M1", params={"speed": 1.5, "language": "en"})
    )
    assert client.run_calls[-1][1]["options"]["speed"] == pytest.approx(1.5)
    assert tempo_calls == []
    session.dispose()
    supertonic.dispose()

    # Pocket TTS has no native speed option; the residual tempo is applied.
    pocket = AudioCppEngine(
        "pocket_tts", variant_id="pocket-tts-b6369a24", manager=manager
    )
    pocket_session = pocket.createSession()
    pocket_session.synthesize(
        _request("Hi.", voice="alba", params={"speed": 1.5, "language": "en"})
    )
    assert "speed" not in client.run_calls[-1][1].get("options", {})
    assert tempo_calls and tempo_calls[0][0] == pytest.approx(1.5)
    pocket_session.dispose()
    pocket.dispose()


def test_engine_and_session_dispose_lifecycle(harness) -> None:
    _client, manager = harness
    engine = AudioCppEngine("kokoro", manager=manager)
    session = engine.createSession()
    session.dispose()
    session.dispose()
    with pytest.raises(EngineError):
        session.synthesize(_request("Hello"))
    # Disposing an active engine unloads its model.
    manager._active_variant_id = "kokoro-82m"
    engine.dispose()
    engine.dispose()
    with pytest.raises(EngineError):
        engine.createSession()
    assert manager.unload_calls >= 1


def test_batch_synthesis_yields_segments_in_order(harness) -> None:
    client, manager = harness
    engine = AudioCppEngine("kokoro", manager=manager)
    session = engine.createSession()
    requests = [
        _request("One.", params={"split_pattern": None, "language": "en-US"}),
        _request("Two.\nThree.", params={"split_pattern": "\n", "language": "en-US"}),
    ]
    yielded = list(session.synthesizeBatch(requests))
    assert [(index, seg.graphemes) for index, seg in yielded] == [
        (0, "One."),
        (1, "Two."),
        (1, "Three."),
    ]
    assert len(client.run_calls) == 3
    session.dispose()
    engine.dispose()


def test_chotu_tts_omits_seed_and_unsupported_language_and_forces_cpu(
    tmp_path: Path, harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines.audiocpp_manager import AudioCppEngineManager
    from abogen.domain.audiocpp_specs import family_rule_for

    client, manager = harness
    engine = AudioCppEngine(
        "chotu_tts", variant_id="chotu_tts_v0_3_f32", manager=manager
    )
    session = engine.createSession()
    session.synthesize(
        _request(
            "Hello from Chotu.",
            voice="af_heart",
            params={"language": "fr-FR", "seed": 42, "split_pattern": None},
        )
    )
    payload = client.run_calls[-1][1]
    assert "seed" not in payload
    assert "language" not in payload
    assert payload["voice_id"] == "af_heart"
    assert family_rule_for("chotu_tts").espeak_mode == "env"
    session.dispose()
    engine.dispose()

    # AudioCppEngineManager must force CPU backend when loading a cpu_only model.
    fake_model = tmp_path / "chotu-tts-v0.3-f32.gguf"
    fake_model.write_bytes(b"gguf")
    loaded: Dict[str, Any] = {}

    class _FakeServer:
        active_model_id = ""
        is_running = True

        def load_model(self, model_id, path, family, **kwargs):
            loaded["model_id"] = model_id
            loaded["family"] = family
            loaded["forced_backend"] = real_manager._forced_backend
            self.active_model_id = model_id

        def unload_all_models(self):
            return {"unloaded": []}

        def touch_activity(self):
            pass

    real_manager = AudioCppEngineManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
    )
    monkeypatch.setattr(real_manager, "supported_families", lambda refresh=False: {"chotu_tts"})
    monkeypatch.setattr(real_manager, "ensure_server", lambda: _FakeServer())
    monkeypatch.setattr(real_manager, "espeak_status", lambda refresh=False: type(
        "E", (), {"available": True, "library_path": "", "data_path": "", "reason": "", "setup_instructions": ""}
    )())
    real_manager.prepare_model(
        variant_id="chotu_tts_v0_3_f32",
        engine_id="chotu_tts",
        path=fake_model,
        device="cuda",
    )
    assert real_manager._forced_backend == "cpu"
    assert loaded["forced_backend"] == "cpu"


def test_irodori_tts_v5_routes_clone_direction_to_style_instruct_and_filters_language(
    tmp_path: Path, harness
) -> None:
    client, manager = harness
    ref = tmp_path / "ref.wav"
    ref.write_bytes(_wav_bytes(24000, 1.5))

    engine = AudioCppEngine(
        "irodori_tts_v5", variant_id="irodori_tts_v5_small_q8_0", manager=manager
    )
    session = engine.createSession()
    # Cloning with direction must send style_instruct and omit instruct.
    session.synthesize(
        SynthesisRequest(
            text="こんにちは。",
            voice=VoiceSelection(source="clone", key="clone:sample"),
            parameters=ParameterValues(
                values={
                    "language": "en-US",
                    "clone_audio_path": str(ref),
                    "instruct": "ゆっくり、落ち着いた口調で。",
                    "split_pattern": None,
                }
            ),
            format=AudioFormat(mime="audio/wav", extension="wav"),
        )
    )
    clone_payload = client.run_calls[-1][1]
    assert "language" not in clone_payload
    assert "instruct" not in clone_payload
    assert "instruct" not in clone_payload.get("options", {})
    assert clone_payload["options"]["style_instruct"] == "ゆっくり、落ち着いた口調で。"

    # Voice design (no reference clip) sends instruct at top level and ja language.
    session.synthesize(
        SynthesisRequest(
            text="本日はお越しいただきありがとうございます。",
            voice=VoiceSelection(source="design", key="design:__draft__"),
            parameters=ParameterValues(
                values={
                    "language": "ja",
                    "instruct": "落ち着いた大人の男性。",
                    "split_pattern": None,
                }
            ),
            format=AudioFormat(mime="audio/wav", extension="wav"),
        )
    )
    design_payload = client.run_calls[-1][1]
    assert design_payload["language"] == "ja"
    assert design_payload["instruct"] == "落ち着いた大人の男性。"
    session.dispose()
    engine.dispose()


def test_server_v099_http_408_and_400_error_classification(tmp_path: Path) -> None:
    from abogen.application.engines.audiocpp_server import (
        AudioCppModelLoadError,
        AudioCppRequestTimeout,
        AudioCppServerClient,
        AudioCppUnsupportedModelError,
    )

    class _Resp:
        def __init__(self, status_code: int, payload: Dict[str, Any]) -> None:
            import json as _json

            self.status_code = status_code
            self._payload = payload
            self.content = _json.dumps(payload).encode("utf-8")
            self.headers = {"content-type": "application/json"}

        def json(self) -> Dict[str, Any]:
            return self._payload

    class _Http:
        def __init__(self, status_code: int, payload: Dict[str, Any]) -> None:
            self._status = status_code
            self._payload = payload

        def get(self, url: str, **kwargs: Any) -> _Resp:
            return _Resp(200, {"status": "ok", "version": "0.9.9"})

        def post(self, url: str, **kwargs: Any) -> _Resp:
            return _Resp(self._status, self._payload)

    # HTTP 408 -> AudioCppRequestTimeout
    client_408 = AudioCppServerClient(
        models_dir=tmp_path / "models",
        base_url="http://127.0.0.1:9999",
        http_client_factory=lambda: _Http(408, {"error": {"message": "Request timed out"}}),
    )
    client_408.start()
    with pytest.raises(AudioCppRequestTimeout):
        client_408.run_task("kokoro-82m", {"text": "hi"})

    # HTTP 400 unknown session option on /v1/models/load -> AudioCppModelLoadError (not UnsupportedModel)
    client_opt = AudioCppServerClient(
        models_dir=tmp_path / "models",
        base_url="http://127.0.0.1:9999",
        http_client_factory=lambda: _Http(
            400, {"error": {"message": "unknown session option: foo.bar"}}
        ),
    )
    client_opt.start()
    with pytest.raises(AudioCppModelLoadError) as exc_info:
        client_opt.load_model("test-id", tmp_path / "m.gguf", "kokoro_tts")
    assert not isinstance(exc_info.value, AudioCppUnsupportedModelError)

    # HTTP 400 unknown family on /v1/models/load -> AudioCppUnsupportedModelError
    client_fam = AudioCppServerClient(
        models_dir=tmp_path / "models",
        base_url="http://127.0.0.1:9999",
        http_client_factory=lambda: _Http(
            400, {"error": {"message": "unknown family: bogus_tts"}}
        ),
    )
    client_fam.start()
    with pytest.raises(AudioCppUnsupportedModelError):
        client_fam.load_model("test-id", tmp_path / "m.gguf", "bogus_tts")


def test_session_maps_http_400_task_error_to_invalid_input(harness) -> None:
    client, manager = harness

    def fail_400(model_id, request, *, cancel_event=None):
        raise AudioCppServerError("invalid option value", status_code=400)

    client.run_task = fail_400
    engine = AudioCppEngine("kokoro", manager=manager)
    session = engine.createSession()
    with pytest.raises(InvalidInputError, match="audio.cpp rejected the request"):
        session.synthesize(_request("Hello.", params={"split_pattern": None}))
    session.dispose()
    engine.dispose()
