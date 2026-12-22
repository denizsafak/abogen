"""Managed local sidecar client for ``audiocpp_server``.

One persistent ``audiocpp_server`` process is shared by every engine and the
shared forced aligner. This module owns process lifecycle (loopback-only,
OS-assigned port, process-group/Job Object teardown, crash recovery), model
loading/unloading, task/speech/alignment HTTP requests, streaming and
cancellation. It never imports PyTorch or a TTS Python package.
"""

from __future__ import annotations

import atexit
import base64
import inspect
import io
import json
import logging
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import wave
import weakref
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit

from abogen.application.engines.native_runtime import (
    AUDIOCPP_RELEASE_TAG,
    AudioCppVersionError,
    normalize_backend,
    parse_version,
    query_binary_version,
    require_pinned_version,
)

_log = logging.getLogger("abogen.audiocpp.server")


class AudioCppServerError(RuntimeError):
    """Base error for audio.cpp server failures."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        code: str = "",
        response_body: str = "",
    ) -> None:
        super().__init__(message)
        self.status_code = int(status_code or 0)
        self.code = code
        self.response_body = response_body


class AudioCppServerCrashed(AudioCppServerError):
    """Raised when the sidecar process exits unexpectedly."""

    def __init__(self, message: str, *, stderr_excerpt: str = "", returncode: Any = None) -> None:
        super().__init__(message)
        self.stderr_excerpt = stderr_excerpt
        self.returncode = returncode


class AudioCppRequestCancelled(AudioCppServerError):
    """Raised when an in-flight request is cancelled by the caller."""


class AudioCppRequestTimeout(AudioCppServerError):
    """Raised when a server request exceeds its timeout."""


class AudioCppServerBusyError(AudioCppServerError):
    """Raised when the server reports HTTP 503 server_busy."""


class AudioCppOutOfMemoryError(AudioCppServerError):
    """Raised when the server reports insufficient memory or an OOM."""


class AudioCppModelLoadError(AudioCppServerError):
    """Raised when a model cannot be registered or loaded."""


class AudioCppUnsupportedModelError(AudioCppModelLoadError):
    """Raised when the installed binary does not support a model family."""


class AudioCppManagementUnavailable(AudioCppModelLoadError):
    """Raised when dynamic model management is unavailable."""


@dataclass
class AudioCppTaskResult:
    """Parsed result of ``POST /v1/tasks/run``."""

    audio: bytes
    sample_rate: int = 0
    channels: int = 1
    text: str = ""
    language: str = ""
    words: List[Dict[str, Any]] = field(default_factory=list)
    named_audio_outputs: List[Dict[str, Any]] = field(default_factory=list)
    artifacts: List[Dict[str, Any]] = field(default_factory=list)
    timing: Dict[str, Any] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def duration(self) -> float:
        from abogen.application.engines.audiocpp_server import wav_duration

        return wav_duration(self.audio, fallback_rate=self.sample_rate)


@dataclass
class AudioCppAlignmentResult:
    """Parsed result of ``POST /v1/audio/alignments``."""

    words: List[Dict[str, Any]]
    text: str = ""
    language: str = ""
    timing: Dict[str, Any] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AudioCppStreamChunk:
    """One incremental event from ``POST /v1/tasks/stream``."""

    audio: bytes = b""
    sample_rate: int = 0
    channels: int = 1
    is_final: bool = False
    words: List[Dict[str, Any]] = field(default_factory=list)
    result: Optional[Dict[str, Any]] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def duration(self) -> float:
        return wav_duration(self.audio, fallback_rate=self.sample_rate) if self.audio else 0.0


def _decode_b64(data: Any) -> bytes:
    text = str(data or "").strip()
    if not text:
        return b""
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    return base64.b64decode(text)


def wav_info(data: bytes) -> Tuple[int, int, float]:
    """Return ``(sample_rate, channels, duration_seconds)`` from WAV bytes."""
    if not data:
        return 0, 1, 0.0
    try:
        with wave.open(io.BytesIO(data), "rb") as handle:
            rate = int(handle.getframerate() or 0)
            channels = max(1, int(handle.getnchannels() or 1))
            frames = int(handle.getnframes() or 0)
        duration = (frames / float(rate)) if rate > 0 else 0.0
        return rate, channels, duration
    except Exception:
        return 0, 1, 0.0


def wav_duration(data: bytes, *, fallback_rate: int = 0) -> float:
    rate, _channels, duration = wav_info(data)
    if duration > 0:
        return duration
    if fallback_rate and data:
        # Approximate only as a last resort for non-WAV payloads.
        return max(0.0, len(data) / float(fallback_rate * 2))
    return 0.0


def sanitize_model_id(model_id: Any) -> str:
    """Return the safe model id shared by server requests and the manager."""
    text = "".join(
        ch if (ch.isalnum() or ch in "_-.") else "-"
        for ch in str(model_id or "").strip()
    )
    return text.strip("-") or "model"


_BACKTRACE_LINE_RE = re.compile(
    r"\((?:[^()\s]*\+0x[0-9a-fA-F]+)?\)\s*\[0x[0-9a-fA-F]+\]$"
    r"|^\[0x[0-9a-fA-F]+\]$"
    r"|^#\d+\s"
    r"|^0x[0-9a-fA-F]+ in "
    r"|^\d+\t"
    r"|^\[New LWP "
    r"|^\[New Thread "
    r"|^\[Thread debugging "
    r"|^\[Inferior \d"
    r"|^Using host libthread_db "
)

_OOM_MARKERS: Tuple[str, ...] = (
    "out of memory",
    "outofmemory",
    "outofdevicememory",
    "out_of_device_memory",
    "insufficient memory",
    "insufficient_memory",
    "failed to allocate",
    "bad_alloc",
    "bad allocation",
)


def _is_oom_text(text: str) -> bool:
    lowered = str(text or "").lower()
    return any(marker in lowered for marker in _OOM_MARKERS)


def decode_wav_pcm(data: bytes) -> Tuple[Any, int]:
    """Decode WAV bytes to mono float32 numpy samples and sample rate."""
    import numpy as np

    if not data:
        return np.zeros(0, dtype=np.float32), 0
    try:
        from abogen.tts_plugin.utils import decode_wav_bytes

        samples, rate = decode_wav_bytes(data, channel_axis=1)
        return np.ascontiguousarray(samples, dtype=np.float32), int(rate)
    except Exception as exc:
        raise AudioCppServerError(f"Could not decode audio WAV: {exc}") from exc


def _pick_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def _is_real_httpx(client: Any) -> bool:
    module = type(client).__module__ or ""
    return module.startswith("httpx")


def _response_content(response: Any) -> bytes:
    content = getattr(response, "content", None)
    if isinstance(content, (bytes, bytearray)):
        return bytes(content)
    if isinstance(content, str):
        return content.encode("utf-8")
    read = getattr(response, "read", None)
    if callable(read):
        value = read()
        if isinstance(value, str):
            return value.encode("utf-8")
        if isinstance(value, (bytes, bytearray)):
            return bytes(value)
    return b""


def _response_headers(response: Any) -> Dict[str, str]:
    headers = getattr(response, "headers", None)
    if headers is None:
        return {}
    try:
        items = headers.items()
    except Exception:
        try:
            items = dict(headers).items()
        except Exception:
            return {}
    result: Dict[str, str] = {}
    try:
        for key, value in items:
            result[str(key).lower()] = str(value)
    except Exception:
        return {}
    return result


def _response_json(response: Any) -> Any:
    json_method = getattr(response, "json", None)
    if callable(json_method):
        try:
            return json_method()
        except Exception:
            pass
    raw = _response_content(response)
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise AudioCppServerError(
            f"The audio.cpp server returned a response that is not JSON: {raw[:200]!r}"
        ) from exc


def _error_details(payload: Any, fallback: str) -> Tuple[str, str]:
    if not isinstance(payload, Mapping):
        return fallback, ""
    error = payload.get("error")
    if isinstance(error, Mapping):
        message = str(error.get("message") or fallback)
        code = str(error.get("type") or error.get("code") or "")
        return message, code
    if isinstance(error, str):
        return error, str(payload.get("type") or payload.get("code") or "")
    message = str(payload.get("message") or payload.get("detail") or fallback)
    code = str(payload.get("code") or payload.get("type") or "")
    return message, code


# Module-level cleanup registry so atexit/signal handlers stop every sidecar,
# including servers left by multiple manager instances in tests.
_ACTIVE_CLIENTS: "weakref.WeakSet[AudioCppServerClient]" = weakref.WeakSet()
_ACTIVE_CLIENTS_LOCK = threading.RLock()
_SIGNAL_HANDLERS_INSTALLED = False
_ATEXIT_REGISTERED = False
_ORIGINAL_SIGNAL_HANDLERS: Dict[int, Any] = {}


def _stop_all_clients() -> None:
    with _ACTIVE_CLIENTS_LOCK:
        clients = list(_ACTIVE_CLIENTS)
    for client in clients:
        try:
            client.stop(force=True)
        except Exception:
            pass


def _install_process_cleanup(client: "AudioCppServerClient") -> None:
    """Register ``client`` for atexit cleanup.

    Process teardown on SIGINT/SIGTERM is owned by ``abogen.shutdown`` and
    ``AppRuntime.close()``; never acquire locks, join threads, or wait on
    subprocesses inside a POSIX signal handler.
    """
    global _ATEXIT_REGISTERED
    with _ACTIVE_CLIENTS_LOCK:
        _ACTIVE_CLIENTS.add(client)
        if not _ATEXIT_REGISTERED:
            atexit.register(_stop_all_clients)
            _ATEXIT_REGISTERED = True


class AudioCppServerClient:
    """Supervise one local ``audiocpp_server`` and speak its HTTP API."""

    def __init__(
        self,
        server_binary: Optional[Path] = None,
        *,
        models_dir: Optional[Path] = None,
        backend: str = "cpu",
        device: int = 0,
        host: str = "127.0.0.1",
        port: int = 0,
        threads: int = 0,
        idle_unload_ms: int = 0,
        min_free_memory_mb: int = 0,
        max_loaded_models: int = 1,
        startup_timeout: float = 45.0,
        request_timeout: float = 1800.0,
        auto_restart: bool = True,
        max_restarts: int = 3,
        restart_backoff: Tuple[float, ...] = (0.25, 1.0, 2.0),
        base_url: str = "",
        log_dir: Optional[Path] = None,
        env: Optional[Dict[str, str]] = None,
        popen_factory: Optional[Callable[..., Any]] = None,
        http_client_factory: Optional[Callable[[], Any]] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        server_version: str = "",
        idle_unload_minutes: Optional[float] = None,
    ) -> None:
        self.server_binary = Path(server_binary).expanduser() if server_binary is not None else None
        self.models_dir = (
            Path(models_dir).expanduser()
            if models_dir is not None
            else None
        )
        self.backend = normalize_backend(backend)
        if self.backend == "auto":
            self.backend = "cpu"
        self.device = max(0, int(device or 0))
        # The managed sidecar must never bind a non-loopback interface.
        self.host = "127.0.0.1"
        self.port = int(port or 0)
        self.threads = max(0, int(threads or 0))
        self.idle_unload_ms = max(0, int(idle_unload_ms or 0))
        if idle_unload_minutes is not None:
            try:
                self.idle_unload_minutes = max(0.0, float(idle_unload_minutes))
            except (TypeError, ValueError):
                self.idle_unload_minutes = 0.0
        else:
            self.idle_unload_minutes = max(0.0, self.idle_unload_ms / 60000.0)
        self.min_free_memory_mb = max(0, int(min_free_memory_mb or 0))
        self.max_loaded_models = max(0, int(max_loaded_models or 0))
        self.startup_timeout = max(0.1, float(startup_timeout))
        self.request_timeout = max(0.1, float(request_timeout))
        self.auto_restart = bool(auto_restart)
        self.max_restarts = max(0, int(max_restarts))
        self.restart_backoff = tuple(float(v) for v in restart_backoff) or (0.25,)
        raw_base = str(base_url or "").strip().rstrip("/")
        if raw_base:
            parsed = urlsplit(raw_base)
            scheme = (parsed.scheme or "").lower()
            host = (parsed.hostname or "").lower()
            if scheme not in {"http", "https"} or host not in {"127.0.0.1", "localhost", "::1"}:
                raise AudioCppServerError(
                    f"Refusing non-loopback audio.cpp server URL: {raw_base!r}"
                )
        self._base_url_override = raw_base
        self.log_dir = Path(log_dir).expanduser() if log_dir is not None else None
        self._env = dict(env or {})
        self._popen = popen_factory or subprocess.Popen
        self._http_client_factory = http_client_factory
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.RLock()
        self._state_lock = threading.RLock()
        self._recovering_lock = threading.RLock()
        self._proc: Any = None
        self._stderr_lines: Deque[str] = deque(maxlen=200)
        self._stderr_thread: Optional[threading.Thread] = None
        self._monitor_thread: Optional[threading.Thread] = None
        self._idle_thread: Optional[threading.Thread] = None
        self._idle_stop = threading.Event()
        self._stop_event = threading.Event()
        self._stopping = False
        self._started = False
        self._crashed = False
        self._last_returncode: Any = None
        self._restart_attempts = 0
        self._health_info: Dict[str, Any] = {}
        self._server_version = str(server_version or "").strip()
        self._version_checked = False
        self._config_dir: Optional[Path] = None
        self._config_path: Optional[Path] = None
        self._active_model: str = ""
        self._http_sig_cache: Dict[int, Optional[set[str]]] = {}
        self._registered_models: Dict[str, Dict[str, Any]] = {}
        self._last_activity = self._clock()
        self._active_request_lock = threading.RLock()
        self._active_clients: set[Any] = set()
        self._job_handle: Any = None
        self._external_mode = bool(self._base_url_override)
        self._idle_started = False
        self._cleanup_registered = False
        self._last_health: Dict[str, Any] = {}

    # -- basic properties ------------------------------------------------

    @property
    def base_url(self) -> str:
        if self._base_url_override:
            return self._base_url_override
        port = self.port
        return f"http://{self.host}:{port}" if port else ""

    @property
    def pid(self) -> int:
        try:
            return int(getattr(self._proc, "pid", 0) or 0)
        except Exception:
            return 0

    @property
    def is_running(self) -> bool:
        if self._external_mode and self._base_url_override:
            return not self._stop_event.is_set()
        proc = self._proc
        if proc is None:
            return False
        try:
            poll = getattr(proc, "poll", None)
            if callable(poll):
                return poll() is None
            return bool(getattr(proc, "alive", True))
        except Exception:
            return False

    @property
    def active_model_id(self) -> str:
        return self._active_model

    @property
    def registered_models(self) -> Dict[str, Dict[str, Any]]:
        return {key: dict(value) for key, value in self._registered_models.items()}

    @property
    def env(self) -> Dict[str, str]:
        """Return extra environment variables passed to the sidecar process."""
        return dict(self._env)

    @property
    def stderr_tail(self) -> str:
        with self._state_lock:
            lines = list(self._stderr_lines)[-8:]
        return " | ".join(lines)[-1200:]

    def stderr_excerpt(self, max_chars: int = 800) -> str:
        text = self.stderr_tail
        return text[-max_chars:] if text else ""

    @property
    def health_info(self) -> Dict[str, Any]:
        return dict(self._health_info or self._last_health)

    @property
    def version(self) -> str:
        info = self.health_info
        if info.get("version"):
            return str(info.get("version"))
        return self._server_version

    def touch_activity(self) -> None:
        self._last_activity = self._clock()

    def _log_dir(self) -> Path:
        if self.log_dir is not None:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            return self.log_dir
        from abogen.application.cache_temp_service import get_cache_temp_service

        return get_cache_temp_service().sidecar_log_dir()

    def _append_log(self, message: str) -> None:
        try:
            from abogen.application.cache_temp_service import get_cache_temp_service

            path = self._log_dir() / "audiocpp-server.log"
            get_cache_temp_service().rotate_log_if_needed(path)
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(message.rstrip() + "\n")
        except Exception:
            pass

    # -- config and process ---------------------------------------------

    def build_command(self, config_path: Path, port: int) -> List[str]:
        if self.server_binary is None:
            raise AudioCppServerError(
                "The audio.cpp server binary is not configured. Install audio.cpp from Models "
                "or set a custom binary path in Settings."
            )
        server = str(self.server_binary)
        cmd = [
            server,
            "--config",
            str(config_path),
            "--no-ui",
            "--ui-management",
            "--host",
            self.host,
            "--port",
            str(int(port)),
            "--backend",
            self.backend,
        ]
        if self.models_dir is not None:
            cmd.extend(["--models-root", str(self.models_dir)])
        if self.threads > 0:
            cmd.extend(["--threads", str(self.threads)])
        if self.idle_unload_ms > 0:
            cmd.extend(["--idle-unload-ms", str(self.idle_unload_ms)])
        return cmd

    def _process_env(self) -> Dict[str, str]:
        env = os.environ.copy()
        env.update(self._env)
        return env

    def _build_config(
        self,
        *,
        models: Optional[List[Dict[str, Any]]] = None,
        port: Optional[int] = None,
    ) -> Dict[str, Any]:
        config: Dict[str, Any] = {
            "host": self.host,
            "port": int(port if port is not None else self.port),
            "backend": self.backend,
            "device": self.device,
            "lazy_load": True,
            "max_loaded_models": self.max_loaded_models,
            "idle_unload_ms": self.idle_unload_ms,
            "min_free_memory_mb": self.min_free_memory_mb,
            "ui_management": True,
            "models_root": str(self.models_dir or Path.cwd()),
            "models": list(models or []),
        }
        if self.threads > 0:
            config["threads"] = self.threads
        return config

    def _write_config(self, *, models: Optional[List[Dict[str, Any]]] = None) -> Path:
        config_dir = self._prepare_working_dir()
        try:
            return self._write_config_at(
                config_dir,
                self._build_config(models=models, port=self.port),
            )
        except Exception:
            self._cleanup_config_dir()
            raise

    def _prepare_working_dir(self) -> Path:
        from abogen.application.cache_temp_service import get_cache_temp_service

        cache_service = get_cache_temp_service()
        previous = self._config_dir
        if previous is not None and previous.name.startswith("abogen-audiocpp-"):
            shutil.rmtree(previous, ignore_errors=True)
            cache_service.unregister_temp_dir(previous)
        created = Path(tempfile.mkdtemp(prefix=f"abogen-audiocpp-pid{os.getpid()}-"))
        if os.name != "nt":
            try:
                os.chmod(created, 0o700)
            except OSError:
                pass
        cache_service.register_temp_dir(created, category="audiocpp_config")
        self._config_dir = created
        self._config_path = created / "server.json"
        return created

    def _write_config_at(self, config_dir: Path, config: Dict[str, Any]) -> Path:
        path = config_dir / "server.json"
        path.write_text(json.dumps(config, indent=2), encoding="utf-8")
        self._config_path = path
        return path

    def _spawn(self, config_path: Path, port: int) -> Any:
        if self.server_binary is None:
            raise AudioCppServerError(
                "The audio.cpp server binary is not configured. "
                "Install or repair audio.cpp from Models."
            )
        if not self.server_binary.is_file() and self._popen is subprocess.Popen:
            raise AudioCppServerError(
                f"The audio.cpp server binary is missing: {self.server_binary}. "
                "Install or repair audio.cpp from Models."
            )
        cmd = self.build_command(config_path, port)
        env = self._process_env()
        kwargs: Dict[str, Any] = {
            "cwd": str(self._config_dir or Path.cwd()),
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.PIPE,
            "text": True,
            "bufsize": 1,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        try:
            proc = self._popen(cmd, **kwargs)
        except FileNotFoundError as exc:
            raise AudioCppServerError(
                f"Could not start audiocpp_server ({self.server_binary}): file not found."
            ) from exc
        except Exception as exc:
            raise AudioCppServerError(
                f"Could not start audiocpp_server ({self.server_binary}): {exc}"
            ) from exc
        self._attach_windows_job(proc)
        return proc

    def _attach_windows_job(self, proc: Any) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            job = kernel32.CreateJobObjectW(None, None)
            if not job:
                return

            class _IO_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("ReadOperationCount", ctypes.c_ulonglong),
                    ("WriteOperationCount", ctypes.c_ulonglong),
                    ("OtherOperationCount", ctypes.c_ulonglong),
                    ("ReadTransferCount", ctypes.c_ulonglong),
                    ("WriteTransferCount", ctypes.c_ulonglong),
                    ("OtherTransferCount", ctypes.c_ulonglong),
                ]

            class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD),
                ]

            class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                    ("IoInfo", _IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
            kernel32.SetInformationJobObject(
                job,
                9,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            process_handle = getattr(proc, "_handle", None)
            if process_handle:
                kernel32.AssignProcessToJobObject(job, int(process_handle))
            self._job_handle = job
        except Exception:
            self._job_handle = None

    def _start_stderr_reader(self, proc: Any) -> None:
        stream = getattr(proc, "stderr", None)

        def _run() -> None:
            if stream is None:
                return
            try:
                if isinstance(stream, (bytes, bytearray, str)):
                    text = stream.decode("utf-8", "replace") if isinstance(stream, (bytes, bytearray)) else stream
                    for line in str(text).splitlines():
                        self._record_stderr(line)
                    return
                while True:
                    line = stream.readline()
                    if not line:
                        break
                    if isinstance(line, (bytes, bytearray)):
                        line = line.decode("utf-8", "replace")
                    self._record_stderr(str(line))
            except Exception:
                return

        self._stderr_thread = threading.Thread(
            target=_run,
            name="abogen-audiocpp-stderr",
            daemon=True,
        )
        self._stderr_thread.start()

    def _record_stderr(self, line: str) -> None:
        text = str(line or "").rstrip()
        if not text:
            return
        self._append_log(text)
        # Keep real cause lines (CUDA errors, GGML_ASSERT, OOM) in the bounded
        # tail instead of letting native backtrace frames push them out.
        if _BACKTRACE_LINE_RE.search(text.lstrip()):
            return
        with self._state_lock:
            self._stderr_lines.append(text)

    def _start_monitor(self, proc: Any) -> None:
        def _run() -> None:
            while not self._stopping and self._proc is proc:
                try:
                    poll = getattr(proc, "poll", None)
                    code = poll() if callable(poll) else None
                except Exception:
                    code = None
                if code is not None:
                    with self._state_lock:
                        if self._proc is proc and not self._stopping:
                            self._crashed = True
                            self._last_returncode = code
                            self._append_log(
                                f"audio.cpp server exited unexpectedly with code {code}"
                            )
                    return
                self._sleep(0.05)

        self._monitor_thread = threading.Thread(
            target=_run,
            name="abogen-audiocpp-monitor",
            daemon=True,
        )
        self._monitor_thread.start()

    def _start_idle_thread(self) -> None:
        if self.idle_unload_minutes <= 0:
            return
        if self._idle_started and self._idle_thread is not None and self._idle_thread.is_alive():
            return
        self._idle_stop.clear()
        self._idle_started = True
        interval = min(30.0, max(0.05, self.idle_unload_minutes * 30.0))

        def _run() -> None:
            try:
                while not self._idle_stop.wait(interval):
                    try:
                        self.check_idle_unload()
                    except Exception:
                        continue
            finally:
                self._idle_started = False

        self._idle_thread = threading.Thread(
            target=_run,
            name="abogen-audiocpp-idle",
            daemon=True,
        )
        self._idle_thread.start()

    # -- health / lifecycle ---------------------------------------------

    def _make_client(self) -> Any:
        if self._http_client_factory is not None:
            if callable(self._http_client_factory):
                return self._http_client_factory()
            return self._http_client_factory
        import httpx

        return httpx.Client(follow_redirects=True, timeout=self.request_timeout)

    def _close_client(self, client: Any) -> None:
        if not _is_real_httpx(client):
            return
        try:
            client.close()
        except Exception:
            pass

    def _call_http(
        self,
        client: Any,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> Any:
        import inspect

        verb = method.lower()
        if verb in {"get", "post", "put", "delete", "patch"} and hasattr(client, verb):
            func = getattr(client, verb)
        else:
            func = getattr(client, "request", None)
            if not callable(func):
                raise AudioCppServerError("HTTP client does not support requests.")
            return func(method, url, **kwargs)
        # Simple test doubles may declare only url/json/data/files; drop
        # optional httpx-only kwargs they do not accept. Cache signature lookup.
        cache_key = id(getattr(func, "__func__", func))
        allowed = self._http_sig_cache.get(cache_key)
        if cache_key not in self._http_sig_cache:
            try:
                parameters = inspect.signature(func).parameters
                if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
                    allowed = None
                else:
                    allowed = set(parameters.keys())
            except (TypeError, ValueError):
                allowed = None
            if len(self._http_sig_cache) > 64:
                self._http_sig_cache.clear()
            self._http_sig_cache[cache_key] = allowed
        if allowed is not None:
            kwargs = {key: value for key, value in kwargs.items() if key in allowed}
        return func(url, **kwargs)

    def _health_once(self, timeout: float = 2.0) -> Dict[str, Any]:
        base = self.base_url
        if not base:
            raise AudioCppServerError("The audio.cpp server address is not available yet.")
        client = self._make_client()
        try:
            try:
                response = self._call_http(client, "GET", f"{base}/health", timeout=timeout)
            except TypeError:
                response = self._call_http(client, "GET", f"{base}/health")
            status = int(getattr(response, "status_code", 200) or 0)
            if status >= 400:
                raise AudioCppServerError(
                    f"The audio.cpp server health check returned HTTP {status}.",
                    status_code=status,
                )
            payload = _response_json(response)
            if not isinstance(payload, dict):
                raise AudioCppServerError("The audio.cpp server returned an invalid health response.")
            if str(payload.get("status") or "ok").lower() not in {"ok", "ready", "healthy"}:
                raise AudioCppServerError(
                    f"The audio.cpp server is not ready (status={payload.get('status')!r})."
                )
            host = str(payload.get("host") or "")
            if host and host not in {"127.0.0.1", "localhost", "::1"}:
                raise AudioCppServerError(
                    f"The audio.cpp server is bound to {host}, not loopback 127.0.0.1."
                )
            return payload
        finally:
            self._close_client(client)

    def health(self, timeout: float = 2.0) -> Dict[str, Any]:
        payload = self._health_once(timeout=timeout)
        self._last_health = dict(payload)
        return payload

    def _parse_and_validate_version(self, health_payload: Optional[Dict[str, Any]] = None) -> str:
        payload = health_payload if health_payload is not None else self.health_info
        version_text = str(payload.get("version") or "").strip()
        binary_version = self._server_version
        if not binary_version and self.server_binary is not None and self.server_binary.is_file():
            try:
                binary_version = query_binary_version(
                    self.server_binary,
                    env=self._process_env(),
                )
            except Exception:
                binary_version = ""
        candidates = [value for value in (version_text, binary_version) if value]
        for candidate in candidates:
            lowered = candidate.lower()
            if lowered in {"dev", "unknown", "local"}:
                continue
            parsed = parse_version(candidate)
            if parsed is None:
                continue
            checked = require_pinned_version(candidate, source="audio.cpp")
            self._server_version = checked
            self._version_checked = True
            return checked
        # No machine-readable version was exposed. If the health payload
        # advertised a non-empty unparseable version, reject it clearly.
        if version_text and version_text.lower() not in {"dev", "unknown", "local"}:
            parsed = parse_version(version_text)
            if parsed is None:
                raise AudioCppVersionError(
                    f"Could not read the audio.cpp server version from {version_text!r}. "
                    f"Install audio.cpp {AUDIOCPP_RELEASE_TAG}."
                )
        return version_text or binary_version

    def _cleanup_config_dir(self) -> None:
        cfg = self._config_dir
        if cfg is not None and cfg.name.startswith("abogen-audiocpp-"):
            try:
                import shutil

                shutil.rmtree(cfg, ignore_errors=True)
            except Exception:
                pass
        self._config_dir = None
        self._config_path = None

    def _abort_spawned_process(self, proc: Any) -> None:
        if proc is not None:
            self._terminate_process(proc)
        if self._proc is proc:
            self._proc = None
        self._started = False
        self._cleanup_config_dir()

    def _spawn_and_wait_healthy(
        self,
        config_path: Path,
        *,
        reset_restarts: bool = True,
        timeout_error_cls: type[AudioCppServerError] = AudioCppServerError,
        timeout_prefix: str = "",
    ) -> Dict[str, Any]:
        """Spawn ``audiocpp_server`` with ``config_path`` and wait until healthy."""
        proc: Any = None
        try:
            proc = self._spawn(config_path, self.port)
            self._proc = proc
            self._start_stderr_reader(proc)
            self._start_monitor(proc)
            self._started = True
        except Exception:
            self._abort_spawned_process(proc)
            raise
        self._stop_event.clear()
        if not self._cleanup_registered:
            _install_process_cleanup(self)
            self._cleanup_registered = True
        deadline = self._clock() + self.startup_timeout
        last_error: Optional[BaseException] = None
        while self._clock() <= deadline:
            if not self.is_running:
                code = getattr(proc, "returncode", None)
                error = AudioCppServerCrashed(
                    self._crash_message("The audio.cpp server exited before it became ready", code),
                    stderr_excerpt=self.stderr_excerpt(),
                    returncode=code,
                )
                self._abort_spawned_process(proc)
                raise error
            try:
                payload = self._health_once(timeout=1.0)
                self._last_health = dict(payload)
                self._health_info = dict(payload)
                self._parse_and_validate_version(payload)
                if reset_restarts:
                    self._restart_attempts = 0
                self.touch_activity()
                self._start_idle_thread()
                return payload
            except AudioCppVersionError:
                self._abort_spawned_process(proc)
                raise
            except Exception as exc:
                last_error = exc
                self._sleep(0.05)
        self._abort_spawned_process(proc)
        prefix = timeout_prefix or f"audio.cpp server did not become ready within {self.startup_timeout:.1f}s"
        raise timeout_error_cls(
            prefix
            + (f" ({last_error})" if last_error else "")
            + (f". stderr: {self.stderr_excerpt()}" if self.stderr_excerpt() else "")
        )

    def start(self, *, _reset_restarts: bool = True) -> "AudioCppServerClient":
        with self._lock:
            if self._external_mode:
                payload = self._health_once()
                self._last_health = dict(payload)
                self._health_info = dict(payload)
                self._parse_and_validate_version(payload)
                self._started = True
                self._stop_event.clear()
                if not self._cleanup_registered:
                    _install_process_cleanup(self)
                    self._cleanup_registered = True
                self._start_idle_thread()
                self.touch_activity()
                return self

            if self._proc is not None and self.is_running and self._started:
                return self
            if self._proc is not None and not self.is_running:
                self._reap_process()
            self._stopping = False
            self._stop_event.clear()
            self._crashed = False
            self._started = False
            with self._state_lock:
                self._stderr_lines.clear()
            self._health_info = {}
            self.port = int(self.port or 0) or _pick_free_port(self.host)
            from abogen.domain.model_paths import resolve_gguf_models_dir

            if self.models_dir is None:
                self.models_dir = resolve_gguf_models_dir()
            config_path = self._write_config()
            self._spawn_and_wait_healthy(config_path, reset_restarts=_reset_restarts)
            return self

    def _crash_message(self, prefix: str, code: Any = None) -> str:
        message = f"{prefix} (exit code {code})" if code is not None else prefix
        excerpt = self.stderr_excerpt()
        if excerpt:
            message += f". stderr: {excerpt}"
        return message

    def _reap_process(self) -> None:
        proc = self._proc
        if proc is None:
            return
        self._terminate_process(proc)
        self._proc = None
        cfg = self._config_dir
        if cfg is not None and cfg.name.startswith("abogen-audiocpp-"):
            try:
                from abogen.application.cache_temp_service import get_cache_temp_service

                shutil.rmtree(cfg, ignore_errors=True)
                get_cache_temp_service().unregister_temp_dir(cfg)
            except Exception:
                pass
            self._config_dir = None
            self._config_path = None

    def _terminate_process(self, proc: Any) -> None:
        if proc is None:
            return
        pid = getattr(proc, "pid", 0) or 0
        try:
            poll = getattr(proc, "poll", None)
            alive = (poll() is None) if callable(poll) else True
        except Exception:
            alive = False
        # The sidecar is spawned in its own session, so its process group id
        # equals its pid. Capture it before waiting to avoid touching a reused
        # pid after reaping, and never signal an unrelated group.
        pgid = 0
        if os.name != "nt" and pid:
            try:
                candidate = os.getpgid(int(pid))
                if candidate == int(pid):
                    pgid = candidate
            except OSError:
                pgid = 0
        if alive:
            try:
                if os.name == "nt":
                    terminate = getattr(proc, "terminate", None)
                    if callable(terminate):
                        terminate()
                elif pgid:
                    os.killpg(pgid, signal.SIGTERM)
                else:
                    proc.terminate()
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
            try:
                wait = getattr(proc, "wait", None)
                if callable(wait):
                    wait(timeout=5.0)
            except Exception:
                try:
                    if os.name != "nt" and pgid:
                        os.killpg(pgid, signal.SIGKILL)
                    else:
                        proc.kill()
                except Exception:
                    pass
                try:
                    wait = getattr(proc, "wait", None)
                    if callable(wait):
                        wait(timeout=1.0)
                except Exception:
                    pass
        if os.name == "nt":
            self._close_windows_job()
        elif pgid:
            # Best effort to make sure no descendant survives a stopped server.
            try:
                os.killpg(pgid, signal.SIGKILL)
            except OSError:
                pass

    def _close_windows_job(self) -> None:
        handle = self._job_handle
        self._job_handle = None
        if not handle:
            return
        try:
            import ctypes

            ctypes.WinDLL("kernel32").CloseHandle(handle)
        except Exception:
            pass

    def stop(self, *, force: bool = False) -> None:
        """Stop the sidecar process and release every child/group resource."""
        self._stopping = True
        self._stop_event.set()
        self._idle_stop.set()
        idle_thread = self._idle_thread
        if (
            idle_thread is not None
            and idle_thread is not threading.current_thread()
            and idle_thread.is_alive()
        ):
            try:
                idle_thread.join(timeout=1.0)
            except Exception:
                pass
        self._idle_thread = None
        self._idle_started = False
        # Cancel active HTTP requests so no worker thread blocks shutdown.
        with self._active_request_lock:
            clients = list(self._active_clients)
        for client in clients:
            self._close_client(client)
            close = getattr(client, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
        with self._lock:
            proc = self._proc
            self._proc = None
            if proc is not None:
                self._terminate_process(proc)
            self._started = False
            self._crashed = False
            if self._config_dir is not None:
                cfg = self._config_dir
                # Do not remove the directory while a child might still be
                # writing to it; only clean our own generated temp config.
                if cfg.name.startswith("abogen-audiocpp-"):
                    import shutil

                    shutil.rmtree(cfg, ignore_errors=True)
            self._config_dir = None
            self._config_path = None
        self._stopping = False

    def _recover_after_crash(self) -> None:
        with self._state_lock:
            crashed = self._crashed or (not self.is_running and self._started)
            attempts = self._restart_attempts
        if not crashed:
            return
        if not self._external_mode and self._proc is not None:
            self._reap_process()
        if self._crashed and not self.auto_restart:
            raise AudioCppServerCrashed(
                self._crash_message(
                    "The audio.cpp server crashed and automatic restart is disabled",
                    self._last_returncode,
                ),
                stderr_excerpt=self.stderr_excerpt(),
                returncode=self._last_returncode,
            )
        if self._crashed and attempts >= self.max_restarts:
            raise AudioCppServerCrashed(
                self._crash_message(
                    f"The audio.cpp server crashed {attempts + 1} times",
                    self._last_returncode,
                ),
                stderr_excerpt=self.stderr_excerpt(),
                returncode=self._last_returncode,
            )
        if self._external_mode:
            raise AudioCppServerCrashed(
                "The external audio.cpp server is not reachable.",
                stderr_excerpt=self.stderr_excerpt(),
            )
        with self._recovering_lock:
            if self.is_running and self._started:
                return
            with self._state_lock:
                prev_active = self._active_model
                prev_entry = (
                    dict(self._registered_models[prev_active])
                    if prev_active and prev_active in self._registered_models
                    else None
                )
                if self._crashed:
                    self._restart_attempts += 1
                    attempt = self._restart_attempts
                else:
                    attempt = 0
                self._crashed = False
                self._started = False
                self._proc = None
                self._registered_models.clear()
                self._active_model = ""
            backoff = self.restart_backoff[min(max(0, attempt - 1), len(self.restart_backoff) - 1)] if attempt > 0 else 0.0
            if backoff > 0 and self._sleep is not None:
                self._sleep(backoff)
            self._append_log(
                f"Restarting audio.cpp server after crash (attempt {self._restart_attempts})"
            )
            self.start(_reset_restarts=False)
            # Re-register and reload the previously active model so retried
            # synthesis/alignment requests do not immediately fail with 404.
            if prev_entry is not None:
                self.load_model(
                    prev_entry["id"],
                    prev_entry["path"],
                    prev_entry["family"],
                    task=prev_entry.get("task", "tts"),
                    mode=prev_entry.get("mode", "offline"),
                    load_options=prev_entry.get("load_options"),
                    session_options=prev_entry.get("session_options"),
                    device=prev_entry.get("device"),
                    switch_unloads_previous=False,
                )

    def _ensure_ready(self) -> None:
        if self._external_mode:
            if not self._started or not self._base_url_override:
                self.start()
            return
        if self._stop_event.is_set():
            self._stop_event.clear()
        if self._proc is not None and self.is_running and self._started:
            return
        if self._proc is not None and self._started and not self.is_running:
            with self._state_lock:
                self._crashed = True
                self._started = False
                if self._last_returncode is None:
                    try:
                        self._last_returncode = self._proc.poll()
                    except Exception:
                        self._last_returncode = None
            self._recover_after_crash()
            return
        if self._proc is not None and self._crashed:
            self._recover_after_crash()
            return
        self.start()

    # -- HTTP core -------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        data: Any = None,
        files: Any = None,
        headers: Optional[Dict[str, str]] = None,
        params: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
        cancel_event: Any = None,
        expect_bytes: bool = False,
        retry_on_crash: bool = True,
        allow_management_error: bool = False,
    ) -> Any:
        if cancel_event is not None and cancel_event.is_set():
            raise AudioCppRequestCancelled("The audio.cpp request was cancelled.")
        if self._stop_event.is_set():
            raise AudioCppRequestCancelled("The audio.cpp server is stopping.")
        self._ensure_ready()
        base = self.base_url
        if not base:
            raise AudioCppServerError("The audio.cpp server address is not available.")
        url = f"{base}{path}"
        request_timeout = float(timeout if timeout is not None else self.request_timeout)
        attempt = 0
        while True:
            attempt += 1
            self.touch_activity()
            client = self._make_client()
            with self._active_request_lock:
                self._active_clients.add(client)
            stop_flag = self._stop_event
            result_box: Dict[str, Any] = {}
            done = threading.Event()

            kwargs: Dict[str, Any] = {"timeout": request_timeout}
            if json_body is not None:
                kwargs["json"] = json_body
            if data is not None:
                kwargs["data"] = data
            if files is not None:
                kwargs["files"] = files
            if headers:
                kwargs["headers"] = headers
            if params:
                kwargs["params"] = params

            def _worker() -> None:
                try:
                    response = self._call_http(client, method, url, **kwargs)
                    status = int(getattr(response, "status_code", 200) or 0)
                    content = _response_content(response)
                    if expect_bytes and status < 400:
                        result_box["response"] = {
                            "status": status,
                            "content": content,
                            "headers": dict(getattr(response, "headers", {}) or {}),
                        }
                    else:
                        try:
                            payload = response.json()
                        except Exception:
                            try:
                                payload = json.loads(content.decode("utf-8"))
                            except Exception:
                                payload = content.decode("utf-8", "replace")
                        result_box["response"] = {
                            "status": status,
                            "payload": payload,
                            "content": content,
                            "headers": dict(getattr(response, "headers", {}) or {}),
                        }
                except BaseException as exc:
                    result_box["error"] = exc
                finally:
                    with self._active_request_lock:
                        self._active_clients.discard(client)
                    self._close_client(client)
                    done.set()

            thread = threading.Thread(
                target=_worker,
                name=f"abogen-audiocpp-{method.lower()}",
                daemon=True,
            )
            thread.start()
            deadline = self._clock() + request_timeout
            cancelled = False
            timed_out = False
            while not done.wait(0.02):
                if (cancel_event is not None and cancel_event.is_set()) or stop_flag.is_set():
                    cancelled = True
                    break
                if self._clock() >= deadline:
                    timed_out = True
                    break
                if not self._external_mode and self._proc is not None and not self.is_running:
                    # Process died mid-request: close the socket so the worker
                    # fails fast, then surface crash recovery/backoff below.
                    with self._active_request_lock:
                        self._active_clients.discard(client)
                    self._close_client(client)
                    if not _is_real_httpx(client):
                        close = getattr(client, "close", None)
                        if callable(close):
                            try:
                                close()
                            except Exception:
                                pass
                    if done.wait(0.15):
                        break
                    break
            if not done.is_set() and not cancelled and not timed_out:
                with self._state_lock:
                    self._crashed = True
                    self._started = False
                    if self._proc is not None:
                        try:
                            self._last_returncode = self._proc.poll()
                        except Exception:
                            self._last_returncode = None
                if retry_on_crash and attempt < 2:
                    self._recover_after_crash()
                    continue
                raise AudioCppServerCrashed(
                    self._crash_message(
                        "The audio.cpp server stopped while handling the request",
                        self._last_returncode,
                    ),
                    stderr_excerpt=self.stderr_excerpt(),
                    returncode=self._last_returncode,
                )
            if cancelled:
                with self._active_request_lock:
                    self._active_clients.discard(client)
                self._close_client(client)
                close = getattr(client, "close", None)
                if callable(close) and not _is_real_httpx(client):
                    try:
                        close()
                    except Exception:
                        pass
                raise AudioCppRequestCancelled("The audio.cpp request was cancelled.")
            if timed_out:
                with self._active_request_lock:
                    self._active_clients.discard(client)
                self._close_client(client)
                raise AudioCppRequestTimeout(
                    f"The audio.cpp request {method} {path} timed out after {request_timeout:.1f}s."
                )
            if "error" in result_box:
                exc = result_box["error"]
                if self._proc is not None and self.is_running:
                    exc_text = f"{type(exc).__name__} {exc}".lower()
                    if any(
                        token in exc_text
                        for token in (
                            "disconnected",
                            "remoteprotocol",
                            "connection",
                            "broken pipe",
                            "readerror",
                            "connecterror",
                        )
                    ):
                        # Give a dying child a brief window to finish exiting so
                        # poll() does not race the socket close.
                        wait_fn = getattr(self._proc, "wait", None)
                        if callable(wait_fn):
                            try:
                                wait_fn(timeout=0.15)
                            except Exception:
                                pass
                if self._proc is not None and not self.is_running:
                    with self._state_lock:
                        self._crashed = True
                        self._started = False
                        self._last_returncode = getattr(self._proc, "returncode", None)
                    if retry_on_crash and attempt < 2:
                        try:
                            self._recover_after_crash()
                            continue
                        except AudioCppServerCrashed:
                            raise
                if isinstance(exc, AudioCppServerError):
                    raise exc
                raise AudioCppServerError(
                    f"The audio.cpp server request {method} {path} failed: {exc}"
                ) from exc
            response = result_box["response"]
            status = int(response.get("status") or 0)
            if status >= 400:
                payload = response.get("payload")
                content_text = response.get("content", b"").decode("utf-8", "replace")
                message, code = _error_details(payload, content_text or f"HTTP {status}")
                if status == 408:
                    raise AudioCppRequestTimeout(
                        message,
                        status_code=status,
                        code=code or "request_timeout",
                        response_body=content_text,
                    )
                if status == 503:
                    lowered = (message + " " + code).lower()
                    if "insufficient_memory" in lowered or "memory" in lowered or "load" in lowered and "oom" in lowered:
                        raise AudioCppOutOfMemoryError(
                            message,
                            status_code=status,
                            code=code or "insufficient_memory",
                            response_body=content_text,
                        )
                    raise AudioCppServerBusyError(
                        message,
                        status_code=status,
                        code=code or "server_busy",
                        response_body=content_text,
                    )
                if status == 403 and allow_management_error and "management" in (message + code).lower():
                    raise AudioCppManagementUnavailable(
                        message,
                        status_code=status,
                        code=code or "management_unavailable",
                        response_body=content_text,
                    )
                lowered_text = (message + " " + content_text + " " + self.stderr_excerpt()).lower()
                if "ui_management" in lowered_text or "management is not available" in lowered_text or "model management" in lowered_text:
                    if allow_management_error:
                        raise AudioCppManagementUnavailable(
                            message,
                            status_code=status,
                            code=code or "management_unavailable",
                            response_body=content_text,
                        )
                if status == 404 and method == "POST" and "/v1/models/load" in path:
                    raise AudioCppManagementUnavailable(
                        message,
                        status_code=status,
                        code=code or "management_unavailable",
                        response_body=content_text,
                    )
                if _is_oom_text(lowered_text) or ("cuda" in lowered_text and "memory" in lowered_text):
                    raise AudioCppOutOfMemoryError(
                        message,
                        status_code=status,
                        code=code or "out_of_memory",
                        response_body=content_text,
                    )
                if "/v1/models/load" in path:
                    if (
                        "unknown family" in lowered_text
                        or "unsupported family" in lowered_text
                        or "unsupported model" in lowered_text
                        or (
                            (
                                "unknown" in lowered_text
                                or "unsupported" in lowered_text
                                or "family" in lowered_text
                            )
                            and "option" not in lowered_text
                        )
                    ):
                        raise AudioCppUnsupportedModelError(
                            message,
                            status_code=status,
                            code=code,
                            response_body=content_text,
                        )
                    raise AudioCppModelLoadError(
                        message,
                        status_code=status,
                        code=code,
                        response_body=content_text,
                    )
                raise AudioCppServerError(
                    message,
                    status_code=status,
                    code=code,
                    response_body=content_text,
                )
            self._restart_attempts = 0
            self.touch_activity()
            if expect_bytes:
                return response.get("content", b"")
            return response.get("payload")

    # -- model management -----------------------------------------------

    def list_models(
        self,
        *,
        include_params: bool = False,
        include_session_params: bool = False,
        include_session_options: bool = False,
        include_spec: bool = False,
        timeout: Optional[float] = None,
    ) -> Any:
        """Return registered models and optional declared model metadata.

        ``include_spec`` adds the complete resolved audio.cpp model spec,
        including tasks, languages, capabilities and request/session options.
        """
        params: Dict[str, str] = {}
        if include_params:
            params["include_params"] = "true"
        if include_session_params:
            params["include_session_params"] = "true"
        if include_session_options:
            params["include_session_options"] = "true"
        if include_spec:
            params["include_spec"] = "true"
        return self._request(
            "GET",
            "/v1/models",
            params=params or None,
            timeout=timeout,
        )

    def list_voices(self, model_id: Optional[str] = None, *, timeout: Optional[float] = None) -> Any:
        """Return runtime voice names for one registered model, if available."""
        params: Dict[str, Any] = {}
        clean = self._sanitize_model_id(model_id) if str(model_id or "").strip() else ""
        if clean:
            params["model"] = clean
        return self._request(
            "GET",
            "/v1/audio/voices",
            params=params or None,
            timeout=timeout,
        )

    @staticmethod
    def _sanitize_model_id(model_id: str) -> str:
        return sanitize_model_id(model_id)

    def load_model(
        self,
        model_id: str,
        path: Path | str,
        family: str,
        *,
        task: str = "tts",
        mode: str = "offline",
        load_options: Optional[Mapping[str, Any]] = None,
        session_options: Optional[Mapping[str, Any]] = None,
        device: Optional[int] = None,
        switch_unloads_previous: bool = True,
        cancel_event: Any = None,
    ) -> Dict[str, Any]:
        """Register and lazily load one model, unloading the previous model."""
        self._ensure_ready()
        safe_id = self._sanitize_model_id(model_id)
        entry: Dict[str, Any] = {
            "id": safe_id,
            "path": str(Path(path).expanduser()),
            "family": str(family or "").strip(),
            "task": str(task or "tts").strip() or "tts",
            "mode": str(mode or "offline").strip() or "offline",
        }
        if device is not None:
            entry["device"] = max(0, int(device))
        if load_options:
            entry["load_options"] = {str(k): v for k, v in dict(load_options).items()}
        if session_options:
            entry["session_options"] = {str(k): v for k, v in dict(session_options).items()}

        if switch_unloads_previous and self._active_model and self._active_model != safe_id:
            try:
                self.unload_all_models()
            except AudioCppServerError:
                pass

        existing = self._registered_models.get(safe_id)
        if existing == entry and self.is_running:
            # Registration is still present; requests transparently reload if
            # the model was previously unloaded from memory.
            self._active_model = safe_id
            self.touch_activity()
            return {"model": safe_id, "registered": True, "already_registered": True}

        try:
            payload = self._request(
                "POST",
                "/v1/models/load",
                json_body=entry,
                cancel_event=cancel_event,
                allow_management_error=True,
            )
        except AudioCppManagementUnavailable as exc:
            # Releases without the native model-manager build can still run a
            # generated server.json containing the model entry. Restart with
            # the config and keep the same model id contract.
            return self._fallback_load_with_config(entry, exc)
        self._registered_models[safe_id] = entry
        self._active_model = safe_id
        self.touch_activity()
        if isinstance(payload, dict):
            return payload
        return {"model": safe_id, "registered": True}

    def _fallback_load_with_config(
        self,
        entry: Dict[str, Any],
        original: Optional[BaseException] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            if self._external_mode:
                raise AudioCppManagementUnavailable(
                    str(original or "Dynamic model management is unavailable on this external server."),
                    code="management_unavailable",
                )
            safe_id = str(entry["id"])
            self._registered_models[safe_id] = dict(entry)
            self._active_model = safe_id
            # Restart with a static config that includes every registered model;
            # max_loaded_models=1 keeps only the active model resident.
            config_port = int(self.port or _pick_free_port(self.host))
            config = self._build_config(
                models=list(self._registered_models.values()),
                port=config_port,
            )
            old_proc = self._proc
            if old_proc is not None:
                self._terminate_process(old_proc)
            self._proc = None
            self._started = False
            self._stopping = False
            self._stop_event.clear()
            self.port = config_port
            config_dir = self._prepare_working_dir()
            config_path = self._write_config_at(config_dir, config)
            self._spawn_and_wait_healthy(
                config_path,
                reset_restarts=True,
                timeout_error_cls=AudioCppModelLoadError,
                timeout_prefix="Could not restart audio.cpp with a static model config",
            )
            return {"model": safe_id, "registered": True, "config_fallback": True}

    def unload_models(
        self,
        model_ids: Optional[Iterable[str]] = None,
        *,
        cancel_event: Any = None,
    ) -> Dict[str, Any]:
        """Unload model memory. An empty id list unloads every loaded model."""
        ids = [self._sanitize_model_id(item) for item in (model_ids or []) if str(item or "").strip()]
        self._ensure_ready()
        if ids:
            payload = self._request(
                "POST",
                "/v1/tasks/unload_models",
                json_body={"model_ids": ids},
                cancel_event=cancel_event,
            )
            if self._active_model in ids:
                self._active_model = ""
        else:
            payload = self._request(
                "POST",
                "/v1/tasks/unload_all_models",
                cancel_event=cancel_event,
            )
            self._active_model = ""
        self.touch_activity()
        return payload if isinstance(payload, dict) else {"unloaded": ids}

    def unload_all_models(self, *, cancel_event: Any = None) -> Dict[str, Any]:
        return self.unload_models(None, cancel_event=cancel_event)

    def check_idle_unload(self, now: Optional[float] = None) -> bool:
        """Unload the active model when it has been idle past the timer."""
        if self.idle_unload_minutes <= 0 or not self._active_model:
            return False
        current = self._clock() if now is None else float(now)
        elapsed = current - float(self._last_activity)
        if elapsed < self.idle_unload_minutes * 60.0:
            return False
        try:
            self.unload_all_models()
        except AudioCppServerError:
            return False
        return True

    # -- task execution --------------------------------------------------

    @staticmethod
    def _parse_task_payload(payload: Any, *, fallback_rate: int = 0) -> AudioCppTaskResult:
        if isinstance(payload, (bytes, bytearray)):
            raw_bytes = bytes(payload)
            rate, channels, _duration = wav_info(raw_bytes)
            return AudioCppTaskResult(
                audio=raw_bytes,
                sample_rate=rate or fallback_rate,
                channels=channels,
                raw={},
            )
        if not isinstance(payload, Mapping):
            raise AudioCppServerError("The audio.cpp task response is not a JSON object.")
        audio_b64 = payload.get("audio")
        if not audio_b64:
            named = payload.get("named_audio_outputs")
            if isinstance(named, list) and named:
                first = named[0]
                if isinstance(first, Mapping):
                    audio_b64 = first.get("audio") or first.get("data")
        try:
            audio = _decode_b64(audio_b64) if audio_b64 else b""
        except Exception as exc:
            raise AudioCppServerError(
                f"The audio.cpp server returned invalid base64 audio: {exc}"
            ) from exc
        if not audio:
            raise AudioCppServerError("The audio.cpp server returned empty audio.")
        rate, channels, _duration = wav_info(audio)
        reported_rate = int(payload.get("sample_rate") or 0)
        words = payload.get("words")
        if not isinstance(words, list):
            words = []
        return AudioCppTaskResult(
            audio=audio,
            sample_rate=rate or reported_rate or fallback_rate or 24000,
            channels=channels or int(payload.get("channels") or 1),
            text=str(payload.get("text") or ""),
            language=str(payload.get("language") or ""),
            words=[dict(item) for item in words if isinstance(item, Mapping)],
            named_audio_outputs=[dict(item) for item in (payload.get("named_audio_outputs") or []) if isinstance(item, Mapping)],
            artifacts=[dict(item) for item in (payload.get("artifacts") or []) if isinstance(item, Mapping)],
            timing=dict(payload.get("timing") or {}),
            raw=dict(payload),
        )

    def run_task(
        self,
        model_id: str,
        request: Mapping[str, Any],
        *,
        cancel_event: Any = None,
        timeout: Optional[float] = None,
    ) -> AudioCppTaskResult:
        """Run one offline synthesis request through ``POST /v1/tasks/run``."""
        safe_id = self._sanitize_model_id(model_id)
        payload = self._request(
            "POST",
            "/v1/tasks/run",
            json_body={"model": safe_id, "request": dict(request)},
            timeout=timeout,
            cancel_event=cancel_event,
        )
        result = self._parse_task_payload(payload)
        self.touch_activity()
        return result

    def speech(
        self,
        model_id: str,
        input_text: str,
        *,
        voice: Optional[str] = None,
        voice_ref: Optional[Any] = None,
        reference_text: Optional[str] = None,
        language: Optional[str] = None,
        options: Optional[Mapping[str, Any]] = None,
        instruct: Optional[str] = None,
        speed: Optional[float] = None,
        seed: Optional[Any] = None,
        response_format: str = "wav",
        cancel_event: Any = None,
        timeout: Optional[float] = None,
    ) -> Tuple[bytes, Dict[str, Any]]:
        """Run an OpenAI-style offline speech request."""
        body: Dict[str, Any] = {
            "model": self._sanitize_model_id(model_id),
            "input": input_text,
            "response_format": response_format,
        }
        if voice:
            body["voice"] = voice
        if voice_ref is not None:
            body["voice_ref"] = voice_ref
        if reference_text:
            body["reference_text"] = reference_text
        if language:
            body["language"] = language
        if options:
            body["options"] = dict(options)
        if instruct:
            body["instruct"] = instruct
        if speed is not None:
            body["speed"] = float(speed)
        if seed is not None:
            body["seed"] = seed
        content = self._request(
            "POST",
            "/v1/audio/speech",
            json_body=body,
            timeout=timeout,
            cancel_event=cancel_event,
            expect_bytes=True,
        )
        if isinstance(content, (bytes, bytearray)):
            audio = bytes(content)
            if audio[:1] == b"{":
                try:
                    payload = json.loads(audio.decode("utf-8"))
                    if isinstance(payload, dict) and payload.get("audio"):
                        return _decode_b64(payload["audio"]), dict(payload.get("timing") or {})
                except Exception:
                    pass
            return audio, {}
        return b"", {}

    def stream_task(
        self,
        model_id: str,
        request: Mapping[str, Any],
        *,
        cancel_event: Any = None,
        timeout: Optional[float] = None,
    ) -> Iterator[AudioCppStreamChunk]:
        """Stream ``POST /v1/tasks/stream`` events (``stream_format=sse``)."""
        if cancel_event is not None and cancel_event.is_set():
            raise AudioCppRequestCancelled("The audio.cpp stream was cancelled.")
        self._ensure_ready()
        base = self.base_url
        if not base:
            raise AudioCppServerError("The audio.cpp server address is not available.")
        safe_id = self._sanitize_model_id(model_id)
        body: Dict[str, Any] = {
            "model": safe_id,
            "request": dict(request),
            "stream_format": "sse",
        }
        url = f"{base}/v1/tasks/stream"
        request_timeout = float(timeout if timeout is not None else self.request_timeout)
        self.touch_activity()
        client = self._make_client()
        with self._active_request_lock:
            self._active_clients.add(client)
        stream = getattr(client, "stream", None)
        if not callable(stream):
            with self._active_request_lock:
                self._active_clients.discard(client)
            self._close_client(client)
            payload = self._request(
                "POST",
                "/v1/tasks/stream",
                json_body={"model": safe_id, "request": dict(request)},
                timeout=request_timeout,
                cancel_event=cancel_event,
            )
            yield from self._chunks_from_stream_payload(payload)
            return
        stop_flag = self._stop_event
        deadline = self._clock() + request_timeout
        yielded_event_audio = False
        try:
            stream_cm = stream("POST", url, json=body, timeout=request_timeout)
            if hasattr(stream_cm, "__enter__"):
                response = stream_cm.__enter__()
                exit_stream = lambda: stream_cm.__exit__(None, None, None)
            else:
                response = stream_cm
                exit_stream = lambda: getattr(response, "close", lambda: None)()
            stream_finished = threading.Event()

            def _close_stream_client() -> None:
                close_response = getattr(response, "close", None)
                if callable(close_response):
                    try:
                        close_response()
                    except Exception:
                        pass
                self._close_client(client)
                if not _is_real_httpx(client):
                    close_client = getattr(client, "close", None)
                    if callable(close_client):
                        try:
                            close_client()
                        except Exception:
                            pass

            def _stream_watchdog() -> None:
                while not stream_finished.wait(0.02):
                    cancelled = bool(
                        cancel_event is not None
                        and getattr(cancel_event, "is_set", lambda: False)()
                    )
                    if cancelled or stop_flag.is_set() or self._clock() >= deadline:
                        _close_stream_client()
                        return

            watcher = threading.Thread(
                target=_stream_watchdog,
                name="abogen-audiocpp-stream-watchdog",
                daemon=True,
            )
            watcher.start()
            try:
                status = int(getattr(response, "status_code", 200) or 0)
                if status >= 400:
                    content = _response_content(response)
                    content_text = content.decode("utf-8", "replace")
                    parsed_err: Any = {}
                    if content_text.lstrip().startswith("{"):
                        try:
                            parsed_err = json.loads(content_text)
                        except Exception:
                            parsed_err = {}
                    message, code = _error_details(parsed_err, content_text or f"HTTP {status}")
                    combined = f"{message} {code} {content_text} {self.stderr_excerpt()}"
                    if status == 503 and not _is_oom_text(combined):
                        raise AudioCppServerBusyError(message, status_code=status, code=code or "server_busy", response_body=content_text)
                    if _is_oom_text(combined):
                        raise AudioCppOutOfMemoryError(message, status_code=status, code=code or "out_of_memory", response_body=content_text)
                    raise AudioCppServerError(message, status_code=status, code=code, response_body=content_text)
                headers = _response_headers(response)
                content_type = headers.get("content-type", "").lower()
                if "text/event-stream" in content_type or (
                    getattr(response, "iter_lines", None) is not None and "json" not in content_type
                ):
                    lines = getattr(response, "iter_lines", None)
                    if not callable(lines):
                        payload = _response_json(response)
                        yield from self._chunks_from_stream_payload(payload)
                        return
                    done_seen = False
                    for raw_line in lines():
                        if (cancel_event is not None and cancel_event.is_set()) or stop_flag.is_set():
                            raise AudioCppRequestCancelled("The audio.cpp stream was cancelled.")
                        if self._clock() >= deadline:
                            raise AudioCppRequestTimeout("The audio.cpp stream timed out.")
                        if isinstance(raw_line, (bytes, bytearray)):
                            line = raw_line.decode("utf-8", "replace")
                        else:
                            line = str(raw_line or "")
                        line = line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_text = line[5:].strip()
                        if data_text in {"[DONE]", "done"}:
                            done_seen = True
                            break
                        try:
                            event_payload = json.loads(data_text)
                        except Exception:
                            continue
                        if not isinstance(event_payload, dict):
                            continue
                        frame_type = str(event_payload.get("type") or "")
                        if frame_type == "error" or ("error" in event_payload and frame_type not in {"task.stream.event", "task.stream.done"}):
                            error_obj = event_payload.get("error")
                            raw_message = (
                                error_obj.get("message")
                                if isinstance(error_obj, Mapping)
                                else error_obj
                            )
                            message = str(raw_message) if raw_message else ""
                            raise AudioCppServerError(message or "The audio.cpp stream failed.")
                        if frame_type == "task.stream.event" or ("event" in event_payload and frame_type != "task.stream.done"):
                            event = event_payload.get("event") if isinstance(event_payload.get("event"), Mapping) else event_payload
                            chunk = self._chunk_from_event(event or {})
                            if chunk is not None:
                                if chunk.audio:
                                    yielded_event_audio = True
                                yield chunk
                        elif frame_type == "task.stream.done" or "result" in event_payload:
                            result = event_payload.get("result")
                            if isinstance(result, Mapping):
                                if yielded_event_audio:
                                    final_chunk = AudioCppStreamChunk(
                                        audio=b"",
                                        sample_rate=int(result.get("sample_rate") or 0),
                                        is_final=True,
                                        words=[
                                            dict(item)
                                            for item in (result.get("words") or [])
                                            if isinstance(item, Mapping)
                                        ]
                                        if isinstance(result.get("words"), list)
                                        else [],
                                        result=dict(result),
                                        raw=dict(result),
                                    )
                                    yield final_chunk
                                else:
                                    result_chunk = self._chunk_from_result(result)
                                    if result_chunk is not None:
                                        yield result_chunk
                    if not done_seen:
                        return
                else:
                    payload = _response_json(response)
                    yield from self._chunks_from_stream_payload(payload)
            except AudioCppServerError:
                raise
            except Exception as exc:
                if (cancel_event is not None and cancel_event.is_set()) or stop_flag.is_set():
                    raise AudioCppRequestCancelled("The audio.cpp stream was cancelled.") from exc
                raise AudioCppServerError(f"The audio.cpp stream failed: {exc}") from exc
            finally:
                stream_finished.set()
                try:
                    exit_stream()
                except Exception:
                    pass
        finally:
            with self._active_request_lock:
                self._active_clients.discard(client)
            self._close_client(client)
            if not _is_real_httpx(client):
                close = getattr(client, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        pass

    def _chunk_from_event(self, event: Mapping[str, Any]) -> Optional[AudioCppStreamChunk]:
        audio_b64 = event.get("audio")
        audio = b""
        if audio_b64:
            try:
                audio = _decode_b64(audio_b64)
            except Exception as exc:
                raise AudioCppServerError(f"Invalid streaming audio chunk: {exc}") from exc
        rate, channels, _duration = wav_info(audio)
        words = event.get("word_timestamps")
        return AudioCppStreamChunk(
            audio=audio,
            sample_rate=rate,
            channels=channels,
            is_final=bool(event.get("is_final")),
            words=[dict(item) for item in words if isinstance(item, Mapping)] if isinstance(words, list) else [],
            raw=dict(event),
        )

    def _chunk_from_result(self, result: Mapping[str, Any]) -> Optional[AudioCppStreamChunk]:
        audio_b64 = result.get("audio")
        try:
            audio = _decode_b64(audio_b64) if audio_b64 else b""
        except Exception as exc:
            raise AudioCppServerError(f"Invalid streaming result audio: {exc}") from exc
        if not audio:
            return None
        rate, channels, _duration = wav_info(audio)
        words = result.get("words")
        return AudioCppStreamChunk(
            audio=audio,
            sample_rate=rate or int(result.get("sample_rate") or 0),
            channels=channels,
            is_final=True,
            words=[dict(item) for item in words if isinstance(item, Mapping)] if isinstance(words, list) else [],
            result=dict(result),
            raw=dict(result),
        )

    def _chunks_from_stream_payload(self, payload: Any) -> Iterator[AudioCppStreamChunk]:
        if not isinstance(payload, Mapping):
            return
        yielded_audio = False
        events = payload.get("events")
        if isinstance(events, list):
            for event in events:
                if isinstance(event, Mapping):
                    chunk = self._chunk_from_event(event)
                    if chunk is not None:
                        if chunk.audio:
                            yielded_audio = True
                        yield chunk
        result = payload.get("result")
        if isinstance(result, Mapping):
            if yielded_audio:
                yield AudioCppStreamChunk(
                    audio=b"",
                    sample_rate=int(result.get("sample_rate") or 0),
                    is_final=True,
                    words=[
                        dict(item)
                        for item in (result.get("words") or [])
                        if isinstance(item, Mapping)
                    ]
                    if isinstance(result.get("words"), list)
                    else [],
                    result=dict(result),
                    raw=dict(result),
                )
                return
            chunk = self._chunk_from_result(result)
            if chunk is not None:
                yield chunk

    # -- forced alignment ------------------------------------------------

    def align(
        self,
        model_id: str,
        audio: bytes,
        text: str,
        language: str = "",
        *,
        cancel_event: Any = None,
        timeout: Optional[float] = None,
    ) -> AudioCppAlignmentResult:
        """Call ``POST /v1/audio/alignments`` with an uploaded WAV."""
        safe_id = self._sanitize_model_id(model_id)
        data = {"model": safe_id, "text": str(text or "")}
        if language:
            data["language"] = str(language)
        files = {"file": ("audio.wav", bytes(audio or b""), "audio/wav")}
        payload = self._request(
            "POST",
            "/v1/audio/alignments",
            data=data,
            files=files,
            timeout=timeout,
            cancel_event=cancel_event,
        )
        if not isinstance(payload, Mapping):
            raise AudioCppServerError("The audio.cpp alignment response is not a JSON object.")
        words = payload.get("words")
        return AudioCppAlignmentResult(
            words=[dict(item) for item in words if isinstance(item, Mapping)] if isinstance(words, list) else [],
            text=str(payload.get("text") or ""),
            language=str(payload.get("language") or language or ""),
            timing=dict(payload.get("timing") or {}),
            raw=dict(payload),
        )

    def request_server_cancel(self, model_id: str = "") -> bool:
        """Best-effort call to a server-side task cancellation endpoint.

        The v0.9.9 HTTP contract has no cancellation endpoint; client-side
        disconnect cancels streaming runs. This helper is provided for builds
        that add one and returns ``False`` silently when unsupported.
        """
        try:
            base = self.base_url
            if not base:
                return False
            client = self._make_client()
            try:
                body = {"model": self._sanitize_model_id(model_id)} if model_id else {}
                response = self._call_http(
                    client,
                    "POST",
                    f"{base}/v1/tasks/cancel",
                    json=body,
                    timeout=2.0,
                )
                return int(getattr(response, "status_code", 0) or 0) < 400
            finally:
                self._close_client(client)
        except Exception:
            return False

    def __enter__(self) -> "AudioCppServerClient":
        return self.start()

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.stop()

    def __del__(self) -> None:  # pragma: no cover - best effort
        try:
            if getattr(self, "_proc", None) is not None:
                self.stop(force=True)
        except Exception:
            pass


def cleanup_orphaned_audiocpp_servers() -> int:
    """Terminate ``audiocpp_server`` processes left by a dead Abogen process.

    Only servers using our generated ``abogen-audiocpp-*/server.json`` config
    whose parent process is no longer an Abogen process are touched.
    """
    if not sys.platform.startswith("linux"):
        return 0
    proc_root = Path("/proc")
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return 0
    cleaned: List[int] = []
    server_names = {"audiocpp_server", "audiocpp_server.exe"}
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == os.getpid():
            continue
        try:
            if entry.stat().st_uid != os.getuid():
                continue
            raw = (entry / "cmdline").read_bytes()
            argv = [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]
        except OSError:
            continue
        if not argv or Path(argv[0]).name not in server_names:
            continue
        config_path = ""
        for index, argument in enumerate(argv):
            if argument == "--config" and index + 1 < len(argv):
                config_path = argv[index + 1]
                break
        if not config_path:
            continue
        config_file = Path(config_path)
        if config_file.name != "server.json" or not config_file.parent.name.startswith("abogen-audiocpp-"):
            continue
        try:
            stat_text = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            fields = stat_text.rsplit(")", 1)[1].split()
            ppid = int(fields[1])
        except (OSError, IndexError, ValueError):
            continue
        parent_alive = False
        if ppid > 1:
            try:
                parent_cmdline = (
                    (proc_root / str(ppid) / "cmdline")
                    .read_bytes()
                    .decode("utf-8", "replace")
                    .lower()
                )
                parent_alive = "abogen" in parent_cmdline
            except OSError:
                parent_alive = False
        if parent_alive:
            continue
        try:
            os.kill(pid, signal.SIGTERM)
            cleaned.append(pid)
            cfg_dir = config_file.parent
            if cfg_dir.is_dir() and not cfg_dir.is_symlink() and cfg_dir.name.startswith("abogen-audiocpp-"):
                if cfg_dir.lstat().st_uid == os.getuid():
                    shutil.rmtree(cfg_dir, ignore_errors=True)
        except OSError:
            continue
    if cleaned:
        _log.warning(
            "Cleaned up orphaned audio.cpp server process(es): %s",
            ", ".join(str(item) for item in cleaned),
        )
    return len(cleaned)


__all__ = [
    "cleanup_orphaned_audiocpp_servers",
    "sanitize_model_id",
    "AudioCppAlignmentResult",
    "AudioCppManagementUnavailable",
    "AudioCppModelLoadError",
    "AudioCppOutOfMemoryError",
    "AudioCppRequestCancelled",
    "AudioCppRequestTimeout",
    "AudioCppServerBusyError",
    "AudioCppServerClient",
    "AudioCppServerCrashed",
    "AudioCppServerError",
    "AudioCppStreamChunk",
    "AudioCppTaskResult",
    "AudioCppUnsupportedModelError",
    "decode_wav_pcm",
    "wav_duration",
    "wav_info",
]
