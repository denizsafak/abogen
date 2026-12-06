"""PyQt adapter: ConversionThread -> ConversionRequest.

Converts a PyQt ConversionThread into a ConversionRequest that the application layer can process.
This adapter is the bridge between the PyQt layer and the application/domain layer.

The adapter is responsible for:
- Mapping ConversionThread fields to ConversionRequest fields
- Handling UI-specific state (signals, dialogs, cancellation)
- Providing PipelineProvider and VoiceResolver implementations

Subtitle file/timestamp special paths remain in ConversionThread.run() early return.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from abogen.application.conversion_config import (
    ChapterChunkConfig,
    CoverConfig,
    Epub3ExportConfig,
    PronunciationConfig,
    SaveConfig,
    SubtitleConfig,
    SubtitleInputConfig,
    WordSubstitutionConfig,
)
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_ports import ConversionCancelled, ResolvedVoice
from abogen.domain.enums import OutputFormat, SaveMode, SubtitleFormat, SubtitleMode
from abogen.domain.settings_core import normalize_save_mode


def _parse_subtitle_mode(value: Any) -> SubtitleMode:
    if isinstance(value, SubtitleMode):
        return value
    try:
        return SubtitleMode.from_str(str(value or "Disabled"))
    except ValueError:
        return SubtitleMode.DISABLED


def _parse_subtitle_format(value: Any) -> SubtitleFormat:
    if isinstance(value, SubtitleFormat):
        return value
    try:
        return SubtitleFormat.from_str(str(value or "srt"))
    except ValueError:
        return SubtitleFormat.SRT


def _parse_output_format(value: Any) -> OutputFormat:
    if isinstance(value, OutputFormat):
        return value
    try:
        return OutputFormat.from_str(str(value or "wav"))
    except ValueError:
        return OutputFormat.WAV


def _parse_save_mode(value: Any) -> SaveMode:
    if isinstance(value, SaveMode):
        return value
    candidate = str(value or "").strip()
    try:
        return SaveMode(candidate.lower())
    except ValueError:
        normalized = normalize_save_mode(candidate, SaveMode.SAVE_NEXT_TO_INPUT.value)
        try:
            return SaveMode(normalized)
        except ValueError:
            return SaveMode.SAVE_NEXT_TO_INPUT


def build_conversion_request_from_thread(thread: Any) -> ConversionRequest:
    """Convert a PyQt ConversionThread into a ConversionRequest.

    This is the primary function that maps thread fields to ConversionRequest.
    All fields are copied — the request is independent of the thread.

    Args:
        thread: PyQt ConversionThread instance

    Returns:
        ConversionRequest with all thread data mapped
    """
    # Determine source path
    source_path = None
    is_direct_text = getattr(thread, "is_direct_text", False)
    if not is_direct_text and thread.file_name:
        source_path = Path(thread.file_name)

    # Determine original filename
    original_filename = ""
    if getattr(thread, "from_queue", False):
        base_path = getattr(thread, "save_base_path", None) or thread.file_name
    else:
        base_path = getattr(thread, "display_path", None) or thread.file_name

    if base_path:
        original_filename = os.path.basename(base_path)

    # Determine output folder
    output_folder = None
    if thread.output_folder:
        output_folder = Path(thread.output_folder)

    # Build pronunciation config
    pronunciation = PronunciationConfig()
    pron_overrides = getattr(thread, "pronunciation_overrides", []) or []
    manual_overrides = getattr(thread, "manual_overrides", []) or []
    heteronym_overrides = getattr(thread, "heteronym_overrides", []) or []
    norm_overrides = getattr(thread, "normalization_overrides", None)
    if pron_overrides or manual_overrides or heteronym_overrides or norm_overrides:
        pronunciation = PronunciationConfig(
            pronunciation_overrides=pron_overrides,
            manual_overrides=manual_overrides,
            heteronym_overrides=heteronym_overrides,
            normalization_overrides=norm_overrides,
        )

    # Build epub3 config
    epub3_export = None
    if getattr(thread, "generate_epub3", False):
        epub3_export = Epub3ExportConfig()

    # Build word substitution config
    word_substitution = None
    if getattr(thread, "word_substitutions_enabled", False):
        word_substitution = WordSubstitutionConfig(
            substitutions_list=getattr(thread, "word_substitutions_list", "") or "",
            case_sensitive=bool(getattr(thread, "case_sensitive_substitutions", False)),
            replace_caps=bool(getattr(thread, "replace_all_caps", False)),
            replace_numerals=bool(getattr(thread, "replace_numerals", False)),
            fix_punctuation=bool(getattr(thread, "fix_nonstandard_punctuation", False)),
        )

    # Build subtitle input config if source is a subtitle file or timestamp text
    subtitle_input = None
    is_timestamp_text = bool(getattr(thread, "is_timestamp_text", False))
    is_subtitle_file = bool(
        source_path and source_path.suffix.lower() in {".srt", ".ass", ".vtt"}
    )
    if is_subtitle_file or is_timestamp_text:
        subtitle_input = SubtitleInputConfig(
            is_timestamp_text=is_timestamp_text,
            use_silent_gaps=bool(getattr(thread, "use_silent_gaps", False)),
            subtitle_speed_method=str(getattr(thread, "subtitle_speed_method", "tts") or "tts"),
        )

    cover_path_raw = getattr(thread, "cover_image_path", None)
    cover_path = Path(cover_path_raw) if cover_path_raw else None

    return ConversionRequest(
        # Source
        source_path=source_path,
        direct_text=thread.file_name if is_direct_text else None,
        original_filename=original_filename,
        # TTS Settings
        language=thread.lang_code,
        tts_provider="kokoro",  # PyQt uses Kokoro by default
        voice=thread.voice,
        voice_profile=getattr(thread, "voice_profile", None),
        speed=thread.speed,
        use_gpu=thread.use_gpu,
        supertonic_total_steps=getattr(thread, "supertonic_total_steps", 5),
        # Output Format
        output_format=_parse_output_format(thread.output_format),
        # Timing
        silence_between_chapters=getattr(thread, "silence_duration", 2.0),
        chapter_intro_delay=getattr(thread, "chapter_intro_delay", 0.0),
        # Content Processing
        replace_single_newlines=getattr(thread, "replace_single_newlines", False),
        read_title_intro=getattr(thread, "read_title_intro", False),
        read_closing_outro=getattr(thread, "read_closing_outro", True),
        auto_prefix_chapter_titles=getattr(thread, "auto_prefix_chapter_titles", True),
        normalize_chapter_opening_caps=thread.normalize_chapter_opening_caps,
        # Metadata
        metadata_tags=getattr(thread, "metadata_tags", {}) or {},
        # Grouped configs
        subtitle=SubtitleConfig(
            mode=_parse_subtitle_mode(thread.subtitle_mode),
            format=_parse_subtitle_format(getattr(thread, "subtitle_format", "srt")),
            max_words=getattr(thread, "max_subtitle_words", 50),
        ),
        save=SaveConfig(
            mode=_parse_save_mode(thread.save_option),
            output_folder=output_folder,
            save_chapters_separately=getattr(thread, "save_chapters_separately", False),
            merge_chapters_at_end=getattr(thread, "merge_chapters_at_end", True),
            separate_chapters_format=_parse_output_format(
                getattr(thread, "separate_chapters_format", "wav")
            ),
            save_as_project=getattr(thread, "save_as_project", False),
        ),
        cover=CoverConfig(
            path=cover_path,
            mime=getattr(thread, "cover_image_mime", None),
        ),
        pronunciation=pronunciation,
        # Feature configs
        epub3_export=epub3_export,
        word_substitution=word_substitution,
        subtitle_input=subtitle_input,
        chapter_chunk=ChapterChunkConfig(),  # PyQt doesn't use chapter overrides from GUI
    )


class PyQtEvents:
    """PyQt implementation of ConversionEvents protocol.

    Wraps a ConversionThread to provide logging, progress, and cancellation.
    """

    def __init__(self, thread: Any):
        self._thread = thread

    def log(self, message: str, level: str = "info") -> None:
        """Log a message via signal."""
        self._thread.log_updated.emit((message, _level_to_color(level)))

    def progress(self, pct: int, etr: str) -> None:
        """Update progress via signal."""
        self._thread.progress_updated.emit(pct, etr)

    def check_cancelled(self) -> None:
        """Check if conversion was cancelled.

        Raises:
            ConversionCancelled: If cancellation was requested
        """
        if self._thread.cancel_requested:
            raise ConversionCancelled("Conversion cancelled by user")


class PyQtPipelineProvider:
    """PyQt implementation of PipelineProvider protocol.

    Wraps the existing backend from ConversionThread.
    """

    def __init__(self, backend: Any):
        self._backend = backend

    def get(self, provider: str, language: str, use_gpu: bool) -> Any:
        """Get a TTS backend instance.

        For PyQt, this returns the pre-initialized backend.
        """
        return self._backend

    def dispose_all(self) -> None:
        """Dispose all backend resources."""
        pass  # PyQt manages backend lifecycle in thread


class PyQtVoiceResolver:
    """PyQt implementation of VoiceResolver protocol.

    Wraps load_voice_cached from the ConversionThread.
    """

    def __init__(self, thread: Any):
        self._thread = thread

    def resolve(self, voice_spec: str) -> ResolvedVoice:
        """Resolve a voice spec into a loaded voice."""
        from abogen.domain.voice_resolution import resolve_fallback_voice_spec

        # Use thread's load_voice_cached method
        loaded_voice = self._thread.load_voice_cached(voice_spec, self._thread.backend)

        return ResolvedVoice(
            provider="kokoro",
            resolved_spec=voice_spec,
            voice=loaded_voice,
            speed=self._thread.speed,
            supertonic_steps=getattr(self._thread, "supertonic_total_steps", 5),
        )


def _level_to_color(level: str) -> str:
    """Map log level to PyQt color string."""
    colors = {
        "info": "grey",
        "warning": "orange",
        "error": "red",
        "debug": "grey",
    }
    return colors.get(level, "grey")
