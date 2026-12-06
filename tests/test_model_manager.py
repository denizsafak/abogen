"""Tests for core UI-agnostic ModelManager."""

from __future__ import annotations

import time

from abogen.application.events import EventBus
from abogen.application.model_manager import ModelManager


def test_model_manager_status_and_download_events() -> None:
    bus = EventBus(max_progress_hz=0)
    events_seen = []
    bus.subscribe(lambda env: events_seen.append(env))

    hf_cached = {"config.json"}
    hf_downloaded = []
    spacy_installed = {"en_core_web_sm"}
    spacy_downloaded = []

    mm = ModelManager(
        bus,
        hf_cache_check=lambda repo, fname: fname in hf_cached or fname in hf_downloaded,
        hf_download=lambda repo, fname: hf_downloaded.append(fname),
        spacy_installed_check=lambda name: name in spacy_installed or name in spacy_downloaded,
        spacy_download=lambda name: spacy_downloaded.append(name),
        voices_provider=lambda: ["af_heart", "am_adam"],
    )

    status = mm.get_status()
    assert status.all_installed is False
    model_map = {item.id: item.installed for item in status.kokoro_model}
    assert model_map == {"kokoro-v1_0.pth": False, "config.json": True}

    started = mm.start_download()
    assert started is True
    mm.wait(timeout=5.0)
    assert mm.is_downloading is False

    assert "kokoro-v1_0.pth" in hf_downloaded
    assert "voices/af_heart.pt" in hf_downloaded
    assert "voices/am_adam.pt" in hf_downloaded
    assert len(spacy_downloaded) >= 1
    assert any(env.type == "model.progress" and env.data["status"] == "completed" for env in events_seen)


def test_model_manager_cancel() -> None:
    bus = EventBus(max_progress_hz=0)
    events_seen = []
    bus.subscribe(lambda env: events_seen.append(env))

    def slow_dl(repo: str, fname: str) -> None:
        time.sleep(0.05)

    mm = ModelManager(
        bus,
        hf_cache_check=lambda repo, fname: False,
        hf_download=slow_dl,
        spacy_installed_check=lambda name: True,
        spacy_download=lambda name: None,
        voices_provider=lambda: [f"v{i}" for i in range(10)],
    )

    assert mm.start_download(categories=["voices"]) is True
    time.sleep(0.02)
    assert mm.cancel() is True
    mm.wait(timeout=5.0)
    assert any(env.data["status"] == "cancelled" for env in events_seen)
