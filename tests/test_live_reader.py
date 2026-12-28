"""Tests for domain subtitle parser, LiveStreamRecorder, and live reader HTTP endpoints."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.application.conversion_ports import ConversionEvents
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.job_manager import JobManager, JobStatus
from abogen.application.live_stream import (
    FIRST_CHUNK_SECONDS,
    LiveStreamRecorder,
    SUBSEQUENT_CHUNK_SECONDS,
    load_live_manifest_from_disk,
)
from abogen.application.settings_service import SettingsService
from abogen.application.storage import SQLiteStore
from abogen.domain.audio_buffer import SAMPLE_RATE
from abogen.domain.enums import Language
from abogen.domain.subtitle_parser import parse_subtitle_content, parse_subtitle_file


class TestSubtitleParser:
    def test_parse_srt_strips_html_and_handles_multiline(self) -> None:
        srt = (
            "1\n"
            "00:00:01,250 --> 00:00:04,500\n"
            "<i>First</i> line\n"
            "second line.\n\n"
            "2\n"
            "00:00:05,000 --> 00:00:07,000\n"
            "Second cue!\n"
        )
        cues = parse_subtitle_content(srt, ".srt")
        assert len(cues) == 2
        assert cues[0] == {
            "id": 0,
            "start": 1.25,
            "end": 4.5,
            "text": "First line second line.",
            "words": None,
        }
        assert cues[1]["start"] == 5.0
        assert cues[1]["text"] == "Second cue!"

    def test_parse_vtt_skips_notes_and_handles_mm_ss(self) -> None:
        vtt = (
            "WEBVTT\n\n"
            "NOTE Ignored comment\n\n"
            "00:02.100 --> 00:05.400 align:start\n"
            "Opening sentence.\n\n"
            "01:00:10.000 --> 01:00:12.500\n"
            "Later cue.\n"
        )
        cues = parse_subtitle_content(vtt, ".vtt")
        assert len(cues) == 2
        assert cues[0]["start"] == 2.1
        assert cues[0]["end"] == 5.4
        assert cues[0]["text"] == "Opening sentence."
        assert cues[1]["start"] == 3610.0

    def test_parse_ass_extracts_karaoke_words(self, tmp_path: Path) -> None:
        ass = (
            "[Script Info]\n"
            "Title: Demo\n\n"
            "[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,{\\kf50}Hello {\\kf40}world!\n"
        )
        ass_path = tmp_path / "book.ass"
        ass_path.write_text(ass, encoding="utf-8")
        cues = parse_subtitle_file(ass_path)
        assert len(cues) == 1
        cue = cues[0]
        assert cue["text"] == "Hello world!"
        assert cue["start"] == 1.0
        assert cue["end"] == 2.0
        assert cue["words"] is not None
        assert [w["text"] for w in cue["words"]] == ["Hello", "world!"]
        assert cue["words"][0] == {"text": "Hello", "start": 1.0, "end": 1.5}
        assert cue["words"][1] == {"text": "world!", "start": 1.5, "end": 1.9}


class TestLiveStreamRecorder:
    def test_buffers_and_flushes_atomic_wav_chunks(self, tmp_path: Path) -> None:
        flushed: List[Dict[str, Any]] = []
        rec = LiveStreamRecorder("job-1", tmp_path / "live", on_chunk_flushed=flushed.append)

        rec.start_chapter(0, "Chapter One", 0.0, total_chapters=2)
        # First segment < FIRST_CHUNK_SECONDS (1.5s) -> stays buffered
        seg1 = np.full(int(SAMPLE_RATE * 0.8), 0.1, dtype=np.float32)
        rec.add_segment(0, "Opening line.", seg1, None, 0.0, 0.8)
        assert len(rec.get_manifest()["chunks"]) == 0

        # Second segment crosses 1.5s threshold -> flushes chunk 0
        seg2 = np.full(int(SAMPLE_RATE * 0.9), 0.2, dtype=np.float32)
        rec.add_segment(0, "Second line.", seg2, None, 0.8, 0.9)
        assert len(flushed) == 1
        assert flushed[0]["chunk_index"] == 0
        assert len(flushed[0]["cues"]) == 2

        chunk0_path = rec.get_chunk_path(0)
        assert chunk0_path is not None and chunk0_path.is_file()
        data0, sr0 = sf.read(chunk0_path, dtype="float32")
        assert sr0 == SAMPLE_RATE
        assert abs((data0.shape[0] / float(SAMPLE_RATE)) - 1.7) < 0.02

        # Subsequent chunk stays buffered until >= SUBSEQUENT_CHUNK_SECONDS (5.0s)
        seg3 = np.full(int(SAMPLE_RATE * 2.0), 0.15, dtype=np.float32)
        rec.add_segment(0, "Third line.", seg3, None, 1.7, 2.0)
        assert len(rec.get_manifest()["chunks"]) == 1

        # Crosses 5.0s -> flushes chunk 1
        seg4 = np.full(int(SAMPLE_RATE * 3.2), 0.15, dtype=np.float32)
        rec.add_segment(0, "Fourth line.", seg4, None, 3.7, 3.2)
        assert len(rec.get_manifest()["chunks"]) == 2
        assert FIRST_CHUNK_SECONDS < SUBSEQUENT_CHUNK_SECONDS

        # Final tail segment flushed on finish/chapter transition
        seg5 = np.full(int(SAMPLE_RATE * 0.6), 0.05, dtype=np.float32)
        rec.add_segment(1, "Chapter two begins.", seg5, None, 6.9, 0.6)
        rec.flush(mark_complete=True)

        disk_manifest = load_live_manifest_from_disk(tmp_path / "live")
        assert len(disk_manifest["chunks"]) == 3
        assert len(disk_manifest["cues"]) == 5
        assert disk_manifest["chunks"][2]["filename"] == "chunk_000002.wav"


class TestReaderHttpEndpoints:
    def test_reader_manifest_and_chunks_for_live_job(self, tmp_path: Path) -> None:
        live_root = tmp_path / "live"
        outputs = tmp_path / "outputs"
        uploads = tmp_path / "uploads"
        outputs.mkdir(parents=True)
        uploads.mkdir(parents=True)

        def _fake_runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
            del req
            events.on_live_chapter(0, "Prologue", 0.0, total_chapters=1)
            samples = np.full(int(SAMPLE_RATE * 1.8), 0.1, dtype=np.float32)
            events.on_live_segment(0, "Hello live reader world.", samples, None, 0.0, 1.8)
            events.on_live_flush(mark_complete=True)
            out_wav = outputs / "book.wav"
            sf.write(out_wav, samples, SAMPLE_RATE, format="WAV")
            return ConversionResult(
                audio_path=out_wav,
                subtitle_paths=[],
            )

        rt = create_default_runtime(
            db_path=tmp_path / "abogen.db",
            uploads_dir=uploads,
            outputs_dir=outputs,
            fs_roots=[uploads, outputs],
            local_machine=True,
            host_mode="desktop",
            auto_start_worker=False,
            register_shutdown=False,
        )
        rt.settings_service = SettingsService(load_fn=lambda: {}, save_fn=lambda _: None)
        store = SQLiteStore(tmp_path / "jobs.db")
        rt.job_manager = JobManager(
            store,
            rt.event_bus,
            runner=_fake_runner,
            live_dir=live_root,
            poll_interval=0.02,
            register_shutdown=False,
        )

        src_txt = uploads / "book.txt"
        src_txt.write_text("Hello live reader world.", encoding="utf-8")

        app = create_api_app(rt, static_dir=tmp_path / "no_static")
        try:
            with TestClient(app) as client:
                job = rt.job_manager.enqueue(
                    ConversionRequest(
                        source_path=src_txt,
                        original_filename="book.txt",
                        language=Language.EN_US,
                        voice="af_heart",
                    )
                )
                deadline = time.time() + 5.0
                while time.time() < deadline:
                    if rt.job_manager.get_job(job.id).state.status in {JobStatus.COMPLETED, JobStatus.FAILED}:
                        break
                    time.sleep(0.02)

                assert rt.job_manager.get_job(job.id).state.status == JobStatus.COMPLETED
                r_man = client.get(f"/api/jobs/{job.id}/reader/manifest")
                assert r_man.status_code == 200
                man = r_man.json()
                assert len(man["live_chunks"]) == 1
                chunk = man["live_chunks"][0]
                assert chunk["url"] == f"/api/jobs/{job.id}/reader/chunks/0"
                assert man["cues"][0]["text"] == "Hello live reader world."

                r_chunk = client.get(chunk["url"])
                assert r_chunk.status_code == 200
                assert r_chunk.headers["content-type"].startswith("audio/wav")

                r_missing = client.get(f"/api/jobs/{job.id}/reader/chunks/99")
                assert r_missing.status_code == 404
        finally:
            rt.job_manager.shutdown()
            store.close()

    def test_reader_manifest_parses_completed_srt_fallback(self, tmp_path: Path) -> None:
        outputs = tmp_path / "outputs"
        uploads = tmp_path / "uploads"
        outputs.mkdir(parents=True)
        uploads.mkdir(parents=True)

        def _fake_runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
            del req, events
            out_wav = outputs / "story.wav"
            out_srt = outputs / "story.srt"
            sf.write(out_wav, np.zeros(int(SAMPLE_RATE * 2.0), dtype=np.float32), SAMPLE_RATE, format="WAV")
            out_srt.write_text(
                "1\n00:00:00,000 --> 00:00:01,500\nOnce upon a time.\n",
                encoding="utf-8",
            )
            return ConversionResult(
                audio_path=out_wav,
                subtitle_paths=[out_srt],
            )

        rt = create_default_runtime(
            db_path=tmp_path / "abogen.db",
            uploads_dir=uploads,
            outputs_dir=outputs,
            fs_roots=[uploads, outputs],
            local_machine=True,
            host_mode="desktop",
            auto_start_worker=False,
            register_shutdown=False,
        )
        rt.settings_service = SettingsService(load_fn=lambda: {}, save_fn=lambda _: None)
        store = SQLiteStore(tmp_path / "jobs.db")
        rt.job_manager = JobManager(
            store,
            rt.event_bus,
            runner=_fake_runner,
            live_dir=tmp_path / "live",
            poll_interval=0.02,
            register_shutdown=False,
        )

        src_txt = uploads / "story.txt"
        src_txt.write_text("Once upon a time.", encoding="utf-8")

        app = create_api_app(rt, static_dir=tmp_path / "no_static")
        try:
            with TestClient(app) as client:
                job = rt.job_manager.enqueue(
                    ConversionRequest(
                        source_path=src_txt,
                        original_filename="story.txt",
                        language=Language.EN_US,
                        voice="af_heart",
                    )
                )
                deadline = time.time() + 5.0
                while time.time() < deadline:
                    if rt.job_manager.get_job(job.id).state.status in {JobStatus.COMPLETED, JobStatus.FAILED}:
                        break
                    time.sleep(0.02)

                assert rt.job_manager.get_job(job.id).state.status == JobStatus.COMPLETED
                r_man = client.get(f"/api/jobs/{job.id}/reader/manifest")
                assert r_man.status_code == 200
                man = r_man.json()
                assert man["is_live"] is False
                assert man["audio_url"] == f"/api/jobs/{job.id}/artifacts/audio"
                assert len(man["cues"]) == 1
                assert man["cues"][0]["text"] == "Once upon a time."
                assert man["cues"][0]["chapter_index"] == 0
        finally:
            rt.job_manager.shutdown()
            store.close()


def test_source_book_progress_persists_and_auto_resumes_listen_only(
    tmp_path: Path, monkeypatch
) -> None:
    from abogen.application.book_folders import scan_book_folders_detailed
    from abogen.application.book_sidecar import sidecar_path_for_audio

    settings_dir = tmp_path / "settings"
    settings_dir.mkdir()
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings_dir))
    library_dir = tmp_path / "library"
    library_dir.mkdir()
    src_book = library_dir / "essay.txt"
    src_book.write_text(
        "First sentence of the essay. Second sentence follows. Third sentence closes it.",
        encoding="utf-8",
    )

    runtime = create_default_runtime(
        db_path=settings_dir / "abogen.db",
        uploads_dir=tmp_path / "uploads",
        outputs_dir=tmp_path / "outputs",
        fs_roots=[tmp_path],
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service.update({"book_folders": [str(library_dir)]})
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            book_id = f"src:{src_book.resolve()}"
            save_res = client.post(
                "/api/progress",
                json={
                    "book_id": book_id,
                    "audio_path": str(src_book),
                    "title": "Essay",
                    "position_seconds": 2,
                    "duration_seconds": 3,
                    "chapter_index": 0,
                    "chapter_title": "Chapter 1",
                    "cue_index": 1,
                    "percent": 66.67,
                    "completed": False,
                },
            )
            assert save_res.status_code == 200
            assert sidecar_path_for_audio(src_book).is_file()

            scan = scan_book_folders_detailed([str(library_dir)])
            assert len(scan.books) == 1
            assert scan.books[0].progress is not None
            assert scan.books[0].progress["cue_index"] == 1
            assert scan.books[0].progress["percent"] == 66.67

            prog_list = client.get("/api/progress")
            assert prog_list.status_code == 200
            assert book_id in prog_list.json()["items"]

            resumed = client.post(
                "/api/listen-only/sessions",
                json={"source_path": str(src_book), "auto_start": False},
            )
            assert resumed.status_code == 201
            manifest = resumed.json()
            assert manifest["cursor_index"] == 1
            assert manifest["book_id"] == book_id
            assert manifest["source_path"] == str(src_book.resolve())
            client.delete(f"/api/listen-only/sessions/{manifest['session_id']}")

            # Direct text sessions remain purely in memory with zero sidecar writes.
            direct = client.post(
                "/api/listen-only/sessions",
                json={"title": "Temp", "text": "One sentence.", "auto_start": False},
            )
            assert direct.status_code == 201
            assert "source_path" not in direct.json()
            assert "book_id" not in direct.json()
            client.delete(f"/api/listen-only/sessions/{direct.json()['session_id']}")
    finally:
        runtime.close()
