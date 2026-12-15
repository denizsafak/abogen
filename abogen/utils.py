import copy
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import warnings
import zipfile
from contextlib import contextmanager
from threading import Thread
from typing import Any, Dict, Optional, Tuple

from functools import lru_cache

from dotenv import dotenv_values, find_dotenv, load_dotenv

logger = logging.getLogger(__name__)


# An auto-discovered .env file in the current working directory is untrusted
# input: launching Abogen inside a downloaded folder must not be able to
# redirect plugins, settings, storage, bind host, auth, or filesystem roots.
# Explicit ABOGEN_ENV_FILE files are operator-controlled and load normally.
_SENSITIVE_AUTO_ENV_PREFIXES = (
    "ABOGEN_",
    "LD_",
    "DYLD_",
    "PYTHON",
    "XDG_",
)
_SENSITIVE_AUTO_ENV_KEYS = {
    "PATH",
    "HOME",
    "HF_HOME",
    "HF_HUB_CACHE",
    "TRANSFORMERS_CACHE",
    "TMPDIR",
    "TEMP",
    "TMP",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
    "SSL_CERT_FILE",
    "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE",
}


def _is_sensitive_auto_env_key(key: object) -> bool:
    name = str(key or "").strip().upper()
    if not name:
        return True
    if name in _SENSITIVE_AUTO_ENV_KEYS:
        return True
    return any(name.startswith(prefix) for prefix in _SENSITIVE_AUTO_ENV_PREFIXES)


def _load_environment() -> None:
    explicit_path = os.environ.get("ABOGEN_ENV_FILE")
    if explicit_path:
        load_dotenv(explicit_path, override=False)
        return
    dotenv_path = find_dotenv(usecwd=True)
    if dotenv_path:
        for key, value in (dotenv_values(dotenv_path) or {}).items():
            if value is None or _is_sensitive_auto_env_key(key):
                continue
            os.environ.setdefault(key, value)


_load_environment()

warnings.filterwarnings("ignore")

# --- Console log colorization via rich (mirrors AutoSubSync's approach) ---

try:  # rich is a declared dependency, but degrade gracefully if unavailable
    from rich.console import Console
    from rich.highlighter import NullHighlighter
    from rich.logging import RichHandler

    _RICH_AVAILABLE = True
except Exception:  # pragma: no cover - fallback to plain logging
    Console = None
    NullHighlighter = None
    RichHandler = None
    _RICH_AVAILABLE = False


def _console_supports_color() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    try:
        return bool(sys.stderr.isatty())
    except Exception:
        return False


_RICH_CONSOLE = None
if Console is not None:
    try:
        _RICH_CONSOLE = Console(stderr=True, no_color=not _console_supports_color())
    except Exception:  # pragma: no cover - defensive
        _RICH_CONSOLE = None


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

if RichHandler is not None:

    class RichConsoleHandler(RichHandler):
        """RichHandler with default settings, except raw ANSI escapes are
        stripped from messages first (werkzeug colorizes its own log lines
        when attached to a TTY; without this they render as literal "[36m"
        fragments)."""

        def emit(self, record):
            # Werkzeug logs its dev-server banner at INFO but hardcodes a
            # "WARNING: " prefix into the message text. Promote the record so
            # the level tag matches the content.
            try:
                message = _ANSI_ESCAPE_RE.sub("", record.getMessage())
            except Exception:  # pragma: no cover - defensive
                message = ""
            if record.levelno < logging.WARNING and message.startswith("WARNING: "):
                record.levelno = logging.WARNING
                record.levelname = "WARNING"
            super().emit(record)

        def render_message(self, record, message):
            message = _ANSI_ESCAPE_RE.sub("", message)
            if message.startswith("WARNING: "):
                message = message[len("WARNING: ") :]
            return super().render_message(record, message)

else:  # pragma: no cover - rich unavailable fallback
    RichConsoleHandler = None  # type: ignore[assignment, misc]


def get_rich_console():
    """Return the shared Rich Console instance when available."""
    return _RICH_CONSOLE


def console_handler(show_level=True):
    """Build a colored console handler. Rich's RichHandler when available
    (colored level tags, compact timestamps), plain StreamHandler otherwise."""
    if _RICH_CONSOLE is not None and RichConsoleHandler is not None:
        return RichConsoleHandler(
            console=_RICH_CONSOLE,
            show_path=False,
            show_time=True,
            omit_repeated_times=True,
            rich_tracebacks=True,
        )
    handler = logging.StreamHandler(sys.stderr)
    prefix = "%(levelname)s - " if show_level else ""
    handler.setFormatter(logging.Formatter(f"%(asctime)s {prefix}%(message)s", "%H:%M:%S"))
    return handler


