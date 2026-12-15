"""Performance and caching regressions for library, jobs, reader, providers, and progress."""

from __future__ import annotations

import json
import os
import stat
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.routers import jobs as jobs_router
from abogen.adapters.http.routers import progress as progress_router
from abogen.adapters.http.routers import providers as providers_router
from abogen.adapters.http.runtime import create_default_runtime
from abogen.application import activity as activity_module
from abogen.application import book_folders
from abogen.application import book_sidecar
from abogen.application.activity import ActivityRegistry, STATE_COMPLETED, STATE_RUNNING
from abogen.application.book_folders import (
    invalidate_library_scan_cache,
    parse_subtitle_file_cached,
    scan_book_folders_detailed,
    summarize_book_folders,
)
from abogen.application.book_sidecar import (
    sidecar_path_for_audio,
    stable_book_id_for_path,
    update_book_sidecar_finished,
    write_book_sidecar,
)
from abogen.application.conversion_ports import ConversionEvents
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.events import EventBus, LibraryChangedEvent, ProgressEvent, StatusEvent
from abogen.application.job_manager import (
    JobManager,
    JobResultRecord,
    JobState,
    JobStatus,
    ManagedJob,
)
from abogen.application.live_stream import LiveStreamRecorder
from abogen.application.settings_service import SettingsService
from abogen.application.storage import SQLiteStore
from abogen.domain.audio_buffer import SAMPLE_RATE


