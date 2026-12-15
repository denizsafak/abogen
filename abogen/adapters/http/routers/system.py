"""System, capabilities, and filesystem browser endpoints."""

from __future__ import annotations

import fnmatch
import os
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Any, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from abogen.adapters.http.deps import get_runtime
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
from abogen.domain.path_utils import is_path_within, path_relative_to, resolve_path
from abogen.tts_plugin.plugin_manager import get_plugin_manager
from abogen.utils import get_user_cache_path

router = APIRouter(tags=["system"])


def _root_aliases(runtime: AppRuntime) -> List[Tuple[str, Path]]:
    """Map opaque per-session root names to the jailed host roots."""
    aliases: List[Tuple[str, Path]] = []
    used: set[str] = set()
    for index, root in enumerate(runtime.fs_roots):
        resolved = resolve_path(root)
        base = resolved.name or f"root{index + 1}"
        alias = base
        suffix = 2
        while alias in used:
            alias = f"{base}-{suffix}"
            suffix += 1
        used.add(alias)
        aliases.append((alias, resolved))
    return aliases


def _public_roots(runtime: AppRuntime) -> List[str]:
    if runtime.local_machine:
        return [str(root) for root in runtime.fs_roots]
    return [alias for alias, _root in _root_aliases(runtime)]


def _decode_public_path(raw: str, runtime: AppRuntime) -> Path:
    if runtime.local_machine:
        return resolve_allowed_path(raw, runtime)
    if not raw or not str(raw).strip():
        if not runtime.fs_roots:
            raise HTTPException(status_code=404, detail="No allowed roots")
        return resolve_path(runtime.fs_roots[0])
    text = str(raw).strip()
    candidate = Path(text).expanduser()
    if candidate.is_absolute():
        return resolve_allowed_path(text, runtime)
    normalized = text.replace("\\", "/")
    first, _sep, rest = normalized.partition("/")
    for alias, root in _root_aliases(runtime):
        if first == alias:
            mapped = (root / rest).resolve() if rest else root
            return resolve_allowed_path(str(mapped), runtime)
    return resolve_allowed_path(text, runtime)


def _encode_public_path(path: Path, runtime: AppRuntime) -> str:
    resolved = resolve_path(path)
    if runtime.local_machine:
        return str(resolved)
    best: Optional[Tuple[int, str, Path]] = None
    for alias, root in _root_aliases(runtime):
        if is_path_within(resolved, root):
            depth = len(root.parts)
            if best is None or depth > best[0]:
                best = (depth, alias, root)
    if best is None:
        return resolved.name or "."
    _depth, alias, root = best
    rel = path_relative_to(resolved, root)
    if rel is None or str(rel) == ".":
        return alias
    return f"{alias}/{rel.as_posix()}"


@router.get("/api/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(status="ok", version=VERSION)


@router.get("/api/capabilities", response_model=CapabilitiesResponse)
async def capabilities(request: Request) -> CapabilitiesResponse:
    runtime = get_runtime(request)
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
        fs_roots=_public_roots(runtime),
        plugins=plugins,
        gpu_available=gpu_available,
        auth_required=bool(runtime.auth_token),
        offline_mode_active=is_offline_mode(),
    )


@router.get("/api/fs/roots")
def list_fs_roots(request: Request) -> dict:
    runtime = get_runtime(request)
    if not runtime.local_machine:
        return {"roots": _public_roots(runtime)}
    roots = [str(r) for r in runtime.fs_roots]
    home = str(Path.home().resolve())
    if home not in roots:
        roots.insert(0, home)
    return {"roots": roots}


