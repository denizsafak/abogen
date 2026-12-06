"""Book folder scanning and lightweight metadata extraction for the Library."""

from __future__ import annotations

import os
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence
from xml.etree import ElementTree as ET

from abogen.application.book_sidecar import (
    SIDECAR_SUFFIX,
    read_book_sidecar,
    stable_book_id_for_path,
)

SUPPORTED_BOOK_EXTENSIONS = frozenset({
    ".epub",
    ".pdf",
    ".txt",
    ".md",
    ".markdown",
    ".srt",
    ".ass",
    ".vtt",
})
SUPPORTED_AUDIO_EXTENSIONS = frozenset({".m4b", ".mp3", ".wav", ".flac", ".opus"})
ALL_LIBRARY_EXTENSIONS = SUPPORTED_BOOK_EXTENSIONS | SUPPORTED_AUDIO_EXTENSIONS


@dataclass(frozen=True)
class BookFolderInfo:
    """Summary of a configured main book folder."""

    path: str
    name: str
    exists: bool
    book_count: int
    audiobook_count: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class FolderBookItem:
    """A book or audiobook discovered inside a configured Library folder."""

    path: str
    folder: str
    name: str
    title: str
    author: str
    kind: str  # "source" | "audiobook"
    extension: str
    size_bytes: int
    modified_at: float
    duration_seconds: Optional[float] = None
    chapter_count: Optional[int] = None
    has_cover: bool = False
    book_id: str = ""
    has_sidecar: bool = False
    has_subtitles: bool = False
    subtitle_path: Optional[str] = None
    cover_path: Optional[str] = None
    epub_path: Optional[str] = None
    voice_label: str = ""
    provider_id: str = ""
    language: str = ""
    chapters: Optional[List[Dict[str, Any]]] = None
    job_id: Optional[str] = None
    created_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _iter_folder_files(root: Path, *, max_depth: int = 3, max_files: int = 1000) -> List[Path]:
    """Walk ``root`` safely up to ``max_depth`` skipping hidden directories."""
    results: List[Path] = []
    if not root.is_dir():
        return results

    root_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        depth = len(current.parts) - root_depth
        # Prune hidden directories and stop descending past max_depth
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        if depth >= max_depth:
            dirnames[:] = []

        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            lower_name = fname.lower()
            if lower_name.endswith(SIDECAR_SUFFIX) or ".cover." in lower_name:
                continue
            ext = Path(fname).suffix.lower()
            if ext in ALL_LIBRARY_EXTENSIONS:
                results.append(current / fname)
                if len(results) >= max_files:
                    return results
    return results


def _find_sibling_subtitle(audio_path: Path) -> Optional[Path]:
    for ext in (".srt", ".vtt", ".ass"):
        candidate = audio_path.with_suffix(ext)
        if candidate.is_file():
            return candidate
    return None


def _find_sibling_cover(audio_path: Path) -> Optional[Path]:
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        for candidate in (
            audio_path.with_name(f"{audio_path.stem}.cover{ext}"),
            audio_path.with_suffix(ext),
            audio_path.parent / f"cover{ext}",
        ):
            if candidate.is_file():
                return candidate
    return None


def default_scan_folders(
    settings: Mapping[str, Any],
    outputs_dir: Optional[Path] = None,
) -> List[str]:
    """Return deduplicated configured book folders plus default/system output folders."""
    candidates: List[str] = []
    for raw in settings.get("book_folders") or []:
        cleaned = str(raw or "").strip()
        if cleaned:
            candidates.append(cleaned)
    default_out = str(settings.get("default_output_folder") or "").strip()
    if default_out:
        candidates.append(default_out)
    if outputs_dir is not None:
        candidates.append(str(outputs_dir))

    deduped: List[str] = []
    seen: set[str] = set()
    for item in candidates:
        try:
            resolved = str(Path(item).expanduser().resolve())
        except Exception:
            resolved = item
        if resolved in seen:
            continue
        seen.add(resolved)
        deduped.append(item)
    return deduped


