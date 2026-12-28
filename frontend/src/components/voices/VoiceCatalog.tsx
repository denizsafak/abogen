import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Cpu,
  Cloud,
  Download,
  Layers,
  Loader2,
  Mic,
  Pencil,
  Play,
  Search,
  Settings,
  SlidersHorizontal,
  Sparkles,
  Square,
  Star,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import {
  api,
  type ClonedVoiceRecord,
  type DesignedVoiceRecord,
  type ProviderDescriptor,
} from "../../api/client";
import { STRINGS } from "../../i18n/strings";
import { compareAlphabetical } from "../../lib/alphabetic";
import { invalidateProviders, invalidateVoices } from "../../lib/queryInvalidation";
import { useSettings } from "../../lib/settings";
import {
  loadVoicesCatalogViewState,
  saveVoicesCatalogViewState,
} from "../../lib/voicesCatalogState";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { presentVoicePreviewFailure } from "../../lib/voicePreviewErrors";
import {
  ActionMenu,
  Alert,
  Button,
  ButtonLink,
  Dropdown,
  Input,
  ListRow,
  SegmentedControl,
  SkeletonRows,
  cn,
  useDialog,
} from "../ui";
import { ListSection } from "../ui/primitives";
import { useModelSetup } from "../models/ModelSetupProvider";
import { LanguageSelect } from "./LanguageSelect";
import { NoPresetVoicesNotice } from "./NoPresetVoicesNotice";
import { PresetVoiceDirectionModal } from "./PresetVoiceDirectionModal";
import { confirmCpuFallback, extractGpuFallback } from "./gpuFallback";
import {
  ApiVoiceBadge,
  CustomMixLabel,
  GenderIcon,
  LanguageFlagIcon,
  formatLanguageBadgeLabel,
} from "./VoiceIcons";
import {
  extractAvailableLanguages,
  groupAndFilterVoices,
  isVoiceSelected,
  makeVoiceKey,
  providerSupportsVoiceDirection,
  providerSupportsVoiceMixer,
  providerVoiceNotice,
  type EnrichedVoiceItem,
  type KokoroProfileEntry,
} from "./voiceUtils";

export interface VoiceCatalogProps {
  providers: ProviderDescriptor[];
  /** True while the first providers request is still pending. */
  loading?: boolean;
  /** Message shown when providers could not be loaded. */
  error?: string | null;
  /** Retries the providers request from the error notice. */
  onRetry?: () => void;
  profiles?: Record<string, KokoroProfileEntry>;
  /** True while custom voice mixes are still loading. */
  profilesLoading?: boolean;
  /** Message shown when custom voice mixes could not be loaded. */
  profilesError?: string | null;
  /** Retries the custom voice mixes request from the error notice. */
  onRetryProfiles?: () => void;
  selectedProviderId?: string;
  selectedVoiceId?: string;
  favoriteVoices?: string[];
  sampleText?: string;

  /** The one global speech speed, used for every engine preview. */
  speechSpeed?: number;
  mode?: "picker" | "page";
  showFilters?: boolean;
  onSelectVoice?: (voice: EnrichedVoiceItem) => void;
  onToggleFavorite?: (voiceKey: string) => void;
  onOpenVoiceMixer?: (profileName?: string) => void;
  /**
   * Opens the model-specific cloner. `initialVoice` is set when the caller
   * asked to replace a saved clone's reference sample.
   */
  onOpenVoiceCloner?: (
    provider: ProviderDescriptor,
    initialVoice?: ClonedVoiceRecord | null,
  ) => void;
  /** Opens the model-specific designer; `initialVoice` edits a saved voice. */
  onOpenVoiceDesigner?: (
    provider: ProviderDescriptor,
    initialVoice?: DesignedVoiceRecord | null,
  ) => void;
  onDeleteProfile?: (profileName: string) => void;
  onConfigureProvider?: (provider: ProviderDescriptor) => void;
  className?: string;
}

/**
 * Plain-language copy for the live preview stage, shown subtly next to the
 * active voice row while the engine loads and generates.
 */
function stageLabel(isLoading: boolean, stage: string | null): string {
  if (stage === "loading_engine") return "Loading engine...";
  if (stage === "loading_weights") return "Loading weights...";
  if (stage === "generating") return "Generating...";
  if (stage === "playing") return "Playing";
  return isLoading ? "Loading engine..." : "Playing";
}

/**
 * Single shared Voice Catalog powering both the Voices page and the
 * "Choose Voice & Provider" modal with Settings-matched surface containers,
 * colored language/gender icons, filled preview buttons, and active-fill
 * selected rows (with the shared "Selected" label) in both modes.
 *
 * Local engines and API providers are one flat, ordered list (local first)
 * without section titles: the row icon already says which kind a group is.
 */
