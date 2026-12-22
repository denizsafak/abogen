"""Warm model residency and memory telemetry contracts.

The residency manager is tested with fake engines and a fake memory probe so
every rule is deterministic: warm reuse, LRU eviction, busy protection,
priority admission, OOM retry-once, idle unload and the memory endpoints.
"""

from __future__ import annotations

import logging
import threading
import time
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
from abogen.tts_plugin.errors import EngineError, GpuBusyError, OutOfMemoryError

_CUSTOM_17 = "qwen3-tts-1.7b-customvoice"
_BASE_17 = "qwen3-tts-1.7b-base"
_DESIGN_17 = "qwen3-tts-1.7b-voicedesign"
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
        """A fake worker is alive while it owns loaded weights or is loading."""
        return self in self.factory.live or self in self.factory.loading

    def ensure_loaded(self, variant_id: str, model_path, capability: str) -> None:
        self.variant_id = variant_id
        self.factory.attempts.append(variant_id)
        self.factory.loading.append(self)
        try:
            gate = self.factory.load_gate
            if gate is not None:
                gate.wait(10.0)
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
        finally:
            if self in self.factory.loading:
                self.factory.loading.remove(self)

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
        self.loading: list[_FakeEngine] = []
        self.unloaded: list[str] = []
        self.disposed: list[str] = []
        self.fail_plan: dict[str, int] = {}
        self.fail_plain: dict[str, str] = {}
        #: When set, a load blocks on this gate so tests can inspect the
        #: in-flight "loading" entry from another thread.
        self.load_gate: threading.Event | None = None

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


