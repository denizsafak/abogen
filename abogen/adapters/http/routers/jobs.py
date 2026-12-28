"""Jobs queue, control, artifact download (Range-enabled), and reader manifest endpoints."""

from __future__ import annotations

import bisect
import json
import mimetypes
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse

from abogen.adapters.http.deps import get_runtime, private_cache_headers, no_store_headers
from abogen.adapters.http.runtime import AppRuntime
from abogen.domain.voice_profiles import resolve_web_effective_language
from abogen.adapters.http.schemas import (
    BatchCreateJobsRequest,
    CreateJobRequest,
    JobEventsResponse,
    JobListResponse,
    JobResponse,
    JobSummaryResponse,
    RegenerateChapterRequest,
    ReorderJobRequest,
)
from abogen.adapters.http.security import resolve_allowed_path
from abogen.application.conversion_config import (
    ChapterChunkConfig,
    CoverConfig,
    Epub3ExportConfig,
    PronunciationConfig,
    SaveConfig,
    SubtitleConfig,
    SubtitleInputConfig,
    WordSubstitutionConfig,
)
from abogen.application.book_folders import parse_subtitle_file_cached
from abogen.application.conversion_request import ConversionRequest
from abogen.application.job_manager import JobStatus, ManagedJob
from abogen.application.storage import (
    _parse_language,
    _parse_output_format,
    _parse_save_mode,
    _parse_subtitle_format,
    _parse_subtitle_mode,
    request_from_dict,
    request_to_dict,
)

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


_METADATA_CACHE_LOCK = threading.RLock()
_METADATA_JSON_CACHE: "OrderedDict[Tuple[str, int, int], Dict[str, Any]]" = OrderedDict()
_METADATA_JSON_CACHE_MAX = 256


def _load_job_metadata_json(job: ManagedJob) -> Dict[str, Any]:
    meta_path = job.result.artifacts.get("metadata")
    if not meta_path:
        return {}
    path = Path(meta_path)
    try:
        st = path.stat()
    except OSError:
        return {}
    cache_key = (str(path), int(st.st_mtime_ns), int(st.st_size))
    with _METADATA_CACHE_LOCK:
        cached = _METADATA_JSON_CACHE.get(cache_key)
        if cached is not None:
            _METADATA_JSON_CACHE.move_to_end(cache_key)
            return cached
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    with _METADATA_CACHE_LOCK:
        _METADATA_JSON_CACHE[cache_key] = data
        _METADATA_JSON_CACHE.move_to_end(cache_key)
        while len(_METADATA_JSON_CACHE) > _METADATA_JSON_CACHE_MAX:
            _METADATA_JSON_CACHE.popitem(last=False)
    return data


def _public_path(value: Any, runtime: Optional[AppRuntime]) -> Any:
    if value is None:
        return None
    raw = str(value)
    if not raw:
        return raw
    if runtime is None or runtime.local_machine:
        return raw
    path = Path(raw)
    if not path.is_absolute():
        return raw
    try:
        resolved = path.resolve()
    except OSError:
        return path.name or "."
    best: Optional[tuple[int, str]] = None
    for root in runtime.fs_roots:
        try:
            root_path = Path(root).resolve()
        except OSError:
            continue
        if resolved == root_path:
            candidate = (len(root_path.parts), root_path.name or ".")
            if best is None or candidate[0] > best[0]:
                best = candidate
        elif resolved.is_relative_to(root_path):
            rel = resolved.relative_to(root_path).as_posix()
            candidate = (len(root_path.parts), rel)
            if best is None or candidate[0] > best[0]:
                best = candidate
    if best is not None:
        return best[1]
    return path.name or "."


