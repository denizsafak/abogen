"""Client for the isolated engine worker protocol.

This module is intentionally light: it starts a subprocess, exchanges JSON
lines and reads audio files. It never imports an engine package in the main
process. Capability selection happens here, before a worker is asked to load
anything.
"""

from __future__ import annotations

import io
import json
import logging
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

import numpy as np
import soundfile as sf

from abogen.domain.engine_manifest import (
    CAPABILITY_VOICE_CLONING,
    CAPABILITY_VOICE_DESIGN,
    get_engine,
)
from abogen.tts_plugin.engine import Engine, EngineSession
from abogen.tts_plugin.errors import (
    CancelledError,
    ConfigurationError,
    EngineError,
    ModelLoadError,
    ModelNotFoundError,
)
from abogen.tts_plugin.types import (
    AudioFormat,
    AudioSegment,
    Duration,
    SynthesisRequest,
    SynthesizedAudio,
    TokenTiming,
)

_log = logging.getLogger("abogen.worker")

# A long synthesis wait is polled in short slices so cancel_active() stays
# responsive instead of blocking for the whole per-request timeout.
_CANCEL_POLL_SECONDS = 0.25

#: How long a terminated worker gets before it is killed outright. A wedged GPU
#: worker can ignore SIGTERM, and only a kill releases its VRAM.
_STOP_WAIT_SECONDS = 3.0

#: How long a fresh worker gets to report ready. Windows Defender scanning a
#: cold runtime, slow disks and first-run imports regularly exceed the old 45 s
#: deadline, which made a healthy runtime look broken.
_READY_TIMEOUT_SECONDS = 90.0

#: Device variables that keep a CPU worker away from every accelerator API.
_CPU_DEVICE_ENV = (
    "CUDA_VISIBLE_DEVICES",
    "HIP_VISIBLE_DEVICES",
    "ROCR_VISIBLE_DEVICES",
    "ZE_AFFINITY_MASK",
)


def is_cpu_device(device: Any) -> bool:
    """True for CPU devices, including indexed forms such as ``cpu:0``."""
    return str(device or "").strip().lower().startswith("cpu")


def synthesis_timeout_seconds(text: str, device: Any = "") -> float:
    """Scale the synthesis budget by device class.

    CPU inference (and disk-offloaded GPU inference) is far slower than a
    resident GPU model, so the CPU budget is both larger and grows faster with
    the text length.
    """
    length = len(str(text or ""))
    if is_cpu_device(device):
        return max(600.0, min(3600.0, 120.0 + length * 4.0))
    return max(300.0, min(1800.0, 60.0 + length * 1.5))


_HARMLESS_STDERR = (
    "sox could not be found",
    "sox: command not found",
    "if you do not have sox",
    "http://sox.sourceforge.net",
    "if you do (or think that you should) have sox",
    "path variables.",
    "********",
    "exception ignored in: <finalize object",
    "directory not empty:",
    "flash-attn",
    "flash_attn",
    "triton",
    "xformers",
    "warning:",
    "deprecationwarning",
)


def _is_harmless(line: str) -> bool:
    lowered = line.lower()
    return any(marker in lowered for marker in _HARMLESS_STDERR)


#: Progress-bar output from tqdm / huggingface_hub / safetensors. These lines
#: are high-volume, overwritten with carriage returns and carry no diagnostic
#: value, so they must never reach the info log.
_PROGRESS_MARKERS = (
    "%|",
    "it/s",
    "s/it",
    "loading checkpoint shards",
    "fetching ",
    "downloading ",
    "download complete",
    "xet:",
    "bytes/s",
)

_PERCENT_RE = re.compile(r"(\d{1,3})\s*%")


def _is_progress_line(line: str) -> bool:
    """True for tqdm / download progress output that is not a real message."""
    if not line:
        return False
    if "\r" in line:
        return True
    text = line.strip()
    if not text:
        return False
    lowered = text.lower()
    if any(marker in lowered for marker in _PROGRESS_MARKERS):
        return True
    if _PERCENT_RE.search(text) and ("|" in text or text.endswith("%") or "] " in text):
        return True
    return False