_TOKEN_QUERY_RE = re.compile(r"([?&]t=)[^&\s\"'<>]+")


def _redact_token_query(text: str) -> str:
    """Remove launch tokens from a formatted log line destined for disk."""
    try:
        return _TOKEN_QUERY_RE.sub(r"\1<redacted>", text)
    except Exception:
        return text


def _ensure_private_log_dir(log_path: str) -> None:
    directory = os.path.dirname(log_path)
    if not directory:
        return
    os.makedirs(directory, mode=0o700, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass


def _build_file_handler(log_path: str):
    from logging.handlers import RotatingFileHandler

    class _PrivateRotatingFileHandler(RotatingFileHandler):
        """Rotating log handler that keeps owner-only permissions and drops
        tokenized sign-in URLs plus console-only records from persistent logs.
        """

        def _open(self):
            _ensure_private_log_dir(self.baseFilename)
            fd = os.open(
                self.baseFilename,
                os.O_WRONLY | os.O_CREAT | os.O_APPEND,
                0o600,
            )
            try:
                os.chmod(self.baseFilename, 0o600)
            except OSError:
                pass
            return os.fdopen(
                fd,
                self.mode,
                encoding=self.encoding or "utf-8",
                errors=self.errors or "strict",
            )

        def emit(self, record):
            if getattr(record, "abogen_console_only", False):
                return
            super().emit(record)

        def format(self, record):
            return _redact_token_query(super().format(record))

    return _PrivateRotatingFileHandler(
        log_path,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )


def setup_console_logging(level=logging.INFO):
    """Configure the root logger once with a colored console handler and a
    private rotating log file (0700 directory, 0600 file, token-redacted)."""
    root = logging.getLogger()
    if not root.handlers:
        root.addHandler(console_handler())
    if not any(getattr(h, "_abogen_file_handler", False) for h in root.handlers):
        try:
            log_path = get_user_log_path()
            _ensure_private_log_dir(log_path)
            file_handler = _build_file_handler(log_path)
            file_handler.setFormatter(
                logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
            )
            file_handler._abogen_file_handler = True  # type: ignore[attr-defined]
            root.addHandler(file_handler)
        except OSError:
            pass
    root.setLevel(level)


@contextmanager
def timed_log(label, logger=None, level=logging.INFO):
    """Context manager that logs the wall-clock time a block of code takes.

    Used to surface which load/startup steps are slow. The elapsed time is
    colorized: green < 1s, yellow 1-5s, red > 5s.
    """
    log = logger or logging.getLogger(__name__)
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed = time.perf_counter() - start
        if _RICH_AVAILABLE and _RICH_CONSOLE is not None and not _RICH_CONSOLE.no_color:
            if elapsed >= 5.0:
                color = "red"
            elif elapsed >= 1.0:
                color = "yellow"
            else:
                color = "green"
            log.log(
                level,
                "Loaded %s in %s",
                f"[cyan]{label}[/cyan]",
                f"[{color}]{elapsed:.2f}s[/{color}]",
                extra={"markup": True, "highlighter": NullHighlighter()},
            )
        else:
            log.log(level, "Loaded %s in %.2fs", label, elapsed)


def detect_encoding(file_path):
    try:
        import chardet  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover - optional dependency
        chardet = None  # type: ignore[assignment]

    try:
        import charset_normalizer  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover - optional dependency
        charset_normalizer = None  # type: ignore[assignment]

    # Encoding detection only needs a sample; reading a whole (possibly
    # multi-GB) book into RAM just to guess its encoding is wasteful.
    with open(file_path, "rb") as f:
        raw_data = f.read(1024 * 1024)
    detected_encoding = None
    for detectors in (charset_normalizer, chardet):
        if detectors is None:
            continue
        try:
            result = detectors.detect(raw_data)["encoding"]
        except Exception:
            continue
        if result is not None:
            detected_encoding = result
            break
    encoding = detected_encoding if detected_encoding else "utf-8"
    return encoding.lower()


# EPUB decompression-bomb guardrails. ebooklib's read_epub loads every
# manifest entry fully decompressed into RAM, so a small crafted EPUB
# could otherwise exhaust memory. Caps are generous for legitimate
# books (large image-heavy EPUBs included) while stopping bombs.
EPUB_MAX_ENTRIES = 10_000
EPUB_MAX_ENTRY_BYTES = 1024 * 1024 * 1024
EPUB_MAX_TOTAL_BYTES = 4 * 1024 * 1024 * 1024


def validate_epub_archive(path) -> None:
    """Raise ValueError when an EPUB zip exceeds sane size limits.

    Non-file paths (e.g. extracted EPUB directories) are skipped -
    callers that accept directories reject them separately.
    """
    file_path = os.fspath(path)
    if not os.path.isfile(file_path):
        return
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            infos = zf.infolist()
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError("Invalid EPUB archive") from exc
    if len(infos) > EPUB_MAX_ENTRIES:
        raise ValueError("EPUB archive has too many entries")
    total = 0
    for info in infos:
        if info.file_size > EPUB_MAX_ENTRY_BYTES:
            raise ValueError("EPUB archive contains an oversized entry")
        total += info.file_size
        if total > EPUB_MAX_TOTAL_BYTES:
            raise ValueError("EPUB archive decompresses to too much data")


def get_resource_path(package, resource):
    """
    Get the path to a resource file, with fallback to local file system.

    Args:
        package (str): Package name containing the resource (e.g., 'abogen.assets')
        resource (str): Resource filename (e.g., 'icon.ico')

    Returns:
        str: Path to the resource file, or None if not found
    """
    from importlib import resources

    # Try using importlib.resources first
    try:
        with resources.path(package, resource) as resource_path:
            if os.path.exists(resource_path):
                return str(resource_path)
    except (ImportError, FileNotFoundError):
        pass

    # Always try to resolve as a relative path from this file
    parts = package.split(".")
    rel_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), *parts[1:], resource
    )
    if os.path.exists(rel_path):
        return rel_path

    # Fallback to local file system
    try:
        # Extract the subdirectory from package name (e.g., 'assets' from 'abogen.assets')
        subdir = package.split(".")[-1] if "." in package else package
        local_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), subdir, resource
        )
        if os.path.exists(local_path):
            return local_path
    except Exception:
        pass

    return None


