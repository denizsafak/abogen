# Abogen Single-Core Architecture

**Status:** Implemented. This document describes the current single-core codebase and the contracts that keep the web server, CLI, and optional PyQt6 desktop GUI on one core.

---

## 1. Vision, Goals and Constraints

Abogen uses a **Single-Core, Web-First Architecture**. The local server, standalone server, Docker image, headless CLI, and optional PyQt6 desktop GUI all execute the same Python core (`domain` + `application` + `infrastructure` + `tts_plugin` + `integrations` + `epub3`). There are exactly two hosts: the FastAPI HTTP/SSE server with the React + TypeScript frontend, and the optional PyQt6 GUI (`abogen-gui`).

### Goals
- **One conversion path:** every interface calls `application.run_conversion()`.
- **One job and draft lifecycle:** queueing, persistence, pause/resume, cancel, retry, and multi-step book preparation live in `application/`, independent of any UI.
- **One frontend:** React + TypeScript + Tailwind + Vite talking to the typed HTTP/SSE API.
- **Parity by construction:** subtitles, multi-speaker, word substitutions, EPUB3, model downloads, and integrations are implemented once in the core.
- **Zero-friction install:** `uv tool install --python 3.12 abogen`, `WINDOWS_INSTALL.bat`, PyPI wheels, and Docker all keep working with zero Node runtime required for end users.

### Hard Constraints
- Python `>=3.10, <3.13` with no bundled PyTorch extras. All local TTS engines and the forced aligner use the shared `audio.cpp` v0.9.9 native runtime and direct Hugging Face GGUF downloads.
- All segmentation, token-granularity, GPU-batching, and `SpeechQueue` invariants in `AGENTS.md` remain strictly enforced.
- The test suite (`python -m pytest tests/ -q`, 1900+ tests) stays green.
- **True offline operation:** zero runtime CDN dependencies; all JS/CSS/fonts/libraries (including `epubjs` and `jszip`) are bundled into the static build.
- MIT license and the entry points `abogen`, `abogen-server`, `abogen-cli`, and `abogen-gui` remain supported.

### Legacy Surfaces Removed
- `abogen/application/engines/` now includes unified `errors.py` and `hardware.py`; retired dead shim modules `models_catalog.py` and `engines/gguf_registry.py` are deleted. `abogen/application/cache_temp_service.py` manages all cache, staging, and temp lifecycles with terminal logging via `abogen.cache`.
- `abogen/webui/`: Flask blueprints, Jinja templates, htmx/vanilla JS, `webui/service.py`, and the `Flask` dependency are gone.
- Root legacy shims and dead modules: `abogen/gui.py`, `abogen/main.py`, `abogen/queue_manager_gui.py`, `abogen/voice_formula_gui.py`, `abogen/queued_item.py`, `abogen/heteronym_overrides.py`, `abogen/voice_metadata.py`, `abogen/debug_tts_samples.py`.
- Dead domain/application/pyqt modules: `abogen/domain/speaker_metadata.py`, `abogen/application/chapter_selection.py`, `abogen/pyqt/conversion_adapter.py`.
- Retired runtime, model-download and migration modules: `abogen/application/engines/runtime_manager.py`, `abogen/tts_plugin/offload.py`, `abogen/tts_plugin/precision.py`, `abogen/tts_plugin/optional_engine.py`, `abogen/tts_plugin/model_runtime/`, `abogen/infrastructure/huggingface.py`, `abogen/domain/voice_cache.py`, `abogen/pyqt/predownload_gui.py`, `abogen/domain/settings_migration.py`, `abogen/application/settings_migration.py`, `abogen/check_cuda.py` and `abogen/is_nvidia.py`.
- Duplicate pre-download entry points, the stale `abogen/frontend/` directory, and the generated frontend OpenAPI schema file are gone; the frontend keeps its typed client in `frontend/src/api/`.

`abogen/pyqt/` was **not** retired. By project decision the two hosts are the web server and the optional PyQt6 desktop GUI (`abogen-gui`, optional `abogen[pyqt]` extra), so PyQt6 and pygame stay as that extra's dependencies. The PyQt package lives at the top-level `abogen/pyqt/`, not under `abogen/adapters/`.

---

## 2. Package Layout and Dependency Rules

Dependencies point strictly downward for the core packages. `tests/test_architecture_layers.py` asserts these boundaries by parsing imports on every test run.

