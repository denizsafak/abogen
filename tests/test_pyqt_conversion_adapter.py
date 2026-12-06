"""Tests for abogen.pyqt.conversion_adapter.build_conversion_request_from_thread."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from abogen.domain.enums import Language, OutputFormat, SaveMode, SubtitleFormat, SubtitleMode
from abogen.pyqt.conversion_adapter import build_conversion_request_from_thread


def test_build_conversion_request_from_thread_maps_nested_configs(tmp_path: Path) -> None:
    srt_file = tmp_path / "subs.srt"
    srt_file.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")

    thread = SimpleNamespace(
        file_name=str(srt_file),
        is_direct_text=False,
        from_queue=False,
        display_path=str(srt_file),
        output_folder=str(tmp_path),
        lang_code="en-GB",
        voice="af_heart",
        voice_profile=None,
        speed=1.25,
        use_gpu=False,
        supertonic_total_steps=7,
        output_format="mp3",
        subtitle_mode="Sentence",
        subtitle_format="vtt",
        max_subtitle_words=25,
        save_option="Choose output folder",
        save_chapters_separately=True,
        merge_chapters_at_end=False,
        separate_chapters_format="flac",
        save_as_project=True,
        silence_duration=1.5,
        chapter_intro_delay=0.25,
        replace_single_newlines=True,
        read_title_intro=True,
        read_closing_outro=False,
        auto_prefix_chapter_titles=False,
        normalize_chapter_opening_caps=True,
        metadata_tags={"title": "Test"},
        cover_image_path=str(tmp_path / "cover.png"),
        cover_image_mime="image/png",
        generate_epub3=True,
        word_substitutions_enabled=True,
        word_substitutions_list="foo=bar",
        case_sensitive_substitutions=True,
        replace_all_caps=True,
        replace_numerals=True,
        fix_nonstandard_punctuation=True,
        is_timestamp_text=False,
        use_silent_gaps=True,
        subtitle_speed_method="ffmpeg",
    )

    req = build_conversion_request_from_thread(thread)

    assert req.source_path == srt_file
    assert req.original_filename == "subs.srt"
    assert req.language == Language.EN_GB
    assert req.output_format == OutputFormat.MP3
    assert req.subtitle.mode == SubtitleMode.SENTENCE
    assert req.subtitle.format == SubtitleFormat.VTT
    assert req.subtitle.max_words == 25
    assert req.save.mode == SaveMode.CHOOSE_OUTPUT_FOLDER
    assert req.save.output_folder == tmp_path
    assert req.save.separate_chapters_format == OutputFormat.FLAC
    assert req.cover.path == tmp_path / "cover.png"
    assert req.cover.mime == "image/png"
    assert req.epub3_export is not None
    assert req.word_substitution is not None
    assert req.word_substitution.substitutions_list == "foo=bar"
    assert req.word_substitution.case_sensitive is True
    assert req.subtitle_input is not None
    assert req.subtitle_input.use_silent_gaps is True
    assert req.subtitle_input.subtitle_speed_method == "ffmpeg"
