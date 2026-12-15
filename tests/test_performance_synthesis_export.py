"""Task 4 performance/efficiency regressions for synthesis and export paths."""

from __future__ import annotations

import asyncio
import shutil
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from abogen.application.ephemeral_reader import EphemeralReaderManager
from abogen.application.events import EventBus
from abogen.application.memory_audio import encode_pcm_to_wav_bytes
from abogen.domain.audio_buffer import grow_audio_buffer
from abogen.domain.enums import Language
from abogen.domain.subtitle_processor import process_subtitle_entries


def test_epub3_streams_media_stored_and_generated_text_deflated(tmp_path: Path) -> None:
    from abogen.epub3.exporter import build_epub3_package
    from abogen.domain.text_extractor import ExtractedChapter, ExtractionResult

    extraction = ExtractionResult(
        chapters=[ExtractedChapter(title="Chapter 1", text="Hello compressed text.")],
        metadata={"title": "Pack", "artist": "Author", "language": "en"},
    )
    audio_bytes = bytes(range(256)) * 120
    cover_bytes = b"\x89PNG\r\n\x1a\n" + b"cover" * 50
    audio_path = tmp_path / "book.mp3"
    audio_path.write_bytes(audio_bytes)
    cover_path = tmp_path / "cover.png"
    cover_path.write_bytes(cover_bytes)
    output_path = tmp_path / "book.epub"

    build_epub3_package(
        output_path=output_path,
        book_id="book-1",
        extraction=extraction,
        metadata_tags={"title": "Pack", "artist": "Author", "language": "en"},
        chapter_markers=[
            {"index": 1, "title": "Chapter 1", "start": 0.0, "end": 1.0}
        ],
        chunk_markers=[
            {
                "id": "chap0000_p0000",
                "chapter_index": 0,
                "chunk_index": 0,
                "start": 0.0,
                "end": 1.0,
            }
        ],
        chunks=[
            {
                "id": "chap0000_p0000",
                "chapter_index": 0,
                "chunk_index": 0,
                "text": "Hello compressed text.",
                "speaker_id": "narrator",
            }
        ],
        audio_path=audio_path,
        cover_image_path=cover_path,
        cover_image_mime="image/png",
    )

    with zipfile.ZipFile(output_path) as archive:
        infos = archive.infolist()
        assert infos[0].filename == "mimetype"
        assert infos[0].compress_type == zipfile.ZIP_STORED
        by_name = {info.filename: info for info in infos}
        audio_name = "OEBPS/audio/book.mp3"
        cover_name = "OEBPS/images/cover.png"
        assert by_name[audio_name].compress_type == zipfile.ZIP_STORED
        assert by_name[cover_name].compress_type == zipfile.ZIP_STORED
        assert archive.read(audio_name) == audio_bytes
        assert archive.read(cover_name) == cover_bytes
        for text_name in (
            "OEBPS/content.opf",
            "OEBPS/nav.xhtml",
            "OEBPS/styles/style.css",
            "OEBPS/text/chapter_0001.xhtml",
            "OEBPS/smil/chapter_0001.smil",
        ):
            assert by_name[text_name].compress_type == zipfile.ZIP_DEFLATED


