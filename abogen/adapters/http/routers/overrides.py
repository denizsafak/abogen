"""Pronunciation overrides and normalization preview endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import (
    NormalizationPreviewRequest,
    PronunciationOverrideCreate,
)
from abogen.kokoro_text_normalization import normalize_for_pipeline
from abogen.normalization_settings import build_apostrophe_config
from abogen.pronunciation_store import (
    all_overrides,
    delete_override,
    get_override_stats,
    save_override,
)

router = APIRouter(tags=["overrides"])


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


@router.get("/api/overrides/pronunciations")
def list_pronunciations(language: str = Query(default="en")) -> dict:
    return {
        "language": language,
        "overrides": all_overrides(language),
        "stats": get_override_stats(language),
    }


@router.post("/api/overrides/pronunciations", status_code=201)
def upsert_pronunciation(payload: PronunciationOverrideCreate) -> dict:
    token = payload.token.strip()
    if not token:
        raise HTTPException(status_code=400, detail="Token is required")
    entry = save_override(
        token=token,
        pronunciation=payload.pronunciation.strip(),
        voice=(payload.voice or "").strip() or None,
        language=payload.language,
        notes=payload.notes,
        context=payload.context,
    )
    return {"override": entry}


@router.delete("/api/overrides/pronunciations")
def remove_pronunciation(
    token: str = Query(...),
    language: str = Query(default="en"),
) -> dict:
    if not token.strip():
        raise HTTPException(status_code=400, detail="Token is required")
    delete_override(language=language, token=token.strip())
    return {"deleted": True}


@router.post("/api/normalization/preview")
def preview_normalization(payload: NormalizationPreviewRequest, request: Request) -> dict:
    if not payload.text.strip():
        raise HTTPException(status_code=400, detail="Sample text is required")
    settings = _get_runtime(request).settings_service.get_all()
    apostrophe_cfg = build_apostrophe_config(settings=settings)
    try:
        normalized_text = normalize_for_pipeline(
            payload.text,
            config=apostrophe_cfg,
            settings=settings,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"text": payload.text, "normalized_text": normalized_text}
