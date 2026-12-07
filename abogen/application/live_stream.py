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

from abogen.application.memory_audio import encode_pcm_to_wav_bytes
from abogen.domain.audio_buffer import SAMPLE_RATE

FIRST_CHUNK_SECONDS = 1.5
SUBSEQUENT_CHUNK_SECONDS = 5.0
MAX_MEMORY_BYTES = 128 * 1024 * 1024


def _atomic_write_json(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, target)


_ATTACHING_PUNCT = set(".,!?;:%)]}\u201d\u2019\u00bb\u203a\u2026")
_OPENING_PUNCT = set("([{\u201c\u2018\u00ab\u2039$\u20ac\u00a3")
_CONTRACTIONS = {
    "'s", "'t", "'re", "'ve", "'ll", "'d", "'m", "n't",
    "\u2019s", "\u2019t", "\u2019re", "\u2019ve", "\u2019ll", "\u2019d", "\u2019m", "n\u2019t",
}


def _extract_words(
    tokens: List[Any],
    *,
    global_start: float,
    global_end: float,
) -> Optional[List[Dict[str, Any]]]:
    if not tokens or len(tokens) <= 1:
        return None
    words: List[Dict[str, Any]] = []
    prev_ws = " "
    attach_next = False
    for tok in tokens:
        if isinstance(tok, dict):
            text = str(tok.get("text") or "").strip()
            t_start = tok.get("start")
            t_end = tok.get("end")
            ws = tok.get("whitespace")
        else:
            text = str(getattr(tok, "text", "") or "").strip()
            t_start = getattr(tok, "start_ts", getattr(tok, "start", None))
            t_end = getattr(tok, "end_ts", getattr(tok, "end", None))
            ws = getattr(tok, "whitespace", None)
        if not text:
            if ws:
                prev_ws = str(ws)
                attach_next = False
            continue
        s = round(float(t_start) if t_start is not None else global_start, 3)
        e = round(max(s, float(t_end) if t_end is not None else max(s, global_end)), 3)

        is_attaching = (
            all(ch in _ATTACHING_PUNCT for ch in text)
            or text.lower() in _CONTRACTIONS
        )
        should_merge_prev = bool(words) and (
            attach_next
            or is_attaching
            or (prev_ws == "" and not all(ch in _OPENING_PUNCT for ch in text))
        )

        if should_merge_prev:
            words[-1]["text"] = f"{words[-1]['text']}{text}"
            words[-1]["end"] = max(words[-1]["end"], e)
        else:
            words.append({"text": text, "start": s, "end": e})

        ws_str = " " if ws is None else str(ws)
        prev_ws = ws_str
        attach_next = all(ch in _OPENING_PUNCT for ch in text) or (
            words[-1]["text"][-1:] in _OPENING_PUNCT and ws_str == ""
        )
    return words or None


