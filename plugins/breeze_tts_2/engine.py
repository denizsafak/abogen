"""Breeze-TTS-2 Local optional engine (``audio.cpp`` server runtime).

The plugin does not import a Python inference package: it supervises the
managed ``audiocpp_server`` binary that the native runtime installer places in
the ``breeze_tts_2`` runtime folder. One server process is started per warm
model, on a free loopback port, with a throwaway challenge model id, and it is
terminated (plus unloaded) as soon as the residency manager releases the
engine, so a GPU is never held by an idle server.
"""

from __future__ import annotations

import base64
import inspect
import io
import json
import logging
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
from collections import deque
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

import numpy as np

from abogen.tts_plugin.errors import InvalidInputError, ModelLoadError, ModelNotFoundError
from abogen.tts_plugin.optional_engine import OptionalLocalEngine

BREEZE_SAMPLE_RATE = 24000
BREEZE_DEFAULT_MODEL = "BreezeBlue/breeze-tts-2"
BREEZE_ENGINE_ID = "breeze_tts_2"

#: Default guidance passed when the caller does not override it. audio.cpp's
#: Breeze-TTS-2 backend uses 1.0 by default for both voice design and cloning;
#: higher values (such as 4.0) over-saturate and distort the generated audio.
BREEZE_DESIGN_GUIDANCE = 1.0
BREEZE_CLONE_GUIDANCE = 1.0

#: GGUF file names the model store publishes for the three shipped variants,
#: most preferred first.
BREEZE_GGUF_PREFERENCES: tuple[str, ...] = (
    "breeze-tts-2-q8_0.gguf",
    "breeze-tts-2-q4_k.gguf",
    "breeze-tts-2-bf16.gguf",
)

#: Names used by the native runtime bundle on POSIX and Windows.
BREEZE_SERVER_NAMES: tuple[str, ...] = ("audiocpp_server", "audiocpp_server.exe")

#: Startup budget for a cold server launch (weights are mmapped lazily, but
#: the first launch can still wait on a slow disk).
BREEZE_STARTUP_TIMEOUT = 120.0

_log = logging.getLogger("abogen.worker")


# ---------------------------------------------------------------------------
# Availability helpers
# ---------------------------------------------------------------------------


def _native_runtime_module() -> Any:
    """Import ``native_runtime`` lazily, tolerating an absent/older module.

    The native runtime installer module is developed independently of this
    plugin, so every helper it provides is optional here: a worktree without it
    still reports the plugin as unavailable instead of failing to import.
    """
    try:
        from abogen.application.engines import native_runtime
    except Exception:
        return None
    return native_runtime


def _is_executable(path: Path) -> bool:
    """Return True when ``path`` looks runnable on this platform."""
    try:
        if path.suffix.lower() == ".exe":
            return path.is_file()
        return path.is_file() and os.access(path, os.X_OK)
    except OSError:
        return False


def _search_server_binary(root: Path) -> Optional[Path]:
    """Find the packaged ``audiocpp_server`` binary below a runtime folder."""
    if not root.is_dir():
        return None
    places = (
        root,
        root / "bin",
        root / "runtime",
        root / "runtime" / "bin",
        root / "source",
        root / "source" / "build",
        root / "source" / "build" / "bin",
    )
    for folder in places:
        for name in BREEZE_SERVER_NAMES:
            candidate = folder / name
            if _is_executable(candidate):
                return candidate
    for name in BREEZE_SERVER_NAMES:
        try:
            for candidate in root.rglob(name):
                if _is_executable(candidate):
                    return candidate
        except OSError:
            continue
    return None


