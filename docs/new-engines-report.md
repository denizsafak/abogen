# Abogen New Engines, Model Evaluation, and Extensible Architecture Report

Date: 2026-12-13  
Branch: `single-core`  
Scope: Phase B (Tasks B1, B2, B3, B4, and B5) - engineering findings and architecture specifications (not legal advice; see [docs/licensing-and-terms.md](licensing-and-terms.md) for audited terms).

---

## 1. Task B1: Integrated Local Engines & API Providers

### Integration Overview
All new local engines and cloud/self-hosted API providers were implemented cleanly against Abogen's plugin contract (`abogen/tts_plugin/`, `abogen/tts_plugin/optional_engine.py`) and HTTP adapter system (`abogen/tts_plugin/api_providers.py`). Heavy optional ML dependencies remain isolated behind `[project.optional-dependencies]` in `pyproject.toml`, and model weights are downloaded only on explicit user action.

### Engine & Provider Coverage Matrix

| Engine / Capability | Kind | License / Terms | Abogen Status & Notes |
|---|---|---|---|
| Kokoro 82M (`plugins/kokoro/`) | Local CPU/CUDA | Apache-2.0 | **Core in Abogen** (batched CUDA + spaCy/subtitles + Voice Mixer). |
| OpenAI TTS (`openai`, `openai-compatible`) | Cloud API | Provider ToS | **Built-in in Abogen** (`openai-compatible` adapter). |
| ElevenLabs | Cloud API | Provider ToS | **Built-in in Abogen** (`elevenlabs` adapter + preset). |
| Azure Speech | Cloud API | Microsoft Services Agreement | **Built-in in Abogen** (`azure_speech` adapter + preset). |
| Google AI Studio TTS | Cloud API | Google APIs / AI Additional Terms | **Built-in in Abogen** (`google_ai_studio` adapter + Google Cloud TTS). |
| LocalAI | Self-hosted API | MIT server (OpenAI-compatible) | **Integrated** preset `localai` in `abogen/tts_plugin/api_providers.py` (`http://127.0.0.1:8080`, zero API key needed by default). |
| Replicate (Kokoro & Chatterbox) | Cloud API | Replicate ToS + underlying model MIT/Apache-2.0 | **Integrated** `ReplicateAdapter` + presets `replicate_kokoro` and `replicate_chatterbox` (bearer auth, `Prefer: wait=60` + polling, WAV/audio URL fetch). |
| BreezeBlue API | Cloud API | BreezeBlue ToS (paid subscription required for commercial outputs) | **Integrated** `BreezeApiAdapter` (`xi-api-key`, `/v1/text-to-speech/{voice}`) + preset `breeze_api`. |
| KittenTTS | Local CPU ONNX | Apache-2.0 | **Integrated** optional plugin `plugins/kitten_tts/` (`abogen[kitten]`), 8 expressive English voices. |
| Pocket TTS | Local CPU + Clone | MIT (code) / CC-BY-4.0 (weights) + Kyutai AUP | **Integrated** optional plugin `plugins/pocket_tts/` (`abogen[pocket]`) with first-use license gate + `clone:<id>` support. |
| Chatterbox Turbo / Multilingual | Local GPU/CPU + Clone | MIT (PerTh neural watermark embedded) | **Integrated** optional plugin `plugins/chatterbox/` (`abogen[chatterbox]`) with PerTh watermark notice dialog. |
| Qwen3-TTS | Local GPU + Clone | Apache-2.0 | **Integrated** optional plugin `plugins/qwen3_tts/` (`abogen[qwen3]`) supporting CustomVoice speakers and transcript-backed cloning. |
| VoxCPM | Local GPU/MPS + Clone | Apache-2.0 | **Integrated** optional plugin `plugins/voxcpm/` (`abogen[voxcpm]`) for EN/ZH zero-shot cloning. |
| Audio8 TTS | Local GPU + Clone | Apache-2.0 (0.6B release) | **Integrated** optional plugin `plugins/audio8_tts/` (`abogen[audio8]`) at 44.1 kHz. |
| Dot.TTS | Local GPU + Clone | Apache-2.0 | **Integrated** optional plugin `plugins/dots_tts/` (`abogen[dots]`) at 48 kHz. |
| IndexTTS 2/2.5 | Local GPU + Clone | Apache-2.0 | **Integrated** optional plugin `plugins/index_tts/` (`abogen[indextts]`) with optional `emotion_strength` control. |
| Microsoft Edge TTS (`edge-tts`) | Consumer endpoint | LGPL-3.0 client over undocumented Edge endpoint | **Excluded**: relies on an undocumented consumer endpoint without commercial grant or SLA. Use Azure Speech instead. |
| Breeze-TTS-2 Local | Local LLM-TTS | BreezeBlue Research / Non-Commercial License v1.1 | **Integrated optional plugin** (`plugins/breeze_tts_2/`, `abogen[breeze]`) gated behind mandatory first-use Personal/Non-Commercial acceptance dialog; commercial users select `breeze_api`. |
| OmniVoice Local | Local Flow/LLM-TTS | Apache-2.0 (code) / CC-BY-NC-4.0 (weights) | **Integrated optional plugin** (`plugins/omnivoice/`, `abogen[omnivoice]`) gated behind mandatory first-use CC-BY-NC acceptance dialog (`Personal / Non-Commercial`). |
| Multi-voice speaker casting / chunk repair / export | Workflow capability | Apache-2.0 / MIT | **Core in Abogen**: `speaker_configs` (cast presets), per-chapter voices, chapter/sentence editor, M4B/WAV/MP3/OPUS export, and unified `SpeechQueue`. |
| Optional dependency isolation | Packaging | Per-engine | **Integrated via optional extras** in `pyproject.toml` (`kitten`, `pocket`, `chatterbox`, `qwen3`, `voxcpm`, `audio8`, `dots`, `indextts`) and on-demand `POST /api/models/engines/{id}/install`. Default wheel dependencies remain untouched. |