@router.get("/api/fs/list", response_model=FsListResponse)
def list_fs(
    request: Request,
    path: Optional[str] = Query(default=None),
) -> FsListResponse:
    runtime = get_runtime(request)
    if path is None or not path.strip():
        if runtime.local_machine:
            target = resolve_path(Path.home())
        elif runtime.fs_roots:
            target = resolve_path(runtime.fs_roots[0])
        else:
            raise HTTPException(status_code=404, detail="No allowed roots")
    else:
        target = _decode_public_path(path, runtime)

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
                path=_encode_public_path(child, runtime),
                is_dir=is_dir,
                size=size,
            )
        )

    parent: Optional[str] = None
    if target.parent != target:
        if runtime.local_machine or any(
            is_path_within(target.parent, resolve_path(r))
            for r in runtime.fs_roots
        ):
            parent = _encode_public_path(target.parent, runtime)

    return FsListResponse(
        path=_encode_public_path(target, runtime),
        parent=parent,
        entries=entries,
        truncated=truncated,
    )


class MkdirRequest(BaseModel):
    parent: str
    name: str


@router.post("/api/fs/mkdir", status_code=201)
def mkdir_fs(payload: MkdirRequest, request: Request) -> FsEntry:
    runtime = get_runtime(request)
    parent = _decode_public_path(payload.parent, runtime)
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
            return FsEntry(
                name=target.name,
                path=_encode_public_path(target, runtime),
                is_dir=True,
                size=None,
            )
        raise HTTPException(status_code=409, detail="A file with that name already exists")

    try:
        target.mkdir(parents=False, exist_ok=False)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FsEntry(
        name=target.name,
        path=_encode_public_path(target, runtime),
        is_dir=True,
        size=None,
    )


@router.post("/api/system/open-path")
def open_path(payload: OpenPathRequest, request: Request) -> dict:
    runtime = get_runtime(request)
    if not runtime.local_machine:
        raise HTTPException(status_code=403, detail="Host-local action disabled in remote mode")
    target = resolve_path(payload.path)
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


#: Only these app-owned ephemeral directories may be cleared. User outputs
#: (``outputs/``), downloaded models (``huggingface/``), uploads (``web/``)
#: and any other folder in the cache root are deliberately preserved.
_CLEARABLE_CACHE_DIRS = frozenset(
    {
        "preview_cache",
        "tts_preview_cache",
        "voice_previews",
        "ephemeral",
        "ephemeral_cache",
        "tmp",
        "temp",
    }
)
_CLEARABLE_CACHE_FILE_PATTERNS = (
    "*.tmp",
    "*.part",
    "cover_*.jpg",
    "cover_*.jpeg",
    "cover_*.png",
    "cover_*.webp",
)


def _is_clearable_cache_entry(entry: Path) -> bool:
    if entry.name in _CLEARABLE_CACHE_DIRS:
        return True
    if entry.is_symlink() or entry.is_file():
        return any(
            fnmatch.fnmatch(entry.name, pattern)
            for pattern in _CLEARABLE_CACHE_FILE_PATTERNS
        )
    return False


@router.post("/api/system/clear-cache")
def clear_cache(request: Request) -> dict:
    runtime = get_runtime(request)
    if not runtime.local_machine:
        raise HTTPException(status_code=403, detail="Host-local action disabled in remote mode")
    cache_dir = Path(get_user_cache_path(""))
    cleared: List[str] = []
    if cache_dir.exists():
        for entry in sorted(cache_dir.iterdir(), key=lambda p: p.name):
            if not _is_clearable_cache_entry(entry):
                continue
            try:
                if entry.is_symlink() or entry.is_file():
                    entry.unlink(missing_ok=True)
                else:
                    shutil.rmtree(entry, ignore_errors=True)
                cleared.append(entry.name)
            except OSError:
                pass
    try:
        from abogen.application.voice_preview import clear_preview_cache

        clear_preview_cache()
    except Exception:
        pass
    return {
        "cleared_entries": len(cleared),
        "cleared": cleared,
        "cleared_paths": list(cleared),
    }


@router.post("/api/system/shortcut")
def create_shortcut(request: Request) -> dict:
    runtime = get_runtime(request)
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
    runtime = get_runtime(request)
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
