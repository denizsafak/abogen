"""Tests for the refactored multi-purpose Library and Reader workflows."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.application.ephemeral_reader import EphemeralReaderManager
from abogen.application.settings_service import SettingsService


def _make_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings_dir = tmp_path / "settings"
    settings_dir.mkdir()
    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir()
    outputs_dir = tmp_path / "outputs"
    outputs_dir.mkdir()
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings_dir))
    runtime = create_default_runtime(
        db_path=settings_dir / "abogen.db",
        uploads_dir=uploads_dir,
        outputs_dir=outputs_dir,
        fs_roots=[tmp_path],
        auto_start_worker=False,
        register_shutdown=False,
    )
    backing: dict = {}
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    runtime.ephemeral_reader = EphemeralReaderManager(
        runtime.event_bus,
        lookahead=1,
        idle_ttl_seconds=60.0,
        max_sessions=4,
        max_total_chars=100_000,
    )
    return runtime, uploads_dir, outputs_dir


def test_default_library_folder_and_book_import_dedup_and_delete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, _uploads_dir, outputs_dir = _make_runtime(tmp_path, monkeypatch)
    try:
        app = create_api_app(runtime, static_dir=tmp_path / "no_static")
        with TestClient(app) as client:
            # 1. Creating default Library folder creates outputs/Library and registers it.
            created = client.post("/api/library/folders/default")
            assert created.status_code == 201
            folder_path = Path(created.json()["folder"])
            assert folder_path == (outputs_dir / "Library").resolve()
            assert folder_path.is_dir()
            assert len(created.json()["folders"]) == 1

            # 2. Unsupported file extensions are rejected cleanly.
            bad = client.post(
                "/api/library/books/import",
                files={"file": ("malware.exe", b"nope", "application/octet-stream")},
            )
            assert bad.status_code == 400

            # 3. Importing a book twice produces unique filenames without overwriting.
            first = client.post(
                "/api/library/books/import",
                files={"file": ("story.txt", b"Once upon a time.", "text/plain")},
            )
            assert first.status_code == 201
            first_path = Path(first.json()["path"])
            assert first_path.is_file()
            assert first.json()["kind"] == "source"

            second = client.post(
                "/api/library/books/import",
                files={"file": ("story.txt", b"A second story.", "text/plain")},
            )
            assert second.status_code == 201
            second_path = Path(second.json()["path"])
            assert second_path.is_file()
            assert second_path != first_path
            assert first_path.read_text(encoding="utf-8") == "Once upon a time."

            # 4. Importing into a path outside configured Library roots is refused.
            outside_dir = tmp_path / "outside"
            outside_dir.mkdir()
            denied = client.post(
                "/api/library/books/import",
                files={"file": ("x.txt", b"hello", "text/plain")},
                data={"folder": str(outside_dir)},
            )
            assert denied.status_code == 403

            # 5. Deleting a book removes both the file and its adjacent sidecar.
            sidecar = first_path.with_name(f"{first_path.stem}.abogen.json")
            sidecar.write_text(json.dumps({"title": "Story"}), encoding="utf-8")
            assert sidecar.is_file()

            deleted = client.delete(
                "/api/library/books", params={"path": str(first_path)}
            )
            assert deleted.status_code == 200
            assert deleted.json()["deleted"] is True
            assert not first_path.exists()
            assert not sidecar.exists()

            # 6. Deleting a file outside Library roots is refused.
            outside_file = outside_dir / "secret.txt"
            outside_file.write_text("keep me", encoding="utf-8")
            bad_del = client.delete(
                "/api/library/books", params={"path": str(outside_file)}
            )
            assert bad_del.status_code == 403
            assert outside_file.exists()
    finally:
        runtime.close()


def test_import_library_auto_creates_default_folder_and_import_draft(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, _uploads_dir, outputs_dir = _make_runtime(tmp_path, monkeypatch)
    try:
        app = create_api_app(runtime, static_dir=tmp_path / "no_static")
        with TestClient(app) as client:
            # Import directly when no folders exist yet -> auto-creates outputs/Library.
            imp = client.post(
                "/api/library/books/import",
                files={"file": ("auto.md", b"# Hello\n\nWorld.", "text/markdown")},
            )
            assert imp.status_code == 201
            assert Path(imp.json()["folder"]) == (outputs_dir / "Library").resolve()
            assert Path(imp.json()["path"]).is_file()

            # Import a direct-text draft into Library and ensure the draft is removed.
            draft = client.post(
                "/api/drafts/text",
                json={"text": "Chapter text for library.", "title": "Saved Note"},
            )
            assert draft.status_code == 201
            draft_id = draft.json()["id"]

            imp_draft = client.post(
                "/api/library/books/import-draft",
                json={"draft_id": draft_id},
            )
            assert imp_draft.status_code == 201
            saved_path = Path(imp_draft.json()["path"])
            assert saved_path.is_file()
            assert "Chapter text for library." in saved_path.read_text(encoding="utf-8")
            assert client.get(f"/api/drafts/{draft_id}").status_code == 404

            # Import a file-backed draft into Library.
            src = tmp_path / "novel.txt"
            src.write_text("It was a bright cold day.", encoding="utf-8")
            file_draft = client.post("/api/drafts/path", json={"path": str(src)})
            assert file_draft.status_code == 201
            file_draft_id = file_draft.json()["id"]

            imp_file_draft = client.post(
                "/api/library/books/import-draft",
                json={"draft_id": file_draft_id},
            )
            assert imp_file_draft.status_code == 201
            copied_path = Path(imp_file_draft.json()["path"])
            assert copied_path.is_file()
            assert copied_path.read_text(encoding="utf-8") == "It was a bright cold day."
            assert src.exists()  # Original untouched.
    finally:
        runtime.close()


def test_listen_only_draft_id_source_path_and_zero_disk_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime, _uploads_dir, _outputs_dir = _make_runtime(tmp_path, monkeypatch)
    ephemeral_dir = tmp_path / "ephemeral_uploads"
    ephemeral_dir.mkdir()
    monkeypatch.setattr(
        "abogen.adapters.http.routers.listen_only.get_ephemeral_upload_dir",
        lambda: ephemeral_dir,
    )
    try:
        app = create_api_app(runtime, static_dir=tmp_path / "no_static")
        with TestClient(app) as client:
            # 1. draft_id now reads metadata_tags and dict chapters properly.
            draft = client.post(
                "/api/drafts/text",
                json={"text": "First sentence. Second sentence.", "title": "Draft Live"},
            )
            assert draft.status_code == 201
            draft_id = draft.json()["id"]
            by_draft = client.post(
                "/api/listen-only/sessions",
                json={"draft_id": draft_id, "auto_start": False},
            )
            assert by_draft.status_code == 201
            manifest = by_draft.json()
            assert manifest["title"] == "Draft Live"
            assert len(manifest["sentences"]) >= 1

            # 2. source_path creates RAM-only session without creating drafts.
            book = tmp_path / "book.txt"
            book.write_text("Hello live reader.", encoding="utf-8")
            by_path = client.post(
                "/api/listen-only/sessions",
                json={"source_path": str(book), "auto_start": False},
            )
            assert by_path.status_code == 201
            assert len(by_path.json()["sentences"]) >= 1

            # 3. /api/listen-only/upload parses into memory and deletes temp file immediately.
            uploaded = client.post(
                "/api/listen-only/upload",
                files={"file": ("instant.txt", b"Streaming straight from RAM.", "text/plain")},
                data={"auto_start": "false"},
            )
            assert uploaded.status_code == 201
            assert uploaded.json()["title"] == "instant"
            assert list(ephemeral_dir.iterdir()) == []

            # 4. Subtitle files are rejected for Live Read mode with 400 and cleaned up.
            srt = (
                "1\n00:00:00,000 --> 00:00:02,000\nHello subtitle.\n"
            ).encode("utf-8")
            bad_sub = client.post(
                "/api/listen-only/upload",
                files={"file": ("captions.srt", srt, "text/plain")},
                data={"auto_start": "false"},
            )
            assert bad_sub.status_code == 400
            assert list(ephemeral_dir.iterdir()) == []
    finally:
        runtime.close()


def test_activity_cancel_invokes_hook_and_stops_reader_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    from abogen.application.activity import STATE_CANCELLED
    from abogen.application.conversion_config import SaveConfig
    from abogen.application.conversion_request import ConversionRequest
    from abogen.application.events import ProgressEvent, StatusEvent
    from abogen.application.job_manager import JobStatus

    runtime, _uploads_dir, outputs_dir = _make_runtime(tmp_path, monkeypatch)
    try:
        app = create_api_app(runtime, static_dir=tmp_path / "no_static")
        with TestClient(app) as client:
            req = ConversionRequest(
                direct_text="First sentence. Second sentence.",
                save=SaveConfig(output_folder=outputs_dir),
                metadata_tags={"title": "Cancel Test"},
            )
            job = runtime.job_manager.enqueue(req)
            activity_id = f"job:{job.id}"

            # Simulate an in-flight running job.
            with runtime.job_manager._lock:
                managed = runtime.job_manager._jobs[job.id]
                managed.state.status = JobStatus.RUNNING
                managed.state.started_at = time.time()
            runtime.activity.start(
                kind="audiobook",
                title="Cancel Test",
                subtitle="Converting audiobook",
                route=f"/books/{job.id}",
                actions=["cancel", "open", "details"],
                metadata={"job_id": job.id},
                activity_id=activity_id,
            )

            hook_calls: list[bool] = []
            runtime.job_manager.register_cancel_hook(
                job.id, lambda: hook_calls.append(True)
            )

            # Cancel via Activity API.
            resp = client.post(f"/api/activity/{activity_id}/cancel")
            assert resp.status_code == 200
            assert resp.json()["cancelled"] is True
            assert hook_calls == [True]
            assert managed.state.cancel_requested is True
            assert managed.cancel_event.is_set() is True

            # Reader manifest immediately reflects cancelled and stops live polling.
            manifest_resp = client.get(f"/api/jobs/{job.id}/reader/manifest")
            assert manifest_resp.status_code == 200
            manifest = manifest_resp.json()
            assert manifest["status"] == "cancelled"
            assert manifest["is_live"] is False

            # Late progress/running ticks must not overwrite the cancelled activity.
            runtime.event_bus.publish(
                ProgressEvent(job_id=job.id, percent=55, current_chapter="Chapter 2")
            )
            runtime.event_bus.publish(StatusEvent(job_id=job.id, status="running"))
            record = runtime.activity.get(activity_id)
            assert record is not None
            assert record.state == STATE_CANCELLED
    finally:
        runtime.close()


def test_run_conversion_maps_engine_cancelled_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.conversion_config import SaveConfig
    from abogen.application.conversion_ports import ConversionCancelled
    from abogen.application.conversion_request import ConversionRequest
    from abogen.application.conversion_service import run_conversion
    from abogen.domain.enums import Language
    from abogen.tts_plugin.errors import CancelledError as EngineCancelledError

    src = tmp_path / "cancel_src.txt"
    src.write_text("Hello world. Testing cancellation.", encoding="utf-8")

    class _StubEvents:
        def __init__(self) -> None:
            self.hooks: list = []
            self.cleared = False
            self.logs: list[str] = []

        def log(self, message: str, level: str = "info") -> None:
            self.logs.append(message)

        def progress(self, pct: int, etr: str) -> None:
            return None

        def check_cancelled(self) -> None:
            return None

        def wait_if_paused(self) -> None:
            return None

        def register_cancel_hook(self, callback) -> None:
            self.hooks.append(callback)

        def clear_cancel_hooks(self) -> None:
            self.cleared = True

    def _boom(*_args, **_kwargs):
        raise EngineCancelledError("synthesis aborted")

    monkeypatch.setattr(
        "abogen.application.engines.selection.validate_model_selector",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "abogen.application.conversion_service.execute_conversion",
        _boom,
    )

    events = _StubEvents()
    req = ConversionRequest(
        source_path=src,
        save=SaveConfig(output_folder=tmp_path / "out"),
        tts_provider="kokoro",
        tts_model="kokoro-82m",
        voice="af_heart",
        language=Language.EN_US,
    )
    with pytest.raises(ConversionCancelled, match="Job cancelled"):
        run_conversion(req, events)

    assert len(events.hooks) == 1
    assert events.cleared is True


def test_clean_pdf_text_normalizes_bullets_wraps_and_headings() -> None:
    from abogen.domain.text_extractor import _clean_pdf_text

    raw_pdf = (
        "Image Processing COMP 4360 - Final Project\n"
        "1. Objective\n"
        "The final project requires you to design a non-\n"
        "trivial Digital Image Processing project.\n"
        "Your project must:\n"
        "\uf0b7\n"
        "Integrate both DIP operations and AI/ML components\n"
        "\uf0b7 Demonstrate clear problem formulation\n"
        "2.1 Example Projects\n"
        "\uf0b7 Surface Defect Detection in Industrial Materials -\n"
        "detect and classify surface irregularities\n"
        "using DIP and AI.\n"
    )
    cleaned = _clean_pdf_text(raw_pdf)
    assert "\uf0b7" not in cleaned
    assert "nontrivial" in cleaned
    assert "surface irregularities using DIP and AI." in cleaned
    # Distinct sections and bullet items stay separated by paragraph breaks.
    blocks = [b.strip() for b in cleaned.split("\n\n") if b.strip()]
    assert any(b == "1. Objective" for b in blocks)
    assert any(b == "2.1 Example Projects" for b in blocks)
    assert any(b.startswith("\u2022 Integrate both DIP operations") for b in blocks)
    assert any(b.startswith("\u2022 Demonstrate clear problem formulation") for b in blocks)
    assert any(b.startswith("\u2022 Surface Defect Detection") for b in blocks)


def test_split_chapter_into_paragraph_sentences_preserves_structure_and_skips_noise() -> None:
    from abogen.application.ephemeral_reader import (
        split_chapter_into_paragraph_sentences,
    )

    text = (
        "1. Objective\n\n"
        "Dr. Smith tested e.g. two models. The U.S. team confirmed 2.1 worked well.\n\n"
        "Your project must:\n"
        "\u2022 First bullet item.\n"
        "\u2022\n"
        "...\n"
        "\u2022 Second bullet item with \uf0b7 stray glyph."
    )
    pairs = split_chapter_into_paragraph_sentences(text)
    texts = [s for s, _ in pairs]
    assert texts[0] == "1. Objective"
    assert "Dr. Smith tested e.g. two models." in texts
    assert "The U.S. team confirmed 2.1 worked well." in texts
    assert all("\uf0b7" not in s for s in texts)
    assert all(s not in {"\u2022", "..."} for s in texts)
    # Paragraph indices advance across headings, prose, and bullets.
    para_map = {s: p for s, p in pairs}
    assert para_map["1. Objective"] < para_map["Dr. Smith tested e.g. two models."]
    assert (
        para_map["Dr. Smith tested e.g. two models."]
        == para_map["The U.S. team confirmed 2.1 worked well."]
    )
    assert para_map["Your project must:"] < para_map["\u2022 First bullet item."]
    assert (
        para_map["\u2022 First bullet item."]
        < para_map["\u2022 Second bullet item with stray glyph."]
    )


def test_polish_sentence_pcm_and_wav_encoding_safety() -> None:
    import io
    import wave

    import numpy as np

    from abogen.application.memory_audio import (
        encode_pcm_to_wav_bytes,
        polish_sentence_pcm,
    )

    rate = 24000
    raw = np.full(rate // 10, 1.5, dtype=np.float32)
    raw[10] = float("nan")
    raw[11] = float("inf")
    raw[12] = float("-inf")

    polished = polish_sentence_pcm(
        raw, rate, fade_in_ms=5.0, fade_out_ms=8.0, tail_silence_ms=120.0
    )
    assert np.isfinite(polished).all()
    assert np.max(np.abs(polished)) <= 0.999 + 1e-6
    # Raised-cosine fade starts at 0 and appends 120ms of trailing silence.
    assert abs(float(polished[0])) < 1e-5
    tail_len = int(round(rate * 0.12))
    assert polished.shape[0] == raw.shape[0] + tail_len
    assert np.all(polished[-tail_len:] == 0.0)

    wav_bytes = encode_pcm_to_wav_bytes(polished, rate)
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getsampwidth() == 2  # PCM_16
        assert wf.getframerate() == rate
        assert wf.getnframes() == polished.shape[0]


def test_prepare_sentence_text_normalizes_all_providers_and_skips_unspeakable() -> None:
    import threading
    from types import SimpleNamespace

    from abogen.application.ephemeral_reader import (
        _SessionRuntime,
        _prepare_sentence_text,
        _silent_sentence_result,
    )

    seen: list[str] = []

    class _FakeCtx:
        def normalize(self, text: str) -> str:
            seen.append(text)
            return f"NORM:{text}"

    runtime = _SessionRuntime(
        signature=("supertonic",),
        provider="supertonic",
        voice_spec="M1",
        voice_choice="M1",
        lang="en-US",
        lang_value="en-US",
        speed=1.0,
        steps=8,
        tts_model="",
        split_pattern="\n",
        device="cpu",
        kind="supertonic",
        tts_context=_FakeCtx(),
    )
    cancel = threading.Event()
    assert _prepare_sentence_text("\u2022 \uf0b7 Hello world.", runtime, cancel) == "NORM:Hello world."
    assert seen == ["Hello world."]

    assert _prepare_sentence_text("\u2022 ... --- \uf0b7", runtime, cancel) == ""
    wav_bytes, dur, words = _silent_sentence_result("supertonic")
    assert wav_bytes.startswith(b"RIFF")
    assert dur == pytest.approx(0.15, abs=0.01)
    assert words is None
    del SimpleNamespace


def test_normalization_skips_acronym_roman_numerals_and_bullets() -> None:
    from abogen.domain.normalization.kokoro_text_normalization import (
        normalize_for_pipeline,
    )

    assert normalize_for_pipeline("AI/ML") == "AI/ML."
    assert normalize_for_pipeline("ML model") == "ML model."
    assert normalize_for_pipeline("CV project") == "CV project."
    assert normalize_for_pipeline("DC power") == "DC power."
    assert normalize_for_pipeline("• First bullet") == "First bullet."
    assert normalize_for_pipeline("\uf06c First bullet") == "First bullet."
    assert normalize_for_pipeline("•") == ""
    assert normalize_for_pipeline("\uf06c.") == ""
    # Real contextual Roman numerals still convert cleanly.
    assert "four" in normalize_for_pipeline("Chapter IV").lower()
    assert "two" in normalize_for_pipeline("Part II").lower()
    assert "second" in normalize_for_pipeline("Bob Smith II arrived").lower()


def test_subtitle_parser_cleans_pua_glyphs_and_drops_bullet_only_cues() -> None:
    from abogen.domain.subtitle_parser import parse_subtitle_content

    ass = (
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,{\\an5}Your project must: \uf06c. Integrate DIP.\n"
        "Dialogue: 0,0:00:03.00,0:00:03.00,Default,,0,0,0,,{\\an5}•\n"
        "Dialogue: 0,0:00:03.10,0:00:05.00,Default,,0,0,0,,{\\an5}• Demonstrate clear methodology.\n"
    )
    cues = parse_subtitle_content(ass, ".ass")
    assert len(cues) == 2
    assert cues[0]["text"] == "Your project must: Integrate DIP."
    assert cues[1]["text"] == "Demonstrate clear methodology."