### Settings Single-Source Compliance
None of the new engines duplicate global settings (`language`, `speed`, `voice`, GPU use). All local engines map global `speed` cleanly through `split_speed()` + `apply_tempo()` (`abogen/tts_plugin/speed.py`) and read global `language` from synthesis parameters via `OptionalLocalEngine` (`abogen/tts_plugin/optional_engine.py`).

---

## 2. Task B2: Detailed Research on Five Candidate Model Families

Note on methodology: Model sizes, parameter counts, licenses, and hardware speeds are drawn from each project's official Hugging Face model card, GitHub repository, and GGUF documentation as of December 2026. Real-world audiobook estimates include sentence splitting overhead, breath/silence gaps, and WAV/M4B muxing (~10% overhead over pure RTF).

### Comparison Overview

| Family | Best Audiobook File | Download Size | RAM / VRAM Needed | Typical CPU RTF | Typical GPU RTF | 10-Hour Audiobook Time | License Fit | Built-in Plugin Status |
|---|---|---|---|---|---|---|---|---|
| **1. Breeze-TTS-2** | `HoppouAI/Breeze-TTS-2.cpp` `breeze-tts-2-q8_0.gguf` | ~3.3 GB | ~4 GB VRAM / 6 GB RAM | Slow (~1.2-2.5 RTF) | ~0.32 RTF (H100) / ~0.5-0.8 mid GPU | ~5-8 h GPU / ~15+ h CPU | Research / Non-Commercial weights | **Integrated** optional (`abogen[breeze]`, Non-Commercial gate) + `BreezeBlue API` |
| **2. OmniVoice** | `k2-fsa/OmniVoice` (0.6B BF16/FP16) or `Serveurperso/OmniVoice-GGUF` Q8_0 | ~1.2 GB (FP16) / ~650 MB (Q8) | ~3 GB VRAM / 4 GB RAM | ~0.8-1.5 RTF | ~0.025-0.08 RTF | ~0.3-1.0 h GPU / ~10+ h CPU | CC-BY-NC-4.0 weights | **Integrated** optional (`abogen[omnivoice]`, Non-Commercial gate) |
| **3. Qwen3-TTS** | `Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice` (GPU) or `Qwen3-TTS-GGUF` `1.7B Q8_0` | ~3.4 GB (HF FP16) / ~2.4 GB (GGUF Q8_0 + Tok) | ~4-6 GB VRAM / 6-8 GB RAM | ~1.0-2.0 RTF | ~0.25-0.45 RTF | ~3-5 h GPU | **Apache-2.0** (code + weights) | **Integrated** optional (`abogen[qwen3]`) |
| **4. Chatterbox** | `ResembleAI/chatterbox-turbo` (350M EN) + `chatterbox-multilingual` (500M) | ~0.9-1.5 GB (`-turbo` / `-multi`) | ~3-4 GB VRAM (Turbo) / 2 GB RAM (`-nano`) | ~0.33 RTF (`-nano` 8-core) | ~0.16 RTF (`-turbo`) | ~1.8 h GPU Turbo / ~3.6 h CPU Nano | **MIT** (code + weights; PerTh watermark) | **Integrated** optional (`abogen[chatterbox]`) |
| **5. Pocket TTS** | `kyutai/pocket-tts` (`b6369a24` FP16/BF16 safetensors) | ~236 MB (base ~400 MB w/ tokenizer) | <1 GB RAM (CPU-first) | **~0.16-0.17 RTF (2 CPU cores)** | Fast CPU path preferred | **~1.7-2.0 hours on laptop CPU** | **MIT** (code) / **CC-BY-4.0** (weights) + Kyutai AUP | **#1 Prototype & Integrated** (`abogen[pocket]`) |

