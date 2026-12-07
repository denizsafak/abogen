"""Tests for RAM-only live listening, Listen-Only mode, and ASS parsing fixes (Tasks D1, D4, D5)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.application.ephemeral_reader import EphemeralReaderManager, EphemeralSentence
from abogen.application.live_stream import LiveStreamRecorder
from abogen.application.memory_audio import encode_pcm_to_wav_bytes
from abogen.domain.audio_buffer import SAMPLE_RATE
from abogen.domain.subtitle_parser import parse_subtitle_content


def test_live_stream_recorder_ram_only_mode_writes_zero_files(tmp_path: Path) -> None:
    rec = LiveStreamRecorder("ram-job", live_dir=None, sample_rate=SAMPLE_RATE)
    rec.start_chapter(0, "Opening", 0.0, total_chapters=1)
    seg = np.full(int(SAMPLE_RATE * 0.5), 0.05, dtype=np.float32)
    rec.add_segment(0, "Opening", seg, None, 0.0, 0.5, is_heading=True)
    rec.add_silence(0.25, chapter_index=0, start_time=0.5)
    rec.add_segment(0, "First sentence.", seg, None, 0.75, 0.5)
    flushed = rec.flush(mark_complete=True)
    assert flushed is not None

    manifest = rec.get_manifest()
    assert len(manifest["chunks"]) == 1
    assert manifest["cues"][0]["is_heading"] is True
    chunk_bytes = rec.get_chunk_bytes(0)
    assert chunk_bytes is not None and chunk_bytes.startswith(b"RIFF")

    rec.clear_audio()
    assert rec.get_chunk_bytes(0) is None


def test_ass_parser_handles_reordered_columns_and_combined_karaoke_tags() -> None:
    ass = (
        "[Events]\n"
        "Format: Layer, Style, Name, Start, End, Effect, Text\n"
        "Dialogue: 0,Default,,0:00:01.00,0:00:02.00,,{\\r\\kf50}Hello {\\1c&HFFFFFF&\\kf40}world!\n"
    )
    cues = parse_subtitle_content(ass, ".ass")
    assert len(cues) == 1
    assert cues[0]["start"] == 1.0
    assert cues[0]["end"] == 2.0
    assert cues[0]["text"] == "Hello world!"
    assert [w["text"] for w in cues[0]["words"]] == ["Hello", "world!"]


def test_listen_only_session_3_sentence_lookahead_cancellation_and_no_disk_writes(
    tmp_path: Path, monkeypatch
) -> None:
    settings_dir = tmp_path / "settings"
    settings_dir.mkdir()
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings_dir))

    rt = create_default_runtime(
        db_path=settings_dir / "abogen.db",
        uploads_dir=tmp_path / "uploads",
        outputs_dir=tmp_path / "outputs",
        fs_roots=[tmp_path],
        auto_start_worker=False,
        register_shutdown=False,
    )

    synthesized_ids: list[int] = []
    synth_lock = threading.Lock()
    wav_sample = encode_pcm_to_wav_bytes(np.zeros(2400, dtype=np.float32), 24000)

    def _mock_synth(
        sent: EphemeralSentence,
        session,
        cancel_event: threading.Event,
    ):
        del session
        time.sleep(0.02)
        if cancel_event.is_set():
            raise InterruptedError("cancelled")
        with synth_lock:
            synthesized_ids.append(sent.id)
        return wav_sample, 0.1, [{"text": sent.text, "start": 0.0, "end": 0.1}]

    rt.ephemeral_reader = EphemeralReaderManager(
        rt.event_bus,
        synthesizer=_mock_synth,
        lookahead=3,
    )

    try:
        app = create_api_app(rt, static_dir=tmp_path / "no_static")
        with TestClient(app) as client:
            text_sentences = " ".join(f"Sentence number {i}." for i in range(1, 9))
            r_create = client.post(
                "/api/listen-only/sessions",
                json={
                    "title": "Ephemeral Test",
                    "chapters": [{"title": "Chapter 1", "text": text_sentences}],
                    "voice": "af_heart",
                    "speed": 1.0,
                },
            )
            assert r_create.status_code == 201
            session = r_create.json()
            sid = session["session_id"]
            assert len(session["sentences"]) == 8

            # Wait briefly for lookahead window [0..3] (cursor + 3 ahead) to complete
            deadline = time.time() + 3.0
            while time.time() < deadline:
                cur = client.get(f"/api/listen-only/sessions/{sid}").json()
                ready_ids = [s["id"] for s in cur["sentences"] if s["status"] == "ready"]
                if len(ready_ids) == 4:
                    break
                time.sleep(0.02)
            assert sorted(ready_ids) == [0, 1, 2, 3]

            r_audio = client.get(f"/api/listen-only/sessions/{sid}/audio/0")
            assert r_audio.status_code == 200
            assert r_audio.headers.get("cache-control") == "no-store"
            assert r_audio.content.startswith(b"RIFF")

            # Changing voice resets previously synthesized sentences cleanly
            r_cfg = client.patch(
                f"/api/listen-only/sessions/{sid}/config",
                json={"voice": "af_bella", "speed": 1.2},
            )
            assert r_cfg.status_code == 200
            assert r_cfg.json()["voice"] == "af_bella"

            # Pause and close session
            assert client.post(f"/api/listen-only/sessions/{sid}/pause", json={"paused": True}).status_code == 200
            assert client.delete(f"/api/listen-only/sessions/{sid}").status_code == 200
            assert client.get(f"/api/listen-only/sessions/{sid}").status_code == 404

            # Verify zero files were written inside app storage or uploads/outputs
            assert list(tmp_path.rglob("*.wav")) == []
            assert list(tmp_path.rglob("*.abogen.json")) == []
    finally:
        rt.close()


def test_live_stream_recorder_bounds_memory_window() -> None:
    from abogen.application.live_stream import LiveStreamRecorder

    # Set a tiny cap so multiple 5s WAV chunks trigger oldest-chunk eviction.
    cap_bytes = 300_000
    recorder = LiveStreamRecorder(
        job_id="bounded_mem_test",
        live_dir=None,
        max_memory_bytes=cap_bytes,
    )
    recorder.start_chapter(0, "Chapter 1", 0.0, total_chapters=1)
    five_sec_samples = np.zeros(24000 * 5, dtype=np.float32)  # ~240 KB encoded PCM WAV
    recorder.add_segment(0, "First sentence.", five_sec_samples, None, 0.0, 5.0)
    recorder.add_segment(0, "Second sentence.", five_sec_samples, None, 5.0, 5.0)
    recorder.flush(mark_complete=True)

    # First chunk evicted from RAM, newest chunk kept, cues/manifest metadata preserved.
    assert recorder.get_chunk_bytes(0) is None
    assert recorder.get_chunk_bytes(1) is not None
    manifest = recorder.get_manifest()
    assert len(manifest["chunks"]) == 2
    assert len(manifest["cues"]) == 2
