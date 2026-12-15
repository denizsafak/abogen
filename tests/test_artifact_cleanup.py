"""Partial artifact cleanup tests for audio sinks, subtitle and book conversions."""

from __future__ import annotations

import sys
from contextlib import contextmanager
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
from abogen.application.conversion_ports import (
    ConversionCancelled,
    ResolvedVoice,
)
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_service import run_conversion
from abogen.domain.audio_sink import open_audio_sink
from abogen.domain.config_types import CoverConfig
from abogen.domain.enums import (
    Language,
    OutputFormat,
    SaveMode,
    SubtitleFormat,
    SubtitleMode,
)


class _Events:
    def __init__(self) -> None:
        self.logs: list[tuple[str, str]] = []
        self.progresses: list[tuple[int, str]] = []

    def log(self, message: str, level: str = "info") -> None:
        self.logs.append((level, message))

    def progress(self, pct: int, etr: str) -> None:
        self.progresses.append((pct, etr))

    def check_cancelled(self) -> None:
        return None


class _FakeBackend:
    def __call__(self, text: str, *, voice, speed: float = 1.0, split_pattern=None, **kwargs):
        return [SimpleNamespace(audio=np.zeros(2400, dtype=np.float32))]


class _FakePool:
    def __init__(self) -> None:
        self.backend = _FakeBackend()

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


def test_wav_sink_exception_keeps_existing_target_and_leaves_no_parts(
    tmp_path: Path,
) -> None:
    out = tmp_path / "book.wav"
    out.write_bytes(b"existing")
    with pytest.raises(RuntimeError, match="encode failed"):
        with open_audio_sink(out, "wav") as sink:
            sink.write(np.zeros(100, dtype=np.float32))
            raise RuntimeError("encode failed")
    assert out.read_bytes() == b"existing"
    assert [p.name for p in tmp_path.iterdir()] == ["book.wav"]

    fresh = tmp_path / "fresh.wav"
    with pytest.raises(RuntimeError):
        with open_audio_sink(fresh, "wav") as sink:
            sink.write(np.zeros(100, dtype=np.float32))
            raise RuntimeError("boom")
    assert not fresh.exists()
    assert [p.name for p in tmp_path.iterdir()] == ["book.wav"]


def test_compressed_sink_exception_and_cancel_clean_partial_files(
    tmp_path: Path,
) -> None:
    writer_script = (
        "import sys; open(sys.argv[1], 'wb').write(b'partial-encode')"
    )
    fail_script = (
        "import sys; open(sys.argv[1], 'wb').write(b'partial'); sys.exit(3)"
    )

    out = tmp_path / "book.mp3"
    with pytest.raises(RuntimeError):
        with open_audio_sink(
            out,
            "mp3",
            ffmpeg_cmd=[sys.executable, "-c", writer_script, str(out)],
        ) as sink:
            sink.write(np.zeros(100, dtype=np.float32))
            raise RuntimeError("job failed")
    assert not out.exists()
    assert list(tmp_path.iterdir()) == []

    cancelled = tmp_path / "cancelled.mp3"
    with open_audio_sink(
        cancelled,
        "mp3",
        ffmpeg_cmd=[sys.executable, "-c", writer_script, str(cancelled)],
        cancel_check=lambda: True,
    ) as sink:
        sink.write(np.zeros(100, dtype=np.float32))
    assert not cancelled.exists()
    assert list(tmp_path.iterdir()) == []

    failed = tmp_path / "failed.mp3"
    sink = open_audio_sink(
        failed,
        "mp3",
        ffmpeg_cmd=[sys.executable, "-c", fail_script, str(failed)],
    )
    sink.write(np.zeros(100, dtype=np.float32))
    with pytest.raises(RuntimeError, match="exit 3"):
        sink.close()
    assert not failed.exists()
    assert list(tmp_path.iterdir()) == []


@contextmanager
def _patched_conversion_deps():
    with patch(
        "abogen.domain.pipeline_factory.PipelinePool", return_value=_FakePool()
    ), patch(
        "abogen.application.conversion_service._create_voice_resolver",
        return_value=_FakeResolver(),
    ), patch("abogen.application.cleanup.flush_cuda"):
        yield


