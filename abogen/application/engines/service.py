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

import copy
import json
import logging
import os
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
from abogen.application.engines.audiocpp_manager import (
    AUDIOCPP_PINNED_VERSION,
    AUDIOCPP_RELEASE_TAG,
    AudioCppEngineManager,
    RuntimeInstallCancelled,
    get_audiocpp_manager,
)
from abogen.offline_mode import is_offline_mode
from abogen.domain import huggingface_token
from abogen.domain.languages import describe_engine_languages, engine_language_count
from abogen.domain.path_utils import is_path_within, same_path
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
from abogen.domain.model_paths import (
    format_size_bytes,
    storage_usage_by_category,
    validate_model_folder,
)

LOCK_REASON = "Remove all installed models before changing the models folder."
SHARED_RUNTIME_OP_KEY = "audio-cpp"
_log = logging.getLogger("abogen.runtime")

#: Plain-language labels for the install stages reported in activity metadata.
SETUP_STEP_LABELS: Dict[str, str] = {
    "preflight": "Checking this computer",
    "runtime": "Preparing the engine runtime",
    "weights": "Downloading model files",
    "verify": "Verifying downloaded files",
}

#: Classified install failures, in match order. Each entry is
#: ``(category, action_hint, patterns, remediation)``.
_INSTALL_ERROR_RULES: Tuple[Tuple[str, str, Tuple[str, ...], str], ...] = (
    (
        "disk",
        "storage",
        (
            "no space left",
            "enospc",
            "disk full",
            "not enough disk",
            "not enough free space",
            "not enough space",
            "insufficient space",
        ),
        "Free space on the models drive, then retry. Installing also needs "
        "temporary space for the download.",
    ),
    (
        "gated",
        "hf_token",
        (
            "401",
            "403",
            "gated",
            "unauthorized",
            "access to model",
            "hf_token",
            "hugging face token",
            "repository not found and requires authentication",
        ),
        "Add a Hugging Face token with access to this repository, accept the "
        "model terms on its page, then retry.",
    ),
    (
        "network",
        "retry",
        (
            "timeout",
            "timed out",
            "connection",
            "dns",
            "ssl",
            "proxy",
            "temporary failure",
            "502",
            "503",
            "504",
            "chunkedencoding",
            "remote end closed",
        ),
        "Check the internet connection and proxy settings, then retry. A "
        "temporary network failure is the most common cause.",
    ),
    (
        "memory",
        "memory",
        (
            "out of memory",
            "oom",
            "cuda out of memory",
            "cannot allocate memory",
        ),
        "Close other applications or choose a smaller model variant, then retry.",
    ),
    (
        "runtime",
        "repair",
        (
            "audio.cpp",
            "audiocpp",
            "self-test",
            "runtime",
            "binary",
        ),
        "Repair the audio.cpp runtime, then retry.",
    ),
    (
        "hardware",
        "",
        (
            "unsupported os",
            "requires cuda",
            "requires gpu",
            "driver",
            "incompatible",
            "not supported on",
        ),
        "This model cannot run on this computer. Check the engine hardware "
        "requirements.",
    ),
)

_UNKNOWN_ERROR_REMEDIATION = "Check the installation log, then retry."


def classify_install_error(error: Any) -> Dict[str, str]:
    """Classify an install failure into a category with a plain remediation.

    The result always carries ``category``, ``remediation`` and ``action_hint``
    so the UI can offer the right next action (open storage settings, add a
    Hugging Face token, repair the runtime, or simply retry).
    """
    text = str(error or "").strip().lower()
    if not text and error is not None:
        text = type(error).__name__.lower()
    for category, action_hint, patterns, remediation in _INSTALL_ERROR_RULES:
        if any(pattern in text for pattern in patterns):
            return {
                "category": category,
                "remediation": remediation,
                "action_hint": action_hint,
            }
    return {
        "category": "unknown",
        "remediation": _UNKNOWN_ERROR_REMEDIATION,
        "action_hint": "retry",
    }


def _hardware_value(hardware: Any, name: str, default: Any = None) -> Any:
    """Read one hardware field from an object or a plain dictionary."""
    if hardware is None:
        return default
    if isinstance(hardware, dict):
        return hardware.get(name, default)
    return getattr(hardware, name, default)


def _engine_wants_acceleration(engine: EngineManifest) -> bool:
    """True when the engine or any variant recommends a GPU."""
    runtime = engine.runtime
    if runtime.requires_gpu or runtime.min_vram_gb > 0:
        return True
    return any(
        variant.requires_gpu or variant.min_vram_gb > 0
        for variant in engine.variants
    )


_PLATFORM_ALIASES = {
    "win32": "windows",
    "windows": "windows",
    "darwin": "darwin",
    "macos": "darwin",
    "mac": "darwin",
    "linux": "linux",
}

_ARCH_ALIASES = {
    "x86_64": {"x86_64", "amd64", "x64"},
    "amd64": {"x86_64", "amd64", "x64"},
    "x64": {"x86_64", "amd64", "x64"},
    "arm64": {"arm64", "aarch64"},
    "aarch64": {"arm64", "aarch64"},
}

_UNIVERSAL_ARCHES = {"", "any", "all", "universal", "universal2"}


def _normalize_platform(value: Any) -> str:
    text = str(value or "").strip().lower()
    return _PLATFORM_ALIASES.get(text, text)


def _variant_runs_here(
    variant: Any, system: Any, machine: Any
) -> Tuple[bool, str]:
    """Return whether a variant supports this OS/CPU arch, with a reason.

    Manifests may declare an Apple Silicon-only (MLX) or platform-specific
    variant. The catalogue must mark those variants incompatible instead of
    offering an install that can never load.
    """
    platforms = tuple(
        _normalize_platform(item)
        for item in (getattr(variant, "platforms", ()) or ())
        if str(item).strip()
    )
    architectures = tuple(
        str(item).strip().lower()
        for item in (getattr(variant, "architectures", ()) or ())
        if str(item).strip()
    )
    name = str(getattr(variant, "name", "") or "This model")
    current_system = _normalize_platform(system)
    if platforms and current_system not in platforms:
        labels = ", ".join(sorted(set(platforms)))
        return False, f"{name} is available for {labels} only."
    if architectures:
        current_machine = str(machine or "").strip().lower()

        def _matches(arch: str) -> bool:
            if arch in _UNIVERSAL_ARCHES:
                return True
            return current_machine in _ARCH_ALIASES.get(arch, {arch})

        if not any(_matches(arch) for arch in architectures):
            labels = ", ".join(sorted(set(architectures)))
            return False, f"{name} is built for {labels} only."
    return True, ""


def _runtime_family_blocked(runtime: Any, family: str) -> bool:
    """True when the installed runtime explicitly lacks ``family``."""
    key = str(family or "").strip()
    if not key:
        return False
    probe = getattr(runtime, "family_supported", None)
    if not callable(probe):
        return False
    try:
        return probe(key) is False
    except Exception:
        return False


