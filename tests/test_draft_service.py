"""Tests for analyze_source and DraftService."""

from __future__ import annotations

import time
from pathlib import Path

from abogen.application.conversion_ports import ConversionEvents
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.draft_service import DraftService, analyze_source
from abogen.application.events import EventBus
from abogen.application.job_manager import JobManager
from abogen.application.storage import SQLiteStore
from abogen.domain.enums import Language, OutputFormat


def test_analyze_source_for_txt_md_srt_and_timestamp_txt(tmp_path: Path) -> None:
    txt = tmp_path / "story.txt"
    txt.write_text("<<CHAPTER_MARKER:Intro>>\nHello world.\n", encoding="utf-8")
    res_txt = analyze_source(txt)
    assert res_txt.source_type == "txt"
    assert res_txt.is_subtitle is False
    assert res_txt.is_timestamp_text is False
    assert len(res_txt.chapters) >= 1
    assert res_txt.total_characters > 0

    md = tmp_path / "book.md"
    md.write_text("# Chapter One\n\nOnce upon a time in a land far away, there lived a programmer.", encoding="utf-8")
    res_md = analyze_source(md)
    assert res_md.source_type == "md"
    assert len(res_md.chapters) >= 1

    srt = tmp_path / "subs.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,500\nLine one.\n", encoding="utf-8")
    res_srt = analyze_source(srt)
    assert res_srt.source_type == "srt"
    assert res_srt.is_subtitle is True
    assert res_srt.subtitle_count == 1

    ts_txt = tmp_path / "timestamps.txt"
    ts_txt.write_text("00:00:00\nFirst clip.\n\n00:00:05\nSecond clip.\n", encoding="utf-8")
    res_ts = analyze_source(ts_txt)
    assert res_ts.source_type == "timestamp_text"
    assert res_ts.is_timestamp_text is True
    assert res_ts.subtitle_count == 2


def test_draft_service_lifecycle_and_commit_to_job_manager(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "abogen.db")
    bus = EventBus(max_progress_hz=0)
    captured: list[ConversionRequest] = []

    def fake_runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
        captured.append(req)
        return ConversionResult()

    mgr = JobManager(store, bus, runner=fake_runner, auto_start=False, register_shutdown=False)
    drafts = DraftService(store, cover_dir=tmp_path / "covers", default_ttl_seconds=60.0)
    try:
        srt = tmp_path / "clip.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello.\n", encoding="utf-8")
        draft = drafts.create_from_path(srt, options={"voice": "af_heart", "use_silent_gaps": True})
        assert draft.is_subtitle is True
        assert drafts.get(draft.id) is not None

        updated = drafts.update(draft.id, {"options": {"output_format": "mp3", "language": "en-GB"}})
        assert updated is not None
        assert updated.options["output_format"] == "mp3"

        job = drafts.commit(draft.id, mgr, request_overrides={"speed": 1.25})
        assert drafts.get(draft.id) is None
        assert job.request.output_format == OutputFormat.MP3
        assert job.request.language == Language.EN_GB
        assert job.request.speed == 1.25
        assert job.request.subtitle_input is not None
        assert job.request.subtitle_input.use_silent_gaps is True

        # Direct text draft + expiry purge
        text_draft = drafts.create_from_text("Paragraph one.\n\nParagraph two.", title="Notes")
        assert text_draft.direct_text is not None
        assert len(drafts.list_drafts()) == 1
        assert drafts.purge_expired(now=time.time() + 120.0) == 1
        assert drafts.list_drafts() == []
    finally:
        mgr.shutdown()
        store.close()
