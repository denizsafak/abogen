"""Curated audio.cpp TTS catalog and model-spec package discovery.

``abogen/resources/audiocpp_tts_catalog.json`` is the Abogen-owned metadata
layer: display metadata, download sizes, licenses and acceptance gates, and
curated per-variant details. Bundled audio.cpp model specs remain the source
of truth for which model families and GGUF packages exist. At load time every
TTS/voice-design spec family is projected into the catalogue, and any package
missing from the metadata overrides is generated automatically from its spec.
This keeps newly published audio.cpp packages visible without hand-editing a
second allowlist.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from abogen.domain.audiocpp_specs import (
    AudioCppModelSpec,
    bundled_specs_dir,
    env_spec_dirs,
    load_model_specs,
)

_CATALOG_FILENAME = "audiocpp_tts_catalog.json"

#: Packages that are companion components rather than standalone installable
#: TTS variants. Families can also declare ``excluded_packages`` in the JSON.
COMPONENT_PACKAGE_IDS = frozenset(
    {
        "vocos_mel_24khz",
        "auk_qwen_bf16",
        "auk_qwen_q8_0",
        "auk_vae_f32",
    }
)

_POCKET_LANGUAGE_TOKENS: Mapping[str, str] = {
    "english": "en",
    "french": "fr",
    "german": "de",
    "italian": "it",
    "portuguese": "pt",
    "spanish": "es",
    "greek": "el",
}

_PRECISION_LABELS: Mapping[str, Tuple[str, str]] = {
    "orig": ("original", "Original dtype"),
    "original": ("original", "Original dtype"),
    "native": ("original", "Original dtype"),
    "f32": ("F32", "F32"),
    "fp32": ("F32", "F32"),
    "f16": ("F16", "F16"),
    "fp16": ("F16", "F16"),
    "bf16": ("BF16", "BF16"),
    "q8_0": ("Q8_0", "Q8_0"),
    "q6_k": ("Q6_K", "Q6_K"),
    "q5_k_m": ("Q5_K_M", "Q5_K_M"),
    "q5_k": ("Q5_K", "Q5_K"),
    "q5_0": ("Q5_0", "Q5_0"),
    "q4_k_m": ("Q4_K_M", "Q4_K_M"),
    "q4_k": ("Q4_K", "Q4_K"),
    "q4_0": ("Q4_0", "Q4_0"),
    "q3_k_m": ("Q3_K_M", "Q3_K_M"),
    "q3_k": ("Q3_K", "Q3_K"),
    "q2_k": ("Q2_K", "Q2_K"),
    "iq4_xs": ("IQ4_XS", "IQ4_XS"),
    "iq3_xxs": ("IQ3_XXS", "IQ3_XXS"),
    "iq2_s": ("IQ2_S", "IQ2_S"),
}

_QUANT_TOKEN_RE = re.compile(
    r"(?i)(bf16|f16|f32|fp16|fp32|orig|original|native|q[0-9]_[0-9a-z_]+|iq[0-9]_[a-z0-9_]+)"
)


def catalog_path() -> Path:
    """Return the bundled curated audio.cpp TTS catalog path."""
    return Path(__file__).resolve().parents[1] / "resources" / _CATALOG_FILENAME


@lru_cache(maxsize=1)
def load_audiocpp_catalog() -> Dict[str, Any]:
    """Load the bundled catalog JSON (cached immutable snapshot copy)."""
    path = catalog_path()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"families": {}, "package_sizes": {}}
    if not isinstance(payload, dict):
        return {"families": {}, "package_sizes": {}}
    families = payload.get("families")
    if not isinstance(families, dict):
        payload["families"] = {}
    sizes = payload.get("package_sizes")
    if not isinstance(sizes, dict):
        payload["package_sizes"] = {}
    return payload


def catalog_package_sizes() -> Mapping[str, int]:
    """Return precomputed package download sizes from the bundled catalog."""
    raw = load_audiocpp_catalog().get("package_sizes")
    if not isinstance(raw, Mapping):
        return {}
    result: Dict[str, int] = {}
    for key, value in raw.items():
        try:
            result[str(key)] = int(value)
        except (TypeError, ValueError):
            continue
    return result


def _is_gguf_package(package: Mapping[str, Any]) -> bool:
    if str(package.get("format") or "").strip().lower() != "gguf":
        return False
    files = package.get("files")
    if not isinstance(files, Iterable) or isinstance(files, (str, bytes, Mapping)):
        return False
    return any(str(item).strip().lower().endswith(".gguf") for item in files)


def primary_gguf_file(package: Mapping[str, Any]) -> str:
    """Return the primary repository-relative GGUF path for a package."""
    files = package.get("files")
    if not isinstance(files, Iterable) or isinstance(files, (str, bytes, Mapping)):
        return ""
    for item in files:
        text = str(item).strip()
        if text.lower().endswith(".gguf"):
            return text
    return ""


def is_installable_tts_spec(spec: AudioCppModelSpec) -> bool:
    """True for TTS/voice-design families that publish a GGUF package."""
    if not (
        spec.supports_task("tts")
        or (spec.supports_task("design") and not spec.supports_task("s2s"))
    ):
        return False
    return any(_is_gguf_package(package) for package in spec.packages)


def spec_package_files(package: Mapping[str, Any]) -> Tuple[str, ...]:
    files = package.get("files")
    if not isinstance(files, Iterable) or isinstance(files, (str, bytes, Mapping)):
        return ()
    return tuple(str(item).strip() for item in files if str(item).strip())


def package_download_info(
    spec: AudioCppModelSpec, package: Mapping[str, Any]
) -> Tuple[str, Optional[str]]:
    """Resolve repository and optional pinned revision for a spec package."""
    package_defaults = spec.raw.get("package_defaults")
    default_download: Mapping[str, Any] = {}
    if isinstance(package_defaults, Mapping):
        candidate = package_defaults.get("download")
        if isinstance(candidate, Mapping):
            default_download = candidate
    override = package.get("download")
    download = override if isinstance(override, Mapping) else default_download
    repo = str(download.get("repo") or "").strip()
    revision_raw = str(download.get("revision") or "").strip()
    revision = None if revision_raw in {"", "main"} else revision_raw
    return repo, revision


def _precision_to_quant(package: Mapping[str, Any], filename: str = "") -> Tuple[str, str]:
    precision = str(package.get("precision") or "").strip().lower()
    if precision in _PRECISION_LABELS:
        return _PRECISION_LABELS[precision]
    match = _QUANT_TOKEN_RE.search(Path(filename or "").stem)
    if match:
        token = match.group(1).lower()
        if token in _PRECISION_LABELS:
            return _PRECISION_LABELS[token]
        label = token.upper()
        return label, label
    if precision:
        label = precision.upper()
        return label, label
    return "Q8_0", "Q8_0"


def _license_type_slug(name: str) -> str:
    text = str(name or "").strip().lower()
    replacements = (
        ("apache-2.0", "apache-2-0"),
        ("apache 2.0", "apache-2-0"),
        ("gpl-3.0", "gpl-3-0"),
        ("cc-by-nc-sa-4.0", "cc-by-nc-sa-4-0"),
        ("cc-by-nc-nd-4.0", "cc-by-nc-nd-4-0"),
        ("cc-by-nc-4.0", "cc-by-nc-4-0"),
        ("cc-by-4.0", "cc-by-4-0"),
    )
    for needle, value in replacements:
        if needle in text:
            return value
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return slug or "unknown"


def _package_languages(
    family: str,
    package_id: str,
    spec: AudioCppModelSpec,
    fallback: Iterable[str] = (),
) -> Tuple[str, ...]:
    if family == "pocket_tts":
        for token, code in _POCKET_LANGUAGE_TOKENS.items():
            if token in package_id.lower():
                return (code,)
    languages = tuple(str(item).strip() for item in fallback if str(item).strip())
    if languages:
        return languages
    return spec.languages


def _capabilities_for_spec(
    spec: AudioCppModelSpec, family_capabilities: Iterable[str] = ()
) -> Tuple[str, ...]:
    explicit = tuple(str(item).strip() for item in family_capabilities if str(item).strip())
    if explicit:
        return explicit
    values: List[str] = []
    if spec.supports_task("clone"):
        values.append("voice_cloning")
    if spec.supports_task("design"):
        values.append("voice_design")
    if spec.builtin_voice_hint or "voice_cloning" not in values:
        values.append("preset_voices")
    return tuple(dict.fromkeys(values))


def _select_template_variant(
    variants: Iterable[Mapping[str, Any]], package_id: str
) -> Optional[Mapping[str, Any]]:
    """Pick the metadata override that best matches a new package id."""
    package_tokens = {
        token
        for token in re.split(r"[_\-]+", package_id.lower())
        if token and not token.isdigit()
    }
    best: Optional[Mapping[str, Any]] = None
    best_score = (-1, -1)
    for index, variant in enumerate(variants):
        variant_id = str(variant.get("id") or "").lower()
        variant_tokens = {
            token
            for token in re.split(r"[_\-]+", variant_id)
            if token and not token.isdigit()
        }
        shared = len(package_tokens & variant_tokens)
        default_bonus = 1 if bool(variant.get("is_default")) else 0
        score = (shared, default_bonus - index)
        if score > best_score:
            best_score = score
            best = variant
    return best


def _default_variant_task(spec: AudioCppModelSpec) -> str:
    """Pick the audio.cpp task the model must be loaded with.

    Design-only families (for example MOSS-VoiceGenerator) reject a ``tts``
    session and require the voice-design task, while shared families keep
    ``tts`` and select design through request routing/templates.
    """
    if spec.supports_task("tts"):
        return "tts"
    if spec.supports_task("design"):
        return "design"
    return "tts"


def _auto_variant(
    family: str,
    engine_id: str,
    spec: AudioCppModelSpec,
    package: Mapping[str, Any],
    meta: Mapping[str, Any],
    variants: Iterable[Mapping[str, Any]],
    sizes: Mapping[str, int],
) -> Dict[str, Any]:
    """Synthesize a catalogue variant dict from one audio.cpp spec package."""
    package_id = str(package.get("id") or "").strip()
    filename = primary_gguf_file(package)
    template = _select_template_variant(variants, package_id)
    base = dict(template) if template is not None else {}
    repo_id, revision = package_download_info(spec, package)
    files = spec_package_files(package)
    quant, quant_label = _precision_to_quant(package, filename)
    meta_capabilities = meta.get("capabilities")
    capabilities = tuple(base.get("capabilities") or ()) or _capabilities_for_spec(
        spec,
        meta_capabilities if isinstance(meta_capabilities, (list, tuple)) else (),
    )
    languages = _package_languages(
        family,
        package_id,
        spec,
        base.get("languages") if base else meta.get("languages", ()),
    )
    display = str(package.get("display_name") or "").strip()
    fallback_name = str(meta.get("name") or spec.display_name or family).strip()
    name = display or f"{fallback_name} {quant_label}".strip()
    name = re.sub(r"\s*\(\s*recommended\s*\)\s*", " ", name, flags=re.IGNORECASE).strip()
    description = (
        str(package.get("description") or "").strip()
        or str(meta.get("description") or "").strip()
        or spec.description
        or (str(base.get("description") or "").strip() if base else "")
    )
    license_name = str(base.get("license_name") or meta.get("license_name") or "Not stated")
    license_url = str(base.get("license_url") or meta.get("license_url") or "")
    license_commercial = bool(
        base.get("license_commercial", meta.get("license_commercial", False))
    )
    requires_acceptance = bool(
        base.get(
            "requires_license_acceptance",
            meta.get("requires_license_acceptance", False),
        )
    )
    acceptance_key = str(
        base.get("acceptance_key") or meta.get("acceptance_key") or ""
    )
    if requires_acceptance and not acceptance_key:
        acceptance_key = f"{family}:license-2026"
    requires_espeak = bool(
        base.get("requires_espeak")
        or meta.get("requires_espeak")
        or "espeak" in json.dumps(spec.raw, ensure_ascii=False).lower()
    )
    builtin_voices = spec.builtin_voice_hint
    voice_ids = tuple(base.get("voice_ids") or ())
    if not voice_ids and builtin_voices and "preset_voices" in capabilities:
        voice_ids = builtin_voices
    recommended = str((spec.ui or {}).get("recommended_package") or "").strip()
    is_default = bool(
        package.get("default") is True
        or (recommended and package_id == recommended)
    )
    literal_recommended = "(recommended)" in f"{display} {package.get('description', '')}".lower()
    is_recommended = bool(
        package.get("recommended")
        or package.get("is_recommended")
        or literal_recommended
        or is_default
        or (recommended and package_id == recommended)
    )
    streaming = bool(
        base.get("supports_streaming", spec.supports_mode("streaming"))
    )
    model_group = package_id
    size_bytes = int(sizes.get(package_id) or base.get("size_bytes") or 0)
    quality_notes = str(base.get("quality_notes") or "").strip()
    if not quality_notes:
        quality_notes = str(meta.get("description") or spec.description or "").strip()
    quant_label_final = quant_label
    result: Dict[str, Any] = {
        "id": package_id,
        "engine_id": engine_id,
        "name": name,
        "family": family,
        "description": description,
        "repo_id": repo_id,
        "filename": filename,
        "size_bytes": size_bytes,
        "capabilities": list(capabilities),
        "task": _default_variant_task(spec),
        "model_group": model_group,
        "quant": quant,
        "quant_label": quant_label_final,
        "download_patterns": list(files),
        "support_files": [],
        "revision": revision,
        "license_name": license_name,
        "license_url": license_url,
        "license_type": str(
            base.get("license_type") or _license_type_slug(license_name)
        ),
        "license_commercial": license_commercial,
        "requires_license_acceptance": requires_acceptance,
        "acceptance_key": acceptance_key,
        "languages": list(languages),
        "sample_rate": int(base.get("sample_rate") or meta.get("sample_rate") or 24000),
        "voice_ids": list(voice_ids),
        "min_vram_gb": float(base.get("min_vram_gb") or meta.get("min_vram_gb") or 0.0),
        "min_ram_gb": float(base.get("min_ram_gb") or meta.get("min_ram_gb") or 0.0),
        "vram_gb_estimate": float(
            base.get("vram_gb_estimate") or meta.get("vram_gb_estimate") or 0.0
        ),
        "requires_gpu": bool(base.get("requires_gpu", False)),
        "cpu_only": bool(base.get("cpu_only", False)),
        "is_default": is_default,
        "is_recommended": bool(
            base.get("is_recommended", False) or is_recommended
        ),
        "supports_voice_mixer": "voice_blend" in capabilities,
        "supports_cloning": "voice_cloning" in capabilities,
        "requires_ref_transcript": bool(base.get("requires_ref_transcript", False)),
        "supports_voice_design": "voice_design" in capabilities,
        "supports_emotion_tags": bool(base.get("supports_emotion_tags", False)),
        "supports_streaming": streaming,
        "requires_espeak": requires_espeak,
        "supports_seed": bool(base.get("supports_seed", True)),
        "supports_reference_anchor": bool(base.get("supports_reference_anchor", False)),
        "anchor_variant_id": str(base.get("anchor_variant_id") or ""),
        "recommended_anchor_seconds": float(
            base.get("recommended_anchor_seconds") or 15.0
        ),
        "recommended_clone_seconds": list(
            base.get("recommended_clone_seconds") or (6.0, 15.0)
        ),
        "supports_clone_direction": bool(base.get("supports_clone_direction", False)),
        "watermark_note": str(base.get("watermark_note") or ""),
        "platforms": list(base.get("platforms") or ("linux", "windows", "darwin")),
        "architectures": list(base.get("architectures") or ()),
        "quality_notes": quality_notes,
        "load_options": dict(base.get("load_options") or {}),
        "session_options": dict(base.get("session_options") or {}),
        "default_request_options": dict(base.get("default_request_options") or {}),
        "extra_quants": [],
        "community_model": bool(meta.get("community_model", False)),
        "load_directory": bool(base.get("load_directory", False)),
    }
    return result


def _fallback_family_metadata(
    family: str, spec: AudioCppModelSpec
) -> Dict[str, Any]:
    name = spec.display_name or family
    docs = tuple(str(item).strip() for item in (spec.ui or {}).get("docs") or () if str(item).strip())
    docs_url = (
        f"https://github.com/0xShug0/audio.cpp/blob/main/{docs[0]}"
        if docs
        else "https://github.com/0xShug0/audio.cpp"
    )
    tasks = spec.tasks
    requires_espeak = "espeak" in json.dumps(spec.raw, ensure_ascii=False).lower()
    return {
        "engine_id": family,
        "name": name,
        "version": "1.0.0",
        "description": spec.description or f"{name} local speech engine.",
        "help_text": spec.description or f"{name} local speech engine.",
        "author": "audio.cpp",
        "license_name": "Not stated",
        "license_url": "",
        "license_commercial": False,
        "requires_license_acceptance": True,
        "acceptance_key": f"{family}:terms-unreviewed-2026",
        "license_summary": (
            f"{name}: license terms are not recorded in the bundled catalog. "
            "Review the official model card before use."
        ),
        "license_restrictions": [
            "License terms have not been audited for this newly discovered model."
        ],
        "license_source_url": "",
        "license_checked": "",
        "license_use": "Unclear",
        "license_notes": "",
        "model_card_url": "",
        "source_url": "https://github.com/0xShug0/audio.cpp",
        "docs_url": docs_url,
        "community_model": spec.status.lower() == "community",
        "status": spec.status,
        "category": spec.category,
        "tasks": list(tasks),
        "languages": list(spec.languages),
        "capabilities": list(_capabilities_for_spec(spec)),
        "requires_espeak": requires_espeak,
        "has_voice_design": "voice_design" in _capabilities_for_spec(spec),
        "excluded_packages": [],
        "variants": [],
    }


@dataclass(frozen=True)
class AudioCppCatalogFamily:
    """Curated metadata for one audio.cpp TTS family."""

    family: str
    engine_id: str
    name: str
    version: str
    description: str
    help_text: str
    author: str
    license_name: str
    license_url: str
    license_commercial: bool
    requires_license_acceptance: bool
    acceptance_key: str
    license_summary: str
    license_restrictions: Tuple[str, ...]
    model_card_url: str
    source_url: str
    docs_url: str
    community_model: bool
    status: str
    category: str
    tasks: Tuple[str, ...]
    languages: Tuple[str, ...]
    capabilities: Tuple[str, ...]
    requires_espeak: bool
    has_voice_design: bool
    variants: Tuple[Mapping[str, Any], ...]
    excluded_packages: Tuple[str, ...] = ()

    @classmethod
    def from_mapping(
        cls, family_id: str, payload: Mapping[str, Any]
    ) -> "AudioCppCatalogFamily":
        def text(key: str, default: str = "") -> str:
            value = payload.get(key)
            return str(value).strip() if value is not None and str(value).strip() else default

        def strings(key: str) -> Tuple[str, ...]:
            raw = payload.get(key)
            if not isinstance(raw, (list, tuple)):
                return ()
            return tuple(str(item).strip() for item in raw if str(item).strip())

        variants = tuple(
            dict(item)
            for item in (payload.get("variants") or ())
            if isinstance(item, Mapping)
        )
        return cls(
            family=text("family", family_id) or family_id,
            engine_id=text("engine_id", family_id) or family_id,
            name=text("name", family_id),
            version=text("version", "1.0.0"),
            description=text("description"),
            help_text=text("help_text"),
            author=text("author", "audio.cpp"),
            license_name=text("license_name", "Not stated"),
            license_url=text("license_url"),
            license_commercial=bool(payload.get("license_commercial")),
            requires_license_acceptance=bool(payload.get("requires_license_acceptance")),
            acceptance_key=text("acceptance_key"),
            license_summary=text("license_summary"),
            license_restrictions=strings("license_restrictions"),
            model_card_url=text("model_card_url"),
            source_url=text("source_url", "https://github.com/0xShug0/audio.cpp"),
            docs_url=text("docs_url"),
            community_model=bool(payload.get("community_model")),
            status=text("status"),
            category=text("category"),
            tasks=strings("tasks"),
            languages=strings("languages"),
            capabilities=strings("capabilities"),
            requires_espeak=bool(payload.get("requires_espeak")),
            has_voice_design=bool(payload.get("has_voice_design")),
            variants=variants,
            excluded_packages=strings("excluded_packages"),
        )


def _build_family(
    family_id: str,
    spec: AudioCppModelSpec,
    meta: Mapping[str, Any],
    sizes: Mapping[str, int],
) -> AudioCppCatalogFamily:
    engine_id = str(meta.get("engine_id") or family_id).strip() or family_id
    excluded = set(meta.get("excluded_packages") or ()) | COMPONENT_PACKAGE_IDS
    override_variants = tuple(
        dict(item)
        for item in (meta.get("variants") or ())
        if isinstance(item, Mapping)
    )
    by_id = {
        str(item.get("id") or "").strip(): item
        for item in override_variants
        if str(item.get("id") or "").strip()
    }
    by_filename: Dict[str, Mapping[str, Any]] = {}
    for item in override_variants:
        filename = str(item.get("filename") or "").strip()
        if filename:
            by_filename[Path(filename).name.lower()] = item
    variants: List[Mapping[str, Any]] = []
    for package in spec.packages:
        if not _is_gguf_package(package):
            continue
        package_id = str(package.get("id") or "").strip()
        if not package_id or package_id in excluded:
            continue
        primary = primary_gguf_file(package)
        if not primary:
            continue
        override = by_id.get(package_id) or by_filename.get(
            Path(primary).name.lower()
        )
        if override is not None:
            variant = dict(override)
            variant.setdefault("engine_id", engine_id)
            variant.setdefault("family", family_id)
            default_task = _default_variant_task(spec)
            if default_task != "tts":
                variant["task"] = default_task
            else:
                variant.setdefault("task", "tts")
            variant.setdefault("repo_id", package_download_info(spec, package)[0])
            variant.setdefault("download_patterns", list(spec_package_files(package)))
            variant.setdefault("size_bytes", int(sizes.get(package_id) or 0))
            variant.setdefault(
                "license_name", str(meta.get("license_name") or "Not stated")
            )
            variant.setdefault(
                "license_url", str(meta.get("license_url") or "")
            )
            variant.setdefault(
                "license_commercial", bool(meta.get("license_commercial", False))
            )
            variant.setdefault(
                "requires_license_acceptance",
                bool(meta.get("requires_license_acceptance", False)),
            )
            variant.setdefault(
                "acceptance_key", str(meta.get("acceptance_key") or "")
            )
            variant.setdefault(
                "languages",
                list(
                    _package_languages(
                        family_id,
                        package_id,
                        spec,
                        meta.get("languages") or (),
                    )
                ),
            )
            variant.setdefault(
                "capabilities",
                list(_capabilities_for_spec(spec, meta.get("capabilities") or ())),
            )
            variant.setdefault("community_model", bool(meta.get("community_model", False)))
            variant.setdefault(
                "requires_espeak",
                bool(
                    meta.get("requires_espeak")
                    or "espeak" in json.dumps(spec.raw, ensure_ascii=False).lower()
                ),
            )
        else:
            variant = _auto_variant(
                family_id,
                engine_id,
                spec,
                package,
                meta,
                override_variants,
                sizes,
            )
        if variant.get("engine_id") != engine_id:
            variant["engine_id"] = engine_id
        if variant.get("family") != family_id:
            variant["family"] = family_id
        recommended_package = str((spec.ui or {}).get("recommended_package") or "").strip()
        package_id = str(variant.get("id") or "").strip()
        raw_name = str(variant.get("name") or "")
        cleaned_name = re.sub(
            r"\s*\(\s*recommended\s*\)\s*", " ", raw_name, flags=re.IGNORECASE
        ).strip()
        if cleaned_name:
            variant["name"] = cleaned_name
        literal = "(recommended)" in raw_name.lower()
        variant["is_recommended"] = bool(
            variant.get("is_recommended")
            or variant.get("is_default")
            or literal
            or (recommended_package and package_id == recommended_package)
        )
        variants.append(variant)
    if variants and not any(bool(item.get("is_default")) for item in variants):
        first = dict(variants[0])
        first["is_default"] = True
        variants[0] = first
    family_payload = dict(meta)
    family_payload["family"] = family_id
    family_payload["engine_id"] = engine_id
    family_payload["variants"] = variants
    if not family_payload.get("capabilities"):
        family_payload["capabilities"] = list(
            _capabilities_for_spec(
                spec, family_payload.get("capabilities") if isinstance(family_payload.get("capabilities"), (list, tuple)) else ()
            )
        )
    if not family_payload.get("languages"):
        family_payload["languages"] = list(spec.languages)
    if not family_payload.get("tasks"):
        family_payload["tasks"] = list(spec.tasks)
    if "requires_espeak" not in family_payload:
        family_payload["requires_espeak"] = (
            "espeak" in json.dumps(spec.raw, ensure_ascii=False).lower()
        )
    if "has_voice_design" not in family_payload:
        family_payload["has_voice_design"] = "voice_design" in family_payload.get(
            "capabilities", ()
        )
    return AudioCppCatalogFamily.from_mapping(family_id, family_payload)


@lru_cache(maxsize=1)
def catalog_families() -> Dict[str, AudioCppCatalogFamily]:
    """Return catalogued families keyed by audio.cpp family id.

    Each family includes every standalone GGUF package from its model spec:
    curated metadata overrides are applied where present and missing packages
    are discovered and projected automatically.
    """
    raw_payload = load_audiocpp_catalog()
    raw_families = raw_payload.get("families") or {}
    sizes = catalog_package_sizes()
    # Keep the module-level catalog deterministic (bundled specs + explicit
    # env overrides only) so host-synced specs under ~/.config/abogen do not
    # leak into static manifests before runtime/tests configure paths.
    specs = load_model_specs((bundled_specs_dir(), *env_spec_dirs()))
    result: Dict[str, AudioCppCatalogFamily] = {}
    for family_id, spec in specs.items():
        if not is_installable_tts_spec(spec):
            continue
        meta = raw_families.get(family_id)
        if not isinstance(meta, Mapping):
            meta = _fallback_family_metadata(family_id, spec)
        result[family_id] = _build_family(family_id, spec, meta, sizes)
    # Preserve catalog families whose specs were absent from a minimal
    # operator override directory as long as their spec exists there? No:
    # bundled specs are always loaded first, so this only handles empty test
    # directories where the bundled snapshot is missing (unusual).
    if not result and isinstance(raw_families, Mapping):
        for family_id, payload in raw_families.items():
            if isinstance(payload, Mapping):
                result[str(family_id)] = AudioCppCatalogFamily.from_mapping(
                    str(family_id), payload
                )
    return result


def get_catalog_family(engine_or_family_id: str) -> Optional[AudioCppCatalogFamily]:
    key = str(engine_or_family_id or "").strip().lower()
    if not key:
        return None
    families = catalog_families()
    for family_id, family in families.items():
        if family_id.lower() == key:
            return family
    for family in families.values():
        if family.engine_id.lower() == key:
            return family
    return None


def catalog_engine_ids() -> Tuple[str, ...]:
    return tuple(
        dict.fromkeys(family.engine_id for family in catalog_families().values())
    )


__all__ = [
    "AudioCppCatalogFamily",
    "COMPONENT_PACKAGE_IDS",
    "catalog_engine_ids",
    "catalog_families",
    "catalog_package_sizes",
    "catalog_path",
    "get_catalog_family",
    "is_installable_tts_spec",
    "load_audiocpp_catalog",
    "package_download_info",
    "primary_gguf_file",
    "spec_package_files",
]
