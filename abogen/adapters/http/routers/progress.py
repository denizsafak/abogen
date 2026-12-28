"""Playback and reading progress persistence stored in ``.abogen.json`` sidecars."""

from __future__ import annotations

import asyncio
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from abogen.adapters.http.deps import get_runtime
from abogen.adapters.http.runtime import AppRuntime
from abogen.application.book_folders import configured_book_folders, scan_book_folders_detailed
from abogen.application.book_sidecar import (
    normalize_progress_payload,
    read_book_sidecar,
    sidecar_path_for_audio,
    update_book_sidecar_progress,
)
from abogen.domain.path_utils import is_path_within
from abogen.infrastructure.json_store import write_json

router = APIRouter(prefix="/api/progress", tags=["progress"])

_PROGRESS_CACHE_LOCK = threading.RLock()
_ROOTS_CACHE: Dict[Tuple[Any, ...], Tuple[Path, ...]] = {}
_AUDIO_LOOKUP_CACHE: "OrderedDict[Tuple[Any, ...], Path]" = OrderedDict()
_AUDIO_LOOKUP_CACHE_MAX = 512


def _roots_cache_key(runtime: AppRuntime) -> Tuple[Any, ...]:
    try:
        raw_folders = runtime.settings_service.get_all().get("book_folders") or []
    except Exception:
        raw_folders = []
    folders_key = tuple(str(item or "") for item in raw_folders)
    try:
        jail_key = tuple(str(Path(root).expanduser()) for root in runtime.fs_roots)
    except Exception:
        jail_key = ()
    return (bool(runtime.local_machine), folders_key, jail_key)


def _lookup_cached(key: Tuple[Any, ...]) -> Optional[Path]:
    with _PROGRESS_CACHE_LOCK:
        cached = _AUDIO_LOOKUP_CACHE.get(key)
        if cached is not None:
            _AUDIO_LOOKUP_CACHE.move_to_end(key)
    if cached is not None:
        try:
            if cached.is_file():
                return cached
        except OSError:
            pass
    return None


def _lookup_store(key: Tuple[Any, ...], path: Path) -> Path:
    with _PROGRESS_CACHE_LOCK:
        _AUDIO_LOOKUP_CACHE[key] = path
        _AUDIO_LOOKUP_CACHE.move_to_end(key)
        while len(_AUDIO_LOOKUP_CACHE) > _AUDIO_LOOKUP_CACHE_MAX:
            _AUDIO_LOOKUP_CACHE.popitem(last=False)
    return path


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


def _library_roots(runtime: AppRuntime) -> List[Path]:
    """Configured book folders a progress write may target.

    In remote mode only folders inside the operator filesystem jail
    count, so this endpoint cannot create sidecars next to arbitrary
    files on the host.
    """
    cache_key = _roots_cache_key(runtime)
    with _PROGRESS_CACHE_LOCK:
        cached = _ROOTS_CACHE.get(cache_key)
    if cached is not None:
        return list(cached)
    folders = configured_book_folders(runtime.settings_service.get_all())
    roots: List[Path] = []
    for folder in folders:
        try:
            resolved = Path(folder).expanduser().resolve()
        except OSError:
            continue
        if not runtime.local_machine:
            jail = [Path(r).resolve() for r in runtime.fs_roots]
            if not any(is_path_within(resolved, root) for root in jail):
                continue
        roots.append(resolved)
    with _PROGRESS_CACHE_LOCK:
        _ROOTS_CACHE[cache_key] = tuple(roots)
        if len(_ROOTS_CACHE) > 32:
            _ROOTS_CACHE.pop(next(iter(_ROOTS_CACHE)))
    return roots


def _resolve_audio_path_for_progress(
    runtime: AppRuntime,
    payload: ProgressUpsertRequest,
) -> Optional[Path]:
    roots = _library_roots(runtime)
    roots_key = _roots_cache_key(runtime)
    job_id = (payload.job_id or "").strip()
    if not job_id and payload.book_id.startswith("job:"):
        job_id = payload.book_id[4:]
    if payload.audio_path:
        from abogen.application.book_folders import ALL_LIBRARY_EXTENSIONS

        raw_audio = str(payload.audio_path)
        cache_key = ("audio", roots_key, raw_audio)
        cached = _lookup_cached(cache_key)
        if cached is not None:
            return cached
        p = Path(raw_audio).expanduser()
        try:
            resolved = p.resolve()
            inside = any(is_path_within(resolved, root) for root in roots)
        except OSError:
            inside = False
        if (
            inside
            and resolved.is_file()
            and resolved.suffix.lower() in ALL_LIBRARY_EXTENSIONS
        ):
            _lookup_store(cache_key, resolved)
            if payload.book_id:
                _lookup_store(("book", roots_key, payload.book_id, job_id), resolved)
                if job_id:
                    _lookup_store(("book", roots_key, payload.book_id, ""), resolved)
            return resolved
    job_cache_key = ("job", roots_key, job_id)
    if job_id:
        cached_job = _lookup_cached(job_cache_key)
        if cached_job is not None:
            return cached_job
        job = runtime.job_manager.get_job(job_id)
        if job and job.result.audio_path and Path(job.result.audio_path).is_file():
            return _lookup_store(job_cache_key, Path(job.result.audio_path))

    book_cache_key = ("book", roots_key, payload.book_id, job_id)
    cached_book = _lookup_cached(book_cache_key)
    if cached_book is not None:
        return cached_book

    # Search configured folders for matching book_id (audiobooks and source books)
    folders = [str(p) for p in roots]
    if folders:
        scan = scan_book_folders_detailed(folders, kind_filter=None)
        for item in scan.books:
            if item.book_id == payload.book_id or (job_id and item.job_id == job_id):
                return _lookup_store(book_cache_key, Path(item.path))
    return None


