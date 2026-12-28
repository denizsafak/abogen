"""Source analysis and stateful multi-step DraftService.

Replaces WebUI's in-memory ``PendingJob`` + ``build_pending_job_from_extraction``
and PyQt's blocking pre-conversion prompts with a persistent SQLite-backed
preparation workflow.
"""

from __future__ import annotations

import mimetypes
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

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
from abogen.application.job_manager import JobManager, ManagedJob
from abogen.application.storage import (
    SQLiteStore,
    _parse_language,
    _parse_output_format,
    _parse_save_mode,
    _parse_subtitle_format,
    _parse_subtitle_mode,
)
from abogen.domain.enums import InputFormat
from abogen.domain.file_type import auto_select_relevant_chapters, infer_file_type
from abogen.domain.subtitle_processor import parse_subtitle_file
from abogen.domain.text_utils import calculate_text_length
from abogen.domain.subtitle_utils import detect_timestamps_in_text
from abogen.domain.text_extractor import ExtractedChapter, extract_from_path


@dataclass
class SourceAnalysis:
    source_type: str
    is_subtitle: bool
    is_timestamp_text: bool
    original_filename: str
    source_path: Optional[Path]
    metadata: Dict[str, Any] = field(default_factory=dict)
    chapters: List[Dict[str, Any]] = field(default_factory=list)
    subtitle_count: int = 0
    total_characters: int = 0
    cover_image: Optional[bytes] = None
    cover_mime: Optional[str] = None


def _build_chapter_entries(
    extracted: List[ExtractedChapter],
    file_type: str,
) -> List[Dict[str, Any]]:
    filter_res = auto_select_relevant_chapters(extracted, file_type)
    kept_ids = {id(ch) for ch in filter_res.kept}
    chapters: List[Dict[str, Any]] = []
    for idx, ch in enumerate(extracted):
        chapters.append(
            {
                "id": f"ch_{idx + 1}",
                "index": idx,
                "order": idx,
                "title": ch.title,
                "text": ch.text,
                "characters": ch.characters,
                "enabled": id(ch) in kept_ids if filter_res.kept else True,
            }
        )
    return chapters


def analyze_source(path: Path) -> SourceAnalysis:
    """Inspect a source file and return extracted chapters, metadata, and type."""
    source_path = Path(path)
    if not source_path.is_file():
        # Directories are never valid book sources here: ebooklib's
        # directory mode would follow OPF hrefs outside the directory.
        raise FileNotFoundError(f"Source file not found: {source_path}")

    fmt = InputFormat.from_path(source_path)

    if fmt.is_subtitle:
        entries = parse_subtitle_file(str(source_path), is_timestamp_text=False)
        total_chars = sum(calculate_text_length(text) for _, _, text in entries)
        return SourceAnalysis(
            source_type=fmt.value,
            is_subtitle=True,
            is_timestamp_text=False,
            original_filename=source_path.name,
            source_path=source_path,
            subtitle_count=len(entries),
            total_characters=total_chars,
        )

    if fmt == InputFormat.TXT and detect_timestamps_in_text(str(source_path)):
        entries = parse_subtitle_file(str(source_path), is_timestamp_text=True)
        total_chars = sum(calculate_text_length(text) for _, _, text in entries)
        return SourceAnalysis(
            source_type="timestamp_text",
            is_subtitle=False,
            is_timestamp_text=True,
            original_filename=source_path.name,
            source_path=source_path,
            subtitle_count=len(entries),
            total_characters=total_chars,
        )

    extraction = extract_from_path(source_path)
    file_type = infer_file_type(source_path)
    chapters = _build_chapter_entries(extraction.chapters, file_type)
    total_chars = sum(int(ch["characters"]) for ch in chapters)
    return SourceAnalysis(
        source_type=fmt.value,
        is_subtitle=False,
        is_timestamp_text=False,
        original_filename=source_path.name,
        source_path=source_path,
        metadata=dict(extraction.metadata or {}),
        chapters=chapters,
        subtitle_count=0,
        total_characters=total_chars,
        cover_image=extraction.cover_image,
        cover_mime=extraction.cover_mime,
    )


