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
  /** Optional saved delivery direction (cloned voices on engines that support it). */
  instruct?: string;
  /** Owning variant/model id for capability-safe loading. */
  variant_id?: string;
  model_id?: string;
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

export type ModelOptionScope = "request" | "session" | "load" | string;
export type ModelOptionType =
  | "bool"
  | "int"
  | "float"
  | "string"
  | "enum"
  | "json"
  | "path"
  | "audio_path"
  | string;

export interface ModelOptionDescriptor {
  key: string;
  name: string;
  scope: ModelOptionScope;
  label: string;
  type: ModelOptionType;
  raw_type?: string;
  is_list?: boolean;
  default: unknown;
  has_default?: boolean;
  nullable?: boolean;
  allow_model_default?: boolean;
  min?: number | null;
  max?: number | null;
  step?: number | null;
  choices?: string[];
  enum_values?: string[];
  preset?: string;
  description: string;
  required?: boolean;
  category?: "generation" | "session_advanced" | string;
  wire_scope?: string;
  wire_key?: string;
  aliases?: string[];
  family?: string;
  multiline?: boolean;
  json?: boolean;
}

export interface ModelPackageDescriptor {
  id: string;
  display_name: string;
  raw_display_name?: string;
  description?: string;
  is_recommended?: boolean;
  is_default?: boolean;
  format?: string;
  precision?: string;
  quantization?: string;
  files?: string[];
  size_bytes?: number;
  estimated_vram_bytes?: number;
  license?: Record<string, unknown>;
}

export interface ModelConfigSchema {
  schema_version?: number;
  family: string;
  model_id: string;
  variant_id?: string;
  engine_id?: string;
  display_name: string;
  description?: string;
  category?: string;
  status?: string;
  tasks: string[];
  modes: string[];
  languages: string[];
  default_language?: string;
  capabilities: Record<string, unknown>;
  capabilities_summary?: Record<string, unknown>;
  builtin_voices: string[];
  default_voice?: string;
  direction_key?: string;
  reference_text_key?: string;
  request_options: ModelOptionDescriptor[];
  session_options: ModelOptionDescriptor[];
  load_options: ModelOptionDescriptor[];
  packages: ModelPackageDescriptor[];
  recommended_package?: string;
  license?: Record<string, unknown>;
  sample_rate?: number;
  repo_id?: string;
  filename?: string;
  size_bytes?: number;
  vram_gb_estimate?: number;
  is_recommended?: boolean;
  is_default?: boolean;
  voices?: string[];
}

export interface ModelConfigSchemaResponse {
  model_id: string;
  schema: ModelConfigSchema;
  schema_model_id: string;
  config: {
    request_options: Record<string, unknown>;
    session_options: Record<string, unknown>;
    load_options?: Record<string, unknown>;
  };
  saved: boolean;
}

export interface SaveModelConfigRequest {
  variant_id?: string;
  request_options: Record<string, unknown>;
  session_options: Record<string, unknown>;
  load_options?: Record<string, unknown>;
}