def _make_epub(path: Path, title: str, author: str = "Author") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    opf = (
        '<?xml version="1.0"?>'
        '<package xmlns="http://www.idpf.org/2007/opf">'
        "<metadata>"
        f"<title>{title}</title>"
        f"<creator>{author}</creator>"
        "</metadata>"
        "</package>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("content.opf", opf)


def _make_runtime(tmp_path: Path, *, local_machine: bool = True, use_jobs: bool = False):
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    backing: Dict[str, Any] = {}

    def fake_runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
        del req, events
        out_audio = outputs / "out.wav"
        sf.write(out_audio, np.zeros(int(SAMPLE_RATE * 0.2), dtype=np.float32), SAMPLE_RATE)
        return ConversionResult(audio_path=out_audio)

    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=local_machine,
        host_mode="desktop" if local_machine else "web",
        runner=fake_runner,
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    if use_jobs:
        runtime.job_manager = JobManager(
            runtime.store,
            runtime.event_bus,
            runner=fake_runner,
            poll_interval=0.02,
            register_shutdown=False,
            persist_jobs=False,
        )
    return runtime


def test_library_scan_caches_walk_metadata_and_invalidates(tmp_path: Path, monkeypatch) -> None:
    invalidate_library_scan_cache()
    books_dir = tmp_path / "books"
    books_dir.mkdir()
    epub = books_dir / "Paper.epub"
    _make_epub(epub, "Original Title", "Ada")
    audio = books_dir / "Voice.mp3"
    audio.write_bytes(b"ID3" + b"\x00" * 32)
    (books_dir / "Voice.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8"
    )
    (books_dir / "Voice.cover.jpg").write_bytes(b"\xff\xd8\xff" + b"\x00" * 8)

    walk_calls = {"count": 0}
    real_walk = book_folders._iter_folder_files_with_stats

    def counting_walk(*args, **kwargs):
        walk_calls["count"] += 1
        return real_walk(*args, **kwargs)

    epub_reads = {"count": 0}
    real_epub = book_folders._read_epub_quick_meta

    def counting_epub(path):
        epub_reads["count"] += 1
        return real_epub(path)

    audio_reads = {"count": 0}
    real_audio = book_folders._read_audio_quick_meta

    def counting_audio(path):
        audio_reads["count"] += 1
        return real_audio(path)

    monkeypatch.setattr(book_folders, "_iter_folder_files_with_stats", counting_walk)
    monkeypatch.setattr(book_folders, "_read_epub_quick_meta", counting_epub)
    monkeypatch.setattr(book_folders, "_read_audio_quick_meta", counting_audio)

    first = scan_book_folders_detailed([str(books_dir)])
    summary = summarize_book_folders([str(books_dir)])
    second = scan_book_folders_detailed([str(books_dir)])

    assert walk_calls["count"] == 1
    assert epub_reads["count"] == 1
    assert audio_reads["count"] == 1
    assert summary[0].book_count == 2
    assert summary[0].audiobook_count == 1
    assert first.books[0].title in {"Original Title", "Voice"}
    assert len(second.books) == 3
    by_name = {item.name: item for item in second.books}
    assert by_name["Paper.epub"].title == "Original Title"
    assert by_name["Voice.mp3"].subtitle_path == str(books_dir / "Voice.srt")
    assert by_name["Voice.mp3"].cover_path == str(books_dir / "Voice.cover.jpg")

    # File content changes invalidate the cached walk and quick metadata.
    _make_epub(epub, "Renamed Title", "Grace")
    third = scan_book_folders_detailed([str(books_dir)])
    assert walk_calls["count"] == 2
    assert epub_reads["count"] == 2
    assert {item.name: item for item in third.books}["Paper.epub"].title == "Renamed Title"

    # Sidecar updates surface on the next scan.
    write_book_sidecar(audio, title="Voice Book", author="Writer")
    fourth = scan_book_folders_detailed([str(books_dir)])
    voice_item = {item.name: item for item in fourth.books}["Voice.mp3"]
    assert voice_item.title == "Voice Book"
    update_book_sidecar_finished(audio, True)
    fifth = scan_book_folders_detailed([str(books_dir)])
    assert {item.name: item for item in fifth.books}["Voice.mp3"].finished is True

    # Explicit refresh bypasses caches even with unchanged files.
    calls_before_refresh = walk_calls["count"]
    scan_book_folders_detailed([str(books_dir)], refresh=True)
    assert walk_calls["count"] == calls_before_refresh + 1


def test_library_changed_event_invalidates_via_api(tmp_path: Path, monkeypatch) -> None:
    invalidate_library_scan_cache()
    books_dir = tmp_path / "library"
    books_dir.mkdir()
    epub = books_dir / "Book.epub"
    _make_epub(epub, "First")
    runtime = _make_runtime(tmp_path)
    runtime.settings_service.update({"book_folders": [str(books_dir)]})
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            first = client.get("/api/library/books")
            assert first.status_code == 200
            assert first.json()["books"][0]["title"] == "First"

            monkeypatch.setattr(
                book_folders,
                "_read_epub_quick_meta",
                lambda path: ("Second", "", False),
            )
            runtime.event_bus.publish(LibraryChangedEvent(reason="test"))
            second = client.get("/api/library/books")
            assert second.status_code == 200
            assert second.json()["books"][0]["title"] == "Second"

            monkeypatch.setattr(
                book_folders,
                "_read_epub_quick_meta",
                lambda path: ("Third", "", False),
            )
            refreshed = client.get("/api/library/books", params={"refresh": "true"})
            assert refreshed.status_code == 200
            assert refreshed.json()["books"][0]["title"] == "Third"
    finally:
        runtime.close()
        invalidate_library_scan_cache()


def test_activity_progress_persistence_is_throttled_and_compact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1000.0]
    path = tmp_path / "activity.json"
    registry = ActivityRegistry(path=path, clock=lambda: now[0])
    replace_calls = {"count": 0}
    real_replace = activity_module.os.replace

    def spy_replace(src, dst):
        replace_calls["count"] += 1
        return real_replace(src, dst)

    monkeypatch.setattr(activity_module.os, "replace", spy_replace)
    record = registry.start(kind="system", title="Task", metadata={"job_id": "j1"})
    assert replace_calls["count"] == 1
    text = path.read_text(encoding="utf-8")
    assert "\n" not in text
    assert json.loads(text)["items"][0]["id"] == record.id

    for pct in (0.1, 0.2, 0.3):
        registry.update(record.id, progress=pct, eta_seconds=10.0, message="Working")
    assert replace_calls["count"] == 1

    now[0] += 3.0
    registry.update(record.id, progress=0.4, eta_seconds=5.0, message="Working")
    assert replace_calls["count"] == 2
    assert registry.get(record.id).progress == pytest.approx(0.4)

    registry.complete(record.id)
    assert replace_calls["count"] == 3
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["items"][0]["state"] == STATE_COMPLETED

    snapshot = registry.get(record.id)
    assert snapshot is not None
    snapshot.actions.append("mutated")
    snapshot.metadata["job_id"] = "changed"
    fresh = registry.get(record.id)
    assert fresh is not None
    assert "mutated" not in fresh.actions
    assert fresh.metadata["job_id"] == "j1"

    # Job event mirroring checks existence without deep-copying the record.
    bus = EventBus(max_progress_hz=1000)
    bound = ActivityRegistry(persist=False, event_bus=bus, clock=lambda: now[0])
    unsubscribe = bound.bind_job_events(bus)
    try:
        monkeypatch.setattr(
            bound,
            "get",
            lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("deep copy get")),
        )
        bus.publish(StatusEvent(job_id="job-x", status="running"))
        bus.publish(ProgressEvent(job_id="job-x", percent=50, etr="00:01"))
        monkeypatch.undo()
        item = bound.get("job:job-x")
        assert item is not None
        assert item.state == STATE_RUNNING
        assert item.progress == pytest.approx(0.5)
    finally:
        unsubscribe()


