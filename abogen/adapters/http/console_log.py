"""Rich terminal logging, startup summary banner, and live EventBus mirror."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Callable, Dict, Optional, Sequence
from urllib.parse import urlsplit, urlunsplit

from abogen.application.events import EventBus, EventEnvelope
from abogen.constants import VERSION
from abogen.utils import console_handler, get_rich_console, setup_console_logging

_TOKEN_QUERY_RE = re.compile(r"([?&]t=)[^&\s\"']+")
_runtime_log = logging.getLogger("abogen.runtime")


class ScrubTokenAccessFilter(logging.Filter):
    """Redacts ``?t=<token>`` and ``&t=<token>`` from Uvicorn access logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str) and "t=" in record.msg:
                record.msg = _TOKEN_QUERY_RE.sub(r"\1<redacted>", record.msg)
            if record.args:
                if isinstance(record.args, tuple):
                    record.args = tuple(
                        _TOKEN_QUERY_RE.sub(r"\1<redacted>", arg)
                        if isinstance(arg, str) and "t=" in arg
                        else arg
                        for arg in record.args
                    )
        except Exception:
            pass
        return True


def _safe_display_url(raw_url: str) -> str:
    """Strip any launch token query parameters before printing a URL."""
    parts = urlsplit(raw_url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", "", ""))


def configure_server_logging(*, level: int = logging.INFO, verbose: bool = False) -> None:
    """Configure root, FastAPI, and Uvicorn loggers to use the shared Rich handler."""
    target_level = logging.DEBUG if verbose else level
    setup_console_logging(target_level)
    shared = console_handler()

    for name, logger_level in (
        ("uvicorn", target_level),
        ("uvicorn.error", target_level),
        ("uvicorn.access", logging.INFO if verbose else logging.WARNING),
    ):
        logger = logging.getLogger(name)
        logger.handlers = [shared]
        logger.setLevel(logger_level)
        logger.propagate = False

    abogen_logger = logging.getLogger("abogen")
    abogen_logger.handlers.clear()
    abogen_logger.setLevel(target_level)
    abogen_logger.propagate = True

    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(flt, ScrubTokenAccessFilter) for flt in access_logger.filters):
        access_logger.addFilter(ScrubTokenAccessFilter())


def print_startup_banner(
    *,
    mode: str,
    host_shell: Optional[str],
    url: str,
    device: str,
    providers: Sequence[str],
    outputs_dir: Path,
    settings_dir: Path,
) -> None:
    """Render a concise Rich startup panel (falls back to plain logging)."""
    safe_url = _safe_display_url(url)
    provider_text = ", ".join(providers) if providers else "none detected"
    shell_text = f"{mode} ({host_shell})" if host_shell else mode
    console = get_rich_console()

    if console is not None:
        try:
            from rich.panel import Panel
            from rich.table import Table

            table = Table.grid(padding=(0, 2))
            table.add_column(style="bold dim", justify="right")
            table.add_column()
            table.add_row("Mode", shell_text)
            table.add_row("URL", f"[underline cyan]{safe_url}[/underline cyan]")
            table.add_row("Compute", device)
            table.add_row("AI Models", provider_text)
            table.add_row("Outputs", str(outputs_dir))
            table.add_row("Config", str(settings_dir))

            console.print(
                Panel(
                    table,
                    title=f"[bold]abogen v{VERSION}[/bold]",
                    subtitle="[dim]Live logs stream here · Press Ctrl+C to stop[/dim]",
                    border_style="bright_black",
                    padding=(0, 1),
                )
            )
            return
        except Exception:
            pass

    _runtime_log.info(
        "abogen v%s started | mode=%s | url=%s | compute=%s | providers=%s | outputs=%s",
        VERSION,
        shell_text,
        safe_url,
        device,
        provider_text,
        outputs_dir,
    )


def print_cli_error(title: str, message: str, hint: Optional[str] = None) -> None:
    """Print an actionable CLI error block without raw tracebacks."""
    console = get_rich_console()
    if console is not None:
        try:
            from rich.panel import Panel

            body = f"[bold red]{message}[/bold red]"
            if hint:
                body += f"\n\n[dim]{hint}[/dim]"
            console.print(Panel(body, title=f"[red]{title}[/red]", border_style="red", padding=(0, 1)))
            return
        except Exception:
            pass

    logging.getLogger("abogen").error("%s: %s%s", title, message, f" ({hint})" if hint else "")


