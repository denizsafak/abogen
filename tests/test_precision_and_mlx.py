"""Cross-vendor precision, seeding and Apple Silicon MLX coverage.

These tests pin the hardware contract the optional engines rely on:

- NVIDIA CUDA: bfloat16 only on Ampere and newer, float16 on Turing.
- AMD ROCm: bfloat16 only on RDNA3+/CDNA2+, float16 on RDNA1/RDNA2, which is
  decided from ``gcnArchName`` (``get_device_capability`` is meaningless there).
- Intel XPU: bfloat16, the native XMX precision.
- Apple Silicon MPS: float16, which halves unified memory use.
- CPU: float32.

They also cover deterministic seeding on every accelerator and the MLX 8-bit
VoxCPM 2 runtime that runs on Apple Silicon without PyTorch.
"""

from __future__ import annotations

import sys
import types
from types import SimpleNamespace

import numpy as np
import pytest

from abogen.tts_plugin import precision, seeding


# ---------------------------------------------------------------------------
# AMD ROCm
# ---------------------------------------------------------------------------


class _Dtype:
    """Sentinel dtype, so a fake torch module can answer identity checks."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:  # pragma: no cover - debugging only
        return f"<dtype {self.name}>"


BF16 = _Dtype("bfloat16")
FP16 = _Dtype("float16")
FP32 = _Dtype("float32")


def _rocm_torch(arch: str, capability: tuple[int, int] = (10, 3)):
    """Fake HIP torch build: capability is deliberately architecture-blind."""
    props = SimpleNamespace(gcnArchName=arch)
    cuda = SimpleNamespace(
        get_device_properties=lambda index=0: props,
        get_device_capability=lambda index=0: capability,
        is_bf16_supported=lambda *args, **kwargs: True,
    )
    return SimpleNamespace(
        cuda=cuda,
        version=SimpleNamespace(hip="6.2.41133"),
        bfloat16=BF16,
        float16=FP16,
        float32=FP32,
    )


@pytest.mark.parametrize(
    ("arch", "native"),
    (
        # RDNA1/RDNA2 have no native bfloat16 matrix cores. Asking for them is
        # what crashes or stalls rocBLAS on an RX 6000 card.
        ("gfx1010", False),
        ("gfx1030:sramecc-:xnack-", False),
        ("gfx1031", False),
        # RDNA3/RDNA4.
        ("gfx1100", True),
        ("gfx1101:sramecc+:xnack-", True),
        ("gfx1200", True),
        # CDNA2/CDNA3.
        ("gfx90a", True),
        ("gfx940", True),
        ("gfx941", True),
        ("gfx942:sramecc+:xnack-", True),
        ("gfx950", True),
        # CDNA1 (MI100) and unknown architecture names stay on float16.
        ("gfx908", False),
        ("", False),
        ("unknown", False),
    ),
)
def test_rocm_architecture_decides_native_bfloat16(arch: str, native: bool) -> None:
    torch_mod = _rocm_torch(arch)
    assert precision.cuda_supports_native_bf16(torch_mod) is native
    expected = BF16 if native else FP16
    assert precision.select_runtime_dtype(torch_mod, "cuda") is expected
    assert precision.cuda_half_dtype(torch_mod) is expected


def test_rocm_rdna2_selects_float16_despite_optimistic_probe() -> None:
    """gfx1030 reports is_bf16_supported True, yet float16 must win."""
    torch_mod = _rocm_torch("gfx1030:sramecc-:xnack-", capability=(10, 3))
    assert precision._is_rocm(torch_mod) is True
    assert precision.cuda_supports_native_bf16(torch_mod) is False
    assert precision.select_runtime_dtype(torch_mod, "cuda") is FP16
    assert precision.cuda_precision_name(torch_mod) == "float16"


def test_rocm_device_index_reaches_the_owning_gpu() -> None:
    seen: list[int] = []

    def _props(index: int = 0):
        seen.append(index)
        return SimpleNamespace(gcnArchName="gfx1100")

    torch_mod = _rocm_torch("gfx1030")
    torch_mod.cuda.get_device_properties = _props

    assert precision.cuda_supports_native_bf16(torch_mod, "cuda:1") is True
    assert seen[-1] == 1
    assert precision.select_runtime_dtype(torch_mod, "cuda:1") is BF16


# ---------------------------------------------------------------------------
# NVIDIA CUDA
# ---------------------------------------------------------------------------


def test_nvidia_turing_ampere_and_blackwell(monkeypatch) -> None:
    torch = pytest.importorskip("torch")
    monkeypatch.setattr(torch.version, "hip", None, raising=False)
    monkeypatch.setattr(torch.cuda, "is_bf16_supported", lambda *a, **k: True)

    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (7, 5))
    assert precision.cuda_supports_native_bf16(torch) is False
    assert precision.select_runtime_dtype(torch, "cuda") is torch.float16

    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (8, 6))
    assert precision.cuda_supports_native_bf16(torch) is True
    assert precision.select_runtime_dtype(torch, "cuda") is torch.bfloat16

    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (12, 0))
    assert precision.cuda_supports_native_bf16(torch) is True
    assert precision.select_runtime_dtype(torch, "cuda") is torch.bfloat16


def test_multi_gpu_device_index_is_forwarded(monkeypatch) -> None:
    torch = pytest.importorskip("torch")
    monkeypatch.setattr(torch.version, "hip", None, raising=False)
    monkeypatch.setattr(torch.cuda, "is_bf16_supported", lambda *a, **k: True)
    seen: list[int] = []

    def _capability(index: int = 0):
        seen.append(index)
        return (7, 5) if index == 1 else (8, 6)

    monkeypatch.setattr(torch.cuda, "get_device_capability", _capability)

    assert precision.cuda_supports_native_bf16(torch, "cuda:1") is False
    assert seen[-1] == 1
    assert precision.cuda_supports_native_bf16(torch, "cuda:0") is True
    assert seen[-1] == 0
    # A bare device name means the first card.
    assert precision.cuda_supports_native_bf16(torch, "cuda") is True
    assert seen[-1] == 0


def test_old_torch_without_emulation_keyword_uses_capability(monkeypatch) -> None:
    torch = pytest.importorskip("torch")
    monkeypatch.setattr(torch.version, "hip", None, raising=False)
    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda *a, **k: (8, 0))
    monkeypatch.setattr(torch.cuda, "is_bf16_supported", lambda: True)
    assert precision.cuda_supports_native_bf16(torch) is True


# ---------------------------------------------------------------------------
# Intel XPU, Apple MPS and CPU
# ---------------------------------------------------------------------------


def test_xpu_mps_and_cpu_dtypes() -> None:
    torch = pytest.importorskip("torch")
    assert precision.select_runtime_dtype(torch, "xpu") is torch.bfloat16
    assert precision.select_runtime_dtype(torch, "xpu:1") is torch.bfloat16
    assert precision.select_runtime_dtype(torch, "mps") is torch.float16
    assert precision.select_runtime_dtype(torch, "cpu") is torch.float32
    assert precision.select_runtime_dtype(torch, "disk") is torch.float32


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------


class _FakeGenerator:
    def __init__(self, device: str) -> None:
        self.device = device
        self.seeds: list[int] = []

    def manual_seed(self, value: int) -> "_FakeGenerator":
        self.seeds.append(value)
        return self


def _fake_torch(fail_generator: frozenset[str] = frozenset()):
    calls = {
        "generators": [],
        "cpu_seed": [],
        "cuda_seed": [],
        "mps_seed": [],
        "xpu_seed": [],
    }

    def _generator(device: str = "cpu"):
        calls["generators"].append(device)
        if device in fail_generator:
            raise RuntimeError(f"Generator is not supported on {device}")
        return _FakeGenerator(device)

    fake = SimpleNamespace(
        Generator=_generator,
        manual_seed=lambda value: calls["cpu_seed"].append(value),
        cuda=SimpleNamespace(
            is_available=lambda: True,
            manual_seed_all=lambda value: calls["cuda_seed"].append(value),
        ),
        mps=SimpleNamespace(
            is_available=lambda: True,
            manual_seed=lambda value: calls["mps_seed"].append(value),
        ),
        xpu=SimpleNamespace(
            is_available=lambda: True,
            manual_seed_all=lambda value: calls["xpu_seed"].append(value),
        ),
    )
    return fake, calls


def test_apply_seed_covers_cuda_mps_and_xpu(monkeypatch) -> None:
    fake, calls = _fake_torch()
    monkeypatch.setitem(sys.modules, "torch", fake)

    generator = seeding.apply_seed(1234, "cuda")
    assert isinstance(generator, _FakeGenerator)
    assert generator.device == "cuda"
    assert calls["cuda_seed"] == [1234]
    assert calls["mps_seed"] == [1234]
    assert calls["xpu_seed"] == [1234]
    assert calls["cpu_seed"] == [1234]

    assert seeding.apply_seed(7, "mps").device == "mps"
    assert seeding.apply_seed(8, "xpu:1").device == "xpu:1"
    assert seeding.apply_seed(9, "cpu").device == "cpu"
    # "gpu" is the app's old shorthand for CUDA.
    assert seeding.apply_seed(10, "gpu").device == "cuda"


def test_apply_seed_never_hands_a_cpu_generator_to_mps(monkeypatch) -> None:
    fake, calls = _fake_torch(fail_generator=frozenset({"mps", "xpu"}))
    monkeypatch.setitem(sys.modules, "torch", fake)

    assert seeding.apply_seed(42, "mps") is None
    assert seeding.apply_seed(42, "xpu") is None
    assert calls["generators"] == ["mps", "xpu"]
    # CUDA keeps its compatibility fallback.
    assert seeding.apply_seed(42, "cuda").device == "cuda"


# ---------------------------------------------------------------------------
# VoxCPM 2 MLX 8-bit on Apple Silicon
# ---------------------------------------------------------------------------


def test_voxcpm_mlx_variant_manifest() -> None:
    from abogen.domain.engine_manifest import ENGINE_BY_ID, get_variant

    found = get_variant("voxcpm-2-mlx-8bit")
    assert found is not None
    engine, variant = found
    assert engine.id == "voxcpm"
    assert variant.name == "VoxCPM 2 (MLX 8-bit, Apple Silicon)"
    assert variant.repo_id == "mlx-community/VoxCPM2-8bit"
    assert variant.platforms == ("darwin",)
    assert variant.architectures == ("arm64",)
    assert variant.license_name == "Apache-2.0"
    assert variant.requires_license_acceptance is False
    assert variant.is_default is False
    assert variant.sample_rate == 48000
    assert variant.size_bytes == 3_226_000_000
    assert variant.supports_clone_direction is True
    assert variant.supports_seed is True
    assert "voice_cloning" in variant.capabilities
    assert "voice_design" in variant.capabilities

    data = variant.to_dict()
    assert data["platforms"] == ["darwin"]
    assert data["architectures"] == ["arm64"]

    # The base weights stay the default, and the MLX runtime package installs
    # only on Apple Silicon macOS.
    voxcpm = ENGINE_BY_ID["voxcpm"]
    assert [item.id for item in voxcpm.variants if item.is_default] == ["voxcpm-2"]
    markers = [p for p in voxcpm.runtime.packages if p.startswith("mlx-audio")]
    assert markers == [
        "mlx-audio>=0.6.10; sys_platform == 'darwin' and platform_machine == 'arm64'"
    ]


def _install_fake_mlx_audio(monkeypatch, calls: list[dict]):
    class _Model:
        sample_rate = 48000

        def generate(self, **kwargs):
            calls.append(dict(kwargs))
            return SimpleNamespace(
                audio=np.linspace(-0.5, 0.5, 480, dtype=np.float32),
                sample_rate=48000,
            )

    def load_model(path: str):
        calls.append({"path": path})
        return _Model()

    module = types.ModuleType("mlx_audio")
    tts_module = types.ModuleType("mlx_audio.tts")
    utils_module = types.ModuleType("mlx_audio.tts.utils")
    tts_module.load_model = load_model  # type: ignore[attr-defined]
    utils_module.load_model = load_model  # type: ignore[attr-defined]
    module.tts = tts_module  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mlx_audio", module)
    monkeypatch.setitem(sys.modules, "mlx_audio.tts", tts_module)
    monkeypatch.setitem(sys.modules, "mlx_audio.tts.utils", utils_module)


def _apple_silicon(monkeypatch, engine_module) -> None:
    monkeypatch.setattr(engine_module.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(engine_module.platform, "machine", lambda: "arm64")


def test_mlx_runtime_synthesizes_with_mocked_mlx_audio(tmp_path, monkeypatch) -> None:
    from plugins.voxcpm import engine as vox

    calls: list[dict] = []
    _install_fake_mlx_audio(monkeypatch, calls)
    _apple_silicon(monkeypatch, vox)

    model_path = tmp_path / "mlx-community--VoxCPM2-8bit"
    model_path.mkdir()
    runtime = vox._MlxVoxCPMRuntime(model_path)
    assert runtime.sample_rate == 48000
    assert calls[0] == {"path": str(model_path)}

    reference = tmp_path / "reference.wav"
    reference.write_bytes(b"RIFF")

    engine = vox.VoxCPMEngine(runtime_factory=lambda: runtime)
    try:
        audio, sample_rate = engine.synthesize_with_runtime(
            runtime,
            text="Hello.",
            voice_key="default",
            language="en-US",
            speed=1.0,
            clone_wav=reference,
            clone_transcript="Reference words.",
            parameters={
                "cfg_value": 3.0,
                "inference_timesteps": 12,
                "seed": 7,
            },
        )
    finally:
        engine.dispose()

    assert sample_rate == 48000
    assert audio.dtype == np.float32
    assert audio.ndim == 1
    assert audio.size == 480
    call = calls[-1]
    assert call["text"] == "Hello."
    assert call["ref_audio"] == str(reference)
    assert call["ref_text"] == "Reference words."
    assert call["cfg_value"] == 3.0
    assert call["inference_timesteps"] == 12


def test_mlx_checkpoint_detected_from_quantized_config(tmp_path, monkeypatch) -> None:
    from plugins.voxcpm import engine as vox

    calls: list[dict] = []
    _install_fake_mlx_audio(monkeypatch, calls)
    _apple_silicon(monkeypatch, vox)

    weights = tmp_path / "VoxCPM2-8bit"
    weights.mkdir()
    (weights / "config.json").write_text('{"quantization": {"group_size": 64}}')

    runtime = vox._default_runtime_factory(
        "mlx-community/VoxCPM2-8bit", weights, "mps"
    )
    assert isinstance(runtime, vox._MlxVoxCPMRuntime)
    assert calls[0] == {"path": str(weights)}


def test_mlx_checkpoint_refuses_non_apple_silicon(tmp_path, monkeypatch) -> None:
    from abogen.tts_plugin.errors import ModelLoadError
    from plugins.voxcpm import engine as vox

    monkeypatch.setattr(vox.platform, "system", lambda: "Linux")
    monkeypatch.setattr(vox.platform, "machine", lambda: "x86_64")
    weights = tmp_path / "mlx-community--VoxCPM2-8bit"
    weights.mkdir()

    with pytest.raises(ModelLoadError):
        vox._MlxVoxCPMRuntime(weights)


def test_mlx_audio_output_is_mono_float32() -> None:
    from plugins.voxcpm.engine import _extract_mlx_result

    stereo = SimpleNamespace(
        audio=[[0.5, 0.5, 0.5], [0.1, 0.1, 0.1]],
        sample_rate=48000,
    )
    audio, rate = _extract_mlx_result(stereo)
    assert rate == 48000
    assert audio.shape == (3,)
    assert audio.dtype == np.float32
    assert audio[0] == pytest.approx(0.3, abs=1e-6)


# ---------------------------------------------------------------------------
# Preview GPU failure classification
# ---------------------------------------------------------------------------


def test_gpu_failure_ignores_bare_device_and_driver_words() -> None:
    from abogen.application import voice_preview

    assert voice_preview._is_gpu_failure(
        RuntimeError("device attribute is missing")
    ) is False
    assert voice_preview._is_gpu_failure(
        RuntimeError("driver returned an empty result")
    ) is False
    assert voice_preview._is_gpu_failure(
        RuntimeError("cuda driver mismatch")
    ) is True
    assert voice_preview._is_gpu_failure(
        RuntimeError("gpu driver crashed")
    ) is True
    assert voice_preview._is_gpu_failure(RuntimeError("HIP error: invalid code")) is True
    assert voice_preview._is_gpu_failure(RuntimeError("ROCm failure")) is True
    assert voice_preview._is_gpu_failure(
        RuntimeError("MPS backend failed")
    ) is True
    assert voice_preview._is_gpu_failure(RuntimeError("XPU queue lost")) is True
    assert voice_preview._is_gpu_failure(
        RuntimeError("Vulkan device lost")
    ) is True
    assert voice_preview._is_gpu_failure(
        RuntimeError("cuda out of memory")
    ) is True
