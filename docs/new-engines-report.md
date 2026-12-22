# New Engines, Model Evaluation, and Runtime Architecture Report

Date: 2026-12-22  
Branch: `single-core`  
Scope: current local engine catalogue, shared native runtime, model download architecture and licensing gates. This document is not legal advice; see [docs/licensing-and-terms.md](licensing-and-terms.md) for the audited terms.

## 1. Integrated Local Engines and API Providers

All 68 local engine entries (covering all 69 bundled audio.cpp TTS/voice-design model families, including MOSS-VoiceGenerator, Chotu-TTS v0.3 and Irodori-TTS v5) run through one shared `0xShug0/audio.cpp` native runner (minimum v0.9.9) with GGUF weights downloaded directly from Hugging Face into one configurable models folder. The shared Qwen3 Forced Aligner 0.6B provides word-level timestamps for every engine. The original 14 curated engines below keep their tuned variants; the remaining 54 audio.cpp engines come from the dynamically discovered models in the 70 bundled TTS/voice-design/aligner specs and the curated metadata overrides in `abogen/resources/audiocpp_tts_catalog.json`, with their license gates recorded in [docs/licensing-and-terms.md](licensing-and-terms.md). Non-TTS audio.cpp specs such as ASR, music, separation and voice isolation are not bundled.

| Engine / Capability | Kind | License / Terms | Abogen Status |
|---|---|---|---|
| Kokoro 82M | Local native | Apache-2.0 | Built-in GGUF engine; eSpeak NG is provisioned automatically; supports the native voice mixer. Japanese voices use the multilingual variant with bundled UniDic and eSpeak data when installed, or the client-side supplied-phoneme fallback. |
| Supertonic 3 | Local native | BigScience OpenRAIL-M / MIT SDK | Built-in GGUF engine with first-use license acceptance. |
| Pocket TTS | Local native | MIT / CC-BY-4.0 + Kyutai AUP | Built-in GGUF engine with license acceptance and cloning. |
| KittenTTS | Local native | Apache-2.0 | Built-in GGUF engine; requires espeak-ng. Micro and Nano sizes are not offered. |
| Chatterbox | Local native | MIT (PerTh watermark) | Built-in GGUF engine. Turbo does not support custom cloning; Multilingual and Original do. |
| Qwen3-TTS | Local native | Apache-2.0 | Built-in GGUF engine with preset voices, voice cloning and voice design variants. |
| VoxCPM 2 | Local native | Apache-2.0 | Built-in GGUF engine for voice design and cloning. |
| Audio8 TTS | Local native | Apache-2.0 | Built-in GGUF engine at 44.1 kHz. |
| Dot.TTS | Local native | Apache-2.0 | Built-in GGUF engine at 48 kHz. |
| IndexTTS 2.5 | Local native | Bilibili Model Use License Agreement | Built-in GGUF engine with mandatory first-use acceptance. |
| Breeze-TTS-2 | Local native | BreezeBlue Research and Non-Commercial License v1.1 | Built-in GGUF engine with mandatory non-commercial acceptance. |
| OmniVoice | Local native | Apache-2.0 code / CC-BY-NC-4.0 weights | Built-in GGUF engine with non-commercial acceptance. |
| CosyVoice 3 | Local native | Apache-2.0 | Built-in GGUF engine for cloning. |
| MOSS-TTS-Nano | Local native | Apache-2.0 | Built-in GGUF engine for cloning. |
| Qwen3 Forced Aligner 0.6B | Shared aligner | Apache-2.0 | Optional shared model used per TTS chunk for word-level subtitles, Reader cues and `.words.json` artifacts. |
| OpenAI-compatible, ElevenLabs, Azure Speech, Google AI Studio, Cartesia, Deepgram, LocalAI, Replicate, BreezeBlue | Cloud / self-hosted API | Provider terms vary | Built-in API provider presets and adapter system. |

Model weights are never bundled. Downloads start only on explicit user action, are recorded under the configured model folder, and are verified before use.

## 2. Shared Native Runner

The runtime layer lives in `abogen/application/engines/` and `abogen/domain/`:

