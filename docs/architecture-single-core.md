# Abogen Single-Core Architecture

**Status:** Implemented. This document describes the current single-core codebase and the contracts that keep the web server, CLI, and legacy PyQt GUI on one core.

---

## 1. Vision, Goals and Constraints

Abogen uses a **Single-Core, Web-First Architecture**. The local server, standalone server, Docker image, headless CLI, and legacy PyQt GUI all execute the same Python core (`domain` + `application` + `infrastructure` + `tts_plugin` + `integrations` + `epub3`). There are exactly two hosts: the FastAPI HTTP/SSE server with the React + TypeScript frontend, and the optional legacy PyQt6 GUI (`abogen-gui`).

### Goals
- **One conversion path:** every interface calls `application.run_conversion()`.
- **One job and draft lifecycle:** queueing, persistence, pause/resume, cancel, retry, and multi-step book preparation live in `application/`, independent of any UI.
- **One frontend:** React + TypeScript + Tailwind + Vite talking to the typed HTTP/SSE API.
- **Parity by construction:** subtitles, multi-speaker, word substitutions, EPUB3, model downloads, and integrations are implemented once in the core.
- **Zero-friction install:** `uv tool install abogen[cuda]`, `WINDOWS_INSTALL.bat`, PyPI wheels, and Docker all keep working with zero Node runtime required for end users.

### Hard Constraints
- Python `>=3.10, <3.13` and existing PyTorch extras (`cuda`, `cuda126`, `cuda130`, `rocm`) remain unchanged.
- All segmentation, token-granularity, GPU-batching, and `SpeechQueue` invariants in `AGENTS.md` remain strictly enforced.
- The test suite (`python -m pytest tests/ -q`, 1900+ tests) stays green.
- **True offline operation:** zero runtime CDN dependencies; all JS/CSS/fonts/libraries (including `epubjs` and `jszip`) are bundled into the static build.
- MIT license and the entry points `abogen`, `abogen-server`, `abogen-cli`, and `abogen-gui` remain supported.

### Legacy Surfaces Removed
- `abogen/webui/`: Flask blueprints, Jinja templates, htmx/vanilla JS, `webui/service.py`, and the `Flask` dependency are gone.
- Root legacy shims and dead modules: `abogen/gui.py`, `abogen/main.py`, `abogen/queue_manager_gui.py`, `abogen/voice_formula_gui.py`, `abogen/queued_item.py`, `abogen/heteronym_overrides.py`, `abogen/voice_metadata.py`, `abogen/debug_tts_samples.py`.
- Dead domain/application/pyqt modules: `abogen/domain/speaker_metadata.py`, `abogen/application/chapter_selection.py`, `abogen/pyqt/conversion_adapter.py`.
- Duplicate pre-download entry points, the stale `abogen/frontend/` directory, and the generated frontend OpenAPI schema file are gone; the frontend keeps its typed client in `frontend/src/api/`.

`abogen/pyqt/` was **not** retired. By project decision the two hosts are the web server and the legacy PyQt GUI (`abogen-gui`, optional `abogen[pyqt]` extra), so PyQt6 and pygame stay as that extra's dependencies. The PyQt package lives at the top-level `abogen/pyqt/`, not under `abogen/adapters/`.

---

## 2. Package Layout and Dependency Rules

Dependencies point strictly downward for the core packages. `tests/test_architecture_layers.py` asserts these boundaries by parsing imports on every test run.

```
abogen/
  bootstrap.py, shutdown.py, offline_mode.py, constants.py,
  utils.py, check_cuda.py, is_nvidia.py   # root allowlist only
  domain/                                 # pure logic; includes normalization/ package
  application/                            # use cases, queues, persistence; engines/ runtime services
  infrastructure/                         # exporters, subtitle writers, JSON store, huggingface.py,
                                          # pronunciation_store.py
  integrations/                           # audiobookshelf.py, calibre_opds.py, llm.py
  tts_plugin/                             # plugin loader/manager, manifests, engine protocols,
                                          # API providers, model_runtime/ backends
  epub3/                                  # EPUB 3 Media Overlays exporter
  adapters/http/                          # FastAPI app, routers, SSE, security, launcher, server
  adapters/cli/                           # abogen-cli entry point
  pyqt/                                   # legacy PyQt6 GUI host (top-level, not an adapter layer)
plugins/                                  # 14 built-in local TTS plugins (packaged with the wheel)
frontend/                                 # React + Vite + TS SPA (not included as source in the wheel)
tests/
```