---

### Family 1: Breeze-TTS-2 (`BreezeBlue/Breeze-TTS-2` & `HoppouAI/Breeze-TTS-2.cpp`)
- **What it is:** A ~3B-parameter speech generation model built from a 1.41B LLM backbone, 1.0B text encoder, and 0.43B depth decoder, offering natural prosody and expressive cadence.
- **Recommended file (technical) & rejected alternatives:** Technically, `HoppouAI/Breeze-TTS-2.cpp`'s **`breeze-tts-2-q8_0.gguf` (3.3 GB, ~4 GB VRAM)** is the best balance between fidelity and size. Reject `breeze-tts-2-f16.gguf` (5.9 GB / ~7 GB VRAM, nearly double the footprint with minimal perceptual gain for narration), reject experimental `-dd2` / `-dd4` variants (reduced depth decoder accuracy hurts long-sentence intonation), and avoid `q4_k` (2.4 GB) on multi-hour books due to subtle prosodic drift.
- **Performance & audiobook time:** ~0.32 RTF (~3.1x real-time) on high-end CUDA (H100) via the C++ fast path, roughly 0.5-0.8 RTF on consumer RTX 3060/4070 cards (~5-8 hours per 10h audiobook). CPU inference on a 3B dual-stage model exceeds 1.2-2.5 RTF (not practical for whole novels).
- **Capabilities & limits:** Strong long-form cadence in supported languages, handles punctuation phrasing well, but requires chunking under ~40-60s segments. Zero-shot cloning exists on full checkpoints.
- **Runtime & OS support:** Python PyTorch + Transformers/custom runtime (Linux/Windows CUDA) or `breeze-tts-2.cpp` (C++/llama-like GGUF binaries across Windows, macOS Metal, Linux).
- **License & Integration:** Inference code is Apache-2.0, while the **`BreezeBlue/Breeze-TTS-2` weights carry the BreezeBlue Research and Non-Commercial License v1.1** (including GGUF conversions). Because Abogen never redistributes weights and lets users download directly for personal/local use, `plugins/breeze_tts_2/` is integrated behind a **mandatory first-use Non-Commercial acceptance dialog** (`breeze_tts_2:non-commercial-v1.1`) before selection or download, while commercial projects are directed to the hosted **`BreezeBlue API`** preset.

---

