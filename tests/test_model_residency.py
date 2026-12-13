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
    LoadedModelEntry,
    MemorySnapshot,
    ModelResidencyManager,
)
from abogen.tts_plugin.errors import GpuBusyError, OutOfMemoryError

_CUSTOM_17 = "qwen3-tts-1.7b-customvoice"
_BASE_17 = "qwen3-tts-1.7b-base"
_CUSTOM_06 = "qwen3-tts-0.6b-customvoice"
_DOTS = "dots-tts-soar"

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

    @property
    def alive(self) -> bool:
        """A fake worker is alive while it owns loaded weights."""
        return self in self.factory.live

    def ensure_loaded(self, variant_id: str, model_path, capability: str) -> None:
        self.variant_id = variant_id
        self.factory.attempts.append(variant_id)
        plain_error = self.factory.fail_plain.get(variant_id, "")
        if plain_error:
            raise RuntimeError(plain_error)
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
        self.fail_plain: dict[str, str] = {}

    def __call__(self, engine_id: str, *, device: str = "cpu", language: str = "en-US"):
        engine = _FakeEngine(self, engine_id, device)
        self.created.append(engine)
        return engine

    def live_bytes(self) -> int:
        return len(self.live) * _FOOTPRINT


class _Probe:
    def __init__(
        self,
        factory: _EngineFactory,
        total_gpu: int,
        *,
        ram_total: int = 64 * _GIB,
        ram_free: int = 48 * _GIB,
    ) -> None:
        self.factory = factory
        self.total_gpu = total_gpu
        self.ram_total = ram_total
        self.ram_free = ram_free

    def __call__(self) -> MemorySnapshot:
        used = self.factory.live_bytes()
        return MemorySnapshot(
            gpu_total_bytes=self.total_gpu,
            gpu_free_bytes=max(0, self.total_gpu - used),
            gpu_used_bytes=used,
            gpu_available=True,
            gpu_name="Fake GPU",
            ram_total_bytes=self.ram_total,
            ram_free_bytes=self.ram_free,
            ram_used_bytes=max(0, self.ram_total - self.ram_free),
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
    ram_total: int = 64 * _GIB,
    ram_free: int = 48 * _GIB,
):
    factory = _EngineFactory()
    clock = _Clock()
    manager = ModelResidencyManager(
        engine_factory=factory,
        memory_probe=_Probe(
            factory, total_gpu, ram_total=ram_total, ram_free=ram_free
        ),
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


# ---------------------------------------------------------------------------
# reservation cleanup and stale recovery
# ---------------------------------------------------------------------------


def _cpu_lease(manager, engine_id: str, variant_id: str, *, priority="preview", timeout=5.0):
    return manager.acquire(
        engine_id,
        variant_id,
        Path("/tmp/fake-weights"),
        "voice_cloning",
        "cpu",
        priority=priority,
        timeout=timeout,
    )


def test_failed_gpu_load_releases_reservation_immediately() -> None:
    manager, factory, _clock = _manager()
    factory.fail_plain[_CUSTOM_17] = "torch and torchaudio versions do not match"

    with pytest.raises(RuntimeError):
        with _lease(manager, _CUSTOM_17):
            pass

    status = manager.status()
    assert status["loaded_models"] == []
    assert status["gpu_holders"] == []
    assert manager._entries == {}

    # A failed reservation must not poison the next attempt.
    factory.fail_plain.clear()
    with _lease(manager, _CUSTOM_17) as engine:
        assert engine is not None
    assert [entry["variant_id"] for entry in manager.status()["loaded_models"]] == [
        _CUSTOM_17
    ]


def test_persistent_oom_leaves_no_loading_entry_or_lease() -> None:
    manager, factory, _clock = _manager()
    factory.fail_plan[_CUSTOM_17] = 99

    with pytest.raises(OutOfMemoryError):
        with _lease(manager, _CUSTOM_17):
            pass

    status = manager.status()
    assert status["loaded_models"] == []
    assert status["gpu_holders"] == []
    assert manager._entries == {}


def test_dead_worker_reservation_is_pruned_and_recovered() -> None:
    manager, factory, _clock = _manager()
    with _lease(manager, _CUSTOM_17):
        pass

    key = ("qwen3_tts", _CUSTOM_17, "cuda")
    dead_engine = manager._entries[key].engine
    dead_engine.loaded = False
    factory.live.remove(dead_engine)
    assert dead_engine.alive is False

    with _lease(manager, _CUSTOM_17) as recovered:
        assert recovered is not None

    assert dead_engine not in factory.live
    loaded = [entry["variant_id"] for entry in manager.status()["loaded_models"]]
    assert loaded == [_CUSTOM_17]


def test_stuck_loading_reservation_is_pruned(monkeypatch) -> None:
    manager, _factory, _clock = _manager()
    key = ("qwen3_tts", _CUSTOM_17, "cuda")
    manager._entries[key] = LoadedModelEntry(
        key=key,
        engine_id="qwen3_tts",
        variant_id=_CUSTOM_17,
        variant_name="1.7B CustomVoice",
        device="cuda",
        estimated_bytes=_FOOTPRINT,
        active_leases=1,
        state="loading",
        loading_since=1.0,
    )
    monkeypatch.setattr(residency_module, "STALE_LOADING_SECONDS", 0.0)

    status = manager.status()

    assert status["loaded_models"] == []
    assert status["gpu_holders"] == []


# ---------------------------------------------------------------------------
# CPU arbitration stays independent from the GPU
# ---------------------------------------------------------------------------


def test_cpu_model_loads_while_a_gpu_model_is_busy() -> None:
    manager, factory, _clock = _manager()
    with _lease(manager, _CUSTOM_17, priority="job") as gpu_engine:
        assert gpu_engine is not None
        with _cpu_lease(manager, "dots_tts", _DOTS) as cpu_engine:
            assert cpu_engine is not None
            assert cpu_engine.device == "cpu"

    loaded = {
        (entry["variant_id"], entry["device"])
        for entry in manager.status()["loaded_models"]
    }
    assert (_CUSTOM_17, "cuda") in loaded
    assert (_DOTS, "cpu") in loaded


def test_cpu_shortage_is_out_of_memory_not_gpu_busy() -> None:
    manager, _factory, _clock = _manager(
        ram_total=4 * _GIB, ram_free=4 * _GIB
    )

    with pytest.raises(OutOfMemoryError) as excinfo:
        with _cpu_lease(manager, "dots_tts", _DOTS, timeout=0.2):
            pass

    assert not isinstance(excinfo.value, GpuBusyError)
    message = str(excinfo.value)
    assert "RAM" in message
    assert "GB" in message
    assert "GPU is busy" not in message


def test_cpu_load_ignores_a_stale_gpu_reservation() -> None:
    manager, factory, _clock = _manager()
    with _lease(manager, _CUSTOM_17):
        pass

    key = ("qwen3_tts", _CUSTOM_17, "cuda")
    dead_engine = manager._entries[key].engine
    dead_engine.loaded = False
    factory.live.remove(dead_engine)

    with _cpu_lease(manager, "dots_tts", _DOTS) as cpu_engine:
        assert cpu_engine is not None

    loaded = [entry["variant_id"] for entry in manager.status()["loaded_models"]]
    assert loaded == [_DOTS]


# ---------------------------------------------------------------------------
# GPU busy versus plain VRAM shortage
# ---------------------------------------------------------------------------


def test_insufficient_vram_on_an_idle_gpu_is_out_of_memory() -> None:
    manager, _factory, _clock = _manager(total_gpu=4 * _GIB)

    with pytest.raises(OutOfMemoryError) as excinfo:
        with _lease(manager, _CUSTOM_17, timeout=0.2):
            pass

    assert not isinstance(excinfo.value, GpuBusyError)
    message = str(excinfo.value)
    assert "GPU memory" in message
    assert "Fake GPU" in message
    assert "busy" not in message.lower()


def test_busy_gpu_names_the_holder_and_recovers_after_release() -> None:
    manager, _factory, _clock = _manager()
    previous_wait = residency_module.BUSY_WAIT_SECONDS
    residency_module.BUSY_WAIT_SECONDS = 0.05
    try:
        with _lease(manager, _CUSTOM_17, priority="job"):
            with pytest.raises(GpuBusyError) as excinfo:
                with _lease(manager, _BASE_17, priority="preview"):
                    pass
            message = str(excinfo.value)
            assert "1.7B CustomVoice" in message
            assert "GPU is busy" in message

            holders = manager.status()["gpu_holders"]
            assert [holder["variant_id"] for holder in holders] == [_CUSTOM_17]

        with _lease(manager, _BASE_17, priority="preview") as retried:
            assert retried is not None
    finally:
        residency_module.BUSY_WAIT_SECONDS = previous_wait
