"""Residency admission, OOM retry, and worker protocol regressions.

Pins the runtime fixes found by the multi-engine audit:

- Apple Silicon (``mps``) and AMD ROCm (``cuda`` without ``nvidia-smi``) are
  admitted from RAM / torch instead of being refused as "no CUDA GPU".
- A warm model loaded for another language is reloaded before reuse, so Kokoro
  and Supertonic never speak with the wrong G2P.
- A failed OOM load disposes its worker before the retry allocates again.
- Worker startup ignores stale queued events and the client keeps
  ``ValueError`` instead of telling users to repair a healthy runtime.
"""

from __future__ import annotations

import queue
from pathlib import Path
from typing import Any

import pytest

from abogen.application.engines import residency as residency_module
from abogen.application.engines.residency import (
    MemorySnapshot,
    ModelResidencyManager,
)
from abogen.tts_plugin.errors import ModelLoadError
from abogen.tts_plugin.worker_client import WorkerProcess

_GIB = 1024**3


# ---------------------------------------------------------------------------
# residency test doubles
# ---------------------------------------------------------------------------


class _RecordingEngine:
    """Fake engine whose load can fail once with an OOM."""

    def __init__(self, factory: "_EngineFactory", index: int) -> None:
        self.factory = factory
        self.index = index
        self.language = ""
        self.model_path = ""
        self.capability = ""

    @property
    def alive(self) -> bool:
        return True

    def ensure_loaded(
        self,
        variant_id: str,
        model_path: Any,
        capability: str,
        language: str = "",
    ) -> None:
        self.factory.events.append(("ensure", self.index))
        self.model_path = str(model_path)
        self.capability = capability
        self.language = language
        if self.factory.oom_plan.get(self.index, 0) > 0:
            self.factory.oom_plan[self.index] -= 1
            raise RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")

    def unload(self) -> None:
        pass

    def cancel_active(self) -> bool:
        self.factory.events.append(("cancel", self.index))
        return True

    def dispose(self) -> None:
        self.factory.events.append(("dispose", self.index))


class _EngineFactory:
    def __init__(self) -> None:
        self.events: list[tuple[str, int]] = []
        self.created: list[_RecordingEngine] = []
        self.oom_plan: dict[int, int] = {}

    def __call__(self, engine_id: str, *, device: str = "cpu", language: str = "en-US"):
        engine = _RecordingEngine(self, len(self.created))
        engine.language = language
        self.created.append(engine)
        return engine


def _probe(
    *,
    gpu_available: bool = True,
    gpu_free: int = 30 * _GIB,
    gpu_total: int = 32 * _GIB,
    ram_free: int = 24 * _GIB,
    ram_total: int = 32 * _GIB,
) -> Any:
    def probe() -> MemorySnapshot:
        return MemorySnapshot(
            gpu_available=gpu_available,
            gpu_name="Test GPU" if gpu_available else "",
            gpu_total_bytes=gpu_total if gpu_available else 0,
            gpu_free_bytes=gpu_free if gpu_available else 0,
            gpu_used_bytes=(gpu_total - gpu_free) if gpu_available else 0,
            ram_total_bytes=ram_total,
            ram_free_bytes=ram_free,
            ram_used_bytes=max(0, ram_total - ram_free),
        )

    return probe


def _manager(factory: _EngineFactory, probe: Any) -> ModelResidencyManager:
    return ModelResidencyManager(
        engine_factory=factory,
        memory_probe=probe,
        settings_provider=lambda: {},
        start_reaper=False,
    )


# ---------------------------------------------------------------------------
# device admission without nvidia-smi
# ---------------------------------------------------------------------------


def test_mps_admission_uses_system_ram_without_nvidia_smi(
    tmp_path: Path,
) -> None:
    """Apple Silicon shares RAM with the GPU; nvidia-smi must not gate it."""
    factory = _EngineFactory()
    probe = _probe(gpu_available=False, ram_free=24 * _GIB, ram_total=32 * _GIB)
    manager = _manager(factory, probe)

    with manager.acquire(
        "kokoro",
        "",
        tmp_path / "weights",
        "preset_voices",
        "mps",
        priority="preview",
        language="en-US",
        timeout=2.0,
    ) as engine:
        assert engine is not None
        assert engine.index == 0

    assert [item["device"] for item in manager.status()["loaded_models"]] == ["mps"]


