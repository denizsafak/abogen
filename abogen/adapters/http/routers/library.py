"""Library book folders configuration, scanning, and safe local audio streaming."""

from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.security import resolve_allowed_path
from abogen.application.book_folders import (
    SUPPORTED_AUDIO_EXTENSIONS,
    scan_book_folders,
    summarize_book_folders,
)

router = APIRouter(prefix="/api/library", tags=["library"])


class AddBookFolderRequest(BaseModel):
    path: str


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def _get_folders(runtime: AppRuntime) -> List[str]:
    raw = runtime.settings_service.get_all().get("book_folders") or []
    return [str(p).strip() for p in raw if str(p).strip()]


def _ensure_roots_include(runtime: AppRuntime, folder_path: Path) -> None:
    resolved = folder_path.resolve()
    if all(Path(r).resolve() != resolved for r in runtime.fs_roots):
        runtime.fs_roots.append(resolved)


@router.get("/folders")
def list_book_folders(request: Request) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    folders = _get_folders(runtime)
    return {"folders": [info.to_dict() for info in summarize_book_folders(folders)]}


@router.post("/folders", status_code=201)
def add_book_folder(payload: AddBookFolderRequest, request: Request) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    target = resolve_allowed_path(payload.path, runtime)
    if not target.exists():
        raise HTTPException(status_code=404, detail="Folder not found")
    if not target.is_dir():
        raise HTTPException(status_code=400, detail="Path is not a folder")

    resolved_str = str(target)
    current = _get_folders(runtime)
    if resolved_str not in current:
        current.append(resolved_str)
        runtime.settings_service.update({"book_folders": current})
    _ensure_roots_include(runtime, target)
    return {"folders": [info.to_dict() for info in summarize_book_folders(current)]}


@router.delete("/folders")
def remove_book_folder(request: Request, path: str = Query(...)) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    target_norm = str(Path(path).expanduser().resolve())
    current = _get_folders(runtime)
    updated = [
        item
        for item in current
        if item != path and str(Path(item).expanduser().resolve()) != target_norm
    ]
    runtime.settings_service.update({"book_folders": updated})
    return {"folders": [info.to_dict() for info in summarize_book_folders(updated)]}


@router.get("/folders/books")
def list_folder_books(
    request: Request,
    folder: Optional[str] = Query(default=None),
    kind: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    folders = _get_folders(runtime)
    for item in folders:
        p = Path(item).expanduser()
        if p.is_dir():
            _ensure_roots_include(runtime, p)
    books = scan_book_folders(folders, selected_folder=folder, kind_filter=kind)
    return {"books": [b.to_dict() for b in books]}


@router.get("/folders/audio")
def stream_folder_audio(request: Request, path: str = Query(...)) -> FileResponse:
    runtime = _get_runtime(request)
    candidate = Path(path).expanduser().resolve()
    folders = [Path(f).expanduser().resolve() for f in _get_folders(runtime)]
    if not any(candidate == root or candidate.is_relative_to(root) for root in folders):
        raise HTTPException(status_code=403, detail="Audio file is outside configured book folders")
    if not candidate.is_file() or candidate.suffix.lower() not in SUPPORTED_AUDIO_EXTENSIONS:
        raise HTTPException(status_code=404, detail="Audio file not found")
    media_type, _ = mimetypes.guess_type(str(candidate))
    return FileResponse(
        path=candidate,
        filename=candidate.name,
        media_type=media_type or "application/octet-stream",
    )
