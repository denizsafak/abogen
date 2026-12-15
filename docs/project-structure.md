# Abogen Project Structure

Abogen follows a clean **Single-Core Layered Architecture** on the Python backend and a **modular feature-organized React/TypeScript SPA** on the frontend.

The Python core (`domain/`, `application/`, `infrastructure/`, `tts_plugin/`, `integrations/`, `epub3/`) has zero UI or HTTP framework dependencies, enforced by `tests/test_architecture_layers.py`.

---

## Backend (`abogen/` + `plugins/`)

```
abogen/
├── bootstrap.py               # Root allowlist: env setup (c10.dll, HF_HUB_*, ROCm, MPS, logging)
├── shutdown.py                # Root allowlist: clean process shutdown
├── offline_mode.py            # Root allowlist: Strict Offline Mode state and checks
├── constants.py               # Root allowlist: shared constants and defaults
├── utils.py                   # Root allowlist: paths, config helpers, archive preflight
├── check_cuda.py              # Root allowlist: CUDA availability probe
├── is_nvidia.py               # Root allowlist: NVIDIA device detection
│
├── domain/                    # Pure business logic and schemas (no upward imports)
│   ├── normalization/         # Normalization package (moved from root modules; keeps
│   │                          # the existing abogen.domain.normalization public API):
│   │                          # normalization pipeline, kokoro_text_normalization,
│   │                          # normalization_settings, spacy_utils,
│   │                          # spacy_contraction_resolver, word_substitution
│   ├── settings_core.py       # Single source of truth SETTINGS_REGISTRY
│   ├── config_types.py        # Typed settings and configuration models
│   ├── enums.py               # Language, subtitle, output format and job enums
│   ├── split_pattern.py       # Language and subtitle-mode voice split patterns
│   ├── conversion_pipeline.py # Pre/post-TTS segmentation and spaCy rules
│   ├── conversion_engine.py   # Shared TTS segment synthesis loop
│   ├── speech_queue.py        # Batched synthesis queue and audio writer
│   ├── pipeline_factory.py    # Multi-provider PipelinePool (local plugins + API providers)
│   ├── audio_sink.py          # Background WAV/FLAC/FFmpeg output writers
│   ├── audio_buffer.py        # In-memory audio assembly and decode helpers
│   ├── subtitle_parser.py     # SRT / VTT / ASS parser with karaoke timings
│   ├── subtitle_generation.py # Subtitle timing generation
│   ├── subtitle_processor.py  # Subtitle segmentation and processing
│   ├── chunking.py            # Text chunking for TTS and chapters
│   ├── chunk_utils.py         # Character and sentence chunk utilities
│   ├── text_extractor.py      # EPUB / PDF / text source extraction
│   ├── subtitle_utils.py      # Subtitle text cleaning and timestamp helpers
│   ├── speaker_analysis.py    # Speaker and dialogue analysis
│   ├── speaker_configs.py     # Speaker cast configs and presets
│   ├── entity_analysis.py     # Entity recognition and pronunciation overrides
│   ├── voice_formulas.py      # Voice formula parsing and blending
│   ├── voice_profiles.py      # Named voice profiles persistence
│   ├── voice_cache.py         # Voice catalog metadata cache
│   ├── voice_utils.py         # Voice target and profile resolution
│   ├── voice_resolution.py    # Voice provider resolution
│   ├── voice_catalog.py       # Built-in voice catalog helpers
│   ├── voice_loader.py        # Voice selection and preset loading
│   ├── model_paths.py         # Model, Hugging Face and cache folder resolution
│   ├── engine_manifest.py     # Engine, variant, runtime and capability manifests
│   ├── url_guard.py           # SSRF and origin validation helpers
│   ├── cover_image.py         # Cover magic-byte sniffing and extraction
│   └── metadata_*.py          # Metadata extraction, merging and overrides
│
├── application/               # Use-case orchestration, queues, persistence
│   ├── conversion_service.py  # Top-level run_conversion() entry point
│   ├── conversion_executor.py # Chapter/segment execution and live reader hooks
│   ├── conversion_planner.py  # Conversion planning for drafts and direct requests
│   ├── conversion_request.py  # Canonical ConversionRequest
│   ├── conversion_config.py   # Chapter, cover, pronunciation, save and EPUB configs
│   ├── conversion_models.py   # Application job and draft models
│   ├── conversion_result.py   # ConversionResult and artifact metadata
│   ├── conversion_ports.py    # Protocols and dependency ports
│   ├── subtitle_executor.py   # Timed subtitle and timestamp-text conversion
│   ├── draft_service.py       # Studio preparation drafts and source analysis
│   ├── job_manager.py         # Worker queue and LiveStreamRecorder lifecycle
│   ├── live_stream.py         # Incremental WAV chunk recorder
│   ├── ephemeral_reader.py    # Ephemeral reader state
│   ├── events.py              # Typed EventBus and SSE envelope serialization
│   ├── model_manager.py       # Offline model and optional runtime downloads
│   ├── settings_service.py    # Schema-validated settings persistence
│   ├── settings_backup.py     # Settings export/import with secret stripping
│   ├── storage.py             # SQLite WAL job, event and draft store
│   ├── activity.py            # Compact activity history
│   ├── book_folders.py        # Library book folder management
│   ├── book_sidecar.py        # .abogen.json sidecar read/write
│   ├── cleanup.py             # Ephemeral cache and temp cleanup
│   ├── integration_hooks.py   # Audiobookshelf and integration hooks
│   ├── memory_audio.py        # In-memory audio transfer helpers
│   ├── output_layout_service.py # Output path and folder layout resolution
│   ├── playback_progress.py   # Playback progress persistence
│   ├── voice_preview.py       # Short WAV preview generation across providers
│   ├── voice_resolver.py      # Voice provider resolution for jobs
│   ├── voice_design_service.py # Designed voice management
│   ├── whisper_transcribe.py  # Optional reference audio transcription
│   └── engines/               # Engine runtime services
│       ├── memory_budget.py   # Installed size and working-set memory estimates
│       ├── model_store.py     # Variant downloads, integrity and installed records
│       ├── native_runtime.py  # Verified audio.cpp native runtime downloads
│       ├── residency.py       # Warm worker residency and eviction
│       ├── runtime_manager.py # Isolated runtime environments and lifecycle
│       ├── selection.py       # Engine/variant capability routing
│       └── service.py         # Engine catalogue service facade
│
├── infrastructure/            # Concrete file, subtitle, storage and HF I/O
│   ├── exporters.py           # M4B metadata/chapter embedding
│   ├── subtitle_writer.py     # SRT, VTT, ASS writers
│   ├── json_store.py          # Atomic owner-only JSON persistence
│   ├── huggingface.py         # Hugging Face download tracking and observer
│   └── pronunciation_store.py # Pronunciation overrides persistence
│
├── integrations/              # External service clients
│   ├── audiobookshelf.py      # Audiobookshelf API client
│   ├── calibre_opds.py        # Calibre OPDS catalogue client
│   └── llm.py                 # OpenAI-compatible LLM cleanup client
│
├── epub3/                     # Synchronized EPUB 3 Media Overlays exporter
│
├── tts_plugin/                # Extensible TTS plugin and API provider architecture
│   ├── api_providers.py       # OpenAI-compatible and hosted API providers
│   ├── loader.py              # Plugin directory loader and validation
│   ├── plugin_manager.py      # Discovery, caching, activation and disposal
│   ├── manifest.py            # PluginManifest, EngineManifest, VoiceManifest
│   ├── engine.py              # Engine and EngineSession protocols
│   ├── capabilities.py        # Optional capability protocols
│   ├── errors.py              # EngineError hierarchy
│   ├── host_context.py        # HostContext services
│   ├── optional_engine.py     # Optional local engine helper and WAV encoding
│   ├── plugin.py              # Plugin wrapper types
│   ├── offload.py             # CPU/GPU offload helpers
│   ├── precision.py           # Device precision selection
│   ├── seeding.py             # Deterministic seed helpers
│   ├── speed.py               # Speed mapping and tempo helpers
│   ├── types.py               # Requests, audio, voices and configs
│   ├── utils.py               # create_pipeline(), get_voices(), Pipeline wrapper
│   ├── worker.py              # Isolated worker process
│   ├── worker_client.py       # Worker process client
│   └── model_runtime/         # Manifest-driven runtime backends
│       ├── schema.py          # Runtime model manifests and validation
│       ├── registry.py        # Manifest model registry
│       ├── backends.py        # ONNX, safetensors/torch, GGUF and HTTP backends
│       └── hardware.py        # Runtime hardware capability detection
│
├── adapters/                  # Delivery mechanisms (HTTP/SPA server and CLI)
│   ├── http/
│   │   ├── app.py             # FastAPI app factory and SPA static delivery
│   │   ├── launcher.py        # Local server launcher (abogen command)
│   │   ├── server.py          # Standalone server entry point (abogen-server)
│   │   ├── runtime.py         # AppRuntime dependency container
│   │   ├── schemas.py         # Pydantic v2 request/response contracts
│   │   ├── sse.py             # Multiplexed /api/events SSE stream with replay
│   │   ├── security.py        # Host, origin, CSRF, jail and response hardening
│   │   ├── auth_token.py      # Token resolution and derived session cookie
│   │   ├── console_log.py     # Console log redaction
│   │   ├── deps.py            # Router dependencies
│   │   ├── errors.py          # API error handlers
│   │   └── routers/           # activity, drafts, integrations, jobs, library,
│   │                          # listen_only, models, overrides, progress,
│   │                          # providers, settings, system, voices
│   └── cli/
│       └── main.py            # Unified CLI entry point (abogen-cli)
│
├── pyqt/                      # Legacy PyQt6 desktop GUI (abogen-gui, top-level package)
│   ├── main.py                # PyQt entry point
│   ├── gui.py                 # Main window
│   ├── conversion.py          # PyQt conversion thread and dialogs
│   ├── book_handler.py        # Book preparation dialog
│   ├── book_parser.py         # Book parser bridge (moved from root book_parser.py)
│   ├── predownload_gui.py     # Model pre-download dialog
│   ├── queue_manager_gui.py   # Queue manager window
│   ├── queued_item.py         # Queued item model
│   └── voice_formula_gui.py   # Voice formula dialog
│
├── assets/                    # Icons, flags and UI images
├── libs/                      # Bundled platform libraries
└── resources/                 # Runtime resources

plugins/                       # 14 built-in local TTS plugins
├── kokoro/                    # Kokoro 82M (CUDA batching, spaCy and subtitles)
├── supertonic/                # Supertonic 3 ONNX model
├── kitten_tts/                # KittenTTS ONNX
├── pocket_tts/                # Pocket TTS (CPU-first, cloning)
├── chatterbox/                # Chatterbox Turbo / Multilingual / Nano
├── qwen3_tts/                 # Qwen3-TTS CustomVoice / Base / VoiceDesign
├── voxcpm/                    # VoxCPM 2 (GGUF / audio.cpp, MLX variant)
├── audio8_tts/                # Audio8 TTS 0.6B
├── dots_tts/                  # Dot.TTS Soar
├── index_tts/                 # IndexTTS 2.5
├── breeze_tts_2/              # Breeze-TTS-2 GGUF on audio.cpp
├── omnivoice/                 # OmniVoice Local
├── cosyvoice/                 # CosyVoice 3 isolated runtime
└── moss_tts_nano/             # MOSS-TTS-Nano isolated runtime
```

