"""Unified model schema service for audio.cpp models.

Reads the bundled/synced audio.cpp model JSON specs, merges live runtime
introspection from a running ``audiocpp_server`` when desired, and exposes one
normalized schema shared by the HTTP API, dynamic configuration popups and
payload builders. It also refreshes model specs from an installed audio.cpp
archive and validates/saves explicit per-model overrides.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from abogen.application.engines.audiocpp_specs import (
    AudioCppSpecProvider,
    get_audiocpp_spec_provider,
)
from abogen.domain import gguf_registry
from abogen.domain.audiocpp_catalog import catalog_package_sizes, catalog_families
from abogen.domain.audiocpp_specs import (
    AudioCppModelSpec,
    synced_specs_dir,
)
from abogen.domain.path_utils import atomic_write_text, is_path_within
from abogen.domain.engine_manifest import default_variant, get_engine
from abogen.domain.model_config_schema import (
    ConfigValidationResult,
    build_model_load_payload,
    build_model_payloads,
    build_speech_request_payload,
    build_task_request_payload,
    config_schema,
    model_config_for,
    normalize_model_configs,
    normalize_model_spec_schema,
    normalize_option_descriptor,
    validate_model_config,
)

_log = logging.getLogger("abogen.audiocpp.schema")

_ABOGEN_SPEC_TASKS = frozenset({"tts", "clone", "design", "align", "vc"})
_SYNC_SPEC_TASKS = frozenset({"tts", "clone", "design", "align"})


def _text(value: Any, default: str = "") -> str:
    return str(value).strip() if value is not None and str(value).strip() else default


def _settings_default() -> Mapping[str, Any]:
    try:
        from abogen.domain.settings_core import load_settings

        raw = load_settings()
        return raw if isinstance(raw, Mapping) else {}
    except Exception:
        return {}


def _variant_meta_for(
    variant_id: str,
    spec_family: str = "",
    *,
    family_variant: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    if family_variant:
        meta.update(dict(family_variant))
    spec = gguf_registry.get_model(variant_id) if variant_id else None
    if spec is not None:
        meta.update(spec.to_dict())
        meta.setdefault("family", spec.family)
        meta.setdefault("sample_rate", int(spec.sample_rate or 0))
    if family_variant:
        # Keep curated catalog license/size fields when the registry lacks them.
        for key, value in family_variant.items():
            if value not in (None, "", [], {}) and not meta.get(key):
                meta[key] = value
    if spec_family:
        meta.setdefault("family", spec_family)
    return meta


def _runtime_option_entries(
    raw: Any,
) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Normalize runtime params/session_params payloads by scope and name."""
    result: Dict[str, Dict[str, Dict[str, Any]]] = {
        "request": {},
        "session": {},
        "load": {},
    }
    if not isinstance(raw, Mapping):
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, Mapping):
                    continue
                name = _text(item.get("name") or item.get("key"))
                if name:
                    result["request"][name] = dict(item)
        return result
    # Structured model metadata responses may group by scope.
    scoped = any(
        isinstance(raw.get(scope_name), (Mapping, list))
        for scope_name in ("request", "session", "load", "request_options", "session_options", "load_options")
    )
    if scoped:
        for raw_scope, target_scope in (
            ("request", "request"),
            ("request_options", "request"),
            ("session", "session"),
            ("session_options", "session"),
            ("load", "load"),
            ("load_options", "load"),
        ):
            value = raw.get(raw_scope)
            if isinstance(value, Mapping):
                for name, meta in value.items():
                    if isinstance(meta, Mapping):
                        result[target_scope][str(name)] = dict(meta)
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, Mapping):
                        name = _text(item.get("name") or item.get("key"))
                        if name:
                            result[target_scope][name] = dict(item)
        return result
    for name, meta in raw.items():
        if isinstance(meta, Mapping):
            result["request"][str(name)] = dict(meta)
        elif isinstance(meta, list):
            # Some servers publish option names only.
            continue
        else:
            result["request"][str(name)] = {"name": str(name), "default": meta}
    return result


