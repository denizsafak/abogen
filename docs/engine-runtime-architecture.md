# Engine Runtime Architecture

Abogen runs every local TTS engine and the shared forced aligner through one pinned native `0xShug0/audio.cpp` runtime (`AUDIOCPP_RELEASE_TAG`, currently `v0.9.9`). There are no per-engine Python virtual environments, worker processes, PyTorch installers or Hugging Face snapshot caches.

## Components

| Path | Responsibility |
|---|---|
| `abogen/domain/gguf_registry.py` | Declarative GGUF catalogue: engine id, family, repository, file path, quantizations, sizes, checksums, capabilities, license metadata, acceptance keys, eSpeak requirements and hardware hints. |
| `abogen/domain/engine_manifest.py` | Engine and variant manifests used by the catalogue, selection and HTTP schemas. |
| `abogen/application/cache_temp_service.py` | Centralized cache and temporary file manager: deterministic staging leases, startup/post-op/shutdown sweeps, private LRU-capped ref-audio cache, rotated sidecar logs, `POST /api/system/clear-cache`, and terminal logging under `abogen.cache`. |
| `abogen/application/engines/errors.py` | Unified cancellation hierarchy (`EngineOperationCancelled`, `DownloadCancelled`, `RuntimeInstallCancelled`, `AudioCppInstallCancelled`) and install errors. |
| `abogen/application/engines/hardware.py` | Shared CPU, RAM, GPU (single `nvidia-smi` call), Vulkan, ROCm and AVX-512 probing with 60s static and 5s GPU memory caches. |
| `abogen/application/engines/native_runtime.py` | Dynamic GitHub Releases asset discovery and classification, HTTPS-only redirect validation, byte size and SHA-256 verification, hardened extraction, atomic publish, and stat/mtime-cached binary and version probes. |
| `abogen/application/engines/audiocpp_manager.py` | Owns binary discovery, native runtime install/repair/remove with ranked fallback, backend selection, hardware compatibility, phonemizer environment injection, license-aware model resolution and status reporting. |
| `abogen/application/engines/audiocpp_server.py` | Persistent supervised `audiocpp_server` client shared across engines, including load, synthesis, cancellation, crash recovery and disposal. |
| `abogen/application/engines/gguf_downloader.py` | Resumable direct Hugging Face GGUF downloads with progress, cancellation and checksum verification. |
| `abogen/application/engines/model_store.py` | Install records, file verification, folder moves, active storage folder resolution and removal. |
| `abogen/application/engines/forced_alignment.py` | Kokoro local G2P phoneme-to-word alignment, per-chunk Qwen3 Forced Aligner invocation, aligner unload lifecycle, cumulative timing offsets, suspicious-timestamp retry and chunk fallback. |
| `abogen/application/engines/residency.py` | Warm model residency, memory accounting, eviction and unload behavior. |
| `abogen/application/engines/memory_budget.py` | Installed size and working-set memory estimates. |
| `abogen/application/engines/selection.py` | Capability-aware variant resolution before any weights or runtime are touched. |
| `abogen/application/engines/service.py` | Catalogue, setup steps, install/cancel operations, storage management and activity integration. |
| `abogen/tts_plugin/audiocpp_engine.py` | Shared `Engine` and `EngineSession` implementation for request payloads, streaming, segments and tokens. |

## Native Runner

The manager loads the pinned audio.cpp release tag from the GitHub Releases API (`/releases/tags/{AUDIOCPP_RELEASE_TAG}`), ignores any cached `release-catalog.json` whose tag does not match the pin, classifies assets by exact archive family (`-bin-`, `-cudart-`, `-lib-` and `-server-config-examples`), verifies each download by byte size and published SHA-256, extracts it under the configured runtimes folder and exposes the shared server binary plus optional CLI. Install metadata records the release tag, pinned version, backend, selected asset, paired CUDA runtime and hardware signature.

Each Abogen release pins the exact `audio.cpp` version it was built and tested against:

