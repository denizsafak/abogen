"""FastAPI routers for Abogen HTTP API."""

from abogen.adapters.http.routers import (
    drafts,
    integrations,
    jobs,
    models,
    overrides,
    settings,
    system,
    voices,
)

__all__ = [
    "drafts",
    "integrations",
    "jobs",
    "models",
    "overrides",
    "settings",
    "system",
    "voices",
]
