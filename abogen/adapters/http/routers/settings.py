"""Registry-driven settings endpoints and backup/import endpoints."""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException, Query, Request, Response

from abogen.adapters.http.deps import get_runtime, no_store_headers
from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import SettingsPatchRequest
from abogen.domain.settings_core import SETTINGS_CATEGORIES, SETTINGS_SECTIONS
from abogen.adapters.http.security import resolve_allowed_path
from abogen.application.settings_backup import export_settings_backup, import_settings_backup
from abogen.application.settings_service import SettingsValidationError
from abogen.domain.settings_core import integration_defaults

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
def get_settings(request: Request) -> dict:
    return {"settings": get_runtime(request).settings_service.get_public_all()}


_REMOTE_BLOCKED_EXEC_SETTINGS = frozenset(
    {
        "audiocpp_binary_path",
        "mecab_library_path",
        "espeak_library_path",
    }
)
_REMOTE_JAILED_DIR_SETTINGS = (
    "audiocpp_models_dir",
    "espeak_data_path",
    "unidic_data_path",
)


def _assert_settings_paths_jailed(runtime: AppRuntime, values: Dict[str, Any]) -> None:
    """Remote mode: block exec/library overrides and jail all path settings."""
    if runtime.local_machine:
        return
    current_settings = runtime.settings_service.get_all()
    for key in _REMOTE_BLOCKED_EXEC_SETTINGS:
        if key not in values:
            continue
        incoming = str(values.get(key) or "").strip()
        existing = str(current_settings.get(key) or "").strip()
        if incoming != existing:
            raise HTTPException(
                status_code=403,
                detail=f"Setting '{key}' cannot be modified in remote mode.",
            )
    folders = values.get("book_folders")
    if isinstance(folders, list):
        for folder in folders:
            if isinstance(folder, str) and folder.strip():
                resolve_allowed_path(folder, runtime)
    model_folders = values.get("model_folders")
    if isinstance(model_folders, list):
        for folder in model_folders:
            if isinstance(folder, str) and folder.strip():
                resolve_allowed_path(folder, runtime)
    elif isinstance(model_folders, str) and model_folders.strip():
        resolve_allowed_path(model_folders, runtime)
    active_model_folder = values.get("active_model_folder")
    if isinstance(active_model_folder, str) and active_model_folder.strip():
        resolve_allowed_path(active_model_folder, runtime)
    default_output = values.get("output_folder")
    if isinstance(default_output, str) and default_output.strip():
        resolve_allowed_path(default_output, runtime)
    for key in _REMOTE_JAILED_DIR_SETTINGS:
        raw_path = values.get(key)
        if isinstance(raw_path, str) and raw_path.strip():
            resolve_allowed_path(raw_path, runtime)


_NARRATOR_SETTING_KEYS = frozenset(
    {"tts_provider", "tts_model", "voice", "language", "speed"}
)


@router.patch("")
def patch_settings(payload: SettingsPatchRequest, request: Request) -> dict:
    runtime = get_runtime(request)
    svc = runtime.settings_service
    values = dict(payload.values or {})
    _assert_settings_paths_jailed(runtime, values)
    try:
        svc.update(values)
    except SettingsValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors) from exc
    if runtime.ephemeral_reader is not None and _NARRATOR_SETTING_KEYS.intersection(values):
        try:
            current = svc.get_all()
            patch_for_reader = {
                key: current[key]
                for key in _NARRATOR_SETTING_KEYS
                if key in values and key in current
            }
            if patch_for_reader:
                runtime.ephemeral_reader.sync_narrator_settings(patch_for_reader)
        except Exception:
            pass
    return {"settings": svc.get_public_all()}


@router.post("/reset")
def reset_settings(request: Request) -> dict:
    svc = get_runtime(request).settings_service
    svc.reset()
    return {"settings": svc.get_public_all()}


@router.get("/schema")
def get_settings_schema(
    request: Request,
    scope: Optional[str] = Query(default=None),
) -> dict:
    runtime = get_runtime(request)
    effective_scope = scope or ("desktop" if runtime.host_mode == "desktop" else "server")
    # Integration settings live outside the main registry as one nested
    # object; include their defaults so the UI can offer the same
    # restore-to-default affordance for them as for registry settings.
    schema = runtime.settings_service.get_schema(scope=effective_scope)
    if not runtime.local_machine:
        _local_only_keys = {
            "audiocpp_binary_path",
            "espeak_data_path",
            "espeak_library_path",
            "mecab_library_path",
            "unidic_data_path",
        }
        schema = [item for item in schema if item.get("key") not in _local_only_keys]
    return {
        "schema": schema,
        "sections": SETTINGS_SECTIONS,
        "categories": SETTINGS_CATEGORIES,
        "integration_defaults": integration_defaults(),
    }


@router.get("/export")
def export_settings(request: Request) -> Response:
    """Export all settings, voice mixes, cast presets, and pronunciations (excluding secrets)."""
    runtime = get_runtime(request)
    payload = export_settings_backup(runtime.settings_service)
    data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    return Response(
        content=data,
        media_type="application/json",
        headers={
            "Content-Disposition": 'attachment; filename="abogen-settings-backup.json"',
            **no_store_headers(),
        },
    )


@router.post("/import")
def import_settings(
    request: Request,
    payload: Dict[str, Any] = Body(...),
) -> dict:
    """Validate and atomically import a settings backup JSON payload."""
    runtime = get_runtime(request)
    if isinstance(payload, dict):
        candidate_settings = payload.get("settings")
        if not isinstance(candidate_settings, dict):
            candidate_settings = payload
        _assert_settings_paths_jailed(runtime, dict(candidate_settings))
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
