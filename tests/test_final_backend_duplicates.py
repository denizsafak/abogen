"""Regression tests for final backend duplicate-code consolidation."""

from __future__ import annotations

import io
import sys
import wave
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pytest
import soundfile as sf

import abogen.domain.audio_decode as audio_decode
import abogen.domain.cloned_voices as cloned_voices
import abogen.tts_plugin.api_providers as api_providers
from abogen.domain import url_guard
from abogen.tts_plugin import utils as plugin_utils
from abogen.tts_plugin.errors import EngineError, ModelLoadError


def _wav_bytes(
    sample_rate: int = 24000,
    seconds: float = 0.1,
    channels: int = 1,
    subtype: str = "PCM_16",
) -> bytes:
    frames = max(1, int(round(sample_rate * seconds)))
    t = np.arange(frames, dtype=np.float32) / float(sample_rate)
    mono = (0.2 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    data: Any = mono if channels == 1 else np.stack([mono for _ in range(channels)], axis=1)
    buf = io.BytesIO()
    sf.write(buf, data, sample_rate, format="WAV", subtype=subtype)
    return buf.getvalue()


def _pcm_wav_bytes(samples: np.ndarray, sample_rate: int, width: int) -> bytes:
    """Build a WAV payload without soundfile for stdlib fallback tests."""
    data = np.asarray(samples, dtype=np.float64)
    if data.ndim == 1:
        data = data[:, None]
    channels = int(data.shape[1])
    flat = data.reshape(-1)
    if width == 1:
        raw = np.clip(np.round(flat * 127.0) + 128.0, 0, 255).astype(np.uint8).tobytes()
    elif width == 2:
        raw = np.clip(np.round(flat * 32768.0), -32768, 32767).astype("<i2").tobytes()
    elif width == 3:
        ints = np.clip(
            np.round(flat * 8388608.0), -8388608, 8388607
        ).astype(np.int32)
        raw = (
            np.stack(
                [(ints >> 0) & 0xFF, (ints >> 8) & 0xFF, (ints >> 16) & 0xFF],
                axis=1,
            )
            .astype(np.uint8)
            .reshape(-1)
            .tobytes()
        )
    else:
        raw = (
            np.clip(np.round(flat * 2147483648.0), -2147483648, 2147483647)
            .astype("<i4")
            .tobytes()
        )
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(width)
        handle.setframerate(sample_rate)
        handle.writeframes(raw)
    return buf.getvalue()


class _FakeProc:
    def __init__(self, out: bytes = b"", err: bytes = b"", returncode: int = 0) -> None:
        self.out = out
        self.err = err
        self.returncode = returncode
        self.cmd: List[str] = []
        self.communicate_input: Any = None
        self.timeout: Any = None
        self.killed = False
        self.waited = False

    def communicate(self, input: Any = None, timeout: Any = None) -> tuple[bytes, bytes]:
        self.communicate_input = input
        self.timeout = timeout
        return self.out, self.err

    def kill(self) -> None:
        self.killed = True

    def wait(self) -> None:
        self.waited = True


def _install_fake_ffmpeg(
    monkeypatch: pytest.MonkeyPatch,
    *,
    out: bytes = b"",
    err: bytes = b"",
    returncode: int = 0,
) -> List[_FakeProc]:
    created: List[_FakeProc] = []

    def factory(cmd: List[str], **_kwargs: Any) -> _FakeProc:
        proc = _FakeProc(out=out, err=err, returncode=returncode)
        proc.cmd = list(cmd)
        created.append(proc)
        return proc

    monkeypatch.setattr(audio_decode.subprocess, "Popen", factory)
    return created


# ---------------------------------------------------------------------------
# Cloned voice reference decoding
# ---------------------------------------------------------------------------


def test_cloned_decode_matches_shared_helper_at_24k_mono() -> None:
    wav = _wav_bytes(sample_rate=44100, seconds=0.1, channels=2)
    shared = audio_decode.decode_audio_to_mono(
        wav, cloned_voices.CLONE_SAMPLE_RATE
    )
    decoded, sample_rate = cloned_voices._decode_audio_to_mono_24k(
        wav, filename="reference.wav"
    )
    assert sample_rate == cloned_voices.CLONE_SAMPLE_RATE == 24000
    assert decoded.dtype == np.float32
    assert decoded.ndim == 1
    assert decoded.flags["C_CONTIGUOUS"]
    np.testing.assert_array_equal(decoded, shared)


def test_cloned_decode_delegates_to_shared_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: Dict[str, Any] = {}

    def fake_decode(source: Any, target_rate: int, **kwargs: Any) -> np.ndarray:
        seen["source"] = source
        seen["target_rate"] = target_rate
        seen["kwargs"] = kwargs
        return np.zeros(4, dtype=np.float32)

    monkeypatch.setattr(cloned_voices, "decode_audio_to_mono", fake_decode)
    samples, sample_rate = cloned_voices._decode_audio_to_mono_24k(
        b"encoded", filename="clip.m4a"
    )
    assert samples.shape == (4,)
    assert sample_rate == 24000
    assert seen["source"] == b"encoded"
    assert seen["target_rate"] == 24000
    assert seen["kwargs"]["ffmpeg_timeout"] == 30.0
    assert seen["kwargs"]["ffmpeg_path_check"] is True
    assert seen["kwargs"]["ffmpeg_bootstrap"] is False


def test_cloned_decode_ffmpeg_fallback_preserves_output_and_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        sf,
        "read",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("unsupported")),
    )
    samples = np.array([0.25, -0.5], dtype=np.float32)
    created = _install_fake_ffmpeg(monkeypatch, out=samples.tobytes())
    monkeypatch.setattr(audio_decode.shutil, "which", lambda _name: "/usr/bin/ffmpeg")

    decoded, sample_rate = cloned_voices._decode_audio_to_mono_24k(
        b"encoded audio", filename="clip.m4a"
    )

    assert sample_rate == 24000
    assert decoded.dtype == np.float32
    assert decoded.flags.writeable
    np.testing.assert_array_equal(decoded, samples)
    proc = created[-1]
    assert proc.communicate_input == b"encoded audio"
    assert proc.timeout == 30.0
    assert proc.cmd[proc.cmd.index("-ar") + 1] == "24000"
    assert proc.cmd[proc.cmd.index("-ac") + 1] == "1"


