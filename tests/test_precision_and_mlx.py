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


def test_voxcpm_gguf_variants_manifest() -> None:
    from abogen.domain.engine_manifest import ENGINE_BY_ID, get_variant

    voxcpm = ENGINE_BY_ID["voxcpm"]
    assert voxcpm.runtime.native_runtime == "audiocpp"
    assert voxcpm.runtime.requires_gpu is False
    assert set(voxcpm.runtime.platforms) == {"linux", "windows", "darwin"}
    assert [item.id for item in voxcpm.variants] == [
        "voxcpm-2-q8",
        "voxcpm-2-q4",
        "voxcpm-2-bf16",
    ]
    assert [item.id for item in voxcpm.variants if item.is_default] == ["voxcpm-2-q8"]

    found = get_variant("voxcpm-2-q8")
    assert found is not None
    engine, variant = found
    assert engine.id == "voxcpm"
    assert variant.name == "Q8_0 (Recommended)"
    assert variant.repo_id == "NANI-Nithin/VoxCPM2-GGUF"
    assert variant.download_patterns == ("voxcpm2-Q8_0.gguf",)
    assert variant.license_name == "Apache-2.0"
    assert variant.requires_license_acceptance is False
    assert variant.sample_rate == 48000
    assert variant.supports_clone_direction is True
    assert variant.supports_seed is True
    assert variant.clone_requires_transcript is False
    assert "voice_cloning" in variant.capabilities
    assert "voice_design" in variant.capabilities


def test_voxcpm_audiocpp_payload_modes(tmp_path) -> None:
    from plugins.voxcpm.engine import VoxCPMAudioCppRuntime

    gguf = tmp_path / "voxcpm2-Q8_0.gguf"
    gguf.write_bytes(b"GGUF")
    runtime = VoxCPMAudioCppRuntime(gguf, device="cpu", autostart=False)
    assert runtime.family == "voxcpm2"
    assert runtime.engine_id == "voxcpm"
    assert runtime.sample_rate == 48000

    # 1. Voice design
    design_payload = runtime._build_speech_payload(
        text="Hello world.",
        instruct="warm calm narrator",
        guidance_scale=2.2,
        num_inference_steps=12,
        seed=42,
    )
    assert design_payload["input"] == "(warm calm narrator)Hello world."
    assert "voice_ref" not in design_payload
    assert design_payload["guidance_scale"] == pytest.approx(2.2)
    assert design_payload["num_inference_steps"] == 12
    assert design_payload["seed"] == 42
    assert design_payload["retry_badcase"] is False

    ref = tmp_path / "ref.wav"
    ref.write_bytes(b"RIFF")

    # 2. Continuation / ultimate cloning (transcript, no direction)
    cont_payload = runtime._build_speech_payload(
        text="Clone line.",
        ref_audio=ref,
        ref_text="Spoken reference text.",
    )
    assert cont_payload["input"] == "Clone line."
    assert cont_payload["voice_ref"]["type"] == "path"
    assert cont_payload["reference_text"] == "Spoken reference text."
    assert cont_payload["ultimate_clone"] is True

    # 3. Controllable cloning (direction overrides continuation mode)
    ctrl_payload = runtime._build_speech_payload(
        text="Clone line.",
        ref_audio=ref,
        ref_text="Spoken reference text.",
        instruct="excited",
    )
    assert ctrl_payload["input"] == "(excited)Clone line."
    assert ctrl_payload["voice_ref"]["type"] == "path"
    assert "reference_text" not in ctrl_payload
    assert "ultimate_clone" not in ctrl_payload

    # 4. Reference-only timbre cloning (no transcript, no direction)
    ref_only = runtime._build_speech_payload(text="Clone line.", ref_audio=ref)
    assert ref_only["input"] == "Clone line."
    assert ref_only["voice_ref"]["type"] == "path"
    assert "reference_text" not in ref_only
    assert "ultimate_clone" not in ref_only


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
