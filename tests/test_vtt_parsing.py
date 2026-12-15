"""Tests for parse_vtt_file STYLE/NOTE block handling."""

from __future__ import annotations

from abogen.subtitle_utils import parse_vtt_file


def _parse(tmp_path, content: str):
    path = tmp_path / "captions.vtt"
    path.write_text(content, encoding="utf-8", newline="")
    return parse_vtt_file(str(path))


def test_cue_text_ending_in_note_keeps_following_lines(tmp_path):
    # Upper-case captions such as "PLEASE TAKE NOTE" end a line with "NOTE";
    # the unanchored NOTE pattern used to delete everything after it.
    content = (
        "WEBVTT\n\n"
        "00:00:01.000 --> 00:00:03.000\n"
        "PLEASE TAKE NOTE\n"
        "OF THE FOLLOWING\n\n"
        "00:00:04.000 --> 00:00:05.000\n"
        "Hello\n"
    )
    assert _parse(tmp_path, content) == [
        (1.0, 3.0, "PLEASE TAKE NOTE\nOF THE FOLLOWING"),
        (4.0, 5.0, "Hello"),
    ]


def test_cue_text_ending_in_style_keeps_following_lines(tmp_path):
    content = "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\nTHE NEW LIFESTYLE\nIS HERE\n"
    assert _parse(tmp_path, content) == [(1.0, 3.0, "THE NEW LIFESTYLE\nIS HERE")]


def test_note_and_style_blocks_are_still_removed(tmp_path):
    content = (
        "WEBVTT\n\n"
        "STYLE\n::cue { color: red }\n\n"
        "NOTE\nreviewed by the editor\n\n"
        "00:00:04.000 --> 00:00:05.000\n"
        "Hello\n"
    )
    assert _parse(tmp_path, content) == [(4.0, 5.0, "Hello")]


def test_cue_line_that_is_exactly_note_keeps_following_lines(tmp_path):
    # A NOTE block starts only after a blank line; inside a cue the word is text.
    content = (
        "WEBVTT\n\n"
        "00:00:01.000 --> 00:00:03.000\n"
        "NOTE\n"
        "the next line\n"
    )
    cues = _parse(tmp_path, content)
    assert "the next line" in " ".join(str(c) for c in cues)
