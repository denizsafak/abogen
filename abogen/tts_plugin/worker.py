"""Isolated engine worker process.

The worker runs inside an engine's own virtual environment. It speaks a small
versioned JSON-lines protocol on stdout (duplicated before library imports so
third-party prints and warnings cannot corrupt it). Every heavy import happens
here, never in the main Abogen process.

Operations:

- ``ping``: health check.
- ``load``: create an engine for one installed variant path.
- ``resolve_voice``: validate a voice spec and warm its formula tensor cache.
- ``synthesize``: write one WAV result and return segment metadata.
- ``clone`` / ``design``: synthesize with an explicit reference or prompt.
- ``unload``: release the engine.

The client is :mod:`abogen.tts_plugin.worker_client`.
"""

from __future__ import annotations

import contextlib
import importlib
import json
import os
import sys
import traceback
import warnings
from pathlib import Path
from typing import Any, Dict, Optional

# 1.1 adds the ``resolve_voice`` operation. Requests are version-agnostic, so
# a 1.0 client keeps working; the version only advertises the extra operation.
PROTOCOL_VERSION = "1.1"
PROTOCOL_ENV = "ABOGEN_WORKER_PROTOCOL"
PARENT_PID_ENV = "ABOGEN_PARENT_PID"
WORKER_DEVICE_ENV = "ABOGEN_WORKER_DEVICE"
WORKER_TEMP_PREFIX = "abogen-worker-"
WATCHDOG_INTERVAL_SECONDS = 0.5
PR_SET_PDEATHSIG = 1


