"""spaCy language-model management and shared model status helpers.

Local TTS models and the shared audio.cpp runtime are managed by
:class:`abogen.application.engines.service.EngineService`. This module keeps the
spaCy sentence-segmentation model downloader and deletion flow plus the small
status projection used by the HTTP/CLI hosts.
"""

from __future__ import annotations

import importlib.util
import logging
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from abogen.application.events import EventBus, ModelDownloadEvent
from abogen.domain.model_paths import format_size_bytes, resolve_active_model_folder
from abogen.domain.normalization.spacy_utils import SPACY_MODELS

_log = logging.getLogger("abogen.runtime")


def is_package_installed(pkg_name: str) -> bool:
    try:
        return importlib.util.find_spec(pkg_name) is not None
    except Exception:
        return False


def unique_spacy_models() -> List[str]:
    return sorted(set(SPACY_MODELS.values()))


SPACY_MODEL_META: Dict[str, Dict[str, Any]] = {
    "en_core_web_sm": {"label": "English (en-US, en-GB)", "size_bytes": 12_800_000},
    "es_core_news_sm": {"label": "Spanish (es)", "size_bytes": 12_900_000},
    "fr_core_news_sm": {"label": "French (fr)", "size_bytes": 16_300_000},
    "it_core_news_sm": {"label": "Italian (it)", "size_bytes": 13_000_000},
    "pt_core_news_sm": {"label": "Portuguese (pt-BR)", "size_bytes": 13_500_000},
    "zh_core_web_sm": {"label": "Chinese (zh)", "size_bytes": 46_000_000},
    "ja_core_news_sm": {"label": "Japanese (ja)", "size_bytes": 13_000_000},
    "xx_sent_ud_sm": {"label": "Multilingual / Hindi (hi)", "size_bytes": 4_500_000},
}


@dataclass(frozen=True)
class ModelItemStatus:
    id: str
    category: str
    label: str
    installed: bool


@dataclass(frozen=True)
class ModelsStatusSummary:
    spacy_models: List[ModelItemStatus]

    @property
    def all_installed(self) -> bool:
        return all(item.installed for item in self.spacy_models)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "all_installed": self.all_installed,
            "spacy_models": [asdict(item) for item in self.spacy_models],
        }


