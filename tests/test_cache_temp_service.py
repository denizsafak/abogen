"""Tests for the centralized CacheTempService lifecycle and terminal logging."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from abogen.application.cache_temp_service import CacheTempService


def test_staging_lease_cleans_and_prunes_empty_tmp(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    svc = CacheTempService()
    root = tmp_path / "models"
    with caplog.at_level(logging.INFO, logger="abogen.cache"):
        with svc.acquire_staging_dir(root, "gguf-kokoro", deterministic=True, owner="kokoro") as staging:
            assert staging == root / "tmp" / "gguf-kokoro"
            (staging / "model.gguf.part").write_bytes(b"x" * 2048)
    assert not staging.exists()
    assert not (root / "tmp").exists()
    assert any("Cleaned" in rec.message and "gguf-kokoro" in rec.message for rec in caplog.records)


def test_startup_sweep_respects_active_lease_and_cleans_stale_leftovers(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    svc = CacheTempService()
    models_root = tmp_path / "models"
    runtimes_root = tmp_path / "runtimes"
    (models_root / "tmp" / "legacy-uv-cache").mkdir(parents=True)
    (models_root / "tmp" / "legacy-uv-cache" / "wheel.whl").write_bytes(b"a" * 1024)
    (models_root / "gguf" / "kokoro" / ".old-deadbeef").mkdir(parents=True)
    (models_root / "gguf" / "kokoro" / ".old-deadbeef" / "old.gguf").write_bytes(b"b" * 512)
    (runtimes_root / "tmp" / ".audiocpp-abcdef12").mkdir(parents=True)
    (runtimes_root / "tmp" / ".audiocpp-abcdef12" / "archive.tar.gz").write_bytes(b"c" * 256)

    lease = svc.acquire_staging_dir(models_root, "gguf-active", deterministic=True, owner="active")
    try:
        (lease.path / "in-progress.part").write_bytes(b"live")
        with caplog.at_level(logging.INFO, logger="abogen.cache"):
            report = svc.sweep_startup(model_folders=[models_root], runtimes_dirs=[runtimes_root])
        assert report.cleared_entries >= 3
        assert report.freed_bytes >= 1024 + 512 + 256
        assert (lease.path / "in-progress.part").is_file()
        assert not (models_root / "tmp" / "legacy-uv-cache").exists()
        assert not (models_root / "gguf" / "kokoro" / ".old-deadbeef").exists()
        assert not (runtimes_root / "tmp").exists()
        assert any("Startup cache/temp sweep removed" in rec.message for rec in caplog.records)
    finally:
        lease.release(cleanup=True)
    assert not (models_root / "tmp").exists()


def test_clear_caches_preserves_protected_dirs_and_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    svc = CacheTempService()
    cache_root = tmp_path / "cache"
    (cache_root / "preview_cache").mkdir(parents=True)
    (cache_root / "preview_cache" / "sample.wav").write_bytes(b"RIFF" * 100)
    (cache_root / "outputs").mkdir()
    (cache_root / "outputs" / "book.m4b").write_bytes(b"keep")
    (cache_root / "huggingface").mkdir()
    (cache_root / "huggingface" / "keep.bin").write_bytes(b"keep")
    (cache_root / "keep.txt").write_text("keep", encoding="utf-8")

    with caplog.at_level(logging.INFO, logger="abogen.cache"):
        report = svc.clear_caches(cache_dir=cache_root, include_model_storage=False)

    assert report.cleared_entries == 1
    assert report.cleared == ["preview_cache"]
    assert report.freed_bytes == 400
    assert (cache_root / "outputs" / "book.m4b").is_file()
    assert (cache_root / "huggingface" / "keep.bin").is_file()
    assert (cache_root / "keep.txt").is_file()
    assert any("Cache clear completed" in rec.message for rec in caplog.records)


def test_shutdown_cleanup_removes_nested_temp_dirs(tmp_path: Path) -> None:
    svc = CacheTempService()
    nested_dir = tmp_path / "registered-nested"
    (nested_dir / "a" / "b").mkdir(parents=True)
    (nested_dir / "a" / "b" / "file.bin").write_bytes(b"hello")
    svc.register_temp_dir(nested_dir, category="test")

    report = svc.cleanup_shutdown()
    assert report.cleared_entries == 1
    assert not nested_dir.exists()


def test_ref_audio_cache_dir_is_private_and_budgeted() -> None:
    svc = CacheTempService(ref_cache_max_bytes=16 * 1024 * 1024)
    cache_dir = svc.ref_audio_cache_dir()
    try:
        assert cache_dir.is_dir()
        f1 = cache_dir / "old.wav"
        f2 = cache_dir / "new.wav"
        f1.write_bytes(b"0" * 1024)
        f2.write_bytes(b"1" * 1024)
        freed = svc.enforce_ref_audio_budget(max_bytes=1500)
        assert freed == 1024
        assert not f1.exists()
        assert f2.exists()
    finally:
        svc.cleanup_shutdown()
    assert not cache_dir.exists()