- **Automatic startup update:** When Abogen starts with an existing managed `audio.cpp` install whose version or `release_tag` does not match `AUDIOCPP_RELEASE_TAG`, Strict Offline Mode is off, and no custom binary path is set, Abogen automatically starts a background `runtime_update` activity tracked in `ActivityRegistry` and waits/joins cleanly if synthesis or a model install starts first. Brand-new installs with no runtime on disk never download anything automatically on startup.
- **Cross-version `cudart` reuse and atomic swaps:** Upgrades reuse matching CUDA runtime libraries across sibling `audio-cpp/<version>/<platform>/cuda/cudart` folders so CUDA updates skip re-downloading ~500 MB libraries, stage and `--list-devices` self-check the new binary before swapping, keep the live runtime untouched on failure (`repair()` is atomic), and prune superseded `audio-cpp/<old-version>/` directories only after self-check and version validation pass.
- **Custom binary paths:** Setting `audiocpp_binary_path` or `ABOGEN_AUDIOCPP_BINARY` disables automatic overwrites. When a custom binary does not match `AUDIOCPP_RELEASE_TAG`, Models displays a custom-binary notice with a one-click **Switch to managed audio.cpp** action (when not forced by env var) and a Settings link.

Backend candidates are ranked CUDA, Vulkan, then CPU (Metal on Apple Silicon, explicit ROCm only when a loadable runtime is detected, and never ROCm test assets automatically). CUDA 13.x builds require a Turing (7.5) or newer GPU and a 580+ driver; CUDA 12.x keeps older GPU support and uses driver thresholds for its minor version. On Linux the CUDA 12.8 archive is paired automatically with the matching `cudart-ubuntu-x64-cuda12.8.tar.gz` when the required CUDA 12 libraries (`libcublas.so.12`, `libcublasLt.so.12`, `libcudart.so.12`, `libcufft.so.11`) are absent from the system loader path; Windows selects CUDA 13.3 on Turing+ systems with a new driver and CUDA 12.4 otherwise. CUDA libraries are injected into the sidecar and probe subprocess environment only, without changing the parent process. CPU and Vulkan builds prefer the standard build on AVX-512 CPUs and the `-portable` build otherwise. Each candidate runs a `--list-devices --json` smoke test before publishing; a failed candidate falls back to the next ranked backend. Hardware reports include CPU count, RAM, free disk space, AVX-512 support and accelerator details. Engine compatibility checks rerun when hardware or settings change and are cached briefly.

`audiocpp_server` runs as a supervised sidecar. Unload, eviction, cancellation, crash handling and shutdown dispose the server process and process group so GPU memory is released. Preview pipelines are cleared when unloading engines.

## GGUF Models and Storage

The GGUF registry in `abogen/domain/gguf_registry.py` defines every downloadable model and quantization. The shared model store writes verified install records under the active model folder and supports multiple registered folders without deleting files when folders are added or removed.

Downloads are direct Hugging Face GGUF transfers into the configured GGUF models folder. Partial downloads use `.part` files and HTTP Range resume, stream progress through the event bus, honor cancel events, and verify expected size and checksum before moving into place. The Models page exposes per-variant download, verify, remove and move actions and refuses downloads when license acceptance is required and not recorded.

`ABOGEN_AUDIOCPP_MODELS_DIR` overrides the GGUF models folder, `ABOGEN_RUNTIMES_DIR` overrides the native runtime folder, and `ABOGEN_AUDIOCPP_BINARY` selects an explicit runner executable. Without an override, `resolve_gguf_models_dir()` uses the active storage folder and `resolve_runtimes_dir()` uses the configured storage folder or the app cache. Model and runtime data never defaults into the settings directory.

## Engines and Capabilities

Every local engine is represented by an engine manifest and one or more GGUF variants. A variant declares its supported capabilities:

- `preset_voices`: built-in speakers or voices.
- `voice_cloning`: reference audio cloning.
- `voice_design`: generated voice descriptions or anchors.
- `voice_blend`: Kokoro native voice mixer.

`resolve_variant_for_capability()` selects an installed variant that supports the requested capability. If no installed variant can perform the operation, it raises a capability error listing the variants to install instead of loading incompatible weights and failing later. Variant selection is cached with revision tracking and invalidated when installs, preferences or settings change.

