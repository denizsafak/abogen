"""Contracts for the cross-platform native audio.cpp runtime.

These tests never download a release archive. They exercise the verified
asset metadata, the safe extraction rules, device parsing and the runtime
manager integration with small local fixtures.
"""

from __future__ import annotations

import hashlib
import io
import json
import stat
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from abogen.application.engines import native_runtime
from abogen.application.engines.model_store import ModelStore


def _fake_devices() -> list[dict]:
    return [
        {"backend": "vulkan", "device": 0, "name": "NVIDIA GeForce RTX 2060", "kind": "GPU"},
        {"backend": "cpu", "device": 0, "name": "CPU", "kind": "CPU"},
    ]


def _release_payload() -> dict:
    tag = "v0.9.9"
    names = [
        "bin-macos-arm64-metal.tar.gz",
        "bin-macos-x64-cpu.tar.gz",
        "bin-ubuntu-x64-cpu-portable.tar.gz",
        "bin-ubuntu-x64-cpu.tar.gz",
        "bin-ubuntu-x64-cuda12.8-colab.tar.gz",
        "bin-ubuntu-x64-rocm10.0.0-rocblas-test.tar.gz",
        "bin-ubuntu-x64-rocm10.0.0-test.tar.gz",
        "bin-ubuntu-x64-vulkan-portable.tar.gz",
        "bin-ubuntu-x64-vulkan.tar.gz",
        "bin-windows-x64-cpu-portable.zip",
        "bin-windows-x64-cpu.zip",
        "bin-windows-x64-cuda12.4.zip",
        "bin-windows-x64-cuda13.3.zip",
        "bin-windows-x64-vulkan-portable.zip",
        "bin-windows-x64-vulkan.zip",
        "cudart-ubuntu-x64-cuda12.8.tar.gz",
        "cudart-ubuntu-x64-cuda13.3.tar.gz",
        "cudart-windows-x64-cuda12.4.zip",
        "cudart-windows-x64-cuda13.3.zip",
        "lib-ubuntu-x64-cuda12.8.tar.gz",
        "server-config-examples.zip",
    ]
    assets = []
    for index, suffix in enumerate(names):
        name = f"audio-{tag}-{suffix}"
        if suffix == "server-config-examples.zip":
            name = f"audio-{tag}-{suffix}"
        assets.append(
            {
                "name": name,
                "size": 1000 + index,
                "digest": "sha256:" + hashlib.sha256(name.encode()).hexdigest(),
                "browser_download_url": (
                    f"https://github.com/0xShug0/audio.cpp/releases/download/{tag}/{name}"
                ),
            }
        )
    return {"tag_name": tag, "assets": assets}


def test_release_catalog_parses_classifies_and_roundtrips() -> None:
    assert native_runtime.AUDIOCPP_VERSION == "v0.9.9"
    assert native_runtime.AUDIOCPP_RELEASE_TAG == "v0.9.9"
    assert native_runtime.AUDIOCPP_GH_REPO == "0xShug0/audio.cpp"
    catalog = native_runtime.parse_release_payload(_release_payload())
    assert catalog.tag == "v0.9.9"
    assert catalog.source == "api"
    kinds = {asset.kind for asset in catalog.assets}
    assert kinds == {"binary", "cudart", "library", "examples"}
    assert set(native_runtime.available_backends("linux-x64", catalog=catalog)) == {
        "cuda",
        "vulkan",
        "rocm",
        "cpu",
    }
    assert set(native_runtime.available_backends("windows-x64", catalog=catalog)) == {
        "cuda",
        "vulkan",
        "cpu",
    }
    assert native_runtime.available_backends("darwin-arm64", catalog=catalog) == ("metal",)
    assert native_runtime.available_backends("darwin-x64", catalog=catalog) == ("cpu",)

    cuda = catalog.binaries_for_backend("linux-x64", "cuda")[0]
    assert cuda.cuda_version == "12.8"
    assert cuda.variant == "cuda12.8-colab"
    assert cuda.sha256 and len(cuda.sha256) == 64
    assert cuda.release_tag == "v0.9.9"
    assert catalog.cudart_for("linux-x64", "12.8") is not None
    assert catalog.cudart_for("linux-x64", "13.3") is not None
    assert catalog.cudart_for("windows-x64", "12.4") is not None
    assert catalog.cudart_for("windows-x64", "13.3") is not None

    vulkan_assets = catalog.binaries_for_backend("linux-x64", "vulkan")
    assert {asset.portable for asset in vulkan_assets} == {True, False}
    rocm_assets = catalog.binaries_for_backend("linux-x64", "rocm")
    assert rocm_assets and all(asset.is_test for asset in rocm_assets)
    assert catalog.binaries_for_backend("linux-x64", "cuda")[0].portable is False
    assert all(asset.kind != "examples" for asset in catalog.binaries())

    # Cached payloads re-classify identically and preserve size/digest/url.
    roundtrip = native_runtime.parse_release_payload(
        catalog.to_payload(), source="cache"
    )
    by_name = {asset.filename: asset for asset in roundtrip.assets}
    original = {asset.filename: asset for asset in catalog.assets}
    assert set(by_name) == set(original)
    for name, asset in by_name.items():
        assert asset.kind == original[name].kind
        assert asset.size == original[name].size
        assert asset.sha256 == original[name].sha256
        assert asset.url == original[name].url
        assert asset.platform_slug == original[name].platform_slug
        assert asset.backend == original[name].backend
        assert asset.cuda_version == original[name].cuda_version
        assert asset.portable == original[name].portable

    bundled = native_runtime.bundled_release_catalog()
    assert bundled.source == "bootstrap"
    asset = native_runtime.choose_asset_for_backend(
        "vulkan", platform_slug="linux-x64", catalog=bundled, avx512_supported=False
    )
    assert asset is not None and asset.portable is True
    assert asset.filename.endswith("bin-ubuntu-x64-vulkan-portable.tar.gz")
    standard = native_runtime.choose_asset_for_backend(
        "vulkan", platform_slug="linux-x64", catalog=bundled, avx512_supported=True
    )
    assert standard is not None and standard.portable is False
    assert "https://github.com/0xShug0/audio.cpp/releases/download/" in (
        native_runtime.audiocpp_asset_url("linux-x64", backend="cpu", catalog=bundled)
    )


