"""Qwen3-TTS optional engine implementation (Apache-2.0, 10 languages, CustomVoice + Base cloning)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed

QWEN3_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="Vivian", name="Vivian", tags=("multilingual", "female")),
    VoiceManifest(id="Serena", name="Serena", tags=("multilingual", "female")),
    VoiceManifest(id="Uncle_Fu", name="Uncle Fu", tags=("multilingual", "male")),
    VoiceManifest(id="Dylan", name="Dylan", tags=("multilingual", "male")),
    VoiceManifest(id="Eric", name="Eric", tags=("multilingual", "male")),
    VoiceManifest(id="Ryan", name="Ryan", tags=("multilingual", "male")),
    VoiceManifest(id="Aiden", name="Aiden", tags=("multilingual", "male")),
    VoiceManifest(id="Ono_Anna", name="Ono Anna", tags=("ja", "female")),
    VoiceManifest(id="Sohee", name="Sohee", tags=("ko", "female")),
)

QWEN3_CUSTOM_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
QWEN3_BASE_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
QWEN3_SAMPLE_RATE = 24000

_LANG_MAP = {
    "en": "English",
    "zh": "Chinese",
    "ja": "Japanese",
    "ko": "Korean",
    "de": "German",
    "fr": "French",
    "ru": "Russian",
    "pt": "Portuguese",
    "es": "Spanish",
    "it": "Italian",
}


def is_available() -> bool:
    """Return True when ``qwen_tts`` and ``torch`` are installed."""
    return is_package_installed("qwen_tts") and is_package_installed("torch")


def _default_runtime_factory(model_id: str, device: str) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "Qwen3-TTS runtime is not installed. Install it from Settings > Providers & Models."
        )
    try:
        from qwen_tts import Qwen3TTSModel  # type: ignore[import-not-found]

        return Qwen3TTSModel.from_pretrained(model_id, device_map=device)
    except Exception as exc:
        raise ModelLoadError(f"Failed to load Qwen3-TTS '{model_id}': {exc}") from exc


class Qwen3TTSEngine(OptionalLocalEngine):
    """Qwen3-TTS 12Hz 1.7B engine supporting CustomVoice presets and Base voice cloning."""

    plugin_id = "qwen3_tts"
    default_voice = "Vivian"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        device: str = "cpu",
        model_id: str = QWEN3_CUSTOM_MODEL,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.device = device or "cpu"
        self.model_id = model_id
        super().__init__(
            voices=QWEN3_VOICES,
            runtime_factory=runtime_factory or (lambda: _default_runtime_factory(self.model_id, self.device)),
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
        del speed
        base_lang = (language or "en").split("-")[0].lower()
        qwen_lang = _LANG_MAP.get(base_lang, "Auto")
        instruct = str(parameters.get("instruct") or "").strip() or None
        extra: dict[str, Any] = {}
        if parameters.get("temperature") is not None:
            extra["temperature"] = float(parameters["temperature"])
        if parameters.get("top_p") is not None:
            extra["top_p"] = float(parameters["top_p"])
        if clone_wav is not None:
            if not clone_transcript:
                raise InvalidInputError(
                    "Qwen3-TTS voice cloning requires a reference transcript on the cloned voice."
                )
            wavs, sr = runtime.generate_voice_clone(
                text=text,
                language=qwen_lang,
                ref_audio=str(clone_wav),
                ref_text=clone_transcript,
                **extra,
            )
        elif voice_key.lower().startswith("design:") and callable(getattr(runtime, "generate_voice_design", None)):
            wavs, sr = runtime.generate_voice_design(
                text=text,
                language=qwen_lang,
                instruct=instruct or "Warm, clear audiobook narrator.",
                **extra,
            )
        else:
            valid = {v.id for v in QWEN3_VOICES}
            speaker = voice_key if voice_key in valid else self.default_voice
            wavs, sr = runtime.generate_custom_voice(
                text=text,
                language=qwen_lang,
                speaker=speaker,
                instruct=instruct,
                **extra,
            )
        audio = wavs[0] if isinstance(wavs, (list, tuple)) else wavs
        return np.asarray(audio, dtype=np.float32), int(sr or QWEN3_SAMPLE_RATE)