def get_version():
    """Return the current version of the application."""
    try:
        version_path = get_resource_path("/", "VERSION")
        if not version_path:
            raise FileNotFoundError("VERSION resource missing")
        with open(version_path, "r") as f:
            return f.read().strip()
    except Exception:
        return "Unknown"


# Define config path
def ensure_directory(path):
    resolved = os.path.abspath(os.path.expanduser(str(path)))
    os.makedirs(resolved, exist_ok=True)
    return resolved


@lru_cache(maxsize=1)
def get_user_settings_dir():
    """Return the cached settings directory as an absolute path string.

    Resolution lives in ``abogen.domain.path_utils.resolve_settings_dir`` so
    isolated engine workers and the app use one rule. The lru_cache wrapper is
    kept because callers (and tests) clear it when the environment changes.
    """
    from abogen.domain.path_utils import resolve_settings_dir

    return str(resolve_settings_dir())


def get_user_config_path():
    return os.path.join(get_user_settings_dir(), "config.json")


def get_huggingface_home():
    """Return the app-owned Hugging Face cache root.

    Resolution order:
    1. ``ABOGEN_HF_HOME`` (explicit app override)
    2. ``HF_HOME`` (external override, e.g. Docker or a user export)
    3. ``<settings dir>/huggingface``

    The value is created and returned as an absolute path. Callers must set
    ``HF_HOME``/``HF_HUB_CACHE`` before importing ``huggingface_hub`` so its
    module-level constants use this directory.
    """
    from abogen.domain.model_paths import resolve_hf_home

    resolved = resolve_hf_home()
    return ensure_directory(str(resolved))


def get_user_log_path():
    return os.path.join(get_user_settings_dir(), "logs", "abogen.log")