def test_m4b_mutagen_finalization_combines_passes_and_skips_rewrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mutagen.mp4 as mp4_module

    from abogen.infrastructure.exporters import ExportService

    opened: list[str] = []
    saved: list[str] = []
    instances: list[object] = []

    class _FakeMP4:
        def __init__(self, path: str) -> None:
            opened.append(path)
            self.path = path
            self.tags = None
            instances.append(self)

        def add_tags(self) -> None:
            self.tags = {}

        def save(self) -> None:
            saved.append(self.path)

    monkeypatch.setattr(mp4_module, "MP4", _FakeMP4)
    logs: list[tuple[str, str]] = []
    audio = tmp_path / "book.m4b"
    audio.write_bytes(b"fake-m4b")
    service = ExportService()
    service._finalize_m4b_mutagen(
        audio,
        {"title": "Book", "custom": "Value"},
        [{"start": 0.0, "end": 1.0, "title": "Ch 1"}],
        write_freeform=True,
        log_callback=lambda message, level: logs.append((level, message)),
    )
    assert opened == [str(audio)]
    assert saved == [str(audio)]
    tags = instances[0].tags  # type: ignore[attr-defined]
    assert "----:com.apple.iTunes:custom" in tags
    assert bytes(tags["----:com.apple.iTunes:custom"][0]) == b"Value"
    assert any(
        level == "debug" and "writable MP4 chapter API" in message
        for level, message in logs
    )

    opened.clear()
    saved.clear()
    logs.clear()

    class _NeverOpen:
        def __init__(self, *args, **kwargs) -> None:
            raise AssertionError("no mutagen rewrite should be needed")

    monkeypatch.setattr(mp4_module, "MP4", _NeverOpen)
    service._finalize_m4b_mutagen(
        tmp_path / "plain.m4b",
        {"title": "Book"},
        [{"start": 0.0, "end": 1.0, "title": "Ch 1"}],
        write_freeform=False,
        log_callback=lambda message, level: logs.append((level, message)),
    )
    assert opened == []
    assert saved == []
    assert any(
        level == "debug" and "writable MP4 chapter API" in message
        for level, message in logs
    )


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_apply_tempo_many_matches_per_segment_ffmpeg_output() -> None:
    from abogen.tts_plugin.speed import apply_tempo, apply_tempo_many

    rng = np.random.default_rng(4)
    parts = [
        (rng.standard_normal(1200) * 0.1).astype("float32"),
        (rng.standard_normal(800) * 0.1).astype("float32"),
        (rng.standard_normal(2000) * 0.1).astype("float32"),
    ]
    for tempo in (1.5, 0.25):
        expected = [apply_tempo(part, tempo, 24000) for part in parts]
        actual = apply_tempo_many(parts, tempo, 24000)
        assert [len(item) for item in actual] == [len(item) for item in expected]
        assert all(
            np.array_equal(left, right)
            for left, right in zip(actual, expected)
        )

    empty = np.zeros(0, dtype="float32")
    mixed = apply_tempo_many([parts[0], empty, parts[1]], 1.5, 24000)
    assert len(mixed) == 3 and mixed[1] is empty


def test_worker_state_pcm_transfer_and_legacy_result_files(tmp_path: Path) -> None:
    from abogen.tts_plugin import worker
    from abogen.tts_plugin.types import (
        AudioFormat,
        AudioSegment,
        Duration,
        SynthesizedAudio,
    )

    pcm_one = np.array([0.1, 0.2, 0.3, 0.4], dtype="<f4").tobytes()
    pcm_two = np.array([0.5, 0.6, 0.7, 0.8], dtype="<f4").tobytes()

    class _Session:
        def __init__(self) -> None:
            self.result = SynthesizedAudio(
                data=b"RIFFRESULT",
                format=AudioFormat(mime="audio/wav", extension="wav"),
                duration=Duration(seconds=0.01),
                segments=(
                    AudioSegment(
                        graphemes="One.",
                        audio=pcm_one,
                        sample_rate=24000,
                        tokens=(),
                    ),
                    AudioSegment(
                        graphemes="Two.",
                        audio=pcm_two,
                        sample_rate=24000,
                        tokens=(),
                    ),
                ),
            )

        def synthesize(self, request):
            return self.result

    state = worker.WorkerState()
    state.session = _Session()
    state.device = "cpu"
    out_dir = tmp_path / "abogen-worker-state"
    out_dir.mkdir()
    pcm_path = out_dir / "segments.pcm"
    out_path = out_dir / "result.wav"

    response = state.synthesize(
        {
            "text": "One. Two.",
            "voice": "af_heart",
            "language": "en-US",
            "parameters": {},
            "out_path": str(out_path),
            "segment_pcm_path": str(pcm_path),
            "skip_result_with_segments": True,
        }
    )
    assert response["result_skipped"] is True
    assert response["audio_path"] == ""
    assert not out_path.exists()
    assert pcm_path.read_bytes() == pcm_one + pcm_two
    assert not list(out_dir.glob("*.segment*.wav"))
    assert [item["pcm_offset"] for item in response["segments"]] == [
        0,
        len(pcm_one),
    ]
    assert [item["pcm_length"] for item in response["segments"]] == [
        len(pcm_one),
        len(pcm_two),
    ]

    legacy_out = out_dir / "legacy.wav"
    legacy = state.synthesize(
        {
            "text": "One. Two.",
            "voice": "af_heart",
            "language": "en-US",
            "parameters": {},
            "out_path": str(legacy_out),
        }
    )
    assert legacy_out.read_bytes() == b"RIFFRESULT"
    assert legacy["result_skipped"] is False
    assert legacy["audio_path"] == str(legacy_out)
    assert len(list(out_dir.glob("legacy.segment*.wav"))) == 2


