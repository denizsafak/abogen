"""Regression tests for shared audio decoding, resampling, M4B chapters, and adapter HTTP helpers."""

from __future__ import annotations

import io
import subprocess
import sys
import types
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Dict, List

import httpx
import numpy as np
import pytest
import soundfile as sf

import abogen.domain.audio_decode as audio_decode
import abogen.domain.audio_sink as audio_sink
import abogen.domain.audio_buffer as audio_buffer
import abogen.tts_plugin.api_providers as api_providers
from abogen.application import whisper_transcribe
from abogen.domain.audio_buffer import SAMPLE_RATE, resample_audio_array
from abogen.domain.audio_helpers import (
    apply_m4b_chapters_with_mutagen,
    build_m4b_chapter_atoms,
)
from abogen.domain.audio_decode import AudioDecodeError, decode_audio_to_mono
from abogen.infrastructure.exporters import ExportService
from abogen.tts_plugin.api_providers import (
    ApiDiscoveryError,
    ApiProviderConfig,
    AzureSpeechAdapter,
    BreezeApiAdapter,
    CartesiaAdapter,
    ElevenLabsAdapter,
    GoogleCloudAdapter,
    OpenAICompatibleAdapter,
    ReplicateAdapter,
    test_api_provider as run_provider_test,
)
from abogen.tts_plugin.errors import EngineError


def _wav_bytes(
    sample_rate: int = 24000,
    seconds: float = 0.2,
    frequency: float = 440.0,
    channels: int = 1,
) -> bytes:
    frames = max(1, int(round(sample_rate * seconds)))
    t = np.arange(frames, dtype=np.float32) / float(sample_rate)
    wave = (0.2 * np.sin(2.0 * np.pi * frequency * t)).astype(np.float32)
    if channels > 1:
        wave = np.stack([wave for _ in range(channels)], axis=1)
    buf = io.BytesIO()
    sf.write(buf, wave, sample_rate, format="WAV")
    return buf.getvalue()


def _provider_cfg(
    adapter: str,
    *,
    name: str = "Provider",
    api_key: str = "sk-test-secret-12345",
    base_url: str = "https://api.example.test",
    **kwargs: Any,
) -> ApiProviderConfig:
    return ApiProviderConfig(
        id=f"{adapter}_test",
        name=name,
        base_url=base_url,
        api_key=api_key,
        adapter=adapter,
        default_model="tts-1",
        default_voice="alloy",
        **kwargs,
    )


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        *,
        content: bytes = b"",
        json_payload: Any = None,
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self.content = content
        self._json = json_payload
        self.text = text
        self.headers: Dict[str, str] = {}

    def json(self) -> Any:
        if self._json is None:
            raise ValueError("no json")
        return self._json


class _FakeClient:
    def __init__(self, handler: Callable[[str, str, Dict[str, Any]], _FakeResponse]) -> None:
        self.handler = handler
        self.calls: List[tuple[str, str, Dict[str, Any]]] = []

    def post(self, url: str, **kwargs: Any) -> _FakeResponse:
        self.calls.append(("POST", url, kwargs))
        return self.handler("POST", url, kwargs)

    def get(self, url: str, **kwargs: Any) -> _FakeResponse:
        self.calls.append(("GET", url, kwargs))
        return self.handler("GET", url, kwargs)


# ---------------------------------------------------------------------------
# Resampling consolidation
# ---------------------------------------------------------------------------


def test_api_resample_matches_shared_resampler_quality_and_shape() -> None:
    frames = int(48000 * 0.25)
    t = np.arange(frames, dtype=np.float32) / 48000.0
    high = (0.2 * np.sin(2.0 * np.pi * 20000.0 * t)).astype(np.float32)
    tone = (0.2 * np.sin(2.0 * np.pi * 1000.0 * t)).astype(np.float32)

    for audio in (high, tone):
        shared = resample_audio_array(audio, 48000, SAMPLE_RATE)
        delegated = api_providers._resample_audio(audio, 48000, SAMPLE_RATE)
        assert delegated.dtype == np.float32
        assert delegated.ndim == 1
        assert delegated.flags["C_CONTIGUOUS"]
        assert delegated.shape == shared.shape == (int(round(0.25 * SAMPLE_RATE)),)
        np.testing.assert_allclose(delegated, shared)

    filtered = api_providers._resample_audio(high, 48000, SAMPLE_RATE)
    assert float(np.sqrt(np.mean(filtered**2))) < 0.01
    preserved = api_providers._resample_audio(tone, 48000, SAMPLE_RATE)
    assert 0.12 < float(np.sqrt(np.mean(preserved**2))) < 0.16


