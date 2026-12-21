# abogen <img width="40px" title="abogen icon" src="https://raw.githubusercontent.com/denizsafak/abogen/refs/heads/main/abogen/assets/icon.ico" align="right" style="padding-left: 10px; padding-top:5px;">

[![Build Status](https://github.com/denizsafak/abogen/actions/workflows/test_pip.yml/badge.svg)](https://github.com/denizsafak/abogen/actions)
[![GitHub Release](https://img.shields.io/github/v/release/denizsafak/abogen)](https://github.com/denizsafak/abogen/releases/latest)
[![Abogen PyPi Python Versions](https://img.shields.io/pypi/pyversions/abogen)](https://pypi.org/project/abogen/)
[![Operating Systems](https://img.shields.io/badge/os-windows%20%7C%20linux%20%7C%20macos%20-blue)](https://github.com/denizsafak/abogen/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-maroon.svg)](https://opensource.org/licenses/MIT)

Abogen turns ePub, PDF, markdown, text and subtitle files into audiobooks with matching subtitles. It runs locally as a web server with an offline React interface, a headless CLI, or an optional PyQt6 desktop window.

Local speech synthesis uses one shared [audio.cpp](https://github.com/0xShug0/audio.cpp) native runner (minimum v0.9.8) with direct GGUF downloads from Hugging Face. No PyTorch or per-engine Python environment is installed. The same runner provides word-level timestamps through the shared Qwen3 Forced Aligner.

## Features

- All 68 local TTS model families supported by audio.cpp v0.9.8 plus the MOSS-VoiceGenerator design model, exposed through 68 engine entries with 243 GGUF variants: the original 14 curated engines (Kokoro, Supertonic 3, Pocket TTS, KittenTTS, Chatterbox, Qwen3-TTS, VoxCPM 2, Audio8 TTS, Dot.TTS, IndexTTS 2.5, Breeze-TTS-2, OmniVoice, CosyVoice 3 and MOSS-TTS-Nano) plus every other audio.cpp TTS family such as Piper TTS, F5-TTS, LFM2.5-Audio, VibeVoice, XTTS v2, Voxtral TTS, Maya1, MiniMax-H3, Chotu-TTS v0.3, LongCat-AudioDiT2 and MOSS-VoiceGenerator. The catalog is generated from the bundled audio.cpp model specs, so every published GGUF package for those families is listed automatically. Kokoro Japanese voices automatically select the multilingual GGUF variant with bundled UniDic and eSpeak data.
- Cloud and self-hosted API providers with presets and custom OpenAI-compatible endpoints.
- Synchronized SRT, VTT and ASS subtitles, including word-level timestamps and karaoke highlighting for every local engine.
- Chapter detection, metadata, covers, M4B/MP3/WAV/FLAC/OPUS output and synchronized EPUB 3 Media Overlays.
- Multi-voice speaker casts, per-chapter voices, voice cloning, voice design, presets and the native Kokoro voice mixer (`voiceA(0.6)+voiceB(0.4)`).
- Pronunciation overrides, word substitutions, spaCy sentence segmentation and optional LLM-assisted normalization.
- Local library browsing, completed-book and live Reader playback, Listen-Only streaming, Audiobookshelf and Calibre OPDS integrations.
- Registry-driven settings, settings backup/import, GPU memory panel and configurable GGUF model storage folders.

## Installation

Requirements:

- Python 3.10 to 3.12
- [espeak-ng](https://github.com/espeak-ng/espeak-ng/releases/latest) only for engines that use it (currently Kokoro, KittenTTS, Piper TTS, sanoTTS, Inflect v2, Kale TTS, ZipVoice and Chotu-TTS). All other engines and the shared aligner work without it.
- A MeCab shared library only for Japanese Kokoro voices: `libmecab.so.2` or `libmecab.dylib` on Linux/macOS, or `libmecab.dll` next to the audio.cpp runtime on Windows (or set `AUDIOCPP_MECAB_LIBRARY`). Install the Kokoro 82M Multilingual variant in Models for Japanese voices.
- Node.js 20+ only when building the frontend from source.

### Windows

Download and install `espeak-ng` if you plan to use an engine that needs it, such as Kokoro, KittenTTS, Piper TTS, sanoTTS, Inflect v2, Kale TTS, ZipVoice or Chotu-TTS.

Option 1: download the repository, extract it and run `WINDOWS_INSTALL.bat`. It sets up an embedded Python environment and installs Abogen.

Option 2: install with [uv](https://docs.astral.sh/uv/getting-started/installation/):

```bash
uv tool install --python 3.12 abogen
```

### macOS

```bash
brew install espeak-ng
uv tool install --python 3.12 abogen
```

### Linux

```bash
sudo apt install espeak-ng   # Ubuntu/Debian
uv tool install --python 3.12 abogen
```

With pip instead of uv, use `python -m venv` and `pip install abogen` on Python 3.10 to 3.12.

## Interfaces

| Command | Interface | Notes |
|---|---|---|
| `abogen` | Local web server | Binds loopback, opens the React UI in the default browser and accepts optional file paths as drafts. |
| `abogen-server` | Standalone server | FastAPI + React server for LAN access, reverse proxies or containers. Non-loopback binds require a token. |
| `abogen-cli` | Headless CLI | Defaults to the local launcher; also supports `abogen-cli convert <file>` and `abogen-cli models`. |
| `abogen-gui` | Optional PyQt6 desktop GUI | Install the `abogen[pyqt]` extra to use it. |

## Local Models and Runtime

The Models page and `abogen-cli models` manage the shared runner, model weights and spaCy languages:

1. Install the audio.cpp native runner from Models. Abogen reads the latest release assets, ranks CUDA, Vulkan and CPU candidates (Metal on Apple Silicon), downloads the matching CUDA runtime archive automatically for Linux CUDA 12.8, and falls back to the next backend if the smoke test fails. CPU and Vulkan builds use the portable archive unless AVX-512 is available.
2. Download GGUF weights for the engines you want. Files are stored in the configured GGUF models folder, verified by size and checksum, and recorded so installed models survive restarts.
3. Kokoro derives written-word timings locally from phoneme timestamps and local G2P hints without extra downloads. For other engines, optionally download the shared Qwen3 Forced Aligner 0.6B to enable word-level timestamps; without it, subtitles fall back to chunk-level or proportional written-word timing.

Engine licenses and first-use acceptance gates are shown in Models > About and documented in [docs/licensing-and-terms.md](docs/licensing-and-terms.md). Gated engines including Breeze-TTS-2, IndexTTS 2.5, Supertonic 3, Pocket TTS and OmniVoice require acceptance before selection or download.

## Docker

```bash
docker build -t abogen .
mkdir -p ~/abogen-data/uploads ~/abogen-data/outputs
docker run --rm \
  -p 8808:8808 \
  -v ~/abogen-data:/data \
  --name abogen \
  abogen
```

The image starts with a generated sign-in token stored in `/config`. Open the sign-in URL printed by `docker compose logs` or `docker logs abogen`.

The repository also includes `docker-compose.yaml` with CUDA runtime support. Set host directories with `ABOGEN_SETTINGS_DIR`, `ABOGEN_OUTPUT_DIR`, `ABOGEN_TEMP_DIR` and `ABOGEN_DATA` in `.env`, then run `docker compose up -d --build`.

Models, runtime binaries and caches persist in the mounted volumes. Keep `ABOGEN_TEMP_DIR` on a writable mounted volume when running as a non-root container user.

## Environment Variables

The complete list with defaults is in [`.env.example`](.env.example). Common variables:

| Variable | Default | Purpose |
|---|---|---|
| `ABOGEN_HOST` | `127.0.0.1` (`0.0.0.0` in Docker) | Server bind address. |
| `ABOGEN_PORT` | `8808` | HTTP port. |
| `ABOGEN_AUTH_TOKEN` | empty | Optional bearer/cookie sign-in token. |
| `ABOGEN_AUTH_TOKEN_FILE` | empty | Read the sign-in token from a file. |
| `ABOGEN_LOOPBACK_AUTO_LOGIN` | `1` | Automatically sign in same-machine loopback browsers when a token is configured. |
| `ABOGEN_ALLOWED_HOSTS` | empty | Extra comma-separated Host headers for reverse proxies. |
| `ABOGEN_UPLOAD_ROOT` | app cache uploads or `/data/uploads` | Upload staging directory. |
| `ABOGEN_OUTPUT_DIR` | `./storage/output` or `/data/outputs` | Rendered audio and subtitle output root. |
| `ABOGEN_SETTINGS_DIR` | `./config` or `/data/settings` | Settings, database, token and integration configuration. |
| `ABOGEN_TEMP_DIR` | platform cache directory or `/data/cache` | Conversion scratch directory. |
| `ABOGEN_DATA` | empty | Alternative data root used when settings/temp paths are unset. |
| `ABOGEN_AUDIOCPP_MODELS_DIR` | active model storage folder | GGUF model download folder. |
| `ABOGEN_RUNTIMES_DIR` | active model storage folder or cache | audio.cpp runtime binary folder. |
| `ABOGEN_AUDIOCPP_BINARY` | empty | Explicit `audiocpp_server` or audio.cpp CLI executable path. |
| `ABOGEN_LLM_BASE_URL` | empty | OpenAI-compatible endpoint seed for Settings > LLM. |
| `ABOGEN_LLM_API_KEY` | empty | API key seed for Settings > LLM. |
| `ABOGEN_LLM_MODEL` | empty | Default model seed for Settings > LLM. |
| `ABOGEN_LLM_TIMEOUT` | `30` | LLM request timeout in seconds. |
| `ABOGEN_LLM_CONTEXT_MODE` | `sentence` | Prompt context window. |
| `ABOGEN_LLM_PROMPT` | empty | Custom normalization prompt template. |

## Documentation

- [Getting Started](docs/getting-started.md)
- [Single-Core Architecture](docs/architecture-single-core.md)
- [Engine Runtime Architecture](docs/engine-runtime-architecture.md)
- [Project Structure](docs/project-structure.md)
- [TTS Plugin Architecture](docs/tts-plugin-architecture.md)
- [Security and Privacy](docs/security-and-privacy.md)
- [Licensing and Terms](docs/licensing-and-terms.md)

## License

Abogen is released under the MIT License. Model weights, native runtimes and API providers keep their own licenses; see [docs/licensing-and-terms.md](docs/licensing-and-terms.md) for the full audited list. Kokoro is Apache-2.0. Supertonic 3 weights use the BigScience OpenRAIL-M terms and show an acceptance dialog before first use.

## Credits

- Web UI implementation by [@jeremiahsb](https://github.com/jeremiahsb)
- [Kokoro](https://github.com/hexgrad/kokoro) for high-quality speech synthesis
- [audio.cpp](https://github.com/0xShug0/audio.cpp) for the shared native TTS and forced-alignment runner
- [spaCy](https://spacy.io/) for sentence segmentation and language models
- [EbookLib](https://github.com/aerkalov/ebooklib) for ePub parsing
- [@wojiushixiaobai](https://github.com/wojiushixiaobai) for the embedded Python Windows packages
- [PyQt](https://www.riverbankcomputing.com/software/pyqt/) for the optional desktop GUI toolkit
- Icons by [Icons8](https://icons8.com/)
