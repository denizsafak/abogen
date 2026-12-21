"""Shared TTS emission pipeline.

Provides the core TTS emission loop used by both WebUI and PyQt conversion runners.
The caller handles audio I/O, progress reporting, and subtitle writing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from abogen.domain.enums import Language, SubtitleMode
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import numpy as np

from abogen.domain.audio_helpers import to_float32
from abogen.domain.normalization import prepare_text_for_tts
from abogen.domain.tokens import FakeToken
from abogen.domain.audio_buffer import SAMPLE_RATE, resample_audio_array

logger = logging.getLogger(__name__)

# Languages where spaCy is used for pre-TTS segmentation
# English ("a", "b") is excluded - spaCy only used for post-TTS subtitles
_SPACY_EXCLUDED_LANGS = {Language.EN_US, Language.EN_GB}

# CJK languages - different spacing pattern
_CJK_LANGS = {Language.ZH, Language.JA}


def spacy_pre_tts_segmentation(
    text: str,
    lang_code: Any,
    subtitle_mode: Any,
    *,
    is_subtitle_input: bool = False,
    use_spacy_segmentation: bool = True,
    log_callback: Optional[Callable[[str], None]] = None,
) -> Tuple[List[str], str]:
    """Segment text using spaCy before TTS, with split_pattern override.

    For non-English languages, spaCy sentence segmentation produces better
    sentence boundaries than regex. This function:
    1. Checks if spaCy should be used (toggle on, not disabled mode, not subtitle input)
    2. For non-English: runs spaCy segmentation, computes split_pattern override
    3. For English: returns single segment with default pattern (spaCy only for subtitles)
    4. If spaCy fails: falls back to default pattern

    Args:
        text: Text to segment.
        lang_code: Language code (Language enum or string like "a", "de", "fr").
        subtitle_mode: SubtitleMode enum or string.
        is_subtitle_input: True if source is .srt/.ass/.vtt file.
        use_spacy_segmentation: User toggle for spaCy segmentation.
        log_callback: Optional logging function.

    Returns:
        Tuple of (text_segments, active_split_pattern).
        text_segments is a list of sentences (always at least one element).
        active_split_pattern is the regex to use for TTS backend splitting.
    """
    from abogen.domain.split_pattern import get_split_pattern

    def _log(msg: str) -> None:
        if log_callback:
            log_callback(msg)

    # Normalize language
    lang_enum = _to_language_enum(lang_code)

    # Default split pattern
    default_split = get_split_pattern(lang_code, subtitle_mode)

    # Check conditions
    if not use_spacy_segmentation:
        return [text], default_split

    subtitle_mode_str = _to_subtitle_mode_str(subtitle_mode)
    if subtitle_mode_str in ("Disabled", "Line"):
        return [text], default_split

    if is_subtitle_input:
        return [text], default_split

    # English: spaCy only for post-TTS subtitles, not pre-TTS
    if lang_enum in _SPACY_EXCLUDED_LANGS:
        return [text], default_split

    # Non-English: run spaCy pre-TTS segmentation
    from abogen.domain.normalization.spacy_utils import segment_sentences

    _log("Using spaCy for sentence segmentation (pre-TTS)...")
    spacy_sentences = segment_sentences(text, lang_code, log_callback=log_callback)

    if not spacy_sentences:
        _log("spaCy: Fallback to default segmentation...")
        return [text], default_split

    _log(f"spaCy: Text segmented into {len(spacy_sentences)} sentences...")

    # spaCy already split at sentence boundaries; the engine only needs to
    # split on newlines. Commas are never used in the engine split pattern
    # for non-English (Sentence + Comma splits at commas only at subtitle
    # time, like English).
    active_split = "\n"

    return spacy_sentences, active_split


def _to_language_enum(lang_code: Any) -> Language:
    """Convert lang_code to Language enum (ISO code or Language enum)."""
    if isinstance(lang_code, Language):
        return lang_code
    try:
        return Language.from_str(str(lang_code))
    except ValueError:
        return Language.EN_US


def _to_subtitle_mode_str(subtitle_mode: Any) -> str:
    """Convert subtitle_mode to string."""
    if isinstance(subtitle_mode, SubtitleMode):
        return subtitle_mode.value
    return str(subtitle_mode)


@dataclass
class SegmentResult:
    """One TTS segment emitted by the pipeline."""
    graphemes: str
    audio: np.ndarray
    duration: float
    chunk_start: float
    tokens: List[Dict[str, Any]] = field(default_factory=list)


def tts_segments(
    text: str,
    *,
    backend: Any,
    voice: Any,
    speed: float,
    split_pattern: str,
    current_time: float = 0.0,
    total_steps: Optional[int] = None,
    target_sample_rate: Optional[int] = None,
    align_words: bool = False,
) -> Iterator[SegmentResult]:
    """Invoke TTS backend on (already normalized) text and yield SegmentResults.

    Use this when you've already normalized the text yourself (e.g. after
    spaCy sentence segmentation). For raw text, use emit_text_segments() instead.

    Args:
        text: Already-normalized text to synthesize.
        backend: TTS pipeline callable.
        voice: Resolved voice.
        speed: TTS speed multiplier.
        split_pattern: Regex pattern for sentence splitting.
        current_time: Current position in the audio timeline (seconds).
        total_steps: Inference quality steps (Supertonic only, ignored by Kokoro).

    Yields:
        SegmentResult for each non-empty TTS segment.
    """
    kwargs: dict[str, Any] = dict(
        voice=voice,
        speed=speed,
        split_pattern=split_pattern,
    )
    if total_steps is not None:
        kwargs["total_steps"] = total_steps
    if align_words:
        # Only pass the opt-in keyword to backends that accept **kwargs (the
        # unified audio.cpp Pipeline does); older test doubles do not.
        try:
            import inspect

            parameters = inspect.signature(backend).parameters
            accepts = "align_words" in parameters or any(
                p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()
            )
        except Exception:
            accepts = False
        if accepts:
            kwargs["align_words"] = True

    segment_iter = backend(text, **kwargs)

    chunk_start = current_time
    prev_tokens: Optional[List[Dict[str, Any]]] = None
    prev_was_fallback = True

    for segment in segment_iter:
        graphemes_raw = getattr(segment, "graphemes", "") or ""
        graphemes = graphemes_raw.strip()

        audio = to_float32(getattr(segment, "audio", None))
        if audio.size == 0:
            continue

        seg_rate = int(getattr(segment, "sample_rate", 0) or target_sample_rate or SAMPLE_RATE)
        effective_rate = int(target_sample_rate or seg_rate or SAMPLE_RATE)
        if seg_rate > 0 and effective_rate > 0 and seg_rate != effective_rate:
            audio = resample_audio_array(audio, seg_rate, effective_rate)
            if audio.size == 0:
                continue

        duration = len(audio) / float(effective_rate)

        tokens_list = getattr(segment, "tokens", [])
        was_fallback = False
        if not tokens_list and graphemes:
            tokens_list = [FakeToken(graphemes, 0, duration)]
            was_fallback = True

        tokens: List[Dict[str, Any]] = []
        raw_count = len(tokens_list)
        if raw_count > 0:
            # Estimate start/end times smoothly for tokens whose timings are None
            prev_end = 0.0
            for idx, tok in enumerate(tokens_list):
                raw_start = getattr(tok, "start_ts", None)
                raw_end = getattr(tok, "end_ts", None)
                rel_start = float(raw_start) if raw_start is not None else prev_end
                if raw_end is not None:
                    rel_end = max(rel_start, float(raw_end))
                else:
                    # Look ahead to next known start_ts, or interpolate across remaining duration
                    remaining_tokens = max(1, raw_count - idx)
                    next_known_start = next(
                        (
                            float(getattr(nxt, "start_ts", 0.0))
                            for nxt in tokens_list[idx + 1 :]
                            if getattr(nxt, "start_ts", None) is not None
                        ),
                        None,
                    )
                    if next_known_start is not None and next_known_start >= rel_start:
                        rel_end = next_known_start
                    else:
                        rel_end = min(
                            duration,
                            rel_start + max(0.0, duration - rel_start) / remaining_tokens,
                        )
                prev_end = rel_end
                tokens.append(
                    {
                        "start": chunk_start + rel_start,
                        "end": chunk_start + rel_end,
                        "text": tok.text,
                        "whitespace": tok.whitespace,
                    }
                )

        # When the engine splits text on a punctuation pattern, the
        # whitespace between segments is consumed by the split. Restore a
        # trailing space on the boundary token of the previous segment so
        # subtitle processing sees the original spacing (only for real
        # per-word tokens; FakeToken fallbacks split via their own logic).
        if (
            not prev_was_fallback
            and prev_tokens
            and not prev_tokens[-1].get("whitespace")
        ):
            prev_tokens[-1]["whitespace"] = " "

        yield SegmentResult(
            graphemes=graphemes,
            audio=audio,
            duration=duration,
            chunk_start=chunk_start,
            tokens=tokens,
        )

        prev_tokens = tokens
        prev_was_fallback = was_fallback
        chunk_start += duration


def emit_text_segments(
    text: str,
    *,
    backend: Any,
    voice: Any,
    speed: float,
    split_pattern: str,
    current_time: float = 0.0,
    total_steps: Optional[int] = None,
    target_sample_rate: Optional[int] = None,
    align_words: bool = False,
    # normalization
    heteronym_rules: Any = None,
    pronunciation_rules: Any = None,
    normalization_overrides: Any = None,
    usage_counter: Optional[Dict[str, int]] = None,
) -> Iterator[SegmentResult]:
    """Normalize text and yield SegmentResults from the TTS backend.

    This is the innermost TTS emission loop shared by both UIs. It handles:
    1. Text normalization (heteronym + pronunciation rules)
    2. TTS backend invocation
    3. Segment iteration with token extraction

    The caller is responsible for:
    - Writing audio to sinks
    - Accumulating tokens for subtitle processing
    - Progress tracking and cancellation
    - Error handling

    Args:
        text: Raw text to synthesize.
        backend: TTS pipeline callable (kokoro or supertonic).
        voice: Resolved voice for TTS.
        speed: TTS speed multiplier.
        split_pattern: Regex pattern for sentence splitting.
        current_time: Current position in the audio timeline (seconds).
        heteronym_rules: Compiled heteronym rules.
        pronunciation_rules: Compiled pronunciation rules.
        normalization_overrides: User normalization overrides.
        usage_counter: Counter for normalization statistics.

    Yields:
        SegmentResult for each non-empty TTS segment.
    """
    source_text = str(text or "")
    normalized = prepare_text_for_tts(
        source_text,
        heteronym_rules=heteronym_rules,
        pronunciation_rules=pronunciation_rules,
        normalization_overrides=normalization_overrides,
        usage_counter=usage_counter,
    )

    yield from tts_segments(
        normalized,
        backend=backend,
        voice=voice,
        speed=speed,
        split_pattern=split_pattern,
        current_time=current_time,
        total_steps=total_steps,
        target_sample_rate=target_sample_rate,
        align_words=align_words,
    )


def emit_text_to_sinks(
    text: str,
    *,
    backend: Any,
    voice: Any,
    speed: float,
    split_pattern: str,
    current_time: float = 0.0,
    # sinks
    audio_sink: Any = None,
    chapter_sink: Any = None,
    # subtitle
    subtitle_writer: Any = None,
    subtitle_mode: str = "Disabled",
    subtitle_lang: Language = Language.EN_US,
    max_subtitle_words: int = 50,
    use_spacy_segmentation: bool = True,
    # normalization
    heteronym_rules: Any = None,
    pronunciation_rules: Any = None,
    normalization_overrides: Any = None,
    usage_counter: Optional[Dict[str, int]] = None,
) -> tuple[int, float, List[Dict[str, Any]]]:
    """Emit TTS audio for text, writing to sinks and collecting subtitle tokens.

    Convenience wrapper around emit_text_segments() that handles audio writing
    and token accumulation. Returns stats for the caller to update progress.

    Returns:
        Tuple of (segments_emitted, new_current_time, accumulated_tokens).
    """
    from abogen.domain.subtitle_generation import process_subtitle_tokens

    segments_emitted = 0
    accumulated_tokens: List[Dict[str, Any]] = []

    for seg in emit_text_segments(
        text,
        backend=backend,
        voice=voice,
        speed=speed,
        split_pattern=split_pattern,
        current_time=current_time,
        heteronym_rules=heteronym_rules,
        pronunciation_rules=pronunciation_rules,
        normalization_overrides=normalization_overrides,
        usage_counter=usage_counter,
    ):
        segments_emitted += 1

        # Write audio
        if chapter_sink:
            chapter_sink.write(seg.audio)
        if audio_sink:
            audio_sink.write(seg.audio)

        # Collect tokens
        accumulated_tokens.extend(seg.tokens)

    # Flush subtitle tokens
    if subtitle_writer and accumulated_tokens:
        _use_spacy = subtitle_mode not in (SubtitleMode.DISABLED, SubtitleMode.LINE)
        new_entries: List[tuple] = []
        process_subtitle_tokens(
            accumulated_tokens,
            new_entries,
            max_subtitle_words,
            subtitle_mode,
            subtitle_lang,
            use_spacy_segmentation=_use_spacy,
            fallback_end_time=current_time + sum(t["end"] - t["start"] for t in accumulated_tokens if accumulated_tokens),
        )
        for start, end, text_entry in new_entries:
            subtitle_writer.write_entry(start=start, end=end, text=text_entry)

    new_time = current_time
    if accumulated_tokens:
        new_time = max(t["end"] for t in accumulated_tokens)

    return segments_emitted, new_time, accumulated_tokens
