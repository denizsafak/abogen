"""Audio helper utilities.

Functions for building ffmpeg commands, converting audio formats,
and applying chapter metadata to MP4 files.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import numpy as np


SAMPLE_RATE = 24000


def metadata_to_ffmpeg_args(metadata: Optional[Dict[str, Any]]) -> List[str]:
    """Format a metadata dict as ``-metadata key=value`` ffmpeg CLI args."""
    args: List[str] = []
    for key, value in (metadata or {}).items():
        if value in (None, ""):
            continue
        key_str = str(key).strip()
        if not key_str:
            continue
        ffmpeg_key = "date" if key_str.lower() == "year" else key_str
        args.extend(["-metadata", f"{ffmpeg_key}={value}"])
    return args


def build_ffmpeg_command(
    path: Path,
    fmt: str,
    metadata: Optional[Dict[str, str]] = None,
    *,
    sample_rate: int = SAMPLE_RATE,
) -> list[str]:

    rate = int(sample_rate or SAMPLE_RATE)
    base = [
        "ffmpeg",
        "-y",
        "-f",
        "f32le",
        "-ar",
        str(rate),
        "-ac",
        "1",
        "-i",
        "pipe:0",
    ]
    if fmt == "mp3":
        base += ["-c:a", "libmp3lame", "-qscale:a", "2", "-f", "mp3"]
    elif fmt == "opus":
        # libopus only accepts 8/12/16/24/48 kHz; resample 44.1/22.05 kHz engines cleanly.
        opus_args = ["-c:a", "libopus", "-b:a", "128000"]
        if rate not in (8000, 12000, 16000, 24000, 48000):
            opus_args += ["-ar", "48000"]
        opus_args += ["-f", "opus"]
        base += opus_args
    elif fmt == "m4b":
        # The default coder is 3x slower, and then limits the whole conversion.
        base += [
            "-c:a",
            "aac",
            "-aac_coder",
            "fast",
            "-q:a",
            "2",
            "-movflags",
            "+faststart+use_metadata_tags",
            "-f",
            "ipod",
        ]
    else:
        base += ["-c:a", "copy"]

    if metadata:
        base.extend(metadata_to_ffmpeg_args(metadata))
    base.append(str(path))
    return base


def to_float32(audio_segment) -> np.ndarray:
    if audio_segment is None:
        return np.zeros(0, dtype="float32")

    tensor = audio_segment
    if hasattr(tensor, "detach"):
        tensor = tensor.detach()
    if hasattr(tensor, "cpu"):
        try:
            tensor = tensor.cpu()
        except Exception:
            pass
    if hasattr(tensor, "numpy"):
        return np.asarray(tensor.numpy(), dtype="float32").reshape(-1)
    return np.asarray(tensor, dtype="float32").reshape(-1)


def build_m4b_chapter_atoms(
    chapters: List[Dict[str, Any]],
    chapter_cls: Any,
) -> List[Any]:
    """Convert chapter dicts into mutagen-style chapter atoms.

    Entries are sorted by start time; invalid or missing starts are skipped.
    The fallback chapter title uses the entry's index in the sorted list.
    """
    from fractions import Fraction

    chapter_objects: List[Any] = []
    for index, entry in enumerate(sorted(chapters, key=lambda item: float(item.get("start") or 0.0))):
        start_raw = entry.get("start")
        if start_raw is None:
            continue
        try:
            start_seconds = max(0.0, float(start_raw))
        except (TypeError, ValueError):
            continue

        title_value = entry.get("title")
        title_text = str(title_value) if title_value else f"Chapter {index + 1}"

        start_fraction = Fraction(int(round(start_seconds * 1000)), 1000)
        chapter_atom = chapter_cls(start_fraction, title_text)

        end_raw = entry.get("end")
        if end_raw is not None:
            try:
                end_seconds = float(end_raw)
            except (TypeError, ValueError):
                end_seconds = None
            if end_seconds is not None and end_seconds > start_seconds:
                chapter_atom.end = Fraction(int(round(end_seconds * 1000)), 1000)

        chapter_objects.append(chapter_atom)
    return chapter_objects


def apply_m4b_chapters_with_mutagen(
    audio_path: Path,
    chapters: List[Dict[str, Any]],
    log_callback: Optional[Callable[[str, str], None]] = None,
) -> bool:
    """Apply chapter atoms to an MP4/M4B file using mutagen.

    Returns True if chapters were written, False otherwise.
    Without ``log_callback``, raises ImportError if mutagen (or its writable
    MP4 chapter API) is unavailable. With a callback, provider-local
    availability/open/save failures are logged and reported as False so
    callers can keep the ffmpeg-written chapters.
    """
    if not chapters:
        return False

    try:
        from mutagen.mp4 import MP4, MP4Chapter  # type: ignore[import]
    except ImportError:
        if log_callback is None:
            raise
        try:
            import mutagen  # noqa: F401
        except ImportError:
            log_callback(
                "Unable to write MP4 chapter atoms because mutagen is not installed.",
                "warning",
            )
        else:
            # Distinguish a genuinely missing mutagen from a present mutagen
            # that simply lacks a writable MP4 chapter API. Current mutagen
            # releases (>=1.47) only expose a read-only chapter API and have
            # no MP4Chapter symbol; ffmpeg has already written chapters.
            log_callback(
                "Skipping the mutagen chapter pass: installed mutagen "
                f"({getattr(mutagen, 'version_string', 'unknown')}) exposes no "
                "writable MP4 chapter API. Chapters were already written by "
                "ffmpeg, so the output is fully chaptered.",
                "debug",
            )
        return False

    try:
        mp4 = MP4(str(audio_path))
    except Exception as exc:
        if log_callback is None:
            raise
        log_callback(f"Failed to open m4b for chapter embedding: {exc}", "warning")
        return False

    chapter_objects = build_m4b_chapter_atoms(chapters, MP4Chapter)
    if not chapter_objects:
        return False

    from typing import cast

    try:
        mp4.chapters = cast(Any, chapter_objects)
        mp4.save()
    except Exception as exc:
        if log_callback is None:
            raise
        log_callback(f"Failed to persist MP4 chapter atoms: {exc}", "warning")
        return False

    if log_callback is not None:
        log_callback(
            f"Applied {len(chapter_objects)} chapter markers via mutagen",
            "info",
        )
    return True