def test_api_resample_delegates_to_audio_buffer(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: List[tuple[int, int]] = []

    def fake_resample(audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
        calls.append((src_rate, dst_rate))
        assert audio.dtype == np.float32
        return np.ones(3, dtype=np.float64)

    monkeypatch.setattr(api_providers, "resample_audio_array", fake_resample)
    out = api_providers._resample_audio(np.arange(6, dtype=np.float32), 48000, 24000)
    assert calls == [(48000, 24000)]
    assert out.dtype == np.float32
    assert out.flags["C_CONTIGUOUS"]
    np.testing.assert_array_equal(out, np.ones(3, dtype=np.float32))


def test_shared_resampler_fallback_handles_tiny_and_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "scipy.signal", None)
    tiny = np.array([0.25, -0.25], dtype=np.float32)
    converted = resample_audio_array(tiny, 48000, 24000)
    assert converted.dtype == np.float32
    assert converted.shape == (1,)
    empty = resample_audio_array(np.array([], dtype=np.float32), 48000, 24000)
    assert empty.shape == (0,)
    same = resample_audio_array(tiny, 48000, 48000)
    np.testing.assert_array_equal(same, tiny)


# ---------------------------------------------------------------------------
# Shared decoding helper
# ---------------------------------------------------------------------------


def test_shared_decode_bytes_and_file_to_target_rate(tmp_path: Path) -> None:
    wav = _wav_bytes(sample_rate=44100, seconds=0.2, channels=2)
    decoded = decode_audio_to_mono(wav, 24000)
    assert decoded.dtype == np.float32
    assert decoded.flags["C_CONTIGUOUS"]
    assert decoded.shape[0] == pytest.approx(int(round(0.2 * 24000)), abs=2)

    path = tmp_path / "stereo.wav"
    path.write_bytes(wav)
    from_file = decode_audio_to_mono(path, 16000)
    assert from_file.dtype == np.float32
    assert from_file.shape[0] == pytest.approx(int(round(0.2 * 16000)), abs=2)


def test_provider_decode_delegates_to_shared_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: Dict[str, Any] = {}

    def fake_decode(source: Any, target_rate: int, **kwargs: Any) -> np.ndarray:
        seen["source"] = source
        seen["target_rate"] = target_rate
        seen["kwargs"] = kwargs
        return np.zeros(4, dtype=np.float32)

    monkeypatch.setattr(api_providers, "decode_audio_to_mono", fake_decode)
    out = api_providers._decode_audio_to_24k_mono(b"encoded")
    assert seen["source"] == b"encoded"
    assert seen["target_rate"] == SAMPLE_RATE
    assert seen["kwargs"]["ffmpeg_timeout"] == 600.0
    assert out.shape == (4,)


def test_provider_decode_maps_decode_error_to_engine_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_decode(*_args: Any, **_kwargs: Any) -> np.ndarray:
        raise AudioDecodeError("Failed to decode API audio response: bad bytes")

    monkeypatch.setattr(api_providers, "decode_audio_to_mono", fail_decode)
    with pytest.raises(EngineError, match="bad bytes"):
        api_providers._decode_audio_to_24k_mono(b"bad")


class _FakeProc:
    instances: List["_FakeProc"] = []

    def __init__(
        self,
        *,
        out: bytes = b"",
        err: bytes = b"",
        returncode: int = 0,
        timeout: bool = False,
    ) -> None:
        self.out = out
        self.err = err
        self.returncode = returncode
        self.timeout = timeout
        self.cmd: List[str] = []
        self.communicate_input: Any = None
        self.killed = False
        self.waited = False
        _FakeProc.instances.append(self)

    def communicate(self, input: Any = None, timeout: Any = None) -> tuple[bytes, bytes]:
        self.communicate_input = input
        if self.timeout:
            raise subprocess.TimeoutExpired(self.cmd, timeout or 0)
        return self.out, self.err

    def kill(self) -> None:
        self.killed = True

    def wait(self) -> None:
        self.waited = True


def _install_fake_ffmpeg(
    monkeypatch: pytest.MonkeyPatch,
    **proc_kwargs: Any,
) -> Callable[..., _FakeProc]:
    _FakeProc.instances = []

    def factory(cmd: List[str], **_kwargs: Any) -> _FakeProc:
        proc = _FakeProc(**proc_kwargs)
        proc.cmd = list(cmd)
        _FakeProc.instances[-1] = proc
        return proc

    monkeypatch.setattr(audio_decode.subprocess, "Popen", factory)
    monkeypatch.setattr(audio_sink, "_ensure_ffmpeg", lambda: None)
    return factory


def test_provider_decode_ffmpeg_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sf,
        "read",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("unsupported")),
    )
    samples = np.array([0.25, -0.5], dtype=np.float32)
    _install_fake_ffmpeg(monkeypatch, out=samples.tobytes())

    decoded = api_providers._decode_audio_to_24k_mono(b"raw-encoded")
    np.testing.assert_array_equal(decoded, samples)
    proc = _FakeProc.instances[-1]
    assert proc.communicate_input == b"raw-encoded"
    assert proc.cmd[proc.cmd.index("-ar") + 1] == str(SAMPLE_RATE)
    assert proc.cmd[proc.cmd.index("-ac") + 1] == "1"