def test_worker_client_session_reads_pcm_and_caches_variant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.tts_plugin.types import (
        AudioFormat,
        ParameterValues,
        SynthesisRequest,
        VoiceSelection,
    )
    from abogen.tts_plugin.worker_client import WorkerEngineSession

    selection_calls: list[tuple] = []

    def fake_resolve(engine_id, voice, model="", **kwargs):
        selection_calls.append((engine_id, voice, model, kwargs))
        return SimpleNamespace(
            variant=SimpleNamespace(id="variant-1"),
            path=tmp_path,
            capability="preset_voices",
        )

    monkeypatch.setattr(
        "abogen.application.engines.selection.resolve_variant_for_voice",
        fake_resolve,
    )
    pcm_one = np.array([0.25, -0.25, 0.5, -0.5], dtype="<f4").tobytes()
    pcm_two = np.array([0.1, 0.2], dtype="<f4").tobytes()

    class _FakeWorker:
        tag = "[fake]"
        alive = True

        def __init__(self) -> None:
            self.payload: dict = {}

        def request(self, payload, timeout=0.0):
            self.payload = dict(payload)
            pcm_path_write = Path(payload["segment_pcm_path"])
            pcm_path_write.write_bytes(pcm_one + pcm_two)
            return {
                "ok": True,
                "duration": 0.02,
                "sample_rate": 24000,
                "result_skipped": True,
                "pcm_path": str(pcm_path_write),
                "segments": [
                    {
                        "graphemes": "One",
                        "sample_rate": 24000,
                        "pcm_offset": 0,
                        "pcm_length": len(pcm_one),
                        "tokens": [],
                    },
                    {
                        "graphemes": "Two",
                        "sample_rate": 24000,
                        "pcm_offset": len(pcm_one),
                        "pcm_length": len(pcm_two),
                        "tokens": [],
                    },
                ],
            }

    class _FakeEngine:
        engine_id = "fake_engine"
        device = "cpu"
        default_language = "en-US"

        def __init__(self) -> None:
            self.worker = _FakeWorker()
            self.worker_tag = "[fake]"
            self.loaded: list[tuple] = []

        def ensure_loaded(self, *args) -> None:
            self.loaded.append(args)

    engine = _FakeEngine()
    session = WorkerEngineSession(engine)  # type: ignore[arg-type]
    request = SynthesisRequest(
        text="Hello",
        voice=VoiceSelection(source="builtin", key="Vivian"),
        parameters=ParameterValues(values={"speed": 1.0}),
        format=AudioFormat(mime="audio/wav", extension="wav"),
    )
    result = session.synthesize(request)
    assert engine.worker.payload["skip_result_with_segments"] is True
    assert engine.worker.payload["segment_pcm_path"].endswith("segments.pcm")
    assert [segment.audio for segment in result.segments] == [pcm_one, pcm_two]
    assert [segment.graphemes for segment in result.segments] == ["One", "Two"]
    assert result.data == pcm_one + pcm_two
    assert len(selection_calls) == 1

    session.synthesize(request)
    assert len(selection_calls) == 1
    session.dispose()


