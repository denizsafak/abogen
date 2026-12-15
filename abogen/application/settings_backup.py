"""Export and transactional import of Abogen settings, profiles, and overrides.

Secrets (LLM API keys, Audiobookshelf tokens, Calibre passwords, and literal
API provider keys or auth headers) are stripped from exports and preserved
locally on import. Imports validate the full payload before writing and roll
back every file if any section fails.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Tuple

from abogen.application.settings_service import (
    SettingsService,
    SettingsValidationError,
    is_env_reference,
)
from abogen.domain.settings_core import get_setting, validate_setting
from abogen.domain.url_guard import origin_changed

BACKUP_FORMAT = "abogen-settings-backup"
BACKUP_SCHEMA_VERSION = 2


def _strip_provider_secrets(provider_entry: Mapping[str, Any]) -> Dict[str, Any]:
    from abogen.tts_plugin.api_providers import is_sensitive_header_name

    cleaned = copy.deepcopy(dict(provider_entry))
    api_key = str(cleaned.get("api_key") or "").strip()
    if api_key and not is_env_reference(api_key):
        cleaned["api_key"] = ""
    raw_headers = cleaned.get("headers")
    if isinstance(raw_headers, Mapping):
        sanitized_headers: Dict[str, str] = {}
        for k, v in raw_headers.items():
            v_str = str(v or "")
            # Blank every secret-looking header (token match, not a
            # fixed denylist: ``x-goog-api-key``, ``xi-api-key`` and
            # arbitrary ``X-Custom-Auth`` must not survive an export
            # that the UI describes as secret-free).
            if is_sensitive_header_name(str(k)) and not is_env_reference(v_str):
                sanitized_headers[str(k)] = ""
            else:
                sanitized_headers[str(k)] = v_str
        cleaned["headers"] = sanitized_headers
    return cleaned


def export_settings_backup(settings_service: SettingsService) -> Dict[str, Any]:
    """Build a complete, secret-free JSON-serializable backup payload."""
    from abogen.infrastructure.pronunciation_store import _load_db as load_pronunciations_db
    from abogen.domain.speaker_configs import load_configs as load_speaker_configs
    from abogen.tts_plugin.api_providers import ApiProviderStore
    from abogen.domain.voice_profiles import load_profiles as load_voice_profiles

    all_settings = copy.deepcopy(settings_service.get_all())
    # Strip secrets from exported settings
    all_settings["llm_api_key"] = ""
    integrations = all_settings.get("integrations")
    if isinstance(integrations, dict):
        if isinstance(integrations.get("audiobookshelf"), dict):
            integrations["audiobookshelf"]["api_token"] = ""
        if isinstance(integrations.get("calibre_opds"), dict):
            integrations["calibre_opds"]["password"] = ""

    providers_raw = ApiProviderStore().export_providers_json(include_masked_only=False)
    providers_clean: Dict[str, Any] = {}
    for pid, entry in (providers_raw.get("providers") or {}).items():
        if isinstance(entry, Mapping):
            providers_clean[str(pid)] = _strip_provider_secrets(entry)

    pron_db = load_pronunciations_db()
    pron_overrides = pron_db.get("overrides") if isinstance(pron_db, Mapping) else {}

    return {
        "format": BACKUP_FORMAT,
        "schema_version": BACKUP_SCHEMA_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "secrets_excluded": True,
        "settings": all_settings,
        "voice_profiles": copy.deepcopy(load_voice_profiles()),
        "speaker_configs": copy.deepcopy(load_speaker_configs()),
        "pronunciations": copy.deepcopy(pron_overrides or {}),
        "api_providers": {
            "version": 1,
            "providers": providers_clean,
        },
    }


def _migrate_legacy_settings_dict(
    raw: Mapping[str, Any],
    source_version: int,
) -> Tuple[Dict[str, Any], List[str]]:
    """Translate older schema/config keys into current canonical setting keys."""
    warnings: List[str] = []
    out = dict(raw)

    aliases = {
        "save_option": "save_mode",
        "selected_output_folder": "output_folder",
        "default_output_folder": "output_folder",
        "default_tts_provider": "tts_provider",
        "default_tts_model": "tts_model",
        "default_language": "language",
        "default_speaker": "speaker_preset",
        "default_voice": "voice",
        "silence_duration": "silence_between_chapters",
        "selected_voice": "voice",
        "selected_format": "output_format",
    }
    for old_key, new_key in aliases.items():
        if old_key in out:
            if new_key not in out:
                out[new_key] = out[old_key]
            out.pop(old_key, None)

    if out.get("subtitle_format") == "ass_centered":
        out["subtitle_format"] = "ass_centered_wide"
        warnings.append("Updated legacy 'ass_centered' subtitle format to 'ass_centered_wide'.")

    # Strip any legacy metadata keys or unknown settings with a warning rather than failing
    cleaned: Dict[str, Any] = {}
    for key, value in out.items():
        if key == "integrations":
            if isinstance(value, Mapping):
                cleaned["integrations"] = copy.deepcopy(dict(value))
            continue
        if key in {"llm_api_key_set"}:
            continue
        if get_setting(key) is None:
            warnings.append(f"Ignored unrecognized setting '{key}' from version {source_version}.")
            continue
        if key == "llm_api_key":
            # Never overwrite local secret with empty or masked exported key
            continue
        cleaned[key] = value

    if isinstance(cleaned.get("integrations"), dict):
        abs_cfg = cleaned["integrations"].get("audiobookshelf")
        if isinstance(abs_cfg, dict):
            if "auto_upload" in abs_cfg and "auto_send" not in abs_cfg:
                abs_cfg["auto_send"] = bool(abs_cfg.pop("auto_upload"))
            abs_cfg.pop("api_token", None)
            abs_cfg.pop("api_token_set", None)
        cal_cfg = cleaned["integrations"].get("calibre_opds")
        if isinstance(cal_cfg, dict):
            cal_cfg.pop("password", None)
            cal_cfg.pop("password_set", None)

    return cleaned, warnings


def _validate_backup_payload(
    payload: Any,
) -> Tuple[Dict[str, Any], List[str], int]:
    """Validate and normalize an imported settings backup without mutating disk."""
    if not isinstance(payload, Mapping):
        raise ValueError("Settings backup file must be a JSON object.")

    warnings: List[str] = []
    source_version = 1

    if "format" in payload:
        if payload.get("format") != BACKUP_FORMAT:
            raise ValueError(
                f"Unsupported backup format '{payload.get('format')}'. Expected '{BACKUP_FORMAT}'."
            )
        raw_ver = payload.get("schema_version", 1)
        try:
            source_version = int(raw_ver)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid backup schema_version: {raw_ver!r}") from exc
        if source_version < 1 or source_version > BACKUP_SCHEMA_VERSION:
            raise ValueError(
                f"Unsupported backup version {source_version}. Supported versions: 1-{BACKUP_SCHEMA_VERSION}."
            )
        raw_settings = payload.get("settings")
        if raw_settings is not None and not isinstance(raw_settings, Mapping):
            raise ValueError("'settings' section must be an object.")
    elif "settings" in payload:
        raw_settings = payload.get("settings")
        if raw_settings is not None and not isinstance(raw_settings, Mapping):
            raise ValueError("'settings' section must be an object.")
    else:
        # Legacy raw config.json export (top-level keys)
        known = [k for k in payload.keys() if get_setting(str(k)) is not None or str(k) in {
            "save_option", "selected_output_folder", "silence_duration", "selected_voice", "selected_format", "integrations",
            "default_voice", "default_language", "default_tts_provider", "default_tts_model",
            "default_output_folder", "default_speaker",
        }]
        if not known:
            raise ValueError("File does not look like an Abogen settings backup.")
        raw_settings = payload
        source_version = 1
        warnings.append("Imported legacy config.json format and migrated settings keys.")

    normalized: Dict[str, Any] = {}
    if isinstance(raw_settings, Mapping):
        migrated_settings, mig_warnings = _migrate_legacy_settings_dict(raw_settings, source_version)
        warnings.extend(mig_warnings)

        # Validate every setting against registry BEFORE mutating anything
        errors: Dict[str, str] = {}
        for key, value in migrated_settings.items():
            if key == "integrations":
                continue
            ok, msg = validate_setting(key, value)
            if not ok:
                errors[key] = msg
        if errors:
            raise SettingsValidationError(errors)
        normalized["settings"] = migrated_settings

    if "voice_profiles" in payload:
        vp = payload["voice_profiles"]
        if vp is not None:
            if not isinstance(vp, Mapping):
                raise ValueError("'voice_profiles' must be an object.")
            from abogen.domain.voice_profiles import normalize_profile_entry

            raw_vp = vp.get("abogen_voice_profiles") if "abogen_voice_profiles" in vp else vp
            if not isinstance(raw_vp, Mapping):
                raise ValueError("'voice_profiles' must map profile names to definitions.")
            valid_profiles: Dict[str, Dict[str, Any]] = {}
            for name, entry in raw_vp.items():
                norm_entry = normalize_profile_entry(entry)
                if not norm_entry:
                    raise ValueError(f"Invalid voice profile '{name}' in backup.")
                valid_profiles[str(name)] = norm_entry
            normalized["voice_profiles"] = valid_profiles

    if "speaker_configs" in payload:
        sc = payload["speaker_configs"]
        if sc is not None:
            if not isinstance(sc, Mapping):
                raise ValueError("'speaker_configs' must be an object.")
            raw_sc = sc.get("abogen_speaker_configs") if "abogen_speaker_configs" in sc else sc
            if not isinstance(raw_sc, Mapping):
                raise ValueError("'speaker_configs' must map preset names to objects.")
            for name, cfg in raw_sc.items():
                if not isinstance(cfg, Mapping):
                    raise ValueError(f"Speaker preset '{name}' must be an object.")
            normalized["speaker_configs"] = {str(k): dict(v) for k, v in raw_sc.items()}

    if "pronunciations" in payload:
        pr = payload["pronunciations"]
        if pr is not None:
            if not isinstance(pr, Mapping):
                raise ValueError("'pronunciations' must be an object.")
            for lang, lang_map in pr.items():
                if not isinstance(lang_map, Mapping):
                    raise ValueError(f"Pronunciations for language '{lang}' must be an object.")
            normalized["pronunciations"] = copy.deepcopy(dict(pr))

    if "api_providers" in payload:
        ap = payload["api_providers"]
        if ap is not None:
            if not isinstance(ap, Mapping):
                raise ValueError("'api_providers' must be an object.")
            raw_providers = ap.get("providers") if "providers" in ap else ap
            if not isinstance(raw_providers, Mapping):
                raise ValueError("'api_providers.providers' must be an object.")
            from abogen.tts_plugin.api_providers import (
                ApiProviderConfig,
                provider_secret_env_references,
            )

            for pid, entry in raw_providers.items():
                if not isinstance(entry, Mapping):
                    raise ValueError(f"API provider '{pid}' must be an object.")
                cfg = ApiProviderConfig.from_dict(str(pid), entry)
                if not cfg.base_url:
                    raise ValueError(f"API provider '{pid}' is missing 'base_url'.")
                if provider_secret_env_references(entry.get("api_key"), entry.get("headers")):
                    raise ValueError(
                        f"API provider '{pid}' contains environment variable "
                        "references, which are not allowed in imported backups."
                    )
            normalized["api_providers"] = {"version": 1, "providers": copy.deepcopy(dict(raw_providers))}

    if not normalized:
        raise ValueError("Backup file contained no recognizable settings sections.")

    return normalized, warnings, source_version


def import_settings_backup(
    settings_service: SettingsService,
    payload: Any,
) -> Dict[str, Any]:
    """Validate and transactionally apply a settings backup, rolling back on any failure."""
    normalized, warnings, source_version = _validate_backup_payload(payload)

    from abogen.infrastructure.pronunciation_store import _load_db as load_pron_db, _save_db as save_pron_db
    from abogen.domain.speaker_configs import load_configs as load_speaker_configs, save_configs as save_speaker_configs
    from abogen.tts_plugin.api_providers import ApiProviderStore
    from abogen.domain.voice_profiles import load_profiles as load_voice_profiles, save_profiles as save_voice_profiles

    # Snapshot every target store prior to applying changes so failure never leaves partial state
    prev_raw_settings = copy.deepcopy(settings_service._load_fn() or {})
    prev_profiles = copy.deepcopy(load_voice_profiles())
    prev_speakers = copy.deepcopy(load_speaker_configs())
    prev_pron = copy.deepcopy(load_pron_db())
    provider_store = ApiProviderStore()
    prev_providers = copy.deepcopy(provider_store._read_raw())

    imported_sections: List[str] = []
    try:
        if "settings" in normalized:
            settings_service.update(normalized["settings"])
            imported_sections.append("settings")

        if "voice_profiles" in normalized:
            merged_profiles = dict(prev_profiles)
            merged_profiles.update(normalized["voice_profiles"])
            save_voice_profiles(merged_profiles)
            imported_sections.append("voice_profiles")

        if "speaker_configs" in normalized:
            merged_speakers = dict(prev_speakers)
            merged_speakers.update(normalized["speaker_configs"])
            save_speaker_configs(merged_speakers)
            imported_sections.append("speaker_configs")

        if "pronunciations" in normalized:
            next_pron = copy.deepcopy(prev_pron)
            overrides_map = dict(next_pron.get("overrides") or {})
            for lang, entries in normalized["pronunciations"].items():
                lang_dict = dict(overrides_map.get(lang) or {})
                lang_dict.update(entries)
                overrides_map[lang] = lang_dict
            next_pron["overrides"] = overrides_map
            save_pron_db(next_pron)
            imported_sections.append("pronunciations")

        if "api_providers" in normalized:
            # Merge incoming providers while preserving existing local
            # API keys & auth headers. A backup is a shareable file: a
            # literal incoming key/header secret must never overwrite
            # (or silently become) the local one - env references are
            # configuration, literals are stripped and re-entered
            # locally, exactly like the LLM/ABS/Calibre secrets above.
            from abogen.tts_plugin.api_providers import is_sensitive_header_name

            raw_incoming = normalized["api_providers"].get("providers") or {}
            merged_providers = dict(prev_providers.get("providers") or {})
            for pid, entry in raw_incoming.items():
                merged_entry = copy.deepcopy(dict(entry))
                existing_entry = merged_providers.get(pid)
                existing_map = (
                    existing_entry if isinstance(existing_entry, Mapping) else {}
                )
                existing_headers = existing_map.get("headers")
                changed_origin = origin_changed(
                    str(existing_map.get("base_url") or ""),
                    str(merged_entry.get("base_url") or ""),
                )
                # Backup literal secrets are always stripped. Existing
                # local credentials are preserved only when the provider
                # stays on the same origin; an origin change clears them.
                if changed_origin:
                    merged_entry["api_key"] = ""
                else:
                    merged_entry["api_key"] = str(
                        existing_map.get("api_key") or ""
                    )
                if isinstance(merged_entry.get("headers"), dict):
                    for hk in list(merged_entry["headers"].keys()):
                        hv = str(merged_entry["headers"].get(hk) or "")
                        if is_sensitive_header_name(str(hk)):
                            if changed_origin or not isinstance(existing_headers, Mapping):
                                merged_entry["headers"][hk] = ""
                            else:
                                merged_entry["headers"][hk] = str(
                                    existing_headers.get(hk) or ""
                                )
                        elif (
                            not changed_origin
                            and not hv.strip()
                            and isinstance(existing_headers, Mapping)
                            and existing_headers.get(hk)
                        ):
                            merged_entry["headers"][hk] = existing_headers[hk]
                merged_providers[pid] = merged_entry
            provider_store._write_raw({"version": 1, "providers": merged_providers})
            imported_sections.append("api_providers")
    except Exception:
        # Roll back all stores atomically on any failure
        try:
            settings_service._save_fn(prev_raw_settings)
        except Exception:
            pass
        try:
            save_voice_profiles(prev_profiles)
        except Exception:
            pass
        try:
            save_speaker_configs(prev_speakers)
        except Exception:
            pass
        try:
            save_pron_db(prev_pron)
        except Exception:
            pass
        try:
            provider_store._write_raw(prev_providers)
        except Exception:
            pass
        raise

    return {
        "ok": True,
        "imported_sections": imported_sections,
        "warnings": warnings,
        "migrated_from_version": source_version,
        "secrets_preserved": True,
    }


__all__ = [
    "BACKUP_FORMAT",
    "BACKUP_SCHEMA_VERSION",
    "export_settings_backup",
    "import_settings_backup",
]