def _compute_routing(
    engine: EngineManifest, hardware: Any, compatibility: Any
) -> Dict[str, str]:
    """Return the device an engine would use on this computer, in plain words.

    The routing distinguishes an accelerated engine (CUDA, AMD ROCm, Intel
    XPU, Vulkan or Apple Silicon), an engine that recommends a GPU but falls
    back to the CPU, an engine that runs on the CPU by design, and an engine
    that cannot run here at all. ``HardwareReport`` may be an object or a plain
    dictionary.
    """
    reasons: List[str] = []
    compatible = True
    if compatibility is not None:
        compatible = bool(getattr(compatibility, "compatible", True))
        reasons = [
            str(item).strip()
            for item in (getattr(compatibility, "reasons", None) or ())
            if str(item).strip()
        ]
    if not getattr(engine, "enabled", True) or not compatible:
        reason = " ".join(reasons)
        if not reason:
            reason = str(getattr(engine, "unavailable_reason", "") or "").strip()
        if not reason:
            reason = f"{engine.name} cannot run on this computer."
        return {
            "effective_device": "unavailable",
            "status": "unavailable",
            "label": "Unavailable",
            "reason": reason,
        }

    native_runtime = str(getattr(engine.runtime, "native_runtime", "") or "").strip()
    if native_runtime:
        if _hardware_value(hardware, "apple_silicon", False):
            return {
                "effective_device": "mps",
                "status": "accelerated",
                "label": "Apple Silicon (MPS)",
                "reason": f"Runs on the Apple Silicon GPU through the {native_runtime} Metal runtime.",
            }
        cuda_available = bool(_hardware_value(hardware, "cuda_available", False))
        if cuda_available:
            cc = str(_hardware_value(hardware, "cuda_compute_capability", "") or "").strip()
            too_old = False
            if cc:
                try:
                    major, minor = (int(part) for part in cc.split(".", 1))
                    too_old = (major, minor) < (7, 5)
                except (TypeError, ValueError):
                    too_old = False
            if not too_old:
                name = str(_hardware_value(hardware, "cuda_device_name", "") or "").strip()
                return {
                    "effective_device": "cuda",
                    "status": "accelerated",
                    "label": "CUDA",
                    "reason": f"Runs on {name}" if name else "Runs on the NVIDIA GPU.",
                }
            if _hardware_value(hardware, "vulkan_available", False):
                return {
                    "effective_device": "vulkan",
                    "status": "accelerated",
                    "label": "Vulkan",
                    "reason": (
                        f"This NVIDIA GPU is older than CUDA 13 support; runs through "
                        f"the {native_runtime} Vulkan runtime."
                    ),
                }
        if _hardware_value(hardware, "rocm_available", False):
            name = str(_hardware_value(hardware, "rocm_device_name", "") or "").strip()
            return {
                "effective_device": "rocm",
                "status": "accelerated",
                "label": "AMD ROCm",
                "reason": (
                    f"Runs on {name} through the {native_runtime} ROCm runtime."
                    if name
                    else f"Runs on the AMD GPU through the {native_runtime} ROCm runtime."
                ),
            }
        if _hardware_value(hardware, "vulkan_available", False):
            name = str(
                _hardware_value(hardware, "cuda_device_name", "")
                or _hardware_value(hardware, "rocm_device_name", "")
                or ""
            ).strip()
            return {
                "effective_device": "vulkan",
                "status": "accelerated",
                "label": "Vulkan",
                "reason": (
                    f"Runs on {name} through the {native_runtime} Vulkan runtime."
                    if name
                    else f"Runs on the GPU through the {native_runtime} Vulkan runtime."
                ),
            }
        if _engine_wants_acceleration(engine):
            return {
                "effective_device": "cpu",
                "status": "cpu_fallback",
                "label": "CPU fallback",
                "reason": "No compatible GPU detected; runs on CPU.",
            }
        return {
            "effective_device": "cpu",
            "status": "cpu_only",
            "label": "CPU",
            "reason": "Runs on CPU.",
        }
    return {
        "effective_device": "cpu",
        "status": "cpu_only",
        "label": "CPU",
        "reason": "Runs on CPU.",
    }


def _new_setup_steps(*, runtime_required: bool) -> List[Dict[str, Any]]:
    """Build the four install stages in their fixed display order."""
    return [
        {
            "id": "preflight",
            "label": SETUP_STEP_LABELS["preflight"],
            "state": "pending",
            "detail": "",
        },
        {
            "id": "runtime",
            "label": SETUP_STEP_LABELS["runtime"],
            "state": "pending" if runtime_required else "skipped",
            "detail": "" if runtime_required else "Not required for this engine.",
        },
        {
            "id": "weights",
            "label": SETUP_STEP_LABELS["weights"],
            "state": "pending",
            "detail": "",
        },
        {
            "id": "verify",
            "label": SETUP_STEP_LABELS["verify"],
            "state": "pending",
            "detail": "",
        },
    ]


