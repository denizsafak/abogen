"""Unified CLI entrypoint: ``abogen-cli`` (desktop, web server, convert, models)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from abogen.adapters.desktop.launcher import launch_desktop
from abogen.adapters.http.server import DEFAULT_WEB_PORT, run_http_server
from abogen.application.conversion_config import Epub3ExportConfig, SaveConfig
from abogen.application.conversion_ports import ConversionCancelled
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.conversion_service import run_conversion
from abogen.application.events import EventBus, EventEnvelope, ModelDownloadEvent
from abogen.application.model_manager import ModelManager
from abogen.bootstrap import bootstrap_process
from abogen.domain.config_types import SubtitleConfig
from abogen.domain.enums import Language, OutputFormat, SaveMode, SubtitleFormat, SubtitleMode
from abogen.utils import setup_console_logging

_SUBCOMMANDS = frozenset({"desktop", "web", "serve", "convert", "models"})
_LEGACY_LANG_ALIASES = {
    "a": "en-US",
    "b": "en-GB",
    "e": "es",
    "f": "fr",
    "h": "hi",
    "i": "it",
    "j": "ja",
    "p": "pt-BR",
    "z": "zh",
}


class _ConsoleConversionEvents:
    """ConversionEvents adapter writing logs and progress to stdout/stderr."""

    def __init__(self) -> None:
        self._cancelled = False
        self._last_pct = -1

    def cancel(self) -> None:
        self._cancelled = True

    def log(self, message: str, level: str = "info") -> None:
        stream = sys.stderr if level in ("warning", "error") else sys.stdout
        print(f"[{level}] {message}", file=stream, flush=True)

    def progress(self, pct: int, etr: str) -> None:
        pct_i = int(pct)
        if pct_i != self._last_pct:
            self._last_pct = pct_i
            suffix = f" ({etr})" if etr else ""
            print(f"Progress: {pct_i}%{suffix}", flush=True)

    def check_cancelled(self) -> None:
        if self._cancelled:
            raise ConversionCancelled("Conversion cancelled by user")


def _parse_language(raw: str) -> Language:
    cleaned = raw.strip()
    mapped = _LEGACY_LANG_ALIASES.get(cleaned.lower(), cleaned)
    return Language.from_str(mapped)


def _run_convert_command(
    args: argparse.Namespace,
    *,
    conversion_runner: Optional[Callable[[ConversionRequest, Any], ConversionResult]] = None,
) -> int:
    bootstrap_process()
    setup_console_logging()
    runner = conversion_runner or run_conversion

    input_path = Path(args.input_file).expanduser().resolve()
    if not input_path.is_file():
        print(f"Error: Input file not found: {input_path}", file=sys.stderr)
        return 1

    provider = (args.provider or "kokoro").strip().lower()
    voice = args.voice or ("af_heart" if provider == "kokoro" else "M1")
    output_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else None
    save_mode = SaveMode.CUSTOM_FOLDER if output_dir is not None else SaveMode.SAVE_NEXT_TO_INPUT

    try:
        request = ConversionRequest(
            source_path=input_path,
            original_filename=input_path.name,
            tts_provider=provider,
            language=_parse_language(args.language),
            voice=voice,
            speed=float(args.speed),
            use_gpu=not bool(args.no_gpu),
            output_format=OutputFormat.from_str(args.format),
            subtitle=SubtitleConfig(
                mode=SubtitleMode.from_str(args.subtitle_mode),
                format=SubtitleFormat.from_str(args.subtitle_format),
            ),
            save=SaveConfig(
                mode=save_mode,
                output_folder=output_dir,
            ),
            epub3_export=Epub3ExportConfig() if args.epub3 else None,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    events = _ConsoleConversionEvents()
    try:
        result = runner(request, events)
    except KeyboardInterrupt:
        events.cancel()
        print("\nConversion cancelled.", file=sys.stderr)
        return 130
    except ConversionCancelled:
        print("Conversion cancelled.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Error: Conversion failed: {exc}", file=sys.stderr)
        return 1

    if result.audio_path:
        print(f"Audio: {result.audio_path}")
    for sub in result.subtitle_paths:
        print(f"Subtitle: {sub}")
    for ch in result.chapter_paths:
        print(f"Chapter: {ch}")
    if result.epub_path:
        print(f"EPUB3: {result.epub_path}")
    return 0


def _run_models_command(
    args: argparse.Namespace,
    *,
    manager_factory: Optional[Callable[[EventBus], ModelManager]] = None,
) -> int:
    bootstrap_process()
    setup_console_logging()
    bus = EventBus()
    manager = manager_factory(bus) if manager_factory is not None else ModelManager(bus)

    action = args.models_action or "status"
    if action == "status":
        summary = manager.get_status()
        if args.json:
            print(json.dumps(summary.to_dict(), indent=2))
        else:
            def _count(items):
                done = sum(1 for i in items if i.installed)
                return f"{done}/{len(items)} installed"

            print(f"All installed: {'yes' if summary.all_installed else 'no'}")
            print(f"Kokoro model:  {_count(summary.kokoro_model)}")
            print(f"Kokoro voices: {_count(summary.kokoro_voices)}")
            print(f"spaCy models:  {_count(summary.spacy_models)}")
        return 0

    if action == "download":
        def _on_event(env: EventEnvelope) -> None:
            ev = env.event
            if isinstance(ev, ModelDownloadEvent):
                pct = f" ({int(ev.progress * 100)}%)" if ev.progress is not None else ""
                print(f"[{ev.category}:{ev.status}]{pct} {ev.message}", flush=True)

        unsubscribe = bus.subscribe(_on_event)
        try:
            categories = args.categories or ["model", "voices", "spacy"]
            if not manager.start_download(categories=categories):
                print("Model download already in progress.", file=sys.stderr)
                return 1
            manager.wait()
        except KeyboardInterrupt:
            manager.cancel()
            manager.wait(timeout=5.0)
            return 130
        finally:
            unsubscribe()
        return 0

    print(f"Unknown models action: {action}", file=sys.stderr)
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="abogen-cli",
        description="Unified Abogen command-line tool for desktop, web server, conversion, and models.",
        epilog=(
            "Examples:\n"
            "  abogen-cli                          Open the desktop UI\n"
            "  abogen-cli book.epub                Open a book directly in Studio\n"
            "  abogen-cli convert book.epub        Convert headlessly in terminal\n"
            "  abogen-cli web --host 0.0.0.0       Run standalone server for LAN/Docker\n"
            "  abogen-cli models status            Inspect cached voices & models"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command")

    # desktop
    p_desktop = sub.add_parser("desktop", help="Open the unified Abogen desktop app (default)")
    p_desktop.add_argument(
        "--window",
        "--host",
        dest="host",
        choices=("auto", "webview", "app", "browser"),
        default=None,
        help="Window host mode: auto, webview, app, or browser",
    )
    p_desktop.add_argument(
        "--port",
        type=int,
        default=None,
        help=f"Local loopback port (default: {DEFAULT_WEB_PORT} or $ABOGEN_PORT)",
    )
    p_desktop.add_argument("--no-browser", action="store_true", help="Do not auto-open browser tab")
    p_desktop.add_argument("-v", "--verbose", action="store_true", help="Verbose terminal logs")
    p_desktop.add_argument("files", nargs="*", help="Optional files to open in Studio")

    # web / serve
    for name in ("web", "serve"):
        p_web = sub.add_parser(name, help="Start the standalone Abogen HTTP/SPA server")
        p_web.add_argument("--host", default=os.environ.get("ABOGEN_HOST", "127.0.0.1"), help="Bind address")
        p_web.add_argument(
            "--port",
            type=int,
            default=None,
            help=f"Port number (default: $ABOGEN_PORT, saved setting, or {DEFAULT_WEB_PORT})",
        )
        p_web.add_argument("--no-host-check", action="store_true", help="Disable HTTP Host header check")
        p_web.add_argument("--auth-token", default=None, help="Browser sign-in token (default: $ABOGEN_AUTH_TOKEN)")
        p_web.add_argument("--no-auth", action="store_true", help="Explicitly disable token sign-in (required for non-loopback binds without a token)")
        p_web.add_argument("--auth-token-file", default=None, help="Read the sign-in token from this file")
        p_web.add_argument("--random-auth-token", action="store_true", help="Generate and reuse a persisted sign-in token from the settings directory")
        p_web.add_argument("--no-loopback-auto-login", action="store_true", help="Require the sign-in token in every browser, including same-machine ones")
        p_web.add_argument("-v", "--verbose", action="store_true", help="Verbose terminal logs")

    # convert
    p_conv = sub.add_parser("convert", help="Convert a book, document, or subtitle file headlessly")
    p_conv.add_argument("input_file", help="Input .epub, .pdf, .txt, .md, .srt, .ass, or .vtt file")
    p_conv.add_argument(
        "--model",
        "--provider",
        dest="provider",
        default="kokoro",
        help="AI TTS model/provider ID (e.g. kokoro, supertonic; default: kokoro)",
    )
    p_conv.add_argument("--voice", default=None, help="Voice ID or formula (default: af_heart / M1)")
    p_conv.add_argument("--language", default="en-US", help="Language code, e.g. en-US, en-GB, es (default: en-US)")
    p_conv.add_argument(
        "--format",
        default="m4b",
        choices=("wav", "flac", "mp3", "opus", "m4b"),
        help="Output audio format (default: m4b)",
    )
    p_conv.add_argument("--speed", type=float, default=1.0, help="Speech speed 0.5-3.0 (default: 1.0)")
    p_conv.add_argument("--subtitle-mode", default="Disabled", help="Subtitle mode (default: Disabled)")
    p_conv.add_argument(
        "--subtitle-format",
        default="srt",
        choices=("srt", "ass", "vtt"),
        help="Subtitle format (default: srt)",
    )
    p_conv.add_argument("--output-dir", default=None, help="Custom output folder (default: next to input)")
    p_conv.add_argument("--no-gpu", action="store_true", help="Force CPU execution")
    p_conv.add_argument("--epub3", action="store_true", help="Also generate synchronized EPUB3 archive")

    # models
    p_models = sub.add_parser("models", help="Inspect or download offline TTS and spaCy models")
    p_models.add_argument("models_action", nargs="?", choices=("status", "download"), default="status")
    p_models.add_argument(
        "--categories",
        nargs="*",
        choices=("model", "voices", "spacy"),
        default=None,
        help="Categories to download (default: all)",
    )
    p_models.add_argument("--json", action="store_true", help="Print model status as JSON")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)

    # Preserve convenience `abogen-cli` / `abogen-cli book.epub` desktop behavior.
    if not raw_args:
        return launch_desktop()
    if raw_args[0] not in _SUBCOMMANDS and not raw_args[0].startswith("-"):
        return launch_desktop(files=raw_args)

    parser = build_parser()
    args = parser.parse_args(raw_args)

    if args.command == "desktop":
        return launch_desktop(
            files=args.files,
            host_pref=args.host,
            port=args.port,
            open_browser=not args.no_browser,
            verbose=bool(args.verbose),
        )
    if args.command in ("web", "serve"):
        try:
            run_http_server(
                host=args.host,
                port=args.port,
                enforce_host=not args.no_host_check,
                verbose=bool(args.verbose),
                auth_token=args.auth_token,
                auth_token_file=args.auth_token_file,
                random_auth_token=bool(args.random_auth_token),
                disable_auth=bool(args.no_auth),
                loopback_auto_login=(
                    False if args.no_loopback_auto_login else None
                ),
            )
        except (RuntimeError, ValueError) as exc:
            print(f"Failed to start Abogen web server: {exc}", file=sys.stderr)
            return 1
        return 0
    if args.command == "convert":
        return _run_convert_command(args)
    if args.command == "models":
        return _run_models_command(args)

    parser.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())


__all__ = ["build_parser", "main"]
