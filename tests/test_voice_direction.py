"""Per-voice direction contract for local engines.

Direction belongs to the voice: clones and designs store it on their record,
preset voices store it in the shared ``voice_directions`` setting, and a
legacy model-wide ``instruct``/``emo_text`` parameter is ignored for engines
that support per-voice direction.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from abogen.domain.voice_direction import (
    engine_supports_voice_direction,
    filter_provider_direction_params,
    normalize_voice_directions,
    saved_voice_direction,
)
from abogen.tts_plugin.optional_engine import OptionalLocalEngine
from abogen.tts_plugin.types import (
    AudioFormat,
    ParameterValues,
    SynthesisRequest,
    VoiceSelection,
)


def _wav_bytes(seconds: float = 1.0) -> bytes:
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24000)
        handle.writeframes(
            np.zeros(int(24000 * seconds), dtype="<i2").tobytes()
        )
    return buf.getvalue()


def test_voice_direction_helpers_normalize_and_filter_legacy_values() -> None:
    normalized = normalize_voice_directions(
        {
            "CosyVoice": {
                " default ": "  warm and slow  ",
                "": "ignored",
                "other": "   ",
            },
            "bad": "not-a-map",
        }
    )
    assert normalized == {"cosyvoice": {"default": "warm and slow"}}
    assert saved_voice_direction("cosyvoice", "default", {"voice_directions": normalized}) == "warm and slow"

    params = {"instruct": "old global", "emo_text": "old", "cfg_value": 2.0}
    assert filter_provider_direction_params("cosyvoice", params) == {
        "cfg_value": 2.0
    }
    assert filter_provider_direction_params("chatterbox", params) == params
    assert engine_supports_voice_direction("qwen3_tts") is True
    assert engine_supports_voice_direction("unknown", variant_supports=True) is True


class _RecordingEngine(OptionalLocalEngine):
    plugin_id = "cosyvoice"
    default_voice = "default"
    default_language = "en-US"
    speed_range = None

    def __init__(self) -> None:
        self.seen: dict = {}
        super().__init__(voices=(), runtime_factory=lambda: SimpleNamespace())

    def synthesize_with_runtime(self, runtime, **kwargs):
        self.seen = kwargs
        return np.zeros(240, dtype=np.float32), 24000


def test_optional_engine_applies_saved_preset_direction_and_ignores_model_wide_one(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "abogen.utils.load_config",
        lambda: {
            "provider_params": {
                "cosyvoice": {"instruct": "old model-wide", "cfg": 3}
            },
            "voice_directions": {
                "cosyvoice": {"default": "warm, close microphone"}
            },
        },
    )
    engine = _RecordingEngine()
    session = engine.createSession()
    request = SynthesisRequest(
        text="Hello there.",
        voice=VoiceSelection(source="builtin", key="default"),
        parameters=ParameterValues(values={"speed": 1.0}),
        format=AudioFormat(mime="audio/wav", extension="wav"),
    )
    result = session.synthesize(request)
    assert result.data
    assert engine.seen["parameters"]["instruct"] == "warm, close microphone"
    assert engine.seen["parameters"]["cfg"] == 3


def test_optional_engine_does_not_apply_preset_direction_over_explicit_one(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "abogen.utils.load_config",
        lambda: {
            "voice_directions": {"cosyvoice": {"default": "saved"}},
        },
    )
    engine = _RecordingEngine()
    session = engine.createSession()
    request = SynthesisRequest(
        text="Hello there.",
        voice=VoiceSelection(source="builtin", key="default"),
        parameters=ParameterValues(values={"instruct": "explicit"}),
        format=AudioFormat(mime="audio/wav", extension="wav"),
    )
    session.synthesize(request)
    assert engine.seen["parameters"]["instruct"] == "explicit"


def test_cosyvoice_preset_applies_direction_with_bundled_prompt(tmp_path) -> None:
    from plugins.cosyvoice.engine import CosyVoiceEngine

    prompt = tmp_path / "asset" / "zero_shot_prompt.wav"
    prompt.parent.mkdir(parents=True)
    prompt.write_bytes(b"RIFF")

    calls: list[tuple] = []

    def _instruct2(text, instruction, prompt_audio, stream=False):
        calls.append((text, instruction, prompt_audio, stream))
        return [{"tts_speech": np.zeros(240, dtype=np.float32)}]

    runtime = SimpleNamespace(
        sample_rate=24000,
        inference_instruct2=_instruct2,
    )
    engine = CosyVoiceEngine(model_path=tmp_path, runtime_factory=lambda: runtime)
    try:
        audio, sr = engine.synthesize_with_runtime(
            runtime,
            text="Hello.",
            voice_key="default",
            language="en-US",
            speed=1.0,
            clone_wav=None,
            clone_transcript="",
            parameters={"instruct": "calm narrator"},
        )
    finally:
        engine.dispose()

    assert audio.shape == (240,)
    assert sr == 24000
    assert calls and calls[0][2] == str(prompt)
    assert "calm narrator" in calls[0][1]


def test_providers_payload_exposes_preset_directions_and_support_flag(
    tmp_path, monkeypatch
) -> None:
    from fastapi.testclient import TestClient

    from abogen.adapters.http.app import create_api_app
    from abogen.adapters.http.runtime import create_default_runtime
    from abogen.application.settings_service import SettingsService

    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir()
    outputs.mkdir()
    backing = {
        "voice_directions": {
            "cosyvoice": {"default": "gentle, slow"},
        },
        "provider_params": {
            "voxcpm": {"instruct": "legacy global direction"},
        },
    }
    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            providers = client.get("/api/providers").json()["providers"]
    finally:
        runtime.close()

    by_id = {item["id"]: item for item in providers}
    assert by_id["cosyvoice"]["supports_voice_direction"] is True
    assert by_id["voxcpm"]["supports_voice_direction"] is True
    assert by_id["kokoro"]["supports_voice_direction"] is False
    cosy_voices = {voice["id"]: voice for voice in by_id["cosyvoice"]["voices"]}
    assert cosy_voices["default"]["instruct"] == "gentle, slow"
    # Parameter metadata can stay for API compatibility, but the settings
    # popup filters direction parameters out (checked in the frontend tests).
    assert any(p["id"] == "instruct" for p in by_id["cosyvoice"]["parameters"])


def test_preview_endpoint_ignores_legacy_model_wide_direction_param(
    tmp_path, monkeypatch
) -> None:
    from fastapi.testclient import TestClient

    from abogen.adapters.http.app import create_api_app
    from abogen.adapters.http.runtime import create_default_runtime
    from abogen.application.settings_service import SettingsService

    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir()
    outputs.mkdir()
    backing = {
        "provider_params": {
            "cosyvoice": {
                "instruct": "legacy global direction",
                "cfg_value": 2.4,
            }
        }
    }
    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    captured: dict = {}

    def _fake_preview(**kwargs):
        captured.update(kwargs)
        return _wav_bytes()

    monkeypatch.setattr(
        "abogen.adapters.http.routers.voices.generate_preview_wav", _fake_preview
    )
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/voices/preview",
                headers={"X-Abogen-Client": "1"},
                json={
                    "text": "Hello.",
                    "voice": "default",
                    "tts_provider": "cosyvoice",
                },
            )
    finally:
        runtime.close()

    assert response.status_code == 200
    assert captured["provider_params"]["cfg_value"] == 2.4
    assert "instruct" not in (captured["provider_params"] or {})