def test_fetch_release_catalog_uses_cache_and_refreshes(tmp_path: Path) -> None:
    cache = tmp_path / "release-catalog.json"
    calls: list[str] = []

    def ok_fetcher(url: str, timeout: float) -> dict:
        calls.append(url)
        return _release_payload()

    fresh = native_runtime.fetch_release_catalog(
        refresh=True, fetcher=ok_fetcher, cache_path=cache
    )
    assert fresh.source == "api"
    assert cache.is_file()
    assert calls
    loaded = json.loads(cache.read_text(encoding="utf-8"))
    assert loaded["tag_name"] == "v0.9.9"

    native_runtime.reset_release_cache()

    def failing_fetcher(url: str, timeout: float) -> dict:
        raise OSError("offline")

    cached = native_runtime.fetch_release_catalog(
        refresh=True, fetcher=failing_fetcher, cache_path=cache
    )
    assert cached.source == "cache"
    assert cached.tag == "v0.9.9"
    assert any(asset.kind == "cudart" for asset in cached.assets)

    # A fresh unrefreshed call uses the disk cache without hitting the network.
    native_runtime.reset_release_cache()

    def unexpected_fetcher(url: str, timeout: float) -> dict:
        raise AssertionError("network should not be used when cache exists")

    warm = native_runtime.fetch_release_catalog(
        refresh=False, fetcher=unexpected_fetcher, cache_path=cache
    )
    assert warm.source == "cache"
    native_runtime.reset_release_cache()


def test_rank_build_candidates_linux_and_windows_matrix() -> None:
    catalog = native_runtime.bundled_release_catalog()
    linux = native_runtime.rank_build_candidates(
        system="linux",
        machine="x86_64",
        catalog=catalog,
        requested_backend="auto",
        cuda_available=True,
        cuda_driver_version="620.85.02",
        cuda_compute_capability="7.5",
        vulkan_available=True,
        avx512_supported=False,
    )
    assert [candidate.backend for candidate in linux[:5]] == [
        "cuda",
        "vulkan",
        "vulkan",
        "cpu",
        "cpu",
    ]
    assert linux[0].cuda_version == "12.8"
    assert linux[0].cudart_filename.endswith("cudart-ubuntu-x64-cuda12.8.tar.gz")
    assert linux[1].portable is True and linux[2].portable is False
    assert linux[3].portable is True and linux[4].portable is False
    assert all(candidate.backend != "rocm" for candidate in linux)

    avx512 = native_runtime.rank_build_candidates(
        system="linux",
        machine="x86_64",
        catalog=catalog,
        requested_backend="cpu",
        avx512_supported=True,
    )
    assert [candidate.portable for candidate in avx512] == [False, True]

    old_gpu = native_runtime.rank_build_candidates(
        system="linux",
        machine="x86_64",
        catalog=catalog,
        requested_backend="auto",
        cuda_available=True,
        cuda_driver_version="620.85.02",
        cuda_compute_capability="6.1",
        vulkan_available=True,
    )
    assert old_gpu[0].backend == "cuda"
    assert old_gpu[0].cuda_version == "12.8"

    old_driver = native_runtime.rank_build_candidates(
        system="linux",
        machine="x86_64",
        catalog=catalog,
        requested_backend="cuda",
        cuda_available=True,
        cuda_driver_version="545.29",
        cuda_compute_capability="8.9",
        vulkan_available=True,
    )
    assert old_driver[0].backend == "vulkan"
    assert old_driver[0].fallback is True
    assert "driver" in old_driver[0].reason.lower() or "capability" in old_driver[0].reason.lower()

    windows_new = native_runtime.rank_build_candidates(
        system="windows",
        machine="AMD64",
        catalog=catalog,
        requested_backend="auto",
        cuda_available=True,
        cuda_driver_version="620.00",
        cuda_compute_capability="8.9",
        vulkan_available=True,
    )
    assert windows_new[0].backend == "cuda"
    assert windows_new[0].cuda_version == "13.3"
    assert windows_new[0].cudart_filename.endswith("cudart-windows-x64-cuda13.3.zip")
    assert windows_new[1].backend == "cuda"
    assert windows_new[1].cuda_version == "12.4"
    assert windows_new[2].backend == "vulkan"

    windows_turing_old_driver = native_runtime.rank_build_candidates(
        system="windows",
        machine="AMD64",
        catalog=catalog,
        requested_backend="auto",
        cuda_available=True,
        cuda_driver_version="570.00",
        cuda_compute_capability="7.5",
        vulkan_available=True,
    )
    assert windows_turing_old_driver[0].backend == "cuda"
    assert windows_turing_old_driver[0].cuda_version == "12.4"
    assert windows_turing_old_driver[0].cudart_filename.endswith(
        "cudart-windows-x64-cuda12.4.zip"
    )

    windows_pascal = native_runtime.rank_build_candidates(
        system="windows",
        machine="AMD64",
        catalog=catalog,
        requested_backend="auto",
        cuda_available=True,
        cuda_driver_version="551.86",
        cuda_compute_capability="6.1",
        vulkan_available=True,
    )
    assert windows_pascal[0].backend == "cuda"
    assert windows_pascal[0].cuda_version == "12.4"
    assert all(
        candidate.cuda_version != "13.3"
        for candidate in windows_pascal
        if candidate.backend == "cuda"
    )

    windows_too_old = native_runtime.rank_build_candidates(
        system="windows",
        machine="AMD64",
        catalog=catalog,
        requested_backend="auto",
        cuda_available=True,
        cuda_driver_version="546.00",
        cuda_compute_capability="6.1",
        vulkan_available=True,
    )
    assert windows_too_old[0].backend == "vulkan"

    darwin_arm = native_runtime.rank_build_candidates(
        system="darwin",
        machine="arm64",
        catalog=catalog,
        requested_backend="auto",
    )
    assert darwin_arm[0].backend == "metal"
    darwin_arm_cpu = native_runtime.rank_build_candidates(
        system="darwin",
        machine="arm64",
        catalog=catalog,
        requested_backend="cpu",
    )
    assert darwin_arm_cpu[0].backend == "metal"
    assert darwin_arm_cpu[0].fallback is True
    darwin_x64 = native_runtime.rank_build_candidates(
        system="darwin",
        machine="x86_64",
        catalog=catalog,
        requested_backend="auto",
    )
    assert darwin_x64[0].backend == "cpu"

    explicit_vulkan = native_runtime.rank_build_candidates(
        system="linux",
        machine="x86_64",
        catalog=catalog,
        requested_backend="vulkan",
        vulkan_available=False,
        cuda_available=False,
    )
    assert explicit_vulkan[0].backend == "cpu"
    assert explicit_vulkan[0].fallback is True


