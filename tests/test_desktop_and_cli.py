"""Tests for Phase 5: DesktopHost shells, launcher, unified CLI, security next redirect, and build guard."""

from __future__ import annotations

import logging
import sys
import threading
import types
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, List, Optional

import pytest
from fastapi.testclient import TestClient

import build_pypi
from abogen.adapters.cli.main import main as cli_main
from abogen.adapters.desktop import hosts as desktop_hosts
from abogen.adapters.desktop import launcher as desktop_launcher
from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.adapters.http.server import ScrubTokenAccessFilter
from abogen.application.conversion_result import ConversionResult
from abogen.domain.enums import Language, OutputFormat, SaveMode, SubtitleFormat, SubtitleMode


def _make_runtime(tmp_path: Path, *, auth_token: str | None = "secret-token"):
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    return create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=True,
        host_mode="desktop",
        auth_token=auth_token,
        auto_start_worker=False,
        register_shutdown=False,
    )


def test_security_middleware_next_redirect_sanitization(tmp_path: Path) -> None:
    runtime = _make_runtime(tmp_path, auth_token="launch-secret")
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            r_valid = client.get("/?t=launch-secret&next=/studio/draft-1", follow_redirects=False)
            assert r_valid.status_code == 303
            assert r_valid.headers["location"] == "/studio/draft-1"
            assert "abogen_session" in r_valid.cookies

            for unsafe in ("//evil.example/steal", "https://evil.example", "/\\evil.example", "relative/path"):
                r_unsafe = client.get(
                    "/",
                    params={"t": "launch-secret", "next": unsafe},
                    follow_redirects=False,
                )
                assert r_unsafe.status_code == 303
                assert r_unsafe.headers["location"] == "/"
    finally:
        runtime.close()


def test_scrub_token_access_filter_redacts_question_and_ampersand() -> None:
    flt = ScrubTokenAccessFilter()
    rec1 = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, 'GET /?t=supersecret&next=/ HTTP/1.1', None, None)
    flt.filter(rec1)
    assert "supersecret" not in rec1.msg
    assert "?t=<redacted>" in rec1.msg

    rec2 = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, "%s %s", ("GET", "/?foo=1&t=anothersecret"), None)
    flt.filter(rec2)
    assert "anothersecret" not in str(rec2.args)
    assert "&t=<redacted>" in str(rec2.args)


def test_find_free_port_and_launch_url() -> None:
    port = desktop_launcher.find_free_port("127.0.0.1")
    assert 1024 <= port <= 65535
    url = desktop_launcher.build_launch_url("127.0.0.1", port, "tok+1", "/studio/d1")
    assert url == f"http://127.0.0.1:{port}/?t=tok%2B1&next=/studio/d1"


