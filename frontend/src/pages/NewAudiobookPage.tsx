import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  BookOpen,
  ChevronRight,
  Download,
  FileText,
  FolderOpen,
  Plus,
  Search,
  Sparkles,
  Upload,
} from "lucide-react";
import { api, type ChapterEntry, type DraftDTO } from "../api/client";
import { FileBrowserModal } from "../components/FileBrowserModal";
import { useModelSetup } from "../components/models/ModelSetupProvider";
import {
  BookSettingsPanel,
  type StudioOptionsState,
} from "../components/studio/BookSettingsPanel";
import { ChapterEditorModal } from "../components/studio/ChapterEditorModal";
import { StagedBookCard } from "../components/studio/StagedBookCard";
import {
  Alert,
  Badge,
  Button,
  ButtonLink,
  EmptyState,
  Input,
  LoadingState,
  Modal,
  ModalFooter,
  Select,
  Switch,
  Textarea,
  UnderlineTabs,
  cn,
} from "../components/ui";
import { VoicePickerModal } from "../components/voices/VoicePickerModal";
import { STRINGS } from "../i18n/strings";
import { prefersReducedMotion } from "../lib/motion";
import {
  invalidateActivity,
  invalidateLibrary,
  invalidateProviders,
} from "../lib/queryInvalidation";
import { useScrollMemoryKey } from "../lib/scrollMemory";
import { useSettings } from "../lib/settings";
import { clearStudioDraft, getStudioSession, updateStudioSession } from "../lib/studioSession";
import { useToast } from "../lib/toast";

type IntakeTab = "upload" | "calibre" | "paste";

interface OpdsEntry {
  id?: string;
  title?: string;
  authors?: string[];
  summary?: string;
  acquisition_links?: { href: string; type?: string; title?: string }[];
  links?: { href: string; rel?: string; title?: string }[];
}

interface CalibreLocation {
  href?: string;
  query: string;
  title: string;
}

const DEFAULT_STUDIO_OPTIONS: StudioOptionsState = {
  tts_provider: "kokoro",
  tts_model: "kokoro-82m",
  voice: "af_heart",
  language: "en-US",
  speed: 1.0,
  supertonic_total_steps: 8,
  output_format: "m4b",
  silence_between_chapters: 2.0,
  generate_epub3: false,
  save_chapters_separately: false,
  merge_chapters_at_end: true,
  separate_chapters_format: "wav",
  subtitle_mode: "Sentence + Comma",
  subtitle_format: "ass_centered_narrow",
  replace_single_newlines: true,
  use_spacy_segmentation: true,
  word_substitutions_enabled: false,
  save_mode: "save_next_to_input",
  output_folder: "",
};

/**
 * Seed per-book options from the shared settings store. Fallbacks come
 * from the schema registry defaults (via `schemaByKey`) so this page can
 * never disagree with Settings about a default. The narrator voice,
 * language and speech speed are the global settings themselves: edits
 * here write through the shared store (see `setOption`), so the Voices
 * page, Settings and the Reader show the same values immediately.
 * Every other field is a per-book override seeded from the global value.
 */
