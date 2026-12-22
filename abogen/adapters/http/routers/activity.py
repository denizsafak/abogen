"""Unified activity feed for background work."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query, Request

from abogen.adapters.http.deps import get_runtime
from abogen.adapters.http.runtime import AppRuntime

router = APIRouter(prefix="/api/activity", tags=["activity"])


def _public_log_path(value: Any, runtime: AppRuntime) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if runtime.local_machine:
        return raw
    return Path(raw).name


def _public_activity_item(item: Any, runtime: AppRuntime) -> Any:
    if runtime.local_machine or not isinstance(item, dict):
        return item
    cleaned: Dict[str, Any] = dict(item)
    if "log_path" in cleaned:
        cleaned["log_path"] = _public_log_path(cleaned.get("log_path"), runtime)
    metadata = cleaned.get("metadata")
    if isinstance(metadata, dict):
        meta = dict(metadata)
        for key in ("path", "url"):
            value = meta.get(key)
            if isinstance(value, str) and value.startswith(("/", "\\")):
                meta[key] = _public_log_path(value, runtime)
        cleaned["metadata"] = meta
    return cleaned


@router.get("")
def list_activity(
    request: Request,
    kind: Optional[str] = None,
    state: Optional[str] = None,
    limit: int = Query(default=100, ge=1, le=200),
) -> dict:
    runtime = get_runtime(request)
    kinds = [item.strip() for item in (kind or "").split(",") if item.strip()]
    states = [item.strip() for item in (state or "").split(",") if item.strip()]
    items = runtime.activity.list(kinds=kinds, states=states, limit=limit)
    if not runtime.local_machine:
        items = [_public_activity_item(item, runtime) for item in items]
    return {
        "items": items,
        "summary": runtime.activity.summary(),
    }


@router.get("/summary")
def activity_summary(request: Request) -> dict:
    return get_runtime(request).activity.summary()


@router.post("/clear")
def clear_finished(request: Request) -> dict:
    cleared = get_runtime(request).activity.clear_finished()
    return {"cleared": cleared}


@router.get("/{activity_id}/log")
def activity_log(
    activity_id: str,
    request: Request,
    max_chars: int = Query(default=200_000, ge=1, le=2_000_000),
) -> dict:
    runtime = get_runtime(request)
    record = runtime.activity.get(activity_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Activity not found")
    return {
        "activity_id": activity_id,
        "log": runtime.activity.read_log(activity_id, max_chars=max_chars),
        "path": _public_log_path(record.log_path, runtime),
    }


def _job_id(record) -> str:
    return str((record.metadata or {}).get("job_id") or "")


@router.post("/{activity_id}/cancel")
def cancel_activity(activity_id: str, request: Request) -> dict:
    runtime = get_runtime(request)
    record = runtime.activity.get(activity_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Activity not found")
    job_id = _job_id(record)
    if record.kind == "audiobook" and job_id:
        try:
            runtime.job_manager.cancel(job_id)
        except Exception as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    cancelled = runtime.activity.cancel(activity_id)
    return {"cancelled": cancelled, "activity_id": activity_id}


@router.post("/{activity_id}/pause")
def pause_activity(activity_id: str, request: Request) -> dict:
    runtime = get_runtime(request)
    record = runtime.activity.get(activity_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Activity not found")
    job_id = _job_id(record)
    if record.kind != "audiobook" or not job_id:
        raise HTTPException(
            status_code=400, detail="Only audiobook conversions can be paused."
        )
    paused = runtime.job_manager.pause(job_id)
    if paused:
        runtime.activity.update(
            activity_id, state="paused", message="Paused", actions=["cancel", "open"]
        )
    return {"paused": paused, "activity_id": activity_id}


@router.post("/{activity_id}/resume")
def resume_activity(activity_id: str, request: Request) -> dict:
    runtime = get_runtime(request)
    record = runtime.activity.get(activity_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Activity not found")
    job_id = _job_id(record)
    if record.kind != "audiobook" or not job_id:
        raise HTTPException(
            status_code=400, detail="Only audiobook conversions can be resumed."
        )
    resumed = runtime.job_manager.resume(job_id)
    if resumed:
        runtime.activity.update(
            activity_id, state="running", message="Resuming", actions=["cancel", "open"]
        )
    return {"resumed": resumed, "activity_id": activity_id}


@router.post("/{activity_id}/retry")
def retry_activity(activity_id: str, request: Request) -> dict:
    runtime = get_runtime(request)
    record = runtime.activity.get(activity_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Activity not found")
    metadata = record.metadata or {}
    engine_id = str(metadata.get("engine_id") or "")
    variant_id = str(metadata.get("variant_id") or "")
    model_id = str(metadata.get("model_id") or "")
    if record.kind == "runtime_update":
        result = runtime.engine_service.start_runtime_update(automatic=False)
    elif record.kind in {"runtime_install", "runtime_repair"} and engine_id:
        result = runtime.engine_service.start_runtime_install(
            engine_id, repair=record.kind == "runtime_repair"
        )
    elif record.kind == "model_download" and (
        engine_id == "spacy"
        or variant_id.startswith("spacy:")
        or record.id.startswith("spacy:")
    ):
        spacy_name = model_id
        if not spacy_name and variant_id.startswith("spacy:"):
            spacy_name = variant_id.split(":", 1)[1]
        if not spacy_name and record.id.startswith("spacy:"):
            spacy_name = record.id.split(":", 1)[1]
        if not spacy_name:
            raise HTTPException(
                status_code=400,
                detail="This spaCy activity does not record a model name.",
            )
        result = runtime.model_manager.start_spacy_model_install(spacy_name)
    elif record.kind == "model_download" and variant_id:
        result = runtime.engine_service.start_install(variant_id)
    elif record.kind == "audiobook" and metadata.get("job_id"):
        try:
            runtime.job_manager.retry(str(metadata["job_id"]))
            result = {"started": True}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        raise HTTPException(status_code=400, detail="This item cannot be retried.")
    if not result.get("started"):
        raise HTTPException(
            status_code=409,
            detail=str(result.get("message") or "Could not start the task."),
        )
    return result


@router.delete("/{activity_id}")
def dismiss_activity(activity_id: str, request: Request) -> dict:
    runtime = get_runtime(request)
    if runtime.activity.get(activity_id) is None:
        raise HTTPException(status_code=404, detail="Activity not found")
    dismissed = runtime.activity.dismiss(activity_id)
    if not dismissed:
        raise HTTPException(
            status_code=409,
            detail="Cancel this running task before dismissing it.",
        )
    return {"dismissed": True, "activity_id": activity_id}
