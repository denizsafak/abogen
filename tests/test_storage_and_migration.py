"""Tests for SQLiteStore, ConversionRequest serialization, and v8 JSON migration."""

from __future__ import annotations

import json
from pathlib import Path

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
from abogen.application.storage import (
    SQLiteStore,
    migrate_legacy_json_state,
    request_from_dict,
    request_to_dict,
)
from abogen.domain.enums import (
    Language,
    OutputFormat,
    SaveMode,
    SubtitleFormat,
    SubtitleMode,
)


def test_conversion_request_roundtrip(tmp_path: Path) -> None:
    req = ConversionRequest(
        source_path=tmp_path / "book.epub",
        original_filename="book.epub",
        language=Language.FR,
        tts_provider="kokoro",
        voice="ff_siwis",
        voice_profile="Narrator",
        speed=1.15,
        use_gpu=False,
        supertonic_total_steps=8,
        output_format=OutputFormat.M4B,
        silence_between_chapters=1.25,
        chapter_intro_delay=0.75,
        replace_single_newlines=True,
        read_title_intro=True,
        read_closing_outro=False,
        auto_prefix_chapter_titles=False,
        normalize_chapter_opening_caps=True,
        metadata_tags={"title": "My Book", "artist": "Author"},
        subtitle=SubtitleConfig(mode=SubtitleMode.SENTENCE_COMMA, format=SubtitleFormat.ASS, max_words=35),
        save=SaveConfig(
            mode=SaveMode.CUSTOM_FOLDER,
            output_folder=tmp_path / "out",
            save_chapters_separately=True,
            merge_chapters_at_end=True,
            separate_chapters_format=OutputFormat.OPUS,
            save_as_project=True,
        ),
        cover=CoverConfig(path=tmp_path / "cover.jpg", mime="image/jpeg"),
        pronunciation=PronunciationConfig(
            pronunciation_overrides=[{"term": "foo", "phoneme": "bar"}],
            manual_overrides=[{"word": "a", "replacement": "b"}],
            heteronym_overrides=[{"word": "lead", "choice": "led"}],
            normalization_overrides={"normalization_numbers": False},
        ),
        epub3_export=Epub3ExportConfig(book_id="bk-1"),
        word_substitution=WordSubstitutionConfig(
            substitutions_list="x=y",
            case_sensitive=True,
            replace_caps=True,
            replace_numerals=True,
            fix_punctuation=True,
        ),
        subtitle_input=SubtitleInputConfig(
            is_timestamp_text=True,
            use_silent_gaps=True,
            subtitle_speed_method="ffmpeg",
        ),
        chapter_chunk=ChapterChunkConfig(
            chapter_overrides=[{"index": 0, "enabled": True}],
            chunks=[{"id": "c1", "text": "hi"}],
            chunk_level="sentence",
            speaker_mode="multi",
            speakers={"Alice": "af_heart"},
        ),
    )

    payload = request_to_dict(req)
    restored = request_from_dict(payload)
    assert restored == req


def test_sqlite_store_crud_and_events(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "abogen.db")
    try:
        req = ConversionRequest(direct_text="hello", original_filename="hello.txt")
        store.upsert_job(
            "job-1",
            created_at=100.0,
            updated_at=100.0,
            status="pending",
            queue_position=1,
            original_filename="hello.txt",
            request_dict=request_to_dict(req),
            state_dict={"status": "pending", "progress": 0.0},
            result_dict={},
        )
        assert store.count_jobs() == 1
        assert store.get_job("job-1")["original_filename"] == "hello.txt"
        assert len(store.list_jobs(status="pending")) == 1
        assert len(store.list_jobs(status="completed")) == 0

        seq1 = store.append_event(job_id="job-1", event_type="job.log", timestamp=101.0, data={"message": "a"})
        seq2 = store.append_event(job_id="job-1", event_type="job.log", timestamp=102.0, data={"message": "b"})
        events = store.get_events(job_id="job-1", since_seq=seq1)
        assert [e["seq"] for e in events] == [seq2]

        store.upsert_draft("d1", created_at=10.0, updated_at=10.0, expires_at=20.0, payload={"x": 1})
        store.upsert_draft("d2", created_at=10.0, updated_at=10.0, expires_at=9999999999.0, payload={"x": 2})
        assert len(store.list_drafts()) == 2
        assert store.purge_expired_drafts(now=25.0) == 1
        assert store.get_draft("d1") is None
        assert store.get_draft("d2")["payload"] == {"x": 2}

        assert store.delete_job("job-1") is True
        assert store.count_jobs() == 0
        assert store.get_events(job_id="job-1") == []
    finally:
        store.close()


def test_migrate_legacy_json_state_v8_and_idempotent(tmp_path: Path) -> None:
    json_path = tmp_path / "queue_state.json"
    legacy_payload = {
        "version": 8,
        "queue": ["j_pending"],
        "jobs": [
            {
                "id": "j_running",
                "original_filename": "running_book.epub",
                "stored_path": str(tmp_path / "running_book.epub"),
                "language": "en-US",
                "voice": "af_heart",
                "speed": 1.0,
                "use_gpu": True,
                "subtitle_mode": "Sentence",
                "output_format": "mp3",
                "save_mode": "save_next_to_input",
                "output_folder": None,
                "replace_single_newlines": False,
                "subtitle_format": "srt",
                "created_at": 1000.0,
                "status": "running",
                "progress": 0.4,
                "logs": [{"timestamp": 1001.0, "message": "Started", "level": "info"}],
                "result": {"audio_path": None, "subtitle_paths": [], "artifacts": {}},
                "chapters": [{"index": 0, "title": "Ch 1", "enabled": True}],
                "generate_epub3": True,
            },
            {
                "id": "j_pending",
                "original_filename": "next.txt",
                "stored_path": str(tmp_path / "next.txt"),
                "language": "es",
                "voice": "ef_dora",
                "speed": 1.1,
                "use_gpu": False,
                "subtitle_mode": "Disabled",
                "output_format": "wav",
                "save_mode": "custom_folder",
                "output_folder": str(tmp_path),
                "replace_single_newlines": True,
                "subtitle_format": "srt",
                "created_at": 1005.0,
                "status": "pending",
                "queue_position": 1,
                "logs": [],
                "result": {},
            },
        ],
    }
    json_path.write_text(json.dumps(legacy_payload), encoding="utf-8")

    store = SQLiteStore(tmp_path / "abogen.db")
    try:
        migrated = migrate_legacy_json_state(store, json_path)
        assert migrated == 2
        assert not json_path.exists()
        assert json_path.with_suffix(".json.bak").exists()

        running_job = store.get_job("j_running")
        assert running_job is not None
        assert running_job["status"] == "failed"
        assert "Interrupted" in running_job["state"]["error"]
        assert running_job["request"]["epub3_export"]["book_id"] == "j_running"
        events = store.get_events(job_id="j_running")
        assert len(events) == 1 and events[0]["data"]["message"] == "Started"

        pending_job = store.get_job("j_pending")
        assert pending_job is not None
        assert pending_job["status"] == "pending"
        assert pending_job["request"]["language"] == "es"

        # Calling again is a no-op
        assert migrate_legacy_json_state(store, json_path.with_suffix(".json.bak")) == 0
    finally:
        store.close()