def test_mps_admission_rejects_a_model_larger_than_free_ram(
    tmp_path: Path,
) -> None:
    factory = _EngineFactory()
    probe = _probe(gpu_available=False, ram_free=1 * _GIB, ram_total=32 * _GIB)
    manager = _manager(factory, probe)
    reading = probe()

    assert manager._fits_locked("mps", 4 * _GIB, reading) is False
    assert manager._fits_locked("mps", 256 * 1024**2, reading) is True


def test_cuda_without_nvidia_smi_is_admitted_conservatively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AMD ROCm and containers expose CUDA without nvidia-smi."""
    factory = _EngineFactory()
    probe = _probe(gpu_available=False)
    manager = _manager(factory, probe)
    reading = probe()

    monkeypatch.setattr(
        residency_module, "_torch_gpu_free_bytes", lambda: None
    )
    assert manager._fits_locked("cuda", 12 * _GIB, reading) is True

    # When torch can measure the device, its reading wins over guessing.
    monkeypatch.setattr(
        residency_module, "_torch_gpu_free_bytes", lambda: 2 * _GIB
    )
    assert manager._fits_locked("cuda", 12 * _GIB, reading) is False


def test_gpu_oom_message_for_mps_talks_about_ram() -> None:
    factory = _EngineFactory()
    manager = _manager(factory, _probe(gpu_available=False))
    error = manager._gpu_oom_error(
        engine_id="kokoro",
        variant_id="kokoro-82m",
        variant_name="Kokoro 82M",
        needed=4 * _GIB,
        reading=_probe(gpu_available=False, ram_free=1 * _GIB)(),
        device="mps",
    )

    message = str(error)
    assert "unified memory" in message
    assert "CUDA" not in message
    assert "system RAM" in message


# ---------------------------------------------------------------------------
# OOM retry cleanup
# ---------------------------------------------------------------------------


def test_oom_retry_disposes_the_failed_worker_before_retrying(
    tmp_path: Path,
) -> None:
    factory = _EngineFactory()
    factory.oom_plan[0] = 1
    manager = _manager(factory, _probe())

    with manager.acquire(
        "qwen3_tts",
        "",
        tmp_path / "weights",
        "preset_voices",
        "cuda",
        priority="preview",
        language="en-US",
        timeout=5.0,
    ) as engine:
        assert engine is not None
        assert engine.index == 1

    assert len(factory.created) == 2
    assert factory.events == [("ensure", 0), ("dispose", 0), ("ensure", 1)]


def test_persistent_oom_disposes_every_failed_worker(
    tmp_path: Path,
) -> None:
    factory = _EngineFactory()
    factory.oom_plan[0] = 1
    factory.oom_plan[1] = 1
    manager = _manager(factory, _probe())

    with pytest.raises(residency_module.OutOfMemoryError):
        with manager.acquire(
            "qwen3_tts",
            "",
            tmp_path / "weights",
            "preset_voices",
            "cuda",
            priority="preview",
            language="en-US",
            timeout=5.0,
        ):
            pass

    assert manager.status()["loaded_models"] == []
    # The first failed worker was released before the retry; the second one is
    # released by the final failure cleanup.
    assert ("dispose", 0) in factory.events
    assert ("dispose", 1) in factory.events
    assert factory.events.index(("dispose", 0)) < factory.events.index(("ensure", 1))


# ---------------------------------------------------------------------------
# language-aware reuse
# ---------------------------------------------------------------------------


def test_warm_model_is_reloaded_when_the_language_changes(
    tmp_path: Path,
) -> None:
    factory = _EngineFactory()
    manager = _manager(factory, _probe())

    with manager.acquire(
        "kokoro",
        "",
        tmp_path / "weights",
        "preset_voices",
        "cpu",
        priority="preview",
        language="en-US",
        timeout=2.0,
    ) as first:
        assert first is not None

    with manager.acquire(
        "kokoro",
        "",
        tmp_path / "weights",
        "preset_voices",
        "cpu",
        priority="preview",
        language="es",
        timeout=2.0,
    ) as second:
        assert second is first

    # Same warm worker (one factory call) but its G2P was rebuilt for Spanish.
    assert len(factory.created) == 1
    assert factory.created[0].language == "es"
    assert manager.status()["loaded_models"][0]["language"] == "es"

    with manager.acquire(
        "kokoro",
        "",
        tmp_path / "weights",
        "preset_voices",
        "cpu",
        priority="preview",
        language="es",
        timeout=2.0,
    ) as third:
        assert third is first
    # Same language again: no redundant reload.
    assert factory.events.count(("ensure", 0)) == 2


def test_warm_model_records_the_load_language(tmp_path: Path) -> None:
    factory = _EngineFactory()
    manager = _manager(factory, _probe())

    with manager.acquire(
        "kokoro",
        "",
        tmp_path / "weights",
        "preset_voices",
        "cpu",
        priority="preview",
        language="ja",
        timeout=2.0,
    ):
        pass

    assert factory.created[0].language == "ja"
    assert manager.status()["loaded_models"][0]["language"] == "ja"


# ---------------------------------------------------------------------------
# worker startup and error mapping
# ---------------------------------------------------------------------------


class _FakeStream:
    def __init__(self, lines: list[str] | None = None) -> None:
        self._lines = list(lines or [])

    def __iter__(self):
        return iter(self._lines)

    def readline(self) -> str:
        return self._lines.pop(0) if self._lines else ""

    def close(self) -> None:
        return None


class _FakeProc:
    def __init__(self, stdout_lines: list[str]) -> None:
        self.pid = 4242
        self.stdout = _FakeStream(stdout_lines)
        self.stderr = _FakeStream([])
        self.stdin = _FakeStream([])
        self._returncode: int | None = None

    def poll(self) -> int | None:
        return self._returncode

    def terminate(self) -> None:
        self._returncode = -15

    def wait(self, timeout: float | None = None) -> int | None:
        return self._returncode

    def kill(self) -> None:
        self._returncode = -9


class _RuntimeStatus:
    installed = True
    reason = ""
    source_dir = "/tmp/fake-runtime"
    python_path = "/usr/bin/python3"


class _RuntimeManager:
    def status(self, engine_id: str) -> _RuntimeStatus:
        return _RuntimeStatus()

    def worker_environment(self, engine_id: str, offline: bool = True) -> dict:
        return {}


def _patch_worker_spawn(
    monkeypatch: pytest.MonkeyPatch,
    *,
    stdout_lines: list[str],
    on_popen: Any = None,
) -> _FakeProc:
    from abogen.tts_plugin import worker_client

    proc = _FakeProc(stdout_lines)

    monkeypatch.setattr(
        "abogen.application.engines.runtime_manager.get_runtime_manager",
        lambda: _RuntimeManager(),
    )

    def _popen(*args: Any, **kwargs: Any) -> _FakeProc:
        if on_popen is not None:
            on_popen()
        return proc

    monkeypatch.setattr(worker_client.subprocess, "Popen", _popen)
    return proc


def test_worker_start_ignores_stale_exit_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = WorkerProcess("kokoro")
    worker._responses.put({"event": "exit", "returncode": 1})
    late_stale: dict[str, Any] = {}

    def _late_stale_exit() -> None:
        # An old reader thread can post its exit AFTER the drain and after the
        # new generation started. It must not fail the new startup.
        late_stale["gen"] = worker._generation - 1
        worker._responses.put(
            {"event": "exit", "returncode": 1, "_gen": worker._generation - 1}
        )

    try:
        _patch_worker_spawn(
            monkeypatch,
            stdout_lines=['{"event": "ready", "protocol": "1.1", "pid": 4242}\n'],
            on_popen=_late_stale_exit,
        )
        worker.start("cpu")
        assert worker.alive is True
        assert late_stale["gen"] == 0
        assert worker._generation == 1
    finally:
        worker.stop()


def test_worker_start_ignores_unrelated_messages_while_waiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    worker = WorkerProcess("kokoro")
    try:
        _patch_worker_spawn(
            monkeypatch,
            stdout_lines=[
                '{"id": 99, "ok": true}\n',
                '{"event": "ready", "protocol": "1.1", "pid": 4242}\n',
            ],
        )
        worker.start("cpu")
        assert worker.alive is True
    finally:
        worker.stop()


def test_await_response_preserves_value_error() -> None:
    worker = WorkerProcess("qwen3_tts")
    worker._responses.put(
        {
            "id": 7,
            "ok": False,
            "error": {
                "type": "ValueError",
                "message": "Language 'xx' is not supported by this voice",
            },
        }
    )

    with pytest.raises(ValueError) as excinfo:
        worker._await_response(7, timeout=1.0, on_progress=None)

    assert "not supported" in str(excinfo.value)
    assert not isinstance(excinfo.value, ModelLoadError)


def test_await_response_ignores_exit_from_an_older_generation() -> None:
    worker = WorkerProcess("kokoro")
    worker._generation = 4
    worker._responses.put({"event": "exit", "returncode": 1, "_gen": 3})
    worker._responses.put({"id": 8, "ok": True, "vram_bytes": 0, "rss_bytes": 0})

    response = worker._await_response(8, timeout=1.0, on_progress=None)

    assert response["id"] == 8


def test_await_response_still_reports_the_current_worker_exit() -> None:
    worker = WorkerProcess("kokoro")
    worker._generation = 4
    worker._responses.put({"event": "exit", "returncode": 1, "_gen": 4})

    with pytest.raises(ModelLoadError):
        worker._await_response(9, timeout=1.0, on_progress=None)


def test_await_response_queue_is_shared_with_start_drain() -> None:
    """The drain helper removes every stale queued message."""
    worker = WorkerProcess("kokoro")
    worker._responses.put({"event": "exit"})
    worker._responses.put({"id": 1, "ok": True})

    worker._drain_responses()

    assert worker._responses.empty()
    with pytest.raises(queue.Empty):
        worker._responses.get_nowait()


# ---------------------------------------------------------------------------
# worker load cache keys
# ---------------------------------------------------------------------------


class _CacheRecordingWorker:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.alive = True
        self.pid = 1

    @property
    def last_memory_stats(self) -> dict:
        return {"vram_bytes": 0, "rss_bytes": 0}

    def start(self, device: str = "") -> None:
        return None

    def request(self, payload: dict, timeout: float = 120.0, on_progress: Any = None):
        self.requests.append(dict(payload))
        return {"ok": True}

    def unload(self) -> bool:
        return True

    def flush_cuda(self) -> bool:
        return True

    def cancel_active(self) -> bool:
        return False

    def stop(self) -> None:
        self.alive = False


def _worker_engine(monkeypatch: pytest.MonkeyPatch):
    from abogen.tts_plugin import worker_client

    fake = _CacheRecordingWorker()
    monkeypatch.setattr(worker_client, "WorkerProcess", lambda engine_id: fake)
    return worker_client.WorkerEngine("kokoro", device="cpu"), fake


def test_worker_engine_reloads_when_model_path_or_capability_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine, fake = _worker_engine(monkeypatch)
    weights = tmp_path / "weights"
    weights.mkdir()

    engine.ensure_loaded("kokoro-82m", weights, "preset_voices", "en-US")
    engine.ensure_loaded("kokoro-82m", weights, "preset_voices", "en-US")
    assert len([item for item in fake.requests if item.get("op") == "load"]) == 1

    engine.ensure_loaded("kokoro-82m", weights, "voice_cloning", "en-US")
    assert len([item for item in fake.requests if item.get("op") == "load"]) == 2

    engine.ensure_loaded("kokoro-82m", tmp_path / "other", "voice_cloning", "en-US")
    loads = [item for item in fake.requests if item.get("op") == "load"]
    assert len(loads) == 3
    assert loads[-1]["model_path"] == str(tmp_path / "other")


# ---------------------------------------------------------------------------
# optional engine variant switching
# ---------------------------------------------------------------------------


class _DemoOptionalEngine:
    """Thin wrapper so tests can build an OptionalLocalEngine subclass inline."""

    @staticmethod
    def build(*, selector, dispose=None, predictor=None):
        from abogen.tts_plugin.optional_engine import OptionalLocalEngine

        class _Engine(OptionalLocalEngine):
            plugin_id = "demo_engine"

            def synthesize_with_runtime(self, *args: Any, **kwargs: Any):
                raise NotImplementedError

        return _Engine(
            voices=(),
            runtime_selector=selector,
            dispose_runtime=dispose,
            runtime_key_for_voice=predictor,
        )


def test_optional_engine_disposes_the_old_runtime_before_a_family_switch() -> None:
    events: list[tuple[str, Any]] = []
    state: dict[str, Any] = {"runtime": None, "key": ""}

    def selector(voice_key: str):
        key = "clone" if voice_key.startswith("clone:") else "preset"
        events.append(("load", key))
        runtime = state["runtime"]
        if runtime is not None and key == state["key"]:
            return runtime, key
        runtime = object()
        state["runtime"] = runtime
        state["key"] = key
        return runtime, key

    def dispose(runtime: Any) -> None:
        events.append(("dispose", runtime))

    engine = _DemoOptionalEngine.build(selector=selector, dispose=dispose)
    preset = engine.ensure_runtime_for_voice("Vivian")
    # Same family: the selector reuses the warm preset runtime.
    assert engine.ensure_runtime_for_voice("Serena") is preset
    # A clone needs the cloning weights: the preset runtime is released first.
    cloned = engine.ensure_runtime_for_voice("clone:abc")
    assert cloned is not preset

    kinds = [event[0] for event in events]
    assert kinds == ["load", "load", "dispose", "load"]
    assert events[2][1] is preset
    assert events[3][1] == "clone"


def test_optional_engine_reuses_a_predicted_key_without_reloading_runtime() -> None:
    events: list[str] = []

    def predictor(voice_key: str) -> str:
        return "clone" if voice_key.startswith("clone:") else "preset"

    def selector(voice_key: str):
        key = predictor(voice_key)
        events.append(f"load:{key}")
        return object(), key

    def dispose(runtime: Any) -> None:
        events.append("dispose")

    engine = _DemoOptionalEngine.build(
        selector=selector, dispose=dispose, predictor=predictor
    )
    first = engine.ensure_runtime_for_voice("Vivian")
    # Same predicted key: return the warm runtime without consulting the
    # selector (which would load a second copy).
    assert engine.ensure_runtime_for_voice("Serena") is first
    engine.ensure_runtime_for_voice("clone:abc")

    assert events == ["load:preset", "dispose", "load:clone"]


# ---------------------------------------------------------------------------
# force unload: a wedged worker must release its VRAM
# ---------------------------------------------------------------------------


class _RecordingManager:
    """Residency manager double that records unload calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def unload(
        self,
        engine_id: Any = None,
        variant_id: Any = None,
        *,
        force: bool = False,
    ) -> int:
        self.calls.append(("unload", engine_id, variant_id, force))
        return 1

    def unload_all(self, *, force: bool = False) -> int:
        self.calls.append(("unload_all", force))
        return 2

    def status(self) -> dict:
        return {"loaded_models": []}


