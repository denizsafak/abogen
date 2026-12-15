"""Voice preview reliability contracts.

These tests pin the behaviour that made previews fail or silently degrade:
a preset speaker must never load the VoiceDesign checkpoint, a missing variant
must produce a structured install action instead of an HTTP 500, the GPU
fallback policy must be explicit, a repeated preview must hit the in-memory
cache and write nothing to disk, and worker noise must stay out of the logs.
"""

from __future__ import annotations

import io
import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from abogen.application import voice_preview
from abogen.application.engines.model_store import ModelStore
from abogen.application.engines.selection import (
    CapabilityUnavailableError,
    resolve_variant_for_voice,
)
from abogen.domain.engine_manifest import get_engine, get_variant
from abogen.domain.enums import Language
from abogen.tts_plugin.errors import GpuFallbackRequiredError
from abogen.tts_plugin.worker_client import WorkerProcess

_QWEN_CUSTOM = "qwen3-tts-1.7b-customvoice"
_QWEN_DESIGN = "qwen3-tts-1.7b-voicedesign"


# ---------------------------------------------------------------------------
# fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean_preview_state():
    voice_preview.clear_preview_cache()
    voice_preview.clear_preview_pipelines()
    yield
    voice_preview.clear_preview_cache()
    voice_preview.clear_preview_pipelines()


_CACHE_ENV_VARS = (
    "HF_HOME",
    "HF_HUB_CACHE",
    "HUGGINGFACE_HUB_CACHE",
    "TRANSFORMERS_CACHE",
    "HF_XET_CACHE",
    "SUPERTONIC_CACHE_DIR",
)


def _isolate_legacy_model_caches(tmp_path: Path, monkeypatch) -> None:
    """Keep legacy weight discovery out of the host's real caches.

    ``abogen.bootstrap`` (imported through ``abogen.infrastructure.huggingface``) writes
    ``HF_HOME``, ``HF_HUB_CACHE`` and ``SUPERTONIC_CACHE_DIR`` into
    ``os.environ`` at import time. In a full session that happens before the
    settings isolation fixture exists, so the real user cache stays visible and
    ``ModelStore.detect_existing`` can find host weights (for example a real
    Qwen3-TTS CustomVoice snapshot). Point every variable that
    ``abogen.domain.model_paths`` consults at ``tmp_path`` so discovery only
    ever sees this test's own directories.
    """
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "settings"))
    monkeypatch.setenv("ABOGEN_HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setenv("ABOGEN_HF_HOME_AUTO", str(tmp_path / "hf_auto"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg_cache"))
    monkeypatch.setenv("ABOGEN_TEMP_DIR", str(tmp_path / "temp"))
    for name in _CACHE_ENV_VARS:
        monkeypatch.delenv(name, raising=False)

    from abogen.domain import model_paths

    consulted = [
        model_paths.resolve_hf_home(),
        model_paths.resolve_hf_hub_cache(),
        model_paths.resolve_models_dir(),
        model_paths.resolve_supertonic_cache_dir(),
        *model_paths.iter_hf_hub_cache_dirs(),
        *model_paths.iter_supertonic_cache_dirs(),
    ]
    root = str(tmp_path)
    for candidate in consulted:
        assert str(candidate).startswith(root), (
            f"legacy model discovery escaped the test sandbox: {candidate}"
        )


@pytest.fixture
def model_store(tmp_path: Path, monkeypatch):
    import abogen.application.engines.model_store as store_module

    _isolate_legacy_model_caches(tmp_path, monkeypatch)
    store = ModelStore(models_dir=tmp_path / "models")
    # Records come from the test-owned index, never the host's installs.json.
    assert store.list_records() == []
    monkeypatch.setattr(store_module, "_STORE", store)
    return store


def _install_variant(store: ModelStore, tmp_path: Path, variant_id: str) -> Path:
    pair = get_variant(variant_id)
    assert pair is not None
    engine, variant = pair
    path = tmp_path / "weights" / variant_id
    path.mkdir(parents=True, exist_ok=True)
    (path / "model.safetensors").write_bytes(b"weights")
    store._record_legacy(engine, variant, path)
    return path