### Root Allowlist
Only seven Python modules remain at the top level of `abogen/` (besides `__init__.py` and `VERSION`):
`bootstrap.py`, `shutdown.py`, `offline_mode.py`, `constants.py`, `utils.py`, `check_cuda.py`, and `is_nvidia.py`.

Domain logic previously loose in the package root now lives in its layer: `domain/chunking.py`, `domain/text_extractor.py`, `domain/subtitle_utils.py`, `domain/speaker_analysis.py`, `domain/speaker_configs.py`, `domain/entity_analysis.py`, `domain/voice_formulas.py`, `domain/voice_profiles.py`, `domain/voice_cache.py`, and the `domain/normalization/` package (which absorbs the former root `kokoro_text_normalization`, `normalization_settings`, `spacy_utils`, `spacy_contraction_resolver`, and `word_substitution` modules while preserving the existing `abogen.domain.normalization` public API). Other moves: `integrations/llm.py`, `infrastructure/huggingface.py`, `infrastructure/pronunciation_store.py`, and `pyqt/book_parser.py`.

### Layer Rules
| Package | Responsibilities | Allowed Imports | Forbidden Imports |
|---|---|---|---|
| `abogen/bootstrap.py`, `shutdown.py`, `offline_mode.py`, `constants.py`, `utils.py`, `check_cuda.py`, `is_nvidia.py` | Process-wide environment setup (`c10.dll` preload on Windows, `HF_HUB_*`, ROCm `MIOPEN_*`, Apple MPS fallback, logging), shutdown, offline mode, shared constants and path/config helpers, hardware probes | stdlib, small utility dependencies, lazy `torch` probes; `shutdown.py` has an optional lazy PyQt6 cleanup hook | `fastapi`, `flask`, `abogen.adapters`, `abogen.pyqt` |
| `abogen/domain/` | Pure business logic, dataclasses, `SETTINGS_REGISTRY`, segmentation, normalization, subtitles, `SpeechQueue`, voice and model helpers | stdlib, `numpy`, other `domain/` modules | `application/`, `infrastructure/`, `adapters/`, web/GUI libraries |
| `abogen/application/` | Orchestration, `run_conversion`, `JobManager`, `DraftService`, `ModelManager`, `SettingsService`, `EventBus`, storage, runtime services (`engines/`) | `domain/`, `infrastructure/` and `integrations/` via ports/factories | `adapters/`, `fastapi`, `starlette`, `flask`, `PyQt6` |
| `abogen/infrastructure/`, `abogen/tts_plugin/`, `abogen/integrations/`, `abogen/epub3/` | Concrete I/O: ffmpeg/audio sinks, subtitle writers, M4B/EPUB3 exporters, JSON and pronunciation stores, Hugging Face tracking, TTS plugins and API providers, Audiobookshelf, Calibre OPDS, LLM client, runtime backends | `domain/`, `application/` ports, third-party engine/IO libraries | `adapters/`, web/GUI libraries |
| `abogen/adapters/` | `http/` (FastAPI, Pydantic DTOs, SSE, security, static SPA, local launcher, standalone server) and `cli/` (entry points) | Everything above | Nothing outside `adapters/` may import `adapters/` |
| `abogen/pyqt/` | Legacy PyQt6 desktop host (`abogen-gui`) sharing the core; includes `book_parser.py` | Core packages, PyQt6/pygame | Must not be imported by core packages or `adapters/` |

### Built-in TTS Plugin Packaging and List
Built-in TTS plugins stay at top-level `plugins/`, are imported as `plugins.<name>.*`, and are packaged explicitly through `[tool.hatch.build.targets.wheel] packages = ["abogen", "plugins"]` in `pyproject.toml` and `COPY plugins ./plugins` in the root `Dockerfile`. `PluginManager.discover()` scans the shipped `plugins/` directory first, never loads a `plugins/` folder from the current working directory implicitly, and also supports user-installed plugins in `<settings_dir>/plugins/` or `ABOGEN_PLUGINS_DIR`.

