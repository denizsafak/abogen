"""Runtime container wiring core application services for the HTTP adapters."""

from __future__ import annotations

import asyncio
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

from abogen.application.conversion_ports import ConversionEvents
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.activity import ActivityRegistry
from abogen.application.cache_temp_service import (
    CacheTempService,
    get_cache_temp_service,
)
from abogen.application.conversion_service import run_conversion
from abogen.application.draft_service import DraftService
from abogen.application.engines.service import EngineService
from abogen.application.ephemeral_reader import EphemeralReaderManager
from abogen.application.events import EventBus
from abogen.application.job_manager import JobManager
from abogen.application.model_manager import ModelManager
from abogen.application.playback_progress import PlaybackProgressStore
from abogen.application.settings_service import SettingsService
from abogen.application.storage import SQLiteStore
from abogen.utils import (
    get_internal_cache_path,
    get_user_cache_path,
    get_user_output_path,
    get_user_settings_dir,
)


def _default_settings_dir() -> Path:
    override = os.environ.get("ABOGEN_SETTINGS_DIR")
    if override:
        path = Path(override).expanduser()
    else:
        try:
            path = Path(get_user_settings_dir())
        except Exception:
            path = Path(get_internal_cache_path("settings"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def _default_uploads_and_outputs() -> tuple[Path, Path]:
    uploads_override = os.environ.get("ABOGEN_UPLOAD_ROOT")
    outputs_override = os.environ.get("ABOGEN_OUTPUT_DIR")
    uploads = (
        Path(uploads_override).expanduser().resolve()
        if uploads_override
        else Path(get_user_cache_path("web/uploads")).resolve()
    )
    outputs = (
        Path(outputs_override).expanduser().resolve()
        if outputs_override
        else Path(get_user_output_path("web")).resolve()
    )
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    return uploads, outputs


@dataclass
class AppRuntime:
    """Shared container of core services exposed by the HTTP adapter."""

    store: SQLiteStore
    event_bus: EventBus
    job_manager: JobManager
    draft_service: DraftService
    model_manager: ModelManager
    settings_service: SettingsService
    uploads_dir: Path
    outputs_dir: Path
    activity: ActivityRegistry = field(
        default_factory=lambda: ActivityRegistry(persist=False)
    )
    engine_service: EngineService = field(default_factory=EngineService)
    cache_temp_service: CacheTempService = field(default_factory=get_cache_temp_service)
    progress_store: PlaybackProgressStore = field(default_factory=PlaybackProgressStore)
    fs_roots: List[Path] = field(default_factory=list)
    local_machine: bool = True
    host_mode: str = "web"
    auth_token: Optional[str] = None
    loopback_auto_login: bool = True
    allowed_hosts: Set[str] = field(default_factory=lambda: {"127.0.0.1", "localhost", "testserver"})
    shutdown_callback: Optional[Callable[[], None]] = None
    ephemeral_progress: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    ephemeral_progress_lock: threading.RLock = field(default_factory=threading.RLock, repr=False, compare=False)
    ephemeral_reader: Optional[EphemeralReaderManager] = None
    # True once Uvicorn starts shutting down HTTP connections. The ASGI
    # middleware uses this to turn forced request cancellation into a plain
    # 503 response instead of an "Exception in ASGI application" traceback.
    http_shutting_down: bool = False
    # Per-event-loop shutdown events for live SSE streams (see sse.py).
    # Keyed by loop because the desktop host runs the server on its own loop.
    sse_shutdown_events: Dict[Any, asyncio.Event] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        # Resolve settings and activity through this container on every call so
        # replacing services (tests, desktop re-init) never leaves stale hooks.
        self.engine_service.set_activity(self.activity)
        set_model_activity = getattr(self.model_manager, "set_activity", None)
        if callable(set_model_activity):
            set_model_activity(self.activity)
        self.engine_service.set_settings_hooks(
            provider=lambda: self.settings_service.get_all(),
            updater=lambda patch: self.settings_service.update(patch),
        )

    def close(self) -> None:
        try:
            # Cancel anything still converting before taking its resources
            # away, so a job never reports a fake failure during shutdown.
            try:
                for job in self.job_manager.list_jobs(limit=10000):
                    status = str(getattr(job.state.status, "value", job.state.status))
                    if status in {"pending", "running", "paused"}:
                        self.job_manager.cancel(job.id)
            except Exception:
                pass
            if self.ephemeral_reader is not None:
                try:
                    self.ephemeral_reader.unbind_residency()
                except Exception:
                    pass
                self.ephemeral_reader.close_all()
            try:
                from abogen.application.engines.residency import (
                    get_residency_manager,
                )

                residency = get_residency_manager()
                residency.set_event_bus(None)
                residency.unload_all(force=True)
            except Exception:
                pass
            try:
                from abogen.application.voice_preview import (
                    clear_preview_cache,
                    clear_preview_pipelines,
                )

                clear_preview_pipelines()
                clear_preview_cache()
            except Exception:
                pass
            try:
                from abogen.application.voice_design_service import clear_take_cache

                clear_take_cache()
            except Exception:
                pass
            try:
                from abogen.application.engines.audiocpp_manager import (
                    get_audiocpp_manager,
                )

                get_audiocpp_manager().close()
            except Exception:
                pass
            try:
                self.activity.cleanup()
            except Exception:
                pass
            try:
                self.draft_service.cleanup()
            except Exception:
                pass
            try:
                self.job_manager.shutdown()
            except Exception:
                pass
            try:
                from abogen.adapters.http.security import cleanup_ephemeral_upload_dir

                cleanup_ephemeral_upload_dir()
            except Exception:
                pass
            try:
                self.cache_temp_service.cleanup_shutdown()
            except Exception:
                pass
        finally:
            self.store.close()


def create_default_runtime(
    *,
    db_path: Optional[Path] = None,
    uploads_dir: Optional[Path] = None,
    outputs_dir: Optional[Path] = None,
    fs_roots: Optional[List[Path]] = None,
    local_machine: bool = True,
    host_mode: str = "web",
    auth_token: Optional[str] = None,
    loopback_auto_login: bool = True,
    allowed_hosts: Optional[Set[str]] = None,
    runner: Callable[[ConversionRequest, ConversionEvents], ConversionResult] = run_conversion,
    auto_start_worker: bool = True,
    register_shutdown: bool = True,
    shutdown_callback: Optional[Callable[[], None]] = None,
) -> AppRuntime:
    """Build a wired :class:`AppRuntime` with a dynamic folder-based library."""
    try:
        from abogen.adapters.http.security import sweep_stale_ephemeral_upload_dirs

        sweep_stale_ephemeral_upload_dirs()
    except Exception:
        pass
    settings_dir = _default_settings_dir()
    resolved_db = Path(db_path) if db_path is not None else (settings_dir / "abogen.db")

    default_uploads, default_outputs = _default_uploads_and_outputs()
    resolved_uploads = Path(uploads_dir).resolve() if uploads_dir else default_uploads
    resolved_outputs = Path(outputs_dir).resolve() if outputs_dir else default_outputs
    resolved_uploads.mkdir(parents=True, exist_ok=True)
    resolved_outputs.mkdir(parents=True, exist_ok=True)

    resolved_roots = [Path(r).resolve() for r in (fs_roots or [resolved_uploads, resolved_outputs])]
    extra_roots = os.environ.get("ABOGEN_MEDIA_ROOTS", "")
    if fs_roots is None and extra_roots:
        for item in extra_roots.split(os.pathsep):
            item = item.strip()
            if item:
                resolved_roots.append(Path(item).expanduser().resolve())

    # Keep SQLiteStore purely in-memory for the runtime so books, text, metadata,
    # and library state are never persisted inside app storage.
    store = SQLiteStore(":memory:")

    event_bus = EventBus()
    settings_service = SettingsService()
    job_manager = JobManager(
        store,
        event_bus,
        runner=runner,
        auto_start=auto_start_worker,
        register_shutdown=register_shutdown,
        persist_jobs=False,
    )
    draft_service = DraftService(
        store,
        cover_dir=None,
        persist=False,
        settings_provider=settings_service.get_all,
    )
    activity = ActivityRegistry(event_bus=event_bus)
    activity.bind_job_events(event_bus)
    model_manager = ModelManager(event_bus, activity=activity)
    engine_service = EngineService(activity=activity)
    engine_service.set_settings_hooks(
        provider=settings_service.get_all,
        updater=settings_service.update,
    )
    ephemeral_reader = EphemeralReaderManager(event_bus)
    try:
        from abogen.application.engines.residency import get_residency_manager

        residency = get_residency_manager()
        residency.set_event_bus(event_bus)
        ephemeral_reader.bind_residency(residency)
    except Exception:
        pass
    progress_store = PlaybackProgressStore(resolved_db.parent / "playback_progress.json")
    try:
        from abogen.application.engines.audiocpp_server import (
            cleanup_orphaned_audiocpp_servers,
        )

        cleanup_orphaned_audiocpp_servers()
    except Exception:
        pass
    cache_temp_service = get_cache_temp_service()
    try:
        cache_temp_service.sweep_startup()
    except Exception:
        pass

    return AppRuntime(
        store=store,
        event_bus=event_bus,
        job_manager=job_manager,
        draft_service=draft_service,
        model_manager=model_manager,
        settings_service=settings_service,
        activity=activity,
        engine_service=engine_service,
        cache_temp_service=cache_temp_service,
        uploads_dir=resolved_uploads,
        outputs_dir=resolved_outputs,
        progress_store=progress_store,
        fs_roots=resolved_roots,
        local_machine=local_machine,
        host_mode=host_mode,
        auth_token=auth_token,
        loopback_auto_login=loopback_auto_login,
        allowed_hosts=set(allowed_hosts)
        if allowed_hosts is not None
        else {"127.0.0.1", "localhost", "testserver"},
        shutdown_callback=shutdown_callback,
        ephemeral_reader=ephemeral_reader,
    )


__all__ = [
    "AppRuntime",
    "create_default_runtime",
]