def _sanitize_job_payload(
    payload: Dict[str, Any], runtime: Optional[AppRuntime]
) -> Dict[str, Any]:
    if runtime is None or runtime.local_machine:
        return payload
    result = payload.get("result")
    if isinstance(result, dict):
        result["audio_path"] = _public_path(result.get("audio_path"), runtime)
        result["epub_path"] = _public_path(result.get("epub_path"), runtime)
        if isinstance(result.get("subtitle_paths"), list):
            result["subtitle_paths"] = [
                _public_path(item, runtime) for item in result["subtitle_paths"]
            ]
        if isinstance(result.get("chapter_paths"), list):
            result["chapter_paths"] = [
                _public_path(item, runtime) for item in result["chapter_paths"]
            ]
        if isinstance(result.get("artifacts"), dict):
            result["artifacts"] = {
                str(k): _public_path(v, runtime)
                for k, v in result["artifacts"].items()
            }
    request_payload = payload.get("request")
    if isinstance(request_payload, dict):
        if request_payload.get("source_path"):
            request_payload["source_path"] = _public_path(
                request_payload.get("source_path"), runtime
            )
        cover = request_payload.get("cover")
        if isinstance(cover, dict) and cover.get("path"):
            cover["path"] = _public_path(cover.get("path"), runtime)
        save = request_payload.get("save")
        if isinstance(save, dict) and save.get("output_folder"):
            save["output_folder"] = _public_path(
                save.get("output_folder"), runtime
            )
    return payload


def _build_book_meta(job: ManagedJob, runtime: Optional[AppRuntime] = None) -> Dict[str, Any]:
    tags = dict(job.request.metadata_tags or {})
    raw_name = job.request.original_filename or "Untitled Book"
    title = str(tags.get("title") or Path(raw_name).stem or raw_name).strip()
    author = str(tags.get("artist") or tags.get("album_artist") or "").strip()

    meta_json = _load_job_metadata_json(job)
    chapters_meta = list(meta_json.get("chapters") or [])
    chapter_chunk = getattr(job.request, "chapter_chunk", None)
    req_chapters = [
        ch for ch in ((chapter_chunk.chapter_overrides if chapter_chunk else None) or []) if ch.get("enabled", True)
    ]
    chapter_count = len(chapters_meta) or len(req_chapters) or 1

    duration_seconds: Optional[float] = None
    if meta_json.get("duration"):
        try:
            duration_seconds = round(float(meta_json["duration"]), 2)
        except (TypeError, ValueError):
            duration_seconds = None
    elif chapters_meta:
        try:
            duration_seconds = round(float(chapters_meta[-1].get("end") or 0.0), 2)
        except (TypeError, ValueError):
            duration_seconds = None
    elif job.state.total_chars > 0:
        speed = max(0.5, float(job.request.speed or 1.0))
        duration_seconds = round(job.state.total_chars / (15.0 * speed), 1)

    has_cover = bool(
        job.request.cover.data
        or (job.request.cover.path and Path(job.request.cover.path).is_file())
    )
    if not has_cover and job.request.source_path:
        has_cover = Path(job.request.source_path).suffix.lower() == ".epub"

    folder_path: Optional[str] = None
    if job.result.audio_path:
        folder_path = str(Path(job.result.audio_path).parent)
    elif job.request.source_path:
        folder_path = str(Path(job.request.source_path).parent)
    if runtime is not None and not runtime.local_machine:
        folder_path = _public_path(folder_path, runtime)

    return {
        "title": title,
        "author": author,
        "chapter_count": chapter_count,
        "duration_seconds": duration_seconds,
        "has_cover": has_cover,
        "voice_label": job.request.voice_profile or job.request.voice,
        "provider_id": job.request.tts_provider,
        "folder_path": folder_path,
    }


_HEAVY_CHAPTER_TEXT_KEYS = frozenset(
    {
        "text",
        "raw_text",
        "original_text",
        "normalized_text",
        "display_text",
        "processed_text",
    }
)


def _slim_chapter_entry(entry: Any) -> Any:
    if not isinstance(entry, dict):
        return entry
    return {
        key: value
        for key, value in entry.items()
        if key not in _HEAVY_CHAPTER_TEXT_KEYS
    }


def _slim_request_payload(request_payload: Dict[str, Any]) -> Dict[str, Any]:
    """Strip full book/chapter text from a job list request payload."""
    slim = dict(request_payload)
    slim.pop("direct_text", None)
    chapter_chunk = slim.get("chapter_chunk")
    if isinstance(chapter_chunk, dict):
        chunk_payload = dict(chapter_chunk)
        overrides = chunk_payload.get("chapter_overrides")
        if isinstance(overrides, list):
            chunk_payload["chapter_overrides"] = [
                _slim_chapter_entry(item) for item in overrides
            ]
        chunks = chunk_payload.get("chunks")
        if isinstance(chunks, list):
            chunk_payload["chunks"] = [_slim_chapter_entry(item) for item in chunks]
        slim["chapter_chunk"] = chunk_payload
    return slim