The 14 built-in plugins are:
`kokoro`, `supertonic`, `kitten_tts`, `pocket_tts`, `chatterbox`, `qwen3_tts`, `voxcpm`, `audio8_tts`, `dots_tts`, `index_tts`, `breeze_tts_2`, `omnivoice`, `cosyvoice`, and `moss_tts_nano`.

Optional runtimes are installed on demand from the Models UI. Most optional engine extras are declared in `[project.optional-dependencies]` in `pyproject.toml`; CosyVoice 3 and MOSS-TTS-Nano run in isolated Python runtimes described by their engine manifests and do not have pip extras. License metadata and first-use acceptance gates are recorded in `docs/licensing-and-terms.md`.

---

## 3. Core Application Services

Six cohesive services in `abogen/application/` expose the backend to the HTTP server, CLI, and PyQt GUI without UI coupling. Engine runtime services live under `abogen/application/engines/`.

### 3.1 `ConversionService` (`run_conversion`)
`abogen/application/conversion_service.py` is the single conversion entry point:
- **Subtitle and timestamp input:** handled by `application/subtitle_executor.py`, driven by `request.subtitle_input: SubtitleInputConfig` (including `use_silent_gaps` and `subtitle_speed_method: "tts" | "ffmpeg"`).
- **Word substitutions:** modeled as `WordSubstitutionConfig` in `conversion_planner.py` for all sources.
- **Cooperative pause and cancel (`ConversionControl`):**
  - **Push events:** `EventSink.emit(event: JobEvent)` for `LogEvent`, `ProgressEvent`, `ChapterEvent`, `StatusEvent`, and `ArtifactEvent`.
  - **Pull control:** `control.check()` raises `ConversionCancelled` if cancelled or blocks on `pause_event.wait()` if paused. It is called strictly between segments/chapters, never inside the TTS engine generator (honoring `AGENTS.md`).
- **No blocking UI prompts:** the core never waits on a user dialog inside a worker thread. All decisions are resolved during preparation before enqueueing.

### 3.2 `JobManager` and SQLite Persistence
`abogen/application/job_manager.py` uses `abogen/application/storage.py`:
- **Data model:** `Job = ConversionRequest + JobState + JobResult`, with artifacts, chapter paths, progress, logs, and timestamps.
- **Single worker thread:** one dedicated background thread executes conversions sequentially, protecting GPU VRAM and CUDA context.
- **SQLite WAL store (`<settings_dir>/abogen.db`):** stdlib `sqlite3` in WAL mode with `jobs`, `job_events` (indexed by `(job_id, seq)`), `drafts`, and schema migrations. The runtime uses non-persistent in-memory storage where configured, and retains automatic one-time migration of legacy `state.json` data when present.
- **Exact SSE replay:** persisted event sequence numbers provide `Last-Event-ID` replay on reconnect.
- **Batch enqueue:** `enqueue_batch(requests)` supports dropping multiple `.txt`/`.srt`/`.epub` files sharing a settings template.

### 3.3 `DraftService` (Source Analysis and Preparation)
`abogen/application/draft_service.py` replaces the old wizard and PyQt book dialogs:
- `create_draft(source_path | direct_text | opds_book) -> Draft` detects `epub`, `pdf`, `md`, `txt`, `srt`/`vtt`/`ass`, and `timestamp_text`; extracts metadata, cover, chapter tree, character counts, and default chapter selection; and persists draft state.
- Progressive Studio operations update chapter selection/order/titles, per-chapter voice/formula overrides, and chunk level (`paragraph`/`sentence`); run speaker analysis (`domain/speaker_analysis.py`) and entity analysis (`domain/entity_analysis.py`); manage pronunciation and manual overrides; and assign speaker configs and voices.
- `commit_draft(draft_id, overrides) -> Job` turns a draft into a queued job.
- **Fast path:** `POST /api/jobs` accepts a source plus options directly for quick conversions.

