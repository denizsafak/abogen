# Unreleased
- **Monochrome minimal theme redesign, lag fixes, and 6-section Settings reorganization:** replaced colored UI chrome with a pure neutral monochrome palette (light `#f7f7f7` / `#ffffff` / `#141414` and dark `#0f0f0f` / `#181818` / `#f5f5f5`), added `--c-accent-ink` and `--c-local-hover` tokens so buttons and switches stay high-contrast in both themes, set API and capability tokens to neutral monochrome (removing blue/purple/pink/cyan/teal chrome), kept semantic green strictly for active play/loading/selected buttons and local/ready icons (plus amber/red for warnings/errors), made the sidebar active row and top header seamlessly neutral, and scoped `corner-shape: squircle` to rounded utility classes instead of `*`. Eliminated UI lag across navigation and Reader playback by isolating volume/mute into an external `createPlayerVolumeStore` (`useBookPlayerVolume`), splitting and memoizing `BookPlayerBar` (`PlayerScrubber`, `PlayerSleepLabel`, `PlayerVolumeControl`), memoizing `ReaderPage`/`ReaderView` callbacks and DOM refs with `content-visibility: auto` on chapter sections, scoping search match updates to the active chapter, replacing hover API prefetching with JS route chunk preloading, short-circuiting closed `CommandPalette` searches, removing `refetchOnMount: "always"`/`refetchOnWindowFocus: true` from `LibraryPage`, fast-pathing zero-offset restores in `scrollMemory.ts`, removing `ToastContainer`'s `#root` `MutationObserver` in favor of player-bar state, memoizing `SettingsField`, and removing `animate-fade-up` from top-level route containers. Reorganized `SETTINGS_SECTIONS` into 6 cohesive sections (`appearance`, `audio`, `output`, `pronunciations`, `folders`, `system`), moved `normalize_chapter_opening_caps` to `normalization`, deleted `AudioCategory.tsx`, co-located AI Text Cleanup fields and `LlmSetupGuide` inside a single collapsible card under Library & Integrations, and moved Backup & Restore into System & Backup.
- **Settings cleanup and integration fixes (breaking removals):** removed 5 dead/no-op settings from `SETTINGS_REGISTRY` (`speaker_preset`, `enable_entity_recognition`, `speaker_pronunciation_sentence`, `speaker_random_languages`, `llm_context_mode`), moved `check_updates` to `scope="pyqt"`, added missing `visible_when` rules for `max_subtitle_words` and `normalization_apostrophes_*`, filtered local-only binary/path settings out of `/api/settings/schema` in remote mode, fixed masked-secret placeholder fallback and `verify_ssl` forwarding on integration/LLM test endpoints, aligned `use_silent_gaps`/`chapter_intro_delay`/`normalize_chapter_opening_caps`/`voice` fallback defaults with `SETTINGS_REGISTRY`, and fixed backup rollback cache clearing.
- **Security hardening, reliability, dead-code cleanup, and packaging fixes:** hardened `url_guard.py` against decimal/hex/octal/shorthand IPv4, trailing-dot hostnames, and IPv4-mapped IPv6 metadata SSRF bypasses; fixed `strip_userinfo` on prose error strings and applied it to Jobs/LLM errors; blocked non-`http`/`https` redirects in the LLM client; gated `POST /api/providers/scaffold` and `POST /api/models/audiocpp/use-managed` to local mode (403 remote); redacted remote host paths in `progress`, `drafts`, `jobs`, `system`, and `library`; replaced HTTP 500 exception leakage in `voices.py`; streamed Calibre OPDS book downloads directly to disk; capped `ephemeral_progress` and pruned stale `_token_failures`; replaced unbounded sidecar locks with a 64-lock pool; excluded root static assets from loopback auto-login; switched `ApiProviderStore._write_raw` to atomic `0600` writes; moved draft clone temp WAVs into `get_ephemeral_upload_dir()`; validated non-loopback auth before creating runtime; fixed cold-start `load_settings()` recursion in `PluginManager.discover()`; fixed `ActivityRegistry.bind_job_events()` deep-copy regression via `_peek_state()`; isolated module-level `catalog_families()` from host-synced specs; fixed blocking sync I/O routes, zombie `open_path`/sleep-inhibitor processes, byte-by-byte stdout streaming, silent `save_config`/engine failures, and missing `"abogen-ref-"` temp sweep; deduplicated upload streaming into `abogen/adapters/http/uploads.py` and private-dir helpers into `path_utils.py`; lazy-imported CLI commands; deleted unused `abogen/resources/*.whl` and empty `GeneralCategory.tsx`/`ReaderCategory.tsx`/`StatusDot`; removed unused `gpustat`/`chardet` (added explicit `psutil`); fixed `sdist` excluding `/abogen/resources`; fixed `Dockerfile` venv/`--system` mismatch and CI `docker-compose*.y*ml` glob.
- **Strict global single-model residency and seamless Reader/Preview playback:** enforced a hard global single-model ceiling (`MAX_LOADED_MODELS = 1`) across GPU, MPS, and CPU combined in `ModelResidencyManager` and `AudioCppEngineManager`, removing the `max_loaded_models > 1` multi-model loophole and routing `supertonic` voice previews through residency with single-entry non-resident fallback eviction. Listen-Only Reader now synthesizes one sentence per lease (cursor first), registers a preemption hook with `ModelResidencyManager`, pauses cleanly when a preview or job needs another model, auto-pauses and surfaces errors on cursor failure, recovers errored sentences on resume/seek, and pauses when `POST /api/models/unload` is called. Added `ephemeral.session_state` and `memory.changed` SSE events, updated `voicePreviewController` to await the Reader pause hook **before** issuing preview requests, fixed the bottom player Play button getting stuck in loading (excluding errored sentences from `listenWaiting`, adding 2.5s safety reconciliation during waits, aborting in-flight fetches on pause, and allowing clicking a spinning Play button to cancel loading).
- **Pinned `audio.cpp` runtime with automatic updates:** replaced the minimum-version policy (`AUDIOCPP_MIN_VERSION`, `AUDIOCPP_MIN_VERSION_TUPLE`, `require_supported_version`, and API field `min_version`) with a strictly pinned release tag (`AUDIOCPP_RELEASE_TAG`, `AUDIOCPP_PINNED_VERSION`, `AUDIOCPP_PINNED_VERSION_TUPLE`, `require_pinned_version`, `version_matches_pinned`, and API fields `pinned_version` / `release_tag`). `AUDIOCPP_RELEASES_API_URL` now targets `/releases/tags/{AUDIOCPP_RELEASE_TAG}` instead of `/releases/latest`, and stale cached catalogs from a different tag are ignored. When Abogen starts with an existing managed `audio.cpp` runtime from a different release (and Strict Offline Mode is off), it automatically downloads and verifies the pinned release in the background via `ActivityRegistry` (never downloading unsolicited on fresh installs with no runtime yet). Synthesis and model installs seamlessly join or trigger the shared update, CUDA runtime libraries are reused across versions, `repair()` is now atomic, superseded version folders are pruned only after self-check passes, and Models adds a shared update banner with live progress, cancel, offline retry, and one-click switching from an outdated custom binary path (`POST /api/models/audiocpp/update`, `/use-managed`, `/cancel`).
- **audio.cpp v0.9.9 compatibility and new TTS models:** bumped the pinned and bootstrap runtime version to `v0.9.9`, added the newly published **Irodori-TTS v5** (`irodori_tts_v5`: 48 kHz Japanese RF and MeanFlow checkpoints, MIT) and **Chotu-TTS v0.3** (`chotu_tts`: CPU-only FP32 English TTS with 8 voices, Apache-2.0, requires eSpeak NG) model specs and catalog entries (now 68 engines / 69 TTS & voice-design families / 70 specs), and synced `gradium_phonon` family-level languages to all 15 supported languages. Added `IRODORI_V5_DESIGN_SPEC` (with `[笑い]`/`[ため息]`/`<whisper>`/`<slow>` annotation tags), wired `irodori_tts_v5` clone direction routing via `options.style_instruct` (never combining `instruct` with a speaker reference), forced CPU backend for `cpu_only` models such as `chotu_tts`, guarded `seed` and unsupported language fields against strict v0.9.9 validation, mapped HTTP `408` to `AudioCppRequestTimeout` and HTTP `400` task rejections to `InvalidInputError`, and stopped misclassifying unknown/unsupported session/load options as `AudioCppUnsupportedModelError`.
- **Runtime-safe model catalog:** removed Chotu-TTS (`chotu_tts`) from the bundled catalog because the published audio.cpp v0.9.8-mr3 runtime does not support that model family, added runtime family probing from the shipped `model_specs` folder for server-only archives, and made engine and voice catalogs, model compatibility, install gating and voice selection reject any model family the installed runtime does not support before download, preview, cloning or design.
- **Centralized cache and temporary file management (`CacheTempService`):** added `abogen/application/cache_temp_service.py` to own deterministic model/runtime staging leases, automatic startup/post-operation/shutdown sweeps (including cleaning leftover pre-refactor `uv`/`pip` caches and orphaned `.tmp-*`/`.old-*` swap directories while pruning empty `tmp/` folders), a private `0700` LRU-capped reference-audio cache, private rotated audio.cpp server logs, and `POST /api/system/clear-cache`. All cache/temp operations emit clear terminal logs under `abogen.cache`. Also wrapped M4B metadata export temp cleanup in `try/finally`.
- **Faster Models and Voices loading:** cached `audiocpp_server --version` probes (by file stat) and binary discovery (by directory mtimes), added single-flight revision-keyed caching to `EngineService.catalog()`, `build_providers_payload()`, `ModelSchemaService.schema_for()`, `ModelManager.list_spacy_models()`, and storage usage walks, removed duplicate `aligner_payload()` and 68x per-engine `runtime.status()` calls, eliminated double JSON parsing of model specs, combined `nvidia-smi` queries into one call, raised frontend `QueryClient` default `staleTime`, gated `speaker-configs` to the Cast tab, removed duplicate `models-memory` polling, and added sidebar hover/focus prefetching for `/models` and `/voices`.
- **Visible page scrollbar under pop-ups:** updated `useScrollLock` to contain wheel, touch, and keyboard scroll gestures to scrollable overlay surfaces without mutating `body` or `<main>` `overflow`/`paddingRight`, preventing scrollbar disappearance and layout shift. Added `overscroll-contain` and `data-scroll-lock-allow` on modal, drawer, popover, and dropdown menu surfaces.
- **Universal language names, flags, and full 646-language OmniVoice catalog:** bundled OmniVoice's Apache-2.0 646-language catalog (`abogen/resources/omnivoice_languages.tsv`), wired full-name ISO 639-3 resolution and cross-code synthesis mapping (`ar` <-> `arb`, `tl` <-> `fil`, `en-US` -> `en`, plus all 646 IDs) across `abogen/domain/languages.py`, `providers.py`, and `audiocpp_engine.py`, replaced vague `"80+"` / `"100+"` / `"auto"` badges with concrete searchable language lists (`higgs_audio_tts`: 100, `fish_audio`: 80, `fish_drama3`: 30, `auk`: 10), removed the 32 GB joint text-to-video-and-audio `minimax_h3` spec from the audiobook TTS catalog, upgraded `Dropdown` and `LanguageBadgeList` with flush concentric searchable layouts, incremental load-on-scroll through all 646 languages, and native endonym + diacritic-insensitive search (`Intl.DisplayNames` + Unicode NFD folding so `"Türkçe"`, `"turkce"`, `"Deutsch"`, `"日本語"`, `"Español"`, `"العربية"`, etc. all match), and fixed nested portaled `Dropdown` clicks inside `Popover`. Expanded `LanguageFlagIcon` with crisp SVG flags for 75+ regions plus aligned monospace ISO 639-3 code badges (`ADY`, `KAB`, etc.) for regional languages without a single country flag.
- **audio.cpp migration hardening and cleanup:**
  - Deleted dead shim modules `abogen/application/engines/models_catalog.py` and `abogen/application/engines/gguf_registry.py`; moved Hugging Face tree discovery (`hf_repo_tree_files`, `discover_repo_ggufs`, `clear_gguf_discovery_cache`) out of `abogen/domain/gguf_registry.py` into `gguf_downloader.py`.
  - Consolidated shared primitives (`sha256_file`, `disk_free_bytes`, transactional `atomic_swap_dir`) into `abogen/domain/path_utils.py`, unified cancellation exceptions in `abogen/application/engines/errors.py`, consolidated hardware probing in `abogen/application/engines/hardware.py`, and decoupled `abogen/domain/device.py` via `register_backend_selector()`.
  - Fixed remote-mode RCE/jail bypasses in `PATCH /api/settings` and `POST /api/settings/import` (blocked `audiocpp_binary_path`, `mecab_library_path`, `espeak_library_path` in remote mode; jailed `audiocpp_models_dir`, `espeak_data_path`, `unidic_data_path`), fixed path traversal in `ModelSchemaService.sync_from_audio_cpp` and `ModelStore.move_variant`, expanded remote host-path redaction in `GET /api/models/storage` and `POST /api/models/audiocpp/sync-specs`, hardened tar/zip extraction (symlink containment, 4 GB / 10k member caps, `0755` mask), enforced HTTPS-only redirects without cross-host auth forwarding, removed the deadlocking/SIGTERM-swallowing signal handler in `audiocpp_server.py`, fixed `GgufDownloader` 416 retry/206 `Content-Range`/`Content-Length`/corrupt-file handling, made `ModelStore` swaps transactional, and strengthened `tests/test_architecture_layers.py`.
  - Fixed `AudioCppSpecProvider.reload()` so `gguf_registry` and `engine_manifest` refresh instead of staying frozen from import time.
  - Fixed `EngineService._run_install()` to pass `<target_folder>/runtimes` (instead of the models folder root) when installing the native runtime.
