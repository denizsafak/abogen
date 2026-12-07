"""Tests for Strict Offline Mode helpers."""

from __future__ import annotations

import pytest

from abogen.offline_mode import block_spacy_downloads, is_offline_mode


def test_is_offline_mode_reads_env(monkeypatch) -> None:
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)
    assert is_offline_mode() is False

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    assert is_offline_mode() is True

    monkeypatch.delenv("HF_HUB_OFFLINE")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")
    assert is_offline_mode() is True


def test_is_offline_mode_reads_config(monkeypatch) -> None:
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.delenv("TRANSFORMERS_OFFLINE", raising=False)
    monkeypatch.setattr(
        "abogen.utils.load_config", lambda: {"disable_kokoro_internet": True}
    )
    assert is_offline_mode() is True


def test_block_spacy_downloads_replaces_cli_download(monkeypatch) -> None:
    import spacy.cli as spacy_cli

    original = spacy_cli.download
    try:
        block_spacy_downloads()
        assert spacy_cli.download is not original
        with pytest.raises(RuntimeError, match="Strict Offline Mode"):
            spacy_cli.download("en_core_web_sm")

        # Idempotent: a second call keeps the same guard.
        guarded = spacy_cli.download
        block_spacy_downloads()
        assert spacy_cli.download is guarded
    finally:
        spacy_cli.download = original


def test_ensure_ffmpeg_offline_without_cache_raises(monkeypatch, tmp_path) -> None:
    from abogen.domain import ffmpeg_setup

    monkeypatch.setattr(ffmpeg_setup, "is_offline_mode", lambda: True)
    monkeypatch.setattr(ffmpeg_setup.shutil, "which", lambda _name: None)
    monkeypatch.setattr(ffmpeg_setup, "_cached_ffmpeg_dir", lambda: None)

    with pytest.raises(RuntimeError, match="Strict Offline Mode"):
        ffmpeg_setup.ensure_ffmpeg()


def test_ensure_ffmpeg_offline_uses_cached_binaries(monkeypatch, tmp_path) -> None:
    import static_ffmpeg

    from abogen.domain import ffmpeg_setup

    cache = tmp_path / "linux"
    cache.mkdir()
    (cache / "installed.crumb").write_text("cached")

    calls: list[dict] = []
    monkeypatch.setattr(ffmpeg_setup, "is_offline_mode", lambda: True)
    monkeypatch.setattr(ffmpeg_setup.shutil, "which", lambda _name: None)
    monkeypatch.setattr(ffmpeg_setup, "_cached_ffmpeg_dir", lambda: str(cache))
    monkeypatch.setattr(ffmpeg_setup, "get_ffmpeg_cache_root", lambda: str(tmp_path))
    monkeypatch.setattr(
        static_ffmpeg,
        "add_paths",
        lambda **kwargs: calls.append(kwargs) or True,
    )

    ffmpeg_setup.ensure_ffmpeg()
    assert calls, "cached binaries should be put on PATH"