def _lease_model(manager, tmp_path: Path):
    return manager.acquire(
        "qwen3_tts",
        "qwen3-tts-1.7b-customvoice",
        tmp_path / "weights",
        "preset_voices",
        "cuda",
        priority="preview",
        language="en-US",
        timeout=5.0,
    )


def test_pipeline_only_disposes_an_engine_it_owns() -> None:
    from abogen.tts_plugin.utils import Pipeline

    class _Engine:
        def __init__(self) -> None:
            self.disposed = 0

        def createSession(self):
            raise AssertionError("not needed")

        def dispose(self) -> None:
            self.disposed += 1

    owned_engine = _Engine()
    owned = Pipeline(owned_engine, owns_engine=True)
    owned.dispose()
    owned.dispose()
    assert owned_engine.disposed == 1

    borrowed_engine = _Engine()
    borrowed = Pipeline(borrowed_engine)
    borrowed.dispose()
    assert borrowed_engine.disposed == 0


def test_optional_engine_disposes_subprocess_runtime_without_custom_disposer() -> None:
    from abogen.tts_plugin.optional_engine import OptionalLocalEngine

    closed: list[bool] = []

    class _Runtime:
        alive = True

        def close(self) -> None:
            closed.append(True)
            self.alive = False

    runtime = _Runtime()
    engine = OptionalLocalEngine(voices=(), runtime_factory=lambda: runtime)
    assert engine.ensure_runtime() is runtime
    assert engine.alive is True
    engine.dispose()
    assert closed == [True]
    assert engine._runtime is None


