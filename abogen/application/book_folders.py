"""Book folder scanning and lightweight metadata extraction for the Library."""

from __future__ import annotations

import os
import stat as stat_module
import threading
import time
import zipfile
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from xml.etree import ElementTree as ET

from abogen.application.book_sidecar import (
    SIDECAR_SUFFIX,
    read_book_sidecar_with_status,
    sidecar_path_for_audio,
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
DEFAULT_MAX_FILES_PER_FOLDER = 1500

# Folder listing cache TTL. Directory and file mtime+size signatures are
# re-validated on every hit, so only a directory change forces a fresh walk.
_SCAN_CACHE_TTL_SECONDS = 2.0
_SCAN_CACHE_MAX_ENTRIES = 128
_METADATA_CACHE_MAX_ENTRIES = 8192
_DIRECTORY_INDEX_MAX_ENTRIES = 512
_SUBTITLE_CACHE_MAX_ENTRIES = 256

_StatSignature = Tuple[int, int, float]


@dataclass(frozen=True)
class BookFolderInfo:
    """Summary of a configured main book folder."""

    path: str
    name: str
    exists: bool
    book_count: int
    audiobook_count: int
    readable: bool = True
    error: Optional[str] = None
    truncated: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class FolderScanStatus:
    """Availability and scan diagnostics for one configured main book folder."""

    path: str
    name: str
    exists: bool
    readable: bool
    item_count: int = 0
    book_count: int = 0
    audiobook_count: int = 0
    truncated: bool = False
    error: Optional[str] = None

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
    progress: Optional[Dict[str, Any]] = None
    finished: bool = False
    finished_at: Optional[str] = None
    sidecar_warning: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class LibraryScanResult:
    """Full result of scanning configured book folders including warnings."""

    books: List[FolderBookItem] = field(default_factory=list)
    folder_statuses: List[FolderScanStatus] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class _FolderFilesCacheEntry:
    created_at: float
    root_path: str
    files: Tuple[Path, ...]
    truncated: bool
    error: Optional[str]
    root_stat: Optional[Tuple[int, int]]
    dir_stats: Tuple[Tuple[str, Optional[Tuple[int, int]]], ...]
    file_stats: Dict[str, Optional[_StatSignature]]


_SCAN_CACHE_LOCK = threading.RLock()
_FOLDER_FILES_CACHE: "OrderedDict[Tuple[str, int, int], _FolderFilesCacheEntry]" = OrderedDict()
_EPUB_META_CACHE: "OrderedDict[Tuple[str, int, int], Tuple[str, str, bool]]" = OrderedDict()
_AUDIO_META_CACHE: "OrderedDict[Tuple[str, int, int], Tuple[str, str, Optional[float], Optional[int], bool]]" = OrderedDict()
_SIDECAR_READ_CACHE: "OrderedDict[Tuple[str, int, int], Tuple[Optional[Dict[str, Any]], Optional[str]]]" = OrderedDict()
_DIRECTORY_INDEX_CACHE: "OrderedDict[Tuple[str, int, int], Dict[str, bool]]" = OrderedDict()
_SUBTITLE_CACHE: "OrderedDict[Tuple[str, int, int], List[Dict[str, Any]]]" = OrderedDict()


def _stat_signature(path: Path) -> Optional[_StatSignature]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (int(st.st_mtime_ns), int(st.st_size), float(st.st_mtime))


def _stat_key(signature: Optional[_StatSignature]) -> Optional[Tuple[int, int]]:
    if signature is None:
        return None
    return (signature[0], signature[1])


def _lru_get(
    cache: OrderedDict,
    key: Any,
) -> Any:
    value = cache.get(key)
    if value is not None:
        cache.move_to_end(key)
    return value


def _lru_set(cache: OrderedDict, key: Any, value: Any, max_entries: int) -> None:
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > max(1, max_entries):
        cache.popitem(last=False)


def invalidate_library_scan_cache() -> None:
    """Clear all cached library scans, metadata, and directory indexes.

    Called on explicit refresh and when a ``LibraryChangedEvent`` is observed
    so a completed conversion or edited sidecar is picked up immediately.
    """
    with _SCAN_CACHE_LOCK:
        _FOLDER_FILES_CACHE.clear()
        _EPUB_META_CACHE.clear()
        _AUDIO_META_CACHE.clear()
        _SIDECAR_READ_CACHE.clear()
        _DIRECTORY_INDEX_CACHE.clear()
        _SUBTITLE_CACHE.clear()


def _iter_folder_files_with_stats(
    root: Path,
    *,
    max_depth: int = 3,
    max_files: int = DEFAULT_MAX_FILES_PER_FOLDER,
) -> Tuple[
    List[Path],
    bool,
    Optional[str],
    Dict[str, Optional[Tuple[int, int]]],
    Dict[str, Optional[_StatSignature]],
]:
    """Walk ``root`` safely up to ``max_depth`` skipping hidden directories.

    Returns ``(files, truncated, error_message, directory_stats, file_stats)``.
    """
    results: List[Path] = []
    dir_stats: Dict[str, Optional[Tuple[int, int]]] = {}
    file_stats: Dict[str, Optional[_StatSignature]] = {}
    try:
        if not root.exists():
            return results, False, "Folder does not exist", dir_stats, file_stats
        if not root.is_dir():
            return results, False, "Path is not a folder", dir_stats, file_stats
        # Probe directory readability upfront
        with os.scandir(root) as it:
            next(it, None)
    except PermissionError:
        return results, False, "Folder is not readable (permission denied)", dir_stats, file_stats
    except OSError as exc:
        return results, False, f"Cannot read folder: {exc}", dir_stats, file_stats

    root_depth = len(root.parts)
    truncated = False

    def _on_walk_error(_exc: OSError) -> None:
        pass

    for dirpath, dirnames, filenames in os.walk(root, onerror=_on_walk_error):
        current = Path(dirpath)
        current_sig = _stat_signature(current)
        dir_stats[str(current)] = _stat_key(current_sig)
        depth = len(current.parts) - root_depth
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
                file_path = current / fname
                results.append(file_path)
                file_stats[str(file_path)] = _stat_signature(file_path)
                if len(results) >= max_files:
                    truncated = True
                    return results, truncated, None, dir_stats, file_stats
    return results, truncated, None, dir_stats, file_stats


def _iter_folder_files(
    root: Path,
    *,
    max_depth: int = 3,
    max_files: int = DEFAULT_MAX_FILES_PER_FOLDER,
) -> Tuple[List[Path], bool, Optional[str]]:
    """Walk ``root`` safely up to ``max_depth`` skipping hidden directories.

    Returns ``(files, truncated, error_message)``.
    """
    files, truncated, error, _, _ = _iter_folder_files_with_stats(
        root, max_depth=max_depth, max_files=max_files
    )
    return files, truncated, error


def _folder_cache_entry_valid(entry: _FolderFilesCacheEntry) -> bool:
    if _stat_key(_stat_signature(Path(entry.root_path))) != entry.root_stat:
        return False
    # Directories were captured as string paths with their mtime+size keys.
    for dir_path, expected in entry.dir_stats:
        current = _stat_key(_stat_signature(Path(dir_path)))
        if current != expected:
            return False
    for file_path, expected in entry.file_stats.items():
        current = _stat_key(_stat_signature(Path(file_path)))
        if current != _stat_key(expected):
            return False
    return True


def _get_folder_files_cached(
    root: Path,
    *,
    max_depth: int = 3,
    max_files: int = DEFAULT_MAX_FILES_PER_FOLDER,
    refresh: bool = False,
) -> _FolderFilesCacheEntry:
    cache_key = (str(root), int(max_depth), int(max_files))
    now = time.monotonic()
    if not refresh:
        with _SCAN_CACHE_LOCK:
            cached = _lru_get(_FOLDER_FILES_CACHE, cache_key)
            if cached is not None:
                age = now - cached.created_at
                if age < _SCAN_CACHE_TTL_SECONDS and _folder_cache_entry_valid(cached):
                    return cached

    files, truncated, error, dir_stats, file_stats = _iter_folder_files_with_stats(
        root, max_depth=max_depth, max_files=max_files
    )
    root_stat = _stat_key(_stat_signature(root))
    entry = _FolderFilesCacheEntry(
        created_at=time.monotonic(),
        root_path=str(root),
        files=tuple(files),
        truncated=truncated,
        error=error,
        root_stat=root_stat,
        dir_stats=tuple(dir_stats.items()),
        file_stats=file_stats,
    )
    with _SCAN_CACHE_LOCK:
        _lru_set(_FOLDER_FILES_CACHE, cache_key, entry, _SCAN_CACHE_MAX_ENTRIES)
    return entry


def _directory_index(parent: Path, *, refresh: bool = False) -> Dict[str, bool]:
    """Return cached ``name -> is_file`` entries for one directory."""
    parent_sig = _stat_key(_stat_signature(parent))
    if parent_sig is None:
        return {}
    cache_key = (str(parent), parent_sig[0], parent_sig[1])
    if not refresh:
        with _SCAN_CACHE_LOCK:
            cached = _lru_get(_DIRECTORY_INDEX_CACHE, cache_key)
            if cached is not None:
                return cached
    index: Dict[str, bool] = {}
    try:
        with os.scandir(parent) as it:
            for entry in it:
                try:
                    index[entry.name] = bool(entry.is_file())
                except OSError:
                    index[entry.name] = False
    except OSError:
        return {}
    with _SCAN_CACHE_LOCK:
        _lru_set(_DIRECTORY_INDEX_CACHE, cache_key, index, _DIRECTORY_INDEX_MAX_ENTRIES)
    return index


def _index_has_file(index: Optional[Mapping[str, bool]], path: Path) -> Optional[bool]:
    if index is None:
        return None
    return index.get(path.name)


def _find_sibling_subtitle(
    audio_path: Path, *, directory_index: Optional[Mapping[str, bool]] = None
) -> Optional[Path]:
    for ext in (".srt", ".vtt", ".ass"):
        candidate = audio_path.with_suffix(ext)
        indexed = _index_has_file(directory_index, candidate)
        if indexed is False:
            continue
        if indexed is True:
            return candidate
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def _find_sibling_cover(
    audio_path: Path, *, directory_index: Optional[Mapping[str, bool]] = None
) -> Optional[Path]:
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        for candidate in (
            audio_path.with_name(f"{audio_path.stem}.cover{ext}"),
            audio_path.with_suffix(ext),
            audio_path.parent / f"cover{ext}",
        ):
            indexed = _index_has_file(directory_index, candidate)
            if indexed is False:
                continue
            if indexed is True:
                return candidate
            try:
                if candidate.is_file():
                    return candidate
            except OSError:
                continue
    return None


def _find_sibling_epub(
    audio_path: Path, *, directory_index: Optional[Mapping[str, bool]] = None
) -> Optional[Path]:
    candidate = audio_path.with_suffix(".epub")
    indexed = _index_has_file(directory_index, candidate)
    if indexed is False:
        return None
    if indexed is True:
        return candidate
    try:
        if candidate.is_file():
            return candidate
    except OSError:
        return None
    return None


def configured_book_folders(settings: Mapping[str, Any]) -> List[str]:
    """Return deduplicated user-selected Main Book Folders only (no app storage dirs)."""
    deduped: List[str] = []
    seen: set[str] = set()
    for raw in settings.get("book_folders") or []:
        cleaned = str(raw or "").strip()
        if not cleaned:
            continue
        try:
            resolved = str(Path(cleaned).expanduser().resolve())
        except Exception:
            resolved = cleaned
        if resolved in seen:
            continue
        seen.add(resolved)
        deduped.append(cleaned)
    return deduped


def default_scan_folders(
    settings: Mapping[str, Any],
    outputs_dir: Optional[Path] = None,
) -> List[str]:
    """Backwards-compatible alias; library scans use ``configured_book_folders``."""
    del outputs_dir
    return configured_book_folders(settings)


def _read_epub_quick_meta(path: Path) -> tuple[str, str, bool]:
    """Fast OPF metadata peek inside an EPUB zip without loading full chapters."""
    title = path.stem
    author = ""
    has_cover = False
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if len(zf.infolist()) > 10_000:
                return title, author, has_cover
            names = zf.namelist()
            has_cover = any("cover" in n.lower() and n.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) for n in names)
            opf_name = next((n for n in names if n.lower().endswith(".opf")), None)
            if opf_name:
                # A crafted OPF entry must not balloon RAM during a
                # background library scan of an untrusted folder.
                try:
                    opf_size = zf.getinfo(opf_name).file_size
                except KeyError:
                    opf_size = 0
                if opf_size > 16 * 1024 * 1024:
                    return title, author, has_cover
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


