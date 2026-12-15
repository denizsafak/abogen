"""LLM configuration contract shared by domain normalization and integrations."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LLMConfiguration:
    """Connection settings for an OpenAI-compatible LLM endpoint."""

    base_url: str
    api_key: str
    model: str
    timeout: float = 30.0

    def is_configured(self) -> bool:
        return bool(self.base_url.strip() and self.model.strip())