```
abogen/
  bootstrap.py, shutdown.py, offline_mode.py, constants.py,
  utils.py                                # root allowlist only
  domain/                                 # pure logic; includes normalization/ package
  application/                            # use cases, queues, persistence; engines/ runtime services
  infrastructure/                         # exporters, subtitle writers, JSON store,
                                          # pronunciation_store.py
  integrations/                           # audiobookshelf.py, calibre_opds.py, llm.py
  tts_plugin/                             # plugin loader/manager, manifests, engine protocols,
                                          # API providers, shared audio.cpp engine
  epub3/                                  # EPUB 3 Media Overlays exporter
  adapters/http/                          # FastAPI app, routers, SSE, security, launcher, server
  adapters/cli/                           # abogen-cli entry point
  pyqt/                                   # optional PyQt6 desktop host (top-level, not an adapter layer)
frontend/                                 # React + Vite + TS SPA (not included as source in the wheel)
tests/
```

### Root Allowlist
Only five Python modules remain at the top level of `abogen/` (besides `__init__.py` and `VERSION`):
`bootstrap.py`, `shutdown.py`, `offline_mode.py`, `constants.py`, and `utils.py`.

Domain logic lives in its owning layer: `domain/chunking.py`, `domain/text_extractor.py`, `domain/subtitle_utils.py`, `domain/speaker_analysis.py`, `domain/speaker_configs.py`, `domain/entity_analysis.py`, `domain/voice_formulas.py`, `domain/voice_profiles.py`, `domain/word_timestamps.py`, `domain/gguf_registry.py`, `domain/engine_manifest.py`, and the `domain/normalization/` package. External clients live in `integrations/`, concrete storage in `infrastructure/`, and parsing helpers in `pyqt/book_parser.py`.

### Layer Rules
| Package | Responsibilities | Allowed Imports | Forbidden Imports |
|---|---|---|---|
| `abogen/bootstrap.py`, `shutdown.py`, `offline_mode.py`, `constants.py`, `utils.py` | Process-wide bootstrap and shutdown registration, offline mode, shared constants, logging and path/config helpers | stdlib, small utility dependencies; `shutdown.py` has an optional lazy PyQt6 cleanup hook | `fastapi`, `flask`, `abogen.adapters`, `abogen.pyqt` |
| `abogen/domain/` | Pure business logic, dataclasses, `SETTINGS_REGISTRY`, segmentation, normalization, subtitles, `SpeechQueue`, voice and model helpers | stdlib, `numpy`, other `domain/` modules | `application/`, `infrastructure/`, `adapters/`, web/GUI libraries |
| `abogen/application/` | Orchestration, `run_conversion`, `JobManager`, `DraftService`, `ModelManager`, `SettingsService`, `EventBus`, storage, runtime services (`engines/`) | `domain/`, `infrastructure/` and `integrations/` via ports/factories | `adapters/`, `fastapi`, `starlette`, `flask`, `PyQt6` |
| `abogen/infrastructure/`, `abogen/tts_plugin/`, `abogen/integrations/`, `abogen/epub3/` | Concrete I/O: ffmpeg/audio sinks, subtitle writers, M4B/EPUB3 exporters, JSON and pronunciation stores, TTS plugins and API providers, Audiobookshelf, Calibre OPDS, LLM client | `domain/`, `application/` ports, third-party engine/IO libraries | `adapters/`, web/GUI libraries |
| `abogen/adapters/` | `http/` (FastAPI, Pydantic DTOs, SSE, security, static SPA, local launcher, standalone server) and `cli/` (entry points) | Everything above | Nothing outside `adapters/` may import `adapters/` |
| `abogen/pyqt/` | Optional PyQt6 desktop host (`abogen-gui`) sharing the core; includes `book_parser.py` | Core packages, PyQt6/pygame | Must not be imported by core packages or `adapters/` |

### Built-in Local Engines and Dynamic Metadata
Built-in local TTS engines are synthesized dynamically by `AudioCppEngineRegistry` in `abogen/application/engines/audiocpp_registry.py`; there is no top-level `plugins/` package or per-engine plugin directory. The registry combines the curated GGUF/engine catalog (downloads, licenses, per-variant capabilities and install records) with audio.cpp model specs loaded by `AudioCppSpecProvider` (`abogen/application/engines/audiocpp_specs.py`). The 70 audio.cpp model specs Abogen uses ship under `abogen/resources/audiocpp_model_specs/` (69 TTS/voice-design families across 68 engines, including MOSS-VoiceGenerator, Chotu-TTS v0.3 and Irodori-TTS v5, plus the shared aligner; non-TTS specs are excluded), can be overridden with `ABOGEN_AUDIOCPP_SPECS_DIR`, and can be refreshed from a running server through `GET /v1/models?include_spec=true`. The catalog at `abogen/resources/audiocpp_tts_catalog.json` stores Abogen-owned download sizes, license/acceptance metadata and curated overrides, while `abogen/domain/audiocpp_catalog.py` discovers every GGUF package from the loaded model specs automatically so new packages are not missed.