def test_cloned_decode_preserves_exact_error_messages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError) as excinfo:
        cloned_voices._decode_audio_to_mono_24k(b"")
    assert str(excinfo.value) == "Reference audio file is empty."

    monkeypatch.setattr(
        sf,
        "read",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("unsupported")),
    )
    monkeypatch.setattr(audio_decode.shutil, "which", lambda _name: None)
    with pytest.raises(ValueError) as excinfo:
        cloned_voices._decode_audio_to_mono_24k(b"encoded")
    assert str(excinfo.value) == (
        "Could not decode audio file directly and FFmpeg is unavailable to transcode it."
    )

    monkeypatch.setattr(audio_decode.shutil, "which", lambda _name: "ffmpeg")
    _install_fake_ffmpeg(monkeypatch, out=b"", err=b"bad stream", returncode=1)
    with pytest.raises(ValueError) as excinfo:
        cloned_voices._decode_audio_to_mono_24k(b"encoded")
    assert str(excinfo.value) == "Unsupported or corrupted audio recording."

    monkeypatch.setattr(
        cloned_voices,
        "decode_audio_to_mono",
        lambda *_args, **_kwargs: np.empty(0, dtype=np.float32),
    )
    with pytest.raises(ValueError) as excinfo:
        cloned_voices._decode_audio_to_mono_24k(b"encoded")
    assert str(excinfo.value) == "Reference audio contains no audio frames."


def test_cloned_decode_treats_zero_sample_rate_as_no_frames(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        audio_decode,
        "_read_with_soundfile",
        lambda _source: (np.ones(4, dtype=np.float32), 0),
    )
    with pytest.raises(ValueError) as excinfo:
        cloned_voices._decode_audio_to_mono_24k(b"encoded")
    assert str(excinfo.value) == "Reference audio contains no audio frames."


# ---------------------------------------------------------------------------
# Shared API provider URL and header helpers
# ---------------------------------------------------------------------------


def test_api_provider_url_and_header_helpers_use_url_guard() -> None:
    assert api_providers.join_api_url is url_guard.join_api_url
    assert api_providers.with_bearer_auth is url_guard.with_bearer_auth

    assert (
        api_providers._build_url("https://api.example.com/v1", "/v1/audio/speech")
        == "https://api.example.com/v1/audio/speech"
    )
    assert (
        api_providers._build_url("https://api.example.com", "v1/models")
        == "https://api.example.com/v1/models"
    )
    with pytest.raises(ValueError) as excinfo:
        api_providers._build_url("   ", "v1/models")
    assert str(excinfo.value) == "Base URL is required"


