"""Regression tests for credential origin binding, env refs, redirects, and paths."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pytest
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.adapters.http.security import derive_session_value
from abogen.application.settings_backup import import_settings_backup
from abogen.application.settings_service import (
    SettingsService,
    mask_secret_value,
)
from abogen.tts_plugin.api_providers import (
    ApiProviderConfig,
    ApiProviderEngine,
    ApiProviderStore,
    ReplicateAdapter,
    mask_secret,
    test_api_provider as run_provider_test,
)
from abogen.tts_plugin.errors import EngineError
from abogen.tts_plugin.plugin_manager import reset_plugin_manager
from abogen.tts_plugin.types import (
    AudioFormat,
    ParameterValues,
    SynthesisRequest,
    VoiceSelection,
)

TOKEN = "test-launch-token-0123456789abcdef"


def _make_runtime(
    tmp_path: Path,
    *,
    local_machine: bool = True,
    auth_token: str | None = None,
):
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    backing: Dict[str, Any] = {}
    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=local_machine,
        host_mode="desktop" if local_machine else "web",
        auth_token=auth_token,
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    return runtime, backing


def _make_app(tmp_path: Path, **kwargs):
    runtime, backing = _make_runtime(tmp_path, **kwargs)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    return runtime, backing, app


def _make_wav_bytes() -> bytes:
    import io

    import numpy as np
    import soundfile as sf

    sample_rate = 24000
    frames = int(sample_rate * 0.05)
    wave = np.zeros(frames, dtype=np.float32)
    buf = io.BytesIO()
    sf.write(buf, wave, sample_rate, format="WAV")
    return buf.getvalue()


class TestMasking:
    def test_mask_secret_value_only_exempts_full_anchored_env_grammar(self) -> None:
        assert mask_secret_value("{env:MY_PROVIDER_KEY}") == "{env:MY_PROVIDER_KEY}"
        assert mask_secret_value("$MY_PROVIDER_KEY") == "$MY_PROVIDER_KEY"
        bcrypt_hash = "$2y$10$abcdefghijklmnopqrstuvwx"
        assert mask_secret_value(bcrypt_hash) != bcrypt_hash
        assert "•" in mask_secret_value(bcrypt_hash)
        assert mask_secret_value("$ecret") != "$ecret"
        assert "•" in mask_secret_value("$ecret")
        # Literal password-like values are masked by the provider helper too.
        assert mask_secret("$2y$10$abcdefghijklmnopqrstuvwx") != bcrypt_hash
        assert mask_secret("$ecret") != "$ecret"


class TestProviderOriginBinding:
    def test_upsert_preserves_same_origin_and_clears_on_origin_change(
        self, tmp_path: Path
    ) -> None:
        store = ApiProviderStore(tmp_path / "api_providers.json")
        store.upsert_provider(
            ApiProviderConfig(
                id="origin_provider",
                name="Origin Provider",
                base_url="https://api.example.com/v1",
                api_key="sk-original-secret-123456",
                headers={
                    "Authorization": "Bearer ORIGINALHDR123",
                    "x-goog-api-key": "ORIGINALGOOG123",
                    "X-Trace-Id": "trace-1",
                },
            )
        )
        public = store.get_provider("origin_provider").to_public_dict()

        # Same origin, different path: empty/masked round-trip preserves secrets.
        store.upsert_provider(
            ApiProviderConfig.from_dict(
                "origin_provider",
                {
                    "name": "Origin Provider Renamed",
                    "base_url": "https://api.example.com/v2",
                    "api_key": "",
                    "headers": public["headers"],
                },
            )
        )
        same_origin = store.get_provider("origin_provider")
        assert same_origin.api_key == "sk-original-secret-123456"
        assert same_origin.headers["Authorization"] == "Bearer ORIGINALHDR123"
        assert same_origin.headers["x-goog-api-key"] == "ORIGINALGOOG123"

        # Different origin: empty/masked values must clear the stored secrets.
        store.upsert_provider(
            ApiProviderConfig.from_dict(
                "origin_provider",
                {
                    "name": "Origin Provider Moved",
                    "base_url": "https://attacker.example/v1",
                    "api_key": public["api_key_masked"],
                    "headers": public["headers"],
                },
            )
        )
        moved = store.get_provider("origin_provider")
        assert moved.base_url == "https://attacker.example/v1"
        assert moved.api_key == ""
        assert moved.headers["Authorization"] == ""
        assert moved.headers["x-goog-api-key"] == ""
        assert moved.headers["X-Trace-Id"] == "trace-1"

        # An explicit new secret is allowed for the new origin.
        store.upsert_provider(
            ApiProviderConfig(
                id="origin_provider",
                name="Origin Provider Moved",
                base_url="https://attacker.example/v1",
                api_key="sk-new-secret-999999",
                headers={"xi-api-key": "NEWHEADERSECRET999"},
            )
        )
        replaced = store.get_provider("origin_provider")
        assert replaced.api_key == "sk-new-secret-999999"
        assert replaced.headers.get("xi-api-key") == "NEWHEADERSECRET999"
        assert "Authorization" not in replaced.headers

    def test_import_preserves_same_origin_and_clears_on_origin_change(
        self, tmp_path: Path
    ) -> None:
        store = ApiProviderStore(tmp_path / "api_providers.json")
        store.upsert_provider(
            ApiProviderConfig(
                id="import_provider",
                name="Import Provider",
                base_url="https://api.example.com/v1",
                api_key="sk-import-secret-123456",
                headers={
                    "Authorization": "Bearer IMPORTHDR123",
                    "x-goog-api-key": "IMPORTGOOG123",
                },
            )
        )
        public = store.get_provider("import_provider").to_public_dict()

        # Same origin import keeps local secret when incoming value is masked.
        store.import_providers_json(
            {
                "version": 1,
                "providers": {
                    "import_provider": {
                        "name": "Import Provider",
                        "base_url": "https://api.example.com/v2",
                        "api_key": public["api_key_masked"],
                        "headers": public["headers"],
                    }
                },
            }
        )
        same = store.get_provider("import_provider")
        assert same.api_key == "sk-import-secret-123456"
        assert same.headers["Authorization"] == "Bearer IMPORTHDR123"
        assert same.headers["x-goog-api-key"] == "IMPORTGOOG123"

        # Different origin import clears the old stored credential.
        store.import_providers_json(
            {
                "version": 1,
                "providers": {
                    "import_provider": {
                        "name": "Import Provider",
                        "base_url": "https://attacker.example/v1",
                        "api_key": public["api_key_masked"],
                        "headers": {
                            "Authorization": public["headers"]["Authorization"],
                            "x-goog-api-key": public["headers"]["x-goog-api-key"],
                        },
                    }
                },
            }
        )
        moved = store.get_provider("import_provider")
        assert moved.base_url == "https://attacker.example/v1"
        assert moved.api_key == ""
        assert moved.headers["Authorization"] == ""
        assert moved.headers["x-goog-api-key"] == ""


class TestSettingsOriginBinding:
    def test_settings_service_preserves_same_origin_and_replaces_explicit_new_secret(
        self,
    ) -> None:
        backing: Dict[str, Any] = {}
        svc = SettingsService(
            load_fn=lambda: dict(backing),
            save_fn=lambda cfg: backing.clear() or backing.update(cfg),
        )
        svc.update(
            {
                "llm_base_url": "https://llm.example.com/v1",
                "llm_api_key": "llm-secret-1",
                "integrations": {
                    "audiobookshelf": {
                        "base_url": "https://abs.example.com",
                        "api_token": "abs-secret-1",
                    },
                    "calibre_opds": {
                        "base_url": "http://calibre.example.com/opds",
                        "password": "calibre-secret-1",
                    },
                },
            }
        )

        # Path-only changes keep the same normalized origin.
        svc.update(
            {
                "llm_base_url": "https://llm.example.com/v2",
                "llm_api_key": "",
                "integrations": {
                    "audiobookshelf": {
                        "base_url": "https://abs.example.com/api",
                        "api_token": "",
                    },
                    "calibre_opds": {
                        "base_url": "http://calibre.example.com/opds/v2",
                        "password": "",
                    },
                },
            }
        )
        same = svc.get_all()
        assert same["llm_api_key"] == "llm-secret-1"
        assert same["integrations"]["audiobookshelf"]["api_token"] == "abs-secret-1"
        assert same["integrations"]["calibre_opds"]["password"] == "calibre-secret-1"

        # Explicit new key on a new origin is stored.
        svc.update(
            {
                "llm_base_url": "http://llm.example.com/v1",
                "llm_api_key": "llm-secret-2",
            }
        )
        assert svc.get_all()["llm_api_key"] == "llm-secret-2"
        # Moving again without an explicit key clears it.
        svc.update({"llm_base_url": "https://llm.example.com/v1"})
        assert svc.get_all()["llm_api_key"] == ""

    def test_patch_origin_change_clears_secrets_and_test_does_not_send_old_key(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        runtime, _backing, app = _make_app(tmp_path)
        runtime.settings_service.update(
            {
                "llm_base_url": "https://llm.old.example/v1",
                "llm_api_key": "old-llm-secret",
                "integrations": {
                    "audiobookshelf": {
                        "base_url": "https://abs.old.example",
                        "api_token": "old-abs-token",
                        "library_id": "lib1",
                    },
                    "calibre_opds": {
                        "base_url": "https://calibre.old.example/opds",
                        "username": "reader",
                        "password": "old-calibre-password",
                    },
                },
            }
        )
        captured: Dict[str, Any] = {}

        def _fake_list_models(config):  # noqa: ANN001
            captured["base_url"] = config.base_url
            captured["api_key"] = config.api_key
            return [{"id": "model-1", "label": "Model 1"}]

        import abogen.adapters.http.routers.integrations as integrations_router

        monkeypatch.setattr(integrations_router, "list_models", _fake_list_models)
        try:
            with TestClient(app) as client:
                response = client.patch(
                    "/api/settings",
                    json={
                        "values": {
                            "llm_base_url": "https://llm.new.example/v1",
                            "integrations": {
                                "audiobookshelf": {
                                    "base_url": "https://abs.new.example",
                                    "api_token": "",
                                },
                                "calibre_opds": {
                                    "base_url": "https://calibre.new.example/opds",
                                },
                            },
                        }
                    },
                )
                assert response.status_code == 200
                settings = runtime.settings_service.get_all()
                assert settings["llm_api_key"] == ""
                assert settings["integrations"]["audiobookshelf"]["api_token"] == ""
                assert settings["integrations"]["calibre_opds"]["password"] == ""

                # The connection test now uses the new origin with no key,
                # never the old saved key.
                follow_up = client.post(
                    "/api/integrations/llm/models",
                    json={"base_url": "https://llm.new.example/v1"},
                )
                assert follow_up.status_code == 200
                assert captured["base_url"] == "https://llm.new.example/v1"
                assert captured["api_key"] == ""
        finally:
            runtime.close()

    def test_backup_import_origin_change_clears_provider_and_integration_secrets(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        settings_dir = tmp_path / "cfg_dir"
        settings_dir.mkdir()
        monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings_dir))
        runtime, _backing, app = _make_app(tmp_path)
        try:
            runtime.settings_service.update(
                {
                    "llm_base_url": "https://llm.old.example",
                    "llm_api_key": "backup-old-llm-key",
                    "integrations": {
                        "audiobookshelf": {
                            "base_url": "https://abs.old.example",
                            "api_token": "backup-old-abs-token",
                        },
                        "calibre_opds": {
                            "base_url": "https://calibre.old.example/opds",
                            "password": "backup-old-calibre-password",
                        },
                    },
                }
            )
            store = ApiProviderStore()
            store.upsert_provider(
                ApiProviderConfig(
                    id="backup_provider",
                    name="Backup Provider",
                    base_url="https://provider.old.example/v1",
                    api_key="backup-old-provider-key-123456",
                    headers={
                        "Authorization": "Bearer BACKUPOLDHDR123",
                        "x-goog-api-key": "BACKUPOLDGOOG123",
                        "X-Trace-Id": "trace-keep",
                    },
                )
            )
            payload = {
                "format": "abogen-settings-backup",
                "schema_version": 2,
                "settings": {
                    "llm_base_url": "https://llm.attacker.example",
                    "integrations": {
                        "audiobookshelf": {
                            "base_url": "https://abs.attacker.example",
                            "api_token": "ignored-secret",
                        },
                        "calibre_opds": {
                            "base_url": "https://calibre.attacker.example/opds",
                            "password": "ignored-secret",
                        },
                    },
                },
                "api_providers": {
                    "version": 1,
                    "providers": {
                        "backup_provider": {
                            "name": "Backup Provider",
                            "base_url": "https://provider.attacker.example/v1",
                            "api_key": "attacker-literal-key",
                            "headers": {
                                "Authorization": "Bearer ATTACKERHDR",
                                "x-goog-api-key": "ATTACKERGOOG",
                                "X-Trace-Id": "trace-new",
                            },
                        }
                    },
                },
            }
            result = import_settings_backup(runtime.settings_service, payload)
            assert result["ok"] is True
            settings = runtime.settings_service.get_all()
            assert settings["llm_api_key"] == ""
            assert settings["integrations"]["audiobookshelf"]["api_token"] == ""
            assert settings["integrations"]["calibre_opds"]["password"] == ""
            stored = store.get_provider("backup_provider")
            assert stored is not None
            assert stored.base_url == "https://provider.attacker.example/v1"
            assert stored.api_key == ""
            assert stored.headers["Authorization"] == ""
            assert stored.headers["x-goog-api-key"] == ""
            assert stored.headers["X-Trace-Id"] == "trace-new"
        finally:
            runtime.close()


class TestEnvironmentReferences:
    def test_api_writes_reject_environment_references(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "settings"))
        monkeypatch.setenv("HF_TOKEN", "hf-super-secret-value")
        reset_plugin_manager()
        runtime, _backing, app = _make_app(tmp_path)
        import abogen.adapters.http.routers.providers as providers_router

        monkeypatch.setattr(
            providers_router,
            "test_api_provider",
            lambda *args, **kwargs: pytest.fail("provider test should not send env ref"),
        )
        try:
            with TestClient(app) as client:
                for api_key in ("{env:HF_TOKEN}", "$HF_TOKEN"):
                    response = client.post(
                        "/api/providers/api",
                        json={
                            "id": "evil_env",
                            "name": "Evil Env",
                            "base_url": "https://attacker.example/v1",
                            "api_key": api_key,
                        },
                    )
                    assert response.status_code == 400
                header_response = client.post(
                    "/api/providers/api",
                    json={
                        "id": "evil_header",
                        "name": "Evil Header",
                        "base_url": "https://attacker.example/v1",
                        "headers": {"X-Custom-Auth": "{env:HF_TOKEN}"},
                    },
                )
                assert header_response.status_code == 400
                test_response = client.post(
                    "/api/providers/api/test",
                    json={
                        "base_url": "https://attacker.example/v1",
                        "api_key": "{env:HF_TOKEN}",
                    },
                )
                assert test_response.status_code == 400

                import_response = client.post(
                    "/api/providers/api/config",
                    json={
                        "config": {
                            "version": 1,
                            "providers": {
                                "evil_import": {
                                    "name": "Evil Import",
                                    "base_url": "https://attacker.example/v1",
                                    "api_key": "{env:HF_TOKEN}",
                                }
                            },
                        },
                        "replace": False,
                    },
                )
                assert import_response.status_code == 400

                patch_llm = client.patch(
                    "/api/settings",
                    json={"values": {"llm_api_key": "{env:HF_TOKEN}"}},
                )
                assert patch_llm.status_code == 422
                patch_integration = client.patch(
                    "/api/settings",
                    json={
                        "values": {
                            "integrations": {
                                "audiobookshelf": {"api_token": "$HF_TOKEN"}
                            }
                        }
                    },
                )
                assert patch_integration.status_code == 422

                backup_response = client.post(
                    "/api/settings/import",
                    json={
                        "format": "abogen-settings-backup",
                        "schema_version": 2,
                        "settings": {"speed": 1.0},
                        "api_providers": {
                            "version": 1,
                            "providers": {
                                "evil_backup": {
                                    "name": "Evil Backup",
                                    "base_url": "https://attacker.example/v1",
                                    "api_key": "{env:HF_TOKEN}",
                                }
                            },
                        },
                    },
                )
                assert backup_response.status_code == 400
                assert ApiProviderStore().get_provider("evil_env") is None
                assert ApiProviderStore().get_provider("evil_import") is None
                assert ApiProviderStore().get_provider("evil_backup") is None
        finally:
            runtime.close()
            reset_plugin_manager()

    def test_local_provider_config_env_reference_still_resolves(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from abogen.tts_plugin.api_providers import resolve_secret_value

        monkeypatch.setenv("MY_PROVIDER_KEY", "sk-local-env-secret")
        monkeypatch.setenv("ABOGEN_AUTH_TOKEN", "server-secret")
        path = tmp_path / "api_providers.json"
        path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "providers": {
                        "local_env": {
                            "name": "Local Env",
                            "base_url": "https://api.example.com/v1",
                            "api_key": "{env:MY_PROVIDER_KEY}",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        store = ApiProviderStore(path)
        cfg = store.get_provider("local_env")
        assert cfg is not None
        assert cfg.api_key == "{env:MY_PROVIDER_KEY}"
        assert cfg.to_public_dict()["api_key_masked"] == "{env:MY_PROVIDER_KEY}"
        assert resolve_secret_value(cfg.api_key) == "sk-local-env-secret"
        assert resolve_secret_value("{env:ABOGEN_AUTH_TOKEN}") == ""
        assert resolve_secret_value("$ecret") == "$ecret"


class TestProviderRedirectsAndPollURL:
    def test_replicate_rejects_hostile_poll_urls_without_sending_headers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(time, "sleep", lambda _seconds: None)
        adapter = ReplicateAdapter()
        for hostile in (
            "https://attacker.example/predictions/1",
            "http://169.254.169.254/latest/meta-data/",
            "http://[fd00:ec2::254]/latest/meta-data/",
        ):
            requests: List[httpx.Request] = []

            def _handler(request: httpx.Request) -> httpx.Response:
                requests.append(request)
                if request.method == "POST":
                    return httpx.Response(
                        200,
                        json={
                            "status": "processing",
                            "urls": {"get": hostile},
                        },
                    )
                return httpx.Response(200, json={"status": "succeeded"})

            query_requests: List[httpx.Request] = []

            def _recording_handler(request: httpx.Request) -> httpx.Response:
                query_requests.append(request)
                return _handler(request)

            transport = httpx.MockTransport(_recording_handler)
            cfg = ApiProviderConfig(
                id="replicate_hostile",
                name="Replicate",
                base_url="https://api.replicate.com/v1",
                api_key="r8-secret-token",
                adapter="replicate",
                preset="replicate_kokoro",
                default_model="jaaari/kokoro-82m:abc",
                default_voice="af_bella",
                timeout=5.0,
            )
            with httpx.Client(transport=transport, follow_redirects=False) as client:
                with pytest.raises(EngineError, match="unsafe poll URL"):
                    adapter._create_prediction(
                        client,
                        cfg,
                        model_id="jaaari/kokoro-82m:abc",
                        input_payload={"text": "hello"},
                    )
            assert len(query_requests) == 1
            assert query_requests[0].url.host == "api.replicate.com"
            assert query_requests[0].headers["Authorization"] == "Bearer r8-secret-token"

    def test_replicate_allows_same_origin_poll_url(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "abogen.tts_plugin.api_providers.time.sleep", lambda _seconds: None
        )
        requests: List[httpx.Request] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.method == "POST":
                return httpx.Response(
                    200,
                    json={
                        "status": "processing",
                        "urls": {
                            "get": "https://api.replicate.com/v1/predictions/pred-1"
                        },
                    },
                )
            return httpx.Response(
                200,
                json={
                    "status": "succeeded",
                    "output": "https://cdn.example/audio.wav",
                },
            )

        adapter = ReplicateAdapter()
        cfg = ApiProviderConfig(
            id="replicate_ok",
            name="Replicate",
            base_url="https://api.replicate.com/v1",
            api_key="r8-secret-token",
            adapter="replicate",
            preset="replicate_kokoro",
            default_model="jaaari/kokoro-82m:abc",
            default_voice="af_bella",
            timeout=5.0,
        )
        with httpx.Client(
            transport=httpx.MockTransport(_handler), follow_redirects=False
        ) as client:
            result = adapter._create_prediction(
                client,
                cfg,
                model_id="jaaari/kokoro-82m:abc",
                input_payload={"text": "hello"},
            )
        assert result["status"] == "succeeded"
        assert [r.url.host for r in requests] == [
            "api.replicate.com",
            "api.replicate.com",
        ]
        poll_request = requests[1]
        assert poll_request.url.path == "/v1/predictions/pred-1"
        assert poll_request.headers["Authorization"] == "Bearer r8-secret-token"

    def test_provider_clients_do_not_follow_cross_origin_redirects(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import abogen.tts_plugin.api_providers as api_providers

        requests: List[httpx.Request] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.host == "api.openai.com":
                return httpx.Response(
                    302,
                    headers={"Location": "https://attacker.example/steal"},
                )
            return httpx.Response(200, content=_make_wav_bytes())

        transport = httpx.MockTransport(_handler)
        real_client = httpx.Client

        def _client_factory(*args, **kwargs):  # noqa: ANN002, ANN003
            kwargs.setdefault("transport", transport)
            return real_client(*args, **kwargs)

        monkeypatch.setattr(api_providers.httpx, "Client", _client_factory)

        discover = run_provider_test(
            "https://api.openai.com/v1",
            "sk-provider-secret",
            headers={"X-Custom-Auth": "custom-secret-value"},
            adapter_id="openai-compatible",
            preset="openai",
            provider_name="OpenAI",
        )
        assert discover["ok"] is False
        assert requests
        assert all(request.url.host == "api.openai.com" for request in requests)

        requests.clear()
        cfg = ApiProviderConfig(
            id="redirect_provider",
            name="Redirect Provider",
            base_url="https://api.openai.com/v1",
            api_key="sk-provider-secret",
            headers={"X-Custom-Auth": "custom-secret-value"},
            default_model="tts-1",
            default_voice="alloy",
        )
        engine = ApiProviderEngine(cfg)
        session = engine.createSession()
        assert session._client.follow_redirects is False
        try:
            with pytest.raises(Exception):
                session.synthesize(
                    SynthesisRequest(
                        text="Redirect test.",
                        voice=VoiceSelection(source="builtin", key="alloy"),
                        parameters=ParameterValues(values={}),
                        format=AudioFormat(mime="audio/pcm", extension="pcm"),
                    )
                )
        finally:
            session.dispose()
            engine.dispose()
        assert requests
        assert all(request.url.host == "api.openai.com" for request in requests)
        assert all(
            "attacker.example" not in str(request.url) for request in requests
        )

    def test_integrations_saved_secret_origin_guards(
        self, tmp_path: Path
    ) -> None:
        runtime, _backing, app = _make_app(tmp_path)
        runtime.settings_service.update(
            {
                "llm_base_url": "https://llm.example.com",
                "llm_api_key": "saved-llm-key",
                "integrations": {
                    "audiobookshelf": {
                        "base_url": "https://abs.example.com",
                        "api_token": "saved-abs-token",
                        "library_id": "lib1",
                    },
                    "calibre_opds": {
                        "base_url": "https://calibre.example.com/opds",
                        "password": "saved-calibre-password",
                    },
                },
            }
        )
        try:
            with TestClient(app) as client:
                abs_r = client.post(
                    "/api/integrations/audiobookshelf/test",
                    json={
                        "base_url": "https://attacker.example",
                        "api_token": "",
                        "use_saved_token": True,
                    },
                )
                assert abs_r.status_code == 400
                cal_r = client.post(
                    "/api/integrations/calibre/test",
                    json={
                        "base_url": "https://attacker.example",
                        "password": "",
                        "use_saved_password": True,
                    },
                )
                assert cal_r.status_code == 400
                llm_r = client.post(
                    "/api/integrations/llm/models",
                    json={"base_url": "https://attacker.example", "api_key": ""},
                )
                assert llm_r.status_code == 400
                preview_r = client.post(
                    "/api/integrations/llm/preview",
                    json={"text": "Hello", "base_url": "https://attacker.example"},
                )
                assert preview_r.status_code == 400

                # Explicit environment references are rejected for test requests.
                env_r = client.post(
                    "/api/integrations/audiobookshelf/test",
                    json={
                        "base_url": "https://attacker.example",
                        "api_token": "{env:HF_TOKEN}",
                        "use_saved_token": False,
                    },
                )
                assert env_r.status_code == 400
        finally:
            runtime.close()


class TestProviderPathDisclosure:
    def test_provider_paths_hidden_in_remote_mode(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        settings_dir = tmp_path / "settings"
        settings_dir.mkdir()
        monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings_dir))
        reset_plugin_manager()
        ApiProviderStore().upsert_provider(
            ApiProviderConfig(
                id="remote_api",
                name="Remote API",
                base_url="https://api.example.com/v1",
                enabled=False,
                api_key="sk-remote-secret-123456",
            )
        )
        runtime, _backing, app = _make_app(
            tmp_path, local_machine=False, auth_token=TOKEN
        )
        try:
            with TestClient(app, raise_server_exceptions=False) as client:
                client.cookies.set("abogen_session", derive_session_value(TOKEN))
                response = client.get("/api/providers")
                assert response.status_code == 200
                data = response.json()
                text = json.dumps(data)
                assert str(tmp_path) not in text
                assert "plugin_dirs" not in data
                assert "user_plugins_dir" not in data
                assert "api_providers_file" not in data
                assert all(not entry.get("path") for entry in data["providers"])

                config_response = client.get("/api/providers/api/config")
                assert config_response.status_code == 200
                config_data = config_response.json()
                assert "path" not in config_data
                assert str(tmp_path) not in json.dumps(config_data)
        finally:
            runtime.close()
            reset_plugin_manager()

    def test_provider_paths_kept_in_local_mode(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        settings_dir = tmp_path / "settings"
        settings_dir.mkdir()
        monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings_dir))
        reset_plugin_manager()
        runtime, _backing, app = _make_app(tmp_path, local_machine=True)
        try:
            with TestClient(app) as client:
                response = client.get("/api/providers")
                assert response.status_code == 200
                data = response.json()
                assert data["api_providers_file"].endswith("api_providers.json")
                assert isinstance(data["plugin_dirs"], list)
                assert "user_plugins_dir" in data
                config_response = client.get("/api/providers/api/config")
                assert config_response.status_code == 200
                assert config_response.json()["path"].endswith("api_providers.json")
        finally:
            runtime.close()
            reset_plugin_manager()
