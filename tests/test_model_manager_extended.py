"""Tests for B3 shared model catalog, downloads, integrity, install, and B4 clones HTTP API."""

from __future__ import annotations

import hashlib
import io
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from abogen.adapters.http.app import create_api_app
from abogen.adapters.http.runtime import create_default_runtime
from abogen.application.events import EventBus, EventEnvelope
from abogen.application.model_manager import (
    ENGINE_INSTALL_PACKAGES,
    ModelManager,
    check_disk_space,
    filter_install_packages,
    resumable_download_file,
    verify_file_sha256,
)
from abogen.application.settings_service import SettingsService
from abogen.domain.engine_manifest import get_engine, get_variant
from abogen.domain.model_paths import resolve_hf_hub_cache, resolve_models_dir


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never read a real user config.json while testing model defaults."""
    settings = tmp_path / "settings"
    settings.mkdir(exist_ok=True)
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(settings))
    monkeypatch.delenv("ABOGEN_HF_HOME", raising=False)
    monkeypatch.delenv("ABOGEN_HF_HOME_AUTO", raising=False)


def _make_wav_bytes(duration_s: float = 4.0, sr: int = 24000) -> bytes:
    pcm = (0.2 * np.sin(2.0 * np.pi * 210.0 * np.arange(int(duration_s * sr)) / sr)).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, pcm, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def _make_runtime(tmp_path: Path):
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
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
    return runtime, backing


def test_disk_space_sha256_and_resumable_download(monkeypatch, tmp_path: Path) -> None:
    assert check_disk_space(tmp_path, 1024) > 0
    with pytest.raises(OSError, match="Not enough disk space"):
        check_disk_space(tmp_path, 10**18)

    payload = b"Abogen-Model-Weights-Stream-Test-Data" * 40
    expected_sha = hashlib.sha256(payload).hexdigest()
    target = tmp_path / "weights.onnx"
    part = target.with_name("weights.onnx.part")
    part.write_bytes(payload[:200])

    seen_headers: list[dict] = []

    class _StreamResp:
        def __init__(self, content: bytes, status_code: int = 206):
            self._content = content
            self.status_code = status_code
            self.headers = {"Content-Length": str(len(content))}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            return None

        def iter_bytes(self, chunk_size: int = 65536):
            for idx in range(0, len(self._content), chunk_size):
                yield self._content[idx : idx + chunk_size]

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            del args, kwargs

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method: str, url: str, headers=None):
            del method, url
            seen_headers.append(dict(headers or {}))
            start = 0
            if headers and "Range" in headers:
                start = int(headers["Range"].split("=")[1].rstrip("-"))
            return _StreamResp(payload[start:], status_code=206 if start else 200)

    monkeypatch.setattr("abogen.application.model_manager.httpx.Client", _FakeClient)

    ok = resumable_download_file(
        "https://huggingface.co/example/model.onnx",
        target,
        expected_sha256=expected_sha,
    )
    assert ok is True
    assert seen_headers[0].get("Range") == "bytes=200-"
    assert target.read_bytes() == payload
    assert not part.exists()
    assert verify_file_sha256(target, expected_sha) is True

    # Cancellation leaves partial file intact and returns False cleanly
    cancel_ev = threading.Event()
    cancel_ev.set()
    target2 = tmp_path / "cancelled.onnx"
    cancelled = resumable_download_file(
        "https://huggingface.co/example/cancelled.onnx",
        target2,
        cancel_event=cancel_ev,
    )
    assert cancelled is False
    assert not target2.exists()


def test_models_dir_compatibility_and_catalog_http_flows(monkeypatch, tmp_path: Path) -> None:
    models_root = tmp_path / "shared_models"
    hf_cache = models_root / "hub"
    monkeypatch.setenv("HF_HOME", str(models_root))
    monkeypatch.setenv("HF_HUB_CACHE", str(hf_cache))

    assert resolve_models_dir() == models_root
    assert resolve_hf_hub_cache() == hf_cache.resolve()

    runtime, backing = _make_runtime(tmp_path)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    headers = {"X-Abogen-Client": "1"}
    try:
        with TestClient(app) as client:
            res = client.get("/api/models/catalog")
            assert res.status_code == 200
            data = res.json()
            assert data["models_dir"] == str(models_root.resolve())
            ids = {m["id"] for m in data["models"]}
            assert {
                "kokoro-82m",
                "supertonic-3",
                "pocket-tts-b6369a24",
                "chatterbox-turbo",
                "breeze-tts-2-q8",
                "omnivoice-0.6b",
            }.issubset(ids)

            # License gate blocks downloading gated / non-commercial models before acceptance
            for gated_id in ("pocket-tts-b6369a24", "breeze-tts-2-q8", "omnivoice-0.6b"):
                blocked = client.post(f"/api/models/{gated_id}/download", headers=headers)
                assert blocked.status_code == 409

            # After recording acceptance, the verified installer receives the variant id.
            backing["accepted_engine_licenses"] = ["pocket_tts:cc-by-4.0-aup-2026"]
            called: dict = {}

            def fake_start(variant_id):
                called["variant_id"] = variant_id
                return {"started": True, "variant_id": variant_id, "message": "Installing"}

            monkeypatch.setattr(runtime.engine_service, "start_install", fake_start)
            allowed = client.post("/api/models/pocket-tts-b6369a24/download", headers=headers)
            assert allowed.status_code == 200
            assert allowed.json()["started"] is True
            assert called["variant_id"] == "pocket-tts-b6369a24"

            # Unknown engines are rejected before any runtime work starts.
            bad_install = client.post("/api/models/engines/evil_pkg/install", headers=headers)
            assert bad_install.status_code == 400

            assert "pocket_tts" in ENGINE_INSTALL_PACKAGES
            assert "breeze_tts_2" in ENGINE_INSTALL_PACKAGES
            assert "omnivoice" in ENGINE_INSTALL_PACKAGES

            # Shared-torch filtering preserves existing PyTorch without reinstalling it
            assert filter_install_packages(["pocket-tts>=1.0.3", "torch>=2.5.0"], torch_installed=True) == (
                "pocket-tts>=1.0.3",
            )
            assert filter_install_packages(["pocket-tts>=1.0.3", "torch>=2.5.0"], torch_installed=False) == (
                "pocket-tts>=1.0.3",
                "torch>=2.5.0",
            )

            # Git-based engines require git on PATH, checked before spawning work.
            import shutil as shutil_module

            orig_which = shutil_module.which
            monkeypatch.setattr(
                shutil_module,
                "which",
                lambda name: None if name == "git" else orig_which(name),
            )
            no_git = client.post(
                "/api/models/engines/breeze_tts_2/install", headers=headers
            )
            assert no_git.status_code == 400
            assert "Git" in no_git.json()["detail"]
            monkeypatch.setattr(shutil_module, "which", orig_which)

            started_runtime: list[str] = []
            monkeypatch.setattr(
                runtime.engine_service,
                "start_runtime_install",
                lambda engine_id, repair=False: (
                    started_runtime.append(engine_id)
                    or {
                        "started": True,
                        "engine_id": engine_id,
                        "activity_id": f"runtime_install:{engine_id}",
                        "message": "Installing runtime",
                    }
                ),
            )
            good_install = client.post("/api/models/engines/pocket_tts/install", headers=headers)
            assert good_install.status_code == 200
            assert good_install.json()["ok"] is True
            assert good_install.json()["started"] is True
            assert started_runtime == ["pocket_tts"]

            # Delete cached HF repo inside shared PyQt/Web cache after the store
            # has recorded the existing snapshot in place.
            repo_dir = hf_cache / "models--kyutai--pocket-tts" / "snapshots" / "rev1"
            repo_dir.mkdir(parents=True)
            (repo_dir / "model.safetensors").write_bytes(b"weights")
            runtime.engine_service.store.state_for(
                get_engine("pocket_tts"),  # type: ignore[arg-type]
                get_variant("pocket-tts-b6369a24")[1],  # type: ignore[index]
            )
            deleted = client.delete("/api/models/pocket-tts-b6369a24", headers=headers)
            assert deleted.status_code == 200
            assert deleted.json()["deleted"] is True
            assert not (hf_cache / "models--kyutai--pocket-tts").exists()

            # HTTP voice clone upload/list/delete round-trip
            monkeypatch.setenv("ABOGEN_CLONED_VOICES_DIR", str(tmp_path / "clones"))
            upload = client.post(
                "/api/voices/clones",
                headers=headers,
                data={"name": "Alice Test", "transcript": "Hello Alice", "consent_confirmed": "true"},
                files={"file": ("alice.wav", _make_wav_bytes(4.5), "audio/wav")},
            )
            assert upload.status_code == 201
            clone_id = upload.json()["voice"]["id"]

            listed = client.get("/api/voices/clones")
            assert listed.status_code == 200
            assert any(v["id"] == clone_id for v in listed.json()["voices"])

            removed = client.delete(f"/api/voices/clones/{clone_id}", headers=headers)
            assert removed.status_code == 200
            assert removed.json()["deleted"] is True
    finally:
        runtime.close()


def test_model_manager_delete_unknown_raises() -> None:
    mgr = ModelManager(EventBus())
    with pytest.raises(KeyError):
        mgr.delete_model("nonexistent-model-id")


def test_async_install_cancel_terminates_subprocess(monkeypatch) -> None:
    bus = EventBus()
    events: list[EventEnvelope] = []
    bus.subscribe(lambda ev: ev.type == "model.progress" and events.append(ev))
    mgr = ModelManager(bus)

    terminated = {"flag": False}

    class _SlowPopen:
        def __init__(self, cmd, stdout=None, stderr=None, text=None):
            del cmd, stdout, stderr, text
            self.stdout = self._lines()

        def _lines(self):
            yield "Downloading dependencies...\n"
            import time

            for _ in range(50):
                if terminated["flag"]:
                    break
                time.sleep(0.02)
            yield "Stopped.\n"

        def terminate(self):
            terminated["flag"] = True

        def wait(self, timeout=None):
            del timeout
            return -15

    monkeypatch.setattr("abogen.application.model_manager.subprocess.Popen", _SlowPopen)
    started = mgr.start_engine_install("pocket_tts")
    assert started["started"] is True
    assert mgr.cancel() is True
    mgr.wait(timeout=5.0)
    assert terminated["flag"] is True
    assert any(
        ev.data.get("category") == "pocket_tts" and ev.data.get("status") == "cancelled"
        for ev in events
    )


def test_unified_model_install_spacy_and_manual_core_engines(tmp_path, monkeypatch) -> None:
    models_dir = tmp_path / "models"
    hf_cache = tmp_path / "hf_cache"
    monkeypatch.setenv("HF_HOME", str(models_dir))
    monkeypatch.setenv("HF_HUB_CACHE", str(hf_cache))

    runtime, backing = _make_runtime(tmp_path)
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            headers = {"X-Abogen-Client": "1"}

            cat_res = client.get("/api/models/catalog")
            assert cat_res.status_code == 200
            cat_json = cat_res.json()
            by_id = {m["id"]: m for m in cat_json["models"]}

            # Kokoro and Supertonic are manual downloads like every other model
            assert by_id["kokoro-82m"]["is_core"] is False
            assert by_id["supertonic-3"]["is_core"] is False
            assert by_id["omnivoice-0.6b"]["size_bytes"] >= 3_000_000_000
            assert "spacy_models" in cat_json and len(cat_json["spacy_models"]) >= 3

            # Gated model unified install stops for license acceptance
            blocked = client.post("/api/models/omnivoice-0.6b/install", headers=headers)
            assert blocked.status_code == 409

            # Accepting license starts the verified variant install (runtime + weights).
            backing["accepted_engine_licenses"] = ["omnivoice:cc-by-nc-4.0-2026"]
            called: dict = {}
            monkeypatch.setattr(
                runtime.engine_service,
                "start_install",
                lambda mid: called.update({"model_id": mid}) or {
                    "started": True,
                    "variant_id": mid,
                    "engine_id": "omnivoice",
                    "message": "Installing omnivoice",
                },
            )
            ok = client.post("/api/models/omnivoice-0.6b/install", headers=headers)
            assert ok.status_code == 200
            assert called["model_id"] == "omnivoice-0.6b"

            # spaCy manual download/delete routes delegate to ModelManager
            monkeypatch.setattr(
                runtime.model_manager,
                "start_spacy_model_install",
                lambda name: {
                    "started": True,
                    "model_id": name,
                    "downloading": True,
                    "message": f"Downloading {name}",
                },
            )
            spacy_dl = client.post("/api/models/spacy/en_core_web_sm/install", headers=headers)
            assert spacy_dl.status_code == 200
            assert spacy_dl.json()["started"] is True

            monkeypatch.setattr(runtime.model_manager, "delete_spacy_model", lambda name: True)
            spacy_del = client.delete("/api/models/spacy/en_core_web_sm", headers=headers)
            assert spacy_del.status_code == 200
            assert spacy_del.json()["deleted"] is True

            # Status reports active_model_id field
            st = client.get("/api/models/status")
            assert st.status_code == 200
            assert "active_model_id" in st.json()
    finally:
        runtime.close()


def test_model_manager_delete_kokoro_weights_manually(tmp_path, monkeypatch) -> None:
    models_dir = tmp_path / "models"
    hf_cache = tmp_path / "hf_cache"
    monkeypatch.setenv("HF_HOME", str(models_dir))
    monkeypatch.setenv("HF_HUB_CACHE", str(hf_cache))

    kokoro_repo = hf_cache / "models--hexgrad--Kokoro-82M" / "snapshots" / "rev1"
    kokoro_repo.mkdir(parents=True)
    (kokoro_repo / "kokoro-v1_0.pth").write_bytes(b"weights")
    (kokoro_repo / "config.json").write_text("{}", encoding="utf-8")

    mgr = ModelManager(EventBus())
    assert mgr.delete_model("kokoro-82m") is True
    assert not (hf_cache / "models--hexgrad--Kokoro-82M").exists()


def test_curated_multi_variants_custom_weights_and_active_switching(tmp_path, monkeypatch) -> None:
    from pathlib import Path
    from abogen.application.model_manager import all_catalog_specs, resolve_model_target
    from abogen.tts_plugin.host_context import HostContext
    from abogen.tts_plugin.types import EngineConfig

    models_dir = tmp_path / "models"
    hf_cache = tmp_path / "hf_cache"
    monkeypatch.setenv("HF_HOME", str(models_dir))
    monkeypatch.setenv("HF_HUB_CACHE", str(hf_cache))
    monkeypatch.setenv("ABOGEN_CUSTOM_MODELS_PATH", str(tmp_path / "custom_models.json"))

    # Drop-in data-only manifest under <models_dir>/custom/my-qwen/model.json
    drop_dir = models_dir / "custom" / "my-qwen"
    drop_dir.mkdir(parents=True)
    (drop_dir / "weights.safetensors").write_bytes(b"weights")
    (drop_dir / "model.json").write_text(
        '{"engine_id": "qwen3_tts", "name": "Drop-In Qwen3", "local_path": "weights.safetensors"}',
        encoding="utf-8",
    )

    spec_ids = {s.id for s in all_catalog_specs()}
    assert {
        "qwen3-tts-0.6b-customvoice",
        "qwen3-tts-1.7b-voicedesign",
        "qwen3-tts-1.7b-base",
        "chatterbox-multilingual",
        "chatterbox-original",
        "breeze-tts-2-q4",
        "kitten-tts-micro-0.8",
        "kitten-tts-nano-0.8",
    }.issubset(spec_ids)
    assert "custom-qwen3_tts-my-qwen" in spec_ids

    # Target resolution handles variants, gguf filenames, and local files cleanly
    assert resolve_model_target("qwen3_tts", "qwen3-tts-1.7b-voicedesign") == (
        "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
        None,
    )
    assert resolve_model_target("chatterbox", "chatterbox-multilingual") == (
        "chatterbox-multilingual",
        None,
    )
    assert resolve_model_target("breeze_tts_2", "breeze-tts-2-q4") == (
        "HoppouAI/Breeze-TTS-2.cpp::breeze-tts-2-q4_k_m.gguf",
        None,
    )
    assert resolve_model_target("qwen3_tts", "custom-qwen3_tts-my-qwen") == (
        str((drop_dir / "weights.safetensors").resolve()),
        (drop_dir / "weights.safetensors").resolve(),
    )

    # Deleting one quantized file on a shared HF repo preserves sibling variants
    snap_dir = hf_cache / "models--HoppouAI--Breeze-TTS-2.cpp" / "snapshots" / "main"
    snap_dir.mkdir(parents=True)
    q4_file = snap_dir / "breeze-tts-2-q4_k_m.gguf"
    q8_file = snap_dir / "breeze-tts-2-q8_0.gguf"
    q4_file.write_bytes(b"q4")
    q8_file.write_bytes(b"q8")
    mgr = ModelManager(EventBus())
    assert mgr.delete_model("breeze-tts-2-q4") is True
    assert not q4_file.exists()
    assert q8_file.exists()

    # Plugins honor EngineConfig.model & model_path
    ctx = HostContext(config_dir=tmp_path, logger=__import__("logging").getLogger("test"), http_client=None)
    from plugins.qwen3_tts import create_engine as qwen_factory
    from plugins.chatterbox import create_engine as chat_factory
    from plugins.breeze_tts_2 import create_engine as breeze_factory
    from plugins.kitten_tts import create_engine as kitten_factory
    from plugins.omnivoice import create_engine as omni_factory
    from plugins.voxcpm import create_engine as vox_factory

    assert qwen_factory(ctx, None, EngineConfig(device="cpu", model="Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice")).model_id == "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"
    assert chat_factory(ctx, None, EngineConfig(device="cpu", model="chatterbox-multilingual")).variant == "chatterbox-multilingual"
    assert breeze_factory(ctx, None, EngineConfig(device="cpu", model="HoppouAI/Breeze-TTS-2.cpp::breeze-tts-2-q4_k_m.gguf")).model_id.endswith("q4_k_m.gguf")
    assert kitten_factory(ctx, None, EngineConfig(device="cpu", model="KittenML/kitten-tts-nano-0.8")).model_id == "KittenML/kitten-tts-nano-0.8"
    assert omni_factory(ctx, None, EngineConfig(device="cpu", model="custom/omni")).model_id == "custom/omni"
    assert vox_factory(ctx, None, EngineConfig(device="cpu", model="custom/vox")).model_id == "custom/vox"

    # HTTP routes for custom weights (HF + local) and active engine model selection
    local_weights = tmp_path / "uploads" / "custom_lora.safetensors"
    runtime, backing = _make_runtime(tmp_path)
    local_weights.write_bytes(b"local-lora")
    app = create_api_app(runtime, static_dir=tmp_path / "no_static")
    try:
        with TestClient(app) as client:
            headers = {"X-Abogen-Client": "1"}

            # Reject bad repo format
            bad_hf = client.post(
                "/api/models/custom",
                headers=headers,
                json={"engine_id": "qwen3_tts", "name": "Bad Repo", "source": "huggingface", "repo_id": "invalid"},
            )
            assert bad_hf.status_code == 400

            # Register custom HF repo
            good_hf = client.post(
                "/api/models/custom",
                headers=headers,
                json={
                    "engine_id": "qwen3_tts",
                    "name": "Community Qwen3",
                    "source": "huggingface",
                    "repo_id": "user/qwen3-community-finetune",
                    "filename": "model.safetensors",
                },
            )
            assert good_hf.status_code == 201
            hf_id = good_hf.json()["model"]["id"]

            # Register custom local weights file
            good_local = client.post(
                "/api/models/custom",
                headers=headers,
                json={
                    "engine_id": "qwen3_tts",
                    "name": "Local LoRA Weights",
                    "source": "local",
                    "local_path": str(local_weights),
                },
            )
            assert good_local.status_code == 201
            local_id = good_local.json()["model"]["id"]

            # Activate local weights on qwen3_tts
            act = client.put(
                "/api/models/engines/qwen3_tts/active",
                headers=headers,
                json={"model_id": local_id},
            )
            assert act.status_code == 200
            assert act.json()["active_models"]["qwen3_tts"] == local_id
            assert backing["engine_models"]["qwen3_tts"] == local_id

            cat = client.get("/api/models/catalog").json()
            assert cat["active_models"]["qwen3_tts"] == local_id
            assert any(m["id"] == local_id and m["installed"] is True for m in cat["models"])

            # Removing custom local model unregisters without deleting user's file on disk
            del_local = client.delete(f"/api/models/custom/{local_id}", headers=headers)
            assert del_local.status_code == 200
            assert local_weights.is_file()
            assert "qwen3_tts" not in backing.get("engine_models", {})

            assert client.delete(f"/api/models/custom/{hf_id}", headers=headers).status_code == 200
    finally:
        runtime.close()


def test_chatterbox_mit_needs_no_license_acceptance() -> None:
    """Permissive MIT weights must install without a clickwrap agreement."""
    from abogen.application.model_manager import MODEL_CATALOG_SPECS

    engine = get_engine("chatterbox")
    assert engine is not None
    assert engine.variants
    for variant in engine.variants:
        assert variant.license_name == "MIT (PerTh watermarked)"
        assert variant.requires_license_acceptance is False
        assert variant.acceptance_key == ""

    chatterbox_specs = [
        spec for spec in MODEL_CATALOG_SPECS if spec.engine_id == "chatterbox"
    ]
    assert chatterbox_specs
    for spec in chatterbox_specs:
        assert spec.requires_license_acceptance is False
        assert spec.acceptance_key == ""

    # Restrictive, non-commercial, gated and OpenRAIL-M models stay gated.
    for gated_id in (
        "supertonic-3",
        "pocket-tts-b6369a24",
        "breeze-tts-2-q8",
        "omnivoice-0.6b",
    ):
        spec = next(item for item in MODEL_CATALOG_SPECS if item.id == gated_id)
        assert spec.requires_license_acceptance is True
        assert spec.acceptance_key
