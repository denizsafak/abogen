"""Normalized, schema-driven model configuration for audio.cpp models.

The generated audio.cpp model JSON specifications are the single source of
truth for model identity, packages, capabilities, languages and every request
or session option. This module is pure data handling: it normalizes those
specifications into one stable schema shape shared by the HTTP API, the WebUI
and the PyQt desktop dialog, validates values, and builds request/load payloads
without forcing untouched defaults into the wire payload.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, MutableMapping, Optional, Sequence, Tuple

#: Request option presets declared by audio.cpp's model-spec schema.
OPTION_PRESETS: Dict[str, Tuple[str, ...]] = {
    "best_of_n_language": ("auto", "en", "ja"),
    "perf_mode_flash_attention": ("off", "flash_attention"),
    "text_chunk_mode_full": ("word_budget", "tag_aware", "japanese", "endline"),
    "weight_type_codec_q8": ("native", "f32", "f16", "q8_0"),
    "weight_type_conv": ("native", "f32", "f16"),
    "weight_type_full": ("native", "f32", "f16", "bf16", "q8_0"),
}

OPTION_TYPE_ALIASES: Dict[str, str] = {
    "int": "int",
    "integer": "int",
    "float": "float",
    "number": "float",
    "double": "float",
    "bool": "bool",
    "boolean": "bool",
    "enum": "enum",
    "string": "string",
    "str": "string",
    "text": "string",
    "json": "json",
    "path": "path",
    "file": "path",
    "dir": "path",
    "directory": "path",
    "audio_path": "audio_path",
    "string_list": "json",
    "float_list": "json",
    "path_list": "json",
    "audio_path_list": "json",
}

JSON_STRING_KEYS = frozenset(
    {
        "exec_plan",
        "phoneme_rules",
        "pronunciations",
        "pronunciation_rules",
    }
)

MULTILINE_KEYS = frozenset(
    {
        "instruct",
        "instruction",
        "style_instruct",
        "reference_text",
        "prompt_text",
        "emotion_text",
        "negative_prompt",
        "system_prompt",
        "context_text",
        "raw_text",
        "lyrics",
        "text",
        "pronunciations",
    }
)

VOICE_STYLE_KEYS = frozenset(
    {
        "voice_id",
        "language",
        "dialect",
        "instruct",
        "instruction",
        "style_instruct",
        "prompt",
        "prompt_text",
        "reference_text",
        "reference_language",
        "style",
        "style_language",
        "style_ref_text",
        "emotion",
        "emotion_text",
        "emotion_alpha",
        "emotion_vector",
        "use_emotion_text",
        "use_random_emotion",
        "speaker",
        "speaker_id",
        "speaker_mode",
        "x_vector_only_mode",
        "template_name",
        "target_voice",
        "style_tags",
    }
)

ADVANCED_KEYS = frozenset(
    {
        "phoneme_rules",
        "pronunciations",
        "pronunciation_rules",
        "exec_plan",
        "lora",
        "lora_scale",
        "lora_root",
        "lora_id",
        "lora_max_rank",
        "weight_type",
    }
)

TOP_LEVEL_TASK_OPTIONS = frozenset(
    {
        "language",
        "voice_id",
        "reference_text",
        "instruct",
        "emotion",
        "style_language",
        "speaking_rate",
        "pitch_shift",
        "energy_scale",
        "seed",
    }
)

TOP_LEVEL_SPEECH_OPTIONS = frozenset(
    {
        "language",
        "reference_text",
        "instruct",
        "speed",
        "seed",
    }
)

#: Options whose values are owned by Abogen's global settings, voice picker,
#: text input, per-voice direction/clone surfaces or automatic phonemizer
#: provisioning. They remain in the normalized schema for internal payload
#: builders and engine requests, but model configuration popups must not
#: expose or persist them. Every other model JSON option stays configurable
#: even when Abogen does not expose a separate global control for it.
ABOGEN_HOST_MANAGED_OPTIONS = frozenset(
    {
        # Global settings and Abogen text input.
        "speed",
        "language",
        "text",
        "text_input",
        # Voice selection and per-voice directions.
        "voice",
        "voice_id",
        "speaker",
        "speaker_id",
        "instruct",
        "instruction",
        "emotion",
        "emotion_text",
        "emo_text",
        # Cloned voice transcript handled by the voice studio.
        "reference_text",
        "prompt_text",
        # Automatic eSpeak NG provisioning through Settings/System.
        "espeak_data_path",
        "espeak_library_path",
    }
)

_RECOMMENDED_RE = re.compile(r"\s*\(\s*recommended\s*\)\s*", re.IGNORECASE)


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip()


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _strings(value: Any) -> List[str]:
    if not isinstance(value, Iterable) or isinstance(value, (str, bytes, Mapping)):
        return []
    return [text for text in (_text(item) for item in value) if text]


def _deep_copy(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _deep_copy(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_deep_copy(v) for v in value]
    return value


def humanize_option_label(key: str) -> str:
    """Return a clean display label for an option wire key."""
    special = {
        "top_k": "Top K",
        "top_p": "Top P",
        "min_p": "Min P",
        "lora": "LoRA path",
        "lora_scale": "LoRA scale",
        "exec_plan": "Execution plan (JSON)",
        "phoneme_rules": "Phoneme rules (JSON)",
        "pronunciations": "Pronunciations (JSON)",
        "return_timestamps": "Return timestamps",
        "x_vector_only_mode": "X-vector only mode",
        "num_inference_steps": "Inference steps",
        "max_tokens": "Max tokens",
        "min_tokens": "Min tokens",
        "voice_id": "Voice",
        "text_chunk_size": "Text chunk size",
        "text_chunk_mode": "Text chunk mode",
    }
    if key in special:
        return special[key]
    words = [part for part in re.split(r"[_\-\s]+", str(key or "")) if part]
    return " ".join(word.capitalize() for word in words) or str(key)


def _option_category(name: str, scope: str) -> str:
    if scope != "request":
        return "session_advanced"
    if name in ADVANCED_KEYS:
        return "session_advanced"
    if name in VOICE_STYLE_KEYS:
        return "voice_style"
    tokens = set(re.split(r"[_\-\s]+", name.lower()))
    if tokens & {"voice", "speaker", "language", "dialect", "style", "emotion", "instruct", "instruction", "reference", "prompt", "clone", "speech"}:
        if name not in {"reference_duration_sec", "reference_duration_seconds", "prompt_cache_slots"}:
            return "voice_style"
    return "generation"


def _option_step(option_type: str, option: Mapping[str, Any]) -> Optional[float]:
    if option_type == "int":
        return 1
    if option_type != "float":
        return None
    minimum = option.get("min")
    maximum = option.get("max")
    try:
        if (
            isinstance(minimum, (int, float))
            and not isinstance(minimum, bool)
            and isinstance(maximum, (int, float))
            and not isinstance(maximum, bool)
            and float(maximum) - float(minimum) > 2.0
        ):
            return 0.05
    except (TypeError, ValueError):
        pass
    return 0.01


def _default_absent(option: Mapping[str, Any]) -> bool:
    return "default" not in option or option.get("default") is None


def is_host_managed_option_key(key: str, scope: str = "request") -> bool:
    """Return True when Abogen owns an option key instead of the model popup."""
    del scope
    raw_key = str(key or "").strip().lower()
    if not raw_key:
        return True
    return raw_key in ABOGEN_HOST_MANAGED_OPTIONS


def is_config_option(
    option: Mapping[str, Any],
    *,
    scope: str = "",
) -> bool:
    """Return True when an audio.cpp option belongs in model configuration."""
    raw_scope = str(scope or option.get("scope") or "request").strip().lower()
    if raw_scope not in {"request", "session", "load"}:
        raw_scope = "request"
    key = _text(option.get("name") or option.get("key")).lower()
    if not key or is_host_managed_option_key(key, raw_scope):
        return False
    return True


def filter_config_options(
    options: Optional[Iterable[Any]],
    *,
    scope: str,
) -> List[Dict[str, Any]]:
    """Return the model option descriptors Abogen lets users configure."""
    result: List[Dict[str, Any]] = []
    for option in options or ():
        if not isinstance(option, Mapping) or not is_config_option(option, scope=scope):
            continue
        item = dict(option)
        if scope == "request" and item.get("category") == "voice_style":
            item["category"] = "generation"
        result.append(item)
    return result


def config_schema(schema: Mapping[str, Any]) -> Dict[str, Any]:
    """Return a schema copy exposing only model options configurable in Abogen."""
    if not isinstance(schema, Mapping):
        return {}
    result: Dict[str, Any] = dict(schema)
    raw_group = _mapping(schema.get("options"))
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for scope, schema_key in (
        ("request", "request_options"),
        ("session", "session_options"),
        ("load", "load_options"),
    ):
        raw_options = schema.get(schema_key)
        if not isinstance(raw_options, list):
            raw_options = raw_group.get(scope) or ()
        grouped[scope] = filter_config_options(raw_options, scope=scope)
        result[schema_key] = grouped[scope]
    result["options"] = {
        "request": grouped["request"],
        "session": grouped["session"],
        "load": grouped["load"],
    }
    return result


def filter_config_values(
    schema: Mapping[str, Any],
    scope: str,
    values: Mapping[str, Any] | None,
) -> Dict[str, Any]:
    """Keep only values whose keys are configurable options in scope."""
    if not isinstance(values, Mapping):
        return {}
    compatible = config_schema(schema)
    descriptors = option_map(compatible, scope)
    result: Dict[str, Any] = {}
    for raw_key, value in values.items():
        key = str(raw_key or "").strip()
        if key and key in descriptors and value is not None:
            result[key] = _deep_copy(value)
    return result


def normalize_option_descriptor(
    option: Mapping[str, Any],
    *,
    scope: str,
    family: str = "",
) -> Dict[str, Any]:
    """Normalize one audio.cpp option object into the shared descriptor."""
    raw = dict(option)
    name = _text(raw.get("name") or raw.get("key"))
    raw_type = _text(raw.get("type")).lower()
    values = _strings(raw.get("values"))
    preset = _text(raw.get("preset"))
    if raw_type == "enum":
        if not values and preset in OPTION_PRESETS:
            values = list(OPTION_PRESETS[preset])
    elif raw_type == "" and values:
        raw_type = "enum"

    normalized_type = OPTION_TYPE_ALIASES.get(raw_type, "string")
    if name in JSON_STRING_KEYS and normalized_type == "string":
        normalized_type = "json"
    if normalized_type == "enum" and not values:
        normalized_type = "string"
    if normalized_type not in {
        "bool",
        "int",
        "float",
        "string",
        "enum",
        "json",
        "path",
        "audio_path",
    }:
        normalized_type = "string"

    if scope == "load":
        wire_scope = "load_options"
    elif scope == "session":
        wire_scope = "session_options"
    elif name in TOP_LEVEL_TASK_OPTIONS:
        wire_scope = "request_top_level"
    else:
        wire_scope = "request_options"

    raw_default = raw.get("default")
    allow_model_default = _default_absent(raw)
    explicit_default = None if allow_model_default else _deep_copy(raw_default)
    raw_min = raw.get("min")
    raw_max = raw.get("max")
    minimum = (
        float(raw_min)
        if isinstance(raw_min, (int, float)) and not isinstance(raw_min, bool)
        else None
    )
    maximum = (
        float(raw_max)
        if isinstance(raw_max, (int, float)) and not isinstance(raw_max, bool)
        else None
    )
    is_list_type = raw_type.endswith("_list")
    description = _text(raw.get("description"))
    choices = values if normalized_type == "enum" else []
    if normalized_type == "enum" and explicit_default is not None:
        explicit_default = str(explicit_default)
    elif normalized_type == "bool" and explicit_default is not None:
        explicit_default = bool(explicit_default)
    elif normalized_type == "int" and explicit_default is not None:
        try:
            explicit_default = int(explicit_default)
        except (TypeError, ValueError):
            explicit_default = None
    elif normalized_type == "float" and explicit_default is not None:
        try:
            explicit_default = float(explicit_default)
        except (TypeError, ValueError):
            explicit_default = None

    return {
        "key": name,
        "name": name,
        "scope": scope,
        "label": humanize_option_label(name),
        "type": normalized_type,
        "raw_type": raw_type or normalized_type,
        "is_list": bool(is_list_type),
        "default": explicit_default,
        "has_default": not allow_model_default,
        "nullable": allow_model_default,
        "allow_model_default": allow_model_default,
        "min": minimum,
        "max": maximum,
        "step": _option_step(normalized_type, raw),
        "choices": choices,
        "enum_values": list(choices),
        "preset": preset,
        "description": description,
        "required": bool(raw.get("required", False)),
        "category": _option_category(name, scope),
        "wire_scope": wire_scope,
        "wire_key": name,
        "aliases": [],
        "family": family,
        "multiline": bool(
            normalized_type == "string"
            and (name in MULTILINE_KEYS or len(description) > 120)
        ),
        "json": bool(normalized_type == "json"),
    }


def _strip_recommended_tag(label: str) -> str:
    return re.sub(r"\s{2,}", " ", _RECOMMENDED_RE.sub(" ", str(label or ""))).strip()


def _has_recommended_tag(package: Mapping[str, Any]) -> bool:
    for key in ("display_name", "name", "title", "label", "description", "id"):
        if _RECOMMENDED_RE.search(_text(package.get(key))):
            return True
    return False


def normalize_package_descriptor(
    package: Mapping[str, Any],
    *,
    recommended_package_id: str = "",
    index: int = 0,
    sizes: Optional[Mapping[str, int]] = None,
    variant_meta: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Normalize one package/variant with structured recommended metadata."""
    raw = dict(package)
    package_id = _text(raw.get("id"))
    raw_name = _text(raw.get("display_name") or raw.get("name") or package_id)
    clean_name = _strip_recommended_tag(raw_name) or package_id
    meta = dict(variant_meta or {})
    explicit_recommended = bool(
        raw.get("is_recommended")
        or raw.get("recommended")
        or meta.get("is_recommended")
        or meta.get("recommended")
    )
    literal_recommended = _has_recommended_tag(raw) or bool(
        _RECOMMENDED_RE.search(_text(meta.get("name")))
    )
    ui_recommended = bool(
        recommended_package_id and package_id == recommended_package_id
    )
    is_default = bool(raw.get("default", meta.get("is_default", False)))
    is_recommended = bool(
        explicit_recommended
        or literal_recommended
        or ui_recommended
        or is_default
    )
    precision = _text(raw.get("precision")).lower()
    size_bytes = 0
    if sizes and package_id in sizes:
        try:
            size_bytes = int(sizes[package_id] or 0)
        except (TypeError, ValueError):
            size_bytes = 0
    if not size_bytes:
        try:
            size_bytes = int(meta.get("size_bytes") or raw.get("size_bytes") or 0)
        except (TypeError, ValueError):
            size_bytes = 0
    estimated_vram = 0
    for source in (meta, raw):
        try:
            value = int(source.get("estimated_vram_bytes") or 0)
            if value:
                estimated_vram = value
                break
        except (TypeError, ValueError):
            pass
    if not estimated_vram and meta.get("vram_gb_estimate"):
        try:
            estimated_vram = int(float(meta["vram_gb_estimate"]) * (1024**3))
        except (TypeError, ValueError):
            estimated_vram = 0
    clean_description = str(raw.get("description") or meta.get("description") or "").strip()
    return {
        "id": package_id,
        "display_name": clean_name,
        "raw_display_name": raw_name,
        "label": clean_name,
        "description": clean_description,
        "is_recommended": is_recommended,
        "is_default": is_default,
        "recommended": is_recommended,
        "format": _text(raw.get("format")),
        "precision": precision,
        "quantization": precision.upper() if precision else "",
        "files": _strings(raw.get("files")),
        "target_directory": _text(raw.get("target_directory")),
        "strip_prefix": _text(raw.get("strip_prefix")),
        "size_bytes": size_bytes,
        "estimated_vram_bytes": estimated_vram,
        "download": _deep_copy(raw.get("download") or {}),
        "license": _deep_copy(meta.get("license") or {}),
        "variant": meta,
        "raw": _deep_copy(raw),
        "order": index,
    }


