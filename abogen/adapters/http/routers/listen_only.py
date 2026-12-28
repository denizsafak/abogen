"""Ephemeral Listen-Only API endpoints (strictly RAM-only, zero storage)."""

from __future__ import annotations

import os
import uuid
from functools import partial
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from abogen.adapters.http.deps import get_runtime, no_store_headers
from abogen.adapters.http.routers.progress import _library_roots
from abogen.adapters.http.security import get_ephemeral_upload_dir, resolve_allowed_path
from abogen.application.book_sidecar import read_book_sidecar
from abogen.application.draft_service import analyze_source
from abogen.application.ephemeral_reader import ListenOnlyLimitError
from abogen.domain.path_utils import is_path_within
from abogen.domain.voice_profiles import resolve_web_effective_language

router = APIRouter(prefix="/api/listen-only", tags=["listen-only"])


from abogen.adapters.http.uploads import env_cap_mb as _env_cap_mb
from abogen.adapters.http.uploads import stream_upload_to_path as _stream_upload_to_path

_MAX_UPLOAD_BYTES = _env_cap_mb("ABOGEN_MAX_UPLOAD_MB", 2048) * 1024 * 1024


def _word_substitutions_from_settings(settings: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "enabled": bool(settings.get("word_substitutions_enabled", False)),
        "substitutions_list": str(settings.get("word_substitutions_list") or ""),
        "case_sensitive": bool(settings.get("case_sensitive_substitutions", False)),
        "replace_caps": bool(settings.get("replace_all_caps", False)),
        "replace_numerals": bool(settings.get("replace_numerals", False)),
        "fix_punctuation": bool(settings.get("fix_nonstandard_punctuation", False)),
    }


