"""Pluggable desktop window hosts: PyWebView, Chromium --app, and Browser fallback."""

from __future__ import annotations

import importlib.util
import inspect
import logging
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Callable, List, Optional, Protocol

from abogen.utils import get_user_cache_path

_log = logging.getLogger("abogen.desktop")


class DesktopHost(Protocol):
    """Protocol implemented by pluggable desktop UI shells."""

    host_name: str

    def start(
        self,
        url: str,
        *,
        title: str,
        has_active_jobs: Callable[[], bool],
        shutdown_event: threading.Event,
        on_close: Optional[Callable[[], None]] = None,
    ) -> None:
        """Start the host window/process and block until it exits."""

    def close(self) -> None:
        """Request closing the host window/process."""


def find_chromium_binary(system_name: Optional[str] = None) -> Optional[str]:
    """Locate an installed Chromium-family browser executable if available."""
    sys_name = system_name or platform.system()

    if sys_name == "Windows":
        for exe in ("msedge", "chrome", "chromium", "brave"):
            found = shutil.which(exe)
            if found:
                return found
        env_dirs = [
            os.environ.get("PROGRAMFILES", ""),
            os.environ.get("PROGRAMFILES(X86)", ""),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rel_candidates = [
            Path("Microsoft") / "Edge" / "Application" / "msedge.exe",
            Path("Google") / "Chrome" / "Application" / "chrome.exe",
            Path("BraveSoftware") / "Brave-Browser" / "Application" / "brave.exe",
            Path("Chromium") / "Application" / "chromium.exe",
        ]
        for base in env_dirs:
            if not base:
                continue
            for rel in rel_candidates:
                candidate = Path(base) / rel
                if candidate.is_file():
                    return str(candidate)
        return None

    if sys_name == "Darwin":
        mac_candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
        for candidate in mac_candidates:
            if Path(candidate).is_file():
                return candidate
        for exe in ("google-chrome", "chromium", "microsoft-edge"):
            found = shutil.which(exe)
            if found:
                return found
        return None

    for exe in (
        "chromium",
        "chromium-browser",
        "google-chrome",
        "google-chrome-stable",
        "microsoft-edge",
        "brave-browser",
    ):
        found = shutil.which(exe)
        if found:
            return found
    return None


def _has_module(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except Exception:
        return False


def detect_webview_gui_backend(platform_name: Optional[str] = None) -> Optional[str]:
    """Select the native WebView GUI toolkit for the current platform."""
    plat = (platform_name or sys.platform).lower()
    if not plat.startswith("linux"):
        return None
    if _has_module("PyQt6.QtWebEngineWidgets") and _has_module("qtpy"):
        return "qt"
    if _has_module("gi"):
        return "gtk"
    return None


def diagnose_webview_support(platform_name: Optional[str] = None) -> tuple[bool, str]:
    """Return ``(is_supported, human_reason)`` for PyWebView launch readiness."""
    if not _has_module("webview"):
        return (
            False,
            "pywebview is not installed. Install native window support with: pip install 'abogen[desktop]'",
        )
    plat = (platform_name or sys.platform).lower()
    if plat.startswith("linux"):
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return (
                False,
                "No graphical display detected (DISPLAY and WAYLAND_DISPLAY are unset). Use '--window browser' or 'abogen-web'.",
            )
        backend = detect_webview_gui_backend(plat)
        if backend is None:
            return (
                False,
                "pywebview requires a WebView renderer on Linux (PyQt6-WebEngine + qtpy, or PyGObject/WebKitGTK). Install with: pip install 'abogen[desktop]'",
            )
        return True, f"Native WebView ready ({backend})"
    return True, "Native WebView ready"


def is_pywebview_available(platform_name: Optional[str] = None) -> bool:
    """Return True when ``pywebview`` and its platform renderer are available."""
    ok, _ = diagnose_webview_support(platform_name)
    return ok


def _terminate_process(proc: Optional[subprocess.Popen[Any]]) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=3.0)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


class BrowserAppHost:
    """Zero-dependency host using Chromium ``--app=`` mode or the system browser."""

    def __init__(
        self,
        *,
        browser_only: bool = False,
        open_browser: bool = True,
        chromium_binary: Optional[str] = None,
    ) -> None:
        self._browser_only = browser_only
        self._open_browser = open_browser
        self._chromium_binary = (
            chromium_binary
            if chromium_binary is not None
            else (None if browser_only else find_chromium_binary())
        )
        self._proc: Optional[subprocess.Popen[Any]] = None
        self._shutdown_event: Optional[threading.Event] = None

    @property
    def host_name(self) -> str:
        if self._browser_only or not self._chromium_binary:
            return "browser"
        return "app"

    def start(
        self,
        url: str,
        *,
        title: str,
        has_active_jobs: Callable[[], bool],
        shutdown_event: threading.Event,
        on_close: Optional[Callable[[], None]] = None,
    ) -> None:
        del title, has_active_jobs
        self._shutdown_event = shutdown_event
        try:
            if not self._browser_only and self._chromium_binary:
                profile_dir = Path(get_user_cache_path("app-profile"))
                profile_dir.mkdir(parents=True, exist_ok=True)
                cmd = [
                    self._chromium_binary,
                    f"--app={url}",
                    f"--user-data-dir={profile_dir}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--window-size=1280,860",
                ]
                _log.info("Opening standalone app window via %s", self._chromium_binary)
                start_time = time.monotonic()
                try:
                    self._proc = subprocess.Popen(cmd)
                except OSError as exc:
                    _log.warning("Failed to launch Chromium app mode (%s); falling back to browser", exc)
                    self._proc = None
                if self._proc is not None:
                    while self._proc.poll() is None and not shutdown_event.is_set():
                        try:
                            time.sleep(0.2)
                        except KeyboardInterrupt:
                            shutdown_event.set()
                            break
                    if (
                        self._proc.poll() == 0
                        and (time.monotonic() - start_time) < 1.5
                        and not shutdown_event.is_set()
                    ):
                        _log.info("Browser handed off window to existing session; keeping backend running.")
                        try:
                            while not shutdown_event.wait(timeout=0.5):
                                pass
                        except KeyboardInterrupt:
                            shutdown_event.set()
                    if shutdown_event.is_set():
                        _terminate_process(self._proc)
                    return

            if not self._browser_only and not self._chromium_binary:
                _log.info("No Chromium browser found for app mode; opening default system browser instead.")
            if self._open_browser:
                _log.info("Opening Abogen in your default web browser...")
                webbrowser.open(url)
            try:
                while not shutdown_event.wait(timeout=0.5):
                    pass
            except KeyboardInterrupt:
                shutdown_event.set()
        finally:
            _terminate_process(self._proc)
            self._proc = None
            if on_close is not None:
                on_close()

    def close(self) -> None:
        if self._shutdown_event is not None:
            self._shutdown_event.set()
        _terminate_process(self._proc)


class _PyWebViewApi:
    """JS API exposed to the frontend inside PyWebView."""

    def __init__(self, webview_mod: Any) -> None:
        self._webview = webview_mod
        self.window: Any = None

    def pick_files(
        self,
        multiple: bool = False,
        accept: Optional[List[str]] = None,
    ) -> Optional[List[str]]:
        if self.window is None:
            return None
        dialog_enum = getattr(self._webview, "FileDialog", None)
        dialog_type = (
            getattr(dialog_enum, "OPEN", None)
            if dialog_enum is not None
            else getattr(self._webview, "OPEN_DIALOG", 10)
        )
        file_types: tuple[str, ...] = ()
        if accept:
            exts = ";".join(
                f"*{ext}" if ext.startswith(".") else f"*.{ext}"
                for ext in accept
                if isinstance(ext, str) and ext.strip()
            )
            if exts:
                file_types = (f"Supported Files ({exts})", "All Files (*.*)")
        kwargs: dict[str, Any] = {"allow_multiple": bool(multiple)}
        if file_types:
            kwargs["file_types"] = file_types
        result = self.window.create_file_dialog(dialog_type, **kwargs)
        if not result:
            return None
        return [str(p) for p in result]

    def pick_folder(self) -> Optional[str]:
        if self.window is None:
            return None
        dialog_enum = getattr(self._webview, "FileDialog", None)
        dialog_type = (
            getattr(dialog_enum, "FOLDER", None)
            if dialog_enum is not None
            else getattr(self._webview, "FOLDER_DIALOG", 20)
        )
        result = self.window.create_file_dialog(dialog_type)
        if not result:
            return None
        if isinstance(result, (list, tuple)):
            return str(result[0]) if result else None
        return str(result)


_WEBVIEW_BRIDGE_JS = """
(function() {
  window.__ABOGEN_BRIDGE__ = {
    host: "webview",
    pickFiles: function(opts) {
      if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.pick_files) {
        return Promise.resolve(null);
      }
      var multiple = Boolean(opts && opts.multiple);
      var accept = (opts && Array.isArray(opts.accept)) ? opts.accept : null;
      return window.pywebview.api.pick_files(multiple, accept);
    },
    pickFolder: function() {
      if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.pick_folder) {
        return Promise.resolve(null);
      }
      return window.pywebview.api.pick_folder();
    }
  };
})();
"""


class PyWebViewHost:
    """Native WebView shell powered by optional ``pywebview``."""

    host_name = "webview"

    def __init__(self) -> None:
        self._window: Any = None
        self._shutdown_event: Optional[threading.Event] = None

    def start(
        self,
        url: str,
        *,
        title: str,
        has_active_jobs: Callable[[], bool],
        shutdown_event: threading.Event,
        on_close: Optional[Callable[[], None]] = None,
    ) -> None:
        import webview  # Strictly lazy: pywebview is an optional desktop extra

        gui_backend = detect_webview_gui_backend()
        _log.info("Opening native WebView window%s...", f" ({gui_backend})" if gui_backend else "")

        self._shutdown_event = shutdown_event
        api = _PyWebViewApi(webview)
        window = webview.create_window(
            title,
            url,
            width=1280,
            height=860,
            min_size=(900, 620),
            js_api=api,
        )
        api.window = window
        self._window = window

        def _on_loaded() -> None:
            try:
                window.evaluate_js(_WEBVIEW_BRIDGE_JS)
            except Exception as exc:
                _log.debug("Failed to inject PyWebView bridge: %s", exc)

        def _on_closing() -> Optional[bool]:
            try:
                if has_active_jobs():
                    confirmed = window.create_confirmation_dialog(
                        "Active conversion in progress",
                        "A conversion is currently running. Quit anyway?",
                    )
                    if not confirmed:
                        return False
            except Exception:
                pass
            return True

        events = getattr(window, "events", None)
        if events is not None:
            if hasattr(events, "loaded"):
                events.loaded += _on_loaded
            if hasattr(events, "closing"):
                events.closing += _on_closing

        stop_watcher = threading.Event()

        def _watch_shutdown() -> None:
            while not stop_watcher.is_set():
                if shutdown_event.wait(timeout=0.25):
                    try:
                        window.destroy()
                    except Exception:
                        pass
                    return

        watcher = threading.Thread(target=_watch_shutdown, name="abogen-webview-shutdown", daemon=True)
        watcher.start()

        try:
            start_kwargs: dict[str, Any] = {"debug": False}
            if gui_backend is not None:
                try:
                    sig = inspect.signature(webview.start)
                    accepts_gui = "gui" in sig.parameters or any(
                        p.kind == inspect.Parameter.VAR_KEYWORD
                        for p in sig.parameters.values()
                    )
                    if accepts_gui:
                        start_kwargs["gui"] = gui_backend
                except (TypeError, ValueError):
                    pass
            webview.start(**start_kwargs)
        finally:
            stop_watcher.set()
            self._window = None
            if on_close is not None:
                on_close()

    def close(self) -> None:
        if self._shutdown_event is not None:
            self._shutdown_event.set()
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:
                pass


def select_desktop_host(
    preference: Optional[str] = None,
    *,
    open_browser: bool = True,
    platform_name: Optional[str] = None,
) -> DesktopHost:
    """Choose the appropriate desktop shell for the current platform and preference."""
    pref = (preference or os.environ.get("ABOGEN_DESKTOP_HOST") or "auto").strip().lower()
    plat = (platform_name or sys.platform).lower()

    if pref == "webview":
        if not is_pywebview_available(plat):
            ok, reason = diagnose_webview_support(plat)
            if ok:
                reason = (
                    "pywebview is not installed or display is unavailable. "
                    "Install with: pip install 'abogen[desktop]'"
                )
            raise RuntimeError(reason)
        return PyWebViewHost()
    if pref == "app":
        return BrowserAppHost(browser_only=False, open_browser=open_browser)
    if pref == "browser":
        return BrowserAppHost(browser_only=True, open_browser=open_browser)
    if pref == "auto":
        if plat in ("win32", "darwin") and is_pywebview_available(plat):
            return PyWebViewHost()
        return BrowserAppHost(browser_only=False, open_browser=open_browser)

    raise ValueError(
        f"Invalid desktop host preference {pref!r}; expected one of auto, webview, app, browser."
    )


__all__ = [
    "BrowserAppHost",
    "DesktopHost",
    "PyWebViewHost",
    "detect_webview_gui_backend",
    "diagnose_webview_support",
    "find_chromium_binary",
    "is_pywebview_available",
    "select_desktop_host",
]
