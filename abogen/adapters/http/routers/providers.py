"""AI TTS Provider discovery, configuration, live reload, and scaffolding endpoints."""

from __future__ import annotations

import copy
import json
import re
import threading
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from abogen.constants import LANGUAGE_LABELS
from abogen.adapters.http.deps import get_runtime
from abogen.adapters.http.runtime import AppRuntime
from abogen.domain.cloned_voices import list_cloned_voices
from abogen.domain.designed_voices import list_designed_voices
from abogen.domain.languages import (
    MAJOR_MULTILINGUAL_100,
    MULTILINGUAL_ENGINE_PROFILES,
    language_label,
    load_omnivoice_languages,
    native_name_for_code,
    normalize_language_code,
    resolve_supported_language,
)
from abogen.domain.voice_catalog import build_voice_catalog
from abogen.tts_plugin.api_providers import (
    API_PROVIDER_PRESETS,
    ApiProviderConfig,
    ApiProviderStore,
    is_env_reference,
    provider_secret_env_references,
    test_api_provider,
    voice_language_tag,
    voice_models_for,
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
    id: str = Field(..., max_length=32, description="Lowercase plugin ID, e.g. my_custom_tts")
    name: str = Field(..., max_length=120, description="Human-readable display name")
    description: str = Field(
        default="Custom text-to-speech plugin for Abogen", max_length=500
    )
    author: str = Field(default="User", max_length=120)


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
    adapter: str = ""
    max_chars: int = 0


class ApiProviderTestRequest(BaseModel):
    provider_id: Optional[str] = None
    base_url: str
    api_key: str = ""
    headers: Dict[str, str] = Field(default_factory=dict)
    timeout: float = 15.0
    use_saved_key: bool = True
    adapter: str = ""
    preset: str = ""


class ApiProviderImportRequest(BaseModel):
    config: Dict[str, Any]
    replace: bool = False


def _is_local_machine(runtime: Any) -> bool:
    return bool(getattr(runtime, "local_machine", True))


_LANGUAGE_TAG_RE = re.compile(r"^[a-z]{2}(?:-[A-Z]{2})?$")


def _language_entry(code: str, label: str = "", native_name: str = "") -> Dict[str, str]:
    """Build one canonical ``{code, label, native_name?}`` language item."""
    resolved_label = label or language_label(code) or code
    resolved_native = native_name or native_name_for_code(code)
    entry: Dict[str, str] = {"code": code, "label": resolved_label}
    if resolved_native and resolved_native.lower() != resolved_label.lower():
        entry["native_name"] = resolved_native
    return entry


def _provider_language_codes(plugin_id: str) -> List[str]:
    """Return every language code supported by a local engine's variants.

    The engine manifest is the single source of truth, so no engine silently
    falls back to a short hard-coded subset. Descriptive values such as
    ``"600+ languages"`` are skipped here; the UI shows them in the model
    setup dialog, while the Voices language filter keeps concrete codes.
    """
    try:
        from abogen.domain.engine_manifest import get_engine

        engine = get_engine(plugin_id)
    except Exception:
        engine = None
    if engine is None:
        return []
    codes: List[str] = []
    for variant in engine.variants:
        for raw in (*variant.languages, *engine.languages):
            code = normalize_language_code(raw)
            if not code or code == "na":
                continue
            if code not in codes:
                codes.append(code)
    return codes


def _provider_supported_languages(
    plugin_id: str,
    kokoro_catalog: List[Dict[str, str]],
) -> List[Dict[str, str]]:
    codes = _provider_language_codes(plugin_id)
    if codes:
        kokoro_labels = (
            {
                normalize_language_code(item.get("language")): str(
                    item.get("language_label") or ""
                )
                for item in kokoro_catalog
            }
            if plugin_id == "kokoro"
            else {}
        )
        return [
            _language_entry(code, kokoro_labels.get(code) or "")
            for code in codes
        ]
    if plugin_id == "omnivoice":
        omni_langs = load_omnivoice_languages()
        if omni_langs:
            return [
                _language_entry(
                    str(item["code"]),
                    str(item["label"]),
                    str(item.get("native_name") or ""),
                )
                for item in omni_langs
            ]
    profile = MULTILINGUAL_ENGINE_PROFILES.get(plugin_id)
    if profile:
        return [_language_entry(code) for code in profile]
    return [_language_entry("en-US", "American English")]


def _variant_is_installed(variant_id: str) -> bool:
    try:
        from abogen.domain.engine_manifest import get_variant
        from abogen.application.engines.model_store import get_model_store

        pair = get_variant(variant_id)
        if pair is None:
            return False
        return bool(get_model_store().state_for(pair[0], pair[1]).installed)
    except Exception:
        return False


def _design_voice_variant_id(
    record: Any, *, install_cache: Optional[Dict[str, bool]] = None
) -> str:
    locked = bool(getattr(record, "locked", False))
    method = str(getattr(record, "consistency_method", "") or "").strip().lower()
    anchor_variant_id = str(getattr(record, "anchor_variant_id", "") or "").strip()
    if locked and method == "anchor" and anchor_variant_id:
        installed = None if install_cache is None else install_cache.get(anchor_variant_id)
        if installed is None:
            installed = _variant_is_installed(anchor_variant_id)
            if install_cache is not None:
                install_cache[anchor_variant_id] = installed
        if installed:
            return anchor_variant_id
    return str(getattr(record, "variant_id", "") or "").strip()


def _voice_variant_id(
    plugin_id: str,
    voice_id: str,
    *,
    cache: Optional[Dict[str, str]] = None,
    designed_by_id: Optional[Mapping[str, Any]] = None,
    install_cache: Optional[Dict[str, bool]] = None,
) -> str:
    """Return the exact variant that can synthesize one local voice.

    ``cache`` memoises the per-capability preference lookup so a 54-voice
    catalogue does not re-read settings for every speaker.
    """
    raw = str(voice_id or "").strip()
    if not raw:
        return ""
    from abogen.domain.engine_manifest import (
        CAPABILITY_PRESET_VOICES,
        CAPABILITY_VOICE_CLONING,
        CAPABILITY_VOICE_DESIGN,
    )
    from abogen.application.engines.selection import preferred_variant_for_engine

    memo = cache if cache is not None else {}

    def preferred(capability: str) -> str:
        if capability not in memo:
            memo[capability] = (
                preferred_variant_for_engine(plugin_id, capability) or ""
            )
        return memo[capability]

    lowered = raw.lower()
    if lowered.startswith("clone:"):
        return preferred(CAPABILITY_VOICE_CLONING)
    if lowered.startswith("design:"):
        record = None
        if designed_by_id is not None:
            cleaned = lowered[len("design:") :].strip()
            record = designed_by_id.get(cleaned)
            if record is None:
                record = designed_by_id.get(lowered)
        else:
            try:
                from abogen.domain.designed_voices import get_designed_voice

                record = get_designed_voice(raw)
            except Exception:
                record = None
        if record is not None:
            variant_id = _design_voice_variant_id(
                record, install_cache=install_cache
            )
            if variant_id:
                return variant_id
        return preferred(CAPABILITY_VOICE_DESIGN)
    return preferred(CAPABILITY_PRESET_VOICES)


def _annotate_local_voices(
    plugin_id: str,
    voices: List[Dict[str, Any]],
    *,
    designed_by_id: Optional[Mapping[str, Any]] = None,
) -> None:
    """Attach ``variant_id`` and owning ``model_id`` to every local voice."""
    cache: Dict[str, str] = {}
    install_cache: Dict[str, bool] = {}
    for voice in voices:
        voice["variant_id"] = _voice_variant_id(
            plugin_id,
            str(voice.get("id") or ""),
            cache=cache,
            designed_by_id=designed_by_id,
            install_cache=install_cache,
        )
        voice["model_id"] = plugin_id


def _engine_declares_preset_voices(plugin_id: str) -> bool:
    """Return True when some variant of a manifest engine ships preset voices.

    Engines without a domain ``EngineManifest`` (Kokoro, Supertonic and API
    providers) keep their existing behaviour. Engines that only clone or
    design voices must not advertise ``manifest.voices`` rows: those rows
    would be unplayable, because no variant can synthesize a preset speaker.
    """
    try:
        from abogen.domain.engine_manifest import (
            CAPABILITY_PRESET_VOICES,
            get_engine,
            variant_supports,
        )
    except Exception:
        return True
    engine = get_engine(plugin_id)
    if engine is None:
        return True
    return any(
        variant_supports(variant, CAPABILITY_PRESET_VOICES)
        for variant in engine.variants
    )


def _serialize_provider_voices(
    plugin_id: str,
    manifest: Any,
    kokoro_catalog: List[Dict[str, str]],
    *,
    cloned_records: Optional[List[Any]] = None,
    designed_records: Optional[List[Any]] = None,
) -> List[Dict[str, Any]]:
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
        lang_codes = _provider_language_codes("supertonic") or ["en-US"]
        raw_voices = getattr(manifest, "voices", None) or ()
        return [
            {
                "id": v.id,
                "display_name": v.name or v.id,
                "language": "na",
                "language_label": f"Multilingual ({len(lang_codes)} languages)",
                "languages": lang_codes,
                "gender": "Female" if "female" in v.tags else ("Male" if "male" in v.tags else "Neutral"),
                "tags": list(v.tags),
            }
            for v in raw_voices
        ]

    engine_language_codes = _provider_language_codes(plugin_id)
    multilingual_codes = engine_language_codes or list(MAJOR_MULTILINGUAL_100[:37])

    raw_voices = getattr(manifest, "voices", None)
    if raw_voices is not None:
        def _voice_language(voice: Any) -> str:
            # API-provider manifests tag each voice with its language;
            # fall back to any language-shaped tag, then English.
            for tag in voice.tags or ():
                if _LANGUAGE_TAG_RE.match(str(tag)):
                    return str(tag)
            return "en"

        def _serialize_generic(voice: Any) -> Dict[str, Any]:
            lang = _voice_language(voice)
            entry: Dict[str, Any] = {
                "id": voice.id,
                "display_name": voice.name or voice.id,
                "language": lang,
                "language_label": (
                    "Multilingual"
                    if "multilingual" in voice.tags or lang == "na"
                    else language_label(lang)
                ),
                # Empty when the provider does not publish a gender: the
                # UI hides the slot instead of showing a fake "Neutral".
                "gender": "Female" if "female" in voice.tags else ("Male" if "male" in voice.tags else ""),
                "tags": list(voice.tags),
            }
            if lang == "na" or "multilingual" in (voice.tags or ()):
                entry["languages"] = list(multilingual_codes)
            return entry

        out_voices = (
            [_serialize_generic(v) for v in raw_voices]
            if _engine_declares_preset_voices(plugin_id)
            else []
        )
        if "voice_cloning" in (getattr(manifest, "capabilities", ()) or ()):
            cloned = (
                cloned_records
                if cloned_records is not None
                else list_cloned_voices()
            )
            for rec in cloned:
                # A clone belongs to the model that created it. Clones saved
                # without an engine id stay visible everywhere, so reference
                # voices created before model binding remain accessible.
                if rec.engine_id and rec.engine_id != plugin_id:
                    continue
                out_voices.append(
                    {
                        "id": f"clone:{rec.id}",
                        "display_name": rec.name,
                        "language": "na",
                        "language_label": f"Cloned ({rec.duration_seconds:.1f}s)",
                        "languages": list(multilingual_codes),
                        "gender": "",
                        "tags": ["cloned", "local"],
                        "instruct": rec.instruct,
                    }
                )
        if "voice_design" in (getattr(manifest, "capabilities", ()) or ()):
            if designed_records is not None:
                pid = plugin_id.strip().lower()
                designed = [
                    rec for rec in designed_records if rec.provider_id == pid
                ]
            else:
                designed = list_designed_voices(provider_id=plugin_id)
            for rec in designed:
                out_voices.append(
                    {
                        "id": f"design:{rec.id}",
                        "display_name": rec.name,
                        "language": "na",
                        "language_label": "Designed voice",
                        "languages": list(multilingual_codes),
                        "gender": str((rec.attributes or {}).get("gender", "")).title(),
                        "tags": ["designed", "local"],
                    }
                )
        return out_voices

    try:
        ids = get_voices(plugin_id)
    except Exception:
        ids = ()
    return [
        {
            "id": vid,
            "display_name": vid,
            "language": "en",
            "language_label": language_label("en"),
            "gender": "",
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
    "kitten_tts": [
        {
            "id": "kitten-tts-mini-0.8",
            "name": "KittenTTS Mini 0.8",
            "description": "Lightweight CPU-first English ONNX TTS (~80 MB)",
            "free": True,
        }
    ],
    "pocket_tts": [
        {
            "id": "pocket-tts-b6369a24",
            "name": "Pocket TTS 100M",
            "description": "Kyutai 100M CPU-first TTS with zero-shot voice cloning (~236 MB)",
            "free": True,
        }
    ],
    "chatterbox": [
        {
            "id": "chatterbox-turbo",
            "name": "Chatterbox Turbo 350M",
            "description": "Low-latency MIT TTS with voice cloning & PerTh watermark",
            "free": True,
        },
        {
            "id": "chatterbox-multilingual",
            "name": "Chatterbox Multilingual 500M",
            "description": "23-language MIT TTS with voice cloning & PerTh watermark",
            "free": True,
        },
    ],
    "qwen3_tts": [
        {
            "id": "qwen3-tts-1.7b-customvoice",
            "name": "Qwen3-TTS Preset Voices (1.7B)",
            "description": "10-language expressive TTS with preset speakers & style instructions",
            "free": True,
        },
        {
            "id": "qwen3-tts-1.7b-base",
            "name": "Qwen3-TTS Voice Cloning (1.7B)",
            "description": "10-language zero-shot voice cloning checkpoint",
            "free": True,
        },
    ],
    "voxcpm": [
        {
            "id": "voxcpm-2-q8",
            "name": "VoxCPM 2 Q8_0 (Recommended)",
            "description": "30-language 48 kHz cloning and voice design via audio.cpp (Apache-2.0)",
            "free": True,
        }
    ],
    "audio8_tts": [
        {
            "id": "audio8-tts-0.6b",
            "name": "Audio8 TTS 0.6B",
            "description": "44.1 kHz multilingual zero-shot cloning (Apache-2.0)",
            "free": True,
        }
    ],
    "dots_tts": [
        {
            "id": "dots-tts-soar",
            "name": "Dot.TTS Soar",
            "description": "48 kHz zero-shot voice cloning (Apache-2.0)",
            "free": True,
        }
    ],
    "index_tts": [
        {
            "id": "indextts-2.5",
            "name": "IndexTTS 2.5",
            "description": "Multilingual cloning with emotion strength control (Apache-2.0)",
            "free": True,
        }
    ],
    "breeze_tts_2": [
        {
            "id": "breeze-tts-2-q8",
            "name": "Breeze-TTS-2 Local (Q8_0 / Non-Commercial)",
            "description": "EN/ZH expressive narration & cloning (personal/non-commercial license; commercial use requires BreezeBlue API)",
            "free": True,
        }
    ],
    "omnivoice": [
        {
            "id": "omnivoice-0.6b",
            "name": "OmniVoice 0.6B (CC-BY-NC)",
            "description": "600+ language zero-shot cloning & voice design (personal/non-commercial weights)",
            "free": True,
        }
    ],
}


def _api_supported_languages(voices: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Derive one normalized language list for an API provider's voices.

    Multilingual voices expose their concrete ``languages`` list instead of
    the ``"na"`` voice tag, so language selectors can offer the real choices.
    """
    seen: Dict[str, str] = {}
    for voice in voices:
        raw_codes: List[str] = []
        languages = voice.get("languages")
        if isinstance(languages, list) and languages:
            raw_codes.extend(str(code) for code in languages if code)
        else:
            voice_language = str(voice.get("language") or "").strip()
            if voice_language:
                raw_codes.append(voice_language)
        for raw in raw_codes:
            code = normalize_language_code(raw)
            if not code or code == "na" or code in seen:
                continue
            label = ""
            if code == str(voice.get("language") or "").strip():
                candidate = str(voice.get("language_label") or "").strip()
                if candidate and candidate.lower() not in {"api", "multilingual", code.lower()}:
                    label = candidate
            seen[code] = label or language_label(code)
    return [{"code": code, "label": label} for code, label in seen.items()]


def _serialize_disabled_api_voices(
    api_cfg: ApiProviderConfig, voices: List[str]
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for voice_id in voices:
        lang_tag = voice_language_tag(api_cfg, voice_id)
        out.append(
            {
                "id": voice_id,
                "display_name": voice_id,
                "language": lang_tag,
                "language_label": language_label(lang_tag),
                "gender": "",
                "tags": ["api", lang_tag],
                "models": voice_models_for(api_cfg, voice_id),
                "languages": (
                    list(MAJOR_MULTILINGUAL_100[:37]) if lang_tag == "na" else []
                ),
            }
        )
    return out


_PROVIDERS_CACHE_LOCK = threading.RLock()
_PROVIDERS_BUILD_LOCK = threading.Lock()
_PROVIDERS_CACHE: Dict[int, Tuple[Tuple[Any, ...], float, Dict[str, Any]]] = {}
_PROVIDERS_CACHE_TTL_SECONDS = 30.0
_PROVIDERS_CACHE_EPOCH = 0


def invalidate_providers_cache() -> None:
    """Clear the cached ``/api/providers`` payload across runtimes."""
    global _PROVIDERS_CACHE_EPOCH
    with _PROVIDERS_CACHE_LOCK:
        _PROVIDERS_CACHE_EPOCH += 1
        _PROVIDERS_CACHE.clear()


def _file_stamp(path: Path) -> Optional[Tuple[int, int]]:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _providers_cache_key(runtime: AppRuntime, settings: Mapping[str, Any]) -> Tuple[Any, ...]:
    from abogen.domain.path_utils import resolve_settings_dir

    settings_dir = resolve_settings_dir()
    api_store_path = settings_dir / "api_providers.json"
    clones_path = settings_dir / "cloned_voices"
    designs_path = settings_dir / "designed_voices.json"
    catalog_rev = int(getattr(runtime.engine_service, "catalog_revision", 0) or 0)
    settings_fp = (
        str(settings.get("tts_provider") or ""),
        str(settings.get("tts_model") or ""),
        str(settings.get("voice") or ""),
        tuple(settings.get("favorite_voices") or ()),
        tuple(settings.get("disabled_voices") or ()),
        tuple(settings.get("accepted_engine_licenses") or ()),
        json.dumps(settings.get("engine_models") or {}, sort_keys=True),
        json.dumps(settings.get("engine_variant_preferences") or {}, sort_keys=True),
    )
    return (
        _PROVIDERS_CACHE_EPOCH,
        _is_local_machine(runtime),
        catalog_rev,
        settings_fp,
        _file_stamp(api_store_path),
        _file_stamp(clones_path),
        _file_stamp(designs_path),
    )


def build_providers_payload(runtime: AppRuntime, *, refresh: bool = False) -> Dict[str, Any]:
    """Assemble full metadata, parameters, models, and voices for all discovered TTS providers."""
    settings = runtime.settings_service.get_all()
    runtime_key = id(runtime)
    cache_key = _providers_cache_key(runtime, settings)
    now = time.monotonic()
    if not refresh:
        with _PROVIDERS_CACHE_LOCK:
            cached = _PROVIDERS_CACHE.get(runtime_key)
            if (
                cached is not None
                and cached[0] == cache_key
                and (now - cached[1]) < _PROVIDERS_CACHE_TTL_SECONDS
            ):
                return copy.deepcopy(cached[2])
    with _PROVIDERS_BUILD_LOCK:
        now = time.monotonic()
        if not refresh:
            with _PROVIDERS_CACHE_LOCK:
                cached = _PROVIDERS_CACHE.get(runtime_key)
                if (
                    cached is not None
                    and cached[0] == cache_key
                    and (now - cached[1]) < _PROVIDERS_CACHE_TTL_SECONDS
                ):
                    return copy.deepcopy(cached[2])
        payload = _build_providers_payload_uncached(runtime, settings)
        with _PROVIDERS_CACHE_LOCK:
            if len(_PROVIDERS_CACHE) > 8:
                _PROVIDERS_CACHE.clear()
            _PROVIDERS_CACHE[runtime_key] = (cache_key, time.monotonic(), copy.deepcopy(payload))
        return payload


def _build_providers_payload_uncached(
    runtime: AppRuntime,
    settings: Mapping[str, Any],
) -> Dict[str, Any]:
    manager = get_plugin_manager()
    local_machine = _is_local_machine(runtime)
    try:
        engine_catalog = {
            entry["id"]: entry for entry in runtime.engine_service.catalog()["engines"]
        }
        variant_catalog = {
            variant["id"]: variant
            for engine in engine_catalog.values()
            for variant in engine.get("variants", [])
        }
    except Exception:
        engine_catalog = {}
        variant_catalog = {}
    default_provider = str(settings.get("tts_provider") or "kokoro")
    default_model = str(settings.get("tts_model") or "")
    try:
        kokoro_catalog = build_voice_catalog()
    except Exception:
        kokoro_catalog = []

    api_store = ApiProviderStore()
    api_configs_by_id = {cfg.id: cfg for cfg in api_store.list_providers()}

    providers: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    from abogen.domain.voice_direction import (
        engine_supports_voice_direction,
        normalize_voice_directions,
    )

    saved_directions = normalize_voice_directions(settings.get("voice_directions"))
    try:
        cloned_records = list_cloned_voices()
    except Exception:
        cloned_records = []
    designed_load_failed = False
    try:
        designed_records = list_designed_voices()
    except Exception:
        designed_records = []
        designed_load_failed = True
    designed_by_id = None if designed_load_failed else {rec.id: rec for rec in designed_records}
    for manifest in manager.list_plugins():
        seen_ids.add(manifest.id)
        voices = _serialize_provider_voices(
            manifest.id,
            manifest,
            kokoro_catalog,
            cloned_records=cloned_records,
            designed_records=designed_records if not designed_load_failed else None,
        )
        params = [asdict(p) for p in manifest.engine.parameters]
        requires = asdict(manifest.requires) if manifest.requires is not None else {}
        source = manager.get_plugin_source(manifest.id)
        if source != "api" and manifest.id in engine_catalog:
            # Local voices point at the exact weights that can speak them, so
            # the UI never maps a preset speaker onto a cloning checkpoint.
            _annotate_local_voices(
                manifest.id, voices, designed_by_id=designed_by_id
            )
        if source != "api":
            provider_directions = saved_directions.get(manifest.id, {})
            for voice in voices:
                voice_id = str(voice.get("id") or "")
                if (
                    voice_id
                    and not voice_id.startswith(("clone:", "design:"))
                    and not voice.get("instruct")
                ):
                    saved = provider_directions.get(voice_id, "")
                    if saved:
                        voice["instruct"] = saved
        plugin_info = manager.get_plugin(manifest.id) or {}
        avail_fn = getattr(plugin_info.get("module"), "is_available", None)
        is_avail = bool(avail_fn()) if callable(avail_fn) else True
        api_cfg = api_configs_by_id.get(manifest.id) if source == "api" else None

        if api_cfg is not None:
            resolved = api_cfg.resolved_models()
            # Clean up catalogues saved before speech-model filtering
            # existed: known presets only ever offer their TTS models.
            preset_entry = API_PROVIDER_PRESETS.get(api_cfg.preset.strip()) or {}
            preset_model_ids = {
                str(m.get("id") or "").strip()
                for m in (preset_entry.get("models") or [])
                if isinstance(m, dict) and str(m.get("id") or "").strip()
            }
            if preset_model_ids:
                filtered = [m for m in resolved if m.id in preset_model_ids]
                if filtered:
                    resolved = filtered
            models = [
                {
                    "id": m.id,
                    "name": m.name or m.id,
                    "description": m.description,
                    "free": False,
                }
                for m in resolved
            ]
            provider_default_model = (
                api_cfg.default_model
                if api_cfg.default_model and any(m["id"] == api_cfg.default_model for m in models)
                else (models[0]["id"] if models else "")
            )
            provider_default_voice = api_cfg.default_voice or (voices[0]["id"] if voices else "")
        else:
            engine_entry = engine_catalog.get(manifest.id)
            catalog_for_engine = (
                list(engine_entry.get("variants") or []) if engine_entry else []
            )
            if catalog_for_engine:
                models = [
                    {
                        "id": spec["id"],
                        "name": spec["name"],
                        "description": spec.get("quality_notes") or spec.get("description") or "",
                        "free": True,
                        "installed": bool(spec.get("installed")),
                        "ready": bool(spec.get("ready")),
                        "capabilities": list(spec.get("capabilities") or []),
                    }
                    for spec in catalog_for_engine
                ]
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
            saved_engine_models = (
                settings.get("engine_models")
                if isinstance(settings.get("engine_models"), dict)
                else {}
            )
            chosen_id = str(saved_engine_models.get(manifest.id) or "").strip()
            if chosen_id and any(m["id"] == chosen_id for m in models):
                provider_default_model = chosen_id
            else:
                provider_default_model = models[0]["id"] if models else manifest.id
            provider_default_voice = voices[0]["id"] if voices else ""

        # Optional engines live in their own isolated runtime, so the host
        # process cannot import them and ``is_available()`` always reports
        # False. The engine catalogue is the source of truth there: installed
        # weights or an installed runtime mean the provider really works.
        catalog_entry = engine_catalog.get(manifest.id) if source != "api" else None
        catalog_available = False
        if catalog_entry is not None:
            runtime_info = catalog_entry.get("runtime") or {}
            try:
                ready_count = int(catalog_entry.get("ready_count") or 0)
            except (TypeError, ValueError):
                ready_count = 0
            catalog_available = bool(ready_count > 0 or runtime_info.get("installed"))
        available = bool(is_avail or catalog_available)
        if catalog_entry is not None:
            enabled = bool(catalog_entry.get("enabled", True)) and available
        else:
            enabled = available

        model_schema: Optional[Dict[str, Any]] = None
        if source != "api":
            try:
                from abogen.application.engines.model_schema_service import (
                    get_model_schema_service,
                )

                model_schema = get_model_schema_service().schema_for(
                    manifest.id, provider_default_model
                )
            except Exception:
                model_schema = None
        schema_caps: Dict[str, Any] = {}
        schema_request_keys: List[str] = []
        schema_session_keys: List[str] = []
        if isinstance(model_schema, Mapping):
            from abogen.domain.model_config_schema import filter_config_options

            raw_caps = model_schema.get("capabilities")
            if isinstance(raw_caps, Mapping):
                schema_caps = dict(raw_caps)
            schema_request_keys = [
                str(option.get("key"))
                for option in filter_config_options(
                    model_schema.get("request_options") or (),
                    scope="request",
                )
                if option.get("key")
            ]
            schema_session_keys = [
                str(option.get("key"))
                for option in filter_config_options(
                    model_schema.get("session_options") or (),
                    scope="session",
                )
                if option.get("key")
            ]
        variant_direction_support = any(
            bool(variant.get("supports_clone_direction"))
            for variant in (engine_catalog.get(manifest.id, {}).get("variants") or [])
        )
        supports_voice_direction = bool(
            source != "api"
            and (
                schema_caps.get("supports_voice_direction")
                or engine_supports_voice_direction(
                    manifest.id, variant_supports=variant_direction_support
                )
            )
        )
        entry: Dict[str, Any] = {
            "id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "description": manifest.description,
            "author": manifest.author,
            "source": source,
            "kind": "openai-compatible" if source == "api" else "local",
            "capabilities": list(manifest.capabilities),
            "requires": requires,
            "parameters": params,
            "models": models,
            "default_model": provider_default_model,
            "voices": voices,
            "default_voice": provider_default_voice,
            "supported_languages": _provider_supported_languages(manifest.id, kokoro_catalog),
            "available": available,
            "enabled": enabled,
            "supports_voice_direction": supports_voice_direction,
        }
        if schema_caps:
            entry.update(
                {
                    "supports_cloning": bool(schema_caps.get("supports_voice_cloning")),
                    "supports_voice_design": bool(schema_caps.get("supports_voice_design")),
                    "supports_voice_mixer": bool(
                        schema_caps.get("supports_voice_mixer")
                        or schema_caps.get("supports_voice_blend")
                    ),
                    "supports_streaming": bool(schema_caps.get("supports_streaming")),
                    "supports_builtin_voices": bool(
                        schema_caps.get("supports_builtin_voices")
                    ),
                    "requires_ref_transcript": bool(
                        schema_caps.get("requires_reference_text")
                    ),
                    "default_language": str(
                        model_schema.get("default_language") or ""
                    )
                    if isinstance(model_schema, Mapping)
                    else "",
                    "direction_key": str(
                        model_schema.get("direction_key") or ""
                    )
                    if isinstance(model_schema, Mapping)
                    else "",
                    "reference_text_key": str(
                        model_schema.get("reference_text_key") or ""
                    )
                    if isinstance(model_schema, Mapping)
                    else "",
                    "model_schema_summary": {
                        "model_id": str(model_schema.get("model_id") or ""),
                        "family": str(model_schema.get("family") or ""),
                        "tasks": list(model_schema.get("tasks") or []),
                        "modes": list(model_schema.get("modes") or []),
                        "languages": list(model_schema.get("languages") or []),
                        "default_language": str(model_schema.get("default_language") or ""),
                        "default_voice": str(model_schema.get("default_voice") or ""),
                        "direction_key": str(model_schema.get("direction_key") or ""),
                        "reference_text_key": str(model_schema.get("reference_text_key") or ""),
                        "capabilities": dict(schema_caps),
                        "request_option_keys": schema_request_keys,
                        "session_option_keys": schema_session_keys,
                        "recommended_package": str(
                            model_schema.get("recommended_package") or ""
                        ),
                    },
                }
            )
        if local_machine:
            entry["path"] = manager.get_plugin_path(manifest.id)
        engine_entry = catalog_entry
        if engine_entry is not None:
            if isinstance(engine_entry.get("license_info"), dict):
                entry["license_info"] = dict(engine_entry["license_info"])
            variants = list(engine_entry.get("variants") or [])
            active_id = str(engine_entry.get("active_variant") or "")
            active_variant = next(
                (item for item in variants if item.get("id") == active_id),
                None,
            )
            engine_capabilities = list(engine_entry.get("capabilities") or [])
            entry["variants"] = [
                {
                    "id": item["id"],
                    "name": item["name"],
                    "capabilities": list(item.get("capabilities") or []),
                    "installed": bool(item.get("installed")),
                    "ready": bool(item.get("ready")),
                    "state": item.get("state"),
                    "size_label": item.get("size_label") or "",
                    "description": item.get("description") or "",
                    "is_default": bool(item.get("is_default")),
                    "is_recommended": bool(
                        item.get("is_recommended", item.get("is_default", False))
                    ),
                    "repo_id": item.get("repo_id") or "",
                    "filename": item.get("filename") or "",
                    "quant": item.get("quant") or "",
                    "quant_label": item.get("quant_label") or "",
                    "size_bytes": int(item.get("size_bytes") or 0),
                    "license_name": item.get("license_name") or "",
                    "license_url": item.get("license_url") or "",
                    "license_commercial": bool(item.get("license_commercial", False)),
                    "vram_gb_estimate": float(item.get("vram_gb_estimate") or 0.0),
                    "supports_voice_mixer": bool(item.get("supports_voice_mixer")),
                    "supports_streaming": bool(item.get("supports_streaming")),
                    "clone_requires_transcript": bool(
                        item.get("clone_requires_transcript")
                    ),
                    "clone_recommended_seconds": item.get("clone_recommended_seconds"),
                    "watermark_note": item.get("watermark_note") or "",
                    "supports_clone_direction": bool(
                        item.get("supports_clone_direction")
                    ),
                    "compatible": bool(item.get("compatible", True)),
                    "incompatible_reason": item.get("incompatible_reason") or "",
                    "runtime_family_blocked": bool(
                        item.get("runtime_family_blocked")
                    ),
                }
                for item in variants
            ]
            entry["all_capabilities"] = engine_capabilities
            entry["active_variant"] = active_id
            entry["active_capabilities"] = list(
                (active_variant or {}).get("capabilities") or []
            )
            # Only ``ready`` weights can run, so the union of their
            # capabilities describes what the Voices UI can actually offer.
            # This matters when several variants are installed across
            # different capabilities (CustomVoice presets plus Base cloning).
            installed_capabilities: List[str] = []
            for item in variants:
                if not item.get("ready"):
                    continue
                for capability in item.get("capabilities") or ():
                    if capability not in installed_capabilities:
                        installed_capabilities.append(capability)
            entry["installed_capabilities"] = installed_capabilities
            # Capability is a property of the selected weights, not the engine
            # family. A preset-only Qwen3 checkpoint must not offer design, but
            # a really installed sibling variant keeps its capability listed.
            active_capabilities = list(
                (active_variant or {}).get("capabilities") or []
            )
            if active_capabilities:
                merged_capabilities = list(active_capabilities)
                for capability in installed_capabilities:
                    if capability not in merged_capabilities:
                        merged_capabilities.append(capability)
                entry["capabilities"] = merged_capabilities
            elif installed_capabilities:
                entry["capabilities"] = list(installed_capabilities)
            runtime_payload = engine_entry.get("runtime")
            if not local_machine and isinstance(runtime_payload, dict):
                # Remote mode must not disclose host filesystem layout.
                runtime_payload = dict(runtime_payload)
                for path_key in ("log_path", "binary_path", "source_dir", "python_path"):
                    if runtime_payload.get(path_key):
                        runtime_payload[path_key] = ""
            entry["runtime"] = runtime_payload
            entry["runtime_required"] = bool(engine_entry.get("runtime_required"))
            entry["compatibility"] = engine_entry.get("compatibility")
            if not entry.get("available") and engine_entry.get("unavailable_reason"):
                entry["unavailable_reason"] = engine_entry["unavailable_reason"]
        if api_cfg is not None:
            # Each voice carries the models that can speak it, so the
            # Voices catalog can list voice+model combinations directly
            # instead of making users pick a model first.
            for voice in voices:
                voice["models"] = voice_models_for(api_cfg, str(voice.get("id") or ""))
            # Supported languages follow the voices actually offered,
            # including concrete languages for multilingual voices, so
            # every language selector sees the provider's real options.
            supported_languages = _api_supported_languages(voices)
            if supported_languages:
                entry["supported_languages"] = supported_languages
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
                    "adapter": pub.get("adapter", ""),
                    "max_chars": pub.get("max_chars", 0),
                }
            )
        providers.append(entry)

    # Include disabled API providers in the management list as well
    for pid, api_cfg in api_configs_by_id.items():
        if pid in seen_ids:
            continue
        pub = api_cfg.to_public_dict()
        disabled_voices = _serialize_disabled_api_voices(api_cfg, pub["voices"])
        disabled_entry: Dict[str, Any] = {
            "id": api_cfg.id,
            "name": api_cfg.name,
            "version": "1.0.0",
            "description": api_cfg.description or f"OpenAI-compatible API ({api_cfg.base_url})",
            "author": "API Provider",
            "source": "api",
            "kind": "openai-compatible",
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
            "voices": disabled_voices,
            "supported_languages": _api_supported_languages(disabled_voices),
            "default_voice": pub["default_voice"],
            "base_url": pub["base_url"],
            "has_api_key": pub["has_api_key"],
            "api_key_masked": pub["api_key_masked"],
            "headers": pub["headers"],
            "timeout": pub["timeout"],
            "enabled": pub["enabled"],
            "preset": pub["preset"],
            "adapter": pub.get("adapter", ""),
            "max_chars": pub.get("max_chars", 0),
        }
        if local_machine:
            disabled_entry["path"] = str(api_store.path)
        providers.append(disabled_entry)

    if not any(p["id"] == default_provider for p in providers) and providers:
        default_provider = providers[0]["id"]

    active_meta = next((p for p in providers if p["id"] == default_provider), None)
    if not default_model and active_meta:
        default_model = str(active_meta.get("default_model") or "")

    favorite_voices = [str(v) for v in (settings.get("favorite_voices") or []) if v]
    disabled_voices = [str(v) for v in (settings.get("disabled_voices") or []) if v]

    load_errors = manager.list_load_errors()
    if not local_machine:
        # Remote mode must not disclose host filesystem layout.
        sanitized_errors: List[Any] = []
        for entry in load_errors:
            if not isinstance(entry, Mapping):
                continue
            original_dir = str(entry.get("dir") or "")
            error_text = str(entry.get("error") or "")
            if original_dir:
                error_text = error_text.replace(original_dir, "<plugin>")
            sanitized_errors.append({**entry, "dir": "", "error": error_text})
        load_errors = sanitized_errors
    payload: Dict[str, Any] = {
        "tts_provider": default_provider,
        "tts_model": default_model,
        "voice": str(settings.get("voice") or ""),
        "favorite_voices": favorite_voices,
        "disabled_voices": disabled_voices,
        "load_errors": load_errors,
        "presets": list(API_PROVIDER_PRESETS.values()),
        "providers": providers,
    }
    if local_machine:
        payload.update(
            {
                "plugin_dirs": [str(p) for p, _ in get_plugin_search_dirs()],
                "user_plugins_dir": str(get_user_plugins_dir()),
                "api_providers_file": str(api_store.path),
            }
        )
    return payload


@router.get("")
def list_providers(request: Request) -> Dict[str, Any]:
    return build_providers_payload(get_runtime(request))


@router.post("/reload")
def reload_providers(request: Request) -> Dict[str, Any]:
    runtime = get_runtime(request)
    get_plugin_manager().reload()
    runtime.engine_service.invalidate_catalog()
    invalidate_providers_cache()
    return build_providers_payload(runtime, refresh=True)


@router.post("/default")
def set_default_provider(payload: SetDefaultProviderRequest, request: Request) -> Dict[str, Any]:
    runtime = get_runtime(request)
    manager = get_plugin_manager()
    provider_id = payload.provider_id.strip()
    if not manager.has_plugin(provider_id):
        raise HTTPException(status_code=404, detail=f"Unknown TTS provider: {provider_id}")

    patch: Dict[str, Any] = {"tts_provider": provider_id}
    if payload.default_voice and payload.default_voice.strip():
        patch["voice"] = payload.default_voice.strip()
    if payload.default_model is not None:
        patch["tts_model"] = payload.default_model.strip()
    try:
        from abogen.domain.engine_manifest import get_engine

        if get_engine(provider_id) is not None:
            kokoro_catalog = build_voice_catalog() if provider_id == "kokoro" else []
            supported = _provider_supported_languages(provider_id, kokoro_catalog)
            current_language = runtime.settings_service.get_all().get("language") or "en-US"
            resolved = resolve_supported_language(
                current_language,
                [item["code"] for item in supported if item.get("code")],
            )
            if resolved:
                patch["language"] = resolved
    except Exception:
        pass
    runtime.settings_service.update(patch)
    if runtime.ephemeral_reader is not None:
        try:
            runtime.ephemeral_reader.sync_narrator_settings(patch)
        except Exception:
            pass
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
                "adapter": payload.adapter,
                "max_chars": payload.max_chars,
            },
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not cfg.base_url:
        raise HTTPException(status_code=400, detail="Base URL is required")

    store = ApiProviderStore()
    try:
        store.upsert_provider(cfg, preserve_existing_key=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    get_plugin_manager().reload()
    invalidate_providers_cache()
    return build_providers_payload(get_runtime(request), refresh=True)


@router.delete("/api/{provider_id}")
def delete_api_provider(provider_id: str, request: Request) -> Dict[str, Any]:
    store = ApiProviderStore()
    if not store.delete_provider(provider_id):
        raise HTTPException(status_code=404, detail=f"API provider '{provider_id}' not found")
    get_plugin_manager().reload()
    invalidate_providers_cache()
    return build_providers_payload(get_runtime(request), refresh=True)


@router.post("/api/test")
def test_api_provider_endpoint(payload: ApiProviderTestRequest) -> Dict[str, Any]:
    explicit_refs = provider_secret_env_references(payload.api_key, payload.headers)
    if explicit_refs:
        raise HTTPException(
            status_code=400,
            detail=(
                "Environment variable references are not allowed for provider "
                "secrets submitted through the API."
            ),
        )
    api_key = payload.api_key
    provider_name = ""
    adapter_id = payload.adapter
    preset_id = payload.preset
    default_voice = ""
    saved_env_reference = False
    if payload.provider_id:
        saved = ApiProviderStore().get_provider(payload.provider_id)
        if saved is not None:
            provider_name = saved.name
            default_voice = saved.default_voice
            if not adapter_id:
                adapter_id = saved.adapter_id()
            if not preset_id:
                preset_id = saved.preset
            if not api_key.strip() and payload.use_saved_key:
                # A saved key is only ever sent to the origin it was
                # saved for; testing a different server requires the
                # key to be entered explicitly for that request.
                from abogen.domain.url_guard import same_origin

                if not saved.base_url or not same_origin(payload.base_url, saved.base_url):
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            "Saved API key can only be used with the provider's "
                            "configured base URL. Enter the key explicitly to "
                            "test a different server."
                        ),
                    )
                api_key = saved.api_key
                saved_env_reference = is_env_reference(api_key)
    if not provider_name and preset_id in API_PROVIDER_PRESETS:
        provider_name = str(API_PROVIDER_PRESETS[preset_id].get("name") or "")
    return test_api_provider(
        payload.base_url,
        api_key,
        headers=payload.headers,
        timeout=payload.timeout,
        adapter_id=adapter_id,
        preset=preset_id,
        provider_name=provider_name,
        default_voice=default_voice,
        allow_env_references=saved_env_reference,
    )


@router.get("/api/config")
def export_api_providers_config(request: Request) -> Dict[str, Any]:
    runtime = get_runtime(request)
    store = ApiProviderStore()
    payload: Dict[str, Any] = {
        "config": store.export_providers_json(include_masked_only=True),
    }
    if _is_local_machine(runtime):
        payload["path"] = str(store.path)
    return payload


@router.post("/api/config")
def import_api_providers_config(payload: ApiProviderImportRequest, request: Request) -> Dict[str, Any]:
    store = ApiProviderStore()
    try:
        store.import_providers_json(payload.config, replace=payload.replace)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    get_plugin_manager().reload()
    invalidate_providers_cache()
    return build_providers_payload(get_runtime(request), refresh=True)


_INIT_TEMPLATE = '''"""Custom Abogen TTS plugin."""

from __future__ import annotations

from pathlib import Path

from abogen.tts_plugin.engine import Engine
from abogen.tts_plugin.host_context import HostContext
from abogen.tts_plugin.manifest import (
    AudioFormatManifest,
    EngineManifest,
    ModelManifest,
    PluginManifest,
    RequirementManifest,
    VoiceManifest,
    VoiceSourceManifest,
)
from abogen.tts_plugin.types import EngineConfig

from .engine import CustomEngine

PLUGIN_MANIFEST = PluginManifest(
    id={plugin_id!r},
    name={name!r},
    version="0.1.0",
    api_version="1.0",
    description={description!r},
    author={author!r},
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
        # No speed parameter: speech speed is the one global setting.
        # The host passes it via request.parameters["speed"]; clamp it
        # to the range your engine actually supports.
        parameters=(),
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

_ENGINE_TEMPLATE = '''"""Starter Engine/EngineSession implementation."""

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
    """Stateful synthesis session."""

    def synthesize(self, request: SynthesisRequest) -> SynthesizedAudio:
        # The global speech speed arrives as request.parameters["speed"];
        # clamp it to your engine's supported range before applying it.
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
    runtime = get_runtime(request)
    if not _is_local_machine(runtime):
        raise HTTPException(
            status_code=403,
            detail="Plugin scaffolding is only available in local mode.",
        )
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
        raise HTTPException(status_code=409, detail="A plugin directory with that ID already exists.")

    # Values are embedded into generated Python source exclusively via
    # ``repr()`` (the ``!r`` format conversions in the templates), never by
    # manual quote escaping: escaping only ``"`` lets a backslash in the
    # input terminate the string literal and inject arbitrary code that
    # ``manager.reload()`` would then execute at plugin import time.
    # Control characters are rejected outright as defense in depth.
    for field_name, value in (
        ("name", payload.name),
        ("description", payload.description),
        ("author", payload.author),
    ):
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise HTTPException(
                status_code=400, detail=f"Plugin {field_name} must not contain control characters."
            )

    target_dir.mkdir(parents=True, exist_ok=True)
    safe_name = payload.name.strip() or plugin_id
    safe_desc = payload.description.strip() or "Custom TTS plugin"
    safe_author = payload.author.strip() or "User"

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
        _ENGINE_TEMPLATE.format(),
        encoding="utf-8",
    )

    manager.reload()
    invalidate_providers_cache()
    data = build_providers_payload(runtime, refresh=True)
    if _is_local_machine(runtime):
        data["created_dir"] = str(target_dir)
    return data
