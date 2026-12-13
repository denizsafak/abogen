import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  ChevronDown,
  ChevronRight,
  Cpu,
  Cloud,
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
  X,
} from "lucide-react";
import { api, type ProviderDescriptor } from "../../api/client";
import { STRINGS } from "../../i18n/strings";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { Button, Dropdown, Input, ListRow, SegmentedControl, cn, useDialog } from "../ui";
import { LanguageSelect } from "./LanguageSelect";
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
  isApiProvider,
  isVoiceSelected,
  makeVoiceKey,
  providerSupportsCapability,
  type EnrichedVoiceItem,
  type KokoroProfileEntry,
} from "./voiceUtils";

export interface VoiceCatalogProps {
  providers: ProviderDescriptor[];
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
  onOpenVoiceCloner?: (provider: ProviderDescriptor) => void;
  onOpenVoiceDesigner?: (provider: ProviderDescriptor) => void;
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
  const { confirm } = useDialog();
  const { error: toastError } = useToast();
  const { values: settingValues } = useSettings();
  const appLanguage = String(settingValues.language || "en-US");
  const {
    playingKey,
    loadingKey,
    error: previewError,
    stage,
    structuredError,
    togglePreview,
    retryWithCpuFallback,
    clearError,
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

  // Unstructured failures (transport, playback) fall back to one short toast.
  // Structured engine failures are handled below with the action they carry.
  useEffect(() => {
    if (previewError && !structuredError) {
      toastError(STRINGS.voices.previewError, { description: previewError });
      clearError();
    }
  }, [previewError, structuredError, toastError, clearError]);

  // Structured engine failures carry the action the user can take: install
  // the missing weights, confirm the slower CPU retry, or a plain message.
  useEffect(() => {
    if (!structuredError) return;
    const failure = structuredError;
    clearError();
    if (failure.code === "variant_not_installed" || failure.code === "model_not_installed") {
      toastError("This voice needs a model that is not installed", {
        description: failure.message,
        action: { label: "Open Models", onClick: () => navigate("/models") },
      });
      return;
    }
    if (failure.code === "gpu_fallback_required") {
      const seconds = failure.estimatedCpuSeconds;
      const estimate =
        typeof seconds === "number" && seconds > 0
          ? `Switching to CPU will take about ${Math.max(1, Math.round(seconds))}s.`
          : "Switching to CPU may be slower.";
      void (async () => {
        const ok = await confirm({
          title: "Run this preview on the CPU?",
          description: `This GPU attempt failed. ${estimate} Run on CPU?`,
          confirmLabel: "Run on CPU",
          cancelLabel: "Not now",
        });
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
    toastError(title, { description: failure.message });
  }, [structuredError, clearError, toastError, navigate, confirm, retryWithCpuFallback]);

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

  // Expanding a local engine preloads its weights in the background so the
  // first preview starts generating instead of loading. Failures stay silent:
  // warm-up is an optimization, never a visible error.
  const warmUpProvider = (provider: ProviderDescriptor) => {
    if (isApiProvider(provider)) return;
    const variants = provider.variants ?? [];
    const target =
      variants.find((variant) => variant.id === provider.active_variant && variant.ready) ??
      variants.find((variant) => variant.ready) ??
      variants.find((variant) => variant.installed);
    if (!target) return;
    void api
      .warmupVoiceEngine({ engine_id: provider.id, variant_id: target.id })
      .catch(() => undefined);
  };

  const handleToggleGroup = (provider: ProviderDescriptor, isExpanded: boolean) => {
    const next = !isExpanded;
    setExpandedMap((prev) => ({ ...prev, [provider.id]: next }));
    if (next) warmUpProvider(provider);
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
      {groups.length === 0 ? (
        <div className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] py-10 text-center space-y-1.5">
          <p className="text-sm font-medium text-[var(--c-ink)]">No voices match your filters</p>
          <p className="text-xs text-[var(--c-ink-2)]">
            Clear your search or filters to see all available voices.
          </p>
        </div>
      ) : (
        <div className="corner-outer-lg overflow-hidden rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] divide-y divide-[var(--c-border)]">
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
            // Engines that only clone from a reference recording advertise a
            // placeholder "voice"; it is a notice, never a selectable voice.
            const referenceOnlyVoice = group.voices.find(
              (voice) =>
                (voice.display_name || voice.id || "").trim() ===
                "Reference Voice Required",
            );
            const visibleVoices = referenceOnlyVoice
              ? group.voices.filter((voice) => voice !== referenceOnlyVoice)
              : group.voices;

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
                        <Cpu className="h-3.5 w-3.5 text-[var(--c-ink-2)]" />
                      )}
                    </span>
                    <div className="flex min-w-0 items-baseline gap-2">
                      <span className="min-w-0 truncate text-[13.5px] font-semibold text-[var(--c-ink)]">
                        {group.displayName}
                      </span>
                      <span className="shrink-0 whitespace-nowrap font-mono text-[11px] text-[var(--c-ink-3)]">
                        {group.voices.length}
                        {group.voices.length !== group.totalVoices ? `/${group.totalVoices}` : ""}
                      </span>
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
                {isExpanded && referenceOnlyVoice && supportsCloning && (
                  <div className="mb-2 flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--c-border)] px-3 py-2 sm:ml-7">
                    <p className="min-w-0 text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
                      This model clones a voice from your own reference recording.
                      Add one to use it.
                    </p>
                    {onOpenVoiceCloner && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => onOpenVoiceCloner(group.provider)}
                      >
                        Add reference voice
                      </Button>
                    )}
                  </div>
                )}

                {isExpanded && visibleVoices.length > 0 && (
                  <div className="space-y-1 pb-3 pl-5 sm:pl-7">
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
        </div>
      )}
    </div>
  );
}