def _cleanup_orphaned_audiocpp_servers() -> int:
    """Terminate audio.cpp servers left behind by a dead Abogen process.

    Old builds could drop a supervised runtime without stopping its server;
    because the server runs in its own session it survived app restarts and
    kept holding GPU memory. Only servers whose parent is no longer an Abogen
    process (reparented after a crash/restart) and whose config lives in our
    ``abogen-audiocpp-*`` temp folder are touched.
    """
    if not sys.platform.startswith("linux"):
        return 0
    proc_root = Path("/proc")
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return 0
    cleaned: List[int] = []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == os.getpid():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
            argv = [
                part.decode("utf-8", "replace")
                for part in raw.split(b"\0")
                if part
            ]
        except OSError:
            continue
        if not argv or Path(argv[0]).name not in BREEZE_SERVER_NAMES:
            continue
        config_path = ""
        for index, argument in enumerate(argv):
            if argument == "--config" and index + 1 < len(argv):
                config_path = argv[index + 1]
                break
        if not config_path:
            continue
        config_file = Path(config_path)
        if (
            config_file.name != "server.json"
            or not config_file.parent.name.startswith("abogen-audiocpp-")
        ):
            continue
        try:
            stat_text = (entry / "stat").read_text(
                encoding="utf-8", errors="replace"
            )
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
        except OSError:
            continue
    if cleaned:
        _log.warning(
            "Cleaned up orphaned audio.cpp server process(es): %s",
            ", ".join(str(item) for item in cleaned),
        )
    return len(cleaned)


def _runtime_dir_binary(engine_id: str = BREEZE_ENGINE_ID) -> Optional[Path]:
    """Look for the server inside the installed ``engine_id`` runtime."""
    try:
        from abogen.application.engines.runtime_manager import RuntimeManager
    except Exception:
        return None
    try:
        manager = RuntimeManager()
        status = manager.status(engine_id)
        if not getattr(status, "installed", False):
            return None
        roots: List[Path] = []
        locate = getattr(manager, "locate_runtime_dir", None)
        if callable(locate):
            located = locate(engine_id)
            if located is not None:
                roots.append(Path(located))
        roots.append(Path(manager.runtime_dir(engine_id)))
    except Exception:
        return None
    for root in roots:
        found = _search_server_binary(root)
        if found is not None:
            return found
    return None


def _find_installed_binary(engine_id: str = BREEZE_ENGINE_ID) -> Optional[str]:
    """Return the installed ``audiocpp_server`` path, or None.

    The native runtime module is asked first (it knows the exact bundle
    layout), then the runtime folder is scanned, and finally ``PATH`` is
    checked so a system-wide build still works.
    """
    module = _native_runtime_module()
    finder = getattr(module, "find_installed_audiocpp_binary", None)
    if callable(finder):
        for args, kwargs in (
            ((engine_id,), {}),
            ((), {"engine_id": engine_id}),
            ((), {}),
        ):
            try:
                found = finder(*args, **kwargs)
            except TypeError:
                continue
            except Exception:
                break
            if found:
                path = Path(str(found))
                if path.is_file():
                    return str(path)
            break
    located = _runtime_dir_binary(engine_id)
    if located is not None:
        return str(located)
    for name in BREEZE_SERVER_NAMES:
        found = shutil.which(name)
        if found:
            return str(found)
    return None


def is_available() -> bool:
    """Return True when the managed ``audiocpp_server`` binary is installed."""
    return _find_installed_binary() is not None


# ---------------------------------------------------------------------------
# GGUF path materialization
# ---------------------------------------------------------------------------


def _find_gguf_file(model_path: Path) -> Path:
    """Return the GGUF file inside ``model_path`` (file or folders)."""
    path = Path(model_path).expanduser()
    if path.is_file():
        if path.suffix.lower() != ".gguf":
            raise ModelNotFoundError(
                f"Breeze-TTS-2 expects a .gguf weight file, got: {path.name}"
            )
        return path
    if not path.is_dir():
        raise ModelNotFoundError(
            f"Breeze-TTS-2 weights were not found: {path}. Install the model from Models."
        )
    candidates = [item for item in path.rglob("*.gguf") if item.is_file()]
    if not candidates:
        raise ModelNotFoundError(
            f"No .gguf weights were found in {path}. Install the model from Models."
        )

    def _rank(item: Path) -> Tuple[int, str]:
        name = item.name.lower()
        for index, preferred in enumerate(BREEZE_GGUF_PREFERENCES):
            if name == preferred:
                return index, name
        return len(BREEZE_GGUF_PREFERENCES), name

    return sorted(candidates, key=_rank)[0]