### Family 2: OmniVoice (`k2-fsa/OmniVoice` & `Serveurperso/OmniVoice-GGUF`)
- **What it is:** A 0.6B-backbone massively multilingual zero-shot cloning and voice-design TTS model from k2-fsa covering 600+ languages with ultra-fast non-streaming GPU throughput.
- **Recommended file (technical) & rejected alternatives:** Technically, `k2-fsa/OmniVoice` (0.6B FP16/BF16 safetensors, ~1.2 GB) or `Serveurperso/OmniVoice-GGUF` (`Q8_0`, ~650 MB + tokenizer) hits the sweet spot between multilingual accuracy and small size. Reject `Q4` quantizations because low-bit quantization noticeably degrades non-English consonant clarity.
- **Performance & audiobook time:** Down to ~0.025 RTF (~40x real-time) on optimized non-streaming CUDA runs (~20-45 minutes per 10h audiobook on GPU; ~8-15 hours on CPU).
- **Capabilities & limits:** Remarkable language breadth (600+ languages) and zero-shot cloning from short 5-15s clips, plus prompt-based voice design. For English audiobooks, prosody is slightly more synthetic on long dramatic dialogue than Kokoro 82M or Pocket TTS, and occasional accent shift appears in 3+ minute continuous runs unless chunked to ~1-2 sentences.
- **License & Integration:** Source code on GitHub is Apache-2.0, while pre-trained weights carry a **`CC-BY-NC-4.0` (Non-Commercial) restriction** inherited from training corpora such as Emilia. `plugins/omnivoice/` is integrated as an optional local plugin gated behind a **mandatory first-use Non-Commercial acceptance dialog** (`omnivoice:cc-by-nc-4.0-2026`), restricting use to personal/research/non-commercial projects and pointing commercial users to Kokoro, Pocket TTS, Qwen3-TTS, or Chatterbox.

---

### Family 3: Qwen3-TTS (`Qwen/Qwen3-TTS-12Hz-1.7B-*` & `Serveurperso/Qwen3-TTS-GGUF`)
- **What it is:** Alibaba Qwen team's 12Hz discrete-codec generative TTS suite in 0.6B and 1.7B scales with dedicated `CustomVoice` (curated expressive speakers + instruction control), `Base` (high-fidelity zero-shot cloning), and `VoiceDesign` (natural-language timbre creation) checkpoints.
- **Recommended file & rejected alternatives:**
  - **Best for GPU narration (`abogen[qwen3]`):** **`Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice`** (~3.4 GB FP16/BF16 safetensors) for curated speakers + emotion instructions, paired on demand with **`Qwen3-TTS-12Hz-1.7B-Base`** (~3.4 GB) when cloning.
  - **Best GGUF quantization for quantized C++/llama.cpp future backend:** **`Serveurperso/Qwen3-TTS-GGUF` 1.7B `Q8_0` Talker (~2.1 GB) + `BF16` or `Q8_0` 12Hz Tokenizer (~291-359 MB) = ~2.4 GB total**.
  - **Rejected:** `F32` variants (~7.7 GB Talker + 647 MB Tokenizer = ~8.3 GB) double disk/VRAM for negligible perceptual benefit; `0.6B Q4_K_M` (~605 MB) loses expressive pacing stability over long paragraphs.
- **Performance & audiobook time:** On 6-8 GB CUDA VRAM, 1.7B runs around **0.33-0.60 RTF** (~3.5-6 hours for a 10h audiobook). On CPU, 1.7B runs >1.5-2.5 RTF (15-25+ hours, unsuitable for CPU-only full books).
- **Quality & features:** 10 primary languages (`en`, `zh`, `ja`, `ko`, `de`, `fr`, `ru`, `pt`, `es`, `it`), crisp studio fidelity, strong emotion/style control via `instruct` parameter (e.g., "calm warm audiobook narrator"), and strong 3-15s cloning when accompanied by an accurate `ref_text` transcript. Known limitation: skipping the reference transcript sharply reduces cloning fidelity; occasional silence padding errors on >350-char prompts (Abogen chunks cleanly).
- **Runtime & platforms:** Optional PyTorch extra `qwen-tts` (`abogen[qwen3]`) on Linux/Windows CUDA & Apple Silicon MPS (slow on pure CPU). Future GGUF backend maps cleanly onto `abogen/tts_plugin/model_runtime/backends.py`.
- **License:** **Apache-2.0** for both code and weights (commercial audiobook use permitted; attribution retained). Integrated as optional plugin `plugins/qwen3_tts/`.

---

