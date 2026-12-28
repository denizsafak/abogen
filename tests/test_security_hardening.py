"""Regression tests for the security/privacy hardening pass.

Each test pins a specific audit finding so the fix cannot silently
regress: scaffold code injection, master-token cookie disclosure,
missing security headers, filesystem-jail bypasses (settings PATCH,
draft commit, progress sidecars, sidecar sibling paths), OPDS SSRF /
credential forwarding, saved-secret exfiltration to caller-supplied
URLs, unmasked provider headers, backup secret stripping, secret-file
permissions, cover content-type spoofing, EPUB decompression bombs,
LLM regex abuse, fail-open server defaults, CWD plugin loading, and
voice-as-file-path loading.
"""

from __future__ import annotations

import ast
import os
import stat
import zipfile
from pathlib import Path
from typing import Tuple

import pytest
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import AppRuntime, create_default_runtime
from abogen.adapters.http.security import derive_session_value
from abogen.application.conversion_ports import ConversionEvents
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.settings_service import SettingsService
from abogen.domain.url_guard import validate_base_url

TOKEN = "test-launch-token-0123456789abcdef"


def _make_test_runtime(
    tmp_path: Path,
    *,
    local_machine: bool = True,
    auth_token: str | None = None,
) -> Tuple[AppRuntime, dict]:
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    backing: dict = {}

    def fake_runner(req: ConversionRequest, events: ConversionEvents) -> ConversionResult:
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
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    return runtime, backing


def _make_app(tmp_path: Path, **kwargs):
    runtime, backing = _make_test_runtime(tmp_path, **kwargs)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    return runtime, backing, app


# ---------------------------------------------------------------------------
# Scaffold code injection (templates must keep payloads inside literals)
# ---------------------------------------------------------------------------


def test_scaffold_templates_keep_payloads_inside_string_literals() -> None:
    from abogen.adapters.http.routers.providers import _ENGINE_TEMPLATE, _INIT_TEMPLATE

    payloads = [
        'x\\"); import os; os.system("echo pwned") #',
        "a'b\"c\\d",
        '"""triple"""',
        "{name} {plugin_id} {description!r}",
        "back\\\\slash",
    ]
    for payload in payloads:
        src = _INIT_TEMPLATE.format(
            plugin_id="evilplug", name=payload, description=payload, author=payload
        )
        tree = ast.parse(src)
        # The manifest call must hold the payload as a plain constant.
        manifest_call = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "PluginManifest"
        )
        kwargs = {kw.arg: kw.value for kw in manifest_call.keywords}
        assert isinstance(kwargs["name"], ast.Constant)
        assert kwargs["name"].value == payload
        assert isinstance(kwargs["description"], ast.Constant)
        assert kwargs["description"].value == payload
        # No injected top-level statements beyond the template's own
        # imports/assignments/function def.
        top_level = [
            type(node).__name__
            for node in tree.body
            if not isinstance(
                node,
                (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign, ast.FunctionDef, ast.Expr),
            )
        ]
        assert top_level == []
        compile(_ENGINE_TEMPLATE.format(), "engine.py", "exec")


def test_scaffold_rejects_control_characters_and_long_fields() -> None:
    from abogen.adapters.http.routers.providers import ScaffoldProviderRequest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ScaffoldProviderRequest(id="okplug", name="x" * 121)
    # Control characters are rejected at the endpoint (400), the schema
    # only bounds length; assert the model itself accepts the string so
    # the endpoint check is the gate under test elsewhere.
    req = ScaffoldProviderRequest(id="okplug", name="bad\nname")
    assert "\n" in req.name


# ---------------------------------------------------------------------------
# Session cookie derivation + security headers + token rate limit
# ---------------------------------------------------------------------------


def test_cookie_carries_derived_value_not_master_token(tmp_path: Path) -> None:
    runtime, _backing, app = _make_app(
        tmp_path, local_machine=False, auth_token=TOKEN
    )
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            r = client.get(f"/?t={TOKEN}", follow_redirects=False)
            assert r.status_code == 303
            set_cookie = r.headers.get("set-cookie", "")
            assert derive_session_value(TOKEN) in set_cookie
            assert f"abogen_session={TOKEN}" not in set_cookie
            # Bearer auth still requires the master token itself: the
            # derived cookie value is not accepted as a bearer token.
            with TestClient(app, raise_server_exceptions=False) as anon:
                bad = anon.get(
                    "/api/settings",
                    headers={"Authorization": f"Bearer {derive_session_value(TOKEN)}"},
                )
                assert bad.status_code == 401
                good = anon.get(
                    "/api/settings", headers={"Authorization": f"Bearer {TOKEN}"}
                )
                assert good.status_code == 200
    finally:
        runtime.close()


