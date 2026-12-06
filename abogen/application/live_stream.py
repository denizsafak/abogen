"""Live audio chunk recorder for listening to books while they are processing.

Buffers synthesized 24kHz float32 segments into playable WAV chunks and updates
a JSON manifest atomically so the browser Reader can stream chapters in real time.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import numpy as np
import soundfile as sf

from abogen.domain.audio_buffer import SAMPLE_RATE

FIRST_CHUNK_SECONDS = 1.5
SUBSEQUENT_CHUNK_SECONDS = 5.0


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, target)


def _extract_words(
    tokens: List[Any],
    *,
    global_start: float,
    global_end: float,
) -> Optional[List[Dict[str, Any]]]:
    if not tokens or len(tokens) <= 1:
        return None
    words: List[Dict[str, Any]] = []
    for tok in tokens:
        if isinstance(tok, dict):
            text = str(tok.get("text") or "").strip()
            t_start = tok.get("start")
            t_end = tok.get("end")
        else:
            text = str(getattr(tok, "text", "") or "").strip()
            t_start = getattr(tok, "start_ts", getattr(tok, "start", None))
            t_end = getattr(tok, "end_ts", getattr(tok, "end", None))
        if not text:
            continue
        s = float(t_start) if t_start is not None else global_start
        e = float(t_end) if t_end is not None else max(s, global_end)
        words.append(
            {
                "text": text,
                "start": round(s, 3),
                "end": round(max(s, e), 3),
            }
        )
    return words or None


class LiveStreamRecorder:
    """Thread-safe incremental WAV chunk recorder for active conversion jobs."""

    def __init__(
        self,
        job_id: str,
        live_dir: Path,
        *,
        on_chunk_flushed: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self._job_id = job_id
        self._dir = Path(live_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._on_chunk_flushed = on_chunk_flushed
        self._lock = threading.RLock()

        self._chapters: List[Dict[str, Any]] = []
        self._chunks: List[Dict[str, Any]] = []
        self._cues: List[Dict[str, Any]] = []

        self._pending_audio: List[np.ndarray] = []
        self._pending_cues: List[Dict[str, Any]] = []
        self._pending_samples = 0
        self._pending_start = 0.0
        self._current_chapter_index = 0
        self._current_chapter_title = "Chapter 1"
        self._total_chapters = 1

    @property
    def directory(self) -> Path:
        return self._dir

    def start_chapter(
        self,
        chapter_index: int,
        title: str,
        start_time: float,
        total_chapters: int = 1,
    ) -> None:
        with self._lock:
            if self._pending_samples > 0:
                self._flush_locked()
            self._current_chapter_index = int(chapter_index)
            self._current_chapter_title = title or f"Chapter {chapter_index + 1}"
            self._total_chapters = max(1, int(total_chapters))
            # Mark any previous chapter as ended
            if self._chapters and self._chapters[-1]["index"] < chapter_index:
                self._chapters[-1]["end"] = round(float(start_time), 3)
                self._chapters[-1]["ready"] = True

            existing = next((c for c in self._chapters if c["index"] == chapter_index), None)
            if existing is None:
                self._chapters.append(
                    {
                        "index": int(chapter_index),
                        "title": self._current_chapter_title,
                        "start": round(float(start_time), 3),
                        "end": round(float(start_time), 3),
                        "ready": False,
                    }
                )
            self._write_manifest_locked()

    def add_segment(
        self,
        chapter_index: int,
        text: str,
        audio: Any,
        tokens: Optional[List[Any]],
        start_time: float,
        duration: float,
    ) -> None:
        arr = np.asarray(audio, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return
        dur = float(duration) if duration > 0 else (arr.shape[0] / float(SAMPLE_RATE))
        start_val = float(start_time)
        end_val = start_val + dur

        with self._lock:
            if not self._chapters:
                self._chapters.append(
                    {
                        "index": int(chapter_index),
                        "title": self._current_chapter_title,
                        "start": round(start_val, 3),
                        "end": round(end_val, 3),
                        "ready": False,
                    }
                )
            else:
                self._chapters[-1]["end"] = round(end_val, 3)

            if self._pending_samples == 0:
                self._pending_start = start_val

            self._pending_audio.append(arr)
            self._pending_samples += int(arr.shape[0])

            clean_text = " ".join((text or "").split())
            if clean_text:
                cue = {
                    "id": len(self._cues) + len(self._pending_cues),
                    "chapter_index": int(chapter_index),
                    "chunk_index": len(self._chunks),
                    "start": round(start_val, 3),
                    "end": round(end_val, 3),
                    "text": clean_text,
                    "words": _extract_words(tokens or [], global_start=start_val, global_end=end_val),
                }
                self._pending_cues.append(cue)

            threshold_sec = FIRST_CHUNK_SECONDS if not self._chunks else SUBSEQUENT_CHUNK_SECONDS
            if (self._pending_samples / float(SAMPLE_RATE)) >= threshold_sec:
                self._flush_locked()

    def flush(self, *, mark_complete: bool = False) -> Optional[Dict[str, Any]]:
        with self._lock:
            flushed = self._flush_locked()
            if mark_complete and self._chapters:
                self._chapters[-1]["ready"] = True
                self._write_manifest_locked()
            return flushed

    def _flush_locked(self) -> Optional[Dict[str, Any]]:
        if self._pending_samples <= 0 or not self._pending_audio:
            return None

        chunk_index = len(self._chunks)
        filename = f"chunk_{chunk_index:06d}.wav"
        target = self._dir / filename
        tmp = self._dir / f"{filename}.tmp"

        samples = (
            self._pending_audio[0]
            if len(self._pending_audio) == 1
            else np.concatenate(self._pending_audio)
        )
        sf.write(str(tmp), samples, SAMPLE_RATE, format="WAV")
        os.replace(tmp, target)

        duration = samples.shape[0] / float(SAMPLE_RATE)
        chunk_start = self._pending_start
        chunk_end = chunk_start + duration

        chunk_meta = {
            "index": chunk_index,
            "chapter_index": self._current_chapter_index,
            "start": round(chunk_start, 3),
            "end": round(chunk_end, 3),
            "duration": round(duration, 3),
            "filename": filename,
        }
        self._chunks.append(chunk_meta)

        flushed_cues: List[Dict[str, Any]] = []
        for cue in self._pending_cues:
            cue["chunk_index"] = chunk_index
            cue["chunk_start"] = round(chunk_start, 3)
            cue["chunk_end"] = round(chunk_end, 3)
            self._cues.append(cue)
            flushed_cues.append(dict(cue))

        if self._chapters:
            self._chapters[-1]["end"] = round(max(self._chapters[-1]["end"], chunk_end), 3)
            self._chapters[-1]["ready"] = True

        self._pending_audio.clear()
        self._pending_cues.clear()
        self._pending_samples = 0

        self._write_manifest_locked()

        event_payload = {
            "job_id": self._job_id,
            "chunk_index": chunk_index,
            "chapter_index": self._current_chapter_index,
            "chapter_title": self._current_chapter_title,
            "start": chunk_meta["start"],
            "end": chunk_meta["end"],
            "duration": chunk_meta["duration"],
            "cues": flushed_cues,
        }
        if self._on_chunk_flushed is not None:
            try:
                self._on_chunk_flushed(event_payload)
            except Exception:
                pass
        return event_payload

    def _write_manifest_locked(self) -> None:
        _atomic_write_json(
            self._dir / "live_manifest.json",
            {
                "job_id": self._job_id,
                "chapters": list(self._chapters),
                "chunks": list(self._chunks),
                "cues": list(self._cues),
            },
        )

    def get_manifest(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "chapters": [dict(c) for c in self._chapters],
                "chunks": [dict(c) for c in self._chunks],
                "cues": [dict(c) for c in self._cues],
            }

    def get_chunk_path(self, chunk_index: int) -> Optional[Path]:
        with self._lock:
            if chunk_index < 0 or chunk_index >= len(self._chunks):
                return None
            p = self._dir / self._chunks[chunk_index]["filename"]
            return p if p.is_file() else None


def load_live_manifest_from_disk(live_dir: Path) -> Dict[str, Any]:
    manifest_file = Path(live_dir) / "live_manifest.json"
    if not manifest_file.is_file():
        return {"chapters": [], "chunks": [], "cues": []}
    try:
        data = json.loads(manifest_file.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {
                "chapters": list(data.get("chapters") or []),
                "chunks": list(data.get("chunks") or []),
                "cues": list(data.get("cues") or []),
            }
    except Exception:
        pass
    return {"chapters": [], "chunks": [], "cues": []}


def cleanup_live_dir(live_dir: Path) -> None:
    try:
        if Path(live_dir).exists():
            shutil.rmtree(live_dir, ignore_errors=True)
    except Exception:
        pass


__all__ = [
    "FIRST_CHUNK_SECONDS",
    "LiveStreamRecorder",
    "SUBSEQUENT_CHUNK_SECONDS",
    "cleanup_live_dir",
    "load_live_manifest_from_disk",
]
