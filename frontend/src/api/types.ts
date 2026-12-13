export interface Capabilities {
  local_machine: boolean;
  host_mode: "web" | "desktop" | string;
  version: string;
  fs_roots: string[];
  plugins: {
    id: string;
    name: string;
    version: string;
    description: string;
    capabilities: string[];
  }[];
  gpu_available: boolean;
  auth_required: boolean;
  offline_mode_active?: boolean;
}

export interface FsEntry {
  name: string;
  path: string;
  is_dir: boolean;
  size?: number | null;
}

export interface FsListResponse {
  path: string;
  parent: string | null;
  entries: FsEntry[];
}

export interface JobStateDTO {
  status: "pending" | "running" | "paused" | "completed" | "failed" | "cancelled";
  progress: number;
  processed_chars: number;
  total_chars: number;
  etr_str: string;
  current_chapter: string;
  started_at: number | null;
  finished_at: number | null;
  error: string | null;
  cancel_requested: boolean;
  pause_requested: boolean;
}

export interface JobResultDTO {
  audio_path: string | null;
  subtitle_paths: string[];
  chapter_paths: string[];
  epub_path: string | null;
  artifacts: Record<string, string>;
}

export interface JobBookMeta {
  title?: string;
  author?: string;
  chapter_count?: number;
  duration_seconds?: number | null;
  has_cover?: boolean;
  voice_label?: string;
  provider_id?: string;
  folder_path?: string | null;
}

export interface JobDTO {
  id: string;
  created_at: number;
  queue_position: number | null;
  original_filename: string;
  request: Record<string, unknown>;
  state: JobStateDTO;
  result: JobResultDTO;
  book_meta?: JobBookMeta;
}

export interface JobChapterDTO {
  index: number;
  title: string;
  status: "pending" | "generating" | "ready" | "failed" | string;
  start: number;
  end: number;
  duration: number;
  voice: string;
  characters: number;
}

export interface BookFolderInfo {
  path: string;
  name: string;
  exists: boolean;
  book_count: number;
  audiobook_count: number;
  readable?: boolean;
  error?: string | null;
  truncated?: boolean;
}

export interface FolderScanStatus {
  path: string;
  name: string;
  exists: boolean;
  readable: boolean;
  item_count: number;
  book_count: number;
  audiobook_count: number;
  truncated: boolean;
  error?: string | null;
}

export interface FolderBookItem {
  path: string;
  folder: string;
  name: string;
  title: string;
  author: string;
  kind: "source" | "audiobook";
  extension: string;
  size_bytes: number;
  modified_at: number;
  duration_seconds: number | null;
  chapter_count: number | null;
  has_cover: boolean;
  book_id?: string;
  has_sidecar?: boolean;
  has_subtitles?: boolean;
  subtitle_path?: string | null;
  cover_path?: string | null;
  epub_path?: string | null;
  voice_label?: string;
  provider_id?: string;
  language?: string;
  chapters?: ReaderChapter[] | null;
  job_id?: string | null;
  created_at?: string | null;
  audio_url?: string | null;
  cover_url?: string | null;
  progress?: Partial<PlaybackProgressItem> | null;
  finished?: boolean;
  finished_at?: string | null;
  sidecar_warning?: string | null;
}

export interface LibraryBooksResponse {
  books: FolderBookItem[];
  folders?: string[];
  folder_statuses?: FolderScanStatus[];
  warnings?: string[];
}

export interface PlaybackProgressItem {
  book_id: string;
  title: string;
  audio_path?: string | null;
  job_id?: string | null;
  position_seconds: number;
  duration_seconds: number;
  chapter_index: number;
  chapter_title: string;
  cue_index?: number | null;
  word_index?: number | null;
  percent: number;
  completed: boolean;
  last_played_at: number;
}

export interface PlaybackProgressResponse {
  items: Record<string, PlaybackProgressItem>;
  recent: PlaybackProgressItem[];
}

export interface ProcessedChapterPreview {
  id: string;
  index: number;
  raw_text: string;
  processed_text: string;
  word_count: number;
  estimated_seconds: number;
}

export interface JobEventDTO {
  seq: number;
  job_id?: string | null;
  type: string;
  timestamp: number;
  data: Record<string, unknown>;
}

export interface ChapterEntry {
  id: string;
  index: number;
  order: number;
  title: string;
  text: string;
  characters: number;
  enabled: boolean;
  voice?: string | null;
  voice_profile?: string | null;
  voice_formula?: string | null;
}