### 3.4 `EventBus` (Thread-Safe Sync to Async Bridge)
`abogen/application/events.py`:
- Publishes typed events (`LogEvent`, `ProgressEvent`, `ChapterEvent`, `StatusEvent`, `ArtifactEvent`, `ModelDownloadEvent`) with a global monotonic `seq`.
- Coalesces `ProgressEvent` bursts (from GPU batching in `plugins/kokoro/batching.py`) to at most 4 Hz per job while flushing terminal events immediately.
- Bridges synchronous worker threads (`JobManager`, `ModelManager`) to async FastAPI SSE subscribers via `asyncio.AbstractEventLoop.call_soon_threadsafe`.

### 3.5 `ModelManager` and Engine Runtime Services
`abogen/application/model_manager.py`, `abogen/application/engines/`, and `abogen/domain/engine_manifest.py` replace `pyqt/predownload_gui.py`'s download logic and remove the global Qt signal dependency:
- Reports cached/installed status for Kokoro weights, Kokoro voices, Supertonic models, spaCy language models, and optional engine variants; downloads models with cancel support and streams progress through `EventBus` (`ModelDownloadEvent`).
- Hooks Hugging Face telemetry through a UI-agnostic observer in `abogen/infrastructure/huggingface.py` instead of a PyQt signal emitter.
- Manages manifest-driven variants, isolated runtimes, the model store (`engines/model_store.py`), native audio.cpp runtime installs (`engines/native_runtime.py`), residency and memory budgets (`engines/residency.py`, `engines/memory_budget.py`), capability routing (`engines/selection.py`), and the runtime manager (`engines/runtime_manager.py`).
- Enforces versioned first-use license acceptance (`accepted_engine_licenses`) before selecting or downloading gated engines.

### 3.6 `SettingsService`
`abogen/application/settings_service.py` unifies settings persistence for all hosts:
- `SETTINGS_REGISTRY` in `abogen/domain/settings_core.py` is the single source for keys, labels, descriptions, defaults, options, and search keywords.
- Settings carry `scope: Literal["all", "desktop", "server"]`, `category` (for example `output`, `voice`, `chapters`, `subtitles`, `normalization`, `speakers`, `llm`, `integrations`, `system`), and `ui_widget` metadata.
- `GET /api/settings/schema` lets the Settings UI render directly from the registry while complex integrations keep custom sections.
- Backups in `application/settings_backup.py` strip literal secrets and reject untrusted environment references as described in `docs/security-and-privacy.md`.

---

## 4. Process Model and the Two Hosts

One Python process runs FastAPI + Uvicorn + the core services.

```
Local Mode (`abogen [file...]`)                Web / Docker Mode (`abogen-server`)
┌─────────────────────────────────────┐        ┌─────────────────────────────────────┐
│ Single Python Process               │        │ Single Python Process               │
│  ├─ bootstrap()                     │        │  ├─ bootstrap()                     │
│  ├─ FastAPI + Uvicorn (bg thread)   │        │  ├─ FastAPI + Uvicorn (main thread) │
│  │   127.0.0.1:<random_port>        │        │  │   $ABOGEN_HOST:$ABOGEN_PORT      │
│  ├─ Core (JobManager, Torch/CUDA)   │        │  ├─ Core (JobManager, Torch/CUDA)   │
│  └─ default browser tab (main thr.) │        │  └─ (No GUI host)                   │
│                                     │        └──────────────────▲──────────────────┘
│                                     │                           │ HTTP + SSE
└─────────────────────────────────────┘                   User's Browser
```

### The Local Server Launcher (`abogen`)
There are two Abogen hosts:

1. **The web server** (`abogen`, `abogen-server`): the FastAPI/SPA server. The `abogen` command (`abogen/adapters/http/launcher.py`) binds loopback, stages any file arguments as drafts, opens the launch URL in the user's default browser (a plain browser tab), and blocks until shutdown.
2. **The legacy PyQt GUI** (`abogen-gui`, optional `abogen[pyqt]` extra): the desktop app at `abogen/pyqt/main.py`, sharing the core services.

- **CLI file arguments ("Open with Abogen"):** `abogen /path/to/book.epub` registers the paths as initial drafts before opening the browser.
- **Graceful shutdown:** Ctrl+C or the Jobs Quit Server control halts Uvicorn, calls `JobManager.shutdown()`, terminates child `ffmpeg` processes, restores sleep prevention, and flushes CUDA memory.

