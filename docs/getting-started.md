# Getting Started

Quickstart for developers working on Abogen.

## Prerequisites

- Python 3.10 to 3.12
- Node.js 20+
- npm 10+
- Git
- Docker (optional)

## Installation

```bash
# Development install with all extras
pip install -e .[dev]

# Or with uv
uv pip install -e .[dev]
```

## Running the Application

```bash
# Local server (opens your default browser) - the main app
abogen

# Standalone server only (LAN/Docker, no browser open)
abogen-server

# Legacy PyQt6 GUI (optional extra: pip install "abogen[pyqt]")
abogen-gui

# CLI (convert headlessly, models)
abogen-cli
```

## Project Structure

```
abogen/                - Backend package
├── bootstrap.py       - Root allowlist: startup env (c10.dll, HF_HUB_*, ROCm, MPS, logging)
├── shutdown.py        - Root allowlist: clean shutdown
├── offline_mode.py    - Root allowlist: Strict Offline Mode
├── constants.py       - Root allowlist: shared constants
├── utils.py           - Root allowlist: paths and config helpers
├── check_cuda.py      - Root allowlist: CUDA probe
├── is_nvidia.py       - Root allowlist: NVIDIA detection
├── domain/            - Pure business logic, settings registry, normalization/ package,
│                        chunking, text extraction, subtitles, speakers, voices, enums
├── application/       - Conversion orchestration, jobs, drafts, storage, settings, models
│   └── engines/       - Model store, runtime manager, residency, memory budget, selection
├── infrastructure/    - Exporters, subtitle writers, JSON store, huggingface.py,
│                        pronunciation_store.py
├── integrations/      - audiobookshelf.py, calibre_opds.py, llm.py
├── tts_plugin/        - Plugin loader, manager, manifests, capabilities, API providers
│   └── model_runtime/ - Manifest-driven ONNX/torch/GGUF/HTTP runtime backends
├── adapters/          - http/ (FastAPI server, routers, SSE, security, local launcher), cli/
├── epub3/             - Synchronized EPUB 3 Media Overlays exporter
└── pyqt/              - Legacy PyQt6 GUI (abogen-gui), including pyqt/book_parser.py

plugins/               - 14 built-in local TTS plugins (kokoro, supertonic, kitten_tts,
                         pocket_tts, chatterbox, qwen3_tts, voxcpm, audio8_tts, dots_tts,
                         index_tts, breeze_tts_2, omnivoice, cosyvoice, moss_tts_nano)
frontend/              - React + Vite UI (built into abogen/adapters/http/static/)
tests/
├── fixtures/          - Static sample assets and fixtures/plugins/ loader fixture plugins
├── plugins/           - Generic auto-discovery tests for shipped plugins/
├── contracts/         - Plugin architecture contract tests
└── ...                - Full suite (1900+ tests)
```

See [Project Structure](project-structure.md) for the complete backend and frontend tree.

The two hosts are the web server (`abogen` / `abogen-server`) and the legacy
PyQt GUI (`abogen-gui`). There is no separate Flask web UI and no desktop
window host.

## Testing

```bash
# All tests
pytest

# Contract tests (architectural compliance)
pytest tests/contracts/

# Generic auto-discovery tests for shipped plugins
pytest tests/plugins/

# Behavioral regression tests
pytest tests/test_behavioral_regression.py

# Frontend tests, typecheck and build
cd frontend && npm test && npm run typecheck && npm run build
```

After editing any file under `frontend/`, always run `npm run build` in
`frontend/`: the Python server serves the built assets from
`abogen/adapters/http/static/`.

## Architecture

See the [Developer Guide](developer-guide.md) for the architectural contracts:
- Engine / EngineSession lifecycle
- Plugin contract (`PLUGIN_MANIFEST`, `MODEL_REQUIREMENTS`, `create_engine`)
- Capability interfaces

See [TTS Plugin Architecture](tts-plugin-architecture.md) for the full plugin
specification and [Single-Core Architecture](architecture-single-core.md) for
the backend layers and HTTP/SSE contracts.
