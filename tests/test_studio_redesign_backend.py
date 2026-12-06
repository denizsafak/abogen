"""Tests for fixed WebUI port, Supertonic 44.1->24kHz fix, clean job logging, book folders, and additive APIs."""

from __future__ import annotations

import logging
import socket
import types
from pathlib import Path
from typing import Any, Tuple

import numpy as np
import pytest
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.console_log import attach_event_bus_logger
from abogen.adapters.http.runtime import AppRuntime, create_default_runtime
from abogen.adapters.http.server import (
    DEFAULT_WEB_PORT,
    is_port_available,
    resolve_server_port,
)
from abogen.application.conversion_ports import ConversionEvents
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.events import (
    ChapterEvent,
    EventBus,
    LogEvent,
    ProgressEvent,
    StatusEvent,
)
from abogen.application.settings_service import SettingsService


def _make_runtime(tmp_path: Path, *, local_machine: bool = True) -> Tuple[AppRuntime, dict]:
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)

    backing: dict = {}

    def fake_runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
        out_audio = outputs / f"{Path(req.original_filename or 'book').stem}.wav"
        out_audio.write_bytes(b"RIFF" + b"\x00" * 64)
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
    return runtime, backing


def test_fixed_port_resolution_and_occupied_error(monkeypatch: pytest.MonkeyPatch) -> None:
    assert DEFAULT_WEB_PORT == 8808
    monkeypatch.delenv("ABOGEN_PORT", raising=False)

    assert resolve_server_port("127.0.0.1", None, settings_port=8808, check_available=False) == 8808
    assert resolve_server_port("127.0.0.1", 9123, settings_port=8808, check_available=False) == 9123

    monkeypatch.setenv("ABOGEN_PORT", "9222")
    assert resolve_server_port("127.0.0.1", None, settings_port=8808, check_available=False) == 9222
    # Explicit CLI port overrides ABOGEN_PORT
    assert resolve_server_port("127.0.0.1", 9333, settings_port=8808, check_available=False) == 9333

    # Occupied port raises clear RuntimeError rather than falling back to random port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        occupied = sock.getsockname()[1]
        with pytest.raises(RuntimeError, match=f"Port {occupied}.*already in use"):
            resolve_server_port("127.0.0.1", occupied, check_available=True)

    # TIME_WAIT connection left by a closed server/SSE client must not block restart
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    reusable_port = srv.getsockname()[1]
    cli = socket.create_connection(("127.0.0.1", reusable_port), timeout=1.0)
    conn, _ = srv.accept()
    conn.close()
    srv.close()
    cli.close()
    assert is_port_available("127.0.0.1", reusable_port) is True


def test_supertonic_44100_to_24000_resampling_preserves_pitch_and_attenuates_aliasing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import plugins.supertonic.pipeline as st_pipe

    class FakeSupertonicTTS:
        sample_rate = 44100

        def get_voice_style(self, voice_name: str) -> object:
            return {"voice": voice_name}

        def synthesize(
            self,
            *,
            text: str,
            voice_style: Any,
            total_steps: int,
            speed: float,
            max_chunk_length: int,
            silence_duration: float,
            verbose: bool,
            lang: str,
        ) -> Tuple[np.ndarray, np.ndarray]:
            # Generate 1.0s at 44.1 kHz with 440 Hz tone + 16 kHz high-freq component
            # plus trailing latent padding to verify trimming & anti-aliased decimation.
            t = np.arange(44100, dtype=np.float32) / 44100.0
            sig = 0.5 * np.sin(2.0 * np.pi * 440.0 * t) + 0.3 * np.sin(2.0 * np.pi * 16000.0 * t)
            padded = np.concatenate([sig, np.zeros(2048, dtype=np.float32)]).reshape(1, -1)
            # 1-D numpy array (which caused TypeError under float(dur) previously!)
            return padded, np.array([1.0], dtype=np.float32)

    fake_mod = types.SimpleNamespace(TTS=lambda auto_download=True: FakeSupertonicTTS())
    monkeypatch.setitem(__import__("sys").modules, "supertonic", fake_mod)
    monkeypatch.setattr(st_pipe, "_configure_supertonic_gpu", lambda: None)

    pipeline = st_pipe.SupertonicPipeline(sample_rate=24000, auto_download=False)
    segments = list(pipeline("Hello Supertonic", voice="M1", speed=1.0))
    assert len(segments) == 1
    out = segments[0].audio

    # Resampled from 44.1 kHz (1.0s) to 24 kHz -> ~24000 samples, NOT 44100+2048!
    assert 23800 <= out.size <= 24200

    # Verify 440 Hz pitch is preserved at 24 kHz (not shifted down to ~239 Hz)
    fft = np.abs(np.fft.rfft(out))
    freqs = np.fft.rfftfreq(out.size, d=1.0 / 24000.0)
    peak_freq = freqs[int(np.argmax(fft))]
    assert abs(peak_freq - 440.0) < 5.0

    # Verify 16 kHz aliased mirror (8000 Hz at 24 kHz) is strongly attenuated vs 440 Hz
    idx_440 = int(np.argmin(np.abs(freqs - 440.0)))
    idx_alias = int(np.argmin(np.abs(freqs - 8000.0)))
    assert fft[idx_alias] < fft[idx_440] * 0.15


