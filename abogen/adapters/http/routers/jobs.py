"""Jobs queue, control, artifact download (Range-enabled), and reader manifest endpoints."""

from __future__ import annotations

import json
import mimetypes
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from abogen.adapters.http.runtime import AppRuntime
from abogen.adapters.http.schemas import (
    BatchCreateJobsRequest,
    CreateJobRequest,
    JobEventsResponse,
    JobListResponse,
    JobResponse,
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
from abogen.application.conversion_request import ConversionRequest
from abogen.application.job_manager import JobStatus, ManagedJob
from abogen.application.storage import (
    _parse_language,
    _parse_output_format,
    _parse_save_mode,
    _parse_subtitle_format,
    _parse_subtitle_mode,
)

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


def _get_runtime(request: Request) -> AppRuntime:
    return request.app.state.runtime


def _to_job_response(job: ManagedJob) -> JobResponse:
    return JobResponse(**job.to_dict())


def _build_conversion_request(payload: CreateJobRequest, runtime: AppRuntime) -> ConversionRequest:
    source_path: Optional[Path] = None
    if payload.source_path:
        source_path = resolve_allowed_path(payload.source_path, runtime)
        if not source_path.exists():
            raise HTTPException(status_code=404, detail=f"Source file not found: {source_path}")
    elif not payload.direct_text:
        raise HTTPException(status_code=400, detail="Either source_path or direct_text is required")

    output_folder: Optional[Path] = None
    if payload.output_folder:
        output_folder = resolve_allowed_path(payload.output_folder, runtime)

    cover_path: Optional[Path] = None
    if payload.cover_image_path:
        cover_path = resolve_allowed_path(payload.cover_image_path, runtime)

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

    return ConversionRequest(
        source_path=source_path,
        direct_text=payload.direct_text,
        original_filename=original_filename,
        language=_parse_language(payload.language),
        tts_provider=payload.tts_provider,
        tts_model=payload.tts_model,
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
        cover=CoverConfig(path=cover_path, mime=payload.cover_image_mime),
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
    runtime = _get_runtime(request)
    status_enum: Optional[JobStatus] = None
    if status:
        try:
            status_enum = JobStatus(status.lower())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid status: {status}") from exc
    jobs = runtime.job_manager.list_jobs(status=status_enum, limit=limit, offset=offset)
    return JobListResponse(jobs=[_to_job_response(j) for j in jobs])


@router.post("", response_model=JobResponse, status_code=201)
def create_job(payload: CreateJobRequest, request: Request) -> JobResponse:
    runtime = _get_runtime(request)
    conv_req = _build_conversion_request(payload, runtime)
    job = runtime.job_manager.enqueue(conv_req)
    return _to_job_response(job)


@router.post("/batch", response_model=JobListResponse, status_code=201)
def create_batch_jobs(payload: BatchCreateJobsRequest, request: Request) -> JobListResponse:
    runtime = _get_runtime(request)
    if not payload.jobs:
        raise HTTPException(status_code=400, detail="jobs list must not be empty")
    reqs = [_build_conversion_request(item, runtime) for item in payload.jobs]
    jobs = runtime.job_manager.enqueue_batch(reqs)
    return JobListResponse(jobs=[_to_job_response(j) for j in jobs])


@router.post("/clear-finished")
def clear_finished_jobs(request: Request) -> dict:
    runtime = _get_runtime(request)
    removed = runtime.job_manager.clear_finished()
    return {"removed": removed}


@router.get("/{job_id}", response_model=JobResponse)
def get_job(job_id: str, request: Request) -> JobResponse:
    job = _get_runtime(request).job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return _to_job_response(job)


@router.get("/{job_id}/events", response_model=JobEventsResponse)
def get_job_events(
    job_id: str,
    request: Request,
    since_seq: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=2000),
) -> JobEventsResponse:
    runtime = _get_runtime(request)
    if runtime.job_manager.get_job(job_id) is None:
        raise HTTPException(status_code=404, detail="Job not found")
    events = runtime.job_manager.get_job_events(job_id, since_seq=since_seq, limit=limit)
    return JobEventsResponse(events=events)


@router.post("/{job_id}/pause")
def pause_job(job_id: str, request: Request) -> dict:
    if not _get_runtime(request).job_manager.pause(job_id):
        raise HTTPException(status_code=404, detail="Job not found or not pausable")
    return {"status": "ok"}


@router.post("/{job_id}/resume")
def resume_job(job_id: str, request: Request) -> dict:
    if not _get_runtime(request).job_manager.resume(job_id):
        raise HTTPException(status_code=404, detail="Job not found or not resumable")
    return {"status": "ok"}


@router.post("/{job_id}/cancel")
def cancel_job(job_id: str, request: Request) -> dict:
    if not _get_runtime(request).job_manager.cancel(job_id):
        raise HTTPException(status_code=404, detail="Job not found or already finished")
    return {"status": "ok"}


@router.post("/{job_id}/retry", response_model=JobResponse, status_code=201)
def retry_job(job_id: str, request: Request) -> JobResponse:
    new_job = _get_runtime(request).job_manager.retry(job_id)
    if new_job is None:
        raise HTTPException(status_code=404, detail="Job cannot be retried")
    return _to_job_response(new_job)


@router.delete("/{job_id}")
def delete_job(job_id: str, request: Request) -> dict:
    if not _get_runtime(request).job_manager.delete(job_id):
        raise HTTPException(status_code=409, detail="Job not found or currently active")
    return {"deleted": True}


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
    job = _get_runtime(request).job_manager.get_job(job_id)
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
    )