def test_find_chromium_binary_cross_platform(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake_bin = tmp_path / "chromium"
    fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(
        desktop_hosts.shutil,
        "which",
        lambda exe: str(fake_bin) if exe == "chromium" else None,
    )
    assert desktop_hosts.find_chromium_binary("Linux") == str(fake_bin)

    monkeypatch.setattr(desktop_hosts.shutil, "which", lambda _exe: None)
    assert desktop_hosts.find_chromium_binary("Linux") is None


def test_select_desktop_host_preferences(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ABOGEN_DESKTOP_HOST", raising=False)

    # Linux auto defaults to BrowserAppHost (never silently crashes into pywebview)
    monkeypatch.setattr(desktop_hosts, "is_pywebview_available", lambda _p=None: True)
    host_linux = desktop_hosts.select_desktop_host("auto", open_browser=False, platform_name="linux")
    assert isinstance(host_linux, desktop_hosts.BrowserAppHost)

    # Windows/macOS auto selects PyWebViewHost when available
    host_win = desktop_hosts.select_desktop_host("auto", platform_name="win32")
    assert isinstance(host_win, desktop_hosts.PyWebViewHost)

    host_app = desktop_hosts.select_desktop_host("app", open_browser=False)
    assert isinstance(host_app, desktop_hosts.BrowserAppHost)

    host_browser = desktop_hosts.select_desktop_host("browser", open_browser=False)
    assert isinstance(host_browser, desktop_hosts.BrowserAppHost)
    assert host_browser.host_name == "browser"

    monkeypatch.setattr(desktop_hosts, "is_pywebview_available", lambda _p=None: False)
    with pytest.raises(RuntimeError, match="abogen\\[desktop\\]"):
        desktop_hosts.select_desktop_host("webview", platform_name="linux")

    with pytest.raises(ValueError, match="Invalid desktop host preference"):
        desktop_hosts.select_desktop_host("unknown-host")


def test_pywebview_host_wiring_with_mocked_module(monkeypatch: pytest.MonkeyPatch) -> None:
    created: dict[str, Any] = {}

    class FakeEvent:
        def __init__(self) -> None:
            self.handlers: List[Callable[..., Any]] = []

        def __iadd__(self, fn: Callable[..., Any]):
            self.handlers.append(fn)
            return self

    class FakeWindow:
        def __init__(self, title: str, url: str, **kwargs: Any) -> None:
            self.title = title
            self.url = url
            self.kwargs = kwargs
            self.events = types.SimpleNamespace(loaded=FakeEvent(), closing=FakeEvent())
            self.evaluated: List[str] = []
            self.confirm_answer = False
            self.destroyed = False

        def evaluate_js(self, script: str) -> None:
            self.evaluated.append(script)

        def create_confirmation_dialog(self, _title: str, _msg: str) -> bool:
            return self.confirm_answer

        def create_file_dialog(self, dialog_type: Any, **kwargs: Any):
            created["dialog_call"] = (dialog_type, kwargs)
            return ["/tmp/book.epub"]

        def destroy(self) -> None:
            self.destroyed = True

    class FakeWebviewModule(types.ModuleType):
        class FileDialog:
            OPEN = 10
            FOLDER = 20

        @staticmethod
        def create_window(title: str, url: str, **kwargs: Any) -> FakeWindow:
            win = FakeWindow(title, url, **kwargs)
            created["window"] = win
            return win

        @staticmethod
        def start(debug: bool = False) -> None:
            created["started_debug"] = debug
            win: FakeWindow = created["window"]
            for h in win.events.loaded.handlers:
                h()
            closing_handler = win.events.closing.handlers[0]
            created["closing_while_busy_declined"] = closing_handler()
            win.confirm_answer = True
            created["closing_while_busy_confirmed"] = closing_handler()

    fake_mod = FakeWebviewModule("webview")
    monkeypatch.setitem(sys.modules, "webview", fake_mod)

    closed_flag = {"called": False}
    host = desktop_hosts.PyWebViewHost()
    shutdown_ev = threading.Event()
    host.start(
        "http://127.0.0.1:1234/?t=abc",
        title="abogen",
        has_active_jobs=lambda: True,
        shutdown_event=shutdown_ev,
        on_close=lambda: closed_flag.__setitem__("called", True),
    )

    win = created["window"]
    assert win.title == "abogen"
    assert "__ABOGEN_BRIDGE__" in win.evaluated[0]
    assert created["closing_while_busy_declined"] is False
    assert created["closing_while_busy_confirmed"] is True
    assert closed_flag["called"] is True

    js_api = win.kwargs["js_api"]
    assert js_api.pick_files(multiple=True, accept=[".epub"]) == ["/tmp/book.epub"]
    assert js_api.pick_folder() == "/tmp/book.epub"


def test_launch_desktop_with_stub_host_and_initial_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    sample_txt = tmp_path / "chapter1.txt"
    sample_txt.write_text("Chapter 1\nHello single core desktop world.", encoding="utf-8")

    shutdown_called = {"count": 0}
    monkeypatch.setattr(
        desktop_launcher.abogen_shutdown,
        "request_shutdown",
        lambda: shutdown_called.__setitem__("count", shutdown_called["count"] + 1),
    )

    runtime = _make_runtime(tmp_path, auth_token="desk-token")
    observed: dict[str, Any] = {}

    class StubDesktopHost:
        host_name = "stub"

        def start(
            self,
            url: str,
            *,
            title: str,
            has_active_jobs: Callable[[], bool],
            shutdown_event: threading.Event,
            on_close: Optional[Callable[[], None]] = None,
        ) -> None:
            observed["url"] = url
            observed["title"] = title
            observed["active"] = has_active_jobs()
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            base_url = url.split("/?")[0]
            with opener.open(f"{base_url}/api/health", timeout=2.0) as resp:
                observed["health_status"] = resp.status
            # Follow token-to-cookie exchange redirect to verify initial draft target
            with opener.open(url, timeout=2.0) as resp:
                observed["final_url"] = resp.geturl()
            shutdown_event.set()
            if on_close:
                on_close()

        def close(self) -> None:
            pass

    rc = desktop_launcher.launch_desktop(
        files=[str(sample_txt)],
        desktop_host=StubDesktopHost(),
        runtime=runtime,
    )
    runtime.close()

    assert rc == 0
    assert observed["title"] == "abogen"
    assert observed["active"] is False
    assert observed["health_status"] == 200
    assert "&next=/studio/" in observed["url"]
    assert "/studio/" in observed["final_url"]
    assert shutdown_called["count"] == 1


def test_cli_convert_builds_request_and_handles_failures(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    book = tmp_path / "sample.txt"
    book.write_text("Hello world.", encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    captured: dict[str, Any] = {}

    def fake_run(req, events):
        captured["req"] = req
        events.progress(100, "00:00:00")
        out_file = out_dir / "sample.mp3"
        out_file.write_bytes(b"ID3")
        return ConversionResult(audio_path=out_file)

    monkeypatch.setattr("abogen.adapters.cli.main.run_conversion", fake_run)
    rc = cli_main(
        [
            "convert",
            str(book),
            "--provider",
            "kokoro",
            "--voice",
            "af_bella",
            "--language",
            "en-US",
            "--format",
            "mp3",
            "--speed",
            "1.25",
            "--subtitle-mode",
            "Sentence",
            "--subtitle-format",
            "vtt",
            "--output-dir",
            str(out_dir),
            "--no-gpu",
        ]
    )
    assert rc == 0
    req = captured["req"]
    assert req.source_path == book.resolve()
    assert req.language == Language.EN_US
    assert req.voice == "af_bella"
    assert req.speed == 1.25
    assert req.use_gpu is False
    assert req.output_format == OutputFormat.MP3
    assert req.subtitle.mode == SubtitleMode.SENTENCE
    assert req.subtitle.format == SubtitleFormat.VTT
    assert req.save.mode == SaveMode.CUSTOM_FOLDER
    assert req.save.output_folder == out_dir.resolve()
    assert "Audio:" in capsys.readouterr().out

    rc_missing = cli_main(["convert", str(tmp_path / "missing.txt")])
    assert rc_missing == 1


def test_cli_models_status(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    class FakeModelManager:
        def __init__(self, _bus) -> None:
            pass

        def get_status(self):
            from abogen.application.model_manager import ModelItemStatus, ModelsStatusSummary

            return ModelsStatusSummary(
                kokoro_model=[ModelItemStatus(id="kokoro-v1_0.pth", category="model", label="kokoro", installed=True)],
                kokoro_voices=[ModelItemStatus(id="af_heart", category="voice", label="af_heart", installed=False)],
                spacy_models=[],
            )

    monkeypatch.setattr("abogen.adapters.cli.main.ModelManager", FakeModelManager)
    rc = cli_main(["models", "status", "--json"])
    assert rc == 0
    out = capsys.readouterr().out
    assert '"all_installed": false' in out


def test_build_pypi_frontend_bundle_and_wheel_guards(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()

    # Missing compiled static bundle must fail loudly
    with pytest.raises(RuntimeError, match="Compiled frontend assets missing"):
        build_pypi.ensure_frontend_bundle(repo, skip_build=True)

    static = repo / "abogen" / "adapters" / "http" / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<html></html>", encoding="utf-8")
    assert build_pypi.ensure_frontend_bundle(repo, skip_build=True) == static

    bad_whl = tmp_path / "bad.whl"
    with zipfile.ZipFile(bad_whl, "w") as zf:
        zf.writestr("abogen/__init__.py", "")
    with pytest.raises(RuntimeError, match="missing required files"):
        build_pypi.verify_wheel_contents(bad_whl)

    good_whl = tmp_path / "good.whl"
    with zipfile.ZipFile(good_whl, "w") as zf:
        zf.writestr("abogen/adapters/http/static/index.html", "<html></html>")
        zf.writestr("plugins/kokoro/engine.py", "# ok")
    build_pypi.verify_wheel_contents(good_whl)


def test_pyproject_entrypoints_and_optional_extras() -> None:
    import tomllib

    pyproject_path = Path(__file__).resolve().parent.parent / "pyproject.toml"
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))

    gui_scripts = data["project"]["gui-scripts"]
    scripts = data["project"]["scripts"]
    deps = data["project"]["dependencies"]
    extras = data["project"]["optional-dependencies"]

    assert gui_scripts["abogen"] == "abogen.adapters.desktop.launcher:main"
    assert scripts["abogen-cli"] == "abogen.adapters.cli.main:main"
    assert scripts["abogen-web"] == "abogen.adapters.http.server:main"
    assert scripts["abogen-pyqt"] == "abogen.pyqt.main:main"

    assert all(not dep.lower().startswith(("flask", "pyqt6", "pygame")) for dep in deps)
    assert "pyqt" in extras
    assert any("PyQt6" in item for item in extras["pyqt"])
    assert "desktop" in extras
    assert any("pywebview" in item for item in extras["desktop"])



def test_desktop_auth_token_is_persistent_across_launches(tmp_path: Path) -> None:
    """The launch token must survive restarts (0600 file in settings dir)
    so a browser session cookie stays valid instead of every restart
    locking the user out with 401s."""
    import os
    import stat

    from abogen.adapters.desktop.launcher import load_or_create_auth_token

    first = load_or_create_auth_token(tmp_path)
    assert len(first) >= 32

    second = load_or_create_auth_token(tmp_path)
    assert second == first

    token_path = tmp_path / "auth_token"
    assert token_path.is_file()
    if os.name == "posix":
        assert stat.S_IMODE(token_path.stat().st_mode) == 0o600

    # A damaged/empty token file is regenerated, then stable again.
    token_path.write_text("short\n", encoding="utf-8")
    third = load_or_create_auth_token(tmp_path)
    assert len(third) >= 32
    assert load_or_create_auth_token(tmp_path) == third
