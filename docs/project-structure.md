# Abogen Project Structure

Abogen follows a clean **Single-Core Layered Architecture** on the Python backend and a **modular feature-organized React/TypeScript SPA** on the frontend.

---

## Backend (`abogen/` + `plugins/`)

Core business logic has **zero UI/HTTP framework dependencies** (enforced by `tests/test_architecture_layers.py`).

```
abogen/
├── domain/                    # Pure business logic & schemas (no upward imports)
│   ├── settings_core.py       # Single source of truth SETTINGS_REGISTRY (labels, help, search keywords)
│   ├── subtitle_parser.py     # SRT / VTT / ASS (+ karaoke word timings) parser for the Reader
│   ├── conversion_engine.py   # Shared TTS segment synthesis loop + on_segment_emitted hook
│   ├── conversion_pipeline.py # Pre/post-TTS segmentation & spaCy rules
│   ├── split_pattern.py       # Language/subtitle-mode split patterns
│   ├── pipeline_factory.py    # Multi-provider PipelinePool (local plugins + API providers)
│   ├── audio_sink.py          # Background WAV/FLAC/FFmpeg output writers
│   └── voice_utils.py         # Voice target & profile resolution
│
├── application/               # Use-case orchestration, queues, persistence
│   ├── conversion_service.py  # Top-level run_conversion() entry point
│   ├── conversion_executor.py # Chapter/segment execution + live reader hooks
│   ├── job_manager.py         # SQLite-backed worker queue + LiveStreamRecorder lifecycle
│   ├── live_stream.py         # Incremental WAV chunk recorder for Listen-While-Processing
│   ├── draft_service.py       # Studio preparation drafts & speaker/entity scans
│   ├── settings_service.py    # Schema-validated settings persistence
│   ├── voice_preview.py       # Short WAV preview generation across all providers
│   └── events.py              # Typed EventBus & SSE envelope serialization
│
├── infrastructure/            # File exporters & subtitle writers
│   ├── exporters.py           # M4B metadata/chapter embedding
│   └── subtitle_writer.py     # SRT, VTT, ASS writers
│
├── tts_plugin/                # Extensible TTS plugin & API provider architecture
│   ├── api_providers.py       # OpenAI-compatible API providers & JSON store
│   ├── plugin_manager.py      # Discovers built-in, user Python plugins, and API providers
│   ├── manifest.py            # PluginManifest, ParameterManifest, VoiceManifest
│   ├── engine.py              # Engine & EngineSession protocols
│   └── utils.py               # create_pipeline(), get_voices(), Pipeline wrapper
│
├── adapters/                  # Delivery mechanisms (HTTP/SPA, Desktop WebView, CLI)
│   ├── http/
│   │   ├── app.py             # FastAPI app factory + SPA static delivery
│   │   ├── sse.py             # Multiplexed /api/events SSE stream with replay
│   │   ├── schemas.py         # Pydantic v2 request/response contracts
│   │   ├── runtime.py         # AppRuntime dependency container
│   │   └── routers/           # Focused REST routers: jobs, drafts, providers, settings, voices, ...
│   ├── desktop/               # PyWebView desktop host launcher
│   └── cli/                   # CLI entry points
│
├── integrations/              # Audiobookshelf & Calibre OPDS clients
├── epub3/                     # Synchronized EPUB 3 Media Overlays exporter
└── pyqt/                      # Legacy desktop PyQt6 adapter

plugins/                       # Built-in local TTS plugins
├── kokoro/                    # Kokoro 82M (with CUDA batching)
└── supertonic/                # SuperTonic v1
```

---

## Frontend (`frontend/src/`)

Organized by feature and responsibility so every screen and reusable primitive is easy to locate:

```
frontend/src/
├── api/
│   ├── http.ts                # Fetch wrapper, ApiError, blob helper
│   ├── types.ts               # TypeScript DTOs matching FastAPI schemas
│   ├── client.ts              # Typed API client functions
│   └── sse.ts                 # Live SSE hook updating jobs, models & live reader chunks
│
├── hooks/
│   ├── usePresence.ts         # Smooth enter/exit mount animation hook
│   └── usePinnedModels.ts     # Persistent pinned provider/model favorites
│
├── lib/
│   ├── audio.tsx              # Global AudioDock context for voice previews & quick play
│   ├── bridge.ts              # Desktop PyWebView vs Web browser bridge
│   └── theme.tsx              # Light / Dark / System theme provider
│
├── components/
│   ├── ui/                    # Reusable primitives (Button, Card, Input, Switch, Modal, Badge...)
│   ├── layout/                # AppShell (lighter sidebar, darker content), CommandPalette
│   ├── models/                # Unified ModelPicker popup + ApiProviderModal
│   ├── reader/                # Live streaming audio player hook, synced transcript, TOC, toolbar
│   ├── settings/              # Searchable SettingRow & category helpers
│   ├── AudioDock.tsx          # Bottom quick-listen audio dock
│   └── FileBrowserModal.tsx   # Server/local file & folder picker
│
├── pages/
│   ├── QuickConvertPage.tsx   # Beginner-friendly home composer
│   ├── StudioPage.tsx         # Chapter, speaker & pronunciation editor
│   ├── QueuePage.tsx          # Queue & library with Listen Live & Read buttons
│   ├── JobDetailPage.tsx      # Progress, logs & output actions
│   ├── ReaderPage.tsx         # Synchronized Live & Completed Book Reader
│   ├── ModelsPage.tsx         # Local engines, API providers & offline cache
│   ├── VoicesPage.tsx         # Voice catalog, formula mixer & speaker cast presets
│   ├── OverridesPage.tsx      # Global pronunciation dictionary & normalization preview
│   ├── FindBooksPage.tsx      # Calibre OPDS browser
│   └── SettingsPage.tsx       # Searchable, plain-English settings workspace
│
└── styles/
    └── globals.css            # Design tokens (darker content canvas, lighter sidebar)
```

---

## Adding API Providers (JSON & UI)

Users can add any OpenAI-compatible TTS endpoint (OpenAI, Kokoro-FastAPI, Speaches, Groq, or custom URLs) either through **Models & APIs → Add API Provider** or directly in `<settings_dir>/api_providers.json`:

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

While a conversion job runs, `LiveStreamRecorder` buffers synthesized 24 kHz audio segments and flushes playable WAV chunks (`chunk_000000.wav`, …) starting after ~1.5 seconds of speech. Each flush updates `live_manifest.json` and emits a `job.live_chunk` SSE event so the browser Reader streams audio and highlights synchronized sentences in real time as the book generates.