def _patch_settings(monkeypatch, values: dict) -> None:
    import abogen.domain.settings_core as settings_core

    monkeypatch.setattr(settings_core, "load_settings", lambda: dict(values))


class _FailingPipeline:
    def __init__(self, message: str = "CUDA error: initialization failed") -> None:
        self.message = message
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        raise RuntimeError(self.message)

    def dispose(self) -> None:
        pass


class _RecordingPipeline:
    def __init__(self, seed_audio: bool = True) -> None:
        self.calls: list[dict] = []
        self.seed_audio = seed_audio

    def __call__(self, text, voice=None, speed=1.0, split_pattern=None, **kwargs):
        self.calls.append({"text": text, "voice": voice, "speed": speed, **kwargs})
        seed = kwargs.get("seed")
        if self.seed_audio:
            rng = np.random.default_rng(int(seed) if seed is not None else 0)
            audio = (rng.standard_normal(24000) * 0.1).astype(np.float32)
        else:
            audio = np.zeros(24000, dtype=np.float32)
        return [SimpleNamespace(graphemes=text, sample_rate=24000, audio=audio)]

    def dispose(self) -> None:
        pass


def _preview(store, tmp_path: Path, monkeypatch, *, text: str = "Hello preview", **kwargs):
    """Generate one preview through a fake CPU pipeline for the given store."""
    path = _install_variant(store, tmp_path, _QWEN_CUSTOM)
    monkeypatch.setattr(voice_preview, "_runtime_installed", lambda provider: False)
    pipeline = _RecordingPipeline()
    voice_preview._other_preview_pipelines[("qwen3_tts", "cpu", "")] = pipeline
    kwargs.setdefault("tts_provider", "qwen3_tts")
    kwargs.setdefault("use_gpu", False)
    wav = voice_preview.generate_preview_wav(
        text, "Vivian", Language.EN_US, **kwargs
    )
    return wav, pipeline, path


def test_audio_cpp_vulkan_allocation_failure_is_classified_as_oom() -> None:
    from abogen.tts_plugin.errors import ModelLoadError
    from abogen.tts_plugin.seeding import is_oom_error

    error = ModelLoadError(
        'The audio.cpp server rejected the request (500): {"error":{"message":'
        '"failed to allocate VoxCPM2 MiniCPM step graph","type":"server_error"}}'
        " last output: ggml_vulkan: Device memory allocation of size 6398288 failed. |"
        " ggml_vulkan: vk::Device::allocateMemory: ErrorOutOfDeviceMemory |"
        " alloc_tensor_range: failed to allocate Vulkan0 buffer of size 6398288"
    )
    assert is_oom_error(error) is True

    from abogen.tts_plugin.errors import OutOfMemoryError

    lowered = OutOfMemoryError(
        "Not enough GPU memory for Q8_0. Unload other models or switch to CPU.",
        engine_id="voxcpm",
        variant_id="voxcpm-2-q8",
    )
    assert is_oom_error(lowered) is True


# ---------------------------------------------------------------------------
# variant resolution
# ---------------------------------------------------------------------------