def test_listen_only_reuses_supertonic_pipeline_and_batches_sentences(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created: list[tuple[str, object]] = []

    class _FakePipeline:
        def __init__(self) -> None:
            self.batches: list[list[str]] = []
            self.disposed = False

        def __call__(self, text, **kwargs):
            return [self._segment(text)]

        def _segment(self, text):
            return SimpleNamespace(
                graphemes=text,
                audio=np.full(240, 0.05, dtype=np.float32),
                sample_rate=24000,
                tokens=[],
            )

        def stream_batch(self, calls):
            items = [dict(call) for call in calls]
            self.batches.append([str(item["text"]) for item in items])
            for index, item in enumerate(items):
                yield index, self._segment(str(item["text"]))

        def dispose(self) -> None:
            self.disposed = True

    def fake_create_pipeline(provider, **kwargs):
        pipeline = _FakePipeline()
        created.append((provider, pipeline))
        return pipeline

    monkeypatch.setattr(
        "abogen.tts_plugin.utils.create_pipeline", fake_create_pipeline
    )
    manager = EphemeralReaderManager(EventBus(), lookahead=3)
    pipeline = None
    session = manager.create_session(
        title="Batch",
        chapters=[{"title": "One", "text": "One. Two. Three. Four."}],
        tts_provider="supertonic",
        voice="M1",
        language="en-US",
        speed=1.0,
        auto_start=True,
        use_gpu=False,
    )
    try:
        deadline = time.time() + 3.0
        while time.time() < deadline:
            with session.lock:
                statuses = [sent.status for sent in session.sentences]
            if statuses and all(status == "ready" for status in statuses):
                break
            time.sleep(0.01)
        assert statuses == ["ready", "ready", "ready", "ready"]
        assert len(created) == 1
        pipeline = created[0][1]  # type: ignore[assignment]
        assert created[0][0] == "supertonic"
        assert pipeline.batches == [["One.", "Two.", "Three.", "Four."]]  # type: ignore[attr-defined]
    finally:
        manager.close_session(session.session_id)
    assert pipeline is not None
    deadline = time.time() + 2.0
    while time.time() < deadline and not pipeline.disposed:  # type: ignore[attr-defined]
        time.sleep(0.01)
    assert pipeline.disposed is True  # type: ignore[attr-defined]


def test_listen_only_lookahead_joins_previous_worker_before_new_synthesis() -> None:
    active = 0
    max_active = 0
    lock = threading.Lock()
    started = threading.Event()
    wav_sample = encode_pcm_to_wav_bytes(np.zeros(240, dtype=np.float32), 24000)

    def _synth(sent, session, cancel_event):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        try:
            if sent.id == 0:
                started.set()
                cancel_event.wait(1.0)
                if cancel_event.is_set():
                    raise InterruptedError("cancelled")
                time.sleep(0.05)
            else:
                time.sleep(0.01)
            if cancel_event.is_set():
                raise InterruptedError("cancelled")
            return wav_sample, 0.01, None
        finally:
            with lock:
                active -= 1

    manager = EphemeralReaderManager(
        EventBus(), synthesizer=_synth, lookahead=1
    )
    session = manager.create_session(
        title="Join",
        chapters=[{"title": "One", "text": "Zero. One."}],
        auto_start=True,
    )
    try:
        assert started.wait(1.0)
        manager.seek(session.session_id, sentence_id=1)
        deadline = time.time() + 3.0
        while time.time() < deadline:
            with session.lock:
                status_one = session.sentences[1].status
            if status_one == "ready":
                break
            time.sleep(0.01)
        assert status_one == "ready"
        assert max_active == 1
    finally:
        manager.close_session(session.session_id)


def test_preview_cache_hit_skips_normalization_and_reuses_supertonic_pipeline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from abogen.application import voice_preview

    voice_preview.clear_preview_cache()
    voice_preview.clear_preview_pipelines()
    try:
        pipeline_calls: list[str] = []

        class _FakeKokoro:
            def __call__(self, text, **kwargs):
                pipeline_calls.append(text)
                return [
                    SimpleNamespace(
                        graphemes=text,
                        sample_rate=24000,
                        audio=np.zeros(240, dtype=np.float32),
                    )
                ]

            def dispose(self) -> None:
                pass

        monkeypatch.setattr(
            voice_preview,
            "_resolve_pipeline",
            lambda language, use_gpu: (_FakeKokoro(), False),
        )
        monkeypatch.setattr(voice_preview, "_manifest_engine", lambda provider: None)
        import abogen.domain.normalization.kokoro_text_normalization as norm

        normalize_calls: list[str] = []
        original_normalize = norm.normalize_for_pipeline

        def counted_normalize(text, *args, **kwargs):
            normalize_calls.append(text)
            return original_normalize(text, *args, **kwargs)

        monkeypatch.setattr(norm, "normalize_for_pipeline", counted_normalize)
        first = voice_preview.generate_preview_wav(
            "Cache this line.",
            "af_heart",
            Language.EN_US,
            use_gpu=False,
            tts_provider="kokoro",
        )
        second = voice_preview.generate_preview_wav(
            "Cache this line.",
            "af_heart",
            Language.EN_US,
            use_gpu=False,
            tts_provider="kokoro",
        )
        assert first == second == first
        assert first.startswith(b"RIFF")
        assert len(pipeline_calls) == 1
        assert len(normalize_calls) == 1

        created: list[object] = []

        class _FakeSupertonic:
            def __init__(self) -> None:
                self.disposed = False

            def __call__(self, text, **kwargs):
                return [
                    SimpleNamespace(
                        graphemes=text,
                        sample_rate=44100,
                        audio=np.zeros(441, dtype=np.float32),
                    )
                ]

            def dispose(self) -> None:
                self.disposed = True

        def fake_supertonic(provider, **kwargs):
            pipeline = _FakeSupertonic()
            created.append(pipeline)
            return pipeline

        monkeypatch.setattr(
            "abogen.tts_plugin.utils.create_pipeline", fake_supertonic
        )
        voice_preview.clear_preview_cache()
        voice_preview.generate_preview_wav(
            "First supertonic line.",
            "M1",
            Language.EN_US,
            use_gpu=False,
            tts_provider="supertonic",
        )
        voice_preview.generate_preview_wav(
            "Second supertonic line.",
            "M1",
            Language.EN_US,
            use_gpu=False,
            tts_provider="supertonic",
        )
        assert len(created) == 1
        voice_preview.clear_preview_pipelines()
        assert created[0].disposed is True  # type: ignore[attr-defined]
    finally:
        voice_preview.clear_preview_cache()
        voice_preview.clear_preview_pipelines()


def test_subtitle_processor_geometric_growth_and_log_throttle() -> None:
    buffer = np.ones(10, dtype=np.float32)
    grown = grow_audio_buffer(buffer, 11)
    assert len(grown) == 20
    assert np.all(grown[:10] == 1.0)
    assert np.all(grown[10:] == 0.0)

    def backend(text, voice=None, speed=1.0, split_pattern=None):
        del text, speed, split_pattern
        return [SimpleNamespace(audio=np.full(2400, 0.25, dtype=np.float32))]

    subtitles = [(float(index), None, f"Line {index}.") for index in range(60)]
    logs: list[str] = []
    audio = process_subtitle_entries(
        subtitles,
        backend=backend,
        voice=None,
        log_callback=logs.append,
        is_timestamp_text=True,
        sample_rate=24000,
    )
    assert len(logs) <= 10
    assert "Line 0." in logs[0]
    assert "Line 59." in logs[-1]
    assert len(audio) == 59 * 24000 + 2400
    assert audio[59 * 24000 + 100] == pytest.approx(0.25)
    assert audio[30 * 24000 + 10000] == 0.0


def test_draft_entity_analysis_reuses_content_hash_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.adapters.http.routers import drafts as drafts_router
    from abogen.application.draft_service import DraftService

    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "settings"))
    service = DraftService(store=None, persist=False)
    draft = service.create_from_text("Alice met Bob.", title="Cache")
    calls: list[list[dict]] = []

    def fake_extract(chapters, *, language="en"):
        del language
        calls.append([dict(chapter) for chapter in chapters])
        return SimpleNamespace(
            summary={
                "people": [{"id": "people_1", "label": "Alice"}],
                "entities": [],
                "index": {"tokens": []},
                "stats": {"tokens": 1, "chapters": 1},
                "model": {"name": "fake"},
            },
            cache_key=drafts_router._entity_content_cache_key(chapters),
            errors=[],
        )

    monkeypatch.setattr("abogen.domain.entity_analysis.extract_entities", fake_extract)
    runtime = SimpleNamespace(draft_service=service)
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(runtime=runtime))
    )
    first = drafts_router.analyze_draft_entities(draft.id, request)
    second = drafts_router.analyze_draft_entities(draft.id, request)
    assert len(calls) == 1
    assert first.entity_summary["cache_key"] == second.entity_summary["cache_key"]
    assert first.entity_summary["people"][0]["label"] == "Alice"

    service.update(
        draft.id,
        {
            "chapters": [
                {
                    "id": "ch_1",
                    "index": 0,
                    "title": "Cache",
                    "text": "Alice met Carol.",
                    "characters": 16,
                    "enabled": True,
                }
            ]
        },
    )
    third = drafts_router.analyze_draft_entities(draft.id, request)
    assert len(calls) == 2
    assert third.entity_summary["cache_key"] != first.entity_summary["cache_key"]


