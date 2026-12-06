"""On-disk sidecar metadata (.abogen.json) stored directly next to generated audiobooks."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

SIDECAR_SUFFIX = ".abogen.json"
SIDECAR_SCHEMA_VERSION = 1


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
        rel = p.resolve().relative_to(base_dir.resolve())
        return str(rel)
    except Exception:
        return str(p)


def _resolve_sibling(raw_value: Any, base_dir: Path) -> Optional[Path]:
    if not raw_value:
        return None
    candidate = Path(str(raw_value))
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    if candidate.is_file():
        return candidate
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
) -> Path:
    """Atomically write ``<stem>.abogen.json`` next to ``audio_path``."""
    audio = Path(audio_path)
    base_dir = audio.parent
    base_dir.mkdir(parents=True, exist_ok=True)
    sidecar = sidecar_path_for_audio(audio)

    now_iso = datetime.now(timezone.utc).isoformat()
    created_at = now_iso
    if sidecar.is_file():
        try:
            existing = json.loads(sidecar.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and existing.get("created_at"):
                created_at = str(existing["created_at"])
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
    }

    tmp = sidecar.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, sidecar)
    return sidecar


def read_book_sidecar(audio_path: Path) -> Optional[Dict[str, Any]]:
    """Read and validate the sidecar metadata for ``audio_path``, if present."""
    audio = Path(audio_path)
    sidecar = sidecar_path_for_audio(audio)
    if not sidecar.is_file():
        return None
    try:
        raw = json.loads(sidecar.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None

    base_dir = audio.parent
    result = dict(raw)
    result.setdefault("book_id", stable_book_id_for_path(audio))
    result.setdefault("title", audio.stem)
    result.setdefault("author", "")
    result["sidecar_path"] = str(sidecar)

    sub_p = _resolve_sibling(raw.get("subtitle_file"), base_dir)
    epub_p = _resolve_sibling(raw.get("epub_file"), base_dir)
    cover_p = _resolve_sibling(raw.get("cover_file"), base_dir)
    result["subtitle_path"] = str(sub_p) if sub_p else None
    result["epub_path"] = str(epub_p) if epub_p else None
    result["cover_path"] = str(cover_p) if cover_p else None
    return result


__all__ = [
    "SIDECAR_SCHEMA_VERSION",
    "SIDECAR_SUFFIX",
    "read_book_sidecar",
    "sidecar_path_for_audio",
    "stable_book_id_for_path",
    "write_book_sidecar",
]
