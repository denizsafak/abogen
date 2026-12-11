# Settings: one source of truth

Rule: **define once, render everywhere.** Every setting has exactly one
record and one stored value. No page, modal or component may hold its own
title, description, option list, default, range or variable name for a
setting.

## Where things live

| Piece | Single owner |
|---|---|
| Setting definitions (key, type, default, label, description, help, options, range, widget, category, dependencies, slider step/unit/presets) | `SETTINGS_REGISTRY` in `abogen/domain/settings_core.py` |
| Settings tabs and category titles | `SETTINGS_SECTIONS` / `SETTINGS_CATEGORIES` in the same file, served by `/api/settings/schema` |
| Stored values | `SettingsService` (`abogen/application/settings_service.py`); one value per key |
| Frontend store | `frontend/src/lib/settings.tsx` (one React Query cache entry; every page reads/writes it live) |
| Frontend rendering | `SettingsField` (`frontend/src/components/settings/SettingsField.tsx`) - the only settings control |
| Narrator selection (engine + model + voice) | The `tts_provider`, `tts_model` and `voice` settings, written together by the one voice picker (`VoicePickerModal`); the Voices page, New page, Reader, Settings and backend all read the same values |
| Speech speed | The one global `speed` setting (Settings > Audio). Engines declare no speed parameter; `abogen/tts_plugin/speed.py` maps the global value onto each engine's native range (native parameter where one exists, pitch-preserving `atempo` remainder where it does not or where the range is narrower; Gemini/Deepgram have no speed control and rely on the tempo fallback). Adding an engine-level speed setting is forbidden. |
| Quality steps | `supertonic_total_steps`, edited only in the Supertonic engine pop-up (`ProviderSettingsModal`) through the shared field; hidden from the generic Settings rows via `hidden_in_settings` |

## How pages use it

- Settings shows every non-hidden setting, grouped by the registry
  sections/categories. Search results render the same `SettingsField`
  inline, grouped the same way, with the parent setting shown first for
  dependent (child) settings.
- The New page shows a subset through the same `SettingsField`. The
  narrator voice, language and speech speed there are the global
  settings themselves (edits write through the store and appear
  everywhere). Other fields are clearly marked per-book overrides,
  seeded from the global value, with the shared restore button returning
  them to the saved value.
- Settings whose editor is a dedicated surface (voice picker, folder
  manager, engine pop-ups) set `hidden_in_settings=True` in the registry
  but stay searchable when they render as a simple inline control.

## Naming and migration

- Settings never carry "Default ..." in key or label: a setting has one
  value, plus a hardcoded factory default used only by "Restore to
  default". The Audio section is "Audio", not "Audio & Defaults".
- Renamed keys (for example `default_voice` -> `voice`,
  `default_tts_provider` -> `tts_provider`, `supertonic_speed` retired
  into `speed`) migrate automatically: `SettingsService` canonicalizes
  legacy keys on load, accepts them in patches, folds retired values in,
  and drops the old keys on the next save. Saved values are never lost.
- The legacy PyQt app (`abogen-gui`) and the CLI read the same registry
  defaults and sync the legacy PyQt config aliases (`selected_voice`,
  `selected_format`, ...) in `settings_service.py`. The PyQt GUI keeps
  its own widget state while running; the known limitation is that it
  does not present the engine license acceptance dialog (the web UI is
  the enforced first-use point) and it has no Settings search.

## Guard tests

- `tests/test_single_source_settings.py` - registry uniqueness, no
  "Default ..." keys/labels, section/category ownership, legacy
  migration, and frontend source scans for retired keys.
- `frontend/src/__tests__/singleSourceSelection.test.ts` - no component
  redefines a setting/option list; shared selection pill and logic.
- `tests/test_settings_registry.py` - schema contract.