# Define cache path
@lru_cache(maxsize=1)
def get_user_cache_root():
    logger = logging.getLogger(__name__)

    def _try_paths(*paths):
        last_error = None
        for candidate in paths:
            if not candidate:
                continue
            try:
                return ensure_directory(candidate)
            except OSError as exc:
                last_error = exc
                logger.debug("Unable to use cache directory %s: %s", candidate, exc)
        if last_error is not None:
            raise last_error

    def _configure_cache_env(root: Optional[str]) -> None:
        temp_root = None
        if root:
            try:
                temp_root = ensure_directory(root)
            except OSError:
                temp_root = None

        home_dir = os.environ.get("HOME")
        if not home_dir:
            home_dir = ensure_directory(os.path.join("/tmp", "abogen-home"))
            os.environ["HOME"] = home_dir
        else:
            home_dir = ensure_directory(home_dir)

        cache_base = os.environ.get("XDG_CACHE_HOME")
        if cache_base:
            cache_base = ensure_directory(cache_base)
        elif temp_root:
            cache_base = temp_root
            os.environ["XDG_CACHE_HOME"] = cache_base
        else:
            cache_base = ensure_directory(os.path.join(home_dir, ".cache"))
            os.environ["XDG_CACHE_HOME"] = cache_base

        hf_cache = os.environ.get("HF_HOME")
        if hf_cache:
            hf_cache = ensure_directory(hf_cache)
        elif temp_root:
            hf_cache = ensure_directory(os.path.join(temp_root, "huggingface"))
            os.environ["HF_HOME"] = hf_cache
            os.environ["ABOGEN_HF_HOME_AUTO"] = hf_cache
        else:
            hf_cache = ensure_directory(os.path.join(cache_base, "huggingface"))
            os.environ["HF_HOME"] = hf_cache
            os.environ["ABOGEN_HF_HOME_AUTO"] = hf_cache

        for env_var in ("HUGGINGFACE_HUB_CACHE", "TRANSFORMERS_CACHE"):
            os.environ.setdefault(env_var, hf_cache)

        os.environ.setdefault("ABOGEN_INTERNAL_CACHE_ROOT", cache_base)

    cache_root: Optional[str] = None

    override = os.environ.get("ABOGEN_TEMP_DIR")
    if override:
        try:
            cache_root = ensure_directory(override)
        except OSError as exc:
            logger.warning("ABOGEN_TEMP_DIR=%s is not writable: %s", override, exc)

    if cache_root is None:
        from platformdirs import user_cache_dir

        default_cache = user_cache_dir("abogen", appauthor=False, opinion=True)

        data_root = os.environ.get("ABOGEN_DATA") or os.environ.get("ABOGEN_DATA_DIR")
        fallback_paths = [
            default_cache,
            os.path.join(data_root, "cache") if data_root else None,
            "/data/cache",
            "/tmp/abogen-cache",
        ]

        try:
            cache_root = _try_paths(*fallback_paths)
        except OSError:
            # Final safety net – attempt a tmp directory unique to this process.
            tmp_candidate = os.path.join("/tmp", f"abogen-cache-{os.getpid()}")
            logger.warning("Falling back to temp cache directory %s", tmp_candidate)
            cache_root = ensure_directory(tmp_candidate)

    if cache_root is None:
        raise RuntimeError("Unable to determine cache directory")

    _configure_cache_env(cache_root)
    return cache_root


def get_internal_cache_root():
    root = os.environ.get("ABOGEN_INTERNAL_CACHE_ROOT") or os.environ.get(
        "XDG_CACHE_HOME"
    )
    if root:
        return ensure_directory(root)
    home_dir = os.environ.get("HOME") or os.path.join("/tmp", "abogen-home")
    home_dir = ensure_directory(home_dir)
    return ensure_directory(os.path.join(home_dir, ".cache"))


def get_internal_cache_path(folder=None):
    base = get_internal_cache_root()
    if folder:
        return ensure_directory(os.path.join(base, folder))
    return base


def get_user_cache_path(folder=None):
    base = get_user_cache_root()
    if folder:
        return ensure_directory(os.path.join(base, folder))
    return base


@lru_cache(maxsize=1)
def get_user_output_root():
    override = os.environ.get("ABOGEN_OUTPUT_DIR")
    if override:
        return ensure_directory(override)
    return ensure_directory(os.path.join(get_user_cache_root(), "outputs"))


def get_user_output_path(folder=None):
    base = get_user_output_root()
    if folder:
        return ensure_directory(os.path.join(base, folder))
    return base


_sleep_procs: Dict[str, Optional[subprocess.Popen[str]]] = {
    "Darwin": None,
    "Linux": None,
}  # Store sleep prevention processes