def test_console_logger_suppresses_repetitive_job_info_spam(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bus = EventBus()
    unsub = attach_event_bus_logger(bus)
    try:
        with caplog.at_level(logging.INFO, logger="abogen.runtime"):
            bus.publish(StatusEvent(job_id="94e53ff81234", status="pending"))
            bus.publish(StatusEvent(job_id="94e53ff81234", status="running"))
            bus.publish(ChapterEvent(job_id="94e53ff81234", chapter_index=0, total_chapters=5, title="Intro"))
            bus.publish(LogEvent(job_id="94e53ff81234", message="  Title: Risks and open decisions.", level="info"))
            bus.publish(ProgressEvent(job_id="94e53ff81234", percent=20, etr="00:01:00"))
            bus.publish(LogEvent(job_id="94e53ff81234", message="Disk warning", level="warning"))
            bus.publish(StatusEvent(job_id="94e53ff81234", status="completed"))

        info_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
        warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]

        assert any("started" in m for m in info_msgs)
        assert any("completed" in m for m in info_msgs)
        assert not any("Title: Risks" in m for m in info_msgs)
        assert not any("chapter 1/5" in m for m in info_msgs)
        assert not any("progress: 20%" in m for m in info_msgs)
        assert any("Disk warning" in m for m in warn_msgs)
    finally:
        unsub()


def test_book_folders_api_and_security(tmp_path: Path) -> None:
    books_dir = tmp_path / "my_books"
    books_dir.mkdir()
    (books_dir / "story.txt").write_text("Chapter 1\nOnce upon a time.", encoding="utf-8")
    (books_dir / "finished.wav").write_bytes(b"RIFF" + b"\x00" * 100)

    outside_wav = tmp_path / "secret.wav"
    outside_wav.write_bytes(b"RIFF" + b"\x00" * 100)

    runtime, _ = _make_runtime(tmp_path)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            assert client.get("/api/library/folders").json()["folders"] == []

            added = client.post("/api/library/folders", json={"path": str(books_dir)})
            assert added.status_code == 201
            folders = added.json()["folders"]
            assert len(folders) == 1
            assert folders[0]["book_count"] == 1
            assert folders[0]["audiobook_count"] == 1

            scanned = client.get("/api/library/folders/books")
            assert scanned.status_code == 200
            names = {b["name"] for b in scanned.json()["books"]}
            assert names == {"story.txt", "finished.wav"}

            # Streaming local audio inside configured folder works
            ok_audio = client.get("/api/library/folders/audio", params={"path": str(books_dir / "finished.wav")})
            assert ok_audio.status_code == 200

            # Streaming audio outside configured folders is forbidden
            bad_audio = client.get("/api/library/folders/audio", params={"path": str(outside_wav)})
            assert bad_audio.status_code == 403

            removed = client.delete("/api/library/folders", params={"path": str(books_dir)})
            assert removed.status_code == 200
            assert removed.json()["folders"] == []
    finally:
        runtime.close()


def test_additive_draft_preview_job_meta_chapters_and_voice_prefs(tmp_path: Path) -> None:
    runtime, _ = _make_runtime(tmp_path)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            # 1. Text draft -> preview-processed chapters -> commit
            d_resp = client.post(
                "/api/drafts/text",
                json={
                    "title": "Sample Book",
                    "text": "<<CHAPTER_MARKER:Opening>>\nDr. Smith paid $10.\n<<CHAPTER_MARKER:Second>>\nHello world.",
                },
            )
            assert d_resp.status_code == 201
            draft = d_resp.json()
            assert len(draft["chapters"]) == 2

            preview = client.post(
                f"/api/drafts/{draft['id']}/chapters/preview-processed",
                json={"chapter_index": 0},
            )
            assert preview.status_code == 200
            ch_prev = preview.json()["chapters"]
            assert len(ch_prev) == 1
            assert ch_prev[0]["word_count"] >= 3

            # 2. Commit draft -> check book_meta, chapters, reorder, regenerate
            job_resp = client.post(f"/api/drafts/{draft['id']}/commit", json={"overrides": {}})
            assert job_resp.status_code == 201
            job = job_resp.json()
            assert job["book_meta"]["title"] == "Sample Book"
            assert job["book_meta"]["chapter_count"] == 2

            ch_list = client.get(f"/api/jobs/{job['id']}/chapters")
            assert ch_list.status_code == 200
            assert len(ch_list.json()["chapters"]) == 2

            regen = client.post(
                f"/api/jobs/{job['id']}/chapters/0/regenerate",
                json={"voice": "af_bella"},
            )
            assert regen.status_code == 201

            # Reorder pending queue item up
            reorder = client.post(f"/api/jobs/{regen.json()['id']}/reorder", json={"direction": "up"})
            assert reorder.status_code == 200

            # 3. Favorite & disabled voices persist through settings & providers
            patch = client.patch(
                "/api/settings",
                json={
                    "values": {
                        "favorite_voices": ["kokoro:af_heart"],
                        "disabled_voices": ["kokoro:am_adam"],
                    }
                },
            )
            assert patch.status_code == 200
            prov = client.get("/api/providers").json()
            assert "kokoro:af_heart" in prov["favorite_voices"]
            assert "kokoro:am_adam" in prov["disabled_voices"]
    finally:
        runtime.close()
