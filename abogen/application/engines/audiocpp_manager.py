"""Single engine manager for the ``0xShug0/audio.cpp`` runner.

Owns binary discovery/provisioning, hardware backend selection (with CUDA
compute-capability fallback), espeak-ng detection (gating only Kokoro and
KittenTTS), the persistent ``AudioCppServerClient`` and model resolution
through the declarative GGUF registry.
"""

from __future__ import annotations

import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from abogen.application.cache_temp_service import get_cache_temp_service
from abogen.application.engines import native_runtime
from abogen.application.engines.errors import RuntimeInstallCancelled
from abogen.application.engines.hardware import (
    HardwareReport,
    SOFTWARE_VULKAN_MARKERS as _SOFTWARE_VULKAN_MARKERS,
    _HARDWARE_CACHE_TTL_SECONDS,
    detect_hardware,
    invalidate_hardware_cache as reset_hardware_cache,
)
from abogen.application.engines.phonemizer_environment import (
    PhonemizerEnvironmentResolver,
)
from abogen.application.engines.audiocpp_server import (
    AudioCppServerClient,
    AudioCppServerError,
    AudioCppUnsupportedModelError,
    sanitize_model_id,
)
from abogen.application.engines.gguf_downloader import GgufDownloader
from abogen.domain import gguf_registry
from abogen.domain.device import register_backend_selector
from abogen.domain.engine_manifest import VariantManifest, get_engine, get_variant
from abogen.domain.model_paths import (
    format_size_bytes,
    load_configured_model_folders,
    resolve_active_model_folder,
    resolve_gguf_models_dir,
    resolve_runtimes_dir,
)
from abogen.domain.path_utils import (
    disk_free_bytes as _probe_disk_free,
    is_path_within,
    normalize_path_key,
)
from abogen.tts_plugin.errors import (
    InvalidInputError,
    ModelLoadError,
    ModelNotFoundError,
)

_log = logging.getLogger("abogen.audiocpp")

RUNTIME_STATE_NOT_INSTALLED = "not_installed"
RUNTIME_STATE_INSTALLING = "installing"
RUNTIME_STATE_INSTALLED = "installed"
RUNTIME_STATE_UPDATE_REQUIRED = "update_required"
RUNTIME_STATE_BROKEN = "broken"

from abogen.domain.audiocpp_specs import (
    espeak_required_families as _espeak_required_families,
    family_rule_for,
)

AUDIOCPP_ESPEAK_FAMILIES: Tuple[str, ...] = _espeak_required_families() or (
    "kokoro_tts",
    "kitten_tts",
)
AUDIOCPP_ESPEAK_ENGINES: Tuple[str, ...] = ("kokoro", "kitten_tts")
AUDIOCPP_PINNED_VERSION = native_runtime.AUDIOCPP_PINNED_VERSION
AUDIOCPP_RELEASE_TAG = native_runtime.AUDIOCPP_RELEASE_TAG


@dataclass(frozen=True)
class CompatibilityReport:
    """Result of checking whether an engine can run on this machine."""

    engine_id: str
    compatible: bool
    reasons: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    hardware: Dict[str, Any] = field(default_factory=dict)
    required_espeak: bool = False
    espeak_available: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "engine_id": self.engine_id,
            "compatible": self.compatible,
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
            "hardware": dict(self.hardware),
            "required_espeak": self.required_espeak,
            "espeak_available": self.espeak_available,
        }


@dataclass(frozen=True)
class RuntimeStatus:
    """Derived shared audio.cpp runtime status for one engine or the runner."""

    engine_id: str
    state: str
    installed: bool
    binary_path: str = ""
    source_dir: str = ""
    version: str = ""
    log_path: str = ""
    self_test: Dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    backend: str = ""
    espeak_required: bool = False
    espeak_available: bool = True
    espeak_reason: str = ""
    pinned_version: str = AUDIOCPP_PINNED_VERSION
    release_tag: str = AUDIOCPP_RELEASE_TAG
    managed: bool = True
    update_required: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "engine_id": self.engine_id,
            "state": self.state,
            "installed": self.installed,
            "binary_path": self.binary_path,
            "source_dir": self.source_dir,
            "version": self.version,
            "log_path": self.log_path,
            "self_test": dict(self.self_test),
            "reason": self.reason,
            "backend": self.backend,
            "espeak_required": self.espeak_required,
            "espeak_available": self.espeak_available,
            "espeak_reason": self.espeak_reason,
            "pinned_version": self.pinned_version,
            "release_tag": self.release_tag,
            "managed": self.managed,
            "update_required": self.update_required,
        }


@dataclass(frozen=True)
class EspeakStatus:
    """Detection result for the optional external espeak-ng phonemizer."""

    available: bool
    library_path: str = ""
    data_path: str = ""
    mode: str = "missing"  # manual | static | system | espeakng-loader | missing
    reason: str = ""
    setup_instructions: str = ""
    required_engines: Tuple[str, ...] = AUDIOCPP_ESPEAK_ENGINES
    source: str = ""

    def to_dict(self) -> Dict[str, Any]:
        resolved_source = self.source or self.mode or "missing"
        return {
            "available": self.available,
            "source": resolved_source,
            "library_path": self.library_path,
            "data_path": self.data_path,
            "mode": self.mode or resolved_source,
            "reason": self.reason,
            "setup_instructions": self.setup_instructions,
            "required_engines": list(self.required_engines),
        }


@dataclass(frozen=True)
class BackendSelection:
    requested: str
    backend: str
    device: int = 0
    device_name: str = ""
    reason: str = ""
    fallback: bool = False
    asset_filename: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "requested": self.requested,
            "backend": self.backend,
            "device": self.device,
            "device_name": self.device_name,
            "reason": self.reason,
            "fallback": self.fallback,
            "asset_filename": self.asset_filename,
        }


# ---------------------------------------------------------------------------
# Hardware detection delegated to abogen.application.engines.hardware
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Manager
# ---------------------------------------------------------------------------

def _materialize_gguf_file(source: Path) -> Path:
    """Expose a symlinked GGUF blob under a real ``.gguf`` name.

    Hugging Face Hub snapshots link ``model.gguf`` to an extensionless
    ``blobs/<sha>`` file. audio.cpp canonicalizes the path before reading it,
    which strips the extension and makes the runtime reject the file. A
    hardlink (with symlink/copy fallbacks) beside the snapshot entry keeps a
    real ``.gguf`` suffix while sharing the same bytes.
    """
    target = Path(source).expanduser()
    if not target.is_symlink():
        return target
    try:
        resolved = target.resolve(strict=True)
    except OSError as exc:
        raise ModelNotFoundError(f"Model weights are unreadable: {target}") from exc
    if resolved.suffix.lower() == ".gguf" and target.name.lower().endswith(".gguf"):
        return target
    if target.name.lower().endswith(".gguf") and resolved.name.lower().endswith(".gguf"):
        return target
    alias = target.parent / f".{target.stem}.audiocpp.gguf"
    try:
        alias_stat = alias.stat()
        source_stat = resolved.stat()
        if alias_stat.st_size == source_stat.st_size and (
            alias_stat.st_ino == source_stat.st_ino
            or alias_stat.st_mtime_ns == source_stat.st_mtime_ns
        ):
            return alias
    except OSError:
        pass
    try:
        if alias.is_symlink() or alias.exists():
            alias.unlink()
    except OSError:
        pass
    try:
        os.link(resolved, alias)
        return alias
    except OSError:
        pass
    try:
        os.symlink(resolved, alias)
        return alias
    except OSError:
        pass
    try:
        shutil.copy2(resolved, alias)
        return alias
    except OSError as exc:
        raise ModelNotFoundError(
            f"Could not expose the GGUF model file to the audio runtime: {exc}"
        ) from exc


def _find_gguf_file(path: Path, preferred_names: Iterable[str] = ()) -> Path:
    target = Path(path).expanduser()
    if target.is_file():
        if target.suffix.lower() != ".gguf":
            raise ModelNotFoundError(f"Expected a .gguf model file, got {target.name}")
        return _materialize_gguf_file(target)
    if not target.is_dir():
        raise ModelNotFoundError(f"Model weights were not found: {target}")
    candidates = [item for item in target.rglob("*.gguf") if item.is_file()]
    if not candidates:
        raise ModelNotFoundError(
            f"No .gguf file was found in {target}. Install the model from Models."
        )
    preferred = [str(name).lower() for name in preferred_names if str(name).strip()]

    def _rank(item: Path) -> Tuple[int, int, str]:
        name = item.name.lower()
        for index, wanted in enumerate(preferred):
            if name == wanted or name.endswith("/" + wanted):
                return index, 0, name
        return len(preferred), len(item.parts), name

    return _materialize_gguf_file(sorted(candidates, key=_rank)[0])


