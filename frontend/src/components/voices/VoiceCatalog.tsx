import { useEffect, useMemo, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Cpu,
  Globe,
  Layers,
  Loader2,
  Pencil,
  Play,
  Search,
  Settings,
  SlidersHorizontal,
  Square,
  Star,
  Trash2,
  X,
} from "lucide-react";
import type { ProviderDescriptor } from "../../api/types";
import { STRINGS } from "../../i18n/strings";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { Button, Input, ListRow, SegmentedControl, cn } from "../ui";
import { LanguageSelect } from "./LanguageSelect";
import {
  GenderIcon,
  LanguageFlagIcon,
  formatLanguageBadgeLabel,
} from "./VoiceIcons";
import {
  extractAvailableLanguages,
  groupAndFilterVoices,
  isVoiceSelected,
  makeVoiceKey,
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
  supertonicSpeed?: number;
  mode?: "picker" | "page";
  showFilters?: boolean;
  onSelectVoice?: (voice: EnrichedVoiceItem) => void;
  onToggleFavorite?: (voiceKey: string) => void;
  onOpenVoiceMixer?: (profileName?: string) => void;
  onDeleteProfile?: (profileName: string) => void;
  onConfigureProvider?: (provider: ProviderDescriptor) => void;
  className?: string;
}

/**
 * Single shared Voice Catalog powering both the Voices page and the
 * "Choose Voice & Provider" modal with Settings-matched surface containers,
 * colored language/gender icons, filled preview buttons, and active-fill
 * selected rows (with the shared "Selected" label) in both modes.
 */