@dataclass(frozen=True)
class ModelCapabilities:
    """Flattened capability flags derived from a model spec."""

    tasks: Tuple[str, ...]
    modes: Tuple[str, ...]
    languages: Tuple[str, ...]
    default_language: str
    builtin_voices: Tuple[str, ...]
    default_voice: str
    direction_key: str
    reference_text_key: str
    reference_text_required: bool
    flags: Mapping[str, bool]
    raw_capabilities: Mapping[str, Tuple[str, ...]]

    def to_dict(self) -> Dict[str, Any]:
        payload = dict(self.flags)
        payload.update(
            {
                "tasks": list(self.tasks),
                "modes": list(self.modes),
                "languages": list(self.languages),
                "default_language": self.default_language,
                "builtin_voices": list(self.builtin_voices),
                "default_voice": self.default_voice,
                "direction_key": self.direction_key,
                "reference_text_key": self.reference_text_key,
                "reference_text_required": self.reference_text_required,
                "raw": {
                    task: list(values)
                    for task, values in self.raw_capabilities.items()
                },
            }
        )
        return payload


def extract_model_capabilities(
    payload: Mapping[str, Any],
    request_options: Sequence[Mapping[str, Any]],
    packages: Sequence[Mapping[str, Any]] = (),
) -> ModelCapabilities:
    """Extract every useful capability flag from a model spec payload."""
    raw_caps = _mapping(payload.get("capabilities"))
    raw_capabilities: Dict[str, Tuple[str, ...]] = {}
    cap_values: set[str] = set()
    cap_keys: set[str] = set()
    for key, values in raw_caps.items():
        cap_keys.add(str(key).lower())
        if isinstance(values, str):
            items = (values,)
        else:
            items = tuple(_strings(values))
        raw_capabilities[str(key)] = items
        cap_values.update(item.lower() for item in items)

    tasks = tuple(_text(item).lower() for item in _strings(payload.get("tasks")) if _text(item))
    modes = tuple(_text(item).lower() for item in _strings(payload.get("modes")) if _text(item))
    languages = tuple(_strings(payload.get("languages")))
    ui = _mapping(payload.get("ui"))
    runtime = _mapping(payload.get("runtime"))
    runtime_tags = {item.lower() for item in _strings(runtime.get("tags"))}
    builtin_voices = tuple(_strings(ui.get("builtin_voices")))
    if not builtin_voices:
        for option in request_options:
            if option.get("key") == "voice_id" and option.get("choices"):
                builtin_voices = tuple(str(item) for item in option.get("choices") or ())
                break
    default_voice = _text(ui.get("default_voice"))
    if not default_voice:
        for option in request_options:
            if option.get("key") == "voice_id":
                default_voice = _text(option.get("default"))
                if not default_voice and option.get("choices"):
                    default_voice = _text((option.get("choices") or [""])[0])
                if default_voice:
                    break
    if not default_voice and builtin_voices:
        default_voice = builtin_voices[0]

    by_key = {str(option.get("key") or ""): option for option in request_options}
    direction_key = ""
    for candidate in ("instruct", "instruction", "emotion", "emotion_text"):
        if candidate in by_key:
            direction_key = candidate
            break

    ref_key = ""
    ref_required = False
    for candidate in ("reference_text", "prompt_text"):
        if candidate in by_key:
            ref_key = candidate
            ref_required = bool(by_key[candidate].get("required"))
            break

    default_language = ""
    lang_option = by_key.get("language")
    if lang_option is not None:
        candidate = _text(lang_option.get("default"))
        if candidate:
            default_language = candidate
    if not default_language:
        concrete = [
            code
            for code in languages
            if code.lower() not in {"auto", "na", "multilingual"}
            and "language" not in code.lower()
            and "+" not in code
        ]
        if "auto" in {code.lower() for code in languages}:
            default_language = "auto"
        elif concrete:
            default_language = concrete[0]
        elif languages:
            default_language = languages[0]

    supports_clone = "clone" in tasks or "clone" in cap_keys or bool(
        cap_values & {"speaker_reference", "voice_cloning"}
    )
    supports_design = "design" in tasks or "design" in cap_keys or bool(
        cap_values & {"voice_design"}
    )
    supports_streaming = "streaming" in modes or "stream" in runtime_tags
    supports_builtin = bool(builtin_voices) or bool(
        cap_values & {"built_in_voices", "builtin_voices", "preset_voices"}
    )
    supports_blend = bool(
        "voice_blend" in cap_values
        or "voice_mixer" in cap_values
        or "kokoro_voice_mixer" in cap_values
        or _text(payload.get("family")).lower() == "kokoro_tts"
    )
    supports_emotion = bool(
        cap_values & {"emotion_control", "style_control", "emotion"}
        or any(key in by_key for key in ("emotion", "emotion_text", "emotion_alpha"))
    )
    supports_style = bool(
        cap_values & {"style_control", "voice_design", "style"}
        or direction_key
    )
    supports_lora = any(
        option.get("key") == "lora"
        for option in _all_option_descriptors(payload)
    )
    supports_batching = any(
        option.get("key") in {"batch_size", "best_of_n", "best_of_n_enabled"}
        for option in _all_option_descriptors(payload)
    ) or "batch" in runtime_tags
    supports_timestamps = "return_timestamps" in by_key or bool(
        cap_values & {"word_timestamps", "timestamps"}
    )
    supports_language = bool(languages) or "language" in by_key

    flags = {
        "supports_voice_cloning": supports_clone,
        "supports_voice_design": supports_design,
        "supports_voice_mixer": supports_blend,
        "supports_voice_blend": supports_blend,
        "supports_builtin_voices": supports_builtin,
        "supports_streaming": supports_streaming,
        "supports_emotion": supports_emotion,
        "supports_emotion_tags": supports_emotion,
        "supports_style_control": supports_style,
        "supports_voice_direction": bool(direction_key),
        "supports_reference_audio": supports_clone,
        "supports_voice_reference": supports_clone,
        "supports_reference_text": bool(ref_key),
        "requires_reference_text": ref_required,
        "reference_text_required": ref_required,
        "supports_x_vector_only_mode": "x_vector_only_mode" in by_key,
        "supports_lora": supports_lora,
        "supports_batching": supports_batching,
        "supports_timestamps": supports_timestamps,
        "supports_language": supports_language,
        "supports_return_timestamps": "return_timestamps" in by_key,
    }
    return ModelCapabilities(
        tasks=tasks,
        modes=modes,
        languages=languages,
        default_language=default_language,
        builtin_voices=builtin_voices,
        default_voice=default_voice,
        direction_key=direction_key,
        reference_text_key=ref_key,
        reference_text_required=ref_required,
        flags=flags,
        raw_capabilities=raw_capabilities,
    )