### Family 4: Chatterbox (`ResembleAI/chatterbox`, `-turbo`, `-nano`, `-multilingual`)
- **What it is:** Resemble AI's open-source expressive TTS family featuring single-step Turbo decoding and explicit paralinguistic tags (`[laugh]`, `[sigh]`, `[cough]`).
- **Recommended variants & rejected alternatives:**
  - **English GPU best pick:** **`chatterbox-turbo` (350M, ~950 MB)** - fast single-step decoder (~6x real-time / ~0.16 RTF on GPU) with native paralinguistic tags.
  - **Multilingual pick (23 languages):** **`chatterbox-multilingual` (500M, ~1.4 GB)** for French, Spanish, German, Arabic, Japanese, Hindi, Chinese, etc.
  - **CPU-constrained alternative:** **`chatterbox-nano` (110M, ~300 MB)** (~3x real-time on 8-core CPU).
  - **Rejected:** Original legacy 500M EN checkpoint is superseded by `chatterbox-turbo` in speed and latency with no quality upside.
- **Performance & audiobook time:** GPU Turbo hits ~0.16 RTF (~1.6-2.0 hours per 10h audiobook); Nano hits ~0.33 RTF on 8-core CPU (~3.5 hours per 10h book).
- **Cloning & quality:** Excellent dramatic dialogue expressiveness from a 5-15s clean prompt (no transcript required for `-turbo`), though excessive `exaggeration` >0.7 on long narrative passages can cause over-acting or pacing wobble; best kept at default or modest settings.
- **Runtime & OS support:** Python package `chatterbox-tts` + PyTorch (Windows, macOS MPS/CPU, Linux CUDA/CPU). Heavy CUDA torch dependency is kept isolated behind optional extra `abogen[chatterbox]`.
- **License & Watermarking:** Both code and weights are **MIT** (ungated, commercial use permitted). Crucially, Chatterbox embeds Resemble AI's imperceptible **PerTh neural watermark** in generated waveforms by default (`resonate/perth`). Abogen retains the watermark intact (never stripping it), clearly notifies users in both the first-use acceptance modal (`chatterbox:mit-perth-2026`) and `VoiceCloneModal.tsx`.

---

### Family 5: Pocket TTS (`kyutai/pocket-tts`)
- **What it is:** Kyutai's 100M-parameter CALM/flow speech model engineered specifically to make studio-grade generative TTS and zero-shot voice cloning run comfortably on consumer CPUs without a discrete GPU.
- **Recommended file & rejected alternatives:** Standard **`kyutai/pocket-tts` default `b6369a24` weights (~236 MB)**. Reject ultra-tiny experimental <20M distilled checkpoints (noticeable metallic vocoder artifacts over 1+ hour listening sessions).
- **Performance & audiobook time:** **~0.16-0.17 RTF (~6x faster than real-time) using just 2 CPU cores** (~200 ms time to first audio), producing a **10-hour audiobook in ~1.7-2.0 hours on a laptop CPU** with <1 GB RAM overhead.
- **Quality & cloning:** Clean 24 kHz English narration with 8 curated expressive built-in voices (`alba`, `marius`, `javert`, `jean`, `fantine`, `cosette`, `eponine`, `azelma`) and surprisingly natural zero-shot cloning from 5-15s of clean speech (audio prompt only; no transcript required!). Main limits: currently English-focused (`en`), and HF voice-cloning weights require clicking accept on Kyutai's model card gate when authenticating for cloning weights.
- **Runtime & OS support:** Lightweight pure-Python/PyTorch CPU runtime `pocket-tts` (`abogen[pocket]`) - runs cleanly on Linux, Windows, and macOS (Apple Silicon & Intel) without GPU drivers.
- **License:** **MIT** (code) and **CC-BY-4.0** (weights) plus **Kyutai Acceptable Use Policy** (commercial use allowed with attribution; forbids non-consensual voice cloning, impersonation, and deceptive media). Abogen enforces acceptance once via `pocket_tts:cc-by-4.0-aup-2026` (`EngineLicenseAcceptanceModal`) and requires explicit cloning rights consent in `VoiceCloneModal`.

