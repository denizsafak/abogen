"""Pure-domain parser for SRT, WebVTT, and ASS subtitle files.

Produces normalized cue entries (and optional word-level karaoke timings for
ASS ``{\\kf...}`` / ``{\\k...}`` subtitles) so the Web Reader can display clean
interactive prose synced to audio playback. The same parsing core also backs
the audio/TTS subtitle entry reader used by ``subtitle_utils``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

_SRT_TIME_RE = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})")
_VTT_TIME_RE = re.compile(r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{1,3})")
_ASS_TIME_RE = re.compile(r"(\d+):(\d{2}):(\d{2})\.(\d{2})")
_ASS_KARAOKE_RE = re.compile(r"\{[^}]*\\(?:kf|ko|K|k)(\d+)[^}]*\}([^\{]*)")
_ASS_TAG_RE = re.compile(r"\{[^}]*\}")

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_PLAIN_VOICE_TAG_RE = re.compile(r"{[^}]+}")
_PLAIN_ASS_STYLING_RE = re.compile(r"\{[^}]+\}")
_PLAIN_ASS_NEWLINE_N_RE = re.compile(r"\\N")
_PLAIN_ASS_NEWLINE_LOWER_N_RE = re.compile(r"\\n")
_PLAIN_WEBVTT_HEADER_RE = re.compile(r"^WEBVTT.*?\n", re.MULTILINE)
_PLAIN_VTT_STYLE_RE = re.compile(r"STYLE\s*\n.*?(?=\n\n|$)", re.DOTALL)
_PLAIN_VTT_NOTE_RE = re.compile(r"NOTE\s*\n.*?(?=\n\n|$)", re.DOTALL)
_PLAIN_VTT_TIMESTAMP_RE = re.compile(r"([\d:.]+)\s*-->\s*([\d:.]+)")
_PLAIN_SRT_TIMESTAMP_RE = re.compile(
    r"(\d{2}:\d{2}:\d{2},\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2},\d{3})"
)


@dataclass
class _SubtitleCue:
    start: float
    end: float
    text: str
    words: Optional[List[Dict[str, Any]]] = None


def _parse_hms_ms(h: int, m: int, s: int, ms_str: str) -> float:
    ms_padded = ms_str.ljust(3, "0")[:3]
    return h * 3600.0 + m * 60.0 + s + int(ms_padded) / 1000.0


def _parse_srt_timestamp(raw: str) -> Optional[float]:
    m = _SRT_TIME_RE.search(raw.strip())
    if not m:
        return None
    return _parse_hms_ms(
        int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
    )


def _parse_vtt_timestamp(raw: str) -> Optional[float]:
    m = _VTT_TIME_RE.search(raw.strip())
    if not m:
        return None
    h = int(m.group(1)) if m.group(1) is not None else 0
    return _parse_hms_ms(h, int(m.group(2)), int(m.group(3)), m.group(4))


def _parse_ass_timestamp(raw: str) -> Optional[float]:
    m = _ASS_TIME_RE.search(raw.strip())
    if not m:
        return None
    return (
        int(m.group(1)) * 3600.0
        + int(m.group(2)) * 60.0
        + int(m.group(3))
        + int(m.group(4)) / 100.0
    )


def _parse_plain_srt_time(raw: str) -> float:
    h, m, s_ms = raw.split(":")
    s, ms = s_ms.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def _parse_plain_vtt_time(raw: str) -> float:
    parts = raw.split(":")
    if len(parts) == 3:
        h, m, s = parts
        s, ms = s.split(".")
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0
    if len(parts) == 2:
        m, s = parts
        s, ms = s.split(".")
        return int(m) * 60 + int(s) + int(ms) / 1000.0
    return 0


def _parse_plain_ass_time(raw: str) -> float:
    parts = raw.split(":")
    if len(parts) == 3:
        h, m, s = parts
        s_parts = s.split(".")
        seconds = float(s_parts[0])
        centiseconds = float(s_parts[1]) if len(s_parts) > 1 else 0
        return int(h) * 3600 + int(m) * 60 + seconds + centiseconds / 100.0
    return 0


_NOISE_GLYPHS_RE = re.compile(
    r"[\uE000-\uF8FF\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200d\ufeff]"
)
_BULLET_DOT_RE = re.compile(r"(?:^|\s)[•●▪◦■‣⁃]+\.?(?=\s|$)")
_ORPHAN_LEADING_DOT_RE = re.compile(r"^\s*\.(?=\s)")
_SPEAKABLE_TEXT_RE = re.compile(r"[^\W_]", flags=re.UNICODE)


def _clean_text(text: str) -> str:
    cleaned = text.replace("\\N", " ").replace("\\n", " ")
    cleaned = _HTML_TAG_RE.sub("", cleaned)
    cleaned = _NOISE_GLYPHS_RE.sub("", cleaned)
    cleaned = _BULLET_DOT_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = _ORPHAN_LEADING_DOT_RE.sub("", cleaned).strip()
    # Collapse double punctuation artifacts created by removed bullet glyphs (e.g. ": . Integrate").
    cleaned = re.sub(r"([:;,\-–—])\s+\.(?=\s)", r"\1", cleaned)
    if not _SPEAKABLE_TEXT_RE.search(cleaned):
        return ""
    return cleaned


def _default_marker_cleaner(text: str) -> str:
    return text.strip()


def _parse_srt_content(
    content: str,
    *,
    mode: str,
    clean_marker: Callable[[str], str],
) -> List[_SubtitleCue]:
    block_pattern = r"\n\s*\n" if mode == "plain" else r"\r?\n\s*\r?\n"
    cues: List[_SubtitleCue] = []
    for block in re.split(block_pattern, content.strip()):
        if mode == "plain":
            lines = block.strip().split("\n")
            if len(lines) < 3:
                continue
            timing_line = lines[1]
            text_lines = lines[2:]
        else:
            lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
            if not lines:
                continue
            timing_idx = 0
            if "-->" not in lines[0] and len(lines) > 1 and "-->" in lines[1]:
                timing_idx = 1
            if "-->" not in lines[timing_idx]:
                continue
            timing_line = lines[timing_idx]
            text_lines = lines[timing_idx + 1 :]

        if mode == "plain":
            try:
                match = _PLAIN_SRT_TIMESTAMP_RE.match(timing_line)
                if not match:
                    continue
                start = _parse_plain_srt_time(match.group(1))
                end = _parse_plain_srt_time(match.group(2))
                text = _HTML_TAG_RE.sub("", "\n".join(text_lines))
                text = clean_marker(text)
            except (ValueError, IndexError):
                continue
            if not text:
                continue
            cues.append(_SubtitleCue(start=start, end=end, text=text))
        else:
            left, _, right = timing_line.partition("-->")
            start = _parse_srt_timestamp(left)
            end = _parse_srt_timestamp(right)
            if start is None or end is None:
                continue
            text = _clean_text(" ".join(text_lines))
            if not text:
                continue
            cues.append(_SubtitleCue(start=start, end=end, text=text))
    return cues


def _parse_vtt_content(
    content: str,
    *,
    mode: str,
    clean_marker: Callable[[str], str],
) -> List[_SubtitleCue]:
    if mode == "plain":
        text_body = _PLAIN_WEBVTT_HEADER_RE.sub("", content)
        text_body = _PLAIN_VTT_STYLE_RE.sub("", text_body)
        text_body = _PLAIN_VTT_NOTE_RE.sub("", text_body)
    else:
        text_body = re.sub(
            r"^\ufeff?WEBVTT[^\r\n]*\r?\n",
            "",
            content.strip(),
            flags=re.IGNORECASE,
        )

    block_pattern = r"\n\s*\n" if mode == "plain" else r"\r?\n\s*\r?\n"
    cues: List[_SubtitleCue] = []
    for block in re.split(block_pattern, text_body.strip()):
        if not block.strip():
            continue
        if mode == "plain":
            lines = block.strip().split("\n")
            if len(lines) < 2:
                continue
            if "-->" in lines[0]:
                timing_line = lines[0]
                text_start_idx = 1
            elif len(lines) > 1 and "-->" in lines[1]:
                timing_line = lines[1]
                text_start_idx = 2
            else:
                continue
            text_lines = lines[text_start_idx:]
        else:
            lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
            if not lines or lines[0].startswith(("NOTE", "STYLE", "REGION")):
                continue
            timing_idx = 0
            if "-->" not in lines[0] and len(lines) > 1 and "-->" in lines[1]:
                timing_idx = 1
            if "-->" not in lines[timing_idx]:
                continue
            timing_line = lines[timing_idx]
            text_lines = lines[timing_idx + 1 :]

        if mode == "plain":
            try:
                match = _PLAIN_VTT_TIMESTAMP_RE.match(timing_line)
                if not match:
                    continue
                start = _parse_plain_vtt_time(match.group(1))
                end = _parse_plain_vtt_time(match.group(2))
                text = "\n".join(text_lines)
                text = _HTML_TAG_RE.sub("", text)
                text = _PLAIN_VOICE_TAG_RE.sub("", text)
                text = clean_marker(text)
            except (ValueError, IndexError, AttributeError):
                continue
            if not text:
                continue
            cues.append(_SubtitleCue(start=start, end=end, text=text))
        else:
            left, _, right = timing_line.partition("-->")
            start = _parse_vtt_timestamp(left)
            end = _parse_vtt_timestamp(
                right.split()[0] if right.strip() else right
            )
            if start is None or end is None:
                continue
            text = _clean_text(" ".join(text_lines))
            if not text:
                continue
            cues.append(_SubtitleCue(start=start, end=end, text=text))
    return cues


def _parse_ass_karaoke(
    raw_text: str, start: float, end: float
) -> tuple[str, Optional[List[Dict[str, Any]]]]:
    matches = list(_ASS_KARAOKE_RE.finditer(raw_text))
    if not matches:
        plain = _clean_text(_ASS_TAG_RE.sub("", raw_text))
        return plain, None

    words: List[Dict[str, Any]] = []
    cursor = start
    text_parts: List[str] = []
    for match in matches:
        centis = int(match.group(1))
        seg_text = match.group(2).replace("\\N", " ").replace("\\n", " ")
        seg_text_clean = _ASS_TAG_RE.sub("", seg_text)
        dur = centis / 100.0
        w_start = cursor
        w_end = min(end, cursor + dur) if end > start else cursor + dur
        cursor = w_end
        stripped = _NOISE_GLYPHS_RE.sub("", seg_text_clean).strip()
        if stripped and _SPEAKABLE_TEXT_RE.search(stripped):
            words.append(
                {
                    "text": stripped,
                    "start": round(w_start, 3),
                    "end": round(max(w_start, w_end), 3),
                }
            )
            text_parts.append(stripped)

    plain = _clean_text(_ASS_TAG_RE.sub("", raw_text))
    if not plain and text_parts:
        plain = " ".join(text_parts)
    return plain, (words if words else None)


def _parse_ass_content(
    content: str,
    *,
    mode: str,
    clean_marker: Callable[[str], str],
) -> List[_SubtitleCue]:
    cues: List[_SubtitleCue] = []
    in_events = mode != "plain"
    format_indices: Dict[str, int] = (
        {} if mode == "plain" else {"start": 1, "end": 2, "text": 9}
    )

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if mode == "plain":
            if line.startswith("[Events]"):
                in_events = True
                continue
            if line.startswith("[") and in_events:
                break
            if not in_events:
                continue

        if mode == "plain":
            is_format = line.startswith("Format:")
        else:
            is_format = line.lower().startswith("format:")
        if is_format and (mode == "plain" or "text" in line.lower()):
            cols = [
                col.strip().lower()
                for col in line.split(":", 1)[1].split(",")
            ]
            if mode == "plain":
                for idx, col in enumerate(cols):
                    format_indices[col] = idx
            else:
                if "start" in cols:
                    format_indices["start"] = cols.index("start")
                if "end" in cols:
                    format_indices["end"] = cols.index("end")
                if "text" in cols:
                    format_indices["text"] = cols.index("text")
            continue

        if mode == "plain":
            if not (
                line.startswith("Dialogue:") or line.startswith("Comment:")
            ):
                continue
            if line.startswith("Comment:"):
                continue
            if not all(
                key in format_indices for key in ("start", "end", "text")
            ):
                continue
            parts = (
                line.split(":", 1)[1]
                .strip()
                .split(",", len(format_indices) - 1)
            )
            start_str = parts[format_indices["start"]].strip()
            end_str = parts[format_indices["end"]].strip()
            text = parts[format_indices["text"]].strip()
            start = _parse_plain_ass_time(start_str)
            end = _parse_plain_ass_time(end_str)
            text = _PLAIN_ASS_STYLING_RE.sub("", text)
            text = _PLAIN_ASS_NEWLINE_N_RE.sub("\n", text)
            text = _PLAIN_ASS_NEWLINE_LOWER_N_RE.sub("\n", text)
            text = clean_marker(text)
            if text:
                cues.append(_SubtitleCue(start=start, end=end, text=text))
            continue

        if not line.startswith("Dialogue:"):
            continue
        body = line[len("Dialogue:") :].strip()
        parts = body.split(",", format_indices["text"])
        if len(parts) <= max(
            format_indices["start"],
            format_indices["end"],
            format_indices["text"],
        ):
            continue
        start = _parse_ass_timestamp(parts[format_indices["start"]])
        end = _parse_ass_timestamp(parts[format_indices["end"]])
        if start is None or end is None:
            continue
        raw_text = parts[format_indices["text"]]
        plain, words = _parse_ass_karaoke(raw_text, start, end)
        if not plain:
            continue
        cues.append(
            _SubtitleCue(start=start, end=end, text=plain, words=words)
        )
    return cues


def _parse_subtitle_cues(
    content: str,
    ext: str,
    *,
    mode: str,
    clean_marker: Optional[Callable[[str], str]] = None,
) -> List[_SubtitleCue]:
    suffix = ext.lower().lstrip(".")
    cleaner = clean_marker or _default_marker_cleaner
    if suffix == "vtt":
        return _parse_vtt_content(content, mode=mode, clean_marker=cleaner)
    if suffix == "ass":
        return _parse_ass_content(content, mode=mode, clean_marker=cleaner)
    return _parse_srt_content(content, mode=mode, clean_marker=cleaner)


def _to_reader_cues(cues: List[_SubtitleCue]) -> List[Dict[str, Any]]:
    return [
        {
            "id": index,
            "start": round(cue.start, 3),
            "end": round(max(cue.start, cue.end), 3),
            "text": cue.text,
            "words": cue.words,
        }
        for index, cue in enumerate(cues)
    ]


def _parse_srt(content: str) -> List[Dict[str, Any]]:
    return _to_reader_cues(
        _parse_subtitle_cues(content, ".srt", mode="reader")
    )


def _parse_vtt(content: str) -> List[Dict[str, Any]]:
    return _to_reader_cues(
        _parse_subtitle_cues(content, ".vtt", mode="reader")
    )


def _parse_ass(content: str) -> List[Dict[str, Any]]:
    return _to_reader_cues(
        _parse_subtitle_cues(content, ".ass", mode="reader")
    )


def parse_subtitle_content(content: str, ext: str = ".srt") -> List[Dict[str, Any]]:
    """Parse subtitle text in SRT, VTT, or ASS format into cue dictionaries."""
    suffix = ext.lower().lstrip(".")
    if suffix == "vtt":
        return _parse_vtt(content)
    if suffix == "ass":
        return _parse_ass(content)
    return _parse_srt(content)


def parse_subtitle_entries(
    content: str,
    ext: str = ".srt",
    *,
    clean_marker: Optional[Callable[[str], str]] = None,
) -> List[Tuple[float, float, str]]:
    """Parse subtitle text into (start, end, text) entries for audio pipelines.

    The marker cleaner preserves the audio pipeline's cleanup contract while
    sharing all format parsing with the reader cue parser.
    """
    cues = _parse_subtitle_cues(
        content, ext, mode="plain", clean_marker=clean_marker
    )
    return [(cue.start, cue.end, cue.text) for cue in cues]


def parse_subtitle_file(path: Path) -> List[Dict[str, Any]]:
    """Read and parse an SRT, VTT, or ASS file into normalized reader cues."""
    p = Path(path)
    if not p.is_file():
        return []
    content = p.read_text(encoding="utf-8", errors="replace")
    return parse_subtitle_content(content, p.suffix or ".srt")


__all__ = [
    "parse_subtitle_content",
    "parse_subtitle_entries",
    "parse_subtitle_file",
]