def _read_epub_quick_meta(path: Path) -> tuple[str, str, bool]:
    """Fast OPF metadata peek inside an EPUB zip without loading full chapters."""
    title = path.stem
    author = ""
    has_cover = False
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()
            has_cover = any("cover" in n.lower() and n.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) for n in names)
            opf_name = next((n for n in names if n.lower().endswith(".opf")), None)
            if opf_name:
                raw = zf.read(opf_name)
                tree = ET.fromstring(raw)
                for elem in tree.iter():
                    tag = elem.tag.split("}", 1)[-1].lower()
                    if tag == "title" and (elem.text or "").strip() and title == path.stem:
                        title = (elem.text or "").strip()
                    elif tag == "creator" and (elem.text or "").strip() and not author:
                        author = (elem.text or "").strip()
    except Exception:
        pass
    return title, author, has_cover


def _read_audio_quick_meta(path: Path) -> tuple[str, str, Optional[float], Optional[int], bool]:
    """Extract duration, title, author, chapter count, and cover flag for audio files."""
    title = path.stem
    author = ""
    duration: Optional[float] = None
    chapter_count: Optional[int] = None
    has_cover = False

    ext = path.suffix.lower()
    if ext == ".wav":
        try:
            import soundfile as sf

            info = sf.info(str(path))
            if info.samplerate > 0:
                duration = round(info.frames / float(info.samplerate), 2)
        except Exception:
            pass
        return title, author, duration, chapter_count, has_cover

    try:
        from mutagen import File as MutagenFile  # type: ignore[import-untyped]

        mf = MutagenFile(str(path))
        if mf is not None:
            if getattr(mf, "info", None) is not None and getattr(mf.info, "length", None):
                duration = round(float(mf.info.length), 2)
            tags = getattr(mf, "tags", None)
            if tags:
                for key in ("\xa9nam", "TIT2", "title"):
                    if key in tags and tags[key]:
                        val = tags[key]
                        title = str(val[0] if isinstance(val, (list, tuple)) else val).strip() or title
                        break
                for key in ("\xa9ART", "TPE1", "artist", "albumartist"):
                    if key in tags and tags[key]:
                        val = tags[key]
                        author = str(val[0] if isinstance(val, (list, tuple)) else val).strip()
                        break
                has_cover = "covr" in tags or any(str(k).startswith("APIC") for k in tags.keys())
            chapters = getattr(mf, "chapters", None)
            if chapters:
                chapter_count = len(chapters)
    except Exception:
        pass

    return title, author, duration, chapter_count, has_cover


def summarize_book_folders(folders: Sequence[str]) -> List[BookFolderInfo]:
    """Return folder availability and file counts for configured main book folders."""
    summaries: List[BookFolderInfo] = []
    for raw in folders:
        cleaned = str(raw or "").strip()
        if not cleaned:
            continue
        p = Path(cleaned).expanduser()
        exists = p.is_dir()
        book_count = 0
        audio_count = 0
        if exists:
            for item in _iter_folder_files(p):
                if item.suffix.lower() in SUPPORTED_AUDIO_EXTENSIONS:
                    audio_count += 1
                else:
                    book_count += 1
        summaries.append(
            BookFolderInfo(
                path=str(p),
                name=p.name or str(p),
                exists=exists,
                book_count=book_count,
                audiobook_count=audio_count,
            )
        )
    return summaries


