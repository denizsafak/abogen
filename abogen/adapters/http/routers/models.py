"""Engine catalogue, verified installs, runtimes and Hugging Face access."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import (
    CustomModelCreateRequest,
    ModelDownloadRequest,
    SetActiveEngineModelRequest,
)
from abogen.adapters.http.security import resolve_allowed_path
from abogen.domain import huggingface_token
from abogen.domain.custom_models import (
    delete_custom_model,
    save_custom_model,
)
from abogen.domain.engine_manifest import default_variant, get_engine
from abogen.domain.model_paths import validate_model_folder
from abogen.application.voice_preview import clear_preview_pipelines

router = APIRouter(prefix="/api/models", tags=["models"])


class HfTokenRequest(BaseModel):
    token: str = Field(default="", max_length=500)


class CapabilityPreferenceRequest(BaseModel):
    capability: str
    model_id: str


class UnloadModelsRequest(BaseModel):
    engine_id: str = ""
    variant_id: str = ""


class ModelInstallRequest(BaseModel):
    target_folder: str = Field(default="", max_length=4000)


class StorageFolderRequest(BaseModel):
    path: str = Field(default="", max_length=4000)


class StorageMoveRequest(BaseModel):
    variant_id: str = Field(default="", max_length=200)
    target_folder: str = Field(default="", max_length=4000)


def _storage_path(runtime: AppRuntime, raw: str) -> str:
    """Jail, validate and normalize a user-supplied storage folder."""
    candidate = resolve_allowed_path(raw, runtime)
    info = validate_model_folder(str(candidate))
    if not info["ok"]:
        raise HTTPException(
            status_code=400,
            detail=info["error"] or "The storage folder is not usable.",
        )
    return str(info["path"])


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def _accepted_licenses(runtime: AppRuntime) -> list:
    settings = runtime.settings_service.get_all()
    accepted = settings.get("accepted_engine_licenses") or []
    return accepted if isinstance(accepted, list) else []


def _require_license(runtime: AppRuntime, engine_id: str, variant_id: str) -> None:
    engine = get_engine(engine_id)
    if engine is None:
        raise HTTPException(status_code=404, detail=f"Unknown engine: {engine_id}")
    variant = engine.variant(variant_id) or default_variant(engine.id)
    if variant is not None and variant.requires_license_acceptance:
        if variant.acceptance_key not in _accepted_licenses(runtime):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Accept the {variant.license_name} terms for {variant.name} "
                    "before installing."
                ),
            )


@router.get("/status")
def models_status(request: Request) -> dict:
    runtime = _get_runtime(request)
    summary = runtime.model_manager.get_status().to_dict()
    catalog = runtime.engine_service.catalog()
    active = catalog.get("active_models") or {}
    summary.update(
        {
            "downloading": runtime.model_manager.is_downloading,
            "installing": runtime.model_manager.is_installing,
            "active_model_id": runtime.model_manager.active_model_id,
            "installing_engine_id": runtime.model_manager.installing_engine_id,
            "active_models": active,
        }
    )
    busy = [
        engine["id"]
        for engine in catalog.get("engines", [])
        if runtime.engine_service.is_busy(engine["id"])
    ]
    summary["busy_engines"] = busy
    return summary


def _catalog_payload(runtime: AppRuntime, *, include_legacy: bool = True) -> dict:
    payload = runtime.engine_service.catalog()
    if not include_legacy:
        return payload
    try:
        from abogen.application.engines.residency import get_residency_manager

        payload["memory"] = get_residency_manager().status()
    except Exception:
        payload["memory"] = {}
    settings = runtime.settings_service.get_all()
    active_models = (
        settings.get("engine_models")
        if isinstance(settings.get("engine_models"), dict)
        else {}
    )
    try:
        legacy = runtime.model_manager.list_catalog(active_models=active_models)
    except Exception:
        legacy = {}
    for key in (
        "spacy_models",
        "downloading",
        "installing",
        "active_model_id",
        "installing_engine_id",
        "kokoro_model",
        "kokoro_voices",
    ):
        if key in legacy:
            payload[key] = legacy[key]
    return payload


@router.get("/memory")
def models_memory() -> dict:
    """GPU/RAM usage plus the models currently kept warm."""
    from abogen.application.engines.residency import get_residency_manager

    return get_residency_manager().status()


@router.post("/unload")
def models_unload(
    request: Request, payload: Optional[UnloadModelsRequest] = None
) -> dict:
    """Unload idle models (matching filters, or all) and return fresh status."""
    from abogen.application.engines.residency import get_residency_manager
    from abogen.application.voice_preview import clear_preview_cache

    manager = get_residency_manager()
    engine_id = (payload.engine_id.strip() if payload is not None else "") or None
    variant_id = (payload.variant_id.strip() if payload is not None else "") or None
    if engine_id or variant_id:
        unloaded = manager.unload(engine_id, variant_id)
    else:
        unloaded = manager.unload_all()
    clear_preview_cache()
    status = manager.status()
    status["unloaded"] = unloaded
    return status


@router.get("/catalog")
def models_catalog(request: Request) -> dict:
    return _catalog_payload(_get_runtime(request))


@router.get("/engines")
def engines_catalog(request: Request) -> dict:
    return _catalog_payload(_get_runtime(request))


# -- model storage folders -------------------------------------------------


@router.get("/storage")
def get_model_storage(request: Request) -> dict:
    return _get_runtime(request).engine_service.list_storage_folders()


@router.post("/storage/folders")
def add_model_storage_folder(
    payload: StorageFolderRequest, request: Request
) -> dict:
    runtime = _get_runtime(request)
    path = _storage_path(runtime, payload.path)
    result = runtime.engine_service.add_storage_folder(path)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result)
    return result


@router.delete("/storage/folders")
def remove_model_storage_folder(
    request: Request,
    payload: Optional[StorageFolderRequest] = None,
    path: Optional[str] = Query(default=None, max_length=4000),
) -> dict:
    runtime = _get_runtime(request)
    raw = (payload.path if payload is not None else "") or path or ""
    if not raw.strip():
        raise HTTPException(status_code=400, detail="A storage folder is required.")
    resolved = str(resolve_allowed_path(raw, runtime))
    result = runtime.engine_service.remove_storage_folder(resolved)
    if not result.get("ok"):
        status = 404 if "not registered" in str(result.get("message", "")) else 400
        raise HTTPException(status_code=status, detail=result)
    return result


@router.put("/storage/active")
def set_active_model_storage(
    payload: StorageFolderRequest, request: Request
) -> dict:
    runtime = _get_runtime(request)
    path = _storage_path(runtime, payload.path)
    result = runtime.engine_service.set_active_storage_folder(path)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result)
    return result


@router.post("/storage/move")
def move_model_storage(payload: StorageMoveRequest, request: Request) -> dict:
    runtime = _get_runtime(request)
    variant_id = (payload.variant_id or "").strip()
    if not variant_id:
        raise HTTPException(status_code=400, detail="A model id is required.")
    path = _storage_path(runtime, payload.target_folder)
    result = runtime.engine_service.start_move_variant(variant_id, path)
    if not result.get("started"):
        status = 404 if "Unknown model" in str(result.get("message", "")) else 409
        raise HTTPException(status_code=status, detail=result)
    return result


@router.post("/variants/{variant_id}/install")
def install_variant(
    variant_id: str,
    request: Request,
    payload: Optional[ModelInstallRequest] = None,
) -> dict:
    runtime = _get_runtime(request)
    record = runtime.engine_service.store.get_record(variant_id)
    engine_id = record.engine_id if record is not None else ""
    if not engine_id:
        from abogen.domain.engine_manifest import get_variant

        pair = get_variant(variant_id)
        if pair is None:
            raise HTTPException(status_code=404, detail=f"Unknown model: {variant_id}")
        engine_id = pair[0].id
    _require_license(runtime, engine_id, variant_id)
    target_folder = ""
    if payload is not None and payload.target_folder.strip():
        target_folder = _storage_path(runtime, payload.target_folder)
    result = runtime.engine_service.start_install(
        variant_id, target_folder=target_folder or None
    )
    if not result.get("started") and not result.get("already_installed"):
        status = 409 if result.get("incompatible") else 400
        if "already has an install running" in str(result.get("message", "")):
            status = 409
        raise HTTPException(status_code=status, detail=result)
    return result


@router.delete("/variants/{variant_id}")
def remove_variant(variant_id: str, request: Request) -> dict:
    runtime = _get_runtime(request)
    result = runtime.engine_service.remove_variant(variant_id)
    if not result.get("removed"):
        if "Unknown model" in str(result.get("message", "")):
            raise HTTPException(status_code=404, detail=result)
        raise HTTPException(status_code=409, detail=result)
    return result


@router.put("/engines/{engine_id}/active")
def set_active_engine_model(
    engine_id: str,
    payload: SetActiveEngineModelRequest,
    request: Request,
) -> dict:
    result = _get_runtime(request).engine_service.set_active_variant(
        engine_id, (payload.model_id or "").strip()
    )
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("message"))
    return result


@router.put("/engines/{engine_id}/preferences")
def set_capability_preference(
    engine_id: str,
    payload: CapabilityPreferenceRequest,
    request: Request,
) -> dict:
    result = _get_runtime(request).engine_service.set_capability_preference(
        engine_id,
        (payload.capability or "").strip(),
        (payload.model_id or "").strip(),
    )
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("message"))
    return result


@router.post("/engines/{engine_id}/runtime/install")
def install_engine_runtime(engine_id: str, request: Request) -> dict:
    if get_engine(engine_id) is None:
        raise HTTPException(status_code=400, detail=f"Unknown engine: {engine_id}")
    result = _get_runtime(request).engine_service.start_runtime_install(engine_id)
    if not result.get("started"):
        raise HTTPException(
            status_code=400 if result.get("incompatible") else 409,
            detail=result.get("message") or result,
        )
    return result


@router.post("/engines/{engine_id}/runtime/repair")
def repair_engine_runtime(engine_id: str, request: Request) -> dict:
    if get_engine(engine_id) is None:
        raise HTTPException(status_code=400, detail=f"Unknown engine: {engine_id}")
    result = _get_runtime(request).engine_service.start_runtime_install(
        engine_id, repair=True
    )
    if not result.get("started"):
        raise HTTPException(
            status_code=400 if result.get("incompatible") else 409,
            detail=result.get("message") or result,
        )
    return result


@router.post("/engines/{engine_id}/install")
def install_engine_runtime_legacy(engine_id: str, request: Request) -> dict:
    """Compatibility alias for the old runtime-only install endpoint."""
    result = install_engine_runtime(engine_id, request)
    return {"ok": True, "started": True, **result}


@router.post("/engines/{engine_id}/runtime/probe")
def probe_engine_runtime(engine_id: str, request: Request) -> dict:
    return _get_runtime(request).engine_service.probe_runtime(engine_id)


@router.delete("/engines/{engine_id}/runtime")
def remove_engine_runtime(engine_id: str, request: Request) -> dict:
    result = _get_runtime(request).engine_service.remove_runtime(engine_id)
    if not result.get("removed"):
        raise HTTPException(status_code=409, detail=result)
    return result


@router.post("/engines/{engine_id}/cancel")
def cancel_engine_operation(engine_id: str, request: Request) -> dict:
    return _get_runtime(request).engine_service.cancel(engine_id)


@router.get("/hf-token")
def get_hf_token() -> dict:
    return huggingface_token.status()


@router.put("/hf-token")
def save_hf_token(payload: HfTokenRequest) -> dict:
    return huggingface_token.save_token(payload.token)


@router.delete("/hf-token")
def clear_hf_token() -> dict:
    return huggingface_token.save_token("")


@router.post("/hf-token/test")
def test_hf_token(payload: Optional[HfTokenRequest] = None) -> dict:
    token = payload.token if payload is not None and payload.token else None
    return huggingface_token.test_token(token)


# -- legacy catalogue-id routes (kept for older clients) -----------------


@router.post("/{model_id}/install")
def model_install_by_id(model_id: str, request: Request) -> dict:
    runtime = _get_runtime(request)
    record = runtime.engine_service.store.get_record(model_id)
    engine_id = record.engine_id if record is not None else ""
    if not engine_id:
        from abogen.domain.engine_manifest import get_variant

        pair = get_variant(model_id)
        engine_id = pair[0].id if pair is not None else ""
    if engine_id:
        _require_license(runtime, engine_id, model_id)
    result = runtime.engine_service.start_install(model_id)
    if not result.get("started"):
        if result.get("already_installed"):
            return result
        raise HTTPException(status_code=409, detail=result)
    return result


@router.post("/{model_id}/download")
def model_download_by_id(model_id: str, request: Request) -> dict:
    """Compatibility alias: downloading weights is the same verified install."""
    return model_install_by_id(model_id, request)


@router.delete("/{model_id}")
def model_delete_by_id(model_id: str, request: Request) -> dict:
    return remove_variant(model_id, request)


@router.post("/download")
def models_download(
    request: Request,
    payload: ModelDownloadRequest = ModelDownloadRequest(),
) -> dict:
    """Legacy batch download for the built-in Kokoro/Supertonic/spaCy assets."""
    runtime = _get_runtime(request)
    started = runtime.model_manager.start_download(categories=payload.categories)
    return {"started": started, "downloading": runtime.model_manager.is_downloading}


@router.post("/download/cancel")
def models_download_cancel(request: Request) -> dict:
    runtime = _get_runtime(request)
    cancelled = runtime.model_manager.cancel()
    engine = runtime.engine_service.cancel_any()
    if engine.get("cancelled"):
        cancelled = True
    return {"cancelled": cancelled}


@router.post("/custom", status_code=201)
def add_custom_model(payload: CustomModelCreateRequest, request: Request) -> dict:
    """Register custom Hugging Face or local weights for an engine."""
    runtime = _get_runtime(request)
    engine = get_engine(payload.engine_id)
    if engine is None:
        raise HTTPException(status_code=400, detail=f"Unknown TTS engine: {payload.engine_id}")

    source = (payload.source or "huggingface").strip().lower()
    resolved_local = ""
    if source == "local":
        candidate = resolve_allowed_path(payload.local_path, runtime)
        resolved_local = str(candidate)

    files_arg = [payload.filename.strip()] if (payload.filename or "").strip() else []
    try:
        record = save_custom_model(
            engine_id=engine.id,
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

    template = default_variant(engine.id)
    from abogen.domain.engine_manifest import CAPABILITIES

    requested = [
        capability
        for capability in (payload.capabilities or [])
        if capability in CAPABILITIES
    ]
    capabilities = requested or (list(template.capabilities) if template is not None else [])
    try:
        runtime.engine_service.store.register_custom(
            engine_id=engine.id,
            variant_id=record.id,
            name=record.name,
            source=source,
            local_path=resolved_local,
            repo_id=record.repo_id,
            capabilities=capabilities,
            size_bytes=record.size_bytes,
            revision=record.revision or "",
            download_patterns=record.files,
        )
    except ValueError as exc:
        delete_custom_model(record.id)
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    install_result = None
    if payload.install_now:
        _require_license(runtime, engine.id, record.id)
        install_result = runtime.engine_service.start_install(record.id)
        if not install_result.get("started") and not install_result.get("already_installed"):
            raise HTTPException(status_code=409, detail=install_result)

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

    runtime.engine_service.store.remove(model_id)
    settings = runtime.settings_service.get_all()
    engine_models = (
        dict(settings.get("engine_models") or {})
        if isinstance(settings.get("engine_models"), dict)
        else {}
    )
    if engine_models.get(removed.engine_id) == removed.id:
        engine_models.pop(removed.engine_id, None)
        runtime.settings_service.update({"engine_models": engine_models})
        clear_preview_pipelines()
    return {"deleted": True, "model_id": removed.id}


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
