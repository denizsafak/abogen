"""Draft preparation endpoints (upload, path, text, studio edits, analysis, commit)."""

from __future__ import annotations

import os
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile

from abogen.adapters.http.routers.jobs import _to_job_response
from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import (
    CommitDraftRequest,
    CreatePathDraftRequest,
    CreateTextDraftRequest,
    DraftResponse,
    JobResponse,
    PreviewProcessedChaptersRequest,
    UpdateDraftRequest,
)
from abogen.adapters.http.security import get_ephemeral_upload_dir, resolve_allowed_path

router = APIRouter(prefix="/api/drafts", tags=["drafts"])

# Upload caps (override with ABOGEN_MAX_UPLOAD_MB / ABOGEN_MAX_COVER_MB).
def _env_cap_mb(name: str, default_mb: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "") or default_mb))
    except (TypeError, ValueError):
        return default_mb


_MAX_UPLOAD_BYTES = _env_cap_mb("ABOGEN_MAX_UPLOAD_MB", 2048) * 1024 * 1024
_MAX_COVER_BYTES = _env_cap_mb("ABOGEN_MAX_COVER_MB", 25) * 1024 * 1024


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


@router.get("")
def list_drafts(request: Request) -> dict:
    drafts = _get_runtime(request).draft_service.list_drafts()
    return {"drafts": [DraftResponse(**d.to_dict()) for d in drafts]}


@router.post("/upload", response_model=DraftResponse, status_code=201)
async def create_draft_from_upload(
    request: Request,
    file: UploadFile = File(...),
) -> DraftResponse:
    runtime = _get_runtime(request)
    raw_name = Path(file.filename or "upload.txt").name
    dest = get_ephemeral_upload_dir() / f"{uuid.uuid4().hex}_{raw_name}"
    # Stream to disk with a hard cap instead of loading the whole
    # upload into RAM; the temp file is removed on every failure path.
    dest.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        with dest.open("wb") as fh:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail="Uploaded file is too large",
                    )
                fh.write(chunk)
        draft = runtime.draft_service.create_from_path(
            dest,
            original_filename=raw_name,
            ephemeral_source=True,
        )
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise
    except ValueError as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(
            status_code=400, detail="Could not parse the uploaded file."
        ) from exc
    return DraftResponse(**draft.to_dict())