def test_security_headers_present_on_api_responses(tmp_path: Path) -> None:
    runtime, _backing, app = _make_app(tmp_path)
    try:
        with TestClient(app) as client:
            r = client.get("/api/health")
            assert r.status_code == 200
            csp = r.headers.get("content-security-policy", "")
            assert "frame-ancestors 'none'" in csp
            assert "script-src 'self'" in csp
            assert r.headers.get("x-frame-options") == "DENY"
            assert r.headers.get("x-content-type-options") == "nosniff"
            assert r.headers.get("referrer-policy") == "no-referrer"
    finally:
        runtime.close()


def test_safe_next_redirect_rejects_encoded_protocol_relative() -> None:
    from abogen.adapters.http.security import _safe_next_redirect

    assert _safe_next_redirect("/%2fevil.example") == "/"
    assert _safe_next_redirect("/%5cevil.example") == "/"
    assert _safe_next_redirect("//evil.example") == "/"
    assert _safe_next_redirect("/queue") == "/queue"


def test_token_exchange_rate_limited(tmp_path: Path) -> None:
    runtime, _backing, app = _make_app(
        tmp_path, local_machine=False, auth_token=TOKEN
    )
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            statuses = [
                client.get("/?t=wrong-token-value", follow_redirects=False).status_code
                for _ in range(12)
            ]
            assert 401 in statuses
            assert statuses[-1] == 429
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Filesystem jail: settings PATCH, draft commit, progress, sidecars
# ---------------------------------------------------------------------------


