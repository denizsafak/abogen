"""System, capabilities, and filesystem browser endpoints."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import (
    CapabilitiesResponse,
    FsEntry,
    FsListResponse,
    HealthResponse,
    OpenPathRequest,
    PluginSummary,
)
from abogen.adapters.http.security import resolve_allowed_path
from abogen.constants import VERSION
from abogen.domain.device import select_device
from abogen.tts_plugin.plugin_manager import get_plugin_manager
from abogen.utils import get_user_cache_path

router = APIRouter(tags=["system"])


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


@router.get("/api/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(status="ok", version=VERSION)


@router.get("/api/capabilities", response_model=CapabilitiesResponse)
async def capabilities(request: Request) -> CapabilitiesResponse:
    runtime = _get_runtime(request)
    manager = get_plugin_manager()
    plugins: List[PluginSummary] = []
    try:
        for manifest in manager.list_plugins():
            plugins.append(
                PluginSummary(
                    id=manifest.id,
                    name=manifest.name,
                    version=manifest.version,
                    description=manifest.description,
                    capabilities=sorted(manifest.capabilities),
                )
            )
    except Exception:
        pass

    cached_gpu = getattr(runtime, "_cached_gpu_available", None)
    if cached_gpu is None:
        gpu_available = False
        try:
            gpu_available = select_device() != "cpu"
        except Exception:
            gpu_available = False
        try:
            setattr(runtime, "_cached_gpu_available", gpu_available)
        except Exception:
            pass
    else:
        gpu_available = bool(cached_gpu)

    from abogen.offline_mode import is_offline_mode

    return CapabilitiesResponse(
        local_machine=runtime.local_machine,
        host_mode=runtime.host_mode,
        version=VERSION,
        fs_roots=[str(r) for r in runtime.fs_roots],
        plugins=plugins,
        gpu_available=gpu_available,
        auth_required=bool(runtime.auth_token),
        offline_mode_active=is_offline_mode(),
    )


@router.get("/api/fs/roots")
def list_fs_roots(request: Request) -> dict:
    runtime = _get_runtime(request)
    roots = [str(r) for r in runtime.fs_roots]
    if runtime.local_machine:
        home = str(Path.home().resolve())
        if home not in roots:
            roots.insert(0, home)
    return {"roots": roots}


@router.get("/api/fs/list", response_model=FsListResponse)
def list_fs(
    request: Request,
    path: Optional[str] = Query(default=None),
) -> FsListResponse:
    runtime = _get_runtime(request)
    if path is None or not path.strip():
        target = Path.home().resolve() if runtime.local_machine else runtime.fs_roots[0]
    else:
        target = resolve_allowed_path(path, runtime)

    if not target.exists():
        raise HTTPException(status_code=404, detail="Directory not found")
    if not target.is_dir():
        raise HTTPException(status_code=400, detail="Path is not a directory")

    entries: List[FsEntry] = []
    try:
        children = list(target.iterdir())
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    children.sort(key=lambda p: (not p.is_dir(), p.name.lower()))
    # Bound the response (and the stat calls) for huge directories.
    _FS_LIST_LIMIT = 2000
    truncated = len(children) > _FS_LIST_LIMIT
    if truncated:
        children = children[:_FS_LIST_LIMIT]
    for child in children:
        if child.name.startswith("."):
            continue
        is_dir = child.is_dir()
        size = None
        if not is_dir:
            try:
                size = child.stat().st_size
            except OSError:
                size = None
        entries.append(
            FsEntry(
                name=child.name,
                path=str(child),
                is_dir=is_dir,
                size=size,
            )
        )

    parent: Optional[str] = None
    if target.parent != target:
        if runtime.local_machine or any(
            target.parent == r or target.parent.is_relative_to(r) for r in runtime.fs_roots
        ):
            parent = str(target.parent)

    return FsListResponse(
        path=str(target), parent=parent, entries=entries, truncated=truncated
    )


class MkdirRequest(BaseModel):
    parent: str
    name: str


@router.post("/api/fs/mkdir", status_code=201)
def mkdir_fs(payload: MkdirRequest, request: Request) -> FsEntry:
    runtime = _get_runtime(request)
    parent = resolve_allowed_path(payload.parent, runtime)
    if not parent.exists() or not parent.is_dir():
        raise HTTPException(status_code=404, detail="Parent directory not found")

    folder_name = payload.name.strip()
    if (
        not folder_name
        or folder_name in {".", ".."}
        or "/" in folder_name
        or "\\" in folder_name
    ):
        raise HTTPException(status_code=400, detail="Invalid folder name")

    target = resolve_allowed_path(str(parent / folder_name), runtime)
    if target.exists():
        if target.is_dir():
            return FsEntry(name=target.name, path=str(target), is_dir=True, size=None)
        raise HTTPException(status_code=409, detail="A file with that name already exists")

    try:
        target.mkdir(parents=False, exist_ok=False)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FsEntry(name=target.name, path=str(target), is_dir=True, size=None)


@router.post("/api/system/open-path")
def open_path(payload: OpenPathRequest, request: Request) -> dict:
    runtime = _get_runtime(request)
    if not runtime.local_machine:
        raise HTTPException(status_code=403, detail="Host-local action disabled in remote mode")
    target = Path(payload.path).expanduser().resolve()
    if not target.exists():
        raise HTTPException(status_code=404, detail="Path not found")
    reveal_target = target.parent if target.is_file() else target
    system_name = platform.system()
    try:
        if system_name == "Windows":
            os.startfile(str(reveal_target))  # type: ignore[attr-defined]
        elif system_name == "Darwin":
            subprocess.Popen(["open", str(reveal_target)])
        else:
            subprocess.Popen(["xdg-open", str(reveal_target)])
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"opened": str(reveal_target)}


@router.post("/api/system/clear-cache")
def clear_cache(request: Request) -> dict:
    runtime = _get_runtime(request)
    if not runtime.local_machine:
        raise HTTPException(status_code=403, detail="Host-local action disabled in remote mode")
    cache_dir = Path(get_user_cache_path(""))
    removed = 0
    if cache_dir.exists():
        for entry in cache_dir.iterdir():
            if entry.name == "web":
                continue
            try:
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass
    return {"cleared_entries": removed}


@router.post("/api/system/shortcut")
def create_shortcut(request: Request) -> dict:
    runtime = _get_runtime(request)
    if not runtime.local_machine:
        raise HTTPException(status_code=403, detail="Host-local action disabled in remote mode")
    from platformdirs import user_desktop_dir

    desktop = Path(user_desktop_dir())
    desktop.mkdir(parents=True, exist_ok=True)
    if platform.system() == "Linux":
        shortcut = desktop / "abogen.desktop"
        shortcut.write_text(
            "[Desktop Entry]\nType=Application\nName=abogen\nExec=abogen\nTerminal=false\n",
            encoding="utf-8",
        )
        return {"path": str(shortcut)}
    return {"path": str(desktop), "status": "noop"}


class ShutdownRequest(BaseModel):
    force: bool = False


@router.post("/api/system/shutdown")
def request_shutdown(
    request: Request, payload: Optional[ShutdownRequest] = None
):
    runtime = _get_runtime(request)
    if not runtime.local_machine:
        raise HTTPException(status_code=403, detail="Host-local action disabled in remote mode")
    force = bool(payload.force) if payload is not None else False
    active_jobs: List[Any] = []
    try:
        active_jobs = [
            job
            for job in runtime.job_manager.list_jobs(limit=10000)
            if str(getattr(job.state.status, "value", job.state.status))
            in {"pending", "running", "paused"}
        ]
    except Exception:
        active_jobs = []
    if active_jobs and not force:
        return JSONResponse(
            status_code=409,
            content={
                "needs_confirmation": True,
                "active_jobs": len(active_jobs),
                "detail": "An audiobook conversion is running. Cancel it and exit?",
            },
        )
    cancelled = 0
    for job in active_jobs:
        try:
            if runtime.job_manager.cancel(job.id):
                cancelled += 1
        except Exception:
            pass
    if runtime.shutdown_callback is not None:
        runtime.shutdown_callback()
    return {"status": "shutting_down", "cancelled_jobs": cancelled}
