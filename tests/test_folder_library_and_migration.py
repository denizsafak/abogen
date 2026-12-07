"""Tests for privacy-first dynamic folder library scanning (Task B2)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.application.book_folders import scan_book_folders_detailed
from abogen.application.book_sidecar import write_book_sidecar


def test_scan_book_folders_handles_missing_malformed_and_large_dirs(tmp_path: Path) -> None:
    valid_dir = tmp_path / "books"
    valid_dir.mkdir()
    audio = valid_dir / "MyNovel.wav"
    audio.write_bytes(b"RIFF")
    write_book_sidecar(
        audio,
        title="My Novel",
        author="Alice Author",
        progress={"position_seconds": 42.5, "duration_seconds": 120.0, "percent": 35.4},
    )

    broken_audio = valid_dir / "MalformedSidecar.wav"
    broken_audio.write_bytes(b"RIFF")
    (valid_dir / "MalformedSidecar.wav.abogen.json").write_text("{bad json", encoding="utf-8")

    missing_dir = tmp_path / "does_not_exist"

    result = scan_book_folders_detailed(
        [str(valid_dir), str(missing_dir)],
        max_files_per_folder=1,
    )
    assert len(result.folder_statuses) == 2
    assert result.folder_statuses[0].truncated is True
    assert result.folder_statuses[1].exists is False
    assert result.folder_statuses[1].error

    # Full limit shows both items cleanly and preserves valid sidecar progress
    full_result = scan_book_folders_detailed([str(valid_dir)])
    assert len(full_result.books) == 2
    novel_item = next(i for i in full_result.books if i.path == str(audio))
    assert novel_item.progress is not None
    assert novel_item.progress["position_seconds"] == 42.5


def test_runtime_persists_zero_library_books_to_app_storage(tmp_path: Path, monkeypatch) -> None:
    settings_dir = tmp_path / "app_settings"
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
    try:
        app = create_api_app(rt, static_dir=tmp_path / "no_static")
        with TestClient(app) as client:
            draft_res = client.post(
                "/api/drafts/text",
                json={"text": "Secret manuscript text.", "title": "Secret"},
            )
            assert draft_res.status_code == 201
            # Zero draft metadata files or book DB files written to settings_dir
            assert not (settings_dir / "abogen.db").exists()
            assert not (settings_dir / "drafts").exists()

            lib_res = client.get("/api/library/books")
            assert lib_res.status_code == 200
            payload = lib_res.json()
            assert payload["books"] == []
            assert "folder_statuses" in payload
            assert "migration_report" not in payload
    finally:
        rt.close()