@dataclass
class Draft:
    id: str
    created_at: float
    updated_at: float
    expires_at: Optional[float]
    source_type: str
    is_subtitle: bool
    is_timestamp_text: bool
    source_path: Optional[Path]
    direct_text: Optional[str]
    original_filename: str
    metadata_tags: Dict[str, Any] = field(default_factory=dict)
    chapters: List[Dict[str, Any]] = field(default_factory=list)
    subtitle_count: int = 0
    total_characters: int = 0
    cover_image_path: Optional[Path] = None
    cover_image_mime: Optional[str] = None
    cover_bytes: Optional[bytes] = None
    ephemeral_source_path: Optional[Path] = None
    chunk_level: str = "paragraph"
    chunks: List[Dict[str, Any]] = field(default_factory=list)
    speaker_mode: str = "single"
    speakers: Dict[str, Any] = field(default_factory=dict)
    speaker_analysis: Dict[str, Any] = field(default_factory=dict)
    entity_summary: Dict[str, Any] = field(default_factory=dict)
    pronunciation_overrides: List[Dict[str, Any]] = field(default_factory=list)
    manual_overrides: List[Dict[str, Any]] = field(default_factory=list)
    heteronym_overrides: List[Dict[str, Any]] = field(default_factory=list)
    normalization_overrides: Optional[Dict[str, Any]] = None
    options: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "expires_at": self.expires_at,
            "source_type": self.source_type,
            "is_subtitle": self.is_subtitle,
            "is_timestamp_text": self.is_timestamp_text,
            "source_path": str(self.source_path) if self.source_path else None,
            "direct_text": self.direct_text,
            "original_filename": self.original_filename,
            "metadata_tags": dict(self.metadata_tags),
            "chapters": [dict(c) for c in self.chapters],
            "subtitle_count": self.subtitle_count,
            "total_characters": self.total_characters,
            "cover_image_path": str(self.cover_image_path) if self.cover_image_path else None,
            "cover_image_mime": self.cover_image_mime,
            "has_cover": bool(self.cover_bytes or self.cover_image_path),
            "chunk_level": self.chunk_level,
            "chunks": [dict(c) for c in self.chunks],
            "speaker_mode": self.speaker_mode,
            "speakers": dict(self.speakers),
            "speaker_analysis": dict(self.speaker_analysis),
            "entity_summary": dict(self.entity_summary),
            "pronunciation_overrides": [dict(x) for x in self.pronunciation_overrides],
            "manual_overrides": [dict(x) for x in self.manual_overrides],
            "heteronym_overrides": [dict(x) for x in self.heteronym_overrides],
            "normalization_overrides": (
                dict(self.normalization_overrides)
                if self.normalization_overrides is not None
                else None
            ),
            "options": dict(self.options),
        }

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> "Draft":
        p = row["payload"]
        sp = p.get("source_path")
        cp = p.get("cover_image_path")
        return cls(
            id=str(row["id"]),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
            expires_at=row.get("expires_at"),
            source_type=str(p.get("source_type", "txt")),
            is_subtitle=bool(p.get("is_subtitle", False)),
            is_timestamp_text=bool(p.get("is_timestamp_text", False)),
            source_path=Path(sp) if sp else None,
            direct_text=p.get("direct_text"),
            original_filename=str(p.get("original_filename", "")),
            metadata_tags=dict(p.get("metadata_tags") or {}),
            chapters=[dict(c) for c in p.get("chapters", [])],
            subtitle_count=int(p.get("subtitle_count", 0)),
            total_characters=int(p.get("total_characters", 0)),
            cover_image_path=Path(cp) if cp else None,
            cover_image_mime=p.get("cover_image_mime"),
            chunk_level=str(p.get("chunk_level", "paragraph")),
            chunks=[dict(c) for c in p.get("chunks", [])],
            speaker_mode=str(p.get("speaker_mode", "single")),
            speakers=dict(p.get("speakers") or {}),
            speaker_analysis=dict(p.get("speaker_analysis") or {}),
            entity_summary=dict(p.get("entity_summary") or {}),
            pronunciation_overrides=[dict(x) for x in p.get("pronunciation_overrides", [])],
            manual_overrides=[dict(x) for x in p.get("manual_overrides", [])],
            heteronym_overrides=[dict(x) for x in p.get("heteronym_overrides", [])],
            normalization_overrides=(
                dict(p["normalization_overrides"])
                if p.get("normalization_overrides") is not None
                else None
            ),
            options=dict(p.get("options") or {}),
        )