The catalog registers 68 built-in local engine entries covering all 69 bundled audio.cpp TTS/voice-design model families (including MOSS-VoiceGenerator, Chotu-TTS v0.3 and Irodori-TTS v5): the 14 original curated engines (Kokoro, Supertonic 3, Pocket TTS, KittenTTS, Chatterbox, Qwen3-TTS, VoxCPM 2, Audio8 TTS, Dot.TTS, IndexTTS 2.5, Breeze-TTS-2, OmniVoice, CosyVoice 3 and MOSS-TTS-Nano) plus 54 additional audio.cpp engines, including Piper TTS, F5-TTS, LFM2.5-Audio, VibeVoice, XTTS v2, Voxtral TTS, Maya1, LongCat-AudioDiT2, MOSS-VoiceGenerator, Chotu-TTS v0.3 and Irodori-TTS v5. User-installed plugins remain supported from the settings `plugins/` folder or `ABOGEN_PLUGINS_DIR`; no `plugins/` directory in the current working directory is loaded implicitly.

Local engine models are installed on demand from the Models UI. One shared `audio.cpp` v0.9.9 native runtime runs every local TTS engine and the shared Qwen3 Forced Aligner, and GGUF weights download directly from Hugging Face into the configured GGUF models folder. License metadata and first-use acceptance gates are recorded in `docs/licensing-and-terms.md`.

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
- **SQLite WAL store (`<settings_dir>/abogen.db`):** stdlib `sqlite3` in WAL mode with `jobs`, `job_events` (indexed by `(job_id, seq)`), `drafts`, and schema migrations. The runtime uses non-persistent in-memory storage where configured.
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
- Coalesces `ProgressEvent` bursts from long conversions to at most 4 Hz per job while flushing terminal events immediately.
- Bridges synchronous worker threads (`JobManager`, `EngineService`, `ModelManager`) to async FastAPI SSE subscribers via `asyncio.AbstractEventLoop.call_soon_threadsafe`.

