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
from abogen.application.engines import runtime_manager as runtime_manager_module
from abogen.application.engines.model_store import ModelStore
from abogen.application.engines.runtime_manager import (
    RUNTIME_STATE_INSTALLED,
    RUNTIME_STATE_NOT_INSTALLED,
    HardwareReport,
    RuntimeManager,
)
from abogen.application.engines.service import EngineService


def _hardware(**overrides) -> HardwareReport:
    values = {
        "system": "linux",
        "machine": "x86_64",
        "python_version": "3.12.8",
        "cpu_count": 8,
        "ram_gb": 32.0,
        "disk_free_bytes": 10**12,
        "uv_available": False,
    }
    values.update(overrides)
    return HardwareReport(**values)


def _fake_devices() -> list[dict]:
    return [
        {"backend": "vulkan", "device": 0, "name": "NVIDIA GeForce RTX 2060", "kind": "GPU"},
        {"backend": "cpu", "device": 0, "name": "CPU", "kind": "CPU"},
    ]


def test_release_assets_are_pinned_for_every_platform() -> None:
    assert native_runtime.AUDIOCPP_VERSION == "v0.9.7"
    assert native_runtime.AUDIOCPP_GH_REPO == "0xShug0/audio.cpp"
    assert set(native_runtime.AUDIOCPP_ASSETS) == {
        "linux-x64",
        "windows-x64",
        "darwin-arm64",
        "darwin-x64",
    }
    for slug, asset in native_runtime.AUDIOCPP_ASSETS.items():
        assert len(asset["sha256"]) == 64
        assert int(asset["size"]) > 0
        assert asset["filename"].startswith("audio-v0.9.7-bin-")
        url = native_runtime.audiocpp_asset_url(slug)
        assert url.startswith("https://github.com/0xShug0/audio.cpp/releases/download/v0.9.7/")
        assert url.endswith(asset["filename"])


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
    canonical = tmp_path / "audio-cpp" / "0.9.7" / "linux-x64" / server_name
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


def test_runtime_manager_installs_native_runtime(tmp_path: Path, monkeypatch) -> None:
    slug = "linux-x64"
    monkeypatch.setattr(native_runtime, "current_platform_slug", lambda: slug)
    monkeypatch.setattr(runtime_manager_module, "current_platform_slug", lambda: slug)
    monkeypatch.setattr(
        runtime_manager_module,
        "probe_audiocpp_devices",
        lambda binary: _fake_devices(),
    )

    def fake_install(target_root, *, temp_root, progress=None, cancel_event=None, log_handle=None):
        final = Path(target_root) / "audio-cpp" / "0.9.7" / slug
        final.mkdir(parents=True)
        binary = final / "audiocpp_server"
        binary.write_bytes(b"#!/bin/sh\n")
        binary.chmod(0o700)
        (final / "audiocpp_cli").write_bytes(b"#!/bin/sh\n")
        (final / "libggml-base.so").write_bytes(b"lib")
        (final / "model_specs").mkdir()
        if progress is not None:
            progress(0.97, "ready")
        return binary

    monkeypatch.setattr(runtime_manager_module, "install_audiocpp_runtime", fake_install)
    manager = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=_hardware(),
    )
    status = manager.install("breeze_tts_2")
    assert status.installed is True
    assert status.state == RUNTIME_STATE_INSTALLED
    assert status.binary_path.endswith("audiocpp_server")
    marker = tmp_path / "runtimes" / "breeze_tts_2" / "abogen-runtime.json"
    data = json.loads(marker.read_text(encoding="utf-8"))
    assert data["native_runtime"] == "audiocpp"
    assert data["binary_path"] == status.binary_path
    assert data["devices"]
    assert data["device"]["backend"] == "vulkan"

    probe = manager.probe("breeze_tts_2")
    assert probe["ok"] is True
    assert probe["devices"]

    assert manager.remove("breeze_tts_2") is True
    assert manager.status("breeze_tts_2").state == RUNTIME_STATE_NOT_INSTALLED


def test_runtime_manager_reports_a_missing_native_binary_as_broken(tmp_path: Path, monkeypatch) -> None:
    slug = "linux-x64"
    monkeypatch.setattr(native_runtime, "current_platform_slug", lambda: slug)
    monkeypatch.setattr(runtime_manager_module, "current_platform_slug", lambda: slug)
    root = tmp_path / "runtimes" / "breeze_tts_2"
    root.mkdir(parents=True)
    (root / "abogen-runtime.json").write_text(
        '{"engine_id": "breeze_tts_2", "engine_version": "2.0.0", "native_runtime": "audiocpp"}',
        encoding="utf-8",
    )
    manager = RuntimeManager(
        runtimes_dir=tmp_path / "runtimes",
        models_dir=tmp_path / "models",
        hardware=_hardware(),
    )
    status = manager.status("breeze_tts_2")
    assert status.installed is False
    assert status.state == "broken"


def test_engine_catalog_lists_three_cross_platform_breeze_variants(
    tmp_path: Path, monkeypatch
) -> None:
    slug = "linux-x64"
    monkeypatch.setattr(native_runtime, "current_platform_slug", lambda: slug)
    monkeypatch.setattr(runtime_manager_module, "current_platform_slug", lambda: slug)
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "settings"))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "models"))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "models" / "hub"))
    service = EngineService(
        model_store=ModelStore(models_dir=tmp_path / "models"),
        runtime_manager=RuntimeManager(
            runtimes_dir=tmp_path / "runtimes",
            models_dir=tmp_path / "models",
            hardware=_hardware(),
        ),
        settings_provider=lambda: {},
        settings_updater=lambda patch: None,
    )
    catalog = service.catalog()
    engines = {item["id"]: item for item in catalog["engines"]}
    breeze = engines["breeze_tts_2"]
    assert [variant["id"] for variant in breeze["variants"]] == [
        "breeze-tts-2-q8",
        "breeze-tts-2-q4",
        "breeze-tts-2-bf16",
    ]
    assert breeze["runtime_required"] is True
    assert breeze["compatibility"]["compatible"] is True
    assert breeze["routing"] == {
        "effective_device": "cpu",
        "status": "cpu_only",
        "label": "CPU",
        "reason": "Runs on the CPU through the audiocpp runtime.",
    }
    for variant in breeze["variants"]:
        assert variant["runtime_required"] is True
        assert variant["requires_license_acceptance"] is True
        assert variant["acceptance_key"] == "breeze_tts_2:non-commercial-v1.1"
        assert variant["clone_requires_transcript"] is True
        assert set(variant["capabilities"]) == {"voice_cloning", "voice_design"}
        assert variant["sample_rate"] == 24000
