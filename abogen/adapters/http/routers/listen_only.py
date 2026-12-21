"""Ephemeral Listen-Only API endpoints (strictly RAM-only, zero storage)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from abogen.adapters.http.deps import get_runtime, no_store_headers
from abogen.application.ephemeral_reader import ListenOnlyLimitError
from abogen.domain.voice_profiles import resolve_web_effective_language

router = APIRouter(prefix="/api/listen-only", tags=["listen-only"])


class ListenOnlyChapterInput(BaseModel):
    title: str = ""
    text: str = ""


class CreateListenOnlyRequest(BaseModel):
    draft_id: Optional[str] = None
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
def create_listen_only_session(payload: CreateListenOnlyRequest, request: Request) -> Dict[str, Any]:
    runtime = get_runtime(request)
    title = payload.title
    author = payload.author
    chapters_input: List[Dict[str, Any]] = [
        {"title": ch.title, "text": ch.text} for ch in payload.chapters
    ]

    if payload.draft_id:
        draft = runtime.draft_service.get(payload.draft_id)
        if draft is None:
            raise HTTPException(status_code=404, detail="Draft not found")
        if not title:
            title = str(draft.metadata.get("title") or draft.original_filename or "Listen Only")
        if not author:
            author = str(draft.metadata.get("author") or "")
        if not chapters_input:
            for idx, ch in enumerate(draft.chapters):
                if not ch.enabled:
                    continue
                chapters_input.append(
                    {
                        "title": ch.title or f"Chapter {idx + 1}",
                        "text": ch.text,
                    }
                )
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
            use_gpu=bool(settings.get("use_gpu", True)),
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
