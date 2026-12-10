"""Contract tests for the FastAPI HTTP and SSE adapter."""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Tuple

from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import AppRuntime, create_default_runtime
from abogen.adapters.http.server import ScrubTokenAccessFilter
from abogen.adapters.http.sse import format_sse_stream_events
from abogen.application.conversion_ports import ConversionEvents
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.events import LogEvent
from abogen.application.settings_service import SettingsService


def _make_test_runtime(
    tmp_path: Path,
    *,
    local_machine: bool = True,
    auth_token: str | None = None,
    auto_start_worker: bool = False,
) -> Tuple[AppRuntime, dict]:
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)

    backing_settings: dict = {}

    def fake_runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
        events.log(f"Running {req.original_filename}")
        events.progress(50, "00:00:01")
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
        load_fn=lambda: dict(backing_settings),
        save_fn=lambda cfg: backing_settings.clear() or backing_settings.update(cfg),
    )
    return runtime, backing_settings


def test_openapi_capabilities_and_dev_helper(tmp_path: Path) -> None:
    runtime, _ = _make_test_runtime(tmp_path)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            assert client.get("/api/health").json()["status"] == "ok"

            schema = client.get("/api/openapi.json").json()
            assert "/api/jobs" in schema["paths"]
            assert "/api/drafts/text" in schema["paths"]
            assert "/api/events" in schema["paths"]

            caps = client.get("/api/capabilities").json()
            assert caps["local_machine"] is True
            assert caps["host_mode"] == "desktop"
            assert isinstance(caps["plugins"], list)

            helper = client.get("/")
            assert helper.status_code == 200
            assert "frontend not built" in helper.text
    finally:
        runtime.close()


