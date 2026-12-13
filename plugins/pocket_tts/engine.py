"""Kyutai Pocket TTS optional engine implementation (CPU-first + voice cloning)."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed

POCKET_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="alba", name="Alba", tags=("en", "female")),
    VoiceManifest(id="marius", name="Marius", tags=("en", "male")),
    VoiceManifest(id="javert", name="Javert", tags=("en", "male")),
    VoiceManifest(id="jean", name="Jean", tags=("en", "male")),
    VoiceManifest(id="fantine", name="Fantine", tags=("en", "female")),
    VoiceManifest(id="cosette", name="Cosette", tags=("en", "female")),
    VoiceManifest(id="eponine", name="Eponine", tags=("en", "female")),
    VoiceManifest(id="azelma", name="Azelma", tags=("en", "female")),
)

POCKET_DEFAULT_VARIANT = "b6369a24"
POCKET_SAMPLE_RATE = 24000

_WEIGHT_CANDIDATES = (
    "languages/english/model.safetensors",
    "model.safetensors",
    "tts_b6369a24.safetensors",
)
_TOKENIZER_CANDIDATES = (
    "languages/english/tokenizer.json",
    "tokenizer.json",
)
_EMBEDDING_DIRS = ("embeddings_v3", "embeddings_v2", "embeddings", "languages/english/embeddings")


def is_available() -> bool:
    """Return True when ``pocket_tts`` and ``torch`` are installed."""
    return is_package_installed("pocket_tts") and is_package_installed("torch")


def _first_existing(root: Path, names: tuple[str, ...]) -> Optional[Path]:
    for name in names:
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


def _write_local_config(model_path: Path) -> Path:
    """Write a config that points Pocket TTS at a verified local snapshot."""
    weights = _first_existing(model_path, _WEIGHT_CANDIDATES)
    if weights is None:
        raise ModelNotFoundError(
            f"Pocket TTS weights are missing from {model_path}. Reinstall the model from Models."
        )
    package_config = Path(__import__("pocket_tts").__file__).parent / "config" / "english.yaml"
    if not package_config.is_file():
        raise ModelNotFoundError(
            "This Pocket TTS runtime does not ship the English configuration. "
            "Repair the runtime from Models."
        )
    try:
        import yaml  # type: ignore[import-not-found]

        config = yaml.safe_load(package_config.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        raise ModelLoadError(f"Failed to read the Pocket TTS configuration: {exc}") from exc

    config["weights_path"] = str(weights)
    config.pop("weights_path_without_voice_cloning", None)
    tokenizer = _first_existing(model_path, _TOKENIZER_CANDIDATES)
    if tokenizer is not None:
        lookup = config.get("flow_lm", {}).get("lookup_table", {})
        lookup["tokenizer_path"] = str(tokenizer)
    temp_dir = Path(tempfile.mkdtemp(prefix="abogen-pocket-"))
    config_path = temp_dir / "english.yaml"
    try:
        config_path.write_text(
            yaml.safe_dump(config, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
    except Exception as exc:
        raise ModelLoadError(f"Failed to stage the Pocket TTS configuration: {exc}") from exc
    return config_path


def _default_runtime_factory(model_path: Optional[Path] = None) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "Pocket TTS runtime is not installed. Install it from Settings > Providers & Models."
        )
    if model_path is None and is_offline_mode():
        raise ModelNotFoundError(
            "Pocket TTS weights are not installed. Install them from Models; "
            "Strict Offline Mode stops model downloads."
        )
    try:
        from pocket_tts import TTSModel  # type: ignore[import-not-found]

        if model_path is not None:
            return TTSModel.load_model(config=_write_local_config(model_path))
        return TTSModel.load_model(language="english")
    except ModelNotFoundError:
        raise
    except Exception as exc:
        raise ModelLoadError(f"Failed to load Pocket TTS: {exc}") from exc


class PocketTTSEngine(OptionalLocalEngine):
    """Kyutai Pocket TTS 100M local CPU-first engine with zero-shot cloning."""

    plugin_id = "pocket_tts"
    default_voice = "alba"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        variant: str = POCKET_DEFAULT_VARIANT,
        model_path: Optional[Path] = None,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.variant = variant
        self.model_path = model_path
        self._state_cache: dict[str, Any] = {}
        super().__init__(
            voices=POCKET_VOICES,
            runtime_factory=runtime_factory
            or (lambda: _default_runtime_factory(self.model_path)),
        )

    def _local_embedding(self, voice_key: str) -> Optional[Path]:
        if self.model_path is None:
            return None
        for directory in _EMBEDDING_DIRS:
            candidate = self.model_path / directory / f"{voice_key}.safetensors"
            if candidate.is_file():
                return candidate
        return None

    def _voice_state(self, runtime: Any, voice_key: str, clone_wav: Optional[Path]) -> Any:
        cache_key = str(clone_wav) if clone_wav is not None else f"builtin:{voice_key}"
        if cache_key in self._state_cache:
            return self._state_cache[cache_key]
        if clone_wav is not None:
            if not clone_wav.is_file():
                raise InvalidInputError(f"Cloned reference audio missing: {clone_wav}")
            state = runtime.get_state_for_audio_prompt(str(clone_wav))
        else:
            valid = {v.id for v in POCKET_VOICES}
            prompt_name = voice_key if voice_key in valid else self.default_voice
            local = self._local_embedding(prompt_name)
            state = runtime.get_state_for_audio_prompt(
                str(local) if local is not None else prompt_name
            )
        self._state_cache[cache_key] = state
        return state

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
        del language, speed, clone_transcript
        state = self._voice_state(runtime, voice_key, clone_wav)
        kwargs: dict[str, Any] = {}
        if parameters.get("lsd_decode_steps") is not None:
            kwargs["lsd_decode_steps"] = int(parameters["lsd_decode_steps"])
        if parameters.get("temperature") is not None:
            kwargs["temp"] = float(parameters["temperature"])
        try:
            tensor = runtime.generate_audio(state, text, **kwargs)
        except TypeError:
            tensor = runtime.generate_audio(state, text)
        if hasattr(tensor, "detach"):
            audio = tensor.detach().cpu().numpy()
        else:
            audio = np.asarray(tensor)
        sr = int(getattr(runtime, "sample_rate", POCKET_SAMPLE_RATE) or POCKET_SAMPLE_RATE)
        return np.asarray(audio, dtype=np.float32), sr
