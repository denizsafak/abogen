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
from abogen.tts_plugin.api_providers import (
    API_PROVIDER_PRESETS,
    ApiProviderConfig,
    ApiProviderStore,
    test_api_provider,
)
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
    default_model: Optional[str] = None


class ScaffoldProviderRequest(BaseModel):
    id: str = Field(..., description="Lowercase plugin ID, e.g. my_custom_tts")
    name: str = Field(..., description="Human-readable display name")
    description: str = Field(default="Custom text-to-speech plugin for Abogen")
    author: str = Field(default="User")


class ApiProviderUpsertRequest(BaseModel):
    id: str
    name: str
    base_url: str
    api_key: str = ""
    description: str = ""
    default_model: str = ""
    default_voice: str = "alloy"
    models: List[Any] = Field(default_factory=list)
    voices: List[str] = Field(default_factory=list)
    headers: Dict[str, str] = Field(default_factory=dict)
    timeout: float = 60.0
    enabled: bool = True
    preset: str = ""


class ApiProviderTestRequest(BaseModel):
    provider_id: Optional[str] = None
    base_url: str
    api_key: str = ""
    headers: Dict[str, str] = Field(default_factory=dict)
    timeout: float = 15.0
    use_saved_key: bool = True


class ApiProviderImportRequest(BaseModel):
    config: Dict[str, Any]
    replace: bool = False


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def _provider_supported_languages(
    plugin_id: str,
    kokoro_catalog: List[Dict[str, str]],
) -> List[Dict[str, str]]:
    if plugin_id == "supertonic":
        try:
            from plugins.supertonic.engine import supported_languages as supertonic_supported_languages

            return [
                {"code": lang.value, "label": lang.display_name}
                for lang in supertonic_supported_languages()
            ]
        except Exception:
            return [{"code": "en-US", "label": "American English"}]
    if plugin_id == "kokoro":
        seen: Dict[str, str] = {}
        for item in kokoro_catalog:
            code = str(item.get("language") or "").strip()
            if code and code not in seen:
                seen[code] = str(item.get("language_label") or code)
        return [{"code": code, "label": label} for code, label in seen.items()]
    return [{"code": "en-US", "label": "American English"}]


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

    if plugin_id == "supertonic":
        try:
            from plugins.supertonic.engine import supported_languages as supertonic_supported_languages

            lang_codes = [lang.value for lang in supertonic_supported_languages()]
        except Exception:
            lang_codes = ["en-US", "na"]
        raw_voices = getattr(manifest, "voices", None) or ()
        return [
            {
                "id": v.id,
                "display_name": v.name or v.id,
                "language": "na",
                "language_label": "Multilingual (31 languages)",
                "languages": lang_codes,
                "gender": "Female" if "female" in v.tags else ("Male" if "male" in v.tags else "Neutral"),
                "tags": list(v.tags),
            }
            for v in raw_voices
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


_BUILTIN_MODELS: Dict[str, List[Dict[str, Any]]] = {
    "kokoro": [
        {
            "id": "kokoro-82m",
            "name": "Kokoro 82M",
            "description": "Fast local neural TTS (82M, offline)",
            "free": True,
        }
    ],
    "supertonic": [
        {
            "id": "supertonic-3",
            "name": "Supertonic 3",
            "description": "Fast 44.1 kHz multilingual ONNX TTS (31 languages, offline)",
            "free": True,
        }
    ],
}


def build_providers_payload(runtime: AppRuntime) -> Dict[str, Any]:
    """Assemble full metadata, parameters, models, and voices for all discovered TTS providers."""
    manager = get_plugin_manager()
    settings = runtime.settings_service.get_all()
    default_provider = str(settings.get("default_tts_provider") or "kokoro")
    default_model = str(settings.get("default_tts_model") or "")
    try:
        kokoro_catalog = build_voice_catalog()
    except Exception:
        kokoro_catalog = []

    api_store = ApiProviderStore()
    api_configs_by_id = {cfg.id: cfg for cfg in api_store.list_providers()}

    providers: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for manifest in manager.list_plugins():
        seen_ids.add(manifest.id)
        voices = _serialize_provider_voices(manifest.id, manifest, kokoro_catalog)
        params = [asdict(p) for p in manifest.engine.parameters]
        requires = asdict(manifest.requires) if manifest.requires is not None else {}
        source = manager.get_plugin_source(manifest.id)
        api_cfg = api_configs_by_id.get(manifest.id) if source == "api" else None

        if api_cfg is not None:
            models = [
                {
                    "id": m.id,
                    "name": m.name or m.id,
                    "description": m.description,
                    "free": False,
                }
                for m in api_cfg.resolved_models()
            ]
            provider_default_model = api_cfg.default_model or (models[0]["id"] if models else "")
            provider_default_voice = api_cfg.default_voice or (voices[0]["id"] if voices else "")
        else:
            models = _BUILTIN_MODELS.get(
                manifest.id,
                [
                    {
                        "id": manifest.id,
                        "name": manifest.name,
                        "description": manifest.description,
                        "free": True,
                    }
                ],
            )
            provider_default_model = models[0]["id"] if models else manifest.id
            provider_default_voice = voices[0]["id"] if voices else ""

        entry: Dict[str, Any] = {
            "id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "description": manifest.description,
            "author": manifest.author,
            "source": source,
            "kind": "openai-compatible" if source == "api" else "local",
            "path": manager.get_plugin_path(manifest.id),
            "capabilities": list(manifest.capabilities),
            "requires": requires,
            "parameters": params,
            "models": models,
            "default_model": provider_default_model,
            "voices": voices,
            "default_voice": provider_default_voice,
            "supported_languages": _provider_supported_languages(manifest.id, kokoro_catalog),
        }
        if api_cfg is not None:
            pub = api_cfg.to_public_dict()
            entry.update(
                {
                    "base_url": pub["base_url"],
                    "has_api_key": pub["has_api_key"],
                    "api_key_masked": pub["api_key_masked"],
                    "headers": pub["headers"],
                    "timeout": pub["timeout"],
                    "enabled": pub["enabled"],
                    "preset": pub["preset"],
                }
            )
        providers.append(entry)

    # Include disabled API providers in the management list as well
    for pid, api_cfg in api_configs_by_id.items():
        if pid in seen_ids:
            continue
        pub = api_cfg.to_public_dict()
        providers.append(
            {
                "id": api_cfg.id,
                "name": api_cfg.name,
                "version": "1.0.0",
                "description": api_cfg.description or f"OpenAI-compatible API ({api_cfg.base_url})",
                "author": "API Provider",
                "source": "api",
                "kind": "openai-compatible",
                "path": str(api_store.path),
                "capabilities": ["voice_list"],
                "requires": {"internet": True},
                "parameters": [],
                "models": [
                    {
                        "id": m["id"],
                        "name": m["name"],
                        "description": m.get("description", ""),
                        "free": False,
                    }
                    for m in pub["models"]
                ],
                "default_model": pub["default_model"],
                "voices": [
                    {
                        "id": v,
                        "display_name": v,
                        "language": "en",
                        "language_label": "API",
                        "gender": "Neutral",
                        "tags": ["api"],
                    }
                    for v in pub["voices"]
                ],
                "default_voice": pub["default_voice"],
                "base_url": pub["base_url"],
                "has_api_key": pub["has_api_key"],
                "api_key_masked": pub["api_key_masked"],
                "headers": pub["headers"],
                "timeout": pub["timeout"],
                "enabled": pub["enabled"],
                "preset": pub["preset"],
            }
        )

    if not any(p["id"] == default_provider for p in providers) and providers:
        default_provider = providers[0]["id"]

    active_meta = next((p for p in providers if p["id"] == default_provider), None)
    if not default_model and active_meta:
        default_model = str(active_meta.get("default_model") or "")

    favorite_voices = [str(v) for v in (settings.get("favorite_voices") or []) if v]
    disabled_voices = [str(v) for v in (settings.get("disabled_voices") or []) if v]

    return {
        "default_provider": default_provider,
        "default_model": default_model,
        "default_voice": str(settings.get("default_voice") or ""),
        "favorite_voices": favorite_voices,
        "disabled_voices": disabled_voices,
        "plugin_dirs": [str(p) for p, _ in get_plugin_search_dirs()],
        "user_plugins_dir": str(get_user_plugins_dir()),
        "api_providers_file": str(api_store.path),
        "load_errors": manager.list_load_errors(),
        "presets": list(API_PROVIDER_PRESETS.values()),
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
    if payload.default_model is not None:
        patch["default_tts_model"] = payload.default_model.strip()
    runtime.settings_service.update(patch)
    return build_providers_payload(runtime)


@router.post("/api")
def upsert_api_provider(payload: ApiProviderUpsertRequest, request: Request) -> Dict[str, Any]:
    try:
        cfg = ApiProviderConfig.from_dict(
            payload.id,
            {
                "name": payload.name,
                "base_url": payload.base_url,
                "api_key": payload.api_key,
                "description": payload.description,
                "default_model": payload.default_model,
                "default_voice": payload.default_voice,
                "models": payload.models,
                "voices": payload.voices,
                "headers": payload.headers,
                "timeout": payload.timeout,
                "enabled": payload.enabled,
                "preset": payload.preset,
            },
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not cfg.base_url:
        raise HTTPException(status_code=400, detail="Base URL is required")

    store = ApiProviderStore()
    store.upsert_provider(cfg, preserve_existing_key=True)
    get_plugin_manager().reload()
    return build_providers_payload(_get_runtime(request))


@router.delete("/api/{provider_id}")
def delete_api_provider(provider_id: str, request: Request) -> Dict[str, Any]:
    store = ApiProviderStore()
    if not store.delete_provider(provider_id):
        raise HTTPException(status_code=404, detail=f"API provider '{provider_id}' not found")
    get_plugin_manager().reload()
    return build_providers_payload(_get_runtime(request))


@router.post("/api/test")
def test_api_provider_endpoint(payload: ApiProviderTestRequest) -> Dict[str, Any]:
    api_key = payload.api_key
    if not api_key.strip() and payload.use_saved_key and payload.provider_id:
        saved = ApiProviderStore().get_provider(payload.provider_id)
        if saved is not None:
            api_key = saved.api_key
    return test_api_provider(
        payload.base_url,
        api_key,
        headers=payload.headers,
        timeout=payload.timeout,
    )


@router.get("/api/config")
def export_api_providers_config() -> Dict[str, Any]:
    store = ApiProviderStore()
    return {
        "path": str(store.path),
        "config": store.export_providers_json(include_masked_only=True),
    }


@router.post("/api/config")
def import_api_providers_config(payload: ApiProviderImportRequest, request: Request) -> Dict[str, Any]:
    store = ApiProviderStore()
    try:
        store.import_providers_json(payload.config, replace=payload.replace)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    get_plugin_manager().reload()
    return build_providers_payload(_get_runtime(request))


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