---

## 5. Security Model

A local HTTP server on `127.0.0.1` is reachable from malicious tabs in the user's browser unless hardened. The full threat model, privacy inventory, and operator checklist are in `docs/security-and-privacy.md`.

| Threat | Defense |
|---|---|
| **Unauthorized local access (Local server)** | Optional per-launch token. Opening `/?t=<token>` exchanges it for an `HttpOnly`, `SameSite=Lax` derived session cookie and redirects (`303`) to a validated relative path with `Referrer-Policy: no-referrer`. Access logs scrub `?t=`. Loopback browsers can auto-login unless disabled. |
| **DNS Rebinding** | Middleware strictly validates the `Host` header against allowed bind hosts (`127.0.0.1:<port>`, `localhost:<port>`, or configured `ABOGEN_ALLOWED_HOSTS`). |
| **Cross-Site Request Forgery (CSRF)** | Strict `Origin`/`Referer` validation on non-`GET`/`HEAD` requests plus the custom header `X-Abogen-Client: 1`. |
| **LAN / Docker Deployment (`0.0.0.0`)** | Non-loopback binds fail closed without a token unless `--no-auth` is explicit. The filesystem browser is jailed to `ABOGEN_UPLOAD_ROOT`, `ABOGEN_OUTPUT_DIR`, and `ABOGEN_MEDIA_ROOTS`, and host-only actions are disabled at API and capability level. |
| **Secret and path handling** | Secrets are stored owner-only (`0600`), origin-bound, masked in responses, stripped from backups, and rejected from API writes when supplied as environment references. See `docs/security-and-privacy.md`. |
| **Untrusted book input** | EPUB archive caps, XML DTD rejection, cover magic-byte sniffing, parser limits, output escaping, atomic writes, and cleanup on failure. |

---

## 6. HTTP API and Event Contract

Served by FastAPI in `abogen/adapters/http/` (app factory in `app.py`, routers in `routers/`, SSE in `sse.py`). The frontend keeps typed DTOs and client calls in `frontend/src/api/` (`types.ts`, `http.ts`, `client.ts`, `sse.ts`).

### Resource Map (Current Routers)

