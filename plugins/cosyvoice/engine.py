"""CosyVoice 3 optional engine implementation (Apache-2.0, 9 languages).

CosyVoice is an inference-only repository rather than a Python package, so the
isolated runtime clones the official sources and exposes them through
``ABOGEN_RUNTIME_SOURCE``. The engine adds that checkout (plus the bundled
Matcha-TTS path) to ``sys.path`` before importing ``AutoModel``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import EngineError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed
from abogen.tts_plugin.seeding import apply_seed

COSYVOICE_SAMPLE_RATE = 24000
COSYVOICE_DEFAULT_MODEL = "FunAudioLLM/Fun-CosyVoice3-0.5B-2512"

_ENDOFPROMPT = "<|endofprompt|>"
_SYSTEM_PROMPT = "You are a helpful assistant."

COSYVOICE_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="CosyVoice Default", tags=("multilingual", "neutral")),
)


def _runtime_source_dir() -> Optional[Path]:
    """Return the cloned runtime checkout advertised by the worker, if any."""
    raw = os.environ.get("ABOGEN_RUNTIME_SOURCE", "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    try:
        return path if path.is_dir() else None
    except OSError:
        return None


def _has_runtime_source() -> bool:
    source = _runtime_source_dir()
    if source is None:
        return False
    try:
        return (source / "cosyvoice" / "cli" / "cosyvoice.py").is_file()
    except OSError:
        return False


def is_available() -> bool:
    """Return True when the CosyVoice package or its cloned sources exist."""
    return is_package_installed("cosyvoice") or _has_runtime_source()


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
    return COSYVOICE_DEFAULT_MODEL


def _default_runtime_factory(model_path: Optional[Path], config: Any) -> Any:
    """Import CosyVoice from the cloned runtime and load its local weights."""
    source = _runtime_source_dir()
    if source is not None:
        for entry in (source, source / "third_party" / "Matcha-TTS"):
            try:
                if not entry.is_dir():
                    continue
            except OSError:
                continue
            location = str(entry)
            if location not in sys.path:
                sys.path.insert(0, location)
    if not is_available():
        raise ModelNotFoundError(
            "CosyVoice runtime is not installed. Install it from Models."
        )
    if model_path is None and is_offline_mode():
        raise ModelNotFoundError(
            "CosyVoice weights are not installed. Install them from Models; "
            "Strict Offline Mode stops model downloads."
        )
    local_dir = _resolve_model_target(model_path, config)
    try:
        from cosyvoice.cli.cosyvoice import AutoModel  # type: ignore[import-not-found]

        return AutoModel(model_dir=local_dir)
    except Exception as exc:
        raise ModelLoadError(f"Failed to load CosyVoice '{local_dir}': {exc}") from exc


def _is_v3_runtime(runtime: Any) -> bool:
    """Return True when the loaded runtime is a CosyVoice 3 model."""
    name = type(runtime).__name__
    return name == "CosyVoice3" or "cosyvoice3" in name.lower()


def _format_instruct(instruct: str, is_v3: bool) -> str:
    """Format delivery instructions for the loaded model generation."""
    text = str(instruct or "").strip()
    if not is_v3:
        return text
    if text.endswith(_ENDOFPROMPT):
        text = text[: -len(_ENDOFPROMPT)].strip()
    return f"{_SYSTEM_PROMPT} {text}{_ENDOFPROMPT}"


def _format_zero_shot_prompt(transcript: str, is_v3: bool) -> str:
    """Format the reference transcript for zero-shot cloning."""
    text = str(transcript or "").strip()
    if not is_v3:
        return text
    prefix = f"{_SYSTEM_PROMPT}{_ENDOFPROMPT}"
    if text.startswith(prefix):
        return text
    return f"{prefix}{text}"


def _language_tag(language: str) -> str:
    base = str(language or "en").strip().split("-")[0].lower()
    return base or "en"


def _format_cross_lingual_text(text: str, is_v3: bool, language: str) -> str:
    """Format text for cross-lingual synthesis on v1/v2 and v3 runtimes."""
    if is_v3:
        return f"{_SYSTEM_PROMPT}{_ENDOFPROMPT}{text}"
    return f"<|{_language_tag(language)}|>{text}"


def _to_numpy(samples: Any) -> np.ndarray:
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
    return np.asarray(tensor, dtype=np.float32)


def _collect_chunks(chunks: Any, sample_rate: int) -> Tuple[np.ndarray, int]:
    """Concatenate every ``tts_speech`` chunk into one mono float32 array."""
    if chunks is None:
        raise EngineError("CosyVoice returned no audio for this text.")
    parts: list[np.ndarray] = []
    for chunk in chunks:
        speech = chunk.get("tts_speech") if isinstance(chunk, dict) else chunk
        if speech is None:
            continue
        audio = _to_numpy(speech)
        if audio.size:
            parts.append(audio.reshape(-1))
    if not parts:
        raise EngineError("CosyVoice returned no audio for this text.")
    return np.concatenate(parts).astype(np.float32, copy=False), int(sample_rate)


class CosyVoiceEngine(OptionalLocalEngine):
    """CosyVoice 3 zero-shot cloning engine with delivery instructions."""

    plugin_id = "cosyvoice"
    default_voice = "default"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        device: str = "cpu",
        model_id: str = COSYVOICE_DEFAULT_MODEL,
        model_path: Optional[Path] = None,
        config: Any = None,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.device = device or "cpu"
        self.model_id = model_id or COSYVOICE_DEFAULT_MODEL
        self.model_path = model_path
        self.config = config
        super().__init__(
            voices=COSYVOICE_VOICES,
            runtime_factory=runtime_factory
            or (
                lambda: _default_runtime_factory(
                    self.model_path, self.config or self.model_id
                )
            ),
        )

    def _default_prompt_audio(self) -> Optional[Path]:
        """Locate the repository reference clip used for preset synthesis."""
        candidates: list[Path] = []
        source = _runtime_source_dir()
        if source is not None:
            candidates.append(source / "asset" / "zero_shot_prompt.wav")
        if self.model_path is not None:
            candidates.append(Path(self.model_path) / "asset" / "zero_shot_prompt.wav")
            candidates.append(Path(self.model_path) / "zero_shot_prompt.wav")
        try:
            import cosyvoice  # type: ignore[import-not-found]

            module_file = getattr(cosyvoice, "__file__", None)
            if module_file:
                candidates.append(
                    Path(module_file).resolve().parent.parent
                    / "asset"
                    / "zero_shot_prompt.wav"
                )
        except Exception:
            pass
        for candidate in candidates:
            try:
                if candidate.is_file():
                    return candidate
            except OSError:
                continue
        return None

    @staticmethod
    def _pick_speaker(speakers: list[Any], voice_key: str) -> str:
        key = str(voice_key or "").strip()
        if key in speakers:
            return key
        return str(speakers[0])

    def _preset_chunks(
        self,
        runtime: Any,
        text: str,
        voice_key: str,
        language: str,
    ) -> Iterable[Any]:
        """Synthesize with a built-in speaker, or the bundled reference clip."""
        available = getattr(runtime, "list_available_spks", None)
        speakers: list[Any] = []
        if callable(available):
            try:
                speakers = list(available() or [])
            except Exception:
                speakers = []
        if speakers and callable(getattr(runtime, "inference_sft", None)):
            speaker = self._pick_speaker(speakers, voice_key)
            return runtime.inference_sft(text, speaker, stream=False)
        prompt_audio = self._default_prompt_audio()
        if prompt_audio is not None:
            return runtime.inference_cross_lingual(
                _format_cross_lingual_text(text, _is_v3_runtime(runtime), language),
                str(prompt_audio),
                stream=False,
            )
        raise ValueError("CosyVoice requires a reference audio clip for voice cloning.")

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
        del speed
        values = parameters or {}
        apply_seed(values.get("seed"), self.device)
        instruct = str(values.get("instruct") or "").strip()
        clone_audio = str(clone_wav) if clone_wav is not None else ""
        transcript = str(clone_transcript or "").strip()
        is_v3 = _is_v3_runtime(runtime)

        if instruct:
            run = getattr(runtime, "inference_instruct2", None)
            if not callable(run):
                raise ModelLoadError(
                    "This CosyVoice runtime does not support delivery instructions."
                )
            prompt_audio = clone_audio or (
                str(self._default_prompt_audio())
                if self._default_prompt_audio() is not None
                else ""
            )
            if not prompt_audio:
                raise ModelLoadError(
                    "CosyVoice needs its bundled reference clip to apply a voice direction "
                    "to a preset voice. Reinstall the model from Models."
                )
            chunks = run(
                text,
                _format_instruct(instruct, is_v3),
                prompt_audio,
                stream=False,
            )
        elif clone_audio and transcript:
            chunks = runtime.inference_zero_shot(
                text,
                _format_zero_shot_prompt(transcript, is_v3),
                clone_audio,
                stream=False,
            )
        elif clone_audio:
            chunks = runtime.inference_cross_lingual(
                _format_cross_lingual_text(text, is_v3, language),
                clone_audio,
                stream=False,
            )
        else:
            chunks = self._preset_chunks(runtime, text, voice_key, language)

        sample_rate = int(
            getattr(runtime, "sample_rate", COSYVOICE_SAMPLE_RATE)
            or COSYVOICE_SAMPLE_RATE
        )
        return _collect_chunks(chunks, sample_rate)
