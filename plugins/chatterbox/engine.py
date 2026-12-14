"""Chatterbox optional TTS engine (MIT + PerTh watermark, Turbo/Multilingual/Nano)."""

from __future__ import annotations

import os
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

import numpy as np

from abogen.offline_mode import is_offline_mode
from abogen.tts_plugin.errors import ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.optional_engine import OptionalLocalEngine, is_package_installed
from abogen.tts_plugin.seeding import apply_seed

CHATTERBOX_VOICES: tuple[VoiceManifest, ...] = (
    VoiceManifest(id="default", name="Default Narrator", tags=("en", "multilingual")),
)
CHATTERBOX_SAMPLE_RATE = 24000

#: Prepared speaker conditionals are large tensors. Keeping a handful makes an
#: audiobook with one cloned narrator pay the reference encoding only once,
#: without letting a library of voices grow without bound.
_CONDITIONALS_CACHE_SIZE = 16


def is_available() -> bool:
    """Return True when ``chatterbox`` and ``torch`` are installed."""
    return is_package_installed("chatterbox") and is_package_installed("torch")


def _default_runtime_factory(
    device: str,
    variant: str,
    model_path: Optional[Path] = None,
) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "Chatterbox runtime is not installed. Install it from Models in the sidebar."
        )
    offline = is_offline_mode()
    if model_path is None and offline:
        # Strict Offline Mode must never reach snapshot_download or
        # from_pretrained, which both try the Hub.
        raise ModelNotFoundError(
            "Chatterbox weights are not installed. Install them from Models; "
            "Strict Offline Mode stops model downloads."
        )
    try:
        if model_path is not None and model_path.is_dir():
            if "turbo" in variant:
                from chatterbox.tts_turbo import ChatterboxTurboTTS  # type: ignore[import-not-found]

                return ChatterboxTurboTTS.from_local(str(model_path), device=device)
            if "multilingual" in variant:
                from chatterbox.mtl_tts import ChatterboxMultilingualTTS  # type: ignore[import-not-found]

                return ChatterboxMultilingualTTS.from_local(str(model_path), device=device)
            from chatterbox.tts import ChatterboxTTS  # type: ignore[import-not-found]

            return ChatterboxTTS.from_local(str(model_path), device=device)
        if offline:
            raise ModelNotFoundError(
                "Chatterbox weights are not installed. Install them from Models; "
                "Strict Offline Mode stops model downloads."
            )
        if variant == "chatterbox-multilingual":
            from chatterbox.mtl_tts import ChatterboxMultilingualTTS  # type: ignore[import-not-found]

            return ChatterboxMultilingualTTS.from_pretrained(device=device)
        if variant == "chatterbox-turbo":
            from chatterbox.tts_turbo import ChatterboxTurboTTS  # type: ignore[import-not-found]

            return ChatterboxTurboTTS.from_pretrained(device=device)
        if "/" in variant:
            from huggingface_hub import snapshot_download
            from chatterbox.tts import ChatterboxTTS  # type: ignore[import-not-found]

            local_dir = snapshot_download(repo_id=variant)
            return ChatterboxTTS.from_local(local_dir, device=device)
        from chatterbox.tts import ChatterboxTTS  # type: ignore[import-not-found]

        return ChatterboxTTS.from_pretrained(device=device)
    except ModelNotFoundError:
        raise
    except Exception as exc:
        raise ModelLoadError(f"Failed to load Chatterbox ({variant}): {exc}") from exc


class ChatterboxEngine(OptionalLocalEngine):
    """Resemble AI Chatterbox optional plugin with zero-shot cloning."""

    plugin_id = "chatterbox"
    default_voice = "default"
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        device: str = "cpu",
        variant: str = "chatterbox-turbo",
        model_path: Optional[Path] = None,
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.device = device or "cpu"
        self.variant = variant
        self.model_path = model_path
        self._conditionals_cache: "OrderedDict[tuple, Any]" = OrderedDict()
        self._conditionals_lock = threading.Lock()
        super().__init__(
            voices=CHATTERBOX_VOICES,
            runtime_factory=runtime_factory or (lambda: _default_runtime_factory(self.device, self.variant, self.model_path)),
        )

    def _conditionals_key(
        self, runtime: Any, prompt: Path, exaggeration: float
    ) -> Optional[tuple]:
        try:
            stat = prompt.stat()
        except OSError:
            return None
        return (
            id(runtime),
            os.path.abspath(str(prompt)),
            stat.st_mtime_ns,
            stat.st_size,
            round(float(exaggeration), 4),
        )

    def _prepare_conditionals(
        self,
        runtime: Any,
        prompt: Path,
        exaggeration: float,
    ) -> Any:
        """Return cached speaker conditionals for a reference clip, or None.

        Re-encoding the same reference for every line of an audiobook is the
        slow part of cloning; caching turns that 10-50x repetition into one
        encode. The cache is keyed by the clip's absolute path, mtime, size and
        exaggeration, so editing or replacing the clip invalidates it.
        """
        prepare = getattr(runtime, "prepare_conditionals", None)
        if not callable(prepare):
            return None
        key = self._conditionals_key(runtime, prompt, exaggeration)
        if key is None:
            return None
        with self._conditionals_lock:
            cached = self._conditionals_cache.get(key)
            if cached is not None:
                self._conditionals_cache.move_to_end(key)
                return cached
        prepare(str(prompt), exaggeration=exaggeration)
        conditionals = getattr(runtime, "conds", None)
        if conditionals is None:
            return None
        with self._conditionals_lock:
            self._conditionals_cache[key] = conditionals
            self._conditionals_cache.move_to_end(key)
            while len(self._conditionals_cache) > _CONDITIONALS_CACHE_SIZE:
                self._conditionals_cache.popitem(last=False)
        return conditionals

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
        del voice_key, speed, clone_transcript
        apply_seed(parameters.get("seed"), self.device)
        kwargs: dict[str, Any] = {}
        if self.variant == "chatterbox-multilingual":
            kwargs["language_id"] = language.split("-")[0].lower()
        exaggeration = parameters.get("exaggeration")
        exaggeration_value = (
            float(exaggeration) if exaggeration is not None else 0.5
        )
        if clone_wav is not None:
            conditionals = self._prepare_conditionals(
                runtime, Path(clone_wav).expanduser(), exaggeration_value
            )
            if conditionals is not None:
                # The encoded speaker prompt now lives on the runtime, so the
                # next generate() call must not ask for the reference again.
                runtime.conds = conditionals
            else:
                kwargs["audio_prompt_path"] = str(clone_wav)
        if exaggeration is not None and self.variant != "chatterbox-turbo":
            kwargs["exaggeration"] = float(exaggeration)
        cfg_weight = parameters.get("cfg_weight")
        if cfg_weight is not None and self.variant != "chatterbox-turbo":
            kwargs["cfg_weight"] = float(cfg_weight)
        temperature = parameters.get("temperature")
        if temperature is not None:
            kwargs["temperature"] = float(temperature)
        tensor = runtime.generate(text=text, **kwargs)
        if hasattr(tensor, "detach"):
            audio = tensor.detach().cpu().numpy()
        else:
            audio = np.asarray(tensor)
        sr = int(getattr(runtime, "sr", CHATTERBOX_SAMPLE_RATE) or CHATTERBOX_SAMPLE_RATE)
        return np.asarray(audio, dtype=np.float32), sr

    def dispose(self) -> None:
        super().dispose()
        with self._conditionals_lock:
            self._conditionals_cache.clear()