| Resource | Endpoints | Covers |
|---|---|---|
| **System and Capabilities** | `GET /api/health`, `GET /api/capabilities`, `GET /api/fs/roots`, `GET /api/fs/list`, `POST /api/fs/mkdir`, `POST /api/system/open-path`, `POST /api/system/clear-cache`, `POST /api/system/shortcut`, `POST /api/system/shutdown` | Runtime capability flags (`local_machine`, host actions, GPU/engine info), jailed filesystem browser, host actions |
| **Drafts and Sources** | `GET/POST /api/drafts`, `POST /api/drafts/upload`, `POST /api/drafts/path`, `POST /api/drafts/text`, `GET/PATCH/DELETE /api/drafts/{id}`, `POST /api/drafts/{id}/analyze-speakers`, `POST /api/drafts/{id}/analyze-entities`, `GET/POST /api/drafts/{id}/cover`, `POST /api/drafts/{id}/chapters/preview-processed`, `POST /api/drafts/{id}/commit` | Preparation Studio, source analysis, cover editing, chapter preview, job creation |
| **Jobs and Queue** | `GET/POST /api/jobs`, `POST /api/jobs/batch`, `POST /api/jobs/clear-finished`, `GET /api/jobs/{id}`, `GET /api/jobs/{id}/events`, `POST /api/jobs/{id}/{pause,resume,cancel,retry,reorder}`, `DELETE /api/jobs/{id}`, `GET /api/jobs/{id}/cover`, `GET /api/jobs/{id}/chapters`, `POST /api/jobs/{id}/chapters/{index}/regenerate`, `GET /api/jobs/{id}/artifacts/{kind}`, `POST /api/jobs/{id}/audiobookshelf` | Job queue, chapter regeneration, artifacts (Range-enabled audio), book covers, Audiobookshelf send |
| **Library and Progress** | `GET/POST/DELETE /api/library/folders`, `GET /api/library/folders/books`, `GET /api/library/books`, `PUT/POST /api/library/books/finished`, `GET /api/library/folders/{audio,epub,cover,reader/manifest}`, `GET/PUT/POST/DELETE /api/progress...` | Book folder library, completed-book reader and sidecar playback progress |
| **Listen-Only** | `POST /api/listen-only/sessions`, `GET/DELETE /api/listen-only/sessions/{id}`, `POST /api/listen-only/sessions/{id}/{cursor,seek,pause}`, `PATCH /api/listen-only/sessions/{id}/{config,settings}`, `GET /api/listen-only/sessions/{id}/audio/...` | RAM-only listen-only sessions with caps and TTL |
| **Events (SSE)** | `GET /api/events` | Single multiplexed stream with `Last-Event-ID` replay |
| **Voices, Speakers, Clones** | `GET /api/voices/catalog`, `GET/POST/DELETE /api/voices/profiles...`, `POST /api/voices/profiles/{name}/duplicate`, `POST /api/voices/profiles/reorder`, `POST /api/voices/profiles/import`, `GET /api/voices/profiles/export`, `POST /api/voices/preview`, `POST /api/voices/warmup`, `GET/POST/DELETE /api/speakers/configs`, `GET /api/voices/clones`, `POST /api/voices/clones/{analyze,process,transcribe,preview}` | Voice catalog, profiles, previews, speaker casts, cloned-voice analysis and processing |
| **Overrides and Normalization** | `GET/POST/DELETE /api/overrides/pronunciations`, `POST /api/normalization/preview` | Global pronunciation dictionary and normalization preview |
| **Integrations** | `GET /api/integrations/calibre/feed`, `POST /api/integrations/calibre/{test,import}`, `POST /api/integrations/audiobookshelf/{test,folders}`, `GET /api/integrations/llm/status`, `POST /api/integrations/llm/{models,preview}` | Calibre OPDS, Audiobookshelf, LLM model discovery and preview |
| **Models and Providers** | `GET /api/models/status`, `GET /api/models/memory`, `POST /api/models/unload`, `GET /api/models/catalog`, `GET /api/models/engines`, `GET/PUT /api/models/storage...`, `POST/DELETE /api/models/variants/{id}...`, `POST /api/models/engines/{id}/runtime/...`, `POST /api/models/{id}/{install,download}`, `POST /api/models/download`, `POST /api/models/download/cancel`, `POST/DELETE /api/models/spacy/{name}`, `GET/PUT/DELETE/POST /api/models/hf-token...`, `GET/POST /api/providers`, `POST /api/providers/{reload,default,api,api/test,api/config,scaffold}`, `DELETE /api/providers/api/{id}` | Model catalogue, downloads, isolated runtimes, residency, Hugging Face token, API provider configuration and scaffold |
| **Settings and Activity** | `GET/PATCH /api/settings`, `POST /api/settings/reset`, `GET /api/settings/schema`, `GET /api/settings/export`, `POST /api/settings/import`, `GET /api/activity`, `GET /api/activity/summary`, `POST /api/activity/clear`, `GET /api/activity/{id}/log`, `POST /api/activity/{id}/{cancel,pause,resume,retry}`, `DELETE /api/activity/{id}` | Settings store, backups, activity history and log retrieval |

### Single Multiplexed SSE Protocol (`GET /api/events`)
- **One SSE connection per browser tab** prevents exhausting the 6-connection HTTP/1.1 browser limit.
- Every event frame carries `id: <global_seq>`, `event: <type>`, and a JSON payload:
  ```json
  { "seq": 482, "type": "job.progress", "job_id": "abc123", "ts": 1765034800.12, "data": { "progress": 0.42, "etr": "00:03:18", "chapter": "Chapter 4" } }
  ```
- Event types include `job.status`, `job.progress` (coalesced to at most 4 Hz), `job.log`, `job.artifact`, `model.progress`, and `heartbeat` (every 15 seconds to keep reverse proxies alive).
- On reconnect, `EventSource` sends `Last-Event-ID`; the server replays missed events from SQLite `job_events` (with `resync_required` if the client was offline too long).

---

## 7. Frontend Stack and UX Architecture