def _find_audio_for_book_id(runtime: AppRuntime, book_id: str) -> Optional[Path]:
    roots = _library_roots(runtime)
    roots_key = _roots_cache_key(runtime)
    cache_key = ("book", roots_key, book_id, "")
    cached = _lookup_cached(cache_key)
    if cached is not None:
        return cached
    folders = [str(p) for p in roots]
    if not folders:
        return None
    scan = scan_book_folders_detailed(folders, kind_filter=None)
    for item in scan.books:
        if item.book_id == book_id:
            return _lookup_store(cache_key, Path(item.path))
    return None


def _public_progress_entry(entry: Dict[str, Any], runtime: AppRuntime) -> Dict[str, Any]:
    if runtime.local_machine:
        return entry
    cleaned = dict(entry)
    audio_path = cleaned.get("audio_path")
    if isinstance(audio_path, str) and audio_path:
        cleaned["audio_path"] = Path(audio_path).name
    return cleaned


def _collect_folder_progress(runtime: AppRuntime) -> Dict[str, Dict[str, Any]]:
    folders = [str(p) for p in _library_roots(runtime)]
    items: Dict[str, Dict[str, Any]] = {}
    if folders:
        scan = scan_book_folders_detailed(folders, kind_filter=None)
        for book in scan.books:
            if book.progress:
                entry = dict(book.progress)
                entry.update(
                    {
                        "book_id": book.book_id,
                        "title": book.title,
                        "audio_path": book.path if runtime.local_machine else Path(book.path).name,
                        "job_id": book.job_id,
                    }
                )
                items[book.book_id] = entry
    with runtime.ephemeral_progress_lock:
        for book_id, entry in runtime.ephemeral_progress.items():
            items.setdefault(book_id, _public_progress_entry(entry, runtime))
    return items


@router.get("")
async def list_progress(request: Request) -> Dict[str, Any]:
    runtime = get_runtime(request)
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
    runtime = get_runtime(request)
    book_id = str(payload.book_id or "").strip()
    if not book_id:
        raise HTTPException(status_code=400, detail="book_id is required")

    raw_data = payload.model_dump()
    norm = normalize_progress_payload(raw_data)
    audio_path = await asyncio.to_thread(_resolve_audio_path_for_progress, runtime, payload)

    if audio_path is not None:
        from abogen.application.book_folders import SUPPORTED_AUDIO_EXTENSIONS

        fallback_meta: Dict[str, Any] = {
            "title": payload.title or audio_path.stem,
            "job_id": payload.job_id,
        }
        if audio_path.suffix.lower() in SUPPORTED_AUDIO_EXTENSIONS:
            fallback_meta["duration_seconds"] = payload.duration_seconds
        saved, warn = await asyncio.to_thread(
            update_book_sidecar_progress,
            audio_path,
            norm,
            fallback_meta=fallback_meta,
        )
        if warn and saved is None:
            raise HTTPException(status_code=400, detail=warn)
        result = {
            **(saved or norm),
            "book_id": book_id,
            "title": payload.title or audio_path.stem,
            "audio_path": str(audio_path) if runtime.local_machine else audio_path.name,
            "job_id": payload.job_id,
        }
        return {"progress": result}

    # In-memory only for synthetic or still-streaming items without a saved audio file.
    # Never write book progress to app storage. Cap size to prevent unbounded growth.
    entry = {
        **norm,
        "book_id": book_id,
        "title": payload.title,
        "audio_path": payload.audio_path if runtime.local_machine else (Path(payload.audio_path).name if payload.audio_path else None),
        "job_id": payload.job_id,
    }
    with runtime.ephemeral_progress_lock:
        if book_id in runtime.ephemeral_progress:
            runtime.ephemeral_progress.pop(book_id, None)
        elif len(runtime.ephemeral_progress) >= 500:
            oldest_key = next(iter(runtime.ephemeral_progress))
            runtime.ephemeral_progress.pop(oldest_key, None)
        runtime.ephemeral_progress[book_id] = entry
    return {"progress": entry}


@router.get("/{book_id:path}")
async def get_progress(book_id: str, request: Request) -> Dict[str, Any]:
    runtime = get_runtime(request)
    items = await asyncio.to_thread(_collect_folder_progress, runtime)
    entry = items.get(book_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Progress entry not found")
    return {"progress": entry}


@router.delete("/{book_id:path}")
async def delete_progress(book_id: str, request: Request) -> Dict[str, Any]:
    runtime = get_runtime(request)
    deleted = False
    with runtime.ephemeral_progress_lock:
        if book_id in runtime.ephemeral_progress:
            runtime.ephemeral_progress.pop(book_id, None)
            deleted = True

    def _clear_sidecar() -> bool:
        audio = _find_audio_for_book_id(runtime, book_id)
        if audio is None:
            return False
        sc_data = read_book_sidecar(audio)
        if sc_data and "progress" in sc_data:
            cleaned = {
                k: v
                for k, v in sc_data.items()
                if k not in {"progress", "sidecar_path", "subtitle_path", "epub_path", "cover_path"}
            }
            write_json(
                sidecar_path_for_audio(audio),
                cleaned,
                ensure_ascii=False,
                separators=(",", ":"),
                fsync=True,
            )
            return True
        return False

    if await asyncio.to_thread(_clear_sidecar):
        deleted = True
    return {"deleted": deleted}
