import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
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
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import {
  ActionMenu,
  Button,
  Dropdown,
  Input,
  ListRow,
  SegmentedControl,
  SkeletonRows,
  cn,
  useDialog,
} from "../ui";
import { ListSection } from "../ui/primitives";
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
  isPlaceholderVoice,
  isVoiceSelected,
  makeVoiceKey,
  providerSupportsCapability,
  providerSupportsVoiceDirection,
  type EnrichedVoiceItem,
  type KokoroProfileEntry,
} from "./voiceUtils";

export interface VoiceCatalogProps {
  providers: ProviderDescriptor[];
  /** True while the first providers request is still pending. */
  loading?: boolean;
  profiles?: Record<string, KokoroProfileEntry>;
  selectedProviderId?: string;
  selectedVoiceId?: string;
  favoriteVoices?: string[];
  sampleText?: string;
  supertonicSteps?: number;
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
  profiles = {},
  selectedProviderId,
  selectedVoiceId,
  favoriteVoices = [],
  sampleText = "Hello! This is a quick sample of my narrator voice.",
  supertonicSteps = 8,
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
  const { confirm, prompt } = useDialog();
  const { success, error: toastError } = useToast();
  const { values: settingValues, setValue: setSetting } = useSettings();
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

  // Selected voice is shown by an inset accent outline on its row (see
  // the row classes below); the outline color transitions handle the
  // handover between rows, so no pill exit machinery is needed.
  // All provider groups start collapsed by default; users expand the ones they want,
  // or filter/search to reveal matching voices automatically.
  const [expandedMap, setExpandedMap] = useState<Record<string, boolean>>({});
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
  // Structured engine failures carry the action the user can take: install
  // the missing weights, repair the runtime, or confirm the slower CPU retry.
  useEffect(() => {
    if (!previewError && !structuredError) return;
    if (!consumeError(errorId)) return;
    if (!structuredError) {
      toastError(STRINGS.voices.previewError, {
        description: previewError ?? undefined,
      });
      return;
    }
    const failure = structuredError;
    // The real engine text (gpu_error) is far more useful than the generic
    // summary when a GPU attempt fails, so always prefer it when present.
    const detail = failure.gpuError || failure.message;
    if (failure.action?.type === "repair_runtime") {
      toastError("This model needs a quick repair", {
        description: detail,
        action: { label: "Open Models", onClick: () => navigate("/models") },
      });
      return;
    }
    if (failure.code === "variant_not_installed" || failure.code === "model_not_installed") {
      toastError("This voice needs a model that is not installed", {
        description: detail,
        action: { label: "Open Models", onClick: () => navigate("/models") },
      });
      return;
    }
    if (failure.code === "gpu_fallback_required") {
      // Shared dialog so every preview surface asks the same question.
      const fallback = extractGpuFallback(failure);
      if (!fallback) return;
      void (async () => {
        const ok = await confirmCpuFallback(confirm, fallback);
        if (ok) await retryWithCpuFallback();
      })();
      return;
    }
    const title =
      failure.code === "out_of_memory"
        ? "Not enough memory for this voice"
        : failure.code === "gpu_busy"
          ? "The GPU is busy with another job"
          : failure.code === "kernel_missing"
            ? "This engine is missing a required component"
            : failure.code === "invalid_input"
              ? "This voice request was rejected"
              : "Could not play voice sample";
    toastError(title, { description: detail });
  }, [
    previewError,
    structuredError,
    errorId,
    consumeError,
    toastError,
    navigate,
    confirm,
    retryWithCpuFallback,
  ]);

  const favoriteSet = useMemo(() => new Set(favoriteVoices), [favoriteVoices]);

  const languages = useMemo(() => extractAvailableLanguages(providers), [providers]);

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

  // Local engines first, then API providers, so each kind keeps a stable
  // position in the one flat list.
  const orderedGroups = useMemo(
    () =>
      [...groups].sort((a, b) => {
        const aApi = a.kind === "openai-compatible" ? 1 : 0;
        const bApi = b.kind === "openai-compatible" ? 1 : 0;
        return aApi - bApi;
      }),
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
    await queryClient.invalidateQueries({ queryKey: ["providers"] });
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
    await queryClient.invalidateQueries({ queryKey: ["cloned-voices"] });
    await queryClient.invalidateQueries({ queryKey: ["providers"] });
  };