def _to_job_response(
    job: ManagedJob,
    runtime: Optional[AppRuntime] = None,
    *,
    slim: bool = False,
) -> JobResponse:
    payload = job.to_dict()
    if slim:
        payload["request"] = _slim_request_payload(payload.get("request") or {})
    payload["book_meta"] = _build_book_meta(job, runtime)
    payload = _sanitize_job_payload(payload, runtime)
    if slim:
        return JobSummaryResponse(**payload)
    return JobResponse(**payload)


def _to_job_summary(
    job: ManagedJob, runtime: Optional[AppRuntime] = None
) -> JobSummaryResponse:
    return _to_job_response(job, runtime, slim=True)  # type: ignore[return-value]


def _build_conversion_request(payload: CreateJobRequest, runtime: AppRuntime) -> ConversionRequest:
    if payload.save_mode == "save_to_desktop" and not runtime.local_machine:
        raise HTTPException(
            status_code=403,
            detail="save_to_desktop is not available in remote mode",
        )
    source_path: Optional[Path] = None
    if payload.source_path:
        source_path = resolve_allowed_path(payload.source_path, runtime)
        if not source_path.exists():
            detail = (
                f"Source file not found: {source_path}"
                if runtime.local_machine
                else "Source file not found"
            )
            raise HTTPException(status_code=404, detail=detail)
    elif not payload.direct_text:
        raise HTTPException(status_code=400, detail="Either source_path or direct_text is required")

    output_folder: Optional[Path] = None
    if payload.output_folder:
        output_folder = resolve_allowed_path(payload.output_folder, runtime)
    elif source_path is None and (payload.save_mode or "").strip().lower() != "save_to_desktop":
        # Direct text has no source folder: never fall back to the process
        # working directory. Route to the runtime's configured outputs root,
        # validated through the same jail in remote mode.
        output_folder = resolve_allowed_path(str(runtime.outputs_dir), runtime)

    cover_path: Optional[Path] = None
    if payload.cover_image_path:
        cover_path = resolve_allowed_path(payload.cover_image_path, runtime)

    from abogen.application.engines.selection import validate_model_selector

    try:
        validated_tts_model = validate_model_selector(
            (payload.tts_provider or "kokoro").strip().lower() or "kokoro",
            payload.tts_model,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    subtitle_input = None
    if payload.is_subtitle_input or payload.is_timestamp_text or (
        source_path is not None and source_path.suffix.lower() in {".srt", ".ass", ".vtt"}
    ):
        subtitle_input = SubtitleInputConfig(
            is_timestamp_text=payload.is_timestamp_text,
            use_silent_gaps=payload.use_silent_gaps,
            subtitle_speed_method=payload.subtitle_speed_method,
        )

    word_substitution = None
    if payload.word_substitutions_enabled:
        word_substitution = WordSubstitutionConfig(
            substitutions_list=payload.word_substitutions_list,
            case_sensitive=payload.case_sensitive_substitutions,
            replace_caps=payload.replace_all_caps,
            replace_numerals=payload.replace_numerals,
            fix_punctuation=payload.fix_nonstandard_punctuation,
        )

    epub3_export = Epub3ExportConfig() if payload.generate_epub3 else None
    original_filename = payload.original_filename or (
        source_path.name if source_path else "direct_text.txt"
    )

    effective_language = resolve_web_effective_language(
        payload.language,
        runtime.settings_service.get_all().get("language"),
    )

    return ConversionRequest(
        source_path=source_path,
        direct_text=payload.direct_text,
        original_filename=original_filename,
        language=_parse_language(effective_language),
        tts_provider=payload.tts_provider,
        tts_model=validated_tts_model,
        voice=payload.voice,
        voice_profile=payload.voice_profile,
        speed=payload.speed,
        use_gpu=payload.use_gpu,
        supertonic_total_steps=payload.supertonic_total_steps,
        output_format=_parse_output_format(payload.output_format),
        silence_between_chapters=payload.silence_between_chapters,
        chapter_intro_delay=payload.chapter_intro_delay,
        replace_single_newlines=payload.replace_single_newlines,
        read_title_intro=payload.read_title_intro,
        read_closing_outro=payload.read_closing_outro,
        auto_prefix_chapter_titles=payload.auto_prefix_chapter_titles,
        normalize_chapter_opening_caps=payload.normalize_chapter_opening_caps,
        metadata_tags=dict(payload.metadata_tags),
        subtitle=SubtitleConfig(
            mode=_parse_subtitle_mode(payload.subtitle_mode),
            format=_parse_subtitle_format(payload.subtitle_format),
            max_words=payload.max_subtitle_words,
        ),
        save=SaveConfig(
            mode=_parse_save_mode(payload.save_mode),
            output_folder=output_folder,
            save_chapters_separately=payload.save_chapters_separately,
            merge_chapters_at_end=payload.merge_chapters_at_end,
            separate_chapters_format=_parse_output_format(payload.separate_chapters_format),
            save_as_project=payload.save_as_project,
        ),
        cover=CoverConfig(
            path=cover_path,
            # Caller-declared cover MIME is never trusted verbatim.
            mime=(
                payload.cover_image_mime.lower()
                if (payload.cover_image_mime or "").lower()
                in {"image/jpeg", "image/png", "image/webp", "image/gif", "image/avif"}
                else None
            ),
        ),
        pronunciation=PronunciationConfig(
            pronunciation_overrides=list(payload.pronunciation_overrides),
            manual_overrides=list(payload.manual_overrides),
            heteronym_overrides=list(payload.heteronym_overrides),
            normalization_overrides=payload.normalization_overrides,
        ),
        epub3_export=epub3_export,
        word_substitution=word_substitution,
        subtitle_input=subtitle_input,
        chapter_chunk=ChapterChunkConfig(
            chapter_overrides=list(payload.chapters),
            chunks=list(payload.chunks),
            chunk_level=payload.chunk_level,
            speaker_mode=payload.speaker_mode,
            speakers=dict(payload.speakers),
        ),
    )


@router.get("", response_model=JobListResponse)
def list_jobs(
    request: Request,
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> JobListResponse:
    runtime = get_runtime(request)
    status_enum: Optional[JobStatus] = None
    if status:
        try:
            status_enum = JobStatus(status.lower())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid status: {status}") from exc
    jobs = runtime.job_manager.list_jobs(status=status_enum, limit=limit, offset=offset)
    return JobListResponse(jobs=[_to_job_summary(j, runtime) for j in jobs])


@router.post("", response_model=JobResponse, status_code=201)
def create_job(payload: CreateJobRequest, request: Request) -> JobResponse:
    runtime = get_runtime(request)
    conv_req = _build_conversion_request(payload, runtime)
    job = runtime.job_manager.enqueue(conv_req)
    return _to_job_summary(job, runtime)


@router.post("/batch", response_model=JobListResponse, status_code=201)
def create_batch_jobs(payload: BatchCreateJobsRequest, request: Request) -> JobListResponse:
    runtime = get_runtime(request)
    if not payload.jobs:
        raise HTTPException(status_code=400, detail="jobs list must not be empty")
    reqs = [_build_conversion_request(item, runtime) for item in payload.jobs]
    jobs = runtime.job_manager.enqueue_batch(reqs)
    return JobListResponse(
        jobs=[_to_job_summary(j, runtime) for j in jobs]
    )


@router.post("/clear-finished")
def clear_finished_jobs(request: Request) -> dict:
    runtime = get_runtime(request)
    removed = runtime.job_manager.clear_finished()
    return {"removed": removed}


@router.get("/{job_id}", response_model=JobResponse)
def get_job(job_id: str, request: Request) -> JobResponse:
    runtime = get_runtime(request)
    job = runtime.job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return _to_job_response(job, runtime)


@router.get("/{job_id}/events", response_model=JobEventsResponse)
def get_job_events(
    job_id: str,
    request: Request,
    since_seq: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
) -> JobEventsResponse:
    runtime = get_runtime(request)
    if runtime.job_manager.get_job(job_id) is None:
        raise HTTPException(status_code=404, detail="Job not found")
    events = runtime.job_manager.get_job_events(job_id, since_seq=since_seq, limit=limit)
    return JobEventsResponse(events=events)


@router.post("/{job_id}/pause")
def pause_job(job_id: str, request: Request) -> dict:
    if not get_runtime(request).job_manager.pause(job_id):
        raise HTTPException(status_code=404, detail="Job not found or not pausable")
    return {"status": "ok"}


@router.post("/{job_id}/resume")
def resume_job(job_id: str, request: Request) -> dict:
    if not get_runtime(request).job_manager.resume(job_id):
        raise HTTPException(status_code=404, detail="Job not found or not resumable")
    return {"status": "ok"}


@router.post("/{job_id}/cancel")
def cancel_job(job_id: str, request: Request) -> dict:
    if not get_runtime(request).job_manager.cancel(job_id):
        raise HTTPException(status_code=404, detail="Job not found or already finished")
    return {"status": "ok"}


@router.post("/{job_id}/retry", response_model=JobResponse, status_code=201)
def retry_job(job_id: str, request: Request) -> JobResponse:
    runtime = get_runtime(request)
    new_job = runtime.job_manager.retry(job_id)
    if new_job is None:
        raise HTTPException(status_code=404, detail="Job cannot be retried")
    return _to_job_response(new_job, runtime)


@router.delete("/{job_id}")
def delete_job(job_id: str, request: Request) -> dict:
    if not get_runtime(request).job_manager.delete(job_id):
        raise HTTPException(status_code=409, detail="Job not found or currently active")
    return {"deleted": True}


@router.post("/{job_id}/reorder")
def reorder_job(job_id: str, payload: ReorderJobRequest, request: Request) -> dict:
    direction = payload.direction.strip().lower()
    if direction not in {"up", "down"}:
        raise HTTPException(status_code=400, detail="direction must be 'up' or 'down'")
    ok = get_runtime(request).job_manager.reorder_pending(job_id, direction)
    if not ok:
        raise HTTPException(status_code=400, detail="Job cannot be moved in that direction")
    return {"status": "ok"}


@router.get("/{job_id}/cover")
def get_job_cover(job_id: str, request: Request) -> Response:
    runtime = get_runtime(request)
    job = runtime.job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    from abogen.domain.cover_image import safe_cover_media_type

    if job.request.cover.data:
        return Response(
            content=job.request.cover.data,
            media_type=safe_cover_media_type(
                job.request.cover.mime, job.request.cover.data
            ),
            headers=no_store_headers(),
        )

    if job.request.cover.path and Path(job.request.cover.path).is_file():
        cover_data = Path(job.request.cover.path).read_bytes()
        return Response(
            content=cover_data,
            media_type=safe_cover_media_type(job.request.cover.mime, cover_data),
            headers=no_store_headers(),
        )

    if job.request.source_path and Path(job.request.source_path).is_file():
        src = Path(job.request.source_path)
        if src.suffix.lower() == ".epub":
            try:
                from ebooklib import epub
                from abogen.domain.metadata_extraction import extract_book_metadata_epub
                from abogen.utils import validate_epub_archive

                validate_epub_archive(src)
                book = epub.read_epub(str(src))
                meta = extract_book_metadata_epub(book)
                cover_bytes = meta.get("cover_image")
                if cover_bytes:
                    return Response(
                        content=cover_bytes,
                        media_type="image/jpeg",
                        headers=no_store_headers(),
                    )
            except Exception:
                pass

    raise HTTPException(status_code=404, detail="Cover image not found")


def _merge_job_chapters(job: ManagedJob, meta_json: Dict[str, Any], live_data: Dict[str, Any]) -> List[Dict[str, Any]]:
    completed_chapters = list(meta_json.get("chapters") or [])
    live_chapters = list(live_data.get("chapters") or [])
    chapter_chunk = getattr(job.request, "chapter_chunk", None)
    req_chapters = [
        ch for ch in ((chapter_chunk.chapter_overrides if chapter_chunk else None) or []) if ch.get("enabled", True)
    ]

    count = max(len(completed_chapters), len(live_chapters), len(req_chapters))
    if count == 0:
        title = str(job.request.metadata_tags.get("title") or job.request.original_filename or "Book")
        est = (
            round(float(completed_chapters[-1].get("end", 0.0)), 2)
            if completed_chapters
            else (round(job.state.total_chars / (15.0 * max(0.5, float(job.request.speed or 1.0))), 1) if job.state.total_chars else 0.0)
        )
        return [
            {
                "index": 0,
                "title": title,
                "status": "ready" if job.state.status == JobStatus.COMPLETED else (
                    "generating" if job.state.status == JobStatus.RUNNING else job.state.status.value
                ),
                "ready": job.state.status == JobStatus.COMPLETED,
                "start": 0.0,
                "end": est,
                "duration": est,
                "voice": job.request.voice,
                "characters": job.state.total_chars,
            }
        ]

    completed_by_index: Dict[int, Dict[str, Any]] = {}
    for chapter in completed_chapters:
        try:
            chapter_key = int(chapter.get("chapter_index", chapter.get("index", 0)))
        except (TypeError, ValueError):
            continue
        completed_by_index.setdefault(chapter_key, chapter)
    live_by_index: Dict[int, Dict[str, Any]] = {}
    for chapter in live_chapters:
        try:
            live_key = int(chapter.get("index", -1))
        except (TypeError, ValueError):
            continue
        live_by_index.setdefault(live_key, chapter)

    chapters_out: List[Dict[str, Any]] = []
    for idx in range(count):
        req_ch = req_chapters[idx] if idx < len(req_chapters) else {}
        comp_ch = completed_by_index.get(
            idx,
            completed_chapters[idx] if idx < len(completed_chapters) else None,
        )
        live_ch = live_by_index.get(idx)

        title = str(
            (comp_ch or {}).get("title")
            or (live_ch or {}).get("title")
            or req_ch.get("title")
            or f"Chapter {idx + 1}"
        )
        raw_start = (comp_ch or live_ch or {}).get("start")
        raw_end = (comp_ch or live_ch or {}).get("end")
        start = float(raw_start) if raw_start is not None else 0.0
        end = float(raw_end) if raw_end is not None else start
        chars = int(req_ch.get("characters") or len(str(req_ch.get("text") or "")))
        duration = round(max(0.0, end - start), 2)
        if duration <= 0 and chars > 0:
            duration = round(chars / (15.0 * max(0.5, float(job.request.speed or 1.0))), 1)

        live_status = str((live_ch or {}).get("status") or "")
        if job.state.status == JobStatus.COMPLETED or comp_ch is not None or (live_ch and live_ch.get("ready")):
            ch_status = "ready"
        elif job.state.status == JobStatus.FAILED:
            ch_status = "failed"
        elif live_status == "generating" or (live_ch is not None and raw_start is not None and job.state.status in {JobStatus.RUNNING, JobStatus.PAUSED}):
            ch_status = "generating"
        else:
            ch_status = "pending"

        voice = str(req_ch.get("voice") or job.request.voice or "")
        chapters_out.append(
            {
                "index": idx,
                "title": title,
                "status": ch_status,
                "ready": ch_status == "ready",
                "start": round(start, 3),
                "end": round(end, 3),
                "duration": duration,
                "voice": voice,
                "characters": chars,
            }
        )
    return chapters_out


@router.get("/{job_id}/chapters")
def get_job_chapters(job_id: str, request: Request) -> Dict[str, Any]:
    runtime = get_runtime(request)
    job = runtime.job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    meta_json = _load_job_metadata_json(job)
    live_data = runtime.job_manager.get_live_manifest(job_id)
    return {"chapters": _merge_job_chapters(job, meta_json, live_data)}


@router.post("/{job_id}/chapters/{chapter_index}/regenerate", response_model=JobResponse, status_code=201)
def regenerate_job_chapter(
    job_id: str,
    chapter_index: int,
    payload: RegenerateChapterRequest,
    request: Request,
) -> JobResponse:
    runtime = get_runtime(request)
    job = runtime.job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    req_dict = request_to_dict(job.request)
    overrides = list((req_dict.get("chapter_chunk") or {}).get("chapter_overrides") or [])
    if overrides:
        enabled_indices = [i for i, ch in enumerate(overrides) if ch.get("enabled", True)]
        if 0 <= chapter_index < len(enabled_indices):
            target_idx = enabled_indices[chapter_index]
            ch_entry = dict(overrides[target_idx])
            if payload.voice is not None:
                ch_entry["voice"] = payload.voice
            if payload.text is not None:
                ch_entry["text"] = payload.text
                ch_entry["characters"] = len(payload.text)
            overrides[target_idx] = ch_entry
            req_dict.setdefault("chapter_chunk", {})["chapter_overrides"] = overrides
    elif payload.voice:
        req_dict["voice"] = payload.voice

    if payload.tts_provider:
        req_dict["tts_provider"] = payload.tts_provider
    if payload.tts_model is not None:
        from abogen.application.engines.selection import validate_model_selector

        try:
            req_dict["tts_model"] = validate_model_selector(
                str(req_dict.get("tts_provider") or "kokoro").strip().lower()
                or "kokoro",
                payload.tts_model,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if payload.voice and not overrides:
        req_dict["voice"] = payload.voice

    new_req = request_from_dict(req_dict)
    new_job = runtime.job_manager.enqueue(new_req)
    return _to_job_response(new_job, runtime)


def _resolve_artifact_path(job: ManagedJob, kind: str) -> Optional[Path]:
    if kind == "audio":
        return job.result.audio_path
    if kind == "subtitle":
        return job.result.subtitle_paths[0] if job.result.subtitle_paths else None
    if kind == "epub3" or kind == "epub":
        return job.result.epub_path or job.result.artifacts.get("epub3")
    return job.result.artifacts.get(kind)


@router.get("/{job_id}/artifacts/{kind}")
def download_artifact(job_id: str, kind: str, request: Request) -> FileResponse:
    job = get_runtime(request).job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    path = _resolve_artifact_path(job, kind)
    if path is None or not Path(path).exists():
        raise HTTPException(status_code=404, detail=f"Artifact '{kind}' not found")
    resolved = Path(path)
    media_type, _ = mimetypes.guess_type(str(resolved))
    return FileResponse(
        path=resolved,
        filename=resolved.name,
        media_type=media_type or "application/octet-stream",
        headers=private_cache_headers(),
    )


def _build_cue_chapter_matcher(
    chapters: List[Dict[str, Any]],
) -> Callable[[float], Dict[str, Any]]:
    """Match cue timestamps to chapters in O(log chapters) for sorted intervals."""
    if not chapters:
        return lambda _t: {}

    starts: List[float] = []
    ends: List[float] = []
    for chapter in chapters:
        start_raw = chapter.get("start")
        end_raw = chapter.get("end")
        starts.append(float(start_raw) if start_raw is not None else 0.0)
        ends.append(float(end_raw) if end_raw is not None else 1e12)

    sorted_non_overlapping = all(
        starts[i] <= starts[i + 1] and ends[i] <= starts[i + 1]
        for i in range(len(chapters) - 1)
    )
    if not sorted_non_overlapping:
        def _linear(t: float) -> Dict[str, Any]:
            for idx, chapter in enumerate(chapters):
                start = starts[idx]
                end = ends[idx]
                if start <= t <= end:
                    return chapter
            return chapters[0]

        return _linear

    def _binary(t: float) -> Dict[str, Any]:
        pos = bisect.bisect_right(starts, t) - 1
        if pos >= 0 and starts[pos] <= t <= ends[pos]:
            # Inclusive interval boundaries prefer the earlier chapter.
            if (
                pos > 0
                and starts[pos] == t
                and starts[pos - 1] <= t <= ends[pos - 1]
            ):
                return chapters[pos - 1]
            return chapters[pos]
        # Preserve the first-chapter fallback for out-of-range cues.
        return chapters[0]

    return _binary


def _parse_completed_subtitle_cues(
    job: ManagedJob, chapters: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    if not job.result.subtitle_paths:
        return []
    sub_path = Path(job.result.subtitle_paths[0])
    if not sub_path.is_file():
        return []
    parsed_cues = parse_subtitle_file_cached(sub_path)
    if chapters:
        matcher = _build_cue_chapter_matcher(chapters)
        for cue in parsed_cues:
            t = float(cue.get("start", 0.0))
            ch_match = matcher(t)
            cue["chapter_index"] = max(
                0,
                int(ch_match.get("chapter_index", ch_match.get("index", 0))),
            )
    else:
        for cue in parsed_cues:
            cue["chapter_index"] = 0
    return parsed_cues


@router.get("/{job_id}/reader/manifest")
def reader_manifest(job_id: str, request: Request) -> dict:
    runtime = get_runtime(request)
    job = runtime.job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    metadata_payload = _load_job_metadata_json(job)
    live_data = runtime.job_manager.get_live_manifest(job_id)
    live_chunks = list(live_data.get("chunks") or [])
    chapters = _merge_job_chapters(job, metadata_payload, live_data)
    cues: List[Dict[str, Any]] = []

    # For completed jobs, prefer final parsed subtitle cues over live chunk cues.
    if job.state.status == JobStatus.COMPLETED and job.result.subtitle_paths:
        cues = _parse_completed_subtitle_cues(job, chapters)

    if not cues:
        cues = list(live_data.get("cues") or [])

    if not cues and job.result.subtitle_paths:
        cues = _parse_completed_subtitle_cues(job, chapters)

    words_artifact = job.result.artifacts.get("words") if job.result else None
    if cues and words_artifact and Path(words_artifact).is_file():
        try:
            from abogen.domain.word_timestamps import (
                attach_words_to_cues,
                load_word_timestamps_json,
            )

            cues = attach_words_to_cues(cues, load_word_timestamps_json(Path(words_artifact)))
        except Exception:
            pass

    effective_status = (
        JobStatus.CANCELLED if job.state.cancel_requested else job.state.status
    )
    is_live = effective_status in {JobStatus.PENDING, JobStatus.RUNNING, JobStatus.PAUSED}
    public_metadata = metadata_payload
    if not runtime.local_machine and isinstance(metadata_payload, dict):
        public_metadata = dict(metadata_payload)
        for key in (
            "sidecar_path",
            "subtitle_path",
            "cover_path",
            "epub_path",
            "audio_path",
            "source_path",
            "output_folder",
            "subtitle_file",
            "cover_file",
            "epub_file",
        ):
            value = public_metadata.get(key)
            if isinstance(value, str) and value:
                public_metadata[key] = Path(value).name
    return {
        "job_id": job.id,
        "title": job.request.metadata_tags.get("title") or job.request.original_filename or "Untitled Book",
        "status": effective_status.value,
        "error": job.state.error,
        "progress": job.state.progress,
        "is_live": is_live,
        "audio_url": f"/api/jobs/{job.id}/artifacts/audio" if job.result.audio_path else None,
        "epub_url": (
            f"/api/jobs/{job.id}/artifacts/epub3"
            if (job.result.epub_path or job.result.artifacts.get("epub3"))
            else None
        ),
        "subtitle_urls": [
            f"/api/jobs/{job.id}/artifacts/subtitle"
            for _ in job.result.subtitle_paths[:1]
        ],
        "word_timestamps_url": (
            f"/api/jobs/{job.id}/artifacts/words"
            if job.result.artifacts.get("words")
            else None
        ),
        "chapters": chapters,
        "live_chunks": [
            {
                **chunk,
                "url": f"/api/jobs/{job.id}/reader/chunks/{chunk['index']}",
            }
            for chunk in live_chunks
        ],
        "cues": cues,
        "metadata": public_metadata,
    }


@router.get("/{job_id}/reader/chunks/{chunk_index}")
def reader_live_chunk(job_id: str, chunk_index: int, request: Request) -> Response:
    runtime = get_runtime(request)
    job = runtime.job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    chunk_bytes = runtime.job_manager.get_live_chunk_bytes(job_id, chunk_index)
    if chunk_bytes is None:
        raise HTTPException(status_code=404, detail=f"Live chunk {chunk_index} not found")
    return Response(
        content=chunk_bytes,
        media_type="audio/wav",
        headers=no_store_headers(),
    )


@router.post("/{job_id}/audiobookshelf")
def send_to_audiobookshelf(job_id: str, request: Request) -> dict:
    job = get_runtime(request).job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.state.status != JobStatus.COMPLETED or not job.result.audio_path:
        raise HTTPException(status_code=400, detail="Job must be completed with audio output")

    from abogen.domain.metadata_helpers import build_audiobookshelf_metadata, load_audiobookshelf_chapters
    from abogen.domain.settings_core import load_audiobookshelf_config
    from abogen.integrations.audiobookshelf import AudiobookshelfClient, AudiobookshelfUploadError

    config = load_audiobookshelf_config()
    if config is None:
        raise HTTPException(status_code=400, detail="Audiobookshelf is not configured")

    metadata = build_audiobookshelf_metadata(
        dict(job.request.metadata_tags),
        language=job.request.language.value,
        filename=Path(job.request.original_filename or "Audiobook").stem,
    )
    chapters = None
    if config.send_chapters and "metadata" in job.result.artifacts:
        chapters = load_audiobookshelf_chapters(Path(job.result.artifacts["metadata"]))

    client = AudiobookshelfClient(config)
    try:
        client.upload_audiobook(
            Path(job.result.audio_path),
            metadata=metadata,
            cover_path=job.request.cover.path if config.send_cover else None,
            chapters=chapters,
            subtitles=job.result.subtitle_paths if config.send_subtitles else None,
        )
    except AudiobookshelfUploadError as exc:
        from abogen.domain.url_guard import strip_userinfo

        raise HTTPException(
            status_code=502,
            detail=strip_userinfo(str(exc))[:300] or "Audiobookshelf upload failed",
        ) from exc

    return {"status": "uploaded"}