def test_voxcpm_engine_dispose_closes_supervised_server() -> None:
    from plugins.voxcpm.engine import VoxCPMEngine

    closed: list[bool] = []

    class _Runtime:
        alive = True

        def close(self) -> None:
            closed.append(True)
            self.alive = False

    runtime = _Runtime()
    engine = VoxCPMEngine(runtime_factory=lambda: runtime)
    assert engine.ensure_runtime() is runtime
    engine.dispose()
    assert closed == [True]
    assert engine._runtime is None


def test_voxcpm_engine_reports_a_dead_server_runtime_as_not_alive() -> None:
    from plugins.voxcpm.engine import VoxCPMEngine

    class _Runtime:
        alive = False

    engine = VoxCPMEngine(runtime_factory=lambda: _Runtime())
    assert engine.alive is True  # runtime not created yet
    engine.ensure_runtime()
    assert engine.alive is False


def test_oom_during_a_leased_request_disposes_the_failed_engine(
    tmp_path: Path,
) -> None:
    factory = _EngineFactory()
    manager = _manager(factory, _probe())

    with pytest.raises(residency_module.OutOfMemoryError):
        with manager.acquire(
            "qwen3_tts",
            "",
            tmp_path / "weights",
            "preset_voices",
            "cuda",
            priority="preview",
            language="en-US",
            timeout=5.0,
        ):
            raise RuntimeError("CUDA out of memory. Tried to allocate 64.00 MiB")

    assert ("dispose", 0) in factory.events
    assert manager.status()["loaded_models"] == []
    assert manager._entries == {}


