"""Playback and reading progress persistence stored in ``.abogen.json`` sidecars."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from abogen.adapters.http.runtime import AppRuntime
from abogen.application.book_folders import configured_book_folders, scan_book_folders_detailed
from abogen.application.book_sidecar import (
    normalize_progress_payload,
    read_book_sidecar,
    sidecar_path_for_audio,
    update_book_sidecar_progress,
)

router = APIRouter(prefix="/api/progress", tags=["progress"])


class ProgressUpsertRequest(BaseModel):
    book_id: str
    title: str = ""
    audio_path: Optional[str] = None
    job_id: Optional[str] = None
    position_seconds: float = 0.0
    duration_seconds: float = 0.0
    chapter_index: int = 0
    chapter_title: str = ""
    cue_index: Optional[int] = None
    word_index: Optional[int] = None
    percent: float = 0.0
    completed: bool = False


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def _resolve_audio_path_for_progress(
    runtime: AppRuntime,
    payload: ProgressUpsertRequest,
) -> Optional[Path]:
    if payload.audio_path:
        p = Path(payload.audio_path).expanduser()
        if p.is_file():
            return p

    job_id = (payload.job_id or "").strip()
    if not job_id and payload.book_id.startswith("job:"):
        job_id = payload.book_id[4:]
    if job_id:
        job = runtime.job_manager.get_job(job_id)
        if job and job.result.audio_path and Path(job.result.audio_path).is_file():
            return Path(job.result.audio_path)

    # Search configured folders for matching book_id
    folders = configured_book_folders(runtime.settings_service.get_all())
    if folders:
        scan = scan_book_folders_detailed(folders, kind_filter="audiobook")
        for item in scan.books:
            if item.book_id == payload.book_id or (job_id and item.job_id == job_id):
                return Path(item.path)
    return None


def _collect_folder_progress(runtime: AppRuntime) -> Dict[str, Dict[str, Any]]:
    folders = configured_book_folders(runtime.settings_service.get_all())
    items: Dict[str, Dict[str, Any]] = {}
    if folders:
        scan = scan_book_folders_detailed(folders, kind_filter="audiobook")
        for book in scan.books:
            if book.progress:
                entry = dict(book.progress)
                entry.update(
                    {
                        "book_id": book.book_id,
                        "title": book.title,
                        "audio_path": book.path,
                        "job_id": book.job_id,
                    }
                )
                items[book.book_id] = entry
    with runtime.ephemeral_progress_lock:
        for book_id, entry in runtime.ephemeral_progress.items():
            items.setdefault(book_id, dict(entry))
    return items


@router.get("")
async def list_progress(request: Request) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    items = await asyncio.to_thread(_collect_folder_progress, runtime)
    recent = sorted(
        items.values(),
        key=lambda item: str(item.get("last_played_at") or ""),
        reverse=True,
    )[:100]
    return {
        "items": items,
        "recent": recent,
    }


@router.put("")
@router.post("")
async def save_progress(payload: ProgressUpsertRequest, request: Request) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    book_id = str(payload.book_id or "").strip()
    if not book_id:
        raise HTTPException(status_code=400, detail="book_id is required")

    raw_data = payload.model_dump()
    norm = normalize_progress_payload(raw_data)
    audio_path = await asyncio.to_thread(_resolve_audio_path_for_progress, runtime, payload)

    if audio_path is not None:
        saved, warn = await asyncio.to_thread(
            update_book_sidecar_progress,
            audio_path,
            norm,
            fallback_meta={
                "title": payload.title or audio_path.stem,
                "duration_seconds": payload.duration_seconds,
                "job_id": payload.job_id,
            },
        )
        if warn and saved is None:
            raise HTTPException(status_code=400, detail=warn)
        result = {
            **(saved or norm),
            "book_id": book_id,
            "title": payload.title or audio_path.stem,
            "audio_path": str(audio_path),
            "job_id": payload.job_id,
        }
        return {"progress": result}

    # In-memory only for synthetic or still-streaming items without a saved audio file.
    # Never write book progress to app storage.
    entry = {
        **norm,
        "book_id": book_id,
        "title": payload.title,
        "audio_path": payload.audio_path,
        "job_id": payload.job_id,
    }
    with runtime.ephemeral_progress_lock:
        runtime.ephemeral_progress[book_id] = entry
    return {"progress": entry}


@router.get("/{book_id:path}")
async def get_progress(book_id: str, request: Request) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    items = await asyncio.to_thread(_collect_folder_progress, runtime)
    entry = items.get(book_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Progress entry not found")
    return {"progress": entry}


@router.delete("/{book_id:path}")
async def delete_progress(book_id: str, request: Request) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    deleted = False
    with runtime.ephemeral_progress_lock:
        if book_id in runtime.ephemeral_progress:
            runtime.ephemeral_progress.pop(book_id, None)
            deleted = True

    def _clear_sidecar() -> bool:
        folders = configured_book_folders(runtime.settings_service.get_all())
        if not folders:
            return False
        scan = scan_book_folders_detailed(folders, kind_filter="audiobook")
        for book in scan.books:
            if book.book_id == book_id:
                audio = Path(book.path)
                sc_path = sidecar_path_for_audio(audio)
                sc_data = read_book_sidecar(audio)
                if sc_data and "progress" in sc_data:
                    import json, os, uuid
                    cleaned = {
                        k: v
                        for k, v in sc_data.items()
                        if k not in {"progress", "sidecar_path", "subtitle_path", "epub_path", "cover_path"}
                    }
                    tmp = sc_path.with_name(f".{sc_path.name}.{uuid.uuid4().hex[:8]}.tmp")
                    tmp.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")
                    os.replace(tmp, sc_path)
                    return True
        return False

    if await asyncio.to_thread(_clear_sidecar):
        deleted = True
    return {"deleted": deleted}
