"""MOSS-TTS-Nano optional engine implementation (Apache-2.0, 20 languages).

The upstream service writes audio files into a managed output directory and
returns a waveform in memory. The engine keeps that directory in a module
registry so disposing the runtime removes it, and it never leaves temporary
WAV files behind.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import wave
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import EngineError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed

MOSS_NANO_SAMPLE_RATE = 48000
MOSS_NANO_DEFAULT_MODEL = "OpenMOSS-Team/MOSS-TTS-Nano-100M"

MOSS_NANO_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="MOSS Nano Default", tags=("multilingual", "neutral")),
)

#: Temporary output directories created by ``_default_runtime_factory``.
_MANAGED_OUTPUT_DIRS: dict[int, str] = {}

_AUDIO_TOKENIZER_NAMES = (
    "audio_tokenizer",
    "audio_tokenizer.pt",
    "audio_tokenizer.safetensors",
    "audio_tokenizer_model",
)


def is_available() -> bool:
    """Return True when either MOSS-TTS-Nano runtime module is installed."""
    return is_package_installed("moss_tts_nano_runtime") or is_package_installed(
        "moss_tts_nano"
    )


def _resolve_model_target(model_path: Optional[Path], config: Any) -> str:
    """Pick the local weights directory, the configured model, or the default."""
    if model_path is not None:
        return str(model_path)
    for attribute in ("model", "model_id"):
        value = getattr(config, attribute, None)
        if value:
            return str(value).strip()
    if isinstance(config, str) and config.strip():
        return config.strip()
    return MOSS_NANO_DEFAULT_MODEL


def _find_audio_tokenizer(local_dir: str) -> Optional[Path]:
    """Return a bundled tokenizer path inside the weights, when one exists."""
    base = Path(local_dir)
    try:
        if not base.is_dir():
            return None
        for name in _AUDIO_TOKENIZER_NAMES:
            candidate = base / name
            if candidate.exists():
                return candidate
    except OSError:
        return None
    return None


def _dispose_runtime(runtime: Any) -> None:
    """Stop the service and remove the temporary output directory it owned."""
    for name in ("close", "shutdown"):
        method = getattr(runtime, name, None)
        if callable(method):
            try:
                method()
            except Exception:
                pass
    output_dir = _MANAGED_OUTPUT_DIRS.pop(id(runtime), "")
    if output_dir:
        shutil.rmtree(output_dir, ignore_errors=True)


def _default_runtime_factory(model_path: Optional[Path], config: Any) -> Any:
    """Load the MOSS-TTS-Nano service with a managed temporary output dir."""
    try:
        from moss_tts_nano_runtime import NanoTTSService  # type: ignore[import-not-found]
    except ImportError:
        try:
            from moss_tts_nano import NanoTTSService  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ModelNotFoundError(
                "MOSS-TTS-Nano runtime is not installed. Install it from Models."
            ) from exc

    if model_path is None and is_offline_mode():
        raise ModelNotFoundError(
            "MOSS-TTS-Nano weights are not installed. Install them from Models; "
            "Strict Offline Mode stops model downloads."
        )
    local_dir = _resolve_model_target(model_path, config)
    output_dir = tempfile.mkdtemp(prefix="abogen-moss-nano-")
    kwargs: dict[str, Any] = {"checkpoint_path": local_dir, "output_dir": output_dir}
    tokenizer = _find_audio_tokenizer(local_dir)
    if tokenizer is not None:
        kwargs["audio_tokenizer_path"] = str(tokenizer)
    try:
        service = NanoTTSService(**kwargs)
        preload = getattr(service, "preload", None)
        if callable(preload):
            preload(load_model=True)
    except Exception as exc:
        shutil.rmtree(output_dir, ignore_errors=True)
        raise ModelLoadError(
            f"Failed to load MOSS-TTS-Nano '{local_dir}': {exc}"
        ) from exc
    _MANAGED_OUTPUT_DIRS[id(service)] = output_dir
    return service


def _as_numpy(samples: Any) -> np.ndarray:
    tensor = samples
    if hasattr(tensor, "detach"):
        tensor = tensor.detach()
    if hasattr(tensor, "cpu"):
        try:
            tensor = tensor.cpu()
        except Exception:
            pass
    if hasattr(tensor, "numpy"):
        try:
            tensor = tensor.numpy()
        except Exception:
            pass
    return np.asarray(tensor)


def _to_float_array(samples: Any) -> np.ndarray:
    """Convert tensors, arrays and integer PCM to float32 samples."""
    array = _as_numpy(samples)
    if np.issubdtype(array.dtype, np.integer):
        info = np.iinfo(array.dtype)
        scale = float(max(abs(int(info.min)), int(info.max))) or 32768.0
        return array.astype(np.float32) / scale
    return array.astype(np.float32, copy=False)


def _downmix_to_mono(samples: Any) -> np.ndarray:
    """Flatten any channel layout to one contiguous mono float32 array.

    Both ``(channels, samples)`` and ``(samples, channels)`` are accepted. The
    shorter axis is treated as the channel axis, so a stereo pair is averaged
    instead of interleaved.
    """
    array = _to_float_array(samples)
    while array.ndim > 2:
        if array.shape[0] == 1:
            array = array[0]
        elif array.shape[-1] == 1:
            array = array[..., 0]
        else:
            array = array.reshape(array.shape[-2], array.shape[-1])
    if array.ndim == 2:
        rows, columns = array.shape
        if rows <= columns:
            array = array.mean(axis=0)
        else:
            array = array.mean(axis=1)
    return np.ascontiguousarray(array, dtype=np.float32).reshape(-1)


def _read_wave_file(path: Path) -> Tuple[np.ndarray, int]:
    """Read a WAV file written by the service and convert it to mono."""
    try:
        import soundfile as sf

        data, sample_rate = sf.read(str(path), dtype="float32", always_2d=True)
        return _downmix_to_mono(data), int(sample_rate)
    except ImportError:
        pass
    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        sample_rate = handle.getframerate()
        frames = handle.readframes(handle.getnframes())
    if width == 1:
        data = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 2:
        data = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 3:
        raw = np.frombuffer(frames, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        packed = raw[:, 0] | (raw[:, 1] << 8) | (raw[:, 2] << 16)
        packed = np.where(packed & 0x800000, packed - 0x1000000, packed)
        data = packed.astype(np.float32) / 8388608.0
    elif width == 4:
        data = np.frombuffer(frames, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise EngineError(f"Unsupported WAV sample width: {width} bytes")
    if channels > 1:
        data = data.reshape(-1, channels)
    return _downmix_to_mono(data), int(sample_rate)


def _extract_audio(
    result: Any,
    wav_path: Path,
) -> Tuple[np.ndarray, int]:
    """Return the synthesized audio and its sample rate from a service result."""
    waveform: Any = None
    sample_rate: Any = None
    if isinstance(result, dict):
        waveform = result.get("waveform_numpy")
        sample_rate = result.get("sample_rate") or result.get("sr")
    elif result is not None:
        waveform = getattr(result, "waveform_numpy", None)
        sample_rate = getattr(result, "sample_rate", None)
    if waveform is not None:
        audio = _downmix_to_mono(waveform)
        if audio.size:
            return audio, int(sample_rate or MOSS_NANO_SAMPLE_RATE)
    if wav_path.is_file():
        audio, file_rate = _read_wave_file(wav_path)
        if audio.size:
            return audio, int(sample_rate or file_rate or MOSS_NANO_SAMPLE_RATE)
    raise EngineError("MOSS-TTS-Nano returned no audio for this text.")


class MossTTSNanoEngine(OptionalLocalEngine):
    """MOSS-TTS-Nano 100M ultra-lightweight cloning engine."""

    plugin_id = "moss_tts_nano"
    default_voice = "default"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        model_id: str = MOSS_NANO_DEFAULT_MODEL,
        model_path: Optional[Path] = None,
        config: Any = None,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.model_id = model_id or MOSS_NANO_DEFAULT_MODEL
        self.model_path = model_path
        self.config = config
        super().__init__(
            voices=MOSS_NANO_VOICES,
            runtime_factory=runtime_factory
            or (
                lambda: _default_runtime_factory(
                    self.model_path, self.config or self.model_id
                )
            ),
            dispose_runtime=_dispose_runtime,
        )

    def synthesize_with_runtime(
        self,
        runtime: Any,
        *,
        text: str,
        voice_key: str,
        language: str,
        speed: float,
        clone_wav: Optional[Path],
        clone_transcript: str,
        parameters: Any,
    ) -> Tuple[np.ndarray, int]:
        del voice_key, language, speed, clone_transcript
        values = parameters or {}
        mode = str(values.get("mode") or "voice_clone")
        prompt_audio = str(clone_wav) if clone_wav is not None else None
        descriptor, temp_name = tempfile.mkstemp(
            prefix="abogen-moss-nano-", suffix=".wav"
        )
        os.close(descriptor)
        wav_path = Path(temp_name)
        try:
            result = runtime.synthesize(
                text=text,
                mode=mode,
                prompt_audio_path=prompt_audio,
                output_audio_path=str(wav_path),
            )
            return _extract_audio(result, wav_path)
        finally:
            try:
                wav_path.unlink(missing_ok=True)
            except OSError:
                pass
