from types import SimpleNamespace
from unittest.mock import patch


class TestSelectDevice:
    def test_returns_mps_for_metal(self) -> None:
        from abogen.domain.device import select_device

        with patch("abogen.domain.device._select_backend", return_value=SimpleNamespace(backend="metal")):
            assert select_device() == "mps"

    def test_returns_cuda_for_nvidia_amd_backends(self) -> None:
        from abogen.domain.device import select_device

        for backend in ("cuda", "rocm", "hip"):
            with patch("abogen.domain.device._select_backend", return_value=SimpleNamespace(backend=backend)):
                assert select_device() == "cuda"

    def test_returns_gpu_for_vulkan(self) -> None:
        from abogen.domain.device import select_device

        with patch("abogen.domain.device._select_backend", return_value=SimpleNamespace(backend="vulkan")):
            assert select_device() == "gpu"

    def test_returns_cpu_when_backend_fails_or_cpu(self) -> None:
        from abogen.domain.device import select_device

        with patch("abogen.domain.device._select_backend", return_value=SimpleNamespace(backend="cpu")):
            assert select_device() == "cpu"
        with patch("abogen.domain.device._select_backend", side_effect=RuntimeError("boom")):
            assert select_device() == "cpu"
