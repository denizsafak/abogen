"""Unified subtitle-to-audio executor.

Replaces the PyQt-only ``_process_subtitle_file`` path so both desktop and
web/CLI modes can convert ``.srt``, ``.ass``, ``.vtt``, and timestamp text
inputs via ``ConversionService.run()``.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Optional

from abogen.application.conversion_ports import (
    ConversionCancelled,
    ConversionEvents,
    PipelineProvider,
    VoiceResolver,
    check_conversion_control,
)
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.output_layout_service import resolve_merged_path, resolve_output_layout
from abogen.domain.audio_buffer import SAMPLE_RATE
from abogen.domain.audio_helpers import to_float32
from abogen.domain.audio_sink import open_audio_sink
from abogen.domain.config_types import SubtitleConfig
from abogen.domain.enums import SubtitleMode
from abogen.domain.subtitle_processor import parse_subtitle_file, process_subtitle_entries
from abogen.infrastructure.subtitle_writer import make_subtitle_writer


def execute_subtitle_conversion(
    request: ConversionRequest,
    events: ConversionEvents,
    pipeline_provider: PipelineProvider,
    voice_resolver: VoiceResolver,
) -> ConversionResult:
    """Execute a subtitle or timestamp-text conversion request."""
    if request.subtitle_input is None:
        raise ValueError("execute_subtitle_conversion requires subtitle_input config")

    sub_input = request.subtitle_input
    temp_source_path: Optional[Path] = None

    if request.source_path and request.source_path.exists():
        effective_path = request.source_path
    elif request.direct_text:
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".txt",
            encoding="utf-8",
            delete=False,
        ) as tmp:
            tmp.write(request.direct_text)
            temp_source_path = Path(tmp.name)
        effective_path = temp_source_path
    else:
        raise ValueError("No subtitle source file or direct text provided")

    try:
        subtitles = parse_subtitle_file(
            str(effective_path),
            is_timestamp_text=sub_input.is_timestamp_text,
        )
    finally:
        if temp_source_path is not None:
            try:
                temp_source_path.unlink(missing_ok=True)
            except OSError:
                pass

    if not subtitles:
        raise ValueError("No valid subtitle entries found.")

    events.log(f"Found {len(subtitles)} subtitle entries")
    check_conversion_control(events)

    output_layout = resolve_output_layout(request)
    merged_path = resolve_merged_path(output_layout, request)
    merged_path.parent.mkdir(parents=True, exist_ok=True)
    merged_existed = merged_path.exists()
    created_subtitle_paths: list[Path] = []
    subtitle_writer = None

    try:
        resolved_voice = voice_resolver.resolve(request.voice or "M1")
        backend = pipeline_provider.get(
            resolved_voice.provider,
            request.language,
            request.use_gpu,
        )
        effective_speed = resolved_voice.speed or request.speed
        from abogen.domain.gguf_registry import sample_rate_for_engine

        output_sample_rate = sample_rate_for_engine(resolved_voice.provider) or SAMPLE_RATE

        def _is_cancelled() -> bool:
            try:
                events.check_cancelled()
                return False
            except ConversionCancelled:
                return True

        def _on_progress(pct: int, etr: str) -> None:
            events.progress(pct, etr)
            check_conversion_control(events)

        logging.info(
            "[subtitle-executor] Starting: entries=%d gaps=%s speed_method=%s timestamp_text=%s",
            len(subtitles),
            sub_input.use_silent_gaps,
            sub_input.subtitle_speed_method,
            sub_input.is_timestamp_text,
        )

        audio_buffer = process_subtitle_entries(
            subtitles,
            backend=backend,
            voice=resolved_voice.voice,
            speed=effective_speed,
            cancel_check=_is_cancelled,
            log_callback=lambda msg: events.log(msg),
            progress_callback=_on_progress,
            replace_newlines=request.replace_single_newlines,
            use_gaps=sub_input.use_silent_gaps,
            is_timestamp_text=sub_input.is_timestamp_text,
            subtitle_speed_method=sub_input.subtitle_speed_method,
            sample_rate=output_sample_rate,
        )

        check_conversion_control(events)

        metadata = dict(request.metadata_tags) if request.metadata_tags else None
        events.log("Finalizing audio...")
        with open_audio_sink(
            merged_path,
            request.output_format,
            metadata=metadata,
            cancel_check=events.check_cancelled,
            sample_rate=output_sample_rate,
        ) as audio_sink:
            audio_sink.write(to_float32(audio_buffer))

        result = ConversionResult(
            audio_path=merged_path,
            metadata=dict(request.metadata_tags),
            total_chapters=1,
            total_segments=len(subtitles),
            total_characters=sum(len(text) for _, _, text in subtitles),
            project_root=output_layout.project_root,
        )

        effective_sub_mode = (
            request.subtitle.mode
            if request.subtitle.mode != SubtitleMode.DISABLED
            else SubtitleMode.SENTENCE
        )
        sub_config = SubtitleConfig(
            mode=effective_sub_mode,
            format=request.subtitle.format,
            max_words=request.subtitle.max_words,
        )
        subtitle_writer = make_subtitle_writer(merged_path, sub_config)
        if subtitle_writer is not None:
            if not subtitle_writer.path.exists():
                created_subtitle_paths.append(subtitle_writer.path)
            total_duration = len(audio_buffer) / float(output_sample_rate)
            fmt_str = (
                sub_config.format.value
                if hasattr(sub_config.format, "value")
                else str(sub_config.format)
            )
            is_ass = "ass" in fmt_str.lower()

            with subtitle_writer:
                for idx, (start_time, end_time, text) in enumerate(subtitles):
                    processed_text = (
                        text.replace("\n", " ") if request.replace_single_newlines else text
                    )
                    display_text = (
                        processed_text if is_ass else processed_text.replace("\n", "\\N")
                    )
                    resolved_end = end_time
                    if resolved_end is None:
                        if idx + 1 < len(subtitles):
                            resolved_end = max(start_time + 0.1, subtitles[idx + 1][0])
                        else:
                            resolved_end = max(start_time + 0.1, total_duration)
                    subtitle_writer.write_entry(start_time, resolved_end, display_text)

            result.subtitle_paths.append(subtitle_writer.path)

        events.progress(100, "00:00:00")
        return result
    except BaseException:
        if subtitle_writer is not None:
            try:
                subtitle_writer.close()
            except Exception:
                pass
        for path in created_subtitle_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        if not merged_existed:
            try:
                merged_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise
