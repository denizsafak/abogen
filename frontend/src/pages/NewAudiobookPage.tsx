import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  FileText,
  FolderOpen,
  Plus,
} from "lucide-react";
import { api, type ChapterEntry, type DraftDTO } from "../api/client";
import { FileBrowserModal } from "../components/FileBrowserModal";
import { BookSettingsPanel } from "../components/studio/BookSettingsPanel";
import { BookSpeakersModal } from "../components/studio/BookSpeakersModal";
import { CalibreCatalogTab } from "../components/studio/CalibreCatalogTab";
import { ChapterEditorModal } from "../components/studio/ChapterEditorModal";
import { StagedBookCard } from "../components/studio/StagedBookCard";
import {
  DEFAULT_STUDIO_OPTIONS,
  GLOBAL_STUDIO_OPTION_KEYS,
  PER_BOOK_OVERRIDE_KEYS,
  optionsFromSettings,
  type StudioOptionsState,
} from "../components/studio/studioOptions";
import {
  BookDropzone,
  Button,
  Card,
  Input,
  PageHeader,
  Textarea,
  UnderlineTabs,
} from "../components/ui";
import { VoicePickerModal } from "../components/voices/VoicePickerModal";
import { STRINGS } from "../i18n/strings";
import { prefersReducedMotion } from "../lib/motion";
import {
  invalidateActivity,
  invalidateLibrary,
} from "../lib/queryInvalidation";
import { resolveProviderLanguage } from "../lib/languageSystem";
import { useScrollMemoryKey } from "../lib/scrollMemory";
import { useSettings } from "../lib/settings";
import { getSettingOptions } from "../lib/settingsCore";
import { clearStudioDraft, getStudioSession, updateStudioSession } from "../lib/studioSession";
import { useToast } from "../lib/toast";
import {
  resolveCommitOverrides,
  type SaveDestination,
} from "../lib/workflowUtils";

type IntakeTab = "upload" | "calibre" | "paste";

/**
 * Stacked single-column New Audiobook workspace with unified source intake,
 * StagedBookCard, Chapter Selection & Processed Text Editor modal, and
 * flat BookSettingsPanel directly underneath.
 */
