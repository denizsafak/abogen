"""Backwards-compatible entry point that now launches the web UI."""

from __future__ import annotations

from abogen.bootstrap import bootstrap_process

bootstrap_process()

from abogen.adapters.http.server import main as _run_web_ui


def main() -> None:
    """Launch the FastAPI-based web UI."""

    _run_web_ui()


if __name__ == "__main__":  # pragma: no cover - manual execution hook
    main()
