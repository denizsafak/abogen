import { apiBlob, apiFetch } from "./http";
import type {
  ActivityResponse,
  ApiProviderTestResponse,
  BookFolderInfo,
  Capabilities,
  ClonedVoiceAnalysis,
  ClonedVoiceProcessResponse,
  ClonedVoiceRecord,
  ClonedVoicesResponse,
  DesignedTakeItem,
  DesignedVoiceRecord,
  DesignSchemaResponse,
  DraftDTO,
  EphemeralSessionManifest,
  FolderBookItem,
  FsEntry,
  FsListResponse,
  HfTokenStatus,
  JobChapterDTO,
  JobDTO,
  JobEventDTO,
  LibraryBooksResponse,
  MemoryStatusResponse,
  ModelStorageChangeResponse,
  ModelStorageFolder,
  ModelStorageResponse,
  ModelsCatalogResponse,
  ModelsStatusResponse,
  PlaybackProgressItem,
  PlaybackProgressResponse,
  ProcessedChapterPreview,
  ProvidersResponse,
  ReaderManifest,
  SettingSchemaItem,
  SettingsSectionDef,
  SpeakerConfigEntry,
  VoiceCatalogItem,
} from "./types";

export { ApiError, apiFetch } from "./http";
export * from "./types";

/** Storage listing exactly as the server serialises it today. */
interface RawStorageFolder {
  path?: string;
  configured_path?: string;
  is_active?: boolean;
  active?: boolean;
  available?: boolean;
  exists?: boolean;
  writable?: boolean;
  free_bytes?: number;
  free_label?: string;
  used_bytes?: number;
  used_label?: string;
  model_count?: number;
  warning?: string;
  error?: string;
}

interface RawStorageResponse {
  folders?: RawStorageFolder[];
  active_folder?: string;
  active_model_folder?: string;
  configured?: boolean;
  model_storage_configured?: boolean;
}

function storageFolderFromRaw(
  raw: RawStorageFolder,
  activeFolder: string,
): ModelStorageFolder {
  const path = raw.path || raw.configured_path || "";
  return {
    path,
    is_active: raw.is_active ?? raw.active ?? (Boolean(path) && path === activeFolder),
    available: raw.available ?? Boolean(raw.writable || raw.exists),
    writable: Boolean(raw.writable),
    free_bytes: Number(raw.free_bytes ?? 0),
    free_label: raw.free_label ?? "",
    used_bytes: Number(raw.used_bytes ?? 0),
    used_label: raw.used_label ?? "",
    model_count: Number(raw.model_count ?? 0),
    warning: raw.warning ?? "",
    error: raw.error ?? "",
  };
}

