"""SuperTonic Pipeline - self-contained TTS pipeline for the plugin.

This module provides the SuperTonicPipeline class and supporting utilities
used by the SuperTonic plugin. It is independent of the legacy
abogen.tts_backends module.
"""

from __future__ import annotations

import ast
import logging
import os
import re
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

import numpy as np

logger = logging.getLogger(__name__)

SUPERTONIC_MODEL_NAME = "supertonic-3"
SUPERTONIC_HF_REPO = "supertone-oss-archive/supertonic-3"
SUPERTONIC_HF_REVISION = "aafc6e32416a594460b32413efc49d7fe4ce6d46"
SUPERTONIC_NATIVE_SAMPLE_RATE = 44100
SUPERTONIC_DEFAULT_STEPS = 8
SUPERTONIC_DEFAULT_SPEED = 1.05

#: GPU execution providers ONNX Runtime may ship, in preference order. Every
#: one this build supports is listed, so ONNX Runtime uses the fastest
#: available accelerator and falls back to the next one, and to the CPU last.
#: The same code covers NVIDIA CUDA, AMD ROCm, Windows DirectML, Apple Core ML
#: and Intel OpenVINO.
SUPERTONIC_GPU_PROVIDERS: tuple[str, ...] = (
    "CUDAExecutionProvider",
    "ROCMExecutionProvider",
    "DmlExecutionProvider",
    "CoreMLExecutionProvider",
    "OpenVINOExecutionProvider",
)
SUPERTONIC_CPU_PROVIDER = "CPUExecutionProvider"


def _ensure_float32_mono(wav: Any) -> np.ndarray:
    arr = np.asarray(wav, dtype="float32")
    if arr.ndim == 2:
        if arr.shape[0] == 1 and arr.shape[1] > 1:
            arr = arr.reshape(-1)
        else:
            arr = arr[:, 0]
    return arr.reshape(-1)


def _extract_scalar_duration(duration: Any) -> Optional[float]:
    """Safely extract a scalar duration in seconds from NumPy 1-D/0-D arrays or numbers."""
    if duration is None:
        return None
    try:
        arr = np.asarray(duration).reshape(-1)
        if arr.size == 0:
            return None
        val = float(arr[0])
        return val if np.isfinite(val) and val > 0.0 else None
    except Exception:
        return None


