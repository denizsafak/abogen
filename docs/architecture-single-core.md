# Abogen Single-Core Architecture

**Status:** Proposed Final Specification  
**Target:** Unified Desktop + Web + CLI Architecture

---

## 1. Vision, Goals & Constraints

Abogen adopts a **Single-Core, Web-First Architecture**. Desktop, Web, Docker, and headless CLI all execute the exact same Python core (`domain` + `application` + `infrastructure`). Desktop and Web share a single FastAPI HTTP/SSE server and a single React + TypeScript frontend; they differ only in the thin host shell that displays the UI.

### Goals
- **One conversion path:** Every interface calls `application.run_conversion()`.
- **One job & draft lifecycle:** Queueing, persistence, pause/resume, cancel, retry, and multi-step book preparation live in `application/`, independent of any UI.
- **One frontend:** React + TypeScript + Tailwind + Vite talking exclusively to a typed OpenAPI HTTP/SSE contract.
- **Parity by construction:** Features (subtitles, multi-speaker, word substitutions, EPUB3, model downloads, integrations) are implemented once and work everywhere.
- **Zero-friction install:** `uv tool install abogen[cuda]`, `WINDOWS_INSTALL.bat`, PyPI wheels, and Docker all keep working with zero Node runtime required for end users.

### Hard Constraints
- Python `>=3.10, <3.13` and existing PyTorch extras (`cuda`, `cuda126`, `cuda130`, `rocm`) remain unchanged.
- All segmentation, token-granularity, GPU-batching, and `SpeechQueue` invariants in `AGENTS.md` remain strictly enforced.
- Existing test suite (`python -m pytest tests/ -q`, 1755+ tests) stays green at every migration milestone.
- **True offline operation:** Zero runtime CDN dependencies; all JS/CSS/fonts/libraries (including `jszip` and `epubjs`) are bundled into the static build.
- MIT license and existing CLI entry points (`abogen`, `abogen-web`, `abogen-cli`) remain supported.

### Retired Upon Parity
- `abogen/pyqt/` and legacy shims (`gui.py`, `queue_manager_gui.py`, `voice_formula_gui.py`, `queued_item.py`, duplicate `predownload_gui.py`, stale `abogen/frontend/`).
- `abogen/webui/` Flask blueprints, Jinja templates, htmx/vanilla JS.
- Dependencies: `PyQt6`, `pygame`, `Flask`.

---

## 2. Layered Architecture & Dependency Rules

Dependencies point strictly **downward**. An automated architecture test (extending `tests/test_domain_imports.py`) asserts these boundaries on every PR.

```
┌──────────────────────────────────────────────────────────────────────┐
│                         adapters/ (Delivery)                         │
│   adapters/http/      adapters/desktop/           adapters/cli/      │
│   FastAPI + SSE       Pluggable DesktopHost       Headless CLI       │
│   + Built React UI    (BrowserApp / PyWebView)    & Launchers        │
└──────────────────────────────────┬───────────────────────────────────┘
                                   │ depends on
┌──────────────────────────────────▼───────────────────────────────────┐
│                       application/ (Use Cases)                       │
│   run_conversion() · JobManager · DraftService · ModelManager        │
│   SettingsService · EventBus · Ports (Protocols)                     │
└──────────────────┬───────────────────────────────┬───────────────────┘
                   │ depends on                    │ calls via ports
┌──────────────────▼──────────────────┐ ┌──────────▼───────────────────┐
│           domain/ (Pure)            │ │ infrastructure/ · epub3/     │
│   Normalization · Segmentation      │ │ tts_plugin/ · integrations/  │
│   Subtitle Engine · SpeechQueue     │ │ Audio Sinks · Exporters      │
│   Voice Resolution · Settings Schema│ │ Kokoro/Supertonic · ABS/OPDS │
└─────────────────────────────────────┘ └──────────────────────────────┘
```

