"""Library book folders configuration, scanning, and safe local audio streaming."""

from __future__ import annotations

import mimetypes
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.security import resolve_allowed_path
from abogen.application.book_folders import (
    ALL_LIBRARY_EXTENSIONS,
    SUPPORTED_AUDIO_EXTENSIONS,
    default_scan_folders,
    scan_book_folders,
    summarize_book_folders,
)
from abogen.application.book_sidecar import read_book_sidecar, stable_book_id_for_path

router = APIRouter(prefix="/api/library", tags=["library"])


class AddBookFolderRequest(BaseModel):
    path: str


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def _get_folders(runtime: AppRuntime) -> List[str]:
    raw = runtime.settings_service.get_all().get("book_folders") or []
    return [str(p).strip() for p in raw if str(p).strip()]


def _ensure_roots_include(runtime: AppRuntime, folder_path: Path) -> None:
    resolved = folder_path.resolve()
    if all(Path(r).resolve() != resolved for r in runtime.fs_roots):
        runtime.fs_roots.append(resolved)


@router.get("/folders")
def list_book_folders(request: Request) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    folders = _get_folders(runtime)
    return {"folders": [info.to_dict() for info in summarize_book_folders(folders)]}


@router.post("/folders", status_code=201)
def add_book_folder(payload: AddBookFolderRequest, request: Request) -> Dict[str, Any]:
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
    _ensure_roots_include(runtime, target)
    return {"folders": [info.to_dict() for info in summarize_book_folders(current)]}


@router.delete("/folders")
def remove_book_folder(request: Request, path: str = Query(...)) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    target_norm = str(Path(path).expanduser().resolve())
    current = _get_folders(runtime)
    updated = [
        item
        for item in current
        if item != path and str(Path(item).expanduser().resolve()) != target_norm
    ]
    runtime.settings_service.update({"book_folders": updated})
    return {"folders": [info.to_dict() for info in summarize_book_folders(updated)]}


