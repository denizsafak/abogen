"""Shared audio decoding helpers.

Decodes encoded audio bytes or files into mono float32 samples at a target
sample rate. The primary decoder is soundfile; encoded payloads that
soundfile cannot parse can optionally fall back to ffmpeg. All rate
conversion goes through :func:`abogen.domain.audio_buffer.resample_audio_array`
so every backend uses the same anti-aliased resampler.
"""

from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path
from typing import Any, Union

import numpy as np

from abogen.domain.audio_buffer import resample_audio_array

AudioSource = Union[bytes, bytearray, memoryview, str, Path]


class AudioDecodeError(RuntimeError):
    """Raised when the ffmpeg fallback cannot decode an audio payload."""


class AudioDecodeUnavailableError(AudioDecodeError):
    """Raised when ffmpeg is required for decoding but is not available."""


def _is_byte_source(source: Any) -> bool:
    return isinstance(source, (bytes, bytearray, memoryview))


def _read_with_soundfile(source: AudioSource) -> tuple[np.ndarray, int]:
    import soundfile as sf

    if _is_byte_source(source):
        data, sample_rate = sf.read(
            io.BytesIO(bytes(source)),
            dtype="float32",
            always_2d=False,
        )
    else:
        data, sample_rate = sf.read(
            str(source),
            dtype="float32",
            always_2d=False,
        )
    return data, int(sample_rate or 0)


def _decode_with_ffmpeg(
    source: AudioSource,
    target_rate: int,
    *,
    timeout: float,
    error_prefix: str,
    bootstrap: bool = True,
    check_path: bool = False,
) -> np.ndarray:
    if bootstrap:
        try:
            from abogen.domain.audio_sink import _ensure_ffmpeg

            _ensure_ffmpeg()
        except Exception:
            pass

    if check_path and shutil.which("ffmpeg") is None:
        raise AudioDecodeUnavailableError(
            f"{error_prefix}: ffmpeg is unavailable to decode the audio"
        )

    is_bytes = _is_byte_source(source)
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        "pipe:0" if is_bytes else str(source),
        "-f",
        "f32le",
        "-ar",
        str(target_rate),
        "-ac",
        "1",
        "pipe:1",
    ]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        raise AudioDecodeUnavailableError(
            f"{error_prefix}: ffmpeg is unavailable to decode the audio"
        ) from exc
    input_bytes = bytes(source) if is_bytes else None
    try:
        out, err = proc.communicate(input=input_bytes, timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise AudioDecodeError(f"{error_prefix}: ffmpeg timed out")
    if proc.returncode != 0 or not out:
        # ffmpeg prints its banner first; the actual failure reason is at the
        # tail of stderr, so surface the end, not the start.
        err_text = err.decode("utf-8", "ignore").strip()
        detail = err_text[-300:] if err_text else "empty response"
        raise AudioDecodeError(f"{error_prefix}: {detail}")
    audio = np.frombuffer(out, dtype="<f4")
    return np.ascontiguousarray(audio, dtype=np.float32).copy()


def _to_mono_target_rate(
    samples: Any,
    sample_rate: int,
    target_rate: int,
) -> np.ndarray:
    audio = np.asarray(samples, dtype=np.float32)
    if audio.ndim > 1:
        audio = audio.mean(axis=1, dtype=np.float32)
    audio = audio.reshape(-1)
    if audio.size == 0 or int(sample_rate or 0) <= 0:
        return np.ascontiguousarray(audio[:0], dtype=np.float32)
    source_rate = int(sample_rate)
    if source_rate != target_rate:
        audio = resample_audio_array(audio, source_rate, target_rate)
    return np.ascontiguousarray(audio, dtype=np.float32)


def decode_audio_to_mono(
    source: AudioSource,
    target_rate: int,
    *,
    ffmpeg_fallback: bool = True,
    ffmpeg_timeout: float = 600.0,
    error_prefix: str = "Failed to decode audio",
    ffmpeg_bootstrap: bool = True,
    ffmpeg_path_check: bool = False,
) -> np.ndarray:
    """Decode ``source`` into mono float32 samples at ``target_rate``.

    ``source`` may be encoded audio bytes or a path to an audio file. When
    soundfile fails and ``ffmpeg_fallback`` is true, ffmpeg decodes the
    payload (raising :class:`AudioDecodeError` with ``error_prefix`` on
    failure, or :class:`AudioDecodeUnavailableError` when ffmpeg cannot be
    launched). Callers that prefer their own fallback can disable the ffmpeg
    path and handle the original soundfile exception.

    ``ffmpeg_bootstrap`` allows trying the shared ffmpeg bootstrap step;
    callers that want a strict PATH-only fallback (and a dedicated
    unavailable error when it is missing) can disable it and enable
    ``ffmpeg_path_check``.
    """
    if target_rate <= 0:
        raise ValueError("target_rate must be positive")
    try:
        data, sample_rate = _read_with_soundfile(source)
    except Exception:
        if not ffmpeg_fallback:
            raise
        return _decode_with_ffmpeg(
            source,
            int(target_rate),
            timeout=ffmpeg_timeout,
            error_prefix=error_prefix,
            bootstrap=ffmpeg_bootstrap,
            check_path=ffmpeg_path_check,
        )
    return _to_mono_target_rate(data, sample_rate, int(target_rate))


__all__ = [
    "AudioDecodeError",
    "AudioDecodeUnavailableError",
    "decode_audio_to_mono",
]
