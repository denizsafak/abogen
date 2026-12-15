"""Unified SettingsService wrapping SETTINGS_REGISTRY and config storage."""

from __future__ import annotations

import copy
import os
import re
import threading
from collections.abc import Mapping
from typing import Any, Callable, Dict, List, Optional

from abogen.domain.settings_core import (
    SAVE_MODE_LABELS,
    SETTINGS_REGISTRY,
    all_settings_defaults,
    get_setting,
    integration_defaults,
    normalize_setting_value,
    settings_schema,
    validate_setting,
)
from abogen.domain.url_guard import origin_changed


class SettingsValidationError(ValueError):
    """Raised when one or more settings fail schema validation."""

    def __init__(self, errors: Dict[str, str]) -> None:
        self.errors = dict(errors)
        summary = "; ".join(f"{k}: {v}" for k, v in errors.items())
        super().__init__(summary or "Invalid settings")


_INTEGRATION_SECRETS: Dict[str, tuple[str, ...]] = {
    "audiobookshelf": ("api_token",),
    "calibre_opds": ("password",),
}

# Environment references use whole-value, uppercase shell-style names.
# Requiring uppercase avoids treating password-like literals such as
# ``$2y$...`` or ``$ecret`` as references while still supporting
# ``{env:OPENAI_API_KEY}`` and ``$OPENAI_API_KEY``.
_ENV_REFERENCE_NAME = r"[A-Z_][A-Z0-9_]*"
_ENV_BRACE_RE = re.compile(rf"^\{{env:({_ENV_REFERENCE_NAME})\}}$")
_ENV_DOLLAR_RE = re.compile(rf"^\$({_ENV_REFERENCE_NAME})$")


def env_reference_name(value: Any) -> str:
    """Return the variable name when ``value`` is a full env reference else ``""``."""
    text = str(value or "").strip()
    if not text:
        return ""
    match = _ENV_BRACE_RE.fullmatch(text) or _ENV_DOLLAR_RE.fullmatch(text)
    return match.group(1) if match else ""


def is_env_reference(value: Any) -> bool:
    """True when ``value`` is exactly a supported ``{env:VAR}`` or ``$VAR`` reference."""
    return bool(env_reference_name(value))


def mask_secret_value(value: Any) -> str:
    """Mask literal secret strings while preserving env-var references or blanks."""
    text = str(value or "").strip()
    if not text:
        return ""
    if is_env_reference(text):
        return text
    if len(text) <= 4:
        return "••••"
    return f"{text[:2]}••••{text[-2:]}"


def _is_masked_placeholder(value: Any) -> bool:
    return isinstance(value, str) and "•" in value


def _env_reference_secret_error() -> str:
    return (
        "Environment variable references are not allowed for secrets "
        "submitted through the API. Enter a literal secret or configure "
        "the variable reference in the local config file."
    )


def _default_load() -> Dict[str, Any]:
    from abogen.utils import load_config

    return dict(load_config() or {})


def _default_save(cfg: Dict[str, Any]) -> None:
    from abogen.utils import save_config

    save_config(cfg)


#: Settings renamed when "Default ..." naming was removed: old key -> new key.
#: Saved values are copied to the new key the first time they are read and
#: the old key is dropped on the next save, so nothing is lost or stored twice.
_RENAMED_KEYS: Dict[str, str] = {
    "default_tts_provider": "tts_provider",
    "default_tts_model": "tts_model",
    "default_voice": "voice",
    "default_language": "language",
    "default_output_folder": "output_folder",
    "default_speaker": "speaker_preset",
}

#: Keys removed from the registry whose values were folded into others.
_RETIRED_KEYS: tuple[str, ...] = ("supertonic_speed",)

#: Legacy PyQt/backup keys accepted in patches and translated to canonical keys.
_PATCH_KEY_ALIASES: Dict[str, str] = {
    **_RENAMED_KEYS,
    "selected_output_folder": "output_folder",
    "selected_voice": "voice",
    "selected_format": "output_format",
    "save_option": "save_mode",
    "silence_duration": "silence_between_chapters",
}


def _canonicalize_patch(patch: Mapping[str, Any]) -> Dict[str, Any]:
    """Translate legacy setting keys in a patch to their canonical names."""
    out: Dict[str, Any] = {}
    for key, value in patch.items():
        canonical = _PATCH_KEY_ALIASES.get(str(key), str(key))
        if canonical == "speed" and str(key) == "supertonic_speed":
            continue  # retired: the one global speed stays as saved
        out[canonical] = value
    return out