- `audiocpp_manager.py` discovers, verifies and provisions the shared `audiocpp_server` binary, selects a Metal/CUDA/ROCm/Vulkan/CPU backend, probes supported model families and reports compatibility. Engines whose phonemizer uses eSpeak NG (currently Kokoro, KittenTTS, Piper TTS, sanoTTS, Inflect v2, Kale TTS, Chotu-TTS v0.3 and ZipVoice) require espeak-ng; all others run without it.
- `native_runtime.py` verifies the pinned audio.cpp release archives (minimum v0.9.9) by byte size and SHA-256, extracts them atomically and builds platform asset names.
- `audiocpp_server.py` supervises the persistent shared server process and exposes synthesis, model loading and shutdown.
- `gguf_downloader.py` performs resumable direct Hugging Face GGUF downloads with progress, cancellation and checksum verification.
- `model_store.py` stores install records, verifies installed files, supports multiple model storage folders, moves models between folders safely and removes installed weights.
- `forced_alignment.py` aligns each TTS chunk with the shared Qwen3 Forced Aligner, accumulates offsets across chunks, retries suspicious timestamps once with a temporary 16 kHz WAV, clamps out-of-range timings and falls back to chunk-level timing when the aligner is absent.
- `residency.py`, `memory_budget.py` and `selection.py` handle warm engine residency, size estimates, eviction and capability-aware variant selection.
- `service.py` is the engine catalogue and operations facade used by the HTTP server, CLI and optional PyQt GUI.

The declarative GGUF catalogue in `abogen/domain/gguf_registry.py` defines quantization variants, repository files, sizes, checksums, engine families, capabilities, espeak requirements, license metadata, acceptance keys and hardware hints. The engine manifest layer in `abogen/domain/engine_manifest.py` projects that data into the engine and variant models used by the UI and selection code.

## 3. Model Storage and Lifecycle

- **Zero silent downloads:** The UI shows size, license, capabilities and platform compatibility before a user installs a runner or downloads weights.
- **License acceptance gates:** Engines with non-commercial, AUP or other acceptance terms require a versioned acceptance key in `accepted_engine_licenses` before selection or download. Breeze-TTS-2 and IndexTTS 2.5 keep mandatory first-use acceptance dialogs; Supertonic, Pocket TTS, OmniVoice and other gated engines use the same mechanism.
- **Verified installs:** `ModelStore` records the folder, variant, installed path, file sizes and hashes. State checks distinguish not installed, installed, broken and unavailable storage folders.
- **Resumable downloads and cancel:** `gguf_downloader.py` resumes partial transfers with HTTP Range requests, emits progress events and honors cancellation.
- **Configurable storage:** `model_folders` and `active_model_folder` select where new models go. Adding or removing a folder never deletes files. Remote sessions keep the filesystem jail on storage paths.
- **Kokoro multilingual variant:** the catalog registers the published `kokoro-82m-multilingual-q8_0.gguf` package with embedded G2P tables, UniDic and eSpeak data. Language-aware variant selection prefers it for Japanese voices when installed; compact Q8_0/BF16 packages use the automatic client-side Japanese supplied-phoneme fallback when no native UniDic package or libmecab is available.
- **No legacy runtime paths:** Per-engine Python virtual environments, worker protocols, PyTorch/CUDA extras, Hugging Face snapshot caches, legacy runtime reports and legacy cleanup actions have been removed. `ModelManager` now manages only spaCy language models and status reporting.

## 4. Voice Features

- **Native voice mixer:** Kokoro mixes use audio.cpp blend expressions `voiceA(weight)+voiceB(weight)` with normalized finite nonnegative weights and first-voice Kokoro language validation.
- **Cloning:** Reference audio is normalized to 24 kHz mono PCM-16 WAV, bounded from 3 to 30 seconds, analyzed for noise and level, stored privately with consent confirmation, and bound to cloning-capable variants. Engines that require a reference transcript enforce it; Chatterbox Turbo is not offered for custom cloning.
- **Voice design:** Designed voices store seed and optional locked anchor metadata. Variant selection resolves the design or cloning capability that matches the voice and installed weights.
- **Presets and direction:** Voice presets, per-voice directions and emotion/instruct parameters remain available through the shared settings and voice catalog.

## 5. Verification

- `tests/test_audio_cpp_unified.py` covers the GGUF registry, runtime manager, native binary install, backend selection and espeak gating.
- `tests/test_audiocpp_engine.py` covers the shared engine/session and request payloads.
- `tests/test_native_audiocpp_runtime.py` covers runtime asset verification and installation.
- `tests/test_engine_setup_system.py` and `tests/test_model_storage_folders.py` cover the engine service, setup steps, model store and storage folders.
- `tests/test_model_residency.py`, `tests/test_settings_backup_and_mixer.py`, `tests/test_voice_consistency.py` and `tests/test_voice_studio.py` cover residency, native voice mixing, alignment-backed voice workflows and voice studios.
- Frontend suites cover Models setup flows, voice studios, settings and design tokens.
