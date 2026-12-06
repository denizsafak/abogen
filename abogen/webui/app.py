from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Optional

from flask import Flask

from abogen.bootstrap import bootstrap_process
from abogen import shutdown  # noqa: F401

bootstrap_process()
from abogen.utils import (
    get_user_cache_path,
    get_user_output_path,
    get_user_settings_dir,
    setup_console_logging,
    timed_log,
)

from .conversion_runner import run_conversion_job
from .service import build_service

_logger = logging.getLogger("abogen.startup")


class _SuppressSuccessfulAccessFilter(logging.Filter):
    """Filter out successful (HTTP 200) werkzeug access logs."""

    def filter(self, record: logging.LogRecord) -> bool:  # pragma: no cover - small utility
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - defensive
            return True
        # Werkzeug access logs include the status code near the end, e.g.
        # "GET /path HTTP/1.1" 200 -
        # Treat any 2xx response as success to suppress.
        return " 200 " not in message and " 201 " not in message and " 204 " not in message


class _SuppressPhonemizerWarnings(logging.Filter):
    """Suppress phonemizer word-count-mismatch warnings (normal behavior)."""

    def filter(self, record: logging.LogRecord) -> bool:  # pragma: no cover - small utility
        return "words count mismatch" not in record.getMessage()


_access_log_filter_attached = False


def _default_dirs() -> tuple[Path, Path]:
    uploads_override = os.environ.get("ABOGEN_UPLOAD_ROOT")
    outputs_override = os.environ.get("ABOGEN_OUTPUT_ROOT")

    if uploads_override:
        uploads = Path(os.path.expanduser(uploads_override)).resolve()
    else:
        uploads = Path(get_user_cache_path("web/uploads"))

    if outputs_override:
        outputs = Path(os.path.expanduser(outputs_override)).resolve()
    else:
        outputs = Path(get_user_output_path("web"))

    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    return uploads, outputs


def _get_secret_key() -> str:
    env_key = os.environ.get("ABOGEN_SECRET_KEY")
    if env_key:
        return env_key

    try:
        settings_dir = Path(get_user_settings_dir())
        settings_dir.mkdir(parents=True, exist_ok=True)
        secret_file = settings_dir / ".secret_key"
        if secret_file.exists():
            return secret_file.read_text(encoding="utf-8").strip()

        key = os.urandom(24).hex()
        secret_file.write_text(key, encoding="utf-8")
        return key
    except Exception:
        # Fallback if we can't write to settings dir
        return os.urandom(24).hex()


def create_app(config: Optional[dict[str, Any]] = None) -> Flask:
    with timed_log("default directories", logger=_logger):
        uploads_dir, outputs_dir = _default_dirs()

    with timed_log("Flask app creation + config", logger=_logger):
        app = Flask(
            __name__,
            static_folder="static",
            template_folder="templates",
        )
        base_config = {
            "SECRET_KEY": _get_secret_key(),
            "UPLOAD_FOLDER": str(uploads_dir),
            "OUTPUT_FOLDER": str(outputs_dir),
            "MAX_CONTENT_LENGTH": 1024 * 1024 * 400,  # 400 MB uploads
            # Large books can submit four form fields per chapter. Werkzeug's
            # defaults reject those requests before the wizard route can process
            # them, even though the encoded payload is much smaller than the upload
            # limit above.
            "MAX_FORM_MEMORY_SIZE": 10 * 1024 * 1024,
            "MAX_FORM_PARTS": 10_000,
        }
        if config:
            base_config.update(config)
        app.config.update(base_config)

    with timed_log("conversion service (incl. queue state load)", logger=_logger):
        service = build_service(
            runner=run_conversion_job,
            output_root=Path(app.config["OUTPUT_FOLDER"]),
            uploads_root=Path(app.config["UPLOAD_FOLDER"]),
        )
    app.extensions["conversion_service"] = service

    with timed_log("blueprint registration", logger=_logger):
        from abogen.webui.routes import (
            main_bp,
            jobs_bp,
            settings_bp,
            voices_bp,
            entities_bp,
            books_bp,
            api_bp,
        )

        app.register_blueprint(main_bp)
        app.register_blueprint(jobs_bp, url_prefix="/jobs")
        app.register_blueprint(settings_bp, url_prefix="/settings")
        app.register_blueprint(voices_bp, url_prefix="/voices")
        app.register_blueprint(entities_bp, url_prefix="/overrides")
        app.register_blueprint(books_bp, url_prefix="/find-books")
        app.register_blueprint(api_bp, url_prefix="/api")

    global _access_log_filter_attached
    if not _access_log_filter_attached:
        logging.getLogger("werkzeug").addFilter(_SuppressSuccessfulAccessFilter())
        logging.getLogger("phonemizer").addFilter(_SuppressPhonemizerWarnings())
        _access_log_filter_attached = True

    return app


def main() -> None:
    setup_console_logging()
    # Route Flask's dev-server banner through our logger instead of click.echo.
    import flask.cli as flask_cli

    def _show_server_banner(debug, app_import_path):
        _logger.info(" * Serving Flask app %r", app_import_path)
        _logger.info(" * Debug mode: %s", "on" if debug else "off")

    flask_cli.show_server_banner = _show_server_banner

    app = create_app()
    host = os.environ.get("ABOGEN_HOST", "0.0.0.0")
    port = int(os.environ.get("ABOGEN_PORT", "8808"))
    debug = os.environ.get("ABOGEN_DEBUG", "false").lower() == "true"
    app.run(host=host, port=port, debug=debug)


if __name__ == "__main__":  # pragma: no cover
    main()