export interface DraftDTO {
  id: string;
  created_at: number;
  updated_at: number;
  expires_at: number | null;
  source_type: string;
  is_subtitle: boolean;
  is_timestamp_text: boolean;
  source_path: string | null;
  direct_text: string | null;
  original_filename: string;
  metadata_tags: Record<string, unknown>;
  chapters: ChapterEntry[];
  subtitle_count: number;
  total_characters: number;
  cover_image_path: string | null;
  cover_image_mime: string | null;
  has_cover?: boolean;
  chunk_level: string;
  chunks: Record<string, unknown>[];
  speaker_mode: string;
  speakers: Record<string, Record<string, unknown>>;
  speaker_analysis: Record<string, unknown>;
  entity_summary: Record<string, unknown>;
  pronunciation_overrides: Record<string, unknown>[];
  manual_overrides: Record<string, unknown>[];
  heteronym_overrides: Record<string, unknown>[];
  normalization_overrides: Record<string, unknown> | null;
  options: Record<string, unknown>;
}

export interface VoiceCatalogItem {
  id: string;
  language: string;
  language_label: string;
  languages?: string[];
  gender: string;
  gender_code?: string;
  display_name: string;
  tags?: string[];
  /** Model IDs that can speak this voice (API providers with several models). */
  models?: string[];
}

export interface ProviderParameterSchema {
  id: string;
  name: string;
  description: string;
  type: "float" | "int" | "string" | "boolean" | "enum" | string;
  default: unknown;
  min?: number | null;
  max?: number | null;
  step?: number | null;
  options?: { value: string; label: string }[];
  unit?: string | null;
  group?: string | null;
}

export interface ProviderModelItem {
  id: string;
  name: string;
  description?: string;
  free?: boolean;
}

export interface ApiProviderPreset {
  id: string;
  name: string;
  description: string;
  base_url: string;
  env_hint: string;
  default_model: string;
  default_voice: string;
  models: ProviderModelItem[];
  voices: string[];
  /** Adapter id the preset uses (openai-compatible, elevenlabs, ...). */
  adapter?: string;
  /** Per-request character (or byte, for Google) chunk limit. */
  max_chars?: number;
  docs_url?: string;
  key_url?: string;
  key_help?: string;
  local_note?: string;
  common_errors?: { status: string; fix: string }[];
}

export interface ProviderDescriptor {
  id: string;
  name: string;
  version: string;
  description: string;
  author: string;
  source: "builtin" | "user" | "api" | string;
  kind?: "local" | "openai-compatible" | string;
  path?: string | null;
  capabilities: string[];
  requires?: {
    gpu?: { required?: boolean; type?: string | null; memory?: number | null } | null;
    memory?: number | null;
    internet?: boolean | null;
  };
  parameters: ProviderParameterSchema[];
  models?: ProviderModelItem[];
  default_model?: string;
  voices: VoiceCatalogItem[];
  default_voice: string;
  supported_languages?: { code: string; label: string }[];
  base_url?: string;
  has_api_key?: boolean;
  api_key_masked?: string;
  headers?: Record<string, string>;
  timeout?: number;
  enabled?: boolean;
  preset?: string;
  adapter?: string;
  max_chars?: number;
}

export interface ProvidersResponse {
  /** The one selected narrator: engine, model and voice (settings keys). */
  tts_provider: string;
  tts_model?: string;
  voice?: string;
  favorite_voices?: string[];
  disabled_voices?: string[];
  plugin_dirs: string[];
  user_plugins_dir: string;
  api_providers_file?: string;
  load_errors: { dir: string; name: string; source: string; error: string }[];
  presets?: ApiProviderPreset[];
  providers: ProviderDescriptor[];
  created_dir?: string;
}

export interface ApiProviderTestResponse {
  ok: boolean;
  message: string;
  models: ProviderModelItem[];
  voices: string[];
}

export interface SettingSchemaItem {
  key: string;
  type: "bool" | "int" | "float" | "str" | "list" | "dict";
  default: unknown;
  min_value: number | null;
  max_value: number | null;
  valid_values: string[] | null;
  scope: string;
  category: string;
  widget:
    | "toggle"
    | "select"
    | "slider"
    | "number"
    | "text"
    | "secret"
    | "textarea"
    | "list"
    | "folder"
    | "voice"
    | "language";
  description: string;
  label?: string;
  help_text?: string;
  option_labels?: Record<string, string> | null;
  keywords?: string[];
  advanced?: boolean;
  /** Slider/stepper increment, display unit and quick presets (registry). */
  step?: number | null;
  unit?: string;
  presets?: number[] | null;
  /** Edited by a dedicated control (voice picker, engine pop-up), not a generic row. */
  hidden_in_settings?: boolean;
  /**
   * Shared parent/child dependency rule from the settings registry:
   * the setting is shown only while the parent satisfies the rule
   * (`equals` or `not_equals`); its saved value is kept while hidden.
   */
  visible_when?: { key: string; equals?: unknown; not_equals?: unknown } | null;
}

