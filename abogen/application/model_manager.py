"""UI-agnostic offline model and voice pre-download manager.

Replaces the PyQt ``PreDownloadWorker`` logic in ``abogen/pyqt/predownload_gui.py``
with a background service that reports status and streams ``ModelDownloadEvent``
updates over :class:`EventBus`.
"""

from __future__ import annotations

import importlib.util
import threading
from dataclasses import asdict, dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional

from abogen.application.events import EventBus, ModelDownloadEvent
from abogen.domain.model_paths import (
    KOKORO_REPO_ID,
    KOKORO_REPO_REVISION,
    find_cached_hf_file,
)
from abogen.spacy_utils import SPACY_MODELS
from abogen.tts_plugin.utils import get_voices

KOKORO_MODEL_FILES = ("kokoro-v1_0.pth", "config.json")


@dataclass(frozen=True)
class ModelItemStatus:
    id: str
    category: str
    label: str
    installed: bool


@dataclass(frozen=True)
class ModelsStatusSummary:
    kokoro_model: List[ModelItemStatus]
    kokoro_voices: List[ModelItemStatus]
    spacy_models: List[ModelItemStatus]

    @property
    def all_installed(self) -> bool:
        return all(
            item.installed
            for item in (*self.kokoro_model, *self.kokoro_voices, *self.spacy_models)
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "all_installed": self.all_installed,
            "kokoro_model": [asdict(item) for item in self.kokoro_model],
            "kokoro_voices": [asdict(item) for item in self.kokoro_voices],
            "spacy_models": [asdict(item) for item in self.spacy_models],
        }


def _default_is_package_installed(pkg_name: str) -> bool:
    try:
        return importlib.util.find_spec(pkg_name) is not None
    except Exception:
        return False


def _unique_spacy_models() -> List[str]:
    return sorted(set(SPACY_MODELS.values()))