def test_provider_decode_ffmpeg_failure_surfaces_stderr_tail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sf,
        "read",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("unsupported")),
    )
    _install_fake_ffmpeg(
        monkeypatch,
        err=b"banner\n" + (b"x" * 400) + b"tail failure",
        returncode=1,
    )
    with pytest.raises(EngineError) as excinfo:
        api_providers._decode_audio_to_24k_mono(b"raw-encoded")
    message = str(excinfo.value)
    assert message.startswith("Failed to decode API audio response:")
    assert "tail failure" in message
    assert "banner" not in message


def test_provider_decode_ffmpeg_timeout_kills_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sf,
        "read",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("unsupported")),
    )
    _install_fake_ffmpeg(monkeypatch, timeout=True)
    with pytest.raises(EngineError, match="ffmpeg timed out"):
        api_providers._decode_audio_to_24k_mono(b"raw-encoded")
    proc = _FakeProc.instances[-1]
    assert proc.killed is True
    assert proc.waited is True


def test_whisper_loader_decodes_and_resamples_with_shared_helper(tmp_path: Path) -> None:
    path = tmp_path / "stereo.wav"
    path.write_bytes(_wav_bytes(sample_rate=48000, seconds=0.5, channels=2))
    audio = whisper_transcribe._load_mono_16k_audio(path)
    assert isinstance(audio, np.ndarray)
    assert audio.dtype == np.float32
    assert audio.shape == (8000,)


def test_whisper_loader_keeps_path_fallback_on_decode_failure(tmp_path: Path) -> None:
    path = tmp_path / "broken.wav"
    path.write_bytes(b"not an audio file")
    assert whisper_transcribe._load_mono_16k_audio(path) == str(path)


def test_decode_without_ffmpeg_fallback_preserves_original_error(tmp_path: Path) -> None:
    with pytest.raises(Exception):
        decode_audio_to_mono(
            tmp_path / "missing.wav",
            16000,
            ffmpeg_fallback=False,
        )


# ---------------------------------------------------------------------------
# M4B chapter helper consolidation
# ---------------------------------------------------------------------------


def _install_fake_mutagen(monkeypatch: pytest.MonkeyPatch) -> type:
    class FakeMP4Chapter:
        def __init__(self, start: Fraction, title: str) -> None:
            self.start = start
            self.title = title
            self.end: Any = None

    class FakeMP4:
        instances: List["FakeMP4"] = []

        def __init__(self, path: str) -> None:
            self.path = path
            self.chapters: Any = None
            self.saved = False
            FakeMP4.instances.append(self)

        def save(self) -> None:
            self.saved = True

    mutagen_mod = types.ModuleType("mutagen")
    mutagen_mod.__path__ = []  # type: ignore[attr-defined]
    mutagen_mod.version_string = "1.47.0-fake"
    mp4_mod = types.ModuleType("mutagen.mp4")
    mp4_mod.MP4 = FakeMP4
    mp4_mod.MP4Chapter = FakeMP4Chapter
    mutagen_mod.mp4 = mp4_mod
    monkeypatch.setitem(sys.modules, "mutagen", mutagen_mod)
    monkeypatch.setitem(sys.modules, "mutagen.mp4", mp4_mod)
    return FakeMP4