- **Automatic phonemizer provisioning:** eSpeak NG resolves automatically from manual overrides, static audio.cpp data, system installs, or the bundled `espeakng-loader` fallback and is injected through `AUDIOCPP_ESPEAK_LIBRARY` / `AUDIOCPP_ESPEAK_DATA`. Japanese Kokoro validates libmecab for `AUDIOCPP_MECAB_LIBRARY`, uses embedded UniDic with the multilingual GGUF, or falls back to client-side `fugashi` + `unidic-lite` supplied phonemes. Settings diagnostics show the active backend.
- **Dynamic schema-driven model configuration:** the legacy hardcoded model settings popup and its `provider_params` / `supertonic_total_steps` settings were removed. A shared `ModelSchemaService` normalizes every generated audio.cpp model JSON (packages with `(recommended)` badges, capabilities, languages, request/session/load options) and drives the new WebUI and PyQt `DynamicModelConfigModal`, model setup badges, and dynamic payload builders. Model configuration popups exclude only options Abogen configures separately: language, voice selection and per-voice directions, speed, text input, cloned voice transcripts and automatic eSpeak paths. Other model JSON options such as return timestamps, seed, phoneme rules, chunking, streaming, generation and session tuning stay editable and are preserved in schema responses, saved overrides and runtime merges. Model options are stored only as explicit overrides, inherit native audio.cpp defaults otherwise, validate min/max/enum/JSON constraints, and reload the active model session when session options change.
- **Kokoro phoneme-to-word alignment:** Kokoro requests `return_timestamps=true` and maps frame-accurate phoneme-group spans back to written words using batched local G2P IPA hints (eSpeak NG/`espeakng-loader` and Japanese fugashi/UniDic), normalized IPA and monotonic character alignment with interpolation and proportional fallback. Phoneme labels never leak into display text, Kokoro never loads the shared Qwen3 aligner, and the Reader still validates timed words against the cue text and smooth-paces highlights inside the active cue when word timings are unavailable or mismatched.
- Fixed Japanese Kokoro voice previews failing with `Kokoro UniDic resources are not bundled in this GGUF` by adding the published `kokoro-82m-multilingual-q8_0` GGUF variant (bundled multilingual G2P tables, UniDic and eSpeak data) and making variant selection language-aware. Japanese voices, including blends whose first voice is Japanese, now route to the multilingual variant in previews, conversions and Reader when installed, while compact Q8_0/BF16 packages stay the default for other languages and use the client-side supplied-phoneme fallback for Japanese when no native UniDic package or libmecab is available.
- Unified every local TTS engine and word-level alignment behind one shared `0xShug0/audio.cpp` native runner (minimum v0.9.8). Removed the per-engine Python virtual environments, worker processes, runner scripts, PyTorch/CUDA/ROCm extras, old optional engine pip extras, Hugging Face snapshot caches and legacy runtime reporting and cleanup actions. Models now download directly as GGUF files from Hugging Face into one configurable GGUF models folder, verified by size and checksum and tracked by the shared model store.
- Replaced the 14 shipped `plugins/*` packages with a dynamic `AudioCppEngineRegistry` and bundled audio.cpp v0.9.8 model-spec snapshot: engine names, descriptions, voices, languages, capabilities and parameter controls now come from audio.cpp specs (with `ABOGEN_AUDIOCPP_SPECS_DIR` overrides and optional runtime-server spec refresh) while license, download and per-variant curation stays in the GGUF/engine catalog. User plugins remain supported under the settings `plugins/` folder or `ABOGEN_PLUGINS_DIR`.
- Fixed the audio.cpp runtime install failure that surfaced `name 'AudioCppVersionError' is not defined` and incorrectly suggested repairing the runtime. Runtime version errors now propagate with their real message.
- Expanded the local engine catalog to every installable audio.cpp text-to-speech and voice-design model family: 66 engine entries covering all 67 bundled TTS/voice-design families (including MOSS-VoiceGenerator), with all published GGUF packages discovered automatically from the bundled model specs. The update adds LongCat-AudioDiT2 NAR 3.5B DMDR, all Qwen3-TTS 0.6B variants, every PocketTTS language, every Gradium Phonon 40M language package, and other previously omitted packages. `abogen/resources/audiocpp_model_specs/` keeps only the 68 TTS/voice-design/aligner specs Abogen uses; ASR, music, separation, speech-to-speech and audio-tool specs such as `voice_isolator.json` and `vibevoice_asr.json` are no longer bundled. `abogen/domain/audiocpp_catalog.py` projects every GGUF package from the loaded specs and layers curated metadata from `abogen/resources/audiocpp_tts_catalog.json` (sizes, licenses, acceptance gates and product details); vetted license gates and the expanded audit are recorded in `docs/licensing-and-terms.md`.
- **Dynamic audio.cpp release installs and CUDA runtime pairing:** Abogen reads the latest GitHub release assets and classifies binaries, CUDA runtime archives, libraries and config examples instead of using a pinned asset table. Downloads are verified by size and SHA-256, SONAME symlinks are preserved, and installs persist metadata. Linux CUDA 12.8 automatically pairs and extracts `cudart-ubuntu-x64-cuda12.8.tar.gz` when system CUDA 12 libraries are missing and injects the loader path only into sidecar and probe subprocesses. Candidates rank CUDA, Vulkan and CPU with automatic fallback, prefer portable builds unless AVX-512 is available, select Windows CUDA 13.3 for Turing+ GPUs with a new driver and 12.4 otherwise, and run a `--list-devices --json` smoke test before publishing. Missing shared-library self-check failures still name the absent library and suggest repairing the runtime or switching backends.
- Fixed model license gating for open-source terms that need no acceptance dialog: sanoTTS (GPL-3.0) and Piper TTS (MIT) no longer show a "License required" gate, while the catalog keeps their attribution, copyleft and dataset notes in Models > About and `docs/licensing-and-terms.md`. The first-use acceptance dialog for dynamic catalog engines now uses the catalog's engine license summary and restrictions instead of falling back to variant quality notes.
- Added live download progress to the shared Qwen3 Forced Aligner panel in Models and Settings: clicking Download now shows the current activity label, percentage, spinner and progress bar until the download completes instead of only showing a toast notification.
- The first-run "No voice engine is installed yet" notice on the New Audiobook page now redirects to the Models page instead of opening a single Kokoro setup pop-up.
- Fixed runtime install and repair on NVIDIA systems that select the official server-only audio.cpp Colab CUDA archive: the installer no longer requires `audiocpp_cli` next to `audiocpp_server`, so archives without the optional CLI install successfully and the server is used for version checks.
- Added the declarative GGUF model registry covering the 14 original curated local TTS engines (Kokoro, Supertonic 3, Pocket TTS, KittenTTS, Chatterbox, Qwen3-TTS, VoxCPM 2, Audio8 TTS, Dot.TTS, IndexTTS 2.5, Breeze-TTS-2, OmniVoice, CosyVoice 3, MOSS-TTS-Nano) plus the shared Qwen3 Forced Aligner 0.6B, with quantization variants, capability flags, license metadata, acceptance keys and VRAM hints. Removed KittenTTS Micro 0.8 and Nano 0.8.
- Added the shared Qwen3 Forced Aligner pipeline for non-Kokoro engines: each TTS chunk is aligned, offsets accumulate across chunks, suspicious timestamps retry once with a temporary 16 kHz WAV, out-of-range timings are clamped, and missing or failed alignment falls back to chunk-level written text. The aligner is unloaded immediately after each alignment, including errors and cancellations, so it is never left resident with TTS or idle. Kokoro aligns locally from phoneme timestamps, and subtitles, Reader cues and a portable `.words.json` artifact carry word timings; a one-click aligner download/status panel is available in Models and Settings.
- Changed the Kokoro Voice Mixer and native request payloads to audio.cpp voice blend expressions (`voiceA(0.6)+voiceB(0.4)`), normalizing finite nonnegative weights and validating that the first voice matches the requested Kokoro language. Removed legacy `voice*weight` formula handling from the backend, PyQt and frontend. Added a language warning in the mixer and preserved native saved mixes.
- Removed custom voice cloning from Chatterbox Turbo (use Chatterbox Multilingual or Original for cloning) and kept reference transcript requirements for engines that need them. Preserved cloned and designed voices, presets, voice direction/instruct, emotion tags, streaming, batching, cancellation, previews, PyQt and WebUI workflows.
- Added audio.cpp backend selection and setup (Metal, CUDA 12.x/13.x with Turing 7.5+ and driver checks, explicit ROCm, Vulkan, CPU), custom server binary and GGUF folder settings, and eSpeak NG detection and explicit gating for the engines that require it (Kokoro, KittenTTS, Piper TTS, sanoTTS, Inflect v2, Kale TTS and ZipVoice); all other engines and the aligner work without eSpeak NG.
- Removed all legacy compatibility code, unused migration modules, obsolete routes and shims: deleted `runtime_manager`, offload/precision/optional-engine helpers, `model_runtime`, the Hugging Face observer, voice cache, pre-download dialog, settings migration modules and notices, legacy runtime report/cleanup API and UI, legacy model download/install endpoints, cloned voice and designed voice repair migrations, storage/settings/pronunciation migrators, removed frontend redirects and notice plumbing, and cleaned PyTorch/onnx/Hugging Face leftovers from Docker and Windows install scripts. Removed the legacy `ABOGEN_OUTPUT_ROOT` and `ABOGEN_DATA_DIR` aliases and unused queue-state variables.
- Refreshed architecture, runtime, project structure, getting started, security, licensing, engine report and README documentation for the audio.cpp and GGUF-only architecture. Removed obsolete tests and added coverage for the unified native runner, GGUF registry and downloads, shared aligner, native mixer expressions, model storage folders and engine setup.
- Removed the Settings > System & Performance > Licenses list. License terms stay available from each model in Models > About, and models that require acceptance still show the first-use acceptance dialog before installation and before voice selection, including mandatory Breeze-TTS-2 and IndexTTS 2.5 gates.
- Redesigned Settings appearance and backup sections and unified the theme background tokens: the category rail holds the surface container while setting sections render flat on the canvas, the Appearance Theme chooser is a compact inline icon control next to its title labeled System/Light/Dark, child settings render like every normal row without left indentation, and Backup & Import is a single-column flat list. Reader settings scroll again.
- The "Choose a Voice" pop-up expands the selected voice's model and scrolls to it on open, and the Voices page does the same on its first visit while remembering the user's expanded/collapsed models and scroll position across tab and page switches.
- The Models Filters popover sizes to its full content height, and model lists render alphabetically by visible name across local engines, spaCy languages, API providers, model options, loaded models and voice catalog groups while preserving voice language and gender ordering.
- Voice preview buttons and reader/player play controls use the monochrome primary theme while idle and switch to the accent theme only while playing or loading. Selected rows keep an active background with a clearer border.
- Removed the duplicate Voice Model selector from the New page and unified narrator settings, Settings and New page language handling through one provider-scoped language list and shared language normalization.
- Fixed saved designed voices changing voice on playback: saved seed and locked anchor reference clips apply consistently to previews, conversions and isolated engine calls.
- Unified neutral backgrounds behind one surface token and replaced bright input focus outlines with a subdued shared active border token.
- Hardened credentials and outbound requests: provider, LLM and integration secrets are bound to their configured origin and cleared when the base URL origin changes; API writes and backup imports reject environment-variable references while local config files still resolve full-value uppercase `{env:VAR}`/`$VAR` references; provider clients no longer follow redirects and Replicate poll URLs must stay on the configured origin and pass SSRF checks; saved-secret test requests require a matching configured origin.
- Hardened local runtime privacy and filesystem boundaries: auto-discovered CWD `.env` files ignore sensitive `ABOGEN_*` and loader/system keys while explicit `ABOGEN_ENV_FILE` loads normally; blank bind hosts normalize to loopback; log directories/files and voice, clone, design, sidecar, activity and upload files use owner-only permissions with token and book-snippet scrubbing; Listen-Only sessions are RAM-only with idle/count/text caps and authenticated keepalive cleanup on pagehide/unmount; ephemeral activity and preview/take caches have TTLs and are never persisted; sensitive responses use `no-store`; clear-cache only removes app-owned ephemeral caches; remote responses redact host paths and use root aliases; uploads stream with limits, failed/cancelled conversions clean partial artifacts, and model/provider path injection is blocked.
- Improved backend performance: revisioned caches for model store, selection, hardware probing, cached settings and model paths, library scans and progress lookups, job metadata, reader manifests and provider voices; throttled compact activity persistence and slim job list payloads; skipped unchanged sidecar writes; streamed EPUB3 export and combined M4B finalization; batched tempo conversion; Listen-Only and preview pipeline reuse; subtitle growth/log throttling; streamed draft uploads and draft chapter reuse.
- Improved frontend performance and UI/UX: separated player core state from the external playback clock, stopped stable pages from subscribing to high-frequency progress, coalesced SSE invalidations, removed duplicate reader manifest polling, fixed reader search and typography, restored scroll positions per route/tab via `sessionStorage`, unified API (blue) and local (green) tokens, opened voice setup notices in place, and added shared folder management, restore actions, pop-up footers and accessible primitives.
- Consolidated duplicated helpers into shared frontend/backend modules for errors, formatting, overlay Escape handling, preview error payloads, query invalidation, settings integration defaults, voice preview failure presentation, scroll memory, settings/env-reference parsing and model selection, and removed the stale `docker-compose.webui.yml` duplicate.
- Updated CI and build infrastructure: `.github/workflows/test_pip.yml` runs frontend tests, typecheck and build alongside the backend matrix and watches frontend/docs/tests changes; removed the unused generated `frontend/src/api/schema.d.ts` and `openapi-typescript` dev dependency; updated docs and tests for the current hardening and architecture.
- Fixed the GPU/memory panel showing impossible values and 0 MB rows: installed weight scanning dedupes symlinks/hardlinks and native `.audiocpp.gguf` aliases, loaded entries report `memory_bytes`, and used-by-Abogen is capped to live GPU usage with clamped progress bars.
- Fixed leaked native engine server processes that kept VRAM mapped after unloading and caused OOM errors in later voice designs. Native engines dispose their server process and process group on unload/eviction/cancel/shutdown, unloading clears cached preview pipelines, owned pipelines dispose their engines, orphaned servers from a dead Abogen process are cleaned up, and OOM errors from native runtimes are recognized and cleaned up.
- Added the `audio.cpp` runtime architecture details: verified release archive downloads by exact SHA-256 and byte size, warm engine residency with eviction, live hardware probes, model storage folders that preserve files when added or removed, and capability-aware variant selection before loading weights.
- Renamed the standalone server command `abogen-web` to `abogen-server` and removed the duplicate `abogen-cli web`/`serve` subcommands. The local launcher (`abogen`) no longer invents a sign-in token on startup; configure one with `--auth-token`, `ABOGEN_AUTH_TOKEN`, `ABOGEN_AUTH_TOKEN_FILE` or `--random-auth-token`.
- Fixed cancelling in the local server: remaining chapters no longer continue in the background and the next queued item cannot start.
- Fixed the local server crashing with a stack overflow on bursts of progress updates and hanging at "Embedding metadata into M4B output" without a console.
- M4B encoding uses ffmpeg's faster AAC coder and no longer leaves `.ffmpeg.log` files next to the output; repeat conversions append `_2`, `_3`, ... when the target exists; merged outputs default to the source filename instead of `output.wav`.
- Simplified Qwen3-TTS to three clearly named GGUF variants: Preset Voices (1.7B), Voice Cloning (1.7B) and Voice Design (1.7B), and removed the `qwen3-tts-0.6b-customvoice` variant.
- Removed the "Add weights" custom weights feature entirely: custom model store, `POST/DELETE /api/models/custom`, request schema, custom variant projection, capability routing through user records and `custom_models.json` are gone. Models come only from the curated GGUF catalogue.
- Corrected the IndexTTS 2.5 licence to the Bilibili Model Use License Agreement with a first-use acceptance dialog matching the engine manifest.
- Engines now load only on demand: browsing Voices or expanding a model group no longer preloads weights, and startup leaves the loaded-model list empty.
- Redesigned the sidebar GPU memory and loaded models panel, engine Manage popups and Set up popups with clearer hierarchy, model cards, status grouping and consistent actions.
- Removed the model-wide Voice Direction setting from engine settings popups for engines that already store direction per voice. Preset voices on those engines set individual direction from the voice row menu, stored in `voice_directions`.
- Removed the "Generate subtitles" per-voice mode confusion by keeping subtitle modes and word-timestamp alignment unified across engines.
- Updated the Voices and Models pages to render loading skeletons instead of flashing empty states while first requests are in flight.
- Confirmations and alerts use a shared in-app dialog with destructive styling, focus trap, Escape handling and a shared footer layout with actions on the right.
- Pop-up, dialog, drawer, dropdown and toast animations share one set of duration and easing tokens and respect reduced-motion preferences.
- Notifications use quiet neutral cards with a soft status glyph and hover-to-pause auto-dismiss.
- Added a proper landing, connection-lost and sign-in screen with automatic reconnect when the backend cannot be reached.
- Settings apply instantly through one shared store; text fields save explicitly, and values differing from defaults offer an icon-only restore action.
- Added cross-platform behavior and packaging improvements: browser launch URL handling, loopback auto-login toggle, token redaction in console logs, and a zero-Node runtime wheel and Docker image with the built frontend bundled.

