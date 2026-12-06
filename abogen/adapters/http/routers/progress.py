"""Playback and reading progress persistence endpoints."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from abogen.adapters.http.runtime import AppRuntime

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


@router.get("")
def list_progress(request: Request) -> Dict[str, Any]:
    store = _get_runtime(request).progress_store
    return {
        "items": store.list_all(),
        "recent": store.list_recent(),
    }


@router.put("")
@router.post("")
def save_progress(payload: ProgressUpsertRequest, request: Request) -> Dict[str, Any]:
    store = _get_runtime(request).progress_store
    try:
        saved = store.upsert(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"progress": saved}


@router.get("/{book_id:path}")
def get_progress(book_id: str, request: Request) -> Dict[str, Any]:
    entry = _get_runtime(request).progress_store.get(book_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Progress entry not found")
    return {"progress": entry}


@router.delete("/{book_id:path}")
def delete_progress(book_id: str, request: Request) -> Dict[str, Any]:
    deleted = _get_runtime(request).progress_store.delete(book_id)
    return {"deleted": deleted}
