"""Warm model residency and memory telemetry contracts.

The residency manager is tested with fake engines and a fake memory probe so
every rule is deterministic: warm reuse, LRU eviction, busy protection,
priority admission, OOM retry-once, idle unload and the memory endpoints.
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from abogen.application.engines import residency as residency_module
from abogen.application.engines.residency import (
    MemorySnapshot,
    ModelResidencyManager,
)
from abogen.tts_plugin.errors import GpuBusyError, OutOfMemoryError

_CUSTOM_17 = "qwen3-tts-1.7b-customvoice"
_BASE_17 = "qwen3-tts-1.7b-base"
_CUSTOM_06 = "qwen3-tts-0.6b-customvoice"

_GIB = 1024**3
_TOTAL_GPU = 10 * _GIB
_TOTAL_GPU_LRU = 12 * _GIB
_FOOTPRINT = 6 * _GIB


class _FakeEngine:
    def __init__(self, factory: "_EngineFactory", engine_id: str, device: str) -> None:
        self.factory = factory
        self.engine_id = engine_id
        self.device = device
        self.variant_id = ""
        self.loaded = False

    def ensure_loaded(self, variant_id: str, model_path, capability: str) -> None:
        self.variant_id = variant_id
        self.factory.attempts.append(variant_id)
        remaining = self.factory.fail_plan.get(variant_id, 0)
        if remaining > 0:
            self.factory.fail_plan[variant_id] = remaining - 1
            raise RuntimeError(
                "CUDA out of memory. Tried to allocate 2.00 GiB"
            )
        self.loaded = True
        self.factory.live.append(self)

    def _release(self) -> None:
        self.loaded = False
        if self in self.factory.live:
            self.factory.live.remove(self)

    def unload(self) -> None:
        self.factory.unloaded.append(self.variant_id)
        self._release()

    def dispose(self) -> None:
        self.factory.disposed.append(self.variant_id)
        self._release()


class _EngineFactory:
    def __init__(self) -> None:
        self.created: list[_FakeEngine] = []
        self.attempts: list[str] = []
        self.live: list[_FakeEngine] = []
        self.unloaded: list[str] = []
        self.disposed: list[str] = []
        self.fail_plan: dict[str, int] = {}

    def __call__(self, engine_id: str, *, device: str = "cpu", language: str = "en-US"):
        engine = _FakeEngine(self, engine_id, device)
        self.created.append(engine)
        return engine

    def live_bytes(self) -> int:
        return len(self.live) * _FOOTPRINT


class _Probe:
    def __init__(self, factory: _EngineFactory, total_gpu: int) -> None:
        self.factory = factory
        self.total_gpu = total_gpu

    def __call__(self) -> MemorySnapshot:
        used = self.factory.live_bytes()
        return MemorySnapshot(
            gpu_total_bytes=self.total_gpu,
            gpu_free_bytes=max(0, self.total_gpu - used),
            gpu_used_bytes=used,
            gpu_available=True,
            gpu_name="Fake GPU",
            ram_total_bytes=64 * _GIB,
            ram_free_bytes=48 * _GIB,
            ram_used_bytes=16 * _GIB,
        )


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _manager(
    *,
    settings: dict | None = None,
    total_gpu: int = _TOTAL_GPU,
):
    factory = _EngineFactory()
    clock = _Clock()
    manager = ModelResidencyManager(
        engine_factory=factory,
        memory_probe=_Probe(factory, total_gpu),
        clock=clock,
        settings_provider=lambda: dict(settings or {}),
        start_reaper=False,
    )
    return manager, factory, clock


def _lease(manager, variant_id: str, *, device="cuda", priority="preview", timeout=5.0):
    return manager.acquire(
        "qwen3_tts",
        variant_id,
        Path("/tmp/fake-weights"),
        "preset_voices",
        device,
        priority=priority,
        timeout=timeout,
    )


def test_warm_model_is_reused_without_reloading() -> None:
    manager, factory, _clock = _manager()

    with _lease(manager, _CUSTOM_17) as first:
        assert first is not None
    with _lease(manager, _CUSTOM_17) as second:
        assert second is first

    assert len(factory.created) == 1
    assert factory.attempts == [_CUSTOM_17]
    status = manager.status()
    assert len(status["loaded_models"]) == 1
    assert status["loaded_models"][0]["active_leases"] == 0


def test_lru_eviction_unloads_the_oldest_idle_model_first() -> None:
    manager, factory, clock = _manager(
        settings={"max_loaded_models": 3}, total_gpu=_TOTAL_GPU_LRU
    )

    with _lease(manager, _CUSTOM_17):
        pass
    clock.advance(10)
    with _lease(manager, _BASE_17):
        pass
    clock.advance(10)

    with _lease(manager, _CUSTOM_06) as third:
        assert third is not None

    # Both idle models were unloaded, oldest first, to make room for the third.
    assert factory.disposed[:2] == [_CUSTOM_17, _BASE_17]
    loaded = [entry["variant_id"] for entry in manager.status()["loaded_models"]]
    assert loaded == [_CUSTOM_06]


def test_busy_model_is_never_evicted() -> None:
    manager, factory, _clock = _manager()
    previous_wait = residency_module.BUSY_WAIT_SECONDS
    residency_module.BUSY_WAIT_SECONDS = 0.05
    try:
        with _lease(manager, _CUSTOM_17) as engine:
            assert engine is not None
            with pytest.raises(GpuBusyError):
                with _lease(manager, _BASE_17) as blocked:
                    assert blocked is None
            status = manager.status()
            assert status["loaded_models"][0]["variant_id"] == _CUSTOM_17
            assert status["loaded_models"][0]["active_leases"] == 1
    finally:
        residency_module.BUSY_WAIT_SECONDS = previous_wait

    assert _CUSTOM_17 not in factory.disposed


def test_job_waits_for_and_outranks_preview() -> None:
    manager, _factory, _clock = _manager()
    started = threading.Event()
    acquired = threading.Event()
    result: dict[str, object] = {}

    def _job() -> None:
        started.set()
        with _lease(manager, _BASE_17, priority="job", timeout=10.0) as engine:
            result["engine"] = engine
            acquired.set()

    with _lease(manager, _CUSTOM_17) as preview:
        assert preview is not None
        thread = threading.Thread(target=_job, name="job-lease")
        thread.start()
        # The job may not squeeze in while the preview lease is active.
        assert started.wait(2.0) is True
        assert acquired.wait(0.3) is False

    assert acquired.wait(5.0) is True
    thread.join(5.0)
    assert result["engine"] is not None
    loaded = [entry["variant_id"] for entry in manager.status()["loaded_models"]]
    assert _BASE_17 in loaded


def test_preview_reports_gpu_busy_while_a_job_holds_the_model() -> None:
    manager, _factory, _clock = _manager()
    previous_wait = residency_module.BUSY_WAIT_SECONDS
    residency_module.BUSY_WAIT_SECONDS = 0.05
    try:
        with _lease(manager, _CUSTOM_17, priority="job"):
            with pytest.raises(GpuBusyError) as excinfo:
                with _lease(manager, _BASE_17, priority="preview"):
                    pass
            assert excinfo.value.engine_id == "qwen3_tts"
    finally:
        residency_module.BUSY_WAIT_SECONDS = previous_wait


def test_warmup_skips_cleanly_when_memory_is_tight() -> None:
    manager, _factory, _clock = _manager()
    previous_wait = residency_module.BUSY_WAIT_SECONDS
    residency_module.BUSY_WAIT_SECONDS = 0.05
    try:
        with _lease(manager, _CUSTOM_17, priority="job"):
            with manager.acquire(
                "qwen3_tts",
                _BASE_17,
                Path("/tmp/fake-weights"),
                "preset_voices",
                "cuda",
                priority="warmup",
                timeout=1.0,
            ) as engine:
                assert engine is None
    finally:
        residency_module.BUSY_WAIT_SECONDS = previous_wait


def test_oom_evicts_idle_models_and_retries_once() -> None:
    manager, factory, _clock = _manager(
        settings={"max_loaded_models": 3}, total_gpu=30 * _GIB
    )
    with _lease(manager, _BASE_17):
        pass
    factory.fail_plan[_CUSTOM_17] = 1

    with _lease(manager, _CUSTOM_17) as engine:
        assert engine is not None

    assert factory.attempts.count(_CUSTOM_17) == 2
    assert _BASE_17 in factory.disposed


def test_persistent_oom_raises_out_of_memory_error() -> None:
    manager, factory, _clock = _manager()
    factory.fail_plan[_CUSTOM_17] = 99

    with pytest.raises(OutOfMemoryError) as excinfo:
        with _lease(manager, _CUSTOM_17):
            pass

    assert excinfo.value.engine_id == "qwen3_tts"
    assert factory.attempts.count(_CUSTOM_17) == 2
    assert manager.status()["loaded_models"] == []


def test_idle_timeout_unloads_expired_models() -> None:
    manager, factory, clock = _manager(
        settings={"model_idle_unload_minutes": 1}
    )
    with _lease(manager, _CUSTOM_17):
        pass

    assert manager.reap_idle() == 0
    clock.advance(61)
    assert manager.reap_idle() == 1
    assert _CUSTOM_17 in factory.disposed
    assert manager.status()["loaded_models"] == []


def test_memory_and_unload_endpoints(monkeypatch) -> None:
    from abogen.adapters.http.routers import models as models_router

    manager, _factory, _clock = _manager()
    with _lease(manager, _CUSTOM_17):
        pass

    monkeypatch.setattr(
        residency_module, "get_residency_manager", lambda: manager
    )
    app = FastAPI()
    app.include_router(models_router.router)

    with TestClient(app) as client:
        memory = client.get("/api/models/memory")
        assert memory.status_code == 200
        body = memory.json()
        assert body["gpu_available"] is True
        assert body["gpu_name"] == "Fake GPU"
        assert body["gpu_total_bytes"] == _TOTAL_GPU
        assert [entry["variant_id"] for entry in body["loaded_models"]] == [
            _CUSTOM_17
        ]

        unloaded = client.post("/api/models/unload", json={})
        assert unloaded.status_code == 200
        payload = unloaded.json()
        assert payload["unloaded"] == 1
        assert payload["loaded_models"] == []