def _read_epub_quick_meta_cached(
    path: Path, signature: Optional[_StatSignature]
) -> Tuple[str, str, bool]:
    if signature is None:
        return _read_epub_quick_meta(path)
    key = (str(path), signature[0], signature[1])
    with _SCAN_CACHE_LOCK:
        cached = _lru_get(_EPUB_META_CACHE, key)
    if cached is not None:
        return cached
    value = _read_epub_quick_meta(path)
    with _SCAN_CACHE_LOCK:
        _lru_set(_EPUB_META_CACHE, key, value, _METADATA_CACHE_MAX_ENTRIES)
    return value


def _read_audio_quick_meta_cached(
    path: Path, signature: Optional[_StatSignature]
) -> Tuple[str, str, Optional[float], Optional[int], bool]:
    if signature is None:
        return _read_audio_quick_meta(path)
    key = (str(path), signature[0], signature[1])
    with _SCAN_CACHE_LOCK:
        cached = _lru_get(_AUDIO_META_CACHE, key)
    if cached is not None:
        return cached
    value = _read_audio_quick_meta(path)
    with _SCAN_CACHE_LOCK:
        _lru_set(_AUDIO_META_CACHE, key, value, _METADATA_CACHE_MAX_ENTRIES)
    return value


def _read_sidecar_cached(
    audio_path: Path,
    *,
    directory_index: Optional[Mapping[str, bool]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    sidecar = sidecar_path_for_audio(audio_path)
    if directory_index is not None and directory_index.get(sidecar.name) is not True:
        return None, None
    try:
        st = os.stat(sidecar)
    except OSError:
        return None, None
    key = (str(sidecar), int(st.st_mtime_ns), int(st.st_size))
    with _SCAN_CACHE_LOCK:
        cached = _lru_get(_SIDECAR_READ_CACHE, key)
    if cached is not None:
        return cached
    value = read_book_sidecar_with_status(audio_path)
    with _SCAN_CACHE_LOCK:
        _lru_set(_SIDECAR_READ_CACHE, key, value, _METADATA_CACHE_MAX_ENTRIES)
    return value


def parse_subtitle_file_cached(path: Path) -> List[Dict[str, Any]]:
    """Parse a subtitle file with a small path+mtime+size cache."""
    p = Path(path)
    try:
        st = p.stat()
    except OSError:
        return []
    if not stat_module.S_ISREG(st.st_mode):
        return []
    key = (str(p), int(st.st_mtime_ns), int(st.st_size))
    with _SCAN_CACHE_LOCK:
        cached = _lru_get(_SUBTITLE_CACHE, key)
    if cached is not None:
        return [dict(cue) for cue in cached]
    from abogen.domain import subtitle_parser

    parsed = subtitle_parser.parse_subtitle_file(p)
    with _SCAN_CACHE_LOCK:
        _lru_set(
            _SUBTITLE_CACHE,
            key,
            [dict(cue) for cue in parsed],
            _SUBTITLE_CACHE_MAX_ENTRIES,
        )
    return [dict(cue) for cue in parsed]


def summarize_book_folders(
    folders: Sequence[str],
    *,
    max_files_per_folder: int = DEFAULT_MAX_FILES_PER_FOLDER,
    refresh: bool = False,
) -> List[BookFolderInfo]:
    """Return folder availability, readability, and file counts for configured main book folders."""
    if refresh:
        invalidate_library_scan_cache()
    summaries: List[BookFolderInfo] = []
    for raw in folders:
        cleaned = str(raw or "").strip()
        if not cleaned:
            continue
        p = Path(cleaned).expanduser()
        exists = False
        try:
            exists = p.is_dir()
        except OSError:
            exists = False
        book_count = 0
        audio_count = 0
        readable = exists
        error: Optional[str] = None
        truncated = False
        if exists:
            entry = _get_folder_files_cached(
                p, max_files=max_files_per_folder, refresh=refresh
            )
            if entry.error:
                readable = False
                error = entry.error
            else:
                truncated = entry.truncated
                for item in entry.files:
                    if item.suffix.lower() in SUPPORTED_AUDIO_EXTENSIONS:
                        audio_count += 1
                    else:
                        book_count += 1
        else:
            error = "Folder not found"
        summaries.append(
            BookFolderInfo(
                path=str(p),
                name=p.name or str(p),
                exists=exists,
                book_count=book_count,
                audiobook_count=audio_count,
                readable=readable,
                error=error,
                truncated=truncated,
            )
        )
    return summaries


def scan_book_folders_detailed(
    folders: Sequence[str],
    *,
    selected_folder: Optional[str] = None,
    kind_filter: Optional[str] = None,
    max_files_per_folder: int = DEFAULT_MAX_FILES_PER_FOLDER,
    refresh: bool = False,
) -> LibraryScanResult:
    """Scan configured book folders safely, returning items, folder status, and warnings."""
    if refresh:
        invalidate_library_scan_cache()

    target_folders: List[str] = []
    sel_norm = None
    if selected_folder:
        try:
            sel_norm = str(Path(selected_folder).expanduser().resolve())
        except Exception:
            sel_norm = selected_folder

    for raw in folders:
        cleaned = str(raw or "").strip()
        if not cleaned:
            continue
        try:
            resolved = str(Path(cleaned).expanduser().resolve())
        except Exception:
            resolved = cleaned
        if sel_norm and resolved != sel_norm:
            continue
        target_folders.append(cleaned)

    items: List[FolderBookItem] = []
    statuses: List[FolderScanStatus] = []
    warnings: List[str] = []
    seen_paths: set[str] = set()

    for folder_str in target_folders:
        root = Path(folder_str).expanduser()
        entry = _get_folder_files_cached(
            root,
            max_files=max_files_per_folder,
            refresh=refresh,
        )
        files = list(entry.files)
        truncated = entry.truncated
        walk_error = entry.error
        if walk_error is not None:
            exists = False
            try:
                exists = root.exists()
            except OSError:
                exists = False
            statuses.append(
                FolderScanStatus(
                    path=str(root),
                    name=root.name or str(root),
                    exists=exists,
                    readable=False,
                    error=walk_error,
                )
            )
            warnings.append(f"{root.name or root}: {walk_error}")
            continue

        if truncated:
            warnings.append(
                f"{root.name or root}: Showing first {max_files_per_folder} items in this large folder."
            )

        folder_books = 0
        folder_audio = 0
        dir_indices: Dict[Path, Dict[str, bool]] = {}
        for file_path in files:
            try:
                resolved_str = str(file_path.resolve())
            except OSError:
                resolved_str = str(file_path)
            if resolved_str in seen_paths:
                continue
            seen_paths.add(resolved_str)
            ext = file_path.suffix.lower()
            is_audio = ext in SUPPORTED_AUDIO_EXTENSIONS
            if is_audio:
                folder_audio += 1
            else:
                folder_books += 1

            kind = "audiobook" if is_audio else "source"
            if kind_filter and kind != kind_filter:
                continue

            signature = entry.file_stats.get(str(file_path))
            if signature is None:
                signature = _stat_signature(file_path)
            if signature is None:
                # Skip inaccessible / broken symlink entries safely
                continue
            size_bytes = int(signature[1])
            modified_at = float(signature[2])

            parent = file_path.parent
            directory_index = dir_indices.get(parent)
            if directory_index is None:
                directory_index = _directory_index(parent, refresh=refresh)
                dir_indices[parent] = directory_index

            title = file_path.stem
            author = ""
            duration: Optional[float] = None
            chapter_count: Optional[int] = None
            has_cover = False
            book_id = stable_book_id_for_path(file_path) if is_audio else f"src:{resolved_str}"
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
            progress: Optional[Dict[str, Any]] = None
            finished = False
            finished_at: Optional[str] = None
            sidecar_warning: Optional[str] = None

            if ext == ".epub":
                title, author, has_cover = _read_epub_quick_meta_cached(file_path, signature)
                # A source book can share the `<stem>.abogen.json` sidecar
                # with its audiobook; surface its finished mark too.
                src_sidecar, _ = _read_sidecar_cached(
                    file_path, directory_index=directory_index
                )
                if src_sidecar:
                    finished = bool(src_sidecar.get("finished", False))
                    finished_at = (
                        str(src_sidecar["finished_at"]) if src_sidecar.get("finished_at") else None
                    )
                    if isinstance(src_sidecar.get("progress"), dict):
                        progress = src_sidecar.get("progress")
            elif is_audio:
                sidecar, sidecar_warning = _read_sidecar_cached(
                    file_path, directory_index=directory_index
                )
                if sidecar_warning:
                    warnings.append(f"{file_path.name}: {sidecar_warning}")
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
                    progress = sidecar.get("progress") if isinstance(sidecar.get("progress"), dict) else None
                    finished = bool(sidecar.get("finished", False))
                    finished_at = str(sidecar["finished_at"]) if sidecar.get("finished_at") else None
                    has_cover = bool(cover_path)

                if not has_sidecar or duration is None or not has_cover:
                    m_title, m_author, m_dur, m_ch_count, m_cover = _read_audio_quick_meta_cached(
                        file_path, signature
                    )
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
                    sib_sub = _find_sibling_subtitle(
                        file_path, directory_index=directory_index
                    )
                    if sib_sub:
                        subtitle_path = str(sib_sub)
                if not epub_path:
                    sib_epub = _find_sibling_epub(
                        file_path, directory_index=directory_index
                    )
                    if sib_epub:
                        epub_path = str(sib_epub)
                if not cover_path:
                    sib_cover = _find_sibling_cover(
                        file_path, directory_index=directory_index
                    )
                    if sib_cover:
                        cover_path = str(sib_cover)
                        has_cover = True
            elif not is_audio and ext != ".epub":
                # Other source files (PDF/TXT/...) can carry the same mark.
                src_sidecar, _ = _read_sidecar_cached(
                    file_path, directory_index=directory_index
                )
                if src_sidecar:
                    finished = bool(src_sidecar.get("finished", False))
                    finished_at = (
                        str(src_sidecar["finished_at"]) if src_sidecar.get("finished_at") else None
                    )
                    if isinstance(src_sidecar.get("progress"), dict):
                        progress = src_sidecar.get("progress")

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
                    progress=progress,
                    finished=finished,
                    finished_at=finished_at,
                    sidecar_warning=sidecar_warning,
                )
            )

        statuses.append(
            FolderScanStatus(
                path=str(root),
                name=root.name or str(root),
                exists=True,
                readable=True,
                item_count=folder_books + folder_audio,
                book_count=folder_books,
                audiobook_count=folder_audio,
                truncated=truncated,
            )
        )

    items.sort(key=lambda item: item.modified_at, reverse=True)
    return LibraryScanResult(books=items, folder_statuses=statuses, warnings=warnings)


def scan_book_folders(
    folders: Sequence[str],
    *,
    selected_folder: Optional[str] = None,
    kind_filter: Optional[str] = None,
    refresh: bool = False,
) -> List[FolderBookItem]:
    """Scan configured book folders and return discovered books and audiobooks."""
    return scan_book_folders_detailed(
        folders,
        selected_folder=selected_folder,
        kind_filter=kind_filter,
        refresh=refresh,
    ).books


__all__ = [
    "ALL_LIBRARY_EXTENSIONS",
    "BookFolderInfo",
    "DEFAULT_MAX_FILES_PER_FOLDER",
    "FolderBookItem",
    "FolderScanStatus",
    "LibraryScanResult",
    "SUPPORTED_AUDIO_EXTENSIONS",
    "SUPPORTED_BOOK_EXTENSIONS",
    "configured_book_folders",
    "default_scan_folders",
    "invalidate_library_scan_cache",
    "parse_subtitle_file_cached",
    "scan_book_folders",
    "scan_book_folders_detailed",
    "summarize_book_folders",
]
