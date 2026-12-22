"""Library book folders configuration, dynamic scanning, and safe local audio streaming."""

from __future__ import annotations

import asyncio
import bisect
import mimetypes
import os
import shutil
import threading
import urllib.parse
import weakref
from functools import partial
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel

from abogen.adapters.http.deps import get_runtime, private_cache_headers
from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.security import resolve_allowed_path
from abogen.application.book_folders import (
    ALL_LIBRARY_EXTENSIONS,
    SUPPORTED_AUDIO_EXTENSIONS,
    configured_book_folders,
    invalidate_library_scan_cache,
    parse_subtitle_file_cached,
    scan_book_folders_detailed,
    summarize_book_folders,
)
from abogen.application.book_sidecar import (
    read_book_sidecar,
    sidecar_path_for_audio,
    stable_book_id_for_path,
    update_book_sidecar_finished,
)
from abogen.application.events import LibraryChangedEvent
from abogen.domain.output_paths import resolve_unique_path, sanitize_output_stem
from abogen.domain.path_utils import (
    is_path_within,
    normalize_path_key,
    path_relative_to,
)

router = APIRouter(prefix="/api/library", tags=["library"])


_LIBRARY_BINDING_LOCK = threading.Lock()
_LIBRARY_BOUND_EVENT_BUSES: "weakref.WeakSet[Any]" = weakref.WeakSet()


def _bind_library_cache_invalidation(runtime: AppRuntime) -> None:
    """Invalidate the library scan cache when a LibraryChangedEvent fires."""
    bus = getattr(runtime, "event_bus", None)
    if bus is None:
        return
    with _LIBRARY_BINDING_LOCK:
        try:
            if bus in _LIBRARY_BOUND_EVENT_BUSES:
                return
            _LIBRARY_BOUND_EVENT_BUSES.add(bus)
        except TypeError:
            return

    def _on_event(envelope: Any) -> None:
        if getattr(envelope, "type", None) == LibraryChangedEvent.EVENT_TYPE:
            invalidate_library_scan_cache()

    try:
        bus.subscribe(_on_event)
    except Exception:
        with _LIBRARY_BINDING_LOCK:
            try:
                _LIBRARY_BOUND_EVENT_BUSES.discard(bus)
            except TypeError:
                pass


class AddBookFolderRequest(BaseModel):
    path: str


class BookFinishedRequest(BaseModel):
    path: str
    finished: bool


class ImportDraftToLibraryRequest(BaseModel):
    draft_id: str
    folder: Optional[str] = None


def _env_cap_mb(name: str, default_mb: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "") or default_mb))
    except (TypeError, ValueError):
        return default_mb


_MAX_UPLOAD_BYTES = _env_cap_mb("ABOGEN_MAX_UPLOAD_MB", 2048) * 1024 * 1024


async def _stream_upload_to_path(
    upload: UploadFile, dest: Path, max_bytes: int
) -> int:
    """Copy an upload to disk in chunks, enforcing a hard byte cap."""
    await run_in_threadpool(partial(dest.parent.mkdir, parents=True, exist_ok=True))
    handle = await run_in_threadpool(dest.open, "wb")
    total = 0
    try:
        while True:
            chunk = await upload.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(status_code=413, detail="Uploaded file is too large")
            await run_in_threadpool(handle.write, chunk)
        await run_in_threadpool(handle.flush)
        return total
    finally:
        await run_in_threadpool(handle.close)


def _ensure_default_library_folder(runtime: AppRuntime) -> Path:
    """Create and register the default Library folder under outputs_dir if missing."""
    default_dir = (runtime.outputs_dir / "Library").resolve()
    default_dir.mkdir(parents=True, exist_ok=True)
    current = _get_folders(runtime)
    default_str = str(default_dir)
    default_norm = normalize_path_key(default_str)
    if not any(normalize_path_key(item) == default_norm for item in current):
        current.append(default_str)
        runtime.settings_service.update({"book_folders": current})
    runtime.event_bus.publish(LibraryChangedEvent(reason="folders_updated"))
    invalidate_library_scan_cache()
    return default_dir


