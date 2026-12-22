"""ConversionService - main orchestrator for the conversion flow.

Ties together planner, executor, and finalizers into a single entry point.
Both UIs (PyQt, WebUI) call ConversionService.run() to execute a conversion.

Responsibilities:
- Prepare TTSContext (normalization settings, pronunciation rules)
- Build ConversionPlan via planner
- Execute conversion via executor
- Handle lifecycle (cleanup, error handling)
- Return ConversionResult

The service NEVER imports from PyQt or WebUI.
"""

from __future__ import annotations

import logging
import os
import uuid
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from abogen.application.conversion_executor import execute_conversion
from abogen.application.conversion_models import ConversionPlan, OutputLayout
from abogen.application.conversion_planner import build_conversion_plan
from abogen.application.conversion_ports import ConversionCancelled, ConversionEvents
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.subtitle_executor import execute_subtitle_conversion
from abogen.domain.normalization import build_tts_context
from abogen.tts_plugin.errors import CancelledError as EngineCancelledError


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


class _PartialOutputTracker:
    """Tracks outputs produced by one conversion run.

    On failure or cancellation everything newly created by the run is
    removed (audio, subtitles, metadata, cover, sidecar, EPUB and chapter
    files); files that already existed before the run are never touched.
    """

    def __init__(self, request: ConversionRequest, layout: OutputLayout) -> None:
        self.request = request
        self.layout = layout
        self._project_root: Optional[Path] = None
        self._existing_root_files: Set[str] = set()
        self._existing_root_dirs: Set[str] = set()
        self._chapter_dir: Optional[Path] = None
        self._chapter_existed = False
        self._chapter_existing: Set[str] = set()
        self._candidates: List[Path] = []
        self._existing_candidates: Set[str] = set()
        self._late_paths: List[Path] = []
        self._prepare()

    @staticmethod
    def _path_key(path: Path) -> str:
        try:
            return str(path.resolve())
        except OSError:
            return str(path)

    def _candidate_paths(self) -> List[Path]:
        layout = self.layout
        paths: List[Path] = []
        merged = Path(layout.merged_path) if layout.merged_path else None
        if merged is not None:
            paths.append(merged)
            for ext in (".srt", ".ass", ".vtt"):
                paths.append(merged.with_suffix(ext))
            from abogen.application.book_sidecar import sidecar_path_for_audio

            paths.append(sidecar_path_for_audio(merged))
            for ext in (".jpg", ".jpeg", ".png", ".webp"):
                paths.append(merged.with_name(f"{merged.stem}.cover{ext}"))
        if layout.metadata_dir:
            paths.append(Path(layout.metadata_dir) / "metadata.json")
        epub_root = Path(layout.project_root or layout.parent_dir)
        if self.request.original_filename:
            from abogen.domain.output_paths import build_output_path

            paths.append(
                build_output_path(epub_root, self.request.original_filename, "epub")
            )
        return paths

    def _prepare(self) -> None:
        layout = self.layout
        if layout.project_root:
            root = Path(layout.project_root)
            self._project_root = root
            if root.is_dir():
                try:
                    for item in root.rglob("*"):
                        if item.is_file():
                            self._existing_root_files.add(self._path_key(item))
                        elif item.is_dir():
                            self._existing_root_dirs.add(self._path_key(item))
                except OSError:
                    pass
        if layout.audio_dir and self.request.save.save_chapters_separately:
            chapter_dir = Path(layout.audio_dir) / "chapters"
            self._chapter_dir = chapter_dir
            self._chapter_existed = chapter_dir.is_dir()
            if self._chapter_existed:
                try:
                    for item in chapter_dir.iterdir():
                        if item.is_file():
                            self._chapter_existing.add(self._path_key(item))
                except OSError:
                    pass
        self._candidates = self._candidate_paths()
        for candidate in self._candidates:
            if candidate.exists():
                self._existing_candidates.add(self._path_key(candidate))

    def register_result(self, result: ConversionResult) -> None:
        paths: List[Optional[Path]] = [
            result.audio_path,
            result.epub_path,
            *result.subtitle_paths,
            *result.chapter_paths,
            *result.artifacts.values(),
        ]
        for path in paths:
            if path is not None:
                self._late_paths.append(Path(path))

    def cleanup(self) -> None:
        if self._project_root is not None and self._project_root.is_dir():
            try:
                items = sorted(
                    self._project_root.rglob("*"),
                    key=lambda item: len(item.parts),
                    reverse=True,
                )
            except OSError:
                items = []
            for item in items:
                try:
                    if item.is_file() or item.is_symlink():
                        if self._path_key(item) not in self._existing_root_files:
                            item.unlink(missing_ok=True)
                    elif (
                        item.is_dir()
                        and self._path_key(item) not in self._existing_root_dirs
                        and not any(item.iterdir())
                    ):
                        item.rmdir()
                except OSError:
                    pass
            try:
                self._project_root.rmdir()
            except OSError:
                pass
        if self._chapter_dir is not None and self._chapter_dir.is_dir():
            try:
                chapter_items = list(self._chapter_dir.iterdir())
            except OSError:
                chapter_items = []
            for item in chapter_items:
                try:
                    if item.is_file() or item.is_symlink():
                        if self._path_key(item) not in self._chapter_existing:
                            item.unlink(missing_ok=True)
                    elif item.is_dir() and not any(item.iterdir()):
                        item.rmdir()
                except OSError:
                    pass
            if not self._chapter_existed:
                try:
                    self._chapter_dir.rmdir()
                except OSError:
                    pass
        seen: Set[str] = set()
        for item in [*self._candidates, *self._late_paths]:
            key = self._path_key(item)
            if key in seen:
                continue
            seen.add(key)
            if key in self._existing_candidates:
                continue
            if (
                self._project_root is not None
                and key in self._existing_root_files
            ):
                continue
            try:
                if item.is_file() or item.is_symlink():
                    item.unlink(missing_ok=True)
            except OSError:
                pass


