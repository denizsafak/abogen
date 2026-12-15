"""On-disk sidecar metadata (.abogen.json) stored directly next to generated audiobooks."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from abogen.domain.path_utils import (
    is_path_within,
    normalize_path_key,
    path_relative_to,
    safe_resolve,
)
from abogen.infrastructure.json_store import write_json

SIDECAR_SUFFIX = ".abogen.json"
SIDECAR_SCHEMA_VERSION = 1

_SIDECAR_LOCKS_GUARD = threading.Lock()
_SIDECAR_LOCKS: Dict[str, threading.RLock] = {}


def _lock_for_path(path: Path) -> threading.RLock:
    key = normalize_path_key(path)
    with _SIDECAR_LOCKS_GUARD:
        lock = _SIDECAR_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _SIDECAR_LOCKS[key] = lock
        return lock


def sidecar_path_for_audio(audio_path: Path) -> Path:
    """Return the canonical sidecar metadata path adjacent to ``audio_path``."""
    p = Path(audio_path)
    return p.with_name(f"{p.stem}{SIDECAR_SUFFIX}")


def stable_book_id_for_path(audio_path: Path) -> str:
    """Return a deterministic book identifier derived from the resolved audio path."""
    resolved = str(Path(audio_path).expanduser().resolve())
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:16]
    return f"book:{digest}"


def _rel_or_str(target: Optional[Path], base_dir: Path) -> Optional[str]:
    if target is None:
        return None
    p = Path(target)
    try:
        resolved = safe_resolve(p)
        base = safe_resolve(base_dir)
        allowed_roots = _sidecar_containment_roots(base_dir)
        if any(is_path_within(resolved, root) for root in allowed_roots):
            rel = path_relative_to(resolved, base)
            if rel is not None:
                return str(rel)
            # Project layout: reference siblings relative to the sidecar's
            # audio directory (for example "../subtitles/book.srt").
            return os.path.relpath(str(resolved), str(base))
    except Exception:
        return str(p)
    return str(p)


def _sidecar_containment_roots(base_dir: Path) -> Tuple[Path, ...]:
    """Directories a sidecar next to ``base_dir`` may reference.

    Flat layouts keep everything next to the audio file. A save-as-project
    layout puts audio in ``<project>/audio`` and its siblings in
    ``<project>/subtitles``, ``<project>/metadata`` and the project root, so
    those generated siblings stay readable without opening arbitrary paths.
    """
    resolved = safe_resolve(base_dir)
    roots = [resolved]
    if resolved.name.lower() == "audio":
        roots.append(resolved.parent)
    return tuple(roots)


def _is_contained_sidecar_target(resolved: Path, base_dir: Path) -> bool:
    base = safe_resolve(base_dir)
    if is_path_within(resolved, base):
        return True
    if base.name.lower() != "audio":
        return False
    project_root = base.parent
    if not is_path_within(resolved, project_root):
        return False
    rel = path_relative_to(resolved, project_root)
    if rel is None:
        return False
    rel_parts = rel.parts
    if not rel_parts:
        return False
    if rel_parts[0].lower() in {"audio", "subtitles", "metadata"}:
        return True
    # The generated EPUB sits directly in the project root.
    return len(rel_parts) == 1 and resolved.suffix.lower() == ".epub"


def _resolve_sibling(raw_value: Any, base_dir: Path) -> Optional[Path]:
    """Resolve a sidecar-referenced sibling file, contained to ``base_dir``.

    A malicious sidecar (``<stem>.abogen.json`` shipped with a downloaded
    book bundle) must not be able to point cover/subtitle/epub paths at
    arbitrary files on disk: absolute paths and ``../`` escapes are
    rejected, and symlink targets are resolved before the check.
    """
    if not raw_value:
        return None
    raw_path = Path(str(raw_value))
    candidates = [raw_path]
    if not raw_path.is_absolute():
        candidates.insert(0, base_dir / raw_path)
        resolved_base = safe_resolve(base_dir)
        if resolved_base.name.lower() == "audio":
            # Older project-layout sidecars may store paths relative to the
            # project root rather than relative to the audio directory.
            candidates.append(resolved_base.parent / raw_path)
    for candidate in candidates:
        try:
            resolved = safe_resolve(candidate)
            if not _is_contained_sidecar_target(resolved, base_dir):
                continue
            if resolved.is_file():
                return resolved
        except OSError:
            continue
    return None


def _normalize_chapters(chapters: Optional[Sequence[Mapping[str, Any]]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for idx, item in enumerate(chapters or []):
        start = float(item.get("start") or 0.0)
        end = float(item.get("end") or start)
        voices = item.get("voices")
        voice = str(item.get("voice") or "")
        if not voice and isinstance(voices, list) and voices:
            first = voices[0]
            if isinstance(first, Mapping):
                voice = str(first.get("voice") or "")
        out.append(
            {
                "index": int(item.get("chapter_index", idx)),
                "title": str(item.get("title") or f"Chapter {idx + 1}"),
                "start": round(start, 3),
                "end": round(max(start, end), 3),
                "duration": round(max(0.0, end - start), 3),
                "voice": voice,
            }
        )
    return out


def normalize_progress_payload(raw: Mapping[str, Any]) -> Dict[str, Any]:
    """Normalize playback/reading progress fields stored inside ``.abogen.json``."""
    pos = max(0.0, float(raw.get("position_seconds") or 0.0))
    dur = max(0.0, float(raw.get("duration_seconds") or 0.0))
    raw_percent = raw.get("percent")
    if dur > 0:
        percent = max(0.0, min(100.0, (pos / dur) * 100.0))
    elif raw_percent is not None:
        percent = max(0.0, min(100.0, float(raw_percent)))
    else:
        percent = 0.0

    cue_idx = raw.get("cue_index")
    word_idx = raw.get("word_index")
    last_played = str(raw.get("last_played_at") or "").strip() or datetime.now(timezone.utc).isoformat()
    return {
        "position_seconds": round(pos, 3),
        "duration_seconds": round(dur, 3),
        "chapter_index": max(0, int(raw.get("chapter_index") or 0)),
        "chapter_title": str(raw.get("chapter_title") or ""),
        "cue_index": int(cue_idx) if cue_idx is not None else None,
        "word_index": int(word_idx) if word_idx is not None else None,
        "percent": round(percent, 2),
        "completed": bool(raw.get("completed", percent >= 99.0)),
        "last_played_at": last_played,
    }


def _atomic_write_json(target: Path, payload: Mapping[str, Any]) -> None:
    write_json(
        target,
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        fsync=True,
    )


def write_book_sidecar(
    audio_path: Path,
    *,
    title: str,
    author: str = "",
    source_filename: str = "",
    subtitle_path: Optional[Path] = None,
    epub_path: Optional[Path] = None,
    cover_path: Optional[Path] = None,
    chapters: Optional[Sequence[Mapping[str, Any]]] = None,
    tts_provider: str = "kokoro",
    tts_model: str = "",
    voice: str = "",
    voice_profile: Optional[str] = None,
    language: str = "en-US",
    speed: float = 1.0,
    sample_rate: int = 24000,
    duration_seconds: Optional[float] = None,
    job_id: Optional[str] = None,
    progress: Optional[Mapping[str, Any]] = None,
    finished: Optional[bool] = None,
    finished_at: Optional[str] = None,
) -> Path:
    """Atomically write ``<stem>.abogen.json`` next to ``audio_path``."""
    audio = Path(audio_path)
    base_dir = audio.parent
    base_dir.mkdir(parents=True, exist_ok=True)
    sidecar = sidecar_path_for_audio(audio)

    with _lock_for_path(sidecar):
        now_iso = datetime.now(timezone.utc).isoformat()
        created_at = now_iso
        existing_progress: Optional[Dict[str, Any]] = None
        existing_finished = False
        existing_finished_at: Optional[str] = None
        if sidecar.is_file():
            try:
                existing = json.loads(sidecar.read_text(encoding="utf-8"))
                if isinstance(existing, dict):
                    if existing.get("created_at"):
                        created_at = str(existing["created_at"])
                    if isinstance(existing.get("progress"), Mapping):
                        existing_progress = normalize_progress_payload(existing["progress"])
                    # Preserve a user-set finished mark across rewrites.
                    existing_finished = bool(existing.get("finished", False))
                    raw_finished_at = existing.get("finished_at")
                    existing_finished_at = (
                        str(raw_finished_at) if raw_finished_at else None
                    )
            except Exception:
                pass

        norm_chapters = _normalize_chapters(chapters)
        resolved_duration = duration_seconds
        if resolved_duration is None and norm_chapters:
            resolved_duration = norm_chapters[-1]["end"]

        payload: Dict[str, Any] = {
            "schema_version": SIDECAR_SCHEMA_VERSION,
            "book_id": stable_book_id_for_path(audio),
            "job_id": job_id,
            "title": title.strip() or audio.stem,
            "author": author.strip(),
            "source_filename": source_filename or audio.name,
            "created_at": created_at,
            "updated_at": now_iso,
            "format": audio.suffix.lstrip(".").lower(),
            "duration_seconds": round(float(resolved_duration), 3) if resolved_duration is not None else None,
            "sample_rate": int(sample_rate),
            "tts_provider": tts_provider,
            "tts_model": tts_model,
            "voice": voice,
            "voice_profile": voice_profile,
            "language": language,
            "speed": float(speed),
            "audio_file": audio.name,
            "subtitle_file": _rel_or_str(subtitle_path, base_dir),
            "epub_file": _rel_or_str(epub_path, base_dir),
            "cover_file": _rel_or_str(cover_path, base_dir),
            "chapters": norm_chapters,
            "finished": bool(finished) if finished is not None else existing_finished,
            "finished_at": (
                (finished_at or (now_iso if finished else None))
                if finished is not None
                else existing_finished_at
            )
            if (finished if finished is not None else existing_finished)
            else None,
        }
        if progress is not None:
            payload["progress"] = normalize_progress_payload(progress)
        elif existing_progress is not None:
            payload["progress"] = existing_progress

        _atomic_write_json(sidecar, payload)
        return sidecar


def read_book_sidecar_with_status(audio_path: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Read ``.abogen.json`` safely, returning ``(data, warning_reason)``."""
    audio = Path(audio_path)
    sidecar = sidecar_path_for_audio(audio)
    try:
        exists = sidecar.is_file()
    except OSError as exc:
        return None, f"Could not access {sidecar.name}: {exc}"
    if not exists:
        return None, None
    try:
        raw_text = sidecar.read_text(encoding="utf-8")
        raw = json.loads(raw_text)
    except Exception as exc:
        return None, f"Malformed metadata file {sidecar.name}: {exc}"
    if not isinstance(raw, dict):
        return None, f"Invalid metadata object in {sidecar.name}"

    base_dir = audio.parent
    result = dict(raw)
    result.setdefault("book_id", stable_book_id_for_path(audio))
    result.setdefault("title", audio.stem)
    result.setdefault("author", "")
    result["sidecar_path"] = str(sidecar)
    # User-set finished mark (distinct from playback progress.completed).
    result["finished"] = bool(raw.get("finished", False))
    raw_finished_at = raw.get("finished_at")
    result["finished_at"] = (
        str(raw_finished_at)
        if result["finished"] and raw_finished_at
        else None
    )

    sub_p = _resolve_sibling(raw.get("subtitle_file"), base_dir)
    epub_p = _resolve_sibling(raw.get("epub_file"), base_dir)
    cover_p = _resolve_sibling(raw.get("cover_file"), base_dir)
    result["subtitle_path"] = str(sub_p) if sub_p else None
    result["epub_path"] = str(epub_p) if epub_p else None
    result["cover_path"] = str(cover_p) if cover_p else None

    if isinstance(raw.get("progress"), Mapping):
        try:
            result["progress"] = normalize_progress_payload(raw["progress"])
        except Exception:
            result["progress"] = None
    return result, None