def _resolve_target_library_folder(
    runtime: AppRuntime, requested_folder: Optional[str] = None
) -> Path:
    """Pick the target folder inside configured Library roots, creating default if empty."""
    cleaned = str(requested_folder or "").strip()
    if cleaned:
        target = _assert_inside_library_roots(
            _resolve_user_path(cleaned, runtime), runtime
        )
        if not target.exists() or not target.is_dir():
            raise HTTPException(status_code=404, detail="Library folder not found")
        return target
    folders = _jailed_folders(runtime, _get_folders(runtime))
    for item in folders:
        try:
            candidate = Path(item).expanduser().resolve()
            if candidate.is_dir():
                return candidate
        except OSError:
            continue
    return _ensure_default_library_folder(runtime)


def _get_folders(runtime: AppRuntime) -> List[str]:
    return configured_book_folders(runtime.settings_service.get_all())


def _public_library_path(path: Any, runtime: AppRuntime) -> str:
    raw = str(path or "")
    if not raw or runtime.local_machine:
        return raw
    try:
        resolved = Path(raw).expanduser().resolve()
    except OSError:
        return Path(raw).name or "."
    best: Optional[Tuple[int, str]] = None
    for root in runtime.fs_roots:
        try:
            root_path = Path(root).resolve()
        except OSError:
            continue
        rel = path_relative_to(resolved, root_path)
        if rel is not None:
            candidate = (
                len(root_path.parts),
                root_path.name or "." if rel == Path(".") else rel.as_posix(),
            )
            if best is None or candidate[0] > best[0]:
                best = candidate
    if best is not None:
        return best[1]
    return resolved.name or "."