def _merge_runtime_metadata(
    schema: Dict[str, Any],
    runtime_params: Mapping[str, Any],
) -> Dict[str, Any]:
    """Apply live server params/session_params metadata onto a schema copy."""
    entries = _runtime_option_entries(runtime_params)
    scope_keys = {
        "request": ("request_options", "request"),
        "session": ("session_options", "session"),
        "load": ("load_options", "load"),
    }
    for scope, (schema_key, options_key) in scope_keys.items():
        overrides = entries.get(scope) or {}
        if not overrides:
            continue
        descriptors = schema.get(schema_key)
        if not isinstance(descriptors, list):
            continue
        merged_descriptors: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for descriptor in descriptors:
            if not isinstance(descriptor, Mapping):
                continue
            item = dict(descriptor)
            name = _text(item.get("key"))
            meta = overrides.get(name)
            if meta:
                raw_type = _text(meta.get("type") or item.get("raw_type") or item.get("type"))
                synthetic: Dict[str, Any] = {
                    "name": name,
                    "type": raw_type,
                    "description": meta.get("description", item.get("description", "")),
                    "required": meta.get("required", item.get("required", False)),
                }
                for field in ("default", "min", "max", "values", "preset", "label"):
                    if field in meta and meta.get(field) is not None:
                        synthetic[field] = meta.get(field)
                if "default" not in synthetic and item.get("has_default"):
                    synthetic["default"] = item.get("default")
                if "values" not in synthetic and item.get("choices"):
                    synthetic["values"] = list(item.get("choices") or ())
                normalized = normalize_option_descriptor(
                    synthetic,
                    scope=scope,
                    family=str(schema.get("family") or ""),
                )
                # Preserve the shared categorization and explicit metadata.
                normalized["category"] = item.get("category", normalized.get("category"))
                if meta.get("label"):
                    normalized["label"] = _text(meta.get("label"))
                item = normalized
            merged_descriptors.append(item)
            seen.add(name)
        for name, meta in overrides.items():
            if name in seen:
                continue
            normalized = normalize_option_descriptor(
                {"name": name, **dict(meta)},
                scope=scope,
                family=str(schema.get("family") or ""),
            )
            merged_descriptors.append(normalized)
        schema[schema_key] = merged_descriptors
        options_group = schema.get("options")
        if isinstance(options_group, dict):
            options_group[options_key] = merged_descriptors
    return schema


def _license_info_from_meta(meta: Mapping[str, Any]) -> Dict[str, Any]:
    return {
        "license_name": _text(meta.get("license_name")),
        "license_url": _text(meta.get("license_url")),
        "license_type": _text(meta.get("license_type")),
        "license_commercial": meta.get("license_commercial"),
        "requires_license_acceptance": meta.get("requires_license_acceptance"),
        "acceptance_key": _text(meta.get("acceptance_key")),
    }


