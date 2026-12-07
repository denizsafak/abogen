"""Pure-domain parser for SRT, WebVTT, and ASS subtitle files.

Produces normalized cue entries (and optional word-level karaoke timings for
ASS ``{\\kf...}`` / ``{\\k...}`` subtitles) so the Web Reader can display clean
interactive prose synced to audio playback.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

_SRT_TIME_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)
_VTT_TIME_RE = re.compile(
    r"(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{1,3})"
)
_ASS_TIME_RE = re.compile(
    r"(\d+):(\d{2}):(\d{2})\.(\d{2})"
)
_ASS_KARAOKE_RE = re.compile(r"\{[^}]*\\(?:kf|ko|K|k)(\d+)[^}]*\}([^\{]*)")
_ASS_TAG_RE = re.compile(r"\{[^}]*\}")


def _parse_hms_ms(h: int, m: int, s: int, ms_str: str) -> float:
    ms_padded = ms_str.ljust(3, "0")[:3]
    return h * 3600.0 + m * 60.0 + s + int(ms_padded) / 1000.0


def _parse_srt_timestamp(raw: str) -> Optional[float]:
    m = _SRT_TIME_RE.search(raw.strip())
    if not m:
        return None
    return _parse_hms_ms(int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4))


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


def _clean_text(text: str) -> str:
    cleaned = text.replace("\\N", " ").replace("\\n", " ")
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def _parse_srt(content: str) -> List[Dict[str, Any]]:
    blocks = re.split(r"\r?\n\s*\r?\n", content.strip())
    cues: List[Dict[str, Any]] = []
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        timing_idx = 0
        if "-->" not in lines[0] and len(lines) > 1 and "-->" in lines[1]:
            timing_idx = 1
        if "-->" not in lines[timing_idx]:
            continue
        left, _, right = lines[timing_idx].partition("-->")
        start = _parse_srt_timestamp(left)
        end = _parse_srt_timestamp(right)
        if start is None or end is None:
            continue
        text = _clean_text(" ".join(lines[timing_idx + 1 :]))
        if not text:
            continue
        cues.append(
            {
                "id": len(cues),
                "start": round(start, 3),
                "end": round(max(start, end), 3),
                "text": text,
                "words": None,
            }
        )
    return cues


def _parse_vtt(content: str) -> List[Dict[str, Any]]:
    text_body = re.sub(r"^\ufeff?WEBVTT[^\r\n]*\r?\n", "", content.strip(), flags=re.IGNORECASE)
    blocks = re.split(r"\r?\n\s*\r?\n", text_body.strip())
    cues: List[Dict[str, Any]] = []
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines or lines[0].startswith(("NOTE", "STYLE", "REGION")):
            continue
        timing_idx = 0
        if "-->" not in lines[0] and len(lines) > 1 and "-->" in lines[1]:
            timing_idx = 1
        if "-->" not in lines[timing_idx]:
            continue
        left, _, right = lines[timing_idx].partition("-->")
        start = _parse_vtt_timestamp(left)
        end = _parse_vtt_timestamp(right.split()[0] if right.strip() else right)
        if start is None or end is None:
            continue
        text = _clean_text(" ".join(lines[timing_idx + 1 :]))
        if not text:
            continue
        cues.append(
            {
                "id": len(cues),
                "start": round(start, 3),
                "end": round(max(start, end), 3),
                "text": text,
                "words": None,
            }
        )
    return cues


def _parse_ass_karaoke(raw_text: str, start: float, end: float) -> tuple[str, Optional[List[Dict[str, Any]]]]:
    matches = list(_ASS_KARAOKE_RE.finditer(raw_text))
    if not matches:
        plain = _clean_text(_ASS_TAG_RE.sub("", raw_text))
        return plain, None

    words: List[Dict[str, Any]] = []
    cursor = start
    text_parts: List[str] = []
    for m in matches:
        centis = int(m.group(1))
        seg_text = m.group(2).replace("\\N", " ").replace("\\n", " ")
        seg_text_clean = _ASS_TAG_RE.sub("", seg_text)
        dur = centis / 100.0
        w_start = cursor
        w_end = min(end, cursor + dur) if end > start else cursor + dur
        cursor = w_end
        stripped = seg_text_clean.strip()
        if stripped:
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


def _parse_ass(content: str) -> List[Dict[str, Any]]:
    cues: List[Dict[str, Any]] = []
    start_field_index = 1
    end_field_index = 2
    text_field_index = 9
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if line.lower().startswith("format:") and "text" in line.lower():
            cols = [c.strip().lower() for c in line.split(":", 1)[1].split(",")]
            if "start" in cols:
                start_field_index = cols.index("start")
            if "end" in cols:
                end_field_index = cols.index("end")
            if "text" in cols:
                text_field_index = cols.index("text")
            continue
        if not line.startswith("Dialogue:"):
            continue
        body = line[len("Dialogue:") :].strip()
        parts = body.split(",", text_field_index)
        if len(parts) <= max(start_field_index, end_field_index, text_field_index):
            continue
        start = _parse_ass_timestamp(parts[start_field_index])
        end = _parse_ass_timestamp(parts[end_field_index])
        if start is None or end is None:
            continue
        raw_text = parts[text_field_index]
        plain, words = _parse_ass_karaoke(raw_text, start, end)
        if not plain:
            continue
        cues.append(
            {
                "id": len(cues),
                "start": round(start, 3),
                "end": round(max(start, end), 3),
                "text": plain,
                "words": words,
            }
        )
    return cues


def parse_subtitle_content(content: str, ext: str = ".srt") -> List[Dict[str, Any]]:
    """Parse subtitle text in SRT, VTT, or ASS format into cue dictionaries."""
    suffix = ext.lower().lstrip(".")
    if suffix == "vtt":
        return _parse_vtt(content)
    if suffix == "ass":
        return _parse_ass(content)
    return _parse_srt(content)


def parse_subtitle_file(path: Path) -> List[Dict[str, Any]]:
    """Read and parse an SRT, VTT, or ASS file into normalized reader cues."""
    p = Path(path)
    if not p.is_file():
        return []
    content = p.read_text(encoding="utf-8", errors="replace")
    return parse_subtitle_content(content, p.suffix or ".srt")


__all__ = ["parse_subtitle_content", "parse_subtitle_file"]