def _materialize_gguf_path(model_path: Path) -> Path:
    """Return a ``.gguf`` path that survives the runtime's path canonicalization.

    Hugging Face snapshot folders link ``model.gguf`` to an extensionless blob
    (``blobs/<sha>``). ``audio.cpp`` canonicalizes the path before it reads the
    file, which strips the extension and makes the runtime reject the file. A
    hardlink named ``.<stem>.audiocpp.gguf`` beside the snapshot entry keeps a
    real ``.gguf`` name while sharing the same bytes; a symlink or a copy is
    used when the two locations live on different filesystems (``EXDEV``).
    """
    source = _find_gguf_file(Path(model_path))
    try:
        resolved = source.resolve(strict=True)
    except OSError as exc:
        raise ModelNotFoundError(
            f"Breeze-TTS-2 GGUF file is unreadable: {source}"
        ) from exc

    needs_alias = not source.name.lower().endswith(".gguf")
    if source.is_symlink() and not resolved.name.lower().endswith(".gguf"):
        needs_alias = True
    if not needs_alias:
        return source

    alias = source.parent / f".{source.stem}.audiocpp.gguf"
    try:
        alias_stat = alias.stat()
        source_stat = resolved.stat()
        if alias_stat.st_size == source_stat.st_size and (
            alias_stat.st_ino == source_stat.st_ino
            or alias_stat.st_mtime_ns == source_stat.st_mtime_ns
        ):
            return alias
    except OSError:
        pass

    if alias.is_symlink() or alias.exists():
        try:
            alias.unlink()
        except OSError:
            pass

    try:
        os.link(resolved, alias)
        return alias
    except OSError:
        # Cross-device caches, restricted directories and filesystems without
        # hardlinks all land here; a symlink or copy still exposes the bytes.
        pass

    try:
        os.symlink(resolved, alias)
        return alias
    except OSError:
        pass

    try:
        shutil.copy2(resolved, alias)
        return alias
    except OSError as exc:
        raise ModelLoadError(
            "Could not expose the Breeze-TTS-2 GGUF file to the audio runtime: "
            f"{exc}"
        ) from exc


# ---------------------------------------------------------------------------
# Small value helpers
# ---------------------------------------------------------------------------


def _as_float(value: Any) -> Optional[float]:
    """Coerce a parameter to float, keeping None/booleans out."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> Optional[int]:
    """Coerce a parameter to int, keeping None/booleans out."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None


def _as_text(value: Any) -> str:
    """Return a trimmed string for an optional text parameter."""
    if value is None:
        return ""
    try:
        return str(value).strip()
    except Exception:
        return ""


