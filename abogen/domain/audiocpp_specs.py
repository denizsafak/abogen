"""Typed reader for audio.cpp model specification JSON.

audio.cpp describes each model family in ``model_specs/<family>.json`` and can
serve the resolved spec from ``GET /v1/models?include_spec=true``. The spec
carries the display metadata, languages, tasks, capabilities, request/session
options, package list and UI metadata (including built-in voice IDs) that the
runtime understands.

This module is pure data parsing so the application layer can load bundled or
server-provided specs and project them into Abogen manifests without importing
or executing any audio.cpp code.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence, Tuple

SPECS_ENV = "ABOGEN_AUDIOCPP_SPECS_DIR"


def bundled_specs_dir() -> Path:
    """Return the audio.cpp model-spec snapshot bundled with Abogen."""
    return (
        Path(__file__).resolve().parents[1]
        / "resources"
        / "audiocpp_model_specs"
    )


def env_spec_dirs() -> Tuple[Path, ...]:
    """Return directories configured through ``ABOGEN_AUDIOCPP_SPECS_DIR``."""
    raw = os.environ.get(SPECS_ENV, "").strip()
    if not raw:
        return ()
    result: list[Path] = []
    for item in raw.split(os.pathsep):
        text = item.strip()
        if text:
            result.append(Path(text).expanduser())
    return tuple(result)


def synced_specs_dir() -> Path:
    """Return the per-user directory refreshed from an installed audio.cpp."""
    from abogen.domain.path_utils import resolve_settings_dir

    return Path(resolve_settings_dir()).expanduser() / "audiocpp_model_specs"


def configured_spec_dirs() -> Tuple[Path, ...]:
    """Return spec directories in load order: bundled, synced, then env."""
    return (bundled_specs_dir(), synced_specs_dir(), *env_spec_dirs())


def load_model_specs_with_sources(
    spec_dirs: Optional[Sequence[Path | str]] = None,
) -> Tuple[Dict[str, "AudioCppModelSpec"], Dict[str, str]]:
    """Load every JSON model spec once and return ``(specs_by_family, source_paths)``.

    Later directories override earlier ones, so an operator can point
    ``ABOGEN_AUDIOCPP_SPECS_DIR`` at a newer audio.cpp ``model_specs`` folder.
    """
    directories = (
        tuple(Path(item).expanduser() for item in spec_dirs)
        if spec_dirs is not None
        else configured_spec_dirs()
    )
    specs: Dict[str, "AudioCppModelSpec"] = {}
    sources: Dict[str, str] = {}
    raw_by_family: Dict[str, Mapping[str, Any]] = {}
    for directory in directories:
        if not directory.exists():
            continue
        if directory.is_file():
            files = (directory,) if directory.suffix.lower() == ".json" else ()
        else:
            files = tuple(sorted(directory.glob("*.json")))
        for path in files:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(payload, Mapping):
                continue
            family = str(payload.get("family") or "").strip()
            baseline = raw_by_family.get(family) if family else None
            merged_payload = (
                merge_spec_payloads(payload, baseline)
                if baseline is not None
                else dict(payload)
            )
            parsed = AudioCppModelSpec.from_mapping(merged_payload)
            if parsed is not None:
                raw_by_family[parsed.family] = dict(merged_payload)
                specs[parsed.family] = parsed
                sources[parsed.family] = str(path)
    return specs, sources


def load_model_specs(
    spec_dirs: Optional[Sequence[Path | str]] = None,
) -> Dict[str, "AudioCppModelSpec"]:
    """Load every JSON model spec from ``spec_dirs`` keyed by family."""
    specs, _sources = load_model_specs_with_sources(spec_dirs)
    return specs


def _text(value: Any, default: str = "") -> str:
    text = str(value or "").strip()
    return text or default


def _strings(value: Any) -> Tuple[str, ...]:
    if not isinstance(value, Iterable) or isinstance(value, (str, bytes, Mapping)):
        return ()
    result: list[str] = []
    for item in value:
        text = _text(item)
        if text:
            result.append(text)
    return tuple(result)


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _option_mappings(value: Any) -> Tuple[Mapping[str, Any], ...]:
    if not isinstance(value, Iterable) or isinstance(value, (str, bytes, Mapping)):
        return ()
    return tuple(
        dict(item) for item in value if isinstance(item, Mapping)
    )


@dataclass(frozen=True)
class AudioCppModelSpec:
    """Normalized view of one audio.cpp model-family specification."""

    family: str
    schema_version: int = 1
    display_name: str = ""
    description: str = ""
    category: str = ""
    status: str = ""
    tasks: Tuple[str, ...] = ()
    modes: Tuple[str, ...] = ()
    languages: Tuple[str, ...] = ()
    runtime_tags: Tuple[str, ...] = ()
    capabilities: Mapping[str, Tuple[str, ...]] = field(default_factory=dict)
    request_options: Tuple[Mapping[str, Any], ...] = ()
    session_options: Tuple[Mapping[str, Any], ...] = ()
    load_options: Tuple[Mapping[str, Any], ...] = ()
    ui: Mapping[str, Any] = field(default_factory=dict)
    packages: Tuple[Mapping[str, Any], ...] = ()
    raw: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(
        cls, payload: Mapping[str, Any]
    ) -> Optional["AudioCppModelSpec"]:
        """Parse one spec mapping, returning ``None`` when no family is present."""
        if not isinstance(payload, Mapping):
            return None
        family = _text(payload.get("family"))
        if not family:
            return None
        options = _mapping(payload.get("options"))
        runtime = _mapping(payload.get("runtime"))
        raw_caps = _mapping(payload.get("capabilities"))
        capabilities: dict[str, Tuple[str, ...]] = {}
        for key, values in raw_caps.items():
            if isinstance(values, str):
                capabilities[str(key)] = (values,)
            elif isinstance(values, Iterable) and not isinstance(values, (bytes, Mapping)):
                capabilities[str(key)] = _strings(values)
        try:
            schema_version = int(payload.get("schema_version") or 1)
        except (TypeError, ValueError):
            schema_version = 1
        return cls(
            family=family,
            schema_version=schema_version,
            display_name=_text(payload.get("display_name")),
            description=_text(payload.get("description")),
            category=_text(payload.get("category")),
            status=_text(payload.get("status")),
            tasks=_strings(payload.get("tasks")),
            modes=_strings(payload.get("modes")),
            languages=_strings(payload.get("languages")),
            runtime_tags=_strings(runtime.get("tags")),
            capabilities=capabilities,
            request_options=_option_mappings(options.get("request")),
            session_options=_option_mappings(options.get("session")),
            load_options=_option_mappings(options.get("load")),
            ui=dict(_mapping(payload.get("ui"))),
            packages=tuple(
                dict(item)
                for item in (payload.get("packages") or ())
                if isinstance(item, Mapping)
            ),
            raw=dict(payload),
        )

    def request_option(self, name: str) -> Optional[Mapping[str, Any]]:
        target = _text(name).lower()
        for option in self.request_options:
            if _text(option.get("name")).lower() == target:
                return option
        return None

    def request_option_names(self) -> Tuple[str, ...]:
        return tuple(
            name
            for name in (_text(option.get("name")) for option in self.request_options)
            if name
        )

    def option_values(self, name: str) -> Tuple[str, ...]:
        option = self.request_option(name)
        if option is None:
            return ()
        return _strings(option.get("values"))

    @property
    def builtin_voices(self) -> Tuple[str, ...]:
        """Built-in voice IDs declared in ``ui.builtin_voices``."""
        return _strings(self.ui.get("builtin_voices"))

    @property
    def default_voice(self) -> str:
        return _text(self.ui.get("default_voice"))

    @property
    def builtin_voice_hint(self) -> Tuple[str, ...]:
        """Return built-in voice IDs from UI metadata or a ``voice_id`` enum.

        Some families publish their preset speakers only as a request-option
        enum. Families with a large multi-package enum usually provide the
        preferred default package list under ``ui.builtin_voices``; that takes
        precedence here.
        """
        voices = self.builtin_voices
        if voices:
            return voices
        return self.option_values("voice_id")

    def supports_task(self, task: str) -> bool:
        return _text(task).lower() in {item.lower() for item in self.tasks}

    def supports_mode(self, mode: str) -> bool:
        return _text(mode).lower() in {item.lower() for item in self.modes}

    def capability_names(self) -> Tuple[str, ...]:
        names: list[str] = []
        for values in self.capabilities.values():
            for value in values:
                if value not in names:
                    names.append(value)
        return tuple(names)

    def has_builtin_voices(self) -> bool:
        if self.builtin_voice_hint:
            return True
        return any(
            "built_in_voices" in values or "builtin_voices" in values
            for values in self.capabilities.values()
        )


def _merge_named_items(primary: Any, baseline: Any) -> list[Any]:
    result: list[Any] = []
    seen: set[str] = set()
    for source in (primary, baseline):
        if not isinstance(source, (list, tuple)):
            continue
        for item in source:
            if isinstance(item, Mapping):
                raw_key = item.get("id") or item.get("name")
                key = (
                    str(raw_key)
                    if raw_key not in (None, "")
                    else json.dumps(item, sort_keys=True, default=str)
                )
            else:
                key = json.dumps(item, sort_keys=True, default=str)
            if key in seen:
                continue
            seen.add(key)
            result.append(dict(item) if isinstance(item, Mapping) else item)
    return result


def merge_spec_payloads(
    runtime_payload: Mapping[str, Any],
    baseline_payload: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    """Merge a runtime spec with bundled curated data.

    Runtime audio.cpp specs are authoritative for existing values, but a
    release archive may lag behind the curated snapshot bundled with Abogen.
    Missing packages, languages, capabilities, tasks/modes and option
    descriptors from the baseline are preserved instead of shadowing curated
    variants such as the multilingual Kokoro package.
    """
    merged: Dict[str, Any] = dict(runtime_payload)
    if not isinstance(baseline_payload, Mapping):
        return merged
    baseline = baseline_payload
    for key in ("packages", "languages", "tasks", "modes"):
        if isinstance(merged.get(key), (list, tuple)) or isinstance(
            baseline.get(key), (list, tuple)
        ):
            merged[key] = _merge_named_items(merged.get(key), baseline.get(key))
    runtime_options = (
        dict(merged.get("options") or {})
        if isinstance(merged.get("options"), Mapping)
        else {}
    )
    baseline_options = (
        baseline.get("options")
        if isinstance(baseline.get("options"), Mapping)
        else {}
    )
    for section in ("request", "session", "load"):
        if isinstance(runtime_options.get(section), (list, tuple)) or isinstance(
            baseline_options.get(section), (list, tuple)
        ):
            runtime_options[section] = _merge_named_items(
                runtime_options.get(section), baseline_options.get(section)
            )
    if runtime_options:
        merged["options"] = runtime_options
    runtime_caps = (
        dict(merged.get("capabilities") or {})
        if isinstance(merged.get("capabilities"), Mapping)
        else {}
    )
    baseline_caps = (
        baseline.get("capabilities")
        if isinstance(baseline.get("capabilities"), Mapping)
        else {}
    )
    for key, value in baseline_caps.items():
        if key not in runtime_caps:
            runtime_caps[key] = value
        elif isinstance(runtime_caps[key], (list, tuple)) and isinstance(
            value, (list, tuple)
        ):
            runtime_caps[key] = _merge_named_items(runtime_caps[key], value)
    if runtime_caps:
        merged["capabilities"] = runtime_caps
    package_defaults = (
        dict(baseline.get("package_defaults") or {})
        if isinstance(baseline.get("package_defaults"), Mapping)
        else {}
    )
    if isinstance(merged.get("package_defaults"), Mapping):
        package_defaults.update(dict(merged["package_defaults"]))
    if package_defaults:
        merged["package_defaults"] = package_defaults
    return merged


def parse_model_spec(payload: Mapping[str, Any]) -> Optional[AudioCppModelSpec]:
    return AudioCppModelSpec.from_mapping(payload)


# ---------------------------------------------------------------------------
# Declarative per-family runtime & payload rules
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FamilyRule:
    """Compact runtime and request-shaping contract for one audio.cpp family."""

    ref_text: str = "none"  # "none" | "optional" | "required"
    ref_fallback_options: Mapping[str, Any] = field(default_factory=dict)
    instruct_options: Mapping[str, Any] = field(default_factory=dict)
    language_in_options: bool = False
    language_map: Mapping[str, str] = field(default_factory=dict)
    omit_language: bool = False
    speaker_label_prefix: str = ""
    espeak_mode: str = "none"  # "none" | "env" | "session"
    default_session_options: Mapping[str, Any] = field(default_factory=dict)
    low_memory_session_options: Mapping[str, Any] = field(default_factory=dict)
    ref_min_seconds: float = 3.2
    ref_max_seconds: float = 10.0


_FIREREDTTS3_LANGUAGES: Mapping[str, str] = {
    "zh": "Chinese",
    "en": "English",
    "yue": "Cantonese",
    "ja": "Japanese",
    "ko": "Korean",
    "es": "Spanish",
    "fr": "French",
    "ru": "Russian",
    "ar": "Arabic",
    "tr": "Turkish",
    "id": "Indonesian",
    "pt": "Portuguese",
    "it": "Italian",
    "nl": "Dutch",
    "vi": "Vietnamese",
    "de": "German",
    "uk": "Ukrainian",
    "th": "Thai",
    "pl": "Polish",
    "ro": "Romanian",
    "el": "Greek",
    "cs": "Czech",
    "fi": "Finnish",
    "hi": "Hindi",
}

_KOKORO_LANGUAGES: Mapping[str, str] = {
    "en": "en-us",
    "en-us": "en-us",
    "en-gb": "en-gb",
    "es": "es",
    "fr": "fr-fr",
    "fr-fr": "fr-fr",
    "hi": "hi",
    "it": "it",
    "ja": "ja",
    "pt": "pt-br",
    "pt-br": "pt-br",
    "zh": "zh",
    "zh-cn": "zh",
}

FAMILY_RULES: Mapping[str, FamilyRule] = {
    "breeze_tts": FamilyRule(ref_text="required"),
    "chotu_tts": FamilyRule(
        espeak_mode="env",
        language_map={"en": "en", "en-us": "en-us", "en-gb": "en-gb"},
    ),
    "cosyvoice3": FamilyRule(
        ref_text="required",
        ref_fallback_options={"template_name": "cross_lingual"},
        instruct_options={"template_name": "instruct"},
    ),
    "dots_tts": FamilyRule(ref_text="optional"),
    "dramabox": FamilyRule(
        low_memory_session_options={"dramabox.mem_saver": True},
    ),
    "firered_audio": FamilyRule(ref_text="required"),
    "fireredtts3": FamilyRule(
        ref_text="required",
        language_map=_FIREREDTTS3_LANGUAGES,
    ),
    "fish_audio": FamilyRule(ref_text="required"),
    "higgs_audio_tts": FamilyRule(
        ref_text="optional",
        default_session_options={"higgs_audio_tts.reference_prefill_mode": "exact"},
    ),
    "index_tts2": FamilyRule(language_in_options=True),
    "irodori_tts_v5": FamilyRule(
        language_map={"ja": "ja"},
    ),
    "inflect_v2": FamilyRule(espeak_mode="session"),
    "kale_tts": FamilyRule(espeak_mode="session", language_map={"en": "en-us"}),
    "kitten_tts": FamilyRule(espeak_mode="session"),
    "kokoro_tts": FamilyRule(
        espeak_mode="env",
        language_map=_KOKORO_LANGUAGES,
    ),
    "kugelaudio": FamilyRule(omit_language=True),
    "m5_tts": FamilyRule(ref_text="required"),
    "magpie_tts": FamilyRule(
        language_map={"ar": "ar-MSA", "pt": "pt-BR"},
    ),
    "miotts": FamilyRule(omit_language=True),
    "moss_tts_local": FamilyRule(omit_language=True),
    "moss_tts_nano": FamilyRule(ref_text="optional", omit_language=True),
    "moss_voicegen": FamilyRule(
        language_map={"en": "English", "zh": "Chinese"},
    ),
    "piper_tts": FamilyRule(espeak_mode="session"),
    "qwen3_tts": FamilyRule(
        ref_text="required",
        ref_fallback_options={"x_vector_only_mode": True},
    ),
    "reverb": FamilyRule(ref_text="required"),
    "sanotts": FamilyRule(espeak_mode="session"),
    "vibevoice": FamilyRule(
        omit_language=True,
        speaker_label_prefix="Speaker 1: ",
    ),
    "voxcpm2": FamilyRule(ref_text="optional"),
    "voxmel_tts": FamilyRule(ref_text="required", omit_language=True),
    "zipvoice": FamilyRule(
        espeak_mode="session",
        language_map={"en": "en-us"},
    ),
    "zonos3": FamilyRule(
        language_map={"en": "en_us"},
    ),
}

_DEFAULT_FAMILY_RULE = FamilyRule()


def family_rule_for(
    family: str,
    spec: Optional[AudioCppModelSpec] = None,
) -> FamilyRule:
    """Return the effective :class:`FamilyRule` for ``family``.

    Merges static family quirks with spec-declared capabilities (such as
    ``espeak_data_path`` and ``mem_saver`` session options).
    """
    key = str(family or "").strip().lower()
    base = FAMILY_RULES.get(key, _DEFAULT_FAMILY_RULE)
    if spec is None:
        return base
    session_names = {
        str(opt.get("name") or "").strip().lower()
        for opt in (spec.session_options or ())
        if isinstance(opt, Mapping)
    }
    espeak_mode = base.espeak_mode
    if espeak_mode == "none" and (
        "espeak_data_path" in session_names or "espeak_library_path" in session_names
    ):
        espeak_mode = "session"
    low_mem = dict(base.low_memory_session_options)
    if not low_mem and "mem_saver" in session_names and key:
        low_mem[f"{key}.mem_saver"] = True
    if espeak_mode == base.espeak_mode and low_mem == dict(base.low_memory_session_options):
        return base
    return FamilyRule(
        ref_text=base.ref_text,
        ref_fallback_options=base.ref_fallback_options,
        instruct_options=base.instruct_options,
        language_in_options=base.language_in_options,
        language_map=base.language_map,
        omit_language=base.omit_language,
        speaker_label_prefix=base.speaker_label_prefix,
        espeak_mode=espeak_mode,
        default_session_options=base.default_session_options,
        low_memory_session_options=low_mem,
        ref_min_seconds=base.ref_min_seconds,
        ref_max_seconds=base.ref_max_seconds,
    )


def map_family_language(
    family: str,
    language: Any,
    spec: Optional[AudioCppModelSpec] = None,
) -> str:
    """Normalize an Abogen language enum/code to the family's expected wire value."""
    raw = str(getattr(language, "value", language) or "").strip()
    if not raw or raw.lower() in {"na", "auto", "multilingual"}:
        return ""
    rule = family_rule_for(family, spec)
    if rule.omit_language:
        return ""
    normalized = raw.lower().replace("_", "-")
    base = normalized.split("-", 1)[0]
    if rule.language_map:
        if normalized in rule.language_map:
            return rule.language_map[normalized]
        if base in rule.language_map:
            return rule.language_map[base]
    return base


def espeak_required_families() -> Tuple[str, ...]:
    """Return family ids whose runtime policy requires eSpeak NG."""
    return tuple(
        sorted(family for family, rule in FAMILY_RULES.items() if rule.espeak_mode != "none")
    )


__all__ = [
    "AudioCppModelSpec",
    "FAMILY_RULES",
    "FamilyRule",
    "SPECS_ENV",
    "bundled_specs_dir",
    "configured_spec_dirs",
    "env_spec_dirs",
    "espeak_required_families",
    "family_rule_for",
    "load_model_specs",
    "load_model_specs_with_sources",
    "map_family_language",
    "merge_spec_payloads",
    "parse_model_spec",
    "synced_specs_dir",
]
