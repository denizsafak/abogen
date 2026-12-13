"""Voices catalog, voice profiles, speaker configs, and audio preview endpoints."""

from __future__ import annotations

import json
import re
from typing import Any, Dict

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response

from pydantic import BaseModel, Field

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import (
    SpeakerConfigSaveRequest,
    VoicePreviewRequest,
    VoiceProfileDuplicateRequest,
    VoiceProfileImportRequest,
    VoiceProfileReorderRequest,
    VoiceProfileSaveRequest,
)
from abogen.application.storage import _parse_language
from abogen.application.voice_preview import generate_preview_wav
from abogen.domain.cloned_voices import (
    delete_cloned_voice,
    list_cloned_voices,
    resolve_cloned_voices_dir,
    save_cloned_voice,
    update_cloned_voice,
)
from abogen.domain.designed_voices import (
    delete_designed_voice,
    get_design_schema,
    list_designed_voices,
    save_designed_voice,
)
from abogen.domain.voice_catalog import build_voice_catalog
from abogen.speaker_configs import delete_config, list_configs, load_configs, save_configs
from abogen.tts_plugin.plugin_manager import get_plugin_manager
from abogen.tts_plugin.utils import get_voices, is_plugin_registered
from abogen.voice_profiles import (
    delete_profile,
    export_profiles_payload,
    import_profiles_detailed,
    load_profiles,
    normalize_profile_entry,
    reorder_profiles,
    resolve_web_effective_language,
    save_profiles,
    serialize_profiles,
)

router = APIRouter(tags=["voices"])


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


@router.get("/api/voices/catalog")
def get_voice_catalog() -> dict:
    kokoro = build_voice_catalog()
    supertonic = []
    try:
        from plugins.supertonic.engine import supported_languages as supertonic_supported_languages

        lang_codes = [lang.value for lang in supertonic_supported_languages()]
    except Exception:
        lang_codes = ["en-US", "na"]
    try:
        supertonic = [
            {
                "id": v,
                "display_name": f"Male {v[1:]}" if v.startswith("M") else (f"Female {v[1:]}" if v.startswith("F") else v),
                "provider": "supertonic",
                "language": "na",
                "language_label": "Multilingual (31 languages)",
                "languages": lang_codes,
                "gender": "Female" if v.startswith("F") else ("Male" if v.startswith("M") else "Neutral"),
            }
            for v in get_voices("supertonic")
        ]
    except Exception:
        supertonic = []
    providers_map: Dict[str, list] = {}
    for manifest in get_plugin_manager().list_plugins():
        if manifest.id == "kokoro":
            providers_map["kokoro"] = kokoro
        elif manifest.id == "supertonic":
            providers_map["supertonic"] = supertonic
        else:
            try:
                providers_map[manifest.id] = [
                    {"id": v, "display_name": v, "provider": manifest.id}
                    for v in get_voices(manifest.id)
                ]
            except Exception:
                providers_map[manifest.id] = []
    return {"kokoro": kokoro, "supertonic": supertonic, "providers": providers_map}


@router.get("/api/voices/profiles")
def get_voice_profiles() -> dict:
    return {"profiles": serialize_profiles()}


_PROFILE_NAME_RE = re.compile(r"^[\w\- ]+$")


def _validate_profile_name(name: str) -> None:
    """Mix names share the desktop rule: letters, numbers, spaces, hyphens, underscores."""
    if not name:
        raise HTTPException(status_code=400, detail="Profile name is required")
    if not _PROFILE_NAME_RE.match(name):
        raise HTTPException(
            status_code=400,
            detail="Profile name can only contain letters, numbers, spaces, underscores, and hyphens.",
        )


