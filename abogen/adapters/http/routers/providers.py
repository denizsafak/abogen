"""AI TTS Provider discovery, configuration, live reload, and scaffolding endpoints."""

from __future__ import annotations

import re
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from abogen.adapters.http.runtime import AppRuntime
from abogen.domain.voice_catalog import build_voice_catalog
from abogen.tts_plugin.plugin_manager import (
    get_plugin_manager,
    get_plugin_search_dirs,
    get_user_plugins_dir,
)
from abogen.tts_plugin.utils import get_voices

router = APIRouter(prefix="/api/providers", tags=["providers"])

_VALID_SLUG_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")


class SetDefaultProviderRequest(BaseModel):
    provider_id: str
    default_voice: Optional[str] = None


class ScaffoldProviderRequest(BaseModel):
    id: str = Field(..., description="Lowercase plugin ID, e.g. my_custom_tts")
    name: str = Field(..., description="Human-readable display name")
    description: str = Field(default="Custom text-to-speech plugin for Abogen")
    author: str = Field(default="User")


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def _serialize_provider_voices(plugin_id: str, manifest: Any, kokoro_catalog: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    if plugin_id == "kokoro":
        return [
            {
                "id": item["id"],
                "display_name": item.get("display_name", item["id"]),
                "language": item.get("language", "en-US"),
                "language_label": item.get("language_label", "English"),
                "gender": item.get("gender", "Unknown"),
                "tags": [item.get("language", ""), item.get("gender", "").lower()],
            }
            for item in kokoro_catalog
        ]

    raw_voices = getattr(manifest, "voices", None)
    if raw_voices is not None:
        return [
            {
                "id": v.id,
                "display_name": v.name or v.id,
                "language": next((t for t in v.tags if t not in ("male", "female")), "en"),
                "language_label": "Multilingual" if "multilingual" in v.tags else "Built-in",
                "gender": "Female" if "female" in v.tags else ("Male" if "male" in v.tags else "Neutral"),
                "tags": list(v.tags),
            }
            for v in raw_voices
        ]

    try:
        ids = get_voices(plugin_id)
    except Exception:
        ids = ()
    return [
        {
            "id": vid,
            "display_name": vid,
            "language": "en",
            "language_label": "Built-in",
            "gender": "Neutral",
            "tags": [],
        }
        for vid in ids
    ]


def build_providers_payload(runtime: AppRuntime) -> Dict[str, Any]:
    """Assemble full metadata, parameters, and voices for all discovered TTS plugins."""
    manager = get_plugin_manager()
    settings = runtime.settings_service.get_all()
    default_provider = str(settings.get("default_tts_provider") or "kokoro")
    try:
        kokoro_catalog = build_voice_catalog()
    except Exception:
        kokoro_catalog = []

    providers: List[Dict[str, Any]] = []
    for manifest in manager.list_plugins():
        voices = _serialize_provider_voices(manifest.id, manifest, kokoro_catalog)
        params = [asdict(p) for p in manifest.engine.parameters]
        requires = asdict(manifest.requires) if manifest.requires is not None else {}
        providers.append(
            {
                "id": manifest.id,
                "name": manifest.name,
                "version": manifest.version,
                "description": manifest.description,
                "author": manifest.author,
                "source": manager.get_plugin_source(manifest.id),
                "path": manager.get_plugin_path(manifest.id),
                "capabilities": list(manifest.capabilities),
                "requires": requires,
                "parameters": params,
                "voices": voices,
                "default_voice": voices[0]["id"] if voices else "",
            }
        )

    if not any(p["id"] == default_provider for p in providers) and providers:
        default_provider = providers[0]["id"]

    return {
        "default_provider": default_provider,
        "plugin_dirs": [str(p) for p, _ in get_plugin_search_dirs()],
        "user_plugins_dir": str(get_user_plugins_dir()),
        "load_errors": manager.list_load_errors(),
        "providers": providers,
    }


@router.get("")
def list_providers(request: Request) -> Dict[str, Any]:
    return build_providers_payload(_get_runtime(request))


@router.post("/reload")
def reload_providers(request: Request) -> Dict[str, Any]:
    get_plugin_manager().reload()
    return build_providers_payload(_get_runtime(request))


@router.post("/default")
def set_default_provider(payload: SetDefaultProviderRequest, request: Request) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    manager = get_plugin_manager()
    provider_id = payload.provider_id.strip()
    if not manager.has_plugin(provider_id):
        raise HTTPException(status_code=404, detail=f"Unknown TTS provider: {provider_id}")

    patch: Dict[str, Any] = {"default_tts_provider": provider_id}
    if payload.default_voice and payload.default_voice.strip():
        patch["default_voice"] = payload.default_voice.strip()
    runtime.settings_service.update(patch)
    return build_providers_payload(runtime)


_INIT_TEMPLATE = '''"""Custom Abogen TTS plugin: {name}."""

from __future__ import annotations

from pathlib import Path

from abogen.tts_plugin.engine import Engine
from abogen.tts_plugin.host_context import HostContext
from abogen.tts_plugin.manifest import (
    AudioFormatManifest,
    EngineManifest,
    ModelManifest,
    ParameterManifest,
    PluginManifest,
    RequirementManifest,
    VoiceManifest,
    VoiceSourceManifest,
)
from abogen.tts_plugin.types import EngineConfig

from .engine import CustomEngine

PLUGIN_MANIFEST = PluginManifest(
    id="{plugin_id}",
    name="{name}",
    version="0.1.0",
    api_version="1.0",
    description="{description}",
    author="{author}",
    capabilities=("voice_list",),
    requires=RequirementManifest(internet=False),
    engine=EngineManifest(
        voiceSources=(
            VoiceSourceManifest(
                id="builtin",
                name="Built-in Voices",
                type="list",
                config={{}},
            ),
        ),
        parameters=(
            ParameterManifest(
                id="speed",
                name="Speed",
                description="Speech rate multiplier",
                type="float",
                default=1.0,
                min=0.5,
                max=2.0,
                step=0.1,
            ),
        ),
        audioFormats=(AudioFormatManifest(mime="audio/wav", extension="wav"),),
    ),
    voices=(
        VoiceManifest(id="default", name="Default Voice", tags=("en",)),
    ),
)

MODEL_REQUIREMENTS: list[ModelManifest] = []


def create_engine(
    context: HostContext,
    model_path: Path | None,
    config: EngineConfig,
) -> Engine:
    """Instantiate the custom TTS engine."""
    del context, model_path, config
    return CustomEngine()
'''

_ENGINE_TEMPLATE = '''"""Starter Engine/EngineSession implementation for {name}."""

from __future__ import annotations

import numpy as np

from abogen.tts_plugin.engine import Engine, EngineSession
from abogen.tts_plugin.manifest import VoiceManifest
from abogen.tts_plugin.types import (
    AudioFormat,
    AudioSegment,
    Duration,
    SynthesisRequest,
    SynthesizedAudio,
)


class CustomSession(EngineSession):
    """Stateful synthesis session for {name}."""

    def synthesize(self, request: SynthesisRequest) -> SynthesizedAudio:
        # TODO: Replace this placeholder audio generator with your TTS model inference.
        sample_rate = 24000
        duration_sec = max(0.3, min(3.0, len(request.text) * 0.04))
        samples = np.zeros(int(sample_rate * duration_sec), dtype=np.float32)
        pcm = samples.tobytes()
        segment = AudioSegment(
            graphemes=request.text,
            audio=pcm,
            sample_rate=sample_rate,
            tokens=(),
        )
        return SynthesizedAudio(
            data=pcm,
            format=AudioFormat(mime="audio/pcm", extension="pcm"),
            duration=Duration(seconds=duration_sec),
            segments=(segment,),
        )

    def dispose(self) -> None:
        return None


class CustomEngine(Engine):
    """Custom TTS Engine template."""

    def listVoices(self, source_id: str) -> list[VoiceManifest]:
        del source_id
        return [VoiceManifest(id="default", name="Default Voice", tags=("en",))]

    def supportedFormats(self) -> list[AudioFormat]:
        return [AudioFormat(mime="audio/pcm", extension="pcm")]

    def createSession(self) -> EngineSession:
        return CustomSession()

    def dispose(self) -> None:
        return None
'''


@router.post("/scaffold", status_code=201)
def scaffold_provider(payload: ScaffoldProviderRequest, request: Request) -> Dict[str, Any]:
    plugin_id = payload.id.strip().lower().replace("-", "_")
    if not _VALID_SLUG_RE.match(plugin_id):
        raise HTTPException(
            status_code=400,
            detail="Plugin ID must start with a letter and use 2-32 lowercase letters, digits, or underscores.",
        )

    manager = get_plugin_manager()
    if manager.has_plugin(plugin_id):
        raise HTTPException(status_code=409, detail=f"Plugin '{plugin_id}' already exists.")

    target_dir = get_user_plugins_dir() / plugin_id
    if target_dir.exists():
        raise HTTPException(status_code=409, detail=f"Directory already exists: {target_dir}")

    target_dir.mkdir(parents=True, exist_ok=True)
    safe_name = payload.name.strip().replace('"', '\\"') or plugin_id
    safe_desc = payload.description.strip().replace('"', '\\"') or "Custom TTS plugin"
    safe_author = payload.author.strip().replace('"', '\\"') or "User"

    (target_dir / "__init__.py").write_text(
        _INIT_TEMPLATE.format(
            plugin_id=plugin_id,
            name=safe_name,
            description=safe_desc,
            author=safe_author,
        ),
        encoding="utf-8",
    )
    (target_dir / "engine.py").write_text(
        _ENGINE_TEMPLATE.format(name=safe_name),
        encoding="utf-8",
    )

    manager.reload()
    data = build_providers_payload(_get_runtime(request))
    data["created_dir"] = str(target_dir)
    return data
