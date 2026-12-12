# Getting Started

Quickstart for developers working on Abogen.

## Prerequisites

- Python 3.10+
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
abogen/            - Backend package (adapters/, application/, domain/, tts_plugin/)
├── adapters/      - http/ (FastAPI server + local launcher), cli/
├── pyqt/          - Legacy PyQt6 GUI (abogen-gui)
└── tts_plugin/    - Plugin Architecture (Engine, EngineSession, Manifest)
plugins/           - Built-in plugins (kokoro, supertonic)
frontend/          - React + Vite UI (built into abogen/adapters/http/static/)
tests/
├── contracts/     - Contract compliance tests
└── ...            - Full suite (1900+ tests)
```

The two hosts are the web server (`abogen` / `abogen-server`) and the legacy
PyQt GUI (`abogen-gui`). There is no separate Flask web UI and no desktop
window host.

## Testing

```bash
# All tests
pytest

# Contract tests (architectural compliance)
pytest tests/contracts/

# Behavioral regression tests
pytest tests/test_behavioral_regression.py
```

## Architecture

See [Developer Guide](developer-guide.md) for Plugin Architecture details:
- Engine / EngineSession lifecycle
- Plugin contract (PLUGIN_MANIFEST, create_engine)
- Adding new plugins
- Capability interfaces