def test_shared_m4b_helper_writes_sorted_chapters_and_logs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_mp4 = _install_fake_mutagen(monkeypatch)
    logs: List[tuple[str, str]] = []
    chapters = [
        {"start": 5.0, "end": 7.5, "title": "Second"},
        {"start": 0.0, "end": 5.0, "title": "First"},
    ]
    result = apply_m4b_chapters_with_mutagen(
        Path("/tmp/book.m4b"),
        chapters,
        log_callback=lambda message, level: logs.append((level, message)),
    )
    assert result is True
    mp4 = fake_mp4.instances[-1]
    assert [atom.title for atom in mp4.chapters] == ["First", "Second"]
    assert float(mp4.chapters[0].start) == 0.0
    assert float(mp4.chapters[0].end) == 5.0
    assert float(mp4.chapters[1].start) == 5.0
    assert float(mp4.chapters[1].end) == 7.5
    assert mp4.saved is True
    assert logs[-1] == ("info", "Applied 2 chapter markers via mutagen")


def test_build_m4b_chapter_atoms_skips_invalid_entries() -> None:
    class Atom:
        def __init__(self, start: Fraction, title: str) -> None:
            self.start = start
            self.title = title
            self.end: Any = None

    atoms = build_m4b_chapter_atoms(
        [
            {"start": None, "title": "Skipped"},
            {"start": 1.25, "end": 0.5, "title": "Clamped"},
        ],
        Atom,
    )
    assert len(atoms) == 1
    assert atoms[0].title == "Clamped"
    assert atoms[0].start == Fraction(1250, 1000)
    assert atoms[0].end is None


