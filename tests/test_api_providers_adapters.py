"""Mocked-HTTP tests for every non-OpenAI API adapter (no paid APIs are called).

Covers, per adapter: success request shape, auth errors, rate-limit
retries with backoff, timeouts, malformed responses, cancellation, and
per-provider chunk limits.
"""

from __future__ import annotations

import base64
import io
from typing import Any, Dict, List, Optional

import httpx
import numpy as np
import pytest
import soundfile as sf

import abogen.tts_plugin.api_providers as api_providers
from abogen.tts_plugin.api_providers import (
    ApiProviderConfig,
    ElevenLabsAdapter,
    GoogleCloudAdapter,
    test_api_provider as run_provider_test,
)
from abogen.tts_plugin.api_providers import ApiProviderEngine
from abogen.tts_plugin.errors import EngineError
from abogen.tts_plugin.types import AudioFormat, ParameterValues, SynthesisRequest, VoiceSelection


def _make_wav_bytes(sample_rate: int = 24000, seconds: float = 0.2) -> bytes:
    frames = max(1, int(sample_rate * seconds))
    t = np.linspace(0.0, seconds, frames, endpoint=False, dtype=np.float32)
    wave = 0.2 * np.sin(2.0 * np.pi * 440.0 * t).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, wave, sample_rate, format="WAV")
    return buf.getvalue()


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        *,
        content: bytes = b"",
        json_payload: Optional[Dict[str, Any]] = None,
        text: str = "",
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.status_code = status_code
        self.content = content
        self._json = json_payload
        self.text = text
        self.headers = headers or {}
        self.reason_phrase = "OK"

    def json(self) -> Dict[str, Any]:
        if self._json is None:
            raise ValueError("no json")
        return self._json


def _install_sleep_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_providers.time, "sleep", lambda _seconds: None)


def _synthesize(cfg: ApiProviderConfig, text: str = "Hello from the adapter test.", **params: Any):
    engine = ApiProviderEngine(cfg)
    session = engine.createSession()
    try:
        return session.synthesize(
            SynthesisRequest(
                text=text,
                voice=VoiceSelection(source="builtin", key=cfg.default_voice),
                parameters=ParameterValues(values=params),
                format=AudioFormat(mime="audio/pcm", extension="pcm"),
            )
        )
    finally:
        session.dispose()
        engine.dispose()


