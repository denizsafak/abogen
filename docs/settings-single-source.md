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
| Model options | `model_configs` stores only explicit per-model overrides (`request_options` / `session_options` / `load_options`) validated against the generated audio.cpp JSON schema. The backend filters the schema only for options Abogen configures separately: language, voice selection and per-voice directions, speed, text input, cloned voice transcripts and automatic eSpeak paths. Other model JSON options, including return timestamps, seed, phoneme rules, chunking, streaming and session tuning, remain editable. The shared `DynamicModelConfigModal` edits the remaining Generation & Quality and Session & Advanced options in both the WebUI and PyQt dialog; untouched values inherit the model JSON defaults. |

## How pages use it

- Settings shows every non-hidden setting, grouped by the registry
  sections/categories. Everyday essentials stay directly visible; settings
  marked `advanced=True` sit inside a collapsible "Advanced settings"
  disclosure per section that opens automatically during search or when an
  advanced value differs from default. Search results render the same
  `SettingsField` inline, grouped the same way, with the parent setting
  shown first for dependent (child) settings.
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
- Setting keys use their current canonical names only. Old `default_*`
  keys, retired keys and old patch aliases are not accepted; unknown keys
  fail validation.
- The optional PyQt6 app (`abogen-gui`) and the CLI read the same registry
  defaults. `settings_service.py` mirrors the shared values between the
  canonical keys and the active PyQt config keys (`selected_voice`,
  `selected_format`, `save_option`, `selected_output_folder`,
  `silence_duration`). The PyQt GUI keeps its own widget state while
  running; the known limitation is that it does not present the engine
  license acceptance dialog (the web UI is the enforced first-use point)
  and it has no Settings search.

## Guard tests

- `tests/test_single_source_settings.py` - registry uniqueness, no
  "Default ..." keys/labels, section/category ownership, and frontend
  source scans for retired keys.
- `frontend/src/__tests__/singleSourceSelection.test.ts` - no component
  redefines a setting/option list; shared selection pill and logic.
- `tests/test_settings_registry.py` - schema contract.
