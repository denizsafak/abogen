"""Tests for Supertonic 3, sidecars, file-backed library, progress API, PyQt sync, and live chapters."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.application.book_sidecar import (
    SIDECAR_SUFFIX,
    read_book_sidecar,
    sidecar_path_for_audio,
    stable_book_id_for_path,
    write_book_sidecar,
)
from abogen.application.conversion_request import ConversionRequest
from abogen.application.live_stream import LiveStreamRecorder, _extract_words
from abogen.application.playback_progress import PlaybackProgressStore
from abogen.application.settings_service import SettingsService
from abogen.application.voice_preview import generate_preview_wav
from abogen.domain.enums import Language
from abogen.domain.settings_core import get_setting
from abogen.utils import get_user_log_path
from abogen.application.engines.audiocpp_registry import get_audiocpp_engine_registry
from abogen.domain import gguf_registry
from abogen.domain.engine_manifest import get_engine


def _make_wav(path: Path, sample_rate: int = 24000, seconds: float = 0.25) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    samples = np.zeros(int(sample_rate * seconds), dtype=np.float32)
    sf.write(str(path), samples, sample_rate)


def _make_runtime_client(tmp_path: Path, monkeypatch) -> tuple[TestClient, Any]:
    config_dir = tmp_path / "cfg"
    config_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ABOGEN_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_dir))

    db_path = tmp_path / "data" / "abogen.sqlite3"
    uploads_dir = tmp_path / "uploads"
    outputs_dir = tmp_path / "outputs"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    outputs_dir.mkdir(parents=True, exist_ok=True)

    runtime = create_default_runtime(
        db_path=db_path,
        uploads_dir=uploads_dir,
        outputs_dir=outputs_dir,
        fs_roots=[tmp_path],
        auto_start_worker=False,
        register_shutdown=False,
    )

    cfg_path = config_dir / "config.json"

    def _load() -> Dict[str, Any]:
        if not cfg_path.is_file():
            return {}
        return json.loads(cfg_path.read_text(encoding="utf-8"))

    def _save(data: Dict[str, Any]) -> None:
        cfg_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    runtime.settings_service = SettingsService(load_fn=_load, save_fn=_save)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    return TestClient(app), runtime


class TestSidecarAndFileBackedLibrary:
    def test_sidecar_write_read_and_stable_id(self, tmp_path: Path) -> None:
        audio = tmp_path / "books" / "Dune.m4b"
        sub = tmp_path / "books" / "Dune.srt"
        cover = tmp_path / "books" / "Dune.cover.jpg"
        _make_wav(audio.with_suffix(".wav"))
        audio.write_bytes(audio.with_suffix(".wav").read_bytes())
        sub.write_text("1\n00:00:00,000 --> 00:00:02,000\nFear is the mind killer.\n", encoding="utf-8")
        cover.write_bytes(b"fake-jpg")

        sc_path = write_book_sidecar(
            audio,
            title="Dune",
            author="Frank Herbert",
            subtitle_path=sub,
            cover_path=cover,
            chapters=[
                {"chapter_index": 0, "title": "Part I", "start": 0.0, "end": 12.5, "voice": "M1"}
            ],
            tts_provider="supertonic",
            tts_model="supertonic-3",
            voice="M1",
            language="en-US",
            speed=1.05,
            sample_rate=44100,
            duration_seconds=12.5,
        )
        assert sc_path == sidecar_path_for_audio(audio)
        assert sc_path.name.endswith(SIDECAR_SUFFIX)

        loaded = read_book_sidecar(audio)
        assert loaded is not None
        assert loaded["book_id"] == stable_book_id_for_path(audio)
        assert loaded["title"] == "Dune"
        assert loaded["author"] == "Frank Herbert"
        assert loaded["sample_rate"] == 44100
        assert loaded["subtitle_path"] == str(sub)
        assert loaded["cover_path"] == str(cover)
        assert len(loaded["chapters"]) == 1

    def test_library_books_and_folder_reader_manifest_endpoints(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        client, runtime = _make_runtime_client(tmp_path, monkeypatch)
        book_dir = tmp_path / "Audiobooks"
        audio = book_dir / "Odyssey.wav"
        sub = book_dir / "Odyssey.srt"
        _make_wav(audio, sample_rate=44100, seconds=0.5)
        sub.write_text(
            "1\n00:00:00,000 --> 00:00:00,450\nTell me, O muse.\n",
            encoding="utf-8",
        )
        write_book_sidecar(
            audio,
            title="The Odyssey",
            author="Homer",
            subtitle_path=sub,
            tts_provider="supertonic",
            tts_model="supertonic-3",
            voice="M1",
            sample_rate=44100,
            duration_seconds=0.5,
        )

        # Fallback book without sidecar
        plain_audio = book_dir / "Standalone.wav"
        _make_wav(plain_audio, sample_rate=24000, seconds=0.2)

        runtime.settings_service.update({"book_folders": [str(book_dir)]})

        with client:
            res = client.get("/api/library/books")
            assert res.status_code == 200
            books = res.json()["books"]
            by_name = {b["name"]: b for b in books}
            assert "Odyssey.wav" in by_name
            assert "Standalone.wav" in by_name
            assert by_name["Odyssey.wav"]["title"] == "The Odyssey"
            assert by_name["Odyssey.wav"]["has_sidecar"] is True
            assert by_name["Odyssey.wav"]["has_subtitles"] is True
            assert by_name["Standalone.wav"]["has_sidecar"] is False

            manifest_res = client.get(
                "/api/library/folders/reader/manifest", params={"path": str(audio)}
            )
            assert manifest_res.status_code == 200
            manifest = manifest_res.json()
            assert manifest["title"] == "The Odyssey"
            assert manifest["book_id"] == stable_book_id_for_path(audio)
            assert len(manifest["cues"]) == 1
            assert "Tell me, O muse." in manifest["cues"][0]["text"]


class TestPlaybackProgressAndPyQtSync:
    def test_playback_progress_store_and_http_api(self, tmp_path: Path, monkeypatch) -> None:
        client, runtime = _make_runtime_client(tmp_path, monkeypatch)
        store: PlaybackProgressStore = runtime.progress_store
        assert store.path.name == "playback_progress.json"

        with client:
            put_res = client.put(
                "/api/progress",
                json={
                    "book_id": "book:abc123",
                    "title": "Dune",
                    "position_seconds": 42.5,
                    "duration_seconds": 100.0,
                    "chapter_index": 2,
                    "chapter_title": "Chapter 3",
                },
            )
            assert put_res.status_code == 200
            saved = put_res.json()["progress"]
            assert saved["book_id"] == "book:abc123"
            assert saved["position_seconds"] == 42.5
            assert saved["percent"] == 42.5

            get_res = client.get("/api/progress")
            assert get_res.status_code == 200
            assert "book:abc123" in get_res.json()["items"]

            single_res = client.get("/api/progress/book:abc123")
            assert single_res.status_code == 200
            assert single_res.json()["progress"]["chapter_index"] == 2

            del_res = client.delete("/api/progress/book:abc123")
            assert del_res.status_code == 200
            assert client.get("/api/progress/book:abc123").status_code == 404

    def test_pyqt_config_alias_sync_and_log_path(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setenv("ABOGEN_CONFIG_DIR", str(tmp_path))
        cfg_file = tmp_path / "config.json"

        def _load() -> Dict[str, Any]:
            if not cfg_file.is_file():
                return {}
            return json.loads(cfg_file.read_text(encoding="utf-8"))

        def _save(data: Dict[str, Any]) -> None:
            cfg_file.write_text(json.dumps(data, indent=2), encoding="utf-8")

        svc = SettingsService(load_fn=_load, save_fn=_save)
        svc.update(
            {
                "save_mode": "choose_output_folder",
                "output_folder": str(tmp_path / "out"),
                "silence_between_chapters": 3.5,
                "voice": "af_bella",
                "output_format": "mp3",
            }
        )
        raw_text = cfg_file.read_text(encoding="utf-8")
        assert '"save_option"' in raw_text
        assert '"selected_output_folder"' in raw_text
        assert '"silence_duration"' in raw_text
        assert '"selected_voice"' in raw_text
        assert '"selected_format"' in raw_text

        log_path = Path(get_user_log_path())
        assert log_path.name == "abogen.log"
        assert log_path.parent.name == "logs"


class TestSupertonic3AndLiveChapters:
    def test_supertonic_3_pin_sample_rate_and_31_languages(self) -> None:
        spec = gguf_registry.get_model("supertonic-3")
        assert spec is not None
        assert spec.family == "supertonic"
        assert spec.sample_rate == 44100
        assert spec.filename.endswith("supertonic-3-q8_0.gguf")
        plugin_manifest = get_audiocpp_engine_registry().manifest("supertonic")
        assert plugin_manifest is not None
        assert plugin_manifest.version == "3.0.0"
        engine = get_engine("supertonic")
        assert engine is not None
        assert len(engine.variants[0].languages) == 31
        assert "en" in engine.variants[0].languages

        req = ConversionRequest(tts_provider="supertonic")
        assert req.supertonic_total_steps == 8
        assert get_setting("supertonic_speed") is None
        assert get_setting("speed").default == 1.0

    def test_live_stream_planned_chapters_transitions(self, tmp_path: Path) -> None:
        rec = LiveStreamRecorder(job_id="live-test", live_dir=tmp_path, sample_rate=24000)
        rec.set_planned_chapters(
            [
                {"index": 0, "title": "Opening"},
                {"index": 1, "title": "Middle"},
                {"index": 2, "title": "Ending"},
            ]
        )
        snap = rec.get_manifest()
        assert [c["status"] for c in snap["chapters"]] == ["pending", "pending", "pending"]

        rec.start_chapter(0, "Opening", start_time=0.0, total_chapters=3)
        snap = rec.get_manifest()
        assert [c["status"] for c in snap["chapters"]] == ["generating", "pending", "pending"]

        rec.start_chapter(1, "Middle", start_time=4.0, total_chapters=3)
        snap = rec.get_manifest()
        assert [c["status"] for c in snap["chapters"]] == ["ready", "generating", "pending"]

        rec.start_chapter(2, "Ending", start_time=8.0, total_chapters=3)
        rec.flush(mark_complete=True)
        snap = rec.get_manifest()
        assert all(c["status"] == "ready" for c in snap["chapters"])

    def test_fs_mkdir_endpoint_and_traversal_guard(self, tmp_path: Path, monkeypatch) -> None:
        client, _ = _make_runtime_client(tmp_path, monkeypatch)
        parent = tmp_path / "workspace"
        parent.mkdir()

        with client:
            ok_res = client.post("/api/fs/mkdir", json={"parent": str(parent), "name": "My Books"})
            assert ok_res.status_code in (200, 201)
            assert (parent / "My Books").is_dir()

            bad_res = client.post("/api/fs/mkdir", json={"parent": str(parent), "name": "../escape"})
            assert bad_res.status_code == 400

    def test_analyze_draft_speakers_endpoint(self, tmp_path: Path, monkeypatch) -> None:
        client, _ = _make_runtime_client(tmp_path, monkeypatch)
        with client:
            draft_res = client.post(
                "/api/drafts/text",
                json={
                    "title": "Dialogue",
                    "text": '"Hello there," Alice said.\n"Good morning," Bob replied.',
                },
            )
            assert draft_res.status_code == 201
            draft_id = draft_res.json()["id"]

            analyze_res = client.post(f"/api/drafts/{draft_id}/analyze-speakers")
            assert analyze_res.status_code == 200
            analysis = analyze_res.json()["speaker_analysis"]
            assert "speakers" in analysis
            assert "assignments" in analysis
            assert "explicit_assignments" in analysis
            assert "unique_speaker_count" in analysis
            assert "suggest_multi" in analysis

    def test_live_stream_extract_words_merges_punctuation(self) -> None:
        class _Tok:
            def __init__(self, text: str, start: float, end: float, whitespace: str) -> None:
                self.text = text
                self.start_ts = start
                self.end_ts = end
                self.whitespace = whitespace

        merged = _extract_words(
            [
                _Tok('"', 0.0, 0.05, ""),
                _Tok("Hello", 0.05, 0.25, ""),
                _Tok(",", 0.25, 0.28, " "),
                _Tok("don", 0.30, 0.45, ""),
                _Tok("'t", 0.45, 0.55, ""),
                _Tok("!", 0.55, 0.60, " "),
            ],
            global_start=0.0,
            global_end=0.6,
        )
        assert merged is not None
        assert [w["text"] for w in merged] == ['"Hello,', "don't!"]

    def test_voice_preview_resolves_profile_and_rejects_missing_profile(
        self, monkeypatch
    ) -> None:
        monkeypatch.setattr(
            "abogen.application.voice_preview._resolve_preview_selection",
            lambda *args, **kwargs: None,
        )
        import pytest

        monkeypatch.setattr("abogen.application.voice_preview.load_profiles", lambda: {})
        with pytest.raises(ValueError, match="was not found"):
            generate_preview_wav(
                text="Hello world.",
                voice_spec="profile:missing_mix",
                language=Language.EN_US,
                tts_provider="kokoro",
            )

        captured: dict[str, Any] = {}

        monkeypatch.setattr(
            "abogen.application.voice_preview.load_profiles",
            lambda: {
                "warm_mix": {
                    "provider": "supertonic",
                    "language": "na",
                    "voice": "F1",
                    "total_steps": 6,
                    "speed": 1.1,
                }
            },
        )

        class _FakeSegment:
            graphemes = "Testing profile resolution."
            audio = np.ones(4410, dtype=np.float32) * 0.05
            sample_rate = 44100

        def _fake_pipeline(text, **kwargs):
            captured.update(kwargs)
            return [_FakeSegment()]

        monkeypatch.setattr(
            "abogen.tts_plugin.utils.create_pipeline",
            lambda *args, **kwargs: _fake_pipeline,
        )

        wav_bytes = generate_preview_wav(
            text="Testing profile resolution.",
            voice_spec="profile:warm_mix",
            language=Language.EN_US,
            tts_provider="kokoro",
        )
        assert len(wav_bytes) > 44
        assert captured["voice"] == "F1"
        assert captured["total_steps"] == 6
        assert captured["speed"] == 1.1

    def test_kokoro_preview_llm_unconfigured_falls_back_without_error(
        self, monkeypatch, caplog
    ) -> None:
        monkeypatch.setattr(
            "abogen.application.voice_preview._resolve_preview_selection",
            lambda *args, **kwargs: None,
        )
        import logging

        from abogen.integrations.llm import LLMClientError

        seen_texts: list[str] = []

        def _fake_normalize(text, settings=None, **kwargs):
            if not settings:
                raise LLMClientError("LLM configuration is incomplete")
            assert settings.get("normalization_apostrophe_mode") == "spacy"
            return text

        monkeypatch.setattr(
            "abogen.domain.normalization.kokoro_text_normalization.normalize_for_pipeline",
            _fake_normalize,
        )
        # The fallback re-reads runtime settings at call time via a local
        # import, so patching the source module is enough.
        monkeypatch.setattr(
            "abogen.domain.normalization.normalization_settings.get_runtime_settings",
            lambda: {"normalization_apostrophe_mode": "llm"},
        )

        class _FakeSegment:
            graphemes = "Hello preview."
            audio = np.ones(2400, dtype=np.float32) * 0.05
            sample_rate = 24000

        def _fake_pipeline(text, **kwargs):
            seen_texts.append(text)
            return [_FakeSegment()]

        monkeypatch.setattr(
            "abogen.application.voice_preview._resolve_pipeline",
            lambda language, use_gpu: (_fake_pipeline, False),
        )

        with caplog.at_level(logging.WARNING, logger="abogen.application.voice_preview"):
            wav_bytes = generate_preview_wav(
                text="Hello preview.",
                voice_spec="af_heart",
                language=Language.EN_US,
                tts_provider="kokoro",
            )

        assert len(wav_bytes) > 44
        assert seen_texts == ["Hello preview."]
        error_records = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert error_records == []
        assert any("skipped LLM normalization" in r.getMessage() for r in caplog.records)