def _resample_audio(audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Resample float32 mono audio from ``src_rate`` to ``dst_rate`` with anti-aliasing."""
    if src_rate == dst_rate or audio.size == 0:
        return audio.astype("float32", copy=False)

    # Prefer polyphase rational resampling when scipy is available.
    try:
        from math import gcd
        from scipy.signal import resample_poly  # type: ignore[import-not-found]

        g = gcd(int(src_rate), int(dst_rate))
        up = int(dst_rate) // g
        down = int(src_rate) // g
        out = resample_poly(audio.astype("float64", copy=False), up, down)
        return out.astype("float32", copy=False)
    except Exception:
        pass

    ratio = dst_rate / float(src_rate)
    new_len = int(round(audio.size * ratio))
    if new_len <= 1:
        return np.zeros(0, dtype="float32")

    work = audio.astype("float64", copy=False)
    if dst_rate < src_rate:
        # Apply a 63-tap Hann-windowed sinc low-pass FIR filter before decimation
        # to eliminate aliasing of high frequencies (> dst_rate / 2) that otherwise
        # fold down and make Supertonic speech sound metallic/harsh.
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


# Backward-compatible alias
_resample_linear = _resample_audio


def _split_text(
    text: str, *, split_pattern: Optional[str], max_chunk_length: int
) -> list[str]:
    stripped = (text or "").strip()
    if not stripped:
        return []
    parts: list[str]
    if split_pattern:
        try:
            parts = [p.strip() for p in re.split(split_pattern, stripped) if p.strip()]
        except re.error:
            parts = [stripped]
    else:
        parts = [stripped]

    result: list[str] = []
    for part in parts:
        if len(part) <= max_chunk_length:
            result.append(part)
            continue
        start = 0
        while start < len(part):
            end = min(len(part), start + max_chunk_length)
            if end < len(part):
                ws = part.rfind(" ", start, end)
                if ws > start + 40:
                    end = ws
            chunk = part[start:end].strip()
            if chunk:
                result.append(chunk)
            start = end
    return result


_UNSUPPORTED_CHARS_RE = re.compile(
    r"unsupported character\(s\):\s*(\[[^\]]*\])", re.IGNORECASE
)


def _parse_unsupported_characters(error: BaseException) -> list[str]:
    """Best-effort extraction of unsupported characters from SuperTonic errors."""
    message = " ".join(
        str(part) for part in getattr(error, "args", ()) if part is not None
    ) or str(error)
    match = _UNSUPPORTED_CHARS_RE.search(message)
    if not match:
        return []

    raw = match.group(1)
    try:
        value = ast.literal_eval(raw)
    except Exception:
        return []

    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            if item is None:
                continue
            s = str(item)
            if s:
                out.append(s)
        return out

    if isinstance(value, str) and value:
        return [value]

    return []


def _remove_unsupported_characters(text: str, unsupported: Iterable[str]) -> str:
    result = text
    for item in unsupported:
        if not item:
            continue
        result = result.replace(item, "")
    return result


def _configure_supertonic_model_source() -> None:
    """Point supertonic-3 to the pinned archived Hugging Face repository unless overridden."""
    try:
        import supertonic.config as supertonic_config
        import supertonic.loader as supertonic_loader

        configs = getattr(supertonic_config, "MODEL_CONFIGS", None)
        if isinstance(configs, dict) and SUPERTONIC_MODEL_NAME in configs:
            entry = configs[SUPERTONIC_MODEL_NAME]
            if isinstance(entry, dict):
                if not os.environ.get("SUPERTONIC_MODEL_REPO"):
                    entry["repo"] = SUPERTONIC_HF_REPO
                    if hasattr(supertonic_config, "DEFAULT_MODEL_REPO"):
                        supertonic_config.DEFAULT_MODEL_REPO = SUPERTONIC_HF_REPO
                    if hasattr(supertonic_loader, "DEFAULT_MODEL_REPO"):
                        supertonic_loader.DEFAULT_MODEL_REPO = SUPERTONIC_HF_REPO
                if not os.environ.get("SUPERTONIC_MODEL_REVISION"):
                    entry["revision"] = SUPERTONIC_HF_REVISION
    except Exception as exc:
        logger.debug("Could not configure supertonic-3 repository source: %s", exc)


def _configure_supertonic_gpu() -> None:
    """Patch supertonic's config to enable the best available ONNX provider.

    Respects the one global ``use_gpu`` setting: when it is off, only the
    CPU provider is configured even if an accelerator is present. On a GPU
    request the fastest provider this ONNX Runtime build ships is used, so
    NVIDIA CUDA, AMD ROCm, Windows DirectML, Apple Core ML and Intel OpenVINO
    all work, with the CPU as the final fallback.
    """
    try:
        import onnxruntime as ort

        available = list(ort.get_available_providers())

        gpu_enabled = True
        try:
            from abogen.utils import load_config

            gpu_enabled = bool((load_config() or {}).get("use_gpu", True))
        except Exception:
            gpu_enabled = True

        providers: list[str] = []
        if gpu_enabled:
            for name in SUPERTONIC_GPU_PROVIDERS:
                if name in available and name not in providers:
                    providers.append(name)
        if SUPERTONIC_CPU_PROVIDER not in providers:
            providers.append(SUPERTONIC_CPU_PROVIDER)

        import supertonic.config as supertonic_config
        import supertonic.loader as supertonic_loader

        supertonic_config.DEFAULT_ONNX_PROVIDERS = providers
        supertonic_loader.DEFAULT_ONNX_PROVIDERS = providers
        logger.info("Supertonic ONNX providers configured: %s", providers)
    except Exception as exc:
        logger.warning("Could not configure supertonic GPU providers: %s", exc)


class SupertonicSegment:
    """A single synthesized audio segment."""

    __slots__ = ("graphemes", "audio")

    def __init__(self, graphemes: str, audio: np.ndarray) -> None:
        self.graphemes = graphemes
        self.audio = audio


class SupertonicPipeline:
    """Minimal adapter that mimics Kokoro's pipeline iteration interface."""

    def __init__(
        self,
        *,
        language: Any = None,
        sample_rate: int = SUPERTONIC_NATIVE_SAMPLE_RATE,
        auto_download: bool = False,
        total_steps: int = SUPERTONIC_DEFAULT_STEPS,
        max_chunk_length: Optional[int] = None,
        cache_dir: Optional[str] = None,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.total_steps = int(total_steps)
        if cache_dir:
            os.environ["SUPERTONIC_CACHE_DIR"] = str(cache_dir)

        # Resolve language to ISO 639-1 code for Supertonic 3 (31 languages + "na")
        if language is not None:
            from plugins.supertonic.engine import engine_language
            self._lang = engine_language(language)
        else:
            self._lang = "en"

        if max_chunk_length is None:
            self.max_chunk_length = 120 if self._lang == "ko" else 300
        else:
            self.max_chunk_length = int(max_chunk_length)

        _configure_supertonic_model_source()
        _configure_supertonic_gpu()

        # Reuse any already-installed Supertonic model directory (canonical or legacy)
        try:
            from abogen.domain.model_paths import find_cached_supertonic_dir

            existing_dir = find_cached_supertonic_dir()
            if existing_dir is not None and not os.environ.get("SUPERTONIC_CACHE_DIR"):
                os.environ["SUPERTONIC_CACHE_DIR"] = str(existing_dir)
        except Exception:
            pass

        try:
            from supertonic import TTS  # type: ignore[import-not-found]
        except Exception as exc:  # pragma: no cover
            raise RuntimeError(
                "Supertonic is not installed. Install it with `pip install supertonic>=1.3.1`."
            ) from exc

        try:
            self._tts = TTS(model=SUPERTONIC_MODEL_NAME, auto_download=auto_download)
        except TypeError:
            self._tts = TTS(auto_download=auto_download)

    def _resolve_voice_style(self, voice_name: str) -> Any:
        # A voice name ending in .json (or containing path separators)
        # would be read from a local file by upstream; voice names are
        # built-in catalog names (M1, F1, ...), never file paths.
        if (
            "/" in voice_name
            or "\\" in voice_name
            or ".." in voice_name
            or voice_name.lower().endswith((".json", ".pt", ".pth"))
        ):
            raise ValueError(
                f"Invalid voice name {voice_name!r}: voices are catalog names, not file paths"
            )
        return self._tts.get_voice_style(voice_name=voice_name)

    def __call__(
        self,
        text: str,
        *,
        voice: str,
        speed: float = SUPERTONIC_DEFAULT_SPEED,
        split_pattern: Optional[str] = None,
        total_steps: Optional[int] = None,
    ) -> Iterator[SupertonicSegment]:
        voice_name = (voice or "").strip() or "M1"
        steps = int(total_steps) if total_steps is not None else self.total_steps
        steps = max(2, min(15, steps))
        speed_value = float(speed) if speed is not None else SUPERTONIC_DEFAULT_SPEED
        speed_value = max(0.7, min(2.0, speed_value))

        style = self._resolve_voice_style(voice_name)
        chunks = _split_text(
            text, split_pattern=split_pattern, max_chunk_length=self.max_chunk_length
        )
        for chunk in chunks:
            chunk_to_speak = chunk
            removed: set[str] = set()
            last_exc: Exception | None = None

            for attempt in range(3):
                try:
                    wav, duration = self._tts.synthesize(
                        text=chunk_to_speak,
                        voice_style=style,
                        total_steps=steps,
                        speed=speed_value,
                        max_chunk_length=self.max_chunk_length,
                        silence_duration=0.0,
                        verbose=False,
                        lang=self._lang,
                    )
                    break
                except ValueError as exc:
                    last_exc = exc
                    unsupported = _parse_unsupported_characters(exc)
                    if not unsupported:
                        raise

                    removed.update(unsupported)
                    sanitized = _remove_unsupported_characters(
                        chunk_to_speak, unsupported
                    ).strip()

                    if sanitized == chunk_to_speak.strip():
                        raise

                    chunk_to_speak = sanitized
                    if not chunk_to_speak:
                        logger.warning(
                            "SuperTonic: dropped a chunk after removing unsupported characters: %s",
                            sorted(removed),
                        )
                        break

                    if attempt == 0:
                        logger.warning(
                            "SuperTonic: removed unsupported characters %s and retried.",
                            sorted(removed),
                        )
            else:
                assert last_exc is not None
                raise last_exc

            if not chunk_to_speak:
                continue

            audio = _ensure_float32_mono(wav)
            dur_scalar = _extract_scalar_duration(duration)

            native_rate = int(getattr(self._tts, "sample_rate", 0) or 0)
            if native_rate > 0:
                src_rate = native_rate
            elif dur_scalar is not None and audio.size > 0:
                inferred = int(round(audio.size / dur_scalar))
                src_rate = inferred if 8000 <= inferred <= 96000 else self.sample_rate
            else:
                src_rate = self.sample_rate

            # Trim trailing vocoder latent padding past the predicted duration.
            if dur_scalar is not None and audio.size > 0:
                expected_samples = int(round(dur_scalar * src_rate))
                if 0 < expected_samples < audio.size:
                    audio = audio[:expected_samples]

            if src_rate != self.sample_rate:
                audio = _resample_audio(audio, src_rate, self.sample_rate)

            if audio.size > 0:
                peak = float(np.max(np.abs(audio)))
                if peak > 0.98:
                    audio = (audio * (0.98 / peak)).astype("float32", copy=False)

            yield SupertonicSegment(graphemes=chunk_to_speak, audio=audio)