### Final Recommendation & Integration Priority
**Pocket TTS (`kyutai/pocket-tts`) is the #1 engine to prioritize first** because its ~236 MB footprint, ~6x real-time CPU speed without GPU headaches, cross-platform reliability, built-in voices + zero-shot cloning, and permissive MIT/CC-BY-4.0 license directly benefit all Abogen users immediately. Accordingly, **Pocket TTS was prototyped and integrated first**, alongside the full optional plugin suite:
1. **Pocket TTS** (CPU-first + zero-shot cloning, small risk, implemented now via `plugins/pocket_tts/`).
2. **KittenTTS** (~80 MB Apache-2.0 ONNX CPU narration, tiny risk, implemented now via `plugins/kitten_tts/`).
3. **Chatterbox Turbo & Multilingual** (MIT expressive/cloning narration + PerTh disclosure, medium GPU dependency footprint, implemented now via `plugins/chatterbox/`).
4. **Qwen3-TTS 1.7B** (Apache-2.0 multilingual CustomVoice + cloning, larger VRAM footprint, implemented now via `plugins/qwen3_tts/`).
5. **VoxCPM, Audio8 TTS, Dot.TTS, IndexTTS** (specialized high-fidelity cloning engines behind optional extras `abogen[voxcpm|audio8|dots|indextts]`).

---

## 3. Task B3: Shared Model Download & Optional Dependency Architecture

Abogen enforces one shared lifecycle in `abogen/application/model_manager.py`, `abogen/domain/model_paths.py`, and `abogen/adapters/http/routers/models.py`, surfaced in **Settings > Providers & Models > Engine Models & Optional Runtimes**:

- **Zero silent downloads:** Nothing is downloaded or installed until the user explicitly clicks `Download (<size>)` or `Install Runtime (<extra>)`. Pre-download sizes (e.g. `225 MB`, `907 MB`, `3.2 GB`), languages, license, cloning badge, and quality notes are shown up front.
- **License acceptance gate:** Downloading or selecting engines with AUP, watermark, or non-commercial obligations (`pocket_tts`, `chatterbox`, `breeze_tts_2`, `omnivoice`, `supertonic`) opens `EngineLicenseAcceptanceModal` before execution; `POST /api/models/{model_id}/download` enforces `409 Conflict` server-side unless the versioned key is recorded in `accepted_engine_licenses`.
- **Resumable downloads, cancellation, integrity & disk checks:**
  - `check_disk_space()` verifies 1.2x free space in `resolve_models_dir()` before starting.
  - `resumable_download_file()` writes to `<file>.part`, resumes interrupted transfers using HTTP `Range: bytes=<offset>-`, honours `cancel_event`, streams SSE `ModelDownloadEvent` progress, and verifies SHA-256 via `verify_file_sha256()` when hashes are supplied before atomic rename.
  - Installed non-core models expose a `Delete` action gated by confirmation dialog (`DELETE /api/models/{model_id}`).
- **Optional runtime isolation & async shared-torch installer:** Heavy Python wheels remain in `[project.optional-dependencies]` (`pyproject.toml`). `POST /api/models/engines/{engine_id}/install` validates allowlisted entries, checks disk space and `git` (for Git-backed engines such as `audio8_tts`, `dots_tts`, `index_tts`, `breeze_tts_2`, and `omnivoice`), strips redundant `torch` specifiers when PyTorch is already installed (avoiding multi-GB duplicate downloads while preserving existing CUDA/ROCm builds), and streams live installation progress and cancellation asynchronously over SSE `model.progress`.
- **Legacy PyQt6 compatibility:** Both the Web UI and PyQt6 call `resolve_models_dir()` -> `resolve_hf_home()` (`abogen/domain/model_paths.py`), so models downloaded via Web UI into Hugging Face hub cache or Supertonic cache are automatically visible to PyQt6 and vice versa.

---

## 4. Task B4: Local Voice Cloning Design & Implementation

### Foundation Implemented Now
- **Domain Storage (`abogen/domain/cloned_voices.py`):**
  - Normalizes uploaded or microphone-recorded clips (`.wav`, `.mp3`, `.ogg`, `.webm`, `.flac`, etc., using `soundfile` with FFmpeg fallback) into **24 kHz mono PCM-16 WAV**.
  - Enforces **3.0s to 30.0s duration bounds**, optional `trim_start` / `trim_end`, RMS/peak noise analysis (`noise_warning`), mandatory `consent_confirmed=True` validation, slug ID sanitization (`^[a-z][a-z0-9_-]{1,47}$`), and `0o600` private file permissions under `<user_settings_dir>/cloned_voices/<id>/`.