def test_preset_voice_resolves_to_customvoice_not_voicedesign(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    custom_path = _install_variant(model_store, tmp_path, _QWEN_CUSTOM)
    _install_variant(model_store, tmp_path, _QWEN_DESIGN)
    _patch_settings(
        monkeypatch,
        {"engine_models": {"qwen3_tts": _QWEN_DESIGN}},
    )

    selection = resolve_variant_for_voice(
        "qwen3_tts",
        "Vivian",
        _QWEN_DESIGN,
    )

    assert selection.variant.id == _QWEN_CUSTOM
    assert selection.capability == "preset_voices"
    assert selection.path == custom_path.resolve()
    assert selection.variant.id != _QWEN_DESIGN


def test_missing_variant_reports_install_action_not_500(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    # Only the VoiceDesign checkpoint is installed, so no weights can speak
    # the preset speaker "Vivian".
    _install_variant(model_store, tmp_path, _QWEN_DESIGN)
    _patch_settings(monkeypatch, {})

    # Legacy discovery must never see host caches; only the test sandbox exists.
    pair = get_variant(_QWEN_CUSTOM)
    assert pair is not None
    assert model_store.detect_existing(*pair) is None

    with pytest.raises(CapabilityUnavailableError) as excinfo:
        resolve_variant_for_voice("qwen3_tts", "Vivian")

    error = excinfo.value
    assert error.capability == "preset_voices"
    assert _QWEN_CUSTOM in error.required_variant_ids
    assert _QWEN_DESIGN not in error.required_variant_ids

    from abogen.adapters.http.errors import map_tts_exception

    status_code, payload = map_tts_exception(error)
    assert status_code == 422
    assert payload["error"]["code"] == "variant_not_installed"
    assert payload["error"]["action"]["type"] == "install_variant"
    assert _QWEN_CUSTOM in payload["error"]["action"]["variant_ids"]
    assert status_code != 500


def test_preview_endpoint_returns_structured_422(
    monkeypatch,
) -> None:
    from abogen.adapters.http.routers import voices as voices_router

    def _raise(*args, **kwargs):
        raise CapabilityUnavailableError(
            engine_id="qwen3_tts",
            engine_name="Qwen3-TTS",
            capability="preset_voices",
            required_variants=(get_engine("qwen3_tts").variant(_QWEN_CUSTOM),),  # type: ignore[arg-type,union-attr]
        )

    monkeypatch.setattr(voices_router, "generate_preview_wav", _raise)
    app = FastAPI()
    app.include_router(voices_router.router)
    app.state.runtime = SimpleNamespace(
        settings_service=SimpleNamespace(get_all=lambda: {}),
        activity=None,
        event_bus=None,
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/voices/preview",
            json={"text": "Hello", "voice": "Vivian", "tts_provider": "qwen3_tts"},
        )

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["action"]["type"] == "install_variant"
    assert body["error"]["code"] == "variant_not_installed"


def test_preview_endpoint_logs_engine_error(monkeypatch, caplog) -> None:
    from abogen.adapters.http.routers import voices as voices_router
    from abogen.tts_plugin.errors import EngineError

    def _raise(*args, **kwargs):
        raise EngineError("OmniVoice local voice did not finish loading. Try again.")

    monkeypatch.setattr(voices_router, "generate_preview_wav", _raise)
    app = FastAPI()
    app.include_router(voices_router.router)
    app.state.runtime = SimpleNamespace(
        settings_service=SimpleNamespace(get_all=lambda: {}),
        activity=None,
        event_bus=None,
    )

    with caplog.at_level(logging.WARNING, logger="abogen.http.voices"):
        with TestClient(app) as client:
            response = client.post(
                "/api/voices/preview",
                json={"text": "Hello", "voice": "default", "tts_provider": "omnivoice"},
            )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "engine_error"
    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "Voice preview failed" in message
        and "provider=omnivoice" in message
        and "voice=default" in message
        for message in messages
    ), messages


# ---------------------------------------------------------------------------
# GPU fallback policy
# ---------------------------------------------------------------------------


def _gpu_fallback_request(monkeypatch, policy: str, *, allow: bool = False):
    fail = _FailingPipeline()
    cpu = _RecordingPipeline()
    voice_preview._other_preview_pipelines[("qwen3_tts", "cuda", "")] = fail
    voice_preview._other_preview_pipelines[("qwen3_tts", "cpu", "")] = cpu
    monkeypatch.setattr(voice_preview, "_select_device", lambda: "cuda")
    monkeypatch.setattr(voice_preview, "_runtime_installed", lambda provider: False)
    _patch_settings(monkeypatch, {"gpu_fallback_policy": policy})
    return voice_preview.generate_preview_wav(
        "A short fallback sentence.",
        "Vivian",
        Language.EN_US,
        use_gpu=True,
        tts_provider="qwen3_tts",
        allow_cpu_fallback=allow,
    )


def test_gpu_fallback_policy_ask_requires_confirmation(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    _install_variant(model_store, tmp_path, _QWEN_CUSTOM)

    with pytest.raises(GpuFallbackRequiredError) as excinfo:
        _gpu_fallback_request(monkeypatch, "ask")

    error = excinfo.value
    assert error.estimated_cpu_seconds is not None
    assert error.estimated_cpu_seconds > 0
    message = str(error)
    assert "Qwen3-TTS" in message
    assert "CUDA error: initialization failed" in message
    assert error.gpu_error == "CUDA error: initialization failed"

    from abogen.adapters.http.errors import map_tts_exception

    status_code, payload = map_tts_exception(error)
    assert status_code == 409
    assert payload["error"]["code"] == "gpu_fallback_required"
    assert payload["error"]["action"]["type"] == "retry_on_cpu"
    assert payload["error"]["estimated_cpu_seconds"] > 0


def test_gpu_fallback_policy_ask_allows_cpu_with_flag(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    _install_variant(model_store, tmp_path, _QWEN_CUSTOM)

    wav = _gpu_fallback_request(monkeypatch, "ask", allow=True)

    assert wav.startswith(b"RIFF")


def test_gpu_fallback_policy_never_reraises_gpu_error(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    _install_variant(model_store, tmp_path, _QWEN_CUSTOM)

    with pytest.raises(RuntimeError) as excinfo:
        _gpu_fallback_request(monkeypatch, "never")

    assert "CUDA" in str(excinfo.value)


def test_gpu_fallback_policy_notify_falls_back(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    _install_variant(model_store, tmp_path, _QWEN_CUSTOM)

    wav = _gpu_fallback_request(monkeypatch, "notify")

    assert wav.startswith(b"RIFF")


# ---------------------------------------------------------------------------
# in-memory preview cache
# ---------------------------------------------------------------------------


def test_second_identical_preview_hits_memory_and_writes_no_files(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    first, pipeline, _path = _preview(model_store, tmp_path, monkeypatch, text="Cache me")
    before = {path for path in tmp_path.rglob("*") if path.is_file()}

    second, _pipeline_again, _ = _preview(
        model_store, tmp_path, monkeypatch, text="Cache me"
    )

    after = {path for path in tmp_path.rglob("*") if path.is_file()}
    assert first == second
    # The cached pipeline recorded exactly one synthesis call, even though the
    # preview was requested twice.
    assert len(pipeline.calls) == 1
    # A cache hit persists nothing: the second request writes no files at all.
    assert after == before


def test_preview_cache_distinguishes_engine_parameters(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    """Changing any synthesis knob must invalidate the cached preview WAV."""
    _install_variant(model_store, tmp_path, _QWEN_CUSTOM)
    monkeypatch.setattr(voice_preview, "_runtime_installed", lambda provider: False)
    pipeline = _RecordingPipeline()
    voice_preview._other_preview_pipelines[("qwen3_tts", "cpu", "")] = pipeline

    def _generate(**provider_params):
        return voice_preview.generate_preview_wav(
            "Slider check",
            "Vivian",
            Language.EN_US,
            use_gpu=False,
            tts_provider="qwen3_tts",
            provider_params=provider_params,
        )

    _generate(temperature=0.5)
    _generate(temperature=0.9)
    _generate(temperature=0.9, top_p=0.6)
    _generate(temperature=0.9, top_p=0.6, exaggeration=1.2)

    assert len(pipeline.calls) == 4
    temperatures = [call.get("temperature") for call in pipeline.calls]
    assert temperatures == [0.5, 0.9, 0.9, 0.9]
    assert pipeline.calls[3]["exaggeration"] == 1.2

    # The last combination is a cache hit: no fifth synthesis call.
    _generate(temperature=0.9, top_p=0.6, exaggeration=1.2)
    assert len(pipeline.calls) == 4


def test_preview_cache_key_accepts_unhashable_parameters() -> None:
    from abogen.application.voice_preview import _synth_params_cache_key

    first = _synth_params_cache_key(
        {"temperature": 0.5, "speakers": {"a": ["x", "y"]}}
    )
    second = _synth_params_cache_key(
        {"speakers": {"a": ["x", "y"]}, "temperature": 0.5}
    )
    third = _synth_params_cache_key(
        {"temperature": 0.5, "speakers": {"a": ["x", "z"]}}
    )

    assert first == second
    assert first != third
    hash(first)


# ---------------------------------------------------------------------------
# worker environment and log noise
# ---------------------------------------------------------------------------


def test_worker_environment_keeps_offline_kernels_and_quiet_progress(
    tmp_path: Path,
) -> None:
    from abogen.application.engines.runtime_manager import RuntimeManager

    manager = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
    )
    env = manager.worker_environment("omnivoice")

    assert env["USE_HUB_KERNELS"] == "OFF"
    assert env["HF_HUB_DISABLE_PROGRESS_BARS"] == "1"
    assert env["TQDM_DISABLE"] == "1"
    assert env["HF_HUB_OFFLINE"] == "1"
    assert env["TRANSFORMERS_OFFLINE"] == "1"
    assert env["ABOGEN_PARENT_PID"]


def test_worker_client_keeps_progress_bars_out_of_info_logs(
    caplog,
) -> None:
    from abogen.tts_plugin import worker_client

    progress_lines = [
        "  0%|          | 0/100 [00:00<?, ?it/s]",
        "Loading checkpoint shards: 100%|##########| 2/2 [00:01<00:00, 1.82it/s]",
        "Fetching 4 files: 25%|##        | 1/4 [00:00<00:00, 3.4it/s]",
    ]
    for line in progress_lines:
        assert worker_client._is_progress_line(line) is True
    assert worker_client._is_progress_line("RuntimeError: CUDA out of memory") is False
    assert worker_client._is_progress_line("SoX could not be found") is False

    worker = WorkerProcess("qwen3_tts")

    class _FakeProc:
        stderr = iter(progress_lines)

    worker._proc = _FakeProc()  # type: ignore[assignment]
    caplog.set_level(logging.DEBUG, logger="abogen.worker")
    worker._read_stderr()

    noisy = [
        record
        for record in caplog.records
        if record.name == "abogen.worker" and record.levelno >= logging.INFO
    ]
    assert noisy == []


# ---------------------------------------------------------------------------
# worker load contract (warmup must load the weights)
# ---------------------------------------------------------------------------


class _FakeWorkerSession:
    def __init__(self, engine: "_FakeWorkerEngine") -> None:
        self.engine = engine

    def synthesize(self, request):
        self.engine.events.append(("synthesize", request.text))
        return SimpleNamespace(data=b"RIFF0000WAVE", segments=(), duration=None)

    def dispose(self) -> None:
        pass


class _FakeWorkerEngine:
    """Engine double with the lazy runtime contract of optional engines."""

    default_voice = "default"
    default_language = "en-US"
    speed_range = None

    def __init__(self, *, selector: bool) -> None:
        self.events: list[tuple[str, str]] = []
        self.runtime_loaded = False
        self.disposed = False
        self.session: _FakeWorkerSession | None = None
        if selector:
            self._runtime_selector = lambda voice_key: (object(), voice_key)

    def createSession(self) -> _FakeWorkerSession:
        self.session = _FakeWorkerSession(self)
        return self.session

    def ensure_runtime_for_voice(self, voice_key: str):
        self.events.append(("ensure_runtime_for_voice", str(voice_key)))
        self.runtime_loaded = True
        return object()

    def ensure_runtime(self):
        self.events.append(("ensure_runtime", ""))
        self.runtime_loaded = True
        return object()

    def dispose(self) -> None:
        self.disposed = True


def _load_request(tmp_path: Path, capability: str = "preset_voices") -> dict:
    weights = tmp_path / "weights"
    weights.mkdir(parents=True, exist_ok=True)
    return {
        "id": "load",
        "op": "load",
        "engine": "fake_tts",
        "model_path": str(weights),
        "variant_id": "fake-1",
        "capability": capability,
        "device": "cpu",
        "language": "en-US",
    }


def _run_worker_protocol(monkeypatch, engine: _FakeWorkerEngine, requests: list[dict]) -> dict:
    """Drive the real ``worker.main()`` loop over the JSON-lines protocol."""
    import threading

    from abogen.tts_plugin import worker

    module = SimpleNamespace(create_engine=lambda context, path, config: engine)
    output = io.StringIO()
    monkeypatch.setattr(worker, "_protocol_stream", lambda: output)
    monkeypatch.setattr(
        worker, "_install_parent_guard", lambda state: threading.Event()
    )
    monkeypatch.setattr(
        worker, "importlib", SimpleNamespace(import_module=lambda name: module)
    )
    monkeypatch.setattr(
        sys, "stdin", io.StringIO("".join(json.dumps(item) + "\n" for item in requests))
    )
    assert worker.main([]) == 0
    responses = [json.loads(line) for line in output.getvalue().splitlines() if line.strip()]
    return {str(item.get("id")): item for item in responses if item.get("id")}


@pytest.mark.parametrize(
    ("capability", "expected_hint"),
    (
        ("voice_cloning", "clone:__preload__"),
        ("voice_design", "design:__preload__"),
        ("preset_voices", "default"),
    ),
)
def test_worker_load_preloads_runtime_for_the_requested_capability(
    tmp_path: Path, monkeypatch, capability: str, expected_hint: str
) -> None:
    engine = _FakeWorkerEngine(selector=True)

    responses = _run_worker_protocol(
        monkeypatch,
        engine,
        [_load_request(tmp_path, capability), {"id": "bye", "op": "shutdown"}],
    )

    load = responses["load"]
    assert load["ok"] is True
    assert load["loaded"] is True
    # Loading weights during load is what makes warmup real; without it the
    # first preview paid the whole model load.
    assert engine.runtime_loaded is True
    assert engine.events[0] == ("ensure_runtime_for_voice", expected_hint)


def test_worker_load_reports_memory_and_synthesize_refreshes_it(
    tmp_path: Path, monkeypatch
) -> None:
    from abogen.tts_plugin import worker

    engine = _FakeWorkerEngine(selector=True)
    out_path = tmp_path / "out" / "preview.wav"
    second_load = dict(_load_request(tmp_path), id="load-again")

    events = engine.events
    real_progress = worker._progress

    def _record_progress(stream, request_id, stage, progress=None, **extra):
        events.append(("progress", f"{stage}:{progress}"))
        real_progress(stream, request_id, stage, progress, **extra)

    monkeypatch.setattr(worker, "_progress", _record_progress)

    responses = _run_worker_protocol(
        monkeypatch,
        engine,
        [
            _load_request(tmp_path),
            second_load,
            {
                "id": "say",
                "op": "synthesize",
                "text": "Hello warmup",
                "voice": "default",
                "out_path": str(out_path),
                "language": "en-US",
            },
            {"id": "bye", "op": "shutdown"},
        ],
    )

    load = responses["load"]
    assert load["ok"] is True
    assert load["loaded"] is True
    assert isinstance(load["vram_bytes"], int)
    assert isinstance(load["rss_bytes"], int)
    assert load["rss_bytes"] > 0

    # The already-loaded fast return keeps the same contract.
    again = responses["load-again"]
    assert again["ok"] is True
    assert again["loaded"] is True
    assert "vram_bytes" in again and "rss_bytes" in again

    # Progress 1.0 arrives only after the weights are in memory.
    preload_index = events.index(("ensure_runtime_for_voice", "default"))
    assert events.index(("progress", "loading_weights:1.0")) > preload_index

    say = responses["say"]
    assert say["ok"] is True
    assert isinstance(say["vram_bytes"], int)
    assert isinstance(say["rss_bytes"], int)
    assert say["rss_bytes"] > 0
    assert out_path.read_bytes().startswith(b"RIFF")


def test_worker_load_falls_back_to_ensure_runtime(
    tmp_path: Path, monkeypatch
) -> None:
    engine = _FakeWorkerEngine(selector=False)

    responses = _run_worker_protocol(
        monkeypatch,
        engine,
        [_load_request(tmp_path, "voice_design"), {"id": "bye", "op": "shutdown"}],
    )

    assert responses["load"]["ok"] is True
    assert engine.runtime_loaded is True
    assert engine.events[0] == ("ensure_runtime", "")


# ---------------------------------------------------------------------------
# residency routing and plain-English failures
# ---------------------------------------------------------------------------


class _FakeResidencyManager:
    """Minimal residency double that records the device that was requested."""

    def __init__(
        self, *, busy_on_gpu: bool = False, busy_always: bool = False
    ) -> None:
        from abogen.tts_plugin.errors import GpuBusyError

        self.calls: list[tuple[str, str, str]] = []
        self.kwargs_calls: list[dict] = []
        self.busy_on_gpu = busy_on_gpu
        self.busy_always = busy_always
        self._GpuBusyError = GpuBusyError

    def acquire(self, engine_id, variant_id, path, capability, device, **kwargs):
        self.calls.append((str(engine_id), str(variant_id), str(device)))
        self.kwargs_calls.append(dict(kwargs))
        if self.busy_always or (self.busy_on_gpu and device != "cpu"):
            raise self._GpuBusyError(
                "The GPU is busy with Preset Voices (1.7B). Try again in a moment.",
                engine_id=str(engine_id),
                variant_id=str(variant_id),
            )

        class _Lease:
            def __enter__(self):
                return object()

            def __exit__(self, exc_type, exc, tb):
                return False

        return _Lease()


def test_kokoro_preview_uses_residency_when_the_runtime_is_installed(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    _install_variant(model_store, tmp_path, "kokoro-82m")
    manager = _FakeResidencyManager()
    pipelines: list = []

    class _FakePipeline:
        def __init__(self, engine) -> None:
            self.engine = engine
            self.calls: list[dict] = []
            pipelines.append(self)

        def __call__(self, text, voice=None, speed=1.0, split_pattern=None, **kwargs):
            self.calls.append({"text": text, "voice": voice})
            return [
                SimpleNamespace(
                    graphemes=text,
                    sample_rate=24000,
                    audio=np.ones(2400, dtype=np.float32) * 0.05,
                )
            ]

    monkeypatch.setattr("abogen.tts_plugin.utils.Pipeline", _FakePipeline)
    monkeypatch.setattr(voice_preview, "_runtime_installed", lambda provider: True)
    monkeypatch.setattr(
        "abogen.application.engines.residency.get_residency_manager", lambda: manager
    )
    monkeypatch.setattr(voice_preview, "_select_device", lambda: "cpu")

    wav = voice_preview.generate_preview_wav(
        "Hello resident",
        "af_heart",
        Language.EN_US,
        use_gpu=False,
        tts_provider="kokoro",
    )

    assert wav.startswith(b"RIFF")
    assert manager.calls == [("kokoro", "kokoro-82m", "cpu")]
    assert pipelines and pipelines[0].calls[0]["voice"] == "af_heart"


def test_resident_preview_waits_the_cold_load_budget(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    """A preview must wait out a 5 GB cold load instead of failing at 30 s."""
    from abogen.application.engines.residency import LOADING_WAIT_TIMEOUT_SECONDS

    _install_variant(model_store, tmp_path, "kokoro-82m")
    manager = _FakeResidencyManager()

    class _FakePipeline:
        def __init__(self, engine) -> None:
            self.engine = engine

        def __call__(self, text, voice=None, speed=1.0, split_pattern=None, **kwargs):
            return [
                SimpleNamespace(
                    graphemes=text,
                    sample_rate=24000,
                    audio=np.ones(2400, dtype=np.float32) * 0.05,
                )
            ]

    monkeypatch.setattr("abogen.tts_plugin.utils.Pipeline", _FakePipeline)
    monkeypatch.setattr(voice_preview, "_runtime_installed", lambda provider: True)
    monkeypatch.setattr(
        "abogen.application.engines.residency.get_residency_manager", lambda: manager
    )
    monkeypatch.setattr(voice_preview, "_select_device", lambda: "cpu")

    wav = voice_preview.generate_preview_wav(
        "Hello resident",
        "af_heart",
        Language.EN_US,
        use_gpu=False,
        tts_provider="kokoro",
    )

    assert wav.startswith(b"RIFF")
    assert LOADING_WAIT_TIMEOUT_SECONDS >= 120.0
    assert manager.kwargs_calls
    assert manager.kwargs_calls[0]["timeout"] == LOADING_WAIT_TIMEOUT_SECONDS


def test_cpu_preview_bypasses_a_busy_gpu(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    _install_variant(model_store, tmp_path, "kokoro-82m")
    manager = _FakeResidencyManager(busy_on_gpu=True)

    class _AudioPipeline:
        def __init__(self, engine) -> None:
            self.engine = engine

        def __call__(self, text, voice=None, speed=1.0, split_pattern=None, **kwargs):
            return [
                SimpleNamespace(
                    graphemes=text,
                    sample_rate=24000,
                    audio=np.ones(2400, dtype=np.float32) * 0.05,
                )
            ]

    monkeypatch.setattr("abogen.tts_plugin.utils.Pipeline", _AudioPipeline)
    monkeypatch.setattr(voice_preview, "_runtime_installed", lambda provider: True)
    monkeypatch.setattr(
        "abogen.application.engines.residency.get_residency_manager", lambda: manager
    )
    monkeypatch.setattr(voice_preview, "_select_device", lambda: "cpu")

    wav = voice_preview.generate_preview_wav(
        "Hello CPU",
        "af_heart",
        Language.EN_US,
        use_gpu=False,
        tts_provider="kokoro",
    )

    assert wav.startswith(b"RIFF")
    assert manager.calls and manager.calls[0][2] == "cpu"


def test_cpu_preview_never_reports_a_busy_gpu(
    model_store, tmp_path: Path, monkeypatch
) -> None:
    from abogen.tts_plugin.errors import EngineError, GpuBusyError

    _install_variant(model_store, tmp_path, "kokoro-82m")
    manager = _FakeResidencyManager(busy_always=True)
    monkeypatch.setattr(
        "abogen.tts_plugin.utils.Pipeline",
        lambda engine: (lambda *args, **kwargs: []),
    )
    monkeypatch.setattr(voice_preview, "_runtime_installed", lambda provider: True)
    monkeypatch.setattr(
        "abogen.application.engines.residency.get_residency_manager", lambda: manager
    )
    monkeypatch.setattr(voice_preview, "_select_device", lambda: "cpu")

    with pytest.raises(EngineError) as excinfo:
        voice_preview.generate_preview_wav(
            "Hello CPU",
            "af_heart",
            Language.EN_US,
            use_gpu=False,
            tts_provider="kokoro",
        )

    assert not isinstance(excinfo.value, GpuBusyError)
    assert manager.calls and manager.calls[0][2] == "cpu"


def test_gpu_failure_detection_ignores_input_and_programming_errors() -> None:
    from abogen.tts_plugin.errors import InvalidInputError

    assert voice_preview._is_gpu_failure(
        AttributeError("device attribute is missing")
    ) is False
    assert voice_preview._is_gpu_failure(
        ValueError("cuda device string is invalid")
    ) is False
    assert voice_preview._is_gpu_failure(
        InvalidInputError("Dot.TTS needs a reference recording")
    ) is False
    assert voice_preview._is_gpu_failure(
        RuntimeError("CUDA error: initialization failed")
    ) is True


def test_out_of_memory_and_runtime_mismatch_offer_fix_actions() -> None:
    from abogen.adapters.http.errors import map_tts_exception
    from abogen.tts_plugin.errors import ModelLoadError, OutOfMemoryError

    status_code, payload = map_tts_exception(
        OutOfMemoryError(
            "Dot.TTS Soar needs about 16.8 GB of GPU memory.",
            engine_id="dots_tts",
            variant_id="dots-tts-soar",
            estimated_cpu_seconds=42.0,
        )
    )
    assert status_code == 503
    assert payload["error"]["action"]["type"] == "retry_on_cpu"
    assert payload["error"]["action"]["estimated_cpu_seconds"] == 42.0

    status_code, payload = map_tts_exception(
        ModelLoadError(
            "Dot.TTS could not load because torch and torchaudio do not match.",
            engine_id="dots_tts",
        )
    )
    assert status_code == 422
    assert payload["error"]["action"]["type"] == "repair_runtime"
    assert payload["error"]["action"]["engine_id"] == "dots_tts"