@pytest.mark.parametrize(
    ("system", "machine", "expected"),
    [
        ("linux", "x86_64", "linux-x64"),
        ("linux", "aarch64", None),
        ("win32", "AMD64", "windows-x64"),
        ("darwin", "arm64", "darwin-arm64"),
        ("darwin", "x86_64", "darwin-x64"),
        ("freebsd", "x86_64", None),
    ],
)
def test_current_platform_slug(monkeypatch, system, machine, expected) -> None:
    monkeypatch.setattr(native_runtime.sys, "platform", system)
    monkeypatch.setattr(native_runtime.platform, "machine", lambda: machine)
    assert native_runtime.current_platform_slug() == expected


def test_binary_names_follow_the_host_platform(monkeypatch) -> None:
    monkeypatch.setattr(native_runtime.os, "name", "nt")
    assert native_runtime.audiocpp_server_binary_name() == "audiocpp_server.exe"
    assert native_runtime.audiocpp_cli_binary_name() == "audiocpp_cli.exe"
    monkeypatch.setattr(native_runtime.os, "name", "posix")
    assert native_runtime.audiocpp_server_binary_name() == "audiocpp_server"
    assert native_runtime.audiocpp_cli_binary_name() == "audiocpp_cli"


def test_sha256_mismatch_is_rejected(tmp_path: Path) -> None:
    payload = b"verified native runtime"
    archive = tmp_path / "asset.bin"
    archive.write_bytes(payload)
    native_runtime._verify_asset(
        archive,
        expected_size=len(payload),
        expected_sha256=hashlib.sha256(payload).hexdigest(),
        log_handle=None,
    )
    assert archive.is_file()

    mismatch = tmp_path / "mismatch.bin"
    mismatch.write_bytes(payload)
    with pytest.raises(RuntimeError, match="SHA-256"):
        native_runtime._verify_asset(
            mismatch,
            expected_size=len(payload),
            expected_sha256="0" * 64,
            log_handle=None,
        )
    assert not mismatch.exists(), "a mismatched archive must be deleted"

    wrong_size = tmp_path / "short.bin"
    wrong_size.write_bytes(payload)
    with pytest.raises(RuntimeError, match="wrong size"):
        native_runtime._verify_asset(
            wrong_size,
            expected_size=len(payload) + 1,
            expected_sha256=hashlib.sha256(payload).hexdigest(),
            log_handle=None,
        )
    assert not wrong_size.exists()


