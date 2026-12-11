"""Global speech-speed mapping shared by every engine (Phase B2).

The one global ``speed`` setting (0.5-3.0) is split per engine: the part
inside the engine's native range goes to its speed parameter, the
remainder becomes a pitch-preserving tempo.
"""

from __future__ import annotations

import shutil

import numpy as np
import pytest

from abogen.tts_plugin.speed import apply_tempo, clamp_speed, split_speed


def test_clamp_speed_bounds_and_bad_values() -> None:
    assert clamp_speed(1.25, 0.5, 2.0) == 1.25
    assert clamp_speed(9.0, 0.5, 2.0) == 2.0
    assert clamp_speed(0.1, 0.5, 2.0) == 0.5
    assert clamp_speed("fast", 0.5, 2.0) == 1.0
    assert clamp_speed(None, 0.5, 2.0) == 1.0
    assert clamp_speed(float("nan"), 0.5, 2.0) == 1.0


def test_split_speed_inside_native_range_is_pure_native() -> None:
    native, residual = split_speed(1.5, (0.5, 2.0))
    assert native == pytest.approx(1.5)
    assert residual == pytest.approx(1.0)


def test_split_speed_above_native_range_uses_tempo_remainder() -> None:
    native, residual = split_speed(2.5, (0.5, 2.0))
    assert native == pytest.approx(2.0)
    assert residual == pytest.approx(1.25)
    assert native * residual == pytest.approx(2.5)


def test_split_speed_below_native_range_uses_tempo_remainder() -> None:
    native, residual = split_speed(0.5, (0.7, 2.0))
    assert native == pytest.approx(0.7)
    assert native * residual == pytest.approx(0.5)


def test_split_speed_without_native_control_is_all_tempo() -> None:
    native, residual = split_speed(1.8, None)
    assert native == 1.0
    assert residual == pytest.approx(1.8)


def test_split_speed_clamps_to_global_range_first() -> None:
    native, residual = split_speed(99.0, (0.5, 2.0))
    assert native * residual == pytest.approx(3.0)


def test_apply_tempo_noop_near_one_and_empty() -> None:
    samples = np.ones(1000, dtype="float32")
    assert apply_tempo(samples, 1.0, 24000) is samples
    empty = np.zeros(0, dtype="float32")
    assert apply_tempo(empty, 2.0, 24000) is empty


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_apply_tempo_changes_length_with_real_ffmpeg() -> None:
    samples = np.sin(np.linspace(0, 100, 24000)).astype("float32")  # 1s at 24kHz
    faster = apply_tempo(samples, 2.0, 24000)
    assert 10000 < faster.size < 14000
    slower = apply_tempo(samples, 0.5, 24000)
    assert 40000 < slower.size < 56000
    # Factors below a single atempo stage's range are chained.
    very_slow = apply_tempo(samples, 0.25, 24000)
    assert very_slow.size > slower.size