def _candidate_paths_for_result(
    request: ConversionRequest, result: ConversionResult
) -> List[Path]:
    paths: List[Path] = []
    for path in [
        result.audio_path,
        result.epub_path,
        *result.subtitle_paths,
        *result.chapter_paths,
        *result.artifacts.values(),
    ]:
        if path is not None:
            paths.append(Path(path))
    audio = Path(result.audio_path) if result.audio_path else None
    if audio is not None:
        from abogen.application.book_sidecar import sidecar_path_for_audio

        paths.append(sidecar_path_for_audio(audio))
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            paths.append(audio.with_name(f"{audio.stem}.cover{ext}"))
    return paths


def run_conversion(
    request: ConversionRequest,
    events: ConversionEvents,
) -> ConversionResult:
    """Execute a conversion request and return the result.

    This is the single entry point for both UIs. It orchestrates:
    1. Voice infrastructure setup (pool, cache, resolver)
    2. TTS context preparation
    3. Conversion planning
    4. Conversion execution
    5. Resource cleanup

    Args:
        request: Normalized conversion request
        events: UI-specific callbacks (log, progress, check_cancelled)

    Returns:
        ConversionResult with paths and markers

    Raises:
        ConversionCancelled: If conversion was cancelled
        ValueError: If request is invalid
        Exception: On TTS or I/O errors
    """
    from abogen.domain.pipeline_factory import PipelinePool
    from abogen.domain.settings_core import llm_preflight, load_settings
    from abogen.domain.voice_loader import VoiceCache

    # Fail before any audio work when AI cleanup is selected but the endpoint
    # is missing, incomplete or known to be failing.
    llm_preflight(load_settings() or {})

    from abogen.application.engines.selection import validate_model_selector

    validate_model_selector(request.tts_provider, request.tts_model)

    pool = PipelinePool()
    voice_cache = VoiceCache()
    register_hook = getattr(events, "register_cancel_hook", None)
    if callable(register_hook):
        try:
            register_hook(pool.cancel_all)
        except Exception:
            pass

    try:
        # Stage 0: Create voice resolver
        events.log("Preparing conversion pipeline")
        logging.info(
            "[app] run_conversion: provider=%s language=%s voice=%s speed=%.2f",
            request.tts_provider, request.language, request.voice, request.speed,
        )
        resolver = _create_voice_resolver(request, pool, voice_cache)

        # Stage 1–3: Subtitle input vs standard book/text conversion
        if request.subtitle_input is not None:
            events.log("Starting subtitle conversion")
            plan: Optional[ConversionPlan] = None
            result = execute_subtitle_conversion(
                request=request,
                events=events,
                pipeline_provider=pool,
                voice_resolver=resolver,
            )
        else:
            # Stage 1: Prepare TTS context
            usage_counter: Dict[str, int] = defaultdict(int)
            tts_context = build_tts_context(
                language=request.language,
                subtitle=request.subtitle,
                pronunciation=request.pronunciation,
                usage_counter=usage_counter,
                log_callback=lambda level, msg: events.log(msg, level=level),
            )

            # Stage 2: Build conversion plan
            events.log("Building conversion plan")
            plan = build_conversion_plan(request)
            tracker: Optional[_PartialOutputTracker] = None
            if plan.output_layout is not None:
                tracker = _PartialOutputTracker(request, plan.output_layout)
            try:
                # Stage 3: Execute conversion
                events.log("Starting conversion")
                result = execute_conversion(
                    plan=plan,
                    events=events,
                    pipeline_provider=pool,
                    voice_resolver=resolver,
                    tts_context=tts_context,
                )
                result.usage_counter = dict(usage_counter)
                if tracker is not None:
                    tracker.register_result(result)
            except Exception:
                if tracker is not None:
                    tracker.cleanup()
                raise

        # Stage 4: Finalize (m4b metadata embedding, EPUB3 generation)
        finalize_candidates = _candidate_paths_for_result(request, result)
        finalize_existing = {
            _PartialOutputTracker._path_key(path)
            for path in finalize_candidates
            if path.exists()
        }
        try:
            _finalize(request, result, plan, events)
        except Exception:
            tracker_to_use = locals().get("tracker")
            if isinstance(tracker_to_use, _PartialOutputTracker):
                tracker_to_use.cleanup()
            else:
                for path in finalize_candidates:
                    if _PartialOutputTracker._path_key(path) in finalize_existing:
                        continue
                    try:
                        if path.is_file() or path.is_symlink():
                            path.unlink(missing_ok=True)
                    except OSError:
                        pass
            raise

        events.log("Conversion complete")
        logging.info("[app] run_conversion completed successfully")
        return result

    except (ConversionCancelled, EngineCancelledError) as exc:
        events.log("Conversion cancelled", level="warning")
        logging.info("[app] run_conversion cancelled: %s", exc)
        if isinstance(exc, EngineCancelledError):
            raise ConversionCancelled("Job cancelled") from exc
        raise
    except Exception as e:
        events.log(f"Conversion failed: {e}", level="error")
        logging.exception("[app] run_conversion failed: %s", e)
        raise
    finally:
        clear_hooks = getattr(events, "clear_cancel_hooks", None)
        if callable(clear_hooks):
            try:
                clear_hooks()
            except Exception:
                pass
        pool.dispose_all()
        voice_cache.clear()