Media requests also pass their language into `resolve_variant_for_voice()`. Variants whose `languages` metadata omits that language are skipped, so when the `kokoro-82m-multilingual-q8_0` variant (bundled G2P, UniDic and eSpeak resources) is installed, Kokoro Japanese voices (including a blend whose first voice is Japanese) route to it, while English and other languages keep using the compact Q8_0/BF16 packages. When only a compact package is installed, Kokoro Japanese uses the automatic client-side supplied-phoneme fallback from the JSON `phonemes` option. The shared `PhonemizerEnvironmentResolver` provisions eSpeak NG (manual > static audio.cpp > system > `espeakng-loader`) and Japanese MeCab/UniDic (validated `libmecab` via `AUDIOCPP_MECAB_LIBRARY` plus embedded UniDic, or `fugashi` + `unidic-lite` client G2P).

Only engines whose phonemizer uses eSpeak NG require `espeak-ng` (currently Kokoro, KittenTTS, Piper TTS, sanoTTS, Inflect v2, Kale TTS, Chotu-TTS v0.3 and ZipVoice). The manager reports eSpeak availability and setup instructions for those engines. All other engines and the shared aligner run without eSpeak.

## Forced Alignment and Word Timestamps

Word timing has three tiers. For Kokoro, requests force `return_timestamps=true` and receive frame-accurate phoneme-group spans from audio.cpp. Batched local G2P hints (eSpeak NG via `espeakng-loader` or the system library, and Japanese fugashi/UniDic) are normalized to IPA and matched monotonically against the observed groups with `SequenceMatcher`, then converted back to the written words with interpolation and proportional fallback. Kokoro never loads the Qwen3 aligner and phoneme labels never leak into display text. Other engines use the shared Qwen3 Forced Aligner 0.6B model downloaded through the same model store as TTS weights; each chunk is aligned with its text and audio, suspicious timestamps trigger one retry with a temporary 16 kHz mono WAV, and timings are clamped to the chunk bounds. The aligner is unloaded immediately after every alignment, including after errors and cancellations, so it is never resident together with TTS or left idle in VRAM.

When the aligner is not installed or alignment fails, the pipeline falls back gracefully to chunk-level or proportional written-word timing, which still supports sentence and line subtitles; the Reader validates timed words against the active cue text and smooth-paces individual written words when timings are unavailable or mismatched. When alignment succeeds, subtitles, Reader cues and the portable `.words.json` artifact carry word-level timings.

## Residency, Memory and Unloading

Engine loading is demand-driven and strictly **single-model globally**: at most one voice or aligner model is ever loaded or loading across GPU, MPS and CPU combined (even if an older setting contains `max_loaded_models > 1`). Switching between TTS engines, variants, voices, previews, voice designs, Listen-Only Reader, or the shared forced aligner always releases and unloads the previous model before loading the next one.

Background Listen-Only Reader synthesis acquires and releases the residency lease one sentence at a time (cursor sentence first) and registers a preemption hook with `ModelResidencyManager`. When a voice preview or conversion job needs a different model, the Reader pauses cleanly, cancels any active lookahead request, emits `ephemeral.session_state`, and yields the GPU immediately. Memory changes publish `memory.changed` over SSE so the sidebar and Models memory panel stay in sync, and `POST /api/models/unload` pauses active Listen-Only sessions so lookahead never reloads a model the user just unloaded. Browsing models or voices does not warm engines. Memory budget estimates combine installed weight file sizes with working-set headroom and live device probes. GPU memory responses report observed VRAM, loaded entries and usage attributable to Abogen.

The voice mixer uses native audio.cpp blend expressions. Expressions take the form `voiceA(0.6)+voiceB(0.4)` with finite nonnegative weights normalized by the mixer. The first voice must match the requested Kokoro language.

## Relationship to Legacy Code

The previous per-engine runtime manager, worker protocol, precision/offload helpers, Hugging Face cache integration, legacy runtime reporting and cleanup actions, and Python runtime installers were removed. Any new engine must fit the declarative GGUF registry and shared runtime contract or be added as an API provider.
