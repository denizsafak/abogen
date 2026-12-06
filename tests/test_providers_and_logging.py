"""Tests for multi-dir TTS provider discovery/scaffolding, cover uploads, Rich logging, and WebView diagnostics."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from abogen.adapters.desktop import hosts as desktop_hosts
from abogen.adapters.desktop import launcher as desktop_launcher
from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.console_log import attach_event_bus_logger, print_startup_banner
from abogen.adapters.http.runtime import create_default_runtime
from abogen.application.events import (
    ArtifactEvent,
    ChapterEvent,
    EventBus,
    LogEvent,
    ModelDownloadEvent,
    ProgressEvent,
    StatusEvent,
)
from abogen.application.settings_service import SettingsService
from abogen.tts_plugin.plugin_manager import (
    PluginManager,
    get_plugin_manager,
    reset_plugin_manager,
)


def _make_runtime(tmp_path: Path):
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    backing: dict = {}
    rt = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=True,
        host_mode="desktop",
        auto_start_worker=False,
        register_shutdown=False,
    )
    rt.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    return rt, backing


def test_plugin_manager_discovers_user_plugins_and_records_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    user_plugins = tmp_path / "user_plugins"
    bad_dir = user_plugins / "broken_plugin"
    bad_dir.mkdir(parents=True)
    (bad_dir / "__init__.py").write_text("raise RuntimeError('broken on import')\n", encoding="utf-8")

    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path))
    monkeypatch.setattr(
        "abogen.tts_plugin.plugin_manager.get_user_plugins_dir",
        lambda: user_plugins,
    )

    mgr = PluginManager()
    mgr.discover()
    ids = {m.id for m in mgr.list_plugins()}
    assert "kokoro" in ids
    assert "supertonic" in ids
    assert mgr.get_plugin_source("kokoro") == "builtin"
    assert any(err["name"] == "broken_plugin" for err in mgr.list_load_errors())


def test_providers_api_default_and_scaffold(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    reset_plugin_manager()
    user_plugins = tmp_path / "plugins"
    monkeypatch.setattr(
        "abogen.tts_plugin.plugin_manager.get_user_plugins_dir",
        lambda: user_plugins,
    )
    monkeypatch.setattr(
        "abogen.adapters.http.routers.providers.get_user_plugins_dir",
        lambda: user_plugins,
    )

    runtime, backing = _make_runtime(tmp_path)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            r = client.get("/api/providers")
            assert r.status_code == 200
            data = r.json()
            ids = {p["id"] for p in data["providers"]}
            assert {"kokoro", "supertonic"}.issubset(ids)

            r_def = client.post(
                "/api/providers/default",
                json={"provider_id": "supertonic", "default_voice": "M2"},
            )
            assert r_def.status_code == 200
            assert r_def.json()["default_provider"] == "supertonic"
            assert backing["default_tts_provider"] == "supertonic"
            assert backing["default_voice"] == "M2"

            r_scaf = client.post(
                "/api/providers/scaffold",
                json={"id": "my_custom_tts", "name": "My Custom TTS"},
            )
            assert r_scaf.status_code == 201
            scaf_data = r_scaf.json()
            assert (user_plugins / "my_custom_tts" / "__init__.py").is_file()
            assert (user_plugins / "my_custom_tts" / "engine.py").is_file()
            custom = next(p for p in scaf_data["providers"] if p["id"] == "my_custom_tts")
            assert custom["source"] == "user"
            assert custom["voices"][0]["id"] == "default"
    finally:
        runtime.close()
        reset_plugin_manager()
        get_plugin_manager().discover()


def test_draft_cover_upload_and_serve(tmp_path: Path) -> None:
    runtime, _ = _make_runtime(tmp_path)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            draft = client.post(
                "/api/drafts/text",
                json={"text": "Chapter 1\nHello.", "title": "Cover Book"},
            ).json()
            draft_id = draft["id"]
            assert client.get(f"/api/drafts/{draft_id}/cover").status_code == 404

            r_up = client.post(
                f"/api/drafts/{draft_id}/cover",
                files={"file": ("cover.png", b"\x89PNG\r\n\x1a\nFAKE", "image/png")},
            )
            assert r_up.status_code == 200
            assert r_up.json()["cover_image_mime"] == "image/png"

            r_get = client.get(f"/api/drafts/{draft_id}/cover")
            assert r_get.status_code == 200
            assert r_get.content.startswith(b"\x89PNG")
    finally:
        runtime.close()


def test_event_bus_logger_and_startup_banner(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    bus = EventBus()
    unsub = attach_event_bus_logger(bus)
    try:
        with caplog.at_level(logging.DEBUG, logger="abogen.runtime"):
            bus.publish(StatusEvent(job_id="abcdef1234", status="running"))
            bus.publish(ChapterEvent(job_id="abcdef1234", chapter_index=0, total_chapters=2, title="Intro"))
            bus.publish(LogEvent(job_id="abcdef1234", message="Synthesizing", level="info"))
            bus.publish(ProgressEvent(job_id="abcdef1234", percent=50, etr="00:05"))
            bus.publish(ArtifactEvent(job_id="abcdef1234", kind="audio", path="/tmp/out.m4b"))
            bus.publish(ModelDownloadEvent(category="model", status="downloaded", message="ok", progress=1.0))
            bus.publish(StatusEvent(job_id="abcdef1234", status="failed", error="boom"))
            print_startup_banner(
                mode="Desktop App",
                host_shell="app",
                url="http://127.0.0.1:8000/?t=secret_should_never_show",
                device="CPU",
                providers=["Kokoro"],
                outputs_dir=tmp_path,
                settings_dir=tmp_path,
            )
    finally:
        unsub()

    info_messages = "\n".join(r.message for r in caplog.records if r.levelno >= logging.INFO)
    all_messages = "\n".join(r.message for r in caplog.records)
    assert "Job [abcdef12] started" in info_messages
    assert "failed: boom" in info_messages
    assert "chapter 1/2: Intro" not in info_messages
    assert "Synthesizing" not in info_messages
    assert "chapter 1/2: Intro" in all_messages
    assert "progress: 50%" in all_messages
    assert "saved audio -> /tmp/out.m4b" in all_messages
    assert "secret_should_never_show" not in all_messages


def test_diagnose_webview_and_clean_cli_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(desktop_hosts, "_has_module", lambda name: name == "webview")
    ok, msg = desktop_hosts.diagnose_webview_support("linux")
    assert ok is False
    assert "DISPLAY" in msg

    monkeypatch.setenv("DISPLAY", ":0")
    ok2, msg2 = desktop_hosts.diagnose_webview_support("linux")
    assert ok2 is False
    assert "abogen[desktop]" in msg2

    monkeypatch.setattr(
        desktop_hosts,
        "_has_module",
        lambda name: name in ("webview", "PyQt6.QtWebEngineWidgets", "qtpy"),
    )
    ok3, msg3 = desktop_hosts.diagnose_webview_support("linux")
    assert ok3 is True
    assert "qt" in msg3

    monkeypatch.setattr(desktop_hosts, "is_pywebview_available", lambda _p=None: False)
    rc = desktop_launcher.main(["--window", "webview"])
    assert rc == 1
    assert "Traceback" not in capsys.readouterr().err