### Root package allowlist and removed dead files

Only the seven root modules listed above (`bootstrap.py`, `shutdown.py`, `offline_mode.py`, `constants.py`, `utils.py`, `check_cuda.py`, `is_nvidia.py`) remain at the top level of `abogen/` in addition to `__init__.py` and `VERSION`.

Dead files and legacy shims have been removed outright: root `gui.py`, `main.py`, `queue_manager_gui.py`, `voice_formula_gui.py`, `queued_item.py`, `heteronym_overrides.py`, `voice_metadata.py`, `debug_tts_samples.py`, `domain/speaker_metadata.py`, `application/chapter_selection.py`, and `pyqt/conversion_adapter.py`.

Moved modules now live in their owning layers: parsing helpers in `pyqt/book_parser.py`, domain helpers in `domain/` (`chunking.py`, `text_extractor.py`, `subtitle_utils.py`, `speaker_analysis.py`, `speaker_configs.py`, `entity_analysis.py`, `voice_formulas.py`, `voice_profiles.py`, `voice_cache.py`, and `domain/normalization/`), `integrations/llm.py`, `infrastructure/huggingface.py`, and `infrastructure/pronunciation_store.py`.

---

## Frontend (`frontend/src/`)

Organized by feature and responsibility so every screen and reusable primitive is easy to locate:

```
frontend/src/
├── App.tsx                    # Router and route-level layout composition
├── main.tsx                   # React entry point
│
├── api/
│   ├── http.ts                # Fetch wrapper, ApiError, blob helper
│   ├── types.ts               # TypeScript DTOs matching FastAPI schemas
│   ├── client.ts              # Typed API client functions
│   └── sse.ts                 # Live SSE hook updating jobs, models and reader chunks
│
├── hooks/
│   ├── usePresence.ts         # Smooth enter/exit mount animation hook
│   ├── useScrollbarPadding.ts # Scrollbar gutter handling
│   └── useScrollLock.ts       # Modal and drawer scroll lock
│
├── i18n/
│   └── strings.ts             # Shared UI strings
│
├── lib/
│   ├── bookPlayer.tsx         # Book player context and state
│   ├── clipboard.ts           # Clipboard helpers
│   ├── connection.ts          # Backend connection and sign-in state
│   ├── engineLicenses.ts      # Engine license metadata and acceptance keys
│   ├── errors.ts              # Error formatting helpers
│   ├── format.ts              # Date, size and duration formatting
│   ├── listSelection.ts       # List selection helpers
│   ├── motion.ts              # Shared animation duration/easing tokens
│   ├── overlayStack.ts        # Overlay Escape and layering stack
│   ├── previewErrorPayload.ts # Voice preview error payload helpers
│   ├── queryInvalidation.ts   # Shared TanStack Query invalidation helpers
│   ├── scrollMemory.ts        # Per-route/tab scroll restoration
│   ├── settingsCore.ts        # Settings registry client types
│   ├── settingsIntegration.ts # Integration settings helpers
│   ├── settings.tsx           # Shared settings store
│   ├── sliderMath.ts          # Slider math helpers
│   ├── studioSession.ts       # Studio draft session helpers
│   ├── theme.tsx              # Light / Dark / System theme provider
│   ├── toast.tsx              # Toast notification state
│   ├── voicePreviewErrors.ts  # Voice preview failure presentation
│   └── voicePreviewPlayer.ts  # Voice preview playback
│
├── components/
│   ├── ui/                    # Reusable primitives (Button, Card, Input, Dialog, Modal,
│   │                          # Dropdown, ToastContainer, StatusBadge, SelectionPill,
│   │                          # PresetButtons, CopyButton, primitives)
│   ├── layout/                # AppShell, CommandPalette, ConnectionGate,
│   │                          # ConnectionScreens, ScrollManager
│   ├── books/                 # BookCard, BookCover, BookFoldersManager
│   ├── models/                # ApiProviderModal, EngineDialog,
│   │                          # EngineAboutModal, CapabilityList, DeviceChip,
│   │                          # ModelFoldersControl, ModelSetupProvider,
│   │                          # hardwareLabel, setupSteps
│   ├── player/                # BookPlayerBar
│   ├── reader/                # ReaderView, readerSearch
│   ├── settings/              # SettingsField, CommitSlider, DeferredValueInput,
│   │                          # LlmSetupGuide
│   ├── studio/                # BookSettingsPanel, ChapterEditorModal,
│   │                          # StagedBookCard, chapterUtils
│   ├── voices/                # VoiceCatalog, VoicePickerModal, VoiceIcons,
│   │                          # KokoroVoiceMixerModal, ModelVoiceClonerModal,
│   │                          # ModelVoiceDesignerModal, EngineLicenseAcceptanceModal,
│   │                          # PresetVoiceDirectionModal, ProviderSettingsModal,
│   │                          # ReferenceAudio, TagPromptInput, LanguageSelect,
│   │                          # NoPresetVoicesNotice, voiceUtils, gpuFallback
│   ├── FileBrowserModal.tsx   # Server/local file and folder picker
│   └── FolderPicker.tsx       # Folder path picker
│
├── pages/
│   ├── NewAudiobookPage.tsx   # Home composer and preparation studio
│   ├── LibraryPage.tsx        # Library and queue list
│   ├── BookDetailPage.tsx     # Progress, logs and output actions
│   ├── ReaderPage.tsx         # Synchronized Live, Completed and Listen-Only reader
│   ├── VoicesPage.tsx         # Voice catalog, mixer, cloner and designer
│   ├── ModelsPage.tsx         # Local engines, API providers and offline cache
│   ├── ActivityPage.tsx       # Activity history
│   ├── SettingsPage.tsx       # Searchable settings workspace
│   └── settings/              # GeneralCategory, AudioCategory, FoldersCategory,
│                              # PronunciationsCategory, ReaderCategory,
│                              # SystemCategory, BackupCategory
│
├── styles/
│   └── globals.css            # Design tokens (darker content canvas, lighter sidebar)
│
└── __tests__/                 # Node test runner suites (*.test.ts)
```