def _resolve_user_path(raw: str, runtime: AppRuntime) -> Path:
    """Resolve a path supplied to the library API (absolute or public-relative)."""
    if runtime.local_machine:
        return resolve_allowed_path(raw, runtime)
    text = str(raw or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Path is required")
    candidate = Path(text).expanduser()
    if candidate.is_absolute():
        return resolve_allowed_path(text, runtime)
    resolved_roots: List[Path] = []
    for root in runtime.fs_roots:
        try:
            resolved_roots.append(Path(root).resolve())
        except OSError:
            continue
    candidates: List[Path] = []
    for root in resolved_roots:
        try:
            mapped = (root / candidate).resolve()
        except OSError:
            continue
        if is_path_within(mapped, root):
            candidates.append(mapped)
    for mapped in candidates:
        if mapped.exists():
            return resolve_allowed_path(str(mapped), runtime)
    if candidates:
        return resolve_allowed_path(str(candidates[0]), runtime)
    return resolve_allowed_path(text, runtime)


def _sanitize_folder_dict(info: Dict[str, Any], runtime: AppRuntime) -> Dict[str, Any]:
    if runtime.local_machine:
        return info
    cleaned = dict(info)
    if cleaned.get("path"):
        cleaned["path"] = _public_library_path(cleaned["path"], runtime)
    return cleaned


def _sanitize_status_dict(status: Dict[str, Any], runtime: AppRuntime) -> Dict[str, Any]:
    if runtime.local_machine:
        return status
    cleaned = dict(status)
    if cleaned.get("path"):
        cleaned["path"] = _public_library_path(cleaned["path"], runtime)
    return cleaned


def _sanitize_book_dict(book: Dict[str, Any], runtime: AppRuntime) -> Dict[str, Any]:
    if runtime.local_machine:
        return book
    cleaned = dict(book)
    for key in ("path", "folder", "subtitle_path", "cover_path", "epub_path"):
        if cleaned.get(key):
            cleaned[key] = _public_library_path(cleaned[key], runtime)
    book_id = str(cleaned.get("book_id") or "")
    if book_id.startswith("src:"):
        import hashlib

        digest = hashlib.sha256(book_id.encode("utf-8")).hexdigest()[:16]
        cleaned["book_id"] = f"src:{digest}"
    return cleaned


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
        if any(is_path_within(resolved, root) for root in roots):
            usable.append(item)
    return usable


@router.get("/folders")
async def list_book_folders(
    request: Request, refresh: bool = Query(default=False)
) -> Dict[str, Any]:
    runtime = get_runtime(request)
    _bind_library_cache_invalidation(runtime)
    folders = _jailed_folders(runtime, _get_folders(runtime))
    infos = await asyncio.to_thread(summarize_book_folders, folders, refresh=refresh)
    return {
        "folders": [
            _sanitize_folder_dict(info.to_dict(), runtime) for info in infos
        ]
    }


@router.post("/folders", status_code=201)
async def add_book_folder(payload: AddBookFolderRequest, request: Request) -> Dict[str, Any]:
    runtime = get_runtime(request)
    _bind_library_cache_invalidation(runtime)
    target = _resolve_user_path(payload.path, runtime)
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
    invalidate_library_scan_cache()
    infos = await asyncio.to_thread(summarize_book_folders, current)
    return {
        "folders": [
            _sanitize_folder_dict(info.to_dict(), runtime) for info in infos
        ]
    }


@router.delete("/folders")
async def remove_book_folder(request: Request, path: str = Query(...)) -> Dict[str, Any]:
    runtime = get_runtime(request)
    _bind_library_cache_invalidation(runtime)
    current = _get_folders(runtime)
    try:
        target_norm = normalize_path_key(_resolve_user_path(path, runtime))
    except HTTPException:
        target_norm = normalize_path_key(path)
    updated = [
        item
        for item in current
        if item != path and normalize_path_key(item) != target_norm
    ]
    runtime.settings_service.update({"book_folders": updated})
    runtime.event_bus.publish(LibraryChangedEvent(reason="folders_updated"))
    invalidate_library_scan_cache()
    infos = await asyncio.to_thread(summarize_book_folders, updated)
    return {
        "folders": [
            _sanitize_folder_dict(info.to_dict(), runtime) for info in infos
        ]
    }


@router.post("/folders/default", status_code=201)
async def create_default_library_folder(request: Request) -> Dict[str, Any]:
    """Create and link the default managed Library folder in outputs_dir."""
    runtime = get_runtime(request)
    _bind_library_cache_invalidation(runtime)
    default_dir = await asyncio.to_thread(_ensure_default_library_folder, runtime)
    folders = _jailed_folders(runtime, _get_folders(runtime))
    infos = await asyncio.to_thread(summarize_book_folders, folders)
    return {
        "folder": _public_library_path(default_dir, runtime),
        "folders": [
            _sanitize_folder_dict(info.to_dict(), runtime) for info in infos
        ],
    }


@router.post("/books/import", status_code=201)
async def import_library_book(
    request: Request,
    file: UploadFile = File(...),
    folder: Optional[str] = Form(default=None),
) -> Dict[str, Any]:
    """Upload a book or audiobook file directly into a Library folder."""
    runtime = get_runtime(request)
    _bind_library_cache_invalidation(runtime)
    raw_name = Path(file.filename or "").name
    ext = Path(raw_name).suffix.lower()
    if not raw_name or ext not in ALL_LIBRARY_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Upload an EPUB, PDF, TXT, Markdown, subtitle, or audio file.",
        )
    target_dir = await asyncio.to_thread(_resolve_target_library_folder, runtime, folder)
    stem = sanitize_output_stem(raw_name)
    unique_base = resolve_unique_path(
        str(target_dir), stem, "", allowed_extensions={ext.lstrip(".")}
    )
    dest = Path(f"{unique_base}{ext}")
    try:
        await _stream_upload_to_path(file, dest, _MAX_UPLOAD_BYTES)
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(
            status_code=500, detail="Could not save the uploaded file to the library."
        ) from exc

    runtime.event_bus.publish(LibraryChangedEvent(reason="book_imported"))
    invalidate_library_scan_cache()
    return {
        "path": _public_library_path(dest, runtime),
        "folder": _public_library_path(target_dir, runtime),
        "name": dest.name,
        "kind": "audiobook" if ext in SUPPORTED_AUDIO_EXTENSIONS else "source",
    }