def scan_book_folders(
    folders: Sequence[str],
    *,
    selected_folder: Optional[str] = None,
    kind_filter: Optional[str] = None,
) -> List[FolderBookItem]:
    """Scan configured book folders and return discovered books and audiobooks."""
    target_folders: List[str] = []
    sel_norm = str(Path(selected_folder).expanduser().resolve()) if selected_folder else None
    for raw in folders:
        cleaned = str(raw or "").strip()
        if not cleaned:
            continue
        resolved = str(Path(cleaned).expanduser().resolve())
        if sel_norm and resolved != sel_norm:
            continue
        target_folders.append(cleaned)

    items: List[FolderBookItem] = []
    seen_paths: set[str] = set()
    for folder_str in target_folders:
        root = Path(folder_str).expanduser()
        if not root.is_dir():
            continue
        for file_path in _iter_folder_files(root):
            resolved_str = str(file_path.resolve())
            if resolved_str in seen_paths:
                continue
            seen_paths.add(resolved_str)
            ext = file_path.suffix.lower()
            is_audio = ext in SUPPORTED_AUDIO_EXTENSIONS
            kind = "audiobook" if is_audio else "source"
            if kind_filter and kind != kind_filter:
                continue

            try:
                stat = file_path.stat()
                size_bytes = int(stat.st_size)
                modified_at = float(stat.st_mtime)
            except OSError:
                size_bytes = 0
                modified_at = 0.0

            title = file_path.stem
            author = ""
            duration: Optional[float] = None
            chapter_count: Optional[int] = None
            has_cover = False
            book_id = stable_book_id_for_path(file_path) if is_audio else f"src:{file_path.resolve()}"
            has_sidecar = False
            subtitle_path: Optional[str] = None
            cover_path: Optional[str] = None
            epub_path: Optional[str] = None
            voice_label = ""
            provider_id = ""
            language = ""
            chapters: Optional[List[Dict[str, Any]]] = None
            job_id: Optional[str] = None
            created_at: Optional[str] = None

            if ext == ".epub":
                title, author, has_cover = _read_epub_quick_meta(file_path)
            elif is_audio:
                sidecar = read_book_sidecar(file_path)
                if sidecar:
                    has_sidecar = True
                    book_id = str(sidecar.get("book_id") or book_id)
                    title = str(sidecar.get("title") or file_path.stem)
                    author = str(sidecar.get("author") or "")
                    dur_raw = sidecar.get("duration_seconds")
                    if dur_raw is not None:
                        try:
                            duration = round(float(dur_raw), 2)
                        except (TypeError, ValueError):
                            duration = None
                    raw_chapters = sidecar.get("chapters")
                    if isinstance(raw_chapters, list) and raw_chapters:
                        chapters = raw_chapters
                        chapter_count = len(raw_chapters)
                    subtitle_path = sidecar.get("subtitle_path")
                    cover_path = sidecar.get("cover_path")
                    epub_path = sidecar.get("epub_path")
                    voice_label = str(sidecar.get("voice_profile") or sidecar.get("voice") or "")
                    provider_id = str(sidecar.get("tts_provider") or "")
                    language = str(sidecar.get("language") or "")
                    job_id = str(sidecar.get("job_id")) if sidecar.get("job_id") else None
                    created_at = str(sidecar.get("created_at")) if sidecar.get("created_at") else None
                    has_cover = bool(cover_path)

                if not has_sidecar or duration is None or not has_cover:
                    m_title, m_author, m_dur, m_ch_count, m_cover = _read_audio_quick_meta(file_path)
                    if not has_sidecar:
                        title = m_title
                        author = m_author
                    if duration is None:
                        duration = m_dur
                    if chapter_count is None:
                        chapter_count = m_ch_count
                    if not has_cover:
                        has_cover = m_cover

                if not subtitle_path:
                    sib_sub = _find_sibling_subtitle(file_path)
                    if sib_sub:
                        subtitle_path = str(sib_sub)
                if not cover_path:
                    sib_cover = _find_sibling_cover(file_path)
                    if sib_cover:
                        cover_path = str(sib_cover)
                        has_cover = True

            items.append(
                FolderBookItem(
                    path=str(file_path),
                    folder=str(root),
                    name=file_path.name,
                    title=title,
                    author=author,
                    kind=kind,
                    extension=ext.lstrip("."),
                    size_bytes=size_bytes,
                    modified_at=modified_at,
                    duration_seconds=duration,
                    chapter_count=chapter_count,
                    has_cover=has_cover,
                    book_id=book_id,
                    has_sidecar=has_sidecar,
                    has_subtitles=bool(subtitle_path or epub_path),
                    subtitle_path=subtitle_path,
                    cover_path=cover_path,
                    epub_path=epub_path,
                    voice_label=voice_label,
                    provider_id=provider_id,
                    language=language,
                    chapters=chapters,
                    job_id=job_id,
                    created_at=created_at,
                )
            )

    items.sort(key=lambda item: item.modified_at, reverse=True)
    return items


__all__ = [
    "ALL_LIBRARY_EXTENSIONS",
    "BookFolderInfo",
    "FolderBookItem",
    "SUPPORTED_AUDIO_EXTENSIONS",
    "SUPPORTED_BOOK_EXTENSIONS",
    "default_scan_folders",
    "scan_book_folders",
    "summarize_book_folders",
]