class LiveStreamRecorder:
    """Thread-safe incremental WAV chunk recorder for active conversion jobs.

    Stores WAV chunks directly in memory so live listening never writes cache
    files to app storage. An optional ``live_dir`` may still be passed for tests
    that inspect on-disk manifests.
    """

    def __init__(
        self,
        job_id: str,
        live_dir: Optional[Path] = None,
        *,
        sample_rate: int = SAMPLE_RATE,
        max_memory_bytes: int = MAX_MEMORY_BYTES,
        on_chunk_flushed: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self._job_id = job_id
        self._dir: Optional[Path] = Path(live_dir) if live_dir is not None else None
        if self._dir is not None:
            self._dir.mkdir(parents=True, exist_ok=True)
        self._sample_rate = int(sample_rate or SAMPLE_RATE)
        self._max_memory_bytes = max(0, int(max_memory_bytes))
        self._on_chunk_flushed = on_chunk_flushed
        self._lock = threading.RLock()

        self._chapters: List[Dict[str, Any]] = []
        self._chunks: List[Dict[str, Any]] = []
        self._chunk_bytes: Dict[int, bytes] = {}
        self._chunk_bytes_total = 0
        self._cues: List[Dict[str, Any]] = []

        self._pending_audio: List[np.ndarray] = []
        self._pending_cues: List[Dict[str, Any]] = []
        self._pending_samples = 0
        self._pending_start = 0.0
        self._current_chapter_index = 0
        self._current_chapter_title = "Chapter 1"
        self._total_chapters = 1

    @property
    def directory(self) -> Optional[Path]:
        return self._dir

    def set_planned_chapters(self, chapters: List[Dict[str, Any]]) -> None:
        """Pre-seed all planned chapters with pending status before synthesis starts."""
        with self._lock:
            self._total_chapters = max(1, len(chapters))
            by_idx = {int(c["index"]): c for c in self._chapters}
            for item in chapters:
                idx = int(item.get("index", len(by_idx)))
                if idx in by_idx:
                    continue
                by_idx[idx] = {
                    "index": idx,
                    "title": str(item.get("title") or f"Chapter {idx + 1}"),
                    "start": None,
                    "end": None,
                    "ready": False,
                    "status": "pending",
                }
            self._chapters = [by_idx[k] for k in sorted(by_idx.keys())]
            self._write_manifest_locked()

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
            start_val = round(float(start_time), 3)

            for ch in self._chapters:
                if ch["index"] < chapter_index:
                    if ch.get("end") is None or float(ch.get("end") or 0.0) < start_val:
                        ch["end"] = start_val
                    ch["ready"] = True
                    ch["status"] = "ready"

            existing = next((c for c in self._chapters if c["index"] == chapter_index), None)
            if existing is None:
                self._chapters.append(
                    {
                        "index": int(chapter_index),
                        "title": self._current_chapter_title,
                        "start": start_val,
                        "end": start_val,
                        "ready": False,
                        "status": "generating",
                    }
                )
                self._chapters.sort(key=lambda c: int(c["index"]))
            else:
                existing["title"] = self._current_chapter_title
                existing["start"] = start_val
                existing["end"] = start_val
                existing["ready"] = False
                existing["status"] = "generating"
            self._write_manifest_locked()

    def add_segment(
        self,
        chapter_index: int,
        text: str,
        audio: Any,
        tokens: Optional[List[Any]],
        start_time: float,
        duration: float,
        *,
        is_heading: bool = False,
    ) -> None:
        arr = np.asarray(audio, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return
        dur = float(duration) if duration > 0 else (arr.shape[0] / float(self._sample_rate))
        start_val = float(start_time)
        end_val = start_val + dur

        with self._lock:
            target_ch = next((c for c in self._chapters if c["index"] == chapter_index), None)
            if target_ch is None:
                self._chapters.append(
                    {
                        "index": int(chapter_index),
                        "title": self._current_chapter_title,
                        "start": round(start_val, 3),
                        "end": round(end_val, 3),
                        "ready": False,
                        "status": "generating",
                    }
                )
                self._chapters.sort(key=lambda c: int(c["index"]))
            else:
                if target_ch.get("start") is None:
                    target_ch["start"] = round(start_val, 3)
                target_ch["end"] = round(end_val, 3)
                target_ch["status"] = "generating"

            if self._pending_samples == 0:
                self._pending_start = start_val

            self._pending_audio.append(arr)
            self._pending_samples += int(arr.shape[0])

            clean_text = " ".join((text or "").split())
            if clean_text:
                cue: Dict[str, Any] = {
                    "id": len(self._cues) + len(self._pending_cues),
                    "chapter_index": int(chapter_index),
                    "chunk_index": len(self._chunks),
                    "start": round(start_val, 3),
                    "end": round(end_val, 3),
                    "text": clean_text,
                    "words": _extract_words(tokens or [], global_start=start_val, global_end=end_val),
                }
                if is_heading:
                    cue["is_heading"] = True
                self._pending_cues.append(cue)

            threshold_sec = FIRST_CHUNK_SECONDS if not self._chunks else SUBSEQUENT_CHUNK_SECONDS
            if (self._pending_samples / float(self._sample_rate)) >= threshold_sec:
                self._flush_locked()

    def add_silence(
        self,
        duration_sec: float,
        *,
        chapter_index: Optional[int] = None,
        start_time: Optional[float] = None,
    ) -> None:
        """Append silence samples to keep live chunk timing aligned with master audio."""
        dur = float(duration_sec)
        if dur <= 0:
            return
        n_samples = int(round(dur * self._sample_rate))
        if n_samples <= 0:
            return
        silence = np.zeros(n_samples, dtype=np.float32)
        with self._lock:
            if self._pending_samples == 0:
                self._pending_start = (
                    float(start_time)
                    if start_time is not None
                    else float(self._chunks[-1]["end"] if self._chunks else 0.0)
                )
            self._pending_audio.append(silence)
            self._pending_samples += n_samples
            ch_idx = self._current_chapter_index if chapter_index is None else int(chapter_index)
            target_ch = next((c for c in self._chapters if c["index"] == ch_idx), None)
            if target_ch is not None and start_time is not None:
                target_ch["end"] = round(float(start_time) + dur, 3)

            threshold_sec = FIRST_CHUNK_SECONDS if not self._chunks else SUBSEQUENT_CHUNK_SECONDS
            if (self._pending_samples / float(self._sample_rate)) >= threshold_sec:
                self._flush_locked()

    def flush(self, *, mark_complete: bool = False) -> Optional[Dict[str, Any]]:
        with self._lock:
            flushed = self._flush_locked()
            if mark_complete and self._chapters:
                for ch in self._chapters:
                    if ch["index"] <= self._current_chapter_index or ch.get("status") == "generating":
                        ch["ready"] = True
                        ch["status"] = "ready"
                self._write_manifest_locked()
            return flushed

    def _flush_locked(self) -> Optional[Dict[str, Any]]:
        if self._pending_samples <= 0 or not self._pending_audio:
            return None

        chunk_index = len(self._chunks)
        filename = f"chunk_{chunk_index:06d}.wav"

        samples = (
            self._pending_audio[0]
            if len(self._pending_audio) == 1
            else np.concatenate(self._pending_audio)
        )
        wav_bytes = encode_pcm_to_wav_bytes(samples, self._sample_rate)
        self._chunk_bytes[chunk_index] = wav_bytes
        self._chunk_bytes_total += len(wav_bytes)
        self._evict_old_chunk_bytes_locked()

        if self._dir is not None:
            target = self._dir / filename
            tmp = self._dir / f"{filename}.tmp"
            tmp.write_bytes(wav_bytes)
            os.replace(tmp, target)

        duration = samples.shape[0] / float(self._sample_rate)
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

        active_ch = next(
            (c for c in self._chapters if c["index"] == self._current_chapter_index),
            self._chapters[-1] if self._chapters else None,
        )
        if active_ch is not None:
            prev_end = float(active_ch.get("end") or 0.0)
            active_ch["end"] = round(max(prev_end, chunk_end), 3)
            if active_ch.get("status") != "ready":
                active_ch["status"] = "generating"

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
        if self._dir is None:
            return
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

    def get_chunk_bytes(self, chunk_index: int) -> Optional[bytes]:
        with self._lock:
            data = self._chunk_bytes.get(chunk_index)
            if data is not None:
                return data
            if self._dir is not None and 0 <= chunk_index < len(self._chunks):
                p = self._dir / self._chunks[chunk_index]["filename"]
                if p.is_file():
                    return p.read_bytes()
            return None

    def _evict_old_chunk_bytes_locked(self) -> None:
        """Keep at most ``_max_memory_bytes`` of WAV chunks in RAM (oldest first)."""
        if self._max_memory_bytes <= 0:
            return
        if self._chunk_bytes_total <= self._max_memory_bytes:
            return
        for idx in sorted(self._chunk_bytes.keys()):
            if self._chunk_bytes_total <= self._max_memory_bytes or len(self._chunk_bytes) <= 1:
                break
            removed = self._chunk_bytes.pop(idx, None)
            if removed is not None:
                self._chunk_bytes_total -= len(removed)

    def clear_audio(self) -> None:
        """Drop all buffered PCM and encoded WAV chunks from memory."""
        with self._lock:
            self._chunk_bytes.clear()
            self._chunk_bytes_total = 0
            self._pending_audio.clear()
            self._pending_cues.clear()
            self._pending_samples = 0

    def get_chunk_path(self, chunk_index: int) -> Optional[Path]:
        with self._lock:
            if self._dir is None or chunk_index < 0 or chunk_index >= len(self._chunks):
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
    "MAX_MEMORY_BYTES",
    "SUBSEQUENT_CHUNK_SECONDS",
    "cleanup_live_dir",
    "load_live_manifest_from_disk",
]