### Tech Stack (`frontend/` at repo root, build-time only)
- **Framework:** React 19 + TypeScript + Vite
- **Styling and components:** Tailwind CSS v4, shared primitives in `frontend/src/components/ui/`, Lucide icons, bundled Inter and JetBrains Mono fonts (`@fontsource/*`)
- **Data and routing:** TanStack Query (cache invalidated and updated live by the single SSE client), React Router, handwritten typed API client in `frontend/src/api/`
- **Bundled reader libraries:** `epubjs` and `jszip` installed via npm, zero CDN calls
- **Audio:** native HTML5 `<audio>` plus Web Audio API preview and playback helpers

### UX Structure (Current Pages)
- **Routes:** `/` and `/new` (`NewAudiobookPage`, with `/new/:draftId` for prepared drafts), `/library` (`LibraryPage`), `/books/:jobId` (`BookDetailPage`), `/books/:jobId/reader` and `/listen/:sessionId` (`ReaderPage`), `/voices` (`VoicesPage`), `/activity` (`ActivityPage`), `/models` (`ModelsPage`), `/settings` and `/settings/:section` (`SettingsPage`), and legacy redirects (`/queue` to library, `/studio/:draftId` and `/jobs/:jobId` to their current routes, `/overrides` to pronunciation settings).
- **New Audiobook and Studio:** drop zone, file/folder picker, pasted text, chapter controls, speaker and entity analysis, voice selection, and settings from the shared store.
- **Library and Book Detail:** library folders, queue and book cards, live progress and ETR, logs, artifact downloads and reveal, send to Audiobookshelf, and open in Reader.
- **Reader:** synchronized live and completed-book reader, original EPUB view in a sandboxed iframe, search, typography and scroll memory, and Listen-Only mode.
- **Voices:** voice catalog, Kokoro mixer, cloning and designing studios, engine license acceptance dialogs, and voice previews.
- **Models:** local engines, variants, isolated runtime installs, API providers, offline model storage folders, GPU memory panel, and Hugging Face token settings.
- **Settings:** registry-driven categories (`General`, `Audio`, `Folders`, `Pronunciations`, `Reader`, `System`, `Backup`), instant-apply shared store, searchable fields, and validation/restore actions.
- **Shared shell:** collapsible sidebar, `CommandPalette`, `ConnectionGate` and connection screens, toasts and dialogs, shared overlay stack and motion tokens, and `BookPlayerBar`.
- **Design system:** tokens live in `frontend/src/styles/globals.css` and are documented in `DESIGN.md` and `docs/design-system.md`.

---

## 8. Package Layout, Build and Distribution

### Entry Points (`pyproject.toml`)
- `abogen` (`gui-scripts`): starts the local server and opens the default browser (`abogen.adapters.http.launcher:main`), accepts optional file path arguments (`abogen book.epub`).
- `abogen-cli` (`scripts`): unified CLI (`abogen.adapters.cli.main:main`); defaults to the local server launcher and supports headless subcommands such as `abogen-cli convert ...` and `abogen-cli models`.
- `abogen-server` (`scripts`): starts the HTTP server only (`abogen.adapters.http.server:main`).
- `abogen-gui` (`scripts`): legacy PyQt6 GUI (`abogen.pyqt.main:main`, optional `abogen[pyqt]` extra).

### Optional Dependency Extras
`pyproject.toml` declares the PyTorch extras (`cuda`, `cuda126`, `cuda130`, `rocm`), `pyqt`, `kokoro`, `supertonic`, and the optional engine extras `kitten`, `pocket`, `chatterbox`, `qwen3`, `voxcpm`, `audio8`, `dots`, `indextts`, `breeze`, `omnivoice`, plus `dev`. CosyVoice 3 and MOSS-TTS-Nano use isolated runtimes installed from their engine manifests and are intentionally not pip extras; `docs/licensing-and-terms.md` records the same packaging facts.

### Packaging and Build Pipeline
1. **Hatchling and `build_pypi.py`:**
   - `pyproject.toml` includes `packages = ["abogen", "plugins"]`.
   - `frontend/dist/` builds into `abogen/adapters/http/static/` (gitignored, included in wheels/sdists via `[tool.hatch.build.targets.wheel] artifacts = ["abogen/adapters/http/static/**"]`).
   - `build_pypi.py` and CI run `npm ci && npm run build` before `python -m build`, and the wheel guard fails loudly if `abogen/adapters/http/static/index.html` is missing.
   - In editable development mode without built static files, FastAPI serves a helper page pointing to `cd frontend && npm run dev` (Vite proxies `/api` to FastAPI).
