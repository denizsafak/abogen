"""VoxCPM 2 optional engine (``audio.cpp`` native server runtime).

OpenBMB VoxCPM 2 (Apache-2.0) provides 30-language 48 kHz voice cloning,
controllable voice cloning, and natural-language voice design. It runs through
the shared cross-platform ``audio.cpp`` native runtime (Vulkan, Metal or CPU)
using quantized GGUF weights from ``NANI-Nithin/VoxCPM2-GGUF``, so no PyTorch
environment is required.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

import numpy as np

from abogen.tts_plugin.errors import ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.optional_engine import OptionalLocalEngine
from plugins.breeze_tts_2.engine import (
    AudioCppServerRuntime,
    _as_float,
    _as_int,
    _as_text,
    _decode_speech_response,
    _find_installed_binary as _find_audiocpp_binary,
    _materialize_gguf_path,
)

VOXCPM_SAMPLE_RATE = 48000
VOXCPM_DEFAULT_MODEL = "NANI-Nithin/VoxCPM2-GGUF"
VOXCPM_ENGINE_ID = "voxcpm"

#: Cap autoregressive decode tokens so a bad generation cannot run unbounded.
VOXCPM_DEFAULT_MAX_LEN = 4096
VOXCPM_MIN_MAX_LEN = 2

#: Default CFG scale and flow steps matching audio.cpp's voxcpm2 model spec.
VOXCPM_DEFAULT_CFG_VALUE = 2.0
VOXCPM_DEFAULT_STEPS = 10

#: GGUF file names published for the shipped VoxCPM 2 variants, preferred first.
VOXCPM_GGUF_PREFERENCES: tuple[str, ...] = (
    "voxcpm2-q8_0.gguf",
    "voxcpm2-q4_k.gguf",
    "voxcpm2-bf16.gguf",
    "voxcpm2-f16.gguf",
)

VOXCPM_VOICES: tuple[str, ...] = ()

_log = logging.getLogger("abogen.worker")


def _find_installed_binary() -> Optional[str]:
    """Return the installed ``audiocpp_server`` path for VoxCPM 2, or None."""
    return _find_audiocpp_binary(VOXCPM_ENGINE_ID)


def is_available() -> bool:
    """Return True when the managed ``audiocpp_server`` binary is installed."""
    return _find_installed_binary() is not None


def _bounded_max_len(value: Any) -> int:
    """Clamp ``max_len`` / ``max_tokens`` to a safe positive range."""
    if value is None:
        return VOXCPM_DEFAULT_MAX_LEN
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return VOXCPM_DEFAULT_MAX_LEN
    if parsed <= 0:
        return VOXCPM_MIN_MAX_LEN
    return max(VOXCPM_MIN_MAX_LEN, min(parsed, VOXCPM_DEFAULT_MAX_LEN))


def _find_gguf_file(model_path: Path) -> Path:
    """Return the VoxCPM 2 GGUF file inside ``model_path`` (file or folder)."""
    path = Path(model_path).expanduser()
    if path.is_file():
        if path.suffix.lower() != ".gguf":
            raise ModelNotFoundError(
                f"VoxCPM 2 expects a .gguf weight file, got: {path.name}"
            )
        return path
    if not path.is_dir():
        raise ModelNotFoundError(
            f"VoxCPM 2 weights were not found: {path}. Install the model from Models."
        )
    candidates = [item for item in path.rglob("*.gguf") if item.is_file()]
    if not candidates:
        raise ModelNotFoundError(
            f"No .gguf weights were found in {path}. Install the model from Models."
        )

    def _rank(item: Path) -> Tuple[int, str]:
        name = item.name.lower()
        for index, preferred in enumerate(VOXCPM_GGUF_PREFERENCES):
            if name == preferred:
                return index, name
        return len(VOXCPM_GGUF_PREFERENCES), name

    return sorted(candidates, key=_rank)[0]


def _materialize_voxcpm_gguf(model_path: Path) -> Path:
    """Resolve and materialize a VoxCPM 2 GGUF path for ``audio.cpp``."""
    source = _find_gguf_file(Path(model_path))
    return _materialize_gguf_path(source)


class VoxCPMAudioCppRuntime(AudioCppServerRuntime):
    """Managed ``audiocpp_server`` session configured for ``family: voxcpm2``."""

    def __init__(
        self,
        model_path: Path,
        *,
        device: str = "cpu",
        server_bin: Optional[Path] = None,
        cpu_threads: Optional[int] = None,
        startup_timeout: float = 120.0,
        autostart: bool = True,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        super().__init__(
            model_path,
            device=device,
            server_bin=server_bin,
            cpu_threads=cpu_threads,
            startup_timeout=startup_timeout,
            autostart=autostart,
            logger=logger,
            family="voxcpm2",
            engine_id=VOXCPM_ENGINE_ID,
            sample_rate=VOXCPM_SAMPLE_RATE,
        )

    def _build_speech_payload(
        self,
        *,
        text: str,
        ref_audio: Optional[Path] = None,
        ref_text: str = "",
        instruct: str = "",
        guidance_scale: Optional[float] = None,
        num_inference_steps: Optional[int] = None,
        max_tokens: Optional[int] = None,
        seed: Optional[int] = None,
        **_ignored: Any,
    ) -> Dict[str, Any]:
        """Build the ``/v1/audio/speech`` payload for ``family: voxcpm2``.

        In ``audio.cpp``'s VoxCPM 2 backend:
        - Voice design & controllable cloning embed the style direction as
          ``(<direction>)<text>`` in ``input`` (tag-aware chunking preserves it).
        - Reference-only timbre cloning sends ``voice_ref`` alone.
        - Continuation ("ultimate") cloning sends ``voice_ref`` +
          ``reference_text`` + ``ultimate_clone: true`` (only when no style
          direction overrides prosody).
        """
        spoken = _as_text(text)
        control = _as_text(instruct)
        prompt_input = f"({control}){spoken}" if control else spoken

        payload: Dict[str, Any] = {
            "model": self.model_id,
            "input": prompt_input,
            "response_format": "json",
            "guidance_scale": (
                float(guidance_scale)
                if guidance_scale is not None
                else VOXCPM_DEFAULT_CFG_VALUE
            ),
            "num_inference_steps": (
                int(num_inference_steps)
                if num_inference_steps is not None
                else VOXCPM_DEFAULT_STEPS
            ),
            "max_tokens": _bounded_max_len(max_tokens),
            "retry_badcase": False,
        }

        if ref_audio is not None:
            payload["voice_ref"] = {
                "type": "path",
                "path": str(Path(str(ref_audio)).expanduser().resolve()),
            }
            transcript = _as_text(ref_text)
            if transcript and not control:
                payload["reference_text"] = transcript
                payload["ultimate_clone"] = True

        if seed is not None:
            payload["seed"] = int(seed)
        return payload

    def generate(
        self,
        *,
        text: str,
        ref_audio: Optional[Path] = None,
        ref_text: str = "",
        instruct: str = "",
        guidance_scale: Optional[float] = None,
        num_inference_steps: Optional[int] = None,
        max_tokens: Optional[int] = None,
        seed: Optional[int] = None,
        **_ignored: Any,
    ) -> Tuple[np.ndarray, int]:
        """Synthesize one utterance and return mono float32 audio + sample rate."""
        spoken = _as_text(text)
        if not spoken:
            raise ModelLoadError("VoxCPM 2 synthesis text must not be empty")
        payload = self._build_speech_payload(
            text=spoken,
            ref_audio=ref_audio,
            ref_text=ref_text,
            instruct=instruct,
            guidance_scale=guidance_scale,
            num_inference_steps=num_inference_steps,
            max_tokens=max_tokens,
            seed=seed,
        )
        with self._request_lock:
            raw = self._post_json("/v1/audio/speech", payload)
        return _decode_speech_response(raw)


def _resolve_model_path(model_id: str, model_path: Optional[Path]) -> Path:
    """Return a local GGUF file or weights folder for the runtime."""
    if model_path is not None:
        candidate = Path(model_path).expanduser()
        if candidate.exists():
            return candidate
        raise ModelNotFoundError(
            f"VoxCPM 2 weights were not found: {candidate}. Install the model from Models."
        )
    target = (model_id or VOXCPM_DEFAULT_MODEL).partition("::")[0].strip()
    candidate = Path(target).expanduser()
    if candidate.exists():
        return candidate
    raise ModelNotFoundError(
        "VoxCPM 2 weights are not installed. Install a GGUF variant from "
        "Models before selecting this engine."
    )


def _default_runtime_factory(
    model_id: str,
    model_path: Optional[Path] = None,
    device: str = "cpu",
) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "The VoxCPM 2 audio.cpp runtime is not installed. Install it from "
            "Models in the sidebar."
        )
    try:
        source = _resolve_model_path(model_id, model_path)
        gguf_path = _materialize_voxcpm_gguf(source)
        return VoxCPMAudioCppRuntime(gguf_path, device=device)
    except (ModelNotFoundError, ModelLoadError):
        raise
    except Exception as exc:
        raise ModelLoadError(f"Failed to load the VoxCPM 2 runtime: {exc}") from exc


class VoxCPMEngine(OptionalLocalEngine):
    """OpenBMB VoxCPM 2 optional local engine backed by ``audio.cpp``."""

    plugin_id = VOXCPM_ENGINE_ID
    default_voice = "default"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        model_id: str = VOXCPM_DEFAULT_MODEL,
        model_path: Optional[Path] = None,
        device: str = "cpu",
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.model_id = model_id
        self.model_path = model_path
        self.device = device or "cpu"
        super().__init__(
            voices=VOXCPM_VOICES,
            runtime_factory=runtime_factory
            or (
                lambda: _default_runtime_factory(
                    self.model_id, self.model_path, self.device
                )
            ),
            # Releasing the engine must stop the supervised audio.cpp server.
            # Otherwise an unloaded Voice Designer or preview leaves a 2-3 GB
            # server process behind and the next design/clone OOMs the GPU.
            dispose_runtime=lambda runtime: (
                runtime.close() if hasattr(runtime, "close") else None
            ),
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
        del voice_key, language, speed
        control = _as_text(parameters.get("instruct"))
        cfg_value = _as_float(parameters.get("cfg_value"))
        if cfg_value is None:
            cfg_value = _as_float(parameters.get("guidance_scale"))
        timesteps = _as_int(parameters.get("inference_timesteps"))
        if timesteps is None:
            timesteps = _as_int(parameters.get("num_inference_steps"))
        max_len = _bounded_max_len(
            parameters.get("max_len")
            if parameters.get("max_len") is not None
            else parameters.get("max_tokens")
        )
        seed = _as_int(parameters.get("seed"))

        result = runtime.generate(
            text=text,
            ref_audio=clone_wav,
            ref_text=(clone_transcript or "").strip(),
            instruct=control,
            guidance_scale=cfg_value,
            num_inference_steps=timesteps,
            max_tokens=max_len,
            seed=seed,
        )
        if isinstance(result, tuple) and len(result) == 2:
            audio, sample_rate = result
        else:
            audio = result
            sample_rate = (
                getattr(runtime, "sample_rate", None)
                or getattr(getattr(runtime, "tts_model", None), "sample_rate", None)
                or VOXCPM_SAMPLE_RATE
            )
        return np.asarray(audio, dtype=np.float32), int(
            sample_rate or VOXCPM_SAMPLE_RATE
        )


__all__ = [
    "VOXCPM_DEFAULT_CFG_VALUE",
    "VOXCPM_DEFAULT_MAX_LEN",
    "VOXCPM_DEFAULT_MODEL",
    "VOXCPM_DEFAULT_STEPS",
    "VOXCPM_ENGINE_ID",
    "VOXCPM_GGUF_PREFERENCES",
    "VOXCPM_SAMPLE_RATE",
    "VOXCPM_VOICES",
    "VoxCPMAudioCppRuntime",
    "VoxCPMEngine",
    "_bounded_max_len",
    "_find_gguf_file",
    "_find_installed_binary",
    "_materialize_voxcpm_gguf",
    "is_available",
]