def test_api_provider_headers_keep_custom_headers_and_default_accept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = api_providers._build_headers(
        "  sk-test-secret  ",
        {" X-Custom ": "custom-value", "   ": "ignored"},
    )
    assert headers == {
        "Content-Type": "application/json",
        "Accept": "application/json, audio/wav, audio/mpeg, application/octet-stream",
        "X-Custom": "custom-value",
        "Authorization": "Bearer sk-test-secret",
    }

    existing = api_providers._build_headers(
        "sk-test-secret", {"AUTHORIZATION": "Bearer custom"}
    )
    assert existing["AUTHORIZATION"] == "Bearer custom"
    assert "Authorization" not in existing
    assert "Authorization" not in api_providers._build_headers("  ", {})

    monkeypatch.setenv("API_TEST_HEADER_SECRET", "header-secret")
    env_headers = api_providers._build_headers(
        "", {"X-Env": "{env:API_TEST_HEADER_SECRET}"}
    )
    assert env_headers["X-Env"] == "header-secret"


# ---------------------------------------------------------------------------
# Shared plugin WAV decoding and mono coercion helpers
# ---------------------------------------------------------------------------


def test_shared_plugin_wav_helpers_decode_bytes_and_file(tmp_path: Path) -> None:
    wav = _wav_bytes(sample_rate=16000, seconds=0.1, channels=2)
    audio, sample_rate = plugin_utils.decode_wav_bytes(wav)
    assert sample_rate == 16000
    assert audio.dtype == np.float32
    assert audio.ndim == 1
    assert audio.flags["C_CONTIGUOUS"]
    raw, raw_rate = sf.read(io.BytesIO(wav), dtype="float32", always_2d=False)
    assert raw_rate == 16000
    np.testing.assert_allclose(audio, raw.mean(axis=1), rtol=0, atol=1e-6)

    path = tmp_path / "stereo.wav"
    path.write_bytes(wav)
    file_audio, file_rate = plugin_utils.decode_wav_file(path)
    assert file_rate == 16000
    np.testing.assert_array_equal(file_audio, audio)


def test_shared_plugin_wav_helpers_fallback_to_wave_when_soundfile_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    samples = np.array(
        [[0.5, 0.0], [0.25, 0.0], [0.125, 0.0], [-0.5, 0.0]],
        dtype=np.float32,
    )
    expected = samples.mean(axis=1)
    wav16 = _pcm_wav_bytes(samples, 16000, 2)
    path16 = tmp_path / "fallback16.wav"
    path16.write_bytes(wav16)
    wav24 = _pcm_wav_bytes(samples, 16000, 3)

    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "soundfile", None)
        bytes_audio, bytes_rate = plugin_utils.decode_wav_bytes(wav16)
        file_audio, file_rate = plugin_utils.decode_wav_file(path16)
        audio24, rate24 = plugin_utils.decode_wav_bytes(wav24, channel_axis=None)

    assert bytes_rate == file_rate == rate24 == 16000
    np.testing.assert_allclose(bytes_audio, expected, rtol=0, atol=1e-4)
    np.testing.assert_allclose(file_audio, expected, rtol=0, atol=1e-4)
    np.testing.assert_allclose(audio24, expected, rtol=0, atol=1e-4)


def test_plugin_audio_coercion_handles_tensors_and_integer_pcm() -> None:
    class _FakeTensor:
        def __init__(self, array: np.ndarray) -> None:
            self.array = array

        def detach(self) -> "_FakeTensor":
            return self

        def cpu(self) -> "_FakeTensor":
            return self

        def numpy(self) -> np.ndarray:
            return self.array

    stereo = _FakeTensor(
        np.array([[0.2, 0.4], [0.4, 0.2]], dtype=np.float32)
    )
    mono = plugin_utils.coerce_mono_audio(stereo)
    assert mono.dtype == np.float32
    assert mono.shape == (2,)
    np.testing.assert_allclose(mono, [0.3, 0.3])

    floats = plugin_utils.to_float32_audio(np.array([32767, -32768], dtype=np.int16))
    assert floats.dtype == np.float32
    np.testing.assert_allclose(floats, [32767 / 32768.0, -1.0])


