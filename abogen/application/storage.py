"""SQLite persistence store and legacy queue_state.json (v7/v8) migrator.

Uses Python's standard-library ``sqlite3`` in WAL mode to persist jobs,
sequenced job events (for SSE ``Last-Event-ID`` replay), and preparation drafts
without rewriting a monolithic JSON snapshot on every progress tick.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from abogen.application.conversion_config import (
    ChapterChunkConfig,
    CoverConfig,
    Epub3ExportConfig,
    PronunciationConfig,
    SaveConfig,
    SubtitleConfig,
    SubtitleInputConfig,
    WordSubstitutionConfig,
)
from abogen.application.conversion_request import ConversionRequest
from abogen.domain.enums import (
    Language,
    OutputFormat,
    SaveMode,
    SubtitleFormat,
    SubtitleMode,
)
from abogen.domain.settings_core import normalize_save_mode

SCHEMA_VERSION = 1


# ─── ConversionRequest Serialization ─────────────────────────────────


def _enum_val(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


def _path_str(value: Optional[Path]) -> Optional[str]:
    return str(value) if value is not None else None


def _opt_path(value: Any) -> Optional[Path]:
    if value in (None, ""):
        return None
    return Path(str(value))


def request_to_dict(request: ConversionRequest) -> Dict[str, Any]:
    """Serialize a :class:`ConversionRequest` to a JSON-compatible dictionary."""
    return {
        "source_path": _path_str(request.source_path),
        "direct_text": request.direct_text,
        "original_filename": request.original_filename,
        "language": _enum_val(request.language),
        "tts_provider": request.tts_provider,
        "tts_model": request.tts_model,
        "voice": request.voice,
        "voice_profile": request.voice_profile,
        "speed": request.speed,
        "use_gpu": request.use_gpu,
        "supertonic_total_steps": request.supertonic_total_steps,
        "output_format": _enum_val(request.output_format),
        "silence_between_chapters": request.silence_between_chapters,
        "chapter_intro_delay": request.chapter_intro_delay,
        "replace_single_newlines": request.replace_single_newlines,
        "use_spacy_segmentation": request.use_spacy_segmentation,
        "read_title_intro": request.read_title_intro,
        "read_closing_outro": request.read_closing_outro,
        "auto_prefix_chapter_titles": request.auto_prefix_chapter_titles,
        "normalize_chapter_opening_caps": request.normalize_chapter_opening_caps,
        "metadata_tags": dict(request.metadata_tags or {}),
        "subtitle": {
            "mode": _enum_val(request.subtitle.mode),
            "format": _enum_val(request.subtitle.format),
            "max_words": request.subtitle.max_words,
            "style": request.subtitle.style,
        },
        "save": {
            "mode": _enum_val(request.save.mode),
            "output_folder": _path_str(request.save.output_folder),
            "save_chapters_separately": request.save.save_chapters_separately,
            "merge_chapters_at_end": request.save.merge_chapters_at_end,
            "separate_chapters_format": _enum_val(request.save.separate_chapters_format),
            "save_as_project": request.save.save_as_project,
        },
        "cover": {
            "path": _path_str(request.cover.path),
            "mime": request.cover.mime,
        },
        "pronunciation": {
            "pronunciation_overrides": [dict(x) for x in request.pronunciation.pronunciation_overrides],
            "manual_overrides": [dict(x) for x in request.pronunciation.manual_overrides],
            "heteronym_overrides": [dict(x) for x in request.pronunciation.heteronym_overrides],
            "normalization_overrides": (
                dict(request.pronunciation.normalization_overrides)
                if request.pronunciation.normalization_overrides is not None
                else None
            ),
        },
        "epub3_export": (
            {"book_id": request.epub3_export.book_id}
            if request.epub3_export is not None
            else None
        ),
        "word_substitution": (
            {
                "substitutions_list": request.word_substitution.substitutions_list,
                "case_sensitive": request.word_substitution.case_sensitive,
                "replace_caps": request.word_substitution.replace_caps,
                "replace_numerals": request.word_substitution.replace_numerals,
                "fix_punctuation": request.word_substitution.fix_punctuation,
            }
            if request.word_substitution is not None
            else None
        ),
        "subtitle_input": (
            {
                "is_timestamp_text": request.subtitle_input.is_timestamp_text,
                "use_silent_gaps": request.subtitle_input.use_silent_gaps,
                "subtitle_speed_method": request.subtitle_input.subtitle_speed_method,
            }
            if request.subtitle_input is not None
            else None
        ),
        "chapter_chunk": (
            {
                "chapter_overrides": [dict(x) for x in request.chapter_chunk.chapter_overrides],
                "chunks": [dict(x) for x in request.chapter_chunk.chunks],
                "chunk_level": request.chapter_chunk.chunk_level,
                "speaker_mode": request.chapter_chunk.speaker_mode,
                "speakers": dict(request.chapter_chunk.speakers),
            }
            if request.chapter_chunk is not None
            else None
        ),
    }


def _parse_language(raw: Any) -> Language:
    if isinstance(raw, Language):
        return raw
    try:
        return Language.from_str(str(raw or "en-US"))
    except ValueError:
        return Language.EN_US


def _parse_output_format(raw: Any) -> OutputFormat:
    if isinstance(raw, OutputFormat):
        return raw
    try:
        return OutputFormat.from_str(str(raw or "wav"))
    except ValueError:
        return OutputFormat.WAV


def _parse_subtitle_mode(raw: Any) -> SubtitleMode:
    if isinstance(raw, SubtitleMode):
        return raw
    try:
        return SubtitleMode.from_str(str(raw or "Disabled"))
    except ValueError:
        return SubtitleMode.DISABLED


def _parse_subtitle_format(raw: Any) -> SubtitleFormat:
    if isinstance(raw, SubtitleFormat):
        return raw
    text = str(raw or "srt").strip().lstrip(".").lower()
    if text.startswith("ass"):
        return SubtitleFormat.ASS
    try:
        return SubtitleFormat.from_str(text)
    except ValueError:
        return SubtitleFormat.SRT


def _parse_save_mode(raw: Any) -> SaveMode:
    if isinstance(raw, SaveMode):
        return raw
    candidate = str(raw or "").strip()
    try:
        return SaveMode(candidate.lower())
    except ValueError:
        normalized = normalize_save_mode(candidate, SaveMode.SAVE_NEXT_TO_INPUT.value)
        try:
            return SaveMode(normalized)
        except ValueError:
            return SaveMode.SAVE_NEXT_TO_INPUT


def request_from_dict(data: Mapping[str, Any]) -> ConversionRequest:
    """Deserialize a dictionary produced by :func:`request_to_dict`."""
    sub_raw = data.get("subtitle") or {}
    save_raw = data.get("save") or {}
    cover_raw = data.get("cover") or {}
    pron_raw = data.get("pronunciation") or {}
    epub3_raw = data.get("epub3_export")
    ws_raw = data.get("word_substitution")
    sub_in_raw = data.get("subtitle_input")
    cc_raw = data.get("chapter_chunk")

    subtitle = SubtitleConfig(
        mode=_parse_subtitle_mode(sub_raw.get("mode", "Disabled")),
        format=_parse_subtitle_format(sub_raw.get("format", "srt")),
        max_words=int(sub_raw.get("max_words", 50)),
        style=sub_raw.get("style"),
    )
    save = SaveConfig(
        mode=_parse_save_mode(save_raw.get("mode", SaveMode.SAVE_NEXT_TO_INPUT.value)),
        output_folder=_opt_path(save_raw.get("output_folder")),
        save_chapters_separately=bool(save_raw.get("save_chapters_separately", False)),
        merge_chapters_at_end=bool(save_raw.get("merge_chapters_at_end", True)),
        separate_chapters_format=_parse_output_format(
            save_raw.get("separate_chapters_format", "wav")
        ),
        save_as_project=bool(save_raw.get("save_as_project", False)),
    )
    cover = CoverConfig(
        path=_opt_path(cover_raw.get("path")),
        mime=cover_raw.get("mime"),
    )
    pronunciation = PronunciationConfig(
        pronunciation_overrides=[dict(x) for x in pron_raw.get("pronunciation_overrides", [])],
        manual_overrides=[dict(x) for x in pron_raw.get("manual_overrides", [])],
        heteronym_overrides=[dict(x) for x in pron_raw.get("heteronym_overrides", [])],
        normalization_overrides=(
            dict(pron_raw["normalization_overrides"])
            if pron_raw.get("normalization_overrides") is not None
            else None
        ),
    )
    epub3_export = (
        Epub3ExportConfig(book_id=str(epub3_raw.get("book_id", "")))
        if isinstance(epub3_raw, Mapping)
        else None
    )
    word_substitution = (
        WordSubstitutionConfig(
            substitutions_list=str(ws_raw.get("substitutions_list", "")),
            case_sensitive=bool(ws_raw.get("case_sensitive", False)),
            replace_caps=bool(ws_raw.get("replace_caps", False)),
            replace_numerals=bool(ws_raw.get("replace_numerals", False)),
            fix_punctuation=bool(ws_raw.get("fix_punctuation", False)),
        )
        if isinstance(ws_raw, Mapping)
        else None
    )
    subtitle_input = (
        SubtitleInputConfig(
            is_timestamp_text=bool(sub_in_raw.get("is_timestamp_text", False)),
            use_silent_gaps=bool(sub_in_raw.get("use_silent_gaps", False)),
            subtitle_speed_method=str(sub_in_raw.get("subtitle_speed_method", "tts")),
        )
        if isinstance(sub_in_raw, Mapping)
        else None
    )
    chapter_chunk = (
        ChapterChunkConfig(
            chapter_overrides=[dict(x) for x in cc_raw.get("chapter_overrides", [])],
            chunks=[dict(x) for x in cc_raw.get("chunks", [])],
            chunk_level=str(cc_raw.get("chunk_level", "paragraph")),
            speaker_mode=str(cc_raw.get("speaker_mode", "single")),
            speakers=dict(cc_raw.get("speakers", {})),
        )
        if isinstance(cc_raw, Mapping)
        else None
    )

    return ConversionRequest(
        source_path=_opt_path(data.get("source_path")),
        direct_text=data.get("direct_text"),
        original_filename=str(data.get("original_filename", "")),
        language=_parse_language(data.get("language", "en-US")),
        tts_provider=str(data.get("tts_provider", "kokoro") or "kokoro"),
        tts_model=str(data.get("tts_model", "") or ""),
        voice=str(data.get("voice", "M1") or "M1"),
        voice_profile=data.get("voice_profile"),
        speed=float(data.get("speed", 1.0)),
        use_gpu=bool(data.get("use_gpu", True)),
        supertonic_total_steps=int(data.get("supertonic_total_steps", 8)),
        output_format=_parse_output_format(data.get("output_format", "wav")),
        silence_between_chapters=float(data.get("silence_between_chapters", 2.0)),
        chapter_intro_delay=float(data.get("chapter_intro_delay", 0.0)),
        replace_single_newlines=bool(data.get("replace_single_newlines", False)),
        use_spacy_segmentation=bool(data.get("use_spacy_segmentation", True)),
        read_title_intro=bool(data.get("read_title_intro", False)),
        read_closing_outro=bool(data.get("read_closing_outro", True)),
        auto_prefix_chapter_titles=bool(data.get("auto_prefix_chapter_titles", True)),
        normalize_chapter_opening_caps=bool(data.get("normalize_chapter_opening_caps", False)),
        metadata_tags=dict(data.get("metadata_tags") or {}),
        subtitle=subtitle,
        save=save,
        cover=cover,
        pronunciation=pronunciation,
        epub3_export=epub3_export,
        word_substitution=word_substitution,
        subtitle_input=subtitle_input,
        chapter_chunk=chapter_chunk,
    )


# ─── SQLiteStore ─────────────────────────────────────────────────────


class SQLiteStore:
    """Thread-safe SQLite (WAL) persistence store for jobs, events, and drafts."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at REAL NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    status TEXT NOT NULL,
                    queue_position INTEGER,
                    original_filename TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    result_json TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS job_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT,
                    type TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    data_json TEXT NOT NULL
                )
                """
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_job_events_job_seq ON job_events(job_id, seq)"
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS drafts (
                    id TEXT PRIMARY KEY,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    expires_at REAL,
                    payload_json TEXT NOT NULL
                )
                """
            )
            cur.execute(
                "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (SCHEMA_VERSION, time.time()),
            )
            self._conn.commit()

    # ── Jobs ─────────────────────────────────────────────────────────

    def upsert_job(
        self,
        job_id: str,
        *,
        created_at: float,
        updated_at: float,
        status: str,
        queue_position: Optional[int],
        original_filename: str,
        request_dict: Mapping[str, Any],
        state_dict: Mapping[str, Any],
        result_dict: Mapping[str, Any],
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO jobs (
                    id, created_at, updated_at, status, queue_position,
                    original_filename, request_json, state_json, result_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    status = excluded.status,
                    queue_position = excluded.queue_position,
                    original_filename = excluded.original_filename,
                    request_json = excluded.request_json,
                    state_json = excluded.state_json,
                    result_json = excluded.result_json
                """,
                (
                    job_id,
                    float(created_at),
                    float(updated_at),
                    status,
                    queue_position,
                    original_filename,
                    json.dumps(request_dict),
                    json.dumps(state_dict),
                    json.dumps(result_dict),
                ),
            )
            self._conn.commit()

    @staticmethod
    def _row_to_job_dict(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "status": row["status"],
            "queue_position": row["queue_position"],
            "original_filename": row["original_filename"],
            "request": json.loads(row["request_json"]),
            "state": json.loads(row["state_json"]),
            "result": json.loads(row["result_json"]),
        }

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            return self._row_to_job_dict(row) if row is not None else None

    def list_jobs(
        self,
        *,
        status: Optional[str] = None,
        limit: int = 200,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        with self._lock:
            if status is not None:
                rows = self._conn.execute(
                    "SELECT * FROM jobs WHERE status = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                    (status, int(limit), int(offset)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ? OFFSET ?",
                    (int(limit), int(offset)),
                ).fetchall()
            return [self._row_to_job_dict(r) for r in rows]

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            self._conn.execute("DELETE FROM job_events WHERE job_id = ?", (job_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def count_jobs(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM jobs").fetchone()
            return int(row["cnt"]) if row is not None else 0

    # ── Events ───────────────────────────────────────────────────────

    def append_event(
        self,
        *,
        job_id: Optional[str],
        event_type: str,
        timestamp: float,
        data: Mapping[str, Any],
    ) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO job_events (job_id, type, timestamp, data_json) VALUES (?, ?, ?, ?)",
                (job_id, event_type, float(timestamp), json.dumps(data)),
            )
            self._conn.commit()
            return int(cur.lastrowid or 0)

    def get_events(
        self,
        *,
        job_id: Optional[str] = None,
        since_seq: int = 0,
        limit: int = 500,
    ) -> List[Dict[str, Any]]:
        with self._lock:
            if job_id is not None:
                rows = self._conn.execute(
                    """
                    SELECT seq, job_id, type, timestamp, data_json
                    FROM job_events
                    WHERE job_id = ? AND seq > ?
                    ORDER BY seq ASC
                    LIMIT ?
                    """,
                    (job_id, int(since_seq), int(limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT seq, job_id, type, timestamp, data_json
                    FROM job_events
                    WHERE seq > ?
                    ORDER BY seq ASC
                    LIMIT ?
                    """,
                    (int(since_seq), int(limit)),
                ).fetchall()
            return [
                {
                    "seq": int(r["seq"]),
                    "job_id": r["job_id"],
                    "type": r["type"],
                    "timestamp": float(r["timestamp"]),
                    "data": json.loads(r["data_json"]),
                }
                for r in rows
            ]

    # ── Drafts ───────────────────────────────────────────────────────

    def upsert_draft(
        self,
        draft_id: str,
        *,
        created_at: float,
        updated_at: float,
        expires_at: Optional[float],
        payload: Mapping[str, Any],
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO drafts (id, created_at, updated_at, expires_at, payload_json)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    expires_at = excluded.expires_at,
                    payload_json = excluded.payload_json
                """,
                (
                    draft_id,
                    float(created_at),
                    float(updated_at),
                    expires_at,
                    json.dumps(payload),
                ),
            )
            self._conn.commit()

    def get_draft(self, draft_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM drafts WHERE id = ?",
                (draft_id,),
            ).fetchone()
            if row is None:
                return None
            return {
                "id": row["id"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "expires_at": row["expires_at"],
                "payload": json.loads(row["payload_json"]),
            }

    def list_drafts(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM drafts ORDER BY updated_at DESC"
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                    "expires_at": r["expires_at"],
                    "payload": json.loads(r["payload_json"]),
                }
                for r in rows
            ]

    def delete_draft(self, draft_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM drafts WHERE id = ?", (draft_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def purge_expired_drafts(self, now: Optional[float] = None) -> int:
        cutoff = time.time() if now is None else float(now)
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM drafts WHERE expires_at IS NOT NULL AND expires_at <= ?",
                (cutoff,),
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass


# ─── Legacy queue_state.json (v7/v8) Migrator ────────────────────────


def _legacy_payload_to_request(payload: Mapping[str, Any], job_id: str) -> ConversionRequest:
    chapters = [dict(c) for c in payload.get("chapters", []) if isinstance(c, Mapping)]
    chunks = [dict(c) for c in payload.get("chunks", []) if isinstance(c, Mapping)]
    generate_epub3 = bool(payload.get("generate_epub3", False))

    return ConversionRequest(
        source_path=_opt_path(payload.get("stored_path")),
        original_filename=str(payload.get("original_filename", "")),
        language=_parse_language(payload.get("language", "en-US")),
        tts_provider=str(payload.get("tts_provider", "kokoro") or "kokoro"),
        voice=str(payload.get("voice", "M1") or "M1"),
        voice_profile=payload.get("voice_profile"),
        speed=float(payload.get("speed", 1.0)),
        use_gpu=bool(payload.get("use_gpu", True)),
        supertonic_total_steps=int(payload.get("supertonic_total_steps", 8)),
        output_format=_parse_output_format(payload.get("output_format", "wav")),
        silence_between_chapters=float(payload.get("silence_between_chapters", 2.0)),
        chapter_intro_delay=float(payload.get("chapter_intro_delay", 0.5)),
        replace_single_newlines=bool(payload.get("replace_single_newlines", False)),
        read_title_intro=bool(payload.get("read_title_intro", False)),
        read_closing_outro=bool(payload.get("read_closing_outro", True)),
        auto_prefix_chapter_titles=bool(payload.get("auto_prefix_chapter_titles", True)),
        normalize_chapter_opening_caps=bool(payload.get("normalize_chapter_opening_caps", True)),
        metadata_tags=dict(payload.get("metadata_tags") or {}),
        subtitle=SubtitleConfig(
            mode=_parse_subtitle_mode(payload.get("subtitle_mode", "Disabled")),
            format=_parse_subtitle_format(payload.get("subtitle_format", "srt")),
            max_words=int(payload.get("max_subtitle_words", 50)),
        ),
        save=SaveConfig(
            mode=_parse_save_mode(payload.get("save_mode", "save_next_to_input")),
            output_folder=_opt_path(payload.get("output_folder")),
            save_chapters_separately=bool(payload.get("save_chapters_separately", False)),
            merge_chapters_at_end=bool(payload.get("merge_chapters_at_end", True)),
            separate_chapters_format=_parse_output_format(
                payload.get("separate_chapters_format", "wav")
            ),
            save_as_project=bool(payload.get("save_as_project", False)),
        ),
        cover=CoverConfig(
            path=_opt_path(payload.get("cover_image_path")),
            mime=payload.get("cover_image_mime"),
        ),
        pronunciation=PronunciationConfig(
            pronunciation_overrides=[
                dict(x) for x in payload.get("pronunciation_overrides", []) if isinstance(x, Mapping)
            ],
            manual_overrides=[
                dict(x) for x in payload.get("manual_overrides", []) if isinstance(x, Mapping)
            ],
            heteronym_overrides=[
                dict(x) for x in payload.get("heteronym_overrides", []) if isinstance(x, Mapping)
            ],
            normalization_overrides=(
                dict(payload["normalization_overrides"])
                if isinstance(payload.get("normalization_overrides"), Mapping)
                else None
            ),
        ),
        epub3_export=Epub3ExportConfig(book_id=job_id) if generate_epub3 else None,
        chapter_chunk=ChapterChunkConfig(
            chapter_overrides=chapters,
            chunks=chunks,
            chunk_level=str(payload.get("chunk_level", "paragraph") or "paragraph"),
            speaker_mode=str(payload.get("speaker_mode", "single") or "single"),
            speakers=dict(payload.get("speakers") or {}),
        ),
    )


def migrate_legacy_json_state(store: SQLiteStore, json_path: Path) -> int:
    """Import jobs from legacy ``queue_state.json`` (v7/v8) into SQLite once.

    Runs only when ``json_path`` exists and ``store.count_jobs() == 0``.
    Renames ``json_path`` to ``.json.bak`` (if absent) after migration.
    """
    json_path = Path(json_path)
    if not json_path.exists() or store.count_jobs() > 0:
        return 0

    try:
        payload = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        return 0

    version = int(payload.get("version", 0) or 0)
    if version not in {7, 8}:
        return 0

    jobs_payload = payload.get("jobs", [])
    if not isinstance(jobs_payload, list):
        return 0

    migrated = 0
    now = time.time()
    for entry in jobs_payload:
        if not isinstance(entry, Mapping):
            continue
        job_id = str(entry.get("id") or "").strip()
        if not job_id:
            continue

        req = _legacy_payload_to_request(entry, job_id)
        raw_status = str(entry.get("status", "pending")).lower()
        error = entry.get("error")
        finished_at = entry.get("finished_at")
        if raw_status == "running":
            raw_status = "failed"
            error = error or "Interrupted by previous restart"
            finished_at = finished_at or now

        created_at = float(entry.get("created_at") or now)
        state_dict = {
            "status": raw_status,
            "progress": float(entry.get("progress", 0.0)),
            "processed_chars": int(entry.get("processed_chars", entry.get("processed_characters", 0))),
            "total_chars": int(entry.get("total_chars", entry.get("total_characters", 0))),
            "etr_str": str(entry.get("etr_str", "")),
            "current_chapter": str(entry.get("current_chapter", "")),
            "started_at": entry.get("started_at"),
            "finished_at": finished_at,
            "error": error,
            "cancel_requested": bool(entry.get("cancel_requested", False)),
            "pause_requested": bool(entry.get("pause_requested", False)),
        }

        res_raw = entry.get("result") or {}
        result_dict = {
            "audio_path": res_raw.get("audio_path"),
            "subtitle_paths": list(res_raw.get("subtitle_paths", [])),
            "chapter_paths": list(res_raw.get("chapter_paths", [])),
            "epub_path": res_raw.get("epub_path"),
            "artifacts": dict(res_raw.get("artifacts") or {}),
        }

        store.upsert_job(
            job_id,
            created_at=created_at,
            updated_at=now,
            status=raw_status,
            queue_position=entry.get("queue_position"),
            original_filename=req.original_filename,
            request_dict=request_to_dict(req),
            state_dict=state_dict,
            result_dict=result_dict,
        )

        for log_item in entry.get("logs", []) or []:
            if not isinstance(log_item, Mapping):
                continue
            store.append_event(
                job_id=job_id,
                event_type="job.log",
                timestamp=float(log_item.get("timestamp") or created_at),
                data={
                    "message": str(log_item.get("message", "")),
                    "level": str(log_item.get("level", "info")),
                },
            )

        migrated += 1

    bak_path = json_path.with_suffix(".json.bak")
    if not bak_path.exists():
        try:
            os.replace(json_path, bak_path)
        except OSError:
            pass

    return migrated


__all__ = [
    "SCHEMA_VERSION",
    "SQLiteStore",
    "migrate_legacy_json_state",
    "request_from_dict",
    "request_to_dict",
]
