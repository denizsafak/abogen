"""Dynamic registry of local audio.cpp engines.

Replaces the per-engine ``plugins/*`` packages that used to declare static
manifests, voice lists and parameter schemas. The registry reads engine
identity from the curated Abogen GGUF/engine catalog (downloads, licensing and
per-variant capabilities) and projects dynamic metadata from audio.cpp model
specs: display names, descriptions, built-in voice IDs, request options,
languages and tasks. Only the audio.cpp spec snapshot is needed at package
build time; runtime/server specs can be merged on demand.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from abogen.application.engines.audiocpp_specs import (
    AudioCppSpecProvider,
    get_audiocpp_spec_provider,
)
from abogen.domain import gguf_registry
from abogen.domain.audiocpp_specs import AudioCppModelSpec
from abogen.domain.engine_manifest import (
    CAPABILITY_PRESET_VOICES,
    CAPABILITY_VOICE_BLEND,
    CAPABILITY_VOICE_CLONING,
    CAPABILITY_VOICE_DESIGN,
    ENGINE_MANIFESTS,
    EngineManifest,
    VariantManifest,
    default_variant,
    get_engine,
)
from abogen.domain.kokoro_voices import voice_tags as kokoro_voice_tags
from abogen.domain.model_paths import format_size_bytes
from abogen.tts_plugin.manifest import (
    AudioFormatManifest,
    EngineManifest as PluginEngineManifest,
    EnumOption,
    ModelManifest,
    ParameterManifest,
    PluginManifest,
    RequirementManifest,
    VoiceManifest,
    VoiceSourceManifest,
)

from abogen.domain.model_config_schema import ABOGEN_HOST_MANAGED_OPTIONS

#: Voice-direction options are hidden from the generic model configuration
#: modal, but still projected as provider parameters by the registry.
_VOICE_DIRECTION_OPTIONS = frozenset(
    {"instruct", "instruction", "emotion", "emotion_text", "emo_text"}
)

#: Request options owned by Abogen's global settings, host controls or voice
#: pickers. Derived from the canonical schema set so provider metadata and the
#: configuration modal never drift apart.
_HOST_MANAGED_OPTIONS = (
    ABOGEN_HOST_MANAGED_OPTIONS - _VOICE_DIRECTION_OPTIONS
) | frozenset(
    {
        "seed",
        "text_chunk_size",
        "text_chunk_mode",
        "text_chunk_tokens",
        "phonemes",
        "phoneme_rules",
        "return_timestamps",
        "reference_duration_seconds",
        "reference_duration_sec",
        "source_audio",
        "target_voice",
        "source_text",
        "target_text",
        "duration_sec",
        "duration_seconds",
        "multi_reference_cond",
        "truncate_clone_audio",
    }
)
_IGNORED_OPTION_PREFIXES = ("stream_",)
_IGNORED_OPTION_TYPES = frozenset({"path", "audio_path", "string_list", "file", "dir"})
_PARAMETER_TYPE_MAP = {
    "int": "int",
    "integer": "int",
    "float": "float",
    "number": "float",
    "bool": "boolean",
    "boolean": "boolean",
    "enum": "enum",
    "string": "string",
    "str": "string",
    "text": "string",
}

#: Abogen-facing aliases where an existing UI/settings contract uses a
#: different parameter id than audio.cpp's request option name.
_PARAMETER_ALIASES: Dict[str, Dict[str, str]] = {
    "index_tts": {
        "emotion_text": "emo_text",
        "emotion_alpha": "emotion_strength",
    },
    "supertonic": {
        "num_inference_steps": "total_steps",
    },
    "omnivoice": {
        "num_inference_steps": "num_step",
        "shift": "t_shift",
    },
    "voxcpm": {
        "num_inference_steps": "inference_timesteps",
        "guidance_scale": "cfg_value",
    },
    "chatterbox": {
        "guidance_scale": "cfg_weight",
    },
}

#: Abogen product parameters that are not a scalar audio.cpp request option.
_CURATED_EXTRA_PARAMETERS: Dict[str, Tuple[ParameterManifest, ...]] = {
    "voxcpm": (
        ParameterManifest(
            id="instruct",
            name="Voice Direction",
            description=(
                "Optional delivery or style direction combined with the "
                "cloned reference voice."
            ),
            type="string",
            default="",
        ),
    ),
}

#: Small curated display-name overrides for generic/placeholder voices where
#: audio.cpp only exposes an id.
_VOICE_NAME_OVERRIDES: Dict[Tuple[str, str], str] = {
    ("audio8_tts", "default"): "Default",
    ("chatterbox", "default"): "Default Narrator",
    ("cosyvoice", "default"): "Reference Voice Required",
    ("dots_tts", "default"): "Reference Voice Required",
    ("index_tts", "default"): "Reference Voice Required",
    ("moss_tts_nano", "default"): "MOSS Nano Default",
    ("omnivoice", "default"): "Default",
}


def _ordered_families(engine: EngineManifest) -> Tuple[str, ...]:
    ordered: List[str] = []
    default = default_variant(engine.id)
    if default is not None and default.family:
        ordered.append(default.family)
    for variant in engine.variants:
        family = str(variant.family or "").strip()
        if family and family not in ordered:
            ordered.append(family)
    return tuple(ordered)


def _engine_capabilities(
    engine: EngineManifest,
    specs: Sequence[AudioCppModelSpec],
    voices: Sequence[VoiceManifest],
) -> Tuple[str, ...]:
    variant_caps = {
        capability
        for variant in engine.variants
        for capability in (variant.capabilities or ())
    }
    spec_caps = {
        value
        for spec in specs
        for values in spec.capabilities.values()
        for value in values
    }
    capabilities: List[str] = []
    if (
        voices
        or CAPABILITY_PRESET_VOICES in variant_caps
        or any(
            value in spec_caps
            for value in ("built_in_voices", "builtin_voices")
        )
    ):
        capabilities.append("voice_list")
    if CAPABILITY_VOICE_CLONING in variant_caps:
        capabilities.append("voice_cloning")
    if CAPABILITY_VOICE_DESIGN in variant_caps:
        capabilities.append("voice_design")
    if CAPABILITY_VOICE_BLEND in variant_caps:
        capabilities.append("voice_blend")
    return tuple(capabilities)


def _voice_display_name(engine_id: str, voice_id: str) -> str:
    override = _VOICE_NAME_OVERRIDES.get((engine_id, voice_id))
    if override:
        return override
    if engine_id == "kokoro":
        _lang_prefix, _, rest = voice_id.partition("_")
        return rest.replace("_", " ").title() if rest else voice_id
    if engine_id == "supertonic" and len(voice_id) >= 2 and voice_id[0] in {"M", "F"}:
        label = "Male" if voice_id[0] == "M" else "Female"
        suffix = voice_id[1:].strip()
        return f"{label} {suffix}".strip()
    if any(ch.isupper() for ch in voice_id):
        return voice_id
    return voice_id.replace("_", " ").title()


def _voice_tags(engine_id: str, voice_id: str) -> Tuple[str, ...]:
    if engine_id == "kokoro":
        return kokoro_voice_tags(voice_id)
    if engine_id == "supertonic" and len(voice_id) >= 1 and voice_id[0] in {"M", "F"}:
        gender = "male" if voice_id[0] == "M" else "female"
        return (gender, "multilingual")
    return ()


def _merge_voice_ids(known: Iterable[str], spec_ids: Iterable[str]) -> Tuple[str, ...]:
    merged: List[str] = []
    seen: Dict[str, str] = {}
    for raw in known:
        text = str(raw or "").strip()
        key = text.casefold()
        if text and key not in seen:
            seen[key] = text
            merged.append(text)
    for raw in spec_ids:
        text = str(raw or "").strip()
        key = text.casefold()
        if text and key not in seen:
            seen[key] = text
            merged.append(text)
    return tuple(merged)


def _build_voice_manifests(
    engine_id: str, voice_ids: Sequence[str]
) -> Tuple[VoiceManifest, ...]:
    return tuple(
        VoiceManifest(
            id=voice_id,
            name=_voice_display_name(engine_id, voice_id),
            tags=_voice_tags(engine_id, voice_id),
        )
        for voice_id in voice_ids
    )


def _parameter_default(option: Mapping[str, Any], param_type: str) -> Any:
    raw = option.get("default")
    if param_type == "string":
        return "" if raw is None else str(raw)
    if param_type == "boolean":
        return bool(raw) if raw is not None else False
    if param_type == "enum":
        values = [str(item) for item in (option.get("values") or ()) if str(item)]
        if raw is not None:
            return str(raw)
        return values[0] if values else ""
    # int / float
    if raw is not None:
        try:
            return int(raw) if param_type == "int" else float(raw)
        except (TypeError, ValueError):
            pass
    lower = option.get("min")
    if lower is not None:
        try:
            return int(lower) if param_type == "int" else float(lower)
        except (TypeError, ValueError):
            pass
    return 0 if param_type == "int" else 0.0


def _parameter_from_option(
    option: Mapping[str, Any], engine_id: str
) -> Optional[ParameterManifest]:
    raw_name = str(option.get("name") or "").strip()
    if not raw_name or raw_name in _HOST_MANAGED_OPTIONS:
        return None
    if raw_name.lower().startswith(_IGNORED_OPTION_PREFIXES):
        return None
    raw_type = str(option.get("type") or "").strip().lower()
    values = option.get("values")
    if raw_type in _IGNORED_OPTION_TYPES:
        return None
    if raw_type in {"enum"} or (raw_type not in _PARAMETER_TYPE_MAP and isinstance(values, list)):
        param_type = "enum"
    else:
        param_type = _PARAMETER_TYPE_MAP.get(raw_type, "")
    if not param_type:
        return None
    aliases = _PARAMETER_ALIASES.get(engine_id, {})
    param_id = aliases.get(raw_name, raw_name)
    option_enum = tuple(
        EnumOption(value=str(value), label=str(value))
        for value in (values or ())
        if str(value)
    )
    if param_type == "enum" and not option_enum:
        param_type = "string"
    min_value = option.get("min")
    max_value = option.get("max")
    default_value = _parameter_default(option, param_type)
    description = str(option.get("description") or "").strip()
    return ParameterManifest(
        id=param_id,
        name=param_id.replace("_", " ").title(),
        description=description,
        type=param_type,
        default=default_value,
        min=float(min_value) if isinstance(min_value, (int, float)) and not isinstance(min_value, bool) else None,
        max=float(max_value) if isinstance(max_value, (int, float)) and not isinstance(max_value, bool) else None,
        options=option_enum,
    )


class BuiltinEngineModule:
    """Small module-like object for dynamic built-in engine availability."""

    def __init__(self, engine_id: str) -> None:
        self.engine_id = engine_id

    def is_available(self) -> bool:
        try:
            from abogen.application.engines.audiocpp_manager import (
                get_audiocpp_manager,
            )

            return bool(get_audiocpp_manager().status(self.engine_id).installed)
        except Exception:
            return False


class AudioCppEngineRegistry:
    """Build dynamic manifests and engine factories for built-in local engines."""

    def __init__(
        self,
        spec_provider: Optional[AudioCppSpecProvider] = None,
        engine_manifests: Optional[Sequence[EngineManifest]] = None,
    ) -> None:
        self._provider = spec_provider or get_audiocpp_spec_provider()
        self._engine_manifests = tuple(engine_manifests or ENGINE_MANIFESTS)
        self._lock = threading.RLock()
        self._manifests: Dict[str, PluginManifest] = {}
        self._factories: Dict[str, Callable[..., Any]] = {}

    def reload(self) -> None:
        with self._lock:
            self._manifests.clear()
            self._factories.clear()
            try:
                self._provider.reload()
            except Exception:
                pass

    def invalidate(self) -> None:
        with self._lock:
            self._manifests.clear()
            self._factories.clear()

    def refresh_from_server(self, client: Any) -> int:
        updated = self._provider.refresh_from_server(client)
        if updated:
            self.invalidate()
        return updated

    def engine_ids(self) -> Tuple[str, ...]:
        return tuple(engine.id for engine in self._engine_manifests)

    def _engine(self, engine_id: str) -> Optional[EngineManifest]:
        return get_engine(engine_id)

    @staticmethod
    def _runtime_supports_engine(engine: EngineManifest) -> bool:
        families = {
            str(variant.family or "").strip().lower()
            for variant in engine.variants
            if str(variant.family or "").strip()
        }
        if not families:
            return True
        try:
            from abogen.application.engines.audiocpp_manager import (
                get_audiocpp_manager,
            )

            supported = get_audiocpp_manager().supported_families()
        except Exception:
            return True
        if not supported:
            return True
        return bool(families & {str(item).strip().lower() for item in supported})

    def _specs_for_engine(
        self, engine: EngineManifest
    ) -> Tuple[AudioCppModelSpec, ...]:
        specs: List[AudioCppModelSpec] = []
        for family in _ordered_families(engine):
            spec = self._provider.get_spec(family)
            if spec is not None:
                specs.append(spec)
        return tuple(specs)

    def _voice_ids_for_variant(
        self, engine: EngineManifest, variant: Optional[VariantManifest]
    ) -> Tuple[str, ...]:
        known = tuple(variant.voice_ids) if variant is not None else ()
        if variant is not None and variant.family:
            spec = self._provider.get_spec(variant.family)
        else:
            spec = None
        if spec is None:
            specs = self._specs_for_engine(engine)
            spec = specs[0] if specs else None
        raw = spec.builtin_voice_hint if spec is not None else ()
        return _merge_voice_ids(known, raw)

    def voices_for_engine(
        self, engine_id: str, *, variant_id: str = ""
    ) -> Tuple[VoiceManifest, ...]:
        engine = self._engine(engine_id)
        if engine is None or not self._runtime_supports_engine(engine):
            return ()
        variant = (
            engine.variant(variant_id)
            if variant_id
            else default_variant(engine.id)
        )
        if variant is None and engine.variants:
            variant = engine.variants[0]
        voice_ids = self._voice_ids_for_variant(engine, variant)
        return _build_voice_manifests(engine.id, voice_ids)

    def parameters_for_engine(
        self, engine_id: str
    ) -> Tuple[ParameterManifest, ...]:
        engine = self._engine(engine_id)
        if engine is None:
            return ()
        seen: set[str] = set()
        manifests: List[ParameterManifest] = []
        for spec in self._specs_for_engine(engine):
            for option in spec.request_options:
                manifest = _parameter_from_option(option, engine.id)
                if manifest is None or manifest.id in seen:
                    continue
                seen.add(manifest.id)
                manifests.append(manifest)
        for extra in _CURATED_EXTRA_PARAMETERS.get(engine.id, ()):
            if extra.id not in seen:
                seen.add(extra.id)
                manifests.append(extra)
        return tuple(manifests)

    def _build_manifest(self, engine: EngineManifest) -> PluginManifest:
        specs = self._specs_for_engine(engine)
        default_variant_manifest = default_variant(engine.id)
        primary_family = (
            default_variant_manifest.family
            if default_variant_manifest is not None
            else ""
        )
        primary_spec = next(
            (spec for spec in specs if spec.family == primary_family),
            specs[0] if specs else None,
        )
        name = (
            (primary_spec.display_name if primary_spec else "")
            or engine.name
            or engine.id
        )
        description = (
            (primary_spec.description if primary_spec else "")
            or engine.description
            or f"{name} local speech engine."
        )
        variant = default_variant_manifest
        if variant is None and engine.variants:
            variant = engine.variants[0]
        known_voice_ids = tuple(variant.voice_ids) if variant is not None else ()
        raw_voice_ids = list(primary_spec.builtin_voice_hint) if primary_spec else []
        # Some families place their built-in voices on another family entry
        # (for example multi-family engines); include any non-empty hints from
        # the other specs as dynamic supplementation.
        for spec in specs:
            if spec is primary_spec:
                continue
            for voice_id in spec.builtin_voice_hint:
                if voice_id not in raw_voice_ids:
                    raw_voice_ids.append(voice_id)
        voices = _build_voice_manifests(
            engine.id,
            _merge_voice_ids(known_voice_ids, raw_voice_ids),
        )
        capabilities = _engine_capabilities(engine, specs, voices)
        voice_sources: List[VoiceSourceManifest] = []
        has_builtin = bool(voices) or any(
            CAPABILITY_PRESET_VOICES in (variant.capabilities or ())
            for variant in engine.variants
        )
        if has_builtin:
            voice_sources.append(
                VoiceSourceManifest(
                    id="builtin",
                    name="Built-in Voices",
                    type="list",
                    config={"voices": "See listVoices()"},
                )
            )
        if "voice_cloning" in capabilities:
            needs_transcript = any(
                bool(getattr(item, "requires_ref_transcript", False))
                or bool(getattr(item, "clone_requires_transcript", False))
                for item in engine.variants
            )
            voice_sources.append(
                VoiceSourceManifest(
                    id="clone",
                    name="Cloned Voices",
                    type="clone",
                    config={
                        "requiresAudio": True,
                        "requiresTranscript": needs_transcript,
                        "maxDuration": 30,
                    },
                )
            )
        if "voice_design" in capabilities:
            voice_sources.append(
                VoiceSourceManifest(
                    id="design",
                    name="Designed Voices",
                    type="generate",
                    config={"requiresDescription": True},
                )
            )
        return PluginManifest(
            id=engine.id,
            name=name,
            version=engine.version or "1.0.0",
            api_version="1.0",
            description=description,
            author=engine.author or "audio.cpp",
            capabilities=capabilities,
            requires=RequirementManifest(internet=False),
            engine=PluginEngineManifest(
                voiceSources=tuple(voice_sources),
                parameters=self.parameters_for_engine(engine.id),
                audioFormats=(
                    AudioFormatManifest(mime="audio/wav", extension="wav"),
                ),
            ),
            voices=voices,
        )

    def _requirements(self, engine_id: str) -> Tuple[ModelManifest, ...]:
        engine = self._engine(engine_id)
        if engine is None:
            return ()
        return tuple(
            ModelManifest(
                id=variant.id,
                name=variant.name,
                size=format_size_bytes(variant.size_bytes) if variant.size_bytes else "",
            )
            for variant in engine.variants
        )

    def manifest(self, engine_id: str) -> Optional[PluginManifest]:
        engine = self._engine(engine_id)
        if engine is None or not self._runtime_supports_engine(engine):
            return None
        with self._lock:
            cached = self._manifests.get(engine.id)
            if cached is not None:
                return cached
            built = self._build_manifest(engine)
            self._manifests[engine.id] = built
            return built

    def manifests(self) -> Tuple[PluginManifest, ...]:
        result: List[PluginManifest] = []
        for engine in self._engine_manifests:
            manifest = self.manifest(engine.id)
            if manifest is not None:
                result.append(manifest)
        return tuple(result)

    def model_requirements(self, engine_id: str) -> Tuple[ModelManifest, ...]:
        return self._requirements(engine_id)

    def _factory(self, engine_id: str) -> Callable[..., Any]:
        with self._lock:
            existing = self._factories.get(engine_id)
            if existing is not None:
                return existing

        def create_engine(*args: Any, **kwargs: Any) -> Any:
            from abogen.tts_plugin.audiocpp_engine import create_audiocpp_engine

            if args:
                # Legacy plugin factory signature: (context, model_path, config).
                if len(args) >= 2 and "model_path" not in kwargs:
                    kwargs["model_path"] = args[1]
                if len(args) >= 3 and "config" not in kwargs:
                    kwargs["config"] = args[2]
            kwargs.pop("context", None)
            return create_audiocpp_engine(engine_id, **kwargs)

        with self._lock:
            self._factories[engine_id] = create_engine
        return create_engine

    def create_engine(self, engine_id: str, **kwargs: Any) -> Any:
        return self._factory(engine_id)(**kwargs)

    def plugin_module(self, engine_id: str) -> BuiltinEngineModule:
        return BuiltinEngineModule(engine_id)

    def is_available(self, engine_id: str) -> bool:
        return BuiltinEngineModule(engine_id).is_available()

    def builtin_entries(self) -> Tuple[Tuple[str, PluginManifest, Callable[..., Any], BuiltinEngineModule], ...]:
        entries = []
        for manifest in self.manifests():
            entries.append(
                (
                    manifest.id,
                    manifest,
                    self._factory(manifest.id),
                    self.plugin_module(manifest.id),
                )
            )
        return tuple(entries)

    def catalog_overview(self) -> Tuple[Dict[str, Any], ...]:
        """Return lightweight metadata for diagnostics/tests."""
        result: List[Dict[str, Any]] = []
        for manifest in self.manifests():
            engine = self._engine(manifest.id)
            result.append(
                {
                    "id": manifest.id,
                    "name": manifest.name,
                    "voices": [voice.id for voice in (manifest.voices or ())],
                    "parameters": [param.id for param in manifest.engine.parameters],
                    "families": _ordered_families(engine) if engine is not None else (),
                }
            )
        return tuple(result)


_registry_lock = threading.RLock()
_registry: Optional[AudioCppEngineRegistry] = None


def get_audiocpp_engine_registry() -> AudioCppEngineRegistry:
    global _registry
    with _registry_lock:
        if _registry is None:
            _registry = AudioCppEngineRegistry()
        return _registry


def reset_audiocpp_engine_registry() -> None:
    global _registry
    with _registry_lock:
        _registry = None


__all__ = [
    "AudioCppEngineRegistry",
    "BuiltinEngineModule",
    "get_audiocpp_engine_registry",
    "reset_audiocpp_engine_registry",
]