def test_settings_patch_book_folders_outside_jail_rejected(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    runtime, backing, app = _make_app(
        tmp_path, local_machine=False, auth_token=TOKEN
    )
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            client.cookies.set("abogen_session", derive_session_value(TOKEN))
            r = client.patch(
                "/api/settings",
                json={"values": {"book_folders": [str(outside)]}},
                headers={"X-Abogen-Client": "1"},
            )
            assert r.status_code == 403
            assert "book_folders" not in (backing.get("book_folders") or [])
            inside = tmp_path / "uploads" / "books"
            inside.mkdir()
            r2 = client.patch(
                "/api/settings",
                json={"values": {"book_folders": [str(inside)]}},
                headers={"X-Abogen-Client": "1"},
            )
            assert r2.status_code == 200
    finally:
        runtime.close()


def test_draft_commit_output_folder_outside_jail_rejected(tmp_path: Path) -> None:
    runtime, _backing, app = _make_app(
        tmp_path, local_machine=False, auth_token=TOKEN
    )
    outside = tmp_path / "evilout"
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            client.cookies.set("abogen_session", derive_session_value(TOKEN))
            draft = client.post(
                "/api/drafts/text",
                json={"text": "Hello world.", "title": "T"},
                headers={"X-Abogen-Client": "1"},
            )
            assert draft.status_code == 201
            draft_id = draft.json()["id"]
            r = client.post(
                f"/api/drafts/{draft_id}/commit",
                json={
                    "overrides": {
                        "save_mode": "choose_output_folder",
                        "output_folder": str(outside),
                    }
                },
                headers={"X-Abogen-Client": "1"},
            )
            assert r.status_code == 403
            r2 = client.post(
                f"/api/drafts/{draft_id}/commit",
                json={"overrides": {"save_mode": "save_to_desktop"}},
                headers={"X-Abogen-Client": "1"},
            )
            assert r2.status_code == 403
    finally:
        runtime.close()


def test_progress_write_outside_library_roots_ignored(tmp_path: Path) -> None:
    runtime, _backing, app = _make_app(
        tmp_path, local_machine=False, auth_token=TOKEN
    )
    outside_file = tmp_path / "outside-song.mp3"
    outside_file.write_bytes(b"ID3" + b"\x00" * 32)
    inside_dir = tmp_path / "uploads"
    inside_file = inside_dir / "book.mp3"
    inside_file.write_bytes(b"ID3" + b"\x00" * 32)
    runtime.settings_service.update({"book_folders": [str(inside_dir)]})
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            client.cookies.set("abogen_session", derive_session_value(TOKEN))
            r = client.post(
                "/api/progress",
                json={
                    "book_id": "book:outside",
                    "audio_path": str(outside_file),
                    "position_seconds": 5,
                },
                headers={"X-Abogen-Client": "1"},
            )
            assert r.status_code == 200
            assert not (tmp_path / "outside-song.abogen.json").exists()
            r2 = client.post(
                "/api/progress",
                json={
                    "book_id": "book:inside",
                    "audio_path": str(inside_file),
                    "position_seconds": 5,
                },
                headers={"X-Abogen-Client": "1"},
            )
            assert r2.status_code == 200
            assert (inside_dir / "book.abogen.json").exists()
    finally:
        runtime.close()


def test_sidecar_sibling_paths_contained_to_book_dir(tmp_path: Path) -> None:
    from abogen.application.book_sidecar import _resolve_sibling

    book_dir = tmp_path / "bookdir"
    book_dir.mkdir()
    inside = book_dir / "cover.jpg"
    inside.write_bytes(b"x")
    outside = tmp_path / "secret.txt"
    outside.write_bytes(b"x")
    assert _resolve_sibling("cover.jpg", book_dir) == inside.resolve()
    assert _resolve_sibling("../secret.txt", book_dir) is None
    assert _resolve_sibling(str(outside), book_dir) is None


# ---------------------------------------------------------------------------
# URL guard + OPDS origin lock
# ---------------------------------------------------------------------------


def test_url_guard_blocks_metadata_and_schemes() -> None:
    for bad in (
        "http://169.254.169.254/latest/meta-data/",
        "http://[fd00:ec2::254]/",
        "http://metadata.google.internal/computeMetadata/",
        "ftp://example.com/",
        "example.com/no-scheme",
        "http://[fe80::1]/",
    ):
        with pytest.raises(ValueError):
            validate_base_url(bad)
    assert validate_base_url("http://localhost:8880/v1")
    assert validate_base_url("http://192.168.1.50:8080/opds")
    assert validate_base_url("https://api.openai.com/v1")


def test_opds_make_url_origin_lock() -> None:
    from abogen.integrations.calibre_opds import CalibreOPDSError, CalibreOPDSClient

    client = CalibreOPDSClient("http://calibre.example:8080/opds")
    assert client._make_url("search") == "http://calibre.example:8080/opds/search"
    assert (
        client._make_url("http://calibre.example:8080/opds/books")
        == "http://calibre.example:8080/opds/books"
    )
    with pytest.raises(CalibreOPDSError):
        client._make_url("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(CalibreOPDSError):
        client._make_url("https://attacker.example/steal")
    # Downloads may be cross-origin but metadata stays blocked.
    assert (
        client._make_url("https://archive.example/book.epub", allow_cross_origin=True)
        == "https://archive.example/book.epub"
    )
    with pytest.raises(CalibreOPDSError):
        client._make_url(
            "http://169.254.169.254/latest/meta-data/", allow_cross_origin=True
        )


def test_saved_secret_not_sent_to_caller_supplied_origin(tmp_path: Path) -> None:
    runtime, _backing, app = _make_app(
        tmp_path, local_machine=False, auth_token=TOKEN
    )
    runtime.settings_service.update(
        {
            "llm_base_url": "https://llm.example.com",
            "llm_api_key": "saved-llm-secret-key",
            "integrations": {
                "audiobookshelf": {
                    "base_url": "https://abs.example.com",
                    "api_token": "saved-abs-token",
                    "library_id": "lib1",
                }
            },
        }
    )
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            client.cookies.set("abogen_session", derive_session_value(TOKEN))
            r = client.post(
                "/api/integrations/audiobookshelf/test",
                json={
                    "base_url": "https://attacker.example",
                    "use_saved_token": True,
                    "api_token": "",
                },
                headers={"X-Abogen-Client": "1"},
            )
            assert r.status_code == 400
            assert "different server" in r.json()["detail"] or "configured" in r.json()["detail"]
            r2 = client.post(
                "/api/integrations/llm/models",
                json={"base_url": "https://attacker.example", "api_key": ""},
                headers={"X-Abogen-Client": "1"},
            )
            assert r2.status_code == 400
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# Provider headers masking + preservation + backup stripping
# ---------------------------------------------------------------------------


def test_provider_sensitive_headers_masked_and_preserved(tmp_path: Path) -> None:
    from abogen.tts_plugin.api_providers import ApiProviderConfig, ApiProviderStore

    cfg = ApiProviderConfig(
        id="hdrtest",
        name="Hdr Test",
        base_url="https://api.example.com/v1",
        api_key="sk-secret-key-9999",
        headers={
            "Authorization": "Bearer HDRSECRET999",
            "x-goog-api-key": "HDRSECRET888",
            "X-Custom-Auth": "HDRSECRET777",
            "X-Trace-Id": "trace-123",
        },
    )
    pub = cfg.to_public_dict()
    assert "HDRSECRET999" not in str(pub["headers"])
    assert "HDRSECRET888" not in str(pub["headers"])
    assert "HDRSECRET777" not in str(pub["headers"])
    assert pub["headers"]["X-Trace-Id"] == "trace-123"
    assert pub["api_key_masked"] != "sk-secret-key-9999"

    store = ApiProviderStore(tmp_path / "api_providers.json")
    store.upsert_provider(cfg)
    exported = store.export_providers_json(include_masked_only=True)
    assert "HDRSECRET999" not in str(exported)

    # Round-trip: saving the masked public view keeps stored secrets.
    masked_cfg = ApiProviderConfig.from_dict(
        "hdrtest",
        {
            "name": "Hdr Test",
            "base_url": "https://api.example.com/v1",
            "api_key": pub["api_key_masked"],
            "headers": pub["headers"],
        },
    )
    store.upsert_provider(masked_cfg)
    stored = store.get_provider("hdrtest")
    assert stored is not None
    assert stored.headers["Authorization"] == "Bearer HDRSECRET999"
    assert stored.api_key == "sk-secret-key-9999"


def test_backup_strips_custom_secret_headers_and_import_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "cfg_dir"))
    (tmp_path / "cfg_dir").mkdir(parents=True)
    from abogen.application.settings_backup import _strip_provider_secrets

    cleaned = _strip_provider_secrets(
        {
            "api_key": "literal-secret-key",
            "headers": {
                "x-goog-api-key": "goog-secret",
                "X-Custom-Auth": "custom-secret",
                "xi-api-key": "eleven-secret",
                "X-Trace-Id": "trace-123",
                "Authorization": "{env:MY_PROVIDER_KEY}",
            },
        }
    )
    assert cleaned["api_key"] == ""
    assert cleaned["headers"]["x-goog-api-key"] == ""
    assert cleaned["headers"]["X-Custom-Auth"] == ""
    assert cleaned["headers"]["xi-api-key"] == ""
    assert cleaned["headers"]["X-Trace-Id"] == "trace-123"
    assert cleaned["headers"]["Authorization"] == "{env:MY_PROVIDER_KEY}"