def test_job_list_payload_is_slim_and_detail_keeps_text(tmp_path: Path) -> None:
    runtime = _make_runtime(tmp_path)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    direct_secret = "SECRET_DIRECT_BOOK_TEXT" * 10
    chapter_secret = "SECRET_CHAPTER_TEXT" * 10
    chunk_secret = "SECRET_CHUNK_TEXT" * 10
    try:
        with TestClient(app) as client:
            created = client.post(
                "/api/jobs",
                json={
                    "direct_text": direct_secret,
                    "original_filename": "secret.txt",
                    "voice": "af_heart",
                    "output_format": "wav",
                    "chapters": [
                        {
                            "title": "Chapter 1",
                            "text": chapter_secret,
                            "characters": len(chapter_secret),
                            "enabled": True,
                        }
                    ],
                    "chunks": [
                        {
                            "id": "c1",
                            "chapter_index": 0,
                            "chunk_index": 0,
                            "text": chunk_secret,
                        }
                    ],
                },
            )
            assert created.status_code == 201
            created_body = created.json()
            assert direct_secret not in created.text
            assert chapter_secret not in created.text
            assert chunk_secret not in created.text
            assert created_body["request"]["voice"] == "af_heart"
            assert created_body["request"]["output_format"] == "wav"
            assert created_body["request"]["tts_provider"] == "kokoro"
            assert created_body["book_meta"]["title"] == "secret"
            job_id = created_body["id"]

            listed = client.get("/api/jobs")
            assert listed.status_code == 200
            assert direct_secret not in listed.text
            assert chapter_secret not in listed.text
            assert chunk_secret not in listed.text
            listed_job = listed.json()["jobs"][0]
            assert listed_job["id"] == job_id
            assert listed_job["request"]["voice"] == "af_heart"
            assert listed_job["request"]["output_format"] == "wav"

            detail = client.get(f"/api/jobs/{job_id}")
            assert detail.status_code == 200
            detail_job = detail.json()
            assert detail_job["request"]["direct_text"] == direct_secret
            assert detail_job["request"]["chapter_chunk"]["chapter_overrides"][0][
                "text"
            ] == chapter_secret
            assert detail_job["request"]["chapter_chunk"]["chunks"][0][
                "text"
            ] == chunk_secret

            batch = client.post(
                "/api/jobs/batch",
                json={
                    "jobs": [
                        {
                            "direct_text": "BATCH_SECRET_TEXT",
                            "original_filename": "batch.txt",
                        }
                    ]
                },
            )
            assert batch.status_code == 201
            assert "BATCH_SECRET_TEXT" not in batch.text
    finally:
        runtime.close()