@router.post("/path", response_model=DraftResponse, status_code=201)
def create_draft_from_path(payload: CreatePathDraftRequest, request: Request) -> DraftResponse:
    runtime = _get_runtime(request)
    path = resolve_allowed_path(payload.path, runtime)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Source file not found")
    try:
        draft = runtime.draft_service.create_from_path(
            path,
            original_filename=payload.original_filename,
            options=payload.options,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return DraftResponse(**draft.to_dict())


@router.post("/text", response_model=DraftResponse, status_code=201)
def create_draft_from_text(payload: CreateTextDraftRequest, request: Request) -> DraftResponse:
    runtime = _get_runtime(request)
    if not payload.text.strip():
        raise HTTPException(status_code=400, detail="Text must not be empty")
    draft = runtime.draft_service.create_from_text(
        payload.text,
        title=payload.title,
        options=payload.options,
    )
    return DraftResponse(**draft.to_dict())


@router.get("/{draft_id}", response_model=DraftResponse)
def get_draft(draft_id: str, request: Request) -> DraftResponse:
    draft = _get_runtime(request).draft_service.get(draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    return DraftResponse(**draft.to_dict())


@router.patch("/{draft_id}", response_model=DraftResponse)
def update_draft(draft_id: str, payload: UpdateDraftRequest, request: Request) -> DraftResponse:
    patch: Dict[str, Any] = payload.model_dump(exclude_none=True)
    updated = _get_runtime(request).draft_service.update(draft_id, patch)
    if updated is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    return DraftResponse(**updated.to_dict())


@router.delete("/{draft_id}")
def delete_draft(draft_id: str, request: Request) -> dict:
    if not _get_runtime(request).draft_service.delete(draft_id):
        raise HTTPException(status_code=404, detail="Draft not found")
    return {"deleted": True}


@router.post("/{draft_id}/analyze-speakers", response_model=DraftResponse)
def analyze_draft_speakers(draft_id: str, request: Request) -> DraftResponse:
    runtime = _get_runtime(request)
    draft = runtime.draft_service.get(draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")

    from abogen.chunking import build_chunks_for_chapters
    from abogen.speaker_analysis import analyze_speakers

    chunks = draft.chunks
    if not chunks:
        level = "sentence" if draft.chunk_level == "sentence" else "paragraph"
        chunks = build_chunks_for_chapters(draft.chapters, level=level)

    threshold = int(runtime.settings_service.get_all().get("speaker_analysis_threshold", 3))
    analysis = analyze_speakers(draft.chapters, chunks, threshold=threshold)
    base = analysis.to_dict()
    stats = analysis.stats or {}
    analysis_dict = {
        **base,
        "explicit_assignments": int(stats.get("explicit_chunks", 0)),
        "unique_speaker_count": int(stats.get("unique_speakers", len(analysis.speakers))),
        "suggest_multi": int(stats.get("active_speakers", 0)) >= 2,
    }
    updated = runtime.draft_service.update(
        draft_id,
        {
            "chunks": chunks,
            "speaker_analysis": analysis_dict,
        },
    )
    return DraftResponse(**updated.to_dict())  # type: ignore[union-attr]


@router.post("/{draft_id}/analyze-entities", response_model=DraftResponse)
def analyze_draft_entities(draft_id: str, request: Request) -> DraftResponse:
    runtime = _get_runtime(request)
    draft = runtime.draft_service.get(draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")

    from abogen.entity_analysis import extract_entities

    lang = str(draft.options.get("language") or "en")
    result = extract_entities(draft.chapters, language=lang)
    summary = {
        "cache_key": result.cache_key,
        "model": result.model_name,
        "error": result.error,
        "people": [asdict(e) for e in result.people],
        "entities": [asdict(e) for e in result.entities],
        "stats": asdict(result.stats),
    }
    updated = runtime.draft_service.update(draft_id, {"entity_summary": summary})
    return DraftResponse(**updated.to_dict())  # type: ignore[union-attr]


@router.get("/{draft_id}/cover")
def get_draft_cover(draft_id: str, request: Request) -> Response:
    from abogen.domain.cover_image import safe_cover_media_type

    draft = _get_runtime(request).draft_service.get(draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Cover image not found")
    if draft.cover_bytes:
        return Response(
            content=draft.cover_bytes,
            media_type=safe_cover_media_type(
                draft.cover_image_mime, draft.cover_bytes
            ),
            headers={"Cache-Control": "no-store"},
        )
    if draft.cover_image_path:
        cover_path = Path(draft.cover_image_path)
        if cover_path.is_file():
            data = cover_path.read_bytes()
            return Response(
                content=data,
                media_type=safe_cover_media_type(draft.cover_image_mime, data),
                headers={"Cache-Control": "no-store"},
            )
    raise HTTPException(status_code=404, detail="Cover image not found")


@router.post("/{draft_id}/cover", response_model=DraftResponse)
async def upload_draft_cover(
    draft_id: str,
    request: Request,
    file: UploadFile = File(...),
) -> DraftResponse:
    runtime = _get_runtime(request)
    draft = runtime.draft_service.get(draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")

    ext = Path(file.filename or "cover.jpg").suffix.lower() or ".jpg"
    if ext not in {".jpg", ".jpeg", ".png", ".webp"}:
        raise HTTPException(status_code=400, detail="Unsupported cover format (use JPG, PNG, or WebP)")

    from abogen.domain.cover_image import sniff_cover_media_type

    cover_bytes = await file.read(_MAX_COVER_BYTES + 1)
    if len(cover_bytes) > _MAX_COVER_BYTES:
        raise HTTPException(status_code=413, detail="Cover image is too large")
    # The declared content type is caller-controlled and ignored; the
    # stored/served type comes from the bytes (stored-XSS prevention).
    mime = sniff_cover_media_type(cover_bytes)
    if mime is None:
        raise HTTPException(
            status_code=400,
            detail="Cover file is not a supported image (use JPG, PNG, or WebP)",
        )
    updated = runtime.draft_service.update(
        draft_id,
        {"cover_bytes": cover_bytes, "cover_image_path": None, "cover_image_mime": mime},
    )
    return DraftResponse(**updated.to_dict())  # type: ignore[union-attr]


@router.post("/{draft_id}/chapters/preview-processed")
def preview_processed_chapters(
    draft_id: str,
    payload: PreviewProcessedChaptersRequest,
    request: Request,
) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    draft = runtime.draft_service.get(draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")

    from abogen.domain.pronunciation import (
        apply_pronunciation_rules,
        compile_pronunciation_rules,
        merge_pronunciation_overrides,
    )
    from abogen.kokoro_text_normalization import normalize_for_pipeline

    class _DraftPronProxy:
        language = str(draft.options.get("language") or "en-US")
        voice = str(draft.options.get("voice") or "")
        speakers = draft.speakers
        manual_overrides = list(draft.manual_overrides or [])
        pronunciation_overrides = list(draft.pronunciation_overrides or [])

    try:
        merged = merge_pronunciation_overrides(_DraftPronProxy())
        rules = compile_pronunciation_rules(merged)
    except Exception:
        rules = []

    def _clean(raw_text: str) -> str:
        text = raw_text or ""
        if rules:
            try:
                text = apply_pronunciation_rules(text, rules)
            except Exception:
                pass
        try:
            text = normalize_for_pipeline(text)
        except Exception:
            pass
        return text

    speed = max(0.5, float(draft.options.get("speed") or 1.0))
    chapters_out = []
    for idx, ch in enumerate(draft.chapters):
        if payload.chapter_index is not None and idx != payload.chapter_index:
            continue
        raw = payload.text if (payload.chapter_index is not None and payload.text is not None) else str(ch.get("text") or "")
        processed = _clean(raw)
        word_count = len(processed.split())
        est_sec = round(len(processed) / (15.0 * speed), 1)
        chapters_out.append(
            {
                "id": ch.get("id") or f"ch_{idx + 1}",
                "index": idx,
                "raw_text": raw,
                "processed_text": processed,
                "word_count": word_count,
                "estimated_seconds": est_sec,
            }
        )
    return {"chapters": chapters_out}


@router.post("/{draft_id}/commit", response_model=JobResponse, status_code=201)
def commit_draft(
    draft_id: str,
    request: Request,
    payload: CommitDraftRequest = CommitDraftRequest(),
) -> JobResponse:
    runtime = _get_runtime(request)
    try:
        overrides = dict(payload.overrides or {})
        base_settings = runtime.settings_service.get_all()
        if not runtime.local_machine:
            # Remote mode: every possible source of the commit output
            # folder (request overrides, draft options, saved settings)
            # must stay inside the operator's filesystem jail, and the
            # host Desktop is not a writable target.
            draft_for_check = runtime.draft_service.get(draft_id)
            draft_options = (
                dict(draft_for_check.options or {})
                if draft_for_check is not None
                else {}
            )
            save_modes = {
                str(overrides.get("save_mode") or ""),
                str(draft_options.get("save_mode") or ""),
                str(base_settings.get("save_mode") or ""),
            }
            if "save_to_desktop" in save_modes and (
                overrides.get("save_mode") == "save_to_desktop"
                or draft_options.get("save_mode") == "save_to_desktop"
                or (
                    not overrides.get("save_mode")
                    and not draft_options.get("save_mode")
                    and base_settings.get("save_mode") == "save_to_desktop"
                )
            ):
                raise HTTPException(
                    status_code=403,
                    detail="save_to_desktop is not available in remote mode",
                )
            for source in (overrides, draft_options, base_settings):
                for key in ("output_folder", "default_output_folder"):
                    candidate = source.get(key)
                    if candidate:
                        resolve_allowed_path(str(candidate), runtime)
        if not overrides.get("output_folder") and overrides.get("save_mode", base_settings.get("save_mode")) == "save_next_to_input":
            # Ensure browser uploads also respect runtime.outputs_dir when user has no output/book folder configured
            if not base_settings.get("default_output_folder") and not (base_settings.get("book_folders") or []):
                draft_check = runtime.draft_service.get(draft_id)
                if draft_check is not None and draft_check.ephemeral_source_path is not None:
                    overrides["save_mode"] = "choose_output_folder"
                    overrides["output_folder"] = str(runtime.outputs_dir)
        job = runtime.draft_service.commit(
            draft_id,
            runtime.job_manager,
            request_overrides=overrides,
            base_settings=base_settings,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _to_job_response(job)
