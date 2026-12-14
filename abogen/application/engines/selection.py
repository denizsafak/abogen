"""Capability-aware variant selection.

Every feature asks for a capability, never for an engine's "active model".
This is the one place that decides which weights a clone, a design or a
narration request may load. The check runs before any runtime or weights are
touched.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

from abogen.domain.engine_manifest import (
    order_capabilities,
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
    ) -> None:
        self.engine_id = engine_id
        self.engine_name = engine_name
        self.capability = capability
        self.required_variant_ids = [v.id for v in required_variants]
        readable = capability.replace("_", " ")
        if self.required_variant_ids:
            names = ", ".join(self.required_variant_ids)
            message = (
                f"{engine_name} cannot {readable} with the installed weights. "
                f"Install {names} from Models to use this feature."
            )
        else:
            message = f"{engine_name} does not support {readable}."
        self.installed_any = installed
        super().__init__(message)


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
    if "*" in raw or "+" in raw:
        return CAPABILITY_VOICE_BLEND
    return CAPABILITY_PRESET_VOICES


def _settings_preferences() -> Mapping[str, Any]:
    try:
        from abogen.domain.settings_core import load_settings

        settings = load_settings() or {}
    except Exception:
        return {}
    prefs = settings.get("engine_variant_preferences")
    return prefs if isinstance(prefs, Mapping) else {}


def _legacy_active_variant(engine_id: str) -> str:
    try:
        from abogen.domain.settings_core import load_settings

        settings = load_settings() or {}
    except Exception:
        return ""
    active = settings.get("engine_models")
    if isinstance(active, Mapping):
        return str(active.get(engine_id) or "").strip()
    return ""


def _record_path(variant_id: str) -> Optional[Path]:
    """Return the recorded path only when the record still verifies.

    A broken or unavailable record must never hand a path to a loader: the
    recorded path may exist while files are missing, truncated or on an
    unplugged drive. Returning ``None`` lets resolution raise the structured
    error instead of loading a half-broken checkpoint.
    """
    from .model_store import (
        INSTALL_STATE_BROKEN,
        INSTALL_STATE_UNAVAILABLE,
        get_model_store,
    )

    store = get_model_store()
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
    return path if path.exists() else None


def _installed_variant(engine: EngineManifest, variant: VariantManifest) -> Optional[Path]:
    from .model_store import get_model_store

    state = get_model_store().state_for(engine, variant)
    if not state.installed:
        return None
    path = Path(state.installed_path)
    return path if path.exists() else None


def _installed_custom(engine: EngineManifest) -> list[Tuple[VariantManifest, Path]]:
    """Return installed user weights and a synthetic variant for each."""
    from .model_store import get_model_store

    store = get_model_store()
    template = next((item for item in engine.variants if item.is_default), None)
    if template is None and engine.variants:
        template = engine.variants[0]
    if template is None:
        return []
    result: list[Tuple[VariantManifest, Path]] = []
    for record in store.list_records():
        if record.engine_id != engine.id or not record.custom:
            continue
        state = store.state_for_record(record)
        if not state.installed or not state.installed_path:
            continue
        path = Path(state.installed_path)
        if not path.exists():
            continue
        capabilities = order_capabilities(
            record.custom_capabilities or template.capabilities
        )
        variant = replace(
            template,
            id=record.variant_id,
            name=record.custom_name or record.variant_id,
            description="Custom weights registered by you.",
            capabilities=capabilities,
            size_bytes=state.size_on_disk or template.size_bytes,
            repo_id=record.repo_id,
            source=record.source,
            is_default=False,
        )
        result.append((variant, path))
    return result


def resolve_variant_for_capability(
    engine_id: str,
    capability: str,
    *,
    preferences: Optional[Mapping[str, Any]] = None,
    allow_any_installed: bool = True,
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
    custom = [
        (variant, path)
        for variant, path in _installed_custom(engine)
        if variant_supports(variant, capability)
    ]
    if not candidates and not custom:
        raise CapabilityUnavailableError(
            engine_id=engine.id,
            engine_name=engine.name,
            capability=capability,
        )

    prefs = preferences if preferences is not None else _settings_preferences()
    preferred = ""
    if isinstance(prefs, Mapping):
        engine_prefs = prefs.get(engine.id)
        if isinstance(engine_prefs, Mapping):
            preferred = str(engine_prefs.get(capability) or "").strip()

    ordered: list[VariantManifest] = []
    custom_by_id = {variant.id: (variant, path) for variant, path in custom}
    if preferred and preferred in custom_by_id:
        ordered.append(custom_by_id[preferred][0])
    elif preferred:
        match = next((v for v in candidates if v.id == preferred), None)
        if match is not None:
            ordered.append(match)
    legacy = _legacy_active_variant(engine.id)
    if legacy and legacy in custom_by_id:
        if custom_by_id[legacy][0] not in ordered:
            ordered.append(custom_by_id[legacy][0])
    elif legacy:
        match = next((v for v in candidates if v.id == legacy), None)
        if match is not None and match not in ordered:
            ordered.append(match)
    default = default_variant(engine.id)
    if default is not None and variant_supports(default, capability) and default not in ordered:
        ordered.append(default)
    for variant in candidates:
        if variant not in ordered:
            ordered.append(variant)
    for variant, _ in custom:
        if variant not in ordered:
            ordered.append(variant)

    for variant in ordered:
        if variant.id in custom_by_id:
            return VariantSelection(
                engine=engine,
                variant=variant,
                capability=capability,
                path=custom_by_id[variant.id][1],
            )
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
        _installed_variant(engine, variant) is not None for variant in engine.variants
    ) or bool(custom)
    raise CapabilityUnavailableError(
        engine_id=engine.id,
        engine_name=engine.name,
        capability=capability,
        required_variants=candidates,
        installed=installed_any,
    )


def _installed_selection(
    engine: EngineManifest,
    variant: VariantManifest,
    capability: str,
) -> Optional[VariantSelection]:
    """Return a selection for ``variant`` when it is installed locally."""
    custom = {item.id: path for item, path in _installed_custom(engine)}
    path = custom.get(variant.id)
    if path is None:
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
    known = engine.variant(raw)
    if known is not None:
        return known
    for variant, _ in _installed_custom(engine):
        if variant.id == raw:
            return variant
    return None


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
    for attr in _ANCHOR_AUDIO_ATTRS:
        raw = getattr(record, attr, "")
        if isinstance(raw, str) and raw.strip():
            try:
                return Path(raw).expanduser().exists()
            except OSError:
                return False
    # Older records may only carry the anchor voice id; treat that as usable
    # instead of blocking a voice that clearly has an anchor variant.
    return True


def resolve_variant_for_voice(
    engine_id: str,
    voice_spec: str,
    explicit_model: str = "",
    *,
    clone_audio_path: str = "",
    design_prompt: str = "",
    preferences: Optional[Mapping[str, Any]] = None,
) -> VariantSelection:
    """Select installed weights for the voice a feature is about to use.

    Preset speakers always resolve to preset-capable weights. A clone request
    resolves to cloning weights. A designed voice resolves to its locked
    anchor's cloning weights when that voice is anchored, otherwise to design
    weights.

    ``explicit_model`` is only honoured when those exact weights support the
    required capability and are installed. A stale ``engine_models`` entry
    (for example the VoiceDesign checkpoint saved for preset narration) can
    therefore never load weights that cannot speak the requested voice.
    """
    raw_voice = str(voice_spec or "").strip()
    lowered = raw_voice.lower()
    explicit = str(explicit_model or "").strip()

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
            engine_id, capability, preferences=preferences
        )

    if explicit:
        candidate = _installed_variant_by_id(engine, explicit)
        if candidate is not None and variant_supports(candidate, capability):
            selection = _installed_selection(engine, candidate, capability)
            if selection is not None:
                return selection

    if preferred_variant:
        candidate = _installed_variant_by_id(engine, preferred_variant)
        if candidate is not None and variant_supports(candidate, capability):
            selection = _installed_selection(engine, candidate, capability)
            if selection is not None:
                return selection

    return resolve_variant_for_capability(
        engine_id, capability, preferences=preferences
    )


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
    if engine is None:
        raw = (model_id or "").strip()
        return raw or None
    raw = (model_id or "").strip()
    if raw:
        candidate = Path(raw).expanduser()
        if candidate.exists():
            return str(candidate.resolve())
        from .model_store import get_model_store

        custom_record = get_model_store().get_record(raw)
        if custom_record is not None and custom_record.engine_id == engine.id:
            state = get_model_store().state_for_record(custom_record)
            if state.installed and state.installed_path:
                path = Path(state.installed_path)
                if path.exists():
                    return str(path)
            raise CapabilityUnavailableError(
                engine_id=engine.id,
                engine_name=engine.name,
                capability=capability or "",
                required_variants=(),
                installed=False,
            )
        pair = get_variant(raw)
        if pair is not None and pair[0].id == engine.id:
            path = resolve_variant_path(engine.id, pair[1].id)
            if path is None:
                raise CapabilityUnavailableError(
                    engine_id=engine.id,
                    engine_name=engine.name,
                    capability=capability or "",
                    required_variants=(pair[1],),
                )
            return str(path)
        if raw.startswith("hf:") or "/" in raw:
            match = next(
                (v for v in engine.variants if v.repo_id and v.repo_id == raw),
                None,
            )
            if match is not None:
                path = resolve_variant_path(engine.id, match.id)
                if path is None:
                    raise CapabilityUnavailableError(
                        engine_id=engine.id,
                        engine_name=engine.name,
                        capability=capability or "",
                        required_variants=(match,),
                    )
                return str(path)

    if capability:
        return str(resolve_variant_for_capability(engine.id, capability).path)

    default = default_variant(engine.id)
    if default is not None:
        path = _record_path(default.id) or _installed_variant(engine, default)
        if path is not None:
            return str(path)
    for variant in engine.variants:
        path = _record_path(variant.id) or _installed_variant(engine, variant)
        if path is not None:
            return str(path)
    # No explicit model was requested and nothing is recorded yet. Returning
    # None keeps the caller's legacy resolution for already-present caches;
    # explicit ids and capability requests still raise above.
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
    path = _record_path(variant.id)
    if path is not None:
        return path
    store = get_model_store()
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
    "VariantSelection",
    "ensure_local_weights",
    "normalize_preferences",
    "preferred_variant_for_engine",
    "resolve_variant_for_capability",
    "resolve_variant_for_voice",
    "resolve_variant_path",
    "voice_capability",
]
