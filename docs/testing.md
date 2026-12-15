# Testing Guide

This document describes the test layout, commands, categories, and CI
behavior for Abogen's single-core Python backend, plugin system, and React
frontend.

## Quick reference

Run commands from the repository root unless a step changes directory.

```bash
# Python backend (virtualenv with dev dependencies installed)
.venv/bin/python -m pytest tests/<file>.py -q
.venv/bin/pytest tests/ -q                 # full suite (1900+ tests)

# Python lint (correctness rules only)
.venv/bin/ruff check <paths>

# Python plugin auto-discovery
.venv/bin/python -m pytest tests/plugins/ -v

# Frontend tests, typecheck, and build
cd frontend
npm ci
npm test
npm run typecheck
npm run build
```

Install backend dev dependencies with `pip install -e ".[dev]"` (or the
equivalent `uv pip install` command). Frontend tests use Node's built-in
test runner with native TypeScript type stripping; CI uses Node 22, and
`npm ci` installs the locked dependencies.

After editing any file under `frontend/`, always run `npm run build` in
`frontend/`: the Python server serves the built SPA from
`abogen/adapters/http/static/`.

## Backend test categories

### 0. Auto-discovery plugin tests (`tests/plugins/`)

Purpose: test every plugin under `plugins/` without hand-maintaining one
generic test per plugin.

How discovery works: `tests/plugins/conftest.py` scans the shipped top-level
`plugins/` directory for directories containing `__init__.py` and exposes
parametrized fixtures (`plugin_ids`, `plugin_id`, `plugin_dir`,
`loaded_plugin`, `host_context`, `engine_config`, `create_engine`). Fixture
plugins are kept separate under `tests/fixtures/plugins/` (`fake_plugin`,
`import_error`, `invalid_api_version`, `invalid_capabilities`,
`missing_create_engine`, `missing_manifest`,
`missing_model_requirements`); `tests/contracts/test_loader_contract.py`
loads them directly to exercise loader and contract failure paths. Shipped
plugin auto-discovery never scans the fixtures directory.

`tests/plugins/test_all_plugins.py` checks:

- **Manifest structure**: required fields, ID matching directory name, API
  version format and compatibility, tuple capabilities, engine manifest.
- **Engine lifecycle**: `create_engine`, `dispose` idempotency, post-dispose
  behavior, session creation/disposal.
- **Capabilities**: declared capabilities are implemented (for example
  `voice_list` and `VoiceLister`).

Run:

```bash
.venv/bin/python -m pytest tests/plugins/ -v
.venv/bin/python -m pytest tests/plugins/ -v -k "kokoro"
.venv/bin/python -m pytest tests/plugins/ --collect-only
```

Adding a plugin:

1. Create `plugins/my_plugin/`.
2. Add `__init__.py` exporting `PLUGIN_MANIFEST`,
   `MODEL_REQUIREMENTS`, and `create_engine`.
3. Run `pytest tests/plugins/ -v -k my_plugin`; generic manifest, lifecycle,
   and capability tests discover it automatically.