### 3.5 `ModelManager` and Engine Runtime Services
`abogen/application/model_manager.py` manages spaCy language model status, installs and deletion. `abogen/application/engines/` and `abogen/domain/gguf_registry.py` manage all local TTS models and the shared aligner through one `0xShug0/audio.cpp` runner (minimum v0.9.9):
- `EngineService` is the catalogue and operations facade. `ModelStore` records verified installs, checks file sizes and hashes, supports multiple storage folders, verifies or removes variants and moves models between folders. `gguf_downloader.py` performs resumable direct Hugging Face GGUF downloads with progress through `EventBus` (`ModelDownloadEvent`) and cancellation.
- `audiocpp_manager.py` discovers or installs the shared native binary, selects Metal/CUDA/ROCm/Vulkan/CPU backends, probes supported model families, detects espeak-ng for the engines whose phonemizer requires it, and reports compatibility. `native_runtime.py` verifies pinned runtime archives by byte size and SHA-256. `audiocpp_server.py` supervises the persistent shared server process.
- `forced_alignment.py` runs the shared Qwen3 Forced Aligner per TTS chunk with cumulative offsets, a defensive 16 kHz retry, timestamp clamping and chunk-level fallback when the aligner is absent.
- `residency.py`, `memory_budget.py` and `selection.py` handle warm engine residency, memory estimates, eviction and capability-aware variant selection.
- Enforces versioned first-use license acceptance (`accepted_engine_licenses`) before selecting or downloading gated engines, including mandatory Breeze-TTS-2 and IndexTTS 2.5 acceptance.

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
2. **The optional PyQt6 desktop GUI** (`abogen-gui`, optional `abogen[pyqt]` extra): the desktop app at `abogen/pyqt/main.py`, sharing the core services.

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
| **Models and Providers** | `GET /api/models/status`, `GET /api/models/memory`, `POST /api/models/unload`, `GET /api/models/catalog`, `GET /api/models/engines`, `GET /api/models/storage`, `PUT /api/models/storage/active`, `POST /api/models/variants/{variant_id}/{install,verify}`, `DELETE /api/models/variants/{variant_id}`, `PUT /api/models/engines/{engine_id}/{active,preferences}`, `POST /api/models/engines/{engine_id}/runtime/{install,repair,probe}`, `DELETE /api/models/engines/{engine_id}/runtime`, `POST /api/models/engines/{engine_id}/cancel`, `GET/PUT/DELETE /api/models/hf-token`, `POST /api/models/hf-token/test`, `GET /api/models/audiocpp`, `POST /api/models/audiocpp/install`, `POST /api/models/spacy/{model_name}/install`, `DELETE /api/models/spacy/{model_name}`, `GET/POST /api/providers`, `POST /api/providers/{reload,default,api,api/test,api/config,scaffold}`, `DELETE /api/providers/api/{id}` | Engine catalogue, GGUF model installs, shared audio.cpp runtime, residency, storage folders, Hugging Face token, API provider configuration and scaffold |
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
- **Routes:** `/` and `/new` (`NewAudiobookPage`, with `/new/:draftId` for prepared drafts), `/library` (`LibraryPage`), `/books/:jobId` (`BookDetailPage`), `/books/:jobId/reader` and `/listen/:sessionId` (`ReaderPage`), `/voices` (`VoicesPage`), `/activity` (`ActivityPage`), `/models` (`ModelsPage`), and `/settings` and `/settings/:section` (`SettingsPage`).
- **New Audiobook and Studio:** drop zone, file/folder picker, pasted text, chapter controls, speaker and entity analysis, voice selection, and settings from the shared store.
- **Library and Book Detail:** library folders, queue and book cards, live progress and ETR, logs, artifact downloads and reveal, send to Audiobookshelf, and open in Reader.
- **Reader:** synchronized live and completed-book reader, original EPUB view in a sandboxed iframe, search, typography and scroll memory, and Listen-Only mode.
- **Voices:** voice catalog, Kokoro mixer, cloning and designing studios, engine license acceptance dialogs, and voice previews.
- **Models:** local engines, GGUF variants, the shared audio.cpp runtime installer, API providers, model storage folders, GPU memory panel, and Hugging Face token settings.
- **Settings:** registry-driven categories (`General`, `Audio`, `Folders`, `Pronunciations`, `Reader`, `System`, `Backup`), instant-apply shared store, searchable fields, and validation/restore actions.
- **Shared shell:** collapsible sidebar, `CommandPalette`, `ConnectionGate` and connection screens, toasts and dialogs, shared overlay stack and motion tokens, and `BookPlayerBar`.
- **Design system:** tokens live in `frontend/src/styles/globals.css` and are documented in `DESIGN.md` and `docs/design-system.md`.

---

## 8. Package Layout, Build and Distribution

### Entry Points (`pyproject.toml`)
- `abogen` (`gui-scripts`): starts the local server and opens the default browser (`abogen.adapters.http.launcher:main`), accepts optional file path arguments (`abogen book.epub`).
- `abogen-cli` (`scripts`): unified CLI (`abogen.adapters.cli.main:main`); defaults to the local server launcher and supports headless subcommands such as `abogen-cli convert ...` and `abogen-cli models`.
- `abogen-server` (`scripts`): starts the HTTP server only (`abogen.adapters.http.server:main`).
- `abogen-gui` (`scripts`): optional PyQt6 desktop GUI (`abogen.pyqt.main:main`, optional `abogen[pyqt]` extra).

### Optional Dependency Extras
`pyproject.toml` declares only the optional `pyqt` desktop extra and `dev` dependencies; per-engine PyTorch/CUDA/ROCm/engine extras were removed. Every local engine downloads GGUF weights through the shared `audio.cpp` v0.9.8 runtime.

### Packaging and Build Pipeline
1. **Hatchling and `build_pypi.py`:**
   - `pyproject.toml` includes `packages = ["abogen"]` and packages the bundled audio.cpp model specs under `abogen/resources/audiocpp_model_specs/`.
   - `frontend/dist/` builds into `abogen/adapters/http/static/` (gitignored, included in wheels/sdists via `[tool.hatch.build.targets.wheel] artifacts = ["abogen/adapters/http/static/**"]`).
   - `build_pypi.py` and CI run `npm ci && npm run build` before `python -m build`, and the wheel guard fails loudly if `abogen/adapters/http/static/index.html` is missing.
   - In editable development mode without built static files, FastAPI serves a helper page pointing to `cd frontend && npm run dev` (Vite proxies `/api` to FastAPI).
