import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  CheckCircle2,
  Download,
  FileText,
  FolderOpen,
  Plus,
  Search,
  SlidersHorizontal,
  Sparkles,
  Upload,
  X,
} from "lucide-react";
import { api, type ChapterEntry, type DraftDTO } from "../api/client";
import { FileBrowserModal } from "../components/FileBrowserModal";
import { ApiProviderModal } from "../components/models/ApiProviderModal";
import { ChapterEditorModal } from "../components/studio/ChapterEditorModal";
import {
  RightSettingsPanel,
  type StudioOptionsState,
} from "../components/studio/RightSettingsPanel";
import { StagedBookCard } from "../components/studio/StagedBookCard";
import { Badge, Button, Card, Input, Modal, Select, Switch, Textarea, cn } from "../components/ui";
import { VoicePickerModal } from "../components/voices/VoicePickerModal";
import { makeVoiceKey } from "../components/voices/voiceUtils";
import { STRINGS } from "../i18n/strings";
import { getPlatformBridge } from "../lib/bridge";

type IntakeTab = "upload" | "calibre" | "paste";

interface OpdsEntry {
  title?: string;
  authors?: string[];
  summary?: string;
  acquisition_links?: { href: string; type?: string; title?: string }[];
  links?: { href: string; rel?: string; title?: string }[];
}

const DEFAULT_STUDIO_OPTIONS: StudioOptionsState = {
  tts_provider: "kokoro",
  tts_model: "kokoro-82m",
  voice: "af_heart",
  language: "en-US",
  speed: 1.0,
  supertonic_total_steps: 5,
  output_format: "m4b",
  silence_between_chapters: 2.0,
  use_gpu: true,
  generate_epub3: false,
  subtitle_mode: "Sentence",
  subtitle_format: "srt",
  replace_single_newlines: false,
  use_spacy_segmentation: true,
  word_substitutions_enabled: false,
  save_mode: "save_next_to_input",
  output_folder: "",
};

function optionsFromSettings(settings?: Record<string, unknown>): StudioOptionsState {
  if (!settings) return DEFAULT_STUDIO_OPTIONS;
  return {
    tts_provider:
      typeof settings.default_tts_provider === "string" && settings.default_tts_provider
        ? settings.default_tts_provider
        : DEFAULT_STUDIO_OPTIONS.tts_provider,
    tts_model:
      typeof settings.default_tts_model === "string"
        ? settings.default_tts_model
        : DEFAULT_STUDIO_OPTIONS.tts_model,
    voice:
      typeof settings.default_voice === "string" && settings.default_voice
        ? settings.default_voice
        : DEFAULT_STUDIO_OPTIONS.voice,
    language: DEFAULT_STUDIO_OPTIONS.language,
    speed: typeof settings.speed === "number" ? settings.speed : DEFAULT_STUDIO_OPTIONS.speed,
    supertonic_total_steps:
      typeof settings.supertonic_total_steps === "number"
        ? settings.supertonic_total_steps
        : DEFAULT_STUDIO_OPTIONS.supertonic_total_steps,
    output_format:
      typeof settings.output_format === "string" && settings.output_format
        ? settings.output_format
        : DEFAULT_STUDIO_OPTIONS.output_format,
    silence_between_chapters:
      typeof settings.silence_between_chapters === "number"
        ? settings.silence_between_chapters
        : DEFAULT_STUDIO_OPTIONS.silence_between_chapters,
    use_gpu:
      typeof settings.use_gpu === "boolean" ? settings.use_gpu : DEFAULT_STUDIO_OPTIONS.use_gpu,
    generate_epub3:
      typeof settings.generate_epub3 === "boolean"
        ? settings.generate_epub3
        : DEFAULT_STUDIO_OPTIONS.generate_epub3,
    subtitle_mode:
      typeof settings.subtitle_mode === "string" && settings.subtitle_mode
        ? settings.subtitle_mode
        : DEFAULT_STUDIO_OPTIONS.subtitle_mode,
    subtitle_format:
      typeof settings.subtitle_format === "string" && settings.subtitle_format
        ? settings.subtitle_format
        : DEFAULT_STUDIO_OPTIONS.subtitle_format,
    replace_single_newlines:
      typeof settings.replace_single_newlines === "boolean"
        ? settings.replace_single_newlines
        : DEFAULT_STUDIO_OPTIONS.replace_single_newlines,
    use_spacy_segmentation:
      typeof settings.use_spacy_segmentation === "boolean"
        ? settings.use_spacy_segmentation
        : DEFAULT_STUDIO_OPTIONS.use_spacy_segmentation,
    word_substitutions_enabled:
      typeof settings.word_substitutions_enabled === "boolean"
        ? settings.word_substitutions_enabled
        : DEFAULT_STUDIO_OPTIONS.word_substitutions_enabled,
    save_mode:
      typeof settings.save_mode === "string" && settings.save_mode
        ? settings.save_mode
        : DEFAULT_STUDIO_OPTIONS.save_mode,
    output_folder:
      typeof settings.default_output_folder === "string"
        ? settings.default_output_folder
        : DEFAULT_STUDIO_OPTIONS.output_folder,
  };
}