def _free_loopback_port() -> int:
    """Bind an ephemeral loopback port and hand the number to the server."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _model_ids(payload: Any) -> List[str]:
    """Collect model ids from a ``/v1/models`` style payload."""
    if isinstance(payload, dict):
        items = payload.get("data")
        if not isinstance(items, list):
            items = payload.get("models")
        if not isinstance(items, list):
            single = payload.get("id")
            return [str(single)] if single else []
    elif isinstance(payload, list):
        items = payload
    else:
        return []
    ids: List[str] = []
    for item in items:
        if isinstance(item, str):
            ids.append(item)
        elif isinstance(item, dict):
            value = item.get("id") or item.get("model") or item.get("name")
            if value:
                ids.append(str(value))
    return ids


def _decode_wav_bytes(data: bytes) -> Tuple[np.ndarray, int]:
    """Decode WAV bytes into a mono float32 array and its sample rate."""
    if not data:
        raise ModelLoadError("The audio.cpp server returned empty audio.")
    try:
        import soundfile as sf

        audio, sample_rate = sf.read(io.BytesIO(data), dtype="float32")
    except ImportError:
        audio, sample_rate = _decode_wav_with_stdlib(data)
    array = np.asarray(audio, dtype=np.float32)
    if array.ndim > 1:
        array = array.mean(axis=1)
    return array.reshape(-1), int(sample_rate or BREEZE_SAMPLE_RATE)


def _decode_wav_with_stdlib(data: bytes) -> Tuple[np.ndarray, int]:
    """Fallback PCM decoder used when libsndfile is unavailable."""
    with wave.open(io.BytesIO(data), "rb") as handle:
        channels = max(1, int(handle.getnchannels()))
        width = int(handle.getsampwidth())
        sample_rate = int(handle.getframerate())
        frames = handle.readframes(handle.getnframes())
    if width == 2:
        array = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 4:
        array = np.frombuffer(frames, dtype="<i4").astype(np.float32) / 2147483648.0
    elif width == 1:
        array = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ModelLoadError(f"Unsupported WAV sample width: {width}")
    if channels > 1 and array.size % channels == 0:
        array = array.reshape(-1, channels).mean(axis=1)
    return array.astype(np.float32), sample_rate


def _decode_speech_response(raw: bytes) -> Tuple[np.ndarray, int]:
    """Decode the JSON (``{"audio": "<base64 WAV>"}``) speech response."""
    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError as exc:
        raise ModelLoadError(
            "The audio.cpp server returned a response that is not JSON: "
            f"{raw[:200]!r}"
        ) from exc
    encoded = payload.get("audio") if isinstance(payload, dict) else None
    if not isinstance(encoded, str) or not encoded:
        raise ModelLoadError(
            "The audio.cpp server response did not contain base64 audio data"
        )
    try:
        wav_bytes = base64.b64decode(encoded, validate=False)
    except Exception as exc:
        raise ModelLoadError(
            f"The audio.cpp server returned invalid base64 audio: {exc}"
        ) from exc
    return _decode_wav_bytes(wav_bytes)


# ---------------------------------------------------------------------------
# audio.cpp server runtime
# ---------------------------------------------------------------------------


class AudioCppServerRuntime:
    """Supervise one ``audiocpp_server`` process for a single GGUF model.

    The runtime owns a private ``server.json`` in a 0700 temp folder, a random
    challenge model id (so a stale server on the port can never be mistaken for
    ours), and the child process. ``close()`` unloads models, terminates the
    process and removes the temp folder.
    """

    def __init__(
        self,
        model_path: Path,
        *,
        device: str = "cpu",
        server_bin: Optional[Path] = None,
        cpu_threads: Optional[int] = None,
        startup_timeout: float = BREEZE_STARTUP_TIMEOUT,
        autostart: bool = True,
        logger: Optional[logging.Logger] = None,
        family: str = "breeze_tts",
        engine_id: str = BREEZE_ENGINE_ID,
        sample_rate: int = BREEZE_SAMPLE_RATE,
    ) -> None:
        self.model_path = Path(str(model_path)).expanduser().absolute()
        self.device = _as_text(device).lower() or "cpu"
        self.family = _as_text(family) or "breeze_tts"
        self.engine_id = _as_text(engine_id) or BREEZE_ENGINE_ID
        self.server_bin: Optional[Path] = (
            Path(str(server_bin)).expanduser() if server_bin else None
        )
        self.model_id = f"{self.family}-{secrets.token_hex(8)}"
        self.host = "127.0.0.1"
        self.port = 0
        self.backend = "cpu"
        self.device_index = 0
        self.backend_label = "CPU"
        self.sample_rate = int(sample_rate or BREEZE_SAMPLE_RATE)
        self._cpu_threads = cpu_threads
        self._startup_timeout = max(1.0, float(startup_timeout))
        self._request_timeout = 600.0
        self._lock = threading.RLock()
        self._request_lock = threading.RLock()
        self._closed = False
        self._proc: Optional[subprocess.Popen[str]] = None
        self._temp_dir: Optional[Path] = None
        self._config_path: Optional[Path] = None
        self._reader: Optional[threading.Thread] = None
        self._lines: Deque[str] = deque(maxlen=200)
        self._log = logger or _log
        # Never route loopback traffic through an environment proxy.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        if autostart:
            self.start()

    # -- lifecycle ------------------------------------------------------

    def start(self) -> "AudioCppServerRuntime":
        """Launch the server and wait until it serves the challenge model."""
        with self._lock:
            if self._closed:
                raise ModelLoadError("audio.cpp server runtime has been closed")
            if self._proc is not None:
                return self
            server_bin = self._resolve_server_binary()
            self.port = self.port or _free_loopback_port()
            backend, index, label = self._select_device(server_bin)
            self.backend = backend
            self.device_index = index
            self.backend_label = label
            self._write_config()
            self._spawn(server_bin)
        try:
            self._wait_until_ready(self._startup_timeout)
        except Exception:
            self.close()
            raise
        return self

    @property
    def alive(self) -> bool:
        """True while the supervised server process is running."""
        proc = self._proc
        if proc is None:
            return not self._closed
        try:
            return proc.poll() is None
        except Exception:
            return False

    def __del__(self) -> None:  # pragma: no cover - interpreter cleanup safety net
        proc = getattr(self, "_proc", None)
        if proc is not None:
            try:
                self._terminate_process(proc)
            except Exception:
                pass

    def close(self) -> None:
        """Unload models, terminate the server and remove the temp folder."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            proc = self._proc
            self._proc = None
            temp_dir = self._temp_dir
            self._temp_dir = None
            config_path = self._config_path
            self._config_path = None
        proc_alive = False
        if proc is not None:
            try:
                proc_alive = proc.poll() is None
            except Exception:
                proc_alive = False
        if proc_alive:
            self._best_effort_unload()
        if proc is not None:
            self._terminate_process(proc)
        reader = self._reader
        self._reader = None
        if (
            reader is not None
            and reader.is_alive()
            and reader is not threading.current_thread()
        ):
            reader.join(timeout=2.0)
        if proc is not None:
            stream = getattr(proc, "stdout", None)
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        if config_path is not None:
            try:
                config_path.unlink()
            except OSError:
                pass
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)

    dispose = close

    # -- launch helpers -------------------------------------------------

    def _resolve_server_binary(self) -> Path:
        if self.server_bin is not None:
            path = self.server_bin
            if path.is_file():
                return path
            raise ModelLoadError(f"audio.cpp server binary is missing: {path}")
        found = _find_installed_binary(self.engine_id)
        if not found:
            raise ModelNotFoundError(
                f"The audio.cpp server is not installed. Install the {self.engine_id} "
                "native runtime from Models."
            )
        return Path(found)

    def _select_device(self, server_bin: Path) -> Tuple[str, int, str]:
        """Pick a device with the native helper, defaulting to CPU safely."""
        prefer_gpu = self.device != "cpu"
        module = _native_runtime_module()
        probe = getattr(module, "probe_audiocpp_devices", None)
        choose = getattr(module, "select_audiocpp_device", None)
        if callable(probe) and callable(choose):
            try:
                devices = probe(str(server_bin))
                backend, index, label = choose(devices, prefer_gpu=prefer_gpu)
                backend_name = _as_text(backend).lower() or "cpu"
                device_index = _as_int(index)
                device_label = _as_text(label)
                return (
                    backend_name,
                    device_index if device_index is not None else 0,
                    device_label or backend_name.upper(),
                )
            except Exception:
                pass
        return "cpu", 0, "CPU"

    def _thread_count(self) -> int:
        if self.backend.lower() != "cpu":
            return 1
        if self._cpu_threads is not None:
            return max(1, int(self._cpu_threads))
        return max(1, int(os.cpu_count() or 1))

    def _write_config(self) -> Path:
        temp_dir = Path(tempfile.mkdtemp(prefix="abogen-audiocpp-"))
        try:
            os.chmod(temp_dir, 0o700)
        except OSError:
            pass
        config_path = temp_dir / "server.json"
        payload = {
            "host": self.host,
            "port": self.port,
            "backend": self.backend,
            "device": self.device_index,
            "threads": self._thread_count(),
            "lazy_load": True,
            "max_loaded_models": 1,
            "models": [
                {
                    "id": self.model_id,
                    "family": self.family,
                    "path": str(self.model_path),
                    "task": "tts",
                    "mode": "offline",
                }
            ],
        }
        data = json.dumps(payload, indent=2).encode("utf-8")
        descriptor = os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        try:
            os.chmod(config_path, 0o600)
        except OSError:
            pass
        self._temp_dir = temp_dir
        self._config_path = config_path
        return config_path

    def _spawn(self, server_bin: Path) -> None:
        _cleanup_orphaned_audiocpp_servers()
        command = [str(server_bin), "--config", str(self._config_path)]
        self._log.info(
            "[model:%s] Launching audio.cpp server "
            "(backend=%s, port=%s, device=%s)",
            self.engine_id,
            self.backend,
            self.port,
            self.device_index,
        )
        popen_kwargs: Dict[str, Any] = {}
        if os.name == "nt":
            # CREATE_NO_WINDOW keeps the console-less build from flashing a
            # terminal for the native server; CREATE_NEW_PROCESS_GROUP lets us
            # signal the whole subtree on shutdown.
            popen_kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            ) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            popen_kwargs["start_new_session"] = True
        try:
            proc = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=os.environ.copy(),
                **popen_kwargs,
            )
        except OSError as exc:
            raise ModelLoadError(
                f"Could not start the audio.cpp server ({server_bin}): {exc}"
            ) from exc
        self._proc = proc
        self._reader = threading.Thread(
            target=self._pump_output,
            name=f"audiocpp-server-{self.port}",
            daemon=True,
        )
        self._reader.start()
        self._log.info(
            "[model:%s pid=%s] Started audio.cpp server "
            "(backend=%s, port=%s)",
            self.engine_id,
            proc.pid,
            self.backend,
            self.port,
        )

    def _pump_output(self) -> None:
        """Stream server stdout/stderr to the worker log."""
        proc = self._proc
        if proc is None:
            return
        stream = getattr(proc, "stdout", None)
        if stream is None:
            return
        try:
            for raw_line in iter(stream.readline, ""):
                line = str(raw_line).rstrip()
                if not line:
                    continue
                self._lines.append(line)
                try:
                    self._log.info("[model:%s] %s", self.engine_id, line)
                except Exception:
                    pass
        except Exception:
            pass

    @staticmethod
    def _send_process_signal(proc: subprocess.Popen[str], terminate: bool) -> None:
        """Signal the supervised server, preferring its own process group."""
        pid = 0
        try:
            pid = int(proc.pid or 0)
        except Exception:
            pid = 0
        if os.name != "nt" and pid > 0:
            try:
                pgid = os.getpgid(pid)
                if pgid == pid and pgid != os.getpgrp():
                    os.killpg(
                        pgid,
                        signal.SIGTERM if terminate else signal.SIGKILL,
                    )
                    return
            except OSError:
                pass
        try:
            if terminate:
                proc.terminate()
            else:
                proc.kill()
        except Exception:
            pass

    def _terminate_process(self, proc: subprocess.Popen[str]) -> None:
        try:
            if proc.poll() is not None:
                return
        except Exception:
            pass
        self._send_process_signal(proc, True)
        try:
            proc.wait(timeout=5.0)
            return
        except Exception:
            pass
        self._send_process_signal(proc, False)
        try:
            proc.wait(timeout=5.0)
        except Exception:
            pass

    def _diagnostics(self, max_lines: int = 5) -> str:
        tail = [line for line in list(self._lines)[-max_lines:] if line.strip()]
        if tail:
            return " last output: " + " | ".join(tail)[-700:]
        return ""

    # -- HTTP -----------------------------------------------------------

    def _url(self, path: str) -> str:
        return f"http://{self.host}:{self.port}{path}"

    def _read_url(self, path: str, *, timeout: float = 5.0) -> bytes:
        request = urllib.request.Request(self._url(path), method="GET")
        with self._opener.open(request, timeout=timeout) as response:
            return response.read()

    def _post_json(
        self, path: str, payload: Dict[str, Any], *, timeout: Optional[float] = None
    ) -> bytes:
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self._url(path),
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with self._opener.open(
                request, timeout=timeout or self._request_timeout
            ) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:400]
            except Exception:
                pass
            raise ModelLoadError(
                f"The audio.cpp server rejected the request ({exc.code})"
                + (f": {detail}" if detail else "")
                + self._diagnostics()
            ) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise ModelLoadError(
                "The audio.cpp server is not reachable on "
                f"{self.host}:{self.port}: {exc}{self._diagnostics()}"
            ) from exc

    def _health_check(self) -> bool:
        try:
            request = urllib.request.Request(self._url("/health"), method="GET")
            with self._opener.open(request, timeout=5.0) as response:
                status = getattr(response, "status", None)
                if status is None:
                    getcode = getattr(response, "getcode", None)
                    status = getcode() if callable(getcode) else 200
                return int(status) == 200
        except Exception:
            return False

    def _challenge_model_listed(self) -> bool:
        try:
            raw = self._read_url("/v1/models")
            payload = json.loads(raw.decode("utf-8", errors="replace"))
        except Exception:
            return False
        return self.model_id in _model_ids(payload)

    def _wait_until_ready(self, timeout: float) -> None:
        deadline = time.monotonic() + max(1.0, float(timeout))
        last_error = "no answer yet"
        while True:
            proc = self._proc
            if proc is None:
                raise ModelLoadError("The audio.cpp server process is not running.")
            try:
                code = proc.poll()
            except Exception:
                code = None
            if code is not None:
                raise ModelLoadError(
                    "The audio.cpp server exited before it became ready"
                    f" (exit code {code}).{self._diagnostics()}"
                )
            if self._health_check():
                if self._challenge_model_listed():
                    return
                last_error = "the model list does not contain the challenge model yet"
            else:
                last_error = "the health endpoint did not report ready"
            if time.monotonic() >= deadline:
                raise ModelLoadError(
                    "The audio.cpp server did not become ready within "
                    f"{int(timeout)}s (last check: {last_error})."
                    f"{self._diagnostics()}"
                )
            time.sleep(0.25)

    def _best_effort_unload(self) -> None:
        """Ask the server to drop its models before the process is stopped."""
        if not self.port:
            return
        try:
            self._post_json("/v1/tasks/unload_all_models", {}, timeout=5.0)
        except Exception:
            pass

    # -- generation -----------------------------------------------------

    def _build_speech_payload(
        self,
        *,
        text: str,
        ref_audio: Optional[Path] = None,
        ref_text: str = "",
        instruct: str = "",
        guidance_scale: Optional[float] = None,
        seed: Optional[int] = None,
        temperature: Optional[float] = None,
        top_k: Optional[int] = None,
        top_p: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Build the exact ``/v1/audio/speech`` payload for every voice mode."""
        payload: Dict[str, Any] = {
            "model": self.model_id,
            "input": text,
            "response_format": "json",
        }
        instructions = _as_text(instruct)
        if instructions:
            payload["instructions"] = instructions
        if ref_audio is not None:
            payload["voice_ref"] = {
                "type": "path",
                "path": str(Path(str(ref_audio)).expanduser().resolve()),
            }
            transcript = _as_text(ref_text)
            if transcript:
                payload["reference_text"] = transcript

        if guidance_scale is not None:
            payload["guidance_scale"] = float(guidance_scale)
        elif ref_audio is None:
            payload["guidance_scale"] = BREEZE_DESIGN_GUIDANCE
        else:
            payload["guidance_scale"] = BREEZE_CLONE_GUIDANCE

        if seed is not None:
            payload["seed"] = int(seed)
        if temperature is not None:
            payload["temperature"] = float(temperature)
        if top_k is not None:
            payload["top_k"] = int(top_k)
        if top_p is not None:
            payload["top_p"] = float(top_p)
        return payload

    def generate(
        self,
        *,
        text: str,
        ref_audio: Optional[Path] = None,
        ref_text: str = "",
        instruct: str = "",
        guidance_scale: Optional[float] = None,
        seed: Optional[int] = None,
        temperature: Optional[float] = None,
        top_k: Optional[int] = None,
        top_p: Optional[float] = None,
    ) -> Tuple[np.ndarray, int]:
        """Synthesize one utterance and return mono float32 audio + rate."""
        spoken = _as_text(text)
        if not spoken:
            raise ModelLoadError("Breeze-TTS-2 synthesis text must not be empty")
        payload = self._build_speech_payload(
            text=spoken,
            ref_audio=ref_audio,
            ref_text=ref_text,
            instruct=instruct,
            guidance_scale=guidance_scale,
            seed=seed,
            temperature=temperature,
            top_k=top_k,
            top_p=top_p,
        )
        with self._request_lock:
            raw = self._post_json("/v1/audio/speech", payload)
        return _decode_speech_response(raw)


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


def _resolve_model_path(model_id: str, model_path: Optional[Path]) -> Path:
    """Return a local GGUF file or weights folder for the runtime."""
    if model_path is not None:
        candidate = Path(model_path).expanduser()
        if candidate.exists():
            return candidate
        raise ModelNotFoundError(
            f"Breeze-TTS-2 weights were not found: {candidate}. Install the model from Models."
        )
    target = (model_id or BREEZE_DEFAULT_MODEL).partition("::")[0].strip()
    candidate = Path(target).expanduser()
    if candidate.exists():
        return candidate
    raise ModelNotFoundError(
        "Breeze-TTS-2 weights are not installed. Install a GGUF variant from "
        "Models before selecting this engine."
    )


def _default_runtime_factory(
    model_id: str,
    model_path: Optional[Path] = None,
    device: str = "cpu",
) -> Any:
    if not is_available():
        raise ModelNotFoundError(
            "The Breeze-TTS-2 audio.cpp runtime is not installed. Install it from "
            "Models in the sidebar and accept its Research & Non-Commercial license."
        )
    try:
        source = _resolve_model_path(model_id, model_path)
        gguf_path = _materialize_gguf_path(source)
        return AudioCppServerRuntime(gguf_path, device=device)
    except (ModelNotFoundError, ModelLoadError):
        raise
    except Exception as exc:
        raise ModelLoadError(f"Failed to load the Breeze-TTS-2 runtime: {exc}") from exc


def _supported_kwargs(func: Any, kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Drop keyword arguments a callable does not declare."""
    try:
        parameters = inspect.signature(func).parameters
    except (TypeError, ValueError):
        return dict(kwargs)
    if any(
        item.kind is inspect.Parameter.VAR_KEYWORD for item in parameters.values()
    ):
        return dict(kwargs)
    return {key: value for key, value in kwargs.items() if key in parameters}


def _audio_array(value: Any) -> np.ndarray:
    """Coerce a runtime result into a mono float32 array."""
    if isinstance(value, (list, tuple)):
        if len(value) == 1:
            return _audio_array(value[0])
        value = np.asarray(value, dtype=np.float32)
    array = np.asarray(value, dtype=np.float32)
    if array.ndim > 1:
        array = array.mean(axis=-1)
    return array.reshape(-1)


class BreezeTTS2Engine(OptionalLocalEngine):
    """Breeze-TTS-2 Local optional engine (Non-Commercial v1.1 weights)."""

    plugin_id = "breeze_tts_2"
    default_voice = ""
    default_language = "en-US"
    speed_range = None

    def __init__(
        self,
        *,
        model_id: str = BREEZE_DEFAULT_MODEL,
        model_path: Optional[Path] = None,
        device: str = "cpu",
        runtime_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.model_id = model_id
        self.model_path = model_path
        self.device = device or "cpu"
        super().__init__(
            voices=(),
            runtime_factory=runtime_factory
            or (
                lambda: _default_runtime_factory(
                    self.model_id, self.model_path, self.device
                )
            ),
            # Releasing the runtime must stop the supervised server, otherwise
            # an idle process keeps the GPU memory mapped after eviction.
            dispose_runtime=lambda runtime: (
                runtime.close() if hasattr(runtime, "close") else None
            ),
        )

    def synthesize_with_runtime(
        self,
        runtime: Any,
        *,
        text: str,
        voice_key: str,
        language: str,
        speed: float,
        clone_wav: Optional[Path],
        clone_transcript: str,
        parameters: Any,
    ) -> Tuple[np.ndarray, int]:
        del voice_key, language, speed
        if clone_wav is not None and not str(clone_transcript or "").strip():
            raise InvalidInputError(
                "Breeze-TTS-2 voice cloning requires a transcript of the reference clip. "
                "Edit this cloned voice and add the spoken text from the audio sample."
            )
        generate = getattr(runtime, "generate", None)
        if not callable(generate):
            raise ModelLoadError(
                "Breeze-TTS-2 runtime does not expose a generate() entry point."
            )
        params = parameters if hasattr(parameters, "get") else {}
        guidance = params.get("guidance_scale")
        if guidance is None:
            guidance = params.get("cfg_scale")
        seed = _as_int(params.get("seed"))
        if seed is not None and seed < 0:
            # A negative sentinel means "let the server pick a random seed".
            seed = None
        kwargs: Dict[str, Any] = {
            "text": text,
            "ref_audio": str(clone_wav) if clone_wav is not None else None,
            "ref_text": str(clone_transcript or ""),
            "instruct": _as_text(params.get("instruct")),
            "guidance_scale": _as_float(guidance),
            "seed": seed,
            "temperature": _as_float(params.get("temperature")),
            "top_k": _as_int(params.get("top_k")),
            "top_p": _as_float(params.get("top_p")),
        }
        kwargs = {
            key: value
            for key, value in _supported_kwargs(generate, kwargs).items()
            if value is not None
        }
        result = generate(**kwargs)
        if isinstance(result, tuple) and len(result) == 2:
            first, second = result
            if isinstance(first, (int, float)) and not isinstance(first, bool):
                return _audio_array(second), int(first or BREEZE_SAMPLE_RATE)
            return _audio_array(first), int(second or BREEZE_SAMPLE_RATE)
        return _audio_array(result), int(
            getattr(runtime, "sample_rate", BREEZE_SAMPLE_RATE) or BREEZE_SAMPLE_RATE
        )


__all__ = [
    "AudioCppServerRuntime",
    "BREEZE_SAMPLE_RATE",
    "BreezeTTS2Engine",
    "is_available",
]
