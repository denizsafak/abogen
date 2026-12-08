"""Tests for marking Library books as finished in their .abogen.json sidecar (Task C2)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.application.book_folders import scan_book_folders_detailed
from abogen.application.book_sidecar import (
    read_book_sidecar,
    sidecar_path_for_audio,
    update_book_sidecar_finished,
    write_book_sidecar,
)


def _make_audio(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF")
    return path


def test_finished_mark_preserves_existing_sidecar_data(tmp_path: Path) -> None:
    audio = _make_audio(tmp_path / "Novel.wav")
    write_book_sidecar(
        audio,
        title="The Novel",
        author="An Author",
        duration_seconds=3600.0,
        progress={"position_seconds": 600.0, "duration_seconds": 3600.0},
        chapters=[{"title": "Chapter 1", "start": 0.0, "end": 600.0}],
    )

    result, warning = update_book_sidecar_finished(audio, True)
    assert warning is None
    assert result is not None and result["finished"] is True and result["finished_at"]

    data = json.loads(sidecar_path_for_audio(audio).read_text(encoding="utf-8"))
    assert data["title"] == "The Novel"
    assert data["author"] == "An Author"
    assert data["duration_seconds"] == 3600.0
    assert data["chapters"][0]["title"] == "Chapter 1"
    assert data["progress"]["position_seconds"] == 600.0
    assert data["finished"] is True

    # Rewriting the sidecar (as conversion completion does) keeps the mark.
    write_book_sidecar(audio, title="The Novel", author="An Author", duration_seconds=3600.0)
    reread = read_book_sidecar(audio)
    assert reread is not None and reread["finished"] is True

    # Unmarking clears the timestamp but keeps everything else.
    result, warning = update_book_sidecar_finished(audio, False)
    assert warning is None
    assert result == {"finished": False, "finished_at": None}
    reread = read_book_sidecar(audio)
    assert reread is not None
    assert reread["finished"] is False and reread["finished_at"] is None
    assert reread["title"] == "The Novel"
    assert reread["progress"]["position_seconds"] == 600.0


def test_finished_mark_creates_sidecar_and_refuses_malformed(tmp_path: Path) -> None:
    audio = _make_audio(tmp_path / "Standalone.wav")
    result, warning = update_book_sidecar_finished(audio, True, fallback_meta={"title": "Standalone"})
    assert warning is None and result is not None and result["finished"] is True
    data = read_book_sidecar(audio)
    assert data is not None and data["title"] == "Standalone" and data["finished"] is True

    broken = _make_audio(tmp_path / "Broken.wav")
    sidecar = sidecar_path_for_audio(broken)
    sidecar.write_text("{bad json", encoding="utf-8")
    result, warning = update_book_sidecar_finished(broken, True)
    assert result is None and warning
    # Malformed user data is never overwritten.
    assert sidecar.read_text(encoding="utf-8") == "{bad json"


def test_scan_surfaces_finished_for_audiobook_and_source(tmp_path: Path) -> None:
    audio = _make_audio(tmp_path / "books" / "Novel.wav")
    update_book_sidecar_finished(audio, True, fallback_meta={"title": "Novel"})

    epub = tmp_path / "books" / "PaperBook.epub"
    epub.parent.mkdir(parents=True, exist_ok=True)
    epub.write_bytes(b"PK")
    update_book_sidecar_finished(epub, True, fallback_meta={"title": "PaperBook"})

    plain = _make_audio(tmp_path / "books" / "Unfinished.wav")

    scan = scan_book_folders_detailed([str(tmp_path / "books")])
    by_name = {item.name: item for item in scan.books}
    assert by_name["Novel.wav"].finished is True
    assert by_name["Novel.wav"].finished_at
    assert by_name["PaperBook.epub"].finished is True
    assert by_name["Unfinished.wav"].finished is False


def test_finished_http_endpoint_round_trip(tmp_path: Path, monkeypatch) -> None:
    config_dir = tmp_path / "cfg"
    config_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ABOGEN_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_dir))
    # The session settings dir is shared across tests (see conftest), so the
    # previous book_folders value is restored in the finally block below.

    book_dir = tmp_path / "Audiobooks"
    audio = _make_audio(book_dir / "Odyssey.wav")
    write_book_sidecar(audio, title="The Odyssey", author="Homer")

    runtime = create_default_runtime(
        db_path=tmp_path / "data" / "abogen.sqlite3",
        uploads_dir=tmp_path / "uploads",
        outputs_dir=tmp_path / "outputs",
        fs_roots=[tmp_path],
        auto_start_worker=False,
        register_shutdown=False,
    )
    previous_folders = runtime.settings_service.get_all().get("book_folders") or []
    runtime.settings_service.update({"book_folders": [str(book_dir)]})
    try:
        app = create_api_app(runtime, static_dir=tmp_path / "no_static")
        with TestClient(app) as client:
            res = client.put(
                "/api/library/books/finished",
                json={"path": str(audio), "finished": True},
            )
            assert res.status_code == 200
            body = res.json()
            assert body["finished"] is True and body["finished_at"]

            books_res = client.get("/api/library/books")
            assert books_res.status_code == 200
            item = next(b for b in books_res.json()["books"] if b["name"] == "Odyssey.wav")
            assert item["finished"] is True

            # Outside the configured folders the mark is refused.
            outside = _make_audio(tmp_path / "elsewhere" / "Nope.wav")
            denied = client.put(
                "/api/library/books/finished",
                json={"path": str(outside), "finished": True},
            )
            assert denied.status_code == 403

            sidecar = read_book_sidecar(audio)
            assert sidecar is not None and sidecar["title"] == "The Odyssey"
    finally:
        runtime.settings_service.update({"book_folders": previous_folders})
        runtime.close()