### Layer Rules
| Package | Responsibilities | Allowed Imports | Forbidden Imports |
|---|---|---|---|
| `abogen/bootstrap.py` | Process-wide env setup (`c10.dll` preload on Windows, `HF_HUB_*`, ROCm `MIOPEN_*`, Apple MPS fallback, logging, shutdown hooks) | stdlib, `abogen.utils` | `fastapi`, `flask`, `webview`, `PyQt6`, `torch` |
| `abogen/domain/` | Pure business logic, dataclasses, `SETTINGS_REGISTRY`, segmentation, subtitles, `SpeechQueue` | stdlib, `numpy`, other `domain/` modules | `application/`, `adapters/`, web/GUI libs |
| `abogen/application/` | Orchestration, `run_conversion`, `JobManager`, `DraftService`, `ModelManager`, `SettingsService`, `EventBus`, protocols | `domain/`, `infrastructure/` & `integrations/` via ports/factories | `adapters/`, `fastapi`, `starlette`, `flask`, `webview`, `PyQt6` |
| `abogen/infrastructure/`, `abogen/tts_plugin/`, `abogen/integrations/`, `abogen/epub3/` | Concrete I/O: ffmpeg/audio sinks, subtitle writers, M4B/EPUB3 exporters, TTS plugins, Audiobookshelf, Calibre OPDS, LLM client | `domain/`, `application/` ports, third-party engine/IO libs | `adapters/`, web/GUI libs |
| `abogen/adapters/` | `http/` (FastAPI, Pydantic DTOs, SSE, static SPA), `desktop/` (hosts, native bridge), `cli/` (entry points) | Everything above | Nothing outside `adapters/` may import `adapters/` |

### Built-in TTS Plugin Packaging
Keep built-in TTS plugins (`kokoro`, `supertonic`) at top-level `plugins/` (preserving `AGENTS.md` references and `plugins.kokoro.*` / `plugins.supertonic.*` imports) and include `plugins` directly in both `[tool.hatch.build.targets.wheel] packages = ["abogen", "plugins"]` in `pyproject.toml` and `COPY plugins ./plugins` in `Dockerfile`. `PluginManager.discover()` continues scanning `plugins/` first, plus optional user-installed plugins in `<settings_dir>/plugins/` or `ABOGEN_PLUGINS_DIR`.

---

## 3. Core Application Services

Six cohesive services in `abogen/application/` expose the entire backend cleanly to HTTP, Desktop, and CLI without any UI coupling.

### 3.1 `ConversionService` (`run_conversion`)
The single conversion entry point, extended to achieve 100% feature parity with both legacy UIs:
- **Subtitle & Timestamp Input:** Move `_process_subtitle_file` from `pyqt/conversion.py` into `application/subtitle_executor.py`, driven by `request.subtitle_input: SubtitleInputConfig` (extended with `use_silent_gaps: bool` and `subtitle_speed_method: Literal["tts", "ffmpeg"]`).
- **Word Substitutions:** Already modeled as `WordSubstitutionConfig`; wire into `conversion_planner.py` for all sources (not just PyQt).
- **Cooperative Pause & Cancel (`ConversionControl`):** Replace the stale `ConversionEvents` protocol with:
  - **Push events:** `EventSink.emit(event: JobEvent)` for `LogEvent`, `ProgressEvent`, `ChapterEvent`, `StatusEvent`, `ArtifactEvent`.
  - **Pull control:** `control.check()` which raises `ConversionCancelled` if cancelled or blocks on `pause_event.wait()` if paused. Called strictly *between* segments/chapters (never inside the TTS engine generator, honoring `AGENTS.md`).
