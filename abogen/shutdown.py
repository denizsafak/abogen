"""Graceful shutdown - process-level hooks and orchestration.

Responsibilities:
- Install atexit/signal/excepthook/Qt hooks
- Restore sleep prevention
- Terminate child processes (ffmpeg, worker processes, etc.)
- Delegate GPU/engine/UI cleanup to application.cleanup

App-layer cleanup (GPU, engines, UI callbacks) lives in application/cleanup.py.
Per-conversion cleanup lives in run_conversion() finally block.

Every trigger funnels through the single ``_run_cleanups`` path, which is
idempotent: the first caller runs the hooks, later callers return immediately.
"""

from __future__ import annotations

import atexit
import logging
import os
import signal
import sys
import time
from typing import Callable, Optional

_log = logging.getLogger("abogen.shutdown")

_CLEANUP_FUNCS: list[Callable[[], None]] = []
_EXECUTED = False
_ORIGINAL_EXCEPTHOOK: Optional[Callable] = None
_EXCEPTHOOK_INSTALLED = False
_TRACKED_CHILD_PIDS: set[int] = set()


def register_cleanup(fn: Callable[[], None]) -> None:
    """Register a cleanup function to run on shutdown."""
    _CLEANUP_FUNCS.append(fn)


def _run_cleanups() -> None:
    global _EXECUTED
    if _EXECUTED:
        return
    _EXECUTED = True
    _log.info("Shutdown: starting %d cleanup hook(s)", len(_CLEANUP_FUNCS))
    for fn in _CLEANUP_FUNCS:
        start = time.perf_counter()
        try:
            fn()
        except Exception:
            pass
        _log.info(
            "Shutdown: %s done in %.2fs", fn.__name__, time.perf_counter() - start
        )
    _log.info("Shutdown: all cleanups finished")


# ---- Process-level cleanup functions ----


def _restore_sleep() -> None:
    """Restore system sleep prevention (caffeinate/systemd-inhibit/Windows)."""
    try:
        from abogen.utils import prevent_sleep_end
        prevent_sleep_end()
    except Exception:
        pass


def _child_pids_from_proc() -> list[int]:
    """Enumerate direct children through /proc (no psutil required)."""
    children: list[int] = []
    if not sys.platform.startswith("linux"):
        return children
    me = os.getpid()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return children
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", "r", encoding="utf-8", errors="replace") as handle:
                stat = handle.read()
        except OSError:
            continue
        # Field 2 (comm) may contain spaces and parentheses, so split after it.
        try:
            fields = stat.rsplit(")", 1)[1].split()
        except IndexError:
            continue
        if len(fields) < 2:
            continue
        try:
            if int(fields[1]) == me:
                children.append(int(entry))
        except ValueError:
            continue
    return children


def _terminate_pids(pids: list[int]) -> None:
    alive = [pid for pid in pids if pid != os.getpid()]
    for pid in alive:
        try:
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
    deadline = time.perf_counter() + 3.0
    while time.perf_counter() < deadline:
        remaining = []
        for pid in alive:
            try:
                reaped, _status = os.waitpid(pid, os.WNOHANG)
                if reaped == pid:
                    continue
            except (ChildProcessError, OSError):
                pass
            try:
                os.kill(pid, 0)
            except OSError:
                continue
            remaining.append(pid)
        if not remaining:
            return
        alive = remaining
        time.sleep(0.05)
    for pid in alive:
        try:
            os.kill(pid, signal.SIGKILL)
        except Exception:
            pass


def _terminate_with_psutil() -> bool:
    try:
        import psutil
    except Exception:
        return False

    try:
        current = psutil.Process()
        children = current.children(recursive=True)
        for child in children:
            try:
                child.terminate()
            except Exception:
                pass
        gone, alive = psutil.wait_procs(children, timeout=3)
        for proc in alive:
            try:
                proc.kill()
            except Exception:
                pass
        return True
    except Exception:
        # psutil is installed but could not enumerate children: let the
        # /proc fallback have a try as well.
        return False


def _unload_residency_workers() -> None:
    """Fallback: ask the residency manager to drop everything it owns."""
    try:
        from abogen.application.cleanup import unload_residency_models
    except Exception:
        return
    unload_residency_models()


def _terminate_subprocesses() -> None:
    """Terminate all child processes (ffmpeg, engine workers, etc.).

    Uses psutil when it is installed and falls back to tracked PIDs plus a
    /proc scan, so a worker can never outlive the main process just because
    psutil is missing.
    """
    used_psutil = _terminate_with_psutil()
    if used_psutil:
        # psutil already covered every child, tracked ones included.
        _TRACKED_CHILD_PIDS.clear()
        return
    pids = sorted(set(_TRACKED_CHILD_PIDS) | set(_child_pids_from_proc()))
    if pids:
        _terminate_pids(pids)
    _TRACKED_CHILD_PIDS.clear()
    _unload_residency_workers()