def test_breeze_wav_decode_uses_shared_helper_and_preserves_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from plugins.breeze_tts_2 import engine as breeze

    assert breeze.decode_wav_bytes is plugin_utils.decode_wav_bytes

    wav = _wav_bytes(sample_rate=16000, seconds=0.1, channels=2)
    audio, sample_rate = breeze._decode_wav_bytes(wav)
    assert sample_rate == 16000
    assert audio.dtype == np.float32
    assert audio.ndim == 1

    with pytest.raises(ModelLoadError) as excinfo:
        breeze._decode_wav_bytes(b"")
    assert str(excinfo.value) == "The audio.cpp server returned empty audio."

    monkeypatch.setattr(
        sf,
        "read",
        lambda *_args, **_kwargs: (np.ones((2, 2), dtype=np.float32), 0),
    )
    fallback, fallback_rate = breeze._decode_wav_bytes(b"data")
    assert fallback_rate == breeze.BREEZE_SAMPLE_RATE == 24000
    assert fallback.shape == (2,)

    wav24 = _pcm_wav_bytes(
        np.array([[0.5, 0.0], [0.25, 0.0]], dtype=np.float32), 16000, 3
    )
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "soundfile", None)
        with pytest.raises(ModelLoadError) as excinfo:
            breeze._decode_wav_bytes(wav24)
    assert str(excinfo.value) == "Unsupported WAV sample width: 3"


def test_index_tts_wav_read_uses_shared_helper_without_stdlib_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from plugins.index_tts import engine as index

    assert index.decode_wav_file is plugin_utils.decode_wav_file

    wav = _wav_bytes(sample_rate=16000, seconds=0.1, channels=2)
    path = tmp_path / "output.wav"
    path.write_bytes(wav)
    audio, sample_rate = index._read_wav(path)
    raw, _ = sf.read(io.BytesIO(wav), dtype="float32", always_2d=False)
    assert sample_rate == 16000
    assert audio.dtype == np.float32
    assert audio.shape == raw.mean(axis=1).shape
    np.testing.assert_allclose(audio, raw.mean(axis=1), rtol=0, atol=1e-6)

    monkeypatch.setattr(
        sf,
        "read",
        lambda *_args, **_kwargs: (np.ones((2, 2), dtype=np.float32), 0),
    )
    zero_rate_audio, zero_rate = index._read_wav(path)
    assert zero_rate == 0
    assert zero_rate_audio.shape == (2,)

    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "soundfile", None)
        with pytest.raises(ImportError):
            index._read_wav(path)


def test_moss_wav_read_and_mono_helpers_use_shared_utils(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from plugins.moss_tts_nano import engine as moss

    assert moss._downmix_to_mono is plugin_utils.coerce_mono_audio
    assert moss._to_float_array is plugin_utils.to_float32_audio

    wav = _wav_bytes(sample_rate=16000, seconds=0.1, channels=2)
    path = tmp_path / "moss.wav"
    path.write_bytes(wav)
    audio, sample_rate = moss._read_wave_file(path)
    raw, _ = sf.read(io.BytesIO(wav), dtype="float32", always_2d=False)
    assert sample_rate == 16000
    assert audio.dtype == np.float32
    np.testing.assert_allclose(audio, raw.mean(axis=1), rtol=0, atol=1e-6)

    samples = np.array([[0.5, 0.0], [0.25, 0.0], [0.125, 0.0]], dtype=np.float32)
    wav24 = _pcm_wav_bytes(samples, 16000, 3)
    path24 = tmp_path / "moss24.wav"
    path24.write_bytes(wav24)
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "soundfile", None)
        fallback, fallback_rate = moss._read_wave_file(path24)
    assert fallback_rate == 16000
    np.testing.assert_allclose(
        fallback, samples.mean(axis=1), rtol=0, atol=1e-4
    )

    class _FakeWaveHandle:
        def __enter__(self) -> "_FakeWaveHandle":
            return self

        def __exit__(self, *_exc: Any) -> bool:
            return False

        def getnchannels(self) -> int:
            return 1

        def getsampwidth(self) -> int:
            return 5

        def getframerate(self) -> int:
            return 16000

        def getnframes(self) -> int:
            return 0

        def readframes(self, _frames: int) -> bytes:
            return b""

    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, "soundfile", None)
        patch.setattr(plugin_utils.wave, "open", lambda *_a, **_k: _FakeWaveHandle())
        with pytest.raises(EngineError) as excinfo:
            moss._read_wave_file(path24)
    assert str(excinfo.value) == "Unsupported WAV sample width: 5 bytes"


def test_moss_wav_read_preserves_zero_sample_rate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from plugins.moss_tts_nano import engine as moss

    path = tmp_path / "zero.wav"
    path.write_bytes(_wav_bytes(sample_rate=16000, seconds=0.01))
    monkeypatch.setattr(
        sf,
        "read",
        lambda *_args, **_kwargs: (np.ones((2, 1), dtype=np.float32), 0),
    )
    audio, sample_rate = moss._read_wave_file(path)
    assert sample_rate == 0
    assert audio.shape == (2,)
