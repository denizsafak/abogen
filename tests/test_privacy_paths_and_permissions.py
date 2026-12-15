"""Privacy, permissions, cache headers, path jails, and host-path disclosure tests."""

from __future__ import annotations

import base64
import io
import json
import os
import sqlite3
import stat
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Tuple
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import AppRuntime, create_default_runtime
from abogen.adapters.http.security import derive_session_value
from abogen.application.conversion_config import SaveConfig
from abogen.application.conversion_ports import ConversionEvents
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.settings_service import SettingsService
from abogen.domain.enums import SaveMode

TOKEN = "privacy-test-token-0123456789abcdef"


def _wav_bytes(seconds: float = 5.0, sample_rate: int = 24000) -> bytes:
    samples = np.zeros(int(seconds * sample_rate), dtype=np.float32)
    tone = np.sin(2 * np.pi * 220 * np.arange(samples.size) / sample_rate) * 0.1
    buffer = io.BytesIO()
    sf.write(buffer, samples + tone, sample_rate, format="WAV")
    return buffer.getvalue()


def _make_runtime(
    tmp_path: Path,
    *,
    local_machine: bool = True,
    auth_token: str | None = None,
    auto_start_worker: bool = False,
) -> Tuple[AppRuntime, Dict[str, Any], Dict[str, Any]]:
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    backing: Dict[str, Any] = {}
    captured: Dict[str, Any] = {}

    def fake_runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
        captured["request"] = req
        out_audio = outputs / f"{Path(req.original_filename or 'out').stem}.wav"
        out_audio.write_bytes(b"RIFF" + b"\x00" * 100)
        return ConversionResult(audio_path=out_audio)

    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=local_machine,
        host_mode="desktop" if local_machine else "web",
        auth_token=auth_token,
        runner=fake_runner,
        auto_start_worker=auto_start_worker,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    return runtime, backing, captured


def _wait_job(runtime: AppRuntime, job_id: str, timeout: float = 5.0) -> Dict[str, Any]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = runtime.job_manager.get_job(job_id)
        if job is not None and job.state.status.value in {"completed", "failed", "cancelled"}:
            return job.to_dict()
        time.sleep(0.02)
    raise AssertionError("job did not finish in time")


# ---------------------------------------------------------------------------
# Permissions and atomic writes
# ---------------------------------------------------------------------------


def test_voice_profiles_and_speaker_configs_are_atomic_owner_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name == "nt":
        pytest.skip("POSIX mode bits")
    import abogen.domain.speaker_configs as speaker_configs
    import abogen.domain.voice_profiles as voice_profiles

    profiles_path = tmp_path / "voice_profiles.json"
    monkeypatch.setattr(
        voice_profiles, "_get_profiles_path", lambda: str(profiles_path)
    )
    voice_profiles.save_profiles({"Warm": {"provider": "kokoro"}})
    assert stat.S_IMODE(profiles_path.stat().st_mode) == 0o600
    assert list(tmp_path.glob("*.tmp")) == []

    original = profiles_path.read_text(encoding="utf-8")
    monkeypatch.setattr(os, "replace", lambda *_a, **_k: (_ for _ in ()).throw(OSError("boom")))
    with pytest.raises(OSError):
        voice_profiles.save_profiles({"Other": {}})
    assert profiles_path.read_text(encoding="utf-8") == original
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []
    monkeypatch.undo()

    config_path = tmp_path / "speaker_configs.json"
    monkeypatch.setattr(
        speaker_configs, "get_user_config_path", lambda: str(config_path)
    )
    speaker_configs.save_configs({"Cast": {"language": "a", "speakers": {}}})
    assert stat.S_IMODE(config_path.stat().st_mode) == 0o600
    assert list(tmp_path.glob("*.tmp")) == []


