"""Tests for JSON-configured API TTS providers, OpenAI-compatible synthesis, and HTTP endpoints."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Dict, List

import httpx
import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.application.settings_service import SettingsService
from abogen.domain.audio_buffer import SAMPLE_RATE
from abogen.tts_plugin.api_providers import (
    ApiModelEntry,
    ApiProviderConfig,
    ApiProviderStore,
    OpenAICompatibleTTSEngine,
    mask_secret,
    resolve_secret_value,
)
from abogen.tts_plugin.plugin_manager import PluginManager, reset_plugin_manager
from abogen.tts_plugin.types import (
    AudioFormat,
    ParameterValues,
    SynthesisRequest,
    VoiceSelection,
)


def _make_wav_bytes(sample_rate: int = 24000, seconds: float = 0.25, channels: int = 1) -> bytes:
    frames = max(1, int(sample_rate * seconds))
    t = np.linspace(0.0, seconds, frames, endpoint=False, dtype=np.float32)
    wave = 0.2 * np.sin(2.0 * np.pi * 440.0 * t).astype(np.float32)
    if channels > 1:
        wave = np.stack([wave for _ in range(channels)], axis=1)
    buf = io.BytesIO()
    sf.write(buf, wave, sample_rate, format="WAV")
    return buf.getvalue()


def _make_runtime(tmp_path: Path):
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    backing: Dict[str, Any] = {}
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


class TestSecretHelpers:
    def test_resolve_and_mask_env_refs(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MY_PROVIDER_KEY", "sk-secret-value-123456")
        assert resolve_secret_value("{env:MY_PROVIDER_KEY}") == "sk-secret-value-123456"
        assert resolve_secret_value("$MY_PROVIDER_KEY") == "sk-secret-value-123456"
        assert resolve_secret_value("{env:UNSET_PROVIDER_VAR_XYZ}") == ""
        assert resolve_secret_value("literal-token") == "literal-token"
        # ABOGEN_* variables hold this server's own secrets (sign-in
        # token etc.) and must never resolve into a provider secret.
        monkeypatch.setenv("ABOGEN_AUTH_TOKEN", "server-secret-value")
        assert resolve_secret_value("{env:ABOGEN_AUTH_TOKEN}") == ""

        assert mask_secret("{env:MY_PROVIDER_KEY}") == "{env:MY_PROVIDER_KEY}"
        assert mask_secret("$MY_PROVIDER_KEY") == "$MY_PROVIDER_KEY"
        assert mask_secret("sk-1234567890abcd") == "sk-•••abcd"
        assert mask_secret("short") == "••••"
        assert mask_secret("") == ""


class TestApiProviderStore:
    def test_crud_and_providers_json_roundtrip(self, tmp_path: Path) -> None:
        store = ApiProviderStore(tmp_path / "api_providers.json")
        cfg = ApiProviderConfig(
            id="my_openai",
            name="My OpenAI",
            base_url="https://api.openai.com/v1",
            api_key="sk-live-secret-9999",
            default_model="gpt-4o-mini-tts",
            default_voice="nova",
            models=[
                ApiModelEntry(id="gpt-4o-mini-tts", name="GPT-4o Mini TTS"),
                ApiModelEntry(id="tts-1", name="TTS-1"),
            ],
            voices=["nova", "alloy"],
            preset="openai",
        )
        store.upsert_provider(cfg)

        loaded = store.get_provider("my_openai")
        assert loaded is not None
        assert loaded.name == "My OpenAI"
        assert loaded.api_key == "sk-live-secret-9999"
        assert [m.id for m in loaded.resolved_models()] == ["gpt-4o-mini-tts", "tts-1"]

        # Empty key with preserve_existing_key keeps stored secret
        updated = ApiProviderConfig(
            id="my_openai",
            name="My OpenAI Renamed",
            base_url="https://api.openai.com/v1",
            api_key="",
            default_model="tts-1",
            default_voice="alloy",
            models=[ApiModelEntry(id="tts-1", name="TTS-1")],
            voices=["alloy"],
        )
        store.upsert_provider(updated, preserve_existing_key=True)
        reloaded = store.get_provider("my_openai")
        assert reloaded is not None
        assert reloaded.name == "My OpenAI Renamed"
        assert reloaded.api_key == "sk-live-secret-9999"

        # Export masked JSON and re-import without clobbering secret
        exported = store.export_providers_json(include_masked_only=True)
        assert exported["version"] == 1
        assert exported["providers"]["my_openai"]["api_key"] == "sk-•••9999"

        exported["providers"]["kokoro_local"] = {
            "name": "Kokoro Local",
            "base_url": "http://localhost:8880/v1",
            "api_key": "",
            "default_model": "kokoro",
            "default_voice": "af_heart",
            "models": [{"id": "kokoro", "name": "Kokoro"}],
            "voices": ["af_heart"],
        }
        store.import_providers_json(exported, replace=True)
        assert store.get_provider("my_openai") is not None
        assert store.get_provider("my_openai").api_key == "sk-live-secret-9999"
        assert store.get_provider("kokoro_local") is not None

        assert store.delete_provider("kokoro_local") is True
        assert store.delete_provider("nonexistent") is False


class TestOpenAICompatibleEngine:
    def test_synthesize_resamples_stereo_44k_and_chunks_long_text(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        wav_44k_stereo = _make_wav_bytes(sample_rate=44100, seconds=0.2, channels=2)
        captured_payloads: List[Dict[str, Any]] = []

        class _FakeResponse:
            status_code = 200
            reason_phrase = "OK"
            text = ""
            content = wav_44k_stereo

        def _fake_post(self, url: str, headers=None, json=None):  # noqa: ANN001
            captured_payloads.append({"url": url, "headers": headers or {}, "json": json or {}})
            return _FakeResponse()

        monkeypatch.setattr(httpx.Client, "post", _fake_post)

        cfg = ApiProviderConfig(
            id="openai_test",
            name="OpenAI Test",
            base_url="https://api.openai.com/v1",
            api_key="sk-test-token",
            default_model="gpt-4o-mini-tts",
            default_voice="nova",
            models=[ApiModelEntry(id="gpt-4o-mini-tts", name="GPT-4o Mini TTS")],
            voices=["nova", "alloy"],
        )
        engine = OpenAICompatibleTTSEngine(cfg)
        session = engine.createSession()
        try:
            # Build text exceeding 3800 chars so engine chunks into multiple segments
            long_sentence = ("This is a synthetic sentence for testing chunking behavior. " * 90).strip()
            req = SynthesisRequest(
                text=long_sentence,
                voice=VoiceSelection(source="builtin", key="alloy"),
                parameters=ParameterValues(values={"speed": 1.2, "model": "tts-1-hd"}),
                format=AudioFormat(mime="audio/pcm", extension="pcm"),
            )
            result = session.synthesize(req)
        finally:
            session.dispose()
            engine.dispose()

        assert len(captured_payloads) >= 2
        first = captured_payloads[0]
        assert first["url"] == "https://api.openai.com/v1/audio/speech"
        assert first["headers"]["Authorization"] == "Bearer sk-test-token"
        assert first["json"]["model"] == "tts-1-hd"
        assert first["json"]["voice"] == "alloy"
        assert first["json"]["speed"] == 1.2
        assert first["json"]["response_format"] == "wav"

        # Output invariant: mono 24kHz float32 + one segment per chunk
        assert len(result.segments) == len(captured_payloads)
        expected_samples_per_chunk = int(round(0.2 * SAMPLE_RATE))
        for seg in result.segments:
            assert seg.sample_rate == SAMPLE_RATE
            arr = np.frombuffer(seg.audio, dtype=np.float32)
            assert abs(arr.shape[0] - expected_samples_per_chunk) <= 2
        merged = np.frombuffer(result.data, dtype=np.float32)
        assert merged.shape[0] == sum(len(s.audio) // 4 for s in result.segments)
        assert result.duration.seconds == pytest.approx(merged.shape[0] / float(SAMPLE_RATE), rel=1e-3)


class TestPluginManagerAndHttpApi:
    def test_plugin_manager_discovers_enabled_api_providers_only(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path))
        store = ApiProviderStore()
        store.upsert_provider(
            ApiProviderConfig(
                id="enabled_api",
                name="Enabled API",
                base_url="http://localhost:8880/v1",
                enabled=True,
                models=[ApiModelEntry(id="kokoro", name="Kokoro")],
                voices=["af_heart"],
            )
        )
        store.upsert_provider(
            ApiProviderConfig(
                id="disabled_api",
                name="Disabled API",
                base_url="http://localhost:8881/v1",
                enabled=False,
                models=[ApiModelEntry(id="m1", name="M1")],
                voices=["v1"],
            )
        )

        mgr = PluginManager()
        mgr.discover()
        ids = {m.id for m in mgr.list_plugins()}
        assert "enabled_api" in ids
        assert "disabled_api" not in ids
        assert mgr.get_plugin_source("enabled_api") == "api"

    def test_providers_api_crud_test_config_and_default_model(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path))
        reset_plugin_manager()
        runtime, backing = _make_runtime(tmp_path)
        app = create_api_app(runtime, static_dir=tmp_path / "no_static")

        orig_get = httpx.Client.get

        def _fake_get(self, url: str, headers=None, **kwargs):  # noqa: ANN001
            if str(url).startswith("/") or "testserver" in str(url):
                return orig_get(self, url, headers=headers, **kwargs)

            class _Resp:
                reason_phrase = "OK"
                text = ""

                def __init__(self, status_code: int, payload: Dict[str, Any]) -> None:
                    self.status_code = status_code
                    self._payload = payload

                def json(self) -> Dict[str, Any]:
                    return self._payload

            if str(url).endswith("/models"):
                return _Resp(200, {"data": [{"id": "gpt-4o-mini-tts"}, {"id": "tts-1"}]})
            if str(url).endswith("/audio/voices"):
                return _Resp(200, {"voices": ["nova", "alloy"]})
            return _Resp(404, {})

        monkeypatch.setattr(httpx.Client, "get", _fake_get)

        try:
            with TestClient(app) as client:
                r_init = client.get("/api/providers")
                assert r_init.status_code == 200
                init_data = r_init.json()
                assert "presets" in init_data and len(init_data["presets"]) >= 4
                assert init_data["api_providers_file"].endswith("api_providers.json")
                kokoro = next(p for p in init_data["providers"] if p["id"] == "kokoro")
                assert kokoro["kind"] == "local"
                assert len(kokoro["models"]) >= 1

                # Test connection discovery
                r_test = client.post(
                    "/api/providers/api/test",
                    json={"base_url": "https://api.openai.com/v1", "api_key": "sk-12345"},
                )
                assert r_test.status_code == 200
                test_data = r_test.json()
                assert test_data["ok"] is True
                assert [m["id"] for m in test_data["models"]] == ["gpt-4o-mini-tts", "tts-1"]
                assert test_data["voices"] == ["nova", "alloy"]

                # Upsert JSON-configured API provider
                r_up = client.post(
                    "/api/providers/api",
                    json={
                        "id": "custom_openai",
                        "name": "Custom OpenAI",
                        "base_url": "https://api.openai.com/v1",
                        "api_key": "{env:OPENAI_API_KEY}",
                        "default_model": "gpt-4o-mini-tts",
                        "default_voice": "nova",
                        "models": [{"id": "gpt-4o-mini-tts", "name": "GPT-4o Mini TTS"}],
                        "voices": ["nova", "alloy"],
                        "preset": "openai",
                    },
                )
                assert r_up.status_code == 200
                up_data = r_up.json()
                custom = next(p for p in up_data["providers"] if p["id"] == "custom_openai")
                assert custom["source"] == "api"
                assert custom["kind"] == "openai-compatible"
                assert custom["api_key_masked"] == "{env:OPENAI_API_KEY}"

                # Set default provider + model + voice
                r_def = client.post(
                    "/api/providers/default",
                    json={
                        "provider_id": "custom_openai",
                        "default_model": "gpt-4o-mini-tts",
                        "default_voice": "nova",
                    },
                )
                assert r_def.status_code == 200
                def_data = r_def.json()
                assert def_data["tts_provider"] == "custom_openai"
                assert def_data["tts_model"] == "gpt-4o-mini-tts"
                assert backing["tts_provider"] == "custom_openai"
                assert backing["tts_model"] == "gpt-4o-mini-tts"
                assert backing["voice"] == "nova"
                assert "default_tts_provider" not in backing

                # Export & import raw provider JSON config
                r_cfg = client.get("/api/providers/api/config")
                assert r_cfg.status_code == 200
                cfg_payload = r_cfg.json()["config"]
                assert "custom_openai" in cfg_payload["providers"]

                cfg_payload["providers"]["local_kokoro"] = {
                    "name": "Local Kokoro",
                    "base_url": "http://localhost:8880/v1",
                    "default_model": "kokoro",
                    "default_voice": "af_heart",
                    "models": ["kokoro"],
                    "voices": ["af_heart"],
                }
                r_imp = client.post(
                    "/api/providers/api/config",
                    json={"config": cfg_payload, "replace": True},
                )
                assert r_imp.status_code == 200
                imp_ids = {p["id"] for p in r_imp.json()["providers"]}
                assert {"custom_openai", "local_kokoro"}.issubset(imp_ids)

                # Delete API provider
                r_del = client.delete("/api/providers/api/local_kokoro")
                assert r_del.status_code == 200
                del_ids = {p["id"] for p in r_del.json()["providers"]}
                assert "local_kokoro" not in del_ids
        finally:
            reset_plugin_manager()
