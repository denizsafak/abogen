"""Tests for GPU -> RAM -> disk offload helpers and the engine fallbacks.

Covers the shared helpers in ``abogen/tts_plugin/offload.py`` plus the VoxCPM 2
load/generation changes and the accelerate fallback that Qwen3-TTS, OmniVoice
and Audio8 TTS now use when a full-GPU load exceeds free VRAM.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from abogen.tts_plugin import offload


def _build_fake_builder(calls: list, offload_dir: Path):
    """Return a stand-in ``build_accelerate_offload_kwargs`` recording calls."""

    def _builder(target_device, *, engine_id, **_kwargs):
        calls.append((target_device, engine_id))
        kwargs = {
            "device_map": "auto",
            "max_memory": {0: "4096MiB", "cpu": "8192MiB"},
            "offload_folder": str(offload_dir),
            "offload_state_dict": True,
        }
        return kwargs, offload_dir

    return _builder


def test_build_accelerate_offload_kwargs_probes_and_cleans_up(monkeypatch) -> None:
    monkeypatch.setattr(offload, "_cuda_free_mib", lambda: 5600)
    monkeypatch.setattr(offload, "_available_ram_mib", lambda: 16000)

    kwargs, folder = offload.build_accelerate_offload_kwargs(
        "cuda:0", engine_id="qwen3_tts"
    )

    assert kwargs["device_map"] == "auto"
    # 5600 MiB free minus the 768 MiB headroom.
    assert kwargs["max_memory"][0] == "4832MiB"
    # 16000 MiB available minus the 2048 MiB headroom.
    assert kwargs["max_memory"]["cpu"] == "13952MiB"
    assert kwargs["offload_state_dict"] is True
    assert kwargs["offload_folder"] == str(folder)

    assert folder.is_dir()
    assert folder.name.startswith("abogen-offload-qwen3_tts-")
    assert ".config" not in str(folder)
    # Offload shards are never written under the user's config directory.
    assert Path.home() / ".config" not in folder.parents

    offload.cleanup_offload_dir(folder)
    assert not folder.exists()


def test_build_accelerate_offload_kwargs_clamps_small_probes(monkeypatch) -> None:
    monkeypatch.setattr(offload, "_cuda_free_mib", lambda: 64)
    monkeypatch.setattr(offload, "_available_ram_mib", lambda: 512)

    kwargs, folder = offload.build_accelerate_offload_kwargs(
        "cuda:1", engine_id="omnivoice"
    )

    assert kwargs["max_memory"][1] == "1024MiB"
    assert kwargs["max_memory"]["cpu"] == "2048MiB"
    offload.cleanup_offload_dir(folder)


def test_managed_offload_dir_is_unique_and_removable() -> None:
    first = offload.managed_offload_dir("voxcpm")
    second = offload.managed_offload_dir("voxcpm")
    try:
        assert first != second
        assert first.is_dir() and second.is_dir()
        assert "abogen-offload-voxcpm-" in first.name
    finally:
        offload.cleanup_offload_dir(first)
        offload.cleanup_offload_dir(second)
    assert not first.exists()
    assert not second.exists()
    # Cleaning a folder twice, or a missing one, is harmless.
    offload.cleanup_offload_dir(first)
    offload.cleanup_offload_dir(None)


def test_accelerate_available_probes_without_importing(monkeypatch) -> None:
    import importlib.util

    seen: list[str] = []

    def _find_spec(name, *args, **kwargs):
        seen.append(name)
        return None

    monkeypatch.setattr(importlib.util, "find_spec", _find_spec)
    assert offload.accelerate_available() is False
    assert seen == ["accelerate"]
    # The probe is a find_spec lookup only: the wheel is never imported.
    assert "accelerate" not in sys.modules


def test_is_cuda_oom_detects_torch_errors_and_wrapped_messages() -> None:
    torch = pytest.importorskip("torch")

    assert offload.is_cuda_oom(
        RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")
    )
    assert offload.is_cuda_oom(RuntimeError("CUDA error: out of memory"))
    assert offload.is_cuda_oom(torch.cuda.OutOfMemoryError("allocation failed"))

    wrapped = RuntimeError("Failed to load model")
    wrapped.__cause__ = RuntimeError("CUDA out of memory")
    assert offload.is_cuda_oom(wrapped)

    assert offload.is_cuda_oom(ValueError("configuration file is invalid")) is False


def test_cuda_parameter_dtype_hook_casts_at_registration_time() -> None:
    torch = pytest.importorskip("torch")

    with offload.cuda_parameter_dtype_hook(torch, torch.float16):
        linear = torch.nn.Linear(8, 4)
        embedding = torch.nn.Embedding(10, 4)

    assert linear.weight.dtype is torch.float16
    assert linear.bias.dtype is torch.float16
    assert embedding.weight.dtype is torch.float16
    # Casting at registration must not silently disable gradients.
    assert linear.weight.requires_grad is True

    after = torch.nn.Linear(8, 4)
    assert after.weight.dtype is torch.float32

    with offload.cuda_parameter_dtype_hook(torch, None):
        untouched = torch.nn.Linear(4, 4)
    assert untouched.weight.dtype is torch.float32

    # A torch stand-in without the registration hook is a no-op, not a crash.
    with offload.cuda_parameter_dtype_hook(SimpleNamespace(), torch.float16):
        pass


# ---------------------------------------------------------------------------
# VoxCPM 2
# ---------------------------------------------------------------------------


def _install_fake_voxcpm(
    monkeypatch, calls: list, events: list | None = None
) -> None:
    class _FakeVoxCPM:
        @staticmethod
        def from_pretrained(target, **kwargs):
            calls.append(dict(kwargs))
            if events is not None:
                events.append("load")
            return SimpleNamespace(
                tts_model=SimpleNamespace(sample_rate=48000),
                generate=lambda **inner: np.zeros(32, dtype=np.float32),
            )

    module = types.ModuleType("voxcpm")
    module.VoxCPM = _FakeVoxCPM  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "voxcpm", module)


def test_voxcpm_load_skips_denoiser_and_uses_native_precision(monkeypatch) -> None:
    from contextlib import contextmanager

    from plugins.voxcpm import engine as vox

    torch = pytest.importorskip("torch")
    calls: list[dict] = []
    events: list = []
    hook_dtypes: list = []
    _install_fake_voxcpm(monkeypatch, calls, events)
    monkeypatch.setattr(vox, "is_available", lambda: True)
    monkeypatch.setattr(vox, "is_offline_mode", lambda: False)

    @contextmanager
    def _tracked_hook(torch_mod, dtype):
        hook_dtypes.append(dtype)
        events.append("hook_enter")
        try:
            yield
        finally:
            events.append("hook_exit")

    monkeypatch.setattr(vox, "cuda_parameter_dtype_hook", _tracked_hook)

    # Turing (RTX 2060): float16, never the emulated bfloat16 path.
    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (7, 5))
    monkeypatch.setattr(torch.cuda, "is_bf16_supported", lambda *a, **k: True)
    vox._default_runtime_factory("openbmb/VoxCPM2", None, "cuda")
    assert calls[-1]["load_denoiser"] is False
    assert "dtype" not in calls[-1]
    assert hook_dtypes[-1] is torch.float16
    assert events[-3:] == ["hook_enter", "load", "hook_exit"]

    # Ampere and newer keep native bfloat16.
    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (8, 6))
    vox._default_runtime_factory("openbmb/VoxCPM2", None, "cuda")
    assert "dtype" not in calls[-1]
    assert hook_dtypes[-1] is torch.bfloat16
    assert events[-3:] == ["hook_enter", "load", "hook_exit"]

    # CPU has no tensor cores and VoxCPM is float32-trained.
    vox._default_runtime_factory("openbmb/VoxCPM2", None, "cpu")
    assert "dtype" not in calls[-1]
    assert hook_dtypes[-1] is torch.float32
    assert events[-3:] == ["hook_enter", "load", "hook_exit"]


def test_voxcpm_omits_keywords_an_older_loader_does_not_declare(monkeypatch) -> None:
    from plugins.voxcpm import engine as vox

    calls: list[dict] = []

    class _FakeVoxCPM:
        @staticmethod
        def from_pretrained(target, device=None, local_files_only=False):
            calls.append(
                {"device": device, "local_files_only": local_files_only}
            )
            return SimpleNamespace(
                tts_model=SimpleNamespace(sample_rate=48000),
                generate=lambda **inner: np.zeros(8, dtype=np.float32),
            )

    module = types.ModuleType("voxcpm")
    module.VoxCPM = _FakeVoxCPM  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "voxcpm", module)
    monkeypatch.setattr(vox, "is_available", lambda: True)
    monkeypatch.setattr(vox, "is_offline_mode", lambda: False)

    vox._default_runtime_factory("openbmb/VoxCPM2", None, "cpu")
    assert "load_denoiser" not in calls[-1]
    assert "dtype" not in calls[-1]


def test_gpu_failure_rejects_python_signature_errors() -> None:
    from abogen.application import voice_preview
    from abogen.tts_plugin.errors import ModelLoadError

    assert voice_preview._is_gpu_failure(
        ModelLoadError(
            "Failed to load VoxCPM: VoxCPM.__init__() got an unexpected keyword argument 'dtype'"
        )
    ) is False
    assert voice_preview._is_gpu_failure(
        ModelLoadError("loader() missing 1 required positional argument: 'model'")
    ) is False
    assert voice_preview._is_gpu_failure(
        ModelLoadError("Model object has no attribute generate")
    ) is False
    assert voice_preview._is_gpu_failure(
        ModelLoadError("load() takes 2 positional arguments but 3 were given")
    ) is False
    # Real GPU failures still qualify for the CPU fallback prompt.
    assert voice_preview._is_gpu_failure(
        ModelLoadError("CUDA out of memory while loading weights")
    ) is True


def test_voxcpm_generation_is_bounded_and_inference_only() -> None:
    from plugins.voxcpm.engine import VoxCPMEngine

    torch = pytest.importorskip("torch")
    seen: dict = {}

    def _generate(**kwargs):
        seen.update(kwargs)
        seen["inference"] = torch.is_inference_mode_enabled()
        return np.zeros(32, dtype=np.float32)

    runtime = SimpleNamespace(
        device="cpu",
        tts_model=SimpleNamespace(sample_rate=48000),
        generate=_generate,
    )
    engine = VoxCPMEngine(runtime_factory=lambda: runtime)
    try:
        audio, sample_rate = engine.synthesize_with_runtime(
            runtime,
            text="Hello.",
            voice_key="default",
            language="en-US",
            speed=1.0,
            clone_wav=None,
            clone_transcript="",
            parameters={"max_len": 10_000_000},
        )
    finally:
        engine.dispose()

    assert seen["max_len"] == 4096
    assert seen["retry_badcase"] is False
    assert seen["inference"] is True
    assert seen["text"] == "Hello."
    assert sample_rate == 48000
    assert audio.dtype == np.float32


def test_voxcpm_bounded_max_len_rejects_zero_and_negative_values() -> None:
    from plugins.voxcpm.engine import _bounded_max_len

    assert _bounded_max_len(None) == 4096
    assert _bounded_max_len(10_000_000) == 4096
    assert _bounded_max_len(0) == 2
    assert _bounded_max_len(-5) == 2
    assert _bounded_max_len(512) == 512
    assert _bounded_max_len("not a number") == 4096


def test_voxcpm_dispose_frees_cuda_cache(monkeypatch) -> None:
    from plugins.voxcpm import engine as vox

    cleared: list[bool] = []
    monkeypatch.setattr(vox, "clear_cuda_cache", lambda: cleared.append(True))
    runtime = SimpleNamespace(
        tts_model=SimpleNamespace(sample_rate=48000),
        generate=lambda **kw: np.zeros(8, dtype=np.float32),
    )
    engine = vox.VoxCPMEngine(runtime_factory=lambda: runtime)
    engine.ensure_runtime()
    engine.dispose()
    assert cleared


# ---------------------------------------------------------------------------
# Qwen3-TTS
# ---------------------------------------------------------------------------


def _install_fake_qwen(monkeypatch, calls: list, *, failure: str = "oom") -> None:
    class _FakeQwen3TTSModel:
        @staticmethod
        def from_pretrained(model_path, **kwargs):
            calls.append(dict(kwargs))
            if len(calls) == 1:
                if failure == "oom":
                    raise RuntimeError(
                        "CUDA out of memory. Tried to allocate 1.50 GiB"
                    )
                raise ValueError("configuration file is invalid")
            return SimpleNamespace(model=None, device="cpu")

    module = types.ModuleType("qwen_tts")
    module.Qwen3TTSModel = _FakeQwen3TTSModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "qwen_tts", module)


def test_qwen3_tts_retries_with_offload_on_cuda_oom(monkeypatch, tmp_path) -> None:
    from plugins.qwen3_tts import engine as qwen

    pytest.importorskip("torch")
    offload_dir = tmp_path / "abogen-offload-qwen3_tts-test"
    offload_dir.mkdir()
    calls: list[dict] = []
    built: list[tuple] = []
    _install_fake_qwen(monkeypatch, calls)
    monkeypatch.setattr(qwen, "is_available", lambda: True)
    monkeypatch.setattr(qwen, "accelerate_available", lambda: True)
    monkeypatch.setattr(
        qwen, "build_accelerate_offload_kwargs", _build_fake_builder(built, offload_dir)
    )

    runtime = qwen.load_qwen_runtime("org/qwen3-tts", "cuda")

    assert len(calls) == 2
    # The first attempt stays on the full GPU: no offload overhead when fitting.
    assert calls[0]["device_map"] == "cuda:0"
    assert "offload_folder" not in calls[0]
    retry = calls[1]
    assert retry["device_map"] == "auto"
    assert retry["max_memory"]
    assert retry["offload_folder"] == str(offload_dir)
    assert retry["offload_state_dict"] is True
    assert built == [("cuda", "qwen3_tts")]
    assert runtime._abogen_offload_dir == offload_dir

    qwen._dispose_qwen_runtime(runtime)
    assert not offload_dir.exists()
    assert getattr(runtime, "_abogen_offload_dir", None) is None


def test_qwen3_tts_does_not_retry_non_oom_failures(monkeypatch, tmp_path) -> None:
    from plugins.qwen3_tts import engine as qwen
    from abogen.tts_plugin.errors import ModelLoadError

    pytest.importorskip("torch")
    calls: list[dict] = []
    _install_fake_qwen(monkeypatch, calls, failure="config")
    monkeypatch.setattr(qwen, "is_available", lambda: True)
    monkeypatch.setattr(qwen, "accelerate_available", lambda: True)

    with pytest.raises(ModelLoadError):
        qwen.load_qwen_runtime("org/qwen3-tts", "cuda")
    assert len(calls) == 1


def test_qwen3_tts_skips_offload_without_accelerate(monkeypatch) -> None:
    from plugins.qwen3_tts import engine as qwen
    from abogen.tts_plugin.errors import ModelLoadError

    pytest.importorskip("torch")
    calls: list[dict] = []
    _install_fake_qwen(monkeypatch, calls)
    monkeypatch.setattr(qwen, "is_available", lambda: True)
    monkeypatch.setattr(qwen, "accelerate_available", lambda: False)

    with pytest.raises(ModelLoadError):
        qwen.load_qwen_runtime("org/qwen3-tts", "cuda")
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# OmniVoice
# ---------------------------------------------------------------------------


def test_omnivoice_retries_with_offload_and_cleans_up(monkeypatch, tmp_path) -> None:
    from plugins.omnivoice import engine as omni

    pytest.importorskip("torch")
    offload_dir = tmp_path / "abogen-offload-omnivoice-test"
    offload_dir.mkdir()
    calls: list[dict] = []
    built: list[tuple] = []

    class _FakeOmniVoice:
        @staticmethod
        def from_pretrained(target, **kwargs):
            calls.append(dict(kwargs))
            if len(calls) == 1:
                raise RuntimeError("CUDA out of memory")
            return SimpleNamespace(device="cuda:0", generate=lambda **kw: None)

    module = types.ModuleType("omnivoice")
    module.OmniVoice = _FakeOmniVoice  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "omnivoice", module)
    monkeypatch.setattr(omni, "is_available", lambda: True)
    monkeypatch.setattr(omni, "is_offline_mode", lambda: False)
    monkeypatch.setattr(omni, "accelerate_available", lambda: True)
    monkeypatch.setattr(
        omni,
        "build_accelerate_offload_kwargs",
        _build_fake_builder(built, offload_dir),
    )

    runtime = omni._default_runtime_factory("k2-fsa/OmniVoice", "cuda")

    assert len(calls) == 2
    assert calls[0]["device_map"] == "cuda:0"
    retry = calls[1]
    assert retry["device_map"] == "auto"
    assert retry["max_memory"]
    assert retry["offload_folder"] == str(offload_dir)
    assert retry["offload_state_dict"] is True
    assert built == [("cuda:0", "omnivoice")]
    assert runtime._abogen_offload_dir == offload_dir

    engine = omni.OmniVoiceEngine(device="cuda", runtime_factory=lambda: runtime)
    assert engine.ensure_runtime() is runtime
    engine.dispose()
    assert not offload_dir.exists()


# ---------------------------------------------------------------------------
# Audio8 TTS
# ---------------------------------------------------------------------------


def test_audio8_tts_retries_with_offload_and_cleans_up(monkeypatch, tmp_path) -> None:
    from plugins.audio8_tts import engine as audio8

    torch = pytest.importorskip("torch")
    offload_dir = tmp_path / "abogen-offload-audio8_tts-test"
    offload_dir.mkdir()
    calls: list[dict] = []
    built: list[tuple] = []
    moved: list[str] = []

    class _FakeModel:
        @classmethod
        def from_pretrained(cls, target, **kwargs):
            calls.append(dict(kwargs))
            if len(calls) == 1:
                raise RuntimeError("CUDA error: out of memory")
            return cls()

        def eval(self):
            return self

        def to(self, device):
            moved.append(device)
            return self

    class _FakeProcessor:
        @classmethod
        def from_pretrained(cls, target, **kwargs):
            return cls()

    transformers = types.ModuleType("transformers")
    transformers.AutoModel = _FakeModel  # type: ignore[attr-defined]
    transformers.AutoProcessor = _FakeProcessor  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    monkeypatch.setattr(audio8, "is_available", lambda: True)
    monkeypatch.setattr(audio8, "is_offline_mode", lambda: False)
    monkeypatch.setattr(audio8, "accelerate_available", lambda: True)
    monkeypatch.setattr(
        audio8,
        "build_accelerate_offload_kwargs",
        _build_fake_builder(built, offload_dir),
    )
    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (7, 5))
    monkeypatch.setattr(torch.cuda, "is_bf16_supported", lambda *a, **k: False)

    runtime = audio8._default_runtime_factory("Edge0/Audio8-TTS-Preview-0.6b", "cuda")

    assert len(calls) == 2
    assert calls[0]["device_map"] == "cuda:0"
    retry = calls[1]
    assert retry["device_map"] == "auto"
    assert retry["max_memory"]
    assert retry["offload_folder"] == str(offload_dir)
    assert retry["offload_state_dict"] is True
    assert built == [("cuda", "audio8_tts")]
    # accelerate placed the layers itself; a model.to() would undo that.
    assert moved == []
    assert runtime["_abogen_offload_dir"] == offload_dir

    engine = audio8.Audio8TTSEngine(device="cuda", runtime_factory=lambda: runtime)
    assert engine.ensure_runtime() is runtime
    engine.dispose()
    assert not offload_dir.exists()
    assert runtime["model"] is None
