"""Tests for the local server launcher, unified CLI, security next redirect, and build guard."""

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
from abogen.adapters.http import launcher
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
    port = launcher.find_free_port("127.0.0.1")
    assert 1024 <= port <= 65535
    url = launcher.build_launch_url("127.0.0.1", port, "tok+1", "/studio/d1")
    assert url == f"http://127.0.0.1:{port}/?t=tok%2B1&next=/studio/d1"


def test_no_desktop_window_host_module() -> None:
    import importlib.util

    # There are only two hosts: the web server and the legacy PyQt GUI.
    # No desktop/window host package remains.
    assert importlib.util.find_spec("abogen.adapters.desktop") is None


def test_launch_local_server_opens_browser_and_initial_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    sample_txt = tmp_path / "chapter1.txt"
    sample_txt.write_text("Chapter 1\nHello single core server world.", encoding="utf-8")

    shutdown_called = {"count": 0}
    monkeypatch.setattr(
        launcher.abogen_shutdown,
        "request_shutdown",
        lambda: shutdown_called.__setitem__("count", shutdown_called["count"] + 1),
    )

    runtime = _make_runtime(tmp_path, auth_token="desk-token")
    observed: dict[str, Any] = {}

    def _fake_open(url: str) -> bool:
        observed["url"] = url
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        base_url = url.split("/?")[0]
        with opener.open(f"{base_url}/api/health", timeout=2.0) as resp:
            observed["health_status"] = resp.status
        # Follow token-to-cookie exchange redirect to verify initial draft target
        with opener.open(url, timeout=2.0) as resp:
            observed["final_url"] = resp.geturl()
        assert runtime.shutdown_callback is not None
        runtime.shutdown_callback()
        return True

    monkeypatch.setattr(launcher.webbrowser, "open", _fake_open)

    rc = launcher.launch_local_server(
        files=[str(sample_txt)],
        port=0,
        runtime=runtime,
    )
    runtime.close()

    assert rc == 0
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
                spacy_models=[
                    ModelItemStatus(
                        id="en_core_web_sm",
                        category="spacy",
                        label="en_core_web_sm",
                        installed=False,
                    )
                ]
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
        zf.writestr("abogen/resources/audiocpp_model_specs/kokoro_tts.json", "{}")
        zf.writestr("abogen/resources/audiocpp_model_specs/piper_tts.json", "{}")
        zf.writestr("abogen/resources/audiocpp_tts_catalog.json", "{}")
    build_pypi.verify_wheel_contents(good_whl)


def test_pyproject_entrypoints_and_optional_extras() -> None:
    import tomllib

    pyproject_path = Path(__file__).resolve().parent.parent / "pyproject.toml"
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))

    gui_scripts = data["project"]["gui-scripts"]
    scripts = data["project"]["scripts"]
    deps = data["project"]["dependencies"]
    extras = data["project"]["optional-dependencies"]

    assert gui_scripts["abogen"] == "abogen.adapters.http.launcher:main"
    assert scripts["abogen-cli"] == "abogen.adapters.cli.main:main"
    assert scripts["abogen-server"] == "abogen.adapters.http.server:main"
    assert "abogen-web" not in scripts
    assert scripts["abogen-gui"] == "abogen.pyqt.main:main"
    assert "abogen-pyqt" not in scripts

    assert all(not dep.lower().startswith(("flask", "pyqt6", "pygame")) for dep in deps)
    assert "pyqt" in extras
    assert any("PyQt6" in item for item in extras["pyqt"])
    assert "desktop" not in extras
    assert not any("pywebview" in item.lower() for group in extras.values() for item in group)



def test_launch_auth_token_is_persistent_across_launches(tmp_path: Path) -> None:
    """The launch token must survive restarts (0600 file in settings dir)
    so a browser session cookie stays valid instead of every restart
    locking the user out with 401s."""
    import os
    import stat

    from abogen.adapters.http.auth_token import load_or_create_auth_token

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
