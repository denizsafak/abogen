"""Kyutai Pocket TTS optional engine implementation (CPU-first + voice cloning)."""

from __future__ import annotations

import atexit
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional, Set, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed
from abogen.tts_plugin.utils import (
    packages_installed,
    raise_model_load_error,
    require_runtime_available,
    require_weights_or_offline,
)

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

#: Staging directories written for local snapshots. They are removed when the
#: engine is disposed, and as a last resort when the process exits, so a
#: crashed or abandoned run does not leak temporary configuration folders.
_STAGING_DIRS: Set[Path] = set()


def _cleanup_staging_dirs() -> None:
    """Remove every staged Pocket TTS configuration directory."""
    for path in list(_STAGING_DIRS):
        _STAGING_DIRS.discard(path)
        shutil.rmtree(path, ignore_errors=True)


atexit.register(_cleanup_staging_dirs)


def is_available() -> bool:
    """Return True when ``pocket_tts`` and ``torch`` are installed."""
    return packages_installed(is_package_installed, "pocket_tts", "torch")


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
    _STAGING_DIRS.add(temp_dir)
    config_path = temp_dir / "english.yaml"
    try:
        config_path.write_text(
            yaml.safe_dump(config, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
    except Exception as exc:
        _STAGING_DIRS.discard(temp_dir)
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise ModelLoadError(f"Failed to stage the Pocket TTS configuration: {exc}") from exc
    return config_path


def _default_runtime_factory(
    model_path: Optional[Path] = None,
    lsd_decode_steps: Optional[int] = None,
    temp: Optional[float] = None,
) -> Any:
    require_runtime_available(
        is_available(),
        "Pocket TTS runtime is not installed. Install it from Settings > Providers & Models.",
    )
    require_weights_or_offline(
        model_path,
        "Pocket TTS weights are not installed. Install them from Models; "
        "Strict Offline Mode stops model downloads.",
        is_offline=is_offline_mode,
    )
    # Decode steps and sampling temperature are load-time settings in
    # pocket-tts 4.x; generate_audio() rejects them.
    generation: dict[str, Any] = {}
    if lsd_decode_steps is not None:
        generation["sampler_decode_steps"] = int(lsd_decode_steps)
    if temp is not None:
        generation["temp"] = float(temp)
    try:
        from pocket_tts import TTSModel  # type: ignore[import-not-found]

        if model_path is not None:
            return TTSModel.load_model(
                config=_write_local_config(model_path), **generation
            )
        return TTSModel.load_model(language="english", **generation)
    except ModelNotFoundError:
        raise
    except Exception as exc:
        raise_model_load_error("Pocket TTS", exc)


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
        # Settings the current runtime was loaded with. Requests change them at
        # synthesis time, so they are tracked and applied (or reloaded) there.
        self._loaded_settings: Tuple[Optional[int], Optional[float]] = (None, None)
        self._custom_runtime_factory = runtime_factory is not None
        super().__init__(
            voices=POCKET_VOICES,
            runtime_factory=runtime_factory
            or (
                lambda: _default_runtime_factory(
                    self.model_path, self._loaded_settings[0], self._loaded_settings[1]
                )
            ),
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

    def _requested_settings(
        self, parameters: Any
    ) -> Tuple[Optional[int], Optional[float]]:
        """Read the load-time decode settings from request parameters."""
        steps = parameters.get("lsd_decode_steps") if hasattr(parameters, "get") else None
        temp = parameters.get("temperature") if hasattr(parameters, "get") else None
        return (
            int(steps) if steps is not None else None,
            float(temp) if temp is not None else None,
        )

    def _apply_generation_settings(
        self,
        runtime: Any,
        settings: Tuple[Optional[int], Optional[float]],
    ) -> Any:
        """Apply decode settings, reloading the runtime when they changed.

        A real ``TTSModel`` keeps both values as plain attributes, so updating
        them in place is enough. Runtimes that do not expose them (older
        builds or test doubles) are reloaded through the configured factory,
        which passes the values to ``load_model()`` where they belong.
        """
        steps, temp = settings
        if steps is None and temp is None:
            # Nothing was requested: keep what the runtime was loaded with.
            return runtime
        if settings == self._loaded_settings:
            return runtime
        if hasattr(runtime, "sampler_decode_steps") or hasattr(runtime, "temp"):
            with self._lock:
                try:
                    if steps is not None:
                        runtime.sampler_decode_steps = steps
                    if temp is not None:
                        runtime.temp = temp
                    self._loaded_settings = (
                        getattr(runtime, "sampler_decode_steps", steps),
                        getattr(runtime, "temp", temp),
                    )
                    return runtime
                except Exception:
                    pass
        if self._custom_runtime_factory:
            # The injected factory decides how its runtime is built; there is
            # nothing to reload and generate_audio accepts no such kwargs.
            self._loaded_settings = settings
            return runtime
        with self._lock:
            self._loaded_settings = settings
            # Voice states embed the previous model instance's prompt tensors.
            self._state_cache.clear()
            self._dispose_current_runtime_locked()
            return self.ensure_runtime()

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
        runtime = self._apply_generation_settings(
            runtime, self._requested_settings(parameters)
        )
        state = self._voice_state(runtime, voice_key, clone_wav)
        tensor = runtime.generate_audio(state, text)
        if hasattr(tensor, "detach"):
            audio = tensor.detach().cpu().numpy()
        else:
            audio = np.asarray(tensor)
        sr = int(getattr(runtime, "sample_rate", POCKET_SAMPLE_RATE) or POCKET_SAMPLE_RATE)
        return np.asarray(audio, dtype=np.float32), sr

    def dispose(self) -> None:
        super().dispose()
        self._state_cache.clear()
        _cleanup_staging_dirs()