@router.post("/api/voices/profiles")
def save_voice_profile(payload: VoiceProfileSaveRequest) -> dict:
    name = payload.name.strip()
    _validate_profile_name(name)

    profiles = load_profiles()
    existing_key = payload.original_name or name
    existing_entry = profiles.get(existing_key)

    profile: Any = payload.profile
    if profile is None:
        provider = (payload.provider or "kokoro").strip().lower()
        if not is_plugin_registered(provider):
            provider = "kokoro"
        if provider == "supertonic":
            profile = {
                "provider": "supertonic",
                "language": (payload.language or "a").strip().lower() or "a",
                "voice": payload.voice,
                "total_steps": payload.total_steps,
                "speed": payload.speed,
            }
        else:
            profile = {
                "provider": "kokoro",
                "voices": payload.voices,
            }
            # Preserve an existing (e.g. PyQt) mix's stored language when edited
            # or renamed from the web UI, without inventing one for new mixes.
            explicit_lang = (payload.language or "").strip().lower()
            existing_lang = (
                str(existing_entry.get("language") or "").strip().lower()
                if isinstance(existing_entry, dict)
                else ""
            )
            if explicit_lang:
                profile["language"] = explicit_lang
            elif existing_lang:
                profile["language"] = existing_lang

    normalized = normalize_profile_entry(profile)
    if not normalized:
        raise HTTPException(status_code=400, detail="Invalid profile payload")
    # Renaming onto an existing mix would silently overwrite it; refuse.
    # (Saving edits under the mix's own name, with no original_name,
    # remains the normal update path.)
    if (
        name in profiles
        and payload.original_name
        and payload.original_name != name
    ):
        raise HTTPException(status_code=409, detail=f"A voice mix named '{name}' already exists.")
    if payload.original_name and payload.original_name in profiles and payload.original_name != name:
        # Rename in place so the mix keeps its position in the stored
        # order (delete-then-insert would move it to the end).
        profiles = {
            (name if key == payload.original_name else key): value
            for key, value in profiles.items()
        }
    if payload.position is not None:
        # Insert at the requested stored-order index so mixes keep the
        # order they were added in, even when saved out of order.
        profiles.pop(name, None)
        items = list(profiles.items())
        items.insert(max(0, min(payload.position, len(items))), (name, normalized))
        profiles = dict(items)
    else:
        profiles[name] = normalized
    save_profiles(profiles)
    return {"profile": name, "profiles": serialize_profiles()}


@router.delete("/api/voices/profiles/{name}")
def remove_voice_profile(name: str) -> dict:
    delete_profile(name)
    return {"deleted": True, "profiles": serialize_profiles()}


@router.post("/api/voices/profiles/{name}/duplicate")
def duplicate_voice_profile(name: str, payload: VoiceProfileDuplicateRequest) -> dict:
    new_name = payload.name.strip()
    _validate_profile_name(new_name)
    profiles = load_profiles()
    if new_name in profiles:
        raise HTTPException(status_code=409, detail=f"A voice mix named '{new_name}' already exists.")
    if name not in profiles:
        raise HTTPException(status_code=404, detail=f"Voice mix '{name}' not found.")
    # Insert the copy directly under the original (or at the requested
    # position) instead of appending it at the end of the stored order.
    items = list(profiles.items())
    src_index = next(i for i, (key, _) in enumerate(items) if key == name)
    insert_at = (
        payload.position
        if payload.position is not None
        else src_index + 1
    )
    items.insert(max(0, min(insert_at, len(items))), (new_name, profiles[name]))
    save_profiles(dict(items))
    return {"profile": new_name, "profiles": serialize_profiles()}


@router.post("/api/voices/profiles/reorder")
def reorder_voice_profiles(payload: VoiceProfileReorderRequest) -> dict:
    """Persist the saved-mixes list order into voice_profiles.json itself."""
    reorder_profiles(payload.order)
    return {"profiles": serialize_profiles()}


@router.post("/api/voices/profiles/import")
def import_voice_profiles(payload: VoiceProfileImportRequest) -> dict:
    try:
        res = import_profiles_detailed(payload.data, replace_existing=payload.replace_existing)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "imported": res["imported"],
        "skipped": res["skipped"],
        "conflicts": res["conflicts"],
        "errors": res["errors"],
        "profiles": serialize_profiles(),
    }


