"""Capability-aware variant selection.

Every feature asks for a capability, never for an engine's "active model".
This is the one place that decides which weights a clone, a design or a
narration request may load. The check runs before any runtime or weights are
touched.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

from abogen.domain.languages import language_base_key
from abogen.domain.path_utils import is_path_within
from abogen.domain.engine_manifest import (
    CAPABILITY_PRESET_VOICES,
    CAPABILITY_VOICE_BLEND,
    CAPABILITY_VOICE_CLONING,
    CAPABILITY_VOICE_DESIGN,
    EngineManifest,
    VariantManifest,
    default_variant,
    get_engine,
    get_variant,
    variant_supports,
)


class InvalidModelPathError(ValueError):
    """Raised when a caller supplies a local model path outside allowed roots."""


class CapabilityUnavailableError(RuntimeError):
    """Raised when no installed variant can perform a capability."""

    def __init__(
        self,
        *,
        engine_id: str,
        engine_name: str,
        capability: str,
        required_variants: Iterable[VariantManifest] = (),
        installed: bool = False,
        language: str = "",
        runtime_update_required: bool = False,
    ) -> None:
        self.engine_id = engine_id
        self.engine_name = engine_name
        self.capability = capability
        self.language = language
        self.required_variant_ids = [v.id for v in required_variants]
        self.runtime_update_required = bool(runtime_update_required)
        readable = capability.replace("_", " ")
        if self.runtime_update_required:
            if language:
                message = (
                    f"{engine_name} needs an audio.cpp runtime that supports "
                    f"{_language_label(language)} for the installed weights. "
                    "Update or repair the audio.cpp runtime from Models to use "
                    "this feature."
                )
            else:
                message = (
                    f"{engine_name} needs an audio.cpp runtime that supports "
                    f"{readable} for the installed weights. Update or repair "
                    "the audio.cpp runtime from Models to use this feature."
                )
        elif self.required_variant_ids:
            names = ", ".join(self.required_variant_ids)
            if language:
                message = (
                    f"{engine_name} cannot speak {_language_label(language)} "
                    "with the installed weights. "
                    f"Install {names} from Models to use this feature."
                )
            else:
                message = (
                    f"{engine_name} cannot {readable} with the installed weights. "
                    f"Install {names} from Models to use this feature."
                )
        else:
            if language:
                message = (
                    f"{engine_name} does not support "
                    f"{_language_label(language)}."
                )
            else:
                message = f"{engine_name} does not support {readable}."
        self.installed_any = installed
        super().__init__(message)


def _language_label(code: str) -> str:
    raw = str(code or "").strip()
    if not raw:
        return ""
    try:
        from abogen.domain.enums import Language

        return Language.from_str(raw).display_name
    except Exception:
        return raw


def _normalized_language_key(language: Any) -> str:
    """Return the base language key for a Language value or code string."""
    if language is None:
        return ""
    raw = getattr(language, "value", language)
    key = language_base_key(raw)
    return "" if key == "na" else key


def variant_supports_language(variant: VariantManifest, language: Any) -> bool:
    """True when a variant advertises ``language`` or has no language metadata."""
    key = _normalized_language_key(language)
    if not key:
        return True
    declared = {
        language_base_key(getattr(code, "value", code))
        for code in (variant.languages or ())
    }
    declared.discard("")
    declared.discard("na")
    if not declared:
        return True
    return key in declared


def _language_aware_candidates(
    candidates: Tuple[VariantManifest, ...],
    language: Any,
) -> Tuple[Tuple[VariantManifest, ...], str]:
    key = _normalized_language_key(language)
    if not key or not candidates:
        return candidates, ""
    matching = tuple(
        variant for variant in candidates if variant_supports_language(variant, key)
    )
    if matching:
        return matching, key
    # Kokoro Japanese has a guaranteed client-side supplied-phoneme fallback
    # when neither the multilingual package nor a native UniDic build is
    # available, so any installed Kokoro preset/clone weights can still run.
    if key == "ja" and any(
        str(getattr(variant, "family", "") or "") == "kokoro_tts"
        for variant in candidates
    ):
        return candidates, key
    # The engine family does not declare this language at all. Leave the
    # capability decision to the normal path so the engine reports its own
    # unsupported-language error instead of asking for unrelated weights.
    return candidates, ""


@dataclass(frozen=True)
class VariantSelection:
    """The exact weights selected for a feature."""

    engine: EngineManifest
    variant: VariantManifest
    capability: str
    path: Path

    def to_dict(self) -> Dict[str, Any]:
        return {
            "engine_id": self.engine.id,
            "engine_name": self.engine.name,
            "variant_id": self.variant.id,
            "variant_name": self.variant.name,
            "capability": self.capability,
            "installed_path": str(self.path),
        }


def voice_capability(voice_key: str) -> str:
    """Return the capability implied by a saved voice id.

    Cloned voices (``clone:...``) need cloning weights. Designed voices
    (``design:...``) need design weights. Every other voice is a preset voice.
    """
    raw = str(voice_key or "").strip().lower()
    if raw.startswith("clone:"):
        return CAPABILITY_VOICE_CLONING
    if raw.startswith("design:"):
        return CAPABILITY_VOICE_DESIGN
    if "(" in raw or "+" in raw:
        return CAPABILITY_VOICE_BLEND
    return CAPABILITY_PRESET_VOICES


_PATH_CACHE_LOCK = threading.RLock()
_PATH_CACHE: Dict[Tuple[int, int, str], Path] = {}


def _load_runtime_settings() -> Mapping[str, Any]:
    try:
        from abogen.domain.settings_core import load_settings

        settings = load_settings() or {}
        return settings if isinstance(settings, Mapping) else {}
    except Exception:
        return {}


def _preferences_from(settings: Mapping[str, Any]) -> Mapping[str, Any]:
    prefs = settings.get("engine_variant_preferences")
    return prefs if isinstance(prefs, Mapping) else {}


def _settings_preferences() -> Mapping[str, Any]:
    return _preferences_from(_load_runtime_settings())


def _record_path(variant_id: str) -> Optional[Path]:
    """Return the recorded path only when the record still verifies.

    A broken or unavailable record must never hand a path to a loader: the
    recorded path may exist while files are missing, truncated or on an
    unplugged drive. Returning ``None`` lets resolution raise the structured
    error instead of loading a half-broken checkpoint. Positive results are
    cached per store revision so per-sentence resolution does not re-stat each
    installed file; the store clears the revision on every install, remove,
    verify, move or folder switch.
    """
    from .model_store import (
        INSTALL_STATE_BROKEN,
        INSTALL_STATE_UNAVAILABLE,
        get_model_store,
    )

    store = get_model_store()
    revision = getattr(store, "cache_revision", None)
    cache_key: Optional[Tuple[int, int, str]] = None
    if revision is not None:
        cache_key = (id(store), int(revision), variant_id)
        with _PATH_CACHE_LOCK:
            cached = _PATH_CACHE.get(cache_key)
        if cached is not None:
            if cached.exists():
                return cached
            with _PATH_CACHE_LOCK:
                _PATH_CACHE.pop(cache_key, None)
    record = store.get_record(variant_id)
    if record is None:
        return None
    state = store.state_for_record(record)
    if (
        state.state in {INSTALL_STATE_BROKEN, INSTALL_STATE_UNAVAILABLE}
        or not state.installed
    ):
        return None
    path = Path(record.installed_path)
    if not path.exists():
        return None
    if cache_key is not None:
        with _PATH_CACHE_LOCK:
            # Keep the tiny cache bounded when tests create many stores.
            if len(_PATH_CACHE) > 512:
                _PATH_CACHE.clear()
            _PATH_CACHE[cache_key] = path
    return path


def _installed_variant(engine: EngineManifest, variant: VariantManifest) -> Optional[Path]:
    from .model_store import get_model_store

    state = get_model_store().state_for(engine, variant)
    if not state.installed:
        return None
    path = Path(state.installed_path)
    return path if path.exists() else None


def _runtime_blocks_variant(variant: VariantManifest) -> bool:
    """True when the installed runtime explicitly lacks this variant family."""
    family = str(getattr(variant, "family", "") or "").strip()
    if not family:
        return False
    try:
        from .audiocpp_manager import get_audiocpp_manager

        return get_audiocpp_manager().family_supported(family) is False
    except Exception:
        return False


def resolve_variant_for_capability(
    engine_id: str,
    capability: str,
    *,
    preferences: Optional[Mapping[str, Any]] = None,
    allow_any_installed: bool = True,
    language: Any = None,
) -> VariantSelection:
    """Select installed weights that provide ``capability``.

    Raises:
        CapabilityUnavailableError: no installed variant provides the
            capability. The error lists the variant(s) to install. It is raised
            before any model loading starts.
    """
    engine = get_engine(engine_id)
    if engine is None:
        raise CapabilityUnavailableError(
            engine_id=engine_id,
            engine_name=engine_id,
            capability=capability,
        )

    candidates = tuple(v for v in engine.variants if variant_supports(v, capability))
    if not candidates:
        raise CapabilityUnavailableError(
            engine_id=engine.id,
            engine_name=engine.name,
            capability=capability,
        )
    candidates, language_key = _language_aware_candidates(candidates, language)

    settings = _load_runtime_settings()
    prefs = (
        preferences
        if preferences is not None
        else _preferences_from(settings)
    )
    preferred = ""
    if isinstance(prefs, Mapping):
        engine_prefs = prefs.get(engine.id)
        if isinstance(engine_prefs, Mapping):
            preferred = str(engine_prefs.get(capability) or "").strip()

    ordered: list[VariantManifest] = []
    if preferred:
        match = next((v for v in candidates if v.id == preferred), None)
        if match is not None:
            ordered.append(match)
    default = default_variant(engine.id)
    if default is not None and default in candidates and default not in ordered:
        ordered.append(default)
    for variant in candidates:
        if variant not in ordered:
            ordered.append(variant)

    usable = [variant for variant in ordered if not _runtime_blocks_variant(variant)]
    if ordered and not usable:
        installed_any = any(
            _installed_variant(engine, variant) is not None for variant in ordered
        )
        raise CapabilityUnavailableError(
            engine_id=engine.id,
            engine_name=engine.name,
            capability=capability,
            required_variants=candidates,
            installed=installed_any,
            language=language_key,
            runtime_update_required=True,
        )

    for variant in usable:
        path = _record_path(variant.id)
        if path is None:
            path = _installed_variant(engine, variant)
        if path is not None:
            return VariantSelection(
                engine=engine,
                variant=variant,
                capability=capability,
                path=path,
            )

    installed_any = any(
        _installed_variant(engine, variant) is not None for variant in usable
    )
    raise CapabilityUnavailableError(
        engine_id=engine.id,
        engine_name=engine.name,
        capability=capability,
        required_variants=candidates,
        installed=installed_any,
        language=language_key,
    )


def _installed_selection(
    engine: EngineManifest,
    variant: VariantManifest,
    capability: str,
) -> Optional[VariantSelection]:
    """Return a selection for ``variant`` when it is installed locally."""
    if _runtime_blocks_variant(variant):
        return None
    path = _record_path(variant.id)
    if path is None:
        path = _installed_variant(engine, variant)
    if path is None:
        return None
    return VariantSelection(
        engine=engine,
        variant=variant,
        capability=capability,
        path=path,
    )


def _installed_variant_by_id(
    engine: EngineManifest, variant_id: str
) -> Optional[VariantManifest]:
    raw = str(variant_id or "").strip()
    if not raw:
        return None
    return engine.variant(raw)


def _designed_voice_record(voice_spec: str) -> Any:
    """Look up a designed voice without making the module mandatory."""
    raw = str(voice_spec or "").strip()
    if not raw.lower().startswith("design:"):
        return None
    try:
        from abogen.domain.designed_voices import get_designed_voice

        return get_designed_voice(raw)
    except Exception:
        return None


_ANCHOR_AUDIO_ATTRS = (
    "anchor_audio_path",
    "anchor_audio",
    "anchor_path",
    "reference_audio_path",
    "audio_path",
)


def _anchor_audio_available(record: Any) -> bool:
    """True when the locked anchor sample referenced by a record exists."""
    record_id = str(getattr(record, "id", "") or "").strip()
    if record_id:
        try:
            from abogen.domain.designed_voices import get_designed_voice_anchor_path

            return get_designed_voice_anchor_path(record_id) is not None
        except Exception:
            return False
    for attr in _ANCHOR_AUDIO_ATTRS:
        raw = getattr(record, attr, "")
        if isinstance(raw, str) and raw.strip():
            try:
                return Path(raw).expanduser().exists()
            except OSError:
                return False
    return False


def _infer_kokoro_voice_language(
    voice_spec: str,
    capability: str,
) -> str:
    if capability not in {CAPABILITY_PRESET_VOICES, CAPABILITY_VOICE_BLEND}:
        return ""
    raw = str(voice_spec or "").strip()
    if not raw or raw.lower().startswith(("design:", "clone:", "profile:")):
        return ""
    try:
        from abogen.domain.voice_mixer import expression_language

        return _normalized_language_key(expression_language(raw))
    except Exception:
        return ""


def resolve_variant_for_voice(
    engine_id: str,
    voice_spec: str,
    explicit_model: str = "",
    *,
    clone_audio_path: str = "",
    design_prompt: str = "",
    preferences: Optional[Mapping[str, Any]] = None,
    language: Any = None,
) -> VariantSelection:
    """Select installed weights for the voice a feature is about to use.

    Preset speakers always resolve to preset-capable weights. A clone request
    resolves to cloning weights. A designed voice resolves to its locked
    anchor's cloning weights when that voice is anchored, otherwise to design
    weights. When ``language`` is supplied, weights that do not advertise that
    language are skipped; for Kokoro this routes Japanese voices to the
    multilingual package with bundled UniDic instead of a compact package that
    cannot phonemize them.

    ``explicit_model`` is only honoured when those exact weights support the
    required capability and language and are installed. A stale
    ``engine_models`` entry (for example the VoiceDesign checkpoint saved for
    preset narration) can therefore never load weights that cannot speak the
    requested voice.
    """
    raw_voice = str(voice_spec or "").strip()
    lowered = raw_voice.lower()
    explicit = str(explicit_model or "").strip()
    if explicit and _path_looks_like_local_path(explicit) and not is_allowed_model_path(
        Path(explicit).expanduser()
    ):
        raise InvalidModelPathError(
            "Model paths must be inside the configured model folders."
        )

    capability: str
    preferred_variant = ""

    if lowered.startswith("design:") or (design_prompt.strip() and not lowered.startswith("clone:")):
        capability = CAPABILITY_VOICE_DESIGN
        record = _designed_voice_record(raw_voice)
        if record is not None:
            locked = bool(getattr(record, "locked", False))
            method = str(getattr(record, "consistency_method", "") or "").strip().lower()
            anchor_variant_id = str(getattr(record, "anchor_variant_id", "") or "").strip()
            if (
                locked
                and method == "anchor"
                and anchor_variant_id
                and _anchor_audio_available(record)
            ):
                engine = get_engine(engine_id)
                anchor = (
                    _installed_variant_by_id(engine, anchor_variant_id)
                    if engine is not None
                    else None
                )
                if (
                    engine is not None
                    and anchor is not None
                    and variant_supports(anchor, CAPABILITY_VOICE_CLONING)
                ):
                    selection = _installed_selection(
                        engine, anchor, CAPABILITY_VOICE_CLONING
                    )
                    if selection is not None:
                        return selection
            preferred_variant = str(getattr(record, "variant_id", "") or "").strip()
    elif lowered.startswith("clone:") or clone_audio_path.strip():
        capability = CAPABILITY_VOICE_CLONING
    else:
        capability = CAPABILITY_PRESET_VOICES

    engine = get_engine(engine_id)
    if engine is None:
        # No manifest: keep the capability contract and let the shared
        # resolver raise the structured unavailable error.
        return resolve_variant_for_capability(
            engine_id,
            capability,
            preferences=preferences,
            language=language,
        )

    language_key = _normalized_language_key(language)
    if not language_key and str(engine.id or "").lower() == "kokoro":
        language_key = _infer_kokoro_voice_language(raw_voice, capability)

    def _compact_kokoro_fallback_allowed() -> bool:
        # When the multilingual Kokoro package is installed, prefer it for
        # native Japanese. Only fall back to client-side phonemes with a
        # compact package when no native Japanese-capable variant exists.
        for item in engine.variants:
            if str(getattr(item, "family", "") or "") != "kokoro_tts":
                continue
            if variant_supports_language(item, "ja"):
                if _installed_selection(engine, item, capability) is not None:
                    return False
        return True

    def _language_allowed(candidate: VariantManifest) -> bool:
        if variant_supports_language(candidate, language_key):
            return True
        if language_key != "ja":
            return False
        if str(getattr(candidate, "family", "") or "") != "kokoro_tts":
            return False
        return _compact_kokoro_fallback_allowed()

    if explicit:
        candidate = _installed_variant_by_id(engine, explicit)
        if (
            candidate is not None
            and variant_supports(candidate, capability)
            and _language_allowed(candidate)
        ):
            selection = _installed_selection(engine, candidate, capability)
            if selection is not None:
                return selection

    if preferred_variant:
        candidate = _installed_variant_by_id(engine, preferred_variant)
        if (
            candidate is not None
            and variant_supports(candidate, capability)
            and _language_allowed(candidate)
        ):
            selection = _installed_selection(engine, candidate, capability)
            if selection is not None:
                return selection

    return resolve_variant_for_capability(
        engine_id,
        capability,
        preferences=preferences,
        language=language_key or None,
    )


def _allowed_model_roots() -> Tuple[Path, ...]:
    """Directories that may contain operator-installed local weights."""
    roots: list[Path] = []
    try:
        from abogen.domain.model_paths import (
            load_configured_model_folders,
            resolve_active_model_folder,
            resolve_models_dir,
        )

        candidates: list[Any] = [
            resolve_models_dir(),
            resolve_active_model_folder(),
            *load_configured_model_folders(),
        ]
        for item in candidates:
            try:
                roots.append(Path(item).expanduser().resolve())
            except (OSError, ValueError):
                continue
    except Exception:
        pass
    try:
        from .model_store import get_model_store

        store = get_model_store()
        try:
            roots.append(Path(store.models_dir).expanduser().resolve())
        except (OSError, ValueError):
            pass
    except Exception:
        pass
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root)
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return tuple(unique)


def _known_installed_paths() -> Tuple[Path, ...]:
    try:
        from .model_store import get_model_store

        paths: list[Path] = []
        for record in get_model_store().list_records():
            if not record.installed_path:
                continue
            try:
                paths.append(Path(record.installed_path).expanduser().resolve())
            except (OSError, ValueError):
                continue
        return tuple(paths)
    except Exception:
        return ()


def is_allowed_model_path(path: Path) -> bool:
    """True when ``path`` is inside an allowed model folder or install record."""
    try:
        resolved = Path(path).expanduser().resolve()
    except (OSError, ValueError):
        return False
    for root in _allowed_model_roots():
        if is_path_within(resolved, root):
            return True
    for installed in _known_installed_paths():
        if is_path_within(resolved, installed):
            return True
    return False


def _path_looks_like_local_path(raw: str) -> bool:
    text = str(raw or "").strip()
    if not text:
        return False
    if text.startswith(("/", "\\", "~", "./", "../", ".\\", "..\\")):
        return True
    try:
        parts = Path(text).parts
    except (OSError, ValueError):
        return True
    if ".." in parts or "\\" in text:
        return True
    try:
        return Path(text).expanduser().exists()
    except OSError:
        return False


def validate_model_selector(engine_id: str, model: Optional[str]) -> str:
    """Validate a caller-supplied model selector before queueing or loading.

    Manifest engines accept catalogue/variant IDs, repository IDs they
    advertise, or an existing local path that stays inside allowed model
    roots. Non-manifest engines (API providers and user plugins) accept model
    names, never host filesystem paths.
    """
    raw = str(model or "").strip()
    if not raw:
        return ""
    engine = get_engine(engine_id)
    if engine is None:
        if _path_looks_like_local_path(raw):
            raise InvalidModelPathError(
                "Local model paths are not accepted for this provider."
            )
        return raw
    pair = get_variant(raw)
    if pair is not None and pair[0].id == engine.id:
        return raw
    candidate = Path(raw).expanduser()
    try:
        exists = candidate.exists()
    except OSError:
        exists = False
    if exists:
        resolved = candidate.resolve()
        if not is_allowed_model_path(resolved):
            raise InvalidModelPathError(
                "Model paths must be inside the configured model folders."
            )
        return str(resolved)
    if _path_looks_like_local_path(raw):
        raise InvalidModelPathError(
            "Model paths must be inside the configured model folders."
        )
    return raw


def ensure_local_weights(
    engine_id: str,
    model_id: str = "",
    *,
    capability: Optional[str] = None,
) -> Optional[str]:
    """Resolve a load target to an installed local path, never a repo id.

    Loaders must only ever receive a local path. This helper is the one
    translation from a catalogue id, repository id or user path to that local
    path. It raises before loading when nothing suitable is installed.
    """
    engine = get_engine(engine_id)
    raw = (model_id or "").strip()
    if engine is None:
        if raw and _path_looks_like_local_path(raw):
            raise InvalidModelPathError(
                "Local model paths are not accepted for this provider."
            )
        return raw or None
    if raw:
        pair = get_variant(raw)
        if pair is not None and pair[0].id == engine.id:
            path = resolve_variant_path(engine.id, pair[1].id)
            if path is None:
                raise CapabilityUnavailableError(
                    engine_id=engine.id,
                    engine_name=engine.name,
                    capability=capability or "",
                    required_variants=(pair[1],),
                    runtime_update_required=_runtime_blocks_variant(pair[1]),
                )
            return str(path)
        candidate = Path(raw).expanduser()
        try:
            exists = candidate.exists()
        except OSError:
            exists = False
        if exists:
            resolved = candidate.resolve()
            if not is_allowed_model_path(resolved):
                raise InvalidModelPathError(
                    "Model paths must be inside the configured model folders."
                )
            return str(resolved)
        if _path_looks_like_local_path(raw):
            raise InvalidModelPathError(
                "Model paths must be inside the configured model folders."
            )

    if capability:
        return str(resolve_variant_for_capability(engine.id, capability).path)

    default = default_variant(engine.id)
    if default is not None and not _runtime_blocks_variant(default):
        path = _record_path(default.id) or _installed_variant(engine, default)
        if path is not None:
            return str(path)
    for variant in engine.variants:
        if _runtime_blocks_variant(variant):
            continue
        path = _record_path(variant.id) or _installed_variant(engine, variant)
        if path is not None:
            return str(path)
    return None


def resolve_variant_path(engine_id: str, variant_id: str) -> Optional[Path]:
    """Return the local path of a specific variant, if installed.

    Raises:
        BrokenVariantError: the variant is recorded but fails verification, so
            the caller must reinstall instead of loading a broken checkpoint.
    """
    from .model_store import INSTALL_STATE_BROKEN, BrokenVariantError, get_model_store

    pair = get_variant(variant_id)
    if pair is None:
        record_path = _record_path(variant_id)
        return record_path
    engine, variant = pair
    if engine.id != (engine_id or "").strip().lower():
        return None
    if _runtime_blocks_variant(variant):
        return None
    store = get_model_store()
    # This function is the explicit "is this exact variant loadable" check and
    # must observe a file modified moments ago even if the hot path cache has a
    # recent positive entry.
    invalidate = getattr(store, "invalidate_variant", None)
    if callable(invalidate):
        invalidate(variant.id)
    path = _record_path(variant.id)
    if path is not None:
        return path
    record = store.get_record(variant.id)
    if record is not None:
        state = store.state_for_record(record)
        if state.state == INSTALL_STATE_BROKEN:
            raise BrokenVariantError(
                engine_id=engine.id,
                variant_id=variant.id,
                reason=state.broken_reason,
            )
    return _installed_variant(engine, variant)


def preferred_variant_for_engine(engine_id: str, capability: str) -> Optional[str]:
    """Return the preferred variant id for a capability without requiring it installed."""
    engine = get_engine(engine_id)
    if engine is None:
        return None
    candidates = [v for v in engine.variants if variant_supports(v, capability)]
    if not candidates:
        return None
    prefs = _settings_preferences()
    engine_prefs = prefs.get(engine.id) if isinstance(prefs, Mapping) else None
    if isinstance(engine_prefs, Mapping):
        preferred = str(engine_prefs.get(capability) or "").strip()
        if any(v.id == preferred for v in candidates):
            return preferred
    default = default_variant(engine.id)
    if default is not None and variant_supports(default, capability):
        return default.id
    return candidates[0].id


def normalize_preferences(raw: Any) -> Dict[str, Dict[str, str]]:
    """Validate a ``engine -> capability -> variant`` preference mapping."""
    result: Dict[str, Dict[str, str]] = {}
    if not isinstance(raw, Mapping):
        return result
    for engine_id, value in raw.items():
        engine = get_engine(str(engine_id))
        if engine is None or not isinstance(value, Mapping):
            continue
        per_engine: Dict[str, str] = {}
        for capability, variant_id in value.items():
            variant = engine.variant(str(variant_id))
            if variant is not None and variant_supports(variant, str(capability)):
                per_engine[str(capability)] = variant.id
        if per_engine:
            result[engine.id] = per_engine
    return result


__all__ = [
    "CapabilityUnavailableError",
    "InvalidModelPathError",
    "VariantSelection",
    "ensure_local_weights",
    "is_allowed_model_path",
    "normalize_preferences",
    "preferred_variant_for_engine",
    "resolve_variant_for_capability",
    "resolve_variant_for_voice",
    "resolve_variant_path",
    "validate_model_selector",
    "variant_supports_language",
    "voice_capability",
]
