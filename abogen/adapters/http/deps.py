"""Shared FastAPI dependencies and response helpers for HTTP routers."""

from __future__ import annotations

from typing import Dict

from fastapi import Request

from abogen.adapters.http.runtime import AppRuntime


def get_runtime(request: Request) -> AppRuntime:
    """Return the application runtime attached to the FastAPI app state."""
    return request.app.state.runtime


def no_store_headers() -> Dict[str, str]:
    """Headers for sensitive responses that must not be cached."""
    return {"Cache-Control": "no-store"}


def private_cache_headers() -> Dict[str, str]:
    """Headers for sensitive responses that must not be cached or shared."""
    return {"Cache-Control": "private, no-store"}


__all__ = [
    "get_runtime",
    "no_store_headers",
    "private_cache_headers",
]