function optionsFromSettings(
  settings?: Record<string, unknown>,
  schemaByKey?: Map<string, { default: unknown }>
): StudioOptionsState {
  if (!settings) return DEFAULT_STUDIO_OPTIONS;
  const schemaDefault = (key: string): unknown => schemaByKey?.get(key)?.default;
  const pick = <T,>(value: T | undefined, schemaKey: string, fallback: T): T =>
    value !== undefined ? value : ((schemaDefault(schemaKey) ?? fallback) as T);
  return {
    tts_provider:
      typeof settings.tts_provider === "string" && settings.tts_provider
        ? settings.tts_provider
        : DEFAULT_STUDIO_OPTIONS.tts_provider,
    tts_model:
      typeof settings.tts_model === "string"
        ? settings.tts_model
        : DEFAULT_STUDIO_OPTIONS.tts_model,
    voice:
      typeof settings.voice === "string" && settings.voice
        ? settings.voice
        : DEFAULT_STUDIO_OPTIONS.voice,
    language:
      typeof settings.language === "string" && settings.language
        ? settings.language
        : pick(undefined, "language", DEFAULT_STUDIO_OPTIONS.language),
    speed: pick(
      typeof settings.speed === "number" ? settings.speed : undefined,
      "speed",
      DEFAULT_STUDIO_OPTIONS.speed
    ),
    supertonic_total_steps: pick(
      typeof settings.supertonic_total_steps === "number"
        ? settings.supertonic_total_steps
        : undefined,
      "supertonic_total_steps",
      DEFAULT_STUDIO_OPTIONS.supertonic_total_steps
    ),
    output_format:
      typeof settings.output_format === "string" && settings.output_format
        ? settings.output_format
        : pick(undefined, "output_format", DEFAULT_STUDIO_OPTIONS.output_format),
    silence_between_chapters: pick(
      typeof settings.silence_between_chapters === "number"
        ? settings.silence_between_chapters
        : undefined,
      "silence_between_chapters",
      DEFAULT_STUDIO_OPTIONS.silence_between_chapters
    ),
    generate_epub3: pick(
      typeof settings.generate_epub3 === "boolean" ? settings.generate_epub3 : undefined,
      "generate_epub3",
      DEFAULT_STUDIO_OPTIONS.generate_epub3
    ),
    save_chapters_separately: pick(
      typeof settings.save_chapters_separately === "boolean"
        ? settings.save_chapters_separately
        : undefined,
      "save_chapters_separately",
      DEFAULT_STUDIO_OPTIONS.save_chapters_separately
    ),
    merge_chapters_at_end: pick(
      typeof settings.merge_chapters_at_end === "boolean"
        ? settings.merge_chapters_at_end
        : undefined,
      "merge_chapters_at_end",
      DEFAULT_STUDIO_OPTIONS.merge_chapters_at_end
    ),
    separate_chapters_format: pick(
      typeof settings.separate_chapters_format === "string" && settings.separate_chapters_format
        ? settings.separate_chapters_format
        : undefined,
      "separate_chapters_format",
      DEFAULT_STUDIO_OPTIONS.separate_chapters_format
    ),
    subtitle_mode:
      typeof settings.subtitle_mode === "string" && settings.subtitle_mode
        ? settings.subtitle_mode
        : pick(undefined, "subtitle_mode", DEFAULT_STUDIO_OPTIONS.subtitle_mode),
    subtitle_format:
      typeof settings.subtitle_format === "string" && settings.subtitle_format
        ? settings.subtitle_format
        : pick(undefined, "subtitle_format", DEFAULT_STUDIO_OPTIONS.subtitle_format),
    replace_single_newlines: pick(
      typeof settings.replace_single_newlines === "boolean"
        ? settings.replace_single_newlines
        : undefined,
      "replace_single_newlines",
      DEFAULT_STUDIO_OPTIONS.replace_single_newlines
    ),
    use_spacy_segmentation: pick(
      typeof settings.use_spacy_segmentation === "boolean"
        ? settings.use_spacy_segmentation
        : undefined,
      "use_spacy_segmentation",
      DEFAULT_STUDIO_OPTIONS.use_spacy_segmentation
    ),
    word_substitutions_enabled: pick(
      typeof settings.word_substitutions_enabled === "boolean"
        ? settings.word_substitutions_enabled
        : undefined,
      "word_substitutions_enabled",
      DEFAULT_STUDIO_OPTIONS.word_substitutions_enabled
    ),
    save_mode:
      typeof settings.save_mode === "string" && settings.save_mode
        ? settings.save_mode
        : pick(undefined, "save_mode", DEFAULT_STUDIO_OPTIONS.save_mode),
    output_folder:
      typeof settings.output_folder === "string"
        ? settings.output_folder
        : pick(undefined, "output_folder", DEFAULT_STUDIO_OPTIONS.output_folder),
  };
}

/**
 * Stacked single-column New Audiobook workspace with unified source intake,
 * StagedBookCard, Chapter Selection & Processed Text Editor modal, and
 * flat BookSettingsPanel directly underneath.
 */
export function NewAudiobookPage() {
  const { draftId } = useParams<{ draftId?: string }>();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const { openEngineSetup } = useModelSetup();
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const savedSession = useMemo(() => getStudioSession(), []);
  const initialTabParam =
    searchParams.get("source") === "calibre" ? "calibre" : savedSession.intakeTab;
  const [intakeTab, setIntakeTab] = useState<IntakeTab>(initialTabParam);
  useScrollMemoryKey(`new-book:${intakeTab}`);
  const [dragOver, setDragOver] = useState(false);
  const [stagedDraft, setStagedDraft] = useState<DraftDTO | null>(savedSession.stagedDraft);
  const [stagingBusy, setStagingBusy] = useState(false);
  const [submitting, setSubmitting] = useState<"listen" | "live" | "queue" | null>(null);

  const [pasteTitle, setPasteTitle] = useState(savedSession.pasteTitle);
  const [pasteText, setPasteText] = useState(savedSession.pasteText);

  const [chapterModalOpen, setChapterModalOpen] = useState(false);
  const [voicePickerOpen, setVoicePickerOpen] = useState(false);
  const [fileBrowserOpen, setFileBrowserOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);

  // Calibre state. The search box edits a draft; only submitting promotes
  // it to `calibreQuery` (the query key), so typing never refetches.
  const [calibreQuery, setCalibreQuery] = useState(savedSession.calibreQuery);
  const [calibreQueryDraft, setCalibreQueryDraft] = useState(savedSession.calibreQuery);
  const [calibreHref, setCalibreHref] = useState<string | undefined>(savedSession.calibreHref);
  const [calibreHistory, setCalibreHistory] = useState<CalibreLocation[]>([]);
  const [importingCalibreHref, setImportingCalibreHref] = useState<string | null>(null);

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

  // The feed endpoint answers 400 until a Calibre OPDS base URL is saved,
  // so never call it unconfigured: opening this tab (or refocusing the
  // window) must not produce repeated failed requests in the console.
  const calibreConfig =
    ((settingValues.integrations as Record<string, Record<string, unknown>> | undefined)
      ?.calibre_opds ?? {}) as Record<string, unknown>;
  const calibreConfigured = Boolean(String(calibreConfig.base_url ?? "").trim());

  const {
    data: calibreData,
    isLoading: calibreLoading,
    error: calibreError,
    refetch: refetchCalibre,
  } = useQuery({
    queryKey: ["calibre-feed", calibreHref ?? "", calibreQuery.trim()],
    queryFn: () =>
      api.getCalibreFeed({
        href: calibreHref,
        q: calibreQuery.trim() || undefined,
      }),
    enabled: intakeTab === "calibre" && !stagedDraft && calibreConfigured,
    retry: false,
    staleTime: 30_000,
    refetchOnWindowFocus: false,
    // Keep the previous page of results on screen while the next one
    // loads instead of flashing back to the loading placeholder.
    placeholderData: keepPreviousData,
  });

  const calibreFeed = (calibreData?.feed ?? {}) as {
    title?: string;
    entries?: OpdsEntry[];
  };
  const calibreEntries = calibreFeed.entries ?? [];
  const calibreAtRoot = !calibreHref && !calibreQuery.trim();
  const calibreCurrentLabel = calibreQuery.trim()
    ? `Search: "${calibreQuery.trim()}"`
    : calibreHref
      ? calibreFeed.title || "Catalog results"
      : "Calibre Library";

  const handleCalibreSearch = () => {
    setCalibreHistory([]);
    setCalibreHref(undefined);
    setCalibreQuery(calibreQueryDraft.trim());
  };

  const openCalibreHref = (href: string) => {
    setCalibreHistory((previous) => [
      ...previous,
      {
        href: calibreHref,
        query: calibreQuery,
        title: calibreFeed.title || "Calibre Library",
      },
    ]);
    setCalibreHref(href);
    setCalibreQuery("");
    setCalibreQueryDraft("");
  };

  const goCalibreRoot = () => {
    setCalibreHistory([]);
    setCalibreHref(undefined);
    setCalibreQuery("");
    setCalibreQueryDraft("");
  };

  const goCalibreBack = () => {
    if (calibreHistory.length === 0) {
      goCalibreRoot();
      return;
    }
    const previous = calibreHistory[calibreHistory.length - 1];
    setCalibreHistory((history) => history.slice(0, -1));
    setCalibreHref(previous.href);
    setCalibreQuery(previous.query);
    setCalibreQueryDraft(previous.query);
  };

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
        if (!d.is_subtitle && !d.is_timestamp_text && d.chapters.length > 0) {
          setChapterModalOpen(true);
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
  const favoriteVoices = providersData?.favorite_voices ?? [];

  const activeProviderMeta = providers.find((p) => p.id === options.tts_provider);
  const activeVoiceMeta = activeProviderMeta?.voices.find((v) => v.id === options.voice);
  const activeVoiceLabel = activeVoiceMeta?.display_name || options.voice;

  // Fields that are the global setting itself (never a per-book
  // override): the narrator selection pieces are written by the voice
  // picker below; language and speed write through here.
  const GLOBAL_OPTION_KEYS = new Set(["language", "speed", "tts_model"]);

  const setOption = <K extends keyof StudioOptionsState>(
    key: K,
    value: StudioOptionsState[K]
  ) => {
    updateStudioSession({ optionsCustomized: true });
    setOptions((prev) => ({ ...prev, [key]: value }));
    if (GLOBAL_OPTION_KEYS.has(key)) {
      void setSetting(key, value, { notify: false });
    }
  };

  const resetOption = <K extends keyof StudioOptionsState>(key: K) => {
    const nextValue = defaultOptions[key];
    setOptions((prev) => ({ ...prev, [key]: nextValue }));
    if (GLOBAL_OPTION_KEYS.has(key)) {
      void setSetting(key, nextValue, { notify: false });
    }
  };

  const stageDraftAndOpenChapters = (draft: DraftDTO) => {
    setStagedDraft(draft);
    setSpeakerMode(draft.speaker_mode || "single");
    setSpeakers(draft.speakers ?? {});
    setManualOverridesText("");
    if (!draft.is_subtitle && !draft.is_timestamp_text && draft.chapters.length > 0) {
      setChapterModalOpen(true);
    }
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

  const handlePickFile = () => {
    fileInputRef.current?.click();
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

  const buildOverridesPayload = (): Record<string, unknown> => ({
    ...options,
    output_folder:
      options.save_mode === "choose_output_folder" && options.output_folder
        ? options.output_folder
        : null,
  });

  const handleListenOnly = async () => {
    if (!stagedDraft || submitting !== null) return;
    setSubmitting("listen");
    try {
      const enabled = stagedDraft.chapters.filter((c) => c.enabled);
      const sourceChapters = enabled.length > 0 ? enabled : stagedDraft.chapters;
      const title = String(
        stagedDraft.metadata_tags?.title ||
          stagedDraft.original_filename.replace(/\.[^.]+$/, "") ||
          "Listen Only"
      );
      const author = String(
        stagedDraft.metadata_tags?.artist ||
          stagedDraft.metadata_tags?.album_artist ||
          ""
      );
      const session = await api.createListenOnlySession({
        title,
        author,
        chapters: sourceChapters.map((c, idx) => ({
          title: c.title || `Chapter ${idx + 1}`,
          text: c.text,
        })),
        tts_provider: options.tts_provider,
        tts_model: options.tts_model,
        voice: options.voice,
        language: options.language,
        speed: options.speed,
        supertonic_total_steps: options.supertonic_total_steps,
        auto_start: true,
      });
      await api.deleteDraft(stagedDraft.id).catch(() => {});
      clearStudioDraft();
      setStagedDraft(null);
      navigate(`/listen/${encodeURIComponent(session.session_id)}`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to start Listen Only");
    } finally {
      setSubmitting(null);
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
        if (draftId) navigate("/", { replace: true });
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
    if (draftId) navigate("/", { replace: true });
  };

  const handleToggleFavorite = async (voiceKey: string) => {
    const next = favoriteVoices.includes(voiceKey)
      ? favoriteVoices.filter((k) => k !== voiceKey)
      : [...favoriteVoices, voiceKey];
    // Silent store write: the star toggle itself is the feedback.
    await setSetting("favorite_voices", next, { notify: false });
    await invalidateProviders(queryClient);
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

  const settingsPanelNode = (
    <BookSettingsPanel
      options={options}
      defaults={defaultOptions}
      providers={providers}
      onChange={setOption}
      onResetField={resetOption}
      onOpenVoicePicker={() => setVoicePickerOpen(true)}
    />
  );

  return (
    <div className="mx-auto max-w-3xl space-y-6 animate-fade-up">
      {/* Header */}
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-[var(--c-ink)]">
          {STRINGS.studio.title}
        </h1>
        <p className="text-sm text-[var(--c-ink-2)]">{STRINGS.studio.subtitle}</p>
      </div>

      {showFirstRunEngineNotice && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--c-border)] px-4 py-3">
          <div className="min-w-0 space-y-0.5">
            <div className="text-[12.5px] font-medium text-[var(--c-ink)]">
              No voice engine is installed yet
            </div>
            <p className="text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
              Start with Kokoro 82M (about 420 MB). It runs on a CPU, includes 54
              voices, and takes a minute to set up.
            </p>
          </div>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => openEngineSetup("kokoro")}
          >
            Choose an engine
          </Button>
        </div>
      )}

      {/* Focused Single-Column Workspace */}
      <div className="space-y-6">
        <div className="space-y-4">
          {stagedDraft ? (
            <StagedBookCard
              draft={stagedDraft}
              activeVoiceLabel={activeVoiceLabel}
              speed={options.speed}
              submitting={submitting}
              onListenOnly={() => void handleListenOnly()}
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
            <section className="space-y-4">
              {/* Source Intake Underline Tabs */}
              <UnderlineTabs
                ariaLabel="Book source"
                value={intakeTab}
                onChange={(v) => setIntakeTab(v as IntakeTab)}
                options={[
                  { value: "upload", label: STRINGS.studio.tabUpload },
                  { value: "calibre", label: STRINGS.studio.tabCalibre },
                  { value: "paste", label: STRINGS.studio.tabPaste },
                ]}
              />

              {intakeTab === "upload" && (
                <div
                  role="group"
                  aria-labelledby="studio-upload-heading"
                  aria-busy={stagingBusy || undefined}
                  onDragOver={(e) => {
                    e.preventDefault();
                    if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
                    setDragOver(true);
                  }}
                  onDragLeave={(e) => {
                    // Only clear when the pointer truly leaves the box, not
                    // when it moves onto a child element.
                    if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragOver(false);
                  }}
                  onDrop={(e) => {
                    e.preventDefault();
                    setDragOver(false);
                    if (stagingBusy) return;
                    const file = e.dataTransfer.files?.[0];
                    if (file) void handleStageFile(file);
                  }}
                  className={cn(
                    "abogen-shimmer-layer group flex flex-col items-center justify-center rounded-lg border border-dashed bg-[var(--c-surface)] px-6 py-12 text-center transition-colors duration-[var(--duration-normal)] motion-reduce:transition-none",
                    dragOver
                      ? "border-[var(--c-accent)] bg-[var(--c-accent-soft)]/40"
                      : "border-[var(--c-border-strong)] hover:border-[var(--c-ink-3)] hover:bg-[var(--c-hover)]"
                  )}
                >
                  <span className="abogen-shimmer-sweep" aria-hidden="true" />
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".epub,.pdf,.txt,.md,.markdown,.srt,.ass,.vtt"
                    className="hidden"
                    disabled={stagingBusy}
                    onChange={(e) => {
                      const file = e.target.files?.[0];
                      if (file) void handleStageFile(file);
                      e.target.value = "";
                    }}
                  />
                  <div
                    className={cn(
                      "mb-4 flex h-12 w-12 items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-accent-soft)] text-[var(--c-accent)]",
                      dragOver && "bg-[var(--c-accent)] text-white"
                    )}
                  >
                    {stagingBusy ? (
                      <Sparkles className="h-5 w-5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                    ) : (
                      <Upload className="h-5 w-5" aria-hidden="true" />
                    )}
                  </div>
                  <h2
                    id="studio-upload-heading"
                    className="text-[15px] font-semibold text-[var(--c-ink)]"
                  >
                    {stagingBusy ? "Analyzing chapters and text..." : STRINGS.studio.dropTitle}
                  </h2>
                  <p className="mt-1.5 max-w-md text-[13px] leading-relaxed text-[var(--c-ink-2)]">
                    Drop a file here, or choose a file from your computer. Chapters
                    open for review before anything starts.
                  </p>
                  <div className="mt-5 flex flex-wrap items-center justify-center gap-2.5">
                    <Button
                      variant="accent"
                      disabled={stagingBusy}
                      className="min-h-11 sm:min-h-0"
                      onClick={() => void handlePickFile()}
                    >
                      <FileText className="h-4 w-4" aria-hidden="true" />
                      {stagingBusy ? "Analyzing..." : STRINGS.studio.chooseFile}
                    </Button>
                    {(caps?.local_machine || (caps?.fs_roots.length ?? 0) > 0) && (
                      <Button
                        variant="secondary"
                        disabled={stagingBusy}
                        className="min-h-11 sm:min-h-0"
                        onClick={() => setFileBrowserOpen(true)}
                      >
                        <FolderOpen className="h-4 w-4" aria-hidden="true" />
                        {STRINGS.studio.browseFolders}
                      </Button>
                    )}
                  </div>
                </div>
              )}

              {intakeTab === "calibre" && (
                <div className="space-y-4" aria-busy={calibreLoading || undefined}>
                  <form
                    className="flex flex-wrap gap-2"
                    onSubmit={(e) => {
                      e.preventDefault();
                      handleCalibreSearch();
                    }}
                  >
                    <Input
                      value={calibreQueryDraft}
                      onChange={(e) => setCalibreQueryDraft(e.target.value)}
                      placeholder="Search Calibre books or authors..."
                      aria-label="Search Calibre books or authors"
                      className="min-w-40 flex-1"
                    />
                    <Button
                      type="submit"
                      variant="primary"
                      size="sm"
                      disabled={!calibreConfigured}
                      className="min-h-11 sm:min-h-0"
                    >
                      <Search className="h-3.5 w-3.5" aria-hidden="true" />
                      Search
                    </Button>
                  </form>

                  {calibreConfigured && !calibreAtRoot && (
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <Button
                        size="sm"
                        variant="ghost"
                        className="min-h-11 sm:min-h-0"
                        onClick={goCalibreBack}
                      >
                        <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                        Back
                      </Button>
                      <nav aria-label="Calibre feed path" className="min-w-0">
                        <ol className="flex flex-wrap items-center gap-1 text-xs text-[var(--c-ink-3)]">
                          <li>
                            <button
                              type="button"
                              onClick={goCalibreRoot}
                              className="min-h-11 cursor-pointer rounded-md px-1.5 hover:text-[var(--c-ink)] ds-focus sm:min-h-0"
                            >
                              Calibre Library
                            </button>
                          </li>
                          <li className="flex min-w-0 items-center gap-1">
                            <ChevronRight className="h-3 w-3 shrink-0" aria-hidden="true" />
                            <span
                              aria-current="page"
                              className="max-w-64 truncate font-medium text-[var(--c-ink)]"
                            >
                              {calibreCurrentLabel}
                            </span>
                          </li>
                        </ol>
                      </nav>
                    </div>
                  )}

                  {!calibreConfigured ? (
                    // No request is fired in this state (the query stays
                    // disabled), so an unconfigured install never logs 400s.
                    <EmptyState
                      icon={<BookOpen className="h-5 w-5" />}
                      title="Calibre OPDS not connected"
                      description="Configure your Calibre OPDS server URL in Settings."
                      action={
                        <ButtonLink to="/settings/folders" size="sm" variant="secondary">
                          Open Settings
                        </ButtonLink>
                      }
                    />
                  ) : calibreError ? (
                    <Alert
                      tone="danger"
                      title="Calibre catalog could not be loaded"
                      action={
                        <div className="flex flex-wrap gap-2">
                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={() => void refetchCalibre()}
                          >
                            Try again
                          </Button>
                          <ButtonLink to="/settings/folders" size="sm" variant="ghost">
                            Open Settings
                          </ButtonLink>
                        </div>
                      }
                    >
                      {calibreError instanceof Error
                        ? calibreError.message
                        : "Check the OPDS URL and credentials in Settings, then try again."}
                    </Alert>
                  ) : calibreLoading && !calibreData ? (
                    <LoadingState label="Loading Calibre catalog..." />
                  ) : calibreEntries.length === 0 ? (
                    <EmptyState
                      icon={<BookOpen className="h-5 w-5" />}
                      title="No Calibre books found"
                      description={
                        calibreQuery.trim()
                          ? `No books matched "${calibreQuery.trim()}". Try another search or go back to the catalog.`
                          : "This catalog did not return any books to stage."
                      }
                      action={
                        !calibreAtRoot ? (
                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={goCalibreBack}
                          >
                            Go back
                          </Button>
                        ) : undefined
                      }
                    />
                  ) : (
                    <div
                      className={cn(
                        "grid grid-cols-1 gap-2.5 sm:grid-cols-2",
                        calibreLoading && "opacity-60",
                      )}
                    >
                      {calibreEntries.map((entry, idx) => {
                        const dl = entry.acquisition_links?.[0];
                        const navLink = entry.links?.find(
                          (link) =>
                            link.href &&
                            !String(link.rel ?? "")
                              .toLowerCase()
                              .includes("acquisition"),
                        );
                        return (
                          <div
                            key={entry.id ?? idx}
                            className="flex flex-col justify-between gap-2.5 rounded-lg border border-[var(--c-border)] bg-[var(--c-canvas)]/40 p-3.5"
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
                                <Button
                                  size="sm"
                                  className="min-h-11 sm:min-h-0"
                                  onClick={() => openCalibreHref(navLink.href)}
                                >
                                  Open
                                </Button>
                              )}
                              {dl && (
                                <Button
                                  size="sm"
                                  variant="primary"
                                  disabled={importingCalibreHref !== null}
                                  aria-busy={importingCalibreHref === dl.href || undefined}
                                  className="min-h-11 sm:min-h-0"
                                  onClick={async () => {
                                    if (importingCalibreHref !== null) return;
                                    setImportingCalibreHref(dl.href);
                                    try {
                                      const draft = await api.importCalibreBook(dl.href, {
                                        title: entry.title,
                                        authors: entry.authors,
                                      });
                                      stageDraftAndOpenChapters(draft);
                                    } catch (err) {
                                      toastError(
                                        err instanceof Error ? err.message : "Calibre import failed"
                                      );
                                    } finally {
                                      setImportingCalibreHref(null);
                                    }
                                  }}
                                >
                                  <Download className="h-3.5 w-3.5" aria-hidden="true" />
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
                        Voice Tag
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
                        Chapter Break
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
                      variant="secondary"
                      disabled={stagingBusy || submitting !== null || !pasteText.trim()}
                      aria-busy={submitting === "listen" || undefined}
                      className="min-h-11 sm:min-h-0"
                      onClick={async () => {
                        if (submitting !== null || stagingBusy || !pasteText.trim()) return;
                        setSubmitting("listen");
                        try {
                          const session = await api.createListenOnlySession({
                            title: pasteTitle.trim() || "Listen Only",
                            chapters: [{ title: pasteTitle.trim() || "Section 1", text: pasteText }],
                            tts_provider: options.tts_provider,
                            tts_model: options.tts_model,
                            voice: options.voice,
                            language: options.language,
                            speed: options.speed,
                            supertonic_total_steps: options.supertonic_total_steps,
                            auto_start: true,
                          });
                          navigate(`/listen/${encodeURIComponent(session.session_id)}`);
                        } catch (err) {
                          toastError(
                            err instanceof Error ? err.message : "Failed to start Listen Only"
                          );
                        } finally {
                          setSubmitting(null);
                        }
                      }}
                    >
                      {submitting === "listen" ? "Opening..." : "Listen Only"}
                    </Button>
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
            </section>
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
        providers={providers}
        selectedProviderId={options.tts_provider}
        selectedVoiceId={options.voice}
        favoriteVoices={favoriteVoices}
        onSelect={({ providerId, modelId, voiceId }) => {
          setOptions((prev) => ({
            ...prev,
            tts_provider: providerId,
            tts_model: modelId,
            voice: voiceId,
          }));
          // The narrator selection is one stored value, shared with the
          // Voices page, Settings, the Reader and the backend.
          void setSettings(
            { tts_provider: providerId, tts_model: modelId, voice: voiceId },
            { notifyTitle: "Narrator Voice updated" },
          );
        }}
        onToggleFavorite={(k) => void handleToggleFavorite(k)}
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
        <Modal
          open={detailsOpen}
          onClose={() => setDetailsOpen(false)}
          title="Speakers & Book Pronunciations"
          subtitle="Optionally assign distinct character voices or book-specific pronunciation rules."
          maxWidth="max-w-2xl"
          footer={
            <ModalFooter>
              <Button variant="primary" onClick={() => setDetailsOpen(false)}>
                Done
              </Button>
            </ModalFooter>
          }
        >
          <div className="space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-3">
                <span className="text-sm font-medium text-[var(--c-ink)]">
                  Multi-Speaker Dialogue Mode
                </span>
                <Switch
                  checked={speakerMode === "multi"}
                  onChange={(v) => setSpeakerMode(v ? "multi" : "single")}
                  label="Multi-speaker dialogue mode"
                />
              </div>
              <Button
                size="sm"
                variant="secondary"
                disabled={analyzingBusy !== null}
                aria-busy={analyzingBusy === "speakers" || undefined}
                className="min-h-11 sm:min-h-0"
                onClick={() => void detectSpeakers()}
              >
                <Sparkles
                  className={cn(
                    "h-3.5 w-3.5",
                    analyzingBusy === "speakers" &&
                      "animate-spin motion-reduce:animate-none",
                  )}
                  aria-hidden="true"
                />
                {analyzingBusy === "speakers" ? "Detecting..." : "Detect Speakers"}
              </Button>
            </div>

            {detailsError && (
              <Alert tone="danger" title="Could not detect speakers">
                {detailsError}
              </Alert>
            )}

            {Object.keys(speakers).length > 0 && (
              <div className="overflow-hidden divide-y divide-[var(--c-border)] rounded-md border border-[var(--c-border)]">
                {Object.entries(speakers).map(([sid, info]) => (
                  <div key={sid} className="flex flex-wrap items-center justify-between gap-3 p-2.5 text-xs">
                    <div>
                      <div className="font-medium text-[var(--c-ink)]">
                        {String(info.label ?? sid)}
                      </div>
                      <div className="tabular-nums text-[var(--c-ink-3)]">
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
                      aria-label={`Voice for ${String(info.label ?? sid)}`}
                      className="w-52"
                    >
                      <option value="">Narrator voice (selected)</option>
                      {providers.flatMap((p) =>
                        p.voices.map((v) => (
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
              <label
                htmlFor="book-pronunciations"
                className="block text-xs font-medium text-[var(--c-ink-2)]"
              >
                Book-Specific Pronunciations (one per line: word=pronunciation)
              </label>
              <Textarea
                id="book-pronunciations"
                rows={4}
                value={manualOverridesText}
                onChange={(e) => setManualOverridesText(e.target.value)}
                placeholder="Acheron=Ack-uh-ron"
                aria-label="Book-specific pronunciations"
              />
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}
