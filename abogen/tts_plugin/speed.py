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
import os
import shutil
import subprocess
import threading
from typing import List, Optional, Sequence, Tuple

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


def _tempo_filter(tempo: float) -> str:
    """Return a chained FFmpeg atempo filter string for ``tempo``."""
    stages: list[float] = []
    remaining = tempo
    while remaining < 0.5:
        stages.append(0.5)
        remaining /= 0.5
    stages.append(remaining)
    return ",".join(f"atempo={s:.5f}" for s in stages)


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
    filt = _tempo_filter(tempo)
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


def apply_tempo_many(
    parts: Sequence[np.ndarray], tempo: float, sample_rate: int
) -> List[np.ndarray]:
    """Apply the same runtime tempo to several segments with one FFmpeg call.

    Each segment is filtered independently in a single ``filter_complex``
    graph and streamed to its own pipe, so segment boundaries and order stay
    identical to calling :func:`apply_tempo` per segment without one process
    spawn per segment. Falls back to per-segment calls on unsupported hosts or
    any FFmpeg failure.
    """
    items = list(parts)
    if not items:
        return []
    if abs(tempo - 1.0) < 0.01:
        return items
    if len(items) == 1:
        return [apply_tempo(items[0], tempo, sample_rate)]
    active = [idx for idx, part in enumerate(items) if np.asarray(part).size > 0]
    if len(active) <= 1:
        return [
            apply_tempo(part, tempo, sample_rate) if part.size else part
            for part in items
        ]
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        _log.warning(
            "FFmpeg not found; speech speed %.2fx not applied for this engine.",
            tempo,
        )
        return items
    # POSIX pipe-passing supports one draining pipe per segment. Keep the
    # graph bounded; very large segment counts can still use the safe loop.
    if os.name == "nt" or len(active) > 32:
        return [apply_tempo(part, tempo, sample_rate) for part in items]
    if any(np.asarray(items[idx]).ndim != 1 for idx in active):
        return [apply_tempo(part, tempo, sample_rate) for part in items]

    filt = _tempo_filter(tempo)
    read_fds: list[int] = []
    write_fds: list[int] = []
    filters: list[str] = []
    split_labels = "".join(f"[s{pos}]" for pos in range(len(active)))
    filters.append(f"[0:a]asplit={len(active)}{split_labels}")
    raw_chunks: list[bytes] = []
    starts: list[int] = []
    ends: list[int] = []
    cursor = 0
    for pos, idx in enumerate(active):
        samples = np.asarray(items[idx], dtype="<f4")
        starts.append(cursor)
        ends.append(cursor + int(samples.shape[0]))
        cursor += int(samples.shape[0])
        raw_chunks.append(samples.tobytes())
        filters.append(
            f"[s{pos}]atrim=start_sample={starts[-1]}:end_sample={ends[-1]},"
            f"asetpts=PTS-STARTPTS,{filt}[o{pos}]"
        )

    cmd = [
        ffmpeg,
        "-v",
        "error",
        "-f",
        "f32le",
        "-ar",
        str(sample_rate),
        "-ac",
        "1",
        "-i",
        "pipe:0",
        "-filter_complex",
        ";".join(filters),
    ]
    try:
        for pos in range(len(active)):
            read_fd, write_fd = os.pipe()
            os.set_inheritable(write_fd, True)
            read_fds.append(read_fd)
            write_fds.append(write_fd)
            cmd.extend(
                [
                    "-map",
                    f"[o{pos}]",
                    "-f",
                    "f32le",
                    "-ar",
                    str(sample_rate),
                    "-ac",
                    "1",
                    f"pipe:{write_fd}",
                ]
            )
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            pass_fds=tuple(write_fds),
        )
    except Exception:
        for fd in (*read_fds, *write_fds):
            try:
                os.close(fd)
            except OSError:
                pass
        return [apply_tempo(part, tempo, sample_rate) for part in items]

    for fd in write_fds:
        try:
            os.close(fd)
        except OSError:
            pass
    write_fds.clear()

    outputs: list[bytearray] = [bytearray() for _ in active]

    def _drain(pos: int, fd: int) -> None:
        try:
            while True:
                data = os.read(fd, 65536)
                if not data:
                    break
                outputs[pos].extend(data)
        except OSError:
            pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass

    readers = [
        threading.Thread(target=_drain, args=(pos, fd), daemon=True)
        for pos, fd in enumerate(read_fds)
    ]
    for thread in readers:
        thread.start()
    read_fds.clear()

    seconds = cursor / float(sample_rate or 24000)
    timeout = min(3600.0, 60.0 + seconds * 3.0)
    try:
        _, err = proc.communicate(input=b"".join(raw_chunks), timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        _log.warning("Could not apply speech speed %.2fx with FFmpeg: timed out", tempo)
        return [apply_tempo(part, tempo, sample_rate) for part in items]
    except Exception as exc:
        proc.kill()
        proc.wait()
        _log.warning(
            "Could not apply speech speed %.2fx with FFmpeg: %s", tempo, exc
        )
        return [apply_tempo(part, tempo, sample_rate) for part in items]
    finally:
        for thread in readers:
            thread.join(timeout=5.0)
    if proc.returncode != 0:
        _log.warning(
            "Could not apply speech speed %.2fx with FFmpeg: %s",
            tempo,
            (err or b"").decode("utf-8", "ignore").strip()[:300],
        )
        return [apply_tempo(part, tempo, sample_rate) for part in items]

    result = list(items)
    for pos, idx in enumerate(active):
        out = np.frombuffer(bytes(outputs[pos]), dtype="<f4")
        if out.size:
            result[idx] = out.astype("float32", copy=False)
    return result


__all__ = [
    "GLOBAL_SPEED_MAX",
    "GLOBAL_SPEED_MIN",
    "SpeedRange",
    "apply_tempo",
    "apply_tempo_many",
    "clamp_speed",
    "split_speed",
]