class ModelManager:
    """Manages spaCy language model installs and status reporting."""

    def __init__(
        self,
        event_bus: EventBus,
        *,
        spacy_installed_check: Optional[Callable[[str], bool]] = None,
        spacy_download: Optional[Callable[[str], Any]] = None,
        activity: Any = None,
        cache_ttl: float = 5.0,
    ) -> None:
        self._bus = event_bus
        self._spacy_installed_check = spacy_installed_check or is_package_installed
        self._spacy_download = spacy_download
        self._activity = activity
        self._lock = threading.RLock()
        self._installing = False
        self._active_model_id: Optional[str] = None
        self._install_proc: Optional[subprocess.Popen[str]] = None
        self._cancel_event = threading.Event()
        self._install_thread: Optional[threading.Thread] = None
        self._cache_ttl = max(0.0, float(cache_ttl))
        self._cache_lock = threading.RLock()
        self._status_cache: Optional[tuple] = None

    def set_activity(self, activity: Any) -> None:
        """Attach the shared activity registry used by model operations."""
        self._activity = activity

    def _invalidate_model_cache(self) -> None:
        with self._cache_lock:
            self._status_cache = None

    @property
    def is_installing(self) -> bool:
        with self._lock:
            return self._installing

    @property
    def active_model_id(self) -> Optional[str]:
        with self._lock:
            return self._active_model_id if self._installing else None

    def get_status(self, *, refresh: bool = False) -> ModelsStatusSummary:
        now = time.monotonic()
        if not refresh:
            with self._cache_lock:
                cached = self._status_cache
                if cached is not None and now - cached[0] < self._cache_ttl:
                    return ModelsStatusSummary(spacy_models=list(cached[1].spacy_models))
        spacy_models = [
            ModelItemStatus(
                id=model_name,
                category="spacy",
                label=model_name,
                installed=bool(self._spacy_installed_check(model_name)),
            )
            for model_name in unique_spacy_models()
        ]
        summary = ModelsStatusSummary(spacy_models=spacy_models)
        with self._cache_lock:
            self._status_cache = (
                time.monotonic(),
                ModelsStatusSummary(spacy_models=list(summary.spacy_models)),
            )
        return summary

    def list_spacy_models(self, *, refresh: bool = False) -> List[Dict[str, Any]]:
        """Return spaCy model rows for the model catalogue payload (cached)."""
        summary = self.get_status(refresh=refresh)
        status_by_id = {item.id: item.installed for item in summary.spacy_models}
        entries: List[Dict[str, Any]] = []
        for model_name in unique_spacy_models():
            meta = SPACY_MODEL_META.get(model_name, {})
            size_b = int(meta.get("size_bytes") or 15_000_000)
            entries.append(
                {
                    "id": model_name,
                    "label": str(meta.get("label") or model_name),
                    "size_bytes": size_b,
                    "size_label": format_size_bytes(size_b),
                    "installed": bool(status_by_id.get(model_name, False)),
                    "license_name": "MIT",
                }
            )
        return entries

    def start_spacy_model_install(self, model_name: str) -> Dict[str, Any]:
        """Download an allowlisted spaCy segmentation model asynchronously."""
        valid = set(unique_spacy_models())
        if model_name not in valid:
            raise ValueError(f"Unknown or non-allowlisted spaCy model: {model_name}")

        from abogen.offline_mode import is_offline_mode

        if is_offline_mode():
            raise RuntimeError("Strict Offline Mode is enabled; downloads are blocked.")

        with self._lock:
            if self._installing:
                raise RuntimeError(
                    f"Another spaCy install is already running ({self._active_model_id})."
                )
            cmd = [sys.executable, "-m", "spacy", "download", model_name]
            category = f"spacy:{model_name}"
            log_path = self._spacy_log_path(model_name)
            self._cancel_event.clear()
            self._invalidate_model_cache()
            self._installing = True
            self._active_model_id = category
            if self._activity is not None:
                label = str(
                    SPACY_MODEL_META.get(model_name, {}).get("label") or model_name
                )
                size_bytes = int(
                    SPACY_MODEL_META.get(model_name, {}).get("size_bytes") or 0
                )
                try:
                    self._activity.start(
                        kind="model_download",
                        title=f"Installing spaCy language model {label}",
                        subtitle=f"Downloading {model_name}",
                        route="/models",
                        actions=["cancel", "open", "details"],
                        metadata={
                            "engine_id": "spacy",
                            "model_id": model_name,
                            "variant_id": category,
                            "size_bytes": size_bytes,
                        },
                        activity_id=category,
                        log_path=str(log_path) if log_path is not None else "",
                    )
                    self._activity.register_cancel(
                        category, lambda: self._cancel_spacy_install()
                    )
                except Exception:
                    pass
            _log.info("spaCy [%s] starting download", model_name)
            self._install_thread = threading.Thread(
                target=self._run_spacy_download_proc,
                args=(model_name, category, cmd, log_path),
                name=f"abogen-spacy-{model_name}",
                daemon=True,
            )
            self._install_thread.start()
            return {
                "ok": True,
                "started": True,
                "model_id": model_name,
                "active_model_id": category,
                "activity_id": category,
                "message": f"Downloading spaCy language model {model_name}...",
            }

    @staticmethod
    def _spacy_log_path(model_name: str) -> Optional[Path]:
        try:
            log_dir = Path(resolve_active_model_folder()).expanduser() / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            return log_dir / f"spacy-{model_name}.log"
        except Exception:
            return None

    def _cancel_spacy_install(self) -> bool:
        return self.cancel()

    @staticmethod
    def _stop_process(proc: Any, *, timeout: float = 5.0) -> int:
        try:
            result = proc.wait(timeout=timeout)
            return -1 if result is None else int(result)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                result = proc.wait(timeout=timeout)
                return -9 if result is None else int(result)
            except Exception:
                return -9
        except Exception:
            return -1

    def delete_spacy_model(self, model_name: str) -> bool:
        """Uninstall an allowlisted spaCy language model package."""
        valid = set(unique_spacy_models())
        if model_name not in valid:
            raise ValueError(f"Unknown or non-allowlisted spaCy model: {model_name}")
        if not self._spacy_installed_check(model_name):
            return False
        pkg_name = model_name.replace("_", "-")
        if is_package_installed("pip"):
            cmd = [sys.executable, "-m", "pip", "uninstall", "-y", pkg_name]
        else:
            uv_bin = shutil.which("uv")
            if not uv_bin:
                raise RuntimeError("Neither pip nor uv is available to uninstall spaCy model.")
            cmd = [uv_bin, "pip", "uninstall", "--python", sys.executable, pkg_name]
        _log.info("spaCy [%s] removing package %s", model_name, pkg_name)
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=120, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(
                f"Timed out removing spaCy model {model_name}."
            ) from exc
        output = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if output:
            for line in output.splitlines():
                if line.strip():
                    _log.info("spaCy [%s] %s", model_name, line.strip())
        if proc.returncode == 0:
            self._invalidate_model_cache()
            _log.info("spaCy [%s] removed", model_name)
        else:
            _log.warning(
                "spaCy [%s] removal failed with exit code %s", model_name, proc.returncode
            )
        return proc.returncode == 0

    def cancel(self) -> bool:
        with self._lock:
            if not self._installing:
                return False
            self._cancel_event.set()
            proc = self._install_proc
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
        return True

    def wait(self, timeout: Optional[float] = None) -> None:
        thread = self._install_thread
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

    def _activity_update(self, activity_id: str, **patch: Any) -> None:
        if self._activity is None:
            return
        try:
            self._activity.update(activity_id, **patch)
        except Exception:
            pass

    def _activity_finish(self, activity_id: str, **patch: Any) -> None:
        if self._activity is None:
            return
        try:
            self._activity.complete(activity_id, **patch)
        except Exception:
            pass

    def _activity_fail(
        self,
        activity_id: str,
        *,
        message: str,
        error: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        if self._activity is None:
            return
        payload = dict(metadata or {})
        try:
            from abogen.application.engines.service import classify_install_error

            classification = classify_install_error(error)
            payload.update(classification)
        except Exception:
            pass
        try:
            self._activity.fail(
                activity_id,
                message=message,
                error=error,
                actions=["retry", "details", "dismiss"],
                metadata=payload or None,
            )
        except Exception:
            pass

    def _activity_cancel(self, activity_id: str, message: str = "Cancelled") -> None:
        if self._activity is None:
            return
        try:
            self._activity.update(
                activity_id,
                state="cancelled",
                message=message,
                error="",
                actions=["dismiss", "open"],
            )
        except Exception:
            pass

    def _run_spacy_download_proc(
        self,
        model_name: str,
        category: str,
        cmd: List[str],
        log_path: Optional[Path] = None,
    ) -> None:
        last_line = ""
        log_handle: Any = None
        try:
            if log_path is not None:
                try:
                    log_path.parent.mkdir(parents=True, exist_ok=True)
                    log_handle = open(log_path, "a", encoding="utf-8")
                    log_handle.write(
                        f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} installing "
                        f"spaCy language model {model_name} ===\n"
                    )
                    log_handle.flush()
                except OSError:
                    log_handle = None

            def _log_line(text: str) -> None:
                if not text:
                    return
                _log.info("spaCy [%s] %s", model_name, text)
                if log_handle is not None:
                    try:
                        log_handle.write(text + "\n")
                        log_handle.flush()
                    except OSError:
                        pass

            def _report(status: str, message: str, progress: Optional[float] = None) -> None:
                self._emit(category, status, message, progress)
                if status == "installed":
                    status = "completed"
                if status == "warning":
                    status = "failed"
                if status not in {"downloading", "completed", "failed", "cancelled"}:
                    return
                if status in {"completed", "failed", "cancelled"}:
                    if status == "completed":
                        self._activity_finish(
                            category,
                            message=message,
                            result_summary="spaCy language model installed.",
                            actions=["open", "dismiss"],
                        )
                    elif status == "cancelled":
                        self._activity_cancel(category, message)
                    else:
                        self._activity_fail(
                            category,
                            message=f"Could not install {model_name}",
                            error=message,
                        )
                    return
                patch: Dict[str, Any] = {"message": message, "progress": progress}
                self._activity_update(category, **patch)

            if self._cancel_event.is_set():
                _report("cancelled", f"Cancelled {model_name} download.")
                return
            _report("downloading", f"Downloading spaCy model {model_name}...", 0.1)
            _log_line(f"Downloading spaCy model {model_name}...")
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
            )
            with self._lock:
                self._install_proc = proc
                cancelled_early = self._cancel_event.is_set()
            if cancelled_early:
                try:
                    proc.terminate()
                except Exception:
                    pass
            step = 0
            try:
                if proc.stdout is not None:
                    for raw_line in proc.stdout:
                        line = raw_line.strip()
                        if line:
                            last_line = line
                            step += 1
                            _log_line(line)
                            _report(
                                "downloading",
                                line[:180],
                                min(0.92, 0.15 + step * 0.06),
                            )
                        if self._cancel_event.is_set():
                            try:
                                proc.terminate()
                            except Exception:
                                pass
                            break
            finally:
                if proc.stdout is not None:
                    try:
                        proc.stdout.close()
                    except Exception:
                        pass
                if self._cancel_event.is_set() and proc.poll() is None:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
            rc = self._stop_process(
                proc,
                timeout=5.0 if self._cancel_event.is_set() else 30.0,
            )
            if self._cancel_event.is_set():
                _log_line(f"Cancelled {model_name} download.")
                _report("cancelled", f"Cancelled {model_name} download.")
                return
            if rc != 0:
                error = (
                    f"Failed to download {model_name}: {last_line or f'exit code {rc}'}"
                )
                _log_line(error)
                _report("warning", error)
                return
            message = f"Installed spaCy model {model_name}."
            _log_line(message)
            _report("completed", message, 1.0)
        except Exception as exc:
            error = f"Could not download {model_name}: {exc}"
            _report("warning", error)
            try:
                _log_line(error)
            except Exception:
                _log.warning("spaCy [%s] %s", model_name, error)
        finally:
            if log_handle is not None:
                try:
                    log_handle.close()
                except Exception:
                    pass
            if self._activity is not None:
                try:
                    self._activity.unregister_cancel(category)
                except Exception:
                    pass
            with self._lock:
                self._install_proc = None
                self._installing = False
                self._active_model_id = None
            self._invalidate_model_cache()


__all__ = [
    "ModelItemStatus",
    "ModelManager",
    "ModelsStatusSummary",
    "SPACY_MODEL_META",
    "is_package_installed",
    "unique_spacy_models",
]