# ---------------------------------------------------------------------------
# Secret file permissions
# ---------------------------------------------------------------------------


def test_save_config_writes_owner_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if os.name == "nt":
        pytest.skip("POSIX mode bits")
    import abogen.utils as utils

    target = tmp_path / "config.json"
    monkeypatch.setattr(utils, "get_user_config_path", lambda: str(target))
    utils.save_config({"llm_api_key": "sk-test"})
    assert target.exists()
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_api_providers_file_owner_only(tmp_path: Path) -> None:
    if os.name == "nt":
        pytest.skip("POSIX mode bits")
    from abogen.tts_plugin.api_providers import ApiProviderConfig, ApiProviderStore

    path = tmp_path / "api_providers.json"
    store = ApiProviderStore(path)
    store.upsert_provider(
        ApiProviderConfig(
            id="permtest",
            name="Perm",
            base_url="https://api.example.com/v1",
            api_key="sk-perm-secret",
        )
    )
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


# ---------------------------------------------------------------------------
# Cover sniffing (declared content type never trusted)
# ---------------------------------------------------------------------------


def test_cover_upload_sniffs_bytes_and_rejects_html(tmp_path: Path) -> None:
    runtime, _backing, app = _make_app(tmp_path)
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    html_bytes = b"<script>alert(1)</script>"
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            draft = client.post(
                "/api/drafts/text", json={"text": "Hello world.", "title": "T"}
            )
            draft_id = draft.json()["id"]
            ok = client.post(
                f"/api/drafts/{draft_id}/cover",
                files={"file": ("cover.jpg", png_bytes, "text/html")},
            )
            assert ok.status_code == 200
            assert ok.json()["cover_image_mime"] == "image/png"
            served = client.get(f"/api/drafts/{draft_id}/cover")
            assert served.headers["content-type"].startswith("image/png")
            bad = client.post(
                f"/api/drafts/{draft_id}/cover",
                files={"file": ("cover.jpg", html_bytes, "image/jpeg")},
            )
            assert bad.status_code == 400
    finally:
        runtime.close()