export function VoiceCatalog({
  providers,
  profiles = {},
  selectedProviderId,
  selectedVoiceId,
  favoriteVoices = [],
  sampleText = "Hello! This is a quick sample of my narrator voice.",
  supertonicSteps = 8,
  supertonicSpeed = 1.05,
  mode = "picker",
  showFilters = true,
  onSelectVoice,
  onToggleFavorite,
  onOpenVoiceMixer,
  onDeleteProfile,
  onConfigureProvider,
  className,
}: VoiceCatalogProps) {
  const { error: toastError } = useToast();
  const {
    playingKey,
    loadingKey,
    error: previewError,
    togglePreview,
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
  const [collapsedMap, setCollapsedMap] = useState<Record<string, boolean>>({});
  // Per-provider chosen model for multi-model API providers (the Models
  // button in each group header, mirroring the Kokoro Voice Mixer entry).
  const [modelChoices, setModelChoices] = useState<Record<string, string>>({});
  const [openMenuPid, setOpenMenuPid] = useState<string | null>(null);

  // Close the Models dropdown on outside click or Escape.
  useEffect(() => {
    if (!openMenuPid) return;
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as HTMLElement | null;
      if (!target?.closest(`[data-models-for="${openMenuPid}"]`)) {
        setOpenMenuPid(null);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpenMenuPid(null);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [openMenuPid]);

  useEffect(() => {
    if (previewError) {
      toastError(STRINGS.voices.previewError, { description: previewError });
      clearError();
    }
  }, [previewError, toastError, clearError]);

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

  const isFiltering =
    search.trim().length > 0 ||
    languageFilter !== "all" ||
    genderFilter !== "all" ||
    favoritesOnly;

  const resolvePreviewLanguage = (voice: EnrichedVoiceItem): string => {
    if (voice.providerId === "supertonic") {
      if (languageFilter !== "all") return languageFilter;
      return "en-US";
    }
    return voice.language || "en-US";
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
          {groups.map((group) => {
            const pid = group.provider.id;
            const isExpanded = isFiltering ? true : !collapsedMap[pid];
            const isApi = group.kind === "openai-compatible";
            const isKokoro = pid === "kokoro";

            return (
              <section key={pid} className="px-4 py-1 sm:px-5">
                {/* Provider Header */}
                <div className="flex items-center justify-between gap-2 py-2.5">
                  <button
                    type="button"
                    onClick={() =>
                      setCollapsedMap((prev) => ({ ...prev, [pid]: !prev[pid] }))
                    }
                    aria-expanded={isExpanded}
                    className="flex min-w-0 flex-1 items-center gap-2.5 text-left cursor-pointer"
                  >
                    {isExpanded ? (
                      <ChevronDown className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" />
                    ) : (
                      <ChevronRight className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" />
                    )}
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center text-[var(--c-ink-2)]">
                      {isApi ? (
                        <Globe className="h-3.5 w-3.5 text-emerald-500" />
                      ) : (
                        <Cpu className="h-3.5 w-3.5 text-emerald-400" />
                      )}
                    </span>
                    <div className="flex min-w-0 items-baseline gap-2">
                      <span className="truncate text-[13.5px] font-semibold text-[var(--c-ink)]">
                        {group.displayName}
                      </span>
                      <span className="font-mono text-[11px] text-[var(--c-ink-3)]">
                        {group.voices.length}
                        {group.voices.length !== group.totalVoices ? `/${group.totalVoices}` : ""}
                      </span>
                      {isApi && (
                        <span className="text-[11px] font-medium text-emerald-500">API</span>
                      )}
                    </div>
                  </button>

                  <div className="flex shrink-0 items-center gap-1">
                    {isKokoro && onOpenVoiceMixer && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => onOpenVoiceMixer()}
                        className="h-7 rounded-sm px-2.5 text-xs text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                      >
                        <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--c-accent)]" />
                        {STRINGS.voices.voiceMixer}
                      </Button>
                    )}

                    {isApi && (group.provider.models?.length ?? 0) > 1 && (
                      <div className="relative" data-models-for={pid}>
                        <Button
                          size="sm"
                          variant="ghost"
                          aria-expanded={openMenuPid === pid}
                          aria-haspopup="menu"
                          aria-label={`${group.displayName} models`}
                          title={`Model: ${group.provider.models?.find((m) => m.id === resolvedModelByProvider[pid])?.name || resolvedModelByProvider[pid] || ""}`}
                          onClick={() =>
                            setOpenMenuPid((prev) => (prev === pid ? null : pid))
                          }
                          className="h-7 rounded-sm px-2.5 text-xs text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                        >
                          <Layers className="h-3.5 w-3.5 text-[var(--c-accent)]" />
                          Models
                        </Button>
                        {openMenuPid === pid && (
                          <div
                            role="menu"
                            aria-label={`${group.displayName} model`}
                            className="absolute right-0 top-full z-30 mt-1 w-80 max-w-[80vw] space-y-0.5 rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] p-1"
                          >
                            {(group.provider.models ?? []).map((model) => {
                              const active = resolvedModelByProvider[pid] === model.id;
                              return (
                                <button
                                  key={model.id}
                                  type="button"
                                  role="menuitemradio"
                                  aria-checked={active}
                                  onClick={() => {
                                    setModelChoices((prev) => ({ ...prev, [pid]: model.id }));
                                    setOpenMenuPid(null);
                                  }}
                                  className={cn(
                                    "flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left cursor-pointer ds-focus",
                                    active
                                      ? "bg-[var(--c-active)]"
                                      : "hover:bg-[var(--c-hover)]",
                                  )}
                                >
                                  <span className="min-w-0 flex-1 truncate text-xs font-medium text-[var(--c-ink)]">
                                    {model.name || model.id}
                                  </span>
                                  <span className="truncate font-mono text-[11px] text-[var(--c-ink-3)]">
                                    {model.id}
                                  </span>
                                  {active && (
                                    <Check className="h-3.5 w-3.5 shrink-0 text-[var(--c-accent)]" />
                                  )}
                                </button>
                              );
                            })}
                          </div>
                        )}
                      </div>
                    )}

                    {onConfigureProvider && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => onConfigureProvider(group.provider)}
                        title={`${group.displayName} settings`}
                        aria-label={`${group.displayName} settings`}
                        className="h-7 rounded-sm px-2.5 text-xs text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                      >
                        <Settings className="h-3.5 w-3.5" />
                        Settings
                      </Button>
                    )}
                  </div>
                </div>

                {/* Hairline Voice Rows (selected uses the sidebar nav active fill) */}
                {isExpanded && group.voices.length > 0 && (
                  <div className="space-y-1 pb-3 pl-5 sm:pl-7">
                    {group.voices.map((v) => {
                      const voiceKey = makeVoiceKey(v.providerId, v.id);
                      const isSelected = isVoiceSelected(
                        v,
                        effectiveProviderId,
                        effectiveVoiceId,
                      );
                      const isPlaying = playingKey === voiceKey;
                      const isLoading = loadingKey === voiceKey;
                      const previewVoice = v.isProfile && v.formula ? v.formula : v.id;
                      const toggleVoicePreview = () => {
                        void togglePreview(voiceKey, {
                          text: sampleText.trim() || "Hello! This is a quick voice preview.",
                          voice: previewVoice,
                          language: resolvePreviewLanguage(v),
                          speed: v.providerId === "supertonic" ? supertonicSpeed : 1.0,
                          tts_provider: v.providerId,
                          tts_model: v.modelId,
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
                          {/* Emerald Preview Button */}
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
                                <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap text-[11px] font-medium text-amber-400">
                                  <GenderIcon gender="Mixed" className="h-3 w-3" />
                                  Custom Mix
                                </span>
                              ) : (
                                <span className="truncate font-mono text-[11px] text-[var(--c-ink-3)]">
                                  {v.id}
                                </span>
                              )}
                            </div>
                            <div className="mt-0.5 flex items-center gap-2 overflow-hidden text-[11.5px] text-[var(--c-ink-3)]">
                              <span className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap">
                                <LanguageFlagIcon
                                  code={v.language}
                                  label={v.language_label || cleanAccent}
                                />
                                <span>{cleanAccent}</span>
                              </span>
                              {/* Profiles carry gender "Mixed" internally; the
                                  Custom Mix label above already says it. */}
                              {v.gender && !v.isProfile && (
                                <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap">
                                  <GenderIcon gender={v.gender} className="h-3 w-3" />
                                  <span>{v.gender}</span>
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
