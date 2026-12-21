"""Audio sink abstraction for unified audio output.

Provides a context-manager-based abstraction for writing audio data
to various output formats (WAV, FLAC via soundfile; compressed via ffmpeg).

Usage:
    with open_audio_sink(path, "wav") as sink:
        sink.write(audio_data)
"""

from __future__ import annotations

import os
import queue
import subprocess
import tempfile
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Callable, Optional

import numpy as np

from abogen.domain.audio_buffer import SAMPLE_RATE
from abogen.domain.audio_helpers import build_ffmpeg_command


@dataclass(frozen=True)
class AudioSink:
    """Represents an open audio output target."""

    write: Callable[[np.ndarray], None]
    close: Callable[[], None]
    abort: Optional[Callable[[], None]] = field(
        default=None, repr=False, compare=False
    )

    def __enter__(self) -> AudioSink:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if exc_type is not None and self.abort is not None:
            self.abort()
        else:
            self.close()


def _temp_output_path(path: Path) -> Path:
    return path.with_name(f".{path.name}.{uuid.uuid4().hex}.part")


def _unlink_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


class _BackgroundWriter:
    """Writes to a pipe from a thread, so that a slow encoder doesn't stall TTS.

    Holds up to ``MAX_PENDING`` bytes (about 45 minutes of audio), after which
    ``write`` blocks until the encoder has caught up.
    """

    MAX_PENDING = 256 * 1024 * 1024
    _BLOCK = 1024 * 1024

    def __init__(self, pipe: BinaryIO) -> None:
        self._pipe = pipe
        self._queue: queue.Queue[Optional[bytes]] = queue.Queue(self.MAX_PENDING // self._BLOCK)
        self._error: Optional[OSError] = None
        self._discard = False
        self._thread = threading.Thread(target=self._run, name="audio-sink", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while (block := self._queue.get()) is not None:
            # After an error or when discarding, only drain the queue
            if self._error is None and not self._discard:
                try:
                    self._pipe.write(block)
                except OSError as exc:
                    self._error = exc

    def write(self, data: bytes) -> None:
        for start in range(0, len(data), self._BLOCK):
            if self._error is not None:
                raise self._error
            self._queue.put(data[start : start + self._BLOCK])

    def close(self, discard: bool = False) -> Optional[OSError]:
        """Write (or discard) pending data, close the pipe, return any error."""
        self._discard = discard
        self._queue.put(None)
        self._thread.join()
        try:
            self._pipe.close()
        except OSError as exc:
            self._error = self._error or exc
        return self._error


def _ensure_ffmpeg() -> None:
    """Ensure ffmpeg binaries are available, respecting Strict Offline Mode."""
    from abogen.domain.ffmpeg_setup import ensure_ffmpeg

    ensure_ffmpeg()


def _get_ffmpeg_cache_root() -> str:
    from abogen.domain.ffmpeg_setup import get_ffmpeg_cache_root

    return get_ffmpeg_cache_root()


def open_audio_sink(
    path: Path,
    fmt: str,
    *,
    metadata: Optional[dict[str, str]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    extra_ffmpeg_args: Optional[list[str]] = None,
    ffmpeg_cmd: Optional[list[str]] = None,
    sample_rate: int = SAMPLE_RATE,
) -> AudioSink:
    """Open an audio output sink for writing raw float32 PCM samples.

    Args:
        path: Output file path.
        fmt: Output format ("wav", "flac", "mp3", "opus", "m4b").
        metadata: Optional metadata dict (ignored when ffmpeg_cmd is provided).
        cancel_check: Optional callable; if it returns True, writes are silently skipped.
        extra_ffmpeg_args: Optional extra args inserted after ffmpeg header (ignored when ffmpeg_cmd is provided).
        ffmpeg_cmd: Optional pre-built ffmpeg command list (for m4b with cover art etc.).

    Returns:
        AudioSink with write() and close() methods.
    """
    fmt = fmt.lower()
    rate = int(sample_rate or SAMPLE_RATE)
    path = Path(path)

    if fmt in {"wav", "flac"}:
        import soundfile as sf

        tmp_path = _temp_output_path(path)
        soundfile_obj = sf.SoundFile(
            str(tmp_path),
            mode="w",
            samplerate=rate,
            channels=1,
            format=fmt.upper(),
        )
        state = {"done": False}

        def _write_wav(data: np.ndarray) -> None:
            if state["done"]:
                return
            if cancel_check and cancel_check():
                return
            soundfile_obj.write(data)

        def _abort_wav() -> None:
            if state["done"]:
                return
            state["done"] = True
            try:
                soundfile_obj.close()
            except Exception:
                pass
            _unlink_quietly(tmp_path)

        def _close_wav() -> None:
            if state["done"]:
                return
            state["done"] = True
            try:
                soundfile_obj.close()
                os.replace(tmp_path, path)
            except Exception:
                _unlink_quietly(tmp_path)
                raise

        return AudioSink(write=_write_wav, close=_close_wav, abort=_abort_wav)

    # Compressed formats: pipe through ffmpeg
    _ensure_ffmpeg()

    tmp_path = _temp_output_path(path)
    if ffmpeg_cmd is not None:
        cmd = list(ffmpeg_cmd)
        final_arg = str(path)
        for index in range(len(cmd) - 1, -1, -1):
            if cmd[index] == final_arg:
                cmd[index] = str(tmp_path)
                break
    else:
        if rate != SAMPLE_RATE:
            cmd = build_ffmpeg_command(path, fmt, metadata=metadata, sample_rate=rate)
        else:
            cmd = build_ffmpeg_command(path, fmt, metadata=metadata)
        if extra_ffmpeg_args:
            cmd[2:2] = extra_ffmpeg_args
        if cmd and cmd[-1] == str(path):
            cmd[-1] = str(tmp_path)

    # Keep ffmpeg's stderr so a failed encode can be explained. It goes to an
    # unnamed temp file, which leaves nothing next to the user's output.
    stderr_file = tempfile.TemporaryFile()

    process = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=stderr_file
    )

    writer = _BackgroundWriter(process.stdin)
    state = {"done": False}

    def _read_stderr_tail() -> str:
        if stderr_file.closed:
            return ""
        try:
            stderr_file.seek(0)
            lines = stderr_file.read().decode("utf-8", errors="replace").splitlines()
            return "\n".join(lines[-25:])
        except Exception:
            return ""

    def _write_compressed(data: np.ndarray) -> None:
        if state["done"]:
            return
        if (cancel_check and cancel_check()) or process.stdin.closed:
            return
        try:
            writer.write(data.tobytes())
        except OSError as exc:
            tail = _read_stderr_tail()
            _abort_compressed()
            if tail:
                raise RuntimeError(
                    f"FFmpeg audio encoding failed ({fmt}) for {path}:\n{tail}"
                ) from exc
            raise RuntimeError(
                f"FFmpeg audio encoding failed ({fmt}) for {path}: {exc}"
            ) from exc

    def _is_cancelled() -> bool:
        try:
            return bool(cancel_check and cancel_check())
        except Exception:  # some callers signal cancellation by raising
            return True

    def _abort_compressed() -> None:
        if state["done"]:
            return
        state["done"] = True
        try:
            if not process.stdin.closed:
                try:
                    writer.close(discard=True)
                except Exception:
                    pass
        except Exception:
            pass
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        except Exception:
            pass
        try:
            if not stderr_file.closed:
                stderr_file.close()
        except Exception:
            pass
        _unlink_quietly(tmp_path)

    def _close_compressed() -> None:
        if state["done"]:
            return
        state["done"] = True
        cancelled = _is_cancelled()
        write_error = None
        if not process.stdin.closed:
            write_error = writer.close(discard=cancelled)
        # stdin is closed, so ffmpeg only needs to flush its trailer;
        # bound the wait so a hung encoder cannot pin the job forever.
        timeout_note = ""
        try:
            returncode = process.wait(timeout=600)
        except subprocess.TimeoutExpired:
            process.kill()
            returncode = process.wait()
            timeout_note = "ffmpeg timed out while finalizing and was killed. "
        tail = ""
        if not stderr_file.closed:
            if returncode != 0:
                stderr_file.seek(0)
                lines = stderr_file.read().decode("utf-8", errors="replace").splitlines()
                tail = timeout_note + "\n".join(lines[-25:])
            stderr_file.close()
        if returncode != 0:
            # Surface the real ffmpeg failure instead of letting a truncated
            # file cascade into the metadata-embed step with a misleading error.
            _unlink_quietly(tmp_path)
            raise RuntimeError(
                f"audio-sink ffmpeg failed (exit {returncode}) for {path}. "
                f"stderr tail:\n{tail}"
            )
        if cancelled:
            _unlink_quietly(tmp_path)
            if write_error is not None:
                raise write_error
            return
        if write_error is not None:
            _unlink_quietly(tmp_path)
            raise write_error
        if tmp_path.exists():
            try:
                os.replace(tmp_path, path)
            except OSError:
                _unlink_quietly(tmp_path)
                raise

    return AudioSink(
        write=_write_compressed,
        close=_close_compressed,
        abort=_abort_compressed,
    )