def clean_text(text, *args, **kwargs):
    # Load replace_single_newlines from config
    cfg = load_config()
    replace_single_newlines = cfg.get("replace_single_newlines", False)
    # Collapse all whitespace (excluding newlines) into single spaces per line and trim edges
    lines = [re.sub(r"[^\S\n]+", " ", line).strip() for line in text.splitlines()]
    text = "\n".join(lines)
    # Standardize paragraph breaks (multiple newlines become exactly two) and trim overall whitespace
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    # Optionally replace single newlines with spaces, but preserve double newlines
    if replace_single_newlines:
        text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)
    return text


default_encoding = sys.getfilesystemencoding()


def create_process(cmd, stdin=None, text=True, capture_output=False):
    # Configure root logger to output to console if not already configured
    root = logging.getLogger()
    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter("%(message)s")
        handler.setFormatter(formatter)
        root.addHandler(handler)
        root.setLevel(logging.INFO)

    # Determine shell usage: use shell only for string commands
    use_shell = isinstance(cmd, str)
    if use_shell:
        logger.warning(
            "Security Warning: create_process called with string command. Prefer using a list of arguments to avoid shell injection risks."
        )

    kwargs = {
        "shell": use_shell,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "bufsize": 1,  # Line buffered
    }

    if text:
        # Configure for text I/O
        kwargs["text"] = True
        kwargs["encoding"] = default_encoding
        kwargs["errors"] = "replace"
    else:
        # Configure for binary I/O
        kwargs["text"] = False
        # For binary mode, 'encoding' and 'errors' arguments must not be passed to Popen
        kwargs["bufsize"] = 0  # Use unbuffered mode for binary data

    if stdin is not None:
        kwargs["stdin"] = stdin

    if platform.system() == "Windows":
        startupinfo = subprocess.STARTUPINFO()  # type: ignore[attr-defined]
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW  # type: ignore[attr-defined]
        startupinfo.wShowWindow = subprocess.SW_HIDE  # type: ignore[attr-defined]
        kwargs.update(
            {
                "startupinfo": startupinfo,
                "creationflags": subprocess.CREATE_NO_WINDOW,  # type: ignore[attr-defined]
            }
        )

    # Log the command being executed
    logger.info(f"Executing: {cmd if isinstance(cmd, str) else ' '.join(cmd)}")

    proc = subprocess.Popen(cmd, **kwargs)

    # Stream output to console in real-time if not capturing
    if proc.stdout and not capture_output:

        def _stream_output(stream):
            # Keep reading whatever happens: once the pipe is full, the process
            # blocks forever. Echoing can fail, e.g. sys.stdout is None in the
            # desktop app (pythonw), or the console can't encode a character.
            while True:
                # Read one at a time for real-time output
                chunk = stream.read(1)
                if not chunk:
                    break
                try:
                    if not text:
                        chunk = chunk.decode(default_encoding, errors="replace")
                    sys.stdout.write(chunk)
                    sys.stdout.flush()
                except Exception:
                    pass
            stream.close()

        # Start a daemon thread to handle output streaming
        Thread(target=_stream_output, args=(proc.stdout,), daemon=True).start()

    return proc


_CONFIG_CACHE_LOCK = threading.RLock()
_CONFIG_CACHE: Dict[str, Tuple[Tuple[Any, ...], Any]] = {}


def _config_file_stamp(path: str) -> Tuple[Any, ...]:
    try:
        info = os.stat(path)
        return (
            path,
            info.st_mtime_ns,
            info.st_ctime_ns,
            info.st_size,
            info.st_ino,
        )
    except OSError:
        return (path, None)


def _clear_config_cache(path: Optional[str] = None) -> None:
    with _CONFIG_CACHE_LOCK:
        if path is None:
            _CONFIG_CACHE.clear()
        else:
            _CONFIG_CACHE.pop(path, None)


def load_config():
    """Read ``config.json`` once per file revision.

    Callers run this on every request, subtitle chunk and normalization pass;
    caching by mtime/ctime/size/inode avoids reparsing the JSON each time while
    still observing external edits immediately. A deep copy is returned so a
    caller cannot mutate the cached document.
    """
    path = get_user_config_path()
    stamp = _config_file_stamp(path)
    with _CONFIG_CACHE_LOCK:
        cached = _CONFIG_CACHE.get(path)
        if cached is not None and cached[0] == stamp:
            return copy.deepcopy(cached[1])
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}
    with _CONFIG_CACHE_LOCK:
        if len(_CONFIG_CACHE) > 16:
            _CONFIG_CACHE.clear()
        _CONFIG_CACHE[path] = (stamp, copy.deepcopy(data))
    return data