def _all_option_descriptors(payload: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    options = _mapping(payload.get("options"))
    result: List[Mapping[str, Any]] = []
    for scope in ("request", "session", "load"):
        for item in options.get(scope) or ():
            if isinstance(item, Mapping):
                result.append(item)
    return result


def normalize_model_spec_schema(
    spec: Mapping[str, Any] | Any,
    *,
    model_id: str = "",
    engine_id: str = "",
    variant_id: str = "",
    variant_meta: Optional[Mapping[str, Any]] = None,
    package_sizes: Optional[Mapping[str, int]] = None,
    license_info: Optional[Mapping[str, Any]] = None,
    voices: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Build the complete normalized schema for one model spec/payload."""
    raw = spec.raw if hasattr(spec, "raw") and isinstance(getattr(spec, "raw"), Mapping) else spec
    if not isinstance(raw, Mapping):
        raw = {}
    family = _text(raw.get("family"))
    if not family and hasattr(spec, "family"):
        family = _text(getattr(spec, "family"))
    ui = dict(_mapping(raw.get("ui")))
    runtime = dict(_mapping(raw.get("runtime")))
    options = _mapping(raw.get("options"))
    request_options = [
        normalize_option_descriptor(item, scope="request", family=family)
        for item in (options.get("request") or ())
        if isinstance(item, Mapping)
    ]
    session_options = [
        normalize_option_descriptor(item, scope="session", family=family)
        for item in (options.get("session") or ())
        if isinstance(item, Mapping)
    ]
    load_options = [
        normalize_option_descriptor(item, scope="load", family=family)
        for item in (options.get("load") or ())
        if isinstance(item, Mapping)
    ]
    recommended_package_id = _text(ui.get("recommended_package"))
    packages = [
        normalize_package_descriptor(
            package,
            recommended_package_id=recommended_package_id,
            index=index,
            sizes=package_sizes,
            variant_meta=variant_meta if _text(package.get("id")) == variant_id else None,
        )
        for index, package in enumerate(
            item for item in (raw.get("packages") or ()) if isinstance(item, Mapping)
        )
    ]
    if packages and not any(package["is_recommended"] for package in packages):
        default = next(
            (package for package in packages if package["is_default"]),
            packages[0],
        )
        default["is_recommended"] = True
        default["recommended"] = True
    # If an engine explicitly recommends a non-installable package (for example
    # safetensors) while the default package is its GGUF counterpart, ensure the
    # default/installable package is still marked recommended.
    if packages and not any(package["is_recommended"] for package in packages):
        packages[0]["is_recommended"] = True
        packages[0]["recommended"] = True
    if recommended_package_id and not any(
        package["id"] == recommended_package_id for package in packages
    ):
        default_pkg = next((p for p in packages if p["is_default"]), None)
        if default_pkg is not None:
            default_pkg["is_recommended"] = True
            default_pkg["recommended"] = True

    capabilities = extract_model_capabilities(raw, request_options, packages)
    capabilities_payload = capabilities.to_dict()
    plain_voices = _strings(voices) or list(capabilities.builtin_voices)
    if voices is not None and plain_voices:
        capabilities_payload["builtin_voices"] = list(plain_voices)
    license_payload = dict(license_info or {})
    license_name = _text(
        license_payload.get("license_name")
        or license_payload.get("name")
        or (variant_meta or {}).get("license_name")
    )
    license_url = _text(
        license_payload.get("license_url")
        or license_payload.get("url")
        or (variant_meta or {}).get("license_url")
    )
    if license_name:
        license_payload.setdefault("license_name", license_name)
    if license_url:
        license_payload.setdefault("license_url", license_url)

    display_name = _strip_recommended_tag(_text(raw.get("display_name"), family))
    model_schema: Dict[str, Any] = {
        "schema_version": int(raw.get("schema_version") or 1)
        if str(raw.get("schema_version") or "1").isdigit()
        else 1,
        "family": family,
        "model_id": _text(model_id or variant_id or engine_id or family),
        "variant_id": _text(variant_id),
        "engine_id": _text(engine_id or family),
        "display_name": display_name,
        "description": _text(raw.get("description")),
        "category": _text(raw.get("category")),
        "status": _text(raw.get("status")),
        "tasks": list(capabilities.tasks),
        "modes": list(capabilities.modes),
        "languages": list(capabilities.languages),
        "default_language": capabilities.default_language,
        "runtime": runtime,
        "runtime_tags": _strings(runtime.get("tags")),
        "capabilities": capabilities_payload,
        "capabilities_summary": dict(capabilities_payload),
        "builtin_voices": plain_voices or list(capabilities.builtin_voices),
        "default_voice": capabilities.default_voice,
        "direction_key": capabilities.direction_key,
        "reference_text_key": capabilities.reference_text_key,
        "request_options": request_options,
        "session_options": session_options,
        "load_options": load_options,
        "options": {
            "request": request_options,
            "session": session_options,
            "load": load_options,
        },
        "packages": packages,
        "recommended_package": next(
            (package["id"] for package in packages if package["is_recommended"]),
            recommended_package_id,
        ),
        "ui": ui,
        "sources": _deep_copy(raw.get("sources") or []),
        "package_defaults": _deep_copy(raw.get("package_defaults") or {}),
        "dependencies": _deep_copy(raw.get("dependencies") or []),
        "license": license_payload,
        "sample_rate": int(
            (variant_meta or {}).get("sample_rate")
            or license_payload.get("sample_rate")
            or 0
        ),
        "raw": _deep_copy(raw),
    }
    if variant_meta:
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
            "sample_rate",
        ):
            if key in variant_meta and key not in model_schema:
                model_schema[key] = _deep_copy(variant_meta[key])
        if "is_recommended" in variant_meta:
            model_schema["variant_is_recommended"] = bool(variant_meta["is_recommended"])
        if "name" in variant_meta and variant_meta.get("name"):
            model_schema["package_display_name"] = _strip_recommended_tag(
                str(variant_meta["name"])
            )
    return model_schema


# ---------------------------------------------------------------------------
# Validation, coercion and saved configuration helpers
# ---------------------------------------------------------------------------


def option_map(schema: Mapping[str, Any], scope: str = "request") -> Dict[str, Dict[str, Any]]:
    key = {
        "request": "request_options",
        "session": "session_options",
        "load": "load_options",
    }.get(scope, scope if scope.endswith("_options") else f"{scope}_options")
    raw_options = schema.get(key)
    if not isinstance(raw_options, list):
        raw_options = _mapping(_mapping(schema.get("options")).get(scope)).values()
    result: Dict[str, Dict[str, Any]] = {}
    for item in raw_options or ():
        if isinstance(item, Mapping) and item.get("key"):
            result[str(item["key"])] = dict(item)
    return result


def _coerce_for_validation(option: Mapping[str, Any], value: Any) -> Any:
    option_type = str(option.get("type") or "string")
    if value is None:
        return None
    if option_type == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"true", "1", "yes", "on"}:
                return True
            if lowered in {"false", "0", "no", "off"}:
                return False
        raise ValueError("must be true or false")
    if option_type == "int":
        if isinstance(value, bool):
            raise ValueError("must be an integer")
        try:
            if isinstance(value, float) and not value.is_integer():
                raise ValueError("must be an integer")
            return int(str(value).strip()) if isinstance(value, str) else int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("must be an integer") from exc
    if option_type == "float":
        if isinstance(value, bool):
            raise ValueError("must be a number")
        try:
            return float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("must be a number") from exc
    if option_type == "enum":
        choices = [str(item) for item in (option.get("choices") or option.get("enum_values") or [])]
        text = str(value)
        if text not in choices:
            raise ValueError(f"must be one of: {', '.join(choices)}")
        return text
    if option_type == "json":
        raw_type = str(option.get("raw_type") or "")
        if raw_type.endswith("_list") and isinstance(value, (list, tuple)):
            return [str(item) for item in value]
        if isinstance(value, (Mapping, list, tuple)):
            return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        if isinstance(value, str):
            try:
                json.loads(value)
            except Exception as exc:
                raise ValueError(f"must be valid JSON: {exc}") from exc
            return value
        raise ValueError("must be valid JSON")
    if option_type in {"path", "audio_path"}:
        if not isinstance(value, (str, bytes)):
            raise ValueError("must be a path string")
        return str(value)
    if isinstance(value, (str, bytes)):
        return str(value)
    if isinstance(value, (Mapping, list, tuple)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def validate_option_value(
    option: Mapping[str, Any],
    value: Any,
) -> Tuple[bool, str, Any]:
    """Validate and coerce one option value against its descriptor."""
    if value is None:
        if option.get("required"):
            return False, f"{option.get('label') or option.get('key')} is required", None
        return True, "", None
    try:
        coerced = _coerce_for_validation(option, value)
    except ValueError as exc:
        return False, f"{option.get('label') or option.get('key')} {exc}", None
    if option.get("required") and isinstance(coerced, str) and not coerced.strip():
        return False, f"{option.get('label') or option.get('key')} is required", coerced
    if option.get("type") in {"int", "float"}:
        minimum = option.get("min")
        maximum = option.get("max")
        try:
            number = float(coerced)
            if minimum is not None and number < float(minimum):
                return (
                    False,
                    f"{option.get('label') or option.get('key')} must be at least {minimum}",
                    coerced,
                )
            if maximum is not None and number > float(maximum):
                return (
                    False,
                    f"{option.get('label') or option.get('key')} must be at most {maximum}",
                    coerced,
                )
        except (TypeError, ValueError):
            pass
    return True, "", coerced


@dataclass(frozen=True)
class ConfigValidationResult:
    valid: bool
    request_options: Dict[str, Any]
    session_options: Dict[str, Any]
    load_options: Dict[str, Any]
    errors: Dict[str, str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "valid": self.valid,
            "request_options": dict(self.request_options),
            "session_options": dict(self.session_options),
            "load_options": dict(self.load_options),
            "errors": dict(self.errors),
        }


def validate_model_config(
    schema: Mapping[str, Any],
    *,
    request_options: Optional[Mapping[str, Any]] = None,
    session_options: Optional[Mapping[str, Any]] = None,
    load_options: Optional[Mapping[str, Any]] = None,
) -> ConfigValidationResult:
    """Validate explicit override maps against the normalized schema."""
    errors: Dict[str, str] = {}
    cleaned = {
        "request": _validate_scope_map(schema, "request", request_options or {}, errors),
        "session": _validate_scope_map(schema, "session", session_options or {}, errors),
        "load": _validate_scope_map(schema, "load", load_options or {}, errors),
    }
    return ConfigValidationResult(
        valid=not errors,
        request_options=cleaned["request"],
        session_options=cleaned["session"],
        load_options=cleaned["load"],
        errors=errors,
    )


def _validate_scope_map(
    schema: Mapping[str, Any],
    scope: str,
    values: Mapping[str, Any],
    errors: MutableMapping[str, str],
) -> Dict[str, Any]:
    descriptors = option_map(schema, scope)
    cleaned: Dict[str, Any] = {}
    for raw_key, raw_value in dict(values or {}).items():
        key = str(raw_key or "").strip()
        if not key or key not in descriptors:
            continue
        option = descriptors[key]
        ok, message, coerced = validate_option_value(option, raw_value)
        if not ok:
            errors[key] = message
            continue
        if raw_value is None:
            continue
        cleaned[str(option.get("key") or key)] = coerced
    return cleaned


def normalize_model_configs(raw: Any) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Return a clean ``{model_key: {request_options, session_options}}`` map."""
    if not isinstance(raw, Mapping):
        return {}
    result: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for model_key, entry in raw.items():
        key = str(model_key or "").strip()
        if not key or not isinstance(entry, Mapping):
            continue
        request_options = entry.get("request_options")
        session_options = entry.get("session_options")
        load_options = entry.get("load_options")
        clean_request = {
            str(k): v
            for k, v in dict(request_options or {}).items()
            if str(k).strip() and v is not None
        } if isinstance(request_options, Mapping) else {}
        clean_session = {
            str(k): v
            for k, v in dict(session_options or {}).items()
            if str(k).strip() and v is not None
        } if isinstance(session_options, Mapping) else {}
        clean_load = {
            str(k): v
            for k, v in dict(load_options or {}).items()
            if str(k).strip() and v is not None
        } if isinstance(load_options, Mapping) else {}
        cleaned: Dict[str, Dict[str, Any]] = {
            "request_options": clean_request,
            "session_options": clean_session,
        }
        if clean_load:
            cleaned["load_options"] = clean_load
        if clean_request or clean_session or clean_load:
            result[key] = cleaned
    return result


def model_config_for(
    configs: Mapping[str, Any] | None,
    *,
    variant_id: str = "",
    engine_id: str = "",
    family: str = "",
) -> Dict[str, Dict[str, Any]]:
    """Look up saved overrides by variant id (then engine/family fallback)."""
    normalized = normalize_model_configs(configs or {})
    candidates = [variant_id, engine_id, family]
    for candidate in candidates:
        key = str(candidate or "").strip()
        if key and key in normalized:
            return _deep_copy(normalized[key])
    lowered = {
        str(key).strip().lower(): value for key, value in normalized.items()
    }
    for candidate in candidates:
        key = str(candidate or "").strip().lower()
        if key and key in lowered:
            return _deep_copy(lowered[key])
    return {"request_options": {}, "session_options": {}}


# ---------------------------------------------------------------------------
# Dynamic payload builders
# ---------------------------------------------------------------------------


def _validate_known_options(
    schema: Mapping[str, Any],
    scope: str,
    values: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    if not isinstance(values, Mapping):
        return {}
    result = validate_model_config(
        schema,
        **{f"{scope}_options": dict(values)},
    )
    if scope == "request":
        return result.request_options
    if scope == "session":
        return result.session_options
    return result.load_options


def build_task_request_payload(
    schema: Mapping[str, Any],
    *,
    text: str = "",
    top_level: Optional[Mapping[str, Any]] = None,
    request_options: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build one ``/v1/tasks/run`` or ``/v1/tasks/stream`` request body."""
    cleaned = _validate_known_options(schema, "request", request_options)
    descriptors = option_map(schema, "request")
    payload: Dict[str, Any] = {}
    if str(text or "").strip() or text == "":
        if text is not None:
            payload["text"] = str(text)
    for key, value in dict(top_level or {}).items():
        if value is None:
            continue
        payload[str(key)] = _deep_copy(value)
    options: Dict[str, Any] = {}
    for key, value in cleaned.items():
        descriptor = descriptors.get(key, {})
        wire_scope = str(descriptor.get("wire_scope") or "request_options")
        if wire_scope == "request_top_level" and key in TOP_LEVEL_TASK_OPTIONS:
            if payload.get(key) is None:
                payload[key] = value
        else:
            options[key] = value
    if options:
        payload["options"] = options
    return payload


def build_speech_request_payload(
    schema: Mapping[str, Any],
    *,
    model_id: str,
    input_text: str,
    voice: Optional[str] = None,
    voice_ref: Optional[Any] = None,
    top_level: Optional[Mapping[str, Any]] = None,
    request_options: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build one ``/v1/audio/speech`` request body dynamically from schema."""
    cleaned = _validate_known_options(schema, "request", request_options)
    descriptors = option_map(schema, "request")
    payload: Dict[str, Any] = {
        "model": str(model_id or schema.get("model_id") or ""),
        "input": str(input_text or ""),
    }
    if voice:
        payload["voice"] = str(voice)
    if voice_ref is not None:
        payload["voice_ref"] = voice_ref
    for key, value in dict(top_level or {}).items():
        if value is None:
            continue
        payload[str(key)] = _deep_copy(value)
    options: Dict[str, Any] = {}
    for key, value in cleaned.items():
        descriptor = descriptors.get(key, {})
        wire_scope = str(descriptor.get("wire_scope") or "request_options")
        if (
            wire_scope == "request_top_level" or key in TOP_LEVEL_SPEECH_OPTIONS
        ) and key in TOP_LEVEL_SPEECH_OPTIONS:
            if payload.get(key) is None:
                payload[key] = value
        elif key == "voice_id":
            if payload.get("voice") is None:
                payload["voice"] = value
        else:
            options[key] = value
    if options:
        payload["options"] = options
    # A model whose direction key is ``instruction`` must receive that exact
    # wire key in options rather than the API's top-level ``instruct`` alias.
    direction_key = str(schema.get("direction_key") or "")
    if direction_key and direction_key != "instruct" and "instruct" in payload:
        value = payload.pop("instruct")
        if direction_key in {str(o.get("key")) for o in schema.get("request_options") or ()}:
            options[direction_key] = value
            payload["options"] = options
    return payload


def build_model_load_payload(
    schema: Mapping[str, Any],
    *,
    model_id: Optional[str] = None,
    path: Optional[str] = None,
    family: Optional[str] = None,
    task: Optional[str] = None,
    mode: Optional[str] = None,
    session_options: Optional[Mapping[str, Any]] = None,
    load_options: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build one ``/v1/models/load`` body, omitting untouched defaults."""
    payload: Dict[str, Any] = {}
    resolved_id = _text(
        model_id or schema.get("variant_id") or schema.get("model_id") or schema.get("family")
    )
    if resolved_id:
        payload["id"] = resolved_id
    if path is not None:
        payload["path"] = str(path)
    resolved_family = _text(family or schema.get("family"))
    if resolved_family:
        payload["family"] = resolved_family
    if task:
        payload["task"] = str(task)
    if mode:
        payload["mode"] = str(mode)
    cleaned_session = _validate_known_options(schema, "session", session_options)
    cleaned_load = _validate_known_options(schema, "load", load_options)
    if cleaned_session:
        payload["session_options"] = cleaned_session
    if cleaned_load:
        payload["load_options"] = cleaned_load
    return payload


def build_model_payloads(
    schema: Mapping[str, Any],
    *,
    model_id: str = "",
    text: str = "",
    voice: Optional[str] = None,
    voice_ref: Optional[Any] = None,
    top_level: Optional[Mapping[str, Any]] = None,
    request_options: Optional[Mapping[str, Any]] = None,
    session_options: Optional[Mapping[str, Any]] = None,
    load_options: Optional[Mapping[str, Any]] = None,
    path: Optional[str] = None,
) -> Dict[str, Any]:
    """Return task, speech and load payloads built from one schema."""
    request = build_task_request_payload(
        schema,
        text=text,
        top_level=top_level,
        request_options=request_options,
    )
    speech = build_speech_request_payload(
        schema,
        model_id=model_id or _text(schema.get("model_id")),
        input_text=text,
        voice=voice,
        voice_ref=voice_ref,
        top_level=top_level,
        request_options=request_options,
    )
    load = build_model_load_payload(
        schema,
        model_id=model_id or _text(schema.get("model_id")),
        path=path,
        session_options=session_options,
        load_options=load_options,
    )
    return {"task": request, "speech": speech, "load": load, "request": request}


# Friendly builder aliases shared by callers and tests.
build_request_payload = build_task_request_payload
build_speech_payload = build_speech_request_payload
build_load_payload = build_model_load_payload
build_payloads = build_model_payloads


class ModelPayloadBuilder:
    """Small facade around the schema-driven payload builder functions."""

    build_request = staticmethod(build_task_request_payload)
    build_task = staticmethod(build_task_request_payload)
    build_speech = staticmethod(build_speech_request_payload)
    build_load = staticmethod(build_model_load_payload)
    build_all = staticmethod(build_model_payloads)
    build_payloads = staticmethod(build_model_payloads)


__all__ = [
    "ABOGEN_HOST_MANAGED_OPTIONS",
    "ADVANCED_KEYS",
    "ConfigValidationResult",
    "JSON_STRING_KEYS",
    "MULTILINE_KEYS",
    "ModelCapabilities",
    "ModelPayloadBuilder",
    "OPTION_PRESETS",
    "OPTION_TYPE_ALIASES",
    "TOP_LEVEL_SPEECH_OPTIONS",
    "TOP_LEVEL_TASK_OPTIONS",
    "VOICE_STYLE_KEYS",
    "build_load_payload",
    "build_model_load_payload",
    "build_model_payloads",
    "build_payloads",
    "build_request_payload",
    "build_speech_payload",
    "build_speech_request_payload",
    "build_task_request_payload",
    "config_schema",
    "extract_model_capabilities",
    "filter_config_options",
    "filter_config_values",
    "humanize_option_label",
    "is_config_option",
    "is_host_managed_option_key",
    "model_config_for",
    "normalize_model_configs",
    "normalize_model_spec_schema",
    "normalize_option_descriptor",
    "normalize_package_descriptor",
    "option_map",
    "validate_model_config",
    "validate_option_value",
]