def test_unload_endpoint_clears_cached_preview_pipelines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from abogen.adapters.http.routers import models as models_router
    from abogen.application import voice_preview

    manager = _RecordingManager()
    monkeypatch.setattr(
        residency_module, "get_residency_manager", lambda: manager
    )
    disposed: list[str] = []

    class _Pipeline:
        def __init__(self, tag: str) -> None:
            self.tag = tag

        def dispose(self) -> None:
            disposed.append(self.tag)

    voice_preview._other_preview_pipelines[("qwen3_tts", "cpu", "")] = _Pipeline(
        "qwen3_tts"
    )
    app = FastAPI()
    app.include_router(models_router.router)
    try:
        with TestClient(app) as client:
            response = client.post("/api/models/unload", json={})
        assert response.status_code == 200
        assert disposed == ["qwen3_tts"]
        assert voice_preview._other_preview_pipelines == {}
    finally:
        voice_preview.clear_preview_pipelines()
        voice_preview.clear_preview_cache()


def test_plain_unload_skips_a_model_with_an_active_lease(tmp_path: Path) -> None:
    factory = _EngineFactory()
    manager = _manager(factory, _probe())

    lease = _lease_model(manager, tmp_path)
    engine = lease.__enter__()
    try:
        assert engine is not None
        assert manager.unload() == 0
        assert len(manager.status()["loaded_models"]) == 1
        assert factory.events == [("ensure", 0)]
    finally:
        lease.__exit__(None, None, None)