def _set_setup_step(
    steps: List[Dict[str, Any]],
    step_id: str,
    state: str,
    detail: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Update one stage in place and return it."""
    for step in steps:
        if step["id"] != step_id:
            continue
        step["state"] = state
        if detail is not None:
            step["detail"] = detail[:300]
        return step
    return None


def _fail_setup_steps(
    steps: List[Dict[str, Any]], step_id: str, detail: str
) -> List[Dict[str, Any]]:
    """Mark the failing stage and skip every stage that never started."""
    if not steps:
        return steps
    _set_setup_step(steps, step_id, "failed", detail)
    reached = False
    for step in steps:
        if step["id"] == step_id:
            reached = True
            continue
        if reached and step["state"] == "pending":
            step["state"] = "skipped"
    return steps


def _steps_metadata(steps: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Return a metadata patch carrying a copy of the live setup steps."""
    return {"setup_steps": [dict(step) for step in steps]}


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
    return same_path(first, second)


def _path_within(path: Path, folder: Path) -> bool:
    """True when ``path`` is ``folder`` or lives inside it."""
    return is_path_within(path, folder)


@dataclass
class _PendingInstall:
    """One selected model waiting for the engine's current install to finish."""

    variant_id: str
    activity_id: str
    target_folder: Optional[str] = None


class EngineService:
    """Catalogue projection and install/cancel operations."""

    def __init__(
        self,
        *,
        activity: Any = None,
        model_store: Optional[ModelStore] = None,
        runtime_manager: Optional[AudioCppEngineManager] = None,
        settings_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        settings_updater: Optional[Callable[[Dict[str, Any]], Any]] = None,
        compatibility_ttl: float = 30.0,
        catalog_ttl: float = 30.0,
    ) -> None:
        self._activity = activity
        self._model_store = model_store
        self._runtime_manager = runtime_manager
        self._settings_provider = settings_provider
        self._settings_updater = settings_updater
        self._compatibility_ttl = compatibility_ttl
        self._lock = threading.RLock()
        self._catalog_build_lock = threading.Lock()
        self._operations: Dict[str, _Operation] = {}
        self._pending: Dict[str, Deque[_PendingInstall]] = {}
        self._compat_cache: Dict[str, Tuple[float, Any]] = {}
        self._hardware_cache: Tuple[float, Any] = (0.0, None)
        self._usage_cache: Dict[str, Tuple[float, Dict[str, int]]] = {}
        self._usage_ttl = 10.0
        self._catalog_cache: Optional[Tuple[Tuple[Any, ...], float, Dict[str, Any]]] = None
        self._catalog_revision: int = 0
        self._catalog_ttl = max(0.0, float(catalog_ttl))

    # -- lazily resolved dependencies ---------------------------------

    @property
    def store(self) -> ModelStore:
        return self._model_store or get_model_store()

    @property
    def runtime(self) -> AudioCppEngineManager:
        return self._runtime_manager or get_audiocpp_manager()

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
        self._invalidate_catalog()

    @property
    def catalog_revision(self) -> int:
        with self._lock:
            return self._catalog_revision

    def invalidate_catalog(self) -> None:
        """Publicly invalidate cached catalogue, compatibility and storage usage."""
        with self._lock:
            self._catalog_cache = None
            self._usage_cache.clear()
            self._catalog_revision += 1

    def _invalidate_catalog(self) -> None:
        self.invalidate_catalog()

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
        try:
            if self._settings_updater is not None:
                try:
                    self._settings_updater(patch)
                    return
                except Exception as exc:
                    _log.warning("Settings updater hook failed, falling back to save_settings: %s", exc)
            try:
                from abogen.domain.settings_core import save_settings

                save_settings(patch)
            except Exception as exc:
                _log.warning("Fallback save_settings failed: %s", exc)
        finally:
            self._invalidate_catalog()

    def _active_models_from(self, settings: Dict[str, Any]) -> Dict[str, str]:
        raw = settings.get("engine_models")
        if not isinstance(raw, dict):
            return {}
        return {str(key): str(value) for key, value in raw.items() if value}

    def _active_models(self) -> Dict[str, str]:
        return self._active_models_from(self._settings())

    # -- model storage folders ----------------------------------------

    def _storage_settings(self) -> Tuple[List[str], str, bool]:
        return self._storage_settings_from(self._settings())

    def _storage_settings_from(
        self, settings: Dict[str, Any]
    ) -> Tuple[List[str], str, bool]:
        raw = settings.get("model_folders")
        folders: List[str] = []
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, str) and item.strip():
                    folders.append(item.strip())
        elif isinstance(raw, str) and raw.strip():
            folders.append(raw.strip())
        active = str(settings.get("active_model_folder") or "").strip()
        if not active and folders:
            active = folders[0]
        # A persisted active folder is enough to consider storage configured;
        # older config files did not always write the explicit flag.
        configured = bool(settings.get("model_storage_configured")) or bool(active)
        return folders, active, configured

    def has_installed_models(self) -> Tuple[bool, int]:
        """Return whether any weights or runtime are installed, and the count."""
        count = 0
        seen: set[str] = set()
        for engine in ENGINE_MANIFESTS:
            for variant in engine.variants:
                state = self.store.state_for(engine, variant)
                if state.installed:
                    count += 1
                    seen.add(variant.id)
        try:
            is_inst = getattr(self.runtime, "is_installed", None)
            runtime_ready = bool(is_inst()) if callable(is_inst) else bool(self.runtime.status("").installed)
            if runtime_ready:
                count += 1
        except Exception:
            pass
        for record in self.store.list_records():
            if record.variant_id in seen:
                continue
            if self.store.state_for_record(record).installed:
                count += 1
        return count > 0, count

    def _disk_free_bytes(self, folder: str) -> int:
        info = validate_model_folder(folder, create=False)
        return int(info.get("free_bytes") or 0)

    def _model_count_in_folder(self, base: Path) -> int:
        count = 0
        try:
            records = self.store.list_records()
        except Exception:
            return count
        for record in records:
            raw = str(record.installed_path or "").strip()
            if not raw or not _path_within(Path(raw), base):
                continue
            try:
                state = self.store.state_for_record(record)
            except Exception:
                continue
            if state.installed:
                count += 1
        return count

    def _storage_usage_roots(self, folder: str = "") -> Dict[str, List[Path]]:
        """Return categorized roots for every model/runtime/related artifact."""
        folders, active, _configured = self._storage_settings()
        bases: List[Path] = []
        if folder:
            bases.append(Path(folder).expanduser())
        for raw in (active, *folders):
            if raw:
                bases.append(Path(raw).expanduser())
        bases.append(Path(self.store.models_dir).expanduser())
        deduped_bases: List[Path] = []
        seen_bases: set[str] = set()
        for base in bases:
            try:
                key = str(base.resolve())
            except OSError:
                key = str(base)
            if key in seen_bases:
                continue
            seen_bases.add(key)
            deduped_bases.append(base)

        model_roots: List[Path] = []
        related_roots: List[Path] = []
        runtime_roots: List[Path] = list(self.runtime.runtimes_dirs())
        for base in deduped_bases:
            model_roots.extend(
                [
                    base / "gguf",
                    base / "weights",
                    base / "abogen" / "models",
                ]
            )
            related_roots.extend([base / "cache", base / "tmp"])
        try:
            for record in self.store.list_records():
                raw = str(record.installed_path or "").strip()
                if raw:
                    model_roots.append(Path(raw))
        except Exception:
            pass
        categories: Dict[str, List[Path]] = {
            "models": model_roots,
            "runtimes": runtime_roots,
            "related": related_roots,
        }
        if not folder:
            return categories
        base = Path(folder).expanduser()
        filtered: Dict[str, List[Path]] = {}
        for category, roots in categories.items():
            kept: List[Path] = []
            for root in roots:
                try:
                    if _path_within(root, base):
                        kept.append(root)
                except Exception:
                    continue
            filtered[category] = kept
        return filtered

    def _storage_usage(self, folder: str = "") -> Dict[str, int]:
        key = str(folder or "")
        now = time.monotonic()
        with self._lock:
            cached = self._usage_cache.get(key)
            if cached is not None and (now - cached[0]) < self._usage_ttl:
                return dict(cached[1])
        totals = storage_usage_by_category(self._storage_usage_roots(folder))
        models = max(0, int(totals.get("models", 0)))
        runtimes = max(0, int(totals.get("runtimes", 0)))
        related = max(0, int(totals.get("related", 0)))
        result = {
            "models": models,
            "runtimes": runtimes,
            "related": related,
            "total": models + runtimes + related,
        }
        with self._lock:
            if len(self._usage_cache) > 16:
                self._usage_cache.clear()
            self._usage_cache[key] = (time.monotonic(), dict(result))
        return result

    @staticmethod
    def _usage_payload(usage: Dict[str, int]) -> Dict[str, Any]:
        total = max(0, int(usage.get("total", 0)))
        models = max(0, int(usage.get("models", 0)))
        runtimes = max(0, int(usage.get("runtimes", 0)))
        related = max(0, int(usage.get("related", 0)))
        breakdown = [
            {
                "key": "models",
                "label": "Models",
                "bytes": models,
                "size_label": format_size_bytes(models),
            },
            {
                "key": "runtimes",
                "label": "Runtimes",
                "bytes": runtimes,
                "size_label": format_size_bytes(runtimes),
            },
            {
                "key": "related",
                "label": "Caches and temp files",
                "bytes": related,
                "size_label": format_size_bytes(related),
            },
        ]
        return {
            "used_bytes": total,
            "used_label": format_size_bytes(total),
            "models_bytes": models,
            "models_label": format_size_bytes(models),
            "runtimes_bytes": runtimes,
            "runtimes_label": format_size_bytes(runtimes),
            "related_bytes": related,
            "related_label": format_size_bytes(related),
            "total_used_bytes": total,
            "total_used_label": format_size_bytes(total),
            "breakdown": breakdown,
        }

    def _folder_payload(self, folder: str) -> Dict[str, Any]:
        info = validate_model_folder(folder, create=False)
        usage = self._storage_usage(folder)
        model_count = (
            self._model_count_in_folder(Path(folder).expanduser())
            if folder
            else 0
        )
        payload = {
            "path": info["path"] or folder,
            "configured_path": folder,
            "available": bool(info.get("ok")),
            "exists": bool(info["writable"]) or Path(folder).expanduser().is_dir(),
            "writable": bool(info["writable"]),
            "free_bytes": int(info["free_bytes"]),
            "free_label": format_size_bytes(int(info["free_bytes"])),
            "model_count": model_count,
            "warning": info["warning"],
            "error": info["error"],
            "active": True,
        }
        payload.update(self._usage_payload(usage))
        return payload

    def list_storage_folders(self) -> Dict[str, Any]:
        """Return the single active storage folder and total storage usage."""
        folders, active, configured = self._storage_settings()
        folder = active or (folders[0] if folders else "")
        items = [self._folder_payload(folder)] if folder else []
        if items:
            disk_free = int(items[0].get("free_bytes") or 0)
            usage = {
                "models": int(items[0].get("models_bytes") or 0),
                "runtimes": int(items[0].get("runtimes_bytes") or 0),
                "related": int(items[0].get("related_bytes") or 0),
                "total": int(items[0].get("total_used_bytes") or 0),
            }
        else:
            disk_free = self._disk_free_bytes(str(self.store.models_dir))
            usage = self._storage_usage()
        locked, installed_count = self.has_installed_models()
        payload = {
            "folder": items[0] if items else None,
            "folders": items,
            "active_model_folder": folder,
            "model_storage_configured": configured,
            "locked": locked,
            "installed_model_count": installed_count,
            "lock_reason": LOCK_REASON if locked else "",
            "models_dir": str(self.store.models_dir),
            "runtimes_dir": str(self.runtime.runtimes_dir),
            "disk_free_bytes": disk_free,
            "disk_free_label": format_size_bytes(disk_free),
        }
        payload.update(self._usage_payload(usage))
        return payload

    def set_active_storage_folder(self, path: str) -> Dict[str, Any]:
        """Choose the single folder for model and runtime installs."""
        info = validate_model_folder(path)
        if not info["ok"]:
            return {"ok": False, "message": info["error"], "validation": info}
        resolved = info["path"]
        _folders, active, _configured = self._storage_settings()
        locked, installed_count = self.has_installed_models()
        if locked and not _same_folder(active, resolved):
            return {
                "ok": False,
                "locked": True,
                "message": LOCK_REASON,
                "active_model_folder": active,
                "installed_model_count": installed_count,
            }
        self._update_settings(
            {
                "model_folders": [resolved],
                "active_model_folder": resolved,
                "model_storage_configured": True,
            }
        )
        try:
            self.store.invalidate_cache(reload_records=True)
        except Exception:
            pass
        # Both caches hold a hardware report whose disk fields were probed
        # against the previous folder.
        self._hardware_cache = (0.0, None)
        with self._lock:
            self._compat_cache.clear()
        try:
            self.runtime._hardware = None  # type: ignore[attr-defined]
        except Exception:
            pass
        self._invalidate_catalog()
        disk_free = self._disk_free_bytes(resolved)
        return {
            "ok": True,
            "folder": resolved,
            "folders": [resolved],
            "active_model_folder": resolved,
            "model_storage_configured": True,
            "locked": False,
            "installed_model_count": installed_count,
            "lock_reason": "",
            "disk_free_bytes": disk_free,
            "disk_free_label": format_size_bytes(disk_free),
            "validation": info,
        }

    # -- hardware and compatibility -----------------------------------

    def hardware(self, *, refresh: bool = False) -> Any:
        now = time.monotonic()
        cached_at, cached = self._hardware_cache
        if cached is not None and not refresh and now - cached_at < 60.0:
            return cached
        if refresh:
            report = self.runtime.hardware(refresh=True)
        else:
            report = self.runtime.hardware()
        self._hardware_cache = (now, report)
        if refresh:
            self._invalidate_catalog()
        return report

    def compatibility(self, engine: EngineManifest, *, refresh: bool = False) -> Any:
        now = time.monotonic()
        cached_at, cached = self._compat_cache.get(engine.id, (0.0, None))
        if cached is not None and not refresh and now - cached_at < self._compatibility_ttl:
            return cached
        if refresh:
            # Refresh hardware once for this explicit check, never once per
            # engine inside a catalogue pass.
            self.hardware(refresh=True)
            with self._lock:
                self._compat_cache.pop(engine.id, None)
        report = self.runtime.compatibility(engine.id)
        self._compat_cache[engine.id] = (now, report)
        return report

    # -- catalogue -----------------------------------------------------

    def _catalog_fingerprint(
        self,
        settings: Dict[str, Any],
        storage_folders: List[str],
        active_folder: str,
        storage_configured: bool,
    ) -> Tuple[Any, ...]:
        store = self.store
        store_revision = getattr(store, "cache_revision", 0)
        return (
            int(store_revision) if isinstance(store_revision, int) else 0,
            json.dumps(settings.get("engine_models"), sort_keys=True, default=str),
            json.dumps(
                settings.get("engine_variant_preferences"),
                sort_keys=True,
                default=str,
            ),
            json.dumps(storage_folders),
            str(active_folder),
            bool(storage_configured),
            bool(self.is_runtime_busy()),
            str(settings.get("audiocpp_binary_path") or ""),
            str(settings.get("audiocpp_backend") or ""),
            bool(settings.get("disable_kokoro_internet", False)),
        )

    def catalog(self, *, refresh: bool = False) -> Dict[str, Any]:
        """Return every engine, its variants and their verified states."""
        settings = self._settings()
        active_models = self._active_models_from(settings)
        preferences = settings.get("engine_variant_preferences")
        if not isinstance(preferences, dict):
            preferences = {}
        storage_folders, active_folder, storage_configured = (
            self._storage_settings_from(settings)
        )
        fingerprint = self._catalog_fingerprint(
            settings, storage_folders, active_folder, storage_configured
        )
        now = time.monotonic()
        with self._lock:
            cached = self._catalog_cache
            if (
                not refresh
                and cached is not None
                and cached[0] == fingerprint
                and now - cached[1] < self._catalog_ttl
            ):
                return copy.deepcopy(cached[2])
        # Single-flight cold build so parallel /catalog and /providers share one build.
        with self._catalog_build_lock:
            now = time.monotonic()
            with self._lock:
                cached = self._catalog_cache
                if (
                    not refresh
                    and cached is not None
                    and cached[0] == fingerprint
                    and now - cached[1] < self._catalog_ttl
                ):
                    return copy.deepcopy(cached[2])
            return self._build_catalog(
                settings=settings,
                active_models=active_models,
                preferences=preferences,
                storage_folders=storage_folders,
                active_folder=active_folder,
                storage_configured=storage_configured,
                fingerprint=fingerprint,
                refresh=refresh,
            )

    def _build_catalog(
        self,
        *,
        settings: Dict[str, Any],
        active_models: Dict[str, str],
        preferences: Dict[str, Any],
        storage_folders: List[str],
        active_folder: str,
        storage_configured: bool,
        fingerprint: Tuple[Any, ...],
        refresh: bool,
    ) -> Dict[str, Any]:
        now = time.monotonic()
        hardware = self.hardware(refresh=refresh)
        if refresh:
            with self._lock:
                self._compat_cache.clear()
        # The catalogue always reports the live disk of the folder that will
        # receive the next install, never an unrelated settings or root disk.
        storage_probe = active_folder or str(self.store.models_dir)
        disk_free = self._disk_free_bytes(storage_probe)
        engines: List[Dict[str, Any]] = []
        flat: List[Dict[str, Any]] = []

        espeak_status: Dict[str, Any] = {}
        try:
            espeak_status = self.runtime.espeak_status().to_dict()
        except Exception:
            espeak_status = {}
        japanese_status: Dict[str, Any] = {}
        try:
            japanese_status = self.runtime.japanese_status()
        except Exception:
            japanese_status = {}
        selected_backend: Dict[str, Any] = {}
        try:
            selected_backend = self.runtime.select_backend(hardware).to_dict()
        except Exception:
            selected_backend = {}
        for engine in ENGINE_MANIFESTS:
            runtime_status = self.runtime.status(engine.id)
            compatibility = self.compatibility(engine)
            variants: List[Dict[str, Any]] = []
            family_blocked_cache: Dict[str, bool] = {}
            for variant in engine.variants:
                state = self.store.state_for(engine, variant)
                installed = bool(state.installed)
                runtime_required = self._runtime_required(engine)
                runtime_ready = runtime_status.installed or not runtime_required
                espeak_blocked = bool(
                    compatibility.required_espeak and not compatibility.espeak_available
                )
                variant_family = str(getattr(variant, "family", "") or "").strip()
                if variant_family and variant_family not in family_blocked_cache:
                    family_blocked_cache[variant_family] = _runtime_family_blocked(
                        self.runtime, variant_family
                    )
                family_blocked = bool(
                    variant_family and family_blocked_cache.get(variant_family)
                )
                ready = (
                    installed
                    and runtime_ready
                    and not espeak_blocked
                    and not family_blocked
                )
                variant_runs_here, variant_reason = _variant_runs_here(
                    variant, hardware.system, hardware.machine
                )
                family_reason = (
                    f"{variant.name} needs an audio.cpp runtime that supports the "
                    f"'{variant_family}' model family. Update or repair the runtime "
                    "from Models to use this model."
                    if family_blocked
                    else ""
                )
                item = variant.to_dict()
                variant_lang_items = describe_engine_languages(engine.id, variant.languages)
                item.update(
                    {
                        "engine_id": engine.id,
                        "engine_name": engine.name,
                        "language_items": variant_lang_items,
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
                        "storage_folder": state.storage_folder,
                        "source": variant.source,
                        "is_default": variant.is_default,
                        "is_recommended": bool(
                            getattr(variant, "is_recommended", False)
                            or variant.is_default
                        ),
                        "supports_cloning": "voice_cloning" in variant.capabilities,
                        "capability_labels": [
                            CAPABILITY_LABELS.get(capability, capability)
                            for capability in variant.capabilities
                        ],
                        "runtime_required": runtime_required,
                        "runtime_installed": runtime_status.installed,
                        "runtime_state": runtime_status.state,
                        "compatible": compatibility.compatible
                        and variant_runs_here
                        and not family_blocked,
                        "incompatible_reason": (
                            variant_reason if not variant_runs_here else family_reason
                        ),
                        "compatibility_reasons": list(compatibility.reasons),
                        "compatibility_warnings": list(compatibility.warnings),
                        "active": active_models.get(engine.id) == variant.id,
                        "supports_cloning": variant.supports_cloning,
                        "requires_ref_transcript": variant.requires_ref_transcript,
                        "supports_voice_design": variant.supports_voice_design,
                        "supports_voice_mixer": variant.supports_voice_mixer,
                        "supports_emotion_tags": variant.supports_emotion_tags,
                        "supports_streaming": variant.supports_streaming,
                        "requires_espeak": variant.requires_espeak,
                        "license_type": variant.license_type,
                        "vram_gb_estimate": variant.vram_gb_estimate,
                        "family": variant.family,
                        "gguf": variant.gguf,
                        "quant": variant.quant,
                        "espeak_blocked": espeak_blocked,
                        "runtime_family_blocked": family_blocked,
                    }
                )
                variants.append(item)
                flat.append(item)

            active_variant = active_models.get(engine.id) or self._default_active_id(engine, variants)
            collected = list(engine.capabilities)
            for item in variants:
                collected.extend(item.get("capabilities") or ())
            engine_capabilities = list(order_capabilities(collected))
            engine_preferences = preferences.get(engine.id)
            license_variant = next(
                (item for item in engine.variants if item.is_default),
                engine.variants[0] if engine.variants else None,
            )
            license_info = {
                "engine_id": engine.id,
                "engine_name": engine.name,
                "license_name": (
                    engine.license_name
                    or (license_variant.license_name if license_variant else "")
                ),
                "license_url": (
                    engine.license_url
                    or (license_variant.license_url if license_variant else "")
                ),
                "acceptance_key": (
                    license_variant.acceptance_key if license_variant else ""
                ),
                "requires_acceptance": bool(
                    license_variant.requires_license_acceptance
                    if license_variant is not None
                    else False
                ),
                "summary": (
                    engine.license_summary
                    or (
                        license_variant.quality_notes
                        if license_variant is not None
                        else ""
                    )
                    or engine.description
                ),
                "restrictions": list(engine.license_restrictions or ()),
            }
            engine_payload = {
                "id": engine.id,
                "name": engine.name,
                "version": engine.version,
                "description": engine.description,
                "help_text": engine.help_text,
                "author": engine.author,
                "license_name": engine.license_name,
                "license_url": engine.license_url,
                "license_info": license_info,
                "model_card_url": engine.model_card_url,
                "source_url": engine.source_url,
                "docs_url": engine.docs_url,
                "languages": list(engine.languages),
                "language_items": describe_engine_languages(engine.id, engine.languages),
                "language_count": engine_language_count(engine.id, engine.languages),
                "capabilities": engine_capabilities,
                "capability_labels": [
                    CAPABILITY_LABELS.get(capability, capability)
                    for capability in engine_capabilities
                ],
                "variants": variants,
                "active_variant": active_variant,
                "installed_count": sum(1 for item in variants if item["installed"]),
                "ready_count": sum(1 for item in variants if item["ready"]),
                "family": engine.family,
                "runtime": runtime_status.to_dict(),
                "runtime_required": self._runtime_required(engine),
                "espeak_required": compatibility.required_espeak,
                "espeak": espeak_status if compatibility.required_espeak else None,
                "compatibility": compatibility.to_dict(),
                "routing": _compute_routing(engine, hardware, compatibility),
                "capability_preferences": dict(engine_preferences or {}),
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

        aligner_info = self.runtime.aligner_payload()
        shared_runtime = self.runtime.status()
        payload = {
            "engines": engines,
            "models": flat,
            "active_models": active_models,
            "preferences": preferences,
            "models_dir": str(self.store.models_dir),
            "runtimes_dir": str(self.runtime.runtimes_dir),
            "audiocpp": {
                "pinned_version": AUDIOCPP_PINNED_VERSION,
                "release_tag": AUDIOCPP_RELEASE_TAG,
                "version": shared_runtime.version,
                "state": shared_runtime.state,
                "installed": shared_runtime.installed,
                "managed": shared_runtime.managed,
                "update_required": shared_runtime.update_required,
                "updating": self.is_runtime_busy(),
                "reason": shared_runtime.reason,
                "custom_binary_path": str(self.runtime.custom_binary_path() or ""),
                "custom_binary_from_env": bool(
                    os.environ.get("ABOGEN_AUDIOCPP_BINARY", "").strip()
                ),
                "offline_mode": is_offline_mode(),
                "backend": selected_backend,
                "espeak": espeak_status,
                "japanese": japanese_status,
                "phonemizers": {
                    "espeak": espeak_status,
                    "japanese": japanese_status,
                },
                "binary_path": shared_runtime.binary_path,
                "aligner": aligner_info,
            },
            "aligner": aligner_info,
            "storage_folders": storage_folders,
            "active_model_folder": active_folder,
            "model_storage_configured": storage_configured,
            "hardware": hardware.to_dict(),
            "hf_token": huggingface_token.status(),
            "disk_free_bytes": int(disk_free),
            "disk_free_label": format_size_bytes(int(disk_free)),
            "platform": hardware.system,
        }
        with self._lock:
            self._catalog_cache = (fingerprint, now, copy.deepcopy(payload))
        return payload

    @staticmethod
    def _runtime_required(engine: EngineManifest) -> bool:
        return bool(engine.runtime.native_runtime)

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
        log_path: str = "",
    ) -> str:
        activity_id = f"{kind}:{variant_id or engine_id}"
        _log.info(
            "Models: %s (%s%s)",
            title,
            engine_id,
            f"/{variant_id}" if variant_id else "",
        )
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
            log_path=log_path,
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
        message = str(patch.get("message") or "")
        _log.info("Models: %s", message or f"{activity_id} completed")
        if self._activity is None:
            return
        try:
            self._activity.complete(activity_id, **patch)
        except Exception:
            pass

    def _activity_fail(
        self,
        activity_id: str,
        message: str,
        error: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        _log.error("Models: %s: %s", message, error)
        if self._activity is None:
            return
        payload = dict(metadata or {})
        classification = classify_install_error(error)
        payload["error_category"] = classification["category"]
        payload["remediation"] = classification["remediation"]
        payload["action_hint"] = classification["action_hint"]
        try:
            self._activity.fail(
                activity_id,
                message=message,
                error=error,
                actions=["retry", "details", "dismiss"],
                metadata=payload,
            )
        except Exception:
            pass

    def _step_update(
        self,
        activity_id: str,
        steps: List[Dict[str, Any]],
        step_id: str,
        state: str,
        *,
        detail: Optional[str] = None,
        message: Optional[str] = None,
        progress: Optional[float] = None,
    ) -> None:
        """Publish one setup stage change with the whole step list."""
        _set_setup_step(steps, step_id, state, detail)
        if message:
            _log.info("Models [%s] %s", activity_id, message)
        patch: Dict[str, Any] = {"metadata": _steps_metadata(steps)}
        if message is not None:
            patch["message"] = message
        if progress is not None:
            patch["progress"] = progress
        self._activity_update(activity_id, **patch)

    def _activity_cancel(self, activity_id: str) -> None:
        _log.warning("Models: %s cancelled", activity_id)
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

    def is_runtime_busy(self) -> bool:
        with self._lock:
            op_running = SHARED_RUNTIME_OP_KEY in self._operations
        return op_running or self.runtime.is_installing()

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
            return {
                "started": False,
                "message": f"Unknown model variant: {variant_id}",
            }
        engine, variant = pair
        return self._start_install(engine, variant, folder)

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
                log_path=(
                    str(self.runtime.log_path(engine.id))
                    if needs_runtime
                    else ""
                ),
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
        self._invalidate_catalog()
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
        kind: str,
        title: str,
        subtitle: str,
        metadata: Dict[str, Any],
        target_folder: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Register a selected model behind the engine's current install."""
        _log.info("Models: queued %s (%s/%s)", title, engine.id, variant_id)
        activity_id = self._activity_start(
            kind=kind,
            title=title,
            subtitle=subtitle,
            engine_id=engine.id,
            variant_id=variant_id,
            metadata=metadata,
            state="queued",
            actions=["cancel", "dismiss"],
            log_path=(
                str(self.runtime.log_path(engine.id))
                if kind in {"runtime_install", "runtime_repair"}
                else ""
            ),
        )
        self._pending.setdefault(engine.id, deque()).append(
            _PendingInstall(
                variant_id=variant_id,
                activity_id=activity_id,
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
        self._invalidate_catalog()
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
                    self._invalidate_catalog()
                    return True
        return False

    def _cancel_pending_for_engine(self, engine_id: str) -> None:
        with self._lock:
            queue = self._pending.pop(engine_id, deque())
        if queue:
            self._invalidate_catalog()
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
                _log.info("Models: starting queued %s (%s)", title, engine.id)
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
                self._invalidate_catalog()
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
        stage = "preflight"
        steps = _new_setup_steps(runtime_required=self._runtime_required(engine))
        last_message = {"value": ""}

        def _progress_log(message: str) -> None:
            text = str(message or "").strip()
            if text and text != last_message["value"]:
                last_message["value"] = text
                _log.info("Models [%s] %s", engine.id, text)

        try:
            self._step_update(
                activity_id,
                steps,
                "preflight",
                "running",
                message=f"Checking this computer for {engine.name}",
                progress=0.01,
            )
            runtime_status = self.runtime.status(engine.id)
            runtime_required = self._runtime_required(engine)
            needs_runtime = runtime_required and not runtime_status.installed
            if not needs_runtime:
                _set_setup_step(
                    steps,
                    "runtime",
                    "skipped",
                    "The engine runtime is already installed."
                    if runtime_required
                    else "Not required for this engine.",
                )
            self._step_update(
                activity_id, steps, "preflight", "done", detail="Ready to install."
            )
            if needs_runtime:
                stage = "runtime"
                if self.runtime.is_installing():
                    self._step_update(
                        activity_id,
                        steps,
                        "runtime",
                        "running",
                        message=f"Waiting for the audio.cpp {AUDIOCPP_RELEASE_TAG} update to finish",
                        progress=0.05,
                    )
                    self.runtime.wait_for_install(cancel_event=cancel)
                    needs_runtime = not self.runtime.status(engine.id).installed
                if needs_runtime:
                    self._step_update(
                        activity_id,
                        steps,
                        "runtime",
                        "running",
                        message=f"Updating the {engine.name} runtime to {AUDIOCPP_RELEASE_TAG}",
                        progress=0.02,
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
                        runtime_kwargs["target_folder"] = str(Path(target_folder) / "runtimes")
                    self.runtime.install(engine.id, **runtime_kwargs)
                self._step_update(
                    activity_id,
                    steps,
                    "runtime",
                    "done",
                    detail=f"The {engine.name} runtime passed its self-test.",
                )
            if cancel.is_set():
                self._activity_cancel(activity_id)
                return
            base = 0.45 if needs_runtime else 0.01
            span = 0.54 if needs_runtime else 0.98
            stage = "weights"
            existing_state = self.store.state_for(engine, variant)
            if (
                existing_state.installed
                and existing_state.state == INSTALL_STATE_INSTALLED
            ):
                self._step_update(
                    activity_id,
                    steps,
                    "weights",
                    "done",
                    detail=f"{variant.name} is already downloaded.",
                    message=f"{variant.name} is already downloaded",
                    progress=max(base, 0.9),
                )
                state = existing_state
            else:
                self._step_update(
                    activity_id,
                    steps,
                    "weights",
                    "running",
                    message=f"Downloading {variant.name}",
                    progress=base,
                )
                install_kwargs: Dict[str, Any] = {
                    "progress": lambda ratio, message: (
                        self._activity_update(
                            activity_id,
                            progress=min(
                                0.995,
                                base + max(0.0, min(1.0, ratio)) * span,
                            ),
                            message=message,
                        ),
                        _progress_log(message),
                    ),
                    "cancel_event": cancel,
                    "token": huggingface_token.read_token() or None,
                }
                if target_folder:
                    install_kwargs["target_folder"] = target_folder
                state = self.store.install(variant.id, **install_kwargs)
                self._step_update(
                    activity_id,
                    steps,
                    "weights",
                    "done",
                    detail=f"{variant.name} is downloaded.",
                )
            if cancel.is_set():
                self._activity_cancel(activity_id)
                return
            stage = "verify"
            self._step_update(
                activity_id,
                steps,
                "verify",
                "running",
                message=f"Verifying {variant.name}",
                progress=0.99,
            )
            if state is not None and not getattr(state, "installed", True):
                raise RuntimeError(
                    state.broken_reason or "The weights failed verification."
                )
            self._step_update(
                activity_id,
                steps,
                "verify",
                "done",
                detail="Files match the install record.",
            )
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
            error = str(exc) or type(exc).__name__
            _fail_setup_steps(steps, stage, error)
            self._activity_fail(
                activity_id,
                message=f"Could not install {variant.name}",
                error=error,
                metadata=_steps_metadata(steps) if steps else None,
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
            self._invalidate_catalog()
            self._start_next_install(engine.id)

    def _activate_if_unset(self, engine_id: str, variant_id: str) -> None:
        active = self._active_models()
        if active.get(engine_id):
            return
        active[engine_id] = variant_id
        self._update_settings({"engine_models": active})

    def start_runtime_install(
        self,
        engine_id: str,
        *,
        repair: bool = False,
        backend: Optional[str] = None,
    ) -> Dict[str, Any]:
        engine = get_engine(engine_id)
        if engine is None:
            return {"started": False, "message": f"Unknown engine: {engine_id}"}
        compatibility = self.compatibility(engine, refresh=True)
        blocking_reasons = [
            reason for reason in compatibility.reasons
            if "espeak-ng" not in str(reason).lower()
        ]
        if blocking_reasons:
            return {
                "started": False,
                "incompatible": True,
                "message": " ".join(blocking_reasons),
                "reasons": blocking_reasons,
            }
        with self._lock:
            if (
                engine.id in self._operations
                or self._pending.get(engine.id)
                or SHARED_RUNTIME_OP_KEY in self._operations
                or self.runtime.is_installing()
            ):
                return {
                    "started": False,
                    "already_running": True,
                    "message": f"{engine.name} already has a runtime install or update running.",
                }
            cancel = threading.Event()
            activity_id = self._activity_start(
                kind="runtime_repair" if repair else "runtime_install",
                title=f"{'Repairing' if repair else 'Installing'} the {engine.name} runtime",
                subtitle="Shared audio.cpp native runtime",
                engine_id=engine.id,
                variant_id="",
                metadata={"engine_id": engine.id, "backend": backend or ""},
                log_path=str(self.runtime.log_path(engine.id)),
            )
            thread = threading.Thread(
                target=self._run_runtime_install,
                args=(engine, activity_id, cancel, repair, backend),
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
        self._invalidate_catalog()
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
        backend: Optional[str] = None,
    ) -> None:
        stage = "preflight"
        steps = _new_setup_steps(runtime_required=True)
        _set_setup_step(steps, "weights", "skipped", "No model files are involved.")
        _set_setup_step(
            steps, "verify", "skipped", "The runtime self-test covers this stage."
        )
        try:
            self._step_update(
                activity_id,
                steps,
                "preflight",
                "running",
                message=f"Checking this computer for {engine.name}",
                progress=0.01,
            )
            self._step_update(
                activity_id, steps, "preflight", "done", detail="Ready to install."
            )
            stage = "runtime"
            self._step_update(
                activity_id,
                steps,
                "runtime",
                "running",
                message=f"Creating the {engine.name} runtime",
                progress=0.02,
            )
            runtime_kwargs: Dict[str, Any] = {
                "progress": lambda ratio, message: self._activity_update(
                    activity_id,
                    progress=min(0.995, 0.01 + max(0.0, ratio) * 0.98),
                    message=message,
                ),
                "cancel_event": cancel,
            }
            if backend:
                runtime_kwargs["backend"] = backend
            if repair:
                self.runtime.repair(engine.id, **runtime_kwargs)
            else:
                self.runtime.install(engine.id, **runtime_kwargs)
            self._step_update(
                activity_id,
                steps,
                "runtime",
                "done",
                detail=f"The {engine.name} runtime passed its self-test.",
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
            error = str(exc) or type(exc).__name__
            _fail_setup_steps(steps, stage, error)
            self._activity_fail(
                activity_id,
                message=f"Could not {'repair' if repair else 'install'} the {engine.name} runtime",
                error=error,
                metadata=_steps_metadata(steps) if steps else None,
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
            self._invalidate_catalog()
            self._start_next_install(engine.id)

    def start_runtime_update(
        self,
        *,
        automatic: bool = False,
        backend: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Update the shared managed audio.cpp runtime to the pinned release tag."""
        if automatic:
            if is_offline_mode():
                return {
                    "started": False,
                    "skipped": True,
                    "reason": "offline_mode",
                    "message": "Strict Offline Mode is enabled.",
                }
            if not self.runtime.needs_managed_update():
                return {
                    "started": False,
                    "skipped": True,
                    "reason": "up_to_date",
                    "message": f"audio.cpp {AUDIOCPP_RELEASE_TAG} is up to date.",
                }
        if self.runtime.custom_binary_path() is not None:
            return {
                "started": False,
                "custom_binary": True,
                "message": (
                    "A custom audio.cpp binary path is configured. Update it manually "
                    "or switch to the managed runtime."
                ),
            }
        if not automatic and is_offline_mode():
            return {
                "started": False,
                "offline_mode": True,
                "message": (
                    "Strict Offline Mode is enabled. Disable Strict Offline Mode once "
                    f"to download audio.cpp {AUDIOCPP_RELEASE_TAG}."
                ),
            }
        with self._lock:
            if SHARED_RUNTIME_OP_KEY in self._operations or self.runtime.is_installing():
                existing = self._operations.get(SHARED_RUNTIME_OP_KEY)
                return {
                    "started": False,
                    "already_running": True,
                    "activity_id": existing.activity_id if existing is not None else "",
                    "message": f"audio.cpp is already updating to {AUDIOCPP_RELEASE_TAG}.",
                }
            current_version = self.runtime.binary_version() or ""
            cancel = threading.Event()
            title = (
                f"Updating audio.cpp to {AUDIOCPP_RELEASE_TAG}"
                if current_version
                else f"Installing audio.cpp {AUDIOCPP_RELEASE_TAG}"
            )
            subtitle = (
                f"Updating from v{current_version.lstrip('v')} to {AUDIOCPP_RELEASE_TAG}"
                if current_version
                else f"Pinned audio.cpp runtime {AUDIOCPP_RELEASE_TAG}"
            )
            activity_id = self._activity_start(
                kind="runtime_update",
                title=title,
                subtitle=subtitle,
                engine_id=SHARED_RUNTIME_OP_KEY,
                variant_id="",
                metadata={
                    "engine_id": SHARED_RUNTIME_OP_KEY,
                    "automatic": automatic,
                    "from_version": current_version,
                    "target_version": AUDIOCPP_PINNED_VERSION,
                    "release_tag": AUDIOCPP_RELEASE_TAG,
                    "backend": backend or "",
                },
                log_path=str(self.runtime.log_path(SHARED_RUNTIME_OP_KEY)),
            )
            thread = threading.Thread(
                target=self._run_shared_runtime_update,
                args=(activity_id, cancel, backend),
                name="abogen-runtime-update",
                daemon=True,
            )
            operation = _Operation(
                engine_id=SHARED_RUNTIME_OP_KEY,
                variant_id="",
                activity_id=activity_id,
                cancel=cancel,
                thread=thread,
                started_at=time.time(),
            )
            self._operations[SHARED_RUNTIME_OP_KEY] = operation
            self._register_cancel(activity_id, SHARED_RUNTIME_OP_KEY, cancel)
            thread.start()
        self._invalidate_catalog()
        return {
            "started": True,
            "engine_id": SHARED_RUNTIME_OP_KEY,
            "activity_id": activity_id,
            "automatic": automatic,
            "release_tag": AUDIOCPP_RELEASE_TAG,
            "message": f"Updating audio.cpp to {AUDIOCPP_RELEASE_TAG}.",
        }

    def _run_shared_runtime_update(
        self,
        activity_id: str,
        cancel: threading.Event,
        backend: Optional[str] = None,
    ) -> None:
        try:
            self._activity_update(
                activity_id,
                progress=0.02,
                message=f"Downloading pinned audio.cpp {AUDIOCPP_RELEASE_TAG}",
            )
            runtime_kwargs: Dict[str, Any] = {
                "progress": lambda ratio, message: self._activity_update(
                    activity_id,
                    progress=min(0.995, 0.01 + max(0.0, ratio) * 0.98),
                    message=message,
                ),
                "cancel_event": cancel,
            }
            if backend:
                runtime_kwargs["backend"] = backend
            self.runtime.install(SHARED_RUNTIME_OP_KEY, **runtime_kwargs)
            self._activity_finish(
                activity_id,
                message=f"audio.cpp {AUDIOCPP_RELEASE_TAG} is ready",
                result_summary=f"Updated to audio.cpp {AUDIOCPP_RELEASE_TAG}.",
                actions=["open", "dismiss"],
            )
        except RuntimeInstallCancelled:
            self._activity_cancel(activity_id)
        except Exception as exc:
            error = str(exc) or type(exc).__name__
            self._activity_fail(
                activity_id,
                message=f"Could not update audio.cpp to {AUDIOCPP_RELEASE_TAG}",
                error=error,
            )
        finally:
            with self._lock:
                current = self._operations.get(SHARED_RUNTIME_OP_KEY)
                if current is not None and current.activity_id == activity_id:
                    self._operations.pop(SHARED_RUNTIME_OP_KEY, None)
            if self._activity is not None:
                try:
                    self._activity.unregister_cancel(activity_id)
                except Exception:
                    pass
            self._invalidate_catalog()

    def switch_to_managed_runtime(self) -> Dict[str, Any]:
        """Clear a custom binary path setting and install the pinned managed runtime."""
        if os.environ.get("ABOGEN_AUDIOCPP_BINARY", "").strip():
            return {
                "started": False,
                "env_override": True,
                "message": (
                    "ABOGEN_AUDIOCPP_BINARY is set in the environment. "
                    "Unset it and restart Abogen to use the managed runtime."
                ),
            }
        self._update_settings({"audiocpp_binary_path": ""})
        self.runtime.invalidate_caches()
        self._invalidate_catalog()
        if self.runtime.status().installed:
            return {
                "started": False,
                "switched": True,
                "already_installed": True,
                "message": f"Switched to the managed audio.cpp {AUDIOCPP_RELEASE_TAG} runtime.",
            }
        result = self.start_runtime_update(automatic=False)
        result["switched"] = True
        return result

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
        report = self.store.remove_variant(variant_id)
        removed = bool(report.get("removed"))
        if removed:
            self._invalidate_catalog()
            active = self._active_models()
            if active.get(engine_id) == variant_id:
                active.pop(engine_id, None)
                self._update_settings({"engine_models": active})
            try:
                from abogen.application.voice_preview import clear_preview_pipelines

                clear_preview_pipelines()
            except Exception:
                pass
            _log.info("Models: removed %s", variant_id)
        response = {
            "removed": removed,
            "deleted": removed,
            "model_id": variant_id,
            "engine_id": engine_id,
            "freed_bytes": int(report.get("freed_bytes") or 0),
            "shared": bool(report.get("shared")),
        }
        message = str(report.get("message") or "").strip()
        if message:
            _log.warning("Models: could not remove %s: %s", variant_id, message)
            response["message"] = message
        return response

    def audiocpp_backend_payload(self) -> Dict[str, Any]:
        """Return audio.cpp backend, espeak, binary and aligner info."""
        try:
            return self.runtime.backend_payload()
        except Exception as exc:
            return {"error": str(exc)}

    def free_vram(self) -> Dict[str, Any]:
        """Unload the active audio.cpp model and return the fresh status."""
        result: Dict[str, Any] = {}
        try:
            from abogen.application.engines.audiocpp_manager import get_audiocpp_manager

            result = get_audiocpp_manager().free_vram()
        except Exception as exc:
            result = {"error": str(exc)}
        self._invalidate_catalog()
        return result

    def remove_runtime(self, engine_id: str) -> Dict[str, Any]:
        if self.is_busy(engine_id):
            return {
                "removed": False,
                "message": "Cancel the running runtime install first.",
            }
        removed = self.runtime.remove(engine_id)
        if removed:
            with self._lock:
                self._compat_cache.pop(engine_id, None)
            self._invalidate_catalog()
            _log.info("Models: removed the %s runtime", engine_id)
        return {"removed": removed, "engine_id": engine_id}

    def probe_runtime(self, engine_id: str) -> Dict[str, Any]:
        return self.runtime.probe(engine_id)

    def verify_variant(self, variant_id: str, *, full_hash: bool = True) -> Dict[str, Any]:
        """Re-verify installed weights and report their recorded state.

        ``full_hash`` hashes every recorded file instead of comparing sizes
        only. The check never downloads anything; it compares local files with
        the install record.
        """
        pair = get_variant(variant_id)
        record = self.store.get_record(variant_id)
        if pair is None:
            return {
                "ok": False,
                "known": False,
                "installed": False,
                "variant_id": variant_id,
                "engine_id": "",
                "state": "unknown",
                "broken_reason": "",
                "verified_at": 0.0,
                "message": f"Unknown model variant: {variant_id}",
            }
        engine, variant = pair
        engine_id = engine.id
        name = variant.name
        state = self.store.state_for(engine, variant)
        if record is None or not record.installed_path:
            return {
                "ok": False,
                "known": True,
                "installed": False,
                "variant_id": variant_id,
                "engine_id": engine_id,
                "state": state.state,
                "broken_reason": state.broken_reason,
                "verified_at": state.verified_at,
                "message": f"{name} is not installed. Install it before verifying.",
            }
        current = self.store.verify(variant_id, full_hash=full_hash)
        self._invalidate_catalog()
        ok = bool(current.installed)
        if ok:
            has_checksums = any(item.sha256 for item in record.files)
            if full_hash and has_checksums:
                message = f"{name} matches its recorded checksums."
            elif full_hash:
                message = (
                    f"{name} matches its recorded file sizes. This install has "
                    "no stored checksums."
                )
            else:
                message = f"{name} matches its recorded file sizes."
        else:
            message = current.broken_reason or f"{name} failed verification."
        return {
            "ok": ok,
            "known": True,
            "installed": bool(current.installed),
            "variant_id": variant_id,
            "engine_id": engine_id,
            "state": current.state,
            "broken_reason": current.broken_reason,
            "verified_at": current.verified_at,
            "message": message,
        }

    # -- settings ------------------------------------------------------

    def set_active_variant(self, engine_id: str, variant_id: str) -> Dict[str, Any]:
        engine = get_engine(engine_id)
        if engine is None:
            return {"ok": False, "message": f"Unknown engine: {engine_id}"}
        variant = engine.variant(variant_id)
        if variant is None:
            return {
                "ok": False,
                "message": f"'{variant_id}' does not belong to {engine.name}.",
            }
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
        variant = engine.variant(variant_id)
        if variant is None:
            return {
                "ok": False,
                "message": f"'{variant_id}' does not belong to {engine.name}.",
            }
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


__all__ = ["EngineService", "classify_install_error", "iter_variants"]
