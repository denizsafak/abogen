"""Contracts for local reference-clip speech detection (faster-whisper)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from abogen.application import whisper_transcribe
from abogen.domain.cloned_voices import get_cloned_voice, save_cloned_voice


def _wav_bytes(seconds: float = 4.0, sample_rate: int = 24000) -> bytes:
    samples = np.zeros(int(seconds * sample_rate), dtype=np.float32)
    tone = np.sin(2 * np.pi * 220 * np.arange(samples.size) / sample_rate) * 0.1
    buffer = io.BytesIO()
    sf.write(buffer, samples + tone, sample_rate, format="WAV")
    return buffer.getvalue()


class _FakeInfo:
    language = "en"
    language_probability = 0.98765


class _FakeSegment:
    def __init__(self, text: str) -> None:
        self.text = text


class _FakeWhisperModel:
    """Stand-in for ``faster_whisper.WhisperModel`` with no model download."""

    instances: List["_FakeWhisperModel"] = []

    def __init__(self, model_size: str, **kwargs: Any) -> None:
        self.model_size = model_size
        self.kwargs = kwargs
        self.transcribe_kwargs: Dict[str, Any] = {}
        self.audio = ""
        _FakeWhisperModel.instances.append(self)

    def transcribe(self, audio: str, **kwargs: Any):
        self.audio = audio
        self.transcribe_kwargs = kwargs
        return iter(
            [_FakeSegment(" Hello world. "), _FakeSegment(" This is a test. ")]
        ), _FakeInfo()


@pytest.fixture()
def fake_whisper(monkeypatch: pytest.MonkeyPatch) -> type[_FakeWhisperModel]:
    _FakeWhisperModel.instances = []
    monkeypatch.setattr(whisper_transcribe, "WhisperModel", _FakeWhisperModel)
    monkeypatch.setattr(whisper_transcribe, "_model_instance", None)
    return _FakeWhisperModel


@pytest.fixture()
def settings_and_models_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    settings = tmp_path / "settings"
    settings.mkdir()
    models = tmp_path / "models-root"
    models.mkdir()
    (settings / "config.json").write_text(
        json.dumps(
            {
                "model_folders": [str(models)],
                "active_model_folder": str(models),
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings))
    for key in (
        "ABOGEN_HF_HOME",
        "HF_HOME",
        "ABOGEN_HF_HOME_AUTO",
        "HF_HUB_CACHE",
        "HUGGINGFACE_HUB_CACHE",
    ):
        monkeypatch.delenv(key, raising=False)
    return models


def _make_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from abogen.adapters.http.app import create_api_app
    from abogen.adapters.http.runtime import create_default_runtime
    from abogen.application.settings_service import SettingsService

    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(tmp_path / "clones"))
    monkeypatch.setenv(
        "ABOGEN_DESIGNED_VOICES_PATH", str(tmp_path / "designed_voices.json")
    )
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(exist_ok=True)
    outputs.mkdir(exist_ok=True)
    backing: dict = {}
    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=True,
        host_mode="desktop",
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    return runtime, app


def test_whisper_cache_lives_under_the_configured_models_dir(
    settings_and_models_dir: Path, fake_whisper: type[_FakeWhisperModel]
) -> None:
    whisper_transcribe._get_model()

    assert len(fake_whisper.instances) == 1
    download_root = Path(fake_whisper.instances[0].kwargs["download_root"])
    assert download_root == settings_and_models_dir / "whisper"
    assert ".config" not in str(download_root)
    assert fake_whisper.instances[0].kwargs["device"] == "cpu"
    assert fake_whisper.instances[0].kwargs["compute_type"] == "int8"


def test_whisper_model_is_a_thread_safe_singleton(
    tmp_path: Path, fake_whisper: type[_FakeWhisperModel], monkeypatch
) -> None:
    monkeypatch.setattr(
        whisper_transcribe,
        "resolve_models_dir",
        lambda: tmp_path / "models",
    )

    first = whisper_transcribe._get_model()
    second = whisper_transcribe._get_model()

    assert first is second
    assert len(fake_whisper.instances) == 1


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("en-US", "en"),
        ("pt_BR", "pt"),
        ("EN", "en"),
        ("auto", None),
        ("", None),
        (None, None),
    ],
)
def test_transcribe_audio_file_normalizes_language_and_joins_segments(
    tmp_path: Path,
    fake_whisper: type[_FakeWhisperModel],
    language: str | None,
    expected: str | None,
) -> None:
    wav_path = tmp_path / "clip.wav"
    wav_path.write_bytes(_wav_bytes(1.0))

    result = whisper_transcribe.transcribe_audio_file(wav_path, language=language)

    model = fake_whisper.instances[0]
    assert model.transcribe_kwargs["language"] == expected
    assert model.transcribe_kwargs["vad_filter"] is True
    assert model.transcribe_kwargs["beam_size"] == 3
    assert isinstance(model.audio, np.ndarray)
    assert model.audio.dtype == np.float32
    assert model.audio.shape == (16000,)
    assert result == {
        "text": "Hello world. This is a test.",
        "language": "en",
        "language_probability": 0.988,
        "model": "base",
    }


def test_transcribe_audio_bytes_trims_and_cleans_up_its_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: Dict[str, Any] = {}

    def fake_transcribe_file(wav_path: Path, *, language=None):
        seen["path"] = Path(wav_path)
        seen["exists"] = Path(wav_path).is_file()
        seen["language"] = language
        return {
            "text": "Detected reference speech.",
            "language": "en",
            "language_probability": 0.9,
            "model": "base",
        }

    monkeypatch.setattr(
        whisper_transcribe, "transcribe_audio_file", fake_transcribe_file
    )

    result = whisper_transcribe.transcribe_audio_bytes(
        _wav_bytes(5.0),
        filename="reference.wav",
        trim_start=0.5,
        trim_end=4.0,
        language="en-US",
    )

    assert result["text"] == "Detected reference speech."
    assert seen["exists"] is True
    assert seen["path"].suffix == ".wav"
    assert seen["path"].parent.name.startswith("abogen-whisper-")
    assert seen["path"].exists() is False
    assert seen["path"].parent.exists() is False


def test_engine_requires_clone_transcript_reads_the_manifest() -> None:
    assert whisper_transcribe.engine_requires_clone_transcript("breeze_tts_2") is True
    assert whisper_transcribe.engine_requires_clone_transcript("qwen3_tts") is True
    assert whisper_transcribe.engine_requires_clone_transcript("kokoro") is False
    assert whisper_transcribe.engine_requires_clone_transcript("unknown_engine") is False


def test_transcribe_endpoint_returns_detected_text_and_language(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, app = _make_client(tmp_path, monkeypatch)
    called: Dict[str, Any] = {}

    def fake_transcribe_bytes(audio_bytes: bytes, **kwargs: Any):
        called["bytes"] = len(audio_bytes)
        called.update(kwargs)
        return {
            "text": "A spoken reference sentence.",
            "language": "en",
            "language_probability": 0.973,
            "model": "base",
        }

    monkeypatch.setattr(
        whisper_transcribe, "transcribe_audio_bytes", fake_transcribe_bytes
    )
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/voices/clones/transcribe",
                files={"file": ("reference.wav", _wav_bytes(4.0), "audio/wav")},
                data={"trim_start": "0.5", "trim_end": "3.5", "language": "en-US"},
            )
            assert response.status_code == 200
            assert response.json() == {
                "text": "A spoken reference sentence.",
                "language": "en",
                "language_probability": 0.973,
                "model": "base",
            }
    finally:
        runtime.close()

    assert called["filename"] == "reference.wav"
    assert called["trim_start"] == 0.5
    assert called["trim_end"] == 3.5
    assert called["language"] == "en-US"


@pytest.mark.parametrize("engine_id", ["breeze_tts_2", "qwen3_tts"])
def test_preview_auto_transcribes_an_empty_reference_transcript(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    engine_id: str,
) -> None:
    from abogen.adapters.http.routers import voices as voices_router

    runtime, app = _make_client(tmp_path, monkeypatch)
    captured: Dict[str, Any] = {}

    def fake_preview(**kwargs: Any) -> bytes:
        captured.update(kwargs)
        return _wav_bytes(1.0)

    monkeypatch.setattr(voices_router, "generate_preview_wav", fake_preview)
    monkeypatch.setattr(whisper_transcribe, "is_whisper_available", lambda: True)
    monkeypatch.setattr(
        whisper_transcribe,
        "transcribe_audio_file",
        lambda wav_path, *, language=None: {
            "text": "This is the reference speech.",
            "language": "en",
            "language_probability": 0.95,
            "model": "base",
        },
    )
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/voices/clones/preview",
                files={"file": ("reference.wav", _wav_bytes(4.0), "audio/wav")},
                data={
                    "text": "Preview this cloned voice.",
                    "tts_provider": engine_id,
                    "transcript": "",
                },
            )
            assert response.status_code == 200
            assert response.headers["content-type"] == "audio/wav"
    finally:
        runtime.close()

    assert (
        captured["provider_params"]["clone_transcript"]
        == "This is the reference speech."
    )


def test_preview_keeps_a_manual_transcript(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.adapters.http.routers import voices as voices_router

    runtime, app = _make_client(tmp_path, monkeypatch)
    captured: Dict[str, Any] = {}
    transcribed: List[Any] = []

    monkeypatch.setattr(
        voices_router,
        "generate_preview_wav",
        lambda **kwargs: captured.update(kwargs) or _wav_bytes(1.0),
    )
    monkeypatch.setattr(whisper_transcribe, "is_whisper_available", lambda: True)
    monkeypatch.setattr(
        whisper_transcribe,
        "transcribe_audio_file",
        lambda *args, **kwargs: transcribed.append(args) or {"text": "ignored"},
    )
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/voices/clones/preview",
                files={"file": ("reference.wav", _wav_bytes(4.0), "audio/wav")},
                data={
                    "text": "Preview this cloned voice.",
                    "tts_provider": "breeze_tts_2",
                    "transcript": "Typed by hand.",
                },
            )
            assert response.status_code == 200
    finally:
        runtime.close()

    assert captured["provider_params"]["clone_transcript"] == "Typed by hand."
    assert transcribed == []


@pytest.mark.parametrize("engine_id", ["breeze_tts_2", "qwen3_tts"])
def test_create_clone_saves_the_detected_transcript(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    engine_id: str,
) -> None:
    runtime, app = _make_client(tmp_path, monkeypatch)
    monkeypatch.setattr(whisper_transcribe, "is_whisper_available", lambda: True)
    monkeypatch.setattr(
        whisper_transcribe,
        "transcribe_audio_bytes",
        lambda audio_bytes, **kwargs: {
            "text": "Saved detected transcript.",
            "language": "en",
            "language_probability": 0.91,
            "model": "base",
        },
    )
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/voices/clones",
                files={"file": ("reference.wav", _wav_bytes(4.0), "audio/wav")},
                data={
                    "name": "Detected Narrator",
                    "transcript": "",
                    "consent_confirmed": "true",
                    "engine_id": engine_id,
                },
            )
            assert response.status_code == 201
            voice = response.json()["voice"]
            assert voice["transcript"] == "Saved detected transcript."
    finally:
        runtime.close()


@pytest.mark.parametrize("engine_id", ["breeze_tts_2", "qwen3_tts"])
def test_optional_engine_detects_and_persists_a_saved_clone_transcript(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    engine_id: str,
) -> None:
    from abogen.tts_plugin.optional_engine import OptionalLocalEngine
    from abogen.tts_plugin.types import (
        AudioFormat,
        ParameterValues,
        SynthesisRequest,
        VoiceSelection,
    )

    clones = tmp_path / "clones"
    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(clones))
    record = save_cloned_voice(
        name="Unlabelled Reference",
        audio_bytes=_wav_bytes(4.0),
        filename="reference.wav",
        transcript="",
        consent_confirmed=True,
        engine_id=engine_id,
    )
    captured: Dict[str, Any] = {}

    class _Engine(OptionalLocalEngine):
        plugin_id = engine_id

        def synthesize_with_runtime(self, runtime, **kwargs: Any):
            captured.update(kwargs)
            return np.zeros(2400, dtype=np.float32), 24000

    engine = _Engine(
        voices=(),
        runtime_selector=lambda voice_key: (object(), "clone"),
    )
    monkeypatch.setattr(
        whisper_transcribe,
        "transcribe_audio_file",
        lambda wav_path, *, language=None: {
            "text": "Detected on synthesis.",
            "language": "en",
            "language_probability": 0.9,
            "model": "base",
        },
    )

    session = engine.createSession()
    result = session.synthesize(
        SynthesisRequest(
            text="Read this line.",
            voice=VoiceSelection(source="clone", key=f"clone:{record.id}"),
            format=AudioFormat(mime="audio/wav", extension="wav"),
            parameters=ParameterValues(values={"language": "en-US"}),
        )
    )

    assert result.data
    assert captured["clone_transcript"] == "Detected on synthesis."
    saved = get_cloned_voice(record.id)
    assert saved is not None
    assert saved[0].transcript == "Detected on synthesis."
