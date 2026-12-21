"""Word-level JSON timestamp export shared by SRT/ASS/VTT and Reader cues."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from abogen.domain.path_utils import atomic_write_text


def tokens_to_words(tokens: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    words: List[Dict[str, Any]] = []
    for token in tokens:
        if not isinstance(token, Mapping):
            continue
        text = str(token.get("text") or token.get("word") or "").strip()
        if not text:
            continue
        start = float(token.get("start") or 0.0)
        end = max(start, float(token.get("end") or start))
        words.append(
            {
                "text": text,
                "word": str(token.get("word") or text),
                "start": round(start, 4),
                "end": round(end, 4),
                "whitespace": str(token.get("whitespace") or ""),
                "confidence": float(token.get("confidence") or 0.0),
                "source": str(token.get("source") or "tts"),
            }
        )
    return words


def build_word_timestamps_payload(
    tokens: Iterable[Mapping[str, Any]],
    *,
    text: str = "",
    language: str = "",
    duration_seconds: Optional[float] = None,
    sample_rate: Optional[int] = None,
) -> Dict[str, Any]:
    words = tokens_to_words(tokens)
    effective_duration = duration_seconds
    if effective_duration is None and words:
        effective_duration = max(float(item["end"]) for item in words)
    payload: Dict[str, Any] = {
        "schema_version": 1,
        "text": str(text or ""),
        "language": str(language or ""),
        "duration_seconds": round(float(effective_duration or 0.0), 4),
        "sample_rate": int(sample_rate or 0),
        "words": words,
    }
    return payload


def write_word_timestamps_json(
    path: Path,
    tokens: Iterable[Mapping[str, Any]],
    *,
    text: str = "",
    language: str = "",
    duration_seconds: Optional[float] = None,
    sample_rate: Optional[int] = None,
) -> Path:
    target = Path(path)
    payload = build_word_timestamps_payload(
        tokens,
        text=text,
        language=language,
        duration_seconds=duration_seconds,
        sample_rate=sample_rate,
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(
        target,
        json.dumps(payload, ensure_ascii=False, indent=2),
        fsync=True,
    )
    return target


def load_word_timestamps_json(path: Path) -> List[Dict[str, Any]]:
    source = Path(path)
    if not source.is_file():
        return []
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except Exception:
        return []
    raw_words = payload.get("words") if isinstance(payload, dict) else payload
    if not isinstance(raw_words, list):
        return []
    words: List[Dict[str, Any]] = []
    for item in raw_words:
        if not isinstance(item, Mapping):
            continue
        text = str(item.get("text") or item.get("word") or "").strip()
        if not text:
            continue
        start = float(item.get("start") or 0.0)
        end = max(start, float(item.get("end") or start))
        words.append({"text": text, "start": round(start, 4), "end": round(end, 4)})
    return words


def attach_words_to_cues(
    cues: Sequence[Mapping[str, Any]],
    words: Sequence[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """Attach word timings to subtitle/reader cues that do not already have them.

    Each word is assigned to at most one cue based on its midpoint so boundary
    words are never duplicated across two adjacent cues.
    """
    result = [dict(cue) for cue in cues]
    if not words or not result:
        return result

    eligible_indices = [
        idx
        for idx, cue in enumerate(result)
        if not (isinstance(cue.get("words"), list) and cue.get("words"))
    ]
    if not eligible_indices:
        return result

    buckets: Dict[int, List[Dict[str, Any]]] = {}
    for word in words:
        w_start = float(word.get("start") or 0.0)
        w_end = max(w_start, float(word.get("end") or w_start))
        midpoint = (w_start + w_end) / 2.0
        best_idx: Optional[int] = None
        best_dist = float("inf")
        for idx in eligible_indices:
            cue = result[idx]
            c_start = float(cue.get("start") or 0.0)
            c_end = float(cue.get("end") or c_start)
            if c_start <= midpoint <= c_end:
                best_idx = idx
                break
            if c_start - 0.05 <= midpoint <= c_end + 0.05:
                dist = min(abs(midpoint - c_start), abs(midpoint - c_end))
                if dist < best_dist:
                    best_dist = dist
                    best_idx = idx
        if best_idx is not None:
            buckets.setdefault(best_idx, []).append(dict(word))

    for idx, matched in buckets.items():
        result[idx]["words"] = matched
    return result


__all__ = [
    "attach_words_to_cues",
    "build_word_timestamps_payload",
    "load_word_timestamps_json",
    "tokens_to_words",
    "write_word_timestamps_json",
]
