from pathlib import Path

from abogen.debug_tts_samples import (
    DEBUG_TTS_SAMPLES,
    MARKER_PREFIX,
    MARKER_SUFFIX,
    iter_expected_codes,
)
from abogen.domain.settings_core import settings_defaults
from abogen.kokoro_text_normalization import HAS_NUM2WORDS, normalize_for_pipeline
from abogen.normalization_settings import build_apostrophe_config
from abogen.text_extractor import extract_from_path


def test_debug_epub_contains_all_codes():
    epub_path = Path("tests/fixtures/abogen_debug_tts_samples.epub")
    assert epub_path.exists()

    extraction = extract_from_path(epub_path)
    combined = extraction.combined_text or "\n\n".join(
        (c.text or "") for c in extraction.chapters
    )

    for code in iter_expected_codes():
        marker = f"{MARKER_PREFIX}{code}{MARKER_SUFFIX}"
        assert marker in combined


def test_debug_samples_normalize_smoke():
    settings = settings_defaults()
    apostrophe = build_apostrophe_config(settings=settings)
    runtime = dict(settings)

    normalized = {
        sample.code: normalize_for_pipeline(
            sample.text, config=apostrophe, settings=runtime
        )
        for sample in DEBUG_TTS_SAMPLES
    }

    # Contractions should expand under defaults.
    assert "it is" in normalized["APOS_001"].lower()

    # Titles should expand.
    assert "doctor" in normalized["TITLE_001"].lower()

    # Footnotes should be removed.
    assert "[1]" not in normalized["FOOT_001"]

    # Terminal punctuation should be added.
    assert normalized["PUNC_001"].strip()[-1] in {".", "!", "?"}

    if HAS_NUM2WORDS:
        # Currency and numbers should expand to words when num2words is available.
        assert "dollar" in normalized["CUR_001"].lower()
        assert "thousand" in normalized["NUM_001"].lower()


def test_debug_samples_have_minimum_per_category():
    prefixes = {
        "APOS": 5,
        "POS": 5,
        "NUM": 5,
        "YEAR": 5,
        "DATE": 5,
        "CUR": 5,
        "TITLE": 5,
        "PUNC": 5,
        "QUOTE": 5,
        "FOOT": 5,
    }

    counts = {prefix: 0 for prefix in prefixes}
    for sample in DEBUG_TTS_SAMPLES:
        prefix = sample.code.split("_", 1)[0]
        if prefix in counts:
            counts[prefix] += 1

    for prefix, minimum in prefixes.items():
        assert counts[prefix] >= minimum