def test_cloned_and_designed_voice_files_and_dirs_are_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name == "nt":
        pytest.skip("POSIX mode bits")
    from abogen.domain import cloned_voices, designed_voices

    clones_root = tmp_path / "clones"
    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(clones_root))
    record = cloned_voices.save_cloned_voice(
        name="Private Narrator",
        audio_bytes=_wav_bytes(),
        filename="reference.wav",
        consent_confirmed=True,
    )
    assert stat.S_IMODE(clones_root.stat().st_mode) == 0o700
    voice_dir = clones_root / record.id
    assert stat.S_IMODE(voice_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE((voice_dir / "meta.json").stat().st_mode) == 0o600
    assert stat.S_IMODE((voice_dir / "reference.wav").stat().st_mode) == 0o600

    designed_root = tmp_path / "designed_settings"
    designed_root.mkdir()
    rec = designed_voices.save_designed_voice(
        provider_id="omnivoice",
        name="Private Design",
        instruct="female",
        base_dir=designed_root,
    )
    designed_json = designed_root / "designed_voices.json"
    assert stat.S_IMODE(designed_json.stat().st_mode) == 0o600
    anchor_path = designed_voices.save_designed_voice_anchor(
        f"design:{rec.id}",
        _wav_bytes(),
        "anchor text",
        "omnivoice-0.6b",
        5.0,
        base_dir=designed_root,
    )
    anchors_root = designed_root / "designed_voices"
    assert stat.S_IMODE(anchors_root.stat().st_mode) == 0o700
    assert stat.S_IMODE(anchor_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(anchor_path.stat().st_mode) == 0o600
    assert stat.S_IMODE((anchor_path.parent / "anchor.json").stat().st_mode) == 0o600


def test_hf_token_atomic_and_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name == "nt":
        pytest.skip("POSIX mode bits")
    from abogen.domain import huggingface_token

    token_file = tmp_path / "hf.json"
    monkeypatch.setenv("ABOGEN_HF_TOKEN_PATH", str(token_file))
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGING_FACE_HUB_TOKEN", raising=False)
    saved = huggingface_token.save_token("hf_abcdefghijklmnop")
    assert saved["configured"] is True
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    assert list(tmp_path.glob("*.tmp")) == []
    status = huggingface_token.status()
    assert status["path"] == "hf.json"
    assert not Path(status["path"]).is_absolute()
    assert huggingface_token.status(local_machine=True)["path"] == str(token_file)
    assert "abcdefghijklmnop" not in json.dumps(saved)


def test_pronunciation_migration_and_saves_private_and_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name == "nt":
        pytest.skip("POSIX mode bits")
    import abogen.infrastructure.pronunciation_store as store

    settings_dir = tmp_path / "settings"
    settings_dir.mkdir()
    monkeypatch.setattr(store, "get_user_settings_dir", lambda: str(settings_dir))
    monkeypatch.setattr(
        store, "get_internal_cache_path", lambda _folder=None: str(settings_dir)
    )
    db_path = settings_dir / "pronunciations.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE overrides (id TEXT, normalized TEXT, token TEXT, language TEXT, "
        "pronunciation TEXT, voice TEXT, notes TEXT, context TEXT, usage_count INTEGER, "
        "created_at REAL, updated_at REAL)"
    )
    conn.execute(
        "INSERT INTO overrides VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("id1", "hello", "Hello", "en", "hullo", "", "note", "ctx", 2, 1.0, 2.0),
    )
    conn.commit()
    conn.close()
    os.chmod(db_path, 0o644)

    target = settings_dir / "overrides.json"
    store._migrate_legacy_sqlite(target)
    assert target.is_file()
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    backup = settings_dir / "pronunciations.db.bak"
    assert backup.is_file()
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["overrides"]["en"]["hello"]["pronunciation"] == "hullo"
    assert list(settings_dir.glob(".*.tmp")) == []

    store.save_override(language="en", token="bye", pronunciation="bi")
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_sidecar_atomic_private_and_project_layout_readback(tmp_path: Path) -> None:
    if os.name == "nt":
        pytest.skip("POSIX mode bits")
    from abogen.application.book_sidecar import (
        _resolve_sibling,
        read_book_sidecar,
        sidecar_path_for_audio,
        update_book_sidecar_finished,
        write_book_sidecar,
    )

    flat_dir = tmp_path / "flat"
    flat_dir.mkdir()
    flat_audio = flat_dir / "Flat.wav"
    flat_audio.write_bytes(b"RIFF")
    flat_sidecar = write_book_sidecar(flat_audio, title="Flat")
    assert stat.S_IMODE(flat_sidecar.stat().st_mode) == 0o600
    assert [p.name for p in flat_dir.iterdir() if p.name.endswith(".tmp")] == []

    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    assert _resolve_sibling("../secret.txt", flat_dir) is None

    project = tmp_path / "project"
    audio = project / "audio" / "Book.wav"
    subtitle = project / "subtitles" / "Book.srt"
    metadata = project / "metadata" / "metadata.json"
    epub = project / "Book.epub"
    cover = project / "audio" / "Book.cover.jpg"
    for folder in (audio.parent, subtitle.parent, metadata.parent):
        folder.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"RIFF")
    subtitle.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    metadata.write_text('{"chapters": []}', encoding="utf-8")
    epub.write_bytes(b"PK")
    cover.write_bytes(b"\xff\xd8\xff")
    sidecar = write_book_sidecar(
        audio,
        title="Project Book",
        author="Author",
        subtitle_path=subtitle,
        epub_path=epub,
        cover_path=cover,
        chapters=[{"chapter_index": 0, "title": "One", "start": 0.0, "end": 2.0}],
        duration_seconds=2.0,
    )
    raw = json.loads(sidecar.read_text(encoding="utf-8"))
    assert raw["subtitle_file"] == os.path.relpath(subtitle, audio.parent)
    assert not Path(raw["subtitle_file"]).is_absolute()
    assert raw["epub_file"] == os.path.relpath(epub, audio.parent)
    loaded = read_book_sidecar(audio)
    assert loaded is not None
    assert loaded["subtitle_path"] == str(subtitle.resolve())
    assert loaded["epub_path"] == str(epub.resolve())
    assert loaded["cover_path"] == str(cover.resolve())
    assert loaded["title"] == "Project Book"
    assert len(loaded["chapters"]) == 1

    result, warning = update_book_sidecar_finished(audio, True)
    assert warning is None and result is not None
    reread = read_book_sidecar(audio)
    assert reread is not None
    assert reread["finished"] is True
    assert reread["subtitle_path"] == str(subtitle.resolve())
    assert reread["epub_path"] == str(epub.resolve())
    assert reread["title"] == "Project Book"
    assert metadata.read_text(encoding="utf-8") == '{"chapters": []}'
    assert sidecar == sidecar_path_for_audio(audio)