def test_spa_static_serving(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    (static_dir / "assets").mkdir(parents=True)
    (static_dir / "index.html").write_text("<html><body>ABOGEN_SPA</body></html>", encoding="utf-8")
    (static_dir / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")

    runtime, _ = _make_test_runtime(tmp_path)
    app = create_api_app(runtime, static_dir=static_dir)
    try:
        with TestClient(app) as client:
            r1 = client.get("/queue")
            assert r1.status_code == 200
            assert "ABOGEN_SPA" in r1.text
            r2 = client.get("/assets/app.js")
            assert r2.status_code == 200
            assert "console.log" in r2.text
    finally:
        runtime.close()


def test_security_host_token_cookie_csrf_and_fs_jailing(tmp_path: Path) -> None:
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()

    runtime, _ = _make_test_runtime(
        tmp_path,
        local_machine=False,
        auth_token="secret-launch-token",
    )
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            # 1. Host check rejects unknown host (DNS rebinding)
            bad_host = client.get("/api/health", headers={"Host": "evil.example:8808"})
            assert bad_host.status_code == 400

            # 2. Health is exempt from auth, /api/jobs requires auth
            assert client.get("/api/health").status_code == 200
            assert client.get("/api/jobs").status_code == 401

            # 3. Token exchange sets HttpOnly cookie and Referrer-Policy: no-referrer
            bad_token = client.get("/?t=wrong", follow_redirects=False)
            assert bad_token.status_code == 401

            exchanged = client.get("/?t=secret-launch-token", follow_redirects=False)
            assert exchanged.status_code == 303
            assert exchanged.headers["location"] == "/"
            assert exchanged.headers["referrer-policy"] == "no-referrer"
            assert "abogen_session" in exchanged.cookies
            # Long-lived cookie: survives browser/app restarts so users are
            # not locked out with 401s after clearing transient state.
            assert "Max-Age=31536000" in exchanged.headers["set-cookie"]

            # 4. Cookie works for GET
            assert client.get("/api/jobs").status_code == 200

            # 5. Mutating cookie request without X-Abogen-Client header -> 403
            no_hdr = client.post("/api/jobs/clear-finished")
            assert no_hdr.status_code == 403

            # 6. Origin mismatch -> 403
            bad_origin = client.post(
                "/api/jobs/clear-finished",
                headers={"X-Abogen-Client": "1", "Origin": "https://attacker.tld"},
            )
            assert bad_origin.status_code == 403

            # 7. Valid CSRF header succeeds
            ok_mut = client.post(
                "/api/jobs/clear-finished",
                headers={"X-Abogen-Client": "1"},
            )
            assert ok_mut.status_code == 200

            # 8. Bearer token also works without cookie/X-Abogen-Client
            with TestClient(app) as bearer_client:
                res = bearer_client.post(
                    "/api/jobs/clear-finished",
                    headers={"Authorization": "Bearer secret-launch-token"},
                )
                assert res.status_code == 200

            # 9. Remote mode jails filesystem & disables host-only actions
            assert client.get("/api/fs/list", params={"path": str(outside_dir)}).status_code == 403
            assert client.get("/api/fs/list", params={"path": str(runtime.uploads_dir)}).status_code == 200
            assert (
                client.post(
                    "/api/system/open-path",
                    json={"path": str(runtime.uploads_dir)},
                    headers={"X-Abogen-Client": "1"},
                ).status_code
                == 403
            )
    finally:
        runtime.close()


def test_drafts_jobs_range_artifacts_and_lifecycle(tmp_path: Path) -> None:
    runtime, _ = _make_test_runtime(tmp_path, auto_start_worker=True)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            # Upload .srt draft -> patch -> commit
            srt_bytes = b"1\n00:00:00,000 --> 00:00:01,000\nHello from API.\n"
            up = client.post(
                "/api/drafts/upload",
                files={"file": ("clip.srt", srt_bytes, "text/plain")},
            )
            assert up.status_code == 201
            draft = up.json()
            assert draft["is_subtitle"] is True

            patched = client.patch(
                f"/api/drafts/{draft['id']}",
                json={"options": {"output_format": "wav", "use_silent_gaps": True}},
            )
            assert patched.status_code == 200
            assert patched.json()["options"]["use_silent_gaps"] is True

            committed = client.post(f"/api/drafts/{draft['id']}/commit", json={"overrides": {}})
            assert committed.status_code == 201
            job_id = committed.json()["id"]

            # Wait for completion
            deadline = time.time() + 5.0
            job_data = None
            while time.time() < deadline:
                r = client.get(f"/api/jobs/{job_id}")
                job_data = r.json()
                if job_data["state"]["status"] == "completed":
                    break
                time.sleep(0.02)
            assert job_data is not None and job_data["state"]["status"] == "completed"

            # Range request on audio artifact returns 206 Partial Content
            audio_resp = client.get(
                f"/api/jobs/{job_id}/artifacts/audio",
                headers={"Range": "bytes=0-15"},
            )
            assert audio_resp.status_code == 206
            assert len(audio_resp.content) == 16

            manifest = client.get(f"/api/jobs/{job_id}/reader/manifest").json()
            assert manifest["audio_url"] == f"/api/jobs/{job_id}/artifacts/audio"

            events = client.get(f"/api/jobs/{job_id}/events").json()["events"]
            assert any(e["type"] == "job.log" for e in events)

            # Batch create + retry + delete + clear-finished
            batch = client.post(
                "/api/jobs/batch",
                json={
                    "jobs": [
                        {"direct_text": "One", "original_filename": "one.txt"},
                        {"direct_text": "Two", "original_filename": "two.txt"},
                    ]
                },
            )
            assert batch.status_code == 201
            assert len(batch.json()["jobs"]) == 2
            retried = client.post(f"/api/jobs/{job_id}/retry")
            assert retried.status_code == 201
    finally:
        runtime.close()


def test_settings_models_voices_and_overrides_endpoints(tmp_path: Path) -> None:
    runtime, _ = _make_test_runtime(tmp_path)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            # Settings
            assert client.get("/api/settings").json()["settings"]["output_format"] == "m4b"
            assert (
                client.patch("/api/settings", json={"values": {"output_format": "mp3"}})
                .json()["settings"]["output_format"]
                == "mp3"
            )
            bad = client.patch("/api/settings", json={"values": {"output_format": "bogus"}})
            assert bad.status_code == 422
            schema_payload = client.get("/api/settings/schema").json()
            schema = schema_payload["schema"]
            assert any(item["key"] == "output_format" for item in schema)
            # Integration defaults ride along so the UI can offer
            # restore-to-default for nested integration fields too.
            assert schema_payload["integration_defaults"]["audiobookshelf"]["timeout"] == 30.0
            assert schema_payload["integration_defaults"]["calibre_opds"]["enabled"] is False
            assert client.post("/api/settings/reset").json()["settings"]["output_format"] == "m4b"

            # Models status
            ms = client.get("/api/models/status")
            assert ms.status_code == 200
            assert "kokoro_model" in ms.json()

            # Voice catalog
            cat = client.get("/api/voices/catalog")
            assert cat.status_code == 200
            assert len(cat.json()["kokoro"]) > 0

            # Normalization preview
            norm = client.post("/api/normalization/preview", json={"text": "Mr. Smith has $5."})
            assert norm.status_code == 200
            assert "normalized_text" in norm.json()
    finally:
        runtime.close()


def test_sse_replay_and_token_scrub_filter(tmp_path: Path) -> None:
    runtime, _ = _make_test_runtime(tmp_path)
    try:
        e1 = runtime.event_bus.publish(LogEvent(job_id="j1", message="first"))
        e2 = runtime.event_bus.publish(LogEvent(job_id="j1", message="second"))
        assert e1 is not None and e2 is not None

        async def _collect_replay() -> list[str]:
            stream = format_sse_stream_events(runtime, last_event_id=e1.seq, heartbeat_seconds=0.05)
            chunks: list[str] = []
            async for chunk in stream:
                chunks.append(chunk)
                if len(chunks) >= 2:
                    break
            return chunks

        chunks = asyncio.run(_collect_replay())
        assert f"id: {e2.seq}" in chunks[0]
        assert '"second"' in chunks[0]
        assert chunks[1] == ": heartbeat\n\n"
    finally:
        runtime.close()

    # Access log filter redacts ?t=<secret>
    flt = ScrubTokenAccessFilter()
    rec = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname="",
        lineno=0,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1", "GET", "/?t=supersecret123", "1.1", 303),
        exc_info=None,
    )
    assert flt.filter(rec) is True
    assert "supersecret123" not in rec.getMessage()
    assert "?t=<redacted>" in rec.getMessage()


def test_spa_cache_headers_revalidate_html_and_immutably_cache_assets(tmp_path: Path) -> None:
    """Standard split: HTML must revalidate so a rebuild is picked up
    immediately (no clearing cookies/data, no hard refresh), while
    Vite-hashed assets may be cached forever."""
    import re

    from abogen.adapters.http.app import DEFAULT_STATIC_DIR

    index_file = DEFAULT_STATIC_DIR / "index.html"
    assert index_file.exists(), "Run `cd frontend && npm run build` before testing built SPA"

    runtime, _ = _make_test_runtime(tmp_path)
    app = create_api_app(runtime)
    try:
        with TestClient(app) as client:
            html = client.get("/")
            assert html.status_code == 200
            assert html.headers.get("cache-control") == "no-cache"

            spa_route = client.get("/library")
            assert spa_route.status_code == 200
            assert spa_route.headers.get("cache-control") == "no-cache"

            asset_match = re.search(r"/assets/index-[^\"]+\.js", html.text)
            assert asset_match is not None
            asset = client.get(asset_match.group(0))
            assert asset.status_code == 200
            assert asset.headers.get("cache-control") == "public, max-age=31536000, immutable"

            icon = client.get("/icon.png")
            assert icon.status_code == 200
            assert icon.headers.get("cache-control") == "public, max-age=3600"

            # API responses keep their own caching (none set by default here).
            health = client.get("/api/health")
            assert health.status_code == 200
            assert "immutable" not in health.headers.get("cache-control", "")
    finally:
        runtime.close()


def test_built_frontend_assets_served_when_present(tmp_path: Path) -> None:
    from abogen.adapters.http.app import DEFAULT_STATIC_DIR

    index_file = DEFAULT_STATIC_DIR / "index.html"
    assert index_file.exists(), "Run `cd frontend && npm run build` before testing built SPA"

    runtime, _ = _make_test_runtime(tmp_path)
    app = create_api_app(runtime)
    try:
        with TestClient(app) as client:
            root_resp = client.get("/")
            assert root_resp.status_code == 200
            assert "<div id=\"root\"></div>" in root_resp.text
            for cdn in ("unpkg.com", "jsdelivr.net", "cdnjs.cloudflare.com", "fonts.googleapis.com"):
                assert cdn not in root_resp.text

            queue_resp = client.get("/queue")
            assert queue_resp.status_code == 200
            assert "<div id=\"root\"></div>" in queue_resp.text
    finally:
        runtime.close()
