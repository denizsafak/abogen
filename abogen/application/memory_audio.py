"""In-memory audio encoding helpers shared by preview, live listening, and ephemeral TTS."""

from __future__ import annotations

import io
from typing import Any

import numpy as np
import soundfile as sf


def encode_pcm_to_wav_bytes(samples: Any, sample_rate: int = 24000) -> bytes:
    """Encode a 1D PCM sample array directly to WAV bytes in memory.

    Never touches disk or cache folders.
    """
    arr = np.asarray(samples, dtype=np.float32).reshape(-1)
    rate = max(8000, int(sample_rate or 24000))
    buf = io.BytesIO()
    sf.write(buf, arr, rate, format="WAV")
    return buf.getvalue()


__all__ = ["encode_pcm_to_wav_bytes"]