def attach_event_bus_logger(event_bus: EventBus) -> Callable[[], None]:
    """Subscribe to core ``EventBus`` and stream job/model events to terminal logging."""
    last_milestone: Dict[str, int] = {}
    activity_states: Dict[str, str] = {}
    logged_activity_kinds = {
        "model_download",
        "runtime_install",
        "runtime_repair",
        "huggingface",
    }

    def _on_event(env: EventEnvelope) -> None:
        ev_type = env.type
        data = env.data or {}
        job_id = env.job_id or ""
        short_id = job_id[:8]

        if ev_type == "job.status":
            status = str(data.get("status") or "")
            if status in {"completed", "failed", "cancelled"} and job_id:
                last_milestone.pop(job_id, None)
            if status == "failed":
                _runtime_log.error("Job [%s] failed: %s", short_id, data.get("error") or "Unknown error")
            elif status == "cancelled":
                _runtime_log.warning("Job [%s] cancelled", short_id)
            elif status == "running":
                _runtime_log.info("Job [%s] started", short_id)
            elif status == "completed":
                _runtime_log.info("Job [%s] completed", short_id)
            else:
                _runtime_log.debug("Job [%s] status -> %s", short_id, status)
            return

        if ev_type == "job.chapter":
            ch_idx = int(data.get("chapter_index") or 0)
            total_ch = max(1, int(data.get("total_chapters") or 1))
            title = str(data.get("title") or "")
            _runtime_log.debug("Job [%s] chapter %d/%d: %s", short_id, ch_idx + 1, total_ch, title)
            return

        if ev_type == "job.log":
            lvl = str(data.get("level") or "info").lower()
            msg = str(data.get("message") or "")
            # Job logs can carry book text previews (title intro, chunk
            # previews). Keep them on the console, never in the persistent
            # file log.
            console_only = {"abogen_console_only": True}
            if lvl == "error":
                _runtime_log.error("Job [%s] %s", short_id, msg, extra=console_only)
            elif lvl == "warning":
                _runtime_log.warning("Job [%s] %s", short_id, msg, extra=console_only)
            else:
                _runtime_log.debug("Job [%s] %s", short_id, msg, extra=console_only)
            return

        if ev_type == "job.progress":
            pct = int(data.get("percent") or 0)
            bucket = (pct // 10) * 10
            prev = last_milestone.get(job_id, -1)
            if bucket > prev or pct >= 100:
                if job_id:
                    last_milestone[job_id] = bucket
                etr = str(data.get("etr") or "")
                etr_part = f" (ETR {etr})" if etr else ""
                _runtime_log.debug("Job [%s] progress: %d%%%s", short_id, pct, etr_part)
            return

        if ev_type == "job.artifact":
            _runtime_log.debug("Job [%s] saved %s -> %s", short_id, data.get("kind"), data.get("path"))
            return

        if ev_type == "model.progress":
            category = str(data.get("category") or "model")
            status = str(data.get("status") or "")
            message = str(data.get("message") or "")
            raw_prog = data.get("progress")
            pct = f" ({int(float(raw_prog) * 100)}%)" if raw_prog is not None else ""
            if status.lower() in {"warning", "error", "failed"}:
                _runtime_log.warning("Models [%s:%s]%s %s", category, status, pct, message)
            elif status.lower() in {"completed", "downloaded", "cancelled"}:
                _runtime_log.info("Models [%s:%s]%s %s", category, status, pct, message)
            else:
                _runtime_log.debug("Models [%s:%s]%s %s", category, status, pct, message)
            return

        if ev_type == "activity.changed":
            activity_id = str(data.get("activity_id") or "")
            kind = str(data.get("kind") or "")
            state = str(data.get("state") or "")
            title = str(data.get("title") or kind or "task")
            if kind not in logged_activity_kinds or not activity_id:
                return
            previous = activity_states.get(activity_id)
            if state == previous:
                return
            activity_states[activity_id] = state
            if state == "failed":
                _runtime_log.error("Models [%s] failed: %s", kind, title)
            elif state == "needs_attention":
                _runtime_log.warning("Models [%s] needs attention: %s", kind, title)
            elif state == "cancelled":
                _runtime_log.warning("Models [%s] cancelled: %s", kind, title)
            elif state == "paused":
                _runtime_log.info("Models [%s] paused: %s", kind, title)
            elif state == "completed":
                _runtime_log.info("Models [%s] completed: %s", kind, title)
            elif state == "queued":
                _runtime_log.info("Models [%s] queued: %s", kind, title)
            elif state == "running":
                _runtime_log.info("Models [%s] started: %s", kind, title)
            return

    return event_bus.subscribe(_on_event)


__all__ = [
    "ScrubTokenAccessFilter",
    "attach_event_bus_logger",
    "configure_server_logging",
    "print_cli_error",
    "print_startup_banner",
]
