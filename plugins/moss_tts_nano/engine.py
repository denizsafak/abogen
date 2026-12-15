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
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import EngineError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed
from abogen.tts_plugin.utils import (
    coerce_mono_audio as _downmix_to_mono,
    decode_wav_file,
    raise_model_load_error,
    require_weights_or_offline,
    resolve_configured_model,
    to_float32_audio as _to_float_array,
)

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

    require_weights_or_offline(
        model_path,
        "MOSS-TTS-Nano weights are not installed. Install them from Models; "
        "Strict Offline Mode stops model downloads.",
        is_offline=is_offline_mode,
    )
    local_dir = resolve_configured_model(
        model_path, config, MOSS_NANO_DEFAULT_MODEL
    )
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
        raise_model_load_error("MOSS-TTS-Nano", exc, target=local_dir)
    _MANAGED_OUTPUT_DIRS[id(service)] = output_dir
    return service


def _wav_width_error(width: int) -> EngineError:
    return EngineError(f"Unsupported WAV sample width: {width} bytes")


def _read_wave_file(path: Path) -> Tuple[np.ndarray, int]:
    """Read a WAV file written by the service and convert it to mono."""
    return decode_wav_file(
        path,
        always_2d=True,
        channel_axis=None,
        stdlib_fallback=True,
        allow_24bit=True,
        strict_channel_frames=True,
        unsupported_width_error=_wav_width_error,
    )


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