_UPDATABLE_DRAFT_FIELDS = frozenset({
    "original_filename",
    "metadata_tags",
    "chapters",
    "chunk_level",
    "chunks",
    "speaker_mode",
    "speakers",
    "speaker_analysis",
    "entity_summary",
    "pronunciation_overrides",
    "manual_overrides",
    "heteronym_overrides",
    "normalization_overrides",
    "options",
    "is_timestamp_text",
    "cover_image_path",
    "cover_image_mime",
})


class DraftService:
    """Manages multi-step preparation drafts in memory or backed by SQLiteStore."""

    def __init__(
        self,
        store: Optional[SQLiteStore] = None,
        *,
        cover_dir: Optional[Path] = None,
        default_ttl_seconds: float = 86400.0,
        persist: bool = True,
        settings_provider: Optional[Callable[[], Mapping[str, Any]]] = None,
    ) -> None:
        self._store = store if persist else None
        self._persist_enabled = bool(persist and store is not None)
        self._cover_dir = Path(cover_dir) if (cover_dir is not None and self._persist_enabled) else None
        self._default_ttl = float(default_ttl_seconds)
        self._settings_provider = settings_provider
        self._lock = threading.RLock()
        self._memory_drafts: Dict[str, Draft] = {}

    def _save_cover(
        self,
        draft_id: str,
        cover_bytes: Optional[bytes],
        cover_mime: Optional[str],
    ) -> Optional[Path]:
        if not cover_bytes or self._cover_dir is None:
            return None
        self._cover_dir.mkdir(parents=True, exist_ok=True)
        ext = mimetypes.guess_extension(cover_mime or "") or ".img"
        target = self._cover_dir / f"{draft_id}{ext}"
        target.write_bytes(cover_bytes)
        return target

    @staticmethod
    def _cleanup_ephemeral_file(path: Optional[Path]) -> None:
        if path is None:
            return
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass

    def create_from_path(
        self,
        path: Path,
        *,
        original_filename: Optional[str] = None,
        options: Optional[Dict[str, Any]] = None,
        ephemeral_source: bool = False,
    ) -> Draft:
        self.purge_expired()
        analysis = analyze_source(path)
        draft_id = uuid.uuid4().hex
        now = time.time()
        expires_at = now + self._default_ttl if self._default_ttl > 0 else None
        cover_path = self._save_cover(draft_id, analysis.cover_image, analysis.cover_mime)

        draft = Draft(
            id=draft_id,
            created_at=now,
            updated_at=now,
            expires_at=expires_at,
            source_type=analysis.source_type,
            is_subtitle=analysis.is_subtitle,
            is_timestamp_text=analysis.is_timestamp_text,
            source_path=analysis.source_path,
            direct_text=None,
            original_filename=original_filename or analysis.original_filename,
            metadata_tags=analysis.metadata,
            chapters=analysis.chapters,
            subtitle_count=analysis.subtitle_count,
            total_characters=analysis.total_characters,
            cover_image_path=cover_path,
            cover_image_mime=analysis.cover_mime,
            cover_bytes=analysis.cover_image if cover_path is None else None,
            ephemeral_source_path=analysis.source_path if ephemeral_source else None,
            options=dict(options or {}),
        )
        self._persist(draft)
        return draft

    def create_from_text(
        self,
        text: str,
        *,
        title: str = "Direct Text",
        options: Optional[Dict[str, Any]] = None,
    ) -> Draft:
        from abogen.domain.text_chapters import parse_chapters_from_text

        self.purge_expired()
        draft_id = uuid.uuid4().hex
        now = time.time()
        expires_at = now + self._default_ttl if self._default_ttl > 0 else None
        raw_chapters = parse_chapters_from_text(text or "", default_title=title)
        chapters = [
            {
                "id": f"ch_{idx + 1}",
                "index": idx,
                "order": idx,
                "title": ch_title,
                "text": ch_text,
                "characters": calculate_text_length(ch_text),
                "enabled": True,
            }
            for idx, (ch_title, ch_text) in enumerate(raw_chapters)
        ]
        total_chars = sum(int(c["characters"]) for c in chapters)
        draft = Draft(
            id=draft_id,
            created_at=now,
            updated_at=now,
            expires_at=expires_at,
            source_type="txt",
            is_subtitle=False,
            is_timestamp_text=False,
            source_path=None,
            direct_text=text,
            original_filename=f"{title}.txt" if not title.endswith(".txt") else title,
            metadata_tags={"title": title},
            chapters=chapters,
            total_characters=total_chars,
            options=dict(options or {}),
        )
        self._persist(draft)
        return draft

    def get(self, draft_id: str) -> Optional[Draft]:
        if not self._persist_enabled:
            with self._lock:
                draft = self._memory_drafts.get(draft_id)
                if draft is None:
                    return None
                if draft.expires_at is not None and draft.expires_at <= time.time():
                    self._memory_drafts.pop(draft_id, None)
                    self._cleanup_ephemeral_file(draft.ephemeral_source_path)
                    return None
                return draft
        assert self._store is not None
        row = self._store.get_draft(draft_id)
        if row is None:
            return None
        return Draft.from_row(row)

    def list_drafts(self) -> List[Draft]:
        if not self._persist_enabled:
            self.purge_expired()
            with self._lock:
                return sorted(self._memory_drafts.values(), key=lambda d: d.updated_at, reverse=True)
        assert self._store is not None
        return [Draft.from_row(row) for row in self._store.list_drafts()]

    def update(self, draft_id: str, patch: Mapping[str, Any]) -> Optional[Draft]:
        with self._lock:
            draft = self.get(draft_id)
            if draft is None:
                return None
            for key, value in patch.items():
                if key == "cover_bytes":
                    draft.cover_bytes = value
                    continue
                if key not in _UPDATABLE_DRAFT_FIELDS:
                    continue
                if key == "options" and isinstance(value, Mapping):
                    draft.options.update(value)
                elif key == "metadata_tags" and isinstance(value, Mapping):
                    draft.metadata_tags.update(value)
                elif key == "cover_image_path":
                    draft.cover_image_path = Path(value) if value else None
                else:
                    setattr(draft, key, value)
            if "chapters" in patch:
                draft.total_characters = sum(
                    int(c.get("characters", calculate_text_length(str(c.get("text", "")))))
                    for c in draft.chapters
                    if c.get("enabled", True)
                )
            draft.updated_at = time.time()
            self._persist(draft)
            return draft

    def delete(self, draft_id: str, *, keep_ephemeral_source: bool = False) -> bool:
        if not self._persist_enabled:
            with self._lock:
                draft = self._memory_drafts.pop(draft_id, None)
                if draft is None:
                    return False
                if not keep_ephemeral_source:
                    self._cleanup_ephemeral_file(draft.ephemeral_source_path)
                return True
        assert self._store is not None
        return self._store.delete_draft(draft_id)

    def cleanup(self) -> None:
        """Release memory drafts and remove their ephemeral source files.

        Called by the runtime on shutdown so uploaded temp books do not
        outlive the server process.
        """
        with self._lock:
            drafts = list(self._memory_drafts.values())
            self._memory_drafts.clear()
        for draft in drafts:
            self._cleanup_ephemeral_file(draft.ephemeral_source_path)

    def close(self) -> None:
        self.cleanup()

    def purge_expired(self, now: Optional[float] = None) -> int:
        ts = time.time() if now is None else float(now)
        if not self._persist_enabled:
            removed = 0
            with self._lock:
                expired_ids = [
                    did
                    for did, d in self._memory_drafts.items()
                    if d.expires_at is not None and d.expires_at <= ts
                ]
                for did in expired_ids:
                    d = self._memory_drafts.pop(did, None)
                    if d is not None:
                        self._cleanup_ephemeral_file(d.ephemeral_source_path)
                        removed += 1
            return removed
        assert self._store is not None
        return self._store.purge_expired_drafts(now=now)

    def commit(
        self,
        draft_id: str,
        job_manager: JobManager,
        *,
        request_overrides: Optional[Mapping[str, Any]] = None,
        base_settings: Optional[Mapping[str, Any]] = None,
    ) -> ManagedJob:
        # Callers rely on commit being synchronous; enqueue transfers
        # ephemeral source ownership to the job before the draft is removed.
        draft = self.get(draft_id)
        if draft is None:
            raise KeyError(f"Draft not found: {draft_id}")

        global_settings: Dict[str, Any] = {}
        if base_settings is not None:
            global_settings = dict(base_settings)
        elif callable(self._settings_provider):
            try:
                global_settings = dict(self._settings_provider() or {})
            except Exception:
                global_settings = {}

        opts: Dict[str, Any] = dict(global_settings)
        opts.update(draft.options)
        if request_overrides:
            opts.update(request_overrides)

        subtitle_input = None
        if draft.is_subtitle or draft.is_timestamp_text:
            subtitle_input = SubtitleInputConfig(
                is_timestamp_text=draft.is_timestamp_text,
                use_silent_gaps=bool(opts.get("use_silent_gaps", True)),
                subtitle_speed_method=str(opts.get("subtitle_speed_method", "tts") or "tts"),
            )

        word_substitution = None
        if opts.get("word_substitutions_enabled", False):
            word_substitution = WordSubstitutionConfig(
                substitutions_list=str(opts.get("word_substitutions_list", "")),
                case_sensitive=bool(opts.get("case_sensitive_substitutions", False)),
                replace_caps=bool(opts.get("replace_all_caps", False)),
                replace_numerals=bool(opts.get("replace_numerals", False)),
                fix_punctuation=bool(opts.get("fix_nonstandard_punctuation", False)),
            )

        epub3_export = (
            Epub3ExportConfig(book_id=draft.id)
            if bool(opts.get("generate_epub3", False))
            else None
        )

        output_folder_raw = opts.get("output_folder")
        save_mode_parsed = _parse_save_mode(opts.get("save_mode", "save_next_to_input"))
        # For browser-uploaded ephemeral temp files, never dump final audiobooks into /tmp.
        if (
            draft.ephemeral_source_path is not None
            and save_mode_parsed.value == "save_next_to_input"
        ):
            fallback_folder = str(opts.get("output_folder") or "").strip()
            if not fallback_folder:
                folders = opts.get("book_folders") or []
                if isinstance(folders, list) and folders:
                    fallback_folder = str(folders[0] or "").strip()
            if fallback_folder:
                output_folder_raw = fallback_folder
                save_mode_parsed = _parse_save_mode("choose_output_folder")

        default_lang = opts.get("language") or "en-US"
        default_provider = opts.get("tts_provider") or "kokoro"
        default_model = opts.get("tts_model") or ""
        default_voice = opts.get("voice") or "af_heart"
        chunk_level = str(opts.get("chunk_level") or draft.chunk_level or "paragraph")
        if chunk_level not in ("paragraph", "sentence"):
            chunk_level = "paragraph"

        # GPU acceleration is one global setting (Settings > System &
        # Performance); per-book overrides no longer exist, so a stored
        # per-book ``use_gpu`` in draft options is intentionally ignored.
        try:
            from abogen.domain.settings_core import load_settings

            global_use_gpu = bool(load_settings().get("use_gpu", True))
        except Exception:
            global_use_gpu = True

        request = ConversionRequest(
            source_path=draft.source_path,
            direct_text=draft.direct_text,
            original_filename=draft.original_filename,
            language=_parse_language(default_lang),
            tts_provider=str(default_provider or "kokoro"),
            tts_model=str(default_model or ""),
            voice=str(default_voice or "M1"),
            voice_profile=opts.get("voice_profile"),
            speed=float(opts.get("speed", 1.0)),
            use_gpu=global_use_gpu,
            supertonic_total_steps=int(opts.get("supertonic_total_steps", 8)),
            output_format=_parse_output_format(opts.get("output_format", "m4b")),
            silence_between_chapters=float(opts.get("silence_between_chapters", 2.0)),
            chapter_intro_delay=float(opts.get("chapter_intro_delay", 0.5)),
            replace_single_newlines=bool(opts.get("replace_single_newlines", True)),
            use_spacy_segmentation=bool(opts.get("use_spacy_segmentation", True)),
            read_title_intro=bool(opts.get("read_title_intro", False)),
            read_closing_outro=bool(opts.get("read_closing_outro", True)),
            auto_prefix_chapter_titles=bool(opts.get("auto_prefix_chapter_titles", True)),
            normalize_chapter_opening_caps=bool(
                opts.get("normalize_chapter_opening_caps", True)
            ),
            metadata_tags=dict(draft.metadata_tags),
            subtitle=SubtitleConfig(
                mode=_parse_subtitle_mode(opts.get("subtitle_mode", "Sentence + Comma")),
                format=_parse_subtitle_format(opts.get("subtitle_format", "ass_centered_narrow")),
                max_words=int(opts.get("max_subtitle_words", 50)),
                style=str(opts.get("subtitle_format", "ass_centered_narrow") or "ass_centered_narrow"),
            ),
            save=SaveConfig(
                mode=save_mode_parsed,
                output_folder=Path(output_folder_raw) if output_folder_raw else None,
                save_chapters_separately=bool(opts.get("save_chapters_separately", False)),
                merge_chapters_at_end=bool(opts.get("merge_chapters_at_end", True)),
                separate_chapters_format=_parse_output_format(
                    opts.get("separate_chapters_format", "wav")
                ),
                save_as_project=bool(opts.get("save_as_project", False)),
            ),
            cover=CoverConfig(
                path=draft.cover_image_path,
                mime=draft.cover_image_mime,
                data=draft.cover_bytes,
            ),
            pronunciation=PronunciationConfig(
                pronunciation_overrides=list(draft.pronunciation_overrides),
                manual_overrides=list(draft.manual_overrides),
                heteronym_overrides=list(draft.heteronym_overrides),
                normalization_overrides=draft.normalization_overrides,
            ),
            epub3_export=epub3_export,
            word_substitution=word_substitution,
            subtitle_input=subtitle_input,
            chapter_chunk=ChapterChunkConfig(
                chapter_overrides=list(draft.chapters),
                chunks=list(draft.chunks),
                chunk_level=chunk_level,
                speaker_mode=draft.speaker_mode,
                speakers=dict(draft.speakers),
            ),
        )

        job = job_manager.enqueue(request, ephemeral_source_path=draft.ephemeral_source_path)
        self.delete(draft_id, keep_ephemeral_source=True)
        return job

    def _persist(self, draft: Draft) -> None:
        if not self._persist_enabled:
            with self._lock:
                self._memory_drafts[draft.id] = draft
            return
        assert self._store is not None
        self._store.upsert_draft(
            draft.id,
            created_at=draft.created_at,
            updated_at=draft.updated_at,
            expires_at=draft.expires_at,
            payload=draft.to_dict(),
        )


__all__ = [
    "Draft",
    "DraftService",
    "SourceAnalysis",
    "analyze_source",
]
