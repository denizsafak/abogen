"""Tests for multi-dir TTS provider discovery/scaffolding, cover uploads, Rich logging."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from abogen.adapters.http import launcher as desktop_launcher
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
            assert r_def.json()["tts_provider"] == "supertonic"
            assert backing["tts_provider"] == "supertonic"
            assert backing["voice"] == "M2"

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


class _StubPluginManager:
    """Plugin manager double for one isolated engine plugin."""

    def __init__(self, plugin_id: str, module, path: Path) -> None:
        self._plugin_id = plugin_id
        self._module = module
        self._path = path
        self.manifest = SimpleNamespace(
            id=plugin_id,
            name="Isolated Engine",
            version="1.0.0",
            description="Installed in its own runtime",
            author="Test",
            capabilities=("voice_list",),
            requires=None,
            voices=(),
            engine=SimpleNamespace(parameters=()),
        )

    def list_plugins(self):
        return [self.manifest]

    def get_plugin_source(self, plugin_id: str) -> str:
        return "builtin"

    def get_plugin(self, plugin_id: str):
        return {"module": self._module}

    def get_plugin_path(self, plugin_id: str) -> str:
        return str(self._path)

    def list_load_errors(self):
        return []


def _stub_engine_entry(
    *,
    ready_count: int = 0,
    runtime_installed: bool = True,
    enabled: bool = True,
    variants: list | None = None,
) -> dict:
    variant_list = variants
    if variant_list is None:
        variant_list = [
            {
                "id": "qwen3-tts-1.7b-customvoice",
                "name": "CustomVoice",
                "capabilities": ["preset_voices"],
                "installed": ready_count > 0,
                "ready": ready_count > 0,
                "state": "installed" if ready_count > 0 else "not_installed",
                "size_label": "4.5 GB",
                "is_default": True,
            }
        ]
    return {
        "id": "qwen3_tts",
        "enabled": enabled,
        "ready_count": ready_count,
        "variants": variant_list,
        "capabilities": ["preset_voices", "voice_cloning"],
        "active_variant": variant_list[0]["id"],
        "runtime": {"installed": runtime_installed, "state": "installed"},
    }


def _build_payload_for_isolated_engine(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    host_available: bool,
    engine_entry: dict,
):
    from abogen.adapters.http.routers import providers as providers_router

    module = SimpleNamespace(is_available=lambda: host_available)
    plugin_path = tmp_path / "plugins"
    plugin_path.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        providers_router,
        "get_plugin_manager",
        lambda: _StubPluginManager("qwen3_tts", module, plugin_path),
    )
    runtime = SimpleNamespace(
        settings_service=SimpleNamespace(get_all=lambda: {}),
        engine_service=SimpleNamespace(
            catalog=lambda: {"engines": [engine_entry]}
        ),
    )
    payload = providers_router.build_providers_payload(runtime)
    return next(item for item in payload["providers"] if item["id"] == "qwen3_tts")


def test_isolated_engine_with_installed_runtime_is_available(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The host cannot import the engine (isolated venv), so is_available()
    # reports False even though its runtime is installed and usable.
    entry = _build_payload_for_isolated_engine(
        monkeypatch,
        tmp_path,
        host_available=False,
        engine_entry=_stub_engine_entry(runtime_installed=True, ready_count=0),
    )

    assert entry["available"] is True
    assert entry["enabled"] is True


def test_isolated_engine_without_runtime_or_weights_is_unavailable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    entry = _build_payload_for_isolated_engine(
        monkeypatch,
        tmp_path,
        host_available=False,
        engine_entry=_stub_engine_entry(runtime_installed=False, ready_count=0),
    )

    assert entry["available"] is False
    assert entry["enabled"] is False


def test_ready_variants_publish_installed_capabilities(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    variants = [
        {
            "id": "qwen3-tts-1.7b-customvoice",
            "name": "CustomVoice",
            "capabilities": ["preset_voices"],
            "installed": True,
            "ready": True,
            "state": "installed",
            "size_label": "4.5 GB",
            "is_default": True,
        },
        {
            "id": "qwen3-tts-1.7b-base",
            "name": "Base",
            "capabilities": ["voice_cloning"],
            "installed": True,
            "ready": True,
            "state": "installed",
            "size_label": "4.5 GB",
            "is_default": False,
        },
        {
            "id": "qwen3-tts-1.7b-voicedesign",
            "name": "VoiceDesign",
            "capabilities": ["voice_design"],
            "installed": False,
            "ready": False,
            "state": "not_installed",
            "size_label": "4.5 GB",
            "is_default": False,
        },
    ]
    entry = _build_payload_for_isolated_engine(
        monkeypatch,
        tmp_path,
        host_available=False,
        engine_entry=_stub_engine_entry(
            runtime_installed=True, ready_count=2, variants=variants
        ),
    )

    assert entry["available"] is True
    assert entry["enabled"] is True
    assert entry["installed_capabilities"] == ["preset_voices", "voice_cloning"]
    # VoiceDesign is not installed, so its capability must stay out of the
    # ready list even though the engine family supports it.
    assert "voice_design" not in entry["installed_capabilities"]
    assert entry["all_capabilities"] == ["preset_voices", "voice_cloning"]
    assert entry["active_capabilities"] == ["preset_voices"]
    assert "voice_cloning" in entry["capabilities"]
    assert "voice_design" not in entry["capabilities"]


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


def test_removed_window_option_exits_cleanly(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        desktop_launcher.main(["--window", "webview"])
    assert "Traceback" not in capsys.readouterr().err