def _clear_settings_dependent_caches() -> None:
    _clear_config_cache()
    try:
        from abogen.domain.model_paths import clear_model_storage_cache

        clear_model_storage_cache()
    except Exception:
        pass
    try:
        from abogen.domain.settings_core import clear_settings_cache

        clear_settings_cache()
    except Exception:
        pass
    try:
        from abogen.domain.normalization.normalization_settings import clear_cached_settings

        clear_cached_settings()
    except Exception:
        pass


def save_config(config):
    """Persist ``config.json`` atomically with owner-only permissions.

    The file holds integration secrets (LLM key, Audiobookshelf token,
    Calibre password), so it is written via a 0600 temp file in the same
    directory and ``os.replace``d into place - never truncated in place
    with default (potentially world-readable) permissions.
    """
    try:
        from abogen.infrastructure.json_store import write_json

        write_json(get_user_config_path(), config, indent=2)
    except Exception:
        return
    _clear_settings_dependent_caches()



def get_gpu_acceleration(enabled):
    try:
        import torch  # type: ignore[import-not-found]
        from torch.cuda import is_available as cuda_available  # type: ignore[import-not-found]

        if not enabled:
            return "GPU available but using CPU.", False

        # Check for Apple Silicon MPS
        if platform.system() == "Darwin" and platform.processor() == "arm":
            if torch.backends.mps.is_available():
                return "MPS GPU available and enabled.", True
            else:
                return "MPS GPU not available on Apple Silicon. Using CPU.", False

        # Check for CUDA
        if cuda_available():
            return "CUDA GPU available and enabled.", True

        # Gather CUDA diagnostic info if not available
        try:
            cuda_devices = torch.cuda.device_count()
            cuda_error = (
                torch.cuda.get_device_name(0)
                if cuda_devices > 0
                else "No devices found"
            )
        except Exception as e:
            cuda_error = str(e)
        return f"CUDA GPU is not available. Using CPU. ({cuda_error})", False
    except Exception as e:
        return f"Error checking GPU: {e}", False


def prevent_sleep_start():
    from abogen.constants import PROGRAM_NAME

    system = platform.system()
    if system == "Windows":
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(  # type: ignore[attr-defined]
            0x80000000 | 0x00000001 | 0x00000040
        )
    elif system == "Darwin":
        _sleep_procs["Darwin"] = create_process(["caffeinate"])
    elif system == "Linux":
        # Add program name and reason for inhibition
        program_name = PROGRAM_NAME
        reason = "Prevent sleep during abogen process"
        # Only attempt to use systemd-inhibit if it's available on the system.
        if shutil.which("systemd-inhibit"):
            _sleep_procs["Linux"] = create_process(
                [
                    "systemd-inhibit",
                    f"--who={program_name}",
                    f"--why={reason}",
                    "--what=sleep",
                    "--mode=block",
                    "sleep",
                    "infinity",
                ]
            )
        else:
            # Non-systemd distro or systemd tools not installed: skip inhibition rather than crash
            logger.warning(
                "systemd-inhibit not found: skipping sleep inhibition on this Linux system."
            )


def prevent_sleep_end():
    system = platform.system()
    if system == "Windows":
        import ctypes

        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)  # type: ignore[attr-defined]
    elif system in ("Darwin", "Linux"):
        proc = _sleep_procs.get(system)
        if proc:
            try:
                proc.terminate()
            except Exception:
                pass
            finally:
                _sleep_procs[system] = None


class LoadPipelineThread(Thread):
    def __init__(self, callback, lang_code="a", use_gpu=True):
        super().__init__()
        self.callback = callback
        self.lang_code = lang_code
        self.use_gpu = use_gpu

    def run(self):
        try:
            from abogen.domain.pipeline_factory import create_pipeline_for_job

            with timed_log(
                f"TTS pipeline (lang={self.lang_code}, gpu={self.use_gpu})",
                logger=logging.getLogger("abogen.startup"),
            ):
                backend = create_pipeline_for_job(
                    "kokoro", language=self.lang_code, use_gpu=self.use_gpu
                )
            self.callback(backend, None)
        except Exception as e:
            self.callback(None, str(e))
