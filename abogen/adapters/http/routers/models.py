"""Offline model status, catalog, dependency install, and pre-download endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import (
    CustomModelCreateRequest,
    ModelDownloadRequest,
    SetActiveEngineModelRequest,
)
from abogen.adapters.http.security import resolve_allowed_path
from abogen.application.model_manager import all_catalog_specs, get_engine_base_spec
from abogen.application.voice_preview import clear_preview_pipelines
from abogen.domain.custom_models import delete_custom_model, save_custom_model

router = APIRouter(prefix="/api/models", tags=["models"])


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


@router.get("/status")
def models_status(request: Request) -> dict:
    runtime = _get_runtime(request)
    summary = runtime.model_manager.get_status().to_dict()
    summary["downloading"] = runtime.model_manager.is_downloading
    summary["installing"] = runtime.model_manager.is_installing
    summary["active_model_id"] = runtime.model_manager.active_model_id
    summary["installing_engine_id"] = runtime.model_manager.installing_engine_id
    return summary


@router.get("/catalog")
def models_catalog(request: Request) -> dict:
    runtime = _get_runtime(request)
    settings = runtime.settings_service.get_all()
    active_models = settings.get("engine_models") if isinstance(settings.get("engine_models"), dict) else {}
    return runtime.model_manager.list_catalog(active_models=active_models)


@router.post("/custom", status_code=201)
def add_custom_model(payload: CustomModelCreateRequest, request: Request) -> dict:
    """Register a custom Hugging Face repository or local weights path for an engine."""
    runtime = _get_runtime(request)
    engine_id = (payload.engine_id or "").strip().lower()
    base_spec = get_engine_base_spec(engine_id)
    if base_spec is None:
        raise HTTPException(status_code=400, detail=f"Unknown TTS engine: {payload.engine_id}")

    source = (payload.source or "huggingface").strip().lower()
    resolved_local = ""
    if source == "local":
        candidate = resolve_allowed_path(payload.local_path, runtime)
        resolved_local = str(candidate)

    files_arg = [payload.filename.strip()] if (payload.filename or "").strip() else []
    try:
        record = save_custom_model(
            engine_id=engine_id,
            name=payload.name,
            source=source,
            repo_id=payload.repo_id,
            files=files_arg,
            revision=payload.revision or None,
            local_path=resolved_local,
            quality_notes=payload.quality_notes,
            license_name=payload.license_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    install_result = None
    if payload.install_now and source == "huggingface":
        if base_spec.requires_license_acceptance:
            settings = runtime.settings_service.get_all()
            accepted = settings.get("accepted_engine_licenses") or []
            if base_spec.acceptance_key not in accepted:
                raise HTTPException(
                    status_code=409,
                    detail=f"Accept the {base_spec.license_name} terms for {base_spec.name} before installing.",
                )
        try:
            install_result = runtime.model_manager.start_model_install(record.id)
        except (ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    return {
        "model": record.to_dict(),
        "started": bool(install_result and install_result.get("started")),
        "install": install_result,
    }


@router.delete("/custom/{model_id}")
def remove_custom_model(model_id: str, request: Request) -> dict:
    """Remove a custom weight registration (leaves user local files intact)."""
    runtime = _get_runtime(request)
    removed = delete_custom_model(model_id)
    if removed is None:
        raise HTTPException(status_code=404, detail=f"Custom model not found: {model_id}")

    settings = runtime.settings_service.get_all()
    engine_models = dict(settings.get("engine_models") or {}) if isinstance(settings.get("engine_models"), dict) else {}
    if engine_models.get(removed.engine_id) == removed.id:
        engine_models.pop(removed.engine_id, None)
        runtime.settings_service.update({"engine_models": engine_models})
        clear_preview_pipelines()
    return {"deleted": True, "model_id": removed.id}


@router.put("/engines/{engine_id}/active")
def set_active_engine_model(
    engine_id: str,
    payload: SetActiveEngineModelRequest,
    request: Request,
) -> dict:
    """Persist which model variant or custom weight is active for ``engine_id``."""
    runtime = _get_runtime(request)
    eid = (engine_id or "").strip().lower()
    mid = (payload.model_id or "").strip()
    if not mid:
        raise HTTPException(status_code=400, detail="model_id is required")

    specs = [s for s in all_catalog_specs() if s.engine_id == eid and s.id == mid]
    if not specs:
        raise HTTPException(
            status_code=404,
            detail=f"Model '{mid}' does not belong to engine '{eid}'.",
        )

    settings = runtime.settings_service.get_all()
    engine_models = dict(settings.get("engine_models") or {}) if isinstance(settings.get("engine_models"), dict) else {}
    engine_models[eid] = mid
    runtime.settings_service.update({"engine_models": engine_models})
    clear_preview_pipelines()
    return {"ok": True, "engine_id": eid, "model_id": mid, "active_models": engine_models}


@router.post("/download")
def models_download(
    request: Request,
    payload: ModelDownloadRequest = ModelDownloadRequest(),
) -> dict:
    runtime = _get_runtime(request)
    started = runtime.model_manager.start_download(categories=payload.categories)
    return {"started": started, "downloading": runtime.model_manager.is_downloading}


@router.post("/{model_id}/install")
def model_install_by_id(model_id: str, request: Request) -> dict:
    """Unified one-click install: runtime dependencies (if needed) + weights."""
    runtime = _get_runtime(request)
    spec = runtime.model_manager.get_catalog_entry(model_id)
    if spec is None:
        raise HTTPException(status_code=404, detail=f"Unknown model: {model_id}")
    if spec.requires_license_acceptance:
        settings = runtime.settings_service.get_all()
        accepted = settings.get("accepted_engine_licenses") or []
        if spec.acceptance_key not in accepted:
            raise HTTPException(
                status_code=409,
                detail=f"Accept the {spec.license_name} terms for {spec.name} before installing.",
            )
    try:
        return runtime.model_manager.start_model_install(model_id)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/{model_id}/download")
def model_download_by_id(model_id: str, request: Request) -> dict:
    runtime = _get_runtime(request)
    spec = runtime.model_manager.get_catalog_entry(model_id)
    if spec is None:
        raise HTTPException(status_code=404, detail=f"Unknown model: {model_id}")
    if spec.requires_license_acceptance:
        settings = runtime.settings_service.get_all()
        accepted = settings.get("accepted_engine_licenses") or []
        if spec.acceptance_key not in accepted:
            raise HTTPException(
                status_code=409,
                detail=f"Accept the {spec.license_name} terms for {spec.name} before downloading.",
            )
    try:
        started = runtime.model_manager.start_model_download(model_id)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"started": started, "model_id": model_id, "downloading": runtime.model_manager.is_downloading}


@router.delete("/{model_id}")
def model_delete_by_id(model_id: str, request: Request) -> dict:
    runtime = _get_runtime(request)
    spec = runtime.model_manager.get_catalog_entry(model_id)
    try:
        deleted = runtime.model_manager.delete_model(model_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if deleted and spec is not None:
        settings = runtime.settings_service.get_all()
        engine_models = (
            dict(settings.get("engine_models") or {})
            if isinstance(settings.get("engine_models"), dict)
            else {}
        )
        if engine_models.get(spec.engine_id) == spec.id:
            engine_models.pop(spec.engine_id, None)
            runtime.settings_service.update({"engine_models": engine_models})
            clear_preview_pipelines()
    return {"deleted": deleted, "model_id": model_id}


@router.post("/spacy/{model_name}/install")
def install_spacy_language_model(model_name: str, request: Request) -> dict:
    runtime = _get_runtime(request)
    try:
        return runtime.model_manager.start_spacy_model_install(model_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/spacy/{model_name}")
def uninstall_spacy_language_model(model_name: str, request: Request) -> dict:
    runtime = _get_runtime(request)
    try:
        deleted = runtime.model_manager.delete_spacy_model(model_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"deleted": deleted, "model_id": model_name}


@router.post("/engines/{engine_id}/install")
def install_engine_runtime(engine_id: str, request: Request) -> dict:
    runtime = _get_runtime(request)
    try:
        return runtime.model_manager.start_engine_install(engine_id)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/download/cancel")
def models_download_cancel(request: Request) -> dict:
    runtime = _get_runtime(request)
    cancelled = runtime.model_manager.cancel()
    return {"cancelled": cancelled}