@router.post("/books/import-draft", status_code=201)
async def import_draft_to_library(
    payload: ImportDraftToLibraryRequest, request: Request
) -> Dict[str, Any]:
    """Save a staged draft's source file or text directly into a Library folder."""
    runtime = get_runtime(request)
    _bind_library_cache_invalidation(runtime)
    draft = runtime.draft_service.get(payload.draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")

    target_dir = await asyncio.to_thread(
        _resolve_target_library_folder, runtime, payload.folder
    )
    source_path = draft.source_path
    if (
        source_path is not None
        and source_path.is_file()
        and source_path.suffix.lower() in ALL_LIBRARY_EXTENSIONS
    ):
        ext = source_path.suffix.lower()
        name_hint = draft.original_filename or source_path.name
        stem = sanitize_output_stem(name_hint)
        unique_base = resolve_unique_path(
            str(target_dir), stem, "", allowed_extensions={ext.lstrip(".")}
        )
        dest = Path(f"{unique_base}{ext}")
        await asyncio.to_thread(shutil.copy2, source_path, dest)
    else:
        ext = ".txt"
        tags = draft.metadata_tags or {}
        name_hint = str(
            tags.get("title") or draft.original_filename or "Book"
        )
        if not name_hint.lower().endswith(".txt"):
            name_hint = f"{name_hint}.txt"
        stem = sanitize_output_stem(name_hint)
        unique_base = resolve_unique_path(
            str(target_dir), stem, "", allowed_extensions={"txt"}
        )
        dest = Path(f"{unique_base}{ext}")
        enabled = [
            ch for ch in draft.chapters if ch.get("enabled", True) and str(ch.get("text") or "").strip()
        ]
        if enabled:
            text_body = "\n\n".join(str(ch.get("text") or "").strip() for ch in enabled)
        elif draft.direct_text:
            text_body = draft.direct_text
        else:
            text_body = "\n\n".join(
                str(ch.get("text") or "").strip()
                for ch in draft.chapters
                if str(ch.get("text") or "").strip()
            )
        await asyncio.to_thread(dest.write_text, text_body, encoding="utf-8")

    runtime.draft_service.delete(payload.draft_id)
    runtime.event_bus.publish(LibraryChangedEvent(reason="book_imported"))
    invalidate_library_scan_cache()
    return {
        "path": _public_library_path(dest, runtime),
        "folder": _public_library_path(target_dir, runtime),
        "name": dest.name,
        "kind": "audiobook" if ext in SUPPORTED_AUDIO_EXTENSIONS else "source",
    }


@router.delete("/books")
async def delete_library_book(
    request: Request, path: str = Query(...)
) -> Dict[str, Any]:
    """Delete a book or audiobook file (and its adjacent sidecar) from a Library folder."""
    runtime = get_runtime(request)
    _bind_library_cache_invalidation(runtime)
    candidate = _assert_inside_library_roots(
        _resolve_user_path(path, runtime), runtime
    )
    if not candidate.is_file() or candidate.suffix.lower() not in ALL_LIBRARY_EXTENSIONS:
        raise HTTPException(status_code=404, detail="Book not found")

    public_path = _public_library_path(candidate, runtime)
    sidecar = sidecar_path_for_audio(candidate)
    try:
        candidate.unlink()
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not delete file: {exc}") from exc

    try:
        if sidecar.is_file():
            jailed_sidecar = _assert_inside_library_roots(sidecar, runtime)
            jailed_sidecar.unlink(missing_ok=True)
    except (HTTPException, OSError):
        pass

    runtime.event_bus.publish(LibraryChangedEvent(reason="book_deleted"))
    invalidate_library_scan_cache()
    return {"deleted": True, "path": public_path}


@router.get("/folders/books")
async def list_folder_books(
    request: Request,
    folder: Optional[str] = Query(default=None),
    kind: Optional[str] = Query(default=None),
    refresh: bool = Query(default=False),
) -> Dict[str, Any]:
    runtime = get_runtime(request)
    _bind_library_cache_invalidation(runtime)
    folders = _jailed_folders(runtime, _get_folders(runtime))
    scan = await asyncio.to_thread(
        scan_book_folders_detailed,
        folders,
        selected_folder=folder,
        kind_filter=kind,
        refresh=refresh,
    )
    return {
        "books": [_sanitize_book_dict(b.to_dict(), runtime) for b in scan.books],
        "folder_statuses": [
            _sanitize_status_dict(s.to_dict(), runtime) for s in scan.folder_statuses
        ],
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
    if not any(is_path_within(resolved, root) for root in roots):
        raise HTTPException(status_code=403, detail="File is outside configured book folders")
    return resolved


@router.get("/books")
async def list_library_books(
    request: Request,
    folder: Optional[str] = Query(default=None),
    kind: Optional[str] = Query(default=None),
    refresh: bool = Query(default=False),
) -> Dict[str, Any]:
    """Dynamically scan ONLY the user's configured Main Book Folders using ``.abogen.json``."""
    runtime = get_runtime(request)
    _bind_library_cache_invalidation(runtime)
    folders = _jailed_folders(runtime, _get_folders(runtime))

    scan = await asyncio.to_thread(
        scan_book_folders_detailed,
        folders,
        selected_folder=folder,
        kind_filter=kind,
        refresh=refresh,
    )

    jobs_by_audio: Dict[str, str] = {}
    for job in runtime.job_manager.list_jobs(limit=500):
        if job.result.audio_path:
            try:
                jobs_by_audio[normalize_path_key(job.result.audio_path)] = job.id
            except Exception:
                pass

    out: List[Dict[str, Any]] = []
    for item in scan.books:
        d = item.to_dict()
        if not d.get("job_id"):
            try:
                matched_job_id = jobs_by_audio.get(normalize_path_key(item.path))
                if matched_job_id:
                    d["job_id"] = matched_job_id
            except Exception:
                pass
        d = _sanitize_book_dict(d, runtime)
        encoded_path = urllib.parse.quote(str(d.get("path") or ""), safe="")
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
        "folders": [_public_library_path(folder, runtime) for folder in folders],
        "folder_statuses": [
            _sanitize_status_dict(s.to_dict(), runtime) for s in scan.folder_statuses
        ],
        "warnings": list(scan.warnings),
    }


@router.put("/books/finished")
@router.post("/books/finished")
async def set_book_finished(payload: BookFinishedRequest, request: Request) -> Dict[str, Any]:
    """Mark/unmark a Library book as finished in its ``.abogen.json`` sidecar.

    The mark lives next to the book's audio (never in app storage) and
    existing sidecar data is preserved; a malformed sidecar is refused.
    """
    runtime = get_runtime(request)
    _bind_library_cache_invalidation(runtime)
    candidate = _assert_inside_library_roots(
        _resolve_user_path(payload.path, runtime), runtime
    )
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
    invalidate_library_scan_cache()
    return {
        "path": _public_library_path(candidate, runtime),
        "finished": bool(payload.finished),
        "finished_at": result.get("finished_at"),
        "book_id": stable_book_id_for_path(candidate),
    }


@router.get("/folders/audio")
def stream_folder_audio(request: Request, path: str = Query(...)) -> FileResponse:
    runtime = get_runtime(request)
    candidate = _assert_inside_library_roots(
        _resolve_user_path(path, runtime), runtime
    )
    if not candidate.is_file() or candidate.suffix.lower() not in SUPPORTED_AUDIO_EXTENSIONS:
        raise HTTPException(status_code=404, detail="Audio file not found")
    media_type, _ = mimetypes.guess_type(str(candidate))
    return FileResponse(
        path=candidate,
        filename=candidate.name,
        media_type=media_type or "application/octet-stream",
        headers=private_cache_headers(),
    )


@router.get("/folders/epub")
def stream_folder_epub(request: Request, path: str = Query(...)) -> FileResponse:
    runtime = get_runtime(request)
    candidate = _assert_inside_library_roots(
        _resolve_user_path(path, runtime), runtime
    )
    if not candidate.is_file() or candidate.suffix.lower() != ".epub":
        raise HTTPException(status_code=404, detail="EPUB file not found")
    return FileResponse(
        path=candidate,
        filename=candidate.name,
        media_type="application/epub+zip",
        headers=private_cache_headers(),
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
    runtime = get_runtime(request)
    candidate = _assert_inside_library_roots(
        _resolve_user_path(path, runtime), runtime
    )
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
        return FileResponse(
            jailed, media_type=media_type, headers=private_cache_headers()
        )
    return Response(
        content=image_bytes or b"",
        media_type=media_type,
        headers=private_cache_headers(),
    )


def _build_chapter_time_matcher(
    chapters: List[Dict[str, Any]],
) -> Callable[[float], Dict[str, Any]]:
    """Build a fast matcher preserving half-open interval semantics."""
    if not chapters:
        return lambda _t: {}

    raw_starts: List[float] = []
    raw_ends: List[float] = []
    for ch in chapters:
        start_raw = ch.get("start", 0.0)
        end_raw = ch.get("end", 1e12)
        raw_starts.append(float(start_raw) if start_raw is not None else 0.0)
        raw_ends.append(float(end_raw) if end_raw is not None else 1e12)

    sorted_non_overlapping = all(
        raw_starts[i] <= raw_starts[i + 1]
        and raw_ends[i] <= raw_starts[i + 1]
        for i in range(len(chapters) - 1)
    )
    if not sorted_non_overlapping:
        def _linear(t: float) -> Dict[str, Any]:
            for idx, ch in enumerate(chapters):
                start = raw_starts[idx]
                end = raw_ends[idx]
                is_last = idx == len(chapters) - 1
                if start <= t < end or (is_last and start <= t <= end):
                    return ch
            if t >= float(chapters[-1].get("end", 0.0) or 0.0):
                return chapters[-1]
            return chapters[0]

        return _linear

    last_end = raw_ends[-1]

    def _binary(t: float) -> Dict[str, Any]:
        pos = bisect.bisect_right(raw_starts, t) - 1
        if pos >= 0:
            start = raw_starts[pos]
            end = raw_ends[pos]
            if start <= t < end or (pos == len(chapters) - 1 and start <= t <= end):
                return chapters[pos]
        if t >= last_end:
            return chapters[-1]
        return chapters[0]

    return _binary


def _match_chapter_for_time(chapters: List[Dict[str, Any]], t: float) -> Dict[str, Any]:
    """Match a cue timestamp ``t`` to its chapter using half-open intervals."""
    if not chapters:
        return {}
    return _build_chapter_time_matcher(chapters)(t)


@router.get("/folders/reader/manifest")
def folder_reader_manifest(request: Request, path: str = Query(...)) -> Dict[str, Any]:
    """Build a ReaderManifest from an on-disk audiobook file, sidecar, and subtitle."""
    runtime = get_runtime(request)
    candidate = _assert_inside_library_roots(
        _resolve_user_path(path, runtime), runtime
    )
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
        parsed = parse_subtitle_file_cached(subtitle_path)
        matcher = _build_chapter_time_matcher(chapters) if chapters else None
        for cue in parsed:
            if matcher is not None:
                t = float(cue.get("start", 0.0))
                ch_match = matcher(t)
                cue["chapter_index"] = max(
                    0, int(ch_match.get("chapter_index", ch_match.get("index", 0)))
                )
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

    public_candidate = _public_library_path(candidate, runtime)
    encoded_path = urllib.parse.quote(public_candidate, safe="")
    has_cover = _locate_folder_cover(candidate, sidecar) is not None
    epub_url = (
        f"/api/library/folders/epub?path="
        f"{urllib.parse.quote(_public_library_path(epub_path, runtime), safe='')}"
        if epub_path is not None
        else None
    )
    public_metadata = dict(sidecar)
    if not runtime.local_machine:
        for key in (
            "sidecar_path",
            "subtitle_path",
            "cover_path",
            "epub_path",
            "subtitle_file",
            "cover_file",
            "epub_file",
        ):
            value = public_metadata.get(key)
            if isinstance(value, str) and value:
                public_metadata[key] = _public_library_path(value, runtime)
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
        "metadata": public_metadata,
    }
