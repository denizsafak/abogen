"""Tests for Phase B1/B2 optional local TTS plugins and API provider presets."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from abogen.domain import cloned_voices
from abogen.tts_plugin.api_providers import (
    API_PROVIDER_PRESETS,
    ApiProviderConfig,
    BreezeApiAdapter,
    ReplicateAdapter,
    get_adapter,
)
from abogen.tts_plugin.errors import ModelNotFoundError
from abogen.tts_plugin.plugin_manager import PluginManager
from abogen.tts_plugin.types import (
    AudioFormat,
    ParameterValues,
    SynthesisRequest,
    VoiceSelection,
)


def _wav_bytes(duration_s: float = 4.0, sr: int = 24000) -> bytes:
    samples = 0.2 * np.sin(2.0 * np.pi * 220.0 * np.arange(int(duration_s * sr)) / sr).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, samples, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _make_request(voice_key: str, *, speed: float = 1.0, language: str = "en-US", params: dict | None = None) -> SynthesisRequest:
    values = {"speed": speed, "language": language}
    if params:
        values.update(params)
    return SynthesisRequest(
        text="Chapters begin quietly at dawn.",
        voice=VoiceSelection(source="builtin", key=voice_key),
        parameters=ParameterValues(values=values),
        format=AudioFormat(mime="audio/wav", extension="wav"),
    )


def _indextts_infer(
    *,
    spk_audio_prompt: str,
    text: str,
    output_path: str,
    lang: str,
    verbose: bool = False,
    **kwargs,
) -> str:
    """Test double matching the real IndexTTS 2.5 infer() file contract."""
    del spk_audio_prompt, text, verbose, kwargs
    sf.write(
        output_path,
        np.ones(2400, dtype=np.float32),
        24000,
        format="WAV",
        subtype="PCM_16",
    )
    return output_path


def test_builtin_discovery_includes_all_optional_plugins() -> None:
    mgr = PluginManager()
    ids = {m.id for m in mgr.list_plugins()}
    expected = {
        "kokoro",
        "supertonic",
        "kitten_tts",
        "pocket_tts",
        "chatterbox",
        "qwen3_tts",
        "voxcpm",
        "audio8_tts",
        "dots_tts",
        "index_tts",
        "breeze_tts_2",
        "omnivoice",
    }
    assert expected.issubset(ids)






def test_new_api_presets_and_adapters(monkeypatch) -> None:
    for preset_id in ("localai", "replicate_kokoro", "replicate_chatterbox", "breeze_api"):
        assert preset_id in API_PROVIDER_PRESETS

    rep_cfg = ApiProviderConfig(
        id="rep1",
        name="Replicate Kokoro",
        base_url="https://api.replicate.com",
        api_key="r8_test_secret",
        preset="replicate_kokoro",
        adapter="replicate",
        default_model="jaaari/kokoro-82m:testver",
        default_voice="af_bella",
    )
    assert isinstance(get_adapter(rep_cfg), ReplicateAdapter)

    audio_payload = _wav_bytes(duration_s=1.0)

    class _FakeClient:
        def post(self, url, headers=None, json=None, timeout=None):
            if "predictions" in url:
                return SimpleNamespace(
                    status_code=200,
                    text="",
                    json=lambda: {
                        "status": "succeeded",
                        "output": ["https://cdn.example.com/audio.wav"],
                    },
                )
            return SimpleNamespace(status_code=200, text="", content=audio_payload, json=lambda: {})

        def get(self, url, headers=None, params=None, timeout=None):
            if url.endswith("/v1/account"):
                return SimpleNamespace(status_code=200, text="", json=lambda: {"username": "tester"})
            if url.endswith("/v1/models"):
                return SimpleNamespace(
                    status_code=200,
                    text="",
                    json=lambda: {"models": [{"model_id": "breeze-tts-2", "name": "Breeze TTS 2"}]},
                )
            if url.endswith("/v1/voices"):
                return SimpleNamespace(
                    status_code=200,
                    text="",
                    json=lambda: {"voices": [{"voice_id": "warm_narrator"}]},
                )
            return SimpleNamespace(status_code=200, text="", content=audio_payload)

    fake_client = _FakeClient()
    monkeypatch.setattr("abogen.tts_plugin.api_providers.validate_base_url", lambda url: url)

    rep_adapter = ReplicateAdapter()
    models, voices = rep_adapter.discover(fake_client, rep_cfg, timeout=5.0)
    assert models and voices
    wav = rep_adapter.synthesize_chunk(
        fake_client,
        rep_cfg,
        model_id="jaaari/kokoro-82m:testver",
        voice_id="af_bella",
        text="Hello world",
        speed=1.1,
    )
    assert wav == audio_payload

    breeze_cfg = ApiProviderConfig(
        id="breeze1",
        name="BreezeBlue API",
        base_url="https://api.breezeblue.ai",
        api_key="bb_test_secret",
        preset="breeze_api",
        adapter="breeze-api",
        default_model="breeze-tts-2",
        default_voice="default",
    )
    assert isinstance(get_adapter(breeze_cfg), BreezeApiAdapter)
    breeze_adapter = BreezeApiAdapter()
    b_models, b_voices = breeze_adapter.discover(fake_client, breeze_cfg, timeout=5.0)
    assert json.loads(json.dumps(b_models))[0]["id"] == "breeze-tts-2"
    assert b_voices == ["warm_narrator"]
    b_wav = breeze_adapter.synthesize_chunk(
        fake_client,
        breeze_cfg,
        model_id="breeze-tts-2",
        voice_id="warm_narrator",
        text="Testing BreezeBlue",
        speed=1.0,
    )
    assert b_wav == audio_payload












def _install_fake_qwen3_tts(monkeypatch, calls: list[dict]) -> None:
    """Install a stand-in ``qwen_tts`` module recording loader kwargs."""
    import sys
    import types

    class _FakeQwen3TTSModel:
        @staticmethod
        def from_pretrained(model_path, **kwargs):
            calls.append(dict(kwargs))
            return SimpleNamespace(model=None, device="cpu")

    module = types.ModuleType("qwen_tts")
    module.Qwen3TTSModel = _FakeQwen3TTSModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "qwen_tts", module)




















def test_http_designed_voices_clone_update_provider_params_and_preview_instruct(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from abogen.adapters.http.app import create_api_app
    from abogen.adapters.http.runtime import create_default_runtime
    from abogen.application.settings_service import SettingsService

    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(tmp_path / "clones"))
    monkeypatch.setenv("ABOGEN_DESIGNED_VOICES_PATH", str(tmp_path / "designed_voices.json"))
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir()
    outputs.mkdir()
    backing: dict = {}
    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=True,
        host_mode="desktop",
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            headers = {"X-Abogen-Client": "1"}

            # Settings registry persists schema-driven model_configs cleanly
            patched = client.patch(
                "/api/settings",
                headers=headers,
                json={
                    "values": {
                        "model_configs": {
                            "omnivoice": {
                                "request_options": {
                                    "num_inference_steps": 16,
                                    "guidance_scale": 2.5,
                                },
                                "session_options": {},
                            }
                        }
                    }
                },
            )
            assert patched.status_code == 200
            assert (
                patched.json()["settings"]["model_configs"]["omnivoice"]["request_options"][
                    "num_inference_steps"
                ]
                == 16
            )

            # Design schema & CRUD
            schema = client.get("/api/voices/designed/schema")
            assert schema.status_code == 200
            assert "en" in schema.json()["omnivoice"]

            bad = client.post(
                "/api/voices/designed",
                headers=headers,
                json={"provider_id": "omnivoice", "name": "Bad", "instruct": "female, warm narrator"},
            )
            assert bad.status_code == 400

            good = client.post(
                "/api/voices/designed",
                headers=headers,
                json={
                    "provider_id": "omnivoice",
                    "name": "Deep British",
                    "instruct": "male, british accent, low pitch",
                    "language_mode": "en",
                    "attributes": {"gender": "male", "accent": "british accent", "pitch": "low pitch"},
                },
            )
            assert good.status_code == 201
            vid = good.json()["voice"]["id"]

            # Clone update endpoint
            created = client.post(
                "/api/voices/clones",
                headers=headers,
                data={"name": "Before", "transcript": "hi", "consent_confirmed": "true"},
                files={"file": ("ref.wav", _wav_bytes(4.0), "audio/wav")},
            )
            assert created.status_code == 201
            cid = created.json()["voice"]["id"]
            upd = client.put(
                f"/api/voices/clones/{cid}",
                headers=headers,
                json={"name": "After", "transcript": "updated words"},
            )
            assert upd.status_code == 200
            assert upd.json()["voice"]["name"] == "After"
            assert upd.json()["voice"]["transcript"] == "updated words"

            # Preview forwards saved provider_params + request instruct override
            captured: dict = {}

            def _fake_preview(**kwargs):
                captured.update(kwargs)
                return _wav_bytes(1.0)

            monkeypatch.setattr("abogen.adapters.http.routers.voices.generate_preview_wav", _fake_preview)
            prev = client.post(
                "/api/voices/preview",
                headers=headers,
                json={
                    "text": "Preview sentence.",
                    "voice": "default",
                    "tts_provider": "omnivoice",
                    "instruct": "female, whisper",
                },
            )
            assert prev.status_code == 200
            assert captured["provider_params"]["num_inference_steps"] == 16
            assert captured["provider_params"]["instruct"] == "female, whisper"

            # Delete designed voice & clone
            assert client.delete(f"/api/voices/designed/{vid}", headers=headers).json()["deleted"] is True
            assert client.delete(f"/api/voices/clones/{cid}", headers=headers).json()["deleted"] is True
    finally:
        runtime.close()


def test_breeze_tts_2_provider_exposes_only_clone_and_design_voices(tmp_path, monkeypatch) -> None:
    """Breeze-TTS-2 ships no preset speakers: only saved clones and designs."""
    from fastapi.testclient import TestClient

    from abogen.adapters.http.app import create_api_app
    from abogen.adapters.http.runtime import create_default_runtime
    from abogen.application.settings_service import SettingsService
    from abogen.domain import designed_voices

    clone_dir = tmp_path / "clones"
    designed_path = tmp_path / "designed_voices.json"
    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(clone_dir))
    monkeypatch.setenv("ABOGEN_DESIGNED_VOICES_PATH", str(designed_path))

    cloned_voices.save_cloned_voice(
        name="Reference narrator",
        audio_bytes=_wav_bytes(4.0),
        filename="reference.wav",
        transcript="Chapters begin quietly at dawn.",
        consent_confirmed=True,
        base_dir=clone_dir,
        engine_id="breeze_tts_2",
    )
    designed_voices.save_designed_voice(
        provider_id="breeze_tts_2",
        name="Warm studio",
        instruct="warm, close microphone, slow pace",
        base_dir=designed_path,
    )

    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir()
    outputs.mkdir()
    backing: dict = {}
    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=True,
        host_mode="desktop",
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            response = client.get("/api/providers")
            assert response.status_code == 200
            providers = response.json()["providers"]
            breeze = next(p for p in providers if p["id"] == "breeze_tts_2")

            voice_ids = [voice["id"] for voice in breeze["voices"]]
            assert voice_ids, "saved clone and designed voices must stay listed"
            assert all(
                voice_id.startswith(("clone:", "design:")) for voice_id in voice_ids
            ), voice_ids
            assert "default" not in voice_ids
            assert "narrator_warm" not in voice_ids
            assert "narrator_clear" not in voice_ids
            assert breeze["default_voice"] in voice_ids
    finally:
        runtime.close()

    # The plugin manifest must not advertise built-in preset voices either.
    manifest = PluginManager().get_plugin("breeze_tts_2")["manifest"]
    assert tuple(manifest.voices) == ()
    assert "voice_list" not in manifest.capabilities


def test_designed_takes_request_defaults_to_a_single_take() -> None:
    """The voice designer asks for one preview take unless told otherwise."""
    from abogen.adapters.http.routers.voices import DesignedTakesRequest

    request = DesignedTakesRequest(text="Preview sentence.")
    assert request.count == 1
    # The range still allows explicit multi-take requests.
    assert DesignedTakesRequest(text="Preview sentence.", count=2).count == 2








class _FakeHttpResponse:
    """Minimal urllib response double for the audio.cpp HTTP tests."""

    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self.status = status

    def read(self) -> bytes:
        return self._body

    def getcode(self) -> int:
        return self.status

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, *exc_info) -> bool:
        return False


class _RecordingOpener:
    """Capture every request and answer with one canned response body."""

    def __init__(self, body: bytes) -> None:
        self.requests: list = []
        self.body = body

    def open(self, request, timeout=None):
        del timeout
        self.requests.append(request)
        return _FakeHttpResponse(self.body)

    def last_json(self) -> dict:
        return json.loads(self.requests[-1].data.decode("utf-8"))


def _base64_wav_json(sample_rate: int = 24000, seconds: float = 0.1) -> bytes:
    """Build the ``{"audio": "<base64 WAV>"}`` body the server returns."""
    samples = np.full(int(sample_rate * seconds), 0.25, dtype=np.float32)
    buf = io.BytesIO()
    sf.write(buf, samples, sample_rate, format="WAV", subtype="PCM_16")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return json.dumps({"audio": encoded}).encode("utf-8")


CLONE_DIRECTION_ENGINES = frozenset(
    {
        "breeze_tts_2",
        "cosyvoice",
        "index_tts",
        "voxcpm",
        "omnivoice",
        "irodori_tts",
        "irodori_tts_v5",
        "m5_tts",
        "ming3_tts",
        "moss_tts_v15",
        "moss_ttsd",
    }
)

# Checkpoints in a direction-capable family that lack the caption/style path.
CLONE_DIRECTION_DISABLED_VARIANTS = frozenset(
    {
        "irodori_tts_500m_v3_q8_0",
        "irodori_tts_500m_v3_f16",
        "voxcpm2_vocalrender_pro",
    }
)


def test_clone_direction_is_declared_per_variant() -> None:
    """Only engines that can combine cloning with a direction advertise it."""
    from abogen.domain.engine_manifest import CAPABILITY_VOICE_CLONING, iter_variants

    for engine, variant in iter_variants():
        expected = (
            engine.id in CLONE_DIRECTION_ENGINES
            and variant.id not in CLONE_DIRECTION_DISABLED_VARIANTS
        )
        assert variant.supports_clone_direction is expected, variant.id
        assert variant.to_dict()["supports_clone_direction"] is expected
        if expected:
            assert CAPABILITY_VOICE_CLONING in variant.capabilities, variant.id

    # Engines that clone without a direction must stay False.
    from abogen.domain.engine_manifest import get_engine

    for engine_id in ("kokoro", "qwen3_tts", "pocket_tts", "supertonic"):
        manifest = get_engine(engine_id)
        assert manifest is not None
        assert all(
            variant.supports_clone_direction is False
            for variant in manifest.variants
        ), engine_id


def test_index_and_voxcpm_declare_clone_direction_parameters() -> None:
    manager = PluginManager()
    index_engine = manager.get_plugin("index_tts")["manifest"].engine
    index_params = {param.id: param for param in index_engine.parameters}
    assert "emo_text" in index_params
    assert index_params["emo_text"].type == "string"
    assert index_params["emo_text"].default == ""

    vox_engine = manager.get_plugin("voxcpm")["manifest"].engine
    vox_params = {param.id: param for param in vox_engine.parameters}
    assert "instruct" in vox_params
    assert vox_params["instruct"].type == "string"
    assert vox_params["instruct"].default == ""




def test_http_cloned_voice_instruct_persists_lists_and_previews(
    tmp_path, monkeypatch
) -> None:
    """Voice direction survives create, update, /api/providers and draft preview."""
    from fastapi.testclient import TestClient

    from abogen.adapters.http.app import create_api_app
    from abogen.adapters.http.runtime import create_default_runtime
    from abogen.application.settings_service import SettingsService

    monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(tmp_path / "clones"))
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir()
    outputs.mkdir()
    backing: dict = {}
    runtime = create_default_runtime(
        db_path=tmp_path / "abogen.db",
        uploads_dir=uploads,
        outputs_dir=outputs,
        fs_roots=[uploads, outputs],
        local_machine=True,
        host_mode="desktop",
        auto_start_worker=False,
        register_shutdown=False,
    )
    runtime.settings_service = SettingsService(
        load_fn=lambda: dict(backing),
        save_fn=lambda cfg: backing.clear() or backing.update(cfg),
    )
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            headers = {"X-Abogen-Client": "1"}
            created = client.post(
                "/api/voices/clones",
                headers=headers,
                data={
                    "name": "Instructed Clone",
                    "transcript": "Chapters begin quietly at dawn.",
                    "consent_confirmed": "true",
                    "engine_id": "index_tts",
                    "instruct": "  Warm, close microphone.  ",
                },
                files={"file": ("ref.wav", _wav_bytes(4.0), "audio/wav")},
            )
            assert created.status_code == 201
            voice = created.json()["voice"]
            cid = voice["id"]
            assert voice["instruct"] == "Warm, close microphone."

            updated = client.put(
                f"/api/voices/clones/{cid}",
                headers=headers,
                json={"instruct": "Measured and grave."},
            )
            assert updated.status_code == 200
            assert updated.json()["voice"]["instruct"] == "Measured and grave."

            providers = client.get("/api/providers").json()["providers"]
            index = next(p for p in providers if p["id"] == "index_tts")
            entry = next(
                v for v in index["voices"] if v["id"] == f"clone:{cid}"
            )
            assert entry["instruct"] == "Measured and grave."

            captured: dict = {}

            def _fake_preview(**kwargs):
                captured.update(kwargs)
                return _wav_bytes(1.0)

            monkeypatch.setattr(
                "abogen.adapters.http.routers.voices.generate_preview_wav",
                _fake_preview,
            )
            preview = client.post(
                "/api/voices/clones/preview",
                headers=headers,
                data={
                    "text": "Preview sentence.",
                    "tts_provider": "index_tts",
                    "instruct": "Whisper it.",
                },
                files={"file": ("ref.wav", _wav_bytes(4.0), "audio/wav")},
            )
            assert preview.status_code == 200
            assert captured["instruct"] == "Whisper it."
    finally:
        runtime.close()

