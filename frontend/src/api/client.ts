export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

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

export interface JobDTO {
  id: string;
  created_at: number;
  queue_position: number | null;
  original_filename: string;
  request: Record<string, unknown>;
  state: JobStateDTO;
  result: JobResultDTO;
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
  gender: string;
  gender_code?: string;
  display_name: string;
  tags?: string[];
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

export interface ProviderDescriptor {
  id: string;
  name: string;
  version: string;
  description: string;
  author: string;
  source: "builtin" | "user" | string;
  path?: string | null;
  capabilities: string[];
  requires?: {
    gpu?: { required?: boolean; type?: string | null; memory?: number | null } | null;
    memory?: number | null;
    internet?: boolean | null;
  };
  parameters: ProviderParameterSchema[];
  voices: VoiceCatalogItem[];
  default_voice: string;
}

export interface ProvidersResponse {
  default_provider: string;
  plugin_dirs: string[];
  user_plugins_dir: string;
  load_errors: { dir: string; name: string; source: string; error: string }[];
  providers: ProviderDescriptor[];
  created_dir?: string;
}

export interface SettingSchemaItem {
  key: string;
  type: "bool" | "int" | "float" | "str" | "list";
  default: unknown;
  min_value: number | null;
  max_value: number | null;
  valid_values: string[] | null;
  scope: string;
  category: string;
  widget: "toggle" | "select" | "slider" | "number" | "text" | "secret" | "textarea" | "list";
  description: string;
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

export interface ReaderManifest {
  job_id: string;
  title: string;
  audio_url: string | null;
  epub_url: string | null;
  subtitle_urls: string[];
  metadata: {
    chapters?: { index: number; title: string; start: number; end: number }[];
    chunks?: { id: string; chapter_index: number; start: number; end: number }[];
    [key: string]: unknown;
  };
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("X-Abogen-Client", "1");
  if (!(init.body instanceof FormData) && !headers.has("Content-Type") && init.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(path, {
    ...init,
    headers,
    credentials: "same-origin",
  });

  if (!res.ok) {
    let message = `HTTP ${res.status}`;
    let detail: unknown = null;
    try {
      const data = await res.json();
      detail = data?.detail ?? data;
      if (typeof data?.detail === "string") message = data.detail;
      else if (typeof data?.error === "string") message = data.error;
      else if (data?.detail && typeof data.detail === "object") {
        message = Object.entries(data.detail as Record<string, string>)
          .map(([k, v]) => `${k}: ${v}`)
          .join("; ");
      }
    } catch {
      // ignore json parse errors
    }
    throw new ApiError(res.status, message, detail);
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

async function apiBlob(path: string, init: RequestInit = {}): Promise<Blob> {
  const headers = new Headers(init.headers);
  headers.set("X-Abogen-Client", "1");
  if (!(init.body instanceof FormData) && !headers.has("Content-Type") && init.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }
  const res = await fetch(path, { ...init, headers, credentials: "same-origin" });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      if (typeof err?.detail === "string") msg = err.detail;
    } catch {
      // ignore
    }
    throw new ApiError(res.status, msg);
  }
  return await res.blob();
}

export const api = {
  getCapabilities: () => apiFetch<Capabilities>("/api/capabilities"),
  listFsRoots: () => apiFetch<{ roots: string[] }>("/api/fs/roots"),
  listFs: (path?: string) =>
    apiFetch<FsListResponse>(
      path ? `/api/fs/list?path=${encodeURIComponent(path)}` : "/api/fs/list"
    ),
  openPath: (path: string) =>
    apiFetch<{ opened: string }>("/api/system/open-path", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  clearCache: () =>
    apiFetch<{ cleared_entries: number }>("/api/system/clear-cache", { method: "POST" }),
  createShortcut: () =>
    apiFetch<{ path: string }>("/api/system/shortcut", { method: "POST" }),
  requestShutdown: () =>
    apiFetch<{ status: string }>("/api/system/shutdown", { method: "POST" }),

  // Jobs
  listJobs: (status?: string) =>
    apiFetch<{ jobs: JobDTO[] }>(
      status ? `/api/jobs?status=${encodeURIComponent(status)}` : "/api/jobs"
    ),
  getJob: (jobId: string) => apiFetch<JobDTO>(`/api/jobs/${encodeURIComponent(jobId)}`),
  getJobEvents: (jobId: string, sinceSeq = 0) =>
    apiFetch<{ events: JobEventDTO[] }>(
      `/api/jobs/${encodeURIComponent(jobId)}/events?since_seq=${sinceSeq}`
    ),
  createJob: (payload: Record<string, unknown>) =>
    apiFetch<JobDTO>("/api/jobs", { method: "POST", body: JSON.stringify(payload) }),
  createBatchJobs: (jobs: Record<string, unknown>[]) =>
    apiFetch<{ jobs: JobDTO[] }>("/api/jobs/batch", {
      method: "POST",
      body: JSON.stringify({ jobs }),
    }),
  pauseJob: (jobId: string) =>
    apiFetch<{ status: string }>(`/api/jobs/${encodeURIComponent(jobId)}/pause`, {
      method: "POST",
    }),
  resumeJob: (jobId: string) =>
    apiFetch<{ status: string }>(`/api/jobs/${encodeURIComponent(jobId)}/resume`, {
      method: "POST",
    }),
  cancelJob: (jobId: string) =>
    apiFetch<{ status: string }>(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: "POST",
    }),
  retryJob: (jobId: string) =>
    apiFetch<JobDTO>(`/api/jobs/${encodeURIComponent(jobId)}/retry`, { method: "POST" }),
  deleteJob: (jobId: string) =>
    apiFetch<{ deleted: boolean }>(`/api/jobs/${encodeURIComponent(jobId)}`, {
      method: "DELETE",
    }),
  clearFinishedJobs: () =>
    apiFetch<{ removed: number }>("/api/jobs/clear-finished", { method: "POST" }),
  sendToAudiobookshelf: (jobId: string) =>
    apiFetch<{ status: string }>(`/api/jobs/${encodeURIComponent(jobId)}/audiobookshelf`, {
      method: "POST",
    }),
  getReaderManifest: (jobId: string) =>
    apiFetch<ReaderManifest>(`/api/jobs/${encodeURIComponent(jobId)}/reader/manifest`),

  // Drafts
  listDrafts: () => apiFetch<{ drafts: DraftDTO[] }>("/api/drafts"),
  getDraft: (draftId: string) => apiFetch<DraftDTO>(`/api/drafts/${encodeURIComponent(draftId)}`),
  uploadDraft: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiFetch<DraftDTO>("/api/drafts/upload", { method: "POST", body: form });
  },
  createPathDraft: (path: string, options: Record<string, unknown> = {}) =>
    apiFetch<DraftDTO>("/api/drafts/path", {
      method: "POST",
      body: JSON.stringify({ path, options }),
    }),
  createTextDraft: (text: string, title = "Direct Text", options: Record<string, unknown> = {}) =>
    apiFetch<DraftDTO>("/api/drafts/text", {
      method: "POST",
      body: JSON.stringify({ text, title, options }),
    }),
  updateDraft: (draftId: string, patch: Record<string, unknown>) =>
    apiFetch<DraftDTO>(`/api/drafts/${encodeURIComponent(draftId)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  deleteDraft: (draftId: string) =>
    apiFetch<{ deleted: boolean }>(`/api/drafts/${encodeURIComponent(draftId)}`, {
      method: "DELETE",
    }),
  analyzeDraftSpeakers: (draftId: string) =>
    apiFetch<DraftDTO>(`/api/drafts/${encodeURIComponent(draftId)}/analyze-speakers`, {
      method: "POST",
    }),
  analyzeDraftEntities: (draftId: string) =>
    apiFetch<DraftDTO>(`/api/drafts/${encodeURIComponent(draftId)}/analyze-entities`, {
      method: "POST",
    }),
  commitDraft: (draftId: string, overrides: Record<string, unknown> = {}) =>
    apiFetch<JobDTO>(`/api/drafts/${encodeURIComponent(draftId)}/commit`, {
      method: "POST",
      body: JSON.stringify({ overrides }),
    }),
  uploadDraftCover: (draftId: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiFetch<DraftDTO>(`/api/drafts/${encodeURIComponent(draftId)}/cover`, {
      method: "POST",
      body: form,
    });
  },

  // AI Models / TTS Providers
  getProviders: () => apiFetch<ProvidersResponse>("/api/providers"),
  reloadProviders: () =>
    apiFetch<ProvidersResponse>("/api/providers/reload", { method: "POST" }),
  setDefaultProvider: (providerId: string, defaultVoice?: string) =>
    apiFetch<ProvidersResponse>("/api/providers/default", {
      method: "POST",
      body: JSON.stringify({ provider_id: providerId, default_voice: defaultVoice ?? null }),
    }),
  scaffoldProvider: (payload: {
    id: string;
    name: string;
    description?: string;
    author?: string;
  }) =>
    apiFetch<ProvidersResponse>("/api/providers/scaffold", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Voices & Speakers
  getVoiceCatalog: () =>
    apiFetch<{ kokoro: VoiceCatalogItem[]; supertonic: { id: string; provider: string }[] }>(
      "/api/voices/catalog"
    ),
  getVoiceProfiles: () =>
    apiFetch<{ profiles: Record<string, Record<string, unknown>> }>("/api/voices/profiles"),
  saveVoiceProfile: (payload: Record<string, unknown>) =>
    apiFetch<{ profile: string; profiles: Record<string, Record<string, unknown>> }>(
      "/api/voices/profiles",
      { method: "POST", body: JSON.stringify(payload) }
    ),
  deleteVoiceProfile: (name: string) =>
    apiFetch<{ deleted: boolean; profiles: Record<string, Record<string, unknown>> }>(
      `/api/voices/profiles/${encodeURIComponent(name)}`,
      { method: "DELETE" }
    ),
  duplicateVoiceProfile: (name: string, newName: string) =>
    apiFetch<{ profile: string; profiles: Record<string, Record<string, unknown>> }>(
      `/api/voices/profiles/${encodeURIComponent(name)}/duplicate`,
      { method: "POST", body: JSON.stringify({ name: newName }) }
    ),
  importVoiceProfiles: (data: Record<string, unknown>, replaceExisting = false) =>
    apiFetch<{ imported: number; profiles: Record<string, Record<string, unknown>> }>(
      "/api/voices/profiles/import",
      { method: "POST", body: JSON.stringify({ data, replace_existing: replaceExisting }) }
    ),
  previewVoice: (payload: {
    text: string;
    voice: string;
    language?: string;
    speed?: number;
    tts_provider?: string;
    supertonic_total_steps?: number;
    max_seconds?: number;
  }) =>
    apiBlob("/api/voices/preview", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getSpeakerConfigs: () =>
    apiFetch<{ configs: Record<string, Record<string, unknown>> }>("/api/speakers/configs"),
  saveSpeakerConfig: (name: string, config: Record<string, unknown>) =>
    apiFetch<{ status: string; configs: Record<string, Record<string, unknown>> }>(
      "/api/speakers/configs",
      { method: "POST", body: JSON.stringify({ name, config }) }
    ),
  deleteSpeakerConfig: (name: string) =>
    apiFetch<{ status: string; configs: Record<string, Record<string, unknown>> }>(
      `/api/speakers/configs/${encodeURIComponent(name)}`,
      { method: "DELETE" }
    ),

  // Overrides & Normalization
  listPronunciations: (language: string) =>
    apiFetch<{
      language: string;
      overrides: Record<string, unknown>[];
      stats: Record<string, number>;
    }>(`/api/overrides/pronunciations?language=${encodeURIComponent(language)}`),
  savePronunciation: (payload: {
    language: string;
    token: string;
    pronunciation: string;
    voice?: string | null;
    notes?: string | null;
    context?: string | null;
  }) =>
    apiFetch<{ override: Record<string, unknown> }>("/api/overrides/pronunciations", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deletePronunciation: (token: string, language: string) =>
    apiFetch<{ deleted: boolean }>(
      `/api/overrides/pronunciations?token=${encodeURIComponent(token)}&language=${encodeURIComponent(language)}`,
      { method: "DELETE" }
    ),
  previewNormalization: (text: string) =>
    apiFetch<{ text: string; normalized_text: string }>("/api/normalization/preview", {
      method: "POST",
      body: JSON.stringify({ text }),
    }),

  // Integrations
  getCalibreFeed: (params: { href?: string; q?: string; letter?: string } = {}) => {
    const qs = new URLSearchParams();
    if (params.href) qs.set("href", params.href);
    if (params.q) qs.set("q", params.q);
    if (params.letter) qs.set("letter", params.letter);
    const query = qs.toString();
    return apiFetch<{ feed: Record<string, unknown>; href: string; query: string }>(
      query ? `/api/integrations/calibre/feed?${query}` : "/api/integrations/calibre/feed"
    );
  },
  testCalibre: (payload: Record<string, unknown>) =>
    apiFetch<{ success: boolean; message: string }>("/api/integrations/calibre/test", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  importCalibreBook: (href: string, metadata?: Record<string, unknown>) =>
    apiFetch<DraftDTO>("/api/integrations/calibre/import", {
      method: "POST",
      body: JSON.stringify({ href, metadata }),
    }),
  testAudiobookshelf: (payload: Record<string, unknown>) =>
    apiFetch<{ success: boolean; message: string }>("/api/integrations/audiobookshelf/test", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getAudiobookshelfFolders: (payload: Record<string, unknown>) =>
    apiFetch<{ folders: { id: string; name?: string; fullPath?: string }[] }>(
      "/api/integrations/audiobookshelf/folders",
      { method: "POST", body: JSON.stringify(payload) }
    ),
  listLLMModels: (payload: Record<string, unknown>) =>
    apiFetch<{ models: string[] }>("/api/integrations/llm/models", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  previewLLM: (payload: Record<string, unknown>) =>
    apiFetch<{ text: string; normalized_text: string }>("/api/integrations/llm/preview", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Models
  getModelsStatus: () => apiFetch<ModelsStatusResponse>("/api/models/status"),
  startModelDownload: (categories?: string[]) =>
    apiFetch<{ started: boolean; downloading: boolean }>("/api/models/download", {
      method: "POST",
      body: JSON.stringify({ categories: categories ?? null }),
    }),
  cancelModelDownload: () =>
    apiFetch<{ cancelled: boolean }>("/api/models/download/cancel", { method: "POST" }),

  // Settings
  getSettings: () => apiFetch<{ settings: Record<string, unknown> }>("/api/settings"),
  patchSettings: (values: Record<string, unknown>) =>
    apiFetch<{ settings: Record<string, unknown> }>("/api/settings", {
      method: "PATCH",
      body: JSON.stringify({ values }),
    }),
  resetSettings: () =>
    apiFetch<{ settings: Record<string, unknown> }>("/api/settings/reset", { method: "POST" }),
  getSettingsSchema: () => apiFetch<{ schema: SettingSchemaItem[] }>("/api/settings/schema"),
};