@router.get("/api/voices/profiles/export")
def export_voice_profiles(names: str | None = Query(default=None)) -> Response:
    name_list = [n.strip() for n in names.split(",") if n.strip()] if names else None
    payload = export_profiles_payload(name_list)
    data = json.dumps(payload, indent=2).encode("utf-8")
    filename = "voice_profiles.json" if not name_list else "voice_profiles_export.json"
    return Response(
        content=data,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/api/voices/preview")
def preview_voice(payload: VoicePreviewRequest, request: Request) -> Response:
    runtime = _get_runtime(request)
    settings = runtime.settings_service.get_all()
    use_gpu = bool(settings.get("use_gpu", True)) if payload.use_gpu is None else payload.use_gpu
    effective_lang = resolve_web_effective_language(payload.language, settings.get("language"))
    language = _parse_language(effective_lang)
    speed = float(settings.get("speed", 1.0)) if payload.speed is None else payload.speed
    all_provider_params = settings.get("provider_params") if isinstance(settings.get("provider_params"), dict) else {}
    provider_id_clean = (payload.tts_provider or "kokoro").strip().lower()
    engine_models = settings.get("engine_models") if isinstance(settings.get("engine_models"), dict) else {}
    effective_model = (payload.tts_model or "").strip() or str(engine_models.get(provider_id_clean) or "").strip()
    provider_extra = all_provider_params.get(provider_id_clean) if isinstance(all_provider_params.get(provider_id_clean), dict) else None
    merged_extra = dict(provider_extra or {})
    if payload.instruct and payload.instruct.strip():
        merged_extra["instruct"] = payload.instruct.strip()
    try:
        wav_bytes = generate_preview_wav(
            text=payload.text,
            voice_spec=payload.voice,
            language=language,
            speed=speed,
            use_gpu=use_gpu,
            tts_provider=payload.tts_provider,
            tts_model=effective_model,
            supertonic_total_steps=payload.supertonic_total_steps,
            max_seconds=payload.max_seconds,
            provider_params=merged_extra or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/speakers/configs")
def get_speaker_configs() -> dict:
    return {"configs": list_configs()}


@router.post("/api/speakers/configs")
def save_speaker_config(payload: SpeakerConfigSaveRequest) -> dict:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Config name is required")
    configs = load_configs()
    configs[name] = dict(payload.config)
    save_configs(configs)
    return {"status": "saved", "configs": list_configs()}


@router.delete("/api/speakers/configs/{name}")
def remove_speaker_config(name: str) -> dict:
    delete_config(name)
    return {"status": "deleted", "configs": list_configs()}


@router.get("/api/voices/clones")
def get_cloned_voices() -> dict:
    return {
        "storage_dir": str(resolve_cloned_voices_dir()),
        "voices": [rec.to_dict() for rec in list_cloned_voices()],
    }


@router.post("/api/voices/clones", status_code=201)
async def create_cloned_voice(
    file: UploadFile = File(...),
    name: str = Form(...),
    transcript: str = Form(default=""),
    trim_start: float = Form(default=0.0),
    trim_end: float = Form(default=0.0),
    consent_confirmed: bool = Form(default=False),
) -> dict:
    audio_bytes = await file.read()
    if len(audio_bytes) > 50 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Reference audio file must be under 50 MB.")
    try:
        record = save_cloned_voice(
            name=name,
            audio_bytes=audio_bytes,
            filename=file.filename or "reference.wav",
            transcript=transcript,
            trim_start=trim_start,
            trim_end=trim_end if trim_end > 0 else None,
            consent_confirmed=consent_confirmed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "voice": record.to_dict(),
        "voices": [rec.to_dict() for rec in list_cloned_voices()],
    }


class ClonedVoiceUpdateRequest(BaseModel):
    name: str | None = None
    transcript: str | None = None


@router.put("/api/voices/clones/{voice_id}")
def edit_cloned_voice(voice_id: str, payload: ClonedVoiceUpdateRequest) -> dict:
    try:
        updated = update_cloned_voice(
            voice_id,
            name=payload.name,
            transcript=payload.transcript,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Cloned voice '{voice_id}' not found.")
    return {
        "voice": updated.to_dict(),
        "voices": [rec.to_dict() for rec in list_cloned_voices()],
    }


@router.delete("/api/voices/clones/{voice_id}")
def remove_cloned_voice(voice_id: str) -> dict:
    try:
        deleted = delete_cloned_voice(voice_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Cloned voice '{voice_id}' not found.")
    return {
        "deleted": True,
        "voices": [rec.to_dict() for rec in list_cloned_voices()],
    }


class DesignedVoiceSaveRequest(BaseModel):
    provider_id: str
    name: str
    instruct: str
    language_mode: str = "en"
    attributes: Dict[str, str] = Field(default_factory=dict)
    voice_id: str | None = None


@router.get("/api/voices/designed/schema")
def designed_voice_schema() -> dict:
    return get_design_schema()


@router.get("/api/voices/designed")
def get_designed_voices(provider_id: str | None = Query(default=None)) -> dict:
    return {
        "voices": [rec.to_dict() for rec in list_designed_voices(provider_id=provider_id)],
    }


@router.post("/api/voices/designed", status_code=201)
def create_or_update_designed_voice(payload: DesignedVoiceSaveRequest) -> dict:
    try:
        rec = save_designed_voice(
            provider_id=payload.provider_id,
            name=payload.name,
            instruct=payload.instruct,
            language_mode=payload.language_mode,
            attributes=payload.attributes,
            voice_id=payload.voice_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "voice": rec.to_dict(),
        "voices": [item.to_dict() for item in list_designed_voices(provider_id=payload.provider_id)],
    }


@router.delete("/api/voices/designed/{voice_id}")
def remove_designed_voice(voice_id: str) -> dict:
    deleted = delete_designed_voice(voice_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Designed voice '{voice_id}' not found.")
    return {
        "deleted": True,
        "voices": [item.to_dict() for item in list_designed_voices()],
    }
