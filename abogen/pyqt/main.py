import logging
import os
import sys
import platform

# Initialise global shutdown handling, Windows torch DLL preload, HF/accelerator env.
from abogen import shutdown  # noqa: F401
from abogen.bootstrap import bootstrap_process

bootstrap_process()

from abogen.utils import get_resource_path, setup_console_logging, timed_log  # noqa: E402

_log = logging.getLogger("abogen.startup")
setup_console_logging()


# Qt platform plugin detection (fixes #59)
with timed_log("Qt platform plugin detection", logger=_log):
    try:
        from PyQt6.QtCore import QLibraryInfo

        # Get the path to the plugins directory
        plugins = QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)

        # Normalize path to use the OS-native separators and absolute path
        platform_dir = os.path.normpath(os.path.join(plugins, "platforms"))

        # Ensure we work with an absolute path for clarity
        platform_dir = os.path.abspath(platform_dir)

        if os.path.isdir(platform_dir):
            os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = platform_dir
            _log.info("QT_QPA_PLATFORM_PLUGIN_PATH set to: %s", platform_dir)
        else:
            _log.warning("PyQt6 platform plugins not found at %s", platform_dir)
    except ImportError:
        _log.warning("PyQt6 not installed.")


# Pre-load "libxcb-cursor" on Linux (fixes #101)
if platform.system() == "Linux":
    with timed_log("libxcb-cursor preload (Linux)", logger=_log):
        arch = platform.machine().lower()
        lib_filename = {"x86_64": "libxcb-cursor-amd64.so.0", "amd64": "libxcb-cursor-amd64.so.0", "aarch64": "libxcb-cursor-arm64.so.0", "arm64": "libxcb-cursor-arm64.so.0"}.get(arch)
        if lib_filename:
            import ctypes
            try:
                # Try to load the system libxcb-cursor.so.0 first
                ctypes.CDLL('libxcb-cursor.so.0', mode=ctypes.RTLD_GLOBAL)
            except OSError:
                # System lib not available, load the bundled version
                lib_path = get_resource_path('abogen.libs', lib_filename)
                if lib_path:
                    try:
                        ctypes.CDLL(lib_path, mode=ctypes.RTLD_GLOBAL)
                    except OSError:
                        # If it fails (e.g. wrong glibc version on very old systems),
                        # we simply ignore it and hope the system has the library.
                        pass


# Set application ID for Windows taskbar icon
if platform.system() == "Windows":
    with timed_log("Windows AppUserModelID", logger=_log):
        try:
            from abogen.constants import PROGRAM_NAME, VERSION
            import ctypes

            app_id = f"{PROGRAM_NAME}.{VERSION}"
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        except Exception as e:
            _log.warning("Failed to set AppUserModelID: %s", e)

_PYQT_IMPORT_ERROR: ImportError | None = None
QApplication = None
QIcon = None
abogen = None

def _noop_message_handler(*_args, **_kwargs):
    return None

qInstallMessageHandler = _noop_message_handler
QtMsgType = None

try:
    with timed_log("PyQt6 imports", logger=_log):
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtGui import QIcon
        from PyQt6.QtCore import (
            QLibraryInfo,
            qInstallMessageHandler,
            QtMsgType,
        )

    # Add the directory to Python path
    sys.path.insert(0, os.path.join(os.path.dirname(__file__)))

    with timed_log("GUI module import (abogen.pyqt.gui)", logger=_log):
        from abogen.pyqt.gui import abogen
        from abogen.constants import PROGRAM_NAME, VERSION
except ImportError as exc:
    _PYQT_IMPORT_ERROR = exc


# Custom message handler to filter out specific Qt warnings
def qt_message_handler(mode, context, message):
    # In PyQt6, the mode is an enum, so we compare with the enum members
    if "Wayland does not support QWindow::requestActivate()" in message:
        return  # Suppress this specific message
    if "setGrabPopup called with a parent, QtWaylandClient" in message:
        return
    if "Failed to register with host portal" in message:
        return

    if QtMsgType is not None:
        if mode == QtMsgType.QtWarningMsg:
            print(f"Qt Warning: {message}")
        elif mode == QtMsgType.QtCriticalMsg:
            print(f"Qt Critical: {message}")
        elif mode == QtMsgType.QtFatalMsg:
            print(f"Qt Fatal: {message}")
        elif mode == QtMsgType.QtInfoMsg:
            print(f"Qt Info: {message}")


# Install the custom message handler if Qt is available
if _PYQT_IMPORT_ERROR is None:
    qInstallMessageHandler(qt_message_handler)

    # Handle Wayland on Linux GNOME
    if platform.system() == "Linux":
        xdg_session = os.environ.get("XDG_SESSION_TYPE", "").lower()
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        if (
            "gnome" in desktop
            and xdg_session == "wayland"
            and "QT_QPA_PLATFORM" not in os.environ
        ):
            os.environ["QT_QPA_PLATFORM"] = "wayland"


def main():
    """Main entry point for legacy PyQt6 GUI (abogen-pyqt)."""
    if _PYQT_IMPORT_ERROR is not None or QApplication is None or abogen is None:
        print(
            "Legacy PyQt6 UI requires optional dependencies. "
            "Install with: pip install 'abogen[pyqt]'",
            file=sys.stderr,
        )
        sys.exit(1)
    with timed_log("QApplication creation", logger=_log):
        app = QApplication(sys.argv)

    # Qt shutdown hook must be connected AFTER QApplication exists
    shutdown.install_qt_hook()

    # Set application icon using get_resource_path from utils
    icon_path = get_resource_path("abogen.assets", "icon.ico")
    if icon_path:
        app.setWindowIcon(QIcon(icon_path))

    # Set the .desktop name on Linux
    if platform.system() == "Linux":
        try:
            app.setDesktopFileName("abogen")
        except AttributeError:
            pass

    with timed_log("main window construction", logger=_log):
        ex = abogen()
    with timed_log("window show", logger=_log):
        ex.show()
    _log.info("App startup complete. Showing window.")
    rc = app.exec()
    # Restore the default Qt message handler BEFORE interpreter shutdown.
    # A Python message handler invoked during Qt teardown segfaults (SIGSEGV).
    qInstallMessageHandler(None)
    sys.exit(rc)


if __name__ == "__main__":
    main()