  const invalidateDesigned = async (providerId: string) => {
    await queryClient.invalidateQueries({ queryKey: ["designed-voices", providerId] });
    await queryClient.invalidateQueries({ queryKey: ["providers"] });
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
      await invalidateDesigned(provider.id);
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

  const handleDuplicateDesigned = async (
    provider: ProviderDescriptor,
    voice: EnrichedVoiceItem,
  ) => {
    try {
      const res = await api.duplicateDesignedVoice(designedIdOf(voice));
      await invalidateDesigned(provider.id);
      success(`Duplicated "${voice.display_name}" as "${res.voice.name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to duplicate designed voice");
    }
  };

  const handleDeleteDesigned = async (
    provider: ProviderDescriptor,
    voice: EnrichedVoiceItem,
  ) => {
    const ok = await confirm({
      title: `Delete designed voice "${voice.display_name}"?`,
      description: "The saved voice and its description will be permanently deleted.",
      confirmLabel: "Delete voice",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.deleteDesignedVoice(designedIdOf(voice));
      await invalidateDesigned(provider.id);
      success(`Removed designed voice "${voice.display_name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to delete designed voice");
    }
  };

  return (
    <div className={cn("space-y-4", className)}>
      {/* Minimal Inline Filter Bar */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[200px] flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--c-ink-3)]" />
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
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded-xs p-1 text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer"
            >
              <X className="h-3.5 w-3.5" />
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
                  icon: <GenderIcon gender="female" className="h-3.5 w-3.5" />,
                  label: <span className="hidden sm:inline">Female</span>,
                },
                {
                  value: "male",
                  title: "Male voices",
                  ariaLabel: "Male voices",
                  icon: <GenderIcon gender="male" className="h-3.5 w-3.5" />,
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
                              "h-3.5 w-3.5 text-amber-500",
                              favoritesOnly && "fill-current",
                            )}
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
      ) : groups.length === 0 ? (
        <div className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] py-10 text-center space-y-1.5">
          <p className="text-sm font-medium text-[var(--c-ink)]">No voices match your filters</p>
          <p className="text-xs text-[var(--c-ink-2)]">
            Clear your search or filters to see all available voices.
          </p>
        </div>
      ) : (
        <ListSection>
          {orderedGroups.map((group) => {
            const pid = group.provider.id;
            const isExpanded = isFiltering ? true : Boolean(expandedMap[pid]);
            const isApi = group.kind === "openai-compatible";
            const isKokoro = pid === "kokoro";
            const supportsCloning = providerSupportsCapability(
              group.provider,
              "voice_cloning",
            );
            const supportsDesign = providerSupportsCapability(
              group.provider,
              "voice_design",
            );
            // The notice keys off what the model declares, not off the ready
            // variant: a clone-only engine whose runtime is not ready yet must
            // still explain itself and offer setup.
            const declaresCloning =
              (group.provider.capabilities ?? []).includes("voice_cloning") ||
              (group.provider.all_capabilities ?? []).includes("voice_cloning") ||
              (group.provider.variants ?? []).some((variant) =>
                (variant.capabilities ?? []).includes("voice_cloning"),
              );
            const variants = group.provider.variants ?? [];
            // Weights without a finished runtime are not usable yet, so only a
            // ready variant counts as set up.
            const isSetUp =
              variants.length === 0 ||
              variants.some((variant) => variant.ready ?? variant.installed);
            // Multi-variant local engines (such as Qwen3-TTS) keep preset
            // speakers in a separate checkpoint. Hide unplayable preset rows
            // when that preset variant is not installed yet, while keeping
            // any designed or cloned voices the user created.
            const presetVariants = !isApi
              ? variants.filter((variant) =>
                  (variant.capabilities ?? []).includes("preset_voices"),
                )
              : [];
            const presetVariantMissing =
              presetVariants.length > 0 &&
              !presetVariants.some((variant) => variant.ready ?? variant.installed);
            const missingPresetName = presetVariants[0]?.name || "the preset voices model";
            // Placeholder entries never reach a group (groupAndFilterVoices
            // drops them), so every row here is a real voice.
            const visibleVoices = presetVariantMissing
              ? group.voices.filter(
                  (voice) =>
                    voice.id.startsWith("clone:") || voice.id.startsWith("design:"),
                )
              : group.voices;
            const usableTotalVoices = presetVariantMissing
              ? visibleVoices.length
              : group.totalVoices;
            const providerVoices = (group.provider.voices ?? []).filter(
              (voice) => !isPlaceholderVoice(voice),
            );
            const hasPresetRows =
              !presetVariantMissing &&
              providerVoices.some(
                (voice) =>
                  !voice.id.startsWith("clone:") && !voice.id.startsWith("design:"),
              );
            const hasCloneRows = providerVoices.some((voice) =>
              voice.id.startsWith("clone:"),
            );
            const showNoPresetNotice =
              !presetVariantMissing &&
              declaresCloning &&
              !hasPresetRows &&
              !hasCloneRows;

            return (
              <section key={pid} className="px-4 py-1 sm:px-5">
                {/* Provider Header */}
                <div className="flex items-center justify-between gap-2 py-2.5">
                  <button
                    type="button"
                    onClick={() => handleToggleGroup(group.provider, isExpanded)}
                    aria-expanded={isExpanded}
                    className="flex min-w-0 flex-1 items-center gap-2.5 text-left cursor-pointer"
                  >
                    {isExpanded ? (
                      <ChevronDown className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" />
                    ) : (
                      <ChevronRight className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" />
                    )}
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center">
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
                    {isKokoro && onOpenVoiceMixer && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => onOpenVoiceMixer()}
                        aria-label={STRINGS.voices.voiceMixer}
                        title={STRINGS.voices.voiceMixer}
                        className="h-7 rounded-sm px-2.5 text-xs text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                      >
                        <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--c-accent)]" />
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
                        className="h-7 rounded-sm px-2.5 text-xs text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                      >
                        <Sparkles className="h-3.5 w-3.5 text-[var(--c-accent)]" />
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
                        className="h-7 rounded-sm px-2.5 text-xs text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                      >
                        <Mic className="h-3.5 w-3.5 text-[var(--c-accent)]" />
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
                        options={(group.provider.models ?? []).map((model) => ({
                          value: model.id,
                          label: model.name || model.id,
                          icon: (
                            <Layers className="h-3.5 w-3.5 shrink-0 text-[var(--c-accent)]" />
                          ),
                        }))}
                      />
                    )}

                    {onConfigureProvider && group.provider.id !== "kokoro" && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => onConfigureProvider(group.provider)}
                        title={`${group.displayName} settings`}
                        aria-label={`${group.displayName} settings`}
                        className="h-7 rounded-sm px-2.5 text-xs text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                      >
                        <Settings className="h-3.5 w-3.5" />
                        <span className="hidden sm:inline">Settings</span>
                      </Button>
                    )}
                  </div>
                </div>

                {/* Hairline Voice Rows (selected uses the sidebar nav active fill) */}
                {isExpanded && (
                  <div className="space-y-1 pb-3 pl-5 sm:pl-7">
                    {presetVariantMissing && (
                      <p className="text-xs leading-relaxed text-[var(--c-ink-2)]">
                        Built-in preset voices require{" "}
                        <span className="font-medium text-[var(--c-ink)]">
                          {missingPresetName}
                        </span>
                        .{" "}
                        <button
                          type="button"
                          onClick={() => navigate("/models")}
                          className="ds-focus inline-flex cursor-pointer items-center px-0.5 font-medium text-[var(--c-accent)] underline underline-offset-2 transition-colors hover:text-[var(--c-ink)]"
                        >
                          Install in Models
                        </button>
                        {supportsDesign && onOpenVoiceDesigner && (
                          <>
                            {" or "}
                            <button
                              type="button"
                              onClick={() => onOpenVoiceDesigner(group.provider)}
                              className="ds-focus inline-flex cursor-pointer items-center px-0.5 font-medium text-[var(--c-accent)] underline underline-offset-2 transition-colors hover:text-[var(--c-ink)]"
                            >
                              Design a voice
                            </button>
                          </>
                        )}
                        {supportsCloning && onOpenVoiceCloner && (
                          <>
                            {" or "}
                            <button
                              type="button"
                              onClick={() => onOpenVoiceCloner(group.provider)}
                              className="ds-focus inline-flex cursor-pointer items-center px-0.5 font-medium text-[var(--c-accent)] underline underline-offset-2 transition-colors hover:text-[var(--c-ink)]"
                            >
                              Clone a voice
                            </button>
                          </>
                        )}
                        .
                      </p>
                    )}
                    {showNoPresetNotice && (
                      <NoPresetVoicesNotice
                        engineName={group.displayName}
                        isSetUp={isSetUp}
                        onSetUp={() => navigate("/models")}
                        onCloneVoice={
                          onOpenVoiceCloner
                            ? () => onOpenVoiceCloner(group.provider)
                            : undefined
                        }
                      />
                    )}
                    {!showNoPresetNotice &&
                      !presetVariantMissing &&
                      visibleVoices.length === 0 && (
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
                          supertonic_total_steps: supertonicSteps,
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
                          onClick={() => {
                            if (mode === "page") {
                              handleSetNarrator(v);
                            } else {
                              onSelectVoice?.(v);
                            }
                          }}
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
                            title={isPlaying ? "Stop preview" : "Preview voice"}
                            className={cn(
                              "flex h-7 w-7 shrink-0 items-center justify-center rounded-full transition-colors cursor-pointer ds-focus",
                              isPlaying
                                ? "bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                                : "bg-[var(--c-primary)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary-hover)]"
                            )}
                          >
                            {isLoading ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : isPlaying ? (
                              <Square className="h-2.5 w-2.5 fill-current" />
                            ) : (
                              <Play className="h-3 w-3 ml-0.5 fill-current" />
                            )}
                          </button>

                          {/* Voice info (click bubbles to the row handler:
                              sets this voice as narrator on the page,
                              selects it in the picker popup). */}
                          <button
                            type="button"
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
                                  />
                                  <span>{cleanAccent}</span>
                                </span>
                              )}
                              {/* Profiles carry gender "Mixed" internally; the
                                  Custom Mix label above already says it. */}
                              {v.gender && !v.isProfile && (
                                <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap">
                                  <GenderIcon gender={v.gender} className="h-3 w-3" />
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
                                className="flex h-7 w-7 items-center justify-center rounded-sm text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer ds-focus"
                              >
                                <Pencil className="h-3.5 w-3.5" />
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
                                className="flex h-7 w-7 items-center justify-center rounded-sm text-[var(--c-ink-3)] hover:bg-red-500/10 hover:text-red-500 cursor-pointer ds-focus"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            )}

                            {v.id.startsWith("clone:") && (
                              <div onClick={(e) => e.stopPropagation()}>
                                <ActionMenu
                                  ariaLabel={`Actions for "${v.display_name || v.id}"`}
                                  triggerClassName="h-7 w-7 rounded-sm"
                                  items={[
                                    {
                                      id: "rename",
                                      label: "Rename",
                                      icon: <Pencil className="h-3.5 w-3.5" />,
                                      onSelect: () => void handleRenameClone(v),
                                    },
                                    {
                                      id: "replace",
                                      label: "Replace sample",
                                      icon: <Upload className="h-3.5 w-3.5" />,
                                      onSelect: () =>
                                        handleReplaceCloneSample(group.provider, v),
                                    },
                                    {
                                      id: "duplicate",
                                      label: "Duplicate",
                                      icon: <Copy className="h-3.5 w-3.5" />,
                                      onSelect: () => void handleDuplicateClone(v),
                                    },
                                    {
                                      id: "export",
                                      label: "Export WAV",
                                      icon: <Download className="h-3.5 w-3.5" />,
                                      onSelect: () => handleExportClone(v),
                                    },
                                    {
                                      id: "delete",
                                      label: "Delete",
                                      icon: <Trash2 className="h-3.5 w-3.5" />,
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
                                  triggerClassName="h-7 w-7 rounded-sm"
                                  items={[
                                    {
                                      id: "rename",
                                      label: "Rename",
                                      icon: <Pencil className="h-3.5 w-3.5" />,
                                      onSelect: () =>
                                        void handleRenameDesigned(group.provider, v),
                                    },
                                    {
                                      id: "edit",
                                      label: "Edit",
                                      icon: <Sparkles className="h-3.5 w-3.5" />,
                                      onSelect: () =>
                                        void handleEditDesigned(group.provider, v),
                                    },
                                    {
                                      id: "duplicate",
                                      label: "Duplicate",
                                      icon: <Copy className="h-3.5 w-3.5" />,
                                      onSelect: () =>
                                        void handleDuplicateDesigned(group.provider, v),
                                    },
                                    {
                                      id: "delete",
                                      label: "Delete",
                                      icon: <Trash2 className="h-3.5 w-3.5" />,
                                      destructive: true,
                                      onSelect: () =>
                                        void handleDeleteDesigned(group.provider, v),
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
                                    triggerClassName="h-7 w-7 rounded-sm"
                                    items={[
                                      {
                                        id: "direction",
                                        label: v.instruct?.trim()
                                          ? "Edit voice direction"
                                          : "Set voice direction",
                                        icon: <SlidersHorizontal className="h-3.5 w-3.5" />,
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
                                              icon: <X className="h-3.5 w-3.5" />,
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
                                title={v.isFavorite ? "Remove from favorites" : "Favorite"}
                                className={cn(
                                  "flex h-7 w-7 items-center justify-center rounded-sm transition-colors cursor-pointer ds-focus",
                                  v.isFavorite
                                    ? "text-amber-500 hover:bg-amber-500/10"
                                    : "text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
                                )}
                              >
                                <Star
                                  className={cn("h-3.5 w-3.5", v.isFavorite && "fill-current")}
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
