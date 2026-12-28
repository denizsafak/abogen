"""Voices catalog, voice profiles, speaker configs, and audio preview endpoints."""

from __future__ import annotations

import base64
import json
import logging
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from abogen.adapters.http.errors import map_tts_exception
from abogen.adapters.http.deps import get_runtime, no_store_headers, private_cache_headers
from abogen.adapters.http.schemas import (
    SpeakerConfigSaveRequest,
    VoicePreviewRequest,
    VoiceProfileDuplicateRequest,
    VoiceProfileImportRequest,
    VoiceProfileReorderRequest,
    VoiceProfileSaveRequest,
)
from abogen.application import whisper_transcribe
from abogen.application.storage import _parse_language
from abogen.application.voice_design_service import (
    cancel_designed_takes,
    generate_takes,
    get_take_audio,
    lock_and_save_designed_voice,
    upgrade_designed_voice_anchor,
)
from abogen.application.voice_preview import generate_preview_wav
from abogen.domain.cloned_voices import (
    analyze_audio_bytes,
    delete_cloned_voice,
    duplicate_cloned_voice,
    get_cloned_voice,
    list_cloned_voices,
    process_audio_bytes,
    replace_cloned_voice_audio,
    resolve_cloned_voices_dir,
    save_cloned_voice,
    update_cloned_voice,
)
from abogen.domain.designed_voices import (
    delete_designed_voice,
    duplicate_designed_voice,
    get_design_schema,
    get_designed_voice,
    list_designed_voices,
    save_designed_voice,
    serialize_designed_voice,
)
from abogen.domain.voice_catalog import build_voice_catalog
from abogen.domain.voice_direction import filter_provider_direction_params
from abogen.domain.speaker_configs import delete_config, list_configs, load_configs, save_configs
from abogen.tts_plugin.errors import EngineError
from abogen.tts_plugin.plugin_manager import get_plugin_manager
from abogen.tts_plugin.utils import get_voices, is_plugin_registered
from abogen.domain.voice_profiles import (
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

_log = logging.getLogger("abogen.http.voices")

#: Reference recordings are capped so a huge upload cannot exhaust memory.
MAX_REFERENCE_AUDIO_BYTES = 50 * 1024 * 1024
_UPLOAD_CHUNK_BYTES = 1024 * 1024
_UNTRUSTED_PROVIDER_PARAM_KEYS = frozenset(
    {
        "clone_audio_path",
        "clone_transcript",
        "model_path",
        "model_dir",
        "weights_path",
        "reference_audio_path",
        "ref_audio",
        "audio_path",
        "anchor_audio_path",
        "voice_path",
        "design_path",
        "config_path",
    }
)


async def _read_upload_limited(file: UploadFile) -> bytes:
    """Read an uploaded reference recording in bounded chunks with a hard cap.

    Stops as soon as the cap is exceeded, raises HTTP 413, and always closes
    the upload so its spool file is released immediately.
    """
    limit = max(0, int(MAX_REFERENCE_AUDIO_BYTES))
    chunks: List[bytes] = []
    total = 0
    try:
        while True:
            remaining = limit - total
            read_size = min(_UPLOAD_CHUNK_BYTES, max(1, remaining + 1))
            chunk = await file.read(read_size)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                max_mb = max(1, limit // (1024 * 1024))
                raise HTTPException(
                    status_code=413,
                    detail=f"Reference audio file must be under {max_mb} MB.",
                )
            chunks.append(chunk)
    finally:
        try:
            await file.close()
        except Exception:
            pass
    return b"".join(chunks)


def _is_unsafe_provider_key(key: Any) -> bool:
    lowered = str(key or "").strip().lower()
    if not lowered:
        return True
    if lowered in _UNTRUSTED_PROVIDER_PARAM_KEYS:
        return True
    if lowered in {"path", "file", "dir", "directory", "reference_audio", "clone_audio"}:
        return True
    return lowered.endswith(("_path", "_dir", "_file", "_directory"))


def _safe_provider_params(provider_id: str, params: Any) -> Dict[str, Any]:
    cleaned = filter_provider_direction_params(provider_id, params)
    return {
        str(key): value
        for key, value in cleaned.items()
        if not _is_unsafe_provider_key(key)
    }


def _model_request_options(
    settings: Mapping[str, Any],
    provider_id: str,
    model_selector: str = "",
    variant_id: str = "",
) -> Dict[str, Any]:
    """Return saved request_options for the model being previewed."""
    from abogen.domain import gguf_registry
    from abogen.domain.engine_manifest import default_variant, get_engine
    from abogen.domain.model_config_schema import (
        is_host_managed_option_key,
        model_config_for,
    )

    candidates: List[str] = []
    if variant_id:
        candidates.append(variant_id)
    selector = str(model_selector or "").strip()
    if selector:
        model = gguf_registry.get_model(selector)
        if model is not None:
            candidates.append(model.id)
        else:
            candidates.append(selector)
    engine = get_engine(provider_id)
    if engine is not None:
        default = default_variant(engine.id)
        if default is not None:
            candidates.append(default.id)
        elif engine.variants:
            candidates.append(engine.variants[0].id)
    engine_models = settings.get("engine_models")
    if isinstance(engine_models, Mapping):
        chosen = str(engine_models.get(provider_id) or "").strip()
        if chosen:
            candidates.append(chosen)
    configs = settings.get("model_configs")
    request_options: Mapping[str, Any] = {}
    for candidate in candidates:
        saved = model_config_for(
            configs,
            variant_id=candidate,
            engine_id=provider_id,
        )
        if saved.get("request_options"):
            request_options = saved.get("request_options") or {}
            break
    if not request_options:
        # Also allow configs keyed directly by engine id.
        saved = model_config_for(configs, engine_id=provider_id)
        request_options = saved.get("request_options") or {}
    return {
        str(key): value
        for key, value in dict(request_options).items()
        if not _is_unsafe_provider_key(key)
        and not is_host_managed_option_key(str(key), "request")
    }


def _validated_model_selector(provider_id: str, model: str) -> str:
    from abogen.application.engines.selection import validate_model_selector

    try:
        return validate_model_selector(provider_id, model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _error_response(exc: Exception) -> JSONResponse:
    """Return a structured TTS error payload instead of a raw HTTP 500."""
    try:
        status_code, payload = map_tts_exception(exc)
    except Exception:
        _log.exception("Unhandled error in voices route")
        status_code = 500
        payload = {"detail": "Internal server error"}
    return JSONResponse(status_code=status_code, content=payload)


def _serialize_designed(rec: Any) -> Dict[str, Any]:
    return serialize_designed_voice(rec)


@router.get("/api/voices/catalog")
def get_voice_catalog() -> dict:
    kokoro = build_voice_catalog()
    supertonic = []
    try:
        from abogen.domain.engine_manifest import SUPERTONIC_LANGUAGES

        lang_codes = list(SUPERTONIC_LANGUAGES)
    except Exception:
        lang_codes = ["en-US", "na"]
    try:
        supertonic = [
            {
                "id": v,
                "display_name": f"Male {v[1:]}" if v.startswith("M") else (f"Female {v[1:]}" if v.startswith("F") else v),
                "provider": "supertonic",
                "language": "na",
                "language_label": f"Multilingual ({len(lang_codes)} languages)",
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
            **no_store_headers(),
        },
    )


@router.post("/api/voices/preview")
def preview_voice(payload: VoicePreviewRequest, request: Request) -> Response:
    runtime = get_runtime(request)
    settings = runtime.settings_service.get_all()
    use_gpu = bool(settings.get("use_gpu", True)) if payload.use_gpu is None else payload.use_gpu
    effective_lang = resolve_web_effective_language(payload.language, settings.get("language"))
    language = _parse_language(effective_lang)
    speed = float(settings.get("speed", 1.0)) if payload.speed is None else payload.speed
    provider_id_clean = (payload.tts_provider or "kokoro").strip().lower()
    engine_models = settings.get("engine_models") if isinstance(settings.get("engine_models"), dict) else {}
    effective_model = (payload.tts_model or "").strip() or str(engine_models.get(provider_id_clean) or "").strip()
    variant_id = (payload.variant_id or "").strip()
    if variant_id and not effective_model:
        try:
            from abogen.application.engines.selection import resolve_variant_path

            variant_path = resolve_variant_path(provider_id_clean, variant_id)
        except Exception:
            variant_path = None
        if variant_path is not None:
            effective_model = str(variant_path)
    provider_extra = _model_request_options(
        settings, provider_id_clean, effective_model, variant_id
    )
    merged_extra = _safe_provider_params(provider_id_clean, provider_extra)
    effective_model = _validated_model_selector(provider_id_clean, effective_model)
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
            seed=payload.seed,
            allow_cpu_fallback=payload.allow_cpu_fallback,
            preview_id=payload.preview_id,
            activity_registry=runtime.activity,
            event_bus=runtime.event_bus,
        )
    except EngineError as exc:
        _log.warning(
            "Voice preview failed (provider=%s, voice=%s): %s",
            payload.tts_provider,
            payload.voice,
            exc,
        )
        return _error_response(exc)
    except Exception as exc:
        _log.warning(
            "Voice preview failed (provider=%s, voice=%s): %s",
            payload.tts_provider,
            payload.voice,
            exc,
        )
        return _error_response(exc)
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers=no_store_headers(),
    )


class VoiceWarmupRequest(BaseModel):
    engine_id: str = ""
    provider_id: str = ""
    variant_id: str = ""
    language: Optional[str] = None
    use_gpu: Optional[bool] = None


@router.post("/api/voices/warmup")
def warmup_voice(request: Request, payload: VoiceWarmupRequest | None = None) -> Any:
    """Load an engine ahead of the first preview so the UI stays responsive."""
    runtime = get_runtime(request)
    body = payload or VoiceWarmupRequest()
    settings = runtime.settings_service.get_all()
    use_gpu = bool(settings.get("use_gpu", True)) if body.use_gpu is None else body.use_gpu
    effective_lang = resolve_web_effective_language(body.language, settings.get("language"))
    language = _parse_language(effective_lang)
    engine_id = (body.engine_id or body.provider_id or "kokoro").strip().lower()

    try:
        from abogen.application.voice_preview import warmup_voice_engine
    except ImportError:
        raise HTTPException(status_code=503, detail="Voice warmup is unavailable.") from None

    try:
        result = warmup_voice_engine(
            engine_id,
            variant_id=(body.variant_id or "").strip(),
            use_gpu=use_gpu,
            language=language,
        )
    except Exception as exc:
        return _error_response(exc)
    return {
        "ok": True,
        "engine_id": engine_id,
        **(result if isinstance(result, dict) else {}),
    }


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
def get_cloned_voices(request: Request) -> dict:
    runtime = get_runtime(request)
    storage_dir = (
        str(resolve_cloned_voices_dir()) if runtime.local_machine else ""
    )
    return {
        "storage_dir": storage_dir,
        "voices": [rec.to_dict() for rec in list_cloned_voices()],
    }


@router.post("/api/voices/clones/analyze")
async def analyze_cloned_voice_audio(file: UploadFile = File(...)) -> Any:
    """Report length, level, silence and issues for a candidate recording."""
    audio_bytes = await _read_upload_limited(file)
    try:
        return await run_in_threadpool(
            analyze_audio_bytes, audio_bytes, filename=file.filename or ""
        )
    except Exception as exc:
        return _error_response(exc)


@router.post("/api/voices/clones/process")
async def process_cloned_voice_audio(
    file: UploadFile = File(...),
    trim_start: float = Form(default=0.0),
    trim_end: float = Form(default=0.0),
    trim_silence: bool = Form(default=False),
    normalize: bool = Form(default=False),
    response_format: str = Query(default="json", alias="format"),
) -> Any:
    """Trim and clean a candidate recording without saving it.

    The default JSON body carries the processed WAV as base64 plus the updated
    analysis. ``?format=wav`` returns the WAV directly with the analysis in an
    ``X-Voice-Analysis`` header.
    """
    audio_bytes = await _read_upload_limited(file)
    try:
        wav_bytes, analysis = await run_in_threadpool(
            process_audio_bytes,
            audio_bytes,
            filename=file.filename or "",
            trim_start=trim_start,
            trim_end=trim_end if trim_end > 0 else None,
            trim_silence=trim_silence,
            normalize=normalize,
        )
    except Exception as exc:
        return _error_response(exc)

    if (response_format or "").strip().lower() == "wav":
        return Response(
            content=wav_bytes,
            media_type="audio/wav",
            headers={
                **no_store_headers(),
                "X-Voice-Analysis": json.dumps(analysis, ensure_ascii=False),
            },
        )
    return {
        "media_type": "audio/wav",
        "audio_base64": base64.b64encode(wav_bytes).decode("ascii"),
        "analysis": analysis,
    }


@router.post("/api/voices/clones/transcribe")
async def transcribe_cloned_voice_audio(
    file: UploadFile = File(...),
    trim_start: float = Form(default=0.0),
    trim_end: float = Form(default=0.0),
    language: Optional[str] = Form(default=None),
) -> Any:
    """Detect the speech in a candidate recording without saving it."""
    audio_bytes = await _read_upload_limited(file)
    try:
        result = await run_in_threadpool(
            whisper_transcribe.transcribe_audio_bytes,
            audio_bytes,
            filename=file.filename or "",
            trim_start=trim_start,
            trim_end=trim_end,
            language=language,
        )
    except Exception as exc:
        return _error_response(exc)
    return {
        "text": str(result.get("text") or ""),
        "language": str(result.get("language") or ""),
        "language_probability": result.get("language_probability", 0.0),
        "model": str(result.get("model") or whisper_transcribe.WHISPER_MODEL_SIZE),
    }


@router.post("/api/voices/clones/preview")
async def preview_draft_cloned_voice(
    request: Request,
    file: UploadFile = File(...),
    text: str = Form(...),
    tts_provider: str = Form(default=""),
    variant_id: str = Form(default=""),
    language: Optional[str] = Form(default=None),
    speed: Optional[float] = Form(default=None),
    transcript: str = Form(default=""),
    instruct: str = Form(default=""),
    trim_start: float = Form(default=0.0),
    trim_end: float = Form(default=0.0),
    use_gpu: Optional[bool] = Form(default=None),
    allow_cpu_fallback: bool = Form(default=False),
) -> Response:
    """Preview an unsaved draft voice clone without writing to cloned_voices/."""
    audio_bytes = await _read_upload_limited(file)

    runtime = get_runtime(request)
    settings = runtime.settings_service.get_all()
    effective_use_gpu = bool(settings.get("use_gpu", True)) if use_gpu is None else use_gpu
    effective_lang = resolve_web_effective_language(language, settings.get("language"))
    parsed_language = _parse_language(effective_lang)
    effective_speed = float(settings.get("speed", 1.0)) if speed is None else speed

    provider_id_clean = (tts_provider or "kokoro").strip().lower()
    engine_models = settings.get("engine_models") if isinstance(settings.get("engine_models"), dict) else {}
    effective_model = str(engine_models.get(provider_id_clean) or "").strip()
    variant_clean = (variant_id or "").strip()
    if variant_clean and not effective_model:
        try:
            from abogen.application.engines.selection import resolve_variant_path

            variant_path = resolve_variant_path(provider_id_clean, variant_clean)
        except Exception:
            variant_path = None
        if variant_path is not None:
            effective_model = str(variant_path)

    provider_extra = _model_request_options(
        settings, provider_id_clean, effective_model, variant_clean
    )
    merged_extra: Dict[str, Any] = _safe_provider_params(
        provider_id_clean, provider_extra
    )
    effective_model = _validated_model_selector(provider_id_clean, effective_model)

    tmp_wav_path: Optional[Path] = None
    try:
        processed_wav, _analysis = await run_in_threadpool(
            process_audio_bytes,
            audio_bytes,
            filename=file.filename or "",
            trim_start=trim_start,
            trim_end=trim_end if trim_end > 0 else None,
        )
        from abogen.adapters.http.security import get_ephemeral_upload_dir

        ephemeral_dir = await run_in_threadpool(get_ephemeral_upload_dir)

        def _write_temp_wav() -> Path:
            with tempfile.NamedTemporaryFile(
                prefix="abogen-draft-clone-",
                suffix=".wav",
                dir=str(ephemeral_dir),
                delete=False,
            ) as handle:
                handle.write(processed_wav)
                return Path(handle.name)

        tmp_wav_path = await run_in_threadpool(_write_temp_wav)

        merged_extra["clone_audio_path"] = str(tmp_wav_path)
        if transcript.strip():
            merged_extra["clone_transcript"] = transcript.strip()
        elif (
            whisper_transcribe.engine_requires_clone_transcript(provider_id_clean)
            and whisper_transcribe.is_whisper_available()
        ):
            # Engines such as Breeze-TTS-2 need the reference transcript; fill
            # it from the clip instead of forcing the user to type it.
            try:
                detected = await run_in_threadpool(
                    whisper_transcribe.transcribe_audio_file,
                    tmp_wav_path,
                    language=language,
                )
                detected_text = str(detected.get("text") or "").strip()
                if detected_text:
                    merged_extra["clone_transcript"] = detected_text
            except Exception as exc:
                _log.warning(
                    "Automatic reference transcription failed (provider=%s): %s",
                    provider_id_clean,
                    exc,
                )

        preview_wav = await run_in_threadpool(
            generate_preview_wav,
            text=text,
            voice_spec="clone:__draft__",
            language=parsed_language,
            speed=effective_speed,
            use_gpu=effective_use_gpu,
            tts_provider=provider_id_clean,
            tts_model=effective_model,
            provider_params=merged_extra,
            instruct=instruct,
            allow_cpu_fallback=allow_cpu_fallback,
            activity_registry=runtime.activity,
            event_bus=runtime.event_bus,
        )
    except Exception as exc:
        return _error_response(exc)
    finally:
        if tmp_wav_path is not None:
            await run_in_threadpool(tmp_wav_path.unlink, missing_ok=True)

    return Response(
        content=preview_wav,
        media_type="audio/wav",
        headers=no_store_headers(),
    )


@router.post("/api/voices/clones", status_code=201)
async def create_cloned_voice(
    file: UploadFile = File(...),
    name: str = Form(...),
    transcript: str = Form(default=""),
    trim_start: float = Form(default=0.0),
    trim_end: float = Form(default=0.0),
    consent_confirmed: bool = Form(default=False),
    engine_id: str = Form(default=""),
    variant_id: str = Form(default=""),
    instruct: str = Form(default=""),
) -> dict:
    audio_bytes = await _read_upload_limited(file)
    effective_transcript = transcript.strip()
    engine_clean = (engine_id or "").strip().lower()
    if (
        not effective_transcript
        and whisper_transcribe.engine_requires_clone_transcript(engine_clean)
        and whisper_transcribe.is_whisper_available()
    ):
        # Save the detected transcript with the voice so later previews and
        # syntheses never have to run speech detection again.
        try:
            detected = await run_in_threadpool(
                whisper_transcribe.transcribe_audio_bytes,
                audio_bytes,
                filename=file.filename or "",
                trim_start=trim_start,
                trim_end=trim_end,
                language=None,
            )
            effective_transcript = str(detected.get("text") or "").strip()
        except Exception as exc:
            _log.warning(
                "Automatic reference transcription failed (engine=%s): %s",
                engine_clean,
                exc,
            )
    try:
        record = await run_in_threadpool(
            save_cloned_voice,
            name=name,
            audio_bytes=audio_bytes,
            filename=file.filename or "reference.wav",
            transcript=effective_transcript,
            trim_start=trim_start,
            trim_end=trim_end if trim_end > 0 else None,
            consent_confirmed=consent_confirmed,
            engine_id=engine_id,
            variant_id=variant_id,
            instruct=instruct,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    voices = await run_in_threadpool(list_cloned_voices)
    return {
        "voice": record.to_dict(),
        "voices": [rec.to_dict() for rec in voices],
    }


class ClonedVoiceUpdateRequest(BaseModel):
    name: str | None = None
    transcript: str | None = None
    engine_id: str | None = None
    variant_id: str | None = None
    instruct: str | None = None


@router.put("/api/voices/clones/{voice_id}")
def edit_cloned_voice(voice_id: str, payload: ClonedVoiceUpdateRequest) -> dict:
    try:
        updated = update_cloned_voice(
            voice_id,
            name=payload.name,
            transcript=payload.transcript,
            engine_id=payload.engine_id,
            variant_id=payload.variant_id,
            instruct=payload.instruct,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Cloned voice '{voice_id}' not found.")
    return {
        "voice": updated.to_dict(),
        "voices": [rec.to_dict() for rec in list_cloned_voices()],
    }


@router.put("/api/voices/clones/{voice_id}/audio")
async def replace_cloned_voice_audio_endpoint(
    voice_id: str,
    file: UploadFile = File(...),
    trim_start: float = Form(default=0.0),
    trim_end: float = Form(default=0.0),
) -> Any:
    """Replace a saved clone's recording without changing its identity."""
    audio_bytes = await _read_upload_limited(file)
    try:
        updated = await run_in_threadpool(
            replace_cloned_voice_audio,
            voice_id,
            audio_bytes,
            filename=file.filename or "",
            trim_start=trim_start,
            trim_end=trim_end if trim_end > 0 else None,
        )
    except Exception as exc:
        return _error_response(exc)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Cloned voice '{voice_id}' not found.")
    voices = await run_in_threadpool(list_cloned_voices)
    return {
        "voice": updated.to_dict(),
        "voices": [rec.to_dict() for rec in voices],
    }


@router.post("/api/voices/clones/{voice_id}/duplicate", status_code=201)
def duplicate_cloned_voice_endpoint(voice_id: str, name: str | None = None) -> dict:
    try:
        duplicated = duplicate_cloned_voice(voice_id, name=name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if duplicated is None:
        raise HTTPException(status_code=404, detail=f"Cloned voice '{voice_id}' not found.")
    return {
        "voice": duplicated.to_dict(),
        "voices": [rec.to_dict() for rec in list_cloned_voices()],
    }


@router.get("/api/voices/clones/{voice_id}/audio")
def cloned_voice_audio(voice_id: str) -> FileResponse:
    resolved = get_cloned_voice(voice_id)
    if resolved is None:
        raise HTTPException(status_code=404, detail=f"Cloned voice '{voice_id}' not found.")
    record, wav_path = resolved
    return FileResponse(
        wav_path,
        media_type="audio/wav",
        filename=f"{record.id}{wav_path.suffix or '.wav'}",
        headers=private_cache_headers(),
    )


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
    # Studio fields; omitted values keep an existing voice's stored settings.
    seed: Optional[int] = None
    locked: Optional[bool] = None
    variant_id: str = ""
    takes_history: List[Dict[str, Any]] = Field(default_factory=list)


class DesignedTakesRequest(BaseModel):
    text: str
    instruct: str = ""
    engine_id: str = ""
    provider_id: str = ""
    variant_id: str = ""
    language: str = "en-US"
    speed: float = 1.0
    count: int = Field(default=1, ge=1, le=5)
    seeds: Optional[List[int]] = None
    use_gpu: Optional[bool] = None
    allow_cpu_fallback: bool = False


class DesignedVoiceLockRequest(BaseModel):
    name: str
    instruct: str
    engine_id: str = ""
    provider_id: str = ""
    seed: Optional[int] = None
    language_mode: str = "en"
    attributes: Dict[str, str] = Field(default_factory=dict)
    voice_id: str | None = None
    variant_id: str = ""
    language: str = "en-US"
    speed: Optional[float] = None
    use_gpu: Optional[bool] = None
    takes_history: List[Dict[str, Any]] = Field(default_factory=list)
    generate_anchor: bool = True


class DesignedVoiceAnchorRequest(BaseModel):
    seed: Optional[int] = None
    language_mode: str = ""
    language: str = ""
    speed: Optional[float] = None
    use_gpu: Optional[bool] = None


@router.get("/api/voices/designed/schema")
def designed_voice_schema() -> dict:
    return get_design_schema()


@router.get("/api/voices/designed")
def get_designed_voices(provider_id: str | None = Query(default=None)) -> dict:
    return {
        "voices": [
            _serialize_designed(rec)
            for rec in list_designed_voices(provider_id=provider_id)
        ],
    }


@router.post("/api/voices/designed/takes")
def designed_voice_takes(payload: DesignedTakesRequest, request: Request) -> Any:
    """Generate candidate takes without saving anything to disk."""
    runtime = get_runtime(request)
    settings = runtime.settings_service.get_all()
    use_gpu = bool(settings.get("use_gpu", True)) if payload.use_gpu is None else payload.use_gpu
    speed = float(settings.get("speed", 1.0)) if payload.speed is None else payload.speed
    engine_id = (payload.engine_id or payload.provider_id or "omnivoice").strip().lower()
    try:
        takes = generate_takes(
            engine_id,
            payload.instruct,
            payload.text,
            language=payload.language,
            speed=speed,
            count=payload.count,
            seeds=payload.seeds,
            variant_id=payload.variant_id,
            use_gpu=use_gpu,
            allow_cpu_fallback=payload.allow_cpu_fallback,
            activity_registry=runtime.activity,
        )
    except Exception as exc:
        return _error_response(exc)
    return {"takes": takes}


class DesignedTakesCancelRequest(BaseModel):
    """Optional provider filter for cancelling take generation."""

    provider: str = ""
    engine_id: str = ""


@router.post("/api/voices/designed/takes/cancel")
def cancel_designed_voice_takes(
    payload: Optional[DesignedTakesCancelRequest] = None,
) -> dict:
    """Stop running take generation and release the engine's GPU worker.

    Closing the Voice Designer modal calls this so an in-flight take cannot
    keep the GPU busy until the worker timeout.
    """
    engine_id = (
        ((payload.provider or payload.engine_id) if payload is not None else "")
        .strip()
        .lower()
    )
    return {"cancelled": cancel_designed_takes(engine_id)}


@router.get("/api/voices/designed/takes/{take_id}/audio")
def designed_take_audio(take_id: str) -> Response:
    wav_bytes = get_take_audio(take_id)
    if not wav_bytes:
        raise HTTPException(status_code=404, detail="This take has expired; generate a new one.")
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers=no_store_headers(),
    )


@router.post("/api/voices/designed/lock")
def lock_designed_voice(payload: DesignedVoiceLockRequest, request: Request) -> Any:
    """Lock a designed voice, keeping its seed and saving an anchor if possible."""
    runtime = get_runtime(request)
    settings = runtime.settings_service.get_all()
    use_gpu = bool(settings.get("use_gpu", True)) if payload.use_gpu is None else payload.use_gpu
    speed = float(settings.get("speed", 1.0)) if payload.speed is None else payload.speed
    engine_id = (payload.engine_id or payload.provider_id or "omnivoice").strip().lower()
    try:
        result = lock_and_save_designed_voice(
            engine_id=engine_id,
            name=payload.name,
            instruct=payload.instruct,
            seed=payload.seed,
            language_mode=payload.language_mode,
            attributes=payload.attributes,
            voice_id=payload.voice_id,
            variant_id=payload.variant_id,
            language=payload.language,
            speed=speed,
            use_gpu=use_gpu,
            takes_history=payload.takes_history,
            generate_anchor=payload.generate_anchor,
            activity_registry=runtime.activity,
        )
    except Exception as exc:
        return _error_response(exc)
    return result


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
            seed=payload.seed,
            locked=payload.locked,
            variant_id=payload.variant_id or None,
            takes_history=payload.takes_history or None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "voice": _serialize_designed(rec),
        "voices": [
            _serialize_designed(item)
            for item in list_designed_voices(provider_id=payload.provider_id)
        ],
    }


@router.post("/api/voices/designed/{voice_id}/upgrade-anchor")
def upgrade_designed_voice_anchor_endpoint(
    voice_id: str,
    request: Request,
    payload: DesignedVoiceAnchorRequest | None = None,
) -> Any:
    """Generate an anchor recording for an already saved designed voice."""
    if get_designed_voice(voice_id) is None:
        raise HTTPException(status_code=404, detail=f"Designed voice '{voice_id}' not found.")
    runtime = get_runtime(request)
    settings = runtime.settings_service.get_all()
    body = payload or DesignedVoiceAnchorRequest()
    use_gpu = bool(settings.get("use_gpu", True)) if body.use_gpu is None else body.use_gpu
    speed = float(settings.get("speed", 1.0)) if body.speed is None else body.speed
    try:
        return upgrade_designed_voice_anchor(
            voice_id,
            seed=body.seed,
            language_mode=body.language_mode,
            language=body.language,
            speed=speed,
            use_gpu=use_gpu,
            activity_registry=runtime.activity,
        )
    except Exception as exc:
        return _error_response(exc)


class DesignedVoiceDuplicateRequest(BaseModel):
    name: str | None = None


@router.post("/api/voices/designed/{voice_id}/duplicate", status_code=201)
def duplicate_designed_voice_endpoint(
    voice_id: str, payload: DesignedVoiceDuplicateRequest | None = None
) -> dict:
    try:
        duplicated = duplicate_designed_voice(
            voice_id, name=payload.name if payload is not None else None
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if duplicated is None:
        raise HTTPException(status_code=404, detail=f"Designed voice '{voice_id}' not found.")
    provider_id = duplicated.provider_id
    return {
        "voice": _serialize_designed(duplicated),
        "voices": [
            _serialize_designed(rec)
            for rec in list_designed_voices(provider_id=provider_id)
        ],
    }


@router.delete("/api/voices/designed/{voice_id}")
def remove_designed_voice(voice_id: str) -> dict:
    deleted = delete_designed_voice(voice_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Designed voice '{voice_id}' not found.")
    return {
        "deleted": True,
        "voices": [_serialize_designed(item) for item in list_designed_voices()],
    }
