"""Engine catalogue and long-running install operations for the UI.

This service is the single place the web UI talks to. It combines the engine
manifest (what exists), the model store (what is installed and verified) and
the runtime manager (whether an isolated environment can load it). Loading is
never part of a catalogue request: it only reads records and markers.

Installs run one at a time per engine. Runtime install and weight download are
one user-visible action, reported through the activity registry with a stable
cancel action.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from abogen.application.engines.model_store import (
    INSTALL_STATE_BROKEN,
    INSTALL_STATE_INSTALLED,
    INSTALL_STATE_UPDATE_AVAILABLE,
    DownloadCancelled,
    ModelStore,
    get_model_store,
)
from abogen.application.engines.runtime_manager import (
    RuntimeInstallCancelled,
    RuntimeManager,
    get_runtime_manager,
)
from abogen.domain import huggingface_token
from abogen.domain.engine_manifest import (
    CAPABILITY_LABELS,
    ENGINE_MANIFESTS,
    EngineManifest,
    VariantManifest,
    get_engine,
    get_variant,
    iter_variants,
    order_capabilities,
)
from abogen.domain.model_paths import format_size_bytes, validate_model_folder


@dataclass
class _Operation:
    engine_id: str
    variant_id: str
    activity_id: str
    cancel: threading.Event
    thread: threading.Thread
    started_at: float


def _same_folder(first: str, second: str) -> bool:
    if not str(first or "").strip() or not str(second or "").strip():
        return False
    try:
        return Path(first).expanduser().resolve() == Path(second).expanduser().resolve()
    except OSError:
        return str(first) == str(second)


@dataclass
class _PendingInstall:
    """One selected model waiting for the engine's current install to finish."""

    variant_id: str
    activity_id: str
    custom: bool = False
    target_folder: Optional[str] = None


