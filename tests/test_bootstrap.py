"""Tests for abogen.bootstrap and UI-agnostic hf_tracker download observer."""

from __future__ import annotations

import os
from unittest.mock import patch

import abogen.bootstrap as bootstrap
import abogen.infrastructure.huggingface as hf_tracker


def test_bootstrap_process_sets_env_and_is_idempotent(monkeypatch, tmp_path) -> None:
    bootstrap._reset_for_tests()
    keys = (
        "HF_HUB_DISABLE_TELEMETRY",
        "HF_HUB_ETAG_TIMEOUT",
        "HF_HUB_DOWNLOAD_TIMEOUT",
        "HF_HUB_DISABLE_SYMLINKS_WARNING",
        "HF_HUB_OFFLINE",
        "HF_HOME",
        "HF_HUB_CACHE",
        "HUGGINGFACE_HUB_CACHE",
        "TRANSFORMERS_CACHE",
        "ABOGEN_HF_HOME",
        "ABOGEN_HF_HOME_AUTO",
        "MIOPEN_FIND_MODE",
        "MIOPEN_CONV_PRECISE_ROCM_TUNING",
    )
    # ``bootstrap_process`` writes these directly, so snapshot and restore them
    # ourselves; ``monkeypatch`` only undoes changes it made itself.
    original_env = {key: os.environ.get(key) for key in keys}
    for key in keys:
        os.environ.pop(key, None)
    monkeypatch.setenv("ABOGEN_SETTINGS_DIR", str(tmp_path / "settings"))
    from abogen.utils import get_user_settings_dir

    get_user_settings_dir.cache_clear()

    shutdown_calls = 0

    def fake_register() -> None:
        nonlocal shutdown_calls
        shutdown_calls += 1

    try:
        with patch("abogen.shutdown.register_shutdown", side_effect=fake_register), \
             patch("abogen.utils.load_config", return_value={"disable_kokoro_internet": True}):
            bootstrap.bootstrap_process(register_shutdown=True)
            bootstrap.bootstrap_process(register_shutdown=True)

        assert shutdown_calls == 1
        assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"
        assert os.environ["HF_HUB_ETAG_TIMEOUT"] == "10"
        assert os.environ["HF_HUB_DOWNLOAD_TIMEOUT"] == "10"
        assert os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] == "1"
        assert os.environ["HF_HUB_OFFLINE"] == "1"
        expected_hf = os.path.join(str(tmp_path / "settings"), "huggingface")
        assert os.environ["HF_HOME"] == expected_hf
        assert os.environ["HF_HUB_CACHE"] == os.path.join(expected_hf, "hub")
        assert os.environ["HUGGINGFACE_HUB_CACHE"] == os.path.join(expected_hf, "hub")
        assert os.environ["TRANSFORMERS_CACHE"] == os.path.join(expected_hf, "hub")
        assert os.environ["ABOGEN_HF_HOME_AUTO"] == expected_hf
        assert os.environ["MIOPEN_FIND_MODE"] == "FAST"
        assert os.environ["MIOPEN_CONV_PRECISE_ROCM_TUNING"] == "0"
    finally:
        for key, value in original_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        bootstrap._reset_for_tests()
        get_user_settings_dir.cache_clear()


def test_hf_tracker_download_observer_invoked_on_cache_miss() -> None:
    observed: list[tuple[str, str, str]] = []

    def fake_download(*args, **kwargs):
        if kwargs.get("local_files_only"):
            raise FileNotFoundError("not cached")
        return "/tmp/kokoro-v1_0.pth"

    hf_tracker.set_download_observer(lambda kind, repo, fn: observed.append((kind, repo, fn)))
    try:
        with patch.object(hf_tracker, "hf_hub_download", side_effect=fake_download):
            path = hf_tracker.tracked_hf_hub_download(
                repo_id="hexgrad/Kokoro-82M",
                filename="kokoro-v1_0.pth",
            )
        assert path == "/tmp/kokoro-v1_0.pth"
        assert observed == [("model", "hexgrad/Kokoro-82M", "kokoro-v1_0.pth")]
    finally:
        hf_tracker.set_download_observer(None)


def test_hf_tracker_observer_failure_does_not_break_download() -> None:
    def fake_download(*args, **kwargs):
        if kwargs.get("local_files_only"):
            raise FileNotFoundError("not cached")
        return "/tmp/voices.json"

    def bad_observer(*_args):
        raise RuntimeError("observer boom")

    hf_tracker.set_download_observer(bad_observer)
    try:
        with patch.object(hf_tracker, "hf_hub_download", side_effect=fake_download):
            path = hf_tracker.tracked_hf_hub_download(
                repo_id="hexgrad/Kokoro-82M",
                filename="voices.json",
            )
        assert path == "/tmp/voices.json"
    finally:
        hf_tracker.set_download_observer(None)


def test_hf_tracker_snapshot_uses_local_cache_first() -> None:
    calls: list[dict] = []

    def fake_snapshot(*args, **kwargs):
        calls.append(dict(kwargs))
        if kwargs.get("local_files_only"):
            raise FileNotFoundError("not cached")
        return "/tmp/snapshot"

    with patch.object(hf_tracker, "snapshot_download", side_effect=fake_snapshot):
        path = hf_tracker.tracked_snapshot_download(repo_id="supertone-oss-archive/supertonic-3")

    assert path == "/tmp/snapshot"
    assert calls[0]["local_files_only"] is True
    assert not calls[1].get("local_files_only")