/** Read the model storage listing into the shared folder shape. */
async function fetchModelStorage(): Promise<ModelStorageResponse> {
  const raw = await apiFetch<RawStorageResponse>("/api/models/storage");
  const activeFolder = raw.active_folder ?? raw.active_model_folder ?? "";
  return {
    folders: (raw.folders ?? []).map((folder) =>
      storageFolderFromRaw(folder, activeFolder),
    ),
    active_folder: activeFolder,
    configured: raw.configured ?? raw.model_storage_configured ?? false,
  };
}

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
    return apiFetch<LibraryBooksResponse>(
      query ? `/api/library/books?${query}` : "/api/library/books"
    );
  },
  setBookFinished: (path: string, finished: boolean) =>
    apiFetch<{ path: string; finished: boolean; finished_at: string | null; book_id: string }>(
      "/api/library/books/finished",
      { method: "PUT", body: JSON.stringify({ path, finished }) }
    ),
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
    adapter?: string;
    max_chars?: number;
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
    adapter?: string;
    preset?: string;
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
  reorderVoiceProfiles: (order: string[]) =>
    apiFetch<{ profiles: Record<string, unknown> }>("/api/voices/profiles/reorder", {
      method: "POST",
      body: JSON.stringify({ order }),
    }),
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
  duplicateVoiceProfile: (name: string, newName: string, position?: number) =>
    apiFetch<{ profile: string; profiles: Record<string, Record<string, unknown>> }>(
      `/api/voices/profiles/${encodeURIComponent(name)}/duplicate`,
      { method: "POST", body: JSON.stringify({ name: newName, position: position ?? null }) }
    ),
  importVoiceProfiles: (data: Record<string, unknown>, replaceExisting = false) =>
    apiFetch<{
      imported: string[];
      skipped: string[];
      conflicts: string[];
      errors: string[];
      profiles: Record<string, Record<string, unknown>>;
    }>("/api/voices/profiles/import", {
      method: "POST",
      body: JSON.stringify({ data, replace_existing: replaceExisting }),
    }),
  exportVoiceProfilesBlob: (names?: string[]) => {
    const qs = names && names.length > 0 ? `?names=${encodeURIComponent(names.join(","))}` : "";
    return apiBlob(`/api/voices/profiles/export${qs}`);
  },
  previewVoice: (
    payload: {
      text: string;
      voice: string;
      language?: string;
      speed?: number;
      tts_provider?: string;
      tts_model?: string;
      supertonic_total_steps?: number;
      max_seconds?: number;
      instruct?: string;
      seed?: number | null;
      allow_cpu_fallback?: boolean;
      preview_id?: string;
      variant_id?: string;
    },
    signal?: AbortSignal
  ) =>
    apiBlob("/api/voices/preview", {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    }),
  warmupVoiceEngine: (payload: {
    engine_id: string;
    variant_id?: string;
    language?: string;
  }) =>
    apiFetch<{ ok: boolean; engine_id: string; warmed?: boolean; skipped?: boolean }>(
      "/api/voices/warmup",
      { method: "POST", body: JSON.stringify(payload) }
    ),
  getSpeakerConfigs: () =>
    apiFetch<{ configs: SpeakerConfigEntry[] }>("/api/speakers/configs"),
  saveSpeakerConfig: (name: string, config: Record<string, unknown>) =>
    apiFetch<{ status: string; configs: SpeakerConfigEntry[] }>(
      "/api/speakers/configs",
      { method: "POST", body: JSON.stringify({ name, config }) }
    ),
  deleteSpeakerConfig: (name: string) =>
    apiFetch<{ status: string; configs: SpeakerConfigEntry[] }>(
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
  getLLMStatus: () =>
    apiFetch<{
      state: string;
      label: string;
      message: string;
      base_url: string;
      model: string;
      enabled: boolean;
      tested_at: number;
      can_test: boolean;
    }>("/api/integrations/llm/status"),

  // Activity feed
  getActivity: (params?: { kind?: string; state?: string; limit?: number }) => {
    const search = new URLSearchParams();
    if (params?.kind) search.set("kind", params.kind);
    if (params?.state) search.set("state", params.state);
    if (params?.limit) search.set("limit", String(params.limit));
    const suffix = search.toString() ? `?${search.toString()}` : "";
    return apiFetch<ActivityResponse>(`/api/activity${suffix}`);
  },
  cancelActivity: (activityId: string) =>
    apiFetch<{ cancelled: boolean; activity_id: string }>(
      `/api/activity/${encodeURIComponent(activityId)}/cancel`,
      { method: "POST" }
    ),
  pauseActivity: (activityId: string) =>
    apiFetch<{ paused: boolean; activity_id: string }>(
      `/api/activity/${encodeURIComponent(activityId)}/pause`,
      { method: "POST" }
    ),
  resumeActivity: (activityId: string) =>
    apiFetch<{ resumed: boolean; activity_id: string }>(
      `/api/activity/${encodeURIComponent(activityId)}/resume`,
      { method: "POST" }
    ),
  retryActivity: (activityId: string) =>
    apiFetch<Record<string, unknown>>(
      `/api/activity/${encodeURIComponent(activityId)}/retry`,
      { method: "POST" }
    ),
  dismissActivity: (activityId: string) =>
    apiFetch<{ dismissed: boolean; activity_id: string }>(
      `/api/activity/${encodeURIComponent(activityId)}`,
      { method: "DELETE" }
    ),
  clearActivity: () =>
    apiFetch<{ cleared: number }>("/api/activity/clear", { method: "POST" }),
  getActivityLog: (activityId: string) =>
    apiFetch<{ activity_id: string; log: string; path: string }>(
      `/api/activity/${encodeURIComponent(activityId)}/log`
    ),

  // Models
  getModelsStatus: () => apiFetch<ModelsStatusResponse>("/api/models/status"),
  getModelsCatalog: () => apiFetch<ModelsCatalogResponse>("/api/models/catalog"),
  getMemoryStatus: () => apiFetch<MemoryStatusResponse>("/api/models/memory"),
  getModelStorage: fetchModelStorage,
  addModelStorageFolder: (path: string) =>
    apiFetch<ModelStorageChangeResponse>("/api/models/storage/folders", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  removeModelStorageFolder: (path: string) =>
    apiFetch<ModelStorageChangeResponse>(
      `/api/models/storage/folders?path=${encodeURIComponent(path)}`,
      { method: "DELETE" },
    ),
  setActiveModelStorageFolder: (path: string) =>
    apiFetch<ModelStorageChangeResponse>("/api/models/storage/active", {
      method: "PUT",
      body: JSON.stringify({ path }),
    }),
  moveModelVariant: (variantId: string, targetFolder: string) =>
    apiFetch<{
      started: boolean;
      variant_id?: string;
      activity_id?: string;
      target_folder?: string;
      message: string;
    }>("/api/models/storage/move", {
      method: "POST",
      body: JSON.stringify({ variant_id: variantId, target_folder: targetFolder }),
    }),
  unloadModel: (payload?: { engine_id?: string; variant_id?: string }) =>
    apiFetch<MemoryStatusResponse>("/api/models/unload", {
      method: "POST",
      body: JSON.stringify(payload ?? {}),
    }),
  startModelDownload: (categories?: string[]) =>
    apiFetch<{ started: boolean; downloading: boolean }>("/api/models/download", {
      method: "POST",
      body: JSON.stringify({ categories: categories ?? null }),
    }),
  installModelById: (modelId: string) =>
    apiFetch<{
      ok: boolean;
      started: boolean;
      model_id: string;
      downloading: boolean;
      installing?: boolean;
      active_model_id?: string | null;
      message: string;
    }>(
      `/api/models/${encodeURIComponent(modelId)}/install`,
      { method: "POST" }
    ),
  installSpacyModel: (modelName: string) =>
    apiFetch<{
      ok: boolean;
      started: boolean;
      model_id: string;
      active_model_id?: string | null;
      message: string;
    }>(
      `/api/models/spacy/${encodeURIComponent(modelName)}/install`,
      { method: "POST" }
    ),
  deleteSpacyModel: (modelName: string) =>
    apiFetch<{ deleted: boolean; model_id: string }>(
      `/api/models/spacy/${encodeURIComponent(modelName)}`,
      { method: "DELETE" }
    ),
  downloadModelById: (modelId: string) =>
    apiFetch<{ started: boolean; model_id: string; downloading: boolean }>(
      `/api/models/${encodeURIComponent(modelId)}/download`,
      { method: "POST" }
    ),
  deleteModelById: (modelId: string) =>
    apiFetch<{ deleted: boolean; model_id: string }>(
      `/api/models/${encodeURIComponent(modelId)}`,
      { method: "DELETE" }
    ),
  installEngineRuntime: (engineId: string) =>
    apiFetch<{
      ok: boolean;
      started?: boolean;
      installing?: boolean;
      engine_id: string;
      message: string;
    }>(
      `/api/models/engines/${encodeURIComponent(engineId)}/install`,
      { method: "POST" }
    ),
  installVariant: (variantId: string, targetFolder?: string) =>
    apiFetch<{
      started: boolean;
      already_installed?: boolean;
      engine_id?: string;
      variant_id?: string;
      activity_id?: string;
      message: string;
    }>(`/api/models/variants/${encodeURIComponent(variantId)}/install`, {
      method: "POST",
      ...(targetFolder
        ? { body: JSON.stringify({ target_folder: targetFolder }) }
        : {}),
    }),
  removeVariant: (variantId: string) =>
    apiFetch<{ removed: boolean; deleted: boolean; model_id: string }>(
      `/api/models/variants/${encodeURIComponent(variantId)}`,
      { method: "DELETE" }
    ),
  installRuntime: (engineId: string) =>
    apiFetch<{ started: boolean; engine_id: string; activity_id?: string; message: string }>(
      `/api/models/engines/${encodeURIComponent(engineId)}/runtime/install`,
      { method: "POST" }
    ),
  repairRuntime: (engineId: string) =>
    apiFetch<{ started: boolean; engine_id: string; activity_id?: string; message: string }>(
      `/api/models/engines/${encodeURIComponent(engineId)}/runtime/repair`,
      { method: "POST" }
    ),
  probeRuntime: (engineId: string) =>
    apiFetch<{ ok: boolean; message: string; log?: string }>(
      `/api/models/engines/${encodeURIComponent(engineId)}/runtime/probe`,
      { method: "POST" }
    ),
  removeRuntime: (engineId: string) =>
    apiFetch<{ removed: boolean; engine_id: string }>(
      `/api/models/engines/${encodeURIComponent(engineId)}/runtime`,
      { method: "DELETE" }
    ),
  cancelEngineOperation: (engineId: string) =>
    apiFetch<{ cancelled: boolean; message?: string }>(
      `/api/models/engines/${encodeURIComponent(engineId)}/cancel`,
      { method: "POST" }
    ),
  setCapabilityPreference: (
    engineId: string,
    capability: string,
    modelId: string,
  ) =>
    apiFetch<{ ok: boolean; preferences: Record<string, Record<string, string>> }>(
      `/api/models/engines/${encodeURIComponent(engineId)}/preferences`,
      { method: "PUT", body: JSON.stringify({ capability, model_id: modelId }) }
    ),
  getHfToken: () => apiFetch<HfTokenStatus>("/api/models/hf-token"),
  saveHfToken: (token: string) =>
    apiFetch<HfTokenStatus>("/api/models/hf-token", {
      method: "PUT",
      body: JSON.stringify({ token }),
    }),
  clearHfToken: () =>
    apiFetch<HfTokenStatus>("/api/models/hf-token", { method: "DELETE" }),
  testHfToken: (token?: string) =>
    apiFetch<{ ok: boolean; message: string; name: string }>(
      "/api/models/hf-token/test",
      { method: "POST", body: JSON.stringify({ token: token ?? "" }) },
    ),
  cancelModelDownload: () =>
    apiFetch<{ cancelled: boolean }>("/api/models/download/cancel", { method: "POST" }),
  addCustomModel: (payload: {
    engine_id: string;
    name: string;
    source: "huggingface" | "local";
    repo_id?: string;
    filename?: string;
    revision?: string;
    local_path?: string;
    quality_notes?: string;
    license_name?: string;
    install_now?: boolean;
    capabilities?: string[];
  }) =>
    apiFetch<{
      model: { id: string; engine_id: string; name: string; source: string };
      started: boolean;
    }>("/api/models/custom", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteCustomModel: (modelId: string) =>
    apiFetch<{ deleted: boolean; model_id: string }>(
      `/api/models/custom/${encodeURIComponent(modelId)}`,
      { method: "DELETE" }
    ),
  setActiveEngineModel: (engineId: string, modelId: string) =>
    apiFetch<{
      ok: boolean;
      engine_id: string;
      model_id: string;
      active_models: Record<string, string>;
    }>(
      `/api/models/engines/${encodeURIComponent(engineId)}/active`,
      { method: "PUT", body: JSON.stringify({ model_id: modelId }) }
    ),

  // Cloned reference voices
  getClonedVoices: () => apiFetch<ClonedVoicesResponse>("/api/voices/clones"),
  analyzeClonedVoiceAudio: (form: FormData) =>
    apiFetch<ClonedVoiceAnalysis>("/api/voices/clones/analyze", {
      method: "POST",
      body: form,
    }),
  processClonedVoiceAudio: (form: FormData) =>
    apiFetch<ClonedVoiceProcessResponse>("/api/voices/clones/process", {
      method: "POST",
      body: form,
    }),
  previewDraftClonedVoice: (form: FormData, signal?: AbortSignal) =>
    apiBlob("/api/voices/clones/preview", {
      method: "POST",
      body: form,
      signal,
    }),
  createClonedVoice: (form: FormData) =>
    apiFetch<{ voice: ClonedVoiceRecord; voices: ClonedVoiceRecord[] }>("/api/voices/clones", {
      method: "POST",
      body: form,
    }),
  updateClonedVoice: (
    voiceId: string,
    payload: { name?: string; transcript?: string; engine_id?: string; variant_id?: string }
  ) =>
    apiFetch<{ voice: ClonedVoiceRecord; voices: ClonedVoiceRecord[] }>(
      `/api/voices/clones/${encodeURIComponent(voiceId)}`,
      { method: "PUT", body: JSON.stringify(payload) }
    ),
  replaceClonedVoiceAudio: (voiceId: string, form: FormData) =>
    apiFetch<{ voice: ClonedVoiceRecord; voices: ClonedVoiceRecord[] }>(
      `/api/voices/clones/${encodeURIComponent(voiceId)}/audio`,
      { method: "PUT", body: form }
    ),
  duplicateClonedVoice: (voiceId: string, name?: string) =>
    apiFetch<{ voice: ClonedVoiceRecord; voices: ClonedVoiceRecord[] }>(
      `/api/voices/clones/${encodeURIComponent(voiceId)}/duplicate${
        name ? `?name=${encodeURIComponent(name)}` : ""
      }`,
      { method: "POST" }
    ),
  deleteClonedVoice: (voiceId: string) =>
    apiFetch<{ deleted: boolean; voices: ClonedVoiceRecord[] }>(
      `/api/voices/clones/${encodeURIComponent(voiceId)}`,
      { method: "DELETE" }
    ),
  clonedVoiceAudioUrl: (voiceId: string) =>
    `/api/voices/clones/${encodeURIComponent(voiceId)}/audio`,

  // Designed voices
  getDesignSchema: () => apiFetch<DesignSchemaResponse>("/api/voices/designed/schema"),
  getDesignedVoices: (providerId?: string) =>
    apiFetch<{ voices: DesignedVoiceRecord[] }>(
      providerId
        ? `/api/voices/designed?provider_id=${encodeURIComponent(providerId)}`
        : "/api/voices/designed"
    ),
  generateDesignedTakes: (payload: {
    text: string;
    instruct: string;
    engine_id: string;
    variant_id?: string;
    language?: string;
    speed?: number;
    count?: number;
    seeds?: number[];
  }) =>
    apiFetch<{ takes: DesignedTakeItem[] }>("/api/voices/designed/takes", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  designedTakeAudioUrl: (takeId: string) =>
    `/api/voices/designed/takes/${encodeURIComponent(takeId)}/audio`,
  lockDesignedVoice: (payload: {
    name: string;
    instruct: string;
    engine_id: string;
    seed?: number | null;
    language_mode?: string;
    attributes?: Record<string, string>;
    voice_id?: string;
    variant_id?: string;
    language?: string;
    speed?: number;
    takes_history?: Record<string, unknown>[];
    generate_anchor?: boolean;
  }) =>
    apiFetch<{
      voice: DesignedVoiceRecord;
      voices?: DesignedVoiceRecord[];
      anchor_upgrade_available?: {
        engine_id: string;
        variant_id: string;
        variant_name: string;
      } | null;
    }>("/api/voices/designed/lock", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  upgradeDesignedVoiceAnchor: (voiceId: string, payload?: { language?: string; speed?: number }) =>
    apiFetch<{ voice: DesignedVoiceRecord }>(
      `/api/voices/designed/${encodeURIComponent(voiceId)}/upgrade-anchor`,
      { method: "POST", body: JSON.stringify(payload ?? {}) }
    ),
  repairDesignedVoice: (voiceId: string) =>
    apiFetch<{ changed: boolean; voice: DesignedVoiceRecord; voices: DesignedVoiceRecord[] }>(
      `/api/voices/designed/${encodeURIComponent(voiceId)}/repair`,
      { method: "POST" }
    ),
  saveDesignedVoice: (payload: {
    provider_id: string;
    name: string;
    instruct: string;
    language_mode?: string;
    attributes?: Record<string, string>;
    voice_id?: string;
    seed?: number | null;
    locked?: boolean;
    variant_id?: string;
    takes_history?: Record<string, unknown>[];
  }) =>
    apiFetch<{ voice: DesignedVoiceRecord; voices: DesignedVoiceRecord[] }>("/api/voices/designed", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  duplicateDesignedVoice: (voiceId: string, name?: string) =>
    apiFetch<{ voice: DesignedVoiceRecord; voices: DesignedVoiceRecord[] }>(
      `/api/voices/designed/${encodeURIComponent(voiceId)}/duplicate`,
      {
        method: "POST",
        body: JSON.stringify({ name: name ?? null }),
      }
    ),
  deleteDesignedVoice: (voiceId: string) =>
    apiFetch<{ deleted: boolean; voices: DesignedVoiceRecord[] }>(
      `/api/voices/designed/${encodeURIComponent(voiceId)}`,
      { method: "DELETE" }
    ),

  // Settings
  getSettings: () => apiFetch<{ settings: Record<string, unknown> }>("/api/settings"),
  patchSettings: (values: Record<string, unknown>) =>
    apiFetch<{ settings: Record<string, unknown> }>("/api/settings", {
      method: "PATCH",
      body: JSON.stringify({ values }),
    }),
  resetSettings: () =>
    apiFetch<{ settings: Record<string, unknown> }>("/api/settings/reset", { method: "POST" }),
  getSettingsSchema: () =>
    apiFetch<{
      schema: SettingSchemaItem[];
      sections: SettingsSectionDef[];
      categories: Record<string, string>;
      integration_defaults?: Record<string, Record<string, unknown>>;
    }>("/api/settings/schema"),
  exportSettingsBackup: () => apiBlob("/api/settings/export"),
  importSettingsBackup: (payload: Record<string, unknown>) =>
    apiFetch<{
      ok: boolean;
      imported_sections: string[];
      warnings: string[];
      migrated_from_version: number;
      secrets_preserved: boolean;
      settings: Record<string, unknown>;
    }>("/api/settings/import", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Ephemeral Listen-Only Sessions (zero disk/cache storage)
  createListenOnlySession: (payload: Record<string, unknown>) =>
    apiFetch<EphemeralSessionManifest>("/api/listen-only/sessions", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getListenOnlySession: (sessionId: string) =>
    apiFetch<EphemeralSessionManifest>(
      `/api/listen-only/sessions/${encodeURIComponent(sessionId)}`
    ),
  updateListenOnlyCursor: (
    sessionId: string,
    payload: { chapter_index?: number; sentence_id?: number; paused?: boolean }
  ) =>
    apiFetch<EphemeralSessionManifest>(
      `/api/listen-only/sessions/${encodeURIComponent(sessionId)}/cursor`,
      { method: "POST", body: JSON.stringify(payload) }
    ),
  pauseListenOnlySession: (sessionId: string, paused: boolean) =>
    apiFetch<EphemeralSessionManifest>(
      `/api/listen-only/sessions/${encodeURIComponent(sessionId)}/pause`,
      { method: "POST", body: JSON.stringify({ paused }) }
    ),
  updateListenOnlyConfig: (
    sessionId: string,
    payload: {
      voice?: string;
      tts_provider?: string;
      tts_model?: string;
      language?: string;
      speed?: number;
    }
  ) =>
    apiFetch<EphemeralSessionManifest>(
      `/api/listen-only/sessions/${encodeURIComponent(sessionId)}/config`,
      { method: "PATCH", body: JSON.stringify(payload) }
    ),
  closeListenOnlySession: (sessionId: string) =>
    apiFetch<{ closed: boolean }>(
      `/api/listen-only/sessions/${encodeURIComponent(sessionId)}`,
      { method: "DELETE" }
    ),
  fetchListenOnlySentenceAudio: (sessionId: string, sentenceId: number) =>
    apiBlob(
      `/api/listen-only/sessions/${encodeURIComponent(sessionId)}/audio/${sentenceId}`
    ),
};
