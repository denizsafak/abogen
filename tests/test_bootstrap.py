"""Tests for abogen.bootstrap and UI-agnostic hf_tracker download observer."""

from __future__ import annotations

import os
from unittest.mock import patch

import abogen.bootstrap as bootstrap
import abogen.hf_tracker as hf_tracker


def test_bootstrap_process_sets_env_and_is_idempotent(monkeypatch) -> None:
    bootstrap._reset_for_tests()
    for key in (
        "HF_HUB_DISABLE_TELEMETRY",
        "HF_HUB_ETAG_TIMEOUT",
        "HF_HUB_DOWNLOAD_TIMEOUT",
        "HF_HUB_DISABLE_SYMLINKS_WARNING",
        "HF_HUB_OFFLINE",
        "MIOPEN_FIND_MODE",
        "MIOPEN_CONV_PRECISE_ROCM_TUNING",
    ):
        monkeypatch.delenv(key, raising=False)

    shutdown_calls = 0

    def fake_register() -> None:
        nonlocal shutdown_calls
        shutdown_calls += 1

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
    assert os.environ["MIOPEN_FIND_MODE"] == "FAST"
    assert os.environ["MIOPEN_CONV_PRECISE_ROCM_TUNING"] == "0"
    bootstrap._reset_for_tests()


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