def test_job_metadata_reads_are_cached_until_file_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    meta = tmp_path / "metadata.json"
    meta.write_text(json.dumps({"chapters": [{"title": "One"}]}), encoding="utf-8")
    job = ManagedJob(
        id="meta-job",
        created_at=1.0,
        queue_position=None,
        request=ConversionRequest(original_filename="book.txt"),
        result=JobResultRecord(artifacts={"metadata": meta}),
    )
    reads = {"count": 0}
    real_read_text = Path.read_text

    def counting_read_text(self, *args, **kwargs):
        if self == meta:
            reads["count"] += 1
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting_read_text)
    first = jobs_router._load_job_metadata_json(job)
    second = jobs_router._load_job_metadata_json(job)
    assert reads["count"] == 1
    assert first == second
    assert first["chapters"][0]["title"] == "One"

    meta.write_text(json.dumps({"chapters": [{"title": "Two"}, {"title": "Three"}]}), encoding="utf-8")
    third = jobs_router._load_job_metadata_json(job)
    assert reads["count"] == 2
    assert third["chapters"][0]["title"] == "Two"


def test_reader_manifest_live_snapshot_trimming_and_subtitle_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = LiveStreamRecorder("direct", live_dir=None, sample_rate=SAMPLE_RATE)
    rec.start_chapter(0, "One", 0.0, total_chapters=1)
    samples = np.zeros(int(SAMPLE_RATE * 2.0), dtype=np.float32)
    rec.add_segment(0, "Hello.", samples, None, 0.0, 2.0)
    rec.flush(mark_complete=True)
    assert rec.get_manifest()["chunks"]
    rec.clear_audio()
    assert rec.get_manifest() == {"chapters": [], "chunks": [], "cues": []}

    live_root = tmp_path / "live"
    outputs = tmp_path / "outputs"
    uploads = tmp_path / "uploads"
    outputs.mkdir()
    uploads.mkdir()

    def runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
        del req
        events.on_live_chapter(0, "Prologue", 0.0, total_chapters=1)
        events.on_live_segment(0, "Live cue.", samples, None, 0.0, 2.0)
        events.on_live_flush(mark_complete=True)
        out_wav = outputs / "live.wav"
        sf.write(out_wav, samples, SAMPLE_RATE)
        return ConversionResult(audio_path=out_wav)

    runtime = _make_runtime(tmp_path)
    runtime.store = SQLiteStore(tmp_path / "jobs.db")
    runtime.job_manager = JobManager(
        runtime.store,
        runtime.event_bus,
        runner=runner,
        live_dir=live_root,
        poll_interval=0.02,
        register_shutdown=False,
    )
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            job = runtime.job_manager.enqueue(
                ConversionRequest(
                    direct_text="Live cue.",
                    original_filename="live.txt",
                )
            )
            deadline = time.time() + 5.0
            while time.time() < deadline:
                if runtime.job_manager.get_job(job.id).state.status == JobStatus.COMPLETED:
                    break
                time.sleep(0.02)
            assert runtime.job_manager.get_job(job.id).state.status == JobStatus.COMPLETED

            stored_rec = runtime.job_manager._live_recorders[job.id]
            assert stored_rec.get_manifest() == {"chapters": [], "chunks": [], "cues": []}
            snapshot = runtime.job_manager.get_live_manifest(job.id)
            assert snapshot["chunks"]
            assert runtime.job_manager.get_live_manifest(job.id) is snapshot

            monkeypatch.setattr(
                stored_rec,
                "get_manifest",
                lambda: (_ for _ in ()).throw(AssertionError("deep copy called")),
            )
            manifest = client.get(f"/api/jobs/{job.id}/reader/manifest")
            assert manifest.status_code == 200
            assert len(manifest.json()["live_chunks"]) == 1
            chunk = client.get(manifest.json()["live_chunks"][0]["url"])
            assert chunk.status_code == 200
    finally:
        runtime.job_manager.shutdown()
        runtime.close()

    subtitle = tmp_path / "sub.srt"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nFirst cue.\n\n"
        "2\n00:00:02,000 --> 00:00:03,000\nSecond cue.\n",
        encoding="utf-8",
    )
    from abogen.domain import subtitle_parser

    parse_calls = {"count": 0}
    real_parse = subtitle_parser.parse_subtitle_file

    def counting_parse(path):
        parse_calls["count"] += 1
        return real_parse(path)

    monkeypatch.setattr(subtitle_parser, "parse_subtitle_file", counting_parse)
    first = parse_subtitle_file_cached(subtitle)
    second = parse_subtitle_file_cached(subtitle)
    assert parse_calls["count"] == 1
    assert len(first) == 2 and len(second) == 2

    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,000\nFirst cue.\n\n"
        "2\n00:00:02,000 --> 00:00:03,000\nChanged second cue.\n",
        encoding="utf-8",
    )
    changed = parse_subtitle_file_cached(subtitle)
    assert parse_calls["count"] == 2
    assert changed[1]["text"] == "Changed second cue."

    completed_job = ManagedJob(
        id="done",
        created_at=1.0,
        queue_position=None,
        request=ConversionRequest(original_filename="book.txt"),
        state=JobState(status=JobStatus.COMPLETED),
        result=JobResultRecord(subtitle_paths=[subtitle]),
    )
    chapters = [
        {"index": 0, "start": 0.0, "end": 1.5},
        {"index": 1, "start": 2.0, "end": 4.0},
    ]
    cues = jobs_router._parse_completed_subtitle_cues(completed_job, chapters)
    assert [cue["chapter_index"] for cue in cues] == [0, 1]
    assert parse_calls["count"] == 2