# 1.3.0
- Special thanks to [@jeremiahsb](https://github.com/jeremiahsb) for his [massive contribution](https://github.com/denizsafak/abogen/pull/120) (>55k lines!) that brought the Web UI, EPUB 3 pipeline, and core architectural improvements to life.
- Added an EPUB 3 packaging pipeline that builds media-overlay EPUBs from generated audio and chunk metadata.
- Persisted chunk timing metadata in job artifacts and exercised the exporter with automated tests.
- Added Flask-based Web UI (`abogen-web`) for Docker and headless server deployments.
- Reorganized codebase to support both PyQt6 desktop GUI and Web UI from a shared core.
- Added Supertonic TTS engine support with GPU acceleration.
- Added entity analysis and pronunciation override system for proper nouns.
- Added speaker/role assignment for multi-voice "theatrical" audiobooks.
- Added Calibre OPDS and Audiobookshelf integration.

# 1.2.5
- Added new option: `Override item settings with current selection` in the queue manager. When enabled, all items in the queue will be processed using the current global settings selected in the main GUI, overriding their individual settings. When disabled, each item will retain its own specific settings.
- Fixed `Error "Could not load the Qt platform plugin "xcb"` error that occurred in some Linux distributions due to missing `libxcb-cursor0` library by conditionally loading the bundled library when the system version is unavailable, issue mentioned by @bmcgonag in #101.
- Fixed the `No module named pip` error that occurred for users who installed Abogen via the [**uv**](https://github.com/astral-sh/uv) installer.
- Fixed defaults for `replace_single_newlines` not being applied correctly in some cases.
- Fixed `Save chapters separately for queued epubs is ignored`, issue mentioned by @dymas-cz in #109.
- Fixed incorrect sentence segmentation when using spaCy, where text would erroneously split after opening parentheses.
- Improvements in code and documentation.

# 1.2.4
- **Subtitle generation is now available for all languages!** Abogen now supports subtitle generation for non-English languages using audio duration-based timing. Available modes include `Line`, `Sentence`, and `Sentence + Comma`. (Note: Word-level subtitle modes remain English-only due to Kokoro's timestamp token limitations.)
- New option: **"Use spaCy for sentence segmentation"** You can now use [spaCy](https://spacy.io/) to automatically detect sentence boundaries and produce cleaner, more readable subtitles. Quick summary:
    - **What it does:** Splits text into natural sentences so subtitle entries read better and align more naturally with speech.
    - **Why this helps:** The previous punctuation-based splitting could break sentences incorrectly at common abbreviations (e.g. "Mr.", "Dr.", "Prof.") or initials, producing wrong subtitle breaks. spaCy avoids those false splits by using linguistic rules to detect real sentence boundaries.
    - **For Non-English:** spaCy runs **before** audio generation to create better sentence chunks for TTS.
    - **For English:** spaCy runs **during** subtitle generation to find accurate sentence breaks after TTS.
    - **Note:** spaCy segmentation is only applied when subtitle mode is `Sentence` or `Sentence + Comma`. When turned off, it falls back to simple punctuation-based splitting.
- New option: **Pre-download models and voices for offline use** You can now pre-download all required Kokoro models, voices, and spaCy language models using this option in the settings menu. Allowing you to use Abogen completely offline without any internet connection.
- Added support for `.` separator in timestamps (e.g. `HH:MM:SS.ms`) for timestamp-based text files.
- Optimized regex compilation and eliminated busy-wait loops.
- Possibly fixed `Silent truncation of long paragraphs` issue mentioned in [#91](https://github.com/denizsafak/abogen/issues/91) by [@xklzlxr](https://github.com/xklzlxr)
- Fixed unused regex patterns and variable naming conventions.
- Improvements in code and documentation.

# 1.2.3
- Same as 1.2.2, re-released to fix an issue with subtitle timing when using timestamp-based text files.

# 1.2.2
- **You can now voice your subtitle files!** Simply add `.srt`, `.ass` or `.vtt` files to generate timed audio. Alternatively, add a text file with timestamps in `HH:MM:SS` or `HH:MM:SS,ms` format to generate audio that matches the timestamps. See [here](https://github.com/denizsafak/abogen?tab=readme-ov-file#about-timestamp-based-text-files) for detailed instructions.
    - New option: **"Use silent gaps between subtitles"**: Prevents unnecessary audio speed-up by letting speech continue into the silent gaps between subtitles.
    - New option: **"Subtitle speed adjustment method"**: Choose how to speed up audio when needed:
        - **TTS Regeneration (better quality):** Re-generates the audio at a faster speed for more natural sound.
        - **FFmpeg Time-stretch (better speed):** Quickly speeds up the generated audio.
- Added support for embedding cover images in M4B files. Abogen now automatically extracts cover images from EPUB and PDF files. You can also manually specify a cover image using the `<<METADATA_COVER_PATH:path>>` tag in your text file. (To prevent MPV from showing the cover image, you can add `audio-display=no` to your MPV config file.)
- Fixed `[WinError 1114] A dynamic link library (DLL) initialization routine failed` error on Windows, pre-loading PyTorch DLLs before initializing PyQt6 to avoid DLL initialization errors, mentioned in #98 by @ephr0n.
- Potential fix for `CUDA GPU is not available` issue, by ensuring PyTorch is installed correctly with CUDA support on Windows using the installer script.
- Improvements in code and documentation.

# 1.2.1
- Upgraded Abogen's interface from PyQt5 to PyQt6 for better compatibility and long-term support.
- Added tooltip indicators in queue manager to display book handler options (`Save chapters separately` and `Merge chapters at the end`) for queued items.
- Added `Open processed file` and `Open input file` options for items in the queue manager, instead of just `Open file` option.
- Added loading gif animation to book handler window.
- Fixed light theme slider colors in voice mixer for better visibility (for non-Windows users).
- Fixed subtitle word-count splitting logic for more accurate segmentation.
- Improvements in code and documentation.

# 1.2.0
- Added `Line` option to subtitle generation modes, allowing subtitles to be generated based on line breaks in the text, by @mleg in #94.
- Added a loading indicator to the book handler window for better user experience during book preprocessing.
- Fixed `cannot access local variable 'is_narrow'` error when subtitle format `SRT` was selected, mentioned by @Kinasa0096 in #88.
- Fixed folder and filename sanitization to properly handle OS-specific illegal characters (Windows, Linux, macOS), ensuring compatibility across all platforms when creating chapter folders and files.
- Fixed `/` and `\` path display by normalizing paths.
- Fixed book reprocessing issue where books were being processed every time the chapters window was opened, improving performance when reopening the same book.
- Fixed taskbar icon not appearing correctly in Windows.
- Fixed "Go to folder" button not opening the chapter output directory when only separate chapters were generated.
- Improvements in code and documentation.

# 1.1.9
- Fixed the issue where spaces were deleted before punctuation marks while generating subtitles.
- Fixed markdown TOC generation breaks when "Replace single newlines" is enabled.
- Improvements in code and documentation.

# 1.1.8
- Added `.md` (Markdown) file extension support by @brianxiadong in PR #75
- Added new option `Configure silence between chapters` that lets you configure the silence between chapters, mentioned by @lfperez1982 in #79
- Better indicators and options while displaying and managing the input and processing files.
- Improved the markdown logic to better handle various markdown structures and cases.
- Fixed subtitle splitting before commas by combining punctuation with preceding words.
- Fixed save options not working correctly in queue mode, mentioned by @jborza in #78
- Fixed `No Qt platform plugin could be initialized` error, mentioned by @sunrainxyz in #59
- Fixed ordered list numbers not being included in EPUB content conversion. The numbers are now properly included in the converted content, mentioned by @jefro108 in #47
- Potentially fixed subtitle generation stucks at 9:59:59, mentioned by @bolaykim in #73
- Improvements in code and documentation.

# 1.1.7
- Added MPS GPU acceleration support for Silicon Mac, mentioned in https://github.com/denizsafak/abogen/issues/32#issuecomment-3155902040 by @jefro108. **Please read the [Mac](https://github.com/denizsafak/abogen?tab=readme-ov-file#mac) section in the documentation again, as it requires additional configuration.**
- Added word-by-word karaoke highlighting feature by @robmckinnon in PR #65
- Fixed sleep inhibition error occurring on some Linux systems that do not use systemd, mentioned in #67 by @hendrack
- Improvements in code and documentation.

# 1.1.6
- Improved EPUB chapter detection: Now reliably detects chapters from NAV HTML (TOC) files, even in non-standard EPUBs, fixes the issue mentioned by @jefro108 in #33
- Fixed SRT subtitle numbering issue, mentioned by @page-muncher in #41
- Fixed missing chapter contents issue in some EPUB files.
- Windows installer script now prompts the user to install the CUDA version of PyTorch even if no NVIDIA GPU is detected.
- Abogen now includes Mandarin Chinese (misaki[zh]) by default; manual installation is no longer required.

# 1.1.5
- Changed the temporary directory path to user's cache directory, which is more appropriate for storing cache files and avoids issues with unintended cleanup.
- Fixed the isssue where extra metadata information was not being saved to M4B files when they have no chapters, ensuring that all metadata is correctly written to the output file.
- Fixed sleep prevention process not ending if program exited using Ctrl+C or kill.
- Improved automatic filename suffixing to better prevent overwriting files with the same name, even if they have different extensions.
- Improvements in code and documentation.

# 1.1.4
- Fixed extra metadata information not being saved to M4B files, ensuring that all metadata is correctly written to the output file.
- Reformatted the code using Black for better readability and consistency.

# 1.1.3
- `M4B (with chapters)` generation is faster now, as it directly generates `m4b` files instead of converting from `wav`, which significantly reduces processing time, fixes the issue mentioned by @Milor123 in #39 
- Better sleep state handling for Linux.
- The app window now tries to fit the screen if its height would exceed the available display area.
- Fixed issue where the app would not restart properly on Windows.
- Fixed last sentence/subtitle entry timing in generated subtitles, the end time of the final subtitle entry now correctly matches the end of the audio chunk, preventing zero or invalid timings at the end.

# v1.1.2
- Now you can play the audio files while they are processing.
- Audio and subtitle files are now written directly to disk during generation, which significantly reduces memory usage.
- Added a better logic for detecting chapters from the epub, mentioned by @jefro108 in #33
- Added a new option: `Reset to default settings`, allowing users to reset all settings to their default values.
- Added a new option: `Disable Kokoro's internet access`. This lets you prevent Kokoro from downloading models or voices from HuggingFace Hub, which can help avoid long waiting times if your computer is offline.
- HuggingFace Hub telemetry is now disabled by default for improved privacy. (HuggingFace Hub is used by Kokoro to download its models)
- cPotential fix for #37 and #38, where the program was becoming slow while processing large files.
- Fixed `Open folder` and `Open file` buttons in the queue manager GUI.
- Improvements in code structure.

# v1.1.1
- Fixed adding wrong file in queue for EPUB and PDF files, ensuring the correct file is added to the queue.
- Reformatted the code using Black.

# v1.1.0
- Added queue system for processing multiple items, allowing users to add multiple files and process them in a queue, mentioned by @jborza in #30 (Special thanks to @jborza for implementing this feature in PR #35)
- Added a feature that allows selecting multiple items in book handler (in right click menu) by @jborza in #31, that fixes #28
- Added dark theme support, allowing users to switch between light and dark themes in the settings.
- Added auto-accept system to the chapter options dialog in conversion process, allowing the dialog to auto-accept after a certain time if no action is taken.
- Added new option: `Configure max lines in log window` that allows configuring the maximum number of lines to display in the log window.
- Improvements in documentation and code.

# v1.0.9
- Added chunking/segmenting system that fixes memory outage issues when processing large audio files.
- Added new option: `Subtitle format`, allowing users to choose between `srt` , `ass (wide)`, `ass (narrow)`, and `ass (centered wide)` and `ass (centered narrow)`
- Improved chapter filename generation with smart word-boundary truncation at 80 characters, preventing mid-word cuts in filenames.
- `Composer` and `Genre` metadata fields for M4B files are now editable from the text editor.
- Improvements in documentation and code.

# v1.0.8
- Added support for AMD GPUs in Linux (Special thanks to @hg000125 for his contribution in #23)
- Added voice preview caching system that stores generated previews in the cache folder, mentioned by @jborza in #22
- Added extra metadata support for chaptered M4B files, ensuring better compatibility with audiobook players.
- Added new option: `Separate chapters audio format`, allowing to choose between `wav`, `mp4`, `flac` and `opus` formats for chaptered audio files.
- Added a download tracker that displays informative messages while downloading Kokoro models or voices from HuggingFace.
- Skipping PyTorch CUDA installation if GPU is not NVIDIA in WINDOWS_INSTALL.bat script, preventing unnecessary installation of PyTorch.
- Removed `abogen_` prefix that was adding to converted books in temp directory.
- Fixed voice preview player keeps playing silently at the background after preview ends.
- Fixed not writing separate chapters audio when output is OPUS.
- Improved input box background color handling, fixed display issues in Linux.
- Updated profile and voice mixer icons, better visibility and aesthetics in voice mixer.
- Better sleep state handling for Linux.
- Improvements in documentation and code.

# v1.0.7
- Improve chaptered audio generation by outputting directly as `m4b` instead of converting from `wav`.
- Ignore chapter markers and single newlines when calculating text length, improving the accuracy of the text length calculation.
- Prevent cancellation if process is at 99%, ensuring the process is not interrupted at the last moment.
- Improved process handling for subpprocess calls, ensuring better management of subprocesses.
- Improved PDF handling, ignoring empty pages/chapters and better chapter handling.
- Added `Save in a project folder with metadata` option in the book handler, allowing users to save the converted items in a project folder with available metadata files. Useful if you want to work with the converted files in the future, issue mentioned by @Darthagnon in #15
- Added `Go to folder` button in input box, allowing users to open the folder containing the converted file.
- Added `.opus` as output format for generated audio files, which is a more efficient format for audio files.
- Added `Create desktop shortcut and install` option to Linux version, allowing users to create a shortcut and install 
- Added "Playing..." indicator for "Preview" button in the voice mixer.

# v1.0.6
- Added `Insert chapter marker` button in text editor to insert chapter markers at the current cursor position.
- Added `Preview` button in voice mixer to preview the voice mix with the selected settings.
- Fixed `f-string: unmatched '['` error in Voice preview, mentioned in #14
- Fixed the issue with the content before first chapter not being included in the output.
- Fixed m4b chapter generation opens CMD window in Windows.

# v1.0.5
- Added new output format: `m4b`, enabling chapter metadata in audiobooks. Special thanks to @jborza for implementing this feature in PR #10.
- Better approach for determining the correct configuration folder for Linux and MacOS, using platformdirs. (Fixes Docker issue #12)
- Improvements in documentation and code.

# v1.0.4
- Merge pull request [#7](https://github.com/denizsafak/abogen/pull/7) by @jborza that improves voice preview and documentation.
- Fixed the issue when a voice is selected, the voice mixer tries to pre-select that voice and ignores existing profiles.
- Fixed the error while renaming the default "New profile" in the voice mixer.
- Fixed subtitle_combo enabling/disabling when a voice in the voice mixer is selected.
- Prevented using special characters in the profile name to avoid conflicts.
- Improved invalid profile handling in the voice mixer.

# v1.0.3
- Added voice mixing, allowing multiple voices to be combined into a single "Mixed Voice", a feature mentioned by @PulsarFTW in #1. Special thanks to @jborza for making this possible through his contributions in #5.
- Added profile system to voice mixer, allowing users to create and manage multiple voice profiles.
- Improvements in the voice mixer, mostly for organizing controls and enhancing user experience.
- Added icons for flags and genders in the GUI, making it easier to identify different options.
- Improved the content and chapter extraction process for EPUB files, ensuring better handling of various structures.
- Switched to platformdirs for determining the correct desktop path, instead of using old methods.
- Fixed preview voices was not using GPU acceleration, which was causing performance issues.
- Improvements in code and documentation.

# v1.0.2
- Enhanced EPUB handling by treating all items in chapter list (including anchors) as chapters, improving navigation and organization for poorly structured books, mentioned by @Darthagnon in #4
- Fixed the issue with some chapters in EPUB files had missing content.
- Fixed the issue with some EPUB files only having one chapter caused the program to ignore the entire book.
- Fixed "utf-8' codec can't decode byte" error, mentioned by @nigelp in #3
- Added "Replace single newlines with spaces" option in the menu. This can be useful for texts that have imaginary line breaks.
- Improvements in code and documentation.

# v1.0.1
- Added abogen-cli command for better troubleshooting and error handling.
- Switched from setuptools to hatchling for packaging.
- Added classifiers to the package metadata.
- Fixed "No module named 'docopt'" and "setuptools.build_meta" import errors while using .bat installer in Windows, mentioned by @nigelp in #2
- Improvements in code and documentation.
