"""Tests for cooperative pause/resume and cancel-while-paused in execute_conversion."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from abogen.application.conversion_config import SaveConfig
from abogen.application.conversion_executor import execute_conversion
from abogen.application.conversion_models import (
    ChapterPlan,
    ConversionPlan,
    OutputLayout,
    SegmentPlan,
)
from abogen.application.conversion_ports import (
    ConversionCancelled,
    EventBusConversionEvents,
    ResolvedVoice,
    check_conversion_control,
)
from abogen.application.conversion_request import ConversionRequest
from abogen.application.events import EventBus
from abogen.domain.enums import OutputFormat, SaveMode
from abogen.domain.normalization import TTSContext


class _FakeSegment:
    def __init__(self, text: str) -> None:
        self.graphemes = text
        self.audio = np.zeros(1200, dtype=np.float32)
        self.tokens = []


class _FakeBackend:
    def __init__(self, on_call=None) -> None:
        self.calls: list[str] = []
        self._on_call = on_call

    def __call__(self, text: str, *, voice: Any, speed: float = 1.0, split_pattern: str = "", **kwargs):
        self.calls.append(text)
        if self._on_call:
            self._on_call(len(self.calls))
        return [_FakeSegment(text)]


class _FakePipelineProvider:
    def __init__(self, backend: Any) -> None:
        self._backend = backend

    def get(self, provider: str, language: Any, use_gpu: bool) -> Any:
        return self._backend

    def dispose_all(self) -> None:
        pass


class _FakeVoiceResolver:
    def resolve(self, voice_spec: str) -> ResolvedVoice:
        return ResolvedVoice(
            provider="kokoro",
            resolved_spec=voice_spec,
            voice="af_heart",
            speed=1.0,
            supertonic_steps=5,
        )


def _make_two_segment_plan(tmp_path: Path) -> ConversionPlan:
    req = ConversionRequest(
        direct_text="First segment.\nSecond segment.",
        original_filename="test.txt",
        output_format=OutputFormat.WAV,
        save=SaveConfig(mode=SaveMode.CUSTOM_FOLDER, output_folder=tmp_path),
    )
    layout = OutputLayout(
        parent_dir=tmp_path,
        merged_path=tmp_path / "test.wav",
        audio_dir=tmp_path,
    )
    ch = ChapterPlan(
        index=1,
        title="Chapter 1",
        original_title="Chapter 1",
        body_text="First segment. Second segment.",
        segments=[
            SegmentPlan(text="First segment.", voice_spec="M1"),
            SegmentPlan(text="Second segment.", voice_spec="M1"),
        ],
        voice_spec="M1",
    )
    return ConversionPlan(request=req, metadata={}, chapters=[ch], output_layout=layout)


def test_check_conversion_control_blocks_until_resumed_or_cancelled() -> None:
    bus = EventBus(max_progress_hz=0)
    cancel_ev = threading.Event()
    pause_ev = threading.Event()  # cleared = paused
    events = EventBusConversionEvents(bus, "j1", cancel_ev, pause_ev)

    resumed = threading.Event()

    def _worker():
        check_conversion_control(events)
        resumed.set()

    t = threading.Thread(target=_worker)
    t.start()
    assert not resumed.wait(timeout=0.05)

    pause_ev.set()
    t.join(timeout=2.0)
    assert resumed.is_set()

    # Cancel while paused must immediately raise ConversionCancelled
    pause_ev.clear()
    threading.Timer(0.05, cancel_ev.set).start()
    with pytest.raises(ConversionCancelled):
        check_conversion_control(events)


def test_execute_conversion_pauses_between_segments_and_resumes(tmp_path: Path) -> None:
    bus = EventBus(max_progress_hz=0)
    cancel_ev = threading.Event()
    pause_ev = threading.Event()
    pause_ev.set()
    events = EventBusConversionEvents(bus, "j_pause", cancel_ev, pause_ev)

    first_done = threading.Event()

    def on_call(call_num: int) -> None:
        if call_num == 1:
            pause_ev.clear()
            first_done.set()

    backend = _FakeBackend(on_call=on_call)
    plan = _make_two_segment_plan(tmp_path)
    result_box: list[Any] = []

    def run_exec() -> None:
        res = execute_conversion(
            plan=plan,
            events=events,
            pipeline_provider=_FakePipelineProvider(backend),
            voice_resolver=_FakeVoiceResolver(),
            tts_context=TTSContext(),
        )
        result_box.append(res)

    t = threading.Thread(target=run_exec, daemon=True)
    t.start()

    try:
        assert first_done.wait(timeout=2.0)
        # While paused before segment 2, second segment has not executed yet
        assert not t.join(timeout=0.15)
        assert "Second segment." not in backend.calls

        # Resume and verify completion
        pause_ev.set()
        t.join(timeout=5.0)
        assert not t.is_alive()
        assert "Second segment." in backend.calls
        assert result_box[0].audio_path.exists()
    finally:
        pause_ev.set()
        cancel_ev.set()
        t.join(timeout=1.0)