export function NewAudiobookPage() {
  const { draftId } = useParams<{ draftId?: string }>();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();

  const savedSession = useMemo(() => getStudioSession(), []);
  const initialTabParam =
    searchParams.get("source") === "calibre" ? "calibre" : savedSession.intakeTab;
  const [intakeTab, setIntakeTab] = useState<IntakeTab>(initialTabParam);
  useScrollMemoryKey(`new-book:${intakeTab}`);
  const [stagedDraft, setStagedDraft] = useState<DraftDTO | null>(savedSession.stagedDraft);
  const [stagingBusy, setStagingBusy] = useState(false);
  const [submitting, setSubmitting] = useState<"live" | "queue" | null>(null);
  const [destination, setDestination] = useState<SaveDestination>("library");
  const destinationInitializedRef = useRef(false);
  const [creatingLibraryFolder, setCreatingLibraryFolder] = useState(false);

  const [pasteTitle, setPasteTitle] = useState(savedSession.pasteTitle);
  const [pasteText, setPasteText] = useState(savedSession.pasteText);

  const [chapterModalOpen, setChapterModalOpen] = useState(false);
  const [voicePickerOpen, setVoicePickerOpen] = useState(false);
  const [fileBrowserOpen, setFileBrowserOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);

  const [calibreQuery, setCalibreQuery] = useState(savedSession.calibreQuery);
  const [calibreHref, setCalibreHref] = useState<string | undefined>(savedSession.calibreHref);

  // Speakers / Pronunciations modal state for staged draft
  const [speakerMode, setSpeakerMode] = useState("single");
  const [speakers, setSpeakers] = useState<Record<string, Record<string, unknown>>>({});
  const [manualOverridesText, setManualOverridesText] = useState("");
  const [analyzingBusy, setAnalyzingBusy] = useState<string | null>(null);
  const [detailsError, setDetailsError] = useState<string | null>(null);

  const { values: settingValues, setValue: setSetting, setValues: setSettings, schemaByKey } =
    useSettings();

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

  const { data: foldersData } = useQuery({
    queryKey: ["book-folders"],
    queryFn: api.listBookFolders,
    staleTime: 30_000,
  });
  const folders = useMemo(() => foldersData?.folders ?? [], [foldersData]);
  const libraryFolder = folders[0] ?? null;

  useEffect(() => {
    if (!foldersData || destinationInitializedRef.current) return;
    destinationInitializedRef.current = true;
    if (foldersData.folders.length === 0) {
      setDestination("custom");
    }
  }, [foldersData]);

  const calibreConfig =
    ((settingValues.integrations as Record<string, Record<string, unknown>> | undefined)
      ?.calibre_opds ?? {}) as Record<string, unknown>;
  const calibreConfigured = Boolean(String(calibreConfig.base_url ?? "").trim());

  // Per-book options are seeded from the global settings (the shared
  // store) but then diverge intentionally: changing a field here only
  // affects this book/draft, never the global default. Fields the user
  // has not touched yet keep following global default changes live
  // (see the effect below), and the panel's restore button resets a
  // field back to the current global default.
  const defaultOptions = useMemo(
    () => optionsFromSettings(settingValues, schemaByKey),
    [settingValues, schemaByKey]
  );
  const [options, setOptions] = useState<StudioOptionsState>(() => ({
    ...DEFAULT_STUDIO_OPTIONS,
    ...(savedSession.options ?? {}),
  }));
  const [optionsInitialized, setOptionsInitialized] = useState(
    () => savedSession.options !== null || savedSession.optionsCustomized
  );

  useEffect(() => {
    if (
      !optionsInitialized &&
      settingValues &&
      Object.keys(settingValues).length > 0
    ) {
      setOptions(optionsFromSettings(settingValues, schemaByKey));
      setOptionsInitialized(true);
    }
  }, [settingValues, schemaByKey, optionsInitialized]);

  // Fields still holding their previous global default follow the new
  // global default when it changes elsewhere (for example on the
  // Settings page); fields the user customized for this book stay put.
  // The baseline starts from the session-persisted defaults, so changes
  // made while this page was unmounted (e.g. a new default voice set on
  // the Voices page) are reconciled on remount instead of being lost.
  const previousDefaultsRef = useRef<StudioOptionsState>(
    savedSession.optionsBase
      ? { ...DEFAULT_STUDIO_OPTIONS, ...savedSession.optionsBase }
      : defaultOptions,
  );
  useEffect(() => {
    const previous = previousDefaultsRef.current;
    if (previous === defaultOptions) return;
    previousDefaultsRef.current = defaultOptions;
    setOptions((prev) => {
      let changed = false;
      const next = { ...prev };
      (Object.keys(defaultOptions) as Array<keyof StudioOptionsState>).forEach((key) => {
        if (key === "language" || key === "speed" || key === "tts_provider" || key === "tts_model" || key === "voice") {
          if (prev[key] !== defaultOptions[key]) {
            (next as Record<string, unknown>)[key] = defaultOptions[key];
            changed = true;
          }
        } else if (
          prev[key] === previous[key] &&
          prev[key] !== defaultOptions[key]
        ) {
          (next as Record<string, unknown>)[key] = defaultOptions[key];
          changed = true;
        }
      });
      return changed ? next : prev;
    });
  }, [defaultOptions]);

  // Keep New view session state intact across tab navigation. The
  // defaults baseline is persisted alongside the options so untouched
  // fields can be told apart from per-book customizations after remount.
  useEffect(() => {
    updateStudioSession({
      intakeTab,
      stagedDraft,
      pasteTitle,
      pasteText,
      options,
      // Only persist the defaults baseline once the real settings have
      // loaded; before that defaultOptions is the hardcoded fallback
      // and would clobber the baseline restored from localStorage.
      ...(Object.keys(settingValues).length > 0
        ? { optionsBase: defaultOptions }
        : {}),
      calibreQuery,
      calibreHref,
    });
  }, [intakeTab, stagedDraft, pasteTitle, pasteText, options, defaultOptions, settingValues, calibreQuery, calibreHref]);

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
      })
      .catch((err) => {
        if (!cancelled) toastError(err instanceof Error ? err.message : "Failed to load draft");
      });
    return () => {
      cancelled = true;
    };
  }, [draftId]);

  const providers = providersData?.providers ?? [];
  const localProviders = providers.filter(
    (provider) =>
      provider.source !== "api" && provider.kind !== "openai-compatible",
  );
  const hasReadyLocalEngine = localProviders.some((provider) =>
    (provider.variants ?? []).some((variant) => variant.ready),
  );
  const showFirstRunEngineNotice =
    providersData !== undefined && localProviders.length > 0 && !hasReadyLocalEngine;

  const activeProviderMeta = providers.find((p) => p.id === options.tts_provider);
  const activeVoiceMeta = activeProviderMeta?.voices.find((v) => v.id === options.voice);
  const activeVoiceLabel = (
    activeVoiceMeta?.display_name || options.voice
  ).replace(/^(?:profile|speaker):/, "");

  // Fields that are the global setting itself (never a per-book
  // override): written through to the shared settings store.
  const setOption = <K extends keyof StudioOptionsState>(
    key: K,
    value: StudioOptionsState[K]
  ) => {
    updateStudioSession({ optionsCustomized: true });
    setOptions((prev) => ({ ...prev, [key]: value }));
    if (GLOBAL_STUDIO_OPTION_KEYS.has(key)) {
      void setSetting(key, value, { notify: false });
    }
  };

  const resetOption = <K extends keyof StudioOptionsState>(key: K) => {
    const nextValue = defaultOptions[key];
    setOptions((prev) => ({ ...prev, [key]: nextValue }));
    if (GLOBAL_STUDIO_OPTION_KEYS.has(key)) {
      void setSetting(key, nextValue, { notify: false });
    }
  };

  const stageDraftAndOpenChapters = (draft: DraftDTO) => {
    setStagedDraft(draft);
    setSpeakerMode(draft.speaker_mode || "single");
    setSpeakers(draft.speakers ?? {});
    setManualOverridesText("");
  };

  const handleStageFile = async (file: File) => {
    if (stagingBusy) return;
    setStagingBusy(true);
    try {
      const draft = await api.uploadDraft(file);
      stageDraftAndOpenChapters(draft);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to read file");
    } finally {
      setStagingBusy(false);
    }
  };

  const handleStagePath = async (path: string) => {
    if (stagingBusy) return;
    setStagingBusy(true);
    try {
      const draft = await api.createPathDraft(path, options as unknown as Record<string, unknown>);
      stageDraftAndOpenChapters(draft);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to load book");
    } finally {
      setStagingBusy(false);
    }
  };

  const handleStagePastedText = async () => {
    if (!pasteText.trim() || stagingBusy || submitting !== null) return;
    setStagingBusy(true);
    try {
      const draft = await api.createTextDraft(
        pasteText,
        pasteTitle.trim() || "Direct Text",
        options as unknown as Record<string, unknown>
      );
      stageDraftAndOpenChapters(draft);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to stage text");
    } finally {
      setStagingBusy(false);
    }
  };

  const handleConfirmChapters = async (updatedChapters: ChapterEntry[]) => {
    if (!stagedDraft) return;
    const updated = await api.updateDraft(stagedDraft.id, { chapters: updatedChapters });
    setStagedDraft(updated);
  };

  const buildOverridesPayload = (): Record<string, unknown> =>
    resolveCommitOverrides(
      options,
      destination,
      destination === "library" ? (libraryFolder?.path ?? null) : null,
    );

  const handleCreateDefaultFolder = async () => {
    if (creatingLibraryFolder) return;
    setCreatingLibraryFolder(true);
    try {
      const res = await api.createDefaultLibraryFolder();
      await invalidateLibrary(queryClient);
      if (res.folder) {
        setDestination("library");
      }
      success("Created and linked your default Library folder.");
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not create Library folder.");
    } finally {
      setCreatingLibraryFolder(false);
    }
  };

  const handleCommit = async (mode: "live" | "queue") => {
    if (!stagedDraft || submitting !== null) return;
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
      await invalidateActivity(queryClient);
      await invalidateLibrary(queryClient);
      clearStudioDraft();
      setStagedDraft(null);
      setPasteText("");
      setPasteTitle("");

      if (mode === "live") {
        navigate(`/books/${encodeURIComponent(job.id)}/reader`);
      } else {
        success(STRINGS.studio.addedToQueue, {
          action: {
            label: "View Activity",
            onClick: () => window.dispatchEvent(new CustomEvent("abogen:open-activity")),
          },
        });
        if (draftId) navigate("/new", { replace: true });
      }
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to queue audiobook");
    } finally {
      setSubmitting(null);
    }
  };

  const handleRemoveStaged = async () => {
    if (stagedDraft) {
      await api.deleteDraft(stagedDraft.id).catch(() => {});
    }
    clearStudioDraft();
    setStagedDraft(null);
    if (draftId) navigate("/new", { replace: true });
  };

  const detectSpeakers = async () => {
    if (!stagedDraft || analyzingBusy !== null) return;
    setAnalyzingBusy("speakers");
    setDetailsError(null);
    try {
      const updated = await api.analyzeDraftSpeakers(stagedDraft.id);
      const detected = (updated.speaker_analysis?.speakers ?? {}) as Record<
        string,
        Record<string, unknown>
      >;
      setSpeakers((prev) => ({ ...detected, ...prev }));
      if (updated.speaker_analysis?.suggest_multi) setSpeakerMode("multi");
    } catch (err) {
      setDetailsError(
        err instanceof Error ? err.message : "Could not detect speakers.",
      );
    } finally {
      setAnalyzingBusy(null);
    }
  };

  const resetAllOverrides = () => {
    setOptions((prev) => {
      const next = { ...prev };
      for (const key of PER_BOOK_OVERRIDE_KEYS) {
        (next as Record<string, unknown>)[key] = defaultOptions[key];
      }
      return next;
    });
  };

  const saveModeSchema = schemaByKey.get("save_mode");
  const saveLocationOptions = useMemo(() => {
    const schemaOptions = saveModeSchema
      ? getSettingOptions(saveModeSchema)
      : [
          { value: "save_next_to_input", label: "Save next to input file" },
          { value: "save_to_desktop", label: "Save to Desktop" },
          { value: "choose_output_folder", label: "Choose output folder" },
        ];
    return [
      {
        value: "library",
        label: libraryFolder
          ? `Save to Library (${libraryFolder.name})`
          : "Save to Library",
      },
      ...schemaOptions,
    ];
  }, [saveModeSchema, libraryFolder]);

  const saveLocationValue = destination === "library" ? "library" : options.save_mode;

  const handleSaveLocationChange = (nextValue: string) => {
    if (nextValue === "library") {
      setDestination("library");
    } else {
      setDestination("custom");
      setOption("save_mode", nextValue);
    }
  };

  const speakerSummary = useMemo(() => {
    const speakerCount = Object.keys(speakers).filter((name) => name.trim()).length;
    const ruleCount = manualOverridesText
      .split("\n")
      .map((line) => line.trim())
      .filter((line) => {
        const idx = line.indexOf("=");
        return idx > 0 && idx < line.length - 1;
      }).length;
    const parts: string[] = [];
    if (speakerMode === "multi") {
      parts.push(
        speakerCount > 0
          ? `Multi-speaker · ${speakerCount} ${speakerCount === 1 ? "voice" : "voices"}`
          : "Multi-speaker",
      );
    } else if (speakerCount > 0) {
      parts.push(`${speakerCount} ${speakerCount === 1 ? "character" : "characters"}`);
    }
    if (ruleCount > 0) {
      parts.push(`${ruleCount} word ${ruleCount === 1 ? "rule" : "rules"}`);
    }
    return parts.length > 0 ? parts.join(" · ") : "Single narrator";
  }, [speakerMode, speakers, manualOverridesText]);

  const settingsPanelNode = (
    <BookSettingsPanel
      options={options}
      defaults={defaultOptions}
      providers={providers}
      mode="full"
      hideSaveLocation={Boolean(stagedDraft)}
      onChange={setOption}
      onResetField={resetOption}
      onResetAllOverrides={resetAllOverrides}
      onOpenVoicePicker={() => setVoicePickerOpen(true)}
    />
  );

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <PageHeader
        title="Create Audiobook"
        subtitle="Add a book or paste text, configure your voice and output, and create an audiobook."
      />

      {showFirstRunEngineNotice && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-4 py-3">
          <div className="min-w-0 space-y-0.5">
            <div className="text-[13px] font-medium text-[var(--c-ink)]">
              Install a voice to get started
            </div>
            <p className="text-xs leading-relaxed text-[var(--c-ink-2)]">
              Start with Kokoro (~180 MB). It runs on any computer and includes 54 narrators.
            </p>
          </div>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => navigate("/models")}
          >
            Browse voices & models
          </Button>
        </div>
      )}

      {/* Focused Single-Column Workspace */}
      <div className="space-y-8">
        <div className="space-y-4">
          {stagedDraft ? (
            <StagedBookCard
              draft={stagedDraft}
              activeVoiceLabel={activeVoiceLabel}
              voiceId={options.voice}
              voiceLanguage={activeVoiceMeta?.language || options.language}
              voiceLanguageLabel={activeVoiceMeta?.language_label}
              speed={options.speed}
              submitting={submitting}
              saveLocationValue={saveLocationValue}
              saveLocationOptions={saveLocationOptions}
              onSaveLocationChange={handleSaveLocationChange}
              libraryFolder={libraryFolder}
              outputFolder={options.output_folder}
              onOutputFolderChange={(nextPath) => setOption("output_folder", nextPath)}
              speakerSummary={speakerSummary}
              onCreateDefaultFolder={handleCreateDefaultFolder}
              creatingFolder={creatingLibraryFolder}
              onStartLive={() => void handleCommit("live")}
              onAddToQueue={() => void handleCommit("queue")}
              onOpenChapters={() => setChapterModalOpen(true)}
              onOpenVoicePicker={() => setVoicePickerOpen(true)}
              onOpenSpeakersAndDetails={() => {
                setDetailsError(null);
                setDetailsOpen(true);
              }}
              onOpenSettingsDrawer={() => {
                document.getElementById("book-settings-section")?.scrollIntoView({
                  behavior: prefersReducedMotion() ? "auto" : "smooth",
                });
              }}
              onRemove={() => void handleRemoveStaged()}
              onDraftUpdated={setStagedDraft}
            />
          ) : (
            <Card className="overflow-hidden">
              {/* Source Intake Header Bar */}
              <div className="border-b border-[var(--c-border)] bg-[var(--c-canvas)]/45 px-5 pt-2">
                <UnderlineTabs
                  ariaLabel="Book source"
                  bordered={false}
                  value={intakeTab}
                  onChange={(v) => setIntakeTab(v as IntakeTab)}
                  options={[
                    { value: "upload", label: STRINGS.studio.tabUpload },
                    { value: "calibre", label: STRINGS.studio.tabCalibre },
                    { value: "paste", label: STRINGS.studio.tabPaste },
                  ]}
                />
              </div>

              <div className="p-5">
                {intakeTab === "upload" && (
                  <BookDropzone
                    headingId="studio-upload-heading"
                    title={STRINGS.studio.dropTitle}
                    subtitle="Drop a file here, or choose a file from your computer to review chapters and create an audiobook."
                    accept=".epub,.pdf,.txt,.md,.markdown,.srt,.ass,.vtt"
                    busy={stagingBusy}
                    busyTitle="Analyzing chapters and text..."
                    busyLabel="Analyzing..."
                    primaryLabel={STRINGS.studio.chooseFile}
                    shimmer
                    icon={<FileText className="h-5 w-5" aria-hidden="true" />}
                    onFiles={(files) => {
                      const file = files[0];
                      if (file) void handleStageFile(file);
                    }}
                    secondaryAction={
                      caps?.local_machine || (caps?.fs_roots.length ?? 0) > 0 ? (
                        <Button
                          variant="secondary"
                          disabled={stagingBusy}
                          className="min-h-11 sm:min-h-0"
                          onClick={() => setFileBrowserOpen(true)}
                        >
                          <FolderOpen className="h-4 w-4" aria-hidden="true" />
                          {STRINGS.studio.browseFolders}
                        </Button>
                      ) : undefined
                    }
                  />
                )}

                {intakeTab === "calibre" && (
                  <CalibreCatalogTab
                    calibreConfigured={calibreConfigured}
                    calibreQuery={calibreQuery}
                    calibreHref={calibreHref}
                    onQueryChange={setCalibreQuery}
                    onHrefChange={setCalibreHref}
                    onStageDraft={stageDraftAndOpenChapters}
                  />
                )}

                {intakeTab === "paste" && (
                  <div className="space-y-3.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <Input
                        value={pasteTitle}
                        onChange={(e) => setPasteTitle(e.target.value)}
                        placeholder={STRINGS.studio.pasteTitlePlaceholder}
                        aria-label="Book or article title"
                        className="max-w-xs"
                      />
                      <div className="flex gap-1.5">
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={stagingBusy || submitting !== null}
                          className="min-h-11 sm:min-h-0"
                          onClick={() =>
                            setPasteText((prev) =>
                              prev ? `${prev.trimEnd()}\n<<VOICE:${options.voice}>>\n` : `<<VOICE:${options.voice}>>\n`
                            )
                          }
                        >
                          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                          Switch voice here
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={stagingBusy || submitting !== null}
                          className="min-h-11 sm:min-h-0"
                          onClick={() =>
                            setPasteText((prev) =>
                              prev
                                ? `${prev.trimEnd()}\n<<CHAPTER_MARKER:New Chapter>>\n`
                                : "<<CHAPTER_MARKER:New Chapter>>\n"
                            )
                          }
                        >
                          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
                          Insert chapter break
                        </Button>
                      </div>
                    </div>
                    <Textarea
                      rows={10}
                      value={pasteText}
                      onChange={(e) => setPasteText(e.target.value)}
                      placeholder={STRINGS.studio.pasteTextPlaceholder}
                      aria-label="Book text"
                    />
                    <div className="flex flex-wrap items-center justify-end gap-2">
                      <Button
                        variant="accent"
                        disabled={stagingBusy || submitting !== null || !pasteText.trim()}
                        aria-busy={stagingBusy || undefined}
                        className="min-h-11 sm:min-h-0"
                        onClick={() => void handleStagePastedText()}
                      >
                        {stagingBusy ? "Staging..." : STRINGS.studio.stageText}
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            </Card>
          )}
        </div>

        {/* Settings Panel Stacked Directly Underneath */}
        <div id="book-settings-section">{settingsPanelNode}</div>
      </div>

      {/* Automatic Chapter Selection & Processed Text Editor Modal */}
      {stagedDraft && (
        <ChapterEditorModal
          open={chapterModalOpen}
          draftId={stagedDraft.id}
          initialChapters={stagedDraft.chapters}
          speed={options.speed}
          onClose={() => setChapterModalOpen(false)}
          onConfirm={handleConfirmChapters}
        />
      )}

      {/* Unified Provider -> Voices Modal */}
      <VoicePickerModal
        open={voicePickerOpen}
        onClose={() => setVoicePickerOpen(false)}
        selectedProviderId={options.tts_provider}
        selectedVoiceId={options.voice}
        onSelect={({ providerId, modelId, voiceId }) => {
          const nextProvider = providers.find((provider) => provider.id === providerId);
          const nextLanguage = resolveProviderLanguage(
            nextProvider,
            options.language,
            schemaByKey.get("language")?.option_labels ?? {},
          );
          setOptions((prev) => ({
            ...prev,
            tts_provider: providerId,
            tts_model: modelId,
            voice: voiceId,
            language: nextLanguage,
          }));
          // The narrator selection is one stored value, shared with the
          // Voices page, Settings, the Reader and the backend.
          void setSettings(
            {
              tts_provider: providerId,
              tts_model: modelId,
              voice: voiceId,
              language: nextLanguage,
            },
            { notifyTitle: "Narrator Voice updated" },
          );
        }}
      />

      <FileBrowserModal
        open={fileBrowserOpen}
        mode="file"
        acceptExtensions={[".epub", ".pdf", ".txt", ".md", ".markdown", ".srt", ".ass", ".vtt"]}
        onClose={() => setFileBrowserOpen(false)}
        onSelect={(path) => void handleStagePath(path)}
      />

      {/* Speakers & Book-Specific Pronunciations Modal */}
      {stagedDraft && (
        <BookSpeakersModal
          open={detailsOpen}
          onClose={() => setDetailsOpen(false)}
          speakerMode={speakerMode}
          onSpeakerModeChange={setSpeakerMode}
          speakers={speakers}
          onSpeakersChange={setSpeakers}
          providers={providers}
          manualOverridesText={manualOverridesText}
          onManualOverridesTextChange={setManualOverridesText}
          analyzingBusy={analyzingBusy}
          detailsError={detailsError}
          onDetectSpeakers={() => void detectSpeakers()}
        />
      )}
    </div>
  );
}