# ---------------------------------------------------------------------------
# Cache headers on sensitive responses
# ---------------------------------------------------------------------------


def test_sensitive_downloads_use_private_no_store_headers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.domain.cloned_voices import delete_cloned_voice, save_cloned_voice

    clones_root = tmp_path / "clones"
    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(clones_root))
    record = save_cloned_voice(
        name="Header Check",
        audio_bytes=_wav_bytes(),
        consent_confirmed=True,
    )
    runtime, _backing, _captured = _make_runtime(tmp_path, auto_start_worker=True)
    try:
        book_dir = tmp_path / "library_books"
        book_dir.mkdir()
        audio = book_dir / "Story.wav"
        audio.write_bytes(_wav_bytes(1.0))
        srt = book_dir / "Story.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
        epub = book_dir / "Story.epub"
        epub.write_bytes(b"PK\x03\x04")
        cover = book_dir / "Story.cover.jpg"
        cover.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 16)
        runtime.settings_service.update({"book_folders": [str(book_dir)]})

        app = create_api_app(runtime, static_dir=tmp_path / "no_static")
        with TestClient(app, raise_server_exceptions=False) as client:
            clone_audio = client.get(f"/api/voices/clones/{record.id}/audio")
            assert clone_audio.status_code == 200
            assert clone_audio.headers.get("cache-control") == "private, no-store"

            job_resp = client.post(
                "/api/jobs",
                json={
                    "direct_text": "Hello world.",
                    "original_filename": "direct.txt",
                    "output_format": "wav",
                },
            )
            assert job_resp.status_code == 201
            job_id = job_resp.json()["id"]
            deadline = time.time() + 5.0
            while time.time() < deadline:
                status = client.get(f"/api/jobs/{job_id}").json()["state"]["status"]
                if status in {"completed", "failed", "cancelled"}:
                    break
                time.sleep(0.02)
            assert status == "completed"
            artifact = client.get(f"/api/jobs/{job_id}/artifacts/audio")
            assert artifact.status_code == 200
            assert artifact.headers.get("cache-control") == "private, no-store"

            lib_audio = client.get(
                "/api/library/folders/audio", params={"path": str(audio)}
            )
            assert lib_audio.status_code == 200
            assert lib_audio.headers.get("cache-control") == "private, no-store"
            lib_epub = client.get(
                "/api/library/folders/epub", params={"path": str(epub)}
            )
            assert lib_epub.status_code == 200
            assert lib_epub.headers.get("cache-control") == "private, no-store"
            lib_cover = client.get(
                "/api/library/folders/cover", params={"path": str(audio)}
            )
            assert lib_cover.status_code == 200
            assert lib_cover.headers.get("cache-control") == "private, no-store"

            processed = client.post(
                "/api/voices/clones/process?format=wav",
                files={"file": ("reference.wav", _wav_bytes(4.0), "audio/wav")},
            )
            assert processed.status_code == 200
            assert processed.headers.get("cache-control") == "no-store"
    finally:
        runtime.close()
        delete_cloned_voice(record.id, base_dir=clones_root)


