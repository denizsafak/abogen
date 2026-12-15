"""Runtime privacy regression tests (Task 4)."""

from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Tuple

import pytest
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import AppRuntime, create_default_runtime
from abogen.adapters.http import security as http_security
from abogen.application.conversion_ports import ConversionEvents
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.events import EventBus, LogEvent
from abogen.application.job_manager import JobManager, JobStatus
from abogen.application.settings_service import SettingsService


def _make_runtime(tmp_path: Path) -> Tuple[AppRuntime, dict]:
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    backing: dict = {}

    def fake_runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
        del events
        out_audio = outputs / f"{Path(req.original_filename or 'out').stem}.wav"
        out_audio.write_bytes(b"RIFF" + b"\x00" * 100)
        return ConversionResult(audio_path=out_audio)

    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=True,
        host_mode="desktop",
        auth_token=None,
        runner=fake_runner,
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    return runtime, backing


# ---------------------------------------------------------------------------
# 1. CWD .env auto-load must not set security-sensitive ABOGEN_* variables
# ---------------------------------------------------------------------------


def test_auto_discovered_dotenv_cannot_set_security_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import abogen.utils as utils

    sensitive = {
        "ABOGEN_SETTINGS_DIR": str(tmp_path / "evil-settings"),
        "ABOGEN_PLUGINS_DIR": str(tmp_path / "evil-plugins"),
        "ABOGEN_HOST": "0.0.0.0",
        "ABOGEN_AUTH_TOKEN": "evil-token-0123456789abcdef",
        "ABOGEN_ALLOWED_HOSTS": "evil.example",
        "ABOGEN_OUTPUT_DIR": str(tmp_path / "evil-output"),
        "ABOGEN_UPLOAD_ROOT": str(tmp_path / "evil-uploads"),
        "ABOGEN_TEMP_DIR": str(tmp_path / "evil-temp"),
        "ABOGEN_MEDIA_ROOTS": str(tmp_path / "evil-media"),
    }
    env_lines = [f"{key}={value}" for key, value in sensitive.items()]
    env_lines.append("GEMINI_API_KEY=provider-key-from-dotenv")
    (tmp_path / ".env").write_text("\n".join(env_lines) + "\n", encoding="utf-8")

    keys = set(sensitive) | {"GEMINI_API_KEY", "ABOGEN_ENV_FILE"}
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)
    try:
        utils._load_environment()
        for key in sensitive:
            assert key not in os.environ, f"cwd .env leaked {key}"
        # Non-sensitive provider keys remain convenient for local setups.
        assert os.environ.get("GEMINI_API_KEY") == "provider-key-from-dotenv"
    finally:
        for key in keys:
            os.environ.pop(key, None)


