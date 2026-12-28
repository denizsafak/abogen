"""Engine catalogue, verified installs, runtimes and Hugging Face access."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Request

from pydantic import BaseModel, Field

from abogen.adapters.http.deps import get_runtime
from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import SetActiveEngineModelRequest
from abogen.adapters.http.security import resolve_allowed_path
from abogen.domain import huggingface_token
from abogen.domain.engine_manifest import default_variant, get_engine
from abogen.domain.model_paths import validate_model_folder

router = APIRouter(prefix="/api/models", tags=["models"])


class HfTokenRequest(BaseModel):
    token: str = Field(default="", max_length=500)


class CapabilityPreferenceRequest(BaseModel):
    capability: str
    model_id: str


class UnloadModelsRequest(BaseModel):
    engine_id: str = ""
    variant_id: str = ""
    #: Force also takes models that are still leased or loading, and stops
    #: their runtime so a wedged model actually releases its VRAM.
    force: bool = False


class ModelInstallRequest(BaseModel):
    target_folder: str = Field(default="", max_length=4000)


class StorageFolderRequest(BaseModel):
    path: str = Field(default="", max_length=4000)


class AudioCppInstallRequest(BaseModel):
    engine_id: str = Field(default="supertonic", max_length=80)
    backend: str = Field(default="", max_length=40)


class ModelConfigSaveRequest(BaseModel):
    variant_id: str = Field(default="", max_length=200)
    request_options: Dict[str, Any] = Field(default_factory=dict)
    session_options: Dict[str, Any] = Field(default_factory=dict)
    load_options: Dict[str, Any] = Field(default_factory=dict)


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
    runtime = get_runtime(request)
    summary = runtime.model_manager.get_status().to_dict()
    catalog = runtime.engine_service.catalog()
    active = catalog.get("active_models") or {}
    busy = [
        engine["id"]
        for engine in catalog.get("engines", [])
        if runtime.engine_service.is_busy(engine["id"])
    ]
    summary.update(
        {
            "active_models": active,
            "busy_engines": busy,
        }
    )
    return summary


_REMOTE_HIDDEN_PATH_KEYS = frozenset(
    {
        "log_path",
        "binary_path",
        "source_dir",
        "target_dir",
        "models_dir",
        "runtimes_dir",
        "installed_path",
        "custom_binary_path",
        "data_path",
        "library_path",
        "dic_dir",
        "mecabrc_path",
        "config_path",
        "configured_path",
        "active_model_folder",
        "path",
    }
)


def _strip_remote_paths(value: Any) -> Any:
    """Remove host filesystem paths from catalogue payloads in remote mode."""
    if isinstance(value, dict):
        cleaned: dict = {}
        for key, item in value.items():
            if key in _REMOTE_HIDDEN_PATH_KEYS and item:
                cleaned[key] = ""
            else:
                cleaned[key] = _strip_remote_paths(item)
        return cleaned
    if isinstance(value, list):
        return [_strip_remote_paths(item) for item in value]
    return value


def _catalog_payload(runtime: AppRuntime) -> dict:
    payload = runtime.engine_service.catalog()
    try:
        from abogen.application.engines.residency import get_residency_manager

        payload["memory"] = get_residency_manager().status()
    except Exception:
        payload["memory"] = {}
    try:
        payload["spacy_models"] = runtime.model_manager.list_spacy_models()
    except Exception:
        payload["spacy_models"] = []
    if not runtime.local_machine:
        payload = _strip_remote_paths(payload)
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
    """Unload models (matching filters, or all) and return fresh status.

    A plain unload only takes idle models. ``force=true`` also stops models
    that are still in use or wedged, which is how a stuck GPU model gets its
    VRAM back.
    """
    from abogen.application.engines.residency import get_residency_manager
    from abogen.application.voice_preview import (
        clear_preview_cache,
        clear_preview_pipelines,
    )

    manager = get_residency_manager()
    engine_id = (payload.engine_id.strip() if payload is not None else "") or None
    variant_id = (payload.variant_id.strip() if payload is not None else "") or None
    force = bool(payload.force) if payload is not None else False
    try:
        app_runtime = get_runtime(request)
        if app_runtime.ephemeral_reader is not None:
            app_runtime.ephemeral_reader.pause_all(
                engine_id=engine_id,
                reason="model_unloaded",
            )
    except Exception:
        pass
    if engine_id or variant_id:
        unloaded = manager.unload(engine_id, variant_id, force=force)
    else:
        unloaded = manager.unload_all(force=force)
    # Cached non-resident preview pipelines also own engines; dispose them so
    # an explicit Unload releases every process holding memory.
    clear_preview_pipelines()
    clear_preview_cache()
    try:
        from abogen.application.engines.audiocpp_manager import get_audiocpp_manager

        audio_status = get_audiocpp_manager().free_vram()
    except Exception:
        audio_status = {}
    status = manager.status()
    if audio_status:
        status["audiocpp"] = audio_status
    status["unloaded"] = unloaded
    status["forced"] = force
    return status


@router.get("/catalog")
def models_catalog(request: Request) -> dict:
    return _catalog_payload(get_runtime(request))


@router.get("/engines")
def engines_catalog(request: Request) -> dict:
    return _catalog_payload(get_runtime(request))


# -- model storage folders -------------------------------------------------


@router.get("/storage")
def get_model_storage(request: Request) -> dict:
    runtime = get_runtime(request)
    payload = runtime.engine_service.list_storage_folders()
    if not runtime.local_machine:
        payload = _strip_remote_paths(payload)
    return payload


@router.put("/storage/active")
def set_active_model_storage(
    payload: StorageFolderRequest, request: Request
) -> dict:
    runtime = get_runtime(request)
    path = _storage_path(runtime, payload.path)
    result = runtime.engine_service.set_active_storage_folder(path)
    if result.get("locked"):
        raise HTTPException(status_code=409, detail=result)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result)
    return result


@router.post("/variants/{variant_id}/install")
def install_variant(
    variant_id: str,
    request: Request,
    payload: Optional[ModelInstallRequest] = None,
) -> dict:
    runtime = get_runtime(request)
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


@router.post("/variants/{variant_id}/verify")
def verify_variant(variant_id: str, request: Request) -> dict:
    """Re-verify installed weights, hashing every recorded file."""
    result = get_runtime(request).engine_service.verify_variant(
        variant_id, full_hash=True
    )
    if not result.get("known"):
        raise HTTPException(
            status_code=404,
            detail=result.get("message") or f"Unknown model: {variant_id}",
        )
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result)
    return result


@router.delete("/variants/{variant_id}")
def remove_variant(variant_id: str, request: Request) -> dict:
    runtime = get_runtime(request)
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
    result = get_runtime(request).engine_service.set_active_variant(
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
    result = get_runtime(request).engine_service.set_capability_preference(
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
    result = get_runtime(request).engine_service.start_runtime_install(engine_id)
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
    result = get_runtime(request).engine_service.start_runtime_install(
        engine_id, repair=True
    )
    if not result.get("started"):
        raise HTTPException(
            status_code=400 if result.get("incompatible") else 409,
            detail=result.get("message") or result,
        )
    return result


@router.post("/engines/{engine_id}/runtime/probe")
def probe_engine_runtime(engine_id: str, request: Request) -> dict:
    return get_runtime(request).engine_service.probe_runtime(engine_id)


@router.delete("/engines/{engine_id}/runtime")
def remove_engine_runtime(engine_id: str, request: Request) -> dict:
    result = get_runtime(request).engine_service.remove_runtime(engine_id)
    if not result.get("removed"):
        raise HTTPException(status_code=409, detail=result)
    return result


@router.post("/engines/{engine_id}/cancel")
def cancel_engine_operation(engine_id: str, request: Request) -> dict:
    return get_runtime(request).engine_service.cancel(engine_id)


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


# -- unified audio.cpp runner management -------------------------------


@router.post("/audiocpp/sync-specs")
def audiocpp_sync_specs(request: Request) -> dict:
    """Sync model JSON specs from the installed audio.cpp and refresh runtime."""
    runtime = get_runtime(request)
    from abogen.application.engines.audiocpp_manager import get_audiocpp_manager
    from abogen.application.engines.model_schema_service import (
        get_model_schema_service,
    )

    manager = get_audiocpp_manager()
    sync_result = manager.sync_model_specs()
    refresh_client = manager.active_client()
    refresh_result = get_model_schema_service().refresh_from_runtime(
        client=refresh_client
    )
    runtime.engine_service.invalidate_catalog()
    response = {
        "ok": bool(sync_result.get("ok")) or bool(refresh_result.get("updated")),
        "sync": sync_result,
        "runtime": refresh_result,
    }
    if not runtime.local_machine:
        response = _strip_remote_paths(response)
    return response


@router.post("/audiocpp/phonemizers/check")
def audiocpp_check_phonemizers(request: Request) -> dict:
    """Re-check eSpeak NG and Japanese MeCab/UniDic provisioning."""
    runtime = get_runtime(request)
    from abogen.application.engines.audiocpp_manager import get_audiocpp_manager

    manager = get_audiocpp_manager()
    manager.invalidate_phonemizer_cache()
    payload = manager.phonemizer_diagnostics()
    if not runtime.local_machine:
        payload = _strip_remote_paths(payload)
    return payload


@router.get("/config-schema/{model_id}")
def model_config_schema(
    model_id: str,
    request: Request,
    variant_id: str = "",
    refresh: bool = False,
) -> dict:
    """Return the normalized dynamic schema and saved overrides for one model."""
    runtime = get_runtime(request)
    from abogen.application.engines.model_schema_service import (
        get_model_schema_service,
    )

    service = get_model_schema_service()
    if refresh:
        try:
            service.refresh_from_runtime()
        except Exception:
            pass
    schema = service.config_schema_for(model_id, variant_id)
    if schema is None:
        # Also accept a variant id passed as model_id with an engine hint.
        raise HTTPException(status_code=404, detail=f"Unknown audio.cpp model: {model_id}")
    from abogen.domain.model_config_schema import filter_config_values

    config_key = str(schema.get("variant_id") or schema.get("model_id") or model_id)
    saved = service.saved_config(
        model_id,
        variant_id,
        engine_id=str(schema.get("engine_id") or ""),
        family=str(schema.get("family") or ""),
    )
    return {
        "model_id": model_id,
        "schema": schema,
        "schema_model_id": config_key,
        "config": {
            "request_options": filter_config_values(
                schema, "request", saved.get("request_options") or {}
            ),
            "session_options": filter_config_values(
                schema, "session", saved.get("session_options") or {}
            ),
            "load_options": filter_config_values(
                schema, "load", saved.get("load_options") or {}
            ),
        },
        "saved": True,
    }


@router.get("/config-schemas")
def model_config_schemas(request: Request) -> dict:
    """Return all normalized audio.cpp model schemas keyed by engine/family."""
    del request
    from abogen.application.engines.model_schema_service import (
        get_model_schema_service,
    )

    schemas = get_model_schema_service().all_config_schemas()
    return {"schemas": schemas, "count": len(schemas)}


@router.put("/config/{model_id}")
def save_model_config(
    model_id: str,
    payload: ModelConfigSaveRequest,
    request: Request,
) -> dict:
    """Validate and persist explicit per-model request/session overrides.

    Saving changed session options reloads the active model session so the new
    load-time configuration takes effect immediately.
    """
    runtime = get_runtime(request)
    from abogen.application.engines.audiocpp_manager import get_audiocpp_manager
    from abogen.application.engines.model_schema_service import (
        get_model_schema_service,
    )
    from abogen.domain.model_config_schema import (
        filter_config_values,
        normalize_model_configs,
    )

    service = get_model_schema_service()
    schema = service.config_schema_for(model_id, payload.variant_id)
    if schema is None:
        raise HTTPException(status_code=404, detail=f"Unknown audio.cpp model: {model_id}")
    validation = service.validate_config(
        schema,
        request_options=payload.request_options,
        session_options=payload.session_options,
        load_options=payload.load_options,
    )
    if not validation.valid:
        raise HTTPException(
            status_code=422,
            detail={"errors": validation.errors, "model_id": model_id},
        )
    existing_settings = runtime.settings_service.get_all()
    all_configs = normalize_model_configs(existing_settings.get("model_configs"))
    config_key = str(
        schema.get("variant_id")
        or schema.get("model_id")
        or model_id
    ).strip()
    previous = dict(all_configs.get(config_key) or {})
    old_session = filter_config_values(
        schema, "session", previous.get("session_options") or {}
    )
    old_request = filter_config_values(
        schema, "request", previous.get("request_options") or {}
    )
    old_load = filter_config_values(
        schema, "load", previous.get("load_options") or {}
    )
    new_config: Dict[str, Any] = {
        "request_options": dict(validation.request_options),
        "session_options": dict(validation.session_options),
    }
    if validation.load_options:
        new_config["load_options"] = dict(validation.load_options)
    if new_config["request_options"] or new_config["session_options"] or new_config.get("load_options"):
        all_configs[config_key] = new_config
    else:
        all_configs.pop(config_key, None)
    runtime.settings_service.update({"model_configs": all_configs})
    session_changed = bool(
        old_session != dict(validation.session_options)
        or old_load != dict(validation.load_options)
    )
    reload_result: Dict[str, Any] = {
        "reloaded": False,
        "reason": "session options unchanged" if not session_changed else "",
    }
    if session_changed:
        try:
            manager = get_audiocpp_manager()
            _active_spec, active_variant = manager.active_model_info()
            active_variant = str(active_variant or "")
            if not active_variant:
                reload_result["reason"] = "no active model session"
            elif active_variant != config_key:
                reload_result["reason"] = "saved model is not the active session"
            else:
                reload_result = manager.reload_active_model(config_key)
        except Exception as exc:
            reload_result = {"reloaded": False, "reason": str(exc)}
    return {
        "saved": True,
        "model_id": model_id,
        "variant_id": config_key,
        "config": {
            "request_options": new_config["request_options"],
            "session_options": new_config["session_options"],
            "load_options": new_config.get("load_options") or {},
        },
        "request_options": new_config["request_options"],
        "session_options": new_config["session_options"],
        "load_options": new_config.get("load_options") or {},
        "session_reload_required": session_changed,
        "reloaded": bool(reload_result.get("reloaded")),
        "reload": reload_result,
        "previous_request_options": old_request,
        "previous_session_options": old_session,
    }


@router.get("/audiocpp")
def audiocpp_status(request: Request) -> dict:
    """Backend selection, espeak-ng status, binary and aligner info."""
    runtime = get_runtime(request)
    payload = runtime.engine_service.audiocpp_backend_payload()
    if not runtime.local_machine:
        payload = _strip_remote_paths(payload)
    return payload


@router.post("/audiocpp/install")
def audiocpp_install(
    request: Request,
    payload: Optional[AudioCppInstallRequest] = None,
) -> dict:
    """Download/install the shared audio.cpp runner archive."""
    engine_id = (payload.engine_id if payload is not None else "supertonic") or "supertonic"
    if get_engine(engine_id) is None:
        raise HTTPException(status_code=400, detail=f"Unknown engine: {engine_id}")
    backend = payload.backend if payload is not None else ""
    result = get_runtime(request).engine_service.start_runtime_install(
        engine_id, backend=backend or None
    )
    if not result.get("started"):
        raise HTTPException(
            status_code=400 if result.get("incompatible") else 409,
            detail=result.get("message") or result,
        )
    return result


@router.post("/audiocpp/update")
def audiocpp_update(
    request: Request,
    payload: Optional[AudioCppInstallRequest] = None,
) -> dict:
    """Update the shared managed audio.cpp runtime to the pinned release tag."""
    backend = payload.backend if payload is not None else ""
    result = get_runtime(request).engine_service.start_runtime_update(
        automatic=False, backend=backend or None
    )
    if not result.get("started") and not result.get("already_running"):
        raise HTTPException(status_code=409, detail=result.get("message") or result)
    return result


@router.post("/audiocpp/use-managed")
def audiocpp_use_managed(request: Request) -> dict:
    """Clear a custom binary path setting and switch to the managed runtime."""
    runtime = get_runtime(request)
    if not runtime.local_machine:
        raise HTTPException(
            status_code=403,
            detail="Changing runtime binary paths is only available in local mode.",
        )
    result = runtime.engine_service.switch_to_managed_runtime()
    if not result.get("started") and not result.get("switched"):
        raise HTTPException(status_code=409, detail=result.get("message") or result)
    return result


@router.post("/audiocpp/cancel")
def audiocpp_cancel_update(request: Request) -> dict:
    """Cancel an in-flight shared audio.cpp runtime update."""
    return get_runtime(request).engine_service.cancel("audio-cpp")


@router.post("/spacy/{model_name}/install")
def install_spacy_language_model(model_name: str, request: Request) -> dict:
    runtime = get_runtime(request)
    try:
        return runtime.model_manager.start_spacy_model_install(model_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/spacy/{model_name}")
def uninstall_spacy_language_model(model_name: str, request: Request) -> dict:
    runtime = get_runtime(request)
    try:
        deleted = runtime.model_manager.delete_spacy_model(model_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"deleted": deleted, "model_id": model_name}