def test_draft_upload_helper_streams_chunks_and_enforces_cap(tmp_path: Path) -> None:
    from fastapi import HTTPException

    from abogen.adapters.http.routers import drafts as drafts_router

    class _FakeUpload:
        def __init__(self, chunks: list[bytes]) -> None:
            self.chunks = list(chunks)
            self.reads: list[int] = []
            self.closed = False

        async def read(self, size: int) -> bytes:
            self.reads.append(size)
            return self.chunks.pop(0) if self.chunks else b""

        async def close(self) -> None:
            self.closed = True

    upload = _FakeUpload([b"abc", b"def", b"ghi"])
    dest = tmp_path / "uploaded.bin"
    total = asyncio.run(
        drafts_router._stream_upload_to_path(upload, dest, max_bytes=100)
    )
    assert total == 9
    assert dest.read_bytes() == b"abcdefghi"
    assert upload.reads and all(size == 1024 * 1024 for size in upload.reads)

    oversized = _FakeUpload([b"123456", b"789"])
    dest2 = tmp_path / "too-big.bin"
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            drafts_router._stream_upload_to_path(oversized, dest2, max_bytes=5)
        )
    assert excinfo.value.status_code == 413


def test_chunking_normalizes_settings_once_and_bounds_regex_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from abogen.domain import chunking

    calls: list[int] = []
    original_settings = chunking.get_runtime_settings

    def counted_settings():
        calls.append(1)
        return original_settings()

    monkeypatch.setattr(chunking, "get_runtime_settings", counted_settings)
    text = "\n\n".join(f"Paragraph number {index}." for index in range(8))
    chunks = chunking.chunk_text(
        chapter_index=0,
        chapter_title="Chapter",
        text=text,
        level="paragraph",
    )
    assert len(chunks) == 8
    assert len(calls) == 1

    chunking._DISPLAY_PATTERN_CACHE.clear()
    try:
        for index in range(chunking._DISPLAY_PATTERN_CACHE_MAX + 25):
            chunking._build_display_pattern(f"unique text {index}")
        assert (
            len(chunking._DISPLAY_PATTERN_CACHE)
            == chunking._DISPLAY_PATTERN_CACHE_MAX
        )
    finally:
        chunking._DISPLAY_PATTERN_CACHE.clear()


