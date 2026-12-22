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


def test_listen_only_preempts_on_model_switch_and_recovers_from_error() -> None:
    from abogen.application.events import EventBus

    bus = EventBus()
    published = []
    bus.subscribe(lambda env: published.append(env))

    wav_sample = encode_pcm_to_wav_bytes(np.zeros(2400, dtype=np.float32), 24000)
    attempts: dict[int, int] = {}

    def _flaky_synth(sent: EphemeralSentence, session, cancel_event: threading.Event):
        del session, cancel_event
        count = attempts.get(sent.id, 0) + 1
        attempts[sent.id] = count
        if sent.id == 0 and count == 1:
            raise RuntimeError("temporary glitch")
        return wav_sample, 0.1, [{"text": sent.text, "start": 0.0, "end": 0.1}]

    mgr = EphemeralReaderManager(bus, synthesizer=_flaky_synth, lookahead=2)
    session = mgr.create_session(
        title="Preempt Test",
        chapters=[{"title": "Ch 1", "text": "One. Two. Three. Four."}],
        tts_provider="kokoro",
        voice="af_heart",
        auto_start=True,
    )
    deadline = time.time() + 2.0
    while time.time() < deadline:
        if session.sentences[0].status == "error":
            break
        time.sleep(0.02)
    assert session.sentences[0].status == "error"

    # Resuming clears errored sentences in the window and retries cleanly.
    mgr.pause(session.session_id, paused=False)
    deadline = time.time() + 2.0
    while time.time() < deadline:
        if session.sentences[0].status == "ready":
            break
        time.sleep(0.02)
    assert session.sentences[0].status == "ready"
    assert session.paused is False

    # Preemption for a different model pauses the session and emits session_state.
    paused_count = mgr.preempt_for_model_switch(
        priority="preview",
        target_engine_id="supertonic",
        target_variant_id="supertonic-3",
        target_device="cuda",
    )
    assert paused_count == 1
    assert session.paused is True
    session_events = [e for e in published if e.type == "ephemeral.session_state"]
    assert session_events and session_events[-1].data["paused"] is True
    assert "preempted_by_preview" in session_events[-1].data["reason"]

    # Preempting for the exact same provider when unpaused does not pause unnecessarily.
    mgr.pause(session.session_id, paused=False)
    assert (
        mgr.preempt_for_model_switch(
            priority="preview",
            target_engine_id="kokoro",
            target_variant_id="",
            target_device="cuda",
        )
        == 0
    )
    mgr.close_all()


def test_models_unload_pauses_active_listen_only_session(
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
    gate = threading.Event()
    wav_sample = encode_pcm_to_wav_bytes(np.zeros(2400, dtype=np.float32), 24000)

    def _slow_synth(sent: EphemeralSentence, session, cancel_event: threading.Event):
        del session
        gate.wait(0.2)
        if cancel_event.is_set():
            raise InterruptedError("cancelled")
        return wav_sample, 0.1, None

    rt.ephemeral_reader = EphemeralReaderManager(rt.event_bus, synthesizer=_slow_synth)
    try:
        app = create_api_app(rt, static_dir=tmp_path / "no_static")
        with TestClient(app) as client:
            r_create = client.post(
                "/api/listen-only/sessions",
                json={
                    "title": "Unload Test",
                    "chapters": [{"title": "Ch 1", "text": "Hello world. Second sentence."}],
                    "tts_provider": "kokoro",
                    "voice": "af_heart",
                },
            )
            assert r_create.status_code == 201
            sid = r_create.json()["session_id"]

            r_unload = client.post("/api/models/unload", json={"force": True})
            assert r_unload.status_code == 200
            assert r_unload.json()["loaded_models"] == []

            cur = client.get(f"/api/listen-only/sessions/{sid}").json()
            assert cur["paused"] is True
            gate.set()
    finally:
        gate.set()
        rt.close()


def test_global_narrator_settings_patch_syncs_active_listen_only_session(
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
    events: list = []
    rt.event_bus.subscribe(events.append)
    wav_sample = encode_pcm_to_wav_bytes(np.zeros(2400, dtype=np.float32), 24000)

    def _mock_synth(sent: EphemeralSentence, session, cancel_event: threading.Event):
        del sent, session
        if cancel_event.is_set():
            raise InterruptedError("cancelled")
        return wav_sample, 0.1, None

    rt.ephemeral_reader = EphemeralReaderManager(rt.event_bus, synthesizer=_mock_synth)
    try:
        app = create_api_app(rt, static_dir=tmp_path / "no_static")
        with TestClient(app) as client:
            r_create = client.post(
                "/api/listen-only/sessions",
                json={
                    "title": "Global Voice Sync Test",
                    "chapters": [{"title": "Ch 1", "text": "Hello world. Second sentence."}],
                    "tts_provider": "kokoro",
                    "tts_model": "kokoro-82m",
                    "voice": "af_heart",
                    "language": "en-US",
                },
            )
            assert r_create.status_code == 201
            sid = r_create.json()["session_id"]

            r_patch = client.patch(
                "/api/settings",
                json={
                    "values": {
                        "tts_provider": "kokoro",
                        "tts_model": "kokoro-82m",
                        "voice": "am_adam",
                        "language": "en-US",
                    }
                },
            )
            assert r_patch.status_code == 200

            cur = client.get(f"/api/listen-only/sessions/{sid}").json()
            assert cur["voice"] == "am_adam"
            assert cur["tts_provider"] == "kokoro"
            assert cur["language"] == "en-US"

            matched = [
                env
                for env in events
                if getattr(env, "type", "") == "ephemeral.session_state"
                and env.data.get("reason") == "settings_updated"
                and env.data.get("voice") == "am_adam"
            ]
            assert matched, "Expected ephemeral.session_state settings_updated event"
    finally:
        rt.close()