---

## Tests (`tests/` + `frontend/src/__tests__/`)

```
tests/
├── conftest.py                # Shared backend fixtures
├── fixtures/
│   ├── abogen_debug_tts_samples.epub
│   └── plugins/               # Loader/contract fixture plugins (not shipped plugins)
│       ├── fake_plugin/
│       ├── import_error/
│       ├── invalid_api_version/
│       ├── invalid_capabilities/
│       ├── missing_create_engine/
│       ├── missing_manifest/
│       └── missing_model_requirements/
├── plugins/                   # Generic auto-discovery tests for shipped plugins/
│   ├── conftest.py
│   └── test_all_plugins.py
├── contracts/                 # Plugin architecture contract tests
│   ├── conftest.py
│   ├── engine_contract.py
│   └── test_*_contract.py, test_integration.py
└── test_*.py                  # Unit, integration, security, performance and layer tests

frontend/src/__tests__/
└── *.test.ts                  # Discovered by node --test glob
```

Fixture plugins under `tests/fixtures/plugins/` are intentionally separate from the generic auto-discovery tests in `tests/plugins/`. The latter scan only the shipped top-level `plugins/` directory.

---

## Adding API Providers (JSON & UI)

Users can add any OpenAI-compatible TTS endpoint (OpenAI, Kokoro-FastAPI, Speaches, Groq, or custom URLs) either through **Models & APIs -> Add API Provider** or directly in `<settings_dir>/api_providers.json`:

```json
{
  "version": 1,
  "providers": {
    "openai": {
      "name": "OpenAI",
      "kind": "openai-compatible",
      "base_url": "https://api.openai.com/v1",
      "api_key": "{env:OPENAI_API_KEY}",
      "default_model": "gpt-4o-mini-tts",
      "default_voice": "nova",
      "models": [
        { "id": "gpt-4o-mini-tts", "name": "GPT-4o Mini TTS" },
        { "id": "tts-1", "name": "TTS-1" }
      ],
      "voices": ["alloy", "nova", "onyx"],
      "enabled": true
    }
  }
}
```

Secrets support `{env:VAR_NAME}` and `$VAR_NAME` environment-variable interpolation so API keys never need to be stored in plaintext on disk.

---

## Live Streaming Book Reader

While a conversion job runs, `LiveStreamRecorder` buffers synthesized 24 kHz audio segments and flushes playable WAV chunks (`chunk_000000.wav`, ...) starting after about 1.5 seconds of speech. Each flush updates `live_manifest.json` and emits a `job.live_chunk` SSE event so the browser Reader streams audio and highlights synchronized sentences in real time as the book generates.