- **HTTP & UI (`abogen/adapters/http/routers/voices.py`, `VoiceCloneModal.tsx`, `VoicesPage.tsx`):**
  - `GET /api/voices/clones`, `POST /api/voices/clones` (multipart), `DELETE /api/voices/clones/{voice_id}`.
  - Users can **upload an audio file** or **record via microphone (`MediaRecorder`)**, preview the clip, set trim bounds, add a reference transcript (for Qwen3-TTS / VoxCPM / IndexTTS), confirm cloning rights consent, and see the local-only storage & PerTh watermark notices.
- **Engine Routing (`OptionalLocalSession` & `providers.py`):**
  - Cloning-capable providers (`"voice_cloning"` capability) automatically surface saved `clone:<id>` voices alongside built-in voices in Voices, the Voice Picker Modal, and Book Settings / Per-Chapter Voice Assignment. Speed and global app language apply uniformly.

### Privacy, Terms & Future Cloning Roadmap

| Engine | Min / Best Audio | Transcript Needed? | Watermark & Cloning Terms |
|---|---|---|---|
| **Pocket TTS** | 5s / 10-15s | No | MIT/CC-BY-4.0 + Kyutai AUP (explicit non-impersonation terms); HF access gate on cloning weights |
| **Chatterbox** | 5s / 10-15s | No | MIT; embeds **PerTh** neural watermark automatically |
| **Qwen3-TTS Base** | 3s / 5-15s | **Yes (recommended)** | Apache-2.0; transcript significantly boosts similarity |
| **VoxCPM / Audio8 / Dot.TTS / IndexTTS** | 3-10s | **Yes (Audio8 required)** | Apache-2.0 |

**Next phases (roadmap, ~3-5 days total):**
1. Waveform canvas scrubber in `VoiceCloneModal.tsx` with visual RMS noise floor bars (Low risk, 1-2 days).
2. Automatic Whisper/Moonshine local transcript extraction when the user leaves transcript blank for Qwen3-TTS/Audio8 (~1 day).
3. Multi-clip reference averaging & per-speaker emotion prompt presets saved inside `<id>/meta.json` (~1-2 days).

---

## 5. Task B5: Future Models, Manifest Architecture & Roadmap

### Other Open TTS & Audio Models Evaluated