- **No Blocking UI Prompts:** Core never blocks a worker thread waiting for a user dialog (eliminating PyQt's `_timestamp_response_event` and `_chapter_options_event`). All decisions are resolved during preparation before enqueueing.

### 3.2 `JobManager` & SQLite Persistence
Replaces `webui/service.py`'s `ConversionService` and PyQt's `QueueManager`:
- **Clean Data Model:** A `Job` composes:
  - `id: str`, `created_at`, `queue_position`
  - `request: ConversionRequest` (single canonical specification—eliminating `_build_request` field copying)
  - `state: JobState` (`status`, `progress`, `processed_chars`, `total_chars`, `etr_str`, `current_chapter`, `started_at`, `finished_at`, `error`)
  - `result: JobResult` (`audio_path`, `subtitle_paths`, `epub_path`, `chapter_paths`, `artifacts`)
- **Single Worker Thread:** Dedicated background thread executes one conversion at a time (protecting GPU VRAM and CUDA context).
- **SQLite WAL Store (`<settings_dir>/abogen.db`):** Uses Python stdlib `sqlite3` in WAL mode:
  - Tables: `jobs`, `job_events` (indexed by `(job_id, seq)`), `drafts`, `schema_migrations`.
  - Eliminates rewriting multi-megabyte JSON files on every progress tick.
  - Provides instant, exact `Last-Event-ID` replay when SSE reconnects.
  - **Automatic One-Time Migration:** On first launch, if legacy `state.json` (`STATE_VERSION <= 8`) exists and `abogen.db` does not, import existing job history seamlessly and archive `state.json.bak`.
- **Batch Enqueue:** `enqueue_batch(requests)` supports dropping multiple `.txt`/`.srt`/`.epub` files in one step, optionally sharing a single settings template (replacing PyQt's `queue_override_settings` workflow).

### 3.3 `DraftService` (Source Analysis & Preparation)
Replaces `PendingJob` + `build_pending_job_from_extraction` + PyQt's `book_handler.py` dialogs:
- `create_draft(source_path | direct_text | opds_book) -> Draft`:
  - Runs fast source detection (`epub`, `pdf`, `md`, `txt`, `srt`/`vtt`/`ass`, `timestamp_text`).
  - Extracts metadata, cover image, chapter tree, character counts, and default chapter selection.
  - Persists draft state in SQLite (with automatic TTL cleanup) so refreshing the page or reopening the app never loses preparation work.
- Supports progressive studio operations on a draft before converting:
  - Update chapter selection, order, titles, per-chapter voice/formula overrides, and chunk level (`paragraph` / `sentence`).
  - Run speaker analysis (`speaker_analysis.py`) and assign speaker configs/voices.
  - Run entity recognition (`entity_analysis.py`) and manage per-book pronunciation/manual/heteronym overrides.
  - `commit_draft(draft_id, overrides) -> Job` converts a draft into a queued `Job`.
- **Fast Path ("Quick Convert"):** For simple conversions, `POST /api/jobs` accepts a source + options directly without forcing a multi-step wizard.

### 3.4 `EventBus` (Thread-Safe Sync → Async Bridge)
- Publishes typed events (`LogEvent`, `ProgressEvent`, `ChapterEvent`, `StatusEvent`, `ArtifactEvent`, `ModelDownloadEvent`) with a global monotonic `seq`.
- **Progress Coalescing:** Coalesces `ProgressEvent` bursts (from GPU batching in `plugins/kokoro/batching.py`) to at most **4 Hz** per job, while always flushing terminal events (`percent >= 100`, `StatusEvent`) immediately.
- **Thread Bridge:** `JobManager` and `ModelManager` run in synchronous worker threads; `EventBus` delivers events to async FastAPI SSE subscribers via `asyncio.AbstractEventLoop.call_soon_threadsafe`.

### 3.5 `ModelManager` (Offline Model Pre-download & Status)
Replaces `pyqt/predownload_gui.py` and removes the global Qt signal dependency in `abogen/hf_tracker.py`:
- Reports cached/installed status of Kokoro weights, Kokoro voices, Supertonic models, and spaCy language models.
- Runs background downloads with cancel support and streams progress through `EventBus` (`ModelDownloadEvent`).
- Hooks Hugging Face download telemetry through a UI-agnostic download observer registered at startup instead of `show_warning_signal_emitter.emit`.

### 3.6 `SettingsService`
Unifies `abogen/utils.load_config` and `webui/services/settings_service.py`:
- Replaces `gui_only` / `web_only` flags in `SETTINGS_REGISTRY` with:
  - `scope: Literal["all", "desktop", "server"]`
  - `category: str` (e.g., `output`, `voice`, `chapters`, `subtitles`, `normalization`, `speakers`, `llm`, `integrations`, `system`)
  - `ui_widget: str` (e.g., `toggle`, `select`, `slider`, `number`, `text`, `secret`, `textarea`)
- Reclassifies previously `gui_only` capabilities (`speed`, `subtitle_mode`, `use_silent_gaps`, `subtitle_speed_method`, `use_spacy_segmentation`, `word_substitutions_*`, `theme`, `log_window_max_lines`, `disable_kokoro_internet`) to `scope="all"`.
- Exposes `GET /api/settings/schema` so the Settings UI renders directly from the registry while still allowing custom sections for complex integrations (Audiobookshelf, Calibre OPDS, LLM test/model discovery).

---

## 4. Process Model & Pluggable Desktop Host

One Python process runs FastAPI + Uvicorn + the core services.

```
Desktop Mode (`abogen [file...]`)              Web / Docker Mode (`abogen-web`)
┌─────────────────────────────────────┐        ┌─────────────────────────────────────┐
│ Single Python Process               │        │ Single Python Process               │
│  ├─ bootstrap()                     │        │  ├─ bootstrap()                     │
│  ├─ FastAPI + Uvicorn (bg thread)   │        │  ├─ FastAPI + Uvicorn (main thread) │
│  │   127.0.0.1:<random_port>        │        │  │   $ABOGEN_HOST:$ABOGEN_PORT      │
│  ├─ Core (JobManager, Torch/CUDA)   │        │  ├─ Core (JobManager, Torch/CUDA)   │
│  └─ DesktopHost (main thread)       │        │  └─ (No GUI host)                   │
│      ├─ PyWebViewHost (if opted/OK) │        └──────────────────▲──────────────────┘
│      └─ BrowserAppHost (universal)  │                           │ HTTP + SSE
└─────────────────────────────────────┘                   User's Browser
```

### Why a Pluggable `DesktopHost` Instead of Hard-Requiring `pywebview`
`adapters/desktop/hosts.py` defines a minimal `DesktopHost` protocol (`start(url, on_close)`, `pick_files()`, `pick_folder()`, `close()`):

1. **`BrowserAppHost` (Zero-dependency, guaranteed everywhere):**
   - Detects installed Chromium-family browser (Edge on Windows, Chrome/Brave/Chromium on macOS/Linux) and launches `--app=http://127.0.0.1:<port>/?t=<token>` with an isolated `--user-data-dir=<cache>/app-profile` so window close terminates cleanly and never hijacks the user's normal browser session.
   - Falls back to `webbrowser.open(...)` if no Chromium browser is installed.
   - Lifecycle: monitors the app-window child process (or client heartbeat / explicit **Quit Server** control when running in a standard browser tab).
   - Zero `pythonnet`, zero `PyGObject`/WebKitGTK, 100% consistent modern CSS & `<audio>` codec support (`.wav`, `.mp3`, `.flac`, `.opus`, `.m4b`).
2. **`PyWebViewHost` (Optional native webview, `abogen[desktop]`):**
   - Uses WebView2 on Windows, WKWebView on macOS, WebKitGTK on Linux when installed and explicitly enabled (`--host=webview`, or default on Windows/macOS *only if* Phase 0 verification passes on embedded Python + PyTorch).
   - Exposes `window.pywebview.api` for native OS file/folder pickers and native drag-and-drop path extraction.
3. **Future `TauriHost` (Optional standalone installer):**
   - Can later wrap the exact same `abogen-web` backend and React UI into signed `.msi`/`.dmg`/`.AppImage` installers with zero changes to the core or frontend.

### Host Selection Priority (`abogen` command)
- CLI override: `abogen --host=webview|app|browser` or `ABOGEN_DESKTOP_HOST`.
- Default: `PyWebViewHost` if `pywebview` is installed and verified for the current OS; otherwise automatic seamless fallback to `BrowserAppHost`.
- **CLI File Arguments ("Open with Abogen"):** `abogen /path/to/book.epub` registers the path(s) as initial draft(s) before opening the window, navigating directly to `/convert?draft=<id>`.
- **Graceful Shutdown:** Window close checks for active running jobs (prompting confirmation before stopping), halts Uvicorn, calls `JobManager.shutdown()`, terminates child `ffmpeg` processes, restores sleep prevention, and flushes CUDA memory.

---

## 5. Security Model

A local HTTP server on `127.0.0.1` is reachable from malicious tabs in the user's browser unless hardened.

| Threat | Defense |
|---|---|
| **Unauthorized local access (Desktop)** | Per-launch 256-bit random token. Opening `/?t=<token>` exchanges it for an `HttpOnly`, `SameSite=Lax` session cookie and redirects (`303`) to `/` with `Referrer-Policy: no-referrer`. Access logs scrub `?t=`. |
| **DNS Rebinding** | Middleware strictly validates `Host` header against allowed bind hosts (`127.0.0.1:<port>`, `localhost:<port>`, or configured `ABOGEN_ALLOWED_HOSTS`). |
| **Cross-Site Request Forgery (CSRF)** | Strict `Origin` / `Referer` validation on all non-`GET`/`HEAD` requests, plus required custom header `X-Abogen-Client: 1` (blocks simple cross-origin form submissions). |
| **LAN / Docker Deployment (`0.0.0.0`)** | When bound to a non-loopback address: (a) optional/recommended `ABOGEN_AUTH_TOKEN` login gate, (b) in-app filesystem browser strictly jailed to configured roots (`ABOGEN_UPLOAD_ROOT`, `ABOGEN_OUTPUT_ROOT`, `ABOGEN_MEDIA_ROOTS`), (c) host-only actions (`reveal_in_file_manager`, `open_config_dir`, `create_desktop_shortcut`, `shutdown`) are disabled at both API and capability level. |

---

## 6. HTTP API & Event Contract

Served by **FastAPI** in `abogen/adapters/http/`. OpenAPI JSON (`/api/openapi.json`) generates the frontend TypeScript client (`openapi-typescript` + `openapi-fetch`) in CI so backend/frontend schema drift fails the build.

### Resource Map (Complete Feature Coverage)

| Resource | Endpoints | Replaces / Covers |
|---|---|---|
| **System & Capabilities** | `GET /api/health`, `GET /api/capabilities`, `POST /api/system/open-path`, `POST /api/system/clear-cache`, `POST /api/system/shortcut`, `POST /api/system/shutdown`, `GET /api/system/update-check` | PyQt menu actions, runtime capability flags (`local_machine`, `native_dialogs`, `gpu_info`, `plugins`) |
| **Filesystem** | `GET /api/fs/list?path=...`, `GET /api/fs/roots` | In-app file & folder browser (jailed in non-loopback mode) |
| **Drafts & Sources** | `POST /api/drafts/upload`, `POST /api/drafts/path`, `POST /api/drafts/text`, `GET /api/drafts/{id}`, `PATCH /api/drafts/{id}`, `POST /api/drafts/{id}/analyze-speakers`, `POST /api/drafts/{id}/analyze-entities`, `POST /api/drafts/{id}/commit`, `DELETE /api/drafts/{id}` | Wizard routes (`main_bp`), `PendingJob`, `book_handler.py`, `entities_bp` pending routes |
| **Jobs & Queue** | `GET /api/jobs`, `POST /api/jobs`, `POST /api/jobs/batch`, `GET /api/jobs/{id}`, `POST /api/jobs/{id}/{pause,resume,cancel,retry}`, `DELETE /api/jobs/{id}`, `POST /api/jobs/clear-finished`, `POST /api/jobs/{id}/audiobookshelf`, `GET /api/jobs/{id}/artifacts/{kind}` (supports HTTP `Range` for audio scrubbing) | `jobs_bp`, PyQt `QueueManager` |
| **Events (SSE)** | `GET /api/events` (single multiplexed stream with `Last-Event-ID` replay) | `/jobs/<id>/logs/stream` + HTMX polling |
| **Voices & Speakers** | `GET /api/voices/catalog`, `GET/POST /api/voices/profiles`, `PUT/DELETE /api/voices/profiles/{name}`, `POST /api/voices/profiles/{name}/duplicate`, `POST /api/voices/profiles/import`, `GET /api/voices/profiles/export`, `POST /api/voices/preview`, `GET/POST/DELETE /api/speakers/configs`, `GET/POST/DELETE /api/speakers/presets`, `POST /api/speakers/preview` | `voices_bp`, `api_bp` voice/speaker endpoints, PyQt `voice_formula_gui.py` |
| **Overrides & Normalization** | `GET/POST/DELETE /api/overrides/pronunciations`, `POST /api/overrides/preview`, `POST /api/normalization/preview` | `entities_bp`, `api_bp` normalization/entity preview |
| **Integrations** | `GET /api/integrations/calibre/feed`, `POST /api/integrations/calibre/{test,import}`, `POST /api/integrations/audiobookshelf/{test,folders}`, `POST /api/integrations/llm/{models,preview}` | `books_bp` (`/find-books`), `api_bp` integration endpoints |
| **Models** | `GET /api/models/status`, `POST /api/models/download`, `POST /api/models/download/cancel` | `predownload_gui.py` |
| **Reader** | `GET /api/jobs/{id}/reader/manifest`, `GET /api/jobs/{id}/epub`, `GET /api/jobs/{id}/audio` (`Range`-enabled) | `reader_embed.html` backend |
| **Settings & Debug** | `GET /api/settings`, `PATCH /api/settings`, `POST /api/settings/reset`, `GET /api/settings/schema`, `POST /api/debug/tts-samples`, `GET /api/debug/tts-samples/{run_id}/{file}` | `settings_bp`, `debug_tts_runner.py` |

### Single Multiplexed SSE Protocol (`GET /api/events`)
- **One SSE connection per browser tab** (prevents exhausting the 6-connection HTTP/1.1 browser limit).
- Every event frame carries `id: <global_seq>`, `event: <type>`, and JSON payload:
  ```json
  { "seq": 482, "type": "job.progress", "job_id": "abc123", "ts": 1765034800.12, "data": { "progress": 0.42, "etr": "00:03:18", "chapter": "Chapter 4" } }
  ```
- Event types: `job.status`, `job.progress` (coalesced ≤ 4 Hz), `job.log`, `job.artifact`, `model.progress`, `heartbeat` (every 15s to keep reverse proxies alive).
- On reconnect, `EventSource` sends `Last-Event-ID`; server replays missed events from SQLite `job_events` (capped with a `resync_required` signal if the client was offline too long).

---

## 7. Frontend Stack & UX Architecture

### Tech Stack (`frontend/` at repo root, build-time only)
- **Framework:** React 19 + TypeScript + Vite
- **Styling & Components:** Tailwind CSS v4 + shadcn/ui (Radix UI primitives copied into the repo) + Lucide icons + bundled Inter/JetBrains Mono fonts
- **Data & Routing:** TanStack Query (cache invalidated/updated live by the single SSE client) + React Router + `openapi-fetch` (generated from FastAPI OpenAPI)
- **Bundled Reader Libraries:** `epubjs` and `jszip` installed via npm (zero CDN calls)
- **Audio:** Native HTML5 `<audio>` + Web Audio API waveform/preview bar (replaces `pygame`)

### PlatformBridge (Optional Native Polish)
```ts
export interface PlatformBridge {
  readonly host: 'webview' | 'app' | 'browser';
  pickFiles?(opts?: { multiple?: boolean; accept?: string[] }): Promise<string[] | null>;
  pickFolder?(): Promise<string | null>;
}
```
- When `window.__ABOGEN_BRIDGE__` is present (`PyWebViewHost` or future `TauriHost`), file/folder buttons invoke native OS pickers and return OS paths directly.
- Otherwise, the UI seamlessly uses the in-app filesystem browser (when `capabilities.local_machine` or `capabilities.fs_roots.length > 0`) or standard browser upload/drag-drop.

### UX Design: Progressive Disclosure ("Simple by Default, Studio When Needed")
- **Collapsible Sidebar:**
  - Primary `+ New Conversion`
  - `Queue & History` (live badge with active job progress)
  - `Voices & Mixer` (catalog, voice formula blender with sliders + instant preview, speaker configs)
  - `Pronunciations` (entity & heteronym overrides, word substitutions)
  - `Find Books` (shown when Calibre OPDS is enabled, or accessible from New Conversion)
  - `Models` (offline Kokoro/Supertonic/spaCy cache manager)
  - `Settings` (pinned to bottom, plus system GPU/CPU status indicator)
- **Quick Convert (Default View — Centered ~800px):**
  - Clean drop zone supporting **single file, batch multi-file drop, folder path pick, or "Paste Text" editor** (with `<<VOICE:...>>` helper).
  - Compact inline option bar: Voice / Profile, Speed, Output Format, Subtitles, Output Location.
  - Primary **Convert** button + secondary **Open in Studio** button (to inspect chapters, multi-speaker dialogue, entities, cover art, or subtitle timing before converting).
- **Studio / Full-Width Views (Fluid up to 1440px):**
  - **Preparation Studio:** Split-pane chapter tree + text/metadata editor, multi-speaker assignment table, and entity pronunciation workbench.
  - **Job Detail:** Live progress bar + ETR, virtualized streaming log viewer, downloadable/revealable artifacts, "Send to Audiobookshelf", and "Open in Reader".
  - **Synchronized EPUB3 Reader:** Full-viewport reader with chapter drawer, synchronized sentence/paragraph highlighting, and playback speed controls.
- **Persistent Audio Dock:** Compact bottom player for voice previews and completed audiobooks.
- **Polish:** Light/Dark/System theme tokens via CSS variables, `Ctrl/Cmd+K` command palette, responsive drawer on mobile/narrow viewports.

---

## 8. Package Layout, Build & Distribution

```
abogen/
  bootstrap.py             # Shared startup env (c10.dll, HF_HUB, ROCm, MPS, logging)
  shutdown.py              # Clean process shutdown (no PyQt / Flask imports)
  domain/                  # Pure logic, SETTINGS_REGISTRY, SpeechQueue
  application/             # ConversionService, JobManager, DraftService, ModelManager,
                           # SettingsService, EventBus, storage (SQLite)
  infrastructure/          # Exporters, subtitle writers, audio sinks
  epub3/                   # EPUB3 package exporter
  integrations/            # Audiobookshelf, Calibre OPDS, LLM client
  tts_plugin/              # Plugin loader, manager, host context
  adapters/
    http/                  # FastAPI app, routers, schemas, sse, security, static/ (built UI)
    desktop/               # launcher, hosts (BrowserAppHost, PyWebViewHost), bridge
    cli/                   # abogen / abogen-web / abogen-cli entry points
plugins/                   # Built-in TTS plugins (kokoro, supertonic), packaged in wheel & Docker
frontend/                  # React + Vite + TS (not included in wheel)
```

### Entry Points (`pyproject.toml`)
- `abogen` (`gui-scripts`): Launches Desktop mode (`adapters.desktop.launcher:main`), accepts optional file path args (`abogen book.epub`).
- `abogen-cli` (`scripts`): Console-attached desktop launcher (shows stdout/stderr logs for debugging) AND supports headless subcommands (`abogen-cli convert ...`).
- `abogen-web` (`scripts`): Starts HTTP server only (`adapters.http.server:main`).
- `abogen-pyqt` (`scripts`, temporary for 1 transition release): Legacy fallback until Phase 6 deletion.

### Packaging & Build Pipeline
1. **Hatchling & `build_pypi.py`:**
   - `pyproject.toml` includes `packages = ["abogen", "plugins"]`.
   - `frontend/dist/` builds into `abogen/adapters/http/static/` (gitignored, included in wheels/sdists via `[tool.hatch.build.targets.wheel] artifacts = ["abogen/adapters/http/static/**"]`).
   - `build_pypi.py` and CI run `npm ci && npm run build` before `python -m build`, and a hatch build check **fails loudly** if `abogen/adapters/http/static/index.html` is missing when building a wheel.
   - In editable dev mode without built static files, FastAPI serves a clear helper page pointing to `cd frontend && npm run dev` (Vite proxies `/api` to FastAPI).
2. **Multi-Stage Docker (`abogen/webui/Dockerfile` → root `Dockerfile`):**
   - Stage 1 (`node:22-slim`): builds `frontend/dist`.
   - Stage 2 (`nvidia/cuda:12.6.3-cudnn-runtime-ubuntu22.04` or CPU variant): installs Python deps, copies `abogen/` and `plugins/`, and copies only the built static files from Stage 1. Runtime image has **zero Node.js**.
3. **`WINDOWS_INSTALL.bat`:**
   - Stable mode (`PyPI`) works out of the box—the wheel already contains the built frontend.
   - Dev mode downloads the latest prebuilt `frontend-dist.tar.gz` artifact from GitHub Releases (or detects Node if present) so Windows users without Node never see a broken UI.

---

## 9. Phased Migration Roadmap

Phases 0–3 are **100% Python core improvements** that immediately eliminate PyQt/WebUI divergence and pay off regardless of shell choice. Every phase ends with the full pytest suite green.

### Phase 0 — Spike & Foundation
- Validate `BrowserAppHost` and `PyWebViewHost` on Windows (including embedded Python + PyTorch `c10.dll`), macOS, and Linux (Wayland + X11): window open, `<audio>` playback of `.wav`/`.mp3`/`.opus`/`.m4b`, SSE streaming, cookie auth, and file picking. Decide whether Windows/macOS default to `PyWebViewHost` or `BrowserAppHost`.
- Create `abogen/bootstrap.py`, add UI-agnostic download observer to `abogen/hf_tracker.py`, delete stale `abogen/frontend/` and duplicate `abogen/predownload_gui.py`, and include `plugins/` in wheel and Docker packaging.

### Phase 1 — Unify Conversion Core & Parity
- Move `_process_subtitle_file` into `application/subtitle_executor.py`; extend `SubtitleInputConfig` (`use_silent_gaps`, `subtitle_speed_method`).
- Wire `WordSubstitutionConfig` into `conversion_planner.py`.
- Add `application/events.py` (`EventBus` + typed events) and cooperative `check_conversion_control` (pause + cancel checked outside TTS generators).
- Fix `pyqt/conversion_adapter.py` and route subtitle/core conversions cleanly through `run_conversion()`.
- **Gate:** Golden parity and unit tests verifying subtitle executor, pause/resume/cancel, and layer boundaries; full `pytest` green.

### Phase 2 — Extract `JobManager`, `DraftService`, `ModelManager` & `SettingsService`
- Build SQLite WAL store + one-time `state.json` (v8) migrator in `application/storage.py`.
- Extract `JobManager` (`Job = ConversionRequest + JobState + JobResult`) and `DraftService` from `webui/service.py`; delete `_build_request` mapper.
- Extract `ModelManager` from `pyqt/predownload_gui.py`.
- Add `scope`/`category`/`ui_widget` to `SETTINGS_REGISTRY` and create unified `SettingsService`.
- **Gate:** Unit + integration tests for SQLite persistence, v8 migration, pause/resume/cancel, draft lifecycle, and layer-import enforcement test.

### Phase 3 — FastAPI HTTP Adapter & OpenAPI Contract
- Implement `abogen/adapters/http/` alongside Flask (zero disruption to existing users): all REST endpoints, single multiplexed `/api/events` SSE with `Last-Event-ID` replay and 4 Hz progress coalescing, `Range`-enabled audio serving, security middleware, and OpenAPI TS client generation in CI.
- **Gate:** FastAPI contract test suite covering auth/CSRF/Host checks, SSE replay, batch jobs, drafts, and capabilities.

### Phase 4 — React Frontend (Screen by Screen)
Build `frontend/` in vertical slices while legacy UI remains untouched:
1. App shell, theme tokens, SSE client, Quick Convert + Batch Drop, Queue & History, Job Detail + live logs, persistent Audio Dock.
2. Preparation Studio (chapters, metadata/cover, multi-speaker assignment, entity overrides, word substitutions).
3. Voices & Voice Formula Mixer + Speaker Studio.
4. Settings (registry-driven) + Models Manager + Debug TTS Samples + Calibre OPDS Find Books.
5. Offline Synchronized EPUB3 Reader (`epubjs` + `jszip` bundled).
- **Gate:** Full feature parity checklist verified against every PyQt menu item and every WebUI route; offline test with network disconnected.

### Phase 5 — Desktop Launcher & Packaging
- Implement `abogen/adapters/desktop/` (`BrowserAppHost` + optional `PyWebViewHost` + CLI file-arg handling + `PlatformBridge`).
- Wire `abogen` to the new desktop launcher; keep PyQt available as `abogen-pyqt` for one transition release.
- Update multi-stage `Dockerfile`, `build_pypi.py`, Hatchling wheel config, and `WINDOWS_INSTALL.bat`.

### Phase 6 — Retirement & Cleanup
- Remove `abogen/pyqt/`, legacy root shims, `abogen/webui/`, and `PyQt6`, `pygame`, `Flask` from `pyproject.toml`.
- Update `README.md`, `AGENTS.md`, and `docker-compose.yml`.

---

## 10. Key Decisions Resolved vs. Original Draft

| Topic | Original Draft | Final Architecture |
|---|---|---|
| **Desktop Shell** | Hard-coupled to `pywebview` | Pluggable `DesktopHost` (`BrowserAppHost` universal fallback + optional `PyWebViewHost` + future `TauriHost`) |
| **Persistence** | Monolithic `state.json` (v9) | Stdlib `sqlite3` (WAL mode) with automatic v8 `state.json` migration |
| **SSE Transport** | 2 SSE streams (queue + per-job) | **1** multiplexed `/api/events` stream per tab (avoids 6-connection HTTP/1.1 deadlock) |
| **Source Preparation** | Stateless `analyze_source(path)` | Stateful `DraftService` (SQLite-backed) + fast-path direct convert |
| **Model Pre-download** | Mentioned as a settings toggle | Dedicated `ModelManager` service with SSE progress & clean HF hook |
| **Docker & Windows Dev** | Gitignored `static/`, no Node stage | Multi-stage Dockerfile + release artifact fallback for `WINDOWS_INSTALL.bat` |
| **Built-in Plugins** | Missing from wheel & Docker | Kept at `plugins/` and packaged explicitly in `pyproject.toml` & `Dockerfile` |
| **UI Layout** | Fixed 768px centered column | Progressive disclosure: 800px Quick Convert + fluid 1440px Studio views |