def test_conversion_planner_reuses_draft_chapters_without_reparsing_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.conversion_config import ChapterChunkConfig
    from abogen.application.conversion_planner import build_conversion_plan
    from abogen.application.conversion_request import ConversionRequest

    source = tmp_path / "book.epub"
    source.write_bytes(b"not a real zip")
    monkeypatch.setattr(
        "abogen.domain.text_extractor.extract_from_path",
        lambda path: (_ for _ in ()).throw(AssertionError("source should not be parsed")),
    )
    request = ConversionRequest(
        source_path=source,
        original_filename="book.epub",
        metadata_tags={"title": "Draft Title"},
        chapter_chunk=ChapterChunkConfig(
            chapter_overrides=[
                {
                    "index": 0,
                    "title": "Edited Chapter",
                    "text": "Reused draft chapter text.",
                    "enabled": True,
                }
            ]
        ),
    )
    plan = build_conversion_plan(request)
    assert plan.chapters[0].title == "Edited Chapter"
    assert plan.chapters[0].segments[0].text == "Reused draft chapter text."
    assert plan.metadata["title"] == "Draft Title"
    assert plan.extraction is not None
    assert plan.extraction.chapters[0].text == "Reused draft chapter text."

    tagged = tmp_path / "tagged.txt"
    tagged.write_text(
        "<<METADATA_TITLE:Tagged Book>>\nHello from a file.", encoding="utf-8"
    )
    plan2 = build_conversion_plan(
        ConversionRequest(source_path=tagged, original_filename="tagged.txt")
    )
    assert plan2.metadata.get("title") == "Tagged Book"
    assert "Hello from a file." in plan2.chapters[0].segments[0].text
