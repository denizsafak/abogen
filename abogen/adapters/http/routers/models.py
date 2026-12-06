"""Offline model status and pre-download endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Request

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import ModelDownloadRequest

router = APIRouter(prefix="/api/models", tags=["models"])


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


@router.get("/status")
def models_status(request: Request) -> dict:
    runtime = _get_runtime(request)
    summary = runtime.model_manager.get_status().to_dict()
    summary["downloading"] = runtime.model_manager.is_downloading
    return summary


@router.post("/download")
def models_download(
    request: Request,
    payload: ModelDownloadRequest = ModelDownloadRequest(),
) -> dict:
    runtime = _get_runtime(request)
    started = runtime.model_manager.start_download(categories=payload.categories)
    return {"started": started, "downloading": runtime.model_manager.is_downloading}


@router.post("/download/cancel")
def models_download_cancel(request: Request) -> dict:
    runtime = _get_runtime(request)
    cancelled = runtime.model_manager.cancel()
    return {"cancelled": cancelled}