def test_provider_payload_loads_cloned_and_designed_voices_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifests = []
    for plugin_id in ("qwen3_tts", "omnivoice"):
        manifests.append(
            SimpleNamespace(
                id=plugin_id,
                name=plugin_id.title(),
                version="1.0.0",
                description="Test provider",
                author="Test",
                capabilities=("voice_list", "voice_cloning", "voice_design"),
                requires=None,
                engine=SimpleNamespace(parameters=()),
                voices=(),
            )
        )

    class _StubManager:
        def list_plugins(self):
            return list(manifests)

        def get_plugin_source(self, plugin_id: str) -> str:
            return "builtin"

        def get_plugin(self, plugin_id: str):
            return {"module": SimpleNamespace(is_available=lambda: True)}

        def get_plugin_path(self, plugin_id: str) -> str:
            return f"/plugins/{plugin_id}"

        def list_load_errors(self):
            return [{"name": "bad", "dir": "/secret/plugins", "error": "failed /secret/plugins"}]

    clone_calls = {"count": 0}
    design_calls = {"count": 0}
    cloned = [
        SimpleNamespace(
            id="clone1",
            name="Clone",
            duration_seconds=4.2,
            instruct="calm",
            engine_id="",
        )
    ]
    designed = [
        SimpleNamespace(
            id="design1",
            name="Design",
            provider_id="qwen3_tts",
            attributes={"gender": "female"},
        )
    ]

    def fake_clones():
        clone_calls["count"] += 1
        return list(cloned)

    def fake_designs(provider_id=None, **_kwargs):
        design_calls["count"] += 1
        if provider_id:
            return [rec for rec in designed if rec.provider_id == provider_id]
        return list(designed)

    monkeypatch.setattr(providers_router, "get_plugin_manager", lambda: _StubManager())
    monkeypatch.setattr(providers_router, "list_cloned_voices", fake_clones)
    monkeypatch.setattr(providers_router, "list_designed_voices", fake_designs)

    runtime = SimpleNamespace(
        settings_service=SimpleNamespace(get_all=lambda: {}),
        engine_service=SimpleNamespace(catalog=lambda: {"engines": []}),
        local_machine=False,
    )
    payload = providers_router.build_providers_payload(runtime)
    assert clone_calls["count"] == 1
    assert design_calls["count"] == 1
    assert "/secret/plugins" not in json.dumps(payload)
    assert "plugin_dirs" not in payload
    by_id = {item["id"]: item for item in payload["providers"]}
    qwen_voice_ids = {voice["id"] for voice in by_id["qwen3_tts"]["voices"]}
    omni_voice_ids = {voice["id"] for voice in by_id["omnivoice"]["voices"]}
    assert {"clone:clone1", "design:design1"}.issubset(qwen_voice_ids)
    assert "clone:clone1" in omni_voice_ids
    assert "design:design1" not in omni_voice_ids