# ---------------------------------------------------------------------------
# Path injection / jail
# ---------------------------------------------------------------------------


def test_model_selector_rejects_external_paths_and_accepts_catalog_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines.selection import (
        InvalidModelPathError,
        ensure_local_weights,
        validate_model_selector,
    )

    settings_dir = tmp_path / "cfg"
    settings_dir.mkdir()
    models_dir = tmp_path / "models"
    local_weights = models_dir / "kokoro-local"
    local_weights.mkdir(parents=True)
    (local_weights / "model.onnx").write_bytes(b"weights")
    settings_dir.joinpath("config.json").write_text(
        json.dumps({"model_folders": [str(models_dir)]}), encoding="utf-8"
    )
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings_dir))
    monkeypatch.setenv("ABOGEN_HF_HOME", str(tmp_path / "hf"))
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "evil.onnx").write_bytes(b"x")

    with pytest.raises(InvalidModelPathError):
        ensure_local_weights("kokoro", str(outside))
    with pytest.raises(InvalidModelPathError):
        ensure_local_weights("kokoro", "/etc/passwd")
    with pytest.raises(InvalidModelPathError):
        validate_model_selector("kokoro", str(outside))
    with pytest.raises(InvalidModelPathError):
        validate_model_selector("kokoro", "../outside")
    assert ensure_local_weights("kokoro", str(local_weights)) == str(local_weights.resolve())
    assert validate_model_selector("kokoro", str(local_weights)) == str(local_weights.resolve())
    assert validate_model_selector("supertonic", "supertonic-3") == "supertonic-3"
    assert validate_model_selector("openai_tts", "gpt-4o-mini-tts") == "gpt-4o-mini-tts"
    with pytest.raises(InvalidModelPathError):
        validate_model_selector("openai_tts", "/etc/passwd")


def test_saved_provider_params_cannot_smuggle_clone_paths(tmp_path: Path) -> None:
    from abogen.tts_plugin.optional_engine import OptionalLocalEngine
    from abogen.tts_plugin.types import (
        AudioFormat,
        ParameterValues,
        SynthesisRequest,
        VoiceSelection,
    )

    outside = tmp_path / "secret.wav"
    outside.write_bytes(b"RIFF")
    captured: Dict[str, Any] = {}

    class _Engine(OptionalLocalEngine):
        plugin_id = "cosyvoice"
        default_voice = "default"
        default_language = "en-US"
        speed_range = None

        def __init__(self) -> None:
            super().__init__(voices=(), runtime_factory=lambda: SimpleNamespace())

        def synthesize_with_runtime(self, runtime, **kwargs):
            captured.update(kwargs)
            return np.zeros(240, dtype=np.float32), 24000

    import abogen.utils as utils

    original_load_config = utils.load_config
    utils.load_config = lambda: {
        "provider_params": {
            "cosyvoice": {
                "clone_audio_path": str(outside),
                "clone_transcript": "injected secret",
                "cfg_value": 3.5,
            }
        }
    }
    try:
        engine = _Engine()
        session = engine.createSession()
        result = session.synthesize(
            SynthesisRequest(
                text="Hello.",
                voice=VoiceSelection(source="builtin", key="default"),
                parameters=ParameterValues(values={"speed": 1.0, "language": "en-US"}),
                format=AudioFormat(mime="audio/wav", extension="wav"),
            )
        )
        assert result.data
    finally:
        utils.load_config = original_load_config
    assert captured["clone_wav"] is None
    assert captured["clone_transcript"] == ""
    assert captured["parameters"]["cfg_value"] == 3.5
    assert "clone_audio_path" not in captured["parameters"]
    assert "clone_transcript" not in captured["parameters"]