2. **Multi-Stage Docker (root `Dockerfile`):**
   - Stage 1 (`node:22-slim`): builds the frontend.
   - Stage 2 (`nvidia/cuda` runtime or CPU variant): installs Python dependencies, copies `abogen/` and `plugins/`, and copies only the built static files from Stage 1. The runtime image has zero Node.js.
3. **`WINDOWS_INSTALL.bat`:**
   - Stable mode (PyPI) works out of the box because the wheel already contains the built frontend.
   - Development mode downloads the latest prebuilt `frontend-dist.tar.gz` artifact from GitHub Releases (or detects Node if present) so Windows users without Node never see a broken UI.

---

## 9. Verification and Architecture Contracts

- **Layer boundaries:** `tests/test_architecture_layers.py` enforces that core packages never import UI/adapters (`fastapi`, `starlette`, `flask`, `PyQt6`, `webview`, `abogen.pyqt`, `abogen.adapters`) and that `domain/` never imports `application/` or `infrastructure/`. It also guards removal of the custom weights feature.
- **HTTP/SSE and security contracts:** `tests/test_http_api_contract.py`, `tests/test_security_hardening.py`, `tests/test_credential_origin_binding.py`, `tests/test_runtime_privacy.py`, `tests/test_privacy_paths_and_permissions.py`, `tests/test_listen_only_privacy.py`, `tests/test_upload_limits.py`, and `tests/test_artifact_cleanup.py`.
- **Plugin contracts:** `tests/contracts/` pins loader, manifest, engine, session, capability, host context, and error contracts against fixture plugins under `tests/fixtures/plugins/`. `tests/plugins/` runs generic auto-discovery tests against the shipped `plugins/` directory only.
- **Desktop, CLI, settings, and engine tests:** `tests/test_desktop_and_cli.py`, `tests/test_single_source_settings.py`, `tests/test_settings_registry.py`, `tests/test_model_manager.py`, `tests/test_model_residency.py`, `tests/test_engine_runtime_architecture.py`, `tests/test_kokoro_batching.py`, `tests/test_speech_queue.py`, and `tests/test_behavioral_regression.py`.
- **Frontend tests and build:** `cd frontend && npm test && npm run typecheck && npm run build`. Suites live in `frontend/src/__tests__/*.test.ts` and include design-token/document checks.
- **CI:** `.github/workflows/test_pip.yml` runs the backend pytest matrix (`ubuntu-latest`, `macos-14`, `windows-latest`, Python 3.12) and the frontend install, tests, typecheck, and build. The publish workflow builds the Docker image as a smoke test and only pushes on explicit input. Full test guidance is in `docs/testing.md`.

---

## 10. Key Decisions

| Topic | Decision |
|---|---|
| **Desktop Shell** | Two hosts only: the web server (`abogen`/`abogen-server`, opens a default browser tab) and the legacy PyQt GUI (`abogen-gui`, top-level `abogen/pyqt/`) |
| **Persistence** | Stdlib `sqlite3` in WAL mode with event replay and draft storage; in-memory runtime storage where configured |
| **SSE Transport** | One multiplexed `/api/events` stream per tab with `Last-Event-ID` replay |
| **Source Preparation** | Stateful `DraftService` plus fast-path direct conversion via `POST /api/jobs` |
| **Model Management** | `ModelManager` plus `application/engines/` runtime services, manifest-driven variants, isolated runtimes, and UI-agnostic Hugging Face observer in `infrastructure/huggingface.py` |
| **Plugin Packaging** | 14 shipped plugins under top-level `plugins/`, explicitly packaged in the wheel and Docker image; fixture plugins live under `tests/fixtures/plugins/` |
| **Frontend** | React + Vite + Tailwind SPA with a typed client in `frontend/src/api/`, bundled offline reader libraries, and no Node runtime for end users |
| **UI Layout** | Progressive disclosure: home composer and preparation studio, library, book detail, reader, voices, models, activity, and searchable settings |
