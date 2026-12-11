"""Global speech speed mapping shared by every voice engine.

Speed is one global setting (``speed`` in the settings registry). Engines
never add their own speed setting; they only declare the range their
native speed control supports and this module maps the global value onto
it:

* the part of the requested speed the engine supports natively is passed
  to the engine (clamped to its real limits);
* any remainder (engines with a narrower range, or with no speed control
  at all) is applied afterwards as a pitch-preserving tempo change with
  FFmpeg ``atempo``. If FFmpeg is unavailable the audio is returned
  unchanged and a warning is logged, never an error.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from typing import Optional, Tuple

import numpy as np

_log = logging.getLogger("abogen.tts.speed")

#: Bounds of the global ``speed`` setting (mirrors the registry range).
GLOBAL_SPEED_MIN = 0.5
GLOBAL_SPEED_MAX = 3.0

SpeedRange = Optional[Tuple[float, float]]


def clamp_speed(speed: float, min_speed: float, max_speed: float) -> float:
    """Clamp ``speed`` into ``[min_speed, max_speed]``; bad values become 1.0."""
    try:
        value = float(speed)
    except (TypeError, ValueError):
        return 1.0
    if value != value:  # NaN
        return 1.0
    return max(min_speed, min(max_speed, value))


def split_speed(speed: float, native_range: SpeedRange) -> tuple[float, float]:
    """Split a global speed into ``(native_speed, residual_tempo)``.

    ``native_range`` is ``None`` for engines without a speed control. The
    product ``native_speed * residual_tempo`` equals the clamped global
    speed.
    """
    target = clamp_speed(speed, GLOBAL_SPEED_MIN, GLOBAL_SPEED_MAX)
    if native_range is None:
        return 1.0, target
    native = clamp_speed(target, native_range[0], native_range[1])
    return native, target / native if native else 1.0


def apply_tempo(samples: np.ndarray, tempo: float, sample_rate: int) -> np.ndarray:
    """Change playback tempo of mono float32 ``samples`` with FFmpeg ``atempo``.

    Returns ``samples`` unchanged when ``tempo`` is ~1.0 or FFmpeg cannot
    be used. A single ``atempo`` stage supports 0.5-100, so factors below
    0.5 are chained.
    """
    if abs(tempo - 1.0) < 0.01 or samples.size == 0:
        return samples
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        _log.warning("FFmpeg not found; speech speed %.2fx not applied for this engine.", tempo)
        return samples
    stages: list[float] = []
    remaining = tempo
    while remaining < 0.5:
        stages.append(0.5)
        remaining /= 0.5
    stages.append(remaining)
    filt = ",".join(f"atempo={s:.5f}" for s in stages)
    cmd = [
        ffmpeg, "-v", "error", "-f", "f32le", "-ar", str(sample_rate), "-ac", "1",
        "-i", "pipe:0", "-filter:a", filt, "-f", "f32le", "-ar", str(sample_rate),
        "-ac", "1", "pipe:1",
    ]
    try:
        proc = subprocess.run(
            cmd, input=np.asarray(samples, dtype="<f4").tobytes(),
            capture_output=True, timeout=120, check=True,
        )
        out = np.frombuffer(proc.stdout, dtype="<f4")
        return out.astype("float32", copy=False) if out.size else samples
    except Exception as exc:  # pragma: no cover - depends on host ffmpeg
        _log.warning("Could not apply speech speed %.2fx with FFmpeg: %s", tempo, exc)
        return samples


__all__ = [
    "GLOBAL_SPEED_MAX",
    "GLOBAL_SPEED_MIN",
    "SpeedRange",
    "apply_tempo",
    "clamp_speed",
    "split_speed",
]