def _extract_chapters_from_dicts(raw_chapters: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Build listen-only chapter entries from dict chapter lists, falling back if none enabled."""
    enabled_entries: List[Dict[str, Any]] = []
    all_non_empty: List[Dict[str, Any]] = []
    for idx, ch in enumerate(raw_chapters):
        text = str(ch.get("text") or "")
        entry = {
            "title": str(ch.get("title") or f"Chapter {idx + 1}"),
            "text": text,
        }
        if text.strip():
            all_non_empty.append(entry)
        if ch.get("enabled", True) and text.strip():
            enabled_entries.append(entry)
    return enabled_entries if enabled_entries else all_non_empty


class ListenOnlyChapterInput(BaseModel):
    title: str = ""
    text: str = ""


class CreateListenOnlyRequest(BaseModel):
    draft_id: Optional[str] = None
    source_path: Optional[str] = None
    title: str = ""
    author: str = ""
    chapters: List[ListenOnlyChapterInput] = Field(default_factory=list)
    text: str = ""
    tts_provider: str = "kokoro"
    tts_model: str = ""
    voice: str = "af_heart"
    language: Optional[str] = None
    speed: float = 1.0
    supertonic_total_steps: int = 8
    auto_start: bool = True
    start_sentence_id: Optional[int] = None


class CursorSeekRequest(BaseModel):
    chapter_index: Optional[int] = None
    sentence_index: Optional[int] = None
    sentence_id: Optional[int] = None
    paused: Optional[bool] = None


class PauseRequest(BaseModel):
    paused: bool = True


class UpdateListenOnlySettingsRequest(BaseModel):
    tts_provider: Optional[str] = None
    tts_model: Optional[str] = None
    voice: Optional[str] = None
    language: Optional[str] = None
    speed: Optional[float] = None
    supertonic_total_steps: Optional[int] = None


@router.post("/sessions", status_code=201)
async def create_listen_only_session(
    payload: CreateListenOnlyRequest, request: Request
) -> Dict[str, Any]:
    runtime = get_runtime(request)
    title = payload.title
    author = payload.author
    chapters_input: List[Dict[str, Any]] = [
        {"title": ch.title, "text": ch.text} for ch in payload.chapters
    ]
    session_source_path: Optional[str] = None
    session_book_id: Optional[str] = None
    start_cursor_index = int(payload.start_sentence_id) if payload.start_sentence_id is not None else 0

    if payload.draft_id:
        draft = runtime.draft_service.get(payload.draft_id)
        if draft is None:
            raise HTTPException(status_code=404, detail="Draft not found")
        if draft.is_subtitle or draft.is_timestamp_text:
            raise HTTPException(
                status_code=400,
                detail="Subtitle files cannot be opened in Live Read mode. Use Create to convert subtitles.",
            )
        tags = draft.metadata_tags or {}
        if not title:
            title = str(tags.get("title") or draft.original_filename or "Listen Only")
        if not author:
            author = str(
                tags.get("artist")
                or tags.get("album_artist")
                or tags.get("author")
                or ""
            )
        if not chapters_input:
            chapters_input = _extract_chapters_from_dicts(draft.chapters)
    elif payload.source_path:
        path = resolve_allowed_path(payload.source_path, runtime)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Source file not found")
        try:
            analysis = await run_in_threadpool(analyze_source, path)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if analysis.is_subtitle or analysis.is_timestamp_text:
            raise HTTPException(
                status_code=400,
                detail="Subtitle files cannot be opened in Live Read mode. Use Create to convert subtitles.",
            )
        tags = analysis.metadata or {}
        if not title:
            title = str(tags.get("title") or path.stem or "Listen Only")
        if not author:
            author = str(
                tags.get("artist")
                or tags.get("album_artist")
                or tags.get("author")
                or ""
            )
        if not chapters_input:
            chapters_input = _extract_chapters_from_dicts(analysis.chapters)
        roots = _library_roots(runtime)
        if any(is_path_within(path, root) for root in roots):
            session_book_id = f"src:{path}"
            session_source_path = str(path) if runtime.local_machine else path.name
            if payload.start_sentence_id is None:
                saved_prog: Optional[Dict[str, Any]] = None
                sidecar = await run_in_threadpool(read_book_sidecar, path)
                if sidecar and isinstance(sidecar.get("progress"), dict):
                    saved_prog = sidecar.get("progress")
                if saved_prog is None:
                    with runtime.ephemeral_progress_lock:
                        eph = runtime.ephemeral_progress.get(session_book_id)
                        if isinstance(eph, dict):
                            saved_prog = eph
                if saved_prog and not bool(saved_prog.get("completed", False)):
                    cue_idx = saved_prog.get("cue_index")
                    if isinstance(cue_idx, int) and cue_idx > 0:
                        start_cursor_index = cue_idx
    elif not chapters_input and payload.text.strip():
        chapters_input = [{"title": title or "Chapter 1", "text": payload.text}]

    if not chapters_input:
        raise HTTPException(status_code=400, detail="No chapter text provided for Listen Only")

    settings = runtime.settings_service.get_all()
    effective_language = resolve_web_effective_language(
        payload.language,
        settings.get("language"),
    )
    try:
        session = runtime.ephemeral_reader.create_session(
            title=title or "Listen Only",
            author=author,
            chapters=chapters_input,
            tts_provider=payload.tts_provider,
            tts_model=payload.tts_model,
            voice=payload.voice,
            language=effective_language,
            speed=payload.speed,
            supertonic_total_steps=payload.supertonic_total_steps,
            auto_start=payload.auto_start,
            use_gpu=True if settings.get("use_gpu") is None else bool(settings.get("use_gpu")),
            replace_single_newlines=(
                True
                if settings.get("replace_single_newlines") is None
                else bool(settings.get("replace_single_newlines"))
            ),
            word_substitutions=_word_substitutions_from_settings(settings),
            normalize_chapter_opening_caps=bool(
                settings.get("normalize_chapter_opening_caps", True)
            ),
            source_path=session_source_path,
            book_id=session_book_id,
            start_cursor_index=start_cursor_index,
        )
    except ListenOnlyLimitError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return session.to_manifest()


@router.post("/upload", status_code=201)
async def upload_listen_only_session(
    request: Request,
    file: UploadFile = File(...),
    tts_provider: str = Form("kokoro"),
    tts_model: str = Form(""),
    voice: str = Form("af_heart"),
    language: Optional[str] = Form(None),
    speed: float = Form(1.0),
    supertonic_total_steps: int = Form(8),
    auto_start: bool = Form(True),
) -> Dict[str, Any]:
    """Parse an uploaded book strictly into a RAM-only Listen-Only session.

    The temporary upload file is always unlinked in ``finally`` so zero user
    files remain on disk.
    """
    runtime = get_runtime(request)
    raw_name = Path(file.filename or "upload.txt").name
    dest = get_ephemeral_upload_dir() / f"listen_{uuid.uuid4().hex}_{raw_name}"
    try:
        await _stream_upload_to_path(file, dest, _MAX_UPLOAD_BYTES)
        try:
            analysis = await run_in_threadpool(analyze_source, dest)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=400, detail="Could not parse the uploaded file."
            ) from exc
    finally:
        dest.unlink(missing_ok=True)

    if analysis.is_subtitle or analysis.is_timestamp_text:
        raise HTTPException(
            status_code=400,
            detail="Subtitle files cannot be opened in Live Read mode. Use Create to convert subtitles.",
        )

    chapters_input = _extract_chapters_from_dicts(analysis.chapters)
    if not chapters_input:
        raise HTTPException(status_code=400, detail="No readable text found in file")

    tags = analysis.metadata or {}
    raw_stem = Path(raw_name).stem
    meta_title = str(tags.get("title") or "").strip()
    title = (
        meta_title
        if meta_title and meta_title != dest.stem
        else (raw_stem or "Listen Only")
    )
    author = str(
        tags.get("artist")
        or tags.get("album_artist")
        or tags.get("author")
        or ""
    )

    settings = runtime.settings_service.get_all()
    effective_language = resolve_web_effective_language(
        language,
        settings.get("language"),
    )
    try:
        session = runtime.ephemeral_reader.create_session(
            title=title,
            author=author,
            chapters=chapters_input,
            tts_provider=tts_provider,
            tts_model=tts_model,
            voice=voice,
            language=effective_language,
            speed=speed,
            supertonic_total_steps=supertonic_total_steps,
            auto_start=auto_start,
            use_gpu=True if settings.get("use_gpu") is None else bool(settings.get("use_gpu")),
            replace_single_newlines=(
                True
                if settings.get("replace_single_newlines") is None
                else bool(settings.get("replace_single_newlines"))
            ),
            word_substitutions=_word_substitutions_from_settings(settings),
            normalize_chapter_opening_caps=bool(
                settings.get("normalize_chapter_opening_caps", True)
            ),
        )
    except ListenOnlyLimitError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return session.to_manifest()


@router.get("/sessions/{session_id}")
def get_listen_only_session(session_id: str, request: Request) -> Dict[str, Any]:
    session = get_runtime(request).ephemeral_reader.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Listen-only session not found")
    return session.to_manifest()


@router.post("/sessions/{session_id}/cursor")
@router.post("/sessions/{session_id}/seek")
def seek_listen_only_session(
    session_id: str,
    payload: CursorSeekRequest,
    request: Request,
) -> Dict[str, Any]:
    target_sentence = (
        payload.sentence_id if payload.sentence_id is not None else payload.sentence_index
    )
    session = get_runtime(request).ephemeral_reader.seek(
        session_id,
        chapter_index=payload.chapter_index,
        sentence_id=target_sentence,
        paused=payload.paused,
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Listen-only session not found")
    return session.to_manifest()


@router.post("/sessions/{session_id}/pause")
def pause_listen_only_session(
    session_id: str,
    payload: PauseRequest,
    request: Request,
) -> Dict[str, Any]:
    session = get_runtime(request).ephemeral_reader.pause(session_id, paused=payload.paused)
    if session is None:
        raise HTTPException(status_code=404, detail="Listen-only session not found")
    return session.to_manifest()


@router.patch("/sessions/{session_id}/config")
@router.patch("/sessions/{session_id}/settings")
def update_listen_only_settings(
    session_id: str,
    payload: UpdateListenOnlySettingsRequest,
    request: Request,
) -> Dict[str, Any]:
    session = get_runtime(request).ephemeral_reader.update_settings(
        session_id,
        tts_provider=payload.tts_provider,
        tts_model=payload.tts_model,
        voice=payload.voice,
        language=payload.language,
        speed=payload.speed,
        supertonic_total_steps=payload.supertonic_total_steps,
    )
    if session is None:
        raise HTTPException(status_code=404, detail="Listen-only session not found")
    return session.to_manifest()


@router.get("/sessions/{session_id}/audio/{sentence_id}")
@router.get("/sessions/{session_id}/audio/{chapter_index}/{sentence_id}")
def get_listen_only_sentence_audio(
    session_id: str,
    sentence_id: int,
    request: Request,
    chapter_index: Optional[int] = None,
) -> Response:
    del chapter_index
    wav_bytes = get_runtime(request).ephemeral_reader.get_sentence_audio(session_id, sentence_id)
    if wav_bytes is None:
        raise HTTPException(status_code=404, detail="Sentence audio not ready")
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers=no_store_headers(),
    )


@router.delete("/sessions/{session_id}")
def close_listen_only_session(session_id: str, request: Request) -> Dict[str, Any]:
    closed = get_runtime(request).ephemeral_reader.close_session(session_id)
    if not closed:
        return {"closed": False}
    return {"closed": True}