@router.get("/{job_id}/reader/manifest")
def reader_manifest(job_id: str, request: Request) -> dict:
    runtime = _get_runtime(request)
    job = runtime.job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    metadata_payload: dict = {}
    meta_path = job.result.artifacts.get("metadata")
    if meta_path and Path(meta_path).exists():
        try:
            metadata_payload = json.loads(Path(meta_path).read_text(encoding="utf-8"))
        except Exception:
            metadata_payload = {}

    live_data = runtime.job_manager.get_live_manifest(job_id)
    live_chunks = list(live_data.get("chunks") or [])
    chapters = list(metadata_payload.get("chapters") or live_data.get("chapters") or [])
    cues = list(live_data.get("cues") or [])

    if not cues and job.result.subtitle_paths:
        sub_path = Path(job.result.subtitle_paths[0])
        if sub_path.is_file():
            from abogen.domain.subtitle_parser import parse_subtitle_file

            parsed_cues = parse_subtitle_file(sub_path)
            if chapters:
                for cue in parsed_cues:
                    t = float(cue.get("start", 0.0))
                    ch_match = next(
                        (
                            ch
                            for ch in chapters
                            if float(ch.get("start", 0.0)) <= t <= float(ch.get("end", 1e12))
                        ),
                        chapters[0],
                    )
                    cue["chapter_index"] = max(
                        0, int(ch_match.get("chapter_index", int(ch_match.get("index", 1)) - 1))
                    )
            else:
                for cue in parsed_cues:
                    cue["chapter_index"] = 0
            cues = parsed_cues

    is_live = job.state.status in {JobStatus.PENDING, JobStatus.RUNNING, JobStatus.PAUSED}
    return {
        "job_id": job.id,
        "title": job.request.metadata_tags.get("title") or job.request.original_filename or "Untitled Book",
        "status": job.state.status.value,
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
        "chapters": chapters,
        "live_chunks": [
            {
                **chunk,
                "url": f"/api/jobs/{job.id}/reader/chunks/{chunk['index']}",
            }
            for chunk in live_chunks
        ],
        "cues": cues,
        "metadata": metadata_payload,
    }


@router.get("/{job_id}/reader/chunks/{chunk_index}")
def reader_live_chunk(job_id: str, chunk_index: int, request: Request) -> FileResponse:
    runtime = _get_runtime(request)
    job = runtime.job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    chunk_path = runtime.job_manager.get_live_chunk_path(job_id, chunk_index)
    if chunk_path is None or not chunk_path.is_file():
        raise HTTPException(status_code=404, detail=f"Live chunk {chunk_index} not found")
    return FileResponse(
        path=chunk_path,
        filename=chunk_path.name,
        media_type="audio/wav",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.post("/{job_id}/audiobookshelf")
def send_to_audiobookshelf(job_id: str, request: Request) -> dict:
    job = _get_runtime(request).job_manager.get_job(job_id)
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
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {"status": "uploaded"}
