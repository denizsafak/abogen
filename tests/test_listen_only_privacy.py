"""Listen-Only session privacy and resource-bound tests (Task 4)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.application.ephemeral_reader import (
    EphemeralReaderManager,
    ListenOnlyLimitError,
)
from abogen.application.events import EventBus


def test_listen_only_idle_ttl_expires_and_clears_session() -> None:
    now = [0.0]
    manager = EphemeralReaderManager(
        EventBus(),
        lookahead=1,
        idle_ttl_seconds=10.0,
        clock=lambda: now[0],
    )
    session = manager.create_session(
        title="Idle test",
        chapters=[{"title": "One", "text": "Hello world."}],
        auto_start=False,
    )
    assert manager.session_count() == 1
    assert manager.get_session(session.session_id) is not None

    # Activity touches keep the session alive, but an idle gap expires it.
    now[0] = 5.0
    assert manager.get_session(session.session_id) is not None
    now[0] = 12.0
    assert manager.get_session(session.session_id) is not None
    now[0] = 23.0
    assert manager.get_session(session.session_id) is None
    assert manager.session_count() == 0


def test_listen_only_cleanup_expired_reports_closed_count() -> None:
    now = [0.0]
    manager = EphemeralReaderManager(
        EventBus(),
        idle_ttl_seconds=1.0,
        clock=lambda: now[0],
    )
    manager.create_session(
        title="A",
        chapters=[{"title": "One", "text": "One."}],
        auto_start=False,
    )
    manager.create_session(
        title="B",
        chapters=[{"title": "One", "text": "Two."}],
        auto_start=False,
    )
    now[0] = 5.0
    assert manager.cleanup_expired() == 2
    assert manager.session_count() == 0


def test_listen_only_session_count_cap() -> None:
    manager = EphemeralReaderManager(
        EventBus(),
        max_sessions=2,
        max_total_chars=1000,
    )
    first = manager.create_session(
        title="One",
        chapters=[{"title": "One", "text": "First."}],
        auto_start=False,
    )
    manager.create_session(
        title="Two",
        chapters=[{"title": "One", "text": "Second."}],
        auto_start=False,
    )
    with pytest.raises(ListenOnlyLimitError) as excinfo:
        manager.create_session(
            title="Three",
            chapters=[{"title": "One", "text": "Third."}],
            auto_start=False,
        )
    assert excinfo.value.status_code == 429

    assert manager.close_session(first.session_id) is True
    third = manager.create_session(
        title="Three",
        chapters=[{"title": "One", "text": "Third."}],
        auto_start=False,
    )
    assert manager.session_count() == 2
    assert third.session_id


def test_listen_only_total_text_cap() -> None:
    manager = EphemeralReaderManager(EventBus(), max_total_chars=12)
    with pytest.raises(ListenOnlyLimitError) as excinfo:
        manager.create_session(
            title="Too long",
            chapters=[{"title": "One", "text": "This text is over the cap."}],
            auto_start=False,
        )
    assert excinfo.value.status_code == 413

    manager.create_session(
        title="One",
        chapters=[{"title": "One", "text": "Hello there."}],
        auto_start=False,
    )
    with pytest.raises(ListenOnlyLimitError) as excinfo:
        manager.create_session(
            title="Two",
            chapters=[{"title": "Two", "text": "Hello there."}],
            auto_start=False,
        )
    assert excinfo.value.status_code == 413


def test_listen_only_http_limits_ttl_and_zero_disk_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_dir = tmp_path / "settings"
    settings_dir.mkdir()
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings_dir))
    runtime = create_default_runtime(
        db_path=settings_dir / "abogen.db",
        uploads_dir=tmp_path / "uploads",
        outputs_dir=tmp_path / "outputs",
        fs_roots=[tmp_path],
        auto_start_worker=False,
        register_shutdown=False,
    )
    now = [0.0]
    runtime.ephemeral_reader = EphemeralReaderManager(
        runtime.event_bus,
        lookahead=1,
        idle_ttl_seconds=5.0,
        max_sessions=1,
        max_total_chars=10,
        clock=lambda: now[0],
    )
    try:
        app = create_api_app(runtime, static_dir=tmp_path / "no_static")
        with TestClient(app) as client:
            too_long = client.post(
                "/api/listen-only/sessions",
                json={
                    "title": "Too long",
                    "text": "This text is longer than the cap.",
                    "auto_start": False,
                },
            )
            assert too_long.status_code == 413

            created = client.post(
                "/api/listen-only/sessions",
                json={"title": "Short", "text": "Hi.", "auto_start": False},
            )
            assert created.status_code == 201
            sid = created.json()["session_id"]

            overflow = client.post(
                "/api/listen-only/sessions",
                json={"title": "Second", "text": "Hi.", "auto_start": False},
            )
            assert overflow.status_code == 429

            now[0] = 6.0
            expired = client.get(f"/api/listen-only/sessions/{sid}")
            assert expired.status_code == 404
            assert runtime.ephemeral_reader.session_count() == 0

            assert client.delete(f"/api/listen-only/sessions/{sid}").json()["closed"] is False
            assert list(tmp_path.rglob("*.wav")) == []
            assert list(tmp_path.rglob("*.abogen.json")) == []
    finally:
        runtime.close()


def test_book_player_unload_requests_use_cookie_auth_header_and_keepalive() -> None:
    source_path = (
        Path(__file__).resolve().parent.parent
        / "frontend"
        / "src"
        / "lib"
        / "bookPlayer.tsx"
    )
    source = source_path.read_text(encoding="utf-8")
    assert "sendBeacon" not in source
    assert "X-Abogen-Client" in source
    assert 'credentials: "same-origin"' in source
    assert "keepalive: true" in source
    assert "closeListenOnlySessionBestEffort" in source
    assert 'method: "DELETE"' in source
    assert "/api/listen-only/sessions/" in source
    assert "/api/progress" in source
    # Listen-only close uses pagehide and unmount, never visibilitychange:
    # switching tabs/apps must not stop audio playback.
    listen_start = source.index("// Ephemeral SSE listener & tab-close cleanup")
    listen_end = source.index("// Auto-play active Listen Only sentence when ready")
    listen_block = source[listen_start:listen_end]
    assert 'window.addEventListener("pagehide"' in listen_block
    assert 'addEventListener("visibilitychange"' not in listen_block
    assert "onVisibility" not in listen_block
    # Explicit route/unmount cleanup closes the RAM session.
    assert "closeSession();" in listen_block

    # Progress flush still runs on pagehide and visibilitychange with the
    # keepalive cookie-auth-compatible fetch.
    progress_start = source.index("// Flush progress on pagehide / tab hide")
    progress_end = source.index("const pause = useCallback", progress_start)
    progress_block = source[progress_start:progress_end]
    assert 'window.addEventListener("pagehide"' in progress_block
    assert 'document.addEventListener("visibilitychange"' in progress_block
    assert 'keepaliveFetch("/api/progress"' in progress_block