def _tar_with(entries: list[tuple[tarfile.TarInfo, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
        for info, payload in entries:
            if payload and info.size == 0:
                info.size = len(payload)
            bundle.addfile(info, io.BytesIO(payload) if payload else None)
    return buffer.getvalue()


def test_tarball_extraction_skips_links_and_rejects_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "native.tar.gz"
    file_info = tarfile.TarInfo("release/audiocpp_server")
    file_info.size = 4
    link_info = tarfile.TarInfo("release/libggml.so")
    link_info.type = tarfile.SYMTYPE
    link_info.linkname = "/etc/passwd"
    hard_info = tarfile.TarInfo("release/hard")
    hard_info.type = tarfile.LNKTYPE
    hard_info.linkname = "release/audiocpp_server"
    archive.write_bytes(
        _tar_with(
            [
                (file_info, b"bin!"),
                (link_info, b""),
                (hard_info, b""),
            ]
        )
    )
    destination = tmp_path / "out"
    native_runtime._extract_archive(archive, destination, log_handle=None)
    assert (destination / "release" / "audiocpp_server").read_bytes() == b"bin!"
    assert not (destination / "release" / "libggml.so").exists()
    assert not (destination / "release" / "hard").exists()

    traversal = tmp_path / "traversal.tar.gz"
    escape = tarfile.TarInfo("../escape.txt")
    escape.size = 1
    traversal.write_bytes(_tar_with([(escape, b"x")]))
    with pytest.raises(RuntimeError, match="traversal"):
        native_runtime._extract_archive(traversal, tmp_path / "bad", log_handle=None)
    assert not (tmp_path / "escape.txt").exists()


def test_tarball_extraction_preserves_relative_soname_symlinks(tmp_path: Path) -> None:
    library = tarfile.TarInfo("lib/libcublas.so.12.8.0")
    library.size = 3
    soname = tarfile.TarInfo("lib/libcublas.so.12")
    soname.type = tarfile.SYMTYPE
    soname.linkname = "libcublas.so.12.8.0"
    archive = tmp_path / "cudart.tar.gz"
    archive.write_bytes(_tar_with([(library, b"so!"), (soname, b"")]))
    destination = tmp_path / "cudart"
    native_runtime._extract_archive(archive, destination, log_handle=None)
    assert (destination / "lib" / "libcublas.so.12.8.0").read_bytes() == b"so!"
    link = destination / "lib" / "libcublas.so.12"
    assert link.is_symlink()
    assert link.readlink() == Path("libcublas.so.12.8.0")


def test_zip_extraction_skips_links_and_rejects_absolute_paths(tmp_path: Path) -> None:
    archive = tmp_path / "native.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        regular = zipfile.ZipInfo("release/audiocpp_server")
        regular.external_attr = (stat.S_IFREG | 0o700) << 16
        bundle.writestr(regular, b"bin!")
        link = zipfile.ZipInfo("release/libggml.so")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        bundle.writestr(link, "/etc/passwd")
    destination = tmp_path / "zip-out"
    native_runtime._extract_archive(archive, destination, log_handle=None)
    assert (destination / "release" / "audiocpp_server").read_bytes() == b"bin!"
    assert not (destination / "release" / "libggml.so").exists()

    absolute = tmp_path / "absolute.zip"
    with zipfile.ZipFile(absolute, "w") as bundle:
        bundle.writestr("C:/Windows/system32/evil.txt", b"x")
    with pytest.raises(RuntimeError, match="absolute"):
        native_runtime._extract_archive(absolute, tmp_path / "abs", log_handle=None)


def test_find_installed_binary_uses_canonical_then_fallback(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(native_runtime, "current_platform_slug", lambda: "linux-x64")
    server_name = native_runtime.audiocpp_server_binary_name()
    canonical = tmp_path / "audio-cpp" / "0.9.9" / "linux-x64" / server_name
    canonical.parent.mkdir(parents=True)
    canonical.write_bytes(b"bin")
    assert native_runtime.find_installed_audiocpp_binary(tmp_path) == canonical

    other_root = tmp_path / "other"
    nested = other_root / "audio-cpp" / "custom" / server_name
    nested.parent.mkdir(parents=True)
    nested.write_bytes(b"bin")
    assert native_runtime.find_installed_audiocpp_binary(other_root) == nested
    assert native_runtime.find_installed_audiocpp_binary(tmp_path / "missing") is None


def test_probe_parses_device_lines(monkeypatch) -> None:
    stdout = (
        'Vulkan: 0 "NVIDIA GeForce RTX 2060" [GPU]\n'
        'Metal: 0 "Apple M2" [GPU]\n'
        'CPU: 0 "CPU" [CPU]\n'
        'HIP: 1 "AMD Radeon" [GPU]\n'
    )

    def fake_run(args, **kwargs):
        assert args[-1] == "--list-devices"
        return SimpleNamespace(stdout=stdout, stderr="", returncode=0)

    monkeypatch.setattr(native_runtime.subprocess, "run", fake_run)
    devices = native_runtime.probe_audiocpp_devices(Path("audiocpp_server"))
    assert [(item["backend"], item["device"], item["name"], item["kind"]) for item in devices] == [
        ("vulkan", 0, "NVIDIA GeForce RTX 2060", "GPU"),
        ("metal", 0, "Apple M2", "GPU"),
        ("cpu", 0, "CPU", "CPU"),
        ("hip", 1, "AMD Radeon", "GPU"),
    ]


def test_rocm_lines_are_reported_as_hip(monkeypatch) -> None:
    def fake_run(args, **kwargs):
        return SimpleNamespace(
            stdout='ROCm: 0 "AMD Instinct" [GPU]\n',
            stderr="",
            returncode=0,
        )

    monkeypatch.setattr(native_runtime.subprocess, "run", fake_run)
    devices = native_runtime.probe_audiocpp_devices(Path("audiocpp_server"))
    assert devices[0]["backend"] == "hip"


def test_select_audiocpp_device_prefers_metal_then_cuda_then_vulkan_then_hip() -> None:
    devices = [
        {"backend": "hip", "device": 0, "name": "AMD", "kind": "GPU"},
        {"backend": "vulkan", "device": 0, "name": "Vulkan GPU", "kind": "GPU"},
        {"backend": "cuda", "device": 1, "name": "CUDA GPU", "kind": "GPU"},
        {"backend": "metal", "device": 0, "name": "Apple M2", "kind": "GPU"},
        {"backend": "cpu", "device": 0, "name": "CPU", "kind": "CPU"},
    ]
    assert native_runtime.select_audiocpp_device(devices) == ("metal", 0, "Apple M2")
    assert native_runtime.select_audiocpp_device(
        [item for item in devices if item["backend"] != "metal"]
    ) == ("cuda", 1, "CUDA GPU")
    assert native_runtime.select_audiocpp_device(
        [item for item in devices if item["backend"] in {"hip", "vulkan", "cpu"}]
    ) == ("vulkan", 0, "Vulkan GPU")
    assert native_runtime.select_audiocpp_device(
        [item for item in devices if item["backend"] in {"hip", "cpu"}]
    ) == ("hip", 0, "AMD")
    assert native_runtime.select_audiocpp_device(devices, prefer_gpu=False) == (
        "cpu",
        0,
        "CPU",
    )
    assert native_runtime.select_audiocpp_device([]) == ("cpu", 0, "CPU")


def test_runtime_install_propagates_version_error_without_name_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines.audiocpp_manager import (
        AudioCppEngineManager,
        HardwareReport,
    )

    manager = AudioCppEngineManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=HardwareReport(
            system="linux",
            machine="x86_64",
            cpu_count=8,
            ram_gb=32.0,
            disk_free_bytes=10**12,
            vulkan_available=True,
        ),
    )
    monkeypatch.setattr(
        native_runtime,
        "fetch_release_catalog",
        lambda **kwargs: native_runtime.bundled_release_catalog(),
    )

    def fail_install(*args, **kwargs):
        raise native_runtime.AudioCppVersionError(
            "audio.cpp reports version 0.9.8, but Abogen requires 0.9.9 or newer."
        )

    monkeypatch.setattr(
        native_runtime, "install_audiocpp_runtime", fail_install
    )
    with pytest.raises(native_runtime.AudioCppVersionError, match="0.9.8"):
        manager.install("kokoro")
    assert manager.is_installing("kokoro") is False


def test_manager_install_falls_back_to_next_ranked_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines.audiocpp_manager import (
        AudioCppEngineManager,
        HardwareReport,
    )

    manager = AudioCppEngineManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=HardwareReport(
            system="linux",
            machine="x86_64",
            cpu_count=8,
            ram_gb=32.0,
            disk_free_bytes=10**12,
            cuda_available=True,
            cuda_device_name="RTX 2060",
            cuda_driver_version="620.85.02",
            cuda_compute_capability="7.5",
            vulkan_available=True,
        ),
        version_probe=lambda _path: "0.9.9",
    )
    monkeypatch.setattr(
        native_runtime,
        "fetch_release_catalog",
        lambda **kwargs: native_runtime.bundled_release_catalog(),
    )
    monkeypatch.setattr(
        native_runtime,
        "missing_cuda_runtime_libraries",
        lambda *args, **kwargs: ("libcublas.so.12",),
    )
    attempted: list[tuple[str, bool]] = []

    def fake_install(target_root, *, candidate=None, needs_cudart=False, **kwargs):
        attempted.append((candidate.backend, bool(needs_cudart)))
        if candidate.backend == "cuda":
            raise RuntimeError("CUDA smoke test failed")
        published_dir = (
            Path(target_root) / "audio-cpp" / "0.9.9" / "linux-x64" / candidate.backend
        )
        published_dir.mkdir(parents=True, exist_ok=True)
        server = published_dir / native_runtime.audiocpp_server_binary_name()
        server.write_bytes(b"vulkan")
        return server

    monkeypatch.setattr(native_runtime, "install_audiocpp_runtime", fake_install)
    log = io.StringIO()
    published = manager.install("kokoro", log_handle=log)
    assert [backend for backend, _needs in attempted] == ["cuda", "vulkan"]
    assert attempted[0][1] is True
    assert attempted[1][1] is False
    assert published.parent.name == "vulkan"
    assert "CUDA smoke test failed" in log.getvalue()
    assert manager.is_installing("kokoro") is False


def test_locate_server_accepts_archive_without_optional_cli(tmp_path: Path) -> None:
    server_name = native_runtime.audiocpp_server_binary_name()
    server = tmp_path / server_name
    server.write_bytes(b"server")
    located_server, located_cli = native_runtime._locate_server(tmp_path)
    assert located_server == server
    assert located_cli is None


def _catalog_for_assets(
    *entries: tuple[str, bytes],
) -> native_runtime.ReleaseCatalog:
    tag = native_runtime.AUDIOCPP_RELEASE_TAG
    assets = []
    for name, payload in entries:
        assets.append(
            {
                "name": name,
                "size": len(payload),
                "digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
                "browser_download_url": (
                    f"https://github.com/0xShug0/audio.cpp/releases/download/{tag}/{name}"
                ),
            }
        )
    return native_runtime.parse_release_payload({"tag_name": tag, "assets": assets})


def test_install_runtime_publishes_server_only_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive_bytes = _tar_with(
        [
            (
                tarfile.TarInfo(native_runtime.audiocpp_server_binary_name()),
                b"server!",
            )
        ]
    )
    tag = native_runtime.AUDIOCPP_RELEASE_TAG
    archive_name = f"audio-{tag}-bin-ubuntu-x64-cpu.tar.gz"
    catalog = _catalog_for_assets((archive_name, archive_bytes))
    downloaded_urls: list[str] = []

    def fake_download(url, destination, **kwargs):
        downloaded_urls.append(url)
        destination.write_bytes(archive_bytes)

    monkeypatch.setattr(native_runtime, "_download_asset", fake_download)
    checked = []
    monkeypatch.setattr(
        native_runtime,
        "_run_self_check",
        lambda server, cli, log, **kwargs: checked.append((server, cli, kwargs)),
    )
    published = native_runtime.install_audiocpp_runtime(
        tmp_path / "runtimes",
        temp_root=tmp_path / "tmp",
        platform_slug="linux-x64",
        catalog=catalog,
        backend="cpu",
    )
    assert published.name == native_runtime.audiocpp_server_binary_name()
    assert published.is_file()
    assert not (published.parent / native_runtime.audiocpp_cli_binary_name()).exists()
    assert checked and checked[0][1] is None
    assert checked[0][2]["expected_backend"] == "cpu"
    assert checked[0][2]["env"]
    assert downloaded_urls and downloaded_urls[0].endswith(archive_name)
    metadata = native_runtime.load_install_metadata(published.parent)
    assert metadata is not None
    assert metadata["backend"] == "cpu"
    assert metadata["binary_asset"]["filename"] == archive_name
    assert metadata["cudart_asset"] is None


def test_install_runtime_pairs_matching_cudart_archive_and_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tag = native_runtime.AUDIOCPP_RELEASE_TAG
    binary_name = f"audio-{tag}-bin-ubuntu-x64-cuda12.8-colab.tar.gz"
    cudart_name = f"audio-{tag}-cudart-ubuntu-x64-cuda12.8.tar.gz"
    binary_archive = _tar_with(
        [
            (
                tarfile.TarInfo(native_runtime.audiocpp_server_binary_name()),
                b"server!",
            )
        ]
    )
    cudart_archive = _tar_with(
        [
            (tarfile.TarInfo("libcublas.so.12"), b"cublas"),
            (tarfile.TarInfo("libcublasLt.so.12"), b"lt"),
            (tarfile.TarInfo("libcudart.so.12"), b"rt"),
            (tarfile.TarInfo("libcufft.so.11"), b"fft"),
        ]
    )
    catalog = _catalog_for_assets(
        (binary_name, binary_archive), (cudart_name, cudart_archive)
    )
    downloaded_urls: list[str] = []

    def fake_download(url, destination, **kwargs):
        downloaded_urls.append(url)
        destination.write_bytes(
            binary_archive if url.endswith(binary_name) else cudart_archive
        )

    monkeypatch.setattr(native_runtime, "_download_asset", fake_download)
    checked = []
    monkeypatch.setattr(
        native_runtime,
        "_run_self_check",
        lambda server, cli, log, **kwargs: checked.append(kwargs),
    )
    candidate = native_runtime.rank_build_candidates(
        system="linux",
        machine="x86_64",
        catalog=catalog,
        requested_backend="cuda",
        cuda_available=True,
        cuda_driver_version="620.85.02",
        cuda_compute_capability="7.5",
    )[0]
    assert candidate.backend == "cuda"
    assert candidate.cudart_asset is not None
    published = native_runtime.install_build_candidate(
        tmp_path / "runtimes",
        temp_root=tmp_path / "tmp",
        candidate=candidate,
        catalog_tag=tag,
        needs_cudart=True,
    )
    assert published.is_file()
    assert len(downloaded_urls) == 2
    assert downloaded_urls[0].endswith(binary_name)
    assert downloaded_urls[1].endswith(cudart_name)
    assert (published.parent / "cudart" / "libcublas.so.12").read_bytes() == b"cublas"
    metadata = native_runtime.load_install_metadata(published.parent)
    assert metadata is not None
    assert metadata["cudart_source"] == "paired"
    assert metadata["cudart_asset"]["filename"] == cudart_name
    assert metadata["runtime_library_dirs"] == [".", "cudart"]
    assert checked and checked[0]["expected_backend"] == "cuda"


def test_server_only_runtime_treats_family_probe_as_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines.audiocpp_manager import AudioCppEngineManager

    manager = AudioCppEngineManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
    )
    server = tmp_path / "audiocpp_server"
    server.write_bytes(b"server")
    monkeypatch.setattr(manager, "binary_path", lambda refresh=False: server)
    assert manager.cli_binary_path() is None
    called = []
    manager._family_probe = lambda path: called.append(path) or {"bogus"}
    assert manager.supported_families(refresh=True) is None
    assert called == []


def test_server_only_runtime_reads_families_from_shipped_model_specs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines.audiocpp_manager import AudioCppEngineManager

    manager = AudioCppEngineManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
    )
    runtime_dir = tmp_path / "runtime"
    specs_dir = runtime_dir / "model_specs"
    specs_dir.mkdir(parents=True)
    (specs_dir / "kokoro_tts.json").write_text(
        json.dumps({"family": "kokoro_tts", "tasks": ["tts"]}),
        encoding="utf-8",
    )
    (specs_dir / "qwen3_forced_aligner.json").write_text(
        json.dumps({"family": "qwen3_forced_aligner", "tasks": ["align"]}),
        encoding="utf-8",
    )
    server = runtime_dir / "audiocpp_server"
    server.write_bytes(b"server")
    monkeypatch.setattr(manager, "binary_path", lambda refresh=False: server)
    monkeypatch.setattr(manager, "cli_binary_path", lambda: None)

    assert manager.supported_families(refresh=True) == {
        "kokoro_tts",
        "qwen3_forced_aligner",
    }
    assert manager.family_supported("kokoro_tts") is True
    assert manager.family_supported("chotu_tts") is False
    assert manager.family_supported("not_a_family") is False