/** A Settings tab as defined once by the backend registry. */
export interface SettingsSectionDef {
  id: string;
  label: string;
  description: string;
  categories: string[];
}

export interface ModelItemStatus {
  id: string;
  category: string;
  label: string;
  installed: boolean;
}

export interface ModelsStatusResponse {
  all_installed: boolean;
  downloading: boolean;
  kokoro_model: ModelItemStatus[];
  kokoro_voices: ModelItemStatus[];
  spacy_models: ModelItemStatus[];
}

export interface ReaderWordTiming {
  text: string;
  start: number;
  end: number;
}

export interface ReaderCue {
  id: number;
  chapter_index: number;
  chunk_index?: number;
  start: number;
  end: number;
  chunk_start?: number;
  chunk_end?: number;
  text: string;
  words?: ReaderWordTiming[] | null;
  is_heading?: boolean;
  status?: "pending" | "generating" | "ready" | "error" | string;
}

export interface ReaderLiveChunk {
  index: number;
  chapter_index: number;
  start: number;
  end: number;
  duration: number;
  filename: string;
  url: string;
}

export interface ReaderChapter {
  index: number;
  chapter_index?: number;
  title: string;
  start: number;
  end: number;
  duration?: number;
  ready?: boolean;
  status?: "pending" | "generating" | "ready" | "failed" | string;
  voice?: string;
  characters?: number;
}

export interface ReaderManifest {
  job_id: string;
  book_id?: string;
  title: string;
  author?: string;
  status: string;
  progress: number;
  is_live: boolean;
  audio_url: string | null;
  cover_url?: string | null;
  epub_url: string | null;
  subtitle_urls: string[];
  chapters: ReaderChapter[];
  live_chunks: ReaderLiveChunk[];
  cues: ReaderCue[];
  metadata?: { chapters?: ReaderChapter[] };
}

export interface EphemeralSentenceDTO {
  id: number;
  chapter_index: number;
  text: string;
  status: "pending" | "generating" | "ready" | "error";
  duration?: number | null;
  words?: ReaderWordTiming[] | null;
  error?: string | null;
}

export interface EphemeralSessionManifest {
  session_id: string;
  title: string;
  author?: string;
  tts_provider: string;
  tts_model?: string;
  voice: string;
  language: string;
  speed: number;
  cursor_index: number;
  paused: boolean;
  chapters: ReaderChapter[];
  sentences: EphemeralSentenceDTO[];
}

export interface SpeakerConfigEntry {
  name: string;
  [key: string]: unknown;
}

export interface ModelCatalogEntry {
  id: string;
  engine_id: string;
  name: string;
  repo_id: string;
  size_bytes: number;
  size_label: string;
  languages: string[];
  license_name: string;
  license_url: string;
  requires_license_acceptance: boolean;
  acceptance_key: string;
  quality_notes: string;
  supports_cloning: boolean;
  installed: boolean;
  dependency_installed: boolean;
  install_extra: string;
  pip_packages: string[];
  is_core: boolean;
  is_default?: boolean;
  is_custom?: boolean;
  is_manifest?: boolean;
  source?: "huggingface" | "local" | string;
  local_path?: string;
  files?: string[];
}

export interface SpacyModelCatalogEntry {
  id: string;
  label: string;
  size_bytes: number;
  size_label: string;
  installed: boolean;
  license_name: string;
}

export interface ModelsCatalogResponse {
  models_dir: string;
  disk_free_bytes: number;
  disk_free_label: string;
  downloading: boolean;
  installing?: boolean;
  active_model_id?: string | null;
  installing_engine_id?: string | null;
  active_models?: Record<string, string>;
  models: ModelCatalogEntry[];
  spacy_models?: SpacyModelCatalogEntry[];
}

export interface ClonedVoiceRecord {
  id: string;
  name: string;
  transcript: string;
  duration_seconds: number;
  sample_rate: number;
  consent_confirmed: boolean;
  created_at: string;
  noise_warning: string;
  rms_db: number;
  peak_db: number;
  audio_filename: string;
}

export interface ClonedVoicesResponse {
  storage_dir: string;
  voices: ClonedVoiceRecord[];
}

export interface DesignedVoiceRecord {
  id: string;
  provider_id: string;
  name: string;
  instruct: string;
  language_mode: string;
  attributes: Record<string, string>;
  created_at: string;
}

export interface DesignSchemaResponse {
  omnivoice: {
    en: Record<string, string[]>;
    zh: Record<string, string[]>;
  };
  presets: { id: string; label: string; prompt: string }[];
}
