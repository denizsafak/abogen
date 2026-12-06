"""Backend playback and reading progress persistence stored in abogen's config directory."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from abogen.utils import get_user_settings_dir

PROGRESS_SCHEMA_VERSION = 1


def _default_progress_path() -> Path:
    return Path(get_user_settings_dir()) / "playback_progress.json"


class PlaybackProgressStore:
    """Thread-safe atomic JSON store tracking per-book listening and reading positions."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = Path(path) if path is not None else _default_progress_path()
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        return self._path

    def _read_raw_locked(self) -> Dict[str, Dict[str, Any]]:
        if not self._path.is_file():
            return {}
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        if isinstance(payload, dict) and isinstance(payload.get("books"), dict):
            return {
                str(k): dict(v)
                for k, v in payload["books"].items()
                if isinstance(v, Mapping)
            }
        return {}

    def _write_raw_locked(self, books: Dict[str, Dict[str, Any]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {"version": PROGRESS_SCHEMA_VERSION, "books": books},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        os.replace(tmp, self._path)

    def list_all(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return self._read_raw_locked()

    def list_recent(self, *, limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._read_raw_locked().values())
        items.sort(key=lambda item: float(item.get("last_played_at") or 0.0), reverse=True)
        return items[: max(1, int(limit))]

    def get(self, book_id: str) -> Optional[Dict[str, Any]]:
        key = str(book_id or "").strip()
        if not key:
            return None
        with self._lock:
            entry = self._read_raw_locked().get(key)
            return dict(entry) if entry is not None else None

    def upsert(self, record: Mapping[str, Any]) -> Dict[str, Any]:
        book_id = str(record.get("book_id") or "").strip()
        if not book_id:
            raise ValueError("book_id is required")

        pos = max(0.0, float(record.get("position_seconds") or 0.0))
        dur = max(0.0, float(record.get("duration_seconds") or 0.0))
        if dur > 0:
            pct = min(100.0, max(0.0, (pos / dur) * 100.0))
        else:
            pct = max(0.0, min(100.0, float(record.get("percent") or 0.0)))

        completed = bool(record.get("completed")) or (dur > 10.0 and pos >= dur - 3.0)
        entry: Dict[str, Any] = {
            "book_id": book_id,
            "title": str(record.get("title") or "").strip(),
            "audio_path": str(record.get("audio_path") or "").strip() or None,
            "job_id": str(record.get("job_id") or "").strip() or None,
            "position_seconds": round(pos, 3),
            "duration_seconds": round(dur, 3),
            "chapter_index": max(0, int(record.get("chapter_index") or 0)),
            "chapter_title": str(record.get("chapter_title") or "").strip(),
            "cue_index": (
                int(record["cue_index"])
                if record.get("cue_index") is not None
                else None
            ),
            "word_index": (
                int(record["word_index"])
                if record.get("word_index") is not None
                else None
            ),
            "percent": round(pct, 2),
            "completed": completed,
            "last_played_at": float(record.get("last_played_at") or time.time()),
        }

        with self._lock:
            books = self._read_raw_locked()
            books[book_id] = entry
            self._write_raw_locked(books)
        return dict(entry)

    def delete(self, book_id: str) -> bool:
        key = str(book_id or "").strip()
        if not key:
            return False
        with self._lock:
            books = self._read_raw_locked()
            if key not in books:
                return False
            del books[key]
            self._write_raw_locked(books)
            return True


__all__ = ["PROGRESS_SCHEMA_VERSION", "PlaybackProgressStore"]
