"""Library book folders configuration, dynamic scanning, and safe local audio streaming."""

from __future__ import annotations

import asyncio
import mimetypes
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.security import resolve_allowed_path
from abogen.application.book_folders import (
    ALL_LIBRARY_EXTENSIONS,
    SUPPORTED_AUDIO_EXTENSIONS,
    configured_book_folders,
    scan_book_folders_detailed,
    summarize_book_folders,
)
from abogen.application.book_sidecar import (
    read_book_sidecar,
    stable_book_id_for_path,
    update_book_sidecar_finished,
)
from abogen.application.events import LibraryChangedEvent

router = APIRouter(prefix="/api/library", tags=["library"])


class AddBookFolderRequest(BaseModel):
    path: str


class BookFinishedRequest(BaseModel):
    path: str
    finished: bool


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def _get_folders(runtime: AppRuntime) -> List[str]:
    return configured_book_folders(runtime.settings_service.get_all())


def _jailed_folders(runtime: AppRuntime, folders: List[str]) -> List[str]:
    """Configured book folders usable in this mode.

    In remote (non-local) mode the filesystem jail is anchored to the
    operator-supplied ``fs_roots`` (uploads/outputs/media roots from the
    environment). Book folders are settings data an API caller can
    PATCH, so they must never *expand* the jail: folders outside the
    roots are ignored rather than appended to ``runtime.fs_roots``.
    """
    if runtime.local_machine:
        return list(folders)
    roots = [Path(r).resolve() for r in runtime.fs_roots]
    usable: List[str] = []
    for item in folders:
        try:
            resolved = Path(item).expanduser().resolve()
        except OSError:
            continue
        if any(resolved == root or resolved.is_relative_to(root) for root in roots):
            usable.append(item)
    return usable


@router.get("/folders")
async def list_book_folders(request: Request) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    folders = _jailed_folders(runtime, _get_folders(runtime))
    infos = await asyncio.to_thread(summarize_book_folders, folders)
    return {"folders": [info.to_dict() for info in infos]}


@router.post("/folders", status_code=201)
async def add_book_folder(payload: AddBookFolderRequest, request: Request) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    target = resolve_allowed_path(payload.path, runtime)
    if not target.exists():
        raise HTTPException(status_code=404, detail="Folder not found")
    if not target.is_dir():
        raise HTTPException(status_code=400, detail="Path is not a folder")

    resolved_str = str(target)
    current = _get_folders(runtime)
    if resolved_str not in current:
        current.append(resolved_str)
        runtime.settings_service.update({"book_folders": current})
    runtime.event_bus.publish(LibraryChangedEvent(reason="folders_updated"))
    infos = await asyncio.to_thread(summarize_book_folders, current)
    return {"folders": [info.to_dict() for info in infos]}


@router.delete("/folders")
async def remove_book_folder(request: Request, path: str = Query(...)) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    target_norm = str(Path(path).expanduser().resolve())
    current = _get_folders(runtime)
    updated = [
        item
        for item in current
        if item != path and str(Path(item).expanduser().resolve()) != target_norm
    ]
    runtime.settings_service.update({"book_folders": updated})
    runtime.event_bus.publish(LibraryChangedEvent(reason="folders_updated"))
    infos = await asyncio.to_thread(summarize_book_folders, updated)
    return {"folders": [info.to_dict() for info in infos]}