/**
 * Two-column New Audiobook Studio workspace with unified intake, automatic
 * Chapter Selection & Processed Text Editor modal, StagedBookCard, and
 * persistent RightSettingsPanel.
 */
export function NewAudiobookPage() {
  const { draftId } = useParams<{ draftId?: string }>();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const bridge = getPlatformBridge();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const initialTabParam = searchParams.get("source") === "calibre" ? "calibre" : "upload";
  const [intakeTab, setIntakeTab] = useState<IntakeTab>(initialTabParam);
  const [dragOver, setDragOver] = useState(false);
  const [stagedDraft, setStagedDraft] = useState<DraftDTO | null>(null);
  const [stagingBusy, setStagingBusy] = useState(false);
  const [submitting, setSubmitting] = useState<"live" | "queue" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [queueToast, setQueueToast] = useState<string | null>(null);

  const [pasteTitle, setPasteTitle] = useState("");
  const [pasteText, setPasteText] = useState("");

  const [chapterModalOpen, setChapterModalOpen] = useState(false);
  const [voicePickerOpen, setVoicePickerOpen] = useState(false);
  const [addApiOpen, setAddApiOpen] = useState(false);
  const [fileBrowserOpen, setFileBrowserOpen] = useState(false);
  const [mobileSettingsOpen, setMobileSettingsOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);

  // Calibre state
  const [calibreQuery, setCalibreQuery] = useState("");
  const [calibreHref, setCalibreHref] = useState<string | undefined>(undefined);
  const [importingCalibreHref, setImportingCalibreHref] = useState<string | null>(null);

  // Speakers / Pronunciations modal state for staged draft
  const [speakerMode, setSpeakerMode] = useState("single");
  const [speakers, setSpeakers] = useState<Record<string, Record<string, unknown>>>({});
  const [manualOverridesText, setManualOverridesText] = useState("");
  const [analyzingBusy, setAnalyzingBusy] = useState<string | null>(null);

  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: api.getSettings,
    staleTime: 30_000,
  });

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });

  const { data: caps } = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.getCapabilities,
    staleTime: 60_000,
  });

  const {
    data: calibreData,
    isLoading: calibreLoading,
    error: calibreError,
    refetch: refetchCalibre,
  } = useQuery({
    queryKey: ["calibre-feed", calibreHref ?? "", calibreQuery],
    queryFn: () =>
      api.getCalibreFeed({
        href: calibreHref,
        q: calibreQuery.trim() || undefined,
      }),
    enabled: intakeTab === "calibre" && !stagedDraft,
    retry: false,
  });

  const defaultOptions = useMemo(
    () => optionsFromSettings(settingsData?.settings),
    [settingsData]
  );
  const [options, setOptions] = useState<StudioOptionsState>(DEFAULT_STUDIO_OPTIONS);
  const [optionsInitialized, setOptionsInitialized] = useState(false);

  useEffect(() => {
    if (settingsData?.settings && !optionsInitialized) {
      setOptions(optionsFromSettings(settingsData.settings));
      setOptionsInitialized(true);
    }
  }, [settingsData, optionsInitialized]);

  // Load draft from route param if present
  useEffect(() => {
    if (!draftId) return;
    let cancelled = false;
    api
      .getDraft(draftId)
      .then((d) => {
        if (cancelled) return;
        setStagedDraft(d);
        setSpeakerMode(d.speaker_mode || "single");
        setSpeakers(d.speakers ?? {});
        setManualOverridesText(
          (d.manual_overrides ?? [])
            .map((m) => `${String(m.token ?? "")}=${String(m.pronunciation ?? "")}`)
            .filter((s) => s !== "=")
            .join("\n")
        );
        if (d.options && Object.keys(d.options).length > 0) {
          setOptions((prev) => ({ ...prev, ...(d.options as Partial<StudioOptionsState>) }));
        }
        if (!d.is_subtitle && !d.is_timestamp_text && d.chapters.length > 0) {
          setChapterModalOpen(true);
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to load draft");
      });
    return () => {
      cancelled = true;
    };
  }, [draftId]);

  const providers = providersData?.providers ?? [];
  const favoriteVoices = providersData?.favorite_voices ?? [];
  const disabledVoices = providersData?.disabled_voices ?? [];
  const presets = providersData?.presets ?? [];

  const activeProviderMeta = providers.find((p) => p.id === options.tts_provider);
  const activeVoiceMeta = activeProviderMeta?.voices.find((v) => v.id === options.voice);
  const activeVoiceLabel = activeVoiceMeta?.display_name || options.voice;

  const setOption = <K extends keyof StudioOptionsState>(
    key: K,
    value: StudioOptionsState[K]
  ) => {
    setOptions((prev) => ({ ...prev, [key]: value }));
  };

  const resetOption = <K extends keyof StudioOptionsState>(key: K) => {
    setOptions((prev) => ({ ...prev, [key]: defaultOptions[key] }));
  };

  const stageDraftAndOpenChapters = (draft: DraftDTO) => {
    setStagedDraft(draft);
    setSpeakerMode(draft.speaker_mode || "single");
    setSpeakers(draft.speakers ?? {});
    setManualOverridesText("");
    setQueueToast(null);
    if (!draft.is_subtitle && !draft.is_timestamp_text && draft.chapters.length > 0) {
      setChapterModalOpen(true);
    }
  };

  const handleStageFile = async (file: File) => {
    setError(null);
    setStagingBusy(true);
    try {
      const draft = await api.uploadDraft(file);
      stageDraftAndOpenChapters(draft);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to read file");
    } finally {
      setStagingBusy(false);
    }
  };

  const handleStagePath = async (path: string) => {
    setError(null);
    setStagingBusy(true);
    try {
      const draft = await api.createPathDraft(path, options as unknown as Record<string, unknown>);
      stageDraftAndOpenChapters(draft);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load book");
    } finally {
      setStagingBusy(false);
    }
  };

  const handlePickFile = async () => {
    if (bridge.pickFiles) {
      const picked = await bridge.pickFiles({
        multiple: false,
        accept: [".epub", ".pdf", ".txt", ".md", ".markdown", ".srt", ".ass", ".vtt"],
      });
      if (picked && picked.length > 0) {
        await handleStagePath(picked[0]);
        return;
      }
    }
    fileInputRef.current?.click();
  };

  const handleStagePastedText = async () => {
    if (!pasteText.trim()) return;
    setError(null);
    setStagingBusy(true);
    try {
      const draft = await api.createTextDraft(
        pasteText,
        pasteTitle.trim() || "Direct Text",
        options as unknown as Record<string, unknown>
      );
      stageDraftAndOpenChapters(draft);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to stage text");
    } finally {
      setStagingBusy(false);
    }
  };

  const handleConfirmChapters = async (updatedChapters: ChapterEntry[]) => {
    if (!stagedDraft) return;
    const updated = await api.updateDraft(stagedDraft.id, { chapters: updatedChapters });
    setStagedDraft(updated);
  };

  const buildOverridesPayload = (): Record<string, unknown> => ({
    ...options,
    output_folder:
      options.save_mode === "choose_output_folder" && options.output_folder
        ? options.output_folder
        : null,
  });

  const handleCommit = async (mode: "live" | "queue") => {
    if (!stagedDraft) return;
    setError(null);
    setSubmitting(mode);
    try {
      const manualList = manualOverridesText
        .split("\n")
        .map((line) => line.trim())
        .filter((line) => line.includes("="))
        .map((line) => {
          const [token, ...rest] = line.split("=");
          return { token: token.trim(), pronunciation: rest.join("=").trim() };
        })
        .filter((item) => item.token && item.pronunciation);

      await api.updateDraft(stagedDraft.id, {
        speaker_mode: speakerMode,
        speakers,
        manual_overrides: manualList,
        options: buildOverridesPayload(),
      });

      const job = await api.commitDraft(stagedDraft.id, buildOverridesPayload());
      await queryClient.invalidateQueries({ queryKey: ["jobs"] });

      if (mode === "live") {
        navigate(`/books/${encodeURIComponent(job.id)}/reader`);
      } else {
        setStagedDraft(null);
        setPasteText("");
        setPasteTitle("");
        setQueueToast(STRINGS.studio.addedToQueue);
        if (draftId) navigate("/new", { replace: true });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to queue audiobook");
    } finally {
      setSubmitting(null);
    }
  };

  const handleRemoveStaged = async () => {
    if (stagedDraft) {
      await api.deleteDraft(stagedDraft.id).catch(() => {});
    }
    setStagedDraft(null);
    if (draftId) navigate("/new", { replace: true });
  };

  const handleToggleFavorite = async (voiceKey: string) => {
    const next = favoriteVoices.includes(voiceKey)
      ? favoriteVoices.filter((k) => k !== voiceKey)
      : [...favoriteVoices, voiceKey];
    await api.patchSettings({ favorite_voices: next });
    await queryClient.invalidateQueries({ queryKey: ["providers"] });
  };

  const calibreFeed = (calibreData?.feed ?? {}) as {
    title?: string;
    entries?: OpdsEntry[];
  };
  const calibreEntries = calibreFeed.entries ?? [];

  const settingsPanelNode = (
    <RightSettingsPanel
      options={options}
      defaults={defaultOptions}
      providers={providers}
      onChange={setOption}
      onResetField={resetOption}
      onOpenVoicePicker={() => setVoicePickerOpen(true)}
    />
  );

  return (
    <div className="mx-auto max-w-7xl space-y-5 animate-fade-up">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--c-ink)]">
            {STRINGS.studio.title}
          </h1>
          <p className="text-sm text-[var(--c-ink-2)]">{STRINGS.studio.subtitle}</p>
        </div>

        <Button
          size="sm"
          variant="secondary"
          onClick={() => setMobileSettingsOpen(true)}
          className="lg:hidden"
        >
          <SlidersHorizontal className="h-3.5 w-3.5" />
          {STRINGS.studio.settingsDrawer}
        </Button>
      </div>

      {queueToast && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-600 dark:text-emerald-400">
          <div className="flex items-center gap-2 font-medium">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{queueToast}</span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => window.dispatchEvent(new CustomEvent("abogen:open-activity"))}
              className="font-semibold underline cursor-pointer"
            >
              View Activity
            </button>
            <button
              type="button"
              onClick={() => setQueueToast(null)}
              aria-label="Dismiss notification"
              className="cursor-pointer"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}

      {error && (
        <div className="rounded-2xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-xs text-red-500">
          {error}
        </div>
      )}

      {/* Two-Column Studio Workspace */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Main Workspace */}
        <div className="lg:col-span-8 space-y-4">
          {stagedDraft ? (
            <StagedBookCard
              draft={stagedDraft}
              activeVoiceLabel={activeVoiceLabel}
              speed={options.speed}
              submitting={submitting}
              onStartLive={() => void handleCommit("live")}
              onAddToQueue={() => void handleCommit("queue")}
              onOpenChapters={() => setChapterModalOpen(true)}
              onOpenVoicePicker={() => setVoicePickerOpen(true)}
              onOpenSpeakersAndDetails={() => setDetailsOpen(true)}
              onOpenSettingsDrawer={() => setMobileSettingsOpen(true)}
              onRemove={() => void handleRemoveStaged()}
              onDraftUpdated={setStagedDraft}
            />
          ) : (
            <Card className="p-5 space-y-4">
              {/* Source Intake Tabs */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--c-border)] pb-3">
                <div className="inline-flex rounded-full border border-[var(--c-border)] bg-[var(--c-elevated)]/65 p-0.5">
                  {(
                    [
                      ["upload", STRINGS.studio.tabUpload],
                      ["calibre", STRINGS.studio.tabCalibre],
                      ["paste", STRINGS.studio.tabPaste],
                    ] as const
                  ).map(([tabId, label]) => (
                    <button
                      key={tabId}
                      type="button"
                      onClick={() => setIntakeTab(tabId)}
                      className={cn(
                        "rounded-full px-3.5 py-1.5 text-xs font-medium transition-colors cursor-pointer",
                        intakeTab === tabId
                          ? "bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                          : "text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              {intakeTab === "upload" && (
                <div
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragOver(true);
                  }}
                  onDragLeave={() => setDragOver(false)}
                  onDrop={(e) => {
                    e.preventDefault();
                    setDragOver(false);
                    const file = e.dataTransfer.files?.[0];
                    if (file) void handleStageFile(file);
                  }}
                  className={cn(
                    "flex flex-col items-center justify-center rounded-2xl border-2 border-dashed px-6 py-14 text-center transition-all",
                    dragOver
                      ? "border-[var(--c-accent)] bg-[var(--c-accent-soft)]/40"
                      : "border-[var(--c-border-strong)] bg-[var(--c-canvas)]/45"
                  )}
                >
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".epub,.pdf,.txt,.md,.markdown,.srt,.ass,.vtt"
                    className="hidden"
                    onChange={(e) => {
                      const file = e.target.files?.[0];
                      if (file) void handleStageFile(file);
                      e.target.value = "";
                    }}
                  />
                  <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-[var(--c-elevated)] text-[var(--c-accent)]">
                    {stagingBusy ? (
                      <Sparkles className="h-5 w-5 animate-spin" />
                    ) : (
                      <Upload className="h-5 w-5" />
                    )}
                  </div>
                  <h2 className="text-base font-semibold text-[var(--c-ink)]">
                    {stagingBusy ? "Analyzing chapters and text..." : STRINGS.studio.dropTitle}
                  </h2>
                  <p className="mt-1 max-w-md text-xs text-[var(--c-ink-2)]">
                    {STRINGS.studio.dropSubtitle}
                  </p>
                  <div className="mt-5 flex flex-wrap items-center justify-center gap-2.5">
                    <Button
                      variant="accent"
                      disabled={stagingBusy}
                      onClick={() => void handlePickFile()}
                    >
                      <FileText className="h-4 w-4" />
                      {STRINGS.studio.chooseFile}
                    </Button>
                    {(caps?.local_machine || (caps?.fs_roots.length ?? 0) > 0) && !bridge.pickFiles && (
                      <Button
                        variant="secondary"
                        disabled={stagingBusy}
                        onClick={() => setFileBrowserOpen(true)}
                      >
                        <FolderOpen className="h-4 w-4" />
                        {STRINGS.studio.browseFolders}
                      </Button>
                    )}
                  </div>
                </div>
              )}

              {intakeTab === "calibre" && (
                <div className="space-y-4">
                  <form
                    className="flex gap-2"
                    onSubmit={(e) => {
                      e.preventDefault();
                      setCalibreHref(undefined);
                      void refetchCalibre();
                    }}
                  >
                    <Input
                      value={calibreQuery}
                      onChange={(e) => setCalibreQuery(e.target.value)}
                      placeholder="Search Calibre books or authors..."
                      className="flex-1"
                    />
                    <Button type="submit" variant="primary" size="sm">
                      <Search className="h-3.5 w-3.5" />
                      Search
                    </Button>
                  </form>

                  {calibreError ? (
                    <div className="rounded-2xl border border-[var(--c-border)] bg-[var(--c-canvas)]/45 p-8 text-center space-y-3">
                      <BookOpen className="mx-auto h-6 w-6 text-[var(--c-ink-3)]" />
                      <div className="text-sm font-medium">Calibre OPDS not connected</div>
                      <p className="text-xs text-[var(--c-ink-2)]">
                        Configure your Calibre OPDS server URL in Settings under Book Folders.
                      </p>
                      <Link to="/settings?section=folders">
                        <Button size="sm" variant="secondary">
                          Open Settings
                        </Button>
                      </Link>
                    </div>
                  ) : calibreLoading ? (
                    <div className="py-10 text-center text-xs text-[var(--c-ink-2)]">
                      Loading Calibre catalog...
                    </div>
                  ) : (
                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                      {calibreEntries.map((entry, idx) => {
                        const dl = entry.acquisition_links?.[0];
                        const navLink = entry.links?.find((l) => l.href);
                        return (
                          <div
                            key={idx}
                            className="flex flex-col justify-between gap-2.5 rounded-xl border border-[var(--c-border)] bg-[var(--c-canvas)]/40 p-3.5"
                          >
                            <div>
                              <div className="flex items-start justify-between gap-2">
                                <h3 className="text-[13px] font-semibold line-clamp-2">
                                  {entry.title || "Untitled"}
                                </h3>
                                {dl?.type && <Badge>{dl.type.split("/").pop()}</Badge>}
                              </div>
                              {entry.authors && entry.authors.length > 0 && (
                                <p className="mt-0.5 text-xs text-[var(--c-ink-2)]">
                                  {entry.authors.join(", ")}
                                </p>
                              )}
                            </div>
                            <div className="flex justify-end gap-2">
                              {navLink && !dl && (
                                <Button size="sm" onClick={() => setCalibreHref(navLink.href)}>
                                  Open
                                </Button>
                              )}
                              {dl && (
                                <Button
                                  size="sm"
                                  variant="primary"
                                  disabled={importingCalibreHref !== null}
                                  onClick={async () => {
                                    setImportingCalibreHref(dl.href);
                                    try {
                                      const draft = await api.importCalibreBook(dl.href, {
                                        title: entry.title,
                                        authors: entry.authors,
                                      });
                                      stageDraftAndOpenChapters(draft);
                                    } catch (err) {
                                      setError(
                                        err instanceof Error ? err.message : "Calibre import failed"
                                      );
                                    } finally {
                                      setImportingCalibreHref(null);
                                    }
                                  }}
                                >
                                  <Download className="h-3.5 w-3.5" />
                                  {importingCalibreHref === dl.href ? "Importing..." : "Stage Book"}
                                </Button>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              )}

              {intakeTab === "paste" && (
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <Input
                      value={pasteTitle}
                      onChange={(e) => setPasteTitle(e.target.value)}
                      placeholder={STRINGS.studio.pasteTitlePlaceholder}
                      className="max-w-xs"
                    />
                    <div className="flex gap-1.5">
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          setPasteText((prev) =>
                            prev ? `${prev.trimEnd()}\n<<VOICE:${options.voice}>>\n` : `<<VOICE:${options.voice}>>\n`
                          )
                        }
                      >
                        <Plus className="h-3.5 w-3.5" />
                        Voice Tag
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          setPasteText((prev) =>
                            prev
                              ? `${prev.trimEnd()}\n<<CHAPTER_MARKER:New Chapter>>\n`
                              : "<<CHAPTER_MARKER:New Chapter>>\n"
                          )
                        }
                      >
                        <Plus className="h-3.5 w-3.5" />
                        Chapter Break
                      </Button>
                    </div>
                  </div>
                  <Textarea
                    rows={10}
                    value={pasteText}
                    onChange={(e) => setPasteText(e.target.value)}
                    placeholder={STRINGS.studio.pasteTextPlaceholder}
                  />
                  <div className="flex justify-end">
                    <Button
                      variant="accent"
                      disabled={stagingBusy || !pasteText.trim()}
                      onClick={() => void handleStagePastedText()}
                    >
                      {stagingBusy ? "Staging..." : STRINGS.studio.stageText}
                    </Button>
                  </div>
                </div>
              )}
            </Card>
          )}
        </div>

        {/* Persistent Right Settings Panel (Desktop) */}
        <aside className="hidden lg:block lg:col-span-4">{settingsPanelNode}</aside>
      </div>

      {/* Automatic Chapter Selection & Processed Text Editor Modal */}
      {stagedDraft && (
        <ChapterEditorModal
          open={chapterModalOpen}
          draftId={stagedDraft.id}
          initialChapters={stagedDraft.chapters}
          providers={providers}
          defaultProviderId={options.tts_provider}
          defaultVoiceId={options.voice}
          speed={options.speed}
          favoriteVoices={favoriteVoices}
          disabledVoices={disabledVoices}
          onClose={() => setChapterModalOpen(false)}
          onConfirm={handleConfirmChapters}
        />
      )}

      {/* Unified Provider -> Voices Modal */}
      <VoicePickerModal
        open={voicePickerOpen}
        onClose={() => setVoicePickerOpen(false)}
        providers={providers}
        selectedProviderId={options.tts_provider}
        selectedVoiceId={options.voice}
        favoriteVoices={favoriteVoices}
        disabledVoices={disabledVoices}
        onSelect={({ providerId, modelId, voiceId }) => {
          setOptions((prev) => ({
            ...prev,
            tts_provider: providerId,
            tts_model: modelId,
            voice: voiceId,
          }));
        }}
        onToggleFavorite={(k) => void handleToggleFavorite(k)}
        onAddApiProvider={() => setAddApiOpen(true)}
      />

      <ApiProviderModal
        open={addApiOpen}
        onClose={() => setAddApiOpen(false)}
        presets={presets}
        onSaved={(pid, mid) => {
          if (pid) {
            const p = providers.find((item) => item.id === pid);
            setOptions((prev) => ({
              ...prev,
              tts_provider: pid,
              tts_model: mid || prev.tts_model,
              voice: p?.default_voice || prev.voice,
            }));
          }
        }}
      />

      <FileBrowserModal
        open={fileBrowserOpen}
        mode="file"
        acceptExtensions={[".epub", ".pdf", ".txt", ".md", ".markdown", ".srt", ".ass", ".vtt"]}
        onClose={() => setFileBrowserOpen(false)}
        onSelect={(path) => void handleStagePath(path)}
      />

      {/* Mobile Book Settings Drawer */}
      <Modal
        open={mobileSettingsOpen}
        onClose={() => setMobileSettingsOpen(false)}
        title={STRINGS.studio.settingsDrawer}
        maxWidth="max-w-lg"
      >
        {settingsPanelNode}
      </Modal>

      {/* Speakers & Book-Specific Pronunciations Modal */}
      {stagedDraft && (
        <Modal
          open={detailsOpen}
          onClose={() => setDetailsOpen(false)}
          title="Speakers & Book Pronunciations"
          subtitle="Optionally assign distinct character voices or book-specific pronunciation rules."
          maxWidth="max-w-2xl"
        >
          <div className="space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-3">
                <span className="text-sm font-medium">Multi-Speaker Dialogue Mode</span>
                <Switch
                  checked={speakerMode === "multi"}
                  onChange={(v) => setSpeakerMode(v ? "multi" : "single")}
                />
              </div>
              <Button
                size="sm"
                variant="secondary"
                disabled={analyzingBusy !== null}
                onClick={async () => {
                  setAnalyzingBusy("speakers");
                  try {
                    const updated = await api.analyzeDraftSpeakers(stagedDraft.id);
                    const detected = (updated.speaker_analysis?.speakers ?? {}) as Record<
                      string,
                      Record<string, unknown>
                    >;
                    setSpeakers((prev) => ({ ...detected, ...prev }));
                    if (updated.speaker_analysis?.suggest_multi) setSpeakerMode("multi");
                  } finally {
                    setAnalyzingBusy(null);
                  }
                }}
              >
                <Sparkles className="h-3.5 w-3.5" />
                {analyzingBusy === "speakers" ? "Detecting..." : "Detect Speakers"}
              </Button>
            </div>

            {Object.keys(speakers).length > 0 && (
              <div className="divide-y divide-[var(--c-border)] rounded-xl border border-[var(--c-border)]">
                {Object.entries(speakers).map(([sid, info]) => (
                  <div key={sid} className="flex items-center justify-between gap-3 p-2.5 text-xs">
                    <div>
                      <div className="font-medium">{String(info.label ?? sid)}</div>
                      <div className="text-[var(--c-ink-3)]">
                        {String(info.count ?? 0)} lines
                      </div>
                    </div>
                    <Select
                      value={String(info.voice ?? "")}
                      onChange={(e) =>
                        setSpeakers((prev) => ({
                          ...prev,
                          [sid]: { ...info, voice: e.target.value },
                        }))
                      }
                      className="h-8 w-52 text-xs"
                    >
                      <option value="">Default narrator voice</option>
                      {providers.flatMap((p) =>
                        p.voices
                          .filter((v) => !disabledVoices.includes(makeVoiceKey(p.id, v.id)))
                          .map((v) => (
                            <option key={`${p.id}:${v.id}`} value={v.id}>
                              {p.name} · {v.display_name || v.id}
                            </option>
                          ))
                      )}
                    </Select>
                  </div>
                ))}
              </div>
            )}

            <div className="space-y-1.5">
              <label className="text-xs font-medium text-[var(--c-ink-2)]">
                Book-Specific Pronunciations (one per line: word=pronunciation)
              </label>
              <Textarea
                rows={4}
                value={manualOverridesText}
                onChange={(e) => setManualOverridesText(e.target.value)}
                placeholder="Acheron=Ack-uh-ron"
              />
            </div>

            <div className="flex justify-end">
              <Button variant="primary" onClick={() => setDetailsOpen(false)}>
                Done
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}