def test_compatibility_reports_family_missing_from_installed_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines.audiocpp_manager import AudioCppEngineManager

    manager = AudioCppEngineManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
    )
    server = tmp_path / "audiocpp_server"
    server.write_bytes(b"server")
    monkeypatch.setattr(manager, "binary_path", lambda refresh=False: server)
    monkeypatch.setattr(manager, "custom_binary_path", lambda: None)
    monkeypatch.setattr(manager, "binary_version", lambda binary=None: "v0.9.9")
    monkeypatch.setattr(
        manager,
        "hardware",
        lambda refresh=False: SimpleNamespace(
            system="linux",
            machine="x86_64",
            cpu_count=8,
            ram_gb=16.0,
            disk_free_bytes=10**12,
            cuda_available=False,
            to_dict=lambda: {},
        ),
    )
    monkeypatch.setattr(
        manager,
        "select_backend",
        lambda hardware=None: SimpleNamespace(
            backend="cpu", requested="cpu", reason=""
        ),
    )
    monkeypatch.setattr(
        manager, "supported_families", lambda refresh=False: {"kokoro_tts"}
    )

    report = manager.compatibility("supertonic")
    assert report.compatible is False
    joined = " ".join(report.reasons)
    assert "supertonic" in joined
    assert "model family" in joined
    assert "Update or repair" in joined

    monkeypatch.setattr(
        manager,
        "supported_families",
        lambda refresh=False: {"supertonic"},
    )
    assert manager.compatibility("supertonic").compatible is True