export interface SaveModelConfigResponse {
  saved: boolean;
  model_id: string;
  variant_id: string;
  config: {
    request_options: Record<string, unknown>;
    session_options: Record<string, unknown>;
    load_options?: Record<string, unknown>;
  };
  request_options: Record<string, unknown>;
  session_options: Record<string, unknown>;
  load_options?: Record<string, unknown>;
  session_reload_required: boolean;
  reloaded: boolean;
  reload?: Record<string, unknown>;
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

export interface ProviderVariantItem {
  id: string;
  name: string;
  capabilities: string[];
  installed: boolean;
  ready: boolean;
  state: InstallState;
  size_label: string;
  is_default: boolean;
  is_recommended?: boolean;
  description?: string;
  repo_id?: string;
  filename?: string;
  quant?: string;
  quant_label?: string;
  size_bytes?: number;
  license_name?: string;
  license_url?: string;
  license_commercial?: boolean;
  vram_gb_estimate?: number;
  supports_voice_mixer?: boolean;
  supports_streaming?: boolean;
  /** True when this variant accepts a per-voice direction prompt. */
  supports_clone_direction?: boolean;
  /** False when this computer or installed runtime cannot run the variant. */
  compatible?: boolean;
  incompatible_reason?: string;
  /** True when the installed audio.cpp runtime lacks this model family. */
  runtime_family_blocked?: boolean;
}

export interface EngineCatalogLicenseInfo {
  engine_id: string;
  engine_name: string;
  license_name: string;
  license_url: string;
  acceptance_key: string;
  requires_acceptance: boolean;
  summary: string;
  restrictions: string[];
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
  all_capabilities?: string[];
  active_capabilities?: string[];
  active_variant?: string;
  variants?: ProviderVariantItem[];
  runtime?: EngineRuntimeStatus | null;
  runtime_required?: boolean;
  compatibility?: EngineCompatibility | null;
  unavailable_reason?: string;
  requires?: {
    gpu?: { required?: boolean; type?: string | null; memory?: number | null } | null;
    memory?: number | null;
    internet?: boolean | null;
  };
  parameters: ProviderParameterSchema[];
  /** True when the local engine takes a per-voice direction prompt. */
  supports_voice_direction?: boolean;
  supports_cloning?: boolean;
  supports_voice_design?: boolean;
  supports_voice_mixer?: boolean;
  supports_streaming?: boolean;
  supports_builtin_voices?: boolean;
  requires_ref_transcript?: boolean;
  default_language?: string;
  direction_key?: string;
  reference_text_key?: string;
  model_schema_summary?: {
    model_id: string;
    family: string;
    tasks: string[];
    modes: string[];
    languages: string[];
    default_language: string;
    default_voice: string;
    direction_key: string;
    reference_text_key: string;
    capabilities: Record<string, unknown>;
    request_option_keys: string[];
    session_option_keys: string[];
    recommended_package: string;
  };
  models?: ProviderModelItem[];
  default_model?: string;
  voices: VoiceCatalogItem[];
  default_voice: string;
  supported_languages?: { code: string; label: string; native_name?: string }[];
  base_url?: string;
  has_api_key?: boolean;
  api_key_masked?: string;
  headers?: Record<string, string>;
  timeout?: number;
  enabled?: boolean;
  preset?: string;
  adapter?: string;
  max_chars?: number;
  /** License/acceptance metadata from the local engine catalog. */
  license_info?: EngineCatalogLicenseInfo;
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
  spacy_models: ModelItemStatus[];
  active_models?: Record<string, string>;
  busy_engines?: string[];
}

export interface ReaderWordTiming {
  text: string;
  start: number;
  end: number;
}

export interface ReaderCue {
  id: number;
  chapter_index: number;
  paragraph_index?: number;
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
  error?: string | null;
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
  paragraph_index?: number;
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
  source_path?: string | null;
  book_id?: string | null;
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

export type InstallState =
  | "not_installed"
  | "downloading"
  | "installed"
  | "update_available"
  | "broken"
  | "unavailable";

export interface LanguageItem {
  code: string;
  label: string;
  country?: string;
  multilingual?: boolean;
  dialects_count?: number;
  native_name?: string;
}

export interface EngineVariantEntry extends ModelCatalogEntry {
  description?: string;
  language_items?: LanguageItem[];
  capabilities: string[];
  capability_labels?: string[];
  state: InstallState;
  ready: boolean;
  broken_reason?: string;
  /** Folder that holds this install (empty for new or local variants). */
  storage_folder?: string;
  size_on_disk: number;
  size_on_disk_label?: string;
  runtime_required: boolean;
  runtime_installed: boolean;
  runtime_state: string;
  compatible?: boolean;
  compatibility_reasons?: string[];
  compatibility_warnings?: string[];
  /** Operating systems this variant runs on, e.g. ["darwin"] or ["win32", "linux"]. */
  platforms?: string[];
  /** CPU architectures this variant supports, e.g. ["arm64"] or ["x86_64"]. */
  architectures?: string[];
  /** Plain reason this platform-specific variant cannot run here. */
  incompatible_reason?: string;
  active?: boolean;
  voice_ids?: string[];
  voice_count?: number;
  // repo_id, quality_notes, license_name and license_url are inherited from
  // ModelCatalogEntry; the fields below are variant-specific.
  license_commercial?: boolean;
  min_vram_gb?: number;
  min_ram_gb?: number;
  requires_gpu?: boolean;
  /** Plain note when generated audio carries a neural watermark. */
  watermark_note?: string;
  /** True when this variant accepts a per-voice direction prompt. */
  supports_clone_direction?: boolean;
  is_recommended?: boolean;
  /** Capability-driven audio.cpp controls from the GGUF registry. */
  family?: string;
  gguf?: string;
  quant?: string;
  quant_label?: string;
  requires_ref_transcript?: boolean;
  supports_voice_design?: boolean;
  supports_voice_mixer?: boolean;
  supports_emotion_tags?: boolean;
  supports_streaming?: boolean;
  requires_espeak?: boolean;
  license_type?: string;
  vram_gb_estimate?: number;
  espeak_blocked?: boolean;
  runtime_family_blocked?: boolean;
  extra_quants?: { id: string; label: string; filename: string; size_bytes: number; notes?: string }[];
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
  ready?: boolean;
  is_default?: boolean;
  is_recommended?: boolean;
  is_manifest?: boolean;
  source?: string;
  local_path?: string;
  files?: string[];
  capabilities?: string[];
  capability_labels?: string[];
  state?: InstallState;
  broken_reason?: string;
  size_on_disk?: number;
  size_on_disk_label?: string;
  runtime_required?: boolean;
  runtime_installed?: boolean;
  runtime_state?: string;
  compatible?: boolean;
  compatibility_reasons?: string[];
  compatibility_warnings?: string[];
  active?: boolean;
  voice_count?: number;
  active_models?: Record<string, string>;
}

export interface EngineRuntimeStatus {
  engine_id: string;
  state: "not_installed" | "installing" | "installed" | "update_required" | "broken";
  installed: boolean;
  binary_path?: string;
  source_dir: string;
  version: string;
  pinned_version?: string;
  release_tag?: string;
  managed?: boolean;
  update_required?: boolean;
  log_path: string;
  self_test: Record<string, unknown>;
  reason: string;
  backend?: string;
  espeak_required?: boolean;
  espeak_available?: boolean;
  espeak_reason?: string;
}

export interface EspeakStatus {
  available: boolean;
  source?: string;
  library_path: string;
  data_path: string;
  mode: string;
  reason: string;
  setup_instructions: string;
  required_engines: string[];
}

export interface JapaneseBackendStatus {
  backend:
    | "native-libmecab+embedded-unidic"
    | "native-libmecab+unidic-lite"
    | "client-phonemes-fallback"
    | "unavailable"
    | string;
  available: boolean;
  mecab_available?: boolean;
  mecab_library_path?: string;
  mecab_source?: string;
  unidic_available?: boolean;
  unidic_data_path?: string;
  unidic_source?: string;
  model_embedded_unidic?: boolean;
  client_g2p_available?: boolean;
  external_unidic_supported?: boolean;
  reason?: string;
}

export interface AudioCppBackendSelection {
  requested: string;
  backend: string;
  device: number;
  device_name: string;
  reason: string;
  fallback: boolean;
  asset_filename: string;
}

export interface AudioCppStatus {
  hardware?: HardwareReport;
  requested?: string;
  selection?: AudioCppBackendSelection;
  available_backends?: string[];
  binary_path: string;
  custom_binary_path: string;
  version: string;
  pinned_version: string;
  release_tag: string;
  runtime?: EngineRuntimeStatus;
  updating?: boolean;
  offline_mode?: boolean;
  models_dir: string;
  espeak: EspeakStatus;
  japanese?: JapaneseBackendStatus;
  phonemizers?: {
    espeak?: EspeakStatus;
    japanese?: JapaneseBackendStatus;
  };
  supported_families: string[];
  aligner?: {
    variant_id: string;
    engine_id: string;
    name: string;
    family: string;
    repo_id: string;
    filename: string;
    size_bytes: number;
    size_label: string;
    license_name: string;
    installed: boolean;
    installed_path: string;
    action?: { type: string; variant_id: string; label: string };
  };
}

export interface EngineCompatibility {
  engine_id: string;
  compatible: boolean;
  reasons: string[];
  warnings: string[];
  hardware: Record<string, unknown>;
}

/** Hardware route the backend picked for an engine (GPU, Apple Silicon, CPU). */
export interface EngineRoutingInfo {
  effective_device: "cuda" | "mps" | "cpu" | "unavailable" | string;
  status: "accelerated" | "cpu_fallback" | "cpu_only" | "unavailable" | string;
  label: string;
  reason: string;
}

/** One structured setup step reported by the backend install pipeline. */
export interface SetupStepRecord {
  id: string;
  label: string;
  state: "pending" | "running" | "done" | "failed" | "skipped" | string;
  detail?: string;
}

/** Result of POST /api/models/variants/{variant_id}/verify. */
export interface VerifyVariantResult {
  ok: boolean;
  variant_id: string;
  engine_id: string;
  state: string;
  broken_reason?: string;
  verified_at?: string;
  message: string;
}

export interface EngineCatalogEntry {
  id: string;
  name: string;
  version: string;
  description: string;
  help_text: string;
  author: string;
  license_name: string;
  license_url: string;
  /** Structured license metadata for the first-use acceptance dialog. */
  license_info?: EngineCatalogLicenseInfo;
  /** Official model card, source repository and documentation links. */
  model_card_url?: string;
  source_url?: string;
  docs_url?: string;
  languages: string[];
  language_items?: LanguageItem[];
  language_count?: number;
  capabilities: string[];
  capability_labels: string[];
  variants: EngineVariantEntry[];
  active_variant: string;
  installed_count: number;
  ready_count: number;
  runtime: EngineRuntimeStatus;
  runtime_required: boolean;
  compatibility: EngineCompatibility;
  family?: string;
  espeak_required?: boolean;
  espeak?: EspeakStatus | null;
  installed_size_bytes: number;
  installed_size_label: string;
  total_size_bytes: number;
  total_size_label: string;
  enabled: boolean;
  unavailable_reason: string;
  busy?: boolean;
  busy_variant?: string;
  /** Hardware route chosen for this engine. */
  routing?: EngineRoutingInfo;
  /** Capability key -> variant id the user assigned to that role. */
  capability_preferences?: Record<string, string>;
}

export interface HfTokenStatus {
  configured: boolean;
  source: string;
  masked: string;
  path: string;
  username?: string;
}

export interface LoadedModelStatus {
  engine_id: string;
  variant_id: string;
  variant_name: string;
  device: string;
  estimated_bytes: number;
  measured_bytes: number;
  memory_bytes: number;
  loaded_at: number;
  last_used_at: number;
  active_leases: number;
  priority: string;
  state: string;
}

export interface MemoryStatusResponse {
  gpu_available: boolean;
  gpu_name: string;
  gpu_total_bytes: number;
  gpu_used_bytes: number;
  gpu_used_by_abogen_bytes: number;
  gpu_free_bytes: number;
  ram_total_bytes: number;
  ram_used_bytes: number;
  ram_free_bytes: number;
  loaded_models: LoadedModelStatus[];
  /** Loaded models that currently hold GPU memory (leases or loading). */
  gpu_holders?: GpuHolderInfo[];
  unloaded?: number;
}

/** One loaded model occupying GPU memory right now. */
export type GpuHolderInfo = LoadedModelStatus;

export interface ActivityItem {
  id: string;
  kind: string;
  title: string;
  state:
    | "queued"
    | "running"
    | "paused"
    | "completed"
    | "failed"
    | "cancelled"
    | "needs_attention";
  subtitle: string;
  progress: number | null;
  speed_bps: number | null;
  eta_seconds: number | null;
  started_at: number;
  finished_at: number | null;
  updated_at: number;
  result_summary: string;
  error: string;
  log_path: string;
  route: string;
  actions: string[];
  metadata: Record<string, string | number | boolean | null>;
  active: boolean;
  needs_attention: boolean;
  finished: boolean;
}

export interface ActivityResponse {
  items: ActivityItem[];
  summary: {
    running: number;
    needs_attention: number;
    total: number;
    badge: number;
  };
}

export interface SpacyModelCatalogEntry {
  id: string;
  label: string;
  size_bytes: number;
  size_label: string;
  installed: boolean;
  license_name: string;
}

/** One row in the storage popover breakdown. */
export interface ModelStorageBreakdownItem {
  key: "models" | "runtimes" | "related" | string;
  label: string;
  bytes: number;
  size_label: string;
}

/**
 * The single folder that holds model weights and engine runtimes.
 */
export interface ModelStorageFolder {
  path: string;
  /** False when the drive or folder is not reachable right now. */
  available: boolean;
  writable: boolean;
  free_bytes: number;
  free_label: string;
  /** Total disk used by models, runtimes and related caches in this folder. */
  used_bytes: number;
  used_label: string;
  models_bytes?: number;
  models_label?: string;
  runtimes_bytes?: number;
  runtimes_label?: string;
  related_bytes?: number;
  related_label?: string;
  total_used_bytes?: number;
  total_used_label?: string;
  breakdown?: ModelStorageBreakdownItem[];
  /** Installed models stored in this folder. */
  model_count: number;
  warning?: string;
  error?: string;
}

/** Response of GET /api/models/storage. */
export interface ModelStorageResponse {
  folder?: ModelStorageFolder | null;
  folders: ModelStorageFolder[];
  active_model_folder: string;
  model_storage_configured: boolean;
  locked: boolean;
  installed_model_count: number;
  lock_reason?: string;
  models_dir: string;
  runtimes_dir: string;
  disk_free_bytes?: number;
  disk_free_label?: string;
  /** Total disk used by models, runtimes and related storage everywhere. */
  used_bytes?: number;
  used_label?: string;
  models_bytes?: number;
  models_label?: string;
  runtimes_bytes?: number;
  runtimes_label?: string;
  related_bytes?: number;
  related_label?: string;
  total_used_bytes?: number;
  total_used_label?: string;
  breakdown?: ModelStorageBreakdownItem[];
}

/** Response of PUT /api/models/storage/active. */
export interface ModelStorageChangeResponse {
  ok: boolean;
  active_model_folder: string;
  model_storage_configured: boolean;
  locked: boolean;
}

/** Hardware summary reported with the model catalog. */
export interface HardwareReport {
  system: string;
  machine: string;
  cuda_available: boolean;
  cuda_device_name: string;
  cuda_vram_gb: number;
  /** CUDA compute capability, e.g. "8.6". */
  cuda_compute_capability?: string;
  rocm_available?: boolean;
  rocm_device_name?: string;
  xpu_available?: boolean;
  xpu_device_name?: string;
  vulkan_available?: boolean;
  apple_silicon?: boolean;
  ram_gb: number;
  disk_free_bytes: number;
}

export interface ModelsCatalogResponse {
  models_dir: string;
  disk_free_bytes: number;
  disk_free_label: string;
  active_models?: Record<string, string>;
  models: ModelCatalogEntry[];
  engines?: EngineCatalogEntry[];
  runtimes_dir?: string;
  /** Every folder model weights and runtimes may use (settings value). */
  storage_folders?: string[];
  /** Folder new installs are written to by default. */
  active_model_folder?: string;
  /** False until the user chose a model storage folder for the first time. */
  model_storage_configured?: boolean;
  hardware?: HardwareReport;
  hf_token?: HfTokenStatus;
  memory?: MemoryStatusResponse;
  preferences?: Record<string, Record<string, string>>;
  spacy_models?: SpacyModelCatalogEntry[];
  audiocpp?: {
    pinned_version?: string;
    release_tag?: string;
    version?: string;
    state?: EngineRuntimeStatus["state"];
    installed?: boolean;
    managed?: boolean;
    update_required?: boolean;
    updating?: boolean;
    reason?: string;
    custom_binary_path?: string;
    custom_binary_from_env?: boolean;
    offline_mode?: boolean;
    backend?: AudioCppBackendSelection;
    espeak?: EspeakStatus;
    japanese?: JapaneseBackendStatus;
    phonemizers?: {
      espeak?: EspeakStatus;
      japanese?: JapaneseBackendStatus;
    };
    binary_path?: string;
  };
  aligner?: AudioCppStatus["aligner"];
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
  engine_id?: string;
  variant_id?: string;
  /** Optional saved delivery direction for the cloned voice. */
  instruct?: string;
}

export interface ClonedVoiceAnalysis {
  duration_seconds: number;
  sample_rate: number;
  rms_db: number;
  peak_db: number;
  noise_warning: string;
  silence_leading_sec: number;
  silence_trailing_sec: number;
  issues: string[];
}

export interface ClonedVoiceProcessResponse {
  media_type: string;
  audio_base64: string;
  analysis: ClonedVoiceAnalysis;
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
  variant_id?: string;
  seed?: number | null;
  locked?: boolean;
  consistency_method?: "anchor" | "seed" | string;
  anchor_audio_filename?: string;
  anchor_transcript?: string;
  anchor_variant_id?: string;
  anchor_duration_seconds?: number;
  anchor_quality_warning?: string;
  takes_history?: Record<string, unknown>[];
  validation_status?: "valid" | "needs_repair" | string;
  validation_issues?: string[];
  suggested_repair_instruct?: string;
  has_anchor?: boolean;
}

export interface DesignedTakeItem {
  take_id: string;
  seed: number;
  duration_seconds: number;
  variant_id: string;
  audio_url?: string;
}

export interface EngineDesignVariantSpec {
  id: string;
  name: string;
  installed: boolean;
  ready: boolean;
  supports_seed: boolean;
  supports_reference_anchor: boolean;
  anchor_variant_id: string;
  anchor_variant_installed?: boolean;
  recommended_anchor_seconds: number;
}

export interface EngineDesignSpec {
  engine_id: string;
  engine_name: string;
  mode: "attributes_only" | "free_text" | string;
  attribute_groups: Record<string, Record<string, string[]>>;
  group_labels: Record<string, string>;
  separators: Record<string, string>;
  mutually_exclusive_groups: boolean;
  presets: { id: string; label: string; prompt: string }[];
  sample_presets?: { id: string; label: string; text: string }[];
  tag_hint?: string;
  supports_seed: boolean;
  supports_reference_anchor: boolean;
  anchor_variant_id: string;
  anchor_variant_installed: boolean;
  variants: EngineDesignVariantSpec[];
}

export interface DesignSchemaResponse {
  omnivoice: {
    en: Record<string, string[]>;
    zh: Record<string, string[]>;
  };
  presets: { id: string; label: string; prompt: string }[];
  engines?: Record<string, EngineDesignSpec>;
}