def _progress_percent(line: str) -> Optional[float]:
    """Parse a 0..1 progress value from a progress-bar line when present."""
    match = _PERCENT_RE.search(line or "")
    if match is None:
        return None
    try:
        value = float(match.group(1)) / 100.0
    except (TypeError, ValueError):
        return None
    return max(0.0, min(1.0, value))


def _stderr_level(line: str) -> str:
    lowered = (line or "").lower()
    if "traceback" in lowered or "error" in lowered or "exception" in lowered:
        return "error"
    if "warn" in lowered:
        return "warning"
    return "debug"


def _format_bytes(value: Any) -> str:
    """Compact human readable size for log lines (``3.6 GB``, ``512 MB``).

    Intentionally separate from ``domain.model_paths.format_size_bytes``:
    log labels use one decimal for KB/MB/GB, report ``0 MB`` for zero, and
    render invalid values as ``unknown``.
    """
    try:
        size = float(value or 0)
    except (TypeError, ValueError):
        return "unknown"
    if size <= 0:
        return "0 MB"
    for unit, scale in (("GB", 1024.0**3), ("MB", 1024.0**2), ("KB", 1024.0)):
        if size >= scale:
            return f"{size / scale:.1f} {unit}"
    return f"{int(size)} B"


class WorkerProcess:
    """A single long-lived engine worker with a synchronous request API."""

    def __init__(self, engine_id: str) -> None:
        self.engine_id = engine_id
        self._proc: Optional[subprocess.Popen[str]] = None
        self._responses: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self._reader: Optional[threading.Thread] = None
        self._stderr: Optional[threading.Thread] = None
        self._next_id = 0
        self._lock = threading.RLock()
        self._stderr_tail: list[str] = []
        self._closed = False
        self._progress_callback: Optional[Any] = None
        self._active_request_id: Optional[int] = None
        self._cancel_target: Optional[int] = None
        self._cancel_event = threading.Event()
        self._last_memory_stats: Dict[str, int] = {"vram_bytes": 0, "rss_bytes": 0}
        # Every spawn gets a generation; reader threads tag their events with
        # it so a message from a previous process can never be mistaken for
        # the current worker's startup or exit.
        self._generation = 0

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def has_exited(self) -> bool:
        """True only when a spawned process actually terminated (not pre-spawn)."""
        return self._proc is not None and self._proc.poll() is not None

    @property
    def pid(self) -> int:
        proc = self._proc
        if proc is None:
            return 0
        try:
            return int(proc.pid or 0)
        except Exception:
            return 0

    @property
    def last_memory_stats(self) -> Dict[str, int]:
        return dict(self._last_memory_stats)

    @property
    def tag(self) -> str:
        """Log prefix that identifies this worker in the terminal."""
        return f"[model:{self.engine_id} pid={self.pid}]"

    def start(self, device: str = "") -> None:
        with self._lock:
            if self.alive:
                return
            from abogen.application.engines.runtime_manager import get_runtime_manager

            manager = get_runtime_manager()
            status = manager.status(self.engine_id)
            if not status.installed:
                raise ModelNotFoundError(
                    status.reason
                    or f"The {self.engine_id} runtime is not installed. Install it from Models."
                )
            env = manager.worker_environment(self.engine_id, offline=True)
            env["ABOGEN_RUNTIME_SOURCE"] = status.source_dir
            requested_device = str(
                device or os.environ.get("ABOGEN_WORKER_DEVICE", "")
            ).strip().lower()
            if requested_device:
                env["ABOGEN_WORKER_DEVICE"] = requested_device
            if is_cpu_device(requested_device):
                # Hide every accelerator from a CPU worker: engines probe CUDA,
                # ROCm and Intel oneAPI directly and would otherwise initialise
                # the driver (and reserve its memory) on a CPU-only run.
                for name in _CPU_DEVICE_ENV:
                    env[name] = ""
                env["ONEAPI_DEVICE_SELECTOR"] = "opencl:cpu"
            # A previous process may have left an "exit" event behind. Drain it
            # before the new generation starts so it cannot masquerade as a
            # failed startup.
            self._drain_responses()
            self._generation += 1
            generation = self._generation
            cmd = [status.python_path, "-m", "abogen.tts_plugin.worker"]
            self._proc = subprocess.Popen(
                cmd,
                cwd=str(Path(__file__).resolve().parents[2]),
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            self._closed = False
            _log.info(
                "%s Started worker (device=%s)",
                self.tag,
                requested_device or "auto",
            )
            self._reader = threading.Thread(
                target=self._read_stdout,
                args=(generation, self._proc),
                name=f"abogen-worker-out-{self.engine_id}",
                daemon=True,
            )
            self._reader.start()
            self._stderr = threading.Thread(
                target=self._read_stderr,
                name=f"abogen-worker-err-{self.engine_id}",
                daemon=True,
            )
            self._stderr.start()
            # Wait for the ready event. Stray items (a stale exit, a late
            # response from an older process) are ignored instead of failing
            # startup; only a real "ready" counts.
            deadline = time.monotonic() + _READY_TIMEOUT_SECONDS
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _log.error(
                        "%s Worker did not report ready within %ss",
                        self.tag,
                        int(_READY_TIMEOUT_SECONDS),
                    )
                    self.stop()
                    raise ModelLoadError(
                        "The engine worker did not start. Open the runtime log from Models "
                        "and repair the runtime."
                    )
                try:
                    event = self._responses.get(timeout=min(0.25, remaining))
                except queue.Empty:
                    proc = self._proc
                    if proc is not None and proc.poll() is not None:
                        _log.error(
                            "%s Worker exited before it was ready (code=%s)",
                            self.tag,
                            proc.poll(),
                        )
                        self.stop()
                        raise ModelLoadError(
                            "The engine worker exited before it was ready. Open the "
                            "runtime log from Models and repair the runtime."
                        )
                    continue
                if not isinstance(event, dict):
                    continue
                event_generation = event.get("_gen")
                if event_generation is not None and event_generation != generation:
                    # Left over from a process this call replaced.
                    continue
                kind = event.get("event")
                if kind == "ready":
                    return
                if kind == "exit":
                    _log.error(
                        "%s Worker exited before it was ready (code=%s)",
                        self.tag,
                        event.get("returncode"),
                    )
                    self.stop()
                    raise ModelLoadError(
                        "The engine worker exited before it was ready. Open the "
                        "runtime log from Models and repair the runtime."
                    )
                # Anything else is not a startup signal; keep waiting.

    def _drain_responses(self) -> None:
        """Discard every queued message from a previous worker process."""
        while True:
            try:
                self._responses.get_nowait()
            except queue.Empty:
                return

    def _read_stdout(self, generation: Optional[int] = None, proc: Any = None) -> None:
        target = proc if proc is not None else self._proc
        if target is None or target.stdout is None:
            return
        for line in target.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                # Third-party output that escaped the redirect. Keep it in the
                # log, never in the UI protocol queue.
                if not _is_harmless(line):
                    _log.debug("[%s worker] %s", self.engine_id, line[:300])
                continue
            if not isinstance(payload, dict):
                continue
            if generation is not None:
                payload.setdefault("_gen", generation)
            self._responses.put(payload)
        self._responses.put(
            {
                "event": "exit",
                "returncode": target.poll(),
                "_gen": generation,
            }
        )

    def _read_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            pid = int(proc.pid or 0)
        except Exception:
            pid = 0
        for line in proc.stderr:
            line = line.rstrip()
            if not line:
                continue
            self._stderr_tail.append(line)
            del self._stderr_tail[:-80]
            if _is_progress_line(line):
                percent = _progress_percent(line)
                callback = self._progress_callback
                if callback is not None:
                    try:
                        callback("loading_weights", percent)
                    except Exception:
                        pass
                # Never log download progress bars at info level.
                _log.debug("[%s worker progress] %s", self.engine_id, line[:200])
                continue
            if _is_harmless(line):
                # Library chatter (SoX, flash-attn, deprecation notices) stays
                # available for debugging without flooding the terminal.
                _log.debug("[%s worker] %s", self.engine_id, line[:400])
                continue
            level = _stderr_level(line)
            if level == "error":
                _log.error("[model:%s pid=%s] %s", self.engine_id, pid, line[:400])
            elif level == "warning":
                _log.warning("[model:%s pid=%s] %s", self.engine_id, pid, line[:400])
            else:
                _log.info("[model:%s pid=%s] %s", self.engine_id, pid, line[:400])

    def request(
        self,
        payload: Dict[str, Any],
        *,
        timeout: float = 120.0,
        on_progress: Optional[Any] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            if not self.alive or self._proc is None or self._proc.stdin is None:
                raise ModelLoadError(
                    f"The {self.engine_id} worker stopped unexpectedly. "
                    "Repair the runtime from Models and try again."
                )
            self._next_id += 1
            request_id = self._next_id
            payload = dict(payload, id=request_id, protocol="1.0")
            previous_callback = self._progress_callback
            if on_progress is not None:
                self._progress_callback = on_progress
            self._active_request_id = request_id
            try:
                self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                self._clear_active_request(request_id)
                self._progress_callback = previous_callback
                _log.error(
                    "%s Worker closed the connection while writing request %s",
                    self.tag,
                    request_id,
                )
                raise ModelLoadError(
                    f"The {self.engine_id} worker closed the connection. Repair the runtime."
                ) from exc
            try:
                return self._await_response(request_id, timeout, on_progress)
            finally:
                self._clear_active_request(request_id)
                self._progress_callback = previous_callback

    def _clear_active_request(self, request_id: int) -> None:
        if self._active_request_id == request_id:
            self._active_request_id = None
        if self._cancel_target == request_id:
            self._cancel_target = None
            self._cancel_event.clear()

    def _await_response(
        self,
        request_id: int,
        timeout: float,
        on_progress: Optional[Any],
    ) -> Dict[str, Any]:
        waited = 0.0
        while True:
            if self._cancel_target == request_id and self._cancel_event.is_set():
                raise CancelledError(
                    f"The {self.engine_id} request was superseded by a newer preview."
                )
            # Poll in short slices: cancel_active() only sets an event, so a
            # single long Queue.get() would delay cancellation until timeout.
            slice_timeout = max(0.01, min(_CANCEL_POLL_SECONDS, timeout - waited))
            try:
                response = self._responses.get(timeout=slice_timeout)
            except queue.Empty as exc:
                waited += slice_timeout
                if waited < timeout:
                    continue
                _log.error(
                    "%s Worker did not answer within %ss; stopping it",
                    self.tag,
                    int(timeout),
                )
                self.stop()
                raise EngineError(
                    f"The {self.engine_id} worker did not answer within {int(timeout)} seconds."
                ) from exc
            waited = 0.0
            if response.get("event") == "exit":
                response_generation = response.get("_gen")
                if (
                    response_generation is not None
                    and response_generation != self._generation
                ):
                    # A process this client already replaced. Ignore it.
                    continue
                tail = " ".join(self._stderr_tail[-3:]).strip()
                _log.error(
                    "%s Worker exited unexpectedly (code=%s)%s",
                    self.tag,
                    response.get("returncode"),
                    f": {tail[:300]}" if tail else "",
                )
                raise ModelLoadError(
                    f"The {self.engine_id} worker exited unexpectedly. "
                    f"{tail[:300] or 'Open the runtime log from Models.'}"
                )
            if response.get("event") == "progress":
                if on_progress is not None:
                    stage = str(response.get("stage") or "")
                    progress = response.get("progress")
                    try:
                        on_progress(stage, progress)
                    except Exception:
                        pass
                continue
            if response.get("id") != request_id:
                # Stale response from a cancelled request; ignore.
                continue
            stats = self._last_memory_stats
            if "vram_bytes" in response:
                try:
                    stats["vram_bytes"] = int(response.get("vram_bytes") or 0)
                except (TypeError, ValueError):
                    pass
            if "rss_bytes" in response:
                try:
                    stats["rss_bytes"] = int(response.get("rss_bytes") or 0)
                except (TypeError, ValueError):
                    pass
            if not response.get("ok"):
                error = response.get("error") or {}
                message = str(error.get("message") or "Engine worker failed.")
                kind = str(error.get("type") or "")
                _log.error(
                    "%s Request %s failed (%s): %s",
                    self.tag,
                    request_id,
                    kind or "EngineError",
                    message[:400],
                )
                if kind == "ModelNotFoundError":
                    raise ModelNotFoundError(message)
                if kind == "ModelLoadError":
                    raise ModelLoadError(message)
                if kind == "ValueError":
                    # Bad input, voice or language is not a broken runtime:
                    # keep it a ValueError so callers do not offer a repair.
                    raise ValueError(message)
                if kind == "InvalidInputError":
                    from abogen.tts_plugin.errors import InvalidInputError

                    raise InvalidInputError(message)
                raise EngineError(message)
            return response

    def unload(self) -> bool:
        """Ask the worker to release weights without killing the process."""
        if not self.alive:
            return False
        try:
            self.request({"op": "unload"}, timeout=120.0)
            self._last_memory_stats = {"vram_bytes": 0, "rss_bytes": 0}
            _log.info("%s Unloaded weights", self.tag)
            return True
        except Exception as exc:
            _log.warning(
                "%s Soft unload failed (%s: %s); the worker keeps its memory",
                self.tag,
                type(exc).__name__,
                exc,
            )
            return False

    def flush_cuda(self) -> bool:
        if not self.alive:
            return False
        try:
            self.request({"op": "flush_cuda"}, timeout=60.0)
            return True
        except Exception:
            return False

    def cancel_active(self) -> bool:
        """Ask the in-flight request to stop waiting (superseded preview)."""
        target = self._active_request_id
        if target is None:
            return False
        self._cancel_target = target
        self._cancel_event.set()
        _log.info("%s Cancelling request %s", self.tag, target)
        return True

    def stop(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        try:
            pid = int(proc.pid or 0)
        except Exception:
            pid = 0
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except Exception:
            pass
        _log.info("[model:%s pid=%s] Stopping worker", self.engine_id, pid)
        try:
            proc.terminate()
            proc.wait(timeout=_STOP_WAIT_SECONDS)
            _log.info("[model:%s pid=%s] Worker stopped", self.engine_id, pid)
            return
        except Exception:
            pass
        # A worker stuck inside a CUDA kernel ignores SIGTERM. Kill it so its
        # VRAM is released instead of staying allocated by a zombie worker.
        try:
            proc.kill()
            _log.warning(
                "[model:%s pid=%s] Worker ignored terminate; killed it to free memory",
                self.engine_id,
                pid,
            )
        except Exception as exc:
            _log.error(
                "[model:%s pid=%s] Failed to kill worker: %s",
                self.engine_id,
                pid,
                exc,
            )
        try:
            proc.wait(timeout=_STOP_WAIT_SECONDS)
        except Exception:
            pass

    def close(self) -> None:
        self.stop()


class WorkerEngineSession(EngineSession):
    """Session that routes one request through an isolated worker."""

    def __init__(self, engine: "WorkerEngine") -> None:
        self._engine = engine
        self._disposed = False
        self._selection_cache: Dict[tuple, Any] = {}

    def _select(self, request: SynthesisRequest):
        from abogen.application.engines.selection import resolve_variant_for_voice

        params = (
            request.parameters.values
            if hasattr(request.parameters, "values")
            else (request.parameters or {})
        )
        voice = str(request.voice.key or "")
        explicit_model = str(params.get("model") or "")
        clone_audio = str(params.get("clone_audio_path") or "")
        design_prompt = str(params.get("design") or "")
        cache_key = (
            self._engine.engine_id,
            voice,
            explicit_model,
            clone_audio,
            design_prompt,
        )
        selection = self._selection_cache.get(cache_key)
        if selection is None:
            # Resolve the exact weights for this voice before anything loads.
            # Preset speakers never borrow the VoiceDesign checkpoint, and a
            # designed voice pinned to an anchor uses the cloning weights.
            selection = resolve_variant_for_voice(
                self._engine.engine_id,
                voice,
                explicit_model,
                clone_audio_path=clone_audio,
                design_prompt=design_prompt,
            )
            self._selection_cache[cache_key] = selection
        return params, selection

    def synthesize(self, request: SynthesisRequest) -> SynthesizedAudio:
        if self._disposed:
            raise EngineError("Session has been disposed")
        text = str(request.text or "").strip()
        if not text:
            raise EngineError("Synthesis text must not be empty")
        params, selection = self._select(request)
        params = dict(params or {})
        voice = str(request.voice.key or "")
        clone_audio = str(params.get("clone_audio_path") or "").strip()
        clone_transcript = str(params.get("clone_transcript") or "")
        instruct = str(params.get("instruct") or "").strip()
        design_prompt = str(params.get("design") or "").strip()
        if design_prompt:
            instruct = design_prompt

        # A saved designed voice carries its identity in its own record: an
        # anchored voice is cloned from its saved reference clip, and a
        # seed-locked voice forwards its saved seed and prompt. Resolve this
        # before calling the worker so previews, conversions and replays all
        # produce the same voice.
        payload_voice = voice
        try:
            from abogen.domain.designed_voices import (
                resolve_designed_voice_generation,
            )

            generation = resolve_designed_voice_generation(voice)
        except Exception:
            generation = None
        if generation is not None:
            if params.get("seed") is None and generation.get("seed") is not None:
                params["seed"] = generation["seed"]
            anchor_path = str(generation.get("anchor_audio_path") or "").strip()
            if anchor_path and Path(anchor_path).is_file():
                payload_voice = "clone:__anchor__"
                clone_audio = anchor_path
                clone_transcript = str(generation.get("anchor_transcript") or "")
                instruct = ""
                params.pop("instruct", None)
            elif not instruct:
                instruct = str(generation.get("instruct") or "").strip()

        out_dir = Path(tempfile.mkdtemp(prefix="abogen-worker-"))
        out_path = out_dir / "result.wav"
        segment_pcm_path = out_dir / "segments.pcm"
        timeout = synthesis_timeout_seconds(text, self._engine.device)
        language = str(
            params.get("language") or self._engine.default_language or "en-US"
        )
        try:
            self._engine.ensure_loaded(
                selection.variant.id,
                selection.path,
                selection.capability,
                language,
            )
            payload = {
                "op": "synthesize",
                "text": text,
                "voice": payload_voice,
                "language": language,
                "parameters": {
                    key: value
                    for key, value in params.items()
                    if key
                    not in {
                        "clone_audio_path",
                        "clone_transcript",
                        "design",
                        "language",
                    }
                },
                "clone_audio": clone_audio,
                "clone_transcript": clone_transcript,
                "instruct": instruct,
                "out_path": str(out_path),
                # New workers transfer one raw PCM file for all segments and
                # skip result.wav/per-segment WAV files; older workers ignore
                # these optional fields and keep the legacy path.
                "segment_pcm_path": str(segment_pcm_path),
                "skip_result_with_segments": True,
            }
            tag = self._engine.worker_tag
            _log.info(
                "%s Synthesizing (%d chars, voice=%s, lang=%s)",
                tag,
                len(text),
                voice or "default",
                language,
            )
            started = time.monotonic()
            response = self._engine.worker.request(payload, timeout=timeout)
            _log.info(
                "%s Synthesized %.1fs audio in %.1fs",
                tag,
                float(response.get("duration") or 0.0),
                time.monotonic() - started,
            )
            result_skipped = bool(response.get("result_skipped"))
            wav_bytes = b"" if result_skipped else out_path.read_bytes()
            segments: list[AudioSegment] = []
            response_items = list(response.get("segments") or [])
            pcm_blob: Optional[bytes] = None
            pcm_file = str(response.get("pcm_path") or "")
            if response_items and any("pcm_offset" in item for item in response_items):
                candidate = Path(pcm_file) if pcm_file else segment_pcm_path
                if candidate.is_file():
                    pcm_blob = candidate.read_bytes()
            if pcm_blob is not None:
                for item in response_items:
                    offset = int(item.get("pcm_offset") or 0)
                    length = int(item.get("pcm_length") or 0)
                    if length <= 0:
                        continue
                    pcm_bytes = pcm_blob[offset : offset + length]
                    if not pcm_bytes:
                        continue
                    tokens = tuple(
                        TokenTiming(
                            text=str(token.get("text") or ""),
                            whitespace=str(token.get("whitespace") or ""),
                            start=float(token.get("start") or 0.0),
                            end=float(token.get("end") or 0.0),
                        )
                        for token in (item.get("tokens") or [])
                        if token.get("text")
                    )
                    segments.append(
                        AudioSegment(
                            graphemes=str(item.get("graphemes") or text),
                            audio=pcm_bytes,
                            sample_rate=int(
                                item.get("sample_rate")
                                or response.get("sample_rate")
                                or 24000
                            ),
                            tokens=tokens,
                        )
                    )
            else:
                for item in response_items:
                    audio_path = Path(str(item.get("audio_path") or ""))
                    if not audio_path.is_file():
                        continue
                    pcm, sample_rate = sf.read(str(audio_path), dtype="float32", always_2d=False)
                    pcm = np.asarray(pcm, dtype=np.float32).reshape(-1)
                    tokens = tuple(
                        TokenTiming(
                            text=str(token.get("text") or ""),
                            whitespace=str(token.get("whitespace") or ""),
                            start=float(token.get("start") or 0.0),
                            end=float(token.get("end") or 0.0),
                        )
                        for token in (item.get("tokens") or [])
                        if token.get("text")
                    )
                    segments.append(
                        AudioSegment(
                            graphemes=str(item.get("graphemes") or text),
                            audio=pcm.tobytes(),
                            sample_rate=int(sample_rate),
                            tokens=tokens,
                        )
                    )
            if not segments and wav_bytes:
                pcm, sample_rate = sf.read(
                    io.BytesIO(wav_bytes), dtype="float32", always_2d=False
                )
                segments.append(
                    AudioSegment(
                        graphemes=text,
                        audio=np.asarray(pcm, dtype=np.float32).reshape(-1).tobytes(),
                        sample_rate=int(sample_rate),
                        tokens=(),
                    )
                )
            if result_skipped:
                if len(segments) == 1:
                    wav_bytes = segments[0].audio
                elif segments:
                    wav_bytes = b"".join(segment.audio for segment in segments)
                else:
                    wav_bytes = b""
            return SynthesizedAudio(
                data=wav_bytes,
                format=AudioFormat(mime="audio/wav", extension="wav"),
                duration=Duration(seconds=float(response.get("duration") or 0.0)),
                segments=tuple(segments),
            )
        finally:
            for leftover in out_dir.glob("*"):
                try:
                    leftover.unlink()
                except OSError:
                    pass
            try:
                out_dir.rmdir()
            except OSError:
                pass

    def dispose(self) -> None:
        self._disposed = True
        self._selection_cache.clear()


class WorkerEngine(Engine):
    """Engine facade backed by an isolated worker process."""

    engine_id: str

    def __init__(self, engine_id: str, *, device: str = "cpu", default_language: str = "en-US") -> None:
        if get_engine(engine_id) is None:
            raise ConfigurationError(f"Unknown engine: {engine_id}")
        self.engine_id = engine_id
        self.device = device
        self.default_language = default_language
        self.worker = WorkerProcess(engine_id)
        self._loaded_variant = ""
        self._loaded_capability = ""
        self._loaded_language = ""
        self._loaded_model_path = ""
        self._lock = threading.RLock()
        self._disposed = False

    def ensure_loaded(
        self,
        variant_id: str,
        model_path: Path,
        capability: str,
        language: str = "",
    ) -> None:
        effective_language = str(language or self.default_language or "en-US")
        effective_path = str(model_path) if model_path is not None else ""
        effective_capability = str(capability or "")
        with self._lock:
            if self._disposed:
                raise EngineError("Engine has been disposed")
            if (
                self._loaded_variant == variant_id
                and self._loaded_model_path == effective_path
                and self._loaded_capability == effective_capability
                and self._loaded_language == effective_language
                and self.worker.alive
            ):
                return
            self.worker.start(self.device)
            _log.info(
                "%s Loading %s on %s...",
                self.worker_tag,
                variant_id or effective_path or self.engine_id,
                self.device or "auto",
            )
            started = time.monotonic()
            self.worker.request(
                {
                    "op": "load",
                    "engine": self.engine_id,
                    "model_path": effective_path,
                    "variant_id": variant_id,
                    "capability": effective_capability,
                    "device": self.device,
                    "language": effective_language,
                },
                timeout=1800.0,
            )
            stats = self.worker.last_memory_stats
            _log.info(
                "%s Ready in %.1fs (VRAM: %s, RAM: %s)",
                self.worker_tag,
                time.monotonic() - started,
                _format_bytes(stats.get("vram_bytes")),
                _format_bytes(stats.get("rss_bytes")),
            )
            self._loaded_variant = variant_id
            self._loaded_capability = effective_capability
            self._loaded_language = effective_language
            self._loaded_model_path = effective_path

    def resolve_voice(self, voice_spec: str, language: str = "") -> str:
        """Validate and warm a voice formula inside the worker.

        The main process never imports the engine packages, so a ``*`` mix
        must be resolved by the worker that owns the pipeline. This returns
        the original spec: the worker keeps the resolved tensor cached, and
        the next ``synthesize`` reuses it. Plain names and non-formula specs
        return unchanged.
        """
        spec = str(voice_spec or "")
        if "*" not in spec:
            return spec
        from abogen.domain.voice_loader import validate_voice_spec

        validate_voice_spec(spec)
        with self._lock:
            if self._disposed:
                raise EngineError("Engine has been disposed")
            if self.worker.alive:
                effective_language = str(
                    language
                    or self._loaded_language
                    or self.default_language
                    or "en-US"
                )
                self.worker.request(
                    {
                        "op": "resolve_voice",
                        "voice": spec,
                        "language": effective_language,
                    },
                    timeout=120.0,
                )
        return spec

    def createSession(self) -> EngineSession:
        if self._disposed:
            raise EngineError("Engine has been disposed")
        return WorkerEngineSession(self)

    @property
    def pid(self) -> int:
        return self.worker.pid

    @property
    def worker_tag(self) -> str:
        """Terminal log prefix for this engine's worker (falls back gracefully)."""
        tag = getattr(self.worker, "tag", "")
        return str(tag) if tag else f"[model:{self.engine_id} pid={self.worker.pid}]"

    @property
    def last_memory_stats(self) -> Dict[str, int]:
        return self.worker.last_memory_stats

    def unload(self) -> None:
        """Release the weights but keep the worker process reusable."""
        with self._lock:
            if self._disposed:
                return
            _log.info("%s Unloading weights (soft)", self.worker_tag)
            self.worker.unload()
            self._loaded_variant = ""
            self._loaded_capability = ""
            self._loaded_language = ""
            self._loaded_model_path = ""

    def flush_cuda(self) -> None:
        if self._disposed:
            return
        self.worker.flush_cuda()

    def cancel_active(self) -> bool:
        """Cancel the request currently in flight in this worker."""
        return self.worker.cancel_active()

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        _log.info("%s Disposing engine and worker", self.worker_tag)
        self.worker.stop()


__all__ = ["WorkerEngine", "WorkerEngineSession", "WorkerProcess"]