def read_book_sidecar(audio_path: Path) -> Optional[Dict[str, Any]]:
    """Read and validate the sidecar metadata for ``audio_path``, if present."""
    data, _ = read_book_sidecar_with_status(audio_path)
    return data


def _progress_values_equal(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    keys = set(left.keys()) | set(right.keys())
    for key in keys:
        if key == "last_played_at":
            continue
        if left.get(key) != right.get(key):
            return False
    return True


def update_book_sidecar_progress(
    audio_path: Path,
    progress: Mapping[str, Any],
    *,
    fallback_meta: Optional[Mapping[str, Any]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Update playback progress inside ``<stem>.abogen.json`` next to ``audio_path``.

    Refuses to overwrite a malformed ``.abogen.json`` file so user data is
    never silently destroyed.
    """
    audio = Path(audio_path)
    if not audio.is_file():
        return None, "Audio file not found"

    sidecar = sidecar_path_for_audio(audio)
    norm_prog = normalize_progress_payload(progress)

    with _lock_for_path(sidecar):
        if sidecar.is_file():
            existing, warning = read_book_sidecar_with_status(audio)
            if existing is None:
                return None, warning or f"Could not read {sidecar.name}"
            existing_progress = existing.get("progress")
            if isinstance(existing_progress, Mapping):
                try:
                    existing_norm = normalize_progress_payload(existing_progress)
                except Exception:
                    existing_norm = None
                if existing_norm is not None and _progress_values_equal(
                    existing_norm, norm_prog
                ):
                    return existing_norm, None
            # Strip derived path helpers before persisting back to JSON
            payload = {
                k: v
                for k, v in existing.items()
                if k not in {"sidecar_path", "subtitle_path", "epub_path", "cover_path"}
            }
            payload["updated_at"] = datetime.now(timezone.utc).isoformat()
            payload["progress"] = norm_prog
            _atomic_write_json(sidecar, payload)
            return norm_prog, None

        meta = dict(fallback_meta or {})
        title = str(meta.get("title") or audio.stem).strip() or audio.stem
        author = str(meta.get("author") or "").strip()
        dur = meta.get("duration_seconds")
        if dur is None and norm_prog.get("duration_seconds"):
            dur = norm_prog["duration_seconds"]
        write_book_sidecar(
            audio,
            title=title,
            author=author,
            source_filename=str(meta.get("source_filename") or audio.name),
            subtitle_path=Path(meta["subtitle_path"]) if meta.get("subtitle_path") else None,
            epub_path=Path(meta["epub_path"]) if meta.get("epub_path") else None,
            cover_path=Path(meta["cover_path"]) if meta.get("cover_path") else None,
            chapters=meta.get("chapters") if isinstance(meta.get("chapters"), Sequence) else None,
            tts_provider=str(meta.get("tts_provider") or ""),
            tts_model=str(meta.get("tts_model") or ""),
            voice=str(meta.get("voice") or ""),
            voice_profile=meta.get("voice_profile"),
            language=str(meta.get("language") or ""),
            speed=float(meta.get("speed") or 1.0),
            sample_rate=int(meta.get("sample_rate") or 24000),
            duration_seconds=float(dur) if dur is not None else None,
            job_id=str(meta["job_id"]) if meta.get("job_id") else None,
            progress=norm_prog,
        )
        return norm_prog, None


def update_book_sidecar_finished(
    audio_path: Path,
    finished: bool,
    *,
    fallback_meta: Optional[Mapping[str, Any]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Mark or unmark a book as finished in ``<stem>.abogen.json``.

    Existing sidecar data (title, chapters, progress, ...) is preserved.
    Refuses to overwrite a malformed ``.abogen.json`` file so user data is
    never silently destroyed, mirroring ``update_book_sidecar_progress``.
    Returns ``({"finished": ..., "finished_at": ...}, None)`` on success.
    """
    audio = Path(audio_path)
    if not audio.is_file():
        return None, "Book file not found"

    sidecar = sidecar_path_for_audio(audio)
    now_iso = datetime.now(timezone.utc).isoformat()
    finished_at = now_iso if finished else None

    with _lock_for_path(sidecar):
        if sidecar.is_file():
            existing, warning = read_book_sidecar_with_status(audio)
            if existing is None:
                return None, warning or f"Could not read {sidecar.name}"
            payload = {
                k: v
                for k, v in existing.items()
                if k not in {"sidecar_path", "subtitle_path", "epub_path", "cover_path"}
            }
            payload["updated_at"] = now_iso
            payload["finished"] = bool(finished)
            payload["finished_at"] = finished_at
            _atomic_write_json(sidecar, payload)
            return {"finished": bool(finished), "finished_at": finished_at}, None

        meta = dict(fallback_meta or {})
        title = str(meta.get("title") or audio.stem).strip() or audio.stem
        author = str(meta.get("author") or "").strip()
        dur = meta.get("duration_seconds")
        write_book_sidecar(
            audio,
            title=title,
            author=author,
            source_filename=str(meta.get("source_filename") or audio.name),
            subtitle_path=Path(meta["subtitle_path"]) if meta.get("subtitle_path") else None,
            epub_path=Path(meta["epub_path"]) if meta.get("epub_path") else None,
            cover_path=Path(meta["cover_path"]) if meta.get("cover_path") else None,
            chapters=meta.get("chapters") if isinstance(meta.get("chapters"), Sequence) else None,
            tts_provider=str(meta.get("tts_provider") or ""),
            tts_model=str(meta.get("tts_model") or ""),
            voice=str(meta.get("voice") or ""),
            voice_profile=meta.get("voice_profile"),
            language=str(meta.get("language") or ""),
            speed=float(meta.get("speed") or 1.0),
            sample_rate=int(meta.get("sample_rate") or 24000),
            duration_seconds=float(dur) if dur is not None else None,
            job_id=str(meta["job_id"]) if meta.get("job_id") else None,
            finished=bool(finished),
            finished_at=finished_at,
        )
        return {"finished": bool(finished), "finished_at": finished_at}, None


__all__ = [
    "SIDECAR_SCHEMA_VERSION",
    "SIDECAR_SUFFIX",
    "normalize_progress_payload",
    "read_book_sidecar",
    "read_book_sidecar_with_status",
    "sidecar_path_for_audio",
    "stable_book_id_for_path",
    "update_book_sidecar_finished",
    "update_book_sidecar_progress",
    "write_book_sidecar",
]
