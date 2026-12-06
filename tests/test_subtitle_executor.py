"""Tests for subtitle-to-audio executor and SaveMode layout resolution."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest

from abogen.application.conversion_config import (
    SaveConfig,
    SubtitleConfig,
    SubtitleInputConfig,
)
from abogen.application.conversion_ports import ConversionCancelled, ResolvedVoice
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_service import run_conversion
from abogen.application.output_layout_service import resolve_output_layout
from abogen.domain.enums import Language, OutputFormat, SaveMode, SubtitleFormat, SubtitleMode


class _FakeEvents:
    def __init__(self, cancel_after: int | None = None) -> None:
        self.logs: list[tuple[str, str]] = []
        self.progresses: list[tuple[int, str]] = []
        self._cancel_after = cancel_after
        self._checks = 0

    def log(self, message: str, level: str = "info") -> None:
        self.logs.append((level, message))

    def progress(self, pct: int, etr: str) -> None:
        self.progresses.append((pct, etr))

    def check_cancelled(self) -> None:
        self._checks += 1
        if self._cancel_after is not None and self._checks >= self._cancel_after:
            raise ConversionCancelled("cancelled in test")


class _FakeBackend:
    def __init__(self) -> None:
        self.calls: list[tuple[str, float]] = []

    def __call__(self, text: str, *, voice, speed: float = 1.0, split_pattern=None, **kwargs):
        self.calls.append((text, speed))
        return [SimpleNamespace(audio=np.zeros(2400, dtype=np.float32))]


class _FakePool:
    def __init__(self, backend: _FakeBackend) -> None:
        self.backend = backend

    def get(self, provider: str, language: Language, use_gpu: bool):
        return self.backend

    def dispose_all(self) -> None:
        pass


class _FakeResolver:
    def resolve(self, voice_spec: str) -> ResolvedVoice:
        return ResolvedVoice(
            provider="kokoro",
            resolved_spec=voice_spec,
            voice="af_heart",
            speed=1.0,
            supertonic_steps=5,
        )


def test_subtitle_input_config_validates_speed_method() -> None:
    cfg = SubtitleInputConfig(is_timestamp_text=True, use_silent_gaps=True, subtitle_speed_method="ffmpeg")
    assert cfg.subtitle_speed_method == "ffmpeg"
    with pytest.raises(ValueError):
        SubtitleInputConfig(subtitle_speed_method="invalid")


def test_output_layout_handles_desktop_and_choose_folder(tmp_path: Path, monkeypatch) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setattr("platformdirs.user_desktop_dir", lambda: str(desktop))

    req_desktop = ConversionRequest(
        original_filename="book.srt",
        save=SaveConfig(mode=SaveMode.SAVE_TO_DESKTOP),
    )
    layout_desktop = resolve_output_layout(req_desktop)
    assert layout_desktop.parent_dir == desktop

    chosen = tmp_path / "Chosen"
    chosen.mkdir()
    req_chosen = ConversionRequest(
        original_filename="book.srt",
        save=SaveConfig(mode=SaveMode.CHOOSE_OUTPUT_FOLDER, output_folder=chosen),
    )
    layout_chosen = resolve_output_layout(req_chosen)
    assert layout_chosen.parent_dir == chosen


def test_run_conversion_srt_and_timestamp_text(tmp_path: Path) -> None:
    srt_path = tmp_path / "sample.srt"
    srt_path.write_text(
        "1\n00:00:00,000 --> 00:00:00,500\nHello world.\n\n"
        "2\n00:00:00,600 --> 00:00:01,200\nSecond line.\n",
        encoding="utf-8",
    )

    backend = _FakeBackend()
    events = _FakeEvents()
    req = ConversionRequest(
        source_path=srt_path,
        original_filename="sample.srt",
        output_format=OutputFormat.WAV,
        subtitle=SubtitleConfig(mode=SubtitleMode.SENTENCE, format=SubtitleFormat.SRT),
        save=SaveConfig(mode=SaveMode.CUSTOM_FOLDER, output_folder=tmp_path),
        subtitle_input=SubtitleInputConfig(is_timestamp_text=False, use_silent_gaps=True),
    )

    with patch("abogen.domain.pipeline_factory.PipelinePool", return_value=_FakePool(backend)), \
         patch("abogen.application.conversion_service._create_voice_resolver", return_value=_FakeResolver()), \
         patch("abogen.application.cleanup.flush_cuda"):
        result = run_conversion(req, events)

    assert result.audio_path is not None and result.audio_path.exists()
    assert len(result.subtitle_paths) == 1 and result.subtitle_paths[0].exists()
    assert "Hello world." in result.subtitle_paths[0].read_text(encoding="utf-8")
    assert len(backend.calls) == 2
    assert events.progresses[-1][0] == 100

    # Timestamp text (end_time is None in parsed tuples)
    ts_path = tmp_path / "notes.txt"
    ts_path.write_text("00:00:00\nFirst clip.\n\n00:00:01\nSecond clip.\n", encoding="utf-8")
    req_ts = ConversionRequest(
        source_path=ts_path,
        original_filename="notes.txt",
        output_format=OutputFormat.WAV,
        subtitle=SubtitleConfig(mode=SubtitleMode.DISABLED, format=SubtitleFormat.SRT),
        save=SaveConfig(mode=SaveMode.CUSTOM_FOLDER, output_folder=tmp_path),
        subtitle_input=SubtitleInputConfig(is_timestamp_text=True),
    )
    with patch("abogen.domain.pipeline_factory.PipelinePool", return_value=_FakePool(_FakeBackend())), \
         patch("abogen.application.conversion_service._create_voice_resolver", return_value=_FakeResolver()), \
         patch("abogen.application.cleanup.flush_cuda"):
        res_ts = run_conversion(req_ts, _FakeEvents())

    assert res_ts.audio_path is not None and res_ts.audio_path.exists()
    assert len(res_ts.subtitle_paths) == 1 and res_ts.subtitle_paths[0].exists()


def test_run_conversion_subtitle_cancellation(tmp_path: Path) -> None:
    srt_path = tmp_path / "cancel.srt"
    srt_path.write_text(
        "1\n00:00:00,000 --> 00:00:00,500\nLine one.\n",
        encoding="utf-8",
    )
    req = ConversionRequest(
        source_path=srt_path,
        original_filename="cancel.srt",
        save=SaveConfig(mode=SaveMode.CUSTOM_FOLDER, output_folder=tmp_path),
        subtitle_input=SubtitleInputConfig(is_timestamp_text=False),
    )
    with patch("abogen.domain.pipeline_factory.PipelinePool", return_value=_FakePool(_FakeBackend())), \
         patch("abogen.application.conversion_service._create_voice_resolver", return_value=_FakeResolver()), \
         patch("abogen.application.cleanup.flush_cuda"):
        with pytest.raises(ConversionCancelled):
            run_conversion(req, _FakeEvents(cancel_after=1))