def _apply_legacy_aliases(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Backfill canonical keys from renamed/legacy keys when absent."""
    merged = dict(raw)
    for old_key, new_key in _RENAMED_KEYS.items():
        if new_key not in merged and old_key in merged:
            merged[new_key] = merged[old_key]
    if "save_mode" not in merged and "save_option" in merged:
        merged["save_mode"] = merged["save_option"]
    if "output_folder" not in merged and "selected_output_folder" in merged:
        merged["output_folder"] = merged["selected_output_folder"]
    if "silence_between_chapters" not in merged and "silence_duration" in merged:
        merged["silence_between_chapters"] = merged["silence_duration"]
    if "voice" not in merged and "selected_voice" in merged:
        merged["voice"] = merged["selected_voice"]
    if "output_format" not in merged and "selected_format" in merged:
        merged["output_format"] = merged["selected_format"]
    if merged.get("subtitle_format") == "ass_centered":
        merged["subtitle_format"] = "ass_centered_wide"
    # One-time migration: older Kokoro-scoped GPU toggles become the one
    # global ``use_gpu`` setting when the global key was never saved.
    if "use_gpu" not in merged:
        for legacy_key in ("kokoro_use_gpu", "use_gpu_acceleration", "gpu_acceleration"):
            if legacy_key in merged:
                merged["use_gpu"] = merged[legacy_key]
                break
    # Speed is one global setting. A saved Supertonic-only speed becomes the
    # global speed when none was saved and Supertonic is the active engine.
    if (
        "speed" not in merged
        and "supertonic_speed" in merged
        and str(merged.get("tts_provider") or "") == "supertonic"
    ):
        merged["speed"] = merged["supertonic_speed"]
    return merged


def _drop_retired_keys(cfg: Dict[str, Any]) -> None:
    """Remove renamed/retired keys once their values live under the new key."""
    for key in (*_RENAMED_KEYS.keys(), *_RETIRED_KEYS):
        cfg.pop(key, None)


def _sync_legacy_aliases(raw_cfg: Dict[str, Any]) -> None:
    """Keep legacy PyQt config keys synchronized alongside canonical keys."""
    if "save_mode" in raw_cfg:
        mode = str(raw_cfg["save_mode"])
        raw_cfg["save_option"] = SAVE_MODE_LABELS.get(mode, mode)
    if "output_folder" in raw_cfg:
        raw_cfg["selected_output_folder"] = raw_cfg["output_folder"]
    if "silence_between_chapters" in raw_cfg:
        raw_cfg["silence_duration"] = raw_cfg["silence_between_chapters"]
    if "voice" in raw_cfg:
        raw_cfg["selected_voice"] = raw_cfg["voice"]
    if "output_format" in raw_cfg:
        raw_cfg["selected_format"] = raw_cfg["output_format"]


class SettingsService:
    """Single source of truth for reading, validating, updating, and resetting config."""

    def __init__(
        self,
        *,
        load_fn: Optional[Callable[[], Dict[str, Any]]] = None,
        save_fn: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self._load_fn = load_fn or _default_load
        self._save_fn = save_fn or _default_save
        self._lock = threading.RLock()
        self._cache_valid = False
        self._cache_stamp: Optional[tuple] = None
        self._raw_cache: Dict[str, Any] = {}
        self._all_cache: Dict[str, Any] = {}

    def _source_path(self) -> Optional[str]:
        if self._load_fn is not _default_load:
            return None
        try:
            from abogen.utils import get_user_config_path

            return get_user_config_path()
        except Exception:
            return None

    def _source_stamp(self) -> Optional[tuple]:
        path = self._source_path()
        if path is None:
            return None
        try:
            info = os.stat(path)
            return (
                path,
                info.st_mtime_ns,
                info.st_ctime_ns,
                info.st_size,
                info.st_ino,
            )
        except OSError:
            return (path, None)

    @staticmethod
    def _normalize_all(raw: Dict[str, Any]) -> Dict[str, Any]:
        defaults = all_settings_defaults()
        result: Dict[str, Any] = {}
        for setting in SETTINGS_REGISTRY:
            val = raw.get(setting.key, defaults[setting.key])
            result[setting.key] = normalize_setting_value(setting.key, val, defaults)

        int_defaults = integration_defaults()
        raw_integrations = raw.get("integrations")
        integrations: Dict[str, Dict[str, Any]] = {}
        for name, base in int_defaults.items():
            merged = dict(base)
            if isinstance(raw_integrations, Mapping):
                entry = raw_integrations.get(name)
                if isinstance(entry, Mapping):
                    merged.update(entry)
            integrations[name] = merged
        if isinstance(raw_integrations, Mapping):
            for name, entry in raw_integrations.items():
                if name not in integrations and isinstance(entry, Mapping):
                    integrations[str(name)] = dict(entry)
        result["integrations"] = integrations
        return result

    def _ensure_cache_locked(self) -> None:
        stamp = self._source_stamp()
        if self._cache_valid and self._cache_stamp == stamp:
            return
        raw = _apply_legacy_aliases(self._load_fn() or {})
        result = self._normalize_all(raw)
        self._raw_cache = copy.deepcopy(raw)
        self._all_cache = result
        self._cache_stamp = stamp
        self._cache_valid = True

    def _clear_cache_locked(self) -> None:
        self._cache_valid = False
        self._cache_stamp = None
        self._raw_cache = {}
        self._all_cache = {}

    @staticmethod
    def _clear_dependent_caches() -> None:
        try:
            from abogen.utils import _clear_settings_dependent_caches

            _clear_settings_dependent_caches()
        except Exception:
            try:
                from abogen.domain.normalization.normalization_settings import clear_cached_settings

                clear_cached_settings()
            except Exception:
                pass

    def get_all(self) -> Dict[str, Any]:
        with self._lock:
            self._ensure_cache_locked()
            return copy.deepcopy(self._all_cache)

    def get_public_all(self) -> Dict[str, Any]:
        """Return settings safe for HTTP responses with secrets masked."""
        data = self.get_all()
        llm_key = str(data.get("llm_api_key") or "").strip()
        data["llm_api_key_set"] = bool(llm_key)
        data["llm_api_key"] = mask_secret_value(llm_key)

        integrations = dict(data.get("integrations") or {})
        for name, secret_fields in _INTEGRATION_SECRETS.items():
            if name not in integrations or not isinstance(integrations[name], Mapping):
                continue
            entry = dict(integrations[name])
            for secret_key in secret_fields:
                raw_secret = str(entry.get(secret_key) or "").strip()
                entry[f"{secret_key}_set"] = bool(raw_secret)
                entry[secret_key] = mask_secret_value(raw_secret)
            integrations[name] = entry
        data["integrations"] = integrations
        return data

    def update(self, patch: Mapping[str, Any]) -> Dict[str, Any]:
        patch = _canonicalize_patch(patch)
        errors: Dict[str, str] = {}
        clear_llm = bool(patch.get("clear_llm_api_key", False))
        for key, value in patch.items():
            if key in {"integrations", "clear_llm_api_key", "llm_api_key_set"}:
                if key == "integrations" and not isinstance(value, Mapping):
                    errors["integrations"] = "integrations must be an object"
                continue
            if get_setting(key) is None:
                errors[key] = f"Unknown setting: {key}"
                continue
            if key == "llm_api_key" and is_env_reference(value):
                errors[key] = _env_reference_secret_error()
                continue
            ok, msg = validate_setting(key, value)
            if not ok:
                errors[key] = msg

        raw_integrations = patch.get("integrations")
        if isinstance(raw_integrations, Mapping):
            for name, incoming in raw_integrations.items():
                if not isinstance(incoming, Mapping):
                    continue
                for secret_key in _INTEGRATION_SECRETS.get(str(name), ()):
                    if secret_key in incoming and is_env_reference(incoming.get(secret_key)):
                        errors[f"integrations.{name}.{secret_key}"] = (
                            _env_reference_secret_error()
                        )

        if errors:
            raise SettingsValidationError(errors)

        with self._lock:
            self._ensure_cache_locked()
            defaults = all_settings_defaults()
            raw_cfg = copy.deepcopy(self._raw_cache)
            current_all = copy.deepcopy(self._all_cache)
            llm_origin_changed = "llm_base_url" in patch and origin_changed(
                str(current_all.get("llm_base_url") or ""),
                str(patch.get("llm_base_url") or ""),
            )
            self._apply_update_locked(
                patch=patch,
                clear_llm=clear_llm,
                defaults=defaults,
                raw_cfg=raw_cfg,
                current_all=current_all,
                llm_origin_changed=llm_origin_changed,
            )
            storage_changed = any(
                key in patch
                for key in (
                    "model_folders",
                    "active_model_folder",
                    "model_storage_configured",
                )
            )
            self._sync_and_save(raw_cfg, clear_model_store=storage_changed)
            return self.get_all()

    def _apply_update_locked(
        self,
        *,
        patch: Mapping[str, Any],
        clear_llm: bool,
        defaults: Dict[str, Any],
        raw_cfg: Dict[str, Any],
        current_all: Dict[str, Any],
        llm_origin_changed: bool,
    ) -> None:
        # Apply validated top-level settings
        for key, value in patch.items():
            if key in {"integrations", "clear_llm_api_key", "llm_api_key_set"}:
                continue
            if key == "llm_api_key":
                if clear_llm:
                    raw_cfg["llm_api_key"] = ""
                elif value is None or str(value).strip() == "" or _is_masked_placeholder(value):
                    # A secret is never carried across an origin change.
                    raw_cfg["llm_api_key"] = (
                        "" if llm_origin_changed else current_all.get("llm_api_key", "")
                    )
                else:
                    raw_cfg["llm_api_key"] = normalize_setting_value(key, value, defaults)
                continue
            raw_cfg[key] = normalize_setting_value(key, value, defaults)

        if clear_llm and "llm_api_key" not in patch:
            raw_cfg["llm_api_key"] = ""
        elif llm_origin_changed and "llm_api_key" not in patch:
            raw_cfg["llm_api_key"] = ""

        # Merge integrations safely (preserving secrets unless explicitly cleared)
        if "integrations" in patch:
            raw_integrations = patch["integrations"]
            if isinstance(raw_integrations, Mapping):
                existing_integrations = dict(current_all.get("integrations") or {})
                for name, incoming in raw_integrations.items():
                    if not isinstance(incoming, Mapping):
                        continue
                    existing_entry = (
                        existing_integrations.get(name)
                        if isinstance(existing_integrations.get(name), Mapping)
                        else {}
                    )
                    merged = dict(existing_entry)
                    secret_fields = _INTEGRATION_SECRETS.get(str(name), ())
                    integration_origin_changed = "base_url" in incoming and origin_changed(
                        str(existing_entry.get("base_url") or ""),
                        str(incoming.get("base_url") or ""),
                    )
                    for sub_k, sub_v in incoming.items():
                        if sub_k.startswith("clear_") or sub_k.endswith("_set"):
                            continue
                        if sub_k in secret_fields:
                            explicit_new = not (
                                sub_v is None
                                or str(sub_v).strip() == ""
                                or _is_masked_placeholder(sub_v)
                            )
                            if explicit_new:
                                merged[sub_k] = sub_v
                            elif integration_origin_changed:
                                merged[sub_k] = ""
                            # Same-origin empty/masked input preserves the stored secret.
                            continue
                        merged[sub_k] = sub_v
                    for secret_key in secret_fields:
                        if incoming.get(f"clear_{secret_key}", False):
                            merged[secret_key] = ""
                        elif integration_origin_changed and secret_key not in incoming:
                            merged[secret_key] = ""
                    existing_integrations[str(name)] = merged
                raw_cfg["integrations"] = existing_integrations

    def _sync_and_save(
        self, raw_cfg: Dict[str, Any], *, clear_model_store: bool = False
    ) -> None:
        _drop_retired_keys(raw_cfg)
        _sync_legacy_aliases(raw_cfg)
        self._save_fn(raw_cfg)
        self._clear_cache_locked()
        self._clear_dependent_caches()
        if clear_model_store:
            try:
                from abogen.application.engines.model_store import (
                    invalidate_model_store_cache,
                )

                invalidate_model_store_cache(reload_records=True)
            except Exception:
                pass

    def reset(self) -> Dict[str, Any]:
        with self._lock:
            self._ensure_cache_locked()
            raw_cfg = copy.deepcopy(self._raw_cache)
            defaults = all_settings_defaults()
            for key, val in defaults.items():
                raw_cfg[key] = val
            raw_cfg["integrations"] = integration_defaults()
            self._sync_and_save(raw_cfg, clear_model_store=True)
            return self.get_all()

    def get_schema(self, *, scope: Optional[str] = None) -> List[Dict[str, Any]]:
        return settings_schema(scope=scope)


__all__ = [
    "SettingsService",
    "SettingsValidationError",
    "env_reference_name",
    "is_env_reference",
    "mask_secret_value",
]