class EngineService:
    """Catalogue projection and install/cancel operations."""

    def __init__(
        self,
        *,
        activity: Any = None,
        model_store: Optional[ModelStore] = None,
        runtime_manager: Optional[RuntimeManager] = None,
        settings_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        settings_updater: Optional[Callable[[Dict[str, Any]], Any]] = None,
        compatibility_ttl: float = 30.0,
    ) -> None:
        self._activity = activity
        self._model_store = model_store
        self._runtime_manager = runtime_manager
        self._settings_provider = settings_provider
        self._settings_updater = settings_updater
        self._compatibility_ttl = compatibility_ttl
        self._lock = threading.RLock()
        self._operations: Dict[str, _Operation] = {}
        self._pending: Dict[str, Deque[_PendingInstall]] = {}
        self._moves: Dict[str, threading.Event] = {}
        self._compat_cache: Dict[str, Tuple[float, Any]] = {}
        self._hardware_cache: Tuple[float, Any] = (0.0, None)

    # -- lazily resolved dependencies ---------------------------------

    @property
    def store(self) -> ModelStore:
        return self._model_store or get_model_store()

    @property
    def runtime(self) -> RuntimeManager:
        return self._runtime_manager or get_runtime_manager()

    @property
    def activity(self) -> Any:
        return self._activity

    def set_activity(self, activity: Any) -> None:
        self._activity = activity

    def set_settings_hooks(
        self,
        *,
        provider: Callable[[], Dict[str, Any]],
        updater: Callable[[Dict[str, Any]], Any],
    ) -> None:
        self._settings_provider = provider
        self._settings_updater = updater

    # -- settings ------------------------------------------------------

    def _settings(self) -> Dict[str, Any]:
        if self._settings_provider is not None:
            try:
                value = self._settings_provider()
                if isinstance(value, dict):
                    return value
            except Exception:
                pass
        try:
            from abogen.domain.settings_core import load_settings

            value = load_settings()
            return value if isinstance(value, dict) else {}
        except Exception:
            return {}

    def _update_settings(self, patch: Dict[str, Any]) -> None:
        if self._settings_updater is not None:
            try:
                self._settings_updater(patch)
                return
            except Exception:
                pass
        try:
            from abogen.domain.settings_core import save_settings

            save_settings(patch)
        except Exception:
            pass

    def _active_models(self) -> Dict[str, str]:
        raw = self._settings().get("engine_models")
        if not isinstance(raw, dict):
            return {}
        return {str(key): str(value) for key, value in raw.items() if value}

    # -- model storage folders ----------------------------------------

    def _storage_settings(self) -> Tuple[List[str], str, bool]:
        settings = self._settings()
        raw = settings.get("model_folders")
        folders: List[str] = []
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, str) and item.strip():
                    folders.append(item.strip())
        elif isinstance(raw, str) and raw.strip():
            folders.append(raw.strip())
        active = str(settings.get("active_model_folder") or "").strip()
        configured = bool(settings.get("model_storage_configured"))
        if not active and folders:
            active = folders[0]
        return folders, active, configured

    def list_storage_folders(self) -> Dict[str, Any]:
        """Return configured storage folders without creating or deleting anything."""
        folders, active, configured = self._storage_settings()
        items: List[Dict[str, Any]] = []
        for folder in folders:
            info = validate_model_folder(folder, create=False)
            items.append(
                {
                    "path": info["path"] or folder,
                    "configured_path": folder,
                    "exists": bool(info["writable"]) or Path(folder).expanduser().is_dir(),
                    "writable": bool(info["writable"]),
                    "free_bytes": int(info["free_bytes"]),
                    "free_label": format_size_bytes(int(info["free_bytes"])),
                    "warning": info["warning"],
                    "error": info["error"],
                    "active": _same_folder(folder, active),
                }
            )
        return {
            "folders": items,
            "active_model_folder": active,
            "model_storage_configured": configured,
            "models_dir": str(self.store.models_dir),
            "runtimes_dir": str(self.runtime.runtimes_dir),
        }

    def add_storage_folder(self, path: str) -> Dict[str, Any]:
        """Register a storage folder. Existing files are never touched."""
        info = validate_model_folder(path)
        if not info["ok"]:
            return {"ok": False, "message": info["error"], "validation": info}
        resolved = info["path"]
        folders, active, configured = self._storage_settings()
        if not any(_same_folder(item, resolved) for item in folders):
            folders.append(resolved)
        if not active:
            active = resolved
        self._update_settings(
            {
                "model_folders": folders,
                "active_model_folder": active,
                "model_storage_configured": True,
            }
        )
        return {
            "ok": True,
            "folder": resolved,
            "active_model_folder": active,
            "model_storage_configured": True,
            "folders": folders,
            "validation": info,
        }

    def remove_storage_folder(self, path: str) -> Dict[str, Any]:
        """Unregister a storage folder without deleting any model files."""
        folders, active, _configured = self._storage_settings()
        remaining = [item for item in folders if not _same_folder(item, path)]
        removed = len(remaining) != len(folders)
        if not removed:
            return {"ok": False, "message": "That folder is not registered.", "folders": folders}
        new_active = active
        if _same_folder(active, path):
            new_active = remaining[0] if remaining else ""
        self._update_settings(
            {
                "model_folders": remaining,
                "active_model_folder": new_active,
                "model_storage_configured": bool(remaining),
            }
        )
        return {
            "ok": True,
            "folder": path,
            "active_model_folder": new_active,
            "model_storage_configured": bool(remaining),
            "folders": remaining,
        }

    def set_active_storage_folder(self, path: str) -> Dict[str, Any]:
        """Choose where new model and runtime installs are written."""
        info = validate_model_folder(path)
        if not info["ok"]:
            return {"ok": False, "message": info["error"], "validation": info}
        resolved = info["path"]
        folders, _active, _configured = self._storage_settings()
        if not any(_same_folder(item, resolved) for item in folders):
            folders.append(resolved)
        self._update_settings(
            {
                "model_folders": folders,
                "active_model_folder": resolved,
                "model_storage_configured": True,
            }
        )
        return {
            "ok": True,
            "active_model_folder": resolved,
            "model_storage_configured": True,
            "folders": folders,
            "validation": info,
        }

    def start_move_variant(
        self, variant_id: str, target_folder: str
    ) -> Dict[str, Any]:
        """Move a verified install to another folder, tracked as an activity."""
        record = self.store.get_record(variant_id)
        if record is None:
            return {"started": False, "message": f"Unknown model: {variant_id}"}
        info = validate_model_folder(target_folder, create=False)
        if not info["ok"] and info["error"] and "not available" not in info["error"]:
            return {"started": False, "message": info["error"], "validation": info}
        target = info["path"] or str(Path(target_folder).expanduser())
        name = record.custom_name or variant_id
        activity_id = f"model_move:{variant_id}"
        with self._lock:
            if activity_id in self._moves:
                return {"started": False, "message": f"{name} is already moving."}
            cancel = threading.Event()
            self._moves[activity_id] = cancel
            self._activity_start(
                kind="model_move",
                title=f"Moving {name}",
                subtitle=f"To {target}",
                engine_id=record.engine_id,
                variant_id=variant_id,
                metadata={
                    "engine_id": record.engine_id,
                    "variant_id": variant_id,
                    "target_folder": target,
                },
            )
            thread = threading.Thread(
                target=self._run_move_variant,
                args=(variant_id, target, activity_id, cancel),
                name=f"abogen-move-{variant_id}",
                daemon=True,
            )
            if self._activity is not None:
                try:
                    self._activity.register_cancel(
                        activity_id, lambda: cancel.set()
                    )
                except Exception:
                    pass
            thread.start()
        return {
            "started": True,
            "variant_id": variant_id,
            "activity_id": activity_id,
            "target_folder": target,
            "message": f"Moving {name}.",
        }

    def _run_move_variant(
        self,
        variant_id: str,
        target: str,
        activity_id: str,
        cancel: threading.Event,
    ) -> None:
        try:
            self.store.move_variant(
                variant_id,
                Path(target),
                progress=lambda ratio, message: self._activity_update(
                    activity_id,
                    progress=min(0.995, max(0.0, ratio)),
                    message=message,
                ),
                cancel_event=cancel,
            )
            if cancel.is_set():
                self._activity_cancel(activity_id)
                return
            self._activity_finish(
                activity_id,
                message="The model was moved",
                result_summary=f"Verified and stored in {target}.",
                actions=["open", "dismiss"],
            )
        except DownloadCancelled:
            self._activity_cancel(activity_id)
        except Exception as exc:
            self._activity_fail(
                activity_id,
                message="Could not move the model",
                error=str(exc) or type(exc).__name__,
            )
        finally:
            with self._lock:
                self._moves.pop(activity_id, None)
            if self._activity is not None:
                try:
                    self._activity.unregister_cancel(activity_id)
                except Exception:
                    pass

    # -- hardware and compatibility -----------------------------------

    def hardware(self, *, refresh: bool = False) -> Any:
        now = time.monotonic()
        cached_at, cached = self._hardware_cache
        if cached is not None and not refresh and now - cached_at < 60.0:
            return cached
        report = self.runtime.hardware(refresh=refresh)
        self._hardware_cache = (now, report)
        return report

    def compatibility(self, engine: EngineManifest, *, refresh: bool = False) -> Any:
        now = time.monotonic()
        cached_at, cached = self._compat_cache.get(engine.id, (0.0, None))
        if cached is not None and not refresh and now - cached_at < self._compatibility_ttl:
            return cached
        report = self.runtime.compatibility(engine.id)
        self._compat_cache[engine.id] = (now, report)
        return report

    # -- catalogue -----------------------------------------------------

    def catalog(self, *, refresh: bool = False) -> Dict[str, Any]:
        """Return every engine, its variants and their verified states."""
        active_models = self._active_models()
        preferences = self._settings().get("engine_variant_preferences")
        if not isinstance(preferences, dict):
            preferences = {}
        storage_folders, active_folder, storage_configured = self._storage_settings()
        hardware = self.hardware(refresh=refresh)
        engines: List[Dict[str, Any]] = []
        flat: List[Dict[str, Any]] = []

        for engine in ENGINE_MANIFESTS:
            runtime_status = self.runtime.status(engine.id)
            compatibility = self.compatibility(engine, refresh=refresh)
            variants: List[Dict[str, Any]] = []
            for variant in engine.variants:
                state = self.store.state_for(engine, variant)
                record = self.store.get_record(variant.id)
                installed = bool(state.installed)
                runtime_required = self._runtime_required(engine)
                runtime_ready = runtime_status.installed or not runtime_required
                ready = installed and runtime_ready
                item = variant.to_dict()
                item.update(
                    {
                        "engine_id": engine.id,
                        "engine_name": engine.name,
                        "state": state.state,
                        "installed": installed,
                        "ready": ready,
                        "broken_reason": state.broken_reason,
                        "size_on_disk": state.size_on_disk,
                        "size_on_disk_label": format_size_bytes(state.size_on_disk),
                        "size_label": format_size_bytes(variant.size_bytes)
                        if variant.size_bytes
                        else "",
                        "installed_at": state.installed_at,
                        "verified_at": state.verified_at,
                        "legacy": state.legacy,
                        "storage_folder": state.storage_folder,
                        "is_custom": bool(state.custom or (record and record.custom)),
                        "custom_name": (record.custom_name if record else "") or "",
                        "source": (record.source if record is not None else variant.source),
                        "local_path": (
                            record.installed_path
                            if record is not None and record.source == "local"
                            else ""
                        ),
                        "is_default": variant.is_default,
                        "is_manifest": not bool(state.custom or (record and record.custom)),
                        "supports_cloning": "voice_cloning" in variant.capabilities,
                        "capability_labels": [
                            CAPABILITY_LABELS.get(capability, capability)
                            for capability in variant.capabilities
                        ],
                        "runtime_required": runtime_required,
                        "runtime_installed": runtime_status.installed,
                        "runtime_state": runtime_status.state,
                        "dependency_required": runtime_required,
                        "dependency_installed": runtime_ready,
                        "is_core": False,
                        "install_extra": "",
                        "pip_packages": list(engine.runtime.packages),
                        "check_module": (
                            engine.runtime.modules[0] if engine.runtime.modules else ""
                        ),
                        "compatible": compatibility.compatible,
                        "compatibility_reasons": list(compatibility.reasons),
                        "compatibility_warnings": list(compatibility.warnings),
                        "active": active_models.get(engine.id) == variant.id,
                    }
                )
                variants.append(item)
                flat.append(item)

            known_ids = {item["id"] for item in variants}
            for record in self.store.list_records():
                if record.engine_id != engine.id or record.variant_id in known_ids:
                    continue
                state = self.store.state_for_record(record)
                template = engine.variant(record.variant_id) or self._default_variant_template(engine)
                if template is None:
                    continue
                capabilities = order_capabilities(
                    record.custom_capabilities or template.capabilities
                )
                item = template.to_dict()
                item.update(
                    {
                        "id": record.variant_id,
                        "name": record.custom_name or record.variant_id,
                        "description": "Custom weights registered by you.",
                        "capabilities": list(capabilities),
                        "capability_labels": [
                            CAPABILITY_LABELS.get(capability, capability)
                            for capability in capabilities
                        ],
                        "engine_id": engine.id,
                        "engine_name": engine.name,
                        "state": state.state,
                        "installed": bool(state.installed),
                        "ready": bool(state.installed and runtime_status.installed),
                        "broken_reason": state.broken_reason,
                        "size_on_disk": state.size_on_disk,
                        "size_on_disk_label": format_size_bytes(state.size_on_disk),
                        "installed_at": state.installed_at,
                        "verified_at": state.verified_at,
                        "legacy": state.legacy,
                        "storage_folder": state.storage_folder,
                        "is_custom": True,
                        "custom_name": record.custom_name,
                        "source": record.source,
                        "local_path": record.installed_path if record.source == "local" else "",
                        "is_default": False,
                        "is_manifest": False,
                        "supports_cloning": "voice_cloning" in capabilities,
                        "runtime_required": runtime_required,
                        "runtime_installed": runtime_status.installed,
                        "runtime_state": runtime_status.state,
                        "dependency_installed": runtime_status.installed or not runtime_required,
                        "compatible": compatibility.compatible,
                        "compatibility_reasons": list(compatibility.reasons),
                        "compatibility_warnings": list(compatibility.warnings),
                        "active": active_models.get(engine.id) == record.variant_id,
                    }
                )
                variants.append(item)
                flat.append(item)

            active_variant = active_models.get(engine.id) or self._default_active_id(engine, variants)
            collected = list(engine.capabilities)
            for item in variants:
                collected.extend(item.get("capabilities") or ())
            engine_capabilities = list(order_capabilities(collected))
            engine_payload = {
                "id": engine.id,
                "name": engine.name,
                "version": engine.version,
                "description": engine.description,
                "help_text": engine.help_text,
                "author": engine.author,
                "license_name": engine.license_name,
                "license_url": engine.license_url,
                "model_card_url": engine.model_card_url,
                "source_url": engine.source_url,
                "docs_url": engine.docs_url,
                "languages": list(engine.languages),
                "capabilities": engine_capabilities,
                "capability_labels": [
                    CAPABILITY_LABELS.get(capability, capability)
                    for capability in engine_capabilities
                ],
                "variants": variants,
                "active_variant": active_variant,
                "installed_count": sum(1 for item in variants if item["installed"]),
                "ready_count": sum(1 for item in variants if item["ready"]),
                "runtime": runtime_status.to_dict(),
                "runtime_required": self._runtime_required(engine),
                "compatibility": compatibility.to_dict(),
                "installed_size_bytes": sum(item["size_on_disk"] for item in variants),
                "total_size_bytes": sum(variant.size_bytes for variant in engine.variants),
                "enabled": engine.enabled,
                "unavailable_reason": engine.unavailable_reason,
                "busy": self.is_busy(engine.id),
                "busy_variant": (
                    self.operation_for(engine.id).variant_id
                    if self.operation_for(engine.id) is not None
                    else ""
                ),
            }
            engine_payload["installed_size_label"] = format_size_bytes(
                engine_payload["installed_size_bytes"]
            )
            engine_payload["total_size_label"] = format_size_bytes(
                engine_payload["total_size_bytes"]
            )
            engines.append(engine_payload)

        return {
            "engines": engines,
            "models": flat,
            "active_models": active_models,
            "preferences": preferences,
            "models_dir": str(self.store.models_dir),
            "runtimes_dir": str(self.runtime.runtimes_dir),
            "storage_folders": storage_folders,
            "active_model_folder": active_folder,
            "model_storage_configured": storage_configured,
            "hardware": hardware.to_dict(),
            "hf_token": huggingface_token.status(),
            "disk_free_bytes": int(hardware.disk_free_bytes),
            "disk_free_label": format_size_bytes(int(hardware.disk_free_bytes)),
            "platform": hardware.system,
        }

    @staticmethod
    def _runtime_required(engine: EngineManifest) -> bool:
        runtime = engine.runtime
        return bool(
            runtime.packages
            or runtime.torch
            or runtime.git_url
            or runtime.modules
            or runtime.requirements_files
        )

    @staticmethod
    def _default_variant_template(engine: EngineManifest) -> Optional[VariantManifest]:
        for variant in engine.variants:
            if variant.is_default:
                return variant
        return engine.variants[0] if engine.variants else None

    @staticmethod
    def _default_active_id(engine: EngineManifest, variants: List[Dict[str, Any]]) -> str:
        for item in variants:
            if item["is_default"]:
                return str(item["id"])
        return str(variants[0]["id"]) if variants else ""

    # -- operations ----------------------------------------------------

    def _activity_start(
        self,
        *,
        kind: str,
        title: str,
        subtitle: str,
        engine_id: str,
        variant_id: str,
        route: str = "/models",
        metadata: Optional[Dict[str, Any]] = None,
        state: str = "running",
        actions: Optional[List[str]] = None,
    ) -> str:
        activity_id = f"{kind}:{variant_id or engine_id}"
        if self._activity is None:
            return activity_id
        payload = dict(metadata or {})
        payload.update({"engine_id": engine_id, "variant_id": variant_id})
        self._activity.start(
            kind=kind,
            title=title,
            subtitle=subtitle,
            route=route,
            actions=actions or ["cancel", "open", "details"],
            metadata=payload,
            activity_id=activity_id,
            state=state,
        )
        return activity_id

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

    def _activity_fail(self, activity_id: str, message: str, error: str) -> None:
        if self._activity is None:
            return
        try:
            self._activity.fail(
                activity_id,
                message=message,
                error=error,
                actions=["retry", "details", "dismiss"],
            )
        except Exception:
            pass

    def _activity_cancel(self, activity_id: str) -> None:
        if self._activity is None:
            return
        try:
            self._activity.update(
                activity_id,
                state="cancelled",
                message="Cancelled",
                error="",
                actions=["dismiss", "open"],
            )
        except Exception:
            pass

    def operation_for(self, engine_id: str) -> Optional[_Operation]:
        with self._lock:
            return self._operations.get(engine_id)

    def is_busy(self, engine_id: str) -> bool:
        return self.operation_for(engine_id) is not None or bool(
            self._pending.get(engine_id)
        )

    def start_install(
        self, variant_id: str, target_folder: Optional[str] = None
    ) -> Dict[str, Any]:
        """Install runtime (when needed) and verified weights."""
        folder = str(target_folder).strip() if target_folder else ""
        pair = get_variant(variant_id)
        if pair is None:
            record = self.store.get_record(variant_id)
            if record is None:
                return {
                    "started": False,
                    "message": f"Unknown model variant: {variant_id}",
                }
            engine = get_engine(record.engine_id)
            if engine is None:
                return {
                    "started": False,
                    "message": f"Unknown engine for custom weights: {record.engine_id}",
                }
            variant = engine.variant(variant_id)
            if variant is None:
                return self._start_custom_install(engine, record, folder)
        engine, variant = pair
        return self._start_install(engine, variant, folder)

    def _start_custom_install(
        self, engine: EngineManifest, record: Any, target_folder: str = ""
    ) -> Dict[str, Any]:
        with self._lock:
            if engine.id in self._operations or self._pending.get(engine.id):
                if self._variant_has_work(engine.id, record.variant_id):
                    return {
                        "started": False,
                        "message": f"{record.custom_name or record.variant_id} is already queued.",
                    }
                return self._queue_install(
                    engine,
                    variant_id=record.variant_id,
                    custom=True,
                    kind="model_download",
                    title=f"Installing {record.custom_name or record.variant_id}",
                    subtitle=f"Preparing {engine.name}",
                    metadata={
                        "engine_id": engine.id,
                        "variant_id": record.variant_id,
                        "target_folder": target_folder,
                    },
                    target_folder=target_folder or None,
                )
            cancel = threading.Event()
            activity_id = self._activity_start(
                kind="model_download",
                title=f"Installing {record.custom_name or record.variant_id}",
                subtitle=f"Preparing {engine.name}",
                engine_id=engine.id,
                variant_id=record.variant_id,
                metadata={
                    "engine_id": engine.id,
                    "variant_id": record.variant_id,
                    "target_folder": target_folder,
                },
            )
            thread = threading.Thread(
                target=self._run_custom_install,
                args=(engine, record, activity_id, cancel, target_folder or None),
                name=f"abogen-install-{engine.id}",
                daemon=True,
            )
            operation = _Operation(
                engine_id=engine.id,
                variant_id=record.variant_id,
                activity_id=activity_id,
                cancel=cancel,
                thread=thread,
                started_at=time.time(),
            )
            self._operations[engine.id] = operation
            self._register_cancel(activity_id, engine.id, cancel)
            thread.start()
        return {
            "started": True,
            "engine_id": engine.id,
            "variant_id": record.variant_id,
            "activity_id": activity_id,
            "message": f"Installing {record.custom_name or record.variant_id}.",
        }

    def _start_install(
        self,
        engine: EngineManifest,
        variant: VariantManifest,
        target_folder: str = "",
    ) -> Dict[str, Any]:
        state = self.store.state_for(engine, variant)
        runtime_status = self.runtime.status(engine.id)
        runtime_required = self._runtime_required(engine)
        if (
            state.state in {INSTALL_STATE_INSTALLED, INSTALL_STATE_UPDATE_AVAILABLE}
            and state.installed
            and (runtime_status.installed or not runtime_required)
        ):
            return {
                "started": False,
                "already_installed": True,
                "message": f"{variant.name} is already installed and ready.",
            }
        compatibility = self.compatibility(engine)
        if not compatibility.compatible:
            return {
                "started": False,
                "incompatible": True,
                "message": " ".join(compatibility.reasons),
                "reasons": list(compatibility.reasons),
            }
        with self._lock:
            needs_runtime = runtime_required and not runtime_status.installed
            if engine.id in self._operations or self._pending.get(engine.id):
                if self._variant_has_work(engine.id, variant.id):
                    return {
                        "started": False,
                        "message": f"{variant.name} is already queued.",
                    }
                return self._queue_install(
                    engine,
                    variant_id=variant.id,
                    custom=False,
                    kind="runtime_install" if needs_runtime else "model_download",
                    title=f"Installing {variant.name}",
                    subtitle=(
                        f"Setting up the {engine.name} runtime"
                        if needs_runtime
                        else f"Downloading {variant.name}"
                    ),
                    metadata={
                        "engine_id": engine.id,
                        "variant_id": variant.id,
                        "size_bytes": variant.size_bytes,
                        "target_folder": target_folder,
                    },
                    target_folder=target_folder or None,
                )
            activity_id = self._activity_start(
                kind="runtime_install" if needs_runtime else "model_download",
                title=f"Installing {variant.name}",
                subtitle=(
                    f"Setting up the {engine.name} runtime"
                    if needs_runtime
                    else f"Downloading {variant.name}"
                ),
                engine_id=engine.id,
                variant_id=variant.id,
                metadata={
                    "engine_id": engine.id,
                    "variant_id": variant.id,
                    "size_bytes": variant.size_bytes,
                    "target_folder": target_folder,
                },
            )
            cancel = threading.Event()
            thread = threading.Thread(
                target=self._run_install,
                args=(engine, variant, activity_id, cancel, target_folder or None),
                name=f"abogen-install-{engine.id}",
                daemon=True,
            )
            operation = _Operation(
                engine_id=engine.id,
                variant_id=variant.id,
                activity_id=activity_id,
                cancel=cancel,
                thread=thread,
                started_at=time.time(),
            )
            self._operations[engine.id] = operation
            self._register_cancel(activity_id, engine.id, cancel)
            thread.start()
        return {
            "started": True,
            "engine_id": engine.id,
            "variant_id": variant.id,
            "activity_id": activity_id,
            "message": f"Installing {variant.name}.",
        }

    def _variant_has_work(self, engine_id: str, variant_id: str) -> bool:
        operation = self._operations.get(engine_id)
        if operation is not None and operation.variant_id == variant_id:
            return True
        return any(
            item.variant_id == variant_id
            for item in self._pending.get(engine_id, ())
        )

    def _queue_install(
        self,
        engine: EngineManifest,
        *,
        variant_id: str,
        custom: bool,
        kind: str,
        title: str,
        subtitle: str,
        metadata: Dict[str, Any],
        target_folder: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Register a selected model behind the engine's current install."""
        activity_id = self._activity_start(
            kind=kind,
            title=title,
            subtitle=subtitle,
            engine_id=engine.id,
            variant_id=variant_id,
            metadata=metadata,
            state="queued",
            actions=["cancel", "dismiss"],
        )
        self._pending.setdefault(engine.id, deque()).append(
            _PendingInstall(
                variant_id=variant_id,
                activity_id=activity_id,
                custom=custom,
                target_folder=target_folder,
            )
        )
        if self._activity is not None:
            try:
                self._activity.register_cancel(
                    activity_id,
                    lambda: self._remove_pending_activity(activity_id),
                )
            except Exception:
                pass
        return {
            "started": True,
            "queued": True,
            "engine_id": engine.id,
            "variant_id": variant_id,
            "activity_id": activity_id,
            "message": f"{title} is queued.",
        }

    def _remove_pending_activity(self, activity_id: str) -> bool:
        with self._lock:
            for engine_id, queue in list(self._pending.items()):
                for item in list(queue):
                    if item.activity_id != activity_id:
                        continue
                    queue.remove(item)
                    if not queue:
                        self._pending.pop(engine_id, None)
                    if self._activity is not None:
                        try:
                            self._activity.unregister_cancel(activity_id)
                        except Exception:
                            pass
                    return True
        return False

    def _cancel_pending_for_engine(self, engine_id: str) -> None:
        with self._lock:
            queue = self._pending.pop(engine_id, deque())
        for item in queue:
            if self._activity is None:
                continue
            try:
                self._activity.update(
                    item.activity_id,
                    state="cancelled",
                    message="Cancelled",
                    error="",
                    actions=["dismiss", "open"],
                )
            except Exception:
                pass
            try:
                self._activity.unregister_cancel(item.activity_id)
            except Exception:
                pass

    def _start_next_install(self, engine_id: str) -> None:
        """Start the next selected model for an engine, if any."""
        with self._lock:
            if engine_id in self._operations:
                return
            engine = get_engine(engine_id)
            if engine is None:
                self._cancel_pending_for_engine(engine_id)
                return
            queue = self._pending.get(engine_id)
            if not queue:
                self._pending.pop(engine_id, None)
                return
            while queue:
                item = queue.popleft()
                if not queue:
                    self._pending.pop(engine_id, None)
                cancel = threading.Event()
                if item.custom:
                    record = self.store.get_record(item.variant_id)
                    if record is None or record.engine_id != engine.id:
                        self._activity_update(
                            item.activity_id,
                            state="cancelled",
                            message="The custom weights are no longer registered",
                            actions=["dismiss", "open"],
                        )
                        continue
                    thread = threading.Thread(
                        target=self._run_custom_install,
                        args=(
                            engine,
                            record,
                            item.activity_id,
                            cancel,
                            item.target_folder,
                        ),
                        name=f"abogen-install-{engine.id}",
                        daemon=True,
                    )
                    variant_id = record.variant_id
                    title = record.custom_name or record.variant_id
                else:
                    pair = get_variant(item.variant_id)
                    if pair is None or pair[0].id != engine.id:
                        self._activity_update(
                            item.activity_id,
                            state="cancelled",
                            message="The model is no longer available",
                            actions=["dismiss", "open"],
                        )
                        continue
                    variant = pair[1]
                    thread = threading.Thread(
                        target=self._run_install,
                        args=(
                            engine,
                            variant,
                            item.activity_id,
                            cancel,
                            item.target_folder,
                        ),
                        name=f"abogen-install-{engine.id}",
                        daemon=True,
                    )
                    variant_id = variant.id
                    title = variant.name
                self._activity_update(
                    item.activity_id,
                    state="running",
                    message=f"Starting {title}",
                    progress=0.0,
                )
                operation = _Operation(
                    engine_id=engine.id,
                    variant_id=variant_id,
                    activity_id=item.activity_id,
                    cancel=cancel,
                    thread=thread,
                    started_at=time.time(),
                )
                self._operations[engine.id] = operation
                self._register_cancel(item.activity_id, engine.id, cancel)
                thread.start()
                return

    def _register_cancel(
        self, activity_id: str, engine_id: str, cancel: threading.Event
    ) -> None:
        if self._activity is None:
            return
        try:
            self._activity.register_cancel(
                activity_id,
                lambda: self._cancel_now(engine_id, cancel),
            )
        except Exception:
            pass

    def _cancel_now(self, engine_id: str, cancel: threading.Event) -> None:
        cancel.set()
        try:
            self.runtime.cancel(engine_id)
        except Exception:
            pass
        self._cancel_pending_for_engine(engine_id)

    def _run_install(
        self,
        engine: EngineManifest,
        variant: VariantManifest,
        activity_id: str,
        cancel: threading.Event,
        target_folder: Optional[str] = None,
    ) -> None:
        needs_runtime = False
        try:
            runtime_status = self.runtime.status(engine.id)
            runtime_required = self._runtime_required(engine)
            needs_runtime = runtime_required and not runtime_status.installed
            if needs_runtime:
                self._activity_update(
                    activity_id,
                    message=f"Creating the {engine.name} runtime",
                    progress=0.01,
                )
                runtime_kwargs: Dict[str, Any] = {
                    "progress": lambda ratio, message: self._activity_update(
                        activity_id,
                        progress=min(0.44, 0.01 + max(0.0, ratio) * 0.43),
                        message=message,
                    ),
                    "cancel_event": cancel,
                }
                if target_folder:
                    runtime_kwargs["target_folder"] = target_folder
                self.runtime.install(engine.id, **runtime_kwargs)
            if cancel.is_set():
                self._activity_cancel(activity_id)
                return
            base = 0.45 if needs_runtime else 0.01
            span = 0.54 if needs_runtime else 0.98
            self._activity_update(
                activity_id,
                message=f"Downloading {variant.name}",
                progress=base,
            )
            install_kwargs: Dict[str, Any] = {
                "progress": lambda ratio, message: self._activity_update(
                    activity_id,
                    progress=min(0.995, base + max(0.0, min(1.0, ratio)) * span),
                    message=message,
                ),
                "cancel_event": cancel,
                "token": huggingface_token.read_token() or None,
            }
            if target_folder:
                install_kwargs["target_folder"] = target_folder
            self.store.install(variant.id, **install_kwargs)
            if cancel.is_set():
                self._activity_cancel(activity_id)
                return
            self._activate_if_unset(engine.id, variant.id)
            self._activity_finish(
                activity_id,
                message=f"{variant.name} is ready",
                result_summary=f"{engine.name} is installed and verified.",
                actions=["open", "dismiss"],
            )
        except (DownloadCancelled, RuntimeInstallCancelled):
            self._activity_cancel(activity_id)
        except Exception as exc:
            log_hint = (
                f"\n\nLog: {self.runtime.log_path(engine.id)}"
                if needs_runtime
                else ""
            )
            self._activity_fail(
                activity_id,
                message=f"Could not install {variant.name}",
                error=f"{str(exc) or type(exc).__name__}{log_hint}",
            )
        finally:
            with self._lock:
                current = self._operations.get(engine.id)
                if current is not None and current.activity_id == activity_id:
                    self._operations.pop(engine.id, None)
            if self._activity is not None:
                try:
                    self._activity.unregister_cancel(activity_id)
                except Exception:
                    pass
            self._start_next_install(engine.id)

    def _run_custom_install(
        self,
        engine: EngineManifest,
        record: Any,
        activity_id: str,
        cancel: threading.Event,
        target_folder: Optional[str] = None,
    ) -> None:
        needs_runtime = False
        try:
            runtime_status = self.runtime.status(engine.id)
            needs_runtime = self._runtime_required(engine) and not runtime_status.installed
            if needs_runtime:
                runtime_kwargs: Dict[str, Any] = {
                    "progress": lambda ratio, message: self._activity_update(
                        activity_id,
                        progress=min(0.44, 0.01 + max(0.0, ratio) * 0.43),
                        message=message,
                    ),
                    "cancel_event": cancel,
                }
                if target_folder:
                    runtime_kwargs["target_folder"] = target_folder
                self.runtime.install(engine.id, **runtime_kwargs)
            install_kwargs: Dict[str, Any] = {
                "progress": lambda ratio, message: self._activity_update(
                    activity_id,
                    progress=0.45 + max(0.0, min(1.0, ratio)) * 0.54,
                    message=message,
                ),
                "cancel_event": cancel,
                "token": huggingface_token.read_token() or None,
            }
            if target_folder:
                install_kwargs["target_folder"] = target_folder
            self.store.install(record.variant_id, **install_kwargs)
            self._activate_if_unset(engine.id, record.variant_id)
            self._activity_finish(
                activity_id,
                message=f"{record.custom_name or record.variant_id} is ready",
                result_summary="Custom weights are installed and verified.",
                actions=["open", "dismiss"],
            )
        except (DownloadCancelled, RuntimeInstallCancelled):
            self._activity_cancel(activity_id)
        except Exception as exc:
            log_hint = (
                f"\n\nLog: {self.runtime.log_path(engine.id)}"
                if needs_runtime
                else ""
            )
            self._activity_fail(
                activity_id,
                message=f"Could not install {record.custom_name or record.variant_id}",
                error=f"{str(exc) or type(exc).__name__}{log_hint}",
            )
        finally:
            with self._lock:
                current = self._operations.get(engine.id)
                if current is not None and current.activity_id == activity_id:
                    self._operations.pop(engine.id, None)
            if self._activity is not None:
                try:
                    self._activity.unregister_cancel(activity_id)
                except Exception:
                    pass
            self._start_next_install(engine.id)

    def _activate_if_unset(self, engine_id: str, variant_id: str) -> None:
        active = self._active_models()
        if active.get(engine_id):
            return
        active[engine_id] = variant_id
        self._update_settings({"engine_models": active})

    def start_runtime_install(self, engine_id: str, *, repair: bool = False) -> Dict[str, Any]:
        engine = get_engine(engine_id)
        if engine is None:
            return {"started": False, "message": f"Unknown engine: {engine_id}"}
        import shutil

        if engine.runtime.git_url and shutil.which("git") is None:
            return {
                "started": False,
                "incompatible": True,
                "message": f"Git is required to install {engine.name}, but git was not found.",
                "reasons": ["Git is required."],
            }
        compatibility = self.compatibility(engine, refresh=True)
        if not compatibility.compatible:
            return {
                "started": False,
                "incompatible": True,
                "message": " ".join(compatibility.reasons),
                "reasons": list(compatibility.reasons),
            }
        with self._lock:
            if engine.id in self._operations or self._pending.get(engine.id):
                return {
                    "started": False,
                    "message": f"{engine.name} already has an install running.",
                }
            cancel = threading.Event()
            activity_id = self._activity_start(
                kind="runtime_repair" if repair else "runtime_install",
                title=f"{'Repairing' if repair else 'Installing'} the {engine.name} runtime",
                subtitle=f"Python {engine.runtime.python} in an isolated environment",
                engine_id=engine.id,
                variant_id="",
                metadata={"engine_id": engine.id},
            )
            thread = threading.Thread(
                target=self._run_runtime_install,
                args=(engine, activity_id, cancel, repair),
                name=f"abogen-runtime-{engine.id}",
                daemon=True,
            )
            operation = _Operation(
                engine_id=engine.id,
                variant_id="",
                activity_id=activity_id,
                cancel=cancel,
                thread=thread,
                started_at=time.time(),
            )
            self._operations[engine.id] = operation
            self._register_cancel(activity_id, engine.id, cancel)
            thread.start()
        return {
            "started": True,
            "engine_id": engine.id,
            "activity_id": activity_id,
            "message": f"{'Repairing' if repair else 'Installing'} the {engine.name} runtime.",
        }

    def _run_runtime_install(
        self,
        engine: EngineManifest,
        activity_id: str,
        cancel: threading.Event,
        repair: bool,
    ) -> None:
        try:
            self.runtime.install(
                engine.id,
                progress=lambda ratio, message: self._activity_update(
                    activity_id,
                    progress=min(0.995, 0.01 + max(0.0, ratio) * 0.98),
                    message=message,
                ),
                cancel_event=cancel,
            )
            self._activity_finish(
                activity_id,
                message=f"The {engine.name} runtime is ready",
                result_summary="Runtime self-test passed.",
                actions=["open", "dismiss"],
            )
        except RuntimeInstallCancelled:
            self._activity_cancel(activity_id)
        except Exception as exc:
            self._activity_fail(
                activity_id,
                message=f"Could not {'repair' if repair else 'install'} the {engine.name} runtime",
                error=str(exc) or type(exc).__name__,
            )
        finally:
            with self._lock:
                current = self._operations.get(engine.id)
                if current is not None and current.activity_id == activity_id:
                    self._operations.pop(engine.id, None)
            if self._activity is not None:
                try:
                    self._activity.unregister_cancel(activity_id)
                except Exception:
                    pass
            self._start_next_install(engine.id)

    def cancel(self, engine_or_variant: str) -> Dict[str, Any]:
        key = (engine_or_variant or "").strip()
        operation: Optional[_Operation] = None
        pending_match: Optional[Tuple[str, _PendingInstall]] = None
        with self._lock:
            operation = self._operations.get(key)
            if operation is None:
                for item in self._operations.values():
                    if item.variant_id == key or item.activity_id == key:
                        operation = item
                        break
            if operation is None:
                for engine_id, queue in self._pending.items():
                    for item in queue:
                        if item.variant_id == key or item.activity_id == key:
                            pending_match = (engine_id, item)
                            break
                    if pending_match is not None:
                        break

        if operation is not None:
            self._cancel_now(operation.engine_id, operation.cancel)
            if self._activity is not None:
                try:
                    self._activity.cancel(operation.activity_id)
                except Exception:
                    pass
            return {
                "cancelled": True,
                "engine_id": operation.engine_id,
                "variant_id": operation.variant_id,
            }

        with self._lock:
            move_match = next(
                (
                    activity_id
                    for activity_id in self._moves
                    if key in {activity_id, activity_id.split(":", 1)[-1]}
                ),
                None,
            )
            move_cancel = self._moves.get(move_match) if move_match else None
        if move_match is not None and move_cancel is not None:
            move_cancel.set()
            if self._activity is not None:
                try:
                    self._activity.cancel(move_match)
                except Exception:
                    pass
            return {
                "cancelled": True,
                "variant_id": move_match.split(":", 1)[-1],
            }

        if pending_match is not None:
            engine_id, item = pending_match
            if self._remove_pending_activity(item.activity_id):
                if self._activity is not None:
                    try:
                        self._activity.cancel(item.activity_id)
                    except Exception:
                        pass
                return {
                    "cancelled": True,
                    "engine_id": engine_id,
                    "variant_id": item.variant_id,
                }

        with self._lock:
            queue = self._pending.get(key)
        if queue:
            self._cancel_pending_for_engine(key)
            return {"cancelled": True, "engine_id": key, "variant_id": ""}

        return {"cancelled": False, "message": "Nothing is installing for this model."}

    def cancel_any(self) -> Dict[str, Any]:
        """Cancel the most recently started operation."""
        with self._lock:
            operations = list(self._operations.values())
        if not operations:
            return {"cancelled": False, "message": "Nothing is installing."}
        target = max(operations, key=lambda item: item.started_at)
        return self.cancel(target.engine_id)

    def remove_variant(self, variant_id: str) -> Dict[str, Any]:
        pair = get_variant(variant_id)
        engine_id = pair[0].id if pair is not None else ""
        record = self.store.get_record(variant_id)
        if record is not None:
            engine_id = record.engine_id
        if not engine_id:
            return {"removed": False, "message": f"Unknown model: {variant_id}"}
        if self.is_busy(engine_id):
            return {
                "removed": False,
                "message": "Cancel the running install before removing this model.",
            }
        removed = self.store.remove(variant_id)
        if removed:
            active = self._active_models()
            if active.get(engine_id) == variant_id:
                active.pop(engine_id, None)
                self._update_settings({"engine_models": active})
            try:
                from abogen.application.voice_preview import clear_preview_pipelines

                clear_preview_pipelines()
            except Exception:
                pass
        return {
            "removed": removed,
            "deleted": removed,
            "model_id": variant_id,
            "engine_id": engine_id,
        }

    def remove_runtime(self, engine_id: str) -> Dict[str, Any]:
        if self.is_busy(engine_id):
            return {
                "removed": False,
                "message": "Cancel the running runtime install first.",
            }
        removed = self.runtime.remove(engine_id)
        return {"removed": removed, "engine_id": engine_id}

    def probe_runtime(self, engine_id: str) -> Dict[str, Any]:
        return self.runtime.probe(engine_id)

    # -- settings ------------------------------------------------------

    def set_active_variant(self, engine_id: str, variant_id: str) -> Dict[str, Any]:
        engine = get_engine(engine_id)
        if engine is None:
            return {"ok": False, "message": f"Unknown engine: {engine_id}"}
        variant = engine.variant(variant_id)
        if variant is None:
            record = self.store.get_record(variant_id)
            if record is None or record.engine_id != engine.id:
                return {
                    "ok": False,
                    "message": f"'{variant_id}' does not belong to {engine.name}.",
                }
            if not record.installed_path:
                return {
                    "ok": False,
                    "message": "Install these custom weights before making them active.",
                }
        else:
            state = self.store.state_for(engine, variant)
            if not state.installed:
                return {
                    "ok": False,
                    "message": f"Install {variant.name} before making it active.",
                }
        active = self._active_models()
        active[engine.id] = variant_id
        self._update_settings({"engine_models": active})
        try:
            from abogen.application.voice_preview import clear_preview_pipelines

            clear_preview_pipelines()
        except Exception:
            pass
        return {"ok": True, "engine_id": engine.id, "model_id": variant_id, "active_models": active}

    def set_capability_preference(
        self, engine_id: str, capability: str, variant_id: str
    ) -> Dict[str, Any]:
        from abogen.application.engines.selection import normalize_preferences

        engine = get_engine(engine_id)
        if engine is None:
            return {"ok": False, "message": f"Unknown engine: {engine_id}"}
        record = self.store.get_record(variant_id)
        variant = engine.variant(variant_id)
        if variant is None:
            if record is None or record.engine_id != engine.id:
                return {
                    "ok": False,
                    "message": f"'{variant_id}' does not belong to {engine.name}.",
                }
            if capability not in tuple(record.custom_capabilities):
                return {
                    "ok": False,
                    "message": f"{record.custom_name or variant_id} does not provide "
                    f"{capability.replace('_', ' ')}.",
                }
            state = self.store.state_for_record(record)
            display_name = record.custom_name or variant_id
        else:
            if capability not in variant.capabilities:
                return {
                    "ok": False,
                    "message": f"{variant_id} does not provide {capability.replace('_', ' ')}.",
                }
            state = self.store.state_for(engine, variant)
            display_name = variant.name
        if not state.installed:
            return {
                "ok": False,
                "message": f"Install {display_name} before choosing it for this feature.",
            }
        raw = self._settings().get("engine_variant_preferences")
        preferences = normalize_preferences(raw)
        preferences.setdefault(engine.id, {})[capability] = variant_id
        self._update_settings({"engine_variant_preferences": preferences})
        try:
            from abogen.application.voice_preview import clear_preview_pipelines

            clear_preview_pipelines()
        except Exception:
            pass
        return {"ok": True, "preferences": preferences}


__all__ = ["EngineService", "iter_variants"]