class AudioCppEngineManager:
    """Provision and supervise the single audio.cpp runner and its models."""

    def __init__(
        self,
        *,
        runtimes_dir: Optional[Path] = None,
        models_dir: Optional[Path] = None,
        settings_provider: Optional[Callable[[], Dict[str, Any]]] = None,
        hardware: Optional[HardwareReport] = None,
        popen_factory: Optional[Callable[..., Any]] = None,
        http_client_factory: Optional[Callable[[], Any]] = None,
        server_factory: Optional[Callable[..., Any]] = None,
        downloader_factory: Optional[Callable[..., Any]] = None,
        version_probe: Optional[Callable[[Path], str]] = None,
        family_probe: Optional[Callable[[Path], set[str]]] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._runtimes_dir = Path(runtimes_dir).expanduser() if runtimes_dir is not None else None
        self._models_dir = Path(models_dir).expanduser() if models_dir is not None else None
        self._settings_provider = settings_provider
        self._hardware = hardware
        self._hardware_from_probe = hardware is None
        self._hardware_probed_at = 0.0
        self._popen_factory = popen_factory
        self._http_client_factory = http_client_factory
        self._server_factory = server_factory
        self._downloader_factory = downloader_factory
        self._version_probe = version_probe
        self._family_probe = family_probe
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.RLock()
        self._model_lock = threading.RLock()
        self._installing: set[str] = set()
        self._cancel_events: Dict[str, threading.Event] = {}
        self._install_event: Optional[threading.Event] = None
        self._install_error: Optional[BaseException] = None
        self._client: Optional[AudioCppServerClient] = None
        self._client_key: Tuple[Any, ...] = ()
        self._active_model_id: str = ""
        self._active_variant_id: str = ""
        self._active_spec: Optional[gguf_registry.GgufModelSpec] = None
        self._active_path: str = ""
        self._active_mode: str = "offline"
        self._probed_families: Optional[set[str]] = None
        self._probed_binary: str = ""
        self._espeak_cache: Optional[Tuple[Tuple[Any, ...], EspeakStatus]] = None
        self._mecab_cache: Optional[Tuple[Tuple[Any, ...], Any]] = None
        self._unidic_cache: Optional[Tuple[Tuple[Any, ...], Any]] = None
        self._phonemizer_env_cache: Optional[Tuple[Tuple[Any, ...], Dict[str, str]]] = None
        self._japanese_cache: Optional[Tuple[Tuple[Any, ...], Dict[str, Any]]] = None
        self._active_session_options: Dict[str, Any] = {}
        self._active_load_options: Dict[str, Any] = {}
        self._extra_runtime_roots: set[Path] = set()
        self._last_error: str = ""
        self._forced_backend: str = ""
        self._miss_cache: Dict[Tuple[str, str, Optional[int]], bool] = {}

    # -- settings / paths ----------------------------------------------

    def _settings(self) -> Dict[str, Any]:
        if self._settings_provider is not None:
            try:
                raw = self._settings_provider()
                if isinstance(raw, Mapping):
                    return dict(raw)
            except Exception:
                pass
        try:
            from abogen.domain.settings_core import load_settings

            raw = load_settings()
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _setting(self, key: str, default: Any = None) -> Any:
        return self._settings().get(key, default)

    @property
    def runtimes_dir(self) -> Path:
        if self._runtimes_dir is not None:
            return self._runtimes_dir
        env = os.environ.get("ABOGEN_RUNTIMES_DIR", "").strip()
        if env:
            return Path(env).expanduser()
        return resolve_runtimes_dir()

    def runtimes_dirs(self) -> List[Path]:
        candidates: List[Path] = []
        if self._runtimes_dir is not None:
            candidates.append(self._runtimes_dir)
        candidates.extend(sorted(self._extra_runtime_roots, key=str))
        env = os.environ.get("ABOGEN_RUNTIMES_DIR", "").strip()
        if env:
            candidates.append(Path(env).expanduser())
        candidates.append(self.runtimes_dir)
        try:
            for folder in load_configured_model_folders():
                candidates.append(Path(folder).expanduser() / "runtimes")
        except Exception:
            pass
        if self._models_dir is not None:
            candidates.append(Path(self._models_dir).expanduser() / "runtimes")
        result: List[Path] = []
        seen: set[str] = set()
        for candidate in candidates:
            try:
                key = normalize_path_key(candidate)
            except OSError:
                key = str(candidate)
            if key in seen:
                continue
            seen.add(key)
            result.append(candidate.expanduser())
        return result

    def runtime_dir(self, engine_id: str = "audio-cpp") -> Path:
        safe = "".join(ch for ch in str(engine_id or "audio-cpp") if ch.isalnum() or ch in "_-")
        return self.runtimes_dir / (safe or "audio-cpp")

    def log_path(self, engine_id: str = "") -> Path:
        return self.runtime_dir(engine_id or "audio-cpp") / "logs" / "install.log"

    def log_path_str(self, engine_id: str = "") -> str:
        return str(self.log_path(engine_id))

    @property
    def models_dir(self) -> Path:
        if self._models_dir is not None:
            return self._models_dir
        configured = str(self._setting("audiocpp_models_dir", "") or "").strip()
        env_override = os.environ.get("ABOGEN_AUDIOCPP_MODELS_DIR", "").strip()
        if env_override:
            return Path(env_override).expanduser()
        if configured:
            return Path(configured).expanduser()
        return resolve_gguf_models_dir()

    @property
    def downloader(self) -> GgufDownloader:
        if self._downloader_factory is not None:
            return self._downloader_factory(models_dir=self.models_dir)
        return GgufDownloader(models_dir=self.models_dir)

    def custom_binary_path(self) -> Optional[Path]:
        raw = str(self._setting("audiocpp_binary_path", "") or "").strip()
        if not raw:
            raw = os.environ.get("ABOGEN_AUDIOCPP_BINARY", "").strip()
        if not raw:
            return None
        try:
            candidate = Path(raw).expanduser()
        except (OSError, ValueError):
            return None
        # A bare command name such as ``audiocpp_server`` may be on PATH.
        if not candidate.exists() and os.sep not in raw and "/" not in raw:
            hit = shutil.which(raw)
            if hit:
                candidate = Path(hit)
        return candidate

    def is_installed(self) -> bool:
        """Fast O(1) check whether the shared audio.cpp runtime binary is installed."""
        return self.status("").installed

    def active_client(self) -> Optional[AudioCppServerClient]:
        """Return the active supervised server client, if any."""
        return self._client

    def active_model_info(self) -> Tuple[Optional[gguf_registry.GgufModelSpec], str]:
        """Return ``(active_spec, active_variant_id)`` safely."""
        with self._model_lock:
            return self._active_spec, self._active_variant_id

    def invalidate_phonemizer_cache(self) -> None:
        """Clear cached eSpeak/MeCab/UniDic/Japanese diagnostics."""
        with self._lock:
            self._espeak_cache = None
            self._mecab_cache = None
            self._unidic_cache = None
            self._phonemizer_env_cache = None
            self._japanese_cache = None

    def invalidate_hardware_cache(self) -> None:
        """Clear cached hardware probe results."""
        if self._hardware_from_probe:
            self._hardware = None
        self._hardware_probed_at = 0.0
        reset_hardware_cache()

    def invalidate_caches(self) -> None:
        """Clear probe, phonemizer, model-miss and hardware caches."""
        native_runtime.invalidate_probe_cache()
        self.invalidate_phonemizer_cache()
        self._miss_cache.clear()
        self._probed_families = None
        self._probed_binary = ""

    def _custom_server_binary(self, custom: Optional[Path] = None) -> Optional[Path]:
        target = custom if custom is not None else self.custom_binary_path()
        if target is None:
            return None
        if target.is_file():
            lowered = target.name.lower()
            if lowered.startswith("audiocpp_cli"):
                for candidate in (
                    target.with_name(native_runtime.audiocpp_server_binary_name()),
                    target.parent / native_runtime.audiocpp_server_binary_name(),
                ):
                    if candidate.is_file():
                        return candidate
                return None
            if not (lowered.startswith("audiocpp") or lowered == native_runtime.audiocpp_server_binary_name().lower()):
                _log.warning("Ignoring custom audio.cpp binary with unexpected name: %s", target.name)
                return None
            return target
        if target.is_dir():
            candidate = target / native_runtime.audiocpp_server_binary_name()
            if candidate.is_file():
                return candidate
        return None

    def binary_path(self, *, refresh: bool = False) -> Optional[Path]:
        """Return the configured, installed or system ``audiocpp_server`` path."""
        custom = self.custom_binary_path()
        if custom is not None:
            return self._custom_server_binary(custom)
        for root in self.runtimes_dirs():
            found = native_runtime.find_installed_audiocpp_binary(root)
            if found is not None:
                return found
        path_hit = shutil.which(native_runtime.audiocpp_server_binary_name())
        if path_hit:
            candidate = Path(path_hit)
            if candidate.is_file():
                return candidate
        return None

    def cli_binary_path(self) -> Optional[Path]:
        custom = self.custom_binary_path()
        if custom is not None:
            cli_name = native_runtime.audiocpp_cli_binary_name()
            if custom.is_file() and custom.name.lower().startswith("audiocpp_cli"):
                return custom
            if custom.is_dir():
                candidate = custom / cli_name
                if candidate.is_file():
                    return candidate
            for candidate in (
                custom.with_name(cli_name),
                custom.parent / cli_name,
            ):
                if candidate.is_file():
                    return candidate
            return None
        binary = self.binary_path()
        if binary is not None:
            cli = binary.with_name(native_runtime.audiocpp_cli_binary_name())
            if cli.is_file():
                return cli
        hit = shutil.which(native_runtime.audiocpp_cli_binary_name())
        return Path(hit) if hit and Path(hit).is_file() else None

    # -- hardware / backend --------------------------------------------

    def hardware(self, *, refresh: bool = False) -> HardwareReport:
        probe = self._models_dir or resolve_active_model_folder()
        stale = (
            self._hardware_from_probe
            and self._hardware_probed_at > 0.0
            and time.monotonic() - self._hardware_probed_at >= _HARDWARE_CACHE_TTL_SECONDS
        )
        if self._hardware is None or refresh or stale:
            report = detect_hardware(disk_probe=probe, refresh=refresh)
            self._hardware = report
            self._hardware_from_probe = True
            self._hardware_probed_at = time.monotonic()
        else:
            report = self._hardware
        live_free = _probe_disk_free(probe)
        if live_free != report.disk_free_bytes:
            report = replace(report, disk_free_bytes=live_free)
            self._hardware = report
        return report

    def requested_backend(self) -> str:
        raw = str(self._setting("audiocpp_backend", "auto") or "auto").strip().lower()
        if raw not in {"auto", "cuda", "vulkan", "rocm", "metal", "cpu"}:
            return "auto"
        return raw

    def select_backend(
        self,
        hardware: Optional[HardwareReport] = None,
        requested: Optional[str] = None,
    ) -> BackendSelection:
        """Choose an audio.cpp backend with safe hardware fallbacks."""
        hw = hardware or self.hardware()
        request = str(requested if requested is not None else self.requested_backend()).strip().lower()
        if request not in {"auto", "cuda", "vulkan", "rocm", "metal", "cpu"}:
            request = "auto"
        try:
            candidates = native_runtime.rank_build_candidates(
                system=hw.system,
                machine=hw.machine,
                catalog=native_runtime.bundled_release_catalog(),
                requested_backend=request,
                cuda_available=hw.cuda_available,
                cuda_driver_version=hw.cuda_driver_version,
                cuda_compute_capability=hw.cuda_compute_capability,
                vulkan_available=hw.vulkan_available,
                rocm_available=hw.rocm_available,
                rocm_runtime_available=hw.rocm_runtime_available,
                apple_silicon=hw.apple_silicon,
                avx512_supported=hw.avx512_supported,
            )
        except Exception as exc:
            return BackendSelection(
                requested=request,
                backend="cpu",
                device=0,
                device_name="CPU",
                reason=str(exc),
                fallback=True,
                asset_filename="",
            )
        if not candidates:
            return BackendSelection(
                requested=request,
                backend="cpu",
                device=0,
                device_name="CPU",
                reason="No prebuilt audio.cpp archive is available for this platform.",
                fallback=True,
                asset_filename="",
            )
        chosen = candidates[0]
        device_index = 0
        device_name = {
            "cuda": hw.cuda_device_name or "NVIDIA CUDA GPU",
            "rocm": hw.rocm_device_name or "AMD ROCm GPU",
            "vulkan": hw.cuda_device_name or hw.rocm_device_name or "Vulkan GPU",
            "metal": "Apple Metal GPU",
            "cpu": "CPU",
        }.get(chosen.backend, "CPU")
        return BackendSelection(
            requested=request,
            backend=chosen.backend,
            device=device_index,
            device_name=device_name,
            reason=chosen.reason,
            fallback=bool(chosen.fallback or (request != "auto" and chosen.backend != request)),
            asset_filename=chosen.asset_filename,
        )

    def _ranked_candidates(
        self,
        *,
        hardware: HardwareReport,
        requested: str,
        catalog: native_runtime.ReleaseCatalog,
    ) -> List[native_runtime.BuildCandidate]:
        return native_runtime.rank_build_candidates(
            system=hardware.system,
            machine=hardware.machine,
            catalog=catalog,
            requested_backend=requested,
            cuda_available=hardware.cuda_available,
            cuda_driver_version=hardware.cuda_driver_version,
            cuda_compute_capability=hardware.cuda_compute_capability,
            vulkan_available=hardware.vulkan_available,
            rocm_available=hardware.rocm_available,
            rocm_runtime_available=hardware.rocm_runtime_available,
            apple_silicon=hardware.apple_silicon,
            avx512_supported=hardware.avx512_supported,
        )

    # -- phonemizer environment ---------------------------------------

    def _phonemizer_resolver(self):
        from abogen.application.engines.phonemizer_environment import (
            PhonemizerEnvironmentResolver,
        )

        return PhonemizerEnvironmentResolver(
            self._settings,
            binary_path=self.binary_path(),
        )

    def espeak_status(self, *, refresh: bool = False) -> EspeakStatus:
        """Resolve eSpeak NG using the cross-platform phonemizer resolver.

        Priority: manual override, static/bundled audio.cpp data, system
        install, then the espeakng-loader wheel fallback. Failures only gate
        engines whose phonemizer actually requires eSpeak NG.
        """
        setting_data = str(
            self._setting("espeak_data_path", "")
            or os.environ.get("ESPEAK_DATA_PATH", "")
            or ""
        ).strip()
        setting_lib = str(
            self._setting("espeak_library_path", "")
            or os.environ.get("ESPEAK_NG_LIBRARY_PATH", "")
            or ""
        ).strip()
        binary = str(self.binary_path() or "")
        key = (setting_data, setting_lib, binary, sys.platform, os.name)
        cached = self._espeak_cache
        if cached is not None and not refresh and cached[0] == key:
            return cached[1]
        resolution = self._phonemizer_resolver().resolve_espeak()
        reason = resolution.reason
        if not resolution.available and not reason:
            reason = (
                "eSpeak NG could not be resolved. Models that do not use eSpeak NG "
                "continue to work."
            )
        status = EspeakStatus(
            available=bool(resolution.available),
            library_path=resolution.library_path,
            data_path=resolution.data_path,
            mode=resolution.source,
            reason=reason,
            setup_instructions=resolution.setup_instructions
            or self._espeak_setup_instructions(),
            source=resolution.source,
        )
        self._espeak_cache = (key, status)
        return status

    @staticmethod
    def _espeak_setup_instructions() -> str:
        from abogen.application.engines.phonemizer_environment import (
            _espeak_setup_instructions,
        )

        return _espeak_setup_instructions()

    def _phonemizer_cache_key(self) -> Tuple[Any, ...]:
        return (
            str(self._setting("espeak_data_path", "") or os.environ.get("ESPEAK_DATA_PATH", "") or "").strip(),
            str(self._setting("espeak_library_path", "") or os.environ.get("ESPEAK_NG_LIBRARY_PATH", "") or "").strip(),
            str(self._setting("mecab_library_path", "") or os.environ.get("AUDIOCPP_MECAB_LIBRARY", "") or "").strip(),
            str(self._setting("unidic_data_path", "") or "").strip(),
            str(self.binary_path() or ""),
            sys.platform,
            os.name,
        )

    def mecab_status(self, *, refresh: bool = False):
        key = self._phonemizer_cache_key()
        cached = self._mecab_cache
        if cached is not None and not refresh and cached[0] == key:
            return cached[1]
        status = self._phonemizer_resolver().resolve_mecab()
        self._mecab_cache = (key, status)
        return status

    def unidic_status(self, *, refresh: bool = False):
        key = self._phonemizer_cache_key()
        cached = self._unidic_cache
        if cached is not None and not refresh and cached[0] == key:
            return cached[1]
        status = self._phonemizer_resolver().resolve_unidic()
        self._unidic_cache = (key, status)
        return status

    def _diagnostic_kokoro_model_path(self) -> Tuple[Optional[Path], str]:
        if self._active_spec is not None and self._active_spec.family == "kokoro_tts":
            if self._active_path:
                return Path(self._active_path), self._active_variant_id
        for variant_id in (
            "kokoro-82m-multilingual-q8_0",
            "kokoro-82m",
        ):
            spec = gguf_registry.get_model(variant_id)
            if spec is None:
                continue
            try:
                path = self.resolve_model_path(spec)
                if path.exists():
                    return path, variant_id
            except Exception:
                continue
        return None, ""

    def japanese_status(
        self,
        *,
        model_path: Optional[Path | str] = None,
        variant_id: str = "",
        refresh: bool = False,
    ) -> Dict[str, Any]:
        """Resolve the active Japanese Kokoro backend and diagnostics."""
        if model_path is None and not variant_id:
            model_path, variant_id = self._diagnostic_kokoro_model_path()
        binary = str(self.binary_path() or "")
        key = (str(model_path or ""), variant_id, binary, sys.platform, os.name)
        if not refresh and self._japanese_cache is not None and self._japanese_cache[0] == key:
            return dict(self._japanese_cache[1])
        status = self._phonemizer_resolver().resolve_japanese(
            model_path=model_path,
            variant_id=variant_id,
            external_unidic_supported=False,
        )
        payload = status.to_dict()
        if model_path is not None:
            payload["model_path"] = str(model_path)
        if variant_id:
            payload["variant_id"] = variant_id
        self._japanese_cache = (key, dict(payload))
        return payload

    def phonemizer_diagnostics(
        self,
        *,
        model_path: Optional[Path | str] = None,
        variant_id: str = "",
    ) -> Dict[str, Any]:
        espeak = self.espeak_status()
        japanese = self.japanese_status(model_path=model_path, variant_id=variant_id)
        return {
            "espeak": espeak.to_dict(),
            "japanese": japanese,
            "mecab": japanese.get("mecab") or {},
            "unidic": japanese.get("unidic") or {},
            "environment": self._server_env(),
        }

    def _runtime_env(self, binary: Optional[Path] = None) -> Dict[str, str]:
        target = binary or self.binary_path()
        if target is None:
            return {}
        try:
            library_dirs = native_runtime.runtime_library_dirs_for_binary(Path(target))
            if not library_dirs:
                return {}
            return native_runtime.runtime_library_env(
                library_dirs,
                base_env=os.environ,
            )
        except Exception:
            return {}

    def _phonemizer_env(self, *, refresh: bool = False) -> Dict[str, str]:
        key = self._phonemizer_cache_key()
        cached = self._phonemizer_env_cache
        if cached is not None and not refresh and cached[0] == key:
            return dict(cached[1])
        try:
            env = dict(self._phonemizer_resolver().environment())
        except Exception:
            env = {}
        self._phonemizer_env_cache = (key, env)
        return dict(env)

    def _server_env(self, binary: Optional[Path] = None) -> Dict[str, str]:
        env = self._phonemizer_env()
        env.update(self._runtime_env(binary))
        return env

    def _probe_env(self, binary: Optional[Path] = None) -> Dict[str, str]:
        env = dict(os.environ)
        env.update(self._server_env(binary))
        return env

    @staticmethod
    def _call_probe(func: Callable[..., Any], path: Path, env: Mapping[str, str]) -> Any:
        try:
            return func(path, env=env)
        except TypeError as exc:
            if "env" not in str(exc):
                raise
            return func(path)

    @staticmethod
    def engine_requires_espeak(engine_id: str) -> bool:
        target = str(engine_id or "").strip().lower()
        if not target:
            return False
        engine = get_engine(target)
        if engine is not None:
            return any(variant.requires_espeak for variant in engine.variants)
        if target in gguf_registry.ENGINE_IDS:
            return any(spec.requires_espeak for spec in gguf_registry.get_model_by_engine(target))
        return target in AUDIOCPP_ESPEAK_ENGINES or target in AUDIOCPP_ESPEAK_FAMILIES

    # -- binary version / families / status ----------------------------

    def binary_version(self, binary: Optional[Path] = None) -> str:
        target = binary or self.binary_path()
        if target is None:
            return ""
        try:
            probe = self._version_probe or native_runtime.query_binary_version
            return str(
                self._call_probe(probe, Path(target), self._probe_env(Path(target)))
                or ""
            ).strip()
        except Exception:
            return ""

    def supported_families(self, *, refresh: bool = False) -> Optional[set[str]]:
        """Probe model families compiled into the installed runtime.

        Prefer ``audiocpp_cli --list-loaders`` when the archive includes the
        CLI. Server-only official archives omit it, so fall back to the
        runtime's shipped ``model_specs`` folder, which mirrors the compiled
        family set. Never probe the server binary's error output.
        """
        binary = self.binary_path()
        if binary is None:
            return None
        cli = self.cli_binary_path()
        key = f"{cli or binary}:{binary}"
        if not refresh and self._probed_families is not None and self._probed_binary == key:
            return set(self._probed_families)
        families: set[str] = set()
        if cli is not None:
            try:
                probe = self._family_probe or native_runtime.probe_supported_families
                families = set(
                    self._call_probe(probe, Path(cli), self._probe_env(Path(cli))) or ()
                )
            except Exception:
                families = set()
        if not families:
            try:
                families = set(native_runtime.probe_runtime_spec_families(Path(binary)))
            except Exception:
                families = set()
        self._probed_families = families or None
        self._probed_binary = key
        return set(families) if families else None

    def family_supported(self, family: str, *, refresh: bool = False) -> Optional[bool]:
        """Return whether the installed runtime supports ``family``.

        ``None`` means the runtime is not installed or its family list could
        not be probed, so callers must not block on family support.
        """
        key = str(family or "").strip().lower()
        if not key:
            return None
        families = self.supported_families(refresh=refresh)
        if not families:
            return None
        return key in {item.strip().lower() for item in families}

    def is_managed_binary(self, binary: Optional[Path] = None) -> bool:
        """Return True when ``binary`` lives in Abogen's managed runtimes tree."""
        if self.custom_binary_path() is not None:
            return False
        target = binary or self.binary_path()
        if target is None:
            return False
        try:
            resolved = Path(target).expanduser().resolve(strict=False)
        except OSError:
            resolved = Path(target).expanduser()
        for root in self.runtimes_dirs():
            managed_base = (Path(root).expanduser() / "audio-cpp").resolve(strict=False)
            if is_path_within(resolved, managed_base):
                return True
        return False

    def _validate_installed_version(
        self,
        binary: Path,
        *,
        custom: bool,
        managed: bool,
    ) -> str:
        """Validate binary version and managed ``release_tag`` against the pin."""
        version_text = self.binary_version(binary)
        checked = ""
        if version_text:
            checked = native_runtime.require_pinned_version(
                version_text,
                source="audio.cpp",
                custom_path=custom,
            )
        if managed:
            meta = native_runtime.load_install_metadata(binary.parent)
            if meta is not None:
                meta_tag = str(meta.get("release_tag") or "").strip()
                if meta_tag and meta_tag != AUDIOCPP_RELEASE_TAG:
                    raise native_runtime.AudioCppVersionError(
                        f"Installed audio.cpp runtime ({meta_tag}) does not match "
                        f"pinned release {AUDIOCPP_RELEASE_TAG}. Update audio.cpp to "
                        f"{AUDIOCPP_RELEASE_TAG} from Models."
                    )
        return checked

    def verify_binary(self, binary: Optional[Path] = None) -> Dict[str, Any]:
        target = binary or self.binary_path()
        if target is None:
            return {"ok": False, "message": "audio.cpp is not installed."}
        if not target.is_file():
            return {"ok": False, "message": f"The audio.cpp binary is missing: {target}"}
        custom = self.custom_binary_path() is not None
        managed = self.is_managed_binary(target)
        version_text = self.binary_version(target)
        try:
            checked = self._validate_installed_version(
                target, custom=custom, managed=managed
            )
        except native_runtime.AudioCppVersionError as exc:
            return {"ok": False, "message": str(exc), "version": version_text}
        devices: List[Dict[str, Any]] = []
        try:
            devices = native_runtime.probe_audiocpp_devices(
                target,
                env=self._probe_env(Path(target)),
            )
        except Exception:
            devices = []
        if devices:
            backend, index, name = native_runtime.select_audiocpp_device(devices)
            message = (
                f"audio.cpp {checked or 'is ready'}. Using {backend.upper()} device "
                f"{index} ({name})."
            )
        else:
            message = f"audio.cpp {checked or 'is ready'}."
        families = self.supported_families()
        return {
            "ok": True,
            "message": message,
            "version": checked,
            "devices": devices,
            "families": sorted(families) if families else [],
        }

    def status(self, engine_id: str = "") -> RuntimeStatus:
        engine_key = str(engine_id or "").strip().lower()
        requires_espeak = self.engine_requires_espeak(engine_key)
        espeak = self.espeak_status() if requires_espeak else None
        espeak_available = True if espeak is None else espeak.available
        espeak_reason = "" if espeak is None else espeak.reason
        custom = self.custom_binary_path()
        binary = self.binary_path()
        backend = self._effective_backend()
        log_path = str(self.log_path(engine_key or "audio-cpp"))
        if custom is not None and binary is None:
            return RuntimeStatus(
                engine_id=engine_key,
                state=RUNTIME_STATE_BROKEN,
                installed=False,
                binary_path=str(custom),
                log_path=log_path,
                reason=(
                    f"No audiocpp_server executable was found at the custom path {custom}."
                    if custom.exists()
                    else f"The custom audio.cpp binary path was not found: {custom}. "
                    "Update audiocpp_binary_path in Settings or install audio.cpp from Models."
                ),
                backend=backend,
                espeak_required=requires_espeak,
                espeak_available=espeak_available,
                espeak_reason=espeak_reason,
                managed=False,
                update_required=False,
            )
        if self.is_installing():
            is_pinned = False
            if binary is not None:
                try:
                    self._validate_installed_version(
                        binary,
                        custom=(custom is not None),
                        managed=self.is_managed_binary(binary),
                    )
                    is_pinned = True
                except native_runtime.AudioCppVersionError:
                    is_pinned = False
            if binary is None or not is_pinned:
                return RuntimeStatus(
                    engine_id=engine_key,
                    state=RUNTIME_STATE_INSTALLING,
                    installed=False,
                    binary_path=str(binary) if binary is not None else "",
                    source_dir=str(binary.parent) if binary is not None else "",
                    version=self.binary_version(binary) if binary is not None else "",
                    log_path=log_path,
                    reason=f"Updating audio.cpp runtime to {AUDIOCPP_RELEASE_TAG}...",
                    backend=backend,
                    espeak_required=requires_espeak,
                    espeak_available=espeak_available,
                    espeak_reason=espeak_reason,
                    managed=(custom is None),
                    update_required=False,
                )
        if binary is None:
            return RuntimeStatus(
                engine_id=engine_key,
                state=RUNTIME_STATE_NOT_INSTALLED,
                installed=False,
                log_path=log_path,
                reason="audio.cpp is not installed. Install it from Models or set a custom binary path.",
                backend=backend,
                espeak_required=requires_espeak,
                espeak_available=espeak_available,
                espeak_reason=espeak_reason,
                managed=True,
                update_required=False,
            )
        is_custom = custom is not None
        managed = self.is_managed_binary(binary)
        version_text = self.binary_version(binary)
        try:
            checked = self._validate_installed_version(
                binary, custom=is_custom, managed=managed
            )
        except native_runtime.AudioCppVersionError as exc:
            return RuntimeStatus(
                engine_id=engine_key,
                state=RUNTIME_STATE_UPDATE_REQUIRED,
                installed=False,
                binary_path=str(binary),
                source_dir=str(binary.parent),
                version=version_text,
                log_path=log_path,
                reason=str(exc),
                backend=backend,
                espeak_required=requires_espeak,
                espeak_available=espeak_available,
                espeak_reason=espeak_reason,
                managed=managed,
                update_required=True,
            )
        self._last_error = ""
        return RuntimeStatus(
            engine_id=engine_key,
            state=RUNTIME_STATE_INSTALLED,
            installed=True,
            binary_path=str(binary),
            source_dir=str(binary.parent),
            version=checked,
            log_path=log_path,
            reason="",
            backend=backend,
            espeak_required=requires_espeak,
            espeak_available=espeak_available,
            espeak_reason=espeak_reason,
            managed=managed,
            update_required=False,
        )

    def installed_backend(self) -> str:
        """Return the backend recorded for the installed managed runtime."""
        binary = self.binary_path()
        if binary is None:
            return ""
        metadata = native_runtime.load_install_metadata(binary.parent)
        if not metadata:
            return ""
        backend = native_runtime.normalize_backend(str(metadata.get("backend") or ""))
        return backend if backend in {"cuda", "vulkan", "rocm", "metal", "cpu"} else ""

    def _effective_backend(self, requested_override: str = "") -> str:
        requested = native_runtime.normalize_backend(
            requested_override or self._forced_backend or self.requested_backend()
        )
        if requested == "cpu":
            return "cpu"
        installed = self.installed_backend()
        if requested in {"cuda", "vulkan", "rocm", "metal"} and installed:
            # Explicit GPU choice matches installed backend when compatible;
            # otherwise fall back to installed so we don't pass an unsupported flag.
            return installed if requested != installed else requested
        return installed or self.select_backend().backend

    def compatibility(self, engine_id: str, *, refresh: bool = False) -> CompatibilityReport:
        engine = get_engine(engine_id)
        if engine is None:
            return CompatibilityReport(
                engine_id=engine_id,
                compatible=False,
                reasons=["Unknown engine."],
            )
        hardware = self.hardware(refresh=refresh)
        reasons: List[str] = []
        warnings: List[str] = []
        slug = native_runtime.current_platform_slug()
        custom = self.custom_binary_path()
        if slug is None and custom is None:
            reasons.append(
                "The audio.cpp runtime has no prebuilt release for this computer "
                f"({hardware.system}/{hardware.machine})."
            )
        requires_espeak = self.engine_requires_espeak(engine.id)
        espeak = self.espeak_status(refresh=refresh)
        if requires_espeak and not espeak.available:
            reasons.append(
                f"{engine.name} requires espeak-ng. {espeak.reason} "
                f"{espeak.setup_instructions}"
            )
        min_vram = min((v.min_vram_gb for v in engine.variants if v.min_vram_gb), default=0.0)
        min_ram = min((v.min_ram_gb for v in engine.variants if v.min_ram_gb), default=0.0)
        if min_ram and hardware.ram_gb and hardware.ram_gb + 0.05 < min_ram:
            warnings.append(
                f"{min_ram:.0f} GB system memory is recommended; this computer reports {hardware.ram_gb:.0f} GB."
            )
        selection = self.select_backend(hardware)
        if selection.reason and selection.backend != selection.requested:
            warnings.append(selection.reason)
        elif hardware.cuda_available and selection.backend != "cuda" and selection.reason:
            warnings.append(selection.reason)
        elif hardware.cuda_available and selection.backend != "cuda":
            warnings.append(
                "The NVIDIA CUDA backend is not available for this GPU/driver; "
                "Abogen uses another available backend."
            )
        binary = self.binary_path()
        managed = self.is_managed_binary(binary) if binary is not None else False
        version_mismatched = False
        if binary is not None and binary.is_file():
            try:
                self._validate_installed_version(
                    binary, custom=(custom is not None), managed=managed
                )
            except native_runtime.AudioCppVersionError as exc:
                version_mismatched = True
                if custom is not None or not managed:
                    reasons.append(str(exc))
                else:
                    warnings.append(
                        f"audio.cpp will update to {AUDIOCPP_RELEASE_TAG} before running this engine."
                    )
        if not (version_mismatched and managed):
            families = self.supported_families()
            engine_families = {
                str(variant.family or "").strip().lower()
                for variant in engine.variants
                if str(variant.family or "").strip()
            }
            if (
                families
                and engine_families
                and engine_families.isdisjoint(
                    {item.strip().lower() for item in families}
                )
            ):
                names = ", ".join(sorted(engine_families))
                reasons.append(
                    f"{engine.name} needs the audio.cpp model family "
                    f"'{names}', which the installed audio.cpp runtime does "
                    "not support. Update or repair the audio.cpp runtime from "
                    "Models to use this engine."
                )
        return CompatibilityReport(
            engine_id=engine.id,
            compatible=not reasons,
            reasons=reasons,
            warnings=warnings,
            hardware=hardware.to_dict(),
            required_espeak=requires_espeak,
            espeak_available=espeak.available,
        )

    # -- install/remove binary -----------------------------------------

    def install(
        self,
        engine_id: str = "",
        *,
        backend: Optional[str] = None,
        progress: Optional[Callable[[float, str], None]] = None,
        cancel_event: Any = None,
        target_folder: Optional[Path] = None,
        log_handle: Any = None,
    ) -> Path:
        """Download and publish the best ranked audio.cpp binary."""
        key = str(engine_id or "audio-cpp")
        install_event = threading.Event()
        with self._lock:
            if self._installing:
                raise RuntimeError("An audio.cpp runtime install is already running.")
            self._installing.add(key)
            self._install_event = install_event
            self._install_error = None
            if cancel_event is not None:
                self._cancel_events[key] = cancel_event
        opened_log: Any = None
        install_exc: Optional[BaseException] = None
        try:
            custom = self.custom_binary_path()
            if custom is not None:
                server = self._custom_server_binary(custom)
                if server is None:
                    raise RuntimeError(
                        f"No audiocpp_server executable was found at the custom path {custom}."
                    )
                return server
            target_root = Path(target_folder).expanduser() if target_folder else self.runtimes_dir
            temp_root = target_root / "tmp"
            if log_handle is None:
                try:
                    path = self.log_path(key)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    opened_log = open(path, "a", encoding="utf-8")
                    log_handle = opened_log
                except OSError:
                    log_handle = None

            raw_request = (
                backend if backend is not None else self.requested_backend()
            )
            request = native_runtime.normalize_backend(str(raw_request or "auto"))
            if request not in {"auto", "cuda", "vulkan", "rocm", "metal", "cpu"}:
                request = "auto"
            hardware = self.hardware()
            cache_path = (
                target_root / "audio-cpp" / native_runtime.RUNTIME_CACHE_FILENAME
            )
            try:
                catalog = native_runtime.fetch_release_catalog(
                    cache_path=cache_path,
                    refresh=True,
                )
            except Exception as exc:
                raise RuntimeError(
                    "Could not read the audio.cpp release catalogue from GitHub. "
                    f"Check the network connection and retry. Details: {exc}"
                ) from exc
            candidates = self._ranked_candidates(
                hardware=hardware,
                requested=request,
                catalog=catalog,
            )
            if not candidates:
                raise RuntimeError(
                    "No prebuilt audio.cpp archive is available for this computer and "
                    f"requested backend '{request}'. "
                    + native_runtime.supported_platform_description(
                        hardware.system, hardware.machine
                    )
                )
            hardware_signature = native_runtime.compute_hardware_signature(
                {
                    "system": hardware.system,
                    "machine": hardware.machine,
                    "avx512_supported": hardware.avx512_supported,
                    "cuda_available": hardware.cuda_available,
                    "cuda_driver_version": hardware.cuda_driver_version,
                    "cuda_compute_capability": hardware.cuda_compute_capability,
                    "vulkan_available": hardware.vulkan_available,
                    "rocm_available": hardware.rocm_available,
                    "rocm_runtime_available": hardware.rocm_runtime_available,
                    "apple_silicon": hardware.apple_silicon,
                }
            )
            slug = native_runtime.platform_slug_for(hardware.system, hardware.machine) or ""
            search_roots = list(dict.fromkeys([target_root, *self.runtimes_dirs()]))
            last_error: Optional[BaseException] = None
            attempted: List[str] = []
            binary: Optional[Path] = None
            for candidate in candidates:
                if cancel_event is not None and cancel_event.is_set():
                    raise native_runtime.AudioCppInstallCancelled(
                        "Native runtime install cancelled."
                    )
                attempted.append(candidate.asset_filename)
                needs_cudart = False
                if candidate.backend == "cuda" and candidate.cuda_version:
                    needs_cudart = bool(
                        native_runtime.missing_cuda_runtime_libraries(
                            candidate.cuda_version,
                            platform_slug=candidate.platform_slug,
                        )
                    )
                try:
                    if log_handle is not None:
                        try:
                            log_handle.write(
                                f"Selected {candidate.backend} candidate "
                                f"{candidate.asset_filename}\n"
                            )
                            log_handle.flush()
                        except Exception:
                            pass
                    reuse_cuda_dir = (
                        native_runtime.find_reusable_cudart_dir(
                            search_roots,
                            platform_slug=candidate.platform_slug or slug,
                            cuda_version=candidate.cuda_version,
                        )
                        if candidate.backend == "cuda" and candidate.cuda_version
                        else None
                    )
                    binary = native_runtime.install_audiocpp_runtime(
                        target_root,
                        temp_root=temp_root,
                        platform_slug=slug or None,
                        catalog=catalog,
                        candidate=candidate,
                        needs_cudart=needs_cudart,
                        reuse_cudart_dir=reuse_cuda_dir,
                        hardware_signature=hardware_signature,
                        progress=progress,
                        cancel_event=cancel_event,
                        log_handle=log_handle,
                    )
                    break
                except native_runtime.AudioCppInstallCancelled as exc:
                    raise RuntimeInstallCancelled(str(exc)) from exc
                except native_runtime.AudioCppVersionError:
                    raise
                except Exception as exc:
                    last_error = exc
                    _log.warning(
                        "audio.cpp %s candidate %s failed: %s",
                        candidate.backend,
                        candidate.asset_filename,
                        exc,
                    )
                    if log_handle is not None:
                        try:
                            log_handle.write(
                                f"Candidate {candidate.asset_filename} failed: {exc}\n"
                            )
                            log_handle.flush()
                        except Exception:
                            pass
                    if cancel_event is not None and cancel_event.is_set():
                        raise RuntimeInstallCancelled(
                            "Native runtime install cancelled."
                        ) from exc
                    continue
            if binary is None:
                message = "Could not install the audio.cpp runtime."
                if attempted:
                    message += f" Tried: {', '.join(attempted)}."
                if last_error is not None:
                    message += f" Last error: {last_error}"
                raise RuntimeError(message) from last_error
            version_text = self.binary_version(binary)
            if version_text:
                native_runtime.require_pinned_version(
                    version_text, source="audio.cpp", custom_path=False
                )
            self._reset_client()
            try:
                native_runtime.prune_superseded_runtime_versions(
                    search_roots,
                    keep_version_dir=native_runtime.AUDIOCPP_VERSION_DIR,
                )
            except Exception as exc:
                _log.warning("Could not prune superseded audio.cpp versions: %s", exc)
            self.invalidate_caches()
            try:
                get_cache_temp_service().sweep_after_operation("runtime_install", target_root)
            except Exception:
                pass
            try:
                self.sync_model_specs()
            except Exception as exc:
                _log.warning("Could not sync audio.cpp model specs after install: %s", exc)
            return binary
        except BaseException as exc:
            install_exc = exc
            raise
        finally:
            if opened_log is not None:
                try:
                    opened_log.close()
                except Exception:
                    pass
            with self._lock:
                self._install_error = install_exc
                self._installing.discard(key)
                self._cancel_events.pop(key, None)
            install_event.set()

    def remove(self, engine_id: str = "audio-cpp") -> bool:
        """Remove managed audio.cpp binaries."""
        with self._lock:
            if self._installing:
                raise RuntimeError("Cannot remove the audio.cpp runtime while an install is in progress.")
        removed = False
        self._reset_client()
        cache_svc = get_cache_temp_service()
        for root in self.runtimes_dirs():
            base = root / "audio-cpp"
            if base.is_dir():
                shutil.rmtree(base, ignore_errors=True)
                removed = True
            cache_svc.sweep_after_operation("runtime_remove", root)
        self.invalidate_caches()
        return removed

    def repair(self, engine_id: str = "audio-cpp", **kwargs: Any) -> Path:
        """Atomically reinstall the pinned runtime without deleting the live one first."""
        return self.install(engine_id, **kwargs)

    def needs_managed_update(self) -> bool:
        """Return True only when an existing managed runtime differs from the pin.

        Fresh installations with no runtime on disk return False so Abogen never
        starts unsolicited downloads on first run.
        """
        if self.custom_binary_path() is not None:
            return False
        has_managed_binary = any(
            native_runtime.find_installed_audiocpp_binary(root) is not None
            for root in self.runtimes_dirs()
        )
        if not has_managed_binary:
            return False
        return self.status().state == RUNTIME_STATE_UPDATE_REQUIRED

    def wait_for_install(
        self,
        *,
        cancel_event: Any = None,
        timeout: Optional[float] = None,
    ) -> None:
        """Block until the active shared runtime install completes."""
        with self._lock:
            event = self._install_event
        if event is None or event.is_set():
            return
        deadline = (time.monotonic() + timeout) if timeout is not None else None
        while not event.wait(0.1):
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeInstallCancelled("Native runtime install cancelled.")
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("Timed out waiting for audio.cpp runtime update.")
        with self._lock:
            err = self._install_error
        if err is not None:
            raise err

    def ensure_pinned_runtime(
        self,
        *,
        cancel_event: Any = None,
        auto_update: bool = True,
    ) -> Optional[Path]:
        """Ensure any installed managed runtime matches the pinned release tag."""
        if self.is_installing():
            self.wait_for_install(cancel_event=cancel_event)
        st = self.status()
        if st.installed and st.binary_path:
            return Path(st.binary_path)
        if st.state == RUNTIME_STATE_UPDATE_REQUIRED and st.managed and auto_update:
            from abogen.offline_mode import is_offline_mode

            if is_offline_mode():
                raise native_runtime.AudioCppVersionError(
                    f"Abogen requires audio.cpp {AUDIOCPP_RELEASE_TAG}, but Strict "
                    "Offline Mode paused automatic updates. Disable Strict Offline "
                    "Mode once to update audio.cpp."
                )
            return self.install("audio-cpp", cancel_event=cancel_event)
        if st.state == RUNTIME_STATE_UPDATE_REQUIRED:
            raise native_runtime.AudioCppVersionError(st.reason)
        return self.binary_path()

    def cancel(self, engine_id: str = "") -> bool:
        with self._lock:
            key = engine_id or "audio-cpp"
            event = self._cancel_events.get(key)
            if event is None and key == "audio-cpp" and self._cancel_events:
                event = next(iter(self._cancel_events.values()))
            if event is not None:
                event.set()
                return True
        return False

    def is_installing(self, engine_id: str = "") -> bool:
        with self._lock:
            if engine_id:
                return engine_id in self._installing
            return bool(self._installing)

    # -- sidecar client / model management -----------------------------

    def _client_settings_key(self) -> Tuple[Any, ...]:
        binary = self.binary_path()
        backend = self._effective_backend()
        idle = self._setting("model_idle_unload_minutes", 10)
        return (
            str(binary) if binary else "",
            backend,
            str(self.models_dir),
            int(idle or 0) if isinstance(idle, (int, float)) else 10,
            tuple(sorted(self._server_env(binary).items())),
        )

    def _make_server_client(self) -> AudioCppServerClient:
        binary = self.binary_path()
        if binary is None:
            raise ModelLoadError(
                "audio.cpp is not installed. Install it from Models or set a custom "
                "binary path in Settings.",
                engine_id="audiocpp",
                fix_action={"type": "install_runtime", "engine_id": "audiocpp"},
            )
        selection = self.select_backend()
        backend = self._effective_backend()
        idle_minutes_raw = self._setting("model_idle_unload_minutes", 10)
        try:
            idle_minutes = max(0.0, float(idle_minutes_raw))
        except (TypeError, ValueError):
            idle_minutes = 10.0
        kwargs: Dict[str, Any] = {
            "server_binary": binary,
            "models_dir": self.models_dir,
            "backend": backend,
            "device": selection.device,
            "idle_unload_minutes": idle_minutes,
            "idle_unload_ms": int(idle_minutes * 60000),
            "env": self._server_env(binary),
            "popen_factory": self._popen_factory,
            "http_client_factory": self._http_client_factory,
            "clock": self._clock,
            "sleep": self._sleep,
        }
        if self._server_factory is not None:
            try:
                return self._server_factory(**kwargs)
            except TypeError:
                try:
                    kwargs.pop("env", None)
                    return self._server_factory(**kwargs)
                except TypeError:
                    return self._server_factory()
        return AudioCppServerClient(**kwargs)

    def server_client(self) -> AudioCppServerClient:
        """Return (creating if needed) the process-wide sidecar client."""
        with self._lock:
            key = self._client_settings_key()
            if self._client is not None and self._client_key == key:
                return self._client
            if self._client is not None:
                try:
                    self._client.stop(force=True)
                except Exception:
                    pass
            client = self._make_server_client()
            self._client = client
            self._client_key = key
            return client

    def _reset_client(self) -> None:
        with self._lock:
            client = self._client
            self._client = None
            self._client_key = ()
            self._active_model_id = ""
            self._active_variant_id = ""
            self._active_spec = None
            self._active_path = ""
            self._active_mode = "offline"
            self._active_session_options = {}
            self._active_load_options = {}
        if client is not None:
            try:
                client.stop(force=True)
            except Exception:
                pass

    def close(self) -> None:
        self._reset_client()

    def set_idle_unload_minutes(self, minutes: float) -> None:
        with self._lock:
            if self._client is not None:
                try:
                    self._client.idle_unload_minutes = max(0.0, float(minutes))
                    self._client.idle_unload_ms = int(max(0.0, float(minutes)) * 60000)
                except Exception:
                    pass

    def ensure_server(self) -> AudioCppServerClient:
        if self.is_installing():
            self.wait_for_install()
        client = self.server_client()
        client.start()
        return client

    def refresh_model_specs(self) -> int:
        """Sync installed audio.cpp specs, then merge live server specs.

        The provider keeps bundled/synced/env specs as a fallback and updates
        its in-memory snapshot from ``GET /v1/models?include_spec=true``.
        Returns the number of merged model entries.
        """
        from abogen.application.engines.audiocpp_registry import (
            get_audiocpp_engine_registry,
        )
        from abogen.application.engines.audiocpp_specs import (
            get_audiocpp_spec_provider,
        )
        from abogen.application.engines.model_schema_service import (
            get_model_schema_service,
        )

        try:
            schema_service = get_model_schema_service()
            schema_service.sync_from_audio_cpp(self.binary_path())
            summary = schema_service.refresh_from_runtime(client=self._client)
            updated = int(summary.get("updated") or 0)
        except Exception:
            try:
                updated = get_audiocpp_spec_provider().refresh_from_server(
                    self.server_client()
                )
            except Exception:
                return 0
        if updated:
            get_audiocpp_engine_registry().invalidate()
        return updated

    def sync_model_specs(self) -> Dict[str, Any]:
        from abogen.application.engines.model_schema_service import (
            get_model_schema_service,
        )

        result = get_model_schema_service().sync_from_audio_cpp(self.binary_path())
        if result.get("ok"):
            from abogen.application.engines.audiocpp_registry import (
                get_audiocpp_engine_registry,
            )

            get_audiocpp_engine_registry().invalidate()
        return result

    def active_spec(self) -> Optional[gguf_registry.GgufModelSpec]:
        return self._active_spec

    def active_variant_id(self) -> str:
        return self._active_variant_id

    def _resolve_spec(
        self,
        *,
        variant_id: str = "",
        engine_id: str = "",
        capability: str = "",
    ) -> Tuple[gguf_registry.GgufModelSpec, Optional[VariantManifest]]:
        spec: Optional[gguf_registry.GgufModelSpec] = None
        if variant_id:
            spec = gguf_registry.get_model(variant_id)
            if spec is None:
                pair = get_variant(variant_id)
                if pair is not None:
                    spec = gguf_registry.get_model(pair[1].id)
        if spec is None and engine_id:
            engine = get_engine(engine_id)
            if engine is not None:
                if capability:
                    candidates = [
                        v
                        for v in engine.variants
                        if capability in v.capabilities
                    ]
                    chosen = next((v for v in candidates if v.is_default), candidates[0] if candidates else None)
                else:
                    chosen = next((v for v in engine.variants if v.is_default), engine.variants[0] if engine.variants else None)
                if chosen is not None:
                    spec = gguf_registry.get_model(chosen.id)
            if spec is None:
                specs = gguf_registry.get_model_by_engine(engine_id)
                if capability:
                    specs = tuple(
                        item
                        for item in specs
                        if capability in item.capabilities
                    )
                spec = next((item for item in specs if item.is_default), specs[0] if specs else None)
        if spec is None and engine_id.lower() == "qwen3_forced_aligner":
            spec = gguf_registry.aligner_model()
        if spec is None:
            raise ModelNotFoundError(
                f"Unknown audio.cpp model: {variant_id or engine_id or '(empty)'}"
            )
        if capability and capability not in spec.capabilities:
            engine = get_engine(spec.engine_id)
            name = engine.name if engine is not None else spec.engine_id
            raise InvalidInputError(
                f"{name} {spec.name} does not support {capability.replace('_', ' ')}. "
                "Choose a variant with that capability."
            )
        pair = get_variant(spec.id)
        variant = pair[1] if pair is not None else None
        return spec, variant

    def resolve_model_path(
        self,
        spec: gguf_registry.GgufModelSpec,
        *,
        explicit_path: Optional[Path | str] = None,
    ) -> Path:
        """Resolve the local GGUF file or model directory for ``spec``."""
        preferred = [Path(spec.filename).name]

        def _entry_path(root: Path) -> Path:
            primary = _find_gguf_file(root, preferred)
            if bool(getattr(spec, "load_directory", False)):
                return primary.parent
            return primary

        if explicit_path is not None and str(explicit_path).strip():
            resolved = Path(str(explicit_path)).expanduser()
            return _entry_path(resolved)
        # Check the registry store record first (the verified install path).
        try:
            from abogen.application.engines.model_store import get_model_store

            store = get_model_store()
            record = store.get_record(spec.id)
            if record is not None:
                state = store.state_for_record(record)
                if state.installed and Path(record.installed_path).exists():
                    return _entry_path(Path(record.installed_path))
        except Exception:
            pass
        # Direct models directory lookup: <models_dir>/<engine>/<variant or group>.
        candidates = [
            self.models_dir / spec.engine_id / spec.id,
            self.models_dir / spec.engine_id / spec.model_group,
            self.models_dir / spec.model_group,
            self.models_dir / spec.id,
        ]
        for candidate in candidates:
            if candidate.exists():
                try:
                    return _entry_path(candidate)
                except ModelNotFoundError:
                    continue
        # Scan the configured models dir for the exact GGUF filename (with negative mtime cache).
        try:
            if self.models_dir.is_dir():
                try:
                    dir_mtime: Optional[int] = self.models_dir.stat().st_mtime_ns
                except OSError:
                    dir_mtime = None
                miss_key = (str(self.models_dir), preferred[0], dir_mtime)
                if miss_key not in self._miss_cache:
                    matches = [
                        item
                        for item in self.models_dir.rglob(preferred[0])
                        if item.is_file()
                    ]
                    if matches:
                        found = sorted(matches, key=lambda p: (len(p.parts), str(p)))[0]
                        return found.parent if bool(getattr(spec, "load_directory", False)) else found
                    if len(self._miss_cache) > 128:
                        self._miss_cache.clear()
                    self._miss_cache[miss_key] = True
        except OSError:
            pass
        raise ModelNotFoundError(
            f"{spec.name} weights are not installed ({spec.filename}). "
            "Install this model from Models before using it.",
            engine_id=spec.engine_id,
        )

    def _validate_family_supported(self, spec: gguf_registry.GgufModelSpec) -> None:
        families = self.supported_families()
        family = str(spec.family or "").strip().lower()
        if (
            families
            and family
            and family not in {item.strip().lower() for item in families}
        ):
            raise AudioCppUnsupportedModelError(
                f"The installed audio.cpp runtime does not support the "
                f"'{spec.family}' model family required by {spec.name}. "
                "Update or repair the audio.cpp runtime from Models, or choose "
                "a supported model.",
                code="unsupported_family",
            )

    def _spec_session_option_names(self, family: str) -> set[str]:
        try:
            from abogen.application.engines.audiocpp_specs import (
                get_audiocpp_spec_provider,
            )

            model_spec = get_audiocpp_spec_provider().get_spec(family)
            if model_spec is not None:
                return {
                    str(option.get("name") or "").strip()
                    for option in model_spec.session_options
                    if str(option.get("name") or "").strip()
                }
        except Exception:
            pass
        return set()

    def _spec_config_session_option_names(self, family: str) -> set[str]:
        """Return session option names that Abogen lets model settings edit."""
        try:
            from abogen.application.engines.audiocpp_specs import (
                get_audiocpp_spec_provider,
            )
            from abogen.domain.model_config_schema import is_config_option

            model_spec = get_audiocpp_spec_provider().get_spec(family)
            if model_spec is not None:
                return {
                    str(option.get("name") or option.get("key") or "").strip()
                    for option in model_spec.session_options
                    if is_config_option(option, scope="session")
                    and str(option.get("name") or option.get("key") or "").strip()
                }
        except Exception:
            pass
        return set()

    def _saved_model_config(self, spec: gguf_registry.GgufModelSpec) -> Dict[str, Any]:
        try:
            from abogen.domain.model_config_schema import model_config_for

            return model_config_for(
                self._settings().get("model_configs"),
                variant_id=spec.id,
                engine_id=spec.engine_id,
                family=spec.family,
            )
        except Exception:
            return {"request_options": {}, "session_options": {}}

    @staticmethod
    def _is_valid_espeak_data_path(data_path: str) -> bool:
        if not data_path:
            return False
        candidate = Path(data_path)
        if candidate.is_file():
            return True
        if not candidate.is_dir():
            return False
        # audio.cpp rejects a data directory not named "espeak-ng-data".
        return candidate.name == "espeak-ng-data" and (candidate / "phontab").is_file()

    def _model_exceeds_free_vram(self, model_path: Optional[Path]) -> bool:
        if model_path is None or not model_path.is_file():
            return False
        if self._effective_backend() == "cpu":
            return False
        try:
            model_gb = model_path.stat().st_size / float(1024**3)
        except OSError:
            return False
        try:
            from abogen.application.engines.residency import memory_probe

            snap = memory_probe()
            if snap.gpu_available and snap.gpu_free_bytes > 0:
                free_gb = snap.gpu_free_bytes / float(1024**3)
                return model_gb + 1.0 > free_gb
        except Exception:
            pass
        return False

    def _build_session_options(
        self,
        spec: gguf_registry.GgufModelSpec,
        *,
        extra: Optional[Mapping[str, Any]] = None,
        model_path: Optional[Path] = None,
        low_memory: bool = False,
    ) -> Dict[str, Any]:
        family_spec = None
        try:
            from abogen.application.engines.audiocpp_specs import (
                get_audiocpp_spec_provider,
            )

            family_spec = get_audiocpp_spec_provider().get_spec(spec.family)
        except Exception:
            family_spec = None
        rule = family_rule_for(spec.family, family_spec)
        options: Dict[str, Any] = dict(rule.default_session_options)
        options.update(dict(spec.session_options))
        declared_session = self._spec_session_option_names(spec.family)
        allowed_saved_session = self._spec_config_session_option_names(spec.family)
        saved = self._saved_model_config(spec).get("session_options")
        if isinstance(saved, Mapping):
            for key, value in saved.items():
                if value is None:
                    continue
                clean_key = str(key)
                if clean_key not in allowed_saved_session:
                    continue
                options[clean_key] = value
        if rule.low_memory_session_options and (
            low_memory or self._model_exceeds_free_vram(model_path)
        ):
            options.update(rule.low_memory_session_options)
        if spec.requires_espeak or rule.espeak_mode != "none":
            espeak = self.espeak_status()
            if spec.requires_espeak and not espeak.available:
                raise ModelLoadError(
                    f"{spec.name} requires espeak-ng. {espeak.reason} "
                    f"{espeak.setup_instructions}",
                    engine_id=spec.engine_id,
                    fix_action={"type": "install_espeak", "engine_id": spec.engine_id},
                )
            if espeak.available and rule.espeak_mode == "session":
                self._inject_espeak_options(options, spec.family, espeak, declared_session)
        elif declared_session:
            espeak = self.espeak_status()
            if espeak.available:
                self._inject_espeak_options(options, spec.family, espeak, declared_session)
        if extra:
            options.update({str(k): v for k, v in dict(extra).items()})
        return options

    def _inject_espeak_options(
        self,
        options: Dict[str, Any],
        family: str,
        espeak: EspeakStatus,
        declared_session: set[str],
    ) -> None:
        if (
            espeak.data_path
            and "espeak_data_path" in declared_session
            and self._is_valid_espeak_data_path(espeak.data_path)
        ):
            options[f"{family}.espeak_data_path"] = espeak.data_path
        if espeak.library_path and "espeak_library_path" in declared_session:
            options[f"{family}.espeak_library_path"] = espeak.library_path

    def prepare_model(
        self,
        *,
        variant_id: str = "",
        engine_id: str = "",
        capability: str = "",
        path: Optional[Path | str] = None,
        session_options: Optional[Mapping[str, Any]] = None,
        load_options: Optional[Mapping[str, Any]] = None,
        cancel_event: Any = None,
        mode: str = "offline",
        device: str = "",
        low_memory: bool = False,
    ) -> Tuple[AudioCppServerClient, str, Path, gguf_registry.GgufModelSpec]:
        """Ensure the selected model is loaded on the shared sidecar."""
        with self._model_lock:
            return self._prepare_model_locked(
                variant_id=variant_id,
                engine_id=engine_id,
                capability=capability,
                path=path,
                session_options=session_options,
                load_options=load_options,
                cancel_event=cancel_event,
                mode=mode,
                device=device,
                low_memory=low_memory,
            )

    def _prepare_model_locked(
        self,
        *,
        variant_id: str = "",
        engine_id: str = "",
        capability: str = "",
        path: Optional[Path | str] = None,
        session_options: Optional[Mapping[str, Any]] = None,
        load_options: Optional[Mapping[str, Any]] = None,
        cancel_event: Any = None,
        mode: str = "offline",
        device: str = "",
        low_memory: bool = False,
    ) -> Tuple[AudioCppServerClient, str, Path, gguf_registry.GgufModelSpec]:
        spec, _variant = self._resolve_spec(
            variant_id=variant_id,
            engine_id=engine_id,
            capability=capability,
        )
        if self.is_installing() or self.binary_path() is not None:
            self.ensure_pinned_runtime(cancel_event=cancel_event)
        self._validate_family_supported(spec)
        model_path = self.resolve_model_path(spec, explicit_path=path)
        # Honor an explicit per-request device override (e.g. "cpu") and
        # CPU-only model families (such as chotu_tts).
        normalized_device = str(device or "").strip().lower()
        target_forced = "cpu" if (normalized_device == "cpu" or spec.cpu_only) else ""
        if target_forced != self._forced_backend:
            self._forced_backend = target_forced
        # Strict single-model invariant: always unload any different active
        # model (including TTS <-> aligner) before loading the next one so two
        # models never overlap in VRAM.
        if self._active_variant_id and self._active_variant_id != spec.id:
            try:
                self.unload_active_model()
            except AudioCppServerError:
                pass
        client = self.ensure_server()
        options = self._build_session_options(
            spec,
            extra=session_options,
            model_path=model_path,
            low_memory=low_memory,
        )
        load_opts = dict(spec.load_options)
        if load_options:
            load_opts.update({str(k): v for k, v in dict(load_options).items()})
        requested_mode = mode or "offline"
        same_target = (
            self._active_variant_id == spec.id
            and self._active_path == str(model_path)
            and self._active_mode == requested_mode
            and getattr(client, "active_model_id", "") == self._sanitize(spec.id)
            and bool(getattr(client, "is_running", True))
        )
        if (
            same_target
            and self._active_session_options == options
            and self._active_load_options == load_opts
        ):
            self._active_spec = spec
            client.touch_activity()
            return client, self._sanitize(spec.id), model_path, spec
        if same_target:
            # Session options changed while the same model id stayed active:
            # unload first so audio.cpp rebuilds the session with the new plan.
            try:
                client.unload_all_models()
            except Exception:
                pass
        try:
            client.load_model(
                spec.id,
                model_path,
                spec.family,
                task=spec.task or "tts",
                mode=requested_mode,
                load_options=load_opts,
                session_options=options,
                cancel_event=cancel_event,
            )
        except Exception:
            # Loading a new model unloads the previous active model before it
            # registers the new one, so stale manager state must not survive a
            # failed load (including a failed aligner load).
            self._active_model_id = ""
            self._active_variant_id = ""
            self._active_spec = None
            self._active_path = ""
            self._active_mode = "offline"
            self._active_session_options = {}
            self._active_load_options = {}
            raise
        self._active_model_id = self._sanitize(spec.id)
        self._active_variant_id = spec.id
        self._active_spec = spec
        self._active_path = str(model_path)
        self._active_mode = requested_mode
        self._active_session_options = dict(options)
        self._active_load_options = dict(load_opts)
        return client, self._active_model_id, model_path, spec

    @staticmethod
    def _sanitize(model_id: str) -> str:
        return sanitize_model_id(model_id)

    def unload_active_model(self) -> Dict[str, Any]:
        with self._model_lock:
            client = self._client
            if client is None:
                self._active_model_id = ""
                self._active_variant_id = ""
                self._active_spec = None
                self._active_path = ""
                self._active_mode = "offline"
                self._active_session_options = {}
                self._active_load_options = {}
                return {"unloaded": []}
            model_id = self._active_model_id or client.active_model_id
            try:
                if model_id:
                    result = client.unload_models([model_id])
                else:
                    result = client.unload_all_models()
            finally:
                self._active_model_id = ""
                self._active_variant_id = ""
                self._active_spec = None
                self._active_path = ""
                self._active_mode = "offline"
                self._active_session_options = {}
                self._active_load_options = {}
            return result

    def reload_active_model(self, variant_id: str = "") -> Dict[str, Any]:
        """Reload the active model session with current saved config.

        Called after session options change so audio.cpp rebuilds its session
        immediately. Returns a small status dict for API responses.
        """
        active_variant = self._active_variant_id
        if not active_variant:
            return {"reloaded": False, "variant_id": variant_id, "reason": "no active model"}
        target = str(variant_id or "").strip()
        if target and target != active_variant:
            model = gguf_registry.get_model(target)
            if model is None or model.id != active_variant:
                return {
                    "reloaded": False,
                    "variant_id": active_variant,
                    "reason": "requested model is not active",
                }
        path = self._active_path
        mode = self._active_mode or "offline"
        try:
            self.unload_active_model()
        except Exception:
            pass
        try:
            _client, model_id, _resolved, spec = self.prepare_model(
                variant_id=active_variant,
                path=path or None,
                mode=mode,
            )
            return {
                "reloaded": True,
                "variant_id": spec.id,
                "model_id": model_id,
                "session_options": dict(self._active_session_options),
                "reason": "",
            }
        except Exception as exc:
            return {
                "reloaded": False,
                "variant_id": active_variant,
                "reason": str(exc),
            }

    def unload_model(self, variant_id: str = "") -> Dict[str, Any]:
        if not variant_id or self._active_variant_id in {variant_id, ""}:
            return self.unload_active_model()
        client = self._client
        if client is None:
            return {"unloaded": []}
        return client.unload_models([self._sanitize(variant_id)])

    def free_vram(self) -> Dict[str, Any]:
        return self.unload_active_model()

    def low_vram_mode(self, vram_gb: Optional[float] = None) -> bool:
        if vram_gb is None:
            hw = self.hardware()
            vram_gb = hw.cuda_vram_gb if hw.cuda_available and not hw.rocm_available else 0.0
        return bool(vram_gb and vram_gb <= 8.0)

    def should_sequence_alignment(self) -> bool:
        if not bool(self._setting("audiocpp_sequential_alignment", True)):
            return False
        if self._active_spec is not None and (self._active_spec.vram_gb_estimate or 0) >= 6.0:
            return True
        return self.low_vram_mode()

    def probe(self, engine_id: str = "") -> Dict[str, Any]:
        status = self.status(engine_id)
        if not status.installed:
            return {"ok": False, "message": status.reason or "audio.cpp is not installed."}
        binary = Path(status.binary_path) if status.binary_path else None
        result = self.verify_binary(binary)
        if not result.get("ok"):
            return result
        espeak = self.espeak_status()
        result["backend"] = self.select_backend().to_dict()
        result["espeak"] = espeak.to_dict()
        result["japanese"] = self.japanese_status()
        result["phonemizers"] = self.phonemizer_diagnostics()
        return result

    def aligner_payload(self) -> Dict[str, Any]:
        """Return installed state for the shared Qwen3 Forced Aligner model."""
        spec = gguf_registry.aligner_model()
        installed = False
        installed_path = ""
        try:
            engine = get_engine("qwen3_forced_aligner")
            variant = engine.variant(spec.id) if engine is not None else None
            if variant is not None:
                from abogen.application.engines.model_store import get_model_store

                state = get_model_store().state_for(engine, variant)
                installed = bool(state.installed)
                installed_path = str(state.installed_path or "")
        except Exception:
            pass
        if not installed:
            try:
                path = self.resolve_model_path(spec)
                installed = path.exists()
                installed_path = str(path)
            except Exception:
                installed = False
        return {
            "variant_id": spec.id,
            "engine_id": spec.engine_id,
            "name": spec.name,
            "family": spec.family,
            "repo_id": spec.repo_id,
            "filename": spec.filename,
            "size_bytes": int(spec.size_bytes),
            "size_label": format_size_bytes(spec.size_bytes),
            "license_name": spec.license_name,
            "installed": installed,
            "installed_path": installed_path,
            "action": {
                "type": "install_variant",
                "variant_id": spec.id,
                "label": "Download Qwen3 Forced Aligner 0.6B",
            },
        }

    def backend_payload(self) -> Dict[str, Any]:
        from abogen.offline_mode import is_offline_mode

        hw = self.hardware()
        selection = self.select_backend(hw)
        rt_status = self.status()
        return {
            "hardware": hw.to_dict(),
            "requested": selection.requested,
            "selection": selection.to_dict(),
            "installed_backend": self.installed_backend(),
            "available_backends": list(native_runtime.available_backends()),
            "binary_path": str(self.binary_path() or ""),
            "custom_binary_path": str(self.custom_binary_path() or ""),
            "version": self.binary_version(),
            "pinned_version": AUDIOCPP_PINNED_VERSION,
            "release_tag": AUDIOCPP_RELEASE_TAG,
            "runtime": rt_status.to_dict(),
            "updating": self.is_installing(),
            "offline_mode": is_offline_mode(),
            "models_dir": str(self.models_dir),
            "espeak": self.espeak_status().to_dict(),
            "japanese": self.japanese_status(),
            "phonemizers": self.phonemizer_diagnostics(),
            "supported_families": sorted(self.supported_families() or []),
            "aligner": self.aligner_payload(),
        }


_MANAGER: Optional[AudioCppEngineManager] = None
_MANAGER_LOCK = threading.Lock()


def get_audiocpp_manager() -> AudioCppEngineManager:
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = AudioCppEngineManager()
            register_backend_selector(lambda: _MANAGER.select_backend() if _MANAGER is not None else None)
        return _MANAGER


register_backend_selector(lambda: get_audiocpp_manager().select_backend())


def reset_audiocpp_manager() -> None:
    global _MANAGER
    with _MANAGER_LOCK:
        manager = _MANAGER
        _MANAGER = None
    if manager is not None:
        try:
            manager.close()
        except Exception:
            pass


__all__ = [
    "AUDIOCPP_ESPEAK_ENGINES",
    "AUDIOCPP_ESPEAK_FAMILIES",
    "AUDIOCPP_PINNED_VERSION",
    "AUDIOCPP_RELEASE_TAG",
    "RUNTIME_STATE_BROKEN",
    "RUNTIME_STATE_INSTALLED",
    "RUNTIME_STATE_INSTALLING",
    "RUNTIME_STATE_NOT_INSTALLED",
    "RUNTIME_STATE_UPDATE_REQUIRED",
    "AudioCppEngineManager",
    "BackendSelection",
    "CompatibilityReport",
    "EspeakStatus",
    "HardwareReport",
    "RuntimeInstallCancelled",
    "RuntimeStatus",
    "PhonemizerEnvironmentResolver",
    "detect_hardware",
    "get_audiocpp_manager",
    "reset_audiocpp_manager",
    "reset_hardware_cache",
]