| Model / Tool | Role | Pros / Fit | License | Verdict |
|---|---|---|---|---|
| **Piper / VITS ONNX (`rhasspy/piper`)** | Ultra-lightweight CPU multi-language ONNX | <75 MB per voice, >20x real-time on CPU, zero Python deps beyond `onnxruntime` | MIT (code & models vary per voice) | **Add next (#1)** via Manifest ONNX runtime! |
| **F5-TTS** | High-naturalness flow-matching cloning | Very natural EN/ZH cloning | MIT (code); check checkpoints | **Add later (#3)** when GPU VRAM >= 6 GB |
| **Orpheus TTS (Llama-3b backbone)** | Expressive emotion-tagged dialogue | Rich `<gasp>`, `<chuckle>` tags | Apache-2.0 | **Add later (#4)** via GGUF runtime |
| **Dia (Nari Labs)** | Multi-speaker 2-person dialogue generation | Native speaker-turn tags `[S1]` `[S2]` | Apache-2.0 | **Watch / Experimental** for dramatic dialogue chapters |
| **DeepFilterNet 2/3** | Pre-clone reference denoising & post-QC cleanup | Cleans noisy user mic clips before cloning (<15 MB ONNX/Torch) | MIT / Apache-2.0 | **Add (#2)** as optional voice-clone cleaner step |
| **Fish Speech v1.5** | Popular multilingual cloning | Dual-stage weights carry non-commercial clause on main release | **CC-BY-NC-SA** (weights) | **Skip** due to NC license restriction |
| **Bark** | Legacy generative audio + SFX | Slow, hallucination-prone on long narration | MIT | **Skip** (superseded by Chatterbox & Qwen3) |

### Extensible Manifest-Driven Model Structure (Implemented in `abogen/tts_plugin/model_runtime/`)
Like drop-in weights in node-based tools, Abogen now supports adding compatible TTS models via a purely declarative `.json` or `.toml` manifest with zero Python plugin boilerplate (`abogen/tts_plugin/model_runtime/`):

- **Directory Layout:**
  ```text
  <models_dir>/                          # Shared via resolve_models_dir() (HF_HOME)
    manifests/
      my_custom_voice.json               # Or .toml
    my_custom_voice/
      model.onnx                         # Declared relative files verified by SHA-256
      tokens.json
  ```
- **Schema & Strict Security Validation (`schema.py`):**
  - Allowed runtimes: `"onnx"`, `"safetensors_torch"`, `"gguf"`, `"http"`.
  - **Zero code execution & no pickle weights:** Strictly rejects `.pkl`, `.pickle`, `.pt`, `.pth`, `.bin`, `.ckpt`, `.py`, `.pyc`, `.so`, `.dll`, `.dylib`, `.exe`, `.sh`, forbids path traversal (`..`, absolute/Windows paths), forbids code-execution keys (`exec`, `eval`, `python_code`, `module`, `entrypoint`, `command`, `shell`, `script`, `trust_remote_code`), and requires 64-char hex `sha256` digests on every local file.
- **Hardware Detection & Safe Fallbacks (`hardware.py`):**
  - `detect_hardware()` probes CPU cores, CUDA, DirectML (`DmlExecutionProvider`), and Apple Metal/MPS (`CoreMLExecutionProvider`), falling back gracefully to `CPUExecutionProvider`.
- **Unified Runtime Backends (`backends.py`):**
  - `RuntimeBackend` ABC separates model definitions (`ManifestDefinition`), execution (`OnnxRuntimeBackend`, `SafetensorsTorchBackend`, `GgufBackend`, `HttpRuntimeBackend`), and Abogen integration (`ManifestDrivenEngine` / `ManifestDrivenSession` in `registry.py`).
  - `PluginManager._discover_manifest_models()` automatically registers valid manifests as `manifest:<id>` alongside built-in plugins and API providers, while supporting `export_manifest` and strictly validated `import_manifest` sharing.

> **Security Note on Third-Party Code Plugins:** Manifest models are pure data + SHA-256 verified safetensors/ONNX/GGUF files and can be imported safely. Full Python plugins under `~/.abogen/plugins/` execute Python code on import and remain explicitly **Trusted-Only** (never auto-installed or executed from untrusted archives).

### Ranked App Quality Improvements Roadmap

| Rank | Improvement | Value | Effort | Notes |
|---|---|---|---|---|
| **1** | **Post-synthesis LUFS Loudness Normalization & Chapter Fade** | High | Low (~1-2d) | Normalize chapter RMS / `-16 LUFS` ACX-friendly target via FFmpeg `loudnorm` so mixed voices/chapters match volume seamlessly. |
| **2** | **Automated Audio QC Pass** | High | Medium (~2-3d) | Flag silence spikes (>3s), clipping (> -0.3 dBFS), or hallucinated garble vs character-count duration bounds before M4B export. |
| **3** | **Per-Voice Pronunciation Dictionaries** | High | Low-Med (~2d) | Extend existing pronunciations table with optional `voice_id` scoping so fantasy names tune differently per engine/phonemizer. |
| **4** | **Multi-Voice Dialogue Casting Assistant** | High | Medium (~3-4d) | Tag `[Speaker]` lines in chapters, reuse existing Speaker Cast configs, and auto-assign distinct pitch/gender presets per character. |
| **5** | **Chapter-Level Quick Preview & Resumable Checkpoints** | Medium-High | Medium (~2-3d) | Render a 15-second chapter sample directly from Book Settings and resume partial long-book jobs cleanly per sentence index. |
| **6** | **Curated Read-Only Model Index + Import/Export UI** | Medium | Low (~1-2d) | Wrap `ManifestModelRegistry.import_manifest` / `export_manifest` in Settings with a signed/checksummed community catalog JSON. |