def test_missing_linux_cuda_runtime_libraries_checks_loader_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(native_runtime.sys, "platform", "win32")
    assert native_runtime.missing_linux_cuda_runtime_libraries() == ()

    monkeypatch.setattr(native_runtime.sys, "platform", "linux")
    lines = "\n".join(
        f"{name} (libc6,x86-64) => /usr/local/cuda/lib64/{name}"
        for name in native_runtime.LINUX_CUDA12_RUNTIME_LIBRARIES
    )
    monkeypatch.setattr(
        native_runtime.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=lines, stderr="", returncode=0),
    )
    monkeypatch.setattr(native_runtime.os, "environ", {})
    assert native_runtime.missing_linux_cuda_runtime_libraries() == ()

    partial = lines.replace("libcublas.so.12 (libc6,x86-64) => /usr/local/cuda/lib64/libcublas.so.12", "")
    monkeypatch.setattr(
        native_runtime.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=partial, stderr="", returncode=0),
    )
    assert native_runtime.missing_linux_cuda_runtime_libraries() == (
        "libcublas.so.12",
    )


def test_run_self_check_explains_missing_shared_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = tmp_path / "audiocpp_server"
    server.write_bytes(b"server")
    message = (
        f"{server}: error while loading shared libraries: libcublas.so.12: "
        "cannot open shared object file: No such file or directory"
    )
    monkeypatch.setattr(
        native_runtime.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            stdout="", stderr=message, returncode=127
        ),
    )
    with pytest.raises(RuntimeError, match=r"libcublas\.so\.12"):
        native_runtime._run_self_check(server, None, None)


def test_release_catalog_pins_tag_and_ignores_stale_cache(tmp_path: Path) -> None:
    assert (
        native_runtime.AUDIOCPP_RELEASES_API_URL
        == f"https://api.github.com/repos/{native_runtime.AUDIOCPP_GH_REPO}/releases/tags/{native_runtime.AUDIOCPP_RELEASE_TAG}"
    )
    assert "/releases/latest" not in native_runtime.AUDIOCPP_RELEASES_API_URL
    cache = tmp_path / "release-catalog.json"
    cache.write_text(
        json.dumps({"tag_name": "v0.9.8", "assets": []}),
        encoding="utf-8",
    )
    native_runtime.reset_release_cache()
    calls: list[str] = []

    def fetcher(url: str, timeout: float) -> dict:
        calls.append(url)
        return _release_payload()

    catalog = native_runtime.fetch_release_catalog(
        refresh=False, fetcher=fetcher, cache_path=cache
    )
    assert calls == [native_runtime.AUDIOCPP_RELEASES_API_URL]
    assert catalog.tag == native_runtime.AUDIOCPP_RELEASE_TAG
    assert catalog.source == "api"

    # A stale cached tag must not be returned when the API is unreachable.
    cache.write_text(
        json.dumps({"tag_name": "v0.9.8", "assets": []}),
        encoding="utf-8",
    )
    native_runtime.reset_release_cache()

    def offline(url: str, timeout: float) -> dict:
        raise OSError("offline")

    with pytest.raises(native_runtime.ReleaseCatalogError):
        native_runtime.fetch_release_catalog(
            refresh=True, fetcher=offline, cache_path=cache
        )