@router.get("/folders/books")
def list_folder_books(
    request: Request,
    folder: Optional[str] = Query(default=None),
    kind: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    runtime = _get_runtime(request)
    folders = _get_folders(runtime)
    for item in folders:
        p = Path(item).expanduser()
        if p.is_dir():
            _ensure_roots_include(runtime, p)
    books = scan_book_folders(folders, selected_folder=folder, kind_filter=kind)
    return {"books": [b.to_dict() for b in books]}


def _get_allowed_library_roots(runtime: AppRuntime) -> List[Path]:
    settings = runtime.settings_service.get_all()
    raw_folders = default_scan_folders(settings, runtime.outputs_dir)
    return [Path(f).expanduser().resolve() for f in raw_folders]


def _assert_inside_library_roots(candidate: Path, runtime: AppRuntime) -> Path:
    resolved = candidate.expanduser().resolve()
    roots = _get_allowed_library_roots(runtime)
    if not any(resolved == root or resolved.is_relative_to(root) for root in roots):
        raise HTTPException(status_code=403, detail="File is outside configured book folders")
    return resolved


@router.get("/books")
def list_library_books(
    request: Request,
    folder: Optional[str] = Query(default=None),
    kind: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    """Scan configured book folders and output directories using sidecar metadata."""
    runtime = _get_runtime(request)
    settings = runtime.settings_service.get_all()
    folders = default_scan_folders(settings, runtime.outputs_dir)
    for item in folders:
        p = Path(item).expanduser()
        if p.is_dir():
            _ensure_roots_include(runtime, p)
    books = scan_book_folders(folders, selected_folder=folder, kind_filter=kind)
    jobs_by_audio: Dict[str, str] = {}
    for job in runtime.job_manager.list_jobs(limit=500):
        if job.result.audio_path:
            try:
                jobs_by_audio[str(Path(job.result.audio_path).expanduser().resolve())] = job.id
            except Exception:
                pass

    out: List[Dict[str, Any]] = []
    for item in books:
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
    return {"books": out}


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


@router.get("/folders/cover")
def get_folder_cover(request: Request, path: str = Query(...)) -> Response:
    runtime = _get_runtime(request)
    candidate = _assert_inside_library_roots(Path(path), runtime)
    if not candidate.is_file() or candidate.suffix.lower() not in ALL_LIBRARY_EXTENSIONS:
        raise HTTPException(status_code=404, detail="Book not found")

    if candidate.suffix.lower() in SUPPORTED_AUDIO_EXTENSIONS:
        sidecar = read_book_sidecar(candidate)
        if sidecar and sidecar.get("cover_path"):
            cp = Path(sidecar["cover_path"])
            if cp.is_file():
                media_type, _ = mimetypes.guess_type(str(cp))
                return FileResponse(cp, media_type=media_type or "image/jpeg")

        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            for sib in (
                candidate.with_name(f"{candidate.stem}.cover{ext}"),
                candidate.with_suffix(ext),
                candidate.parent / f"cover{ext}",
            ):
                if sib.is_file():
                    media_type, _ = mimetypes.guess_type(str(sib))
                    return FileResponse(sib, media_type=media_type or "image/jpeg")

        try:
            from mutagen import File as MutagenFile  # type: ignore[import-untyped]

            mf = MutagenFile(str(candidate))
            tags = getattr(mf, "tags", None)
            if tags:
                if "covr" in tags and tags["covr"]:
                    covr = tags["covr"][0]
                    return Response(content=bytes(covr), media_type="image/jpeg")
                for k in tags.keys():
                    if str(k).startswith("APIC"):
                        apic = tags[k]
                        return Response(
                            content=bytes(getattr(apic, "data", b"")),
                            media_type=getattr(apic, "mime", "image/jpeg") or "image/jpeg",
                        )
        except Exception:
            pass

    if candidate.suffix.lower() == ".epub":
        try:
            from ebooklib import epub
            from abogen.domain.metadata_extraction import extract_book_metadata_epub

            book = epub.read_epub(str(candidate))
            meta = extract_book_metadata_epub(book)
            cover_bytes = meta.get("cover_image")
            if cover_bytes:
                return Response(content=cover_bytes, media_type="image/jpeg")
        except Exception:
            pass

    raise HTTPException(status_code=404, detail="Cover image not found")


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

    subtitle_path: Optional[Path] = None
    if sidecar.get("subtitle_path"):
        sp = Path(sidecar["subtitle_path"])
        if sp.is_file():
            subtitle_path = sp
    if subtitle_path is None:
        for ext in (".srt", ".vtt", ".ass"):
            sib = candidate.with_suffix(ext)
            if sib.is_file():
                subtitle_path = sib
                break

    cues: List[Dict[str, Any]] = []
    if subtitle_path is not None:
        from abogen.domain.subtitle_parser import parse_subtitle_file

        parsed = parse_subtitle_file(subtitle_path)
        for cue in parsed:
            if chapters:
                t = float(cue.get("start", 0.0))
                ch_match = next(
                    (
                        ch
                        for ch in chapters
                        if float(ch.get("start", 0.0)) <= t <= float(ch.get("end", 1e12))
                    ),
                    chapters[0],
                )
                cue["chapter_index"] = max(0, int(ch_match.get("index", 0)))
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
    return {
        "job_id": str(sidecar.get("job_id") or ""),
        "book_id": book_id,
        "title": title,
        "author": author,
        "status": "completed",
        "progress": 1.0,
        "is_live": False,
        "audio_url": f"/api/library/folders/audio?path={encoded_path}",
        "cover_url": f"/api/library/folders/cover?path={encoded_path}",
        "epub_url": None,
        "subtitle_urls": [],
        "chapters": chapters,
        "live_chunks": [],
        "cues": cues,
        "metadata": sidecar,
    }
