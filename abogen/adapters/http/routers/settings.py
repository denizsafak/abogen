"""Registry-driven settings endpoints and backup/import endpoints."""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException, Query, Request, Response

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import SettingsPatchRequest
from abogen.application.settings_backup import export_settings_backup, import_settings_backup
from abogen.application.settings_service import SettingsValidationError
from abogen.domain.settings_core import integration_defaults

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


@router.get("")
def get_settings(request: Request) -> dict:
    return {"settings": _get_runtime(request).settings_service.get_public_all()}


@router.patch("")
def patch_settings(payload: SettingsPatchRequest, request: Request) -> dict:
    svc = _get_runtime(request).settings_service
    try:
        svc.update(payload.values)
    except SettingsValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors) from exc
    return {"settings": svc.get_public_all()}


@router.post("/reset")
def reset_settings(request: Request) -> dict:
    svc = _get_runtime(request).settings_service
    svc.reset()
    return {"settings": svc.get_public_all()}


@router.get("/schema")
def get_settings_schema(
    request: Request,
    scope: Optional[str] = Query(default=None),
) -> dict:
    runtime = _get_runtime(request)
    effective_scope = scope or ("desktop" if runtime.host_mode == "desktop" else "server")
    # Integration settings live outside the main registry as one nested
    # object; include their defaults so the UI can offer the same
    # restore-to-default affordance for them as for registry settings.
    return {
        "schema": runtime.settings_service.get_schema(scope=effective_scope),
        "integration_defaults": integration_defaults(),
    }


@router.get("/export")
def export_settings(request: Request) -> Response:
    """Export all settings, voice mixes, cast presets, and pronunciations (excluding secrets)."""
    runtime = _get_runtime(request)
    payload = export_settings_backup(runtime.settings_service)
    data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    return Response(
        content=data,
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="abogen-settings-backup.json"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/import")
def import_settings(
    request: Request,
    payload: Dict[str, Any] = Body(...),
) -> dict:
    """Validate and atomically import a settings backup JSON payload."""
    runtime = _get_runtime(request)
    try:
        result = import_settings_backup(runtime.settings_service, payload)
    except SettingsValidationError as exc:
        raise HTTPException(status_code=400, detail=exc.errors) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        **result,
        "settings": runtime.settings_service.get_public_all(),
    }
