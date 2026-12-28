"""Integrations endpoints (Calibre OPDS, Audiobookshelf, LLM)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query, Request

from abogen.adapters.http.deps import get_runtime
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
from abogen.application.settings_service import _is_masked_placeholder, is_env_reference
from abogen.domain.metadata_overrides import normalize_opds_metadata
from abogen.domain.url_guard import same_origin, strip_userinfo
from abogen.integrations.audiobookshelf import AudiobookshelfClient, AudiobookshelfConfig
from abogen.integrations.calibre_opds import CalibreOPDSClient, CalibreOPDSError
from abogen.domain.normalization.kokoro_text_normalization import normalize_for_pipeline
from abogen.integrations.llm import LLMClientError, list_models
from abogen.domain.normalization.normalization_settings import apply_overrides, build_apostrophe_config, build_llm_configuration

router = APIRouter(prefix="/api/integrations", tags=["integrations"])


def _safe_detail(exc: Exception) -> str:
    """Error text safe to return: userinfo stripped, length capped."""
    return strip_userinfo(str(exc))[:300] or "Request failed"


def _require_saved_secret_origin(base_url: str, saved_base_url: str) -> None:
    """Refuse to attach a saved credential to a different origin.

    Test endpoints accept a caller-supplied ``base_url``; falling back
    to the stored secret for a URL the operator did not configure
    would send that secret to an arbitrary server (credential theft).
    A saved secret with no configured origin is treated as unsafe to
    reuse. An explicitly entered secret may be used with any URL - it is
    the caller's own credential for that server.
    """
    saved = (saved_base_url or "").strip()
    if not saved or not same_origin(base_url, saved):
        raise HTTPException(
            status_code=400,
            detail=(
                "Saved credentials can only be used with the configured "
                "server URL. Enter the credential explicitly to test a "
                "different server."
            ),
        )


def _reject_env_reference(value: Any, field: str) -> None:
    if is_env_reference(value):
        raise HTTPException(
            status_code=400,
            detail=(
                f"{field} cannot be an environment variable reference. "
                "Enter a literal credential for this request."
            ),
        )


@router.get("/calibre/feed")
def calibre_feed(
    request: Request,
    href: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    letter: Optional[str] = Query(default=None),
) -> dict:
    runtime = get_runtime(request)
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
    runtime = get_runtime(request)
    saved = runtime.settings_service.get_all().get("integrations", {}).get("calibre_opds", {})
    base_url = (payload.base_url or saved.get("base_url") or "").strip()
    if not base_url:
        raise HTTPException(status_code=400, detail="Base URL is required")
    _reject_env_reference(payload.password, "Calibre password")
    saved_password = str(saved.get("password") or "").strip()
    raw_password = (payload.password or "").strip()
    password = "" if _is_masked_placeholder(raw_password) else raw_password
    if (not password) and payload.use_saved_password and saved_password:
        _require_saved_secret_origin(base_url, str(saved.get("base_url") or ""))
        password = saved_password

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
    runtime = get_runtime(request)
    href = payload.href.strip()
    if not href:
        raise HTTPException(status_code=400, detail="Download href is required")
    calibre_cfg = runtime.settings_service.get_all().get("integrations", {}).get("calibre_opds", {})
    base_url = str(calibre_cfg.get("base_url") or "").strip()
    if not base_url:
        raise HTTPException(status_code=400, detail="Calibre OPDS base URL is not configured")

    tmp_dest = get_ephemeral_upload_dir() / f"{uuid.uuid4().hex}.download"
    try:
        client = CalibreOPDSClient(
            base_url=base_url,
            username=calibre_cfg.get("username"),
            password=calibre_cfg.get("password"),
            verify=bool(calibre_cfg.get("verify_ssl", True)),
        )
        filename_raw, _mime = client.download_to_file(href, tmp_dest)
    except Exception as exc:
        tmp_dest.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail=_safe_detail(exc)) from exc

    filename = Path(filename_raw or f"{uuid.uuid4().hex}.epub").name
    dest = get_ephemeral_upload_dir() / f"{uuid.uuid4().hex}_{filename}"
    try:
        tmp_dest.replace(dest)
    except OSError:
        tmp_dest.unlink(missing_ok=True)
        raise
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
    from abogen.adapters.http.routers.drafts import _serialize_draft

    return _serialize_draft(draft, runtime)


@router.post("/audiobookshelf/test")
def audiobookshelf_test(payload: AudiobookshelfTestRequest, request: Request) -> dict:
    runtime = get_runtime(request)
    saved = runtime.settings_service.get_all().get("integrations", {}).get("audiobookshelf", {})
    base_url = (payload.base_url or saved.get("base_url") or "").strip()
    raw_token = (payload.api_token or "").strip()
    api_token = "" if _is_masked_placeholder(raw_token) else raw_token
    _reject_env_reference(api_token, "Audiobookshelf API token")
    saved_token = str(saved.get("api_token") or "").strip()
    if not api_token and payload.use_saved_token and saved_token:
        _require_saved_secret_origin(base_url, str(saved.get("base_url") or ""))
        api_token = saved_token
    if not base_url or not api_token:
        raise HTTPException(status_code=400, detail="Base URL and API token are required")
    verify_ssl = (
        bool(payload.verify_ssl)
        if payload.verify_ssl is not None
        else bool(saved.get("verify_ssl", True))
    )
    try:
        client = AudiobookshelfClient(
            AudiobookshelfConfig(base_url=base_url, api_token=api_token, verify_ssl=verify_ssl)
        )
        client.get_libraries()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=_safe_detail(exc)) from exc
    return {"success": True, "message": "Connection successful."}


@router.post("/audiobookshelf/folders")
def audiobookshelf_folders(payload: AudiobookshelfTestRequest, request: Request) -> dict:
    runtime = get_runtime(request)
    saved = runtime.settings_service.get_all().get("integrations", {}).get("audiobookshelf", {})
    base_url = (payload.base_url or saved.get("base_url") or "").strip()
    raw_token = (payload.api_token or "").strip()
    api_token = "" if _is_masked_placeholder(raw_token) else raw_token
    _reject_env_reference(api_token, "Audiobookshelf API token")
    saved_token = str(saved.get("api_token") or "").strip()
    if not api_token and payload.use_saved_token and saved_token:
        _require_saved_secret_origin(base_url, str(saved.get("base_url") or ""))
        api_token = saved_token
    library_id = (payload.library_id or saved.get("library_id") or "").strip()
    if not base_url or not api_token or not library_id:
        raise HTTPException(status_code=400, detail="Base URL, API token, and library ID are required")
    verify_ssl = (
        bool(payload.verify_ssl)
        if payload.verify_ssl is not None
        else bool(saved.get("verify_ssl", True))
    )
    try:
        client = AudiobookshelfClient(
            AudiobookshelfConfig(
                base_url=base_url,
                api_token=api_token,
                library_id=library_id,
                verify_ssl=verify_ssl,
            )
        )
        folders = client.list_folders()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=_safe_detail(exc)) from exc
    return {"folders": folders}


@router.get("/llm/status")
def llm_status(request: Request) -> dict:
    from abogen.domain.settings_core import llm_state

    return llm_state(get_runtime(request).settings_service.get_all())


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
    runtime = get_runtime(request)
    settings = runtime.settings_service.get_all()
    base_url = (payload.base_url or settings.get("llm_base_url") or "").strip()
    if not base_url:
        raise HTTPException(status_code=400, detail="LLM base URL is required")
    raw_key = payload.api_key or payload.api_token or ""
    explicit_key = "" if _is_masked_placeholder(raw_key) else raw_key
    _reject_env_reference(explicit_key, "LLM API key")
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
    runtime = get_runtime(request)
    settings = runtime.settings_service.get_all()
    preview_base_url = (payload.base_url or settings.get("llm_base_url") or "").strip()
    raw_preview_key = payload.api_key
    preview_key = (
        None
        if raw_preview_key is None or _is_masked_placeholder(raw_preview_key)
        else raw_preview_key
    )
    _reject_env_reference(preview_key, "LLM API key")
    if preview_key is None and str(settings.get("llm_api_key") or "").strip():
        _require_saved_secret_origin(
            preview_base_url, str(settings.get("llm_base_url") or "")
        )
    overrides: Dict[str, Any] = {
        "llm_base_url": preview_base_url,
        "llm_api_key": preview_key if preview_key is not None else settings.get("llm_api_key", ""),
        "llm_model": (payload.model or settings.get("llm_model") or "").strip(),
        "llm_prompt": payload.prompt or settings.get("llm_prompt"),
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