def test_export_service_m4b_chapters_delegate_to_shared_helper(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fake_mp4 = _install_fake_mutagen(monkeypatch)
    logs: List[tuple[str, str]] = []
    chapters = [
        {"start": 0.0, "end": 1.0, "title": "Opening"},
        {"start": 1.0, "end": 2.0, "title": "Closing"},
    ]
    service = ExportService.__new__(ExportService)
    result = service._apply_m4b_chapters_mutagen(
        tmp_path / "book.m4b",
        chapters,
        lambda message, level: logs.append((level, message)),
    )
    assert result is True
    assert fake_mp4.instances[-1].saved is True
    assert ("info", "Applied 2 chapter markers via mutagen") in logs


def test_finalize_m4b_mutagen_uses_shared_chapter_atoms(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    fake_mp4 = _install_fake_mutagen(monkeypatch)
    logs: List[tuple[str, str]] = []
    service = ExportService.__new__(ExportService)
    service._finalize_m4b_mutagen(
        tmp_path / "book.m4b",
        {},
        [{"start": 0.0, "end": 1.0, "title": "Opening"}],
        write_freeform=False,
        log_callback=lambda message, level: logs.append((level, message)),
    )
    mp4 = fake_mp4.instances[-1]
    assert mp4.saved is True
    assert [atom.title for atom in mp4.chapters] == ["Opening"]
    assert ("info", "Applied 1 chapter markers via mutagen") in logs


# ---------------------------------------------------------------------------
# API adapter shared HTTP/discovery helpers
# ---------------------------------------------------------------------------


def test_openai_synthesize_error_is_friendly_and_scrubs_key() -> None:
    cfg = _provider_cfg(
        "openai-compatible",
        name="OpenAI",
        api_key="sk-very-secret-key",
        base_url="https://api.openai.com/v1",
    )
    client = _FakeClient(
        lambda *_args: _FakeResponse(
            401,
            text='{"error": {"message": "rejected sk-very-secret-key"}}',
        )
    )
    adapter = OpenAICompatibleAdapter()
    with pytest.raises(EngineError) as excinfo:
        adapter.synthesize_chunk(
            client,
            cfg,
            model_id="tts-1",
            voice_id="alloy",
            text="Hello",
            speed=1.0,
        )
    message = str(excinfo.value)
    assert "OpenAI: authentication failed" in message
    assert "(HTTP 401)" in message
    assert "sk-very-secret-key" not in message
    assert "***" in message


def test_azure_discovery_error_and_malformed_json_preserve_messages() -> None:
    cfg = _provider_cfg(
        "azure-speech",
        name="Azure Speech",
        api_key="azure-secret-key",
        base_url="https://eastus.tts.speech.microsoft.com",
    )
    adapter = AzureSpeechAdapter()

    error_client = _FakeClient(
        lambda *_args: _FakeResponse(
            401,
            text='{"message": "invalid key azure-secret-key"}',
        )
    )
    with pytest.raises(ApiDiscoveryError) as excinfo:
        adapter.discover(error_client, cfg, timeout=5.0)
    assert excinfo.value.status_code == 401
    assert "Azure Speech: authentication failed" in excinfo.value.message
    assert "azure-secret-key" not in excinfo.value.message

    bad_json_client = _FakeClient(lambda *_args: _FakeResponse(200))
    with pytest.raises(ApiDiscoveryError) as excinfo:
        adapter.discover(bad_json_client, cfg, timeout=5.0)
    assert excinfo.value.status_code == 200
    assert (
        excinfo.value.message
        == "Azure Speech: unexpected response format (expected a JSON voice list)"
    )


def test_google_cloud_discovery_error_uses_shared_status_helper() -> None:
    cfg = _provider_cfg(
        "google-cloud",
        name="Google Cloud",
        api_key="google-secret-key",
        base_url="https://texttospeech.googleapis.com",
    )
    adapter = GoogleCloudAdapter()
    client = _FakeClient(
        lambda *_args: _FakeResponse(
            403,
            text='{"error": {"message": "denied for google-secret-key"}}',
        )
    )
    with pytest.raises(ApiDiscoveryError) as excinfo:
        adapter.discover(client, cfg, timeout=5.0)
    assert excinfo.value.status_code == 403
    assert "Google Cloud: authentication failed" in excinfo.value.message
    assert "google-secret-key" not in excinfo.value.message


def test_cartesia_discovery_pagination_and_error() -> None:
    cfg = _provider_cfg(
        "cartesia",
        name="Cartesia",
        api_key="cartesia-secret",
        base_url="https://api.cartesia.ai",
    )
    adapter = CartesiaAdapter()

    responses = [
        _FakeResponse(
            200,
            json_payload={"data": [{"id": "v1"}], "has_more": True, "next_page": "v2"},
        ),
        _FakeResponse(401, text='{"message": "bad cartesia-secret"}'),
    ]
    client = _FakeClient(lambda *_args: responses.pop(0))
    models, voices = adapter.discover(client, cfg, timeout=5.0)
    assert models == []
    assert voices == ["v1"]

    failing = _FakeClient(lambda *_args: _FakeResponse(401, text="bad cartesia-secret"))
    with pytest.raises(ApiDiscoveryError) as excinfo:
        adapter.discover(failing, cfg, timeout=5.0)
    assert excinfo.value.status_code == 401
    assert "Cartesia: authentication failed" in excinfo.value.message
    assert "cartesia-secret" not in excinfo.value.message


def test_elevenlabs_discovery_error_preserves_default_name_and_secret_scrub() -> None:
    cfg = _provider_cfg(
        "elevenlabs",
        name="",
        api_key="eleven-secret",
        base_url="https://api.elevenlabs.io",
    )
    adapter = ElevenLabsAdapter()
    client = _FakeClient(lambda *_args: _FakeResponse(401, text="eleven-secret"))
    with pytest.raises(ApiDiscoveryError) as excinfo:
        adapter.discover(client, cfg, timeout=5.0)
    assert excinfo.value.status_code == 401
    assert "ElevenLabs: authentication failed" in excinfo.value.message
    assert "eleven-secret" not in excinfo.value.message


def test_openai_discovery_fallback_and_malformed_json() -> None:
    cfg = _provider_cfg(
        "openai-compatible",
        name="Self-hosted TTS",
        base_url="https://selfhosted.example.test/v1",
        preset="custom",
    )
    cfg.models = []
    adapter = OpenAICompatibleAdapter()
    requested: List[str] = []

    def fallback_handler(method: str, url: str, _kwargs: Dict[str, Any]) -> _FakeResponse:
        requested.append(url)
        if url.endswith("/v1/models"):
            return _FakeResponse(404, text="not found")
        return _FakeResponse(
            200,
            json_payload={"voices": ["alloy", "nova"]},
        )

    models, voices = adapter.discover(
        _FakeClient(fallback_handler), cfg, timeout=5.0
    )
    assert models and all(m["id"] for m in models)
    assert voices == ["alloy", "nova"]
    assert "no /v1/models endpoint" in adapter.last_discovery_note
    assert any(url.endswith("/v1/models") for url in requested)

    bad_json = _FakeClient(
        lambda *_args: _FakeResponse(200, text="not json")
    )
    with pytest.raises(ApiDiscoveryError) as excinfo:
        adapter.discover(bad_json, cfg, timeout=5.0)
    assert excinfo.value.status_code == 200
    assert "unexpected response format from" in excinfo.value.message
    assert "expected JSON model list" in excinfo.value.message


def test_replicate_and_breeze_use_shared_discovery_status_errors() -> None:
    replicate_cfg = _provider_cfg(
        "replicate",
        name="Replicate",
        api_key="r8-secret-token",
        base_url="https://api.replicate.com/v1",
    )
    replicate_client = _FakeClient(
        lambda *_args: _FakeResponse(401, text="r8-secret-token")
    )
    with pytest.raises(ApiDiscoveryError) as excinfo:
        ReplicateAdapter().discover(replicate_client, replicate_cfg, timeout=5.0)
    assert excinfo.value.status_code == 401
    assert "Replicate: authentication failed" in excinfo.value.message
    assert "r8-secret-token" not in excinfo.value.message

    breeze_cfg = _provider_cfg(
        "breeze-api",
        name="",
        api_key="breeze-secret",
        base_url="https://api.breezeblue.ai",
    )
    breeze_client = _FakeClient(
        lambda *_args: _FakeResponse(500, text="breeze-secret server exploded")
    )
    with pytest.raises(ApiDiscoveryError) as excinfo:
        BreezeApiAdapter().discover(breeze_client, breeze_cfg, timeout=5.0)
    assert excinfo.value.status_code == 500
    assert "BreezeBlue: provider server error" in excinfo.value.message
    assert "breeze-secret" not in excinfo.value.message


def test_replicate_synthesize_http_error_uses_friendly_message() -> None:
    cfg = _provider_cfg(
        "replicate",
        name="Replicate",
        api_key="r8-secret-token",
        base_url="https://api.replicate.com/v1",
    )
    client = _FakeClient(
        lambda *_args: _FakeResponse(
            400,
            text='{"detail": "bad request r8-secret-token"}',
        )
    )
    with pytest.raises(EngineError) as excinfo:
        ReplicateAdapter().synthesize_chunk(
            client,
            cfg,
            model_id="owner/model:version",
            voice_id="alloy",
            text="Hello",
            speed=1.0,
        )
    message = str(excinfo.value)
    assert "Replicate: bad request" in message
    assert "(HTTP 400)" in message
    assert "r8-secret-token" not in message


def test_test_api_provider_keeps_env_reference_restriction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client_created = {"called": False}

    def fail_client(*_args: Any, **_kwargs: Any) -> Any:
        client_created["called"] = True
        raise AssertionError("no HTTP client should be created for rejected env refs")

    monkeypatch.setenv("PROVIDER_ENV_KEY", "sk-env-secret")
    monkeypatch.setattr(api_providers.httpx, "Client", fail_client)
    result = run_provider_test(
        "https://api.openai.com/v1",
        "{env:PROVIDER_ENV_KEY}",
        adapter_id="openai-compatible",
        provider_name="OpenAI",
    )
    assert result["ok"] is False
    assert "Environment variable references are not allowed" in result["message"]
    assert client_created["called"] is False


def test_test_api_provider_allow_env_references_resolves_and_scrubs_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PROVIDER_ENV_KEY", "sk-env-secret")
    seen_headers: List[Dict[str, str]] = []

    def fake_get(self, url, headers=None, **kwargs):  # noqa: ANN001
        seen_headers.append(dict(headers or {}))
        if str(url).endswith("/v1/models"):
            return _FakeResponse(200, json_payload={"data": [{"id": "tts-1"}]})
        return _FakeResponse(404, text="no voices")

    monkeypatch.setattr(httpx.Client, "get", fake_get)
    result = run_provider_test(
        "https://api.openai.com/v1",
        "{env:PROVIDER_ENV_KEY}",
        adapter_id="openai-compatible",
        preset="openai",
        provider_name="OpenAI",
        allow_env_references=True,
    )
    assert result["ok"] is True
    assert any(
        headers.get("Authorization") == "Bearer sk-env-secret"
        for headers in seen_headers
    )

    header_secret = "custom-header-secret-9876"

    def failing_get(self, url, headers=None, **kwargs):  # noqa: ANN001
        return _FakeResponse(401, text=f'{{"detail": "bad {header_secret}"}}')

    monkeypatch.setattr(httpx.Client, "get", failing_get)
    failed = run_provider_test(
        "https://api.openai.com/v1",
        "sk-provider-key",
        headers={"X-Custom-Auth": header_secret},
        adapter_id="openai-compatible",
        provider_name="OpenAI",
    )
    assert failed["ok"] is False
    assert "authentication failed" in failed["message"]
    assert header_secret not in failed["message"]
    assert "***" in failed["message"]
