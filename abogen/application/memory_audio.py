"""In-memory audio encoding helpers shared by preview, live listening, and ephemeral TTS."""

from __future__ import annotations

import io
from typing import Any

import numpy as np
import soundfile as sf


def _apply_cosine_fades(
    arr: np.ndarray,
    sample_rate: int,
    *,
    fade_in_ms: float = 5.0,
    fade_out_ms: float = 8.0,
) -> np.ndarray:
    """Apply smooth raised-cosine fade-in/out ramps to eliminate boundary clicks."""
    out = np.array(arr, dtype=np.float32, copy=True)
    length = out.shape[0]
    if length <= 1:
        return out
    rate = max(8000, int(sample_rate or 24000))
    fade_in_n = min(max(0, int(round(rate * (fade_in_ms / 1000.0)))), length // 4)
    fade_out_n = min(max(0, int(round(rate * (fade_out_ms / 1000.0)))), length // 4)
    if fade_in_n > 1:
        t = np.linspace(0.0, np.pi, fade_in_n, dtype=np.float32)
        out[:fade_in_n] *= 0.5 * (1.0 - np.cos(t))
    elif fade_in_n == 1:
        out[0] = 0.0
    if fade_out_n > 1:
        t = np.linspace(0.0, np.pi, fade_out_n, dtype=np.float32)
        out[-fade_out_n:] *= 0.5 * (1.0 + np.cos(t))
    elif fade_out_n == 1:
        out[-1] = 0.0
    return out


def polish_sentence_pcm(
    samples: Any,
    sample_rate: int = 24000,
    *,
    fade_in_ms: float = 5.0,
    fade_out_ms: float = 8.0,
    tail_silence_ms: float = 120.0,
) -> np.ndarray:
    """Sanitize, de-click, and pad a sentence PCM clip for seamless playback.

    Replaces non-finite values with zeros, clips peaks inside ``[-0.999, 0.999]``,
    applies short raised-cosine fades at both ends to prevent DC-step pops, and
    appends a brief silent tail so back-to-back sentences breathe naturally.
    """
    rate = max(8000, int(sample_rate or 24000))
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return np.zeros(0, dtype=np.float32)
    arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
    arr = np.clip(arr, -0.999, 0.999)
    arr = _apply_cosine_fades(arr, rate, fade_in_ms=fade_in_ms, fade_out_ms=fade_out_ms)
    pad = max(0, int(round(rate * (tail_silence_ms / 1000.0))))
    if pad > 0:
        arr = np.concatenate([arr, np.zeros(pad, dtype=np.float32)])
    return np.ascontiguousarray(arr, dtype=np.float32)


def encode_pcm_to_wav_bytes(samples: Any, sample_rate: int = 24000) -> bytes:
    """Encode a 1D PCM sample array directly to WAV bytes in memory.

    Never touches disk or cache folders.
    """
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
    arr = np.clip(arr, -0.999, 0.999)
    rate = max(8000, int(sample_rate or 24000))
    buf = io.BytesIO()
    sf.write(buf, arr, rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


__all__ = ["encode_pcm_to_wav_bytes", "polish_sentence_pcm"]