def test_force_unload_disposes_a_model_with_an_active_lease(
    tmp_path: Path,
) -> None:
    factory = _EngineFactory()
    manager = _manager(factory, _probe())

    lease = _lease_model(manager, tmp_path)
    engine = lease.__enter__()
    try:
        assert engine is not None
        # The worker request is cancelled and the worker disposed, which is the
        # only way a stuck model gives its VRAM back.
        assert manager.unload(force=True) == 1
        assert ("cancel", 0) in factory.events
        assert ("dispose", 0) in factory.events
        assert manager.status()["loaded_models"] == []
        assert manager._entries == {}
    finally:
        lease.__exit__(None, None, None)


def test_force_unload_can_target_one_engine(tmp_path: Path) -> None:
    factory = _EngineFactory()
    manager = _manager(factory, _probe())

    lease = _lease_model(manager, tmp_path)
    lease.__enter__()
    try:
        assert manager.unload(engine_id="kokoro", force=True) == 0
        assert len(manager.status()["loaded_models"]) == 1
        assert manager.unload(engine_id="qwen3_tts", force=True) == 1
        assert manager.status()["loaded_models"] == []
    finally:
        lease.__exit__(None, None, None)


def test_unload_endpoint_accepts_force(monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from abogen.adapters.http.routers import models as models_router

    manager = _RecordingManager()
    monkeypatch.setattr(
        residency_module, "get_residency_manager", lambda: manager
    )
    app = FastAPI()
    app.include_router(models_router.router)

    with TestClient(app) as client:
        forced = client.post(
            "/api/models/unload",
            json={"engine_id": "qwen3_tts", "force": True},
        )
        assert forced.status_code == 200
        assert forced.json()["forced"] is True
        assert forced.json()["unloaded"] == 1

        plain = client.post("/api/models/unload", json={})
        assert plain.status_code == 200
        assert plain.json()["forced"] is False
        assert plain.json()["unloaded"] == 2

    assert manager.calls == [
        ("unload", "qwen3_tts", None, True),
        ("unload_all", False),
    ]


def test_worker_stop_kills_a_process_that_ignores_terminate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    worker = WorkerProcess("qwen3_tts")

    class _StuckProc(_FakeProc):
        def __init__(self) -> None:
            super().__init__([])
            self.killed = False

        def terminate(self) -> None:
            # SIGTERM is ignored: the process stays alive until it is killed.
            self._returncode = None

        def wait(self, timeout: float | None = None) -> int | None:
            if not self.killed:
                raise subprocess.TimeoutExpired(cmd="abogen-worker", timeout=timeout)
            return self._returncode

        def kill(self) -> None:
            self.killed = True
            self._returncode = -9

    proc = _StuckProc()
    worker._proc = proc  # type: ignore[assignment]

    worker.stop()

    assert proc.killed is True


# ---------------------------------------------------------------------------
# cancelling designed voice takes
# ---------------------------------------------------------------------------


def test_cancel_designed_takes_sets_active_events_and_force_unloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from abogen.application import voice_design_service as service

    manager = _RecordingManager()
    monkeypatch.setattr(
        residency_module, "get_residency_manager", lambda: manager
    )
    event = service._register_take_cancel("qwen3_tts")
    try:
        assert event.is_set() is False
        assert service.cancel_designed_takes("qwen3_tts") is True
        assert event.is_set() is True
        assert manager.calls == [("unload", "qwen3_tts", None, True)]
    finally:
        service._unregister_take_cancel("qwen3_tts", event)


def test_designed_takes_cancel_endpoint_returns_200(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from abogen.adapters.http.routers import voices as voices_router

    seen: dict[str, Any] = {}

    def _fake_cancel(engine_id: str = "") -> bool:
        seen["engine_id"] = engine_id
        return True

    monkeypatch.setattr(voices_router, "cancel_designed_takes", _fake_cancel)
    app = FastAPI()
    app.include_router(voices_router.router)

    with TestClient(app) as client:
        response = client.post(
            "/api/voices/designed/takes/cancel",
            json={"provider": "Qwen3_TTS"},
        )
        assert response.status_code == 200
        assert response.json() == {"cancelled": True}
        assert seen["engine_id"] == "qwen3_tts"

        blank = client.post("/api/voices/designed/takes/cancel")
        assert blank.status_code == 200
        assert seen["engine_id"] == ""