@pytest.mark.parametrize(
    "error_factory",
    [
        lambda: RuntimeError("synthesis exploded"),
        lambda: ConversionCancelled("cancelled"),
    ],
)
def test_failed_or_cancelled_conversion_cleans_partial_artifacts(
    tmp_path: Path, error_factory
) -> None:
    source = tmp_path / "book.txt"
    source.write_text("Chapter 1\nHello world.\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    unrelated = out_dir / "keep.wav"
    unrelated.write_bytes(b"unrelated user file")
    request = ConversionRequest(
        source_path=source,
        original_filename="book.txt",
        output_format=OutputFormat.WAV,
        subtitle=SubtitleConfig(
            mode=SubtitleMode.SENTENCE, format=SubtitleFormat.SRT
        ),
        save=SaveConfig(
            mode=SaveMode.CUSTOM_FOLDER,
            output_folder=out_dir,
            save_as_project=True,
        ),
    )

    def fake_execute(*, plan, events, pipeline_provider, voice_resolver, tts_context):
        layout = plan.output_layout
        audio = Path(layout.merged_path)
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(b"partial audio")
        audio.with_suffix(".srt").write_text("partial subtitle", encoding="utf-8")
        audio.with_name(f"{audio.stem}.cover.jpg").write_bytes(b"partial cover")
        from abogen.application.book_sidecar import sidecar_path_for_audio

        sidecar_path_for_audio(audio).write_text("{}", encoding="utf-8")
        if layout.metadata_dir is not None:
            metadata_dir = Path(layout.metadata_dir)
            metadata_dir.mkdir(parents=True, exist_ok=True)
            (metadata_dir / "metadata.json").write_text("{}", encoding="utf-8")
        raise error_factory()

    with _patched_conversion_deps(), patch(
        "abogen.application.conversion_service.execute_conversion",
        side_effect=fake_execute,
    ):
        with pytest.raises((RuntimeError, ConversionCancelled)):
            run_conversion(request, _Events())

    assert unrelated.read_bytes() == b"unrelated user file"
    leftovers = [
        p
        for p in out_dir.rglob("*")
        if p.is_file() and p != unrelated
    ]
    assert leftovers == []


def test_finalize_failure_removes_audio_metadata_cover_sidecar_and_subtitles(
    tmp_path: Path,
) -> None:
    source = tmp_path / "book.txt"
    source.write_text("Chapter 1\nHello world.\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    unrelated = out_dir / "keep.txt"
    unrelated.write_text("keep me", encoding="utf-8")
    request = ConversionRequest(
        source_path=source,
        original_filename="book.txt",
        output_format=OutputFormat.WAV,
        subtitle=SubtitleConfig(
            mode=SubtitleMode.SENTENCE, format=SubtitleFormat.SRT
        ),
        save=SaveConfig(
            mode=SaveMode.CUSTOM_FOLDER,
            output_folder=out_dir,
            save_as_project=True,
        ),
        cover=CoverConfig(
            data=b"\x89PNG\r\n\x1a\n" + b"\x00" * 32, mime="image/png"
        ),
    )

    def fake_execute(*, plan, events, pipeline_provider, voice_resolver, tts_context):
        layout = plan.output_layout
        audio = Path(layout.merged_path)
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(b"partial audio")
        subtitle = audio.with_suffix(".srt")
        subtitle.write_text("partial subtitle", encoding="utf-8")
        from abogen.application.conversion_result import ConversionResult

        return ConversionResult(
            audio_path=audio,
            subtitle_paths=[subtitle],
            metadata={"title": "Book"},
        )

    def fail_hooks(*args, **kwargs):
        raise RuntimeError("post-conversion hook failed")

    with _patched_conversion_deps(), patch(
        "abogen.application.conversion_service.execute_conversion",
        side_effect=fake_execute,
    ), patch(
        "abogen.application.integration_hooks.PostConversionHooks.run",
        side_effect=fail_hooks,
    ):
        with pytest.raises(RuntimeError, match="post-conversion hook failed"):
            run_conversion(request, _Events())

    assert unrelated.read_text(encoding="utf-8") == "keep me"
    leftovers = [
        p for p in out_dir.rglob("*") if p.is_file() and p != unrelated
    ]
    assert leftovers == []


@pytest.mark.parametrize("failure", [RuntimeError("disk full"), ConversionCancelled("cancelled")])
def test_subtitle_executor_failure_cleans_audio_and_subtitles(
    tmp_path: Path, failure: BaseException
) -> None:
    from abogen.domain.audio_sink import AudioSink
    from abogen.application import subtitle_executor

    srt_path = tmp_path / "sample.srt"
    srt_path.write_text(
        "1\n00:00:00,000 --> 00:00:00,500\nHello world.\n", encoding="utf-8"
    )
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    unrelated = out_dir / "keep.srt"
    unrelated.write_text("keep", encoding="utf-8")
    request = ConversionRequest(
        source_path=srt_path,
        original_filename="sample.srt",
        output_format=OutputFormat.WAV,
        subtitle=SubtitleConfig(
            mode=SubtitleMode.SENTENCE, format=SubtitleFormat.SRT
        ),
        save=SaveConfig(mode=SaveMode.CUSTOM_FOLDER, output_folder=out_dir),
        subtitle_input=SubtitleInputConfig(is_timestamp_text=False),
    )

    real_open_sink = subtitle_executor.open_audio_sink

    def failing_open_sink(path, fmt, **kwargs):
        sink = real_open_sink(path, fmt, **kwargs)

        def bad_write(data):
            sink.write(data)
            raise failure

        return AudioSink(write=bad_write, close=sink.close, abort=sink.abort)

    with _patched_conversion_deps(), patch.object(
        subtitle_executor, "open_audio_sink", side_effect=failing_open_sink
    ):
        with pytest.raises(type(failure)):
            run_conversion(request, _Events())
    assert unrelated.read_text(encoding="utf-8") == "keep"
    assert [p for p in out_dir.iterdir() if p != unrelated] == []