def test_require_pinned_version_messages_distinguish_managed_and_custom() -> None:
    tag = native_runtime.AUDIOCPP_RELEASE_TAG
    assert native_runtime.require_pinned_version(native_runtime.AUDIOCPP_PINNED_VERSION) == native_runtime.AUDIOCPP_PINNED_VERSION
    assert native_runtime.require_pinned_version(tag) == tag
    assert native_runtime.version_matches_pinned("0.9.9") is True
    assert native_runtime.version_matches_pinned("0.9.8-mr3-acemusic") is False
    assert native_runtime.version_matches_pinned("0.9.10") is False

    with pytest.raises(native_runtime.AudioCppVersionError) as managed_old:
        native_runtime.require_pinned_version("0.9.8-mr3-acemusic", custom_path=False)
    assert tag in str(managed_old.value)
    assert "custom" not in str(managed_old.value).lower()

    with pytest.raises(native_runtime.AudioCppVersionError) as managed_new:
        native_runtime.require_pinned_version("0.9.10", custom_path=False)
    assert tag in str(managed_new.value)
    assert "pinned" in str(managed_new.value).lower()

    with pytest.raises(native_runtime.AudioCppVersionError) as custom_err:
        native_runtime.require_pinned_version("0.9.8-mr3-acemusic", custom_path=True)
    assert "custom" in str(custom_err.value).lower()
    assert "managed" in str(custom_err.value).lower()


def test_find_reusable_cudart_dir_across_versions(tmp_path: Path) -> None:
    old_cuda = tmp_path / "audio-cpp" / "0.9.8" / "linux-x64" / "cuda"
    cudart = old_cuda / "cudart"
    cudart.mkdir(parents=True)
    for name in native_runtime.cuda_runtime_library_names("12.8", platform_slug="linux-x64"):
        (cudart / name).write_bytes(b"lib")
    (old_cuda / native_runtime.INSTALL_METADATA_FILENAME).write_text(
        json.dumps({"cuda_version": "12.8", "release_tag": "v0.9.8"}),
        encoding="utf-8",
    )

    assert (
        native_runtime.find_reusable_cudart_dir(
            tmp_path, platform_slug="linux-x64", cuda_version="12.8"
        )
        == old_cuda
    )
    assert (
        native_runtime.find_reusable_cudart_dir(
            tmp_path, platform_slug="linux-x64", cuda_version="13.3"
        )
        is None
    )


def test_prune_superseded_runtime_versions_preserves_current_and_cache(tmp_path: Path) -> None:
    base = tmp_path / "audio-cpp"
    old_dir = base / "0.9.8" / "linux-x64" / "vulkan"
    old_dir.mkdir(parents=True)
    (old_dir / "audiocpp_server").write_bytes(b"old")
    current_dir = base / native_runtime.AUDIOCPP_VERSION_DIR / "linux-x64" / "vulkan"
    current_dir.mkdir(parents=True)
    (current_dir / "audiocpp_server").write_bytes(b"new")
    catalog_cache = base / native_runtime.RUNTIME_CACHE_FILENAME
    catalog_cache.write_text("{}", encoding="utf-8")

    removed = native_runtime.prune_superseded_runtime_versions([tmp_path])
    assert base / "0.9.8" in removed
    assert not (base / "0.9.8").exists()
    assert current_dir.is_dir()
    assert catalog_cache.is_file()


def test_manager_repair_is_atomic_and_keeps_live_runtime_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines.audiocpp_manager import (
        AudioCppEngineManager,
        HardwareReport,
    )

    runtimes_dir = tmp_path / "runtimes"
    live_dir = (
        runtimes_dir / "audio-cpp" / "0.9.8" / "linux-x64" / "vulkan"
    )
    live_dir.mkdir(parents=True)
    live_bin = live_dir / native_runtime.audiocpp_server_binary_name()
    live_bin.write_bytes(b"old-working")
    manager = AudioCppEngineManager(
        runtimes_dir=runtimes_dir,
        models_dir=tmp_path / "models",
        hardware=HardwareReport(
            system="linux",
            machine="x86_64",
            cpu_count=8,
            ram_gb=32.0,
            disk_free_bytes=10**12,
            vulkan_available=True,
        ),
        version_probe=lambda _p: "0.9.8",
    )
    monkeypatch.setattr(
        native_runtime,
        "fetch_release_catalog",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("network down")),
    )
    with pytest.raises(RuntimeError, match="network down"):
        manager.repair("kokoro")
    assert live_bin.is_file()
    assert live_bin.read_bytes() == b"old-working"


