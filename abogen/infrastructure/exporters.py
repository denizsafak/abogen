from __future__ import annotations

import json
import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional, Mapping, Sequence

from abogen.domain.ffmpeg_setup import ensure_ffmpeg
from abogen.domain.metadata_helpers import (
    split_people_field,
    split_simple_list,
    first_nonempty,
    extract_year,
    normalize_series_sequence,
    _SERIES_SEQUENCE_TAG_KEYS,
)
from abogen.epub3.exporter import build_epub3_package
from abogen.utils import create_process

if TYPE_CHECKING:
    from abogen.domain.config_types import CoverConfig

logger = logging.getLogger(__name__)


@dataclass
class ExportConfig:
    """Configuration for export operations."""
    ffmpeg_path: str = "ffmpeg"
    verify_ssl: bool = True


class ExportService:
    """Unified service for audiobook exports (M4B, FFMETADATA, EPUB3, Audiobookshelf)."""
    
    def __init__(self, config: Optional[ExportConfig] = None):
        self.config = config or ExportConfig()
        ensure_ffmpeg()
    
    # ----------------------------------------------------------------------
    # FFMETADATA
    # ----------------------------------------------------------------------
    
    def render_ffmetadata(
        self,
        metadata: Dict[str, Any],
        chapters: List[Dict[str, Any]],
    ) -> str:
        """Render FFMETADATA content."""
        lines = [";FFMETADATA1"]
        
        for key, value in (metadata or {}).items():
            if value is None:
                continue
            key_str = str(key).strip()
            if not key_str:
                continue
            lines.append(f"{key_str}={self._escape_ffmetadata_value(value)}")
        
        for chapter in chapters or []:
            start = chapter.get("start")
            end = chapter.get("end")
            if start is None or end is None:
                continue
            try:
                start_ms = max(0, int(round(float(start) * 1000)))
                end_ms = int(round(float(end) * 1000))
            except (TypeError, ValueError):
                continue
            if end_ms <= start_ms:
                end_ms = start_ms + 1
            lines.append("[CHAPTER]")
            lines.append("TIMEBASE=1/1000")
            lines.append(f"START={start_ms}")
            lines.append(f"END={end_ms}")
            title = chapter.get("title")
            if title:
                lines.append(f"title={self._escape_ffmetadata_value(title)}")
            voices = chapter.get("voices")
            if voices and isinstance(voices, list):
                voice_str = ", ".join(
                    f"{v.get('voice', '')}@{v.get('provider', '')}"
                    for v in voices if v.get("voice")
                )
                if voice_str:
                    lines.append(f"voice={self._escape_ffmetadata_value(voice_str)}")
        
        return "\n".join(lines) + "\n"
    
    @staticmethod
    def _escape_ffmetadata_value(value: Any) -> str:
        escaped = str(value).replace("\\", "\\\\").replace("\n", "\\n")
        escaped = escaped.replace("=", "\\=").replace(";", "\\;").replace("#", "\\#")
        return escaped
    
    def write_ffmetadata_file(
        self,
        audio_path: Path,
        metadata: Dict[str, Any],
        chapters: List[Dict[str, Any]],
    ) -> Optional[Path]:
        """Write FFMETADATA file to temp location."""
        content = self.render_ffmetadata(metadata, chapters)
        if content.strip() == ";FFMETADATA1":
            return None
        
        directory = audio_path.parent if audio_path.parent.exists() else Path(tempfile.gettempdir())
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            suffix=".ffmeta",
            delete=False,
            dir=str(directory),
        ) as handle:
            handle.write(content)
            return Path(handle.name)
    
    # ----------------------------------------------------------------------
    # M4B Export
    # ----------------------------------------------------------------------
    
    def embed_m4b_metadata(
        self,
        audio_path: Path,
        metadata: Dict[str, Any],
        chapters: List[Dict[str, Any]],
        cover: "CoverConfig | None" = None,
        cover_path: Optional[Path] = None,
        cover_mime: Optional[str] = None,
        log_callback: Optional[callable] = None,
    ) -> None:
        """Embed metadata and chapters into M4B file using FFmpeg + Mutagen."""
        from abogen.domain.config_types import CoverConfig
        temp_cover_file: Optional[Path] = None
        if isinstance(cover, CoverConfig):
            cover_path = cover.path
            cover_mime = cover.mime
            if (cover_path is None or not cover_path.exists()) and cover.data:
                import tempfile
                ext = ".png" if (cover_mime or "").endswith("png") else ".jpg"
                with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tf:
                    tf.write(cover.data)
                    temp_cover_file = Path(tf.name)
                cover_path = temp_cover_file
        ffmetadata_path = self.write_ffmetadata_file(audio_path, metadata, chapters)
        
        metadata_args = self._metadata_to_ffmpeg_args(metadata)
        
        cmd = ["ffmpeg", "-y", "-i", str(audio_path)]
        has_cover = bool(cover_path and cover_path.exists())
        
        if ffmetadata_path:
            cmd.extend(["-f", "ffmetadata", "-i", str(ffmetadata_path)])
        
        if has_cover:
            # Cover follows the audio and the optional ffmetadata input.
            cover_index = 2 if ffmetadata_path else 1
            cmd.extend(["-i", str(cover_path)])
            cmd.extend(["-map", "0:a"])
            cmd.extend(["-map", f"{cover_index}:v:0", "-c:v:0", "mjpeg", "-disposition:v:0", "attached_pic"])
            if cover_mime:
                cmd.extend(["-metadata:s:v:0", f"mimetype={cover_mime}"])
            cmd.extend(["-metadata:s:v:0", "title=Cover Art"])
        else:
            cmd.extend(["-map", "0:a"])
        
        cmd.extend(["-c:a", "copy"])
        
        if ffmetadata_path:
            cmd.extend(["-map_metadata", "1", "-map_chapters", "1"])
        else:
            cmd.extend(["-map_metadata", "0"])
        
        if metadata_args:
            cmd.extend(metadata_args)
        
        # use_metadata_tags makes the mp4 muxer silently drop attached_pic
        # streams, so it is only kept when there is no cover to embed.
        movflags = "+faststart" if has_cover else "+faststart+use_metadata_tags"
        cmd.extend(["-movflags", movflags])
        
        temp_output = audio_path.with_suffix(audio_path.suffix + ".tmp")
        if audio_path.suffix.lower() in {".m4b", ".mp4", ".m4a"}:
            cmd.extend(["-f", "mp4"])
        cmd.append(str(temp_output))
        
        if log_callback:
            log_callback("Embedding metadata into M4B output")
        
        try:
            process = create_process(cmd, text=True)
            return_code = process.wait()
        finally:
            if ffmetadata_path and ffmetadata_path.exists():
                try:
                    ffmetadata_path.unlink()
                except OSError:
                    pass
            if temp_cover_file and temp_cover_file.exists():
                try:
                    temp_cover_file.unlink()
                except OSError:
                    pass
        if return_code != 0:
            if temp_output.exists():
                temp_output.unlink(missing_ok=True)
            raise RuntimeError(f"ffmpeg failed to embed metadata (exit code {return_code})")
        try:
            temp_output.replace(audio_path)
        except BaseException:
            temp_output.unlink(missing_ok=True)
            raise
        
        if log_callback:
            log_callback("Embedded metadata and chapters into M4B output", "info")

        # Cover exports cannot use use_metadata_tags, so freeform tags and any
        # writable chapter atoms are applied in one mutagen open/save pass
        # instead of two full-file rewrites. Without custom tags and with the
        # usual read-only mutagen chapter API, no rewrite happens at all.
        self._finalize_m4b_mutagen(
            audio_path,
            metadata,
            chapters,
            write_freeform=has_cover,
            log_callback=log_callback,
        )

    def _finalize_m4b_mutagen(
        self,
        audio_path: Path,
        metadata: Dict[str, Any],
        chapters: List[Dict[str, Any]],
        *,
        write_freeform: bool,
        log_callback: Optional[callable] = None,
    ) -> None:
        custom: Dict[str, str] = {}
        if write_freeform:
            for key, value in (metadata or {}).items():
                if value in (None, ""):
                    continue
                key_str = str(key).strip()
                if key_str:
                    custom[key_str] = str(value)

        chapter_list = [entry for entry in (chapters or []) if isinstance(entry, Mapping)]
        if not custom and not chapter_list:
            return

        try:
            from mutagen.mp4 import MP4
        except ImportError:
            if log_callback:
                log_callback(
                    "Unable to write custom M4B tags because mutagen is not installed.",
                    "warning",
                )
                if chapter_list:
                    log_callback(
                        "Unable to write MP4 chapter atoms because mutagen is not installed.",
                        "warning",
                    )
            return

        # Probe the optional writable chapter API once. Current mutagen
        # releases expose no MP4Chapter; ffmpeg already wrote the chapter
        # atoms, so no extra full-file save is needed just to log that.
        chapter_cls = None
        try:
            from mutagen.mp4 import MP4Chapter as chapter_cls  # type: ignore[attr-defined]
        except ImportError:
            chapter_cls = None
        if chapter_list and chapter_cls is None:
            if log_callback:
                try:
                    import mutagen  # noqa: F401
                except ImportError:
                    log_callback(
                        "Unable to write MP4 chapter atoms because mutagen is not installed.",
                        "warning",
                    )
                else:
                    log_callback(
                        "Skipping the mutagen chapter pass: installed mutagen "
                        f"({getattr(mutagen, 'version_string', 'unknown')}) exposes no "
                        "writable MP4 chapter API. Chapters were already written by "
                        "ffmpeg, so the output is fully chaptered.",
                        "debug",
                    )

        if not custom and chapter_cls is None:
            return

        mp4 = None
        try:
            mp4 = MP4(str(audio_path))
        except Exception as exc:
            if log_callback:
                log_callback(f"Failed to open m4b for metadata embedding: {exc}", "warning")
            return

        changed = False
        if custom:
            try:
                from mutagen.mp4 import AtomDataType, MP4FreeForm

                if mp4.tags is None:
                    mp4.add_tags()
                for key_str, value in custom.items():
                    mp4.tags[f"----:com.apple.iTunes:{key_str}"] = [
                        MP4FreeForm(value.encode("utf-8"), dataformat=AtomDataType.UTF8)
                    ]
                changed = True
            except Exception as exc:
                if log_callback:
                    log_callback(
                        f"Failed to write custom M4B tags: {exc}", "warning"
                    )

        chapters_applied = 0
        if chapter_list and chapter_cls is not None:
            try:
                from abogen.domain.audio_helpers import build_m4b_chapter_atoms

                chapter_objects = build_m4b_chapter_atoms(chapter_list, chapter_cls)
                if chapter_objects:
                    mp4.chapters = chapter_objects
                    changed = True
                    chapters_applied = len(chapter_objects)
            except Exception as exc:
                if log_callback:
                    log_callback(
                        f"Failed to persist MP4 chapter atoms: {exc}", "warning"
                    )

        if changed:
            try:
                mp4.save()
                if chapters_applied and log_callback:
                    log_callback(
                        f"Applied {chapters_applied} chapter markers via mutagen",
                        "info",
                    )
            except Exception as exc:
                if log_callback:
                    log_callback(f"Failed to persist M4B metadata: {exc}", "warning")

    def _write_m4b_freeform_tags(
        self,
        audio_path: Path,
        metadata: Dict[str, Any],
        log_callback: Optional[callable] = None,
    ) -> None:
        """Store every metadata key as an MP4 freeform tag.

        Cover exports cannot use use_metadata_tags, so only keys the mp4
        muxer recognises reach standard atoms; this keeps the rest.
        """
        custom = {}
        for key, value in (metadata or {}).items():
            if value in (None, ""):
                continue
            key_str = str(key).strip()
            if key_str:
                custom[key_str] = str(value)
        if not custom:
            return
        try:
            from mutagen.mp4 import MP4, MP4FreeForm, AtomDataType
        except ImportError:
            if log_callback:
                log_callback("Unable to write custom M4B tags because mutagen is not installed.", "warning")
            return
        mp4 = MP4(str(audio_path))
        if mp4.tags is None:
            mp4.add_tags()
        for key_str, value in custom.items():
            mp4.tags[f"----:com.apple.iTunes:{key_str}"] = [
                MP4FreeForm(value.encode("utf-8"), dataformat=AtomDataType.UTF8)
            ]
        mp4.save()
    
    @staticmethod
    @staticmethod
    def _metadata_to_ffmpeg_args(metadata: Dict[str, Any]) -> List[str]:
        from abogen.domain.audio_helpers import metadata_to_ffmpeg_args

        return metadata_to_ffmpeg_args(metadata)
    
    def _apply_m4b_chapters_mutagen(
        self,
        audio_path: Path,
        chapters: List[Dict[str, Any]],
        log_callback: Optional[callable] = None,
    ) -> bool:
        """Apply chapter atoms using the shared domain helper."""
        from abogen.domain.audio_helpers import apply_m4b_chapters_with_mutagen

        callback = log_callback or (lambda _message, _level: None)
        return apply_m4b_chapters_with_mutagen(
            audio_path,
            chapters,
            log_callback=callback,
        )
    
    # ----------------------------------------------------------------------
    # EPUB3 Export
    # ----------------------------------------------------------------------
    
    def export_epub3(
        self,
        output_path: Path,
        book_id: str,
        extraction: Any,  # ExtractionResult
        metadata_tags: Dict[str, Any],
        chapter_markers: Sequence[Dict[str, Any]],
        chunk_markers: Sequence[Dict[str, Any]],
        chunks: Iterable[Dict[str, Any]],
        audio_path: Path,
        speaker_mode: str = "single",
        cover_path: Optional[Path] = None,
        cover_mime: Optional[str] = None,
    ) -> Path:
        """Export EPUB3 with media overlays."""
        return build_epub3_package(
            output_path=output_path,
            book_id=book_id,
            extraction=extraction,
            metadata_tags=metadata_tags,
            chapter_markers=chapter_markers,
            chunk_markers=chunk_markers,
            chunks=chunks,
            audio_path=audio_path,
            speaker_mode=speaker_mode,
            cover_image_path=cover_path,
            cover_image_mime=cover_mime,
        )
    



__all__ = [
    "ExportConfig",
    "ExportService",
]