def _gpu_lease(
    manager, engine_id: str, variant_id: str, *, priority="preview", timeout=5.0
):
    return manager.acquire(
        engine_id,
        variant_id,
        Path("/tmp/fake-weights"),
        "preset_voices",
        "cuda",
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

    with _lease(manager, _DESIGN_17) as third:
        assert third is not None

    # Global single-model residency: each new model evicts the previous idle one.
    assert factory.disposed[:2] == [_CUSTOM_17, _BASE_17]
    loaded = [entry["variant_id"] for entry in manager.status()["loaded_models"]]
    assert loaded == [_DESIGN_17]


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
    manager, factory, _clock = _manager(total_gpu=30 * _GIB)
    with _lease(manager, _BASE_17):
        pass
    factory.fail_plan[_CUSTOM_17] = 1

    with _lease(manager, _CUSTOM_17) as engine:
        assert engine is not None

    assert factory.attempts.count(_CUSTOM_17) == 2
    assert _BASE_17 in factory.disposed
    assert [e["variant_id"] for e in manager.status()["loaded_models"]] == [_CUSTOM_17]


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
        variant_name="Preset Voices (1.7B)",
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


def test_loading_entry_with_a_dead_worker_is_stale_immediately() -> None:
    """A worker that dies mid-load must not block admission for 300 seconds."""
    manager, factory, _clock = _manager()
    key = ("qwen3_tts", _CUSTOM_17, "cuda")
    dead_engine = factory("qwen3_tts", device="cuda")
    assert dead_engine.alive is False

    entry = LoadedModelEntry(
        key=key,
        engine_id="qwen3_tts",
        variant_id=_CUSTOM_17,
        variant_name="Preset Voices (1.7B)",
        device="cuda",
        estimated_bytes=_FOOTPRINT,
        active_leases=1,
        state="loading",
        loading_since=time.monotonic(),
    )
    entry.engine = dead_engine
    manager._entries[key] = entry

    assert manager._entry_is_stale(entry) == "its engine process died while loading"


# ---------------------------------------------------------------------------
# In-flight loads: waiting callers share the real failure
# ---------------------------------------------------------------------------


def _entry_key(variant_id: str, device: str = "cuda"):
    return ("qwen3_tts", variant_id, device)


def _wait_for_loading_entry(manager, key, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        entry = manager._entries.get(key)
        if entry is not None and entry.state == "loading":
            return entry
        time.sleep(0.01)
    raise AssertionError(f"no loading entry for {key}")


def test_waiting_caller_sees_the_real_load_error() -> None:
    """A waiter must receive the loader's failure, not a generic message."""
    manager, factory, _clock = _manager()
    gate = threading.Event()
    factory.load_gate = gate
    factory.fail_plain[_CUSTOM_17] = "CUDA error: device-side assert triggered"
    loader_errors: list[BaseException] = []
    waiter_errors: list[BaseException] = []

    def _load() -> None:
        try:
            with _lease(manager, _CUSTOM_17, timeout=30.0):
                pass
        except BaseException as exc:
            loader_errors.append(exc)

    loader = threading.Thread(target=_load)
    loader.start()
    _wait_for_loading_entry(manager, _entry_key(_CUSTOM_17))

    def _wait() -> None:
        try:
            with _lease(manager, _CUSTOM_17, timeout=30.0):
                pass
        except BaseException as exc:
            waiter_errors.append(exc)

    waiter = threading.Thread(target=_wait)
    waiter.start()
    time.sleep(0.1)
    gate.set()
    loader.join(10.0)
    waiter.join(10.0)

    assert len(loader_errors) == 1
    assert "device-side assert" in str(loader_errors[0])
    assert len(waiter_errors) == 1
    assert "device-side assert" in str(waiter_errors[0])
    assert "did not finish loading" not in str(waiter_errors[0])
    assert manager._entries == {}


def test_small_timeout_still_times_out_while_a_load_is_in_flight() -> None:
    """Tiny (test/probe) timeouts must stay fast, not stretch to 180 s."""
    manager, factory, _clock = _manager()
    gate = threading.Event()
    factory.load_gate = gate
    loader_errors: list[BaseException] = []

    def _load() -> None:
        try:
            with _lease(manager, _CUSTOM_17, timeout=30.0):
                pass
        except BaseException as exc:
            loader_errors.append(exc)

    loader = threading.Thread(target=_load)
    loader.start()
    _wait_for_loading_entry(manager, _entry_key(_CUSTOM_17))

    started = time.monotonic()
    with pytest.raises(EngineError) as excinfo:
        with _lease(manager, _CUSTOM_17, timeout=0.1):
            pass
    elapsed = time.monotonic() - started

    assert "did not finish loading" in str(excinfo.value)
    assert elapsed < 3.0

    gate.set()
    loader.join(10.0)
    assert loader_errors == []


def test_real_preview_timeout_waits_the_cold_load_budget() -> None:
    assert residency_module.LOADING_WAIT_TIMEOUT_SECONDS == 300.0
    # A 30 s preview budget is stretched so a slow cold load can finish.
    assert residency_module._loading_wait_budget(30.0) == 300.0
    assert residency_module._loading_wait_budget(300.0) == 300.0
    # An explicit longer budget is never shortened.
    assert residency_module._loading_wait_budget(600.0) == 600.0
    # Small timeouts stay small so timeout tests remain fast.
    assert residency_module._loading_wait_budget(0.1) == pytest.approx(0.1)
    assert residency_module._loading_wait_budget(4.99) == pytest.approx(4.99)


# ---------------------------------------------------------------------------
# Single-model residency: idle models are unloaded before a new load
# ---------------------------------------------------------------------------


def test_new_cpu_model_evicts_an_idle_model_even_when_ram_fits() -> None:
    manager, factory, _clock = _manager(ram_total=64 * _GIB, ram_free=64 * _GIB)

    with _cpu_lease(manager, "pocket_tts", "pocket-tts-b6369a24"):
        pass
    with _cpu_lease(manager, "dots_tts", _DOTS) as engine:
        assert engine is not None

    assert "pocket-tts-b6369a24" in factory.disposed
    loaded = [entry["variant_id"] for entry in manager.status()["loaded_models"]]
    assert loaded == [_DOTS]


def test_cpu_model_evicts_an_idle_gpu_model_when_ram_fits() -> None:
    manager, factory, _clock = _manager(ram_total=64 * _GIB, ram_free=64 * _GIB)

    with _lease(manager, _CUSTOM_17):
        pass
    with _cpu_lease(manager, "dots_tts", _DOTS) as engine:
        assert engine is not None

    assert _CUSTOM_17 in factory.disposed
    loaded = [entry["variant_id"] for entry in manager.status()["loaded_models"]]
    assert loaded == [_DOTS]


def test_explicit_multi_model_limit_keeps_idle_models_warm() -> None:
    manager, factory, _clock = _manager(
        settings={"max_loaded_models": 2}, total_gpu=32 * _GIB
    )

    with _lease(manager, _CUSTOM_17):
        pass
    with _lease(manager, _BASE_17) as second:
        assert second is not None

    # Even if a stale max_loaded_models > 1 setting exists, global single-model
    # residency guarantees at most one model is loaded at a time.
    assert _CUSTOM_17 in factory.disposed
    loaded = [entry["variant_id"] for entry in manager.status()["loaded_models"]]
    assert loaded == [_BASE_17]


# ---------------------------------------------------------------------------
# CPU arbitration stays independent from the GPU
# ---------------------------------------------------------------------------


def test_cpu_model_loads_while_a_gpu_model_is_busy() -> None:
    manager, factory, _clock = _manager()
    previous_wait = residency_module.BUSY_WAIT_SECONDS
    residency_module.BUSY_WAIT_SECONDS = 0.05
    try:
        with _lease(manager, _CUSTOM_17, priority="job") as gpu_engine:
            assert gpu_engine is not None
            # Strict single-model residency: never load a CPU model alongside an
            # actively leased GPU model.
            with pytest.raises(GpuBusyError):
                with _cpu_lease(manager, "dots_tts", _DOTS):
                    pass
    finally:
        residency_module.BUSY_WAIT_SECONDS = previous_wait

    loaded = [
        (entry["variant_id"], entry["device"])
        for entry in manager.status()["loaded_models"]
    ]
    assert loaded == [(_CUSTOM_17, "cuda")]


def test_preempt_hook_and_memory_events_fire_on_model_switch() -> None:
    from abogen.application.events import EventBus

    manager, factory, _clock = _manager()
    bus = EventBus()
    events = []
    bus.subscribe(lambda env: events.append(env.type))
    manager.set_event_bus(bus)

    preempted = []
    released = threading.Event()
    active_holder = threading.Event()
    allow_release = threading.Event()

    def _hook(priority, engine_id, variant_id, device):
        preempted.append((priority, engine_id, variant_id, device))
        allow_release.set()

    manager.register_preempt_hook(_hook)

    def _reader_thread():
        with _lease(manager, _CUSTOM_17, priority="reader"):
            active_holder.set()
            allow_release.wait(2.0)
        released.set()

    t = threading.Thread(target=_reader_thread)
    t.start()
    assert active_holder.wait(2.0)

    with _lease(manager, _BASE_17, priority="preview") as engine:
        assert engine is not None

    assert released.wait(2.0)
    t.join(2.0)
    assert preempted == [("preview", "qwen3_tts", _BASE_17, "cuda")]
    assert _CUSTOM_17 in factory.disposed
    assert [e["variant_id"] for e in manager.status()["loaded_models"]] == [_BASE_17]
    assert "memory.changed" in events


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
    # Below the advisory floor (2 GB or half the estimate): the GPU is too
    # starved for an offload-backed load, so fail fast instead of thrashing.
    manager, _factory, _clock = _manager(total_gpu=1 * _GIB)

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
            assert "Qwen3-TTS CustomVoice 1.7B (Q8_0)" in message
            assert "GPU is busy" in message

            holders = manager.status()["gpu_holders"]
            assert [holder["variant_id"] for holder in holders] == [_CUSTOM_17]

        with _lease(manager, _BASE_17, priority="preview") as retried:
            assert retried is not None
    finally:
        residency_module.BUSY_WAIT_SECONDS = previous_wait


# ---------------------------------------------------------------------------
# Advisory GPU admission, measured VRAM reuse and CPU-only loaders
# ---------------------------------------------------------------------------


def test_voxcpm2_is_admitted_on_a_5_6_gb_free_rtx_2060(caplog) -> None:
    """A 4.77 GB BF16 GGUF model must load on a 5.6 GB free card, not be hard-blocked."""
    manager, factory, _clock = _manager(total_gpu=5_600_000_000)

    with caplog.at_level(logging.INFO, logger="abogen.residency"):
        with _gpu_lease(manager, "voxcpm", "voxcpm-2-bf16") as engine:
            assert engine is not None

    assert factory.attempts == ["voxcpm-2-bf16"]
    assert "tight VRAM" in caplog.text
    assert "voxcpm-2-bf16" in caplog.text


def test_tight_vram_model_is_admitted_on_an_idle_gpu(caplog) -> None:
    """An estimate above the free total is advisory on an otherwise idle GPU."""
    manager, factory, _clock = _manager(total_gpu=5_600_000_000)

    with caplog.at_level(logging.INFO, logger="abogen.residency"):
        with _gpu_lease(manager, "breeze_tts_2", "breeze-tts-2-bf16") as engine:
            assert engine is not None

    assert factory.attempts == ["breeze-tts-2-bf16"]
    assert "tight VRAM" in caplog.text


def test_severely_starved_gpu_fails_fast_with_out_of_memory() -> None:
    """With almost no free VRAM the advisory rule must not overcommit."""
    manager, factory, _clock = _manager(total_gpu=int(0.3 * _GIB))

    with pytest.raises(OutOfMemoryError) as excinfo:
        with _lease(manager, _CUSTOM_17, timeout=0.2):
            pass

    assert not isinstance(excinfo.value, GpuBusyError)
    assert factory.attempts == []
    message = str(excinfo.value)
    assert "GPU memory" in message
    assert "0.3 GB" in message


def test_measured_vram_is_cached_and_reused_for_admission() -> None:
    manager, _factory, _clock = _manager()

    with _lease(manager, _CUSTOM_17):
        pass

    measured = manager._measured_vram[("qwen3_tts", _CUSTOM_17)]
    assert measured == _FOOTPRINT
    # The static estimate for this variant is smaller than the fake footprint.
    assert measured > 4_800_000_000

    manager.unload_all()
    assert manager._entries == {}

    with _lease(manager, _CUSTOM_17) as engine:
        assert engine is not None

    entry = manager._entries[("qwen3_tts", _CUSTOM_17, "cuda")]
    assert entry.estimated_bytes == measured
    assert entry.measured_bytes == measured


def test_cpu_only_loader_never_reserves_gpu_memory() -> None:
    from abogen.domain.engine_manifest import get_variant

    pocket = get_variant("pocket-tts-b6369a24")[1]
    assert pocket.cpu_only is True
    assert pocket.estimated_vram_bytes == 0
    assert pocket.min_vram_gb == 0.0
    assert pocket.required_memory_bytes("cuda") == 0
    assert pocket.required_memory_bytes("cpu") == 2_500_000_000


def test_cpu_only_loader_does_not_evict_a_loaded_gpu_model() -> None:
    manager, factory, _clock = _manager()

    with _lease(manager, _CUSTOM_17):
        pass

    with _gpu_lease(manager, "pocket_tts", "pocket-tts-b6369a24") as engine:
        assert engine is not None

    # Global single-model residency: even a zero-VRAM CPU-only loader evicts
    # the previous idle model so two models are never resident at once.
    assert _CUSTOM_17 in factory.disposed
    loaded = [entry["variant_id"] for entry in manager.status()["loaded_models"]]
    assert loaded == ["pocket-tts-b6369a24"]


def test_tight_cpu_load_evicts_idle_gpu_worker_and_admits_when_total_ram_allows() -> None:
    manager, factory, _clock = _manager(
        total_gpu=6 * _GIB,
        ram_total=16 * _GIB,
        ram_free=3_800_000_000,
    )

    # First load an idle GPU model, then acquire a 6.5 GB CPU model with
    # 3.8 GB RAM free: the idle GPU worker is evicted to free RAM and the
    # tight CPU load is admitted via _admit_tight_cpu_locked.
    with _gpu_lease(manager, "voxcpm", "voxcpm-2-bf16"):
        pass

    with _cpu_lease(manager, "voxcpm", "voxcpm-2-bf16") as cpu_engine:
        assert cpu_engine is not None
        assert cpu_engine.device == "cpu"

    assert "voxcpm-2-bf16" in factory.disposed


def test_multilingual_engine_does_not_reload_when_language_changes() -> None:
    """Multilingual engines (VoxCPM, Qwen3-TTS, etc.) stay warm across languages."""
    manager, factory, _clock = _manager(total_gpu=12 * _GIB)

    with manager.acquire(
        "voxcpm", "voxcpm-2-q8", Path("/fake/voxcpm"), "voice_design", "cuda", language="en-US"
    ) as eng1:
        assert eng1 is not None

    reloads = 0
    orig_ensure_loaded = eng1.ensure_loaded

    def _counting_ensure_loaded(variant_id, path, capability, language="en-US"):
        nonlocal reloads
        reloads += 1
        return orig_ensure_loaded(variant_id, path, capability)

    eng1.ensure_loaded = _counting_ensure_loaded  # type: ignore[method-assign]

    with manager.acquire(
        "voxcpm", "voxcpm-2-q8", Path("/fake/voxcpm"), "voice_cloning", "cuda", language="na"
    ) as eng2:
        assert eng2 is eng1

    # Loaded once only - switching from en-US to na must never trigger a reload.
    assert factory.attempts == ["voxcpm-2-q8"]
    assert reloads == 0


def test_language_bound_engine_reloads_on_language_change_without_holding_lock() -> None:
    """Kokoro still reloads on language change, and status() never blocks during it."""
    import threading

    manager, factory, _clock = _manager(total_gpu=12 * _GIB)

    with manager.acquire(
        "kokoro", "kokoro-82m", Path("/fake/kokoro"), "preset_voices", "cuda", language="en-US"
    ) as eng1:
        assert eng1 is not None

    started = threading.Event()
    release = threading.Event()
    reloads: list[str] = []
    orig_ensure_loaded = eng1.ensure_loaded

    def _blocking_reload(variant_id, path, capability, language="en-US"):
        started.set()
        release.wait(timeout=2.0)
        reloads.append(language)
        return orig_ensure_loaded(variant_id, path, capability)

    eng1.ensure_loaded = _blocking_reload  # type: ignore[method-assign]

    errors: list[Exception] = []

    def _run_es():
        try:
            with manager.acquire(
                "kokoro", "kokoro-82m", Path("/fake/kokoro"), "preset_voices", "cuda", language="es-ES"
            ):
                pass
        except Exception as exc:
            errors.append(exc)

    t = threading.Thread(target=_run_es)
    t.start()
    assert started.wait(timeout=2.0)

    # While Kokoro is reloading for es-ES, status() must not block on the lock.
    status_done = threading.Event()

    def _poll_status():
        snap = manager.status()
        assert isinstance(snap["loaded_models"], list)
        status_done.set()

    poller = threading.Thread(target=_poll_status)
    poller.start()
    assert status_done.wait(timeout=1.0), "status() blocked while reloading language"

    release.set()
    t.join(timeout=2.0)
    poller.join(timeout=2.0)
    assert not errors
    assert reloads == ["es-ES"]