def test_progress_skips_unchanged_sidecar_writes_and_caches_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book_dir = tmp_path / "books"
    book_dir.mkdir()
    audio = book_dir / "Story.wav"
    audio.write_bytes(b"RIFF" + b"\x00" * 64)
    lookup_audio = book_dir / "Lookup.wav"
    lookup_audio.write_bytes(b"RIFF" + b"\x00" * 64)
    runtime = _make_runtime(tmp_path)
    runtime.settings_service.update({"book_folders": [str(book_dir)]})
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    write_calls = {"count": 0}
    real_write = book_sidecar._atomic_write_json

    def counting_write(target, payload):
        write_calls["count"] += 1
        return real_write(target, payload)

    monkeypatch.setattr(book_sidecar, "_atomic_write_json", counting_write)
    scan_calls = {"count": 0}
    real_scan = progress_router.scan_book_folders_detailed

    def counting_scan(*args, **kwargs):
        scan_calls["count"] += 1
        return real_scan(*args, **kwargs)

    monkeypatch.setattr(progress_router, "scan_book_folders_detailed", counting_scan)
    try:
        with TestClient(app) as client:
            payload = {
                "book_id": stable_book_id_for_path(audio),
                "audio_path": str(audio),
                "title": "Story",
                "position_seconds": 12.5,
                "duration_seconds": 100.0,
            }
            first = client.post("/api/progress", json=payload)
            assert first.status_code == 200
            assert write_calls["count"] == 1
            sidecar = sidecar_path_for_audio(audio)
            assert sidecar.is_file()
            text = sidecar.read_text(encoding="utf-8")
            assert "\n" not in text
            if os.name != "nt":
                assert stat.S_IMODE(sidecar.stat().st_mode) == 0o600
            mtime_ns = sidecar.stat().st_mtime_ns

            second = client.post("/api/progress", json=payload)
            assert second.status_code == 200
            assert write_calls["count"] == 1
            assert sidecar.stat().st_mtime_ns == mtime_ns

            lookup_payload = {
                "book_id": stable_book_id_for_path(lookup_audio),
                "title": "Lookup",
                "position_seconds": 3.0,
                "duration_seconds": 20.0,
            }
            first_lookup = client.post("/api/progress", json=lookup_payload)
            assert first_lookup.status_code == 200
            assert scan_calls["count"] == 1
            writes_after_lookup = write_calls["count"]
            second_lookup = client.post("/api/progress", json=lookup_payload)
            assert second_lookup.status_code == 200
            assert scan_calls["count"] == 1
            assert write_calls["count"] == writes_after_lookup
    finally:
        runtime.close()