class TestElevenLabsAdapter:
    def _cfg(self) -> ApiProviderConfig:
        return ApiProviderConfig(
            id="elevenlabs",
            name="ElevenLabs",
            base_url="https://api.elevenlabs.io",
            api_key="sk-el-test",
            kind="elevenlabs",
            adapter="elevenlabs",
            default_model="eleven_multilingual_v2",
            default_voice="voice123",
            max_chars=4500,
        )

    def test_success_shape(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: List[Dict[str, Any]] = []

        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            calls.append({"url": url, "headers": headers or {}, "json": json or {}})
            return _FakeResponse(200, content=_make_wav_bytes())

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        result = _synthesize(self._cfg(), speed=1.25)
        assert len(result.segments) == 1
        call = calls[0]
        assert "/v1/text-to-speech/voice123?output_format=wav_24000" in call["url"]
        assert call["headers"]["xi-api-key"] == "sk-el-test"
        assert call["json"]["model_id"] == "eleven_multilingual_v2"
        # ElevenLabs natively supports 0.7-1.2; the rest of the global
        # speed is applied as a tempo change after synthesis.
        assert call["json"]["voice_settings"]["speed"] == 1.2

    def test_auth_error_is_specific_and_not_retried(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: List[Any] = []

        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            calls.append(url)
            return _FakeResponse(401, text='{"detail": "bad key"}')

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        with pytest.raises(EngineError, match="authentication failed"):
            _synthesize(self._cfg())
        assert len(calls) == 1

    def test_rate_limit_retries_then_succeeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_sleep_noop(monkeypatch)
        attempts = {"n": 0}

        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            attempts["n"] += 1
            if attempts["n"] < 3:
                return _FakeResponse(429, text="slow down", headers={"Retry-After": "0"})
            return _FakeResponse(200, content=_make_wav_bytes())

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        result = _synthesize(self._cfg())
        assert attempts["n"] == 3
        assert len(result.segments) == 1

    def test_timeout_retries_are_bounded(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_sleep_noop(monkeypatch)
        attempts = {"n": 0}

        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            attempts["n"] += 1
            raise httpx.ConnectTimeout("timed out")

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        with pytest.raises(EngineError, match="API request failed"):
            _synthesize(self._cfg())
        assert attempts["n"] == 4  # initial attempt + 3 retries

    def test_model_chunk_caps(self) -> None:
        adapter = ElevenLabsAdapter()
        cfg = self._cfg()
        assert adapter.chunk_limit(cfg, "eleven_v3") == 4500
        assert adapter.chunk_limit(cfg, "eleven_multilingual_v2") == 4500
        long_text = "Sentence one. " * 600
        chunks = adapter.chunk_text(cfg, long_text, None, model_id="eleven_v3")
        assert all(len(c) <= 4500 for c in chunks)
        assert len(chunks) >= 2

    def test_discover_voices_and_models(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _fake_get(self, url, headers=None, **kwargs):  # noqa: ANN001
            if "/v2/voices" in str(url):
                return _FakeResponse(
                    200,
                    json_payload={
                        "voices": [
                            {"voice_id": "v1", "name": "One"},
                            {"voice_id": "v2", "name": "Two"},
                        ]
                    },
                )
            if "/v1/models" in str(url):
                return _FakeResponse(
                    200,
                    json_payload={
                        "models": [
                            {"model_id": "eleven_multilingual_v2", "can_do_text_to_speech": True},
                            {"model_id": "scribe_v3", "can_do_text_to_speech": False},
                        ]
                    },
                )
            return _FakeResponse(404, text="nope")

        monkeypatch.setattr(httpx.Client, "get", _fake_get)
        res = run_provider_test(
            "https://api.elevenlabs.io", "sk-el-test", adapter_id="elevenlabs"
        )
        assert res["ok"] is True
        assert res["voices"] == ["v1", "v2"]
        assert [m["id"] for m in res["models"]] == ["eleven_multilingual_v2"]

    def test_discover_auth_error_message(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _fake_get(self, url, headers=None, **kwargs):  # noqa: ANN001
            return _FakeResponse(401, text='{"detail": "invalid api key"}')

        monkeypatch.setattr(httpx.Client, "get", _fake_get)
        res = run_provider_test(
            "https://api.elevenlabs.io", "sk-wrong", adapter_id="elevenlabs", provider_name="ElevenLabs"
        )
        assert res["ok"] is False
        assert "authentication failed" in res["message"]

    def test_discover_unreachable_message(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _fake_get(self, url, headers=None, **kwargs):  # noqa: ANN001
            raise httpx.ConnectError("refused")

        monkeypatch.setattr(httpx.Client, "get", _fake_get)
        res = run_provider_test(
            "https://api.elevenlabs.io", "sk-x", adapter_id="elevenlabs", provider_name="ElevenLabs"
        )
        assert res["ok"] is False
        assert "unreachable" in res["message"]


class TestAzureSpeechAdapter:
    def _cfg(self) -> ApiProviderConfig:
        return ApiProviderConfig(
            id="azure_speech",
            name="Azure Speech",
            base_url="https://eastus.tts.speech.microsoft.com",
            api_key="azure-key",
            kind="azure-speech",
            adapter="azure-speech",
            default_model="azure-speech",
            default_voice="en-US-JennyNeural",
            max_chars=1500,
        )

    def test_success_ssml_shape(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: List[Dict[str, Any]] = []

        def _fake_post(self, url, headers=None, json=None, content=None, **kwargs):  # noqa: ANN001
            calls.append({"url": url, "headers": headers or {}, "content": content or b""})
            return _FakeResponse(200, content=_make_wav_bytes())

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        result = _synthesize(self._cfg(), text="Fish & chips <tasty>.", speed=1.2)
        assert len(result.segments) == 1
        call = calls[0]
        assert call["url"].endswith("/cognitiveservices/v1")
        assert call["headers"]["Ocp-Apim-Subscription-Key"] == "azure-key"
        assert call["headers"]["X-Microsoft-OutputFormat"] == "riff-24khz-16bit-mono-pcm"
        ssml = call["content"].decode("utf-8")
        assert 'xml:lang="en-US"' in ssml
        assert 'name="en-US-JennyNeural"' in ssml
        assert "&amp;" in ssml and "&lt;tasty&gt;" in ssml
        assert '<prosody rate="1.20">' in ssml


class TestGoogleCloudAdapter:
    def _cfg(self) -> ApiProviderConfig:
        return ApiProviderConfig(
            id="google_cloud",
            name="Google Cloud",
            base_url="https://texttospeech.googleapis.com",
            api_key="google-key",
            kind="google-cloud",
            adapter="google-cloud",
            default_model="google-cloud-tts",
            default_voice="en-US-Neural2-C",
            max_chars=4500,
        )

    def test_success_shape_and_language_inference(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: List[Dict[str, Any]] = []

        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            calls.append({"url": url, "headers": headers or {}, "json": json or {}})
            return _FakeResponse(
                200,
                json_payload={
                    "audioContent": base64.b64encode(_make_wav_bytes()).decode("ascii")
                },
            )

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        result = _synthesize(self._cfg(), speed=1.1)
        assert len(result.segments) == 1
        call = calls[0]
        assert call["url"].endswith("/v1/text:synthesize")
        assert call["headers"]["x-goog-api-key"] == "google-key"
        assert call["json"]["voice"] == {"languageCode": "en-US", "name": "en-US-Neural2-C"}
        assert call["json"]["audioConfig"]["audioEncoding"] == "LINEAR_16"

    def test_malformed_response_is_an_engine_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            return _FakeResponse(200, json_payload={"unexpected": True})

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        with pytest.raises(EngineError, match="malformed response"):
            _synthesize(self._cfg())

    def test_api_key_error_reads_as_authentication(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _fake_get(self, url, headers=None, **kwargs):  # noqa: ANN001
            return _FakeResponse(400, text='{"error": {"message": "API key not valid. secret-token-12345"}}')

        monkeypatch.setattr(httpx.Client, "get", _fake_get)
        res = run_provider_test(
            "https://texttospeech.googleapis.com",
            "secret-token-12345",
            adapter_id="google-cloud",
            provider_name="Google Cloud",
        )
        assert res["ok"] is False
        assert "authentication failed" in res["message"]
        assert "secret-token-12345" not in res["message"], "the key must never echo back"

    def test_byte_chunking_respects_utf8_limit(self) -> None:
        adapter = GoogleCloudAdapter()
        cfg = self._cfg()
        text = "café résumé naïve. " * 400  # multibyte characters throughout
        chunks = adapter.chunk_text(cfg, text, None)
        assert len(chunks) >= 3
        assert all(len(c.encode("utf-8")) <= 4500 for c in chunks)


class TestGoogleAiStudioAdapter:
    def _cfg(self) -> ApiProviderConfig:
        return ApiProviderConfig(
            id="google_ai_studio",
            name="Google AI Studio",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            api_key="gemini-test-key",
            kind="google-ai-studio",
            adapter="google-ai-studio",
            preset="google_ai_studio",
            default_model="gemini-3.8-flash-tts",
            default_voice="Kore",
            max_chars=4000,
        )

    def test_raw_pcm_response_is_wrapped_and_decoded(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Gemini sometimes returns headerless PCM (audio/l16) despite a WAV
        # request; the adapter must normalize it instead of failing decode.
        raw_pcm = _make_wav_bytes()[44:]  # strip the RIFF header from a WAV
        assert not raw_pcm.startswith(b"RIFF")

        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            return _FakeResponse(
                200,
                json_payload={
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [
                                {
                                    "type": "audio",
                                    "mimeType": "audio/l16",
                                    "data": base64.b64encode(raw_pcm).decode("ascii"),
                                }
                            ],
                        }
                    ]
                },
            )

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        # The older preview model is the one that rejects audio/wav and
        # returns raw PCM; synthesizing through it must still decode.
        result = _synthesize(self._cfg(), model="gemini-3.1-flash-tts-preview")
        assert len(result.segments) == 1
        expected = int(round(0.2 * 24000))
        actual = len(result.segments[0].audio) // 4
        assert abs(actual - expected) <= 2

    def test_success_shape_and_wav_decode(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: List[Dict[str, Any]] = []

        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            calls.append({"url": url, "headers": headers or {}, "json": json or {}})
            return _FakeResponse(
                200,
                json_payload={
                    "steps": [
                        {"type": "model_output", "content": [{"type": "text", "text": "hi"}]},
                        {
                            "type": "model_output",
                            "content": [
                                {
                                    "type": "audio",
                                    "data": base64.b64encode(_make_wav_bytes()).decode("ascii"),
                                }
                            ],
                        },
                    ]
                },
            )

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        cfg = self._cfg()
        result = _synthesize(cfg, speed=1.3)  # speed is ignored by Gemini TTS
        assert len(result.segments) == 1
        call = calls[0]
        assert call["url"] == "https://generativelanguage.googleapis.com/v1beta/interactions"
        assert call["headers"]["x-goog-api-key"] == "gemini-test-key"
        assert call["json"]["model"] == "gemini-3.8-flash-tts"
        assert call["json"]["input"][0]["content"][0]["text"] == "Hello from the adapter test."
        assert call["json"]["generation_config"]["speech_config"] == [{"voice": "Kore"}]
        assert call["json"]["response_format"] == {"type": "audio"}
        assert "speed" not in str(call["json"]).lower()

    def test_malformed_response_without_audio_step(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            return _FakeResponse(200, json_payload={"steps": [{"type": "model_output", "content": []}]})

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        with pytest.raises(EngineError, match="malformed response"):
            _synthesize(self._cfg())

    def test_rate_limit_retries_then_succeeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_sleep_noop(monkeypatch)
        attempts = {"n": 0}

        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            attempts["n"] += 1
            if attempts["n"] == 1:
                return _FakeResponse(429, text="slow down")
            return _FakeResponse(
                200,
                json_payload={
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [
                                {
                                    "type": "audio",
                                    "data": base64.b64encode(_make_wav_bytes()).decode("ascii"),
                                }
                            ],
                        }
                    ]
                },
            )

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        result = _synthesize(self._cfg())
        assert attempts["n"] == 2
        assert len(result.segments) == 1

    def test_discover_voices_and_tts_models(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _fake_get(self, url, headers=None, **kwargs):  # noqa: ANN001
            if "/v1beta/voices" in str(url):
                return _FakeResponse(
                    200,
                    json_payload={
                        "voices": [
                            {"id": "Kore", "display_name": "Kore"},
                            {"id": "voices/Puck", "display_name": "Puck"},
                            {"id": "voice_custom123", "display_name": "Mine"},
                        ]
                    },
                )
            if "/v1beta/models" in str(url):
                return _FakeResponse(
                    200,
                    json_payload={
                        "models": [
                            {"name": "models/gemini-3.8-flash-tts"},
                            {"name": "models/gemini-2.5-flash"},
                        ]
                    },
                )
            return _FakeResponse(404, text="nope")

        monkeypatch.setattr(httpx.Client, "get", _fake_get)
        res = run_provider_test(
            "https://generativelanguage.googleapis.com/v1beta",
            "gemini-test-key",
            adapter_id="google-ai-studio",
            preset="google_ai_studio",
            provider_name="Google AI Studio",
        )
        assert res["ok"] is True
        assert res["voices"] == ["Kore", "Puck", "voice_custom123"]
        assert [m["id"] for m in res["models"]] == ["gemini-3.8-flash-tts"]


class TestCartesiaAdapter:
    def _cfg(self) -> ApiProviderConfig:
        return ApiProviderConfig(
            id="cartesia",
            name="Cartesia",
            base_url="https://api.cartesia.ai",
            api_key="sk_car_test",
            kind="cartesia",
            adapter="cartesia",
            default_model="sonic-3.6",
            default_voice="voice-1",
            max_chars=4000,
        )

    def test_success_shape(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: List[Dict[str, Any]] = []

        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            calls.append({"url": url, "headers": headers or {}, "json": json or {}})
            return _FakeResponse(200, content=_make_wav_bytes())

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        _synthesize(self._cfg(), speed=2.0)  # clamped to Cartesia's 1.5 max
        call = calls[0]
        assert call["url"].endswith("/tts/bytes")
        assert call["headers"]["Authorization"] == "Bearer sk_car_test"
        assert call["headers"]["Cartesia-Version"] == "2026-08-14"
        assert call["json"]["model_id"] == "sonic-3.6"
        assert call["json"]["voice"] == {"id": "voice-1"}
        assert call["json"]["generation_config"]["speed"] == 1.5
        assert call["json"]["output_format"]["container"] == "wav"


class TestDeepgramAdapter:
    def _cfg(self) -> ApiProviderConfig:
        return ApiProviderConfig(
            id="deepgram",
            name="Deepgram",
            base_url="https://api.deepgram.com",
            api_key="dg-key",
            kind="deepgram",
            adapter="deepgram",
            default_model="aura-2",
            default_voice="aura-2-thalia-en",
            max_chars=1800,
        )

    def test_success_shape(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: List[Dict[str, Any]] = []

        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            calls.append({"url": url, "headers": headers or {}, "json": json or {}})
            return _FakeResponse(200, content=_make_wav_bytes())

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        _synthesize(self._cfg())
        call = calls[0]
        assert "model=aura-2-thalia-en" in call["url"]
        assert "encoding=linear16" in call["url"]
        assert call["headers"]["Authorization"] == "Token dg-key"
        assert call["json"] == {"text": "Hello from the adapter test."}

    def test_discover_uses_preset_voice_not_placeholder(self, monkeypatch: pytest.MonkeyPatch) -> None:
        urls: List[str] = []

        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            urls.append(str(url))
            return _FakeResponse(200, content=_make_wav_bytes())

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        res = run_provider_test(
            "https://api.deepgram.com",
            "dg-key",
            adapter_id="deepgram",
            preset="deepgram",
            provider_name="Deepgram Aura",
        )
        assert res["ok"] is True
        assert "model=aura-2-thalia-en" in urls[0]
        assert "aura-2-thalia-en" in res["voices"]

    def test_chunk_limit_is_2000_char_ceiling(self) -> None:
        cfg = self._cfg()
        adapter = api_providers.get_adapter(cfg)
        chunks = adapter.chunk_text(cfg, "Word. " * 1000, None)
        assert all(len(c) <= 1800 for c in chunks)
        assert len(chunks) >= 4


class TestSharedAdapterBehavior:
    def test_cancellation_stops_between_chunks(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_sleep_noop(monkeypatch)
        posts = {"n": 0}

        def _fake_post(self, url, headers=None, json=None, **kwargs):  # noqa: ANN001
            posts["n"] += 1
            return _FakeResponse(200, content=_make_wav_bytes())

        monkeypatch.setattr(httpx.Client, "post", _fake_post)
        cfg = ApiProviderConfig(
            id="openai_test",
            name="OpenAI Test",
            base_url="https://api.openai.com/v1",
            api_key="sk-test",
            default_model="gpt-4o-mini-tts",
            default_voice="nova",
            max_chars=60,
        )
        state = {"cancel": False}

        def _is_cancelled() -> bool:
            # Cancel after the first chunk completes.
            if posts["n"] >= 1:
                state["cancel"] = True
            return state["cancel"]

        with pytest.raises(EngineError, match="cancelled"):
            _synthesize(
                cfg,
                text=("One sentence here. " * 20),
                is_cancelled=_is_cancelled,
            )
        assert posts["n"] == 1

    def test_groq_preset_chunk_limit_via_config(self) -> None:
        cfg = ApiProviderConfig(
            id="groq",
            name="Groq",
            base_url="https://api.groq.com/openai/v1",
            api_key="gsk_test",
            preset="groq",
            default_model="canopylabs/orpheus-v1-english",
            default_voice="troy",
            max_chars=180,
        )
        adapter = api_providers.get_adapter(cfg)
        assert adapter.id == "openai-compatible"
        chunks = adapter.chunk_text(cfg, "Hello world. " * 60, None)
        assert all(len(c) <= 180 for c in chunks)
        assert len(chunks) >= 4

    def test_preset_filters_discovered_models_to_tts_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _fake_get(self, url, headers=None, **kwargs):  # noqa: ANN001
            if str(url).endswith("/models"):
                return _FakeResponse(
                    200,
                    json_payload={
                        "data": [
                            {"id": "gpt-4o-mini-tts"},
                            {"id": "gpt-4o"},
                            {"id": "tts-1"},
                        ]
                    },
                )
            return _FakeResponse(404, text="no voices endpoint here")

        monkeypatch.setattr(httpx.Client, "get", _fake_get)
        res = run_provider_test(
            "https://api.openai.com/v1",
            "sk-test",
            adapter_id="openai-compatible",
            preset="openai",
            provider_name="OpenAI",
        )
        assert res["ok"] is True
        assert [m["id"] for m in res["models"]] == ["gpt-4o-mini-tts", "tts-1"]

    def test_every_preset_env_hint_is_documented_in_env_example(self) -> None:
        from pathlib import Path

        example = Path(__file__).resolve().parent.parent.joinpath(".env.example").read_text(
            encoding="utf-8"
        )
        for preset in api_providers.API_PROVIDER_PRESETS.values():
            env_hint = str(preset.get("env_hint") or "").strip()
            if env_hint:
                assert f"#${env_hint}=" in example or f"#${env_hint} =" in example or env_hint in example, (
                    f"{env_hint} ({preset.get('id')}) must be documented in .env.example"
                )
                assert f"#{env_hint}=" in example, f"{env_hint} must appear as a commented example entry"

    def test_stored_env_reference_still_resolves_and_masks(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ELEVENLABS_API_KEY", "sk-el-real-secret")
        assert api_providers.resolve_secret_value("{env:ELEVENLABS_API_KEY}") == "sk-el-real-secret"
        assert api_providers.resolve_secret_value("$ELEVENLABS_API_KEY") == "sk-el-real-secret"
        assert api_providers.mask_secret("{env:ELEVENLABS_API_KEY}") == "{env:ELEVENLABS_API_KEY}"
        cfg = api_providers.ApiProviderConfig.from_dict(
            "elevenlabs",
            {
                "name": "ElevenLabs",
                "base_url": "https://api.elevenlabs.io",
                "api_key": "{env:ELEVENLABS_API_KEY}",
                "adapter": "elevenlabs",
                "preset": "elevenlabs",
            },
        )
        assert cfg.adapter_id() == "elevenlabs"
        assert cfg.to_public_dict()["api_key_masked"] == "{env:ELEVENLABS_API_KEY}"

    def test_api_voices_carry_real_languages_not_built_in(self) -> None:
        from abogen.adapters.http.routers.providers import _serialize_provider_voices
        from abogen.tts_plugin.api_providers import build_api_provider_manifest

        groq = ApiProviderConfig(
            id="groq",
            name="Groq",
            base_url="https://api.groq.com/openai/v1",
            api_key="gsk_test",
            preset="groq",
            default_model="canopylabs/orpheus-v1-english",
            default_voice="troy",
            voices=["troy", "fahad", "autumn", "lulwa"],
        )
        serialized = _serialize_provider_voices("groq", build_api_provider_manifest(groq), [])
        by_id = {v["id"]: v for v in serialized}
        assert by_id["troy"]["language"] == "en"
        assert by_id["troy"]["language_label"] == "English"
        assert by_id["fahad"]["language"] == "ar"
        assert by_id["fahad"]["language_label"] == "Arabic"
        assert all(v["language_label"] != "Built-in" for v in serialized)
        # Documented Groq genders are real; unknown providers get "" (hidden), never a fake "Neutral".
        assert by_id["troy"]["gender"] == "Male"
        assert by_id["autumn"]["gender"] == "Female"
        assert by_id["fahad"]["gender"] == "Male"
        assert by_id["lulwa"]["gender"] == "Female"

        azure = ApiProviderConfig(
            id="azure_speech",
            name="Azure Speech",
            base_url="https://eastus.tts.speech.microsoft.com",
            api_key="k",
            adapter="azure-speech",
            preset="azure_speech",
            default_model="azure-speech",
            default_voice="en-GB-SoniaNeural",
            voices=["en-GB-SoniaNeural"],
        )
        azure_voices = _serialize_provider_voices(
            "azure_speech", build_api_provider_manifest(azure), []
        )
        assert azure_voices[0]["language"] == "en-GB"
        assert azure_voices[0]["language_label"] == "British English"

        # Multilingual-by-design providers are tagged "na" (rendered as
        # Multilingual with a globe), never a hard-coded English.
        for adapter, preset, voice in [
            ("elevenlabs", "elevenlabs", "21m00Tcm4TlvDq8ikWAM"),
            ("cartesia", "cartesia", "db6b0ed5-d5d3-463d-ae85-518a07d3c2b4"),
            ("google-ai-studio", "google_ai_studio", "Kore"),
            ("openai-compatible", "openai", "nova"),
        ]:
            cfg = ApiProviderConfig(
                id=preset,
                name=preset,
                base_url="https://example.invalid",
                api_key="k",
                adapter=adapter,
                preset=preset,
                default_model="m",
                default_voice=voice,
                voices=[voice],
            )
            serialized = _serialize_provider_voices(
                preset, build_api_provider_manifest(cfg), []
            )
            assert serialized[0]["language"] == "na", (adapter, serialized[0])
            assert serialized[0]["language_label"] == "Multilingual"
            assert serialized[0]["gender"] == "", "unknown genders stay empty instead of a fake Neutral"
            assert "es" in serialized[0].get("languages", [])
            assert "ja" in serialized[0].get("languages", [])

        # Kokoro-family voice names encode their language in the prefix.
        kokoro_cfg = ApiProviderConfig(
            id="kokoro_fastapi",
            name="Kokoro-FastAPI (Local)",
            base_url="http://localhost:8880/v1",
            preset="kokoro_fastapi",
            default_model="kokoro",
            default_voice="af_heart",
            voices=["af_heart", "ef_dora", "jf_alpha", "zf_xiaobei"],
        )
        kokoro_voices = _serialize_provider_voices(
            "kokoro_fastapi", build_api_provider_manifest(kokoro_cfg), []
        )
        langs = {v["id"]: (v["language"], v["language_label"]) for v in kokoro_voices}
        assert langs["af_heart"] == ("en-US", "American English")
        assert langs["ef_dora"] == ("es", "Spanish")
        assert langs["jf_alpha"] == ("ja", "Japanese")
        assert langs["zf_xiaobei"] == ("zh", "Chinese")

    def test_voice_models_chat_groq_and_openai_rules(self) -> None:
        from abogen.tts_plugin.api_providers import ApiModelEntry, voice_models_for

        groq = ApiProviderConfig(
            id="groq",
            name="Groq",
            base_url="https://api.groq.com/openai/v1",
            preset="groq",
            default_model="canopylabs/orpheus-v1-english",
            default_voice="troy",
            models=[
                ApiModelEntry(id="canopylabs/orpheus-v1-english", name="English"),
                ApiModelEntry(id="canopylabs/orpheus-arabic-saudi", name="Arabic"),
            ],
            voices=["troy", "fahad"],
        )
        assert voice_models_for(groq, "troy") == ["canopylabs/orpheus-v1-english"]
        assert voice_models_for(groq, "fahad") == ["canopylabs/orpheus-arabic-saudi"]

        openai = ApiProviderConfig(
            id="openai",
            name="OpenAI",
            base_url="https://api.openai.com/v1",
            preset="openai",
            default_model="gpt-4o-mini-tts",
            default_voice="nova",
            models=[
                ApiModelEntry(id="gpt-4o-mini-tts"),
                ApiModelEntry(id="tts-1"),
                ApiModelEntry(id="tts-1-hd"),
            ],
            voices=["nova", "marin"],
        )
        assert voice_models_for(openai, "marin") == ["gpt-4o-mini-tts"]
        assert voice_models_for(openai, "nova") == ["gpt-4o-mini-tts", "tts-1", "tts-1-hd"]

    def test_custom_gateway_models_are_filtered_to_speech_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _fake_get(self, url, headers=None, **kwargs):  # noqa: ANN001
            if str(url).endswith("/models"):
                return _FakeResponse(
                    200,
                    json_payload={
                        "data": [
                            {"id": "whisper-large-v3"},
                            {"id": "gpt-4o"},
                            {"id": "canopylabs/orpheus-v1-english"},
                            {"id": "llama-guard-3"},
                        ]
                    },
                )
            return _FakeResponse(404, text="no voices endpoint here")

        monkeypatch.setattr(httpx.Client, "get", _fake_get)
        res = run_provider_test(
            "https://gateway.example/v1",
            "sk-test",
            adapter_id="openai-compatible",
            provider_name="Gateway",
        )
        assert res["ok"] is True
        assert [m["id"] for m in res["models"]] == ["canopylabs/orpheus-v1-english"]

    def test_adapter_resolution_from_preset_and_host(self) -> None:
        assert api_providers.get_adapter("elevenlabs").id == "elevenlabs"
        assert api_providers._infer_adapter_id("https://api.elevenlabs.io", "") == "elevenlabs"
        assert api_providers._infer_adapter_id("https://api.deepgram.com", "") == "deepgram"
        assert api_providers._infer_adapter_id("https://api.openai.com/v1", "") == "openai-compatible"
