"""Voices catalog, voice profiles, speaker configs, and audio preview endpoints."""

from __future__ import annotations

import json
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import (
    SpeakerConfigSaveRequest,
    VoicePreviewRequest,
    VoiceProfileDuplicateRequest,
    VoiceProfileImportRequest,
    VoiceProfileSaveRequest,
)
from abogen.application.storage import _parse_language
from abogen.application.voice_preview import generate_preview_wav
from abogen.domain.voice_catalog import build_voice_catalog
from abogen.speaker_configs import delete_config, list_configs, load_configs, save_configs
from abogen.tts_plugin.plugin_manager import get_plugin_manager
from abogen.tts_plugin.utils import get_voices, is_plugin_registered
from abogen.voice_profiles import (
    delete_profile,
    duplicate_profile,
    export_profiles_payload,
    import_profiles_detailed,
    load_profiles,
    normalize_profile_entry,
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


@router.post("/api/voices/profiles")
def save_voice_profile(payload: VoiceProfileSaveRequest) -> dict:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Profile name is required")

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
                "language": (payload.language or "a").strip().lower() or "a",
                "voices": payload.voices,
            }

    normalized = normalize_profile_entry(profile)
    if not normalized:
        raise HTTPException(status_code=400, detail="Invalid profile payload")

    profiles = load_profiles()
    if payload.original_name and payload.original_name in profiles and payload.original_name != name:
        del profiles[payload.original_name]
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
    if not new_name:
        raise HTTPException(status_code=400, detail="New name is required")
    duplicate_profile(name, new_name)
    return {"profile": new_name, "profiles": serialize_profiles()}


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
    use_gpu = bool(settings.get("use_gpu", False)) if payload.use_gpu is None else payload.use_gpu
    language = _parse_language(payload.language)
    try:
        wav_bytes = generate_preview_wav(
            text=payload.text,
            voice_spec=payload.voice,
            language=language,
            speed=payload.speed,
            use_gpu=use_gpu,
            tts_provider=payload.tts_provider,
            tts_model=payload.tts_model,
            supertonic_total_steps=payload.supertonic_total_steps,
            max_seconds=payload.max_seconds,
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
