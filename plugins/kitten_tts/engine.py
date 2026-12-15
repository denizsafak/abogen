"""KittenTTS optional CPU-optimized engine implementation."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.domain.model_paths import resolve_hf_home
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed
from abogen.tts_plugin.utils import (
    packages_installed,
    raise_model_load_error,
    require_runtime_available,
)

KITTEN_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="Bella", name="Bella", tags=("en", "female")),
    VoiceManifest(id="Jasper", name="Jasper", tags=("en", "male")),
    VoiceManifest(id="Luna", name="Luna", tags=("en", "female")),
    VoiceManifest(id="Bruno", name="Bruno", tags=("en", "male")),
    VoiceManifest(id="Rosie", name="Rosie", tags=("en", "female")),
    VoiceManifest(id="Hugo", name="Hugo", tags=("en", "male")),
    VoiceManifest(id="Kiki", name="Kiki", tags=("en", "female")),
    VoiceManifest(id="Leo", name="Leo", tags=("en", "male")),
)

KITTEN_DEFAULT_MODEL = "KittenML/kitten-tts-mini-0.8"
KITTEN_SAMPLE_RATE = 24000


def is_available() -> bool:
    """Return True when the ``kittenml`` runtime is installed.

    The older ``kittentts`` package name is not a usable fallback: its 0.1.3
    wheel is a 2 KB stub with no usable ONNX runtime, so silently accepting it
    only produced a confusing failure during synthesis.
    """
    return packages_installed(is_package_installed, "kittenml")


def _default_runtime_factory(
    model_id: str,
    cache_dir: Path,
    model_path: Optional[Path] = None,
) -> Any:
    require_runtime_available(
        is_available(),
        "KittenTTS runtime is not installed. Install it from Settings > Providers & Models.",
    )
    try:
        from kittenml import KittenTTS  # type: ignore[import-not-found]

        cache_dir.mkdir(parents=True, exist_ok=True)
        target = str(model_path) if model_path is not None else model_id
        return KittenTTS(target, cache_dir=str(cache_dir))
    except Exception as exc:
        raise_model_load_error("KittenTTS", exc, target=model_id)


class KittenTTSEngine(OptionalLocalEngine):
    """KittenTTS local CPU-first ONNX engine."""

    plugin_id = "kitten_tts"
    default_voice = "Jasper"
    default_language = "en-US"
    speed_range = (0.5, 2.0)

    def __init__(
        self,
        *,
        model_id: str = KITTEN_DEFAULT_MODEL,
        cache_dir: Optional[Path] = None,
        model_path: Optional[Path] = None,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.model_id = model_id
        self.cache_dir = cache_dir or (resolve_hf_home() / "kitten_tts")
        self.model_path = model_path
        super().__init__(
            voices=KITTEN_VOICES,
            runtime_factory=runtime_factory
            or (lambda: _default_runtime_factory(self.model_id, self.cache_dir, self.model_path)),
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
        del language, clone_wav, clone_transcript, parameters
        valid = {v.id for v in KITTEN_VOICES}
        voice = voice_key if voice_key in valid else self.default_voice
        try:
            audio = runtime.generate(text, voice=voice, speed=float(speed))
        except TypeError:
            audio = runtime.generate(text, voice=voice)
        return np.asarray(audio, dtype=np.float32), KITTEN_SAMPLE_RATE