2. **Multi-Stage Docker (root `Dockerfile`):**
   - Stage 1 (`node:22-slim`): builds the frontend.
   - Stage 2 (`nvidia/cuda` runtime or CPU variant): installs Python dependencies, copies `abogen/`, and copies only the built static files from Stage 1. The runtime image has zero Node.js.
3. **`WINDOWS_INSTALL.bat`:**
   - Stable mode (PyPI) works out of the box because the wheel already contains the built frontend.
   - Development mode downloads the latest prebuilt `frontend-dist.tar.gz` artifact from GitHub Releases (or detects Node if present) so Windows users without Node never see a broken UI.

---

## 9. Verification and Architecture Contracts

- **Layer boundaries:** `tests/test_architecture_layers.py` enforces that core packages never import UI/adapters (`fastapi`, `starlette`, `flask`, `PyQt6`, `webview`, `abogen.pyqt`, `abogen.adapters`) and that `domain/` never imports `application/` or `infrastructure/`. It also guards removal of the custom weights feature.
- **HTTP/SSE and security contracts:** `tests/test_http_api_contract.py`, `tests/test_security_hardening.py`, `tests/test_credential_origin_binding.py`, `tests/test_runtime_privacy.py`, `tests/test_privacy_paths_and_permissions.py`, `tests/test_listen_only_privacy.py`, `tests/test_upload_limits.py`, and `tests/test_artifact_cleanup.py`.
- **Plugin contracts:** `tests/contracts/` pins loader, manifest, engine, session, capability, host context, and error contracts against fixture plugins under `tests/fixtures/plugins/`. `tests/test_audiocpp_registry.py` covers dynamic built-in manifests, bundled model specs, server spec refresh and the generic audio.cpp engine factory.
- **Desktop, CLI, settings, and engine tests:** `tests/test_desktop_and_cli.py`, `tests/test_single_source_settings.py`, `tests/test_settings_registry.py`, `tests/test_model_residency.py`, `tests/test_audio_cpp_unified.py`, `tests/test_audiocpp_engine.py`, `tests/test_native_audiocpp_runtime.py`, `tests/test_speech_queue.py`, and `tests/test_behavioral_regression.py`.
- **Frontend tests and build:** `cd frontend && npm test && npm run typecheck && npm run build`. Suites live in `frontend/src/__tests__/*.test.ts` and include design-token/document checks.
- **CI:** `.github/workflows/test_pip.yml` runs the backend pytest matrix (`ubuntu-latest`, `macos-14`, `windows-latest`, Python 3.12) and the frontend install, tests, typecheck, and build. The publish workflow builds the Docker image as a smoke test and only pushes on explicit input. Full test guidance is in `docs/testing.md`.

---

## 10. Key Decisions

| Topic | Decision |
|---|---|
| **Desktop Shell** | Two hosts only: the web server (`abogen`/`abogen-server`, opens a default browser tab) and the optional PyQt6 desktop GUI (`abogen-gui`, top-level `abogen/pyqt/`) |
| **Persistence** | Stdlib `sqlite3` in WAL mode with event replay and draft storage; in-memory runtime storage where configured |
| **SSE Transport** | One multiplexed `/api/events` stream per tab with `Last-Event-ID` replay |
| **Source Preparation** | Stateful `DraftService` plus fast-path direct conversion via `POST /api/jobs` |
| **Model Management** | `ModelManager` for spaCy models plus `application/engines/` and `domain/gguf_registry.py` for one shared audio.cpp runtime, GGUF downloads, verified installs and the shared forced aligner |
| **Local Engine Metadata** | Built-in engines are synthesized dynamically from audio.cpp model specs plus the curated GGUF/engine catalog; no shipped `plugins/` package. User plugins remain supported under the settings directory or `ABOGEN_PLUGINS_DIR`, and fixture plugins live under `tests/fixtures/plugins/` |
| **Frontend** | React + Vite + Tailwind SPA with a typed client in `frontend/src/api/`, bundled offline reader libraries, and no Node runtime for end users |
| **UI Layout** | Progressive disclosure: home composer and preparation studio, library, book detail, reader, voices, models, activity, and searchable settings |
