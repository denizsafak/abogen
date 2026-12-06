import { apiBlob, apiFetch } from "./http";
import type {
  ApiProviderTestResponse,
  BookFolderInfo,
  Capabilities,
  DraftDTO,
  FolderBookItem,
  FsEntry,
  FsListResponse,
  JobChapterDTO,
  JobDTO,
  JobEventDTO,
  ModelsStatusResponse,
  PlaybackProgressItem,
  PlaybackProgressResponse,
  ProcessedChapterPreview,
  ProvidersResponse,
  ReaderManifest,
  SettingSchemaItem,
  VoiceCatalogItem,
} from "./types";

export { ApiError, apiFetch } from "./http";
export * from "./types";

export const api = {
  getCapabilities: () => apiFetch<Capabilities>("/api/capabilities"),
  listFsRoots: () => apiFetch<{ roots: string[] }>("/api/fs/roots"),
  listFs: (path?: string) =>
    apiFetch<FsListResponse>(
      path ? `/api/fs/list?path=${encodeURIComponent(path)}` : "/api/fs/list"
    ),
  mkdirFs: (parent: string, name: string) =>
    apiFetch<FsEntry>("/api/fs/mkdir", {
      method: "POST",
      body: JSON.stringify({ parent, name }),
    }),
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
  getJobChapters: (jobId: string) =>
    apiFetch<{ chapters: JobChapterDTO[] }>(`/api/jobs/${encodeURIComponent(jobId)}/chapters`),
  reorderJob: (jobId: string, direction: "up" | "down") =>
    apiFetch<{ status: string }>(`/api/jobs/${encodeURIComponent(jobId)}/reorder`, {
      method: "POST",
      body: JSON.stringify({ direction }),
    }),
  regenerateJobChapter: (
    jobId: string,
    chapterIndex: number,
    payload: { voice?: string; tts_provider?: string; tts_model?: string; text?: string }
  ) =>
    apiFetch<JobDTO>(
      `/api/jobs/${encodeURIComponent(jobId)}/chapters/${chapterIndex}/regenerate`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  // Library Book Folders
  listBookFolders: () => apiFetch<{ folders: BookFolderInfo[] }>("/api/library/folders"),
  addBookFolder: (path: string) =>
    apiFetch<{ folders: BookFolderInfo[] }>("/api/library/folders", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  removeBookFolder: (path: string) =>
    apiFetch<{ folders: BookFolderInfo[] }>(
      `/api/library/folders?path=${encodeURIComponent(path)}`,
      { method: "DELETE" }
    ),
  listFolderBooks: (params: { folder?: string; kind?: "source" | "audiobook" } = {}) => {
    const qs = new URLSearchParams();
    if (params.folder) qs.set("folder", params.folder);
    if (params.kind) qs.set("kind", params.kind);
    const query = qs.toString();
    return apiFetch<{ books: FolderBookItem[] }>(
      query ? `/api/library/folders/books?${query}` : "/api/library/folders/books"
    );
  },
  listLibraryBooks: (params: { folder?: string; kind?: "source" | "audiobook" } = {}) => {
    const qs = new URLSearchParams();
    if (params.folder) qs.set("folder", params.folder);
    if (params.kind) qs.set("kind", params.kind);
    const query = qs.toString();
    return apiFetch<{ books: FolderBookItem[] }>(
      query ? `/api/library/books?${query}` : "/api/library/books"
    );
  },
  getFolderReaderManifest: (path: string) =>
    apiFetch<ReaderManifest>(
      `/api/library/folders/reader/manifest?path=${encodeURIComponent(path)}`
    ),
  getProgress: () => apiFetch<PlaybackProgressResponse>("/api/progress"),
  saveProgress: (payload: Partial<PlaybackProgressItem> & { book_id: string }) =>
    apiFetch<{ progress: PlaybackProgressItem }>("/api/progress", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteProgress: (bookId: string) =>
    apiFetch<{ deleted: boolean }>(`/api/progress/${encodeURIComponent(bookId)}`, {
      method: "DELETE",
    }),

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
  previewProcessedChapters: (
    draftId: string,
    payload: { chapter_index?: number; text?: string } = {}
  ) =>
    apiFetch<{ chapters: ProcessedChapterPreview[] }>(
      `/api/drafts/${encodeURIComponent(draftId)}/chapters/preview-processed`,
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),

  // AI Models, Local Plugins & API Providers
  getProviders: () => apiFetch<ProvidersResponse>("/api/providers"),
  reloadProviders: () =>
    apiFetch<ProvidersResponse>("/api/providers/reload", { method: "POST" }),
  setDefaultProvider: (providerId: string, defaultVoice?: string, defaultModel?: string) =>
    apiFetch<ProvidersResponse>("/api/providers/default", {
      method: "POST",
      body: JSON.stringify({
        provider_id: providerId,
        default_voice: defaultVoice ?? null,
        default_model: defaultModel ?? null,
      }),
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
  saveApiProvider: (payload: {
    id: string;
    name: string;
    base_url: string;
    api_key?: string;
    description?: string;
    default_model?: string;
    default_voice?: string;
    models?: { id: string; name?: string; description?: string }[];
    voices?: string[];
    headers?: Record<string, string>;
    timeout?: number;
    enabled?: boolean;
    preset?: string;
  }) =>
    apiFetch<ProvidersResponse>("/api/providers/api", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteApiProvider: (providerId: string) =>
    apiFetch<ProvidersResponse>(`/api/providers/api/${encodeURIComponent(providerId)}`, {
      method: "DELETE",
    }),
  testApiProvider: (payload: {
    provider_id?: string;
    base_url: string;
    api_key?: string;
    headers?: Record<string, string>;
    timeout?: number;
    use_saved_key?: boolean;
  }) =>
    apiFetch<ApiProviderTestResponse>("/api/providers/api/test", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  exportApiProvidersConfig: () =>
    apiFetch<{ path: string; config: Record<string, unknown> }>("/api/providers/api/config"),
  importApiProvidersConfig: (config: Record<string, unknown>, replace = false) =>
    apiFetch<ProvidersResponse>("/api/providers/api/config", {
      method: "POST",
      body: JSON.stringify({ config, replace }),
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
    tts_model?: string;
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
    apiFetch<{ models: { id: string; label?: string }[] | string[] }>(
      "/api/integrations/llm/models",
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    ),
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