def _protocol_stream():
    """Duplicate fd 1 for the protocol, then send all other output to stderr."""
    if os.name == "nt":
        try:
            import msvcrt

            msvcrt.setmode(1, os.O_BINARY)
        except Exception:
            pass
    dup = os.dup(1)
    stream = os.fdopen(dup, "w", encoding="utf-8", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return stream


def _write(stream, payload: Dict[str, Any]) -> None:
    stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
    stream.flush()


def _progress(stream, request_id: Any, stage: str, progress: Optional[float] = None, **extra: Any) -> None:
    """Emit one structured progress event on the protocol stream.

    The event id is suffixed so the synchronous client (which discards any
    message whose id does not match the pending request) can never mistake a
    progress notification for the final response. ``request_id`` carries the
    real id for consumers that do understand progress events.
    """
    if stream is None:
        return
    payload: Dict[str, Any] = {
        "event": "progress",
        "id": None if request_id is None else f"{request_id}:progress",
        "request_id": request_id,
        "stage": stage,
    }
    if progress is not None:
        payload["progress"] = float(progress)
    payload.update(extra)
    with contextlib.suppress(Exception):
        _write(stream, payload)


def _rss_bytes() -> int:
    """Resident set size of this process in bytes (0 when unknown)."""
    try:
        with open("/proc/self/statm", "r", encoding="ascii") as handle:
            fields = handle.read().split()
        if len(fields) >= 2:
            page_size = int(os.sysconf("SC_PAGE_SIZE"))
            return int(fields[1]) * page_size
    except Exception:
        pass
    try:
        import psutil

        return int(psutil.Process().memory_info().rss)
    except Exception:
        return 0


def _vram_bytes(device: str) -> int:
    """GPU memory held by this process in bytes (0 when not on CUDA)."""
    if not str(device or "").lower().startswith("cuda"):
        return 0
    torch = sys.modules.get("torch")
    if torch is None:
        return 0
    try:
        if not torch.cuda.is_available():
            return 0
        allocated = int(torch.cuda.memory_allocated())
        reserved = int(torch.cuda.memory_reserved())
    except Exception:
        return 0
    return max(allocated, reserved)


def _empty_cuda_cache() -> None:
    """Drop the CUDA cache when torch already lives in this process."""
    if "torch" not in sys.modules:
        return
    torch = sys.modules["torch"]
    with contextlib.suppress(Exception):
        if torch.cuda.is_available():
            with contextlib.suppress(Exception):
                torch.cuda.synchronize()
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()


def _set_pdeathsig(sig: int) -> bool:
    """Ask the Linux kernel to signal this process when its parent dies."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        import ctypes

        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        return int(libc.prctl(PR_SET_PDEATHSIG, int(sig), 0, 0, 0)) == 0
    except Exception:
        return False


def _explicit_parent_pid() -> int:
    """The pid passed in ABOGEN_PARENT_PID, or 0 when it is not set."""
    raw = os.environ.get(PARENT_PID_ENV, "").strip()
    try:
        return int(raw) if raw else 0
    except ValueError:
        return 0


def _expected_parent_pid() -> int:
    """The pid this worker must not outlive: explicit env value or real parent."""
    explicit = _explicit_parent_pid()
    if explicit > 0:
        return explicit
    try:
        return int(os.getppid())
    except Exception:
        return 0


def _parent_alive(ppid: int, direct: bool = True) -> bool:
    """True while ``ppid`` is still running.

    ``direct`` additionally requires it to still be this process's parent,
    which detects reparenting (the normal signal that the parent died).
    """
    if ppid <= 0:
        return True
    if direct:
        try:
            if os.getppid() != ppid:
                return False
        except Exception:
            return False
    if os.name == "nt":
        try:
            import psutil

            return bool(psutil.pid_exists(ppid)) and not (
                psutil.Process(ppid).status() == psutil.STATUS_ZOMBIE
            )
        except Exception:
            return True
    try:
        os.kill(ppid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:
        return True
    return True


def _safe_language(value: str):
    from abogen.domain.enums import Language

    raw = str(value or "en-US").strip()
    for item in Language:
        if item.value == raw or item.name == raw.replace("-", "_").upper():
            return item
    try:
        return Language(raw)
    except Exception:
        return Language.EN_US


def _self_test(engine_id: str) -> int:
    """Import the pinned modules and exercise tiny CPU/GPU tensor operations."""
    from abogen.domain.engine_manifest import get_engine

    engine = get_engine(engine_id)
    if engine is None:
        print(f"Unknown engine: {engine_id}", file=sys.stderr)
        return 2
    failures: list[str] = []
    for module in engine.runtime.modules:
        try:
            importlib.import_module(module)
        except Exception as exc:
            failures.append(f"import {module}: {exc}")
    if failures:
        print("Self-test failed: " + "; ".join(failures), file=sys.stderr)
        return 3

    if engine.runtime.torch:
        try:
            import torch

            if torch.cuda.is_available():
                torch.zeros(1, device="cuda")
                torch.cuda.synchronize()
            tiny = torch.nn.Linear(4, 2)
            tiny(torch.ones(1, 4))
            # A meta module must be materialised with to_empty, never .to().
            meta = torch.nn.Linear(2, 2, device="meta")
            meta.to_empty(device="cpu")
            with torch.no_grad():
                meta.weight.fill_(0.0)
                meta.bias.fill_(0.0)
            meta(torch.ones(1, 2))
            torchaudio = importlib.import_module("torchaudio")
            if torch.__version__.split("+")[0].rsplit(".", 1)[0] != torchaudio.__version__.split("+")[0].rsplit(".", 1)[0]:
                print(
                    "torch and torchaudio minor versions do not match: "
                    f"{torch.__version__} / {torchaudio.__version__}. Repair the runtime.",
                    file=sys.stderr,
                )
                return 4
        except Exception as exc:
            print(f"PyTorch self-test failed: {exc}", file=sys.stderr)
            return 5

    if engine.runtime.git_url:
        source = os.environ.get("ABOGEN_RUNTIME_SOURCE", "")
        if source:
            sys.path.insert(0, source)

    print("ABOGEN_SELF_TEST_OK")
    return 0


class WorkerState:
    """Owns the single engine instance for this process."""

    def __init__(self) -> None:
        self.engine: Any = None
        self.session: Any = None
        self.engine_id: str = ""
        self.variant_id: str = ""
        self.model_path: str = ""
        self.capability: str = ""
        self.device: str = "cpu"
        self.language = "en-US"
        self._temp_paths: list[Path] = []
        self._resolved_voices: Dict[str, Any] = {}

    def _register_temp_path(self, path: Path) -> None:
        """Remember one file this worker created so it can be removed on exit.

        Only paths inside a worker temp directory are tracked, so a caller
        supplied output location is never deleted behind its back. Dead
        entries (already removed by the client) are pruned so the list stays
        bounded across many syntheses.
        """
        try:
            if not path.parent.name.startswith(WORKER_TEMP_PREFIX):
                return
            self._temp_paths = [item for item in self._temp_paths if item.exists()]
            if len(self._temp_paths) < 512:
                self._temp_paths.append(path)
        except Exception:
            pass

    def _cleanup_temp_paths(self) -> None:
        for path in list(self._temp_paths):
            with contextlib.suppress(Exception):
                if path.is_file():
                    path.unlink()
        self._temp_paths.clear()

    def unload(self) -> None:
        if self.session is not None:
            with contextlib.suppress(Exception):
                self.session.dispose()
            self.session = None
        if self.engine is not None:
            with contextlib.suppress(Exception):
                self.engine.dispose()
            self.engine = None
        self.engine_id = ""
        self.variant_id = ""
        self.model_path = ""
        self.capability = ""
        self._resolved_voices.clear()
        self._cleanup_temp_paths()
        with contextlib.suppress(Exception):
            import gc

            gc.collect()
        _empty_cuda_cache()

    def flush_cuda(self) -> Dict[str, Any]:
        """Drop Python garbage and the CUDA cache without unloading engines."""
        with contextlib.suppress(Exception):
            import gc

            gc.collect()
        _empty_cuda_cache()
        return {"ok": True, "flushed": True}

    def load(
        self,
        request: Dict[str, Any],
        stream=None,
        request_id: Any = None,
    ) -> Dict[str, Any]:
        engine_id = str(request.get("engine") or "").strip().lower()
        model_path = str(request.get("model_path") or "").strip()
        variant_id = str(request.get("variant_id") or "").strip()
        capability = str(request.get("capability") or "").strip()
        device = str(request.get("device") or "cpu").strip() or "cpu"
        language = str(request.get("language") or "en-US")
        if not engine_id:
            raise ValueError("engine is required")
        if not model_path:
            raise ValueError("model_path is required")
        language_matches = (
            self.language == language
            or engine_id not in {"kokoro", "supertonic"}
        )
        if (
            self.engine_id == engine_id
            and self.variant_id == variant_id
            and self.model_path == model_path
            and self.device == device
            and language_matches
            and self.engine is not None
        ):
            # Multi-capability and multilingual weights (such as VoxCPM 2)
            # share one model_path across voice design, cloning and languages;
            # keep the loaded model warm instead of reloading the same weights.
            self.capability = capability
            self.language = language
            return {
                "ok": True,
                "loaded": True,
                "engine": engine_id,
                "variant_id": variant_id,
                "vram_bytes": _vram_bytes(self.device),
                "rss_bytes": _rss_bytes(),
                "pid": os.getpid(),
            }
        self.unload()

        _progress(stream, request_id, "loading_weights", 0.1)
        print(
            f"[{engine_id}] Loading {variant_id or model_path} on {device}...",
            file=sys.stderr,
            flush=True,
        )
        module = importlib.import_module(f"plugins.{engine_id}")
        from abogen.tts_plugin.host_context import HostContext
        from abogen.tts_plugin.types import EngineConfig

        config = EngineConfig(
            device=device,
            language=_safe_language(language),
            model=model_path,
            variant_id=variant_id,
            capability=capability,
        )
        context = HostContext(
            config_dir=Path(os.environ.get("ABOGEN_SETTINGS_DIR", os.path.expanduser("~/.config/abogen"))),
            logger=__import__("logging").getLogger(f"abogen.worker.{engine_id}"),
            http_client=None,
        )
        create_engine = getattr(module, "create_engine")
        self.engine = create_engine(context, Path(model_path), config)
        with contextlib.redirect_stdout(sys.stderr):
            self.session = self.engine.createSession()
            self._preload_weights(capability)
        self.engine_id = engine_id
        self.variant_id = variant_id
        self.model_path = model_path
        self.capability = capability
        self.device = device
        self.language = language
        _progress(stream, request_id, "loading_weights", 1.0)
        print(
            f"[{engine_id}] Loaded {variant_id or model_path} on {device} "
            f"(pid={os.getpid()})",
            file=sys.stderr,
            flush=True,
        )
        return {
            "ok": True,
            "loaded": True,
            "engine": engine_id,
            "variant_id": variant_id,
            "vram_bytes": _vram_bytes(device),
            "rss_bytes": _rss_bytes(),
            "pid": os.getpid(),
        }

    def resolve_voice(
        self,
        request: Dict[str, Any],
        stream=None,
        request_id: Any = None,
    ) -> Dict[str, Any]:
        """Validate a voice spec and warm the engine's formula tensor cache.

        Formula specs (``af_heart*0.6+af_bella*0.4``) must be resolved in the
        process that owns the pipeline: the main process never imports the
        engine packages. The resolved tensor stays cached in the engine (and
        here by spec), so the next ``synthesize`` for the same mix is cheap.
        """
        voice = str(request.get("voice") or "").strip()
        if not voice:
            raise ValueError("voice is required")
        if self.engine is None:
            raise RuntimeError("No engine is loaded in this worker.")
        if voice in self._resolved_voices:
            return {"ok": True, "resolved": True, "voice": voice}
        resolver = getattr(self.engine, "resolve_voice", None)
        if callable(resolver):
            resolved = resolver(voice)
        else:
            from abogen.domain.voice_loader import validate_voice_spec

            resolved = validate_voice_spec(voice)
        self._resolved_voices[voice] = resolved
        return {"ok": True, "resolved": True, "voice": voice}

    def _preload_weights(self, capability: str) -> None:
        """Force lazy engine weights into memory while ``load`` still owns the call.

        Optional engines keep their runtime lazy, so a warmup used to finish
        without touching the weights: the first preview paid the whole model
        load and an OOM there could not be retried by the residency manager.
        Preloading here makes ``load`` report real VRAM/RSS and moves a load
        failure into the retry-once path.

        Engines with several weight sets (Qwen3-TTS presets, cloning and
        design) select the matching runtime for the requested capability
        instead of always loading their default set.
        """
        engine = self.engine
        if engine is None:
            return
        selector = getattr(engine, "_runtime_selector", None)
        ensure_for_voice = getattr(engine, "ensure_runtime_for_voice", None)
        if selector is not None and callable(ensure_for_voice):
            wanted = str(capability or "").strip()
            if wanted == "voice_cloning":
                hint = "clone:__preload__"
            elif wanted == "voice_design":
                hint = "design:__preload__"
            else:
                hint = str(getattr(engine, "default_voice", "default") or "default")
            ensure_for_voice(hint)
            return
        ensure_runtime = getattr(engine, "ensure_runtime", None)
        if callable(ensure_runtime):
            ensure_runtime()

    @staticmethod
    def _resolve_seed(request: Dict[str, Any], params: Dict[str, Any]) -> Optional[int]:
        raw = request.get("seed", params.get("seed"))
        if raw is None or raw == "":
            return None
        try:
            return int(raw)
        except (TypeError, ValueError):
            raise ValueError(f"seed must be an integer, got {raw!r}") from None

    @staticmethod
    def _apply_seed(seed: int, device: str) -> None:
        """Forward a seed to the optional seeding helper when it is available."""
        try:
            from abogen.tts_plugin.seeding import apply_seed
        except Exception:
            return
        with contextlib.suppress(Exception):
            apply_seed(seed, device)

    def synthesize(self, request: Dict[str, Any], stream=None, request_id: Any = None) -> Dict[str, Any]:
        if self.session is None:
            raise RuntimeError("No engine is loaded in this worker.")
        from abogen.tts_plugin.types import (
            AudioFormat,
            ParameterValues,
            SynthesisRequest,
            VoiceSelection,
        )

        out_path = Path(str(request.get("out_path") or ""))
        if not out_path.name:
            raise ValueError("out_path is required")
        pcm_path_raw = str(request.get("segment_pcm_path") or "").strip()
        pcm_path = Path(pcm_path_raw) if pcm_path_raw else None
        skip_result_with_segments = bool(request.get("skip_result_with_segments"))
        params = dict(request.get("parameters") or {})
        params["language"] = str(request.get("language") or params.get("language") or "en-US")
        seed = self._resolve_seed(request, params)
        if seed is not None:
            params["seed"] = seed
            self._apply_seed(seed, self.device)
        clone_audio = str(request.get("clone_audio") or "").strip()
        if clone_audio:
            params["clone_audio_path"] = clone_audio
            params["clone_transcript"] = str(request.get("clone_transcript") or "")
        instruct = str(request.get("instruct") or "").strip()
        if instruct:
            params["instruct"] = instruct
        text = str(request.get("text") or "")
        _progress(stream, request_id, "generating")
        result = self.session.synthesize(
            SynthesisRequest(
                text=text,
                voice=VoiceSelection(
                    source="worker",
                    key=str(request.get("voice") or "default"),
                ),
                parameters=ParameterValues(values=params),
                format=AudioFormat(mime="audio/wav", extension="wav"),
            )
        )
        import numpy as np

        from abogen.tts_plugin.optional_engine import encode_wav_and_segment

        result_segments = list(getattr(result, "segments", ()) or ())
        segments = []
        pcm_mode = bool(result_segments and pcm_path is not None)
        result_written = False
        if pcm_mode:
            # Transfer all segments as one raw float32 PCM file with offsets,
            # skipping both result.wav and per-segment WAV files.
            pcm_path.parent.mkdir(parents=True, exist_ok=True)
            offset = 0
            with pcm_path.open("wb") as pcm_handle:
                for index, segment in enumerate(result_segments):
                    audio_bytes = bytes(segment.audio)
                    pcm_handle.write(audio_bytes)
                    segments.append(
                        {
                            "graphemes": segment.graphemes,
                            "sample_rate": int(segment.sample_rate),
                            "pcm_offset": offset,
                            "pcm_length": len(audio_bytes),
                            "tokens": [
                                {
                                    "text": token.text,
                                    "whitespace": token.whitespace,
                                    "start": token.start,
                                    "end": token.end,
                                }
                                for token in getattr(segment, "tokens", ()) or ()
                            ],
                        }
                    )
                    offset += len(audio_bytes)
            self._register_temp_path(pcm_path)
            if not skip_result_with_segments:
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(result.data)
                self._register_temp_path(out_path)
                result_written = True
        else:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(result.data)
            self._register_temp_path(out_path)
            result_written = True
            for index, segment in enumerate(result_segments):
                segment_path = out_path.with_name(
                    f"{out_path.stem}.segment{index:03d}.wav"
                )
                wav_bytes, _, _ = encode_wav_and_segment(
                    np.frombuffer(segment.audio, dtype=np.float32),
                    int(segment.sample_rate),
                    segment.graphemes,
                )
                segment_path.write_bytes(wav_bytes)
                self._register_temp_path(segment_path)
                segments.append(
                    {
                        "graphemes": segment.graphemes,
                        "sample_rate": int(segment.sample_rate),
                        "audio_path": str(segment_path),
                        "tokens": [
                            {
                                "text": token.text,
                                "whitespace": token.whitespace,
                                "start": token.start,
                                "end": token.end,
                            }
                            for token in getattr(segment, "tokens", ()) or ()
                        ],
                    }
                )
        return {
            "audio_path": str(out_path) if result_written else "",
            "result_skipped": not result_written,
            "pcm_path": str(pcm_path) if pcm_mode and pcm_path is not None else "",
            "duration": float(getattr(getattr(result, "duration", None), "seconds", 0.0)),
            "sample_rate": int(segments[0]["sample_rate"]) if segments else 24000,
            "segments": segments,
            "vram_bytes": _vram_bytes(self.device),
            "rss_bytes": _rss_bytes(),
        }


def _watchdog_loop(state: "[WorkerState]", expected_ppid: int, direct: bool, stop) -> None:
    while not stop.wait(WATCHDOG_INTERVAL_SECONDS):
        if _parent_alive(expected_ppid, direct):
            continue
        # The main process is gone: never keep GPU memory alive for nobody.
        with contextlib.suppress(Exception):
            state.unload()
        os._exit(0)


def _install_parent_guard(state: "[WorkerState]"):
    """Tie this worker's lifetime to the process that spawned it.

    The watchdog thread polls the real parent process (``ABOGEN_PARENT_PID``
    or ``getppid()``), which detects a frozen main process, a crashed main
    process and SIGKILL of the parent.

    Do not use Linux ``PR_SET_PDEATHSIG`` here: the kernel ties that signal to
    the spawning *thread*, not the parent process. Servers such as FastAPI run
    sync endpoints on anyio worker threads that expire after a short idle
    period, so the kernel would send SIGTERM to this worker as soon as that
    request thread exits, long before the parent process is gone.
    """
    import signal
    import threading

    explicit = _explicit_parent_pid()
    expected_ppid = _expected_parent_pid()
    direct = explicit <= 0
    if expected_ppid > 0 and not _parent_alive(expected_ppid, direct):
        # The parent died before we could start the watchdog.
        with contextlib.suppress(Exception):
            state.unload()
        os._exit(0)

    def _on_terminate(_signum, _frame) -> None:
        with contextlib.suppress(Exception):
            state.unload()
        os._exit(0)

    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(Exception):
            signal.signal(sig, _on_terminate)

    stop = threading.Event()
    thread = threading.Thread(
        target=_watchdog_loop,
        args=(state, expected_ppid, direct, stop),
        name="abogen-worker-watchdog",
        daemon=True,
    )
    thread.start()
    return stop


def main(argv: Optional[list[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in args:
        try:
            index = args.index("--engine")
            engine_id = args[index + 1]
        except (ValueError, IndexError):
            print("--self-test requires --engine", file=sys.stderr)
            return 2
        return _self_test(engine_id)

    if str(os.environ.get(WORKER_DEVICE_ENV, "") or "").strip().lower().startswith("cpu"):
        # A CPU worker must never touch an accelerator, even if an engine
        # probes torch.cuda.is_available(), torch.xpu or the ROCm runtime.
        # Empty values hide every device on each vendor stack, and the oneAPI
        # selector pins Level Zero to the CPU.
        for visible_name in (
            "CUDA_VISIBLE_DEVICES",
            "HIP_VISIBLE_DEVICES",
            "ROCR_VISIBLE_DEVICES",
            "ZE_AFFINITY_MASK",
        ):
            os.environ[visible_name] = ""
        os.environ["ONEAPI_DEVICE_SELECTOR"] = "opencl:cpu"

    stream = _protocol_stream()
    warnings.filterwarnings("ignore")
    state = WorkerState()
    watchdog_stop = _install_parent_guard(state)
    try:
        _write(stream, {"event": "ready", "protocol": PROTOCOL_VERSION, "pid": os.getpid()})
        for raw_line in sys.stdin:
            if not raw_line.strip():
                continue
            request_id = None
            try:
                request = json.loads(raw_line)
                request_id = request.get("id")
                op = str(request.get("op") or "")
                if op == "ping":
                    _write(stream, {"id": request_id, "ok": True, "protocol": PROTOCOL_VERSION})
                elif op == "load":
                    _write(
                        stream,
                        {"id": request_id, "ok": True, **state.load(request, stream, request_id)},
                    )
                elif op == "resolve_voice":
                    with contextlib.redirect_stdout(sys.stderr):
                        payload = state.resolve_voice(request, stream, request_id)
                    _write(stream, {"id": request_id, "ok": True, **payload})
                elif op == "synthesize":
                    with contextlib.redirect_stdout(sys.stderr):
                        payload = state.synthesize(request, stream, request_id)
                    _write(stream, {"id": request_id, "ok": True, **payload})
                elif op == "flush_cuda":
                    _write(stream, {"id": request_id, **state.flush_cuda()})
                elif op == "unload":
                    state.unload()
                    _write(stream, {"id": request_id, "ok": True, "unloaded": True})
                elif op == "shutdown":
                    state.unload()
                    _write(stream, {"id": request_id, "ok": True, "shutdown": True})
                    return 0
                else:
                    raise ValueError(f"Unknown operation: {op}")
            except Exception as exc:
                error_type = type(exc).__name__
                message = str(exc) or error_type
                _write(
                    stream,
                    {
                        "id": request_id,
                        "ok": False,
                        "error": {
                            "type": error_type,
                            "message": message,
                            "traceback": traceback.format_exc(limit=8),
                        },
                    },
                )
    finally:
        watchdog_stop.set()
    state.unload()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