Add plugin-specific tests in `tests/test_<plugin>_plugin.py` for real backend
integration (for example Kokoro's `KPipeline`), specific voice IDs, or
plugin-specific parameters. `tests/test_behavioral_regression.py` covers
public-API behavior parametrized across plugins.

### 1. Contract tests (`tests/contracts/`)

Purpose: pin the TTS plugin architecture contract and host components using
fakes, independent of any single engine.

The suite contains `test_manifest_contract.py`, `test_plugin_contract.py`,
`test_engine_contract.py`, `test_session_contract.py`,
`test_capabilities_contract.py`, `test_loader_contract.py`,
`test_plugin_manager_contract.py`, `test_types_contract.py`,
`test_errors_contract.py`, `test_host_context_contract.py`, and
`test_integration.py`, supported by `conftest.py` and `engine_contract.py`.

What it guarantees:

- Every plugin exposes `PLUGIN_MANIFEST`, `MODEL_REQUIREMENTS`, and
  `create_engine`; `create_engine` is atomic and cleans up on failure.
- `Engine.createSession()` returns a valid `EngineSession`; `Engine.dispose`
  and `EngineSession.dispose` are idempotent and never raise; post-dispose
  use raises `EngineError`.
- `EngineSession.synthesize()` returns `SynthesizedAudio` or raises
  `EngineError` while keeping the session usable.
- Capability interfaces, loader discovery/validation, manager caching and
  disposal, immutable value objects, and the error hierarchy behave as
  specified.

```bash
.venv/bin/python -m pytest tests/contracts/ -v
.venv/bin/python -m pytest tests/contracts/test_engine_contract.py -v
```

Auto-discovery tests validate shipped plugins end to end; contract tests
remain the place to pin host architecture internals and loader/manager edge
cases.

### 2. Behavioral regression (`tests/test_behavioral_regression.py`)

Purpose: verify user-facing behavior through the public API only
(`create_pipeline`, `Engine`, `EngineSession`, `PluginManager`).

It covers synthesis inputs (short, long, unicode, mixed scripts), voice
listing/selection, speed and parameters, error scenarios, disposal/resource
cleanup, and pipeline utilities, parametrized across Kokoro, Supertonic,
and mock plugins. The tests avoid internal class structure and model-loading
internals.

```bash
.venv/bin/python -m pytest tests/test_behavioral_regression.py -v
.venv/bin/python -m pytest tests/test_behavioral_regression.py -v -k "kokoro"
```

### 3. Security and privacy suites

These tests pin the hardening and privacy behavior documented in
[security-and-privacy.md](security-and-privacy.md). They use temporary
directories, `TestClient`, fake runners, and mock transports; no live
server or external network is required.

| File | Coverage |
|---|---|
| `tests/test_security_hardening.py` | Scaffold injection, derived session cookie, security headers, token-exchange rate limiting, filesystem jail (settings PATCH, draft commit, progress, sidecar siblings), OPDS SSRF and origin lock, saved-secret guards, provider header masking/round-trip, backup secret stripping, `0600` config/provider files, cover sniffing, EPUB archive caps, LLM regex caps, CWD plugin loading, voice-spec path rejection |
| `tests/test_security_loopback_login.py` | Loopback auto-login, derived cookie handling, Host/client checks |
| `tests/test_auth_token_resolution.py` | Token precedence (`--auth-token`, env, file, random), fail-closed validation, short-token rejection |
| `tests/test_http_api_contract.py` | FastAPI HTTP/SSE endpoints, middleware behavior, security headers, SPA serving, API response contracts |
| `tests/test_credential_origin_binding.py` | Credential origin binding and clearing on origin change, anchored uppercase env-reference grammar, API/import env-reference rejection with local-config support, provider redirect disabling, Replicate poll URL guards, integration saved-secret origin checks, remote provider path redaction |
| `tests/test_runtime_privacy.py` | CWD `.env` sensitive-key filtering and explicit `ABOGEN_ENV_FILE`, blank bind host normalization, private log directory/file permissions, token redaction and console-only book snippets, `Permissions-Policy: microphone=(self)`, ephemeral upload cleanup/startup sweep/shared ownership, ephemeral activity TTL and non-persistence, preview/take cache TTL and runtime cleanup |
| `tests/test_privacy_paths_and_permissions.py` | Atomic `0600` voice profiles/speaker configs/pronunciation/HF token/sidecars, `0700` cloned/designed voice directories, private `no-store` response headers, model selector and provider-param path injection guards, direct-text output jail, clear-cache safety, remote host path redaction and root aliases |
| `tests/test_listen_only_privacy.py` | Listen-Only idle TTL, session count and total text caps, HTTP 413/429 limits, zero disk writes, frontend book-player pagehide/unmount authenticated keepalive close |
| `tests/test_upload_limits.py` | Bounded streaming read of clone reference audio, early HTTP 413 on oversized uploads, upload handle closure on every path |
| `tests/test_artifact_cleanup.py` | Audio sink atomic temp files and abort cleanup, partial audio/metadata/cover/sidecar/subtitle removal on conversion failure, cancellation, and finalization or subtitle-executor failure while preserving pre-existing files |

Run targeted security checks with:

```bash
.venv/bin/python -m pytest tests/test_security_hardening.py -q
.venv/bin/python -m pytest tests/test_credential_origin_binding.py tests/test_runtime_privacy.py tests/test_privacy_paths_and_permissions.py tests/test_listen_only_privacy.py tests/test_upload_limits.py tests/test_artifact_cleanup.py -q
```

### 4. Performance regression suites

These tests guard the caching, streaming, and allocation bounds added to
keep library, job, synthesis, and export paths fast and bounded.

| File | Coverage |
|---|---|
| `tests/test_performance_caches.py` | Model store verified-state/size caches, model selection path cache per store revision, single-flight hardware detection, runtime/catalog cache reuse, settings/model-path cache invalidation on external edits, model manager status/catalog invalidation |
| `tests/test_performance_library_jobs.py` | Library scan walk/metadata caches and changed-event invalidation, throttled compact activity persistence, slim job list payloads, cached job metadata reads, reader manifest snapshot trimming and subtitle cache, single provider payload voice loads, unchanged sidecar write skipping and cache lookup |
| `tests/test_performance_synthesis_export.py` | EPUB3 streamed export, combined M4B mutagen finalization, batched tempo `apply_tempo_many`, worker PCM transfer and legacy file compatibility, worker session variant cache, Listen-Only pipeline reuse and lookahead joining, preview cache/normalization reuse, subtitle processor growth and log throttling, draft entity-analysis content cache, streamed draft upload helper, normalized chunking/regex cache bounds, draft chapter reuse in the conversion planner |

### 5. Unit, integration, and architecture tests (`tests/`)

The remaining `tests/test_*.py` modules cover individual domain,
application, adapter, and engine components plus cross-component
integration. Representative examples that exist in the suite:

- Parsing and text: `test_book_parser.py`, `test_text_extractor.py`,
  `test_text_normalization.py`, `test_chunk_helpers.py`,
  `test_domain_conversion_pipeline.py`, `test_split_pattern.py`,
  `test_subtitle_executor.py`.
- Conversion and export: `test_conversion_executor.py`,
  `test_conversion_executor_unified.py`, `test_conversion_planner.py`,
  `test_draft_service.py`, `test_exporters.py`, `test_epub_exporter.py`,
  `test_audio_buffer.py`, `test_domain_audio_sink.py`.
- Engines and runtime: `test_kokoro_plugin.py`, `test_supertonic_plugin.py`,
  `test_kokoro_batching.py`, `test_speech_queue.py`,
  `test_model_manager.py`, `test_model_residency.py`,
  `test_engine_runtime_architecture.py`, `test_model_storage_folders.py`.
- HTTP, live reader, and integration clients: `test_http_api_contract.py`,
  `test_live_reader.py`, `test_listen_only_and_memory_live.py`,
  `test_api_providers.py`, `test_calibre_opds.py`,
  `test_audiobookshelf_client.py`, `test_sse_shutdown.py`.
- Architecture, settings, CLI, and desktop guards:
  `test_architecture_layers.py` (domain/application/infrastructure
  boundaries), `test_single_source_settings.py`,
  `test_settings_registry.py`, `test_desktop_and_cli.py`,
  `test_voice_profiles.py`, `test_pyqt_progress.py`, `test_pyqt_cancel.py`.

The `tests/fixtures/` directory holds static sample assets used by parser
tests (for example `abogen_debug_tts_samples.epub`) and `fixtures/plugins/`
holds the loader and contract fixture plugins. The shipped plugin discovery
tests in `tests/plugins/` scan only the repository `plugins/` directory.

## Frontend tests

Frontend tests live in `frontend/src/__tests__/*.test.ts` and use Node's
built-in test runner (`node:test` and `node:assert/strict`) with native
TypeScript type stripping. `frontend/package.json` discovers all matching
test files through the quoted Node glob pattern:

```json
"test": "node --test \"src/__tests__/*.test.ts\""
```

There is no hardcoded file list, so adding a new
`frontend/src/__tests__/<name>.test.ts` file is enough for `npm test` to run
it. Current suites cover design tokens and docs rules, settings schema and
shared store behavior, dialogs and motion, accessible primitives, overlay
layering, query invalidation, settings categories, studio logic, voice
catalogues/cloners/designers, GPU fallback, reader search and typography,
scroll memory, player performance and keepalive behavior, SSE invalidation
coalescing, connection gates, and notification state.

```bash
cd frontend
npm test          # node --test "src/__tests__/*.test.ts"
npm run typecheck # tsc --noEmit
npm run build     # tsc -b && vite build -> abogen/adapters/http/static/
```

The frontend `tsconfig.json` excludes `src/__tests__` from the build/typecheck
project scope, so test-only files can use test runner imports without
affecting the production bundle.

## Test architecture

```text
tests/
├── conftest.py                  # Shared backend fixtures
├── fixtures/                    # Static sample files and loader fixture plugins
│   ├── abogen_debug_tts_samples.epub
│   └── plugins/                 # Fixture plugins for loader/contract tests
│       ├── fake_plugin/
│       ├── import_error/
│       ├── invalid_api_version/
│       ├── invalid_capabilities/
│       ├── missing_create_engine/
│       ├── missing_manifest/
│       └── missing_model_requirements/
├── plugins/                     # Auto-discovery tests for shipped plugins/ only
│   ├── conftest.py
│   └── test_all_plugins.py
├── contracts/                   # Plugin architecture contract tests
│   ├── conftest.py
│   ├── engine_contract.py
│   ├── test_manifest_contract.py
│   ├── test_plugin_contract.py
│   ├── test_engine_contract.py
│   ├── test_session_contract.py
│   ├── test_capabilities_contract.py
│   ├── test_loader_contract.py
│   ├── test_plugin_manager_contract.py
│   ├── test_types_contract.py
│   ├── test_errors_contract.py
│   ├── test_host_context_contract.py
│   └── test_integration.py
├── test_behavioral_regression.py
├── test_security_hardening.py
├── test_credential_origin_binding.py
├── test_runtime_privacy.py
├── test_privacy_paths_and_permissions.py
├── test_listen_only_privacy.py
├── test_upload_limits.py
├── test_artifact_cleanup.py
├── test_performance_caches.py
├── test_performance_library_jobs.py
├── test_performance_synthesis_export.py
└── ...                          # Other unit, integration, and architecture tests

frontend/src/__tests__/
└── *.test.ts                    # Discovered by node --test glob
```

## Adding tests for a new plugin

### Auto-discovery tests (automatic)

No manual test file is required when you add a valid plugin to `plugins/`:

1. Create `plugins/my_plugin/`.
2. Add `__init__.py` exporting `PLUGIN_MANIFEST`, `MODEL_REQUIREMENTS`, and
   `create_engine`.
3. Run `pytest tests/plugins/ -v -k my_plugin`.

The generic tests check manifest structure, API version compatibility, engine
creation/dispose behavior, and declared capability implementations.

### Plugin-specific tests

Create `tests/test_my_plugin_plugin.py` for integration with the real backend
or model, specific voice IDs and behavior, and plugin-specific parameters.
Add public-API cases to `tests/test_behavioral_regression.py` when practical so
they run across all plugins.

### Contract tests

Auto-discovery covers shipped plugin contract validation. Add or update
tests under `tests/contracts/` only when changing host architecture
components such as the loader, plugin manager, engine/session base classes,
capabilities, or value types. Loader/contract fixture plugins live under
`tests/fixtures/plugins/`, never under `tests/plugins/` or `plugins/`.

## Continuous Integration

The CI workflow is `.github/workflows/test_pip.yml` (the README badge points
to it). It triggers on pushes to `main`, pull requests, and manual
`workflow_dispatch`, with path filters covering Python, tests, plugins,
frontend, documentation, Docker/compose files, and workflow changes. Both
jobs run with `permissions: contents: read` and pinned action commit SHAs.

- **Backend job (`test`)**: matrix of `ubuntu-latest`, `macos-14`, and
  `windows-latest` on Python 3.12 with `fail-fast: false`. Steps install
  `uv`, install `libegl1` on Ubuntu, run `uv pip install --system .[dev]`,
  and run `pytest tests/ -v --tb=short` with `QT_QPA_PLATFORM=offscreen`.
- **Frontend job (`frontend`)**: `ubuntu-latest` with Node 22 and npm cache
  keyed on `frontend/package-lock.json`. Steps run `npm ci`, `npm test`,
  `npm run typecheck`, and `npm run build` in `frontend/`.

The separate `.github/workflows/test_publish.yml` workflow builds the Docker
image as a smoke test and pushes to GHCR only when the manual `push` input is
true.

## Test design principles

- **Contract tests**: no mocks for the system under test, strict assertions
  on types and behavior, architecture documented in test names, fail fast on
  contract violations.
- **Behavioral tests**: public API only, parametrized across plugins,
  realistic inputs, no implementation coupling.
- **Security and privacy tests**: pin origin binding, secret/permission
  boundaries, jail containment, upload limits, and cleanup behavior using
  temporary paths and mock HTTP transports.
- **Frontend tests**: scope assertions to observable contracts, source/style
  invariants, and design tokens; avoid brittle exact snapshot markup where a
  semantic or structural assertion is enough.
- **General**: fast, isolated, deterministic, and descriptively named
  `test_<component>_<scenario>_<expected>`. Do not leave test servers running
  after verification.