export function VoiceCatalog({
  providers,
  loading = false,
  error = null,
  onRetry,
  profiles = {},
  profilesLoading = false,
  profilesError = null,
  onRetryProfiles,
  selectedProviderId,
  selectedVoiceId,
  favoriteVoices = [],
  sampleText = "Hello! This is a quick sample of my narrator voice.",
  speechSpeed = 1.0,
  mode = "picker",
  showFilters = true,
  onSelectVoice,
  onToggleFavorite,
  onOpenVoiceMixer,
  onOpenVoiceCloner,
  onOpenVoiceDesigner,
  onDeleteProfile,
  onConfigureProvider,
  className,
}: VoiceCatalogProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { openEngineSetup } = useModelSetup();
  const { confirm, prompt } = useDialog();
  const { success, error: toastError } = useToast();
  const { values: settingValues, setValue: setSetting, schemaByKey } = useSettings();
  const appLanguage = String(settingValues.language || "en-US");
  const {
    playingKey,
    loadingKey,
    error: previewError,
    stage,
    structuredError,
    errorId,
    togglePreview,
    retryWithCpuFallback,
    consumeError,
  } = useVoicePreview();
  const [search, setSearch] = useState("");
  const [languageFilter, setLanguageFilter] = useState("all");
  const [genderFilter, setGenderFilter] = useState("all");
  const [favoritesOnly, setFavoritesOnly] = useState(false);
  // Optimistic narrator selection: clicking a voice row flips the
  // selected outline immediately (its color transition cross-fades
  // transition cross-fades between rows), instead of waiting for the
  // server round-trip. Matching goes through isVoiceSelected so profile
  // id variants ("speaker:<name>") resolve exactly like the rows do - a
  // strict key comparison loses the selection once the optimistic state
  // clears and the confirmed ids use the speaker: form. Cleared when
  // the confirmed selection catches up, or after a failsafe timeout.
  const [optimisticNarrator, setOptimisticNarrator] = useState<{
    providerId: string;
    voiceId: string;
  } | null>(null);
  const effectiveProviderId =
    optimisticNarrator?.providerId ?? selectedProviderId;
  const effectiveVoiceId = optimisticNarrator?.voiceId ?? selectedVoiceId;

  useEffect(() => {
    if (
      optimisticNarrator &&
      selectedProviderId === optimisticNarrator.providerId &&
      selectedVoiceId === optimisticNarrator.voiceId
    ) {
      setOptimisticNarrator(null);
    }
  }, [optimisticNarrator, selectedProviderId, selectedVoiceId]);

  useEffect(() => {
    if (!optimisticNarrator) return;
    const pending = optimisticNarrator;
    const timer = window.setTimeout(() => {
      setOptimisticNarrator((cur) => (cur === pending ? null : cur));
    }, 2500);
    return () => window.clearTimeout(timer);
  }, [optimisticNarrator]);

  const handleSetNarrator = (voice: EnrichedVoiceItem) => {
    setOptimisticNarrator({ providerId: voice.providerId, voiceId: voice.id });
    onSelectVoice?.(voice);
  };

  // One-shot outline pulse: bumped when the user picks a voice row so the
  // selected green button plays its ring animation once on selection, not on
  // initial mount, preview playback or later re-renders. The failsafe timer
  // clears the pulse after the animation window (or if the row unmounts).
  const [selectedOutline, setSelectedOutline] = useState<{
    key: string;
    nonce: number;
  } | null>(null);
  useEffect(() => {
    if (!selectedOutline) return;
    const pending = selectedOutline;
    const timer = window.setTimeout(() => {
      setSelectedOutline((current) => (current === pending ? null : current));
    }, 1200);
    return () => window.clearTimeout(timer);
  }, [selectedOutline]);

  const handlePickVoice = (voice: EnrichedVoiceItem, voiceKey: string) => {
    setSelectedOutline((current) => ({
      key: voiceKey,
      nonce: (current?.nonce ?? 0) + 1,
    }));
    if (mode === "page") {
      handleSetNarrator(voice);
    } else {
      onSelectVoice?.(voice);
    }
  };

  // Selected voice is shown by an inset accent outline on its row (see
  // the row classes below); the outline color transitions handle the
  // handover between rows, so no pill exit machinery is needed.
  // Picker opens start fresh and expand the selected model; the Voices page
  // remembers the user's expanded/collapsed models across inner tabs and
  // route switches in session-scoped view state.
  const isPicker = mode === "picker";
  const [initialPageState] = useState(() =>
    isPicker
      ? { initialized: false, expanded: {} as Record<string, boolean> }
      : loadVoicesCatalogViewState(),
  );
  const pageInitializedRef = useRef(
    isPicker ? false : initialPageState.initialized,
  );
  const [expandedMap, setExpandedMap] = useState<Record<string, boolean>>(() =>
    isPicker
      ? selectedProviderId
        ? { [selectedProviderId]: true }
        : {}
      : { ...initialPageState.expanded },
  );
  const pendingScrollRef = useRef(false);
  const pickerRevealKeyRef = useRef<string | null>(null);
  const catalogRootRef = useRef<HTMLDivElement | null>(null);
  // Per-provider chosen model for multi-model API providers (the Models
  // dropdown in each group header, using the shared Dropdown component).
  const [modelChoices, setModelChoices] = useState<Record<string, string>>({});
  // Preset voice whose individual delivery direction is being edited.
  const [directionTarget, setDirectionTarget] = useState<{
    provider: ProviderDescriptor;
    voice: EnrichedVoiceItem;
  } | null>(null);

  // Saved clones carry the record the replace-sample flow needs; the catalog
  // also manages them in place through the row action menu.
  const { data: clonesData } = useQuery({
    queryKey: ["cloned-voices"],
    queryFn: api.getClonedVoices,
    staleTime: 30_000,
  });

  // One failed preview produces at most one toast: consumeError() claims the
  // ticket synchronously, so StrictMode mounts or a second panel get false.
  // The shared presenter maps structured failures to install/repair actions
  // or the one CPU fallback confirmation.
  useEffect(() => {
    if (!previewError && !structuredError) return;
    if (!consumeError(errorId)) return;
    void presentVoicePreviewFailure(previewError, structuredError, {
      toastError,
      openEngineSetup,
      openModels: () => navigate("/models"),
      confirm,
      retryWithCpuFallback,
      extractGpuFallback,
      confirmCpuFallback,
    });
  }, [
    previewError,
    structuredError,
    errorId,
    consumeError,
    toastError,
    navigate,
    openEngineSetup,
    confirm,
    retryWithCpuFallback,
  ]);

  const favoriteSet = useMemo(() => new Set(favoriteVoices), [favoriteVoices]);

  const languages = useMemo(
    () =>
      extractAvailableLanguages(
        providers,
        schemaByKey.get("language")?.option_labels ?? {},
      ),
    [providers, schemaByKey],
  );

  // Resolved model per provider: explicit user choice wins, then a model
  // compatible with the currently selected voice, then the provider default.
  const resolvedModelByProvider = useMemo(() => {
    const map: Record<string, string> = {};
    for (const provider of providers) {
      const models = provider.models ?? [];
      if (models.length === 0) continue;
      const saved = modelChoices[provider.id];
      if (saved && models.some((m) => m.id === saved)) {
        map[provider.id] = saved;
        continue;
      }
      if (provider.id === effectiveProviderId && effectiveVoiceId) {
        const selectedVoice = (provider.voices ?? []).find((v) => v.id === effectiveVoiceId);
        const compatible = (selectedVoice?.models ?? []).filter((m) =>
          models.some((pm) => pm.id === m),
        );
        if (compatible[0]) {
          map[provider.id] = compatible[0];
          continue;
        }
      }
      map[provider.id] =
        provider.default_model && models.some((m) => m.id === provider.default_model)
          ? provider.default_model
          : models[0].id;
    }
    return map;
  }, [providers, modelChoices, effectiveProviderId, effectiveVoiceId]);

  const groups = useMemo(
    () =>
      groupAndFilterVoices(
        providers,
        {
          search,
          language: languageFilter,
          gender: genderFilter,
          favoritesOnly,
          modelByProvider: resolvedModelByProvider,
        },
        favoriteSet,
        profiles
      ),
    [providers, search, languageFilter, genderFilter, favoritesOnly, favoriteSet, profiles, resolvedModelByProvider]
  );

  // Every provider group is ordered alphabetically by display name, in
  // one flat list shared by the Voices page and the picker popup.
  const orderedGroups = useMemo(
    () =>
      [...groups].sort(
        (a, b) =>
          compareAlphabetical(a.displayName, b.displayName) ||
          compareAlphabetical(a.provider.id, b.provider.id),
      ),
    [groups],
  );

  const isFiltering =
    search.trim().length > 0 ||
    languageFilter !== "all" ||
    genderFilter !== "all" ||
    favoritesOnly;

  const resolvePreviewLanguage = (voice: EnrichedVoiceItem): string => {
    if (voice.isProfile) {
      return appLanguage;
    }
    if (voice.providerId === "supertonic") {
      if (languageFilter !== "all") return languageFilter;
      return appLanguage;
    }
    return voice.language || appLanguage;
  };

  // Reveal the selected voice once per picker open, and once on the first
  // Voices page visit. Later visits restore the user's saved expand state
  // instead of forcing the selected model open again.
  const selectedGroupId = useMemo(() => {
    if (!effectiveProviderId && !effectiveVoiceId) return null;
    const wantedProvider = effectiveProviderId?.trim().toLowerCase() ?? "";
    const direct = wantedProvider
      ? orderedGroups.find(
          (group) => group.provider.id.toLowerCase() === wantedProvider,
        )
      : undefined;
    if (direct) return direct.provider.id;
    const byVoice = orderedGroups.find((group) =>
      group.voices.some((voice) =>
        isVoiceSelected(voice, effectiveProviderId, effectiveVoiceId),
      ),
    );
    return byVoice?.provider.id ?? null;
  }, [orderedGroups, effectiveProviderId, effectiveVoiceId]);

  useEffect(() => {
    if (isPicker) {
      if (!selectedGroupId) return;
      const revealKey = `${selectedGroupId}:${effectiveVoiceId ?? ""}`;
      if (pickerRevealKeyRef.current === revealKey) return;
      pickerRevealKeyRef.current = revealKey;
      pendingScrollRef.current = true;
      setExpandedMap((prev) =>
        prev[selectedGroupId] === true
          ? prev
          : { ...prev, [selectedGroupId]: true },
      );
      return;
    }

    if (pageInitializedRef.current || loading) return;
    pageInitializedRef.current = true;
    if (!selectedGroupId) {
      saveVoicesCatalogViewState({
        initialized: true,
        expanded: expandedMap,
      });
      return;
    }
    pendingScrollRef.current = true;
    setExpandedMap((prev) =>
      prev[selectedGroupId] === true
        ? prev
        : { ...prev, [selectedGroupId]: true },
    );
  }, [
    isPicker,
    loading,
    selectedGroupId,
    effectiveVoiceId,
    expandedMap,
  ]);

  // Persist every expand/collapse change made on the Voices page.
  useEffect(() => {
    if (isPicker || !pageInitializedRef.current) return;
    saveVoicesCatalogViewState({
      initialized: true,
      expanded: expandedMap,
    });
  }, [isPicker, expandedMap]);

  // Scroll the revealed selected row into view once it is rendered and its
  // model group is expanded. Works inside both the modal body and <main>.
  useEffect(() => {
    if (!pendingScrollRef.current) return;
    const root = catalogRootRef.current;
    if (!root) return;
    const selectedRow = root.querySelector<HTMLElement>(
      '[data-voice-selected="true"]',
    );
    if (!selectedRow) {
      const revealedWithoutRow =
        selectedGroupId != null
          ? Boolean(expandedMap[selectedGroupId]) || isFiltering
          : !loading;
      if (revealedWithoutRow && !loading) pendingScrollRef.current = false;
      return;
    }
    pendingScrollRef.current = false;
    selectedRow.scrollIntoView({ block: "center", inline: "nearest" });
  }, [expandedMap, orderedGroups, isFiltering, loading, selectedGroupId]);

  // Engines stay unloaded until a preview, design, clone or job actually
  // runs. Expanding a group or browsing its voices only shows metadata.
  const handleToggleGroup = (provider: ProviderDescriptor, isExpanded: boolean) => {
    const next = !isExpanded;
    setExpandedMap((prev) => ({ ...prev, [provider.id]: next }));
  };

  const savePresetDirection = async (
    provider: ProviderDescriptor,
    voice: EnrichedVoiceItem,
    value: string,
  ) => {
    const raw =
      settingValues.voice_directions &&
      typeof settingValues.voice_directions === "object"
        ? (settingValues.voice_directions as Record<string, Record<string, string>>)
        : {};
    const next: Record<string, Record<string, string>> = {};
    for (const [providerId, entries] of Object.entries(raw)) {
      if (entries && typeof entries === "object") {
        next[providerId] = { ...entries };
      }
    }
    next[provider.id] = { ...(next[provider.id] ?? {}) };
    const clean = value.trim();
    if (clean) {
      next[provider.id][voice.id] = clean;
    } else {
      delete next[provider.id][voice.id];
      if (Object.keys(next[provider.id]).length === 0) {
        delete next[provider.id];
      }
    }
    const ok = await setSetting("voice_directions", next, { notify: false });
    if (!ok) {
      toastError("Could not save this voice direction");
      return;
    }
    await invalidateProviders(queryClient);
    success(
      clean
        ? `Saved voice direction for ${voice.display_name || voice.id}.`
        : `Cleared voice direction for ${voice.display_name || voice.id}.`,
    );
    setDirectionTarget(null);
  };

  // Saved clones and designed voices belong to one model. Their row menu
  // keeps management where the voice is used, never in a separate studio.
  const invalidateClones = async () => {
    await invalidateVoices(queryClient);
  };

  const invalidateDesigned = async () => {
    await invalidateVoices(queryClient);
  };

  const cloneIdOf = (voice: EnrichedVoiceItem) => voice.id.replace(/^clone:/, "");
  const designedIdOf = (voice: EnrichedVoiceItem) => voice.id.replace(/^design:/, "");

  const handleRenameClone = async (voice: EnrichedVoiceItem) => {
    const next = await prompt({
      title: `Rename "${voice.display_name || voice.id}"`,
      description: "The reference clip and transcript stay exactly as they are.",
      inputLabel: "Voice name",
      confirmLabel: "Rename",
    });
    const clean = (next ?? "").trim();
    if (!clean || clean === voice.display_name) return;
    try {
      const res = await api.updateClonedVoice(cloneIdOf(voice), { name: clean });
      await invalidateClones();
      success(`Renamed to "${res.voice.name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to rename cloned voice");
    }
  };

  const handleReplaceCloneSample = (
    provider: ProviderDescriptor,
    voice: EnrichedVoiceItem,
  ) => {
    if (!onOpenVoiceCloner) return;
    const record =
      (clonesData?.voices ?? []).find((clone) => clone.id === cloneIdOf(voice)) ?? null;
    if (!record) {
      toastError("Could not open this cloned voice", {
        description: "Try again in a moment.",
      });
      return;
    }
    onOpenVoiceCloner(provider, record);
  };

  const handleDuplicateClone = async (voice: EnrichedVoiceItem) => {
    try {
      const res = await api.duplicateClonedVoice(cloneIdOf(voice));
      await invalidateClones();
      success(`Duplicated "${voice.display_name}" as "${res.voice.name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to duplicate cloned voice");
    }
  };

  const handleExportClone = (voice: EnrichedVoiceItem) => {
    const link = document.createElement("a");
    link.href = api.clonedVoiceAudioUrl(cloneIdOf(voice));
    link.download = `${cloneIdOf(voice)}.wav`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  };

  const handleDeleteClone = async (voice: EnrichedVoiceItem) => {
    const ok = await confirm({
      title: `Delete cloned voice "${voice.display_name}"?`,
      description:
        "This removes the reference audio clip from local disk. Existing audiobooks are untouched.",
      confirmLabel: "Delete voice",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.deleteClonedVoice(cloneIdOf(voice));
      await invalidateClones();
      success(`Removed cloned voice "${voice.display_name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to delete cloned voice");
    }
  };

  const loadDesignedRecord = async (
    provider: ProviderDescriptor,
    voice: EnrichedVoiceItem,
  ): Promise<DesignedVoiceRecord | null> => {
    try {
      const res = await api.getDesignedVoices(provider.id);
      return res.voices.find((record) => record.id === designedIdOf(voice)) ?? null;
    } catch {
      return null;
    }
  };

  const handleRenameDesigned = async (
    provider: ProviderDescriptor,
    voice: EnrichedVoiceItem,
  ) => {
    const next = await prompt({
      title: `Rename "${voice.display_name || voice.id}"`,
      description: "The voice description and seed stay exactly as they are.",
      inputLabel: "Voice name",
      confirmLabel: "Rename",
    });
    const clean = (next ?? "").trim();
    if (!clean || clean === voice.display_name) return;
    const record = await loadDesignedRecord(provider, voice);
    if (!record) {
      toastError("Could not open this designed voice", {
        description: "Try again in a moment.",
      });
      return;
    }
    try {
      await api.saveDesignedVoice({
        provider_id: record.provider_id || provider.id,
        voice_id: record.id,
        name: clean,
        instruct: record.instruct,
        language_mode: record.language_mode,
        attributes: record.attributes,
        seed: record.seed ?? null,
        variant_id: record.variant_id,
        takes_history: record.takes_history,
      });
      await invalidateDesigned();
      success(`Renamed to "${clean}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to rename designed voice");
    }
  };

  const handleEditDesigned = async (
    provider: ProviderDescriptor,
    voice: EnrichedVoiceItem,
  ) => {
    if (!onOpenVoiceDesigner) return;
    const record = await loadDesignedRecord(provider, voice);
    if (!record) {
      toastError("Could not open this designed voice", {
        description: "Try again in a moment.",
      });
      return;
    }
    onOpenVoiceDesigner(provider, record);
  };

  const handleDuplicateDesigned = async (voice: EnrichedVoiceItem) => {
    try {
      const res = await api.duplicateDesignedVoice(designedIdOf(voice));
      await invalidateDesigned();
      success(`Duplicated "${voice.display_name}" as "${res.voice.name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to duplicate designed voice");
    }
  };

  const handleDeleteDesigned = async (voice: EnrichedVoiceItem) => {
    const ok = await confirm({
      title: `Delete designed voice "${voice.display_name}"?`,
      description: "The saved voice and its description will be permanently deleted.",
      confirmLabel: "Delete voice",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.deleteDesignedVoice(designedIdOf(voice));
      await invalidateDesigned();
      success(`Removed designed voice "${voice.display_name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to delete designed voice");
    }
  };

  return (
    <div ref={catalogRootRef} className={cn("space-y-4", className)}>
      {/* Minimal Inline Filter Bar */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[200px] flex-1">
          <Search
            className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--c-ink-3)]"
            aria-hidden="true"
          />
          <Input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={STRINGS.voices.searchPlaceholder}
            aria-label={STRINGS.voices.searchPlaceholder}
            className="pl-8 pr-8"
          />
          {search && (
            <button
              type="button"
              onClick={() => setSearch("")}
              aria-label="Clear voice search"
              className="absolute right-2 top-1/2 inline-flex min-h-11 min-w-11 -translate-y-1/2 cursor-pointer items-center justify-center rounded-xs text-[var(--c-ink-3)] hover:text-[var(--c-ink)] ds-focus sm:min-h-0 sm:min-w-0"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}
        </div>

        {showFilters && (
          <>
            <LanguageSelect
              value={languageFilter}
              onChange={(val) => setLanguageFilter(val)}
              ariaLabel="Filter by language"
              className="w-auto min-w-40"
              options={[
                { code: "all", label: STRINGS.voices.allLanguages },
                ...languages.map((lang) => ({
                  code: lang.code,
                  label: formatLanguageBadgeLabel(lang.code, lang.label),
                })),
              ]}
            />

            <SegmentedControl
              ariaLabel="Filter voices"
              className="w-auto shrink-0"
              value={favoritesOnly ? "favorites" : genderFilter}
              onChange={(v) => {
                if (v === "favorites") {
                  setFavoritesOnly(true);
                  setGenderFilter("all");
                } else {
                  setFavoritesOnly(false);
                  setGenderFilter(v);
                }
              }}
              options={[
                { value: "all", label: "All" },
                {
                  value: "female",
                  title: "Female voices",
                  ariaLabel: "Female voices",
                  icon: (
                    <GenderIcon
                      gender="female"
                      className="h-3.5 w-3.5"
                      decorative
                    />
                  ),
                  label: <span className="hidden sm:inline">Female</span>,
                },
                {
                  value: "male",
                  title: "Male voices",
                  ariaLabel: "Male voices",
                  icon: (
                    <GenderIcon
                      gender="male"
                      className="h-3.5 w-3.5"
                      decorative
                    />
                  ),
                  label: <span className="hidden sm:inline">Male</span>,
                },
                ...(onToggleFavorite
                  ? [
                      {
                        value: "favorites",
                        title: STRINGS.voices.favoritesOnly,
                        ariaLabel: STRINGS.voices.favoritesOnly,
                        icon: (
                          <Star
                            className={cn(
                              "h-3.5 w-3.5 text-[var(--c-warning)]",
                              favoritesOnly && "fill-current",
                            )}
                            aria-hidden="true"
                          />
                        ),
                        label: (
                          <span className="hidden sm:inline">
                            {STRINGS.voices.favoritesOnly}
                          </span>
                        ),
                      },
                    ]
                  : []),
              ]}
            />
          </>
        )}
      </div>

      {/* Collapsible Provider Sections on Unified Surface Card */}
      {loading && providers.length === 0 ? (
        <ListSection>
          <SkeletonRows
            rows={4}
            label="Loading voices..."
            className="px-4 py-2 sm:px-5"
          />
        </ListSection>
      ) : (
        <>
          {error && (
            <Alert
              tone="danger"
              title="Could not load voices"
              action={
                onRetry ? (
                  <Button
                    size="sm"
                    variant="secondary"
                    className="min-h-11 sm:min-h-0"
                    onClick={onRetry}
                  >
                    Retry
                  </Button>
                ) : (
                  <ButtonLink to="/models" size="sm" variant="secondary">
                    Open Models
                  </ButtonLink>
                )
              }
            >
              {error}
            </Alert>
          )}
          {profilesLoading && (
            <div className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)]">
              <SkeletonRows
                rows={1}
                label="Loading custom voice mixes..."
                className="px-4 py-2 sm:px-5"
              />
            </div>
          )}
          {profilesError && (
            <Alert
              tone="danger"
              title="Could not load custom voice mixes"
              action={
                onRetryProfiles ? (
                  <Button
                    size="sm"
                    variant="secondary"
                    className="min-h-11 sm:min-h-0"
                    onClick={onRetryProfiles}
                  >
                    Retry
                  </Button>
                ) : undefined
              }
            >
              {profilesError}
            </Alert>
          )}
          {groups.length === 0 ? (
            error && providers.length === 0 ? null : (
              <div className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] py-10 text-center space-y-1.5">
                <p className="text-sm font-medium text-[var(--c-ink)]">No voices match your filters</p>
                <p className="text-xs text-[var(--c-ink-2)]">
                  Clear your search or filters to see all available voices.
                </p>
              </div>
            )
          ) : (
        <ListSection>
          {orderedGroups.map((group) => {
            const pid = group.provider.id;
            const isExpanded = isFiltering ? true : Boolean(expandedMap[pid]);
            const isApi = group.kind === "openai-compatible";
            const supportsMixer = providerSupportsVoiceMixer(group.provider);
            const notice = providerVoiceNotice(group.provider);
            const supportsCloning = notice.canClone;
            const supportsDesign = notice.canDesign;
            // Multi-variant local engines (such as Qwen3-TTS) keep preset
            // speakers in a separate checkpoint. Hide unplayable preset rows
            // when that preset variant is not installed yet, while keeping
            // any designed or cloned voices the user created.
            const presetVariantMissing = notice.hidePresetRows;
            const visibleVoices = presetVariantMissing
              ? group.voices.filter(
                  (voice) =>
                    voice.id.startsWith("clone:") || voice.id.startsWith("design:"),
                )
              : group.voices;
            const usableTotalVoices = presetVariantMissing
              ? visibleVoices.length
              : group.totalVoices;

            return (
              <section key={pid} className="px-4 py-1 sm:px-5">
                {/* Provider Header */}
                <div className="flex items-center justify-between gap-2 py-2.5">
                  <button
                    type="button"
                    onClick={() => handleToggleGroup(group.provider, isExpanded)}
                    aria-expanded={isExpanded}
                    aria-controls={`voice-provider-${pid}`}
                    className="flex min-h-11 min-w-0 flex-1 cursor-pointer items-center gap-2.5 rounded-sm text-left ds-focus sm:min-h-0"
                  >
                    {isExpanded ? (
                      <ChevronDown
                        className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]"
                        aria-hidden="true"
                      />
                    ) : (
                      <ChevronRight
                        className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]"
                        aria-hidden="true"
                      />
                    )}
                    <span
                      className="flex h-6 w-6 shrink-0 items-center justify-center"
                      aria-hidden="true"
                    >
                      {isApi ? (
                        <Cloud className="h-3.5 w-3.5 text-[var(--c-api)]" />
                      ) : (
                        <Cpu className="h-3.5 w-3.5 text-[var(--c-local)]" />
                      )}
                    </span>
                    <div className="flex min-w-0 items-baseline gap-2">
                      <span className="min-w-0 truncate text-[13.5px] font-semibold text-[var(--c-ink)]">
                        {group.displayName}
                      </span>
                      {usableTotalVoices > 0 && (
                        <span className="shrink-0 whitespace-nowrap font-mono text-[11px] text-[var(--c-ink-3)]">
                          {visibleVoices.length}
                          {visibleVoices.length !== usableTotalVoices ? `/${usableTotalVoices}` : ""}
                        </span>
                      )}
                      {isApi && <ApiVoiceBadge />}
                    </div>
                  </button>

                  <div className="flex min-w-0 flex-1 items-center justify-end gap-1 sm:flex-none">
                    {supportsMixer && onOpenVoiceMixer && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => onOpenVoiceMixer()}
                        aria-label={STRINGS.voices.voiceMixer}
                        title={STRINGS.voices.voiceMixer}
                        className="h-7 min-h-11 rounded-sm px-2.5 text-xs text-[var(--c-ink-2)] hover:text-[var(--c-ink)] sm:min-h-0"
                      >
                        <SlidersHorizontal
                          className="h-3.5 w-3.5 text-[var(--c-accent)]"
                          aria-hidden="true"
                        />
                        <span className="hidden sm:inline">{STRINGS.voices.voiceMixer}</span>
                      </Button>
                    )}

                    {supportsDesign && onOpenVoiceDesigner && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => onOpenVoiceDesigner(group.provider)}
                        aria-label={`${group.displayName} ${STRINGS.voices.voiceDesigner}`}
                        title={`${group.displayName} ${STRINGS.voices.voiceDesigner}`}
                        className="h-7 min-h-11 rounded-sm px-2.5 text-xs text-[var(--c-ink-2)] hover:text-[var(--c-ink)] sm:min-h-0"
                      >
                        <Sparkles
                          className="h-3.5 w-3.5 text-[var(--c-accent)]"
                          aria-hidden="true"
                        />
                        <span className="hidden sm:inline">{STRINGS.voices.voiceDesigner}</span>
                      </Button>
                    )}

                    {supportsCloning && onOpenVoiceCloner && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => onOpenVoiceCloner(group.provider)}
                        aria-label={`${group.displayName} ${STRINGS.voices.voiceCloner}`}
                        title={`${group.displayName} ${STRINGS.voices.voiceCloner}`}
                        className="h-7 min-h-11 rounded-sm px-2.5 text-xs text-[var(--c-ink-2)] hover:text-[var(--c-ink)] sm:min-h-0"
                      >
                        <Mic
                          className="h-3.5 w-3.5 text-[var(--c-accent)]"
                          aria-hidden="true"
                        />
                        <span className="hidden sm:inline">{STRINGS.voices.voiceCloner}</span>
                      </Button>
                    )}

                    {isApi && (group.provider.models?.length ?? 0) > 1 && (
                      <Dropdown
                        value={resolvedModelByProvider[pid] || ""}
                        onValueChange={(modelId) =>
                          setModelChoices((prev) => ({ ...prev, [pid]: modelId }))
                        }
                        ariaLabel={`${group.displayName} model`}
                        className="min-w-0 flex-1 sm:w-auto sm:min-w-52 sm:flex-none"
                        triggerClassName="h-7 rounded-sm border-transparent bg-transparent px-2.5 text-xs text-[var(--c-ink-2)] hover:border-transparent hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
                        options={[...(group.provider.models ?? [])]
                          .sort(
                            (a, b) =>
                              compareAlphabetical(a.name || a.id, b.name || b.id) ||
                              compareAlphabetical(a.id, b.id),
                          )
                          .map((model) => ({
                            value: model.id,
                            label: model.name || model.id,
                            icon: (
                              <Layers
                                className="h-3.5 w-3.5 shrink-0 text-[var(--c-accent)]"
                                aria-hidden="true"
                              />
                            ),
                          }))}
                      />
                    )}

                    {onConfigureProvider && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => onConfigureProvider(group.provider)}
                        title={`${group.displayName} settings`}
                        aria-label={`${group.displayName} settings`}
                        className="h-7 min-h-11 rounded-sm px-2.5 text-xs text-[var(--c-ink-2)] hover:text-[var(--c-ink)] sm:min-h-0"
                      >
                        <Settings className="h-3.5 w-3.5" aria-hidden="true" />
                        <span className="hidden sm:inline">Settings</span>
                      </Button>
                    )}
                  </div>
                </div>

                {/* Hairline Voice Rows (selected uses the sidebar nav active fill) */}
                {isExpanded && (
                  <div
                    id={`voice-provider-${pid}`}
                    className="space-y-1 pb-3 pl-5 sm:pl-7"
                  >
                    {notice.kind === "missing_preset" && (
                      <NoPresetVoicesNotice
                        engineName={group.displayName}
                        isSetUp={notice.isSetUp}
                        missingPresetName={notice.missingPresetName}
                        onInstallPreset={() =>
                          openEngineSetup(pid, {
                            variantId: notice.missingPresetVariantId,
                          })
                        }
                        onDesignVoice={
                          supportsDesign && onOpenVoiceDesigner
                            ? () => onOpenVoiceDesigner(group.provider)
                            : undefined
                        }
                        onCloneVoice={
                          supportsCloning && onOpenVoiceCloner
                            ? () => onOpenVoiceCloner(group.provider)
                            : undefined
                        }
                      />
                    )}
                    {notice.kind === "no_preset" && (
                      <NoPresetVoicesNotice
                        engineName={group.displayName}
                        isSetUp={notice.isSetUp}
                        onSetUp={() => openEngineSetup(pid)}
                        onDesignVoice={
                          supportsDesign && onOpenVoiceDesigner
                            ? () => onOpenVoiceDesigner(group.provider)
                            : undefined
                        }
                        onCloneVoice={
                          supportsCloning && onOpenVoiceCloner
                            ? () => onOpenVoiceCloner(group.provider)
                            : undefined
                        }
                      />
                    )}
                    {notice.kind === "none" && visibleVoices.length === 0 && (
                      <p className="text-xs leading-relaxed text-[var(--c-ink-3)]">
                        No voices available for this model yet.
                      </p>
                    )}
                    {visibleVoices.map((v) => {
                      const voiceKey = makeVoiceKey(v.providerId, v.id);
                      const isSelected = isVoiceSelected(
                        v,
                        effectiveProviderId,
                        effectiveVoiceId,
                      );
                      const isPlaying = playingKey === voiceKey;
                      const isLoading = loadingKey === voiceKey;
                      const activeStage =
                        isPlaying || isLoading
                          ? stageLabel(isLoading, stage)
                          : null;
                      const previewVoice = v.isProfile && v.formula ? v.formula : v.id;
                      const toggleVoicePreview = () => {
                        void togglePreview(voiceKey, {
                          text: sampleText.trim() || "Hello! This is a quick voice preview.",
                          voice: previewVoice,
                          language: resolvePreviewLanguage(v),
                          speed: speechSpeed,
                          tts_provider: v.providerId,
                          tts_model: v.modelId,
                          variant_id: v.variantId,
                        });
                      };
                      const cleanAccent = formatLanguageBadgeLabel(
                        v.language,
                        v.accentLabel
                      );

                      return (
                        <ListRow
                          key={voiceKey}
                          active={isSelected}
                          data-voice-selected={isSelected ? "true" : undefined}
                          onClick={() => handlePickVoice(v, voiceKey)}
                          className="group"
                        >
                          {/* Preview Button */}
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              toggleVoicePreview();
                            }}
                            aria-label={
                              isPlaying
                                ? `Stop preview for ${v.display_name}`
                                : `Preview ${v.display_name}`
                            }
                            aria-pressed={isPlaying}
                            aria-busy={isLoading || undefined}
                            title={isPlaying ? "Stop preview" : "Preview voice"}
                            className={cn(
                              "group/play relative flex h-7 w-7 min-h-11 min-w-11 shrink-0 items-center justify-center rounded-full cursor-pointer ds-focus transition-[background-color,color,opacity] duration-[var(--duration-normal)] ease-[var(--ease-out)] motion-reduce:transition-none sm:min-h-0 sm:min-w-0",
                              isLoading
                                ? "cursor-wait bg-[var(--c-local)] text-[var(--c-primary-ink)] opacity-60"
                                : isPlaying
                                  ? "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-local-hover)]"
                                  : isSelected
                                    ? "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary)] hover:text-[var(--c-primary-ink)]"
                                    : "bg-[var(--c-primary)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary-hover)]"
                            )}
                          >
                            {isSelected &&
                              selectedOutline &&
                              selectedOutline.key === voiceKey && (
                                <span
                                  key={selectedOutline.nonce}
                                  aria-hidden="true"
                                  className={cn(
                                    "voice-selected-outline pointer-events-none absolute -inset-0.5 rounded-full border border-[var(--c-local)]",
                                    (isPlaying || isLoading) && "opacity-0",
                                  )}
                                />
                              )}
                            <span
                              className="relative flex h-3.5 w-3.5 shrink-0 items-center justify-center"
                              aria-hidden="true"
                            >
                              <Loader2
                                className={cn(
                                  "absolute h-3 w-3 animate-spin transition-[opacity,transform] duration-[var(--duration-fast)] ease-[var(--ease-out)] motion-reduce:animate-none motion-reduce:transition-none",
                                  isLoading ? "scale-100 opacity-100" : "scale-75 opacity-0",
                                )}
                              />
                              <Square
                                className={cn(
                                  "absolute h-2.5 w-2.5 fill-current transition-[opacity,transform] duration-[var(--duration-fast)] ease-[var(--ease-out)] motion-reduce:transition-none",
                                  isPlaying && !isLoading
                                    ? "scale-100 opacity-100"
                                    : "scale-75 opacity-0",
                                )}
                              />
                              <Check
                                className={cn(
                                  "absolute h-3.5 w-3.5 stroke-[2.5] transition-[opacity,transform] duration-[var(--duration-normal)] ease-[var(--ease-out)] motion-reduce:transition-none",
                                  isSelected && !isPlaying && !isLoading
                                    ? "scale-100 rotate-0 opacity-100 group-hover/play:-rotate-45 group-hover/play:scale-50 group-hover/play:opacity-0"
                                    : "scale-50 opacity-0",
                                )}
                              />
                              <Play
                                className={cn(
                                  "absolute ml-0.5 h-3 w-3 fill-current transition-[opacity,transform] duration-[var(--duration-normal)] ease-[var(--ease-out)] motion-reduce:transition-none",
                                  !isLoading && !isPlaying
                                    ? isSelected
                                      ? "-rotate-45 scale-50 opacity-0 group-hover/play:rotate-0 group-hover/play:scale-100 group-hover/play:opacity-100"
                                      : "scale-100 opacity-100"
                                    : "scale-50 opacity-0",
                                )}
                              />
                            </span>
                          </button>

                          {/* Voice info (click bubbles to the row handler:
                              sets this voice as narrator on the page,
                              selects it in the picker popup). */}
                          <button
                            type="button"
                            aria-pressed={isSelected}
                            title={
                              mode === "page"
                                ? STRINGS.voices.useAsCurrent
                                : undefined
                            }
                            className="min-w-0 flex-1 text-left cursor-pointer ds-focus"
                          >
                            <div className="flex min-w-0 items-center gap-2">
                              <span className="truncate text-[13px] font-medium text-[var(--c-ink)]">
                                {v.display_name || v.id}
                              </span>
                              {v.isProfile ? (
                                <CustomMixLabel />
                              ) : (
                                <span className="truncate font-mono text-[11px] text-[var(--c-ink-3)]">
                                  {v.id}
                                </span>
                              )}
                            </div>
                            <div className="mt-0.5 flex items-center gap-2 overflow-hidden text-[11.5px] text-[var(--c-ink-3)]">
                              {v.isProfile ? (
                                <span className="shrink-0 whitespace-nowrap">
                                  {v.voiceCount ?? 0} {(v.voiceCount ?? 0) === 1 ? "voice" : "voices"}
                                </span>
                              ) : (
                                <span className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap">
                                  <LanguageFlagIcon
                                    code={v.language}
                                    label={v.language_label || cleanAccent}
                                    decorative
                                  />
                                  <span>{cleanAccent}</span>
                                </span>
                              )}
                              {/* Profiles carry gender "Mixed" internally; the
                                  Custom Mix label above already says it. */}
                              {v.gender && !v.isProfile && (
                                <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap">
                                  <GenderIcon
                                    gender={v.gender}
                                    className="h-3 w-3"
                                    decorative
                                  />
                                  <span>{v.gender}</span>
                                </span>
                              )}
                              {activeStage && (
                                <span
                                  aria-live="polite"
                                  className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap text-[10.5px] text-[var(--c-ink-3)]"
                                >
                                  {activeStage}
                                </span>
                              )}
                              {v.isProfile && v.formula && (
                                <span className="min-w-0 truncate font-mono text-[10.5px] opacity-80">
                                  {v.formula}
                                </span>
                              )}
                            </div>
                            {((v.id.startsWith("clone:") && v.instruct?.trim()) ||
                              v.instruct?.trim()) && (
                              <span
                                className="mt-0.5 block truncate text-[11px] text-[var(--c-ink-3)]"
                                title={v.instruct}
                              >
                                {v.instruct}
                              </span>
                            )}
                          </button>

                          {/* Row Actions */}
                          <div className="flex shrink-0 items-center gap-1">
                            {v.isProfile && v.profileName && onOpenVoiceMixer && (
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  onOpenVoiceMixer(v.profileName);
                                }}
                                title={`Edit ${v.display_name} in Voice Mixer`}
                                aria-label={`Edit ${v.display_name}`}
                                className="flex h-7 w-7 min-h-11 min-w-11 items-center justify-center rounded-sm text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer ds-focus sm:min-h-0 sm:min-w-0"
                              >
                                <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                              </button>
                            )}

                            {v.isProfile && v.profileName && onDeleteProfile && (
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  onDeleteProfile(v.profileName!);
                                }}
                                title={`Delete ${v.display_name}`}
                                aria-label={`Delete ${v.display_name}`}
                                className="flex h-7 w-7 min-h-11 min-w-11 items-center justify-center rounded-sm text-[var(--c-ink-3)] hover:bg-[var(--c-danger-soft)] hover:text-[var(--c-danger)] cursor-pointer ds-focus sm:min-h-0 sm:min-w-0"
                              >
                                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                              </button>
                            )}

                            {v.id.startsWith("clone:") && (
                              <div onClick={(e) => e.stopPropagation()}>
                                <ActionMenu
                                  ariaLabel={`Actions for "${v.display_name || v.id}"`}
                                  triggerClassName="h-7 w-7 min-h-11 min-w-11 rounded-sm sm:min-h-0 sm:min-w-0"
                                  items={[
                                    {
                                      id: "rename",
                                      label: "Rename",
                                      icon: (
                                        <Pencil
                                          className="h-3.5 w-3.5"
                                          aria-hidden="true"
                                        />
                                      ),
                                      onSelect: () => void handleRenameClone(v),
                                    },
                                    {
                                      id: "replace",
                                      label: "Replace sample",
                                      icon: (
                                        <Upload
                                          className="h-3.5 w-3.5"
                                          aria-hidden="true"
                                        />
                                      ),
                                      onSelect: () =>
                                        handleReplaceCloneSample(group.provider, v),
                                    },
                                    {
                                      id: "duplicate",
                                      label: "Duplicate",
                                      icon: (
                                        <Copy
                                          className="h-3.5 w-3.5"
                                          aria-hidden="true"
                                        />
                                      ),
                                      onSelect: () => void handleDuplicateClone(v),
                                    },
                                    {
                                      id: "export",
                                      label: "Export WAV",
                                      icon: (
                                        <Download
                                          className="h-3.5 w-3.5"
                                          aria-hidden="true"
                                        />
                                      ),
                                      onSelect: () => handleExportClone(v),
                                    },
                                    {
                                      id: "delete",
                                      label: "Delete",
                                      icon: (
                                        <Trash2
                                          className="h-3.5 w-3.5"
                                          aria-hidden="true"
                                        />
                                      ),
                                      destructive: true,
                                      onSelect: () => void handleDeleteClone(v),
                                    },
                                  ]}
                                />
                              </div>
                            )}

                            {v.id.startsWith("design:") && (
                              <div onClick={(e) => e.stopPropagation()}>
                                <ActionMenu
                                  ariaLabel={`Actions for "${v.display_name || v.id}"`}
                                  triggerClassName="h-7 w-7 min-h-11 min-w-11 rounded-sm sm:min-h-0 sm:min-w-0"
                                  items={[
                                    {
                                      id: "rename",
                                      label: "Rename",
                                      icon: (
                                        <Pencil
                                          className="h-3.5 w-3.5"
                                          aria-hidden="true"
                                        />
                                      ),
                                      onSelect: () =>
                                        void handleRenameDesigned(group.provider, v),
                                    },
                                    {
                                      id: "edit",
                                      label: "Edit",
                                      icon: (
                                        <Sparkles
                                          className="h-3.5 w-3.5"
                                          aria-hidden="true"
                                        />
                                      ),
                                      onSelect: () =>
                                        void handleEditDesigned(group.provider, v),
                                    },
                                    {
                                      id: "duplicate",
                                      label: "Duplicate",
                                      icon: (
                                        <Copy
                                          className="h-3.5 w-3.5"
                                          aria-hidden="true"
                                        />
                                      ),
                                      onSelect: () =>
                                        void handleDuplicateDesigned(v),
                                    },
                                    {
                                      id: "delete",
                                      label: "Delete",
                                      icon: (
                                        <Trash2
                                          className="h-3.5 w-3.5"
                                          aria-hidden="true"
                                        />
                                      ),
                                      destructive: true,
                                      onSelect: () => void handleDeleteDesigned(v),
                                    },
                                  ]}
                                />
                              </div>
                            )}

                            {!v.isProfile &&
                              !v.id.startsWith("clone:") &&
                              !v.id.startsWith("design:") &&
                              providerSupportsVoiceDirection(group.provider) && (
                                <div onClick={(e) => e.stopPropagation()}>
                                  <ActionMenu
                                    ariaLabel={`Actions for "${v.display_name || v.id}"`}
                                    triggerClassName="h-7 w-7 min-h-11 min-w-11 rounded-sm sm:min-h-0 sm:min-w-0"
                                    items={[
                                      {
                                        id: "direction",
                                        label: v.instruct?.trim()
                                          ? "Edit voice direction"
                                          : "Set voice direction",
                                        icon: (
                                          <SlidersHorizontal
                                            className="h-3.5 w-3.5"
                                            aria-hidden="true"
                                          />
                                        ),
                                        onSelect: () =>
                                          setDirectionTarget({
                                            provider: group.provider,
                                            voice: v,
                                          }),
                                      },
                                      ...(v.instruct?.trim()
                                        ? [
                                            {
                                              id: "clear-direction",
                                              label: "Clear voice direction",
                                              icon: (
                                                <X
                                                  className="h-3.5 w-3.5"
                                                  aria-hidden="true"
                                                />
                                              ),
                                              onSelect: () =>
                                                void savePresetDirection(
                                                  group.provider,
                                                  v,
                                                  "",
                                                ),
                                            },
                                          ]
                                        : []),
                                    ]}
                                  />
                                </div>
                              )}

                            {onToggleFavorite && (
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  onToggleFavorite(voiceKey);
                                }}
                                aria-label={
                                  v.isFavorite ? "Remove from favorites" : "Add to favorites"
                                }
                                aria-pressed={v.isFavorite}
                                title={v.isFavorite ? "Remove from favorites" : "Favorite"}
                                className={cn(
                                  "flex h-7 w-7 min-h-11 min-w-11 items-center justify-center rounded-sm transition-colors cursor-pointer ds-focus motion-reduce:transition-none sm:min-h-0 sm:min-w-0",
                                  v.isFavorite
                                    ? "text-[var(--c-warning)] hover:bg-[var(--c-warning-soft)]"
                                    : "text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
                                )}
                              >
                                <Star
                                  className={cn("h-3.5 w-3.5", v.isFavorite && "fill-current")}
                                  aria-hidden="true"
                                />
                              </button>
                            )}
                          </div>
                        </ListRow>
                      );
                    })}
                  </div>
                )}
              </section>
            );
          })}
        </ListSection>
          )}
        </>
      )}

      <PresetVoiceDirectionModal
        open={directionTarget !== null}
        voiceName={directionTarget?.voice.display_name || directionTarget?.voice.id || ""}
        engineName={directionTarget?.provider.name || ""}
        initialValue={directionTarget?.voice.instruct ?? ""}
        onClose={() => setDirectionTarget(null)}
        onSave={async (value) => {
          if (!directionTarget) return;
          await savePresetDirection(
            directionTarget.provider,
            directionTarget.voice,
            value,
          );
        }}
      />
    </div>
  );
}
