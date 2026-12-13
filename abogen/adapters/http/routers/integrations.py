"""Integrations endpoints (Calibre OPDS, Audiobookshelf, LLM)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query, Request

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import (
    AudiobookshelfTestRequest,
    CalibreImportRequest,
    CalibreTestRequest,
    DraftResponse,
    LLMModelsRequest,
    LLMPreviewRequest,
)
from abogen.adapters.http.security import get_ephemeral_upload_dir
from abogen.domain.metadata_overrides import normalize_opds_metadata
from abogen.domain.url_guard import same_origin, strip_userinfo
from abogen.integrations.audiobookshelf import AudiobookshelfClient, AudiobookshelfConfig
from abogen.integrations.calibre_opds import CalibreOPDSClient, CalibreOPDSError
from abogen.kokoro_text_normalization import normalize_for_pipeline
from abogen.llm_client import LLMClientError, list_models
from abogen.normalization_settings import apply_overrides, build_apostrophe_config, build_llm_configuration

router = APIRouter(prefix="/api/integrations", tags=["integrations"])


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def _safe_detail(exc: Exception) -> str:
    """Error text safe to return: userinfo stripped, length capped."""
    return strip_userinfo(str(exc))[:300] or "Request failed"


def _require_saved_secret_origin(base_url: str, saved_base_url: str) -> None:
    """Refuse to attach a saved credential to a different origin.

    Test endpoints accept a caller-supplied ``base_url``; falling back
    to the stored secret for a URL the operator did not configure
    would send that secret to an arbitrary server (credential theft).
    An explicitly entered secret may be used with any URL - it is the
    caller's own credential for that server.
    """
    if saved_base_url and not same_origin(base_url, saved_base_url):
        raise HTTPException(
            status_code=400,
            detail=(
                "Saved credentials can only be used with the configured "
                "server URL. Enter the credential explicitly to test a "
                "different server."
            ),
        )


@router.get("/calibre/feed")
def calibre_feed(
    request: Request,
    href: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    letter: Optional[str] = Query(default=None),
) -> dict:
    runtime = _get_runtime(request)
    calibre_cfg = runtime.settings_service.get_all().get("integrations", {}).get("calibre_opds", {})
    base_url = str(calibre_cfg.get("base_url") or "").strip()
    if not base_url:
        raise HTTPException(status_code=400, detail="Calibre OPDS base URL is not configured")

    try:
        client = CalibreOPDSClient(
            base_url=base_url,
            username=calibre_cfg.get("username"),
            password=calibre_cfg.get("password"),
            verify=bool(calibre_cfg.get("verify_ssl", True)),
        )
        if letter:
            feed = client.browse_letter(letter, start_href=href)
        elif q:
            feed = client.search(q, start_href=href)
        else:
            feed = client.fetch_feed(href)
    except CalibreOPDSError as exc:
        raise HTTPException(status_code=502, detail=_safe_detail(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=_safe_detail(exc)) from exc

    return {"feed": feed.to_dict(), "href": href or "", "query": q or ""}


@router.post("/calibre/test")
def calibre_test(payload: CalibreTestRequest, request: Request) -> dict:
    runtime = _get_runtime(request)
    saved = runtime.settings_service.get_all().get("integrations", {}).get("calibre_opds", {})
    base_url = (payload.base_url or saved.get("base_url") or "").strip()
    if not base_url:
        raise HTTPException(status_code=400, detail="Base URL is required")
    password = payload.password
    if (not password) and payload.use_saved_password:
        _require_saved_secret_origin(base_url, str(saved.get("base_url") or ""))
        password = saved.get("password")

    try:
        client = CalibreOPDSClient(
            base_url=base_url,
            username=payload.username if payload.username is not None else saved.get("username"),
            password=password,
            verify=payload.verify_ssl,
            timeout=10.0,
        )
        client.fetch_feed()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=_safe_detail(exc)) from exc
    return {"success": True, "message": "Connection successful."}


@router.post("/calibre/import", response_model=DraftResponse, status_code=201)
def calibre_import(payload: CalibreImportRequest, request: Request) -> DraftResponse:
    runtime = _get_runtime(request)
    href = payload.href.strip()
    if not href:
        raise HTTPException(status_code=400, detail="Download href is required")
    calibre_cfg = runtime.settings_service.get_all().get("integrations", {}).get("calibre_opds", {})
    base_url = str(calibre_cfg.get("base_url") or "").strip()
    if not base_url:
        raise HTTPException(status_code=400, detail="Calibre OPDS base URL is not configured")

    try:
        client = CalibreOPDSClient(
            base_url=base_url,
            username=calibre_cfg.get("username"),
            password=calibre_cfg.get("password"),
            verify=bool(calibre_cfg.get("verify_ssl", True)),
        )
        resource = client.download(href)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=_safe_detail(exc)) from exc

    filename = Path(resource.filename or f"{uuid.uuid4().hex}.epub").name
    dest = get_ephemeral_upload_dir() / f"{uuid.uuid4().hex}_{filename}"
    dest.write_bytes(resource.content)
    try:
        draft = runtime.draft_service.create_from_path(
            dest,
            original_filename=filename,
            ephemeral_source=True,
        )
    except ValueError as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=_safe_detail(exc)) from exc
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(
            status_code=400, detail="Could not parse the downloaded file."
        ) from exc
    if payload.metadata:
        overrides = normalize_opds_metadata(payload.metadata)
        if overrides:
            draft = runtime.draft_service.update(draft.id, {"metadata_tags": overrides}) or draft
    return DraftResponse(**draft.to_dict())


@router.post("/audiobookshelf/test")
def audiobookshelf_test(payload: AudiobookshelfTestRequest, request: Request) -> dict:
    runtime = _get_runtime(request)
    saved = runtime.settings_service.get_all().get("integrations", {}).get("audiobookshelf", {})
    base_url = (payload.base_url or saved.get("base_url") or "").strip()
    api_token = (payload.api_token or "").strip()
    if not api_token and payload.use_saved_token:
        _require_saved_secret_origin(base_url, str(saved.get("base_url") or ""))
        api_token = str(saved.get("api_token") or "").strip()
    if not base_url or not api_token:
        raise HTTPException(status_code=400, detail="Base URL and API token are required")
    try:
        client = AudiobookshelfClient(AudiobookshelfConfig(base_url=base_url, api_token=api_token))
        client.get_libraries()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=_safe_detail(exc)) from exc
    return {"success": True, "message": "Connection successful."}


@router.post("/audiobookshelf/folders")
def audiobookshelf_folders(payload: AudiobookshelfTestRequest, request: Request) -> dict:
    runtime = _get_runtime(request)
    saved = runtime.settings_service.get_all().get("integrations", {}).get("audiobookshelf", {})
    base_url = (payload.base_url or saved.get("base_url") or "").strip()
    api_token = (payload.api_token or "").strip()
    if not api_token and payload.use_saved_token:
        _require_saved_secret_origin(base_url, str(saved.get("base_url") or ""))
        api_token = str(saved.get("api_token") or "").strip()
    library_id = (payload.library_id or saved.get("library_id") or "").strip()
    if not base_url or not api_token or not library_id:
        raise HTTPException(status_code=400, detail="Base URL, API token, and library ID are required")
    try:
        client = AudiobookshelfClient(
            AudiobookshelfConfig(base_url=base_url, api_token=api_token, library_id=library_id)
        )
        folders = client.list_folders()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=_safe_detail(exc)) from exc
    return {"folders": folders}


@router.get("/llm/status")
def llm_status(request: Request) -> dict:
    from abogen.domain.settings_core import llm_state

    return llm_state(_get_runtime(request).settings_service.get_all())


def _record_llm_result(
    runtime: AppRuntime,
    settings: Dict[str, Any],
    *,
    ok: bool,
    message: str,
) -> None:
    from abogen.domain.settings_core import record_llm_test

    try:
        runtime.settings_service.update(
            record_llm_test(settings, ok=ok, message=message)
        )
    except Exception:
        # The connection result is useful but must never fail the request.
        pass


@router.post("/llm/models")
def llm_models(payload: LLMModelsRequest, request: Request) -> dict:
    runtime = _get_runtime(request)
    settings = runtime.settings_service.get_all()
    base_url = (payload.base_url or settings.get("llm_base_url") or "").strip()
    if not base_url:
        raise HTTPException(status_code=400, detail="LLM base URL is required")
    explicit_key = payload.api_key or payload.api_token or ""
    api_key = explicit_key or settings.get("llm_api_key") or ""
    if not explicit_key and api_key:
        _require_saved_secret_origin(
            base_url, str(settings.get("llm_base_url") or "")
        )
    timeout = payload.timeout or float(settings.get("llm_timeout") or 30.0)
    merged = apply_overrides(
        settings,
        {"llm_base_url": base_url, "llm_api_key": api_key, "llm_timeout": timeout},
    )
    try:
        models = list_models(build_llm_configuration(merged))
    except LLMClientError as exc:
        _record_llm_result(runtime, merged, ok=False, message=_safe_detail(exc))
        raise HTTPException(status_code=400, detail=_safe_detail(exc)) from exc
    _record_llm_result(
        runtime,
        merged,
        ok=True,
        message=f"Connected. {len(models)} model(s) available.",
    )
    return {"models": models}


@router.post("/llm/preview")
def llm_preview(payload: LLMPreviewRequest, request: Request) -> dict:
    if not payload.text.strip():
        raise HTTPException(status_code=400, detail="Text is required")
    runtime = _get_runtime(request)
    settings = runtime.settings_service.get_all()
    preview_base_url = (payload.base_url or settings.get("llm_base_url") or "").strip()
    if payload.api_key is None:
        _require_saved_secret_origin(
            preview_base_url, str(settings.get("llm_base_url") or "")
        )
    overrides: Dict[str, Any] = {
        "llm_base_url": preview_base_url,
        "llm_api_key": payload.api_key if payload.api_key is not None else settings.get("llm_api_key", ""),
        "llm_model": (payload.model or settings.get("llm_model") or "").strip(),
        "llm_prompt": payload.prompt or settings.get("llm_prompt"),
        "llm_context_mode": payload.context_mode or settings.get("llm_context_mode"),
        "llm_timeout": payload.timeout or float(settings.get("llm_timeout") or 30.0),
        "normalization_apostrophe_mode": "llm",
    }
    merged = apply_overrides(settings, overrides)
    if not merged.get("llm_base_url") or not merged.get("llm_model"):
        raise HTTPException(status_code=400, detail="LLM base URL and model are required")
    try:
        normalized_text = normalize_for_pipeline(
            payload.text,
            config=build_apostrophe_config(settings=merged),
            settings=merged,
        )
    except LLMClientError as exc:
        _record_llm_result(runtime, merged, ok=False, message=_safe_detail(exc))
        raise HTTPException(status_code=400, detail=_safe_detail(exc)) from exc
    _record_llm_result(
        runtime,
        merged,
        ok=True,
        message="The endpoint answered an AI cleanup preview.",
    )
    return {"text": payload.text, "normalized_text": normalized_text}
