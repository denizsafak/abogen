import pytest

from abogen.kokoro_text_normalization import (
    ApostropheConfig,
    _normalize_grouped_numbers,
    normalize_for_pipeline,
)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("at 9:05", "at nine oh five"),
        ("at 09:05", "at nine oh five"),
        ("at 00:05", "at zero oh five"),
        ("at 10:00", "at ten o'clock"),
        ("at 17:00", "at seventeen hundred"),
        ("at 10:00 pm", "at ten pm"),
        ("from 9:00-10:00", "from nine o'clock to ten o'clock"),
        ("from 9:00 am - 10:05 am", "from nine am to ten oh five am"),
    ],
)
def test_times_with_leading_zero_minutes(text, expected):
    assert _normalize_grouped_numbers(text, ApostropheConfig()) == expected


@pytest.mark.parametrize("text", ["lap 1:02:03", "score 3:0", "page 4:05.5"])
def test_durations_and_non_times_are_not_read_as_clock_times(text):
    result = _normalize_grouped_numbers(text, ApostropheConfig())
    assert " oh " not in result
    assert "o'clock" not in result


def test_pipeline_reads_times_from_prose():
    settings = {"normalization_apostrophe_mode": "spacy"}
    result = normalize_for_pipeline(
        "The 7:00 a.m. train left at 9:05.", settings=settings
    )
    assert result == "The seven am. train left at nine oh five."


def test_times_are_left_alone_when_number_conversion_is_off():
    cfg = ApostropheConfig(convert_numbers=False)
    assert _normalize_grouped_numbers("at 9:05", cfg) == "at 9:05"