class ModelSchemaService:
    """Resolve, normalize, refresh and persist audio.cpp model schemas."""

    def __init__(
        self,
        *,
        spec_provider: Optional[AudioCppSpecProvider] = None,
        settings_provider: Optional[Callable[[], Mapping[str, Any]]] = None,
        client_provider: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._spec_provider = spec_provider or get_audiocpp_spec_provider()
        self._settings_provider = settings_provider or _settings_default
        self._client_provider = client_provider
        self._runtime_voices: Dict[str, List[str]] = {}
        self._runtime_params: Dict[str, Dict[str, Any]] = {}
        self._runtime_revision = 0
        self._schema_cache: Dict[Tuple[int, int, str, str, str, str], Optional[Dict[str, Any]]] = {}
        self._lock = threading.RLock()

    # -- resolution ------------------------------------------------------

    def _settings(self) -> Mapping[str, Any]:
        try:
            raw = self._settings_provider()
            return raw if isinstance(raw, Mapping) else {}
        except Exception:
            return {}

    def _spec_provider_for_family(self, family: str) -> Optional[AudioCppModelSpec]:
        spec = self._spec_provider.get_spec(family)
        if spec is not None:
            return spec
        # A no-op override directory may not include every family; fall back to
        # the bundled snapshot directly.
        try:
            from abogen.domain.audiocpp_specs import bundled_specs_dir, load_model_specs

            return load_model_specs([bundled_specs_dir()]).get(family)
        except Exception:
            return None

    def resolve_target(
        self,
        identifier: str = "",
        variant_id: str = "",
        *,
        engine_id: str = "",
        family: str = "",
    ) -> Tuple[Optional[AudioCppModelSpec], str, str, str, Dict[str, Any]]:
        """Resolve an engine/family/model identifier to a spec and variant."""
        raw_id = _text(identifier)
        raw_variant = _text(variant_id)
        raw_engine = _text(engine_id).lower()
        raw_family = _text(family).lower()

        selected_variant = ""
        selected_engine = raw_engine
        selected_family = raw_family
        matched_spec: Optional[AudioCppModelSpec] = None

        if raw_variant:
            selected_variant = raw_variant
        elif raw_id:
            model = gguf_registry.get_model(raw_id)
            if model is not None:
                selected_variant = model.id
                selected_family = selected_family or model.family
                selected_engine = selected_engine or model.engine_id
            else:
                try:
                    from abogen.domain.engine_manifest import get_variant

                    pair = get_variant(raw_id)
                except Exception:
                    pair = None
                if pair is not None:
                    selected_engine = selected_engine or pair[0].id
                    selected_variant = pair[1].id
                    selected_family = selected_family or pair[1].family

        if not selected_variant and raw_id:
            engine = get_engine(raw_id) or (get_engine(raw_engine) if raw_engine else None)
            if engine is not None:
                selected_engine = selected_engine or engine.id
                candidate = default_variant(engine.id)
                if candidate is None and engine.variants:
                    candidate = engine.variants[0]
                if candidate is not None:
                    selected_variant = candidate.id
                    selected_family = selected_family or candidate.family
            else:
                spec_candidate = self._spec_provider_for_family(raw_id)
                if spec_candidate is not None:
                    selected_family = selected_family or spec_candidate.family
                    # If the id is an engine that also equals a family, pick
                    # the engine's default variant.
                    engine = get_engine(raw_id)
                    if engine is not None:
                        selected_engine = selected_engine or engine.id
                        default = default_variant(engine.id)
                        if default is None and engine.variants:
                            default = engine.variants[0]
                        if default is not None:
                            selected_variant = default.id
                            selected_family = selected_family or default.family
                    if not selected_variant:
                        candidates = list(
                            gguf_registry.get_model_by_engine(
                                selected_engine or raw_id
                            )
                        ) or list(gguf_registry.get_model_by_engine(selected_family))
                        if not candidates:
                            candidates = [
                                item
                                for item in gguf_registry.TTS_MODELS
                                if item.family == selected_family
                            ]
                        if candidates:
                            chosen = next(
                                (item for item in candidates if item.is_default),
                                candidates[0],
                            )
                            selected_variant = chosen.id
                            selected_engine = selected_engine or chosen.engine_id
                            selected_family = selected_family or chosen.family

        if selected_variant and not selected_family:
            model = gguf_registry.get_model(selected_variant)
            if model is not None:
                selected_family = model.family
                selected_engine = selected_engine or model.engine_id
        if selected_variant and not selected_engine:
            model = gguf_registry.get_model(selected_variant)
            if model is not None:
                selected_engine = model.engine_id

        if selected_family:
            matched_spec = self._spec_provider_for_family(selected_family)
        if matched_spec is None and selected_variant:
            model = gguf_registry.get_model(selected_variant)
            if model is not None:
                selected_family = selected_family or model.family
                matched_spec = self._spec_provider_for_family(model.family)
        if matched_spec is None and raw_id:
            # The identifier itself may be a family with no registry variant.
            matched_spec = self._spec_provider_for_family(raw_id)
            if matched_spec is not None:
                selected_family = selected_family or matched_spec.family
                selected_engine = selected_engine or matched_spec.family
        if matched_spec is None and raw_id and not raw_variant:
            # The identifier may be a newly added package id that exists only
            # in an updated model JSON (no code registry entry yet).
            all_specs = None
            try:
                all_specs = self._spec_provider.all_specs()
            except Exception:
                all_specs = None
            for spec_family, candidate_spec in (all_specs or {}).items():
                for package in candidate_spec.packages:
                    if not isinstance(package, Mapping):
                        continue
                    if _text(package.get("id")) == raw_id:
                        matched_spec = candidate_spec
                        selected_family = candidate_spec.family or spec_family
                        selected_variant = raw_id
                        selected_engine = selected_engine or selected_family
                        break
                if matched_spec is not None:
                    break

        if selected_variant:
            spec = gguf_registry.get_model(selected_variant)
            if spec is not None:
                selected_family = selected_family or spec.family
                selected_engine = selected_engine or spec.engine_id
            elif selected_engine:
                # Variant id may belong to a spec package not separately listed
                # in the curated registry; keep the normalized package.
                pass

        family_variant_meta: Dict[str, Any] = {}
        if selected_family:
            try:
                family_entry = catalog_families().get(selected_family)
            except Exception:
                family_entry = None
            if family_entry is not None:
                for item in family_entry.variants:
                    if _text(item.get("id")) == selected_variant or (
                        not selected_variant and bool(item.get("is_default"))
                    ):
                        family_variant_meta = dict(item)
                        if not selected_variant:
                            selected_variant = _text(item.get("id"))
                        break
        meta = _variant_meta_for(
            selected_variant,
            selected_family,
            family_variant=family_variant_meta,
        )
        if not selected_variant and raw_variant:
            selected_variant = raw_variant
        if not selected_engine:
            selected_engine = (
                _text(meta.get("engine_id"))
                or selected_family
                or _text(raw_id)
            )
        return matched_spec, selected_variant, selected_engine, selected_family, meta

    def schema_for(
        self,
        identifier: str = "",
        variant_id: str = "",
        *,
        engine_id: str = "",
        family: str = "",
    ) -> Optional[Dict[str, Any]]:
        spec_rev = int(getattr(self._spec_provider, "revision", 0) or 0)
        with self._lock:
            cache_key = (
                spec_rev,
                self._runtime_revision,
                str(identifier or ""),
                str(variant_id or ""),
                str(engine_id or ""),
                str(family or ""),
            )
            if cache_key in self._schema_cache:
                cached = self._schema_cache[cache_key]
                return copy.deepcopy(cached) if cached is not None else None
        schema = self._build_schema_for(
            identifier,
            variant_id,
            engine_id=engine_id,
            family=family,
        )
        with self._lock:
            if len(self._schema_cache) > 512:
                self._schema_cache.clear()
            self._schema_cache[cache_key] = copy.deepcopy(schema) if schema is not None else None
        return schema

    def _build_schema_for(
        self,
        identifier: str = "",
        variant_id: str = "",
        *,
        engine_id: str = "",
        family: str = "",
    ) -> Optional[Dict[str, Any]]:
        spec, resolved_variant, resolved_engine, resolved_family, meta = self.resolve_target(
            identifier,
            variant_id,
            engine_id=engine_id,
            family=family,
        )
        if spec is None:
            raw_id = _text(identifier)
            # Allow building a schema from a known variant metadata when the
            # model spec snapshot does not carry that family entry.
            if not raw_id and not variant_id:
                return None
            return None
        package_sizes = {}
        try:
            package_sizes = dict(catalog_package_sizes())
        except Exception:
            package_sizes = {}
        with self._lock:
            runtime_voices = list(
                self._runtime_voices.get(resolved_family)
                or self._runtime_voices.get(resolved_engine)
                or []
            )
        schema = normalize_model_spec_schema(
            spec,
            model_id=resolved_variant or resolved_engine or resolved_family or spec.family,
            engine_id=resolved_engine or spec.family,
            variant_id=resolved_variant,
            variant_meta=meta or None,
            package_sizes=package_sizes,
            license_info=_license_info_from_meta(meta),
            voices=runtime_voices or None,
        )
        if resolved_variant:
            schema["model_id"] = resolved_variant
        with self._lock:
            runtime_params = (
                self._runtime_params.get(resolved_variant)
                or self._runtime_params.get(resolved_family)
                or self._runtime_params.get(resolved_engine)
            )
        if runtime_params:
            schema = _merge_runtime_metadata(schema, runtime_params)
        if runtime_voices:
            schema["voices"] = list(runtime_voices)
            schema["builtin_voices"] = list(runtime_voices)
            capabilities = schema.get("capabilities")
            if isinstance(capabilities, dict):
                capabilities["builtin_voices"] = list(runtime_voices)
                capabilities["supports_builtin_voices"] = True
            summary = schema.get("capabilities_summary")
            if isinstance(summary, dict):
                summary["builtin_voices"] = list(runtime_voices)
                summary["supports_builtin_voices"] = True
            if not schema.get("default_voice") and runtime_voices:
                schema["default_voice"] = runtime_voices[0]
        else:
            schema["voices"] = list(schema.get("builtin_voices") or ())
        if meta:
            schema["variant"] = dict(meta)
            for key in (
                "repo_id",
                "filename",
                "size_bytes",
                "license_name",
                "license_url",
                "license_type",
                "license_commercial",
                "requires_license_acceptance",
                "acceptance_key",
                "vram_gb_estimate",
                "estimated_vram_bytes",
                "min_vram_gb",
                "min_ram_gb",
                "cpu_only",
                "requires_gpu",
                "is_recommended",
                "is_default",
            ):
                if key in meta and key not in schema:
                    schema[key] = meta[key]
            if "name" in meta and meta.get("name"):
                from abogen.domain.model_config_schema import _strip_recommended_tag

                schema["package_display_name"] = _strip_recommended_tag(str(meta["name"]))
        return schema

    def config_schema_for(
        self,
        identifier: str = "",
        variant_id: str = "",
        *,
        engine_id: str = "",
        family: str = "",
    ) -> Optional[Dict[str, Any]]:
        """Return the normalized schema filtered to Abogen-compatible options."""
        schema = self.schema_for(
            identifier,
            variant_id,
            engine_id=engine_id,
            family=family,
        )
        return config_schema(schema) if schema is not None else None

    def schema_for_engine(self, engine_id: str, variant_id: str = "") -> Optional[Dict[str, Any]]:
        return self.schema_for(engine_id, variant_id)

    def schema_for_family(self, family: str) -> Optional[Dict[str, Any]]:
        return self.schema_for(family=family)

    def all_schemas(self) -> Dict[str, Dict[str, Any]]:
        """Return normalized schemas keyed by engine id (and family alias)."""
        result: Dict[str, Dict[str, Any]] = {}
        for family, spec in self._spec_provider.all_specs().items():
            try:
                schema = self.schema_for(family=family)
            except Exception as exc:
                _log.warning("Could not normalize audio.cpp spec %s: %s", family, exc)
                continue
            if not schema:
                continue
            engine_key = _text(schema.get("engine_id")) or family
            result[engine_key] = schema
            result.setdefault(family, schema)
        return result

    def all_config_schemas(self) -> Dict[str, Dict[str, Any]]:
        """Return all normalized schemas with Abogen-compatible options only."""
        return {
            key: config_schema(schema)
            for key, schema in self.all_schemas().items()
        }

    def schema_families(self) -> Tuple[str, ...]:
        return tuple(sorted(self._spec_provider.all_specs().keys()))

    # -- saved configuration --------------------------------------------

    def normalize_saved_configs(self) -> Dict[str, Dict[str, Dict[str, Any]]]:
        settings = self._settings()
        return normalize_model_configs(settings.get("model_configs"))

    def saved_config(
        self,
        identifier: str = "",
        variant_id: str = "",
        *,
        engine_id: str = "",
        family: str = "",
    ) -> Dict[str, Dict[str, Any]]:
        _spec, resolved_variant, resolved_engine, resolved_family, _meta = self.resolve_target(
            identifier,
            variant_id,
            engine_id=engine_id,
            family=family,
        )
        return model_config_for(
            self._settings().get("model_configs"),
            variant_id=resolved_variant,
            engine_id=resolved_engine,
            family=resolved_family,
        )

    def validate_config(
        self,
        schema: Mapping[str, Any],
        *,
        request_options: Optional[Mapping[str, Any]] = None,
        session_options: Optional[Mapping[str, Any]] = None,
        load_options: Optional[Mapping[str, Any]] = None,
    ) -> ConfigValidationResult:
        return validate_model_config(
            schema,
            request_options=request_options,
            session_options=session_options,
            load_options=load_options,
        )

    # -- payload builders ------------------------------------------------

    def build_task_payload(
        self,
        identifier: str = "",
        *,
        variant_id: str = "",
        text: str = "",
        top_level: Optional[Mapping[str, Any]] = None,
        request_options: Optional[Mapping[str, Any]] = None,
        schema: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        active_schema = schema or self.schema_for(identifier, variant_id)
        if active_schema is None:
            raise KeyError(f"Unknown audio.cpp model schema: {identifier or variant_id}")
        return build_task_request_payload(
            active_schema,
            text=text,
            top_level=top_level,
            request_options=request_options,
        )

    def build_speech_payload(
        self,
        identifier: str = "",
        *,
        variant_id: str = "",
        input_text: str = "",
        voice: Optional[str] = None,
        voice_ref: Optional[Any] = None,
        top_level: Optional[Mapping[str, Any]] = None,
        request_options: Optional[Mapping[str, Any]] = None,
        schema: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        active_schema = schema or self.schema_for(identifier, variant_id)
        if active_schema is None:
            raise KeyError(f"Unknown audio.cpp model schema: {identifier or variant_id}")
        return build_speech_request_payload(
            active_schema,
            model_id=_text(active_schema.get("model_id")) or identifier or variant_id,
            input_text=input_text,
            voice=voice,
            voice_ref=voice_ref,
            top_level=top_level,
            request_options=request_options,
        )

    def build_load_payload(
        self,
        identifier: str = "",
        *,
        variant_id: str = "",
        path: Optional[str] = None,
        session_options: Optional[Mapping[str, Any]] = None,
        load_options: Optional[Mapping[str, Any]] = None,
        schema: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        active_schema = schema or self.schema_for(identifier, variant_id)
        if active_schema is None:
            raise KeyError(f"Unknown audio.cpp model schema: {identifier or variant_id}")
        return build_model_load_payload(
            active_schema,
            model_id=_text(active_schema.get("variant_id"))
            or _text(active_schema.get("model_id"))
            or identifier,
            path=path,
            session_options=session_options,
            load_options=load_options,
        )

    def build_payloads(
        self,
        identifier: str = "",
        *,
        variant_id: str = "",
        schema: Optional[Mapping[str, Any]] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        active_schema = schema or self.schema_for(identifier, variant_id)
        if active_schema is None:
            raise KeyError(f"Unknown audio.cpp model schema: {identifier or variant_id}")
        return build_model_payloads(
            active_schema,
            model_id=_text(active_schema.get("model_id")) or identifier,
            **kwargs,
        )

    # -- runtime introspection / sync ------------------------------------

    def list_voices(self, model_id: str = "") -> List[str]:
        client = self._client()
        if client is None:
            return []
        try:
            method = getattr(client, "list_voices", None)
            if callable(method):
                payload = method(model_id or None)
                voices = self._parse_voices_payload(payload)
                if voices:
                    with self._lock:
                        self._runtime_voices[_text(model_id)] = list(voices)
                    return voices
        except Exception:
            return []
        return []

    @staticmethod
    def _parse_voices_payload(payload: Any) -> List[str]:
        entries: List[Mapping[str, Any]] = []
        if isinstance(payload, Mapping):
            raw = payload.get("voices")
            if isinstance(raw, list):
                result: List[str] = []
                for item in raw:
                    if isinstance(item, Mapping):
                        value = item.get("id") or item.get("name") or item.get("voice_id")
                    else:
                        value = item
                    text = _text(value)
                    if text and text not in result:
                        result.append(text)
                return result
        if isinstance(payload, list):
            return [_text(item) for item in payload if _text(item)]
        return []

    def _client(self) -> Any:
        if self._client_provider is not None:
            try:
                return self._client_provider()
            except Exception:
                return None
        try:
            from abogen.application.engines.audiocpp_manager import get_audiocpp_manager

            manager = get_audiocpp_manager()
            active_client_fn = getattr(manager, "active_client", None)
            client = active_client_fn() if callable(active_client_fn) else getattr(manager, "_client", None)
            if client is not None and getattr(client, "is_running", False):
                return client
        except Exception:
            pass
        return None

    def refresh_from_runtime(self, client: Any = None) -> Dict[str, Any]:
        """Merge live server models, params/session params and voices."""
        active_client = client or self._client()
        if active_client is None:
            return {"updated": 0, "voices": 0, "reason": "audio.cpp server is not running"}
        try:
            payload = active_client.list_models(
                include_params=True,
                include_session_params=True,
                include_session_options=True,
                include_spec=True,
            )
        except TypeError:
            try:
                payload = active_client.list_models()
            except Exception:
                payload = {}
        except Exception:
            payload = {}
        updated = 0
        try:
            refresh_from_payload = getattr(self._spec_provider, "refresh_from_payload", None)
            if callable(refresh_from_payload):
                updated = int(refresh_from_payload(payload))
            elif payload:
                updated = int(self._spec_provider.refresh_from_server(active_client))
        except Exception as exc:
            _log.debug("Spec refresh from server failed: %s", exc)
        entries: List[Mapping[str, Any]] = []
        if isinstance(payload, Mapping):
            for key in ("data", "models", "entries"):
                value = payload.get(key)
                if isinstance(value, list):
                    entries.extend(item for item in value if isinstance(item, Mapping))
                    break
            else:
                for key, value in payload.items():
                    if isinstance(value, Mapping):
                        merged = dict(value)
                        merged.setdefault("id", str(key))
                        entries.append(merged)
        elif isinstance(payload, list):
            entries.extend(item for item in payload if isinstance(item, Mapping))
        voice_count = 0
        with self._lock:
            for entry in entries:
                model_id = _text(entry.get("id") or entry.get("model_id"))
                family = _text(entry.get("family"))
                raw_spec = entry.get("spec")
                if isinstance(raw_spec, Mapping):
                    family = family or _text(raw_spec.get("family"))
                if isinstance(entry.get("params"), (Mapping, list)):
                    params_payload: Dict[str, Any] = {}
                    if isinstance(entry.get("params"), Mapping):
                        params_payload = dict(entry["params"])
                    elif isinstance(entry.get("params"), list):
                        params_payload = {"request": entry["params"]}
                    if isinstance(entry.get("session_params"), (Mapping, list)):
                        params_payload["session"] = entry["session_params"]
                    for key in (family, model_id):
                        if key:
                            self._runtime_params[key] = params_payload
                target_id = model_id or family
                if target_id and callable(getattr(active_client, "list_voices", None)):
                    try:
                        voices = self._parse_voices_payload(
                            active_client.list_voices(model_id or None)
                        )
                    except Exception:
                        voices = []
                    if voices:
                        key = family or model_id
                        self._runtime_voices[key] = list(voices)
                        if model_id:
                            self._runtime_voices[model_id] = list(voices)
                        voice_count += len(voices)
            self._runtime_revision += 1
            self._schema_cache.clear()
        effective_updated = updated or len(entries)
        return {
            "updated": effective_updated,
            "entries": len(entries),
            "voices": voice_count,
            "reason": ""
            if effective_updated or entries
            else "no runtime models returned",
        }

    def sync_from_audio_cpp(
        self,
        binary_path: Optional[Path | str] = None,
        *,
        target_dir: Optional[Path | str] = None,
    ) -> Dict[str, Any]:
        """Copy TTS/design/aligner model specs from an installed audio.cpp.

        The installed release archive ships a ``model_specs`` folder beside the
        server binary. Syncing copies the relevant JSON files into the user's
        settings directory, where the spec provider loads them after the
        bundled fallback, so new models/options appear with no code changes.
        """
        binary = Path(str(binary_path)).expanduser() if binary_path else None
        if binary is None:
            try:
                from abogen.application.engines.audiocpp_manager import get_audiocpp_manager

                found = get_audiocpp_manager().binary_path()
                binary = Path(found) if found is not None else None
            except Exception:
                binary = None
        if binary is None:
            return {"ok": False, "updated": 0, "reason": "audio.cpp binary is not installed"}
        source_dir = binary.parent / "model_specs"
        if not source_dir.is_dir():
            # Some archives store specs one level higher/lower next to tools.
            for candidate in (
                binary.parent.parent / "model_specs",
                binary.parent / "share" / "audio.cpp" / "model_specs",
            ):
                if candidate.is_dir():
                    source_dir = candidate
                    break
        if not source_dir.is_dir():
            return {
                "ok": False,
                "updated": 0,
                "reason": f"No model_specs folder found beside {binary}",
            }
        destination = (
            Path(str(target_dir)).expanduser() if target_dir is not None else synced_specs_dir()
        )
        destination.mkdir(parents=True, exist_ok=True)
        updated_families: List[str] = []
        for path in sorted(source_dir.glob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(payload, Mapping):
                continue
            family = _text(payload.get("family"))
            tasks = {
                _text(item).lower()
                for item in (payload.get("tasks") or ())
                if _text(item)
            }
            category = _text(payload.get("category")).lower()
            if family == "qwen3_forced_aligner":
                pass
            elif not (tasks & _SYNC_SPEC_TASKS) and category != "tts":
                continue
            raw_stem = family or path.stem
            safe_stem = re.sub(r"[^a-zA-Z0-9_.-]+", "_", raw_stem).strip("._-")
            if not safe_stem:
                continue
            target = (destination / f"{safe_stem}.json").resolve(strict=False)
            if not is_path_within(target, destination.resolve(strict=False)):
                _log.warning("Skipping unsafe model spec filename: %r", raw_stem)
                continue
            try:
                atomic_write_text(
                    target,
                    json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8",
                    mode=0o644,
                )
            except OSError:
                continue
            updated_families.append(safe_stem)
        try:
            self._spec_provider.reload()
        except Exception:
            pass
        return {
            "ok": True,
            "updated": len(updated_families),
            "families": updated_families,
            "source_dir": str(source_dir),
            "target_dir": str(destination),
            "reason": "",
        }


_SERVICE: Optional[ModelSchemaService] = None
_SERVICE_LOCK = threading.RLock()


def get_model_schema_service() -> ModelSchemaService:
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is None:
            _SERVICE = ModelSchemaService()
        return _SERVICE


def reset_model_schema_service() -> None:
    global _SERVICE
    with _SERVICE_LOCK:
        _SERVICE = None


__all__ = [
    "ModelSchemaService",
    "get_model_schema_service",
    "reset_model_schema_service",
]