def test_explicit_env_file_still_loads_security_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import abogen.utils as utils

    explicit = tmp_path / "custom.env"
    settings = tmp_path / "explicit-settings"
    explicit.write_text(
        f"ABOGEN_SETTINGS_DIR={settings}\nABOGEN_HOST=0.0.0.0\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("ABOGEN_SETTINGS_DIR", raising=False)
    monkeypatch.delenv("ABOGEN_HOST", raising=False)
    monkeypatch.setenv("ABOGEN_ENV_FILE", str(explicit))
    try:
        utils._load_environment()
        assert os.environ.get("ABOGEN_SETTINGS_DIR") == str(settings)
        assert os.environ.get("ABOGEN_HOST") == "0.0.0.0"
    finally:
        os.environ.pop("ABOGEN_SETTINGS_DIR", None)
        os.environ.pop("ABOGEN_HOST", None)


# ---------------------------------------------------------------------------
# 2. Blank bind host cannot bypass non-loopback auth or bind wildcard
# ---------------------------------------------------------------------------


def test_blank_bind_host_is_not_loopback_and_normalizes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from abogen.adapters.http import server

    assert not server.is_loopback_bind_host("")
    assert not server.is_loopback_bind_host("   ")
    assert server.normalize_bind_host("") == "127.0.0.1"
    assert server.normalize_bind_host("   ") == "127.0.0.1"
    assert server.normalize_bind_host(None) == "127.0.0.1"
    assert server.is_loopback_bind_host("127.0.0.2")
    assert not server.is_loopback_bind_host("0.0.0.0")

    captured: dict = {}
    monkeypatch.setattr(
        server,
        "run_http_server",
        lambda **kwargs: captured.update(kwargs),
    )
    monkeypatch.setenv("ABOGEN_HOST", "")
    server.main([])
    assert captured["host"] == "127.0.0.1"

    captured.clear()
    server.main(["--host", "   "])
    assert captured["host"] == "127.0.0.1"


def test_run_http_server_normalizes_blank_host_before_uvicorn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.adapters.http import server

    runtime, _backing = _make_runtime(tmp_path)
    configs: list[dict] = []

    class _FakeConfig:
        def __init__(self, app, **kwargs):
            self.app = app
            self.kwargs = kwargs
            configs.append(kwargs)

    class _FakeServer:
        def __init__(self, config):
            self.config = config

        def run(self) -> None:
            return None

    monkeypatch.setattr(server, "bootstrap_process", lambda: None)
    monkeypatch.setattr(server, "configure_server_logging", lambda **kwargs: None)
    monkeypatch.setattr(server, "attach_event_bus_logger", lambda bus: (lambda: None))
    monkeypatch.setattr(server, "resolve_server_port", lambda host, port, **kw: 18088)
    monkeypatch.setattr(server, "print_startup_banner", lambda **kwargs: None)
    monkeypatch.setattr(server, "select_device", lambda: "cpu")
    monkeypatch.setattr(
        server,
        "get_plugin_manager",
        lambda: SimpleNamespace(list_plugins=lambda: []),
    )
    monkeypatch.setattr(server.uvicorn, "Config", _FakeConfig)
    monkeypatch.setattr(server, "_AbogenServer", _FakeServer)
    monkeypatch.setattr(
        server,
        "create_api_app",
        lambda runtime, **kwargs: SimpleNamespace(config=kwargs),
    )
    try:
        server.run_http_server(host="", port=None, runtime=runtime)
    finally:
        runtime.close()
    assert configs and configs[0]["host"] == "127.0.0.1"


# ---------------------------------------------------------------------------
# 3. Private log files, token scrub, and no book snippets in file logs
# ---------------------------------------------------------------------------


def test_file_log_is_private_redacts_tokens_and_drops_snippets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import abogen.utils as utils
    from abogen.adapters.http.console_log import attach_event_bus_logger

    log_path = tmp_path / "logs" / "abogen.log"
    monkeypatch.setattr(utils, "get_user_log_path", lambda: str(log_path))
    root = logging.getLogger()
    saved_handlers = list(root.handlers)
    saved_level = root.level
    for handler in list(root.handlers):
        root.removeHandler(handler)
    try:
        utils.setup_console_logging(logging.DEBUG)
        assert log_path.exists()
        if os.name != "nt":
            assert stat.S_IMODE(log_path.parent.stat().st_mode) == 0o700
            assert stat.S_IMODE(log_path.stat().st_mode) == 0o600

        logging.getLogger("abogen.test").info(
            "Open http://127.0.0.1:8808/?t=supersecrettoken&next=/studio/1"
        )
        bus = EventBus()
        unsubscribe = attach_event_bus_logger(bus)
        try:
            bus.publish(
                LogEvent(
                    job_id="job-12345678",
                    message="BOOK TEXT SNIPPET THAT MUST STAY OUT OF DISK LOGS",
                    level="info",
                )
            )
        finally:
            unsubscribe()
        for handler in root.handlers:
            handler.flush()
        text = log_path.read_text(encoding="utf-8")
        assert "supersecrettoken" not in text
        assert "?t=<redacted>" in text
        assert "BOOK TEXT SNIPPET THAT MUST STAY OUT OF DISK LOGS" not in text
    finally:
        for handler in list(root.handlers):
            try:
                handler.close()
            except Exception:
                pass
            root.removeHandler(handler)
        for handler in saved_handlers:
            root.addHandler(handler)
        root.setLevel(saved_level)


# ---------------------------------------------------------------------------
# 4. Permissions-Policy allows self microphone, denies camera/geolocation
# ---------------------------------------------------------------------------


def test_permissions_policy_allows_self_microphone(tmp_path: Path) -> None:
    runtime, _backing = _make_runtime(tmp_path)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            response = client.get("/api/health")
            policy = response.headers.get("permissions-policy", "")
            assert "microphone=(self)" in policy
            assert "camera=()" in policy
            assert "geolocation=()" in policy
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# 5. Ephemeral upload cleanup, startup sweep, and retry/regenerate ownership
# ---------------------------------------------------------------------------


def test_ephemeral_upload_dir_is_private_and_cleaned_on_runtime_close(
    tmp_path: Path,
) -> None:
    http_security.cleanup_ephemeral_upload_dir()
    runtime, _backing = _make_runtime(tmp_path)
    upload_dir = http_security.get_ephemeral_upload_dir()
    if os.name != "nt":
        assert stat.S_IMODE(upload_dir.stat().st_mode) == 0o700
    source = upload_dir / "book.txt"
    source.write_text("Chapter 1\nHello world.", encoding="utf-8")
    runtime.draft_service.create_from_path(
        source,
        original_filename="book.txt",
        ephemeral_source=True,
    )
    assert source.exists()
    runtime.close()
    assert not source.exists()
    assert not upload_dir.exists()


def test_startup_sweep_removes_only_safe_stale_upload_dirs(
    tmp_path: Path,
) -> None:
    root = tmp_path / "tmp-root"
    root.mkdir()
    old = time.time() - 7200.0
    stale = root / "abogen-uploads-stale"
    stale.mkdir(mode=0o700)
    os.chmod(stale, 0o700)
    (stale / "book.txt").write_text("secret", encoding="utf-8")
    os.utime(stale, (old, old))

    fresh = root / "abogen-uploads-fresh"
    fresh.mkdir(mode=0o700)
    os.chmod(fresh, 0o700)

    loose = root / "abogen-uploads-loose"
    loose.mkdir(mode=0o755)
    os.chmod(loose, 0o755)
    os.utime(loose, (old, old))

    target = tmp_path / "target"
    target.mkdir()
    link = root / "abogen-uploads-link"
    try:
        os.symlink(target, link)
    except OSError:
        link = None

    try:
        removed = http_security.sweep_stale_ephemeral_upload_dirs(
            max_age_seconds=3600,
            temp_root=root,
        )
        assert removed == 1
        assert not stale.exists()
        assert fresh.exists()
        assert loose.exists()
        assert target.exists()
        if link is not None:
            assert link.is_symlink()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_runtime_startup_calls_stale_upload_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "tmproot"
    root.mkdir()
    stale = root / "abogen-uploads-stale"
    stale.mkdir(mode=0o700)
    os.chmod(stale, 0o700)
    old = time.time() - 3 * 24 * 3600.0
    os.utime(stale, (old, old))
    monkeypatch.setattr(
        http_security.tempfile,
        "gettempdir",
        lambda: str(root),
    )
    runtime, _backing = _make_runtime(tmp_path)
    try:
        assert not stale.exists()
    finally:
        runtime.close()


def test_retry_and_regenerate_share_ephemeral_source_ownership(
    tmp_path: Path,
) -> None:
    manager = JobManager(
        None,
        EventBus(),
        auto_start=False,
        register_shutdown=False,
        persist_jobs=False,
    )
    source = tmp_path / "source.epub"
    source.write_bytes(b"epub-bytes")
    request = ConversionRequest(source_path=source, original_filename="source.epub")
    original = manager.enqueue(request, ephemeral_source_path=source)
    original.state.status = JobStatus.FAILED

    retried = manager.retry(original.id)
    assert retried is not None
    assert manager.delete(original.id) is True
    assert source.exists()

    # A regenerated chapter job re-queues the same source path without an
    # explicit ephemeral_source_path argument.
    regenerated = manager.enqueue(
        ConversionRequest(source_path=source, original_filename="source.epub")
    )
    assert manager.delete(retried.id) is True
    assert source.exists()
    assert manager.delete(regenerated.id) is True
    assert not source.exists()

    # clear_finished keeps the file while another job still owns it.
    source2 = tmp_path / "source2.epub"
    source2.write_bytes(b"epub-bytes")
    original2 = manager.enqueue(
        ConversionRequest(source_path=source2, original_filename="source2.epub"),
        ephemeral_source_path=source2,
    )
    regenerated2 = manager.enqueue(
        ConversionRequest(source_path=source2, original_filename="source2.epub")
    )
    original2.state.status = JobStatus.COMPLETED
    assert manager.clear_finished() == 1
    assert source2.exists()
    assert manager.delete(regenerated2.id) is True
    assert not source2.exists()
    manager.shutdown()


# ---------------------------------------------------------------------------
# 7. Ephemeral activity + preview/take cache TTL and cleanup
# ---------------------------------------------------------------------------


def test_activity_ephemeral_not_persisted_temp_0600_and_ttl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application import activity as activity_module

    path = tmp_path / "activity.json"
    now = [1000.0]
    registry = activity_module.ActivityRegistry(
        path=path,
        clock=lambda: now[0],
        ephemeral_ttl_seconds=60.0,
    )
    persistent = registry.start(kind="system", title="Persistent task")
    ephemeral = registry.start(
        kind="voice_preview",
        title="Transient preview",
        ephemeral=True,
    )
    registry.complete(ephemeral.id)

    payload = json.loads(path.read_text(encoding="utf-8"))
    ids = [item["id"] for item in payload["items"]]
    assert persistent.id in ids
    assert ephemeral.id not in ids
    assert "Transient preview" not in path.read_text(encoding="utf-8")

    captured: dict = {}
    real_replace = activity_module.os.replace

    def spy_replace(src, dst):
        captured["mode"] = stat.S_IMODE(Path(src).stat().st_mode)
        return real_replace(src, dst)

    monkeypatch.setattr(activity_module.os, "replace", spy_replace)
    registry.update(persistent.id, message="changed")
    if os.name != "nt":
        assert captured.get("mode") == 0o600
        assert stat.S_IMODE(path.stat().st_mode) == 0o600

    # Ephemeral entries stay available briefly in memory, then expire.
    assert any(item["id"] == ephemeral.id for item in registry.list())
    now[0] += 61.0
    assert not any(item["id"] == ephemeral.id for item in registry.list())
    assert any(item["id"] == persistent.id for item in registry.list())

    # cleanup() drops transient data and any leftover temp file.
    registry.start(kind="voice_design", title="Take preview", ephemeral=True)
    tmp_file = path.with_name(".activity.json.tmp")
    tmp_file.write_text("partial", encoding="utf-8")
    registry.cleanup()
    assert not tmp_file.exists()
    assert not any(
        item["kind"] == "voice_design" for item in registry.list()
    )


def test_preview_and_take_cache_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from abogen.application import voice_design_service, voice_preview

    now = [0.0]
    cache = voice_preview._PreviewMemoryCache(
        ttl_seconds=5.0,
        clock=lambda: now[0],
    )
    cache.set(("key",), b"wav-bytes")
    assert cache.get(("key",)) == b"wav-bytes"
    now[0] = 6.0
    assert cache.get(("key",)) is None

    voice_design_service.clear_take_cache()
    monkeypatch.setattr(voice_design_service, "TAKE_CACHE_TTL_SECONDS", 5.0)
    voice_design_service._store_take({"take_id": "take-1", "wav_bytes": b"wav"})
    assert voice_design_service.get_take_audio("take-1") == b"wav"
    removed = voice_design_service.cleanup_take_cache(
        now=time.time() + 10.0
    )
    assert removed == 1
    assert voice_design_service.get_take_audio("take-1") is None


def test_preview_and_take_activity_entries_are_marked_ephemeral() -> None:
    from abogen.application import voice_design_service, voice_preview

    class _SpyRegistry:
        def __init__(self) -> None:
            self.starts: list[dict] = []

        def start(self, **kwargs):
            self.starts.append(dict(kwargs))
            return SimpleNamespace(id=f"id-{len(self.starts)}")

    registry = _SpyRegistry()
    preview_id = voice_preview._start_preview_activity(
        registry,
        provider="kokoro",
        voice_spec="af_heart",
        params={},
        variant_id="",
    )
    assert preview_id == "id-1"
    assert registry.starts[-1]["ephemeral"] is True

    design_id = voice_design_service._activity_start(
        registry,
        "Designing voice takes",
        {"engine_id": "kokoro"},
    )
    assert design_id == "id-2"
    assert registry.starts[-1]["ephemeral"] is True


def test_runtime_close_clears_preview_take_caches_and_activity_tmp(
    tmp_path: Path,
) -> None:
    from abogen.application import voice_design_service, voice_preview

    http_security.cleanup_ephemeral_upload_dir()
    runtime, _backing = _make_runtime(tmp_path)
    voice_preview._preview_cache.set(("preview",), b"wav")
    voice_design_service._store_take({"take_id": "take-x", "wav_bytes": b"wav"})
    runtime.activity.start(kind="voice_preview", title="Ephemeral", ephemeral=True)
    upload_dir = http_security.get_ephemeral_upload_dir()
    leftover = upload_dir / "leftover.txt"
    leftover.write_text("secret", encoding="utf-8")
    runtime.close()
    assert len(voice_preview._preview_cache) == 0
    assert voice_design_service.get_take_audio("take-x") is None
    assert not any(item["title"] == "Ephemeral" for item in runtime.activity.list())
    assert not upload_dir.exists()
