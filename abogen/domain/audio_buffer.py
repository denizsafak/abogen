"""Audio buffer operations for audiobook generation.

This module provides core audio buffer manipulation functions including:
- Silence generation
- Audio mixing
- Audio normalization
- Audio buffer resizing
"""

from __future__ import annotations

from typing import Optional

import numpy as np

# Standard sample rate used throughout the application
SAMPLE_RATE = 24000


def create_silence(duration_seconds: float, sample_rate: int = SAMPLE_RATE) -> np.ndarray:
    """Create a silence audio buffer.
    
    Args:
        duration_seconds: Duration of silence in seconds.
        sample_rate: Target sample rate in Hz (default SAMPLE_RATE).
        
    Returns:
        Numpy array of float32 zeros with length = duration_seconds * sample_rate.
        Returns empty array if duration is <= 0.
    """
    if duration_seconds <= 0:
        return np.array([], dtype="float32")
    
    rate = int(sample_rate or SAMPLE_RATE)
    samples = int(round(duration_seconds * rate))
    if samples <= 0:
        return np.array([], dtype="float32")
    
    return np.zeros(samples, dtype="float32")


def resample_audio_array(audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Resample float32 mono audio between sample rates with anti-aliasing."""
    arr = np.asarray(audio, dtype="float32").reshape(-1)
    if src_rate <= 0 or dst_rate <= 0 or src_rate == dst_rate or arr.size == 0:
        return arr

    try:
        from math import gcd
        from scipy.signal import resample_poly  # type: ignore[import-not-found]

        g = gcd(int(src_rate), int(dst_rate))
        up = int(dst_rate) // g
        down = int(src_rate) // g
        out = resample_poly(arr.astype("float64", copy=False), up, down)
        return out.astype("float32", copy=False)
    except Exception:
        pass

    ratio = dst_rate / float(src_rate)
    new_len = max(1, int(round(arr.size * ratio)))

    work = arr.astype("float64", copy=False)
    if dst_rate < src_rate:
        cutoff_norm = 0.90 * (dst_rate / float(src_rate)) * 0.5
        taps = 63
        half = taps // 2
        n = np.arange(-half, half + 1, dtype="float64")
        sinc = 2.0 * cutoff_norm * np.sinc(2.0 * cutoff_norm * n)
        window = np.hanning(taps)
        kernel = sinc * window
        kernel_sum = np.sum(kernel)
        if kernel_sum > 0:
            kernel /= kernel_sum
        work = np.convolve(work, kernel, mode="same")

    x_old = np.linspace(0.0, 1.0, num=work.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
    return np.interp(x_new, x_old, work).astype("float32", copy=False)


def mix_audio(
    target: np.ndarray,
    source: np.ndarray,
    start_sample: int,
    end_sample: Optional[int] = None,
) -> np.ndarray:
    """Mix source audio into target buffer at specified position.
    
    This performs additive mixing (target += source). The target buffer
    is extended if necessary to accommodate the source audio.
    
    Args:
        target: The target audio buffer to mix into.
        source: The source audio buffer to mix.
        start_sample: Starting sample index in target buffer.
        end_sample: Optional end sample index. If None, calculated from source length.
        
    Returns:
        The target buffer (possibly extended). If target was extended, returns new array.
    """
    if source.size == 0:
        return target
    
    if end_sample is None:
        end_sample = start_sample + len(source)
    
    # Extend target buffer if needed
    if end_sample > len(target):
        new_length = end_sample
        new_target = np.concatenate([
            target,
            np.zeros(new_length - len(target), dtype="float32")
        ])
        target = new_target
    
    # Perform the mix (additive)
    target[start_sample:end_sample] += source
    return target


def normalize_audio(
    audio: np.ndarray,
    target_peak: float = 1.0,
) -> np.ndarray:
    """Normalize audio buffer to prevent clipping.
    
    If the audio exceeds the target peak (default 1.0), it is scaled down
    proportionally to prevent distortion.
    
    Args:
        audio: Input audio buffer.
        target_peak: Target maximum amplitude (default 1.0).
        
    Returns:
        Normalized audio buffer (new array, original is not modified).
    """
    if audio.size == 0:
        return audio.copy()
    
    max_amplitude = float(np.abs(audio).max())
    
    if max_amplitude <= target_peak:
        return audio.copy()
    
    # Scale down to prevent clipping
    scale_factor = target_peak / max_amplitude
    return (audio * scale_factor).astype("float32")


def ensure_buffer_size(
    buffer: np.ndarray,
    min_samples: int,
) -> np.ndarray:
    """Ensure audio buffer is at least min_samples long.
    
    If buffer is shorter, it is extended with zeros.
    
    Args:
        buffer: Input audio buffer.
        min_samples: Minimum required length in samples.
        
    Returns:
        Buffer of at least min_samples length (new array if extended).
    """
    if len(buffer) >= min_samples:
        return buffer
    
    new_buffer = np.zeros(min_samples, dtype="float32")
    new_buffer[:len(buffer)] = buffer
    return new_buffer


def grow_audio_buffer(buffer: np.ndarray, min_samples: int) -> np.ndarray:
    """Grow an audio buffer geometrically while keeping existing samples.

    Unlike ``ensure_buffer_size`` (which allocates exactly ``min_samples``),
    this is intended for repeated appends: each growth doubles capacity so a
    long sequence of mixes stays linear instead of copying the whole buffer on
    every entry.
    """
    if len(buffer) >= min_samples:
        return buffer
    current = max(1, len(buffer))
    new_length = max(int(min_samples), current * 2)
    grown = np.zeros(new_length, dtype="float32")
    if len(buffer):
        grown[: len(buffer)] = buffer
    return grown


def concatenate_audio(*buffers: np.ndarray) -> np.ndarray:
    """Concatenate multiple audio buffers.
    
    Args:
        *buffers: Audio buffers to concatenate.
        
    Returns:
        Single concatenated audio buffer.
    """
    non_empty = [b for b in buffers if b.size > 0]
    if not non_empty:
        return np.array([], dtype="float32")
    return np.concatenate(non_empty)


def audio_duration(audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
    """Calculate duration of audio buffer in seconds.
    
    Args:
        audio: Audio buffer.
        sample_rate: Sample rate in Hz (default SAMPLE_RATE).
        
    Returns:
        Duration in seconds.
    """
    return len(audio) / sample_rate


def samples_for_duration(duration_seconds: float, sample_rate: int = SAMPLE_RATE) -> int:
    """Calculate number of samples for a given duration.
    
    Args:
        duration_seconds: Duration in seconds.
        sample_rate: Sample rate in Hz (default SAMPLE_RATE).
        
    Returns:
        Number of samples (rounded to nearest integer), or 0 if duration is <= 0.
    """
    if duration_seconds <= 0:
        return 0
    return int(round(duration_seconds * sample_rate))


def fit_audio_to_duration(
    audio: np.ndarray,
    target_duration: float,
    sample_rate: int = SAMPLE_RATE,
) -> np.ndarray:
    """Pad or trim audio to match target duration.

    Args:
        audio: Input audio buffer.
        target_duration: Desired duration in seconds.
        sample_rate: Sample rate in Hz.

    Returns:
        Audio buffer of exact length target_duration * sample_rate.
    """
    target_samples = int(target_duration * sample_rate)
    if len(audio) < target_samples:
        padding = np.zeros(target_samples - len(audio), dtype="float32")
        return np.concatenate([audio, padding])
    return audio[:target_samples]


def ffmpeg_time_stretch(
    audio: np.ndarray,
    speed_factor: float,
    sample_rate: int = SAMPLE_RATE,
) -> np.ndarray:
    """Time-stretch audio using FFmpeg's atempo filter.

    Args:
        audio: Input audio buffer (float32).
        speed_factor: Speed multiplier (>1.0 = faster).
        sample_rate: Sample rate in Hz.

    Returns:
        Time-stretched audio buffer.
    """
    import math
    import subprocess

    from abogen.domain.ffmpeg_setup import ensure_ffmpeg

    if speed_factor <= 1.0 or audio.size == 0:
        return audio

    ensure_ffmpeg()
    num_stages = max(1, int(math.ceil(math.log(speed_factor) / math.log(2.0))))
    tempo = speed_factor ** (1.0 / num_stages)
    filter_str = ",".join([f"atempo={tempo:.6f}"] * num_stages)

    proc = subprocess.Popen(
        [
            "ffmpeg", "-y",
            "-f", "f32le", "-ar", str(sample_rate), "-ac", "1",
            "-i", "pipe:0",
            "-filter:a", filter_str,
            "-f", "f32le", "-ar", str(sample_rate), "-ac", "1",
            "pipe:1",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    # Bounded wait: a hung ffmpeg must not pin the conversion forever.
    seconds = audio.size / float(sample_rate or 24000)
    timeout = min(3600.0, 60.0 + seconds * 3.0)
    try:
        out, _ = proc.communicate(input=audio.tobytes(), timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise RuntimeError("ffmpeg tempo conversion timed out")
    return np.frombuffer(out, dtype="float32")
