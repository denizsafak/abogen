"""Memory planning contracts for llama.cpp-style on-demand model loading."""

from __future__ import annotations

from pathlib import Path

import pytest

from abogen.application.engines.memory_budget import (
    estimate_working_set_bytes,
    installed_weight_bytes,
)
from abogen.application.engines.residency import (
    MemorySnapshot,
    ModelResidencyManager,
)
from abogen.domain.engine_manifest import get_variant

_GIB = 1024**3


def _sparse_file(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as handle:
        handle.truncate(size)


class _FakeEngine:
    def __init__(self) -> None:
        self.loaded = False
        self.alive = True
        self.unloaded = 0

    def ensure_loaded(self, variant_id, model_path, capability, language="en-US"):
        self.loaded = True

    def unload(self):
        self.loaded = False
        self.alive = False
        self.unloaded += 1

    def dispose(self):
        self.unload()


def test_installed_weight_bytes_uses_real_files_and_ignores_metadata(tmp_path) -> None:
    model_dir = tmp_path / "model"
    _sparse_file(model_dir / "model-00001.safetensors", 2 * _GIB)
    _sparse_file(model_dir / "model-00002.safetensors", 1 * _GIB)
    (model_dir / "config.json").write_text("{}", encoding="utf-8")
    (model_dir / "README.md").write_text("docs", encoding="utf-8")
    assert installed_weight_bytes(model_dir) == 3 * _GIB

    gguf = tmp_path / "model.gguf"
    _sparse_file(gguf, 4 * _GIB)
    assert installed_weight_bytes(gguf) == 4 * _GIB
    assert installed_weight_bytes(tmp_path / "missing") == 0


def test_installed_weight_bytes_dedupes_hardlinks_symlinks_and_audiocpp_aliases(
    tmp_path,
) -> None:
    snapshot = tmp_path / "snapshot"
    _sparse_file(snapshot / "voxcpm2-Q8_0.gguf", 3 * _GIB)
    # A hardlink alias created for audio.cpp materialization and a symlink to
    # the same file must not double the planned model memory.
    (snapshot / ".voxcpm2-Q8_0.audiocpp.gguf").hardlink_to(
        snapshot / "voxcpm2-Q8_0.gguf"
    )
    (snapshot / "model-link.gguf").symlink_to(snapshot / "voxcpm2-Q8_0.gguf")
    # Even a copied alias (cross-device fallback) is a generated duplicate.
    _sparse_file(snapshot / ".other.audiocpp.gguf", 3 * _GIB)
    assert installed_weight_bytes(snapshot) == 3 * _GIB


def test_estimate_prefers_actual_weight_size_over_manifest_guess(tmp_path) -> None:
    pair = get_variant("voxcpm-2-q8")
    assert pair is not None
    variant = pair[1]
    model_dir = tmp_path / "voxcpm"
    _sparse_file(model_dir / "voxcpm2-Q8_0.gguf", 3 * _GIB)

    plan = estimate_working_set_bytes(variant, "cuda", model_dir)
    assert plan.source == "installed-files"
    assert plan.weights_bytes == 3 * _GIB
    # GPU overhead is at least 512 MiB and follows the weight footprint.
    assert plan.overhead_bytes == int(3 * _GIB * 0.20)
    assert plan.total_bytes == plan.weights_bytes + plan.overhead_bytes

    fallback = estimate_working_set_bytes(variant, "cuda", tmp_path / "absent")
    assert fallback.source == "manifest"
    assert fallback.total_bytes == variant.required_memory_bytes("cuda")


def test_cpu_only_variant_never_reserves_gpu_memory_from_files(tmp_path) -> None:
    pair = get_variant("pocket-tts-b6369a24")
    assert pair is not None
    variant = pair[1]
    model_dir = tmp_path / "pocket"
    _sparse_file(model_dir / "model.safetensors", _GIB)
    plan = estimate_working_set_bytes(variant, "cuda", model_dir)
    assert plan.total_bytes == 0
    assert plan.source == "cpu-only"


def test_residency_uses_installed_file_size_and_remembers_measured_ram(
    tmp_path,
) -> None:
    pair = get_variant("dots-tts-soar")
    assert pair is not None
    variant = pair[1]
    model_dir = tmp_path / "dots"
    _sparse_file(model_dir / "model.safetensors", _GIB)
    plan = estimate_working_set_bytes(variant, "cpu", model_dir)

    created: list[_FakeEngine] = []

    def _live_engines() -> list[_FakeEngine]:
        return [engine for engine in created if engine.loaded and engine.alive]

    class _Probe:
        def __call__(self) -> MemorySnapshot:
            free = (16 - 3 * len(_live_engines())) * _GIB
            return MemorySnapshot(
                gpu_total_bytes=10 * _GIB,
                gpu_free_bytes=10 * _GIB,
                gpu_used_bytes=0,
                gpu_available=True,
                gpu_name="Fake GPU",
                ram_total_bytes=32 * _GIB,
                ram_free_bytes=free,
                ram_used_bytes=32 * _GIB - free,
            )

    def _factory(engine_id, *, device="cpu", language="en-US"):
        engine = _FakeEngine()
        created.append(engine)
        return engine

    manager = ModelResidencyManager(
        engine_factory=_factory,
        memory_probe=_Probe(),
        settings_provider=lambda: {},
        start_reaper=False,
    )
    try:
        with manager.acquire(
            "dots_tts", "dots-tts-soar", model_dir, "voice_cloning", "cpu"
        ) as engine:
            assert engine is not None
        entry = manager._entries[("dots_tts", "dots-tts-soar", "cpu")]
        assert entry.estimate_source == "installed-files"
        assert entry.estimated_bytes == plan.total_bytes
        # The second probe is 3 GB lower: the real RSS measurement beats the
        # file-size planning estimate for the next admission.
        assert entry.measured_bytes == 3 * _GIB
        assert manager._measured_ram[("dots_tts", "dots-tts-soar")] == 3 * _GIB

        manager.unload_all()
        with manager.acquire(
            "dots_tts", "dots-tts-soar", model_dir, "voice_cloning", "cpu"
        ) as engine:
            assert engine is not None
        reentry = manager._entries[("dots_tts", "dots-tts-soar", "cpu")]
        assert reentry.estimate_source == "measured"
        assert reentry.estimated_bytes == 3 * _GIB
    finally:
        manager.close()


def test_status_memory_bytes_and_live_usage_cap() -> None:
    from abogen.application.engines.residency import LoadedModelEntry

    class _AliveEngine:
        alive = True

    manager = ModelResidencyManager(
        engine_factory=lambda *args, **kwargs: _AliveEngine(),
        memory_probe=lambda: MemorySnapshot(
            gpu_available=True,
            gpu_name="Fake GPU",
            gpu_total_bytes=6 * _GIB,
            gpu_free_bytes=3 * _GIB,
            gpu_used_bytes=3 * _GIB,
            ram_total_bytes=32 * _GIB,
            ram_free_bytes=16 * _GIB,
            ram_used_bytes=16 * _GIB,
        ),
        settings_provider=lambda: {},
        start_reaper=False,
    )
    manager._entries[("voxcpm", "voxcpm-2-q8", "cuda")] = LoadedModelEntry(
        key=("voxcpm", "voxcpm-2-q8", "cuda"),
        engine_id="voxcpm",
        variant_id="voxcpm-2-q8",
        variant_name="Q8_0 (Recommended)",
        device="cuda",
        estimated_bytes=10 * _GIB,
        measured_bytes=0,
        state="loaded",
        engine=_AliveEngine(),
    )
    status = manager.status()
    loaded = status["loaded_models"][0]
    assert loaded["memory_bytes"] == 10 * _GIB
    assert loaded["estimated_bytes"] == 10 * _GIB
    # The estimate exceeds the card, but the readout is capped to actual live
    # GPU usage so it can never show more used than the device holds.
    assert status["gpu_used_by_abogen_bytes"] == 3 * _GIB
    assert status["gpu_used_by_abogen_bytes"] <= status["gpu_total_bytes"]
