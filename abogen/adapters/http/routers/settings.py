"""Registry-driven settings endpoints."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import SettingsPatchRequest
from abogen.application.settings_service import SettingsValidationError

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


@router.get("")
def get_settings(request: Request) -> dict:
    return {"settings": _get_runtime(request).settings_service.get_all()}


@router.patch("")
def patch_settings(payload: SettingsPatchRequest, request: Request) -> dict:
    try:
        updated = _get_runtime(request).settings_service.update(payload.values)
    except SettingsValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors) from exc
    return {"settings": updated}


@router.post("/reset")
def reset_settings(request: Request) -> dict:
    return {"settings": _get_runtime(request).settings_service.reset()}


@router.get("/schema")
def get_settings_schema(
    request: Request,
    scope: Optional[str] = Query(default=None),
) -> dict:
    runtime = _get_runtime(request)
    effective_scope = scope or ("desktop" if runtime.host_mode == "desktop" else "server")
    return {"schema": runtime.settings_service.get_schema(scope=effective_scope)}