@router.get("/folders/books")
async def list_folder_books(
    request: Request,
    folder: Optional[str] = Query(default=None),
    kind: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    folders = _jailed_folders(runtime, _get_folders(runtime))
    scan = await asyncio.to_thread(
        scan_book_folders_detailed,
        folders,
        selected_folder=folder,
        kind_filter=kind,
    )
    return {
        "books": [b.to_dict() for b in scan.books],
        "folder_statuses": [s.to_dict() for s in scan.folder_statuses],
        "warnings": list(scan.warnings),
    }


def _get_allowed_library_roots(runtime: AppRuntime) -> List[Path]:
    roots: List[Path] = []
    for f in _jailed_folders(runtime, _get_folders(runtime)):
        try:
            roots.append(Path(f).expanduser().resolve())
        except OSError:
            continue
    return roots


def _assert_inside_library_roots(candidate: Path, runtime: AppRuntime) -> Path:
    resolved = candidate.expanduser().resolve()
    roots = _get_allowed_library_roots(runtime)
    if not any(resolved == root or resolved.is_relative_to(root) for root in roots):
        raise HTTPException(status_code=403, detail="File is outside configured book folders")
    return resolved


@router.get("/books")
async def list_library_books(
    request: Request,
    folder: Optional[str] = Query(default=None),
    kind: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    """Dynamically scan ONLY the user's configured Main Book Folders using ``.abogen.json``."""
    runtime = _get_runtime(request)
    folders = _jailed_folders(runtime, _get_folders(runtime))

    scan = await asyncio.to_thread(
        scan_book_folders_detailed,
        folders,
        selected_folder=folder,
        kind_filter=kind,
    )

    jobs_by_audio: Dict[str, str] = {}
    for job in runtime.job_manager.list_jobs(limit=500):
        if job.result.audio_path:
            try:
                jobs_by_audio[str(Path(job.result.audio_path).expanduser().resolve())] = job.id
            except Exception:
                pass

    out: List[Dict[str, Any]] = []
    for item in scan.books:
        d = item.to_dict()
        if not d.get("job_id"):
            try:
                matched_job_id = jobs_by_audio.get(str(Path(item.path).expanduser().resolve()))
                if matched_job_id:
                    d["job_id"] = matched_job_id
            except Exception:
                pass
        encoded_path = urllib.parse.quote(item.path, safe="")
        d["audio_url"] = (
            f"/api/library/folders/audio?path={encoded_path}"
            if item.kind == "audiobook"
            else None
        )
        d["cover_url"] = (
            f"/api/library/folders/cover?path={encoded_path}"
            if item.has_cover
            else None
        )
        out.append(d)

    return {
        "books": out,
        "folders": folders,
        "folder_statuses": [s.to_dict() for s in scan.folder_statuses],
        "warnings": list(scan.warnings),
    }


@router.put("/books/finished")
@router.post("/books/finished")
async def set_book_finished(payload: BookFinishedRequest, request: Request) -> Dict[str, Any]:
    """Mark/unmark a Library book as finished in its ``.abogen.json`` sidecar.

    The mark lives next to the book's audio (never in app storage) and
    existing sidecar data is preserved; a malformed sidecar is refused.
    """
    runtime = _get_runtime(request)
    candidate = _assert_inside_library_roots(Path(payload.path), runtime)
    if not candidate.is_file() or candidate.suffix.lower() not in ALL_LIBRARY_EXTENSIONS:
        raise HTTPException(status_code=404, detail="Book not found")

    result, warning = await asyncio.to_thread(
        update_book_sidecar_finished,
        candidate,
        bool(payload.finished),
        fallback_meta={"title": candidate.stem},
    )
    if result is None:
        raise HTTPException(status_code=400, detail=warning or "Could not update book")
    runtime.event_bus.publish(LibraryChangedEvent(reason="book_finished_updated"))
    return {
        "path": str(candidate),
        "finished": bool(payload.finished),
        "finished_at": result.get("finished_at"),
        "book_id": stable_book_id_for_path(candidate),
    }


@router.get("/folders/audio")
def stream_folder_audio(request: Request, path: str = Query(...)) -> FileResponse:
    runtime = _get_runtime(request)
    candidate = _assert_inside_library_roots(Path(path), runtime)
    if not candidate.is_file() or candidate.suffix.lower() not in SUPPORTED_AUDIO_EXTENSIONS:
        raise HTTPException(status_code=404, detail="Audio file not found")
    media_type, _ = mimetypes.guess_type(str(candidate))
    return FileResponse(
        path=candidate,
        filename=candidate.name,
        media_type=media_type or "application/octet-stream",
    )


@router.get("/folders/epub")
def stream_folder_epub(request: Request, path: str = Query(...)) -> FileResponse:
    runtime = _get_runtime(request)
    candidate = _assert_inside_library_roots(Path(path), runtime)
    if not candidate.is_file() or candidate.suffix.lower() != ".epub":
        raise HTTPException(status_code=404, detail="EPUB file not found")
    return FileResponse(
        path=candidate,
        filename=candidate.name,
        media_type="application/epub+zip",
    )


def _locate_folder_cover(
    candidate: Path,
    sidecar: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[Optional[Path], Optional[bytes], str]]:
    """Return ``(file_path, image_bytes, media_type)`` when a book cover exists."""
    if candidate.suffix.lower() in SUPPORTED_AUDIO_EXTENSIONS:
        resolved_sidecar = sidecar if sidecar is not None else read_book_sidecar(candidate)
        if resolved_sidecar and resolved_sidecar.get("cover_path"):
            cp = Path(resolved_sidecar["cover_path"])
            if cp.is_file():
                media_type, _ = mimetypes.guess_type(str(cp))
                return cp, None, media_type or "image/jpeg"

        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            for sib in (
                candidate.with_name(f"{candidate.stem}.cover{ext}"),
                candidate.with_suffix(ext),
                candidate.parent / f"cover{ext}",
            ):
                if sib.is_file():
                    media_type, _ = mimetypes.guess_type(str(sib))
                    return sib, None, media_type or "image/jpeg"

        try:
            from mutagen import File as MutagenFile  # type: ignore[import-untyped]

            mf = MutagenFile(str(candidate))
            tags = getattr(mf, "tags", None)
            if tags:
                if "covr" in tags and tags["covr"]:
                    return None, bytes(tags["covr"][0]), "image/jpeg"
                for k in tags.keys():
                    if str(k).startswith("APIC"):
                        apic = tags[k]
                        declared = (getattr(apic, "mime", "") or "").lower()
                        # Never trust the tag-declared MIME type: a crafted
                        # audiobook could declare text/html and get script
                        # execution on direct navigation to the cover URL.
                        media_type = (
                            declared
                            if declared in _COVER_MEDIA_TYPES
                            else "application/octet-stream"
                        )
                        return (
                            None,
                            bytes(getattr(apic, "data", b"")),
                            media_type,
                        )
        except Exception:
            pass

    if candidate.suffix.lower() == ".epub":
        try:
            from ebooklib import epub
            from abogen.domain.metadata_extraction import extract_book_metadata_epub
            from abogen.utils import validate_epub_archive

            validate_epub_archive(candidate)
            book = epub.read_epub(str(candidate))
            meta = extract_book_metadata_epub(book)
            cover_bytes = meta.get("cover_image")
            if cover_bytes:
                return None, bytes(cover_bytes), "image/jpeg"
        except Exception:
            pass

    return None


_COVER_MEDIA_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
    "image/avif",
}


def _safe_cover_media_type(declared: Optional[str]) -> str:
    normalized = (declared or "").lower()
    return normalized if normalized in _COVER_MEDIA_TYPES else "application/octet-stream"


@router.get("/folders/cover")
def get_folder_cover(request: Request, path: str = Query(...)) -> Response:
    runtime = _get_runtime(request)
    candidate = _assert_inside_library_roots(Path(path), runtime)
    if not candidate.is_file() or candidate.suffix.lower() not in ALL_LIBRARY_EXTENSIONS:
        raise HTTPException(status_code=404, detail="Book not found")

    cover = _locate_folder_cover(candidate)
    if cover is None:
        raise HTTPException(status_code=404, detail="Cover image not found")

    file_path, image_bytes, media_type = cover
    media_type = _safe_cover_media_type(media_type)
    if file_path is not None:
        # Re-jail the resolved file (sidecar pointers and symlinks must
        # stay inside the configured book folders) like audio/epub do.
        jailed = _assert_inside_library_roots(Path(file_path), runtime)
        return FileResponse(jailed, media_type=media_type)
    return Response(content=image_bytes or b"", media_type=media_type)


def _match_chapter_for_time(chapters: List[Dict[str, Any]], t: float) -> Dict[str, Any]:
    """Match a cue timestamp ``t`` to its chapter using half-open intervals."""
    for idx, ch in enumerate(chapters):
        start = float(ch.get("start", 0.0))
        end = float(ch.get("end", 1e12))
        is_last = idx == len(chapters) - 1
        if start <= t < end or (is_last and start <= t <= end):
            return ch
    if t >= float(chapters[-1].get("end", 0.0)):
        return chapters[-1]
    return chapters[0]


@router.get("/folders/reader/manifest")
def folder_reader_manifest(request: Request, path: str = Query(...)) -> Dict[str, Any]:
    """Build a ReaderManifest from an on-disk audiobook file, sidecar, and subtitle."""
    runtime = _get_runtime(request)
    candidate = _assert_inside_library_roots(Path(path), runtime)
    if not candidate.is_file() or candidate.suffix.lower() not in SUPPORTED_AUDIO_EXTENSIONS:
        raise HTTPException(status_code=404, detail="Audiobook not found")

    sidecar = read_book_sidecar(candidate) or {}
    book_id = str(sidecar.get("book_id") or stable_book_id_for_path(candidate))
    title = str(sidecar.get("title") or candidate.stem)
    author = str(sidecar.get("author") or "")
    chapters = list(sidecar.get("chapters") or [])

    def _inside_library(candidate_path: Path) -> Optional[Path]:
        """Resolved path when it (and any symlink target) stays inside
        the configured book folders; sidecar pointers get no free pass."""
        try:
            return _assert_inside_library_roots(candidate_path, runtime)
        except HTTPException:
            return None

    subtitle_path: Optional[Path] = None
    if sidecar.get("subtitle_path"):
        sp = _inside_library(Path(sidecar["subtitle_path"]))
        if sp is not None and sp.is_file():
            subtitle_path = sp
    if subtitle_path is None:
        for ext in (".srt", ".vtt", ".ass"):
            sib = _inside_library(candidate.with_suffix(ext))
            if sib is not None and sib.is_file():
                subtitle_path = sib
                break

    epub_path: Optional[Path] = None
    if sidecar.get("epub_path"):
        ep = _inside_library(Path(sidecar["epub_path"]))
        if ep is not None and ep.is_file():
            epub_path = ep
    if epub_path is None:
        sib_ep = _inside_library(candidate.with_suffix(".epub"))
        if sib_ep is not None and sib_ep.is_file():
            epub_path = sib_ep

    cues: List[Dict[str, Any]] = []
    if subtitle_path is not None:
        from abogen.domain.subtitle_parser import parse_subtitle_file

        parsed = parse_subtitle_file(subtitle_path)
        for cue in parsed:
            if chapters:
                t = float(cue.get("start", 0.0))
                ch_match = _match_chapter_for_time(chapters, t)
                cue["chapter_index"] = max(0, int(ch_match.get("chapter_index", ch_match.get("index", 0))))
            else:
                cue["chapter_index"] = 0
        cues = parsed

    if not chapters:
        dur = float(sidecar.get("duration_seconds") or 0.0)
        chapters = [
            {
                "index": 0,
                "title": title,
                "start": 0.0,
                "end": dur,
                "duration": dur,
                "ready": True,
                "status": "ready",
            }
        ]
    else:
        for ch in chapters:
            ch.setdefault("ready", True)
            ch.setdefault("status", "ready")

    encoded_path = urllib.parse.quote(str(candidate), safe="")
    has_cover = _locate_folder_cover(candidate, sidecar) is not None
    epub_url = (
        f"/api/library/folders/epub?path={urllib.parse.quote(str(epub_path), safe='')}"
        if epub_path is not None
        else None
    )
    return {
        "job_id": str(sidecar.get("job_id") or ""),
        "book_id": book_id,
        "title": title,
        "author": author,
        "status": "completed",
        "progress": 1.0,
        "is_live": False,
        "audio_url": f"/api/library/folders/audio?path={encoded_path}",
        "cover_url": f"/api/library/folders/cover?path={encoded_path}" if has_cover else None,
        "epub_url": epub_url,
        "subtitle_urls": [],
        "chapters": chapters,
        "live_chunks": [],
        "cues": cues,
        "metadata": sidecar,
    }