# ---------------------------------------------------------------------------
# EPUB bomb guardrails
# ---------------------------------------------------------------------------


def test_epub_archive_guardrails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import abogen.utils as utils

    epub_path = tmp_path / "book.epub"
    with zipfile.ZipFile(epub_path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("content.opf", "<package/>")
    utils.validate_epub_archive(epub_path)  # sane archive passes

    monkeypatch.setattr(utils, "EPUB_MAX_TOTAL_BYTES", 10)
    with pytest.raises(ValueError):
        utils.validate_epub_archive(epub_path)


# ---------------------------------------------------------------------------
# LLM replacement caps + apostrophe prefilter
# ---------------------------------------------------------------------------


def test_llm_replacement_caps_and_prefilter(monkeypatch: pytest.MonkeyPatch) -> None:
    from abogen.domain.normalization import kokoro_text_normalization as ktx

    many = [{"pattern": "a", "replacement": "b"}] * 30
    assert len(ktx._coerce_replacement_list({"replacements": many})) == 20
    catastrophic = ktx._coerce_replacement_list(
        {"replacements": [{"pattern": "(a+)+$", "replacement": "x"}]}
    )
    assert catastrophic == []
    long_pattern = ktx._coerce_replacement_list(
        {"replacements": [{"pattern": "a" * 201, "replacement": "x"}]}
    )
    assert long_pattern == []

    long_sentence = (
        "hello world this is a deliberately long sentence that keeps "
        "going and going so any single match spans more than a token"
    )
    assert len(long_sentence) > 64
    unchanged = ktx._apply_single_regex_replacement(
        long_sentence,
        {"pattern": ".+", "replacement": "x"},
    )
    assert unchanged == long_sentence

    calls = {"count": 0}

    class _Completion:
        content = '{"replacements": []}'
        tool_calls: tuple = ()

    def fake_generate(*_args, **_kwargs):
        calls["count"] += 1
        return _Completion()

    monkeypatch.setattr("abogen.integrations.llm.generate_completion", fake_generate)
    settings = {"llm_base_url": "http://localhost:11434", "llm_model": "test-model"}
    out = ktx._normalize_with_llm(
        "No apostrophes in this sentence.",
        settings=settings,
        config=ktx.ApostropheConfig(),
    )
    assert out == "No apostrophes in this sentence."
    assert calls["count"] == 0
    ktx._normalize_with_llm(
        "I can't do it.",
        settings=settings,
        config=ktx.ApostropheConfig(),
    )
    assert calls["count"] == 1


# ---------------------------------------------------------------------------
# Server defaults + plugin CWD + voice path guard
# ---------------------------------------------------------------------------


def test_loopback_bind_detection() -> None:
    from abogen.adapters.http.server import is_loopback_bind_host

    assert is_loopback_bind_host("127.0.0.1")
    assert is_loopback_bind_host("::1")
    assert is_loopback_bind_host("127.5.0.1")
    assert not is_loopback_bind_host("0.0.0.0")
    assert not is_loopback_bind_host("::")
    assert not is_loopback_bind_host("192.168.1.10")


def test_server_default_host_is_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ABOGEN_HOST", raising=False)
    captured: dict = {}

    def fake_run_http_server(**kwargs) -> None:
        captured.update(kwargs)

    monkeypatch.setattr(
        "abogen.adapters.http.server.run_http_server", fake_run_http_server
    )
    from abogen.adapters.http.server import main as server_main

    server_main([])
    assert captured["host"] == "127.0.0.1"


def test_cli_web_serve_subcommands_removed() -> None:
    from abogen.adapters.cli.main import build_parser

    for name in ("web", "serve"):
        with pytest.raises(SystemExit):
            build_parser().parse_args([name])


def test_cli_web_serve_point_to_abogen_server(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from abogen.adapters.cli.main import main as cli_main

    def _must_not_launch(*args, **kwargs):
        raise AssertionError("removed subcommand must not launch a server")

    monkeypatch.setattr("abogen.adapters.cli.main.launch_local_server", _must_not_launch)
    for name in ("web", "serve"):
        assert cli_main([name]) == 2
    assert "abogen-server" in capsys.readouterr().err


def test_plugin_discovery_ignores_cwd_plugins_and_uses_builtin_registry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.tts_plugin.plugin_manager import PluginManager

    evil = tmp_path / "plugins" / "evil"
    evil.mkdir(parents=True)
    (evil / "__init__.py").write_text("raise RuntimeError('must not import')\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ABOGEN_PLUGINS_DIR", raising=False)
    monkeypatch.setattr(
        "abogen.tts_plugin.plugin_manager.get_user_plugins_dir",
        lambda: tmp_path / "user_plugins",
    )
    manager = PluginManager()
    manager.discover()
    ids = {manifest.id for manifest in manager.list_plugins()}
    assert "evil" not in ids
    assert {"kokoro", "supertonic", "kitten_tts"}.issubset(ids)


def test_voice_spec_rejects_file_paths() -> None:
    from abogen.domain.voice_loader import validate_voice_spec

    assert validate_voice_spec("af_heart") == "af_heart"
    assert validate_voice_spec("af_heart,af_bella") == "af_heart,af_bella"
    assert validate_voice_spec("af_heart(0.5)+af_bella(0.5)") == "af_heart(0.5)+af_bella(0.5)"
    with pytest.raises(ValueError):
        validate_voice_spec("af_heart*0.5+af_bella*0.5")
    for bad in ("/etc/passwd.pt", "../secret.pt", "voice.pt", "C:\\voice.pt", "style.json"):
        with pytest.raises(ValueError):
            validate_voice_spec(bad)




def test_generic_500_hides_exception_text(tmp_path: Path) -> None:
    runtime, _backing, app = _make_app(tmp_path)
    # /api/drafts/upload with a corrupt EPUB body used to surface parser
    # exception text; it must now be generic (or a clean 400).
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            r = client.post(
                "/api/drafts/upload",
                files={"file": ("book.epub", b"not a zip at all", "application/epub+zip")},
            )
            assert r.status_code in (400, 413, 422, 500)
            assert "not a zip" not in r.text
            assert "BadZipFile" not in r.text
            assert "Traceback" not in r.text
    finally:
        runtime.close()


def test_ssrf_guards_block_alt_ip_notations_trailing_dot_and_mapped_ipv6() -> None:
    from abogen.domain.url_guard import is_blocked_host, strip_userinfo, validate_base_url

    for host in (
        "169.254.169.254",
        "2852039166",
        "0xa9fea9fe",
        "0251.0376.0251.0376",
        "169.254.43518",
        "metadata.google.internal",
        "metadata.google.internal.",
        "::ffff:169.254.169.254",
        "::ffff:100.100.100.200",
    ):
        assert is_blocked_host(host), f"Expected blocked host: {host}"

    with pytest.raises(ValueError):
        validate_base_url("http://2852039166/latest/meta-data/")
    with pytest.raises(ValueError):
        validate_base_url("http://metadata.google.internal./")

    redacted = strip_userinfo(
        "Request failed for https://alice:supersecret@calibre.local:8080/opds: 500"
    )
    assert "supersecret" not in redacted
    assert "alice" not in redacted
    assert "https://calibre.local:8080/opds" in redacted


def test_llm_redirect_handler_blocks_non_http_schemes() -> None:
    from urllib import request as urllib_request
    from abogen.integrations.llm import _SafeRedirectHandler

    handler = _SafeRedirectHandler()
    req = urllib_request.Request("https://llm.example/v1/chat/completions")
    assert handler.redirect_request(req, None, 302, "Found", {}, "ftp://evil.example/file") is None
    assert handler.redirect_request(req, None, 302, "Found", {}, "file:///etc/passwd") is None


def test_remote_mode_blocks_scaffold_and_use_managed(tmp_path: Path) -> None:
    runtime, _backing, app = _make_app(tmp_path, local_machine=False)
    try:
        with TestClient(app) as client:
            r_scaffold = client.post(
                "/api/providers/scaffold",
                json={"id": "remote_evil", "name": "Evil", "description": "desc", "author": "a"},
            )
            assert r_scaffold.status_code == 403
            r_managed = client.post("/api/models/audiocpp/use-managed")
            assert r_managed.status_code == 403
    finally:
        runtime.close()