class ModelManager:
    """Checks and pre-downloads Kokoro weights, voices, and spaCy models."""

    def __init__(
        self,
        event_bus: EventBus,
        *,
        hf_cache_check: Optional[Callable[[str, str], Any]] = None,
        hf_download: Optional[Callable[[str, str], Any]] = None,
        spacy_installed_check: Optional[Callable[[str], bool]] = None,
        spacy_download: Optional[Callable[[str], Any]] = None,
        voices_provider: Optional[Callable[[], List[str]]] = None,
    ) -> None:
        self._bus = event_bus
        self._hf_cache_check = hf_cache_check
        self._hf_download = hf_download
        self._spacy_installed_check = spacy_installed_check or _default_is_package_installed
        self._spacy_download = spacy_download
        self._voices_provider = voices_provider or (lambda: list(get_voices("kokoro")))
        self._lock = threading.RLock()
        self._downloading = False
        self._cancel_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def is_downloading(self) -> bool:
        with self._lock:
            return self._downloading

    def _resolve_hf_helpers(self):
        if self._hf_cache_check is not None and self._hf_download is not None:
            return self._hf_cache_check, self._hf_download
        try:
            from huggingface_hub import hf_hub_download

            cache_fn = self._hf_cache_check or (
                lambda repo_id, filename: find_cached_hf_file(repo_id, filename) is not None
            )
            dl_fn = self._hf_download or (
                lambda repo_id, filename: hf_hub_download(
                    repo_id=repo_id,
                    filename=filename,
                    revision=KOKORO_REPO_REVISION if repo_id == KOKORO_REPO_ID else None,
                )
            )
            return cache_fn, dl_fn
        except Exception:
            if self._hf_cache_check is not None:
                return self._hf_cache_check, self._hf_download
            return (lambda repo_id, filename: find_cached_hf_file(repo_id, filename) is not None), None

    def get_status(self) -> ModelsStatusSummary:
        cache_fn, _ = self._resolve_hf_helpers()

        def _hf_installed(filename: str) -> bool:
            if cache_fn is None:
                return False
            try:
                res = cache_fn(KOKORO_REPO_ID, filename)
                if isinstance(res, bool):
                    return res
                return isinstance(res, str) and bool(res)
            except Exception:
                return False

        kokoro_model = [
            ModelItemStatus(
                id=fname,
                category="config" if fname == "config.json" else "model",
                label=fname,
                installed=_hf_installed(fname),
            )
            for fname in KOKORO_MODEL_FILES
        ]

        kokoro_voices = [
            ModelItemStatus(
                id=voice,
                category="voice",
                label=voice,
                installed=_hf_installed(f"voices/{voice}.pt"),
            )
            for voice in self._voices_provider()
        ]

        spacy_models = [
            ModelItemStatus(
                id=model_name,
                category="spacy",
                label=model_name,
                installed=bool(self._spacy_installed_check(model_name)),
            )
            for model_name in _unique_spacy_models()
        ]

        return ModelsStatusSummary(
            kokoro_model=kokoro_model,
            kokoro_voices=kokoro_voices,
            spacy_models=spacy_models,
        )

    def start_download(self, *, categories: Optional[Iterable[str]] = None) -> bool:
        selected = set(categories or ("model", "voices", "spacy"))
        with self._lock:
            if self._downloading:
                return False
            self._downloading = True
            self._cancel_event.clear()
            self._thread = threading.Thread(
                target=self._run_download,
                args=(selected,),
                name="abogen-model-download",
                daemon=True,
            )
            self._thread.start()
            return True

    def cancel(self) -> bool:
        with self._lock:
            if not self._downloading:
                return False
            self._cancel_event.set()
            return True

    def wait(self, timeout: Optional[float] = None) -> None:
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def _emit(
        self,
        category: str,
        status: str,
        message: str,
        progress: Optional[float] = None,
    ) -> None:
        self._bus.publish(
            ModelDownloadEvent(
                category=category,
                status=status,
                message=message,
                progress=progress,
            )
        )

    def _run_download(self, selected: set[str]) -> None:
        try:
            cache_fn, dl_fn = self._resolve_hf_helpers()

            if "voices" in selected:
                self._download_voices(cache_fn, dl_fn)
            if self._cancel_event.is_set():
                self._emit("all", "cancelled", "Model download cancelled")
                return

            if "model" in selected:
                self._download_kokoro_model(cache_fn, dl_fn)
            if self._cancel_event.is_set():
                self._emit("all", "cancelled", "Model download cancelled")
                return

            if "spacy" in selected:
                self._download_spacy_models()
            if self._cancel_event.is_set():
                self._emit("all", "cancelled", "Model download cancelled")
                return

            self._emit("all", "completed", "All requested models processed", progress=1.0)
        except Exception as exc:
            self._emit("all", "warning", f"Model download error: {exc}")
        finally:
            with self._lock:
                self._downloading = False

    def _download_voices(self, cache_fn, dl_fn) -> None:
        if cache_fn is None or dl_fn is None:
            self._emit("voice", "warning", "huggingface_hub not installed; skipping voices")
            return
        voices = self._voices_provider()
        total = max(1, len(voices))
        for idx, voice in enumerate(voices, start=1):
            if self._cancel_event.is_set():
                return
            filename = f"voices/{voice}.pt"
            if cache_fn(KOKORO_REPO_ID, filename):
                self._emit("voice", "installed", f"{idx}/{total}: {voice} already present", idx / total)
                continue
            self._emit("voice", "downloading", f"{idx}/{total}: downloading {voice}...", (idx - 1) / total)
            try:
                dl_fn(KOKORO_REPO_ID, filename)
                self._emit("voice", "downloaded", f"{voice} downloaded", idx / total)
            except Exception as exc:
                self._emit("voice", "warning", f"Could not download {voice}: {exc}", idx / total)

    def _download_kokoro_model(self, cache_fn, dl_fn) -> None:
        if cache_fn is None or dl_fn is None:
            self._emit("model", "warning", "huggingface_hub not installed; skipping Kokoro model")
            return
        total = len(KOKORO_MODEL_FILES)
        for idx, fname in enumerate(KOKORO_MODEL_FILES, start=1):
            if self._cancel_event.is_set():
                return
            category = "config" if fname == "config.json" else "model"
            if cache_fn(KOKORO_REPO_ID, fname):
                self._emit(category, "installed", f"{fname} already present", idx / total)
                continue
            self._emit(category, "downloading", f"Downloading {fname}...", (idx - 1) / total)
            try:
                dl_fn(KOKORO_REPO_ID, fname)
                self._emit(category, "downloaded", f"{fname} downloaded", idx / total)
            except Exception as exc:
                self._emit(category, "warning", f"Could not download {fname}: {exc}", idx / total)

    def _download_spacy_models(self) -> None:
        dl_fn = self._spacy_download
        if dl_fn is None:
            try:
                import spacy.cli as spacy_cli

                dl_fn = spacy_cli.download
            except Exception:
                self._emit("spacy", "warning", "spaCy not installed; skipping spaCy models")
                return

        models = _unique_spacy_models()
        total = max(1, len(models))
        for idx, model_name in enumerate(models, start=1):
            if self._cancel_event.is_set():
                return
            if self._spacy_installed_check(model_name):
                self._emit("spacy", "installed", f"{idx}/{total}: {model_name} already installed", idx / total)
                continue
            from abogen.offline_mode import is_offline_mode

            if is_offline_mode():
                self._emit(
                    "spacy",
                    "warning",
                    f"{idx}/{total}: {model_name} is not installed and Strict Offline Mode is enabled",
                    idx / total,
                )
                continue
            self._emit("spacy", "downloading", f"{idx}/{total}: downloading {model_name}...", (idx - 1) / total)
            try:
                dl_fn(model_name)
                self._emit("spacy", "downloaded", f"{model_name} downloaded", idx / total)
            except Exception as exc:
                self._emit("spacy", "warning", f"Could not download {model_name}: {exc}", idx / total)


__all__ = [
    "KOKORO_MODEL_FILES",
    "KOKORO_REPO_ID",
    "ModelItemStatus",
    "ModelManager",
    "ModelsStatusSummary",
]