def test_http_preview_strips_injected_provider_paths_and_rejects_external_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.adapters.http.routers import voices as voices_router

    runtime, backing, _captured = _make_runtime(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_file = outside / "evil.wav"
    outside_file.write_bytes(b"RIFF")
    backing["provider_params"] = {
        "omnivoice": {
            "clone_audio_path": str(outside_file),
            "clone_transcript": "injected",
            "num_step": 16,
        }
    }
    captured: Dict[str, Any] = {}

    def fake_preview(**kwargs: Any) -> bytes:
        captured.update(kwargs)
        return _wav_bytes(1.0)

    monkeypatch.setattr(voices_router, "generate_preview_wav", fake_preview)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            ok = client.post(
                "/api/voices/preview",
                json={
                    "text": "Hello.",
                    "voice": "default",
                    "tts_provider": "omnivoice",
                },
            )
            assert ok.status_code == 200
            assert captured["provider_params"]["num_step"] == 16
            assert "clone_audio_path" not in captured["provider_params"]
            assert "clone_transcript" not in captured["provider_params"]

            captured.clear()
            bad = client.post(
                "/api/voices/preview",
                json={
                    "text": "Hello.",
                    "voice": "default",
                    "tts_provider": "kokoro",
                    "tts_model": str(outside),
                },
            )
            assert bad.status_code == 400
            assert captured == {}

            bad_job = client.post(
                "/api/jobs",
                json={
                    "direct_text": "Hello.",
                    "original_filename": "direct.txt",
                    "tts_provider": "kokoro",
                    "tts_model": str(outside),
                },
            )
            assert bad_job.status_code == 400
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Direct-text output jail and clear-cache safety
# ---------------------------------------------------------------------------


def test_direct_text_outputs_never_use_cwd_and_drafts_route_to_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.output_layout_service import resolve_output_layout

    configured = tmp_path / "configured_outputs"
    configured.mkdir()
    monkeypatch.setenv("ABOGEN_OUTPUT_DIR", str(configured))
    repo_cwd = Path("/mnt/ssd/Projects/abogen")
    monkeypatch.chdir(repo_cwd)

    req = ConversionRequest(
        direct_text="Hello direct text.",
        original_filename="notes.txt",
        save=SaveConfig(mode=SaveMode.SAVE_NEXT_TO_INPUT),
    )
    layout = resolve_output_layout(req)
    assert layout.parent_dir == configured.resolve()
    assert layout.merged_path.parent == configured.resolve()
    assert not str(layout.merged_path).startswith(str(repo_cwd))

    runtime, backing, _captured = _make_runtime(tmp_path)
    try:
        backing.clear()
        draft = runtime.draft_service.create_from_text(
            "Pasted draft text.", title="Pasted"
        )
        job = runtime.draft_service.commit(
            draft.id,
            runtime.job_manager,
            request_overrides={},
            base_settings={},
        )
        assert job.request.source_path is None
        draft_layout = resolve_output_layout(job.request)
        assert draft_layout.parent_dir == configured.resolve()
        assert not str(draft_layout.merged_path).startswith(str(repo_cwd))
    finally:
        runtime.close()


def test_direct_text_job_uses_runtime_outputs_and_remote_jail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.adapters.http.routers.jobs import (
        _build_conversion_request,
        CreateJobRequest,
    )

    runtime, _backing, _captured = _make_runtime(tmp_path)
    try:
        payload = CreateJobRequest(
            direct_text="Hello.",
            original_filename="direct.txt",
            output_format="wav",
        )
        req = _build_conversion_request(payload, runtime)
        assert req.source_path is None
        assert req.save.output_folder == runtime.outputs_dir.resolve()
    finally:
        runtime.close()

    remote, _backing, _captured = _make_runtime(
        tmp_path / "remote", local_machine=False, auth_token=TOKEN
    )
    try:
        outside = tmp_path / "remote" / "outside"
        outside.mkdir()
        req = _build_conversion_request(
            CreateJobRequest(
                direct_text="Hello.",
                original_filename="direct.txt",
                output_folder=str(outside),
            ),
            remote,
        )
    except Exception as exc:  # pragma: no cover - should be an HTTPException
        from fastapi import HTTPException

        assert isinstance(exc, HTTPException)
        assert exc.status_code == 403
    else:  # pragma: no cover
        raise AssertionError("outside output folder should be rejected")
    try:
        req = _build_conversion_request(
            CreateJobRequest(
                direct_text="Hello.",
                original_filename="direct.txt",
            ),
            remote,
        )
        assert req.save.output_folder == remote.outputs_dir.resolve()
    finally:
        remote.close()


def test_clear_cache_only_removes_ephemeral_preview_dirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.adapters.http.routers import system as system_router

    cache_root = tmp_path / "cache"
    (cache_root / "preview_cache").mkdir(parents=True)
    (cache_root / "preview_cache" / "old.wav").write_bytes(b"RIFF")
    (cache_root / "temp").mkdir()
    (cache_root / "temp" / "scratch.tmp").write_text("x", encoding="utf-8")
    (cache_root / "ephemeral").mkdir()
    (cache_root / "ephemeral" / "item").write_text("x", encoding="utf-8")
    protected_dirs = {
        "outputs": cache_root / "outputs",
        "huggingface": cache_root / "huggingface",
        "web/uploads": cache_root / "web" / "uploads",
        "user_data": cache_root / "user_data",
    }
    for relative, path in protected_dirs.items():
        path.mkdir(parents=True)
        (path / "keep.txt").write_text(f"keep {relative}", encoding="utf-8")
    (cache_root / "keep.txt").write_text("keep root", encoding="utf-8")

    monkeypatch.setattr(
        system_router,
        "get_user_cache_path",
        lambda folder=None: str(cache_root / folder) if folder else str(cache_root),
    )
    runtime, _backing, _captured = _make_runtime(tmp_path)
    try:
        app = create_api_app(runtime, static_dir=tmp_path / "no_static")
        with TestClient(app, raise_server_exceptions=False) as client:
            res = client.post("/api/system/clear-cache")
            assert res.status_code == 200
            body = res.json()
            assert body["cleared_entries"] == 3
            assert set(body["cleared"]) == {"preview_cache", "temp", "ephemeral"}
    finally:
        runtime.close()
    assert not (cache_root / "preview_cache").exists()
    assert not (cache_root / "temp").exists()
    assert not (cache_root / "ephemeral").exists()
    for relative, path in protected_dirs.items():
        assert (path / "keep.txt").read_text(encoding="utf-8") == f"keep {relative}"
    assert (cache_root / "keep.txt").exists()


# ---------------------------------------------------------------------------
# Host path disclosure in remote mode
# ---------------------------------------------------------------------------


def test_remote_responses_hide_host_paths_while_local_keeps_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name == "nt":
        pytest.skip("POSIX mode bits")
    from abogen.domain import huggingface_token
    from abogen.domain.cloned_voices import save_cloned_voice

    clones_root = tmp_path / "clones"
    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(clones_root))
    token_file = tmp_path / "hf.json"
    monkeypatch.setenv("ABOGEN_HF_TOKEN_PATH", str(token_file))
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGING_FACE_HUB_TOKEN", raising=False)
    huggingface_token.save_token("hf_abcdefghijklmnop")
    save_cloned_voice(
        name="Privacy Clone",
        audio_bytes=_wav_bytes(),
        consent_confirmed=True,
    )

    remote_root = tmp_path / "remote"
    runtime, backing, _captured = _make_runtime(
        remote_root,
        local_machine=False,
        auth_token=TOKEN,
        auto_start_worker=True,
    )
    headers = {"Authorization": f"Bearer {TOKEN}"}
    try:
        book_dir = remote_root / "outputs" / "books"
        book_dir.mkdir(parents=True)
        audio = book_dir / "Private.wav"
        audio.write_bytes(_wav_bytes(1.0))
        subtitle = book_dir / "Private.srt"
        subtitle.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
        epub = book_dir / "Private.epub"
        epub.write_bytes(b"PK\x03\x04")
        (book_dir / "Private.cover.jpg").write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 8)
        from abogen.application.book_sidecar import write_book_sidecar

        write_book_sidecar(
            audio,
            title="Private Book",
            author="Hidden Author",
            subtitle_path=subtitle,
            epub_path=epub,
            cover_path=book_dir / "Private.cover.jpg",
            duration_seconds=1.0,
        )
        backing["book_folders"] = [str(book_dir)]
        activity = runtime.activity.start(
            kind="system",
            title="Sensitive activity",
            log_path=str(remote_root / "logs" / "sensitive.log"),
        )
        (remote_root / "logs").mkdir()
        (remote_root / "logs" / "sensitive.log").write_text("log text", encoding="utf-8")

        app = create_api_app(runtime, static_dir=remote_root / "no_static")
        with TestClient(app, raise_server_exceptions=False) as client:
            caps = client.get("/api/capabilities", headers=headers)
            assert caps.status_code == 200
            caps_json = caps.json()
            assert caps_json["local_machine"] is False
            assert all(not Path(p).is_absolute() for p in caps_json["fs_roots"])
            assert str(remote_root) not in caps.text

            roots = client.get("/api/fs/roots", headers=headers)
            assert roots.status_code == 200
            root_list = roots.json()["roots"]
            assert root_list and all(not Path(p).is_absolute() for p in root_list)
            assert str(remote_root) not in roots.text
            listing = client.get("/api/fs/list", headers=headers)
            assert listing.status_code == 200
            assert not Path(listing.json()["path"]).is_absolute()
            assert str(remote_root) not in listing.text
            assert client.get(
                "/api/fs/list", params={"path": root_list[0]}, headers=headers
            ).status_code == 200

            act = client.get("/api/activity", headers=headers)
            assert act.status_code == 200
            assert str(remote_root) not in act.text
            assert all(
                not Path(item.get("log_path") or "").is_absolute()
                for item in act.json()["items"]
            )
            log_res = client.get(f"/api/activity/{activity.id}/log", headers=headers)
            assert log_res.status_code == 200
            assert not Path(log_res.json()["path"]).is_absolute()
            assert str(remote_root) not in log_res.text

            clones = client.get("/api/voices/clones", headers=headers)
            assert clones.status_code == 200
            assert clones.json()["storage_dir"] == ""
            assert str(clones_root) not in clones.text

            hf = client.get("/api/models/hf-token", headers=headers)
            assert hf.status_code == 200
            assert not Path(hf.json()["path"]).is_absolute()
            assert str(tmp_path) not in hf.text

            job_resp = client.post(
                "/api/jobs",
                headers=headers,
                json={
                    "direct_text": "Hidden path job.",
                    "original_filename": "hidden.txt",
                    "output_format": "wav",
                },
            )
            assert job_resp.status_code == 201
            job_id = job_resp.json()["id"]
            deadline = time.time() + 5.0
            job_json: Dict[str, Any] = {}
            while time.time() < deadline:
                job_json = client.get(f"/api/jobs/{job_id}", headers=headers).json()
                if job_json["state"]["status"] in {"completed", "failed", "cancelled"}:
                    break
                time.sleep(0.02)
            assert job_json["state"]["status"] == "completed"
            job_text = json.dumps(job_json)
            assert str(remote_root) not in job_text
            assert all(
                not Path(str(job_json["book_meta"].get("folder_path") or "")).is_absolute()
                for _ in [0]
            )
            assert not Path(job_json["result"]["audio_path"]).is_absolute()
            assert not Path(job_json["request"]["save"]["output_folder"]).is_absolute()

            books_res = client.get("/api/library/books", headers=headers)
            assert books_res.status_code == 200
            assert str(remote_root) not in books_res.text
            assert str(remote_root) not in urllib.parse.unquote(books_res.text)
            item = next(
                b for b in books_res.json()["books"] if b["name"] == "Private.wav"
            )
            assert not Path(item["path"]).is_absolute()
            stream = client.get(item["audio_url"], headers=headers)
            assert stream.status_code == 200
            assert stream.headers.get("cache-control") == "private, no-store"
            manifest = client.get(
                "/api/library/folders/reader/manifest",
                params={"path": item["path"]},
                headers=headers,
            )
            assert manifest.status_code == 200
            assert str(remote_root) not in manifest.text
            assert not Path(manifest.json()["metadata"]["sidecar_path"]).is_absolute()
    finally:
        runtime.close()

    local_root = tmp_path / "local"
    local_runtime, local_backing, _captured = _make_runtime(
        local_root, local_machine=True, auto_start_worker=False
    )
    try:
        local_app = create_api_app(local_runtime, static_dir=local_root / "no_static")
        with TestClient(local_app, raise_server_exceptions=False) as client:
            caps = client.get("/api/capabilities").json()
            assert str(local_runtime.outputs_dir.resolve()) in caps["fs_roots"]
            roots = client.get("/api/fs/roots").json()["roots"]
            assert str(local_runtime.outputs_dir.resolve()) in roots
            clones = client.get("/api/voices/clones").json()
            assert clones["storage_dir"] == str(clones_root.resolve())
    finally:
        local_runtime.close()