def _create_voice_resolver(
    request: ConversionRequest,
    pool: Any,
    cache: Any,
) -> Any:
    """Create AppVoiceResolver with loaded profiles.

    Loads voice profiles from disk, normalizes them, and creates
    an AppVoiceResolver that can resolve voice specs into loaded voices.
    """
    from abogen.application.voice_resolver import AppVoiceResolver
    from abogen.domain.voice_profiles import load_profiles, normalize_profile_entry

    try:
        profiles = load_profiles()
    except Exception:
        profiles = {}

    normalized_profiles: Dict[str, Dict[str, Any]] = {}
    for name, entry in (profiles or {}).items():
        normalized = normalize_profile_entry(entry)
        if normalized:
            normalized_profiles[str(name)] = normalized

    return AppVoiceResolver(request, normalized_profiles, pool, cache)


def _finalize(
    request: ConversionRequest,
    result: ConversionResult,
    plan: Optional[ConversionPlan],
    events: ConversionEvents,
) -> None:
    """Post-conversion finalization (m4b metadata embedding, EPUB3 generation, etc.)."""
    from abogen.domain.enums import OutputFormat

    # m4b metadata embedding
    if (
        result.audio_path
        and request.output_format == OutputFormat.M4B
    ):

        from abogen.infrastructure.exporters import ExportService

        export_svc = ExportService()

        try:
            export_svc.embed_m4b_metadata(
                audio_path=result.audio_path,
                metadata=result.metadata or {},
                chapters=result.chapter_markers or [],
                cover=request.cover,
                log_callback=lambda msg, level="info": events.log(msg, level=level),
            )
        except Exception as exc:
            events.log(f"Failed to embed m4b metadata: {exc}", level="error")
            raise RuntimeError(f"Failed to embed m4b metadata: {exc}") from exc

    # EPUB3 generation
    if plan is not None and request.epub3_export and plan.extraction:
        audio_asset = result.audio_path
        if not audio_asset and result.chapter_paths:
            audio_asset = result.chapter_paths[0]

        if audio_asset:
            try:

                from abogen.epub3.exporter import build_epub3_package

                epub_root = result.project_root or plan.output_layout.parent_dir
                from abogen.domain.output_paths import build_output_path

                epub_output_path = build_output_path(epub_root, request.original_filename, "epub")
                epub_existed = epub_output_path.exists()
                events.log("Generating EPUB 3 package...")
                try:
                    epub_path = build_epub3_package(
                        output_path=epub_output_path,
                        book_id=request.epub3_export.book_id,
                        extraction=plan.extraction,
                        metadata_tags=result.metadata or {},
                        chapter_markers=result.chapter_markers or [],
                        chunk_markers=result.chunk_markers or [],
                        chunks=request.chapter_chunk.chunks if request.chapter_chunk else [],
                        audio_path=audio_asset,
                        speaker_mode=request.chapter_chunk.speaker_mode if request.chapter_chunk else "single",
                        cover=request.cover,
                    )
                except Exception:
                    if not epub_existed:
                        try:
                            epub_output_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                    raise
                result.epub_path = epub_path
                result.artifacts["epub3"] = epub_path
                events.log(f"EPUB 3 package created at {epub_path}")
            except Exception as exc:
                events.log(f"Failed to generate EPUB 3: {exc}", level="error")
        else:
            events.log("Skipped EPUB 3 generation: audio output unavailable.", level="warning")

    # Build metadata payload and write metadata.json atomically.
    if plan is not None and plan.output_layout and plan.output_layout.metadata_dir:
        from abogen.domain.metadata_helpers import build_metadata_payload

        metadata_payload = build_metadata_payload(
            metadata=result.metadata,
            chapter_markers=result.chapter_markers,
            chunk_markers=result.chunk_markers,
            chunk_level=request.chapter_chunk.chunk_level if request.chapter_chunk else None,
            speaker_mode=request.chapter_chunk.speaker_mode if request.chapter_chunk else None,
            speakers=request.chapter_chunk.speakers if request.chapter_chunk else None,
            generate_epub3=bool(request.epub3_export),
        )

        metadata_dir = Path(plan.output_layout.metadata_dir)
        metadata_dir.mkdir(parents=True, exist_ok=True)
        metadata_file = metadata_dir / "metadata.json"

        import json

        _atomic_write_bytes(
            metadata_file,
            json.dumps(metadata_payload, indent=2).encode("utf-8"),
        )
        result.artifacts["metadata"] = metadata_file
        events.log(f"Metadata written to {metadata_file}")

    # Always write a clean .abogen.json sidecar next to the generated audio file
    if result.audio_path and Path(result.audio_path).is_file():
        try:
            from abogen.application.book_sidecar import write_book_sidecar

            audio_file = Path(result.audio_path)
            sibling_cover: Optional[Path] = None
            if request.cover.path and Path(request.cover.path).is_file():
                src_cover = Path(request.cover.path)
                ext = src_cover.suffix.lower() or ".jpg"
                target_cover = audio_file.with_name(f"{audio_file.stem}.cover{ext}")
                if not target_cover.exists():
                    _atomic_write_bytes(target_cover, src_cover.read_bytes())
                sibling_cover = target_cover
            elif request.cover.data:
                mime = (request.cover.mime or "").lower()
                ext = ".png" if "png" in mime else (".webp" if "webp" in mime else ".jpg")
                target_cover = audio_file.with_name(f"{audio_file.stem}.cover{ext}")
                if not target_cover.exists():
                    _atomic_write_bytes(target_cover, bytes(request.cover.data))
                sibling_cover = target_cover

            meta_tags = dict(result.metadata or request.metadata_tags or {})
            title = str(
                meta_tags.get("title")
                or Path(request.original_filename or audio_file.stem).stem
                or audio_file.stem
            ).strip()
            author = str(
                meta_tags.get("artist")
                or meta_tags.get("album_artist")
                or ""
            ).strip()
            dur_seconds: Optional[float] = None
            if result.chapter_markers:
                try:
                    dur_seconds = float(result.chapter_markers[-1].get("end") or 0.0)
                except (TypeError, ValueError):
                    dur_seconds = None
            if dur_seconds is None or dur_seconds <= 0:
                try:
                    import soundfile as sf

                    info = sf.info(str(audio_file))
                    if info.samplerate > 0:
                        dur_seconds = info.frames / float(info.samplerate)
                except Exception:
                    try:
                        from mutagen import File as MutagenFile  # type: ignore[import-untyped]

                        mf = MutagenFile(str(audio_file))
                        if mf is not None and getattr(mf, "info", None) is not None:
                            dur_seconds = float(getattr(mf.info, "length", 0.0) or 0.0) or None
                    except Exception:
                        pass

            from abogen.domain.gguf_registry import sample_rate_for_engine

            sample_rate = (
                sample_rate_for_engine(
                    (request.tts_provider or "").strip().lower(),
                    getattr(request, "tts_model", "") or "",
                )
                or 24000
            )
            sub_path = result.subtitle_paths[0] if result.subtitle_paths else None
            sidecar_path = write_book_sidecar(
                audio_file,
                title=title,
                author=author,
                source_filename=request.original_filename or audio_file.name,
                subtitle_path=Path(sub_path) if sub_path else None,
                epub_path=Path(result.epub_path) if result.epub_path else None,
                cover_path=sibling_cover,
                chapters=result.chapter_markers,
                tts_provider=request.tts_provider,
                tts_model=request.tts_model,
                voice=request.voice,
                voice_profile=request.voice_profile,
                language=request.language.value,
                speed=request.speed,
                sample_rate=sample_rate,
                duration_seconds=dur_seconds,
            )
            result.artifacts["sidecar"] = sidecar_path
        except Exception as exc:
            events.log(f"Could not write sidecar metadata: {exc}", level="debug")

    # Record override usage
    if result.usage_counter:
        try:
            from abogen.domain.chunk_utils import record_override_usage
            from abogen.infrastructure.pronunciation_store import increment_usage

            language_value = getattr(request.language, "value", request.language)
            job_context = SimpleNamespace(
                language=language_value,
                add_log=lambda message, level="warning": events.log(
                    message, level=level
                ),
            )
            record_override_usage(
                job_context,
                result.usage_counter,
                {},
                increment_usage=increment_usage,
            )
        except Exception as exc:
            events.log(f"Failed to record override usage: {exc}", level="debug")

    # Post-conversion hooks (Audiobookshelf, etc.)
    from abogen.application.integration_hooks import PostConversionHooks

    hooks = PostConversionHooks()
    hooks.run(request, result, events)



