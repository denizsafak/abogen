"""Pydantic v2 request and response schemas for OpenAPI generation."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


# ─── System & Filesystem ─────────────────────────────────────────────


class HealthResponse(BaseModel):
    status: str = "ok"
    version: str


class PluginSummary(BaseModel):
    id: str
    name: str
    version: str
    description: str = ""
    capabilities: List[str] = Field(default_factory=list)


class CapabilitiesResponse(BaseModel):
    local_machine: bool
    host_mode: str
    version: str
    fs_roots: List[str]
    plugins: List[PluginSummary]
    gpu_available: bool
    auth_required: bool
    offline_mode_active: bool = False


class OpenPathRequest(BaseModel):
    path: str


class FsEntry(BaseModel):
    name: str
    path: str
    is_dir: bool
    size: Optional[int] = None


class FsListResponse(BaseModel):
    path: str
    parent: Optional[str] = None
    entries: List[FsEntry]
    truncated: bool = False


# ─── Jobs ────────────────────────────────────────────────────────────


class CreateJobRequest(BaseModel):
    source_path: Optional[str] = None
    direct_text: Optional[str] = None
    original_filename: str = ""
    language: str = "en-US"
    tts_provider: str = "kokoro"
    tts_model: str = ""
    voice: str = "af_heart"
    voice_profile: Optional[str] = None
    speed: float = 1.0
    use_gpu: bool = True
    supertonic_total_steps: int = 8
    output_format: str = "wav"
    silence_between_chapters: float = 2.0
    chapter_intro_delay: float = 0.0
    replace_single_newlines: bool = False
    read_title_intro: bool = False
    read_closing_outro: bool = True
    auto_prefix_chapter_titles: bool = True
    normalize_chapter_opening_caps: bool = False
    metadata_tags: Dict[str, Any] = Field(default_factory=dict)
    subtitle_mode: str = "Disabled"
    subtitle_format: str = "srt"
    max_subtitle_words: int = 50
    save_mode: str = "save_next_to_input"
    output_folder: Optional[str] = None
    save_chapters_separately: bool = False
    merge_chapters_at_end: bool = True
    separate_chapters_format: str = "wav"
    save_as_project: bool = False
    cover_image_path: Optional[str] = None
    cover_image_mime: Optional[str] = None
    generate_epub3: bool = False
    word_substitutions_enabled: bool = False
    word_substitutions_list: str = ""
    case_sensitive_substitutions: bool = False
    replace_all_caps: bool = False
    replace_numerals: bool = False
    fix_nonstandard_punctuation: bool = False
    is_subtitle_input: bool = False
    is_timestamp_text: bool = False
    use_silent_gaps: bool = False
    subtitle_speed_method: str = "tts"
    chapters: List[Dict[str, Any]] = Field(default_factory=list)
    chunks: List[Dict[str, Any]] = Field(default_factory=list)
    chunk_level: str = "paragraph"
    speaker_mode: str = "single"
    speakers: Dict[str, Any] = Field(default_factory=dict)
    pronunciation_overrides: List[Dict[str, Any]] = Field(default_factory=list)
    manual_overrides: List[Dict[str, Any]] = Field(default_factory=list)
    heteronym_overrides: List[Dict[str, Any]] = Field(default_factory=list)
    normalization_overrides: Optional[Dict[str, Any]] = None


class BatchCreateJobsRequest(BaseModel):
    jobs: List[CreateJobRequest]


class JobStateDTO(BaseModel):
    status: str
    progress: float
    processed_chars: int
    total_chars: int
    etr_str: str
    current_chapter: str
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    error: Optional[str] = None
    cancel_requested: bool
    pause_requested: bool


class JobResultDTO(BaseModel):
    audio_path: Optional[str] = None
    subtitle_paths: List[str] = Field(default_factory=list)
    chapter_paths: List[str] = Field(default_factory=list)
    epub_path: Optional[str] = None
    artifacts: Dict[str, str] = Field(default_factory=dict)


class JobResponse(BaseModel):
    id: str
    created_at: float
    queue_position: Optional[int] = None
    original_filename: str
    request: Dict[str, Any]
    state: JobStateDTO
    result: JobResultDTO
    book_meta: Dict[str, Any] = Field(default_factory=dict)


class ReorderJobRequest(BaseModel):
    direction: str = "up"


class RegenerateChapterRequest(BaseModel):
    voice: Optional[str] = None
    tts_provider: Optional[str] = None
    tts_model: Optional[str] = None
    text: Optional[str] = None


class PreviewProcessedChaptersRequest(BaseModel):
    chapter_index: Optional[int] = None
    text: Optional[str] = None


class JobListResponse(BaseModel):
    jobs: List[JobResponse]


class JobEventDTO(BaseModel):
    seq: int
    job_id: Optional[str] = None
    type: str
    timestamp: float
    data: Dict[str, Any]


class JobEventsResponse(BaseModel):
    events: List[JobEventDTO]


# ─── Drafts ──────────────────────────────────────────────────────────


class CreateTextDraftRequest(BaseModel):
    text: str
    title: str = "Direct Text"
    options: Dict[str, Any] = Field(default_factory=dict)


class CreatePathDraftRequest(BaseModel):
    path: str
    original_filename: Optional[str] = None
    options: Dict[str, Any] = Field(default_factory=dict)


class UpdateDraftRequest(BaseModel):
    original_filename: Optional[str] = None
    metadata_tags: Optional[Dict[str, Any]] = None
    chapters: Optional[List[Dict[str, Any]]] = None
    chunk_level: Optional[str] = None
    chunks: Optional[List[Dict[str, Any]]] = None
    speaker_mode: Optional[str] = None
    speakers: Optional[Dict[str, Any]] = None
    pronunciation_overrides: Optional[List[Dict[str, Any]]] = None
    manual_overrides: Optional[List[Dict[str, Any]]] = None
    heteronym_overrides: Optional[List[Dict[str, Any]]] = None
    normalization_overrides: Optional[Dict[str, Any]] = None
    options: Optional[Dict[str, Any]] = None
    is_timestamp_text: Optional[bool] = None


class CommitDraftRequest(BaseModel):
    overrides: Dict[str, Any] = Field(default_factory=dict)


class DraftResponse(BaseModel):
    id: str
    created_at: float
    updated_at: float
    expires_at: Optional[float] = None
    source_type: str
    is_subtitle: bool
    is_timestamp_text: bool
    source_path: Optional[str] = None
    direct_text: Optional[str] = None
    original_filename: str
    metadata_tags: Dict[str, Any] = Field(default_factory=dict)
    chapters: List[Dict[str, Any]] = Field(default_factory=list)
    subtitle_count: int = 0
    total_characters: int = 0
    cover_image_path: Optional[str] = None
    cover_image_mime: Optional[str] = None
    has_cover: bool = False
    chunk_level: str = "paragraph"
    chunks: List[Dict[str, Any]] = Field(default_factory=list)
    speaker_mode: str = "single"
    speakers: Dict[str, Any] = Field(default_factory=dict)
    speaker_analysis: Dict[str, Any] = Field(default_factory=dict)
    entity_summary: Dict[str, Any] = Field(default_factory=dict)
    pronunciation_overrides: List[Dict[str, Any]] = Field(default_factory=list)
    manual_overrides: List[Dict[str, Any]] = Field(default_factory=list)
    heteronym_overrides: List[Dict[str, Any]] = Field(default_factory=list)
    normalization_overrides: Optional[Dict[str, Any]] = None
    options: Dict[str, Any] = Field(default_factory=dict)


# ─── Voices, Speakers, Overrides, Integrations, Models, Settings ─────


class VoiceProfileSaveRequest(BaseModel):
    name: str
    original_name: Optional[str] = None
    # Optional stored-order index for a brand-new mix (insertion point
    # among saved mixes); omitted keeps the mix's current slot.
    position: Optional[int] = None
    profile: Optional[Dict[str, Any]] = None
    provider: str = "kokoro"
    language: Optional[str] = None
    voices: List[Any] = Field(default_factory=list)
    voice: Optional[str] = None
    total_steps: Optional[int] = None
    speed: Optional[float] = None


class VoiceProfileDuplicateRequest(BaseModel):
    name: str
    # Optional stored-order index for the copy; defaults to directly
    # after the original mix.
    position: Optional[int] = None


class VoiceProfileReorderRequest(BaseModel):
    # Desired stored order (names first); unmentioned profiles keep their
    # relative order after these.
    order: list[str] = []


class VoiceProfileImportRequest(BaseModel):
    data: Dict[str, Any]
    replace_existing: bool = False


class VoicePreviewRequest(BaseModel):
    text: str = "Hello world"
    voice: str = "af_heart"
    language: Optional[str] = None
    speed: Optional[float] = None
    use_gpu: Optional[bool] = None
    tts_provider: str = "kokoro"
    tts_model: str = ""
    supertonic_total_steps: int = 8
    max_seconds: float = 8.0
    instruct: Optional[str] = None
    # Studio round-trips: a fixed seed makes a take reproducible, the preview
    # id lets the UI discard a stale response, and the variant id pins the
    # weights the take was generated with.
    seed: Optional[int] = None
    allow_cpu_fallback: bool = False
    preview_id: str = ""
    variant_id: str = ""


class SpeakerConfigSaveRequest(BaseModel):
    name: str
    config: Dict[str, Any]


class PronunciationOverrideCreate(BaseModel):
    language: str = "en"
    token: str
    pronunciation: str = ""
    voice: Optional[str] = None
    notes: Optional[str] = None
    context: Optional[str] = None


class NormalizationPreviewRequest(BaseModel):
    text: str


class AudiobookshelfTestRequest(BaseModel):
    base_url: Optional[str] = None
    api_token: Optional[str] = None
    library_id: Optional[str] = None
    use_saved_token: bool = True


class CalibreTestRequest(BaseModel):
    base_url: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    verify_ssl: bool = True
    use_saved_password: bool = True


class CalibreImportRequest(BaseModel):
    href: str
    metadata: Optional[Dict[str, Any]] = None


class LLMModelsRequest(BaseModel):
    base_url: Optional[str] = None
    api_token: Optional[str] = None
    api_key: Optional[str] = None
    timeout: Optional[float] = None


class LLMPreviewRequest(BaseModel):
    text: str
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None
    prompt: Optional[str] = None
    context_mode: Optional[str] = None
    timeout: Optional[float] = None


class ModelDownloadRequest(BaseModel):
    categories: Optional[List[str]] = None


class CustomModelCreateRequest(BaseModel):
    engine_id: str
    name: str
    source: str = "huggingface"
    repo_id: str = ""
    filename: str = ""
    revision: str = ""
    local_path: str = ""
    quality_notes: str = ""
    license_name: str = ""
    install_now: bool = False
    capabilities: List[str] = Field(default_factory=list)


class SetActiveEngineModelRequest(BaseModel):
    model_id: str


class SettingsPatchRequest(BaseModel):
    values: Dict[str, Any]