def register_child_pid(pid: int) -> None:
    """Track a child process so shutdown can stop it without psutil."""
    try:
        _TRACKED_CHILD_PIDS.add(int(pid))
    except Exception:
        pass


def forget_child_pid(pid: int) -> None:
    """Stop tracking a child process that already exited."""
    try:
        _TRACKED_CHILD_PIDS.discard(int(pid))
    except Exception:
        pass


def _app_cleanup() -> None:
    """Delegate to application-layer cleanup (engines, GPU, UI callbacks)."""
    try:
        from abogen.application.cleanup import cleanup
        cleanup()
    except Exception:
        pass


# Register in execution order
register_cleanup(_app_cleanup)
register_cleanup(_restore_sleep)
register_cleanup(_terminate_subprocesses)


def register_shutdown() -> None:
    """Install process-wide shutdown hooks (atexit, signals, excepthook, Qt)."""
    if register_shutdown._registered:
        return
    register_shutdown._registered = True

    atexit.register(_run_cleanups)

    # POSIX signals
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _on_signal)
        except Exception:
            pass

    _install_excepthook()
    install_qt_hook()


def _running_under_pytest() -> bool:
    return "pytest" in sys.modules or "PYTEST_CURRENT_TEST" in os.environ


def _install_excepthook() -> None:
    """Route fatal unhandled exceptions through cleanup, then the old hook."""
    global _ORIGINAL_EXCEPTHOOK, _EXCEPTHOOK_INSTALLED
    if _EXCEPTHOOK_INSTALLED:
        return
    # Never hijack the test runner's exception reporting; cleanup stays
    # available there through the explicit request_shutdown() path.
    if _running_under_pytest():
        return
    _ORIGINAL_EXCEPTHOOK = sys.excepthook
    sys.excepthook = _on_unhandled_exception
    _EXCEPTHOOK_INSTALLED = True


def _on_unhandled_exception(exc_type, exc_value, exc_tb) -> None:
    """Run cleanups for any fatal exception, including KeyboardInterrupt."""
    try:
        name = getattr(exc_type, "__name__", "Exception")
        _log.error("Shutdown: unhandled %s, cleaning up", name)
        _run_cleanups()
    finally:
        original = _ORIGINAL_EXCEPTHOOK
        if original is not None and original is not sys.excepthook:
            original(exc_type, exc_value, exc_tb)
        else:
            sys.__excepthook__(exc_type, exc_value, exc_tb)


def install_qt_hook() -> None:
    """Connect Qt aboutToQuit to cleanup. Must run AFTER QApplication is created."""
    try:
        from PyQt6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None and not getattr(app, "_abogen_cleanup_connected", False):
            app.aboutToQuit.connect(_run_cleanups)
            app._abogen_cleanup_connected = True
            _log.info("Shutdown: Qt aboutToQuit hook connected")
    except Exception:
        pass


register_shutdown._registered = False


def _on_signal(signum: int, _frame) -> None:
    _log.info("Shutdown: signal %s received", signum)
    _run_cleanups()
    sys.exit(0)


def request_shutdown() -> None:
    """Programmatically trigger cleanup (e.g., from GUI closeEvent)."""
    _log.info("Shutdown: cleanup requested")
    _run_cleanups()


def reset_shutdown_for_tests() -> None:
    """Restore the module to its freshly-imported state (tests only)."""
    global _EXECUTED, _ORIGINAL_EXCEPTHOOK, _EXCEPTHOOK_INSTALLED
    if _EXCEPTHOOK_INSTALLED:
        restore = _ORIGINAL_EXCEPTHOOK
        if restore is not None and sys.excepthook is _on_unhandled_exception:
            sys.excepthook = restore
    _ORIGINAL_EXCEPTHOOK = None
    _EXCEPTHOOK_INSTALLED = False
    _EXECUTED = False
    _TRACKED_CHILD_PIDS.clear()
    _CLEANUP_FUNCS[:] = [
        _app_cleanup,
        _restore_sleep,
        _terminate_subprocesses,
    ]
    register_shutdown._registered = False


__all__ = [
    "register_shutdown",
    "install_qt_hook",
    "request_shutdown",
    "register_cleanup",
    "register_child_pid",
    "forget_child_pid",
    "reset_shutdown_for_tests",
]