def test_status_and_compatibility_for_outdated_managed_vs_custom(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from abogen.application.engines.audiocpp_manager import (
        AudioCppEngineManager,
        HardwareReport,
        RUNTIME_STATE_UPDATE_REQUIRED,
    )

    runtimes_dir = tmp_path / "runtimes"
    old_dir = runtimes_dir / "audio-cpp" / "0.9.8" / "linux-x64" / "cpu"
    old_dir.mkdir(parents=True)
    old_bin = old_dir / native_runtime.audiocpp_server_binary_name()
    old_bin.write_bytes(b"old")
    (old_dir / native_runtime.INSTALL_METADATA_FILENAME).write_text(
        json.dumps({"release_tag": "v0.9.8", "backend": "cpu"}),
        encoding="utf-8",
    )

    hw = HardwareReport(
        system="linux",
        machine="x86_64",
        cpu_count=8,
        ram_gb=32.0,
        disk_free_bytes=10**12,
    )
    managed_mgr = AudioCppEngineManager(
        runtimes_dir=runtimes_dir,
        models_dir=tmp_path / "models",
        hardware=hw,
        version_probe=lambda _p: "0.9.8-mr3-acemusic",
        settings_provider=lambda: {},
    )
    monkeypatch.setattr(managed_mgr, "supported_families", lambda refresh=False: {"kokoro_tts"})
    st = managed_mgr.status("supertonic")
    assert st.state == RUNTIME_STATE_UPDATE_REQUIRED
    assert st.installed is False
    assert st.managed is True
    assert st.update_required is True
    assert "custom" not in st.reason.lower()
    assert managed_mgr.needs_managed_update() is True

    # Managed outdated runtime stays installable (compatibility is non-blocking).
    compat = managed_mgr.compatibility("supertonic")
    assert compat.compatible is True
    assert any("update to v0.9.9" in w for w in compat.warnings)

    # Custom outdated binary is blocked with a custom-binary message.
    custom_bin = tmp_path / native_runtime.audiocpp_server_binary_name()
    custom_bin.write_bytes(b"custom-old")
    custom_mgr = AudioCppEngineManager(
        runtimes_dir=runtimes_dir,
        models_dir=tmp_path / "models",
        hardware=hw,
        version_probe=lambda _p: "0.9.8-mr3-acemusic",
        settings_provider=lambda: {"audiocpp_binary_path": str(custom_bin)},
    )
    custom_st = custom_mgr.status("supertonic")
    assert custom_st.state == RUNTIME_STATE_UPDATE_REQUIRED
    assert custom_st.managed is False
    assert custom_st.update_required is True
    assert "custom" in custom_st.reason.lower()
    assert custom_mgr.needs_managed_update() is False
    assert custom_mgr.compatibility("supertonic").compatible is False


def test_start_runtime_update_guards_and_switch_to_managed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    from abogen.application.engines.audiocpp_manager import (
        AudioCppEngineManager,
        HardwareReport,
    )
    from abogen.application.engines.service import EngineService
    import abogen.offline_mode as offline_mode

    settings_store: dict[str, object] = {}
    runtimes_dir = tmp_path / "runtimes"
    hw = HardwareReport(
        system="linux",
        machine="x86_64",
        cpu_count=8,
        ram_gb=32.0,
        disk_free_bytes=10**12,
    )
    rt = AudioCppEngineManager(
        runtimes_dir=runtimes_dir,
        models_dir=tmp_path / "models",
        hardware=hw,
        version_probe=lambda _p: "0.9.8",
        settings_provider=lambda: dict(settings_store),
    )
    service = EngineService(
        model_store=ModelStore(models_dir=tmp_path / "models"),
        runtime_manager=rt,
        settings_provider=lambda: dict(settings_store),
        settings_updater=lambda patch: settings_store.update(patch),
    )
    monkeypatch.setattr(offline_mode, "is_offline_mode", lambda: False)
    monkeypatch.setattr(
        "abogen.application.engines.service.is_offline_mode", lambda: False
    )

    # Fresh install (no runtime on disk): automatic update must NOT download.
    skipped = service.start_runtime_update(automatic=True)
    assert skipped["started"] is False
    assert skipped["skipped"] is True

    # Outdated managed runtime on disk: automatic update starts.
    old_dir = runtimes_dir / "audio-cpp" / "0.9.8" / "linux-x64" / "cpu"
    old_dir.mkdir(parents=True)
    (old_dir / native_runtime.audiocpp_server_binary_name()).write_bytes(b"old")
    done = threading.Event()
    calls: list[str] = []

    def fake_install(engine_id="", **kwargs):
        calls.append(engine_id)
        done.set()
        return old_dir / native_runtime.audiocpp_server_binary_name()

    monkeypatch.setattr(rt, "install", fake_install)

    # Strict Offline Mode blocks automatic updates.
    monkeypatch.setattr(
        "abogen.application.engines.service.is_offline_mode", lambda: True
    )
    offline_res = service.start_runtime_update(automatic=True)
    assert offline_res["started"] is False
    assert offline_res["reason"] == "offline_mode"

    monkeypatch.setattr(
        "abogen.application.engines.service.is_offline_mode", lambda: False
    )
    started = service.start_runtime_update(automatic=True)
    assert started["started"] is True
    assert done.wait(5.0)
    assert calls == ["audio-cpp"]
    op = service.operation_for("audio-cpp")
    if op is not None:
        op.thread.join(timeout=2.0)

    # Custom binary path blocks automatic update; switch_to_managed clears it.
    custom_bin = tmp_path / native_runtime.audiocpp_server_binary_name()
    custom_bin.write_bytes(b"custom")
    settings_store["audiocpp_binary_path"] = str(custom_bin)
    monkeypatch.delenv("ABOGEN_AUDIOCPP_BINARY", raising=False)
    blocked = service.start_runtime_update(automatic=True)
    assert blocked["started"] is False
    assert blocked["skipped"] is True
    done.clear()
    switched = service.switch_to_managed_runtime()
    assert switched["switched"] is True
    assert settings_store["audiocpp_binary_path"] == ""
    assert switched["started"] is True
    assert done.wait(5.0)


def test_app_lifespan_triggers_startup_runtime_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    from fastapi.testclient import TestClient
    from abogen.adapters.http.app import create_api_app
    from abogen.adapters.http.runtime import create_default_runtime

    called = threading.Event()
    recorded: list[bool] = []
    runtime = create_default_runtime(
        db_path=tmp_path / "test.db",
        uploads_dir=tmp_path / "uploads",
        outputs_dir=tmp_path / "outputs",
        auto_start_worker=False,
        register_shutdown=False,
    )
    monkeypatch.setattr(
        runtime.engine_service,
        "start_runtime_update",
        lambda *, automatic=False, backend=None: (
            recorded.append(automatic) or called.set() or {"started": False}
        ),
    )
    app = create_api_app(
        runtime,
        static_dir=tmp_path / "no_static",
        auto_update_runtime=True,
    )
    with TestClient(app):
        assert called.wait(3.0)
    assert recorded == [True]
