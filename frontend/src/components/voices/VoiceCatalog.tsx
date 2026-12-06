import { useEffect, useMemo, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Cpu,
  Globe,
  Loader2,
  Pencil,
  Play,
  Plus,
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
import { Squircle } from "../../lib/squircle";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { Button, cn } from "../ui";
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
  onAddApiProvider?: () => void;
  className?: string;
}

/**
 * Single shared Voice Catalog powering both the Voices page and the
 * "Choose Voice & Provider" modal with Settings-matched surface containers,
 * colored language/gender icons, accent preview buttons, and outline-only
 * active voice selection without row height shift.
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
  onAddApiProvider,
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
  const [collapsedMap, setCollapsedMap] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (previewError) {
      toastError(STRINGS.voices.previewError, { description: previewError });
      clearError();
    }
  }, [previewError, toastError, clearError]);

  const favoriteSet = useMemo(() => new Set(favoriteVoices), [favoriteVoices]);
  const languages = useMemo(() => extractAvailableLanguages(providers), [providers]);

  const groups = useMemo(
    () =>
      groupAndFilterVoices(
        providers,
        {
          search,
          language: languageFilter,
          gender: genderFilter,
          favoritesOnly,
        },
        favoriteSet,
        profiles
      ),
    [providers, search, languageFilter, genderFilter, favoritesOnly, favoriteSet, profiles]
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
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={STRINGS.voices.searchPlaceholder}
            aria-label={STRINGS.voices.searchPlaceholder}
            className="h-9 w-full rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] pl-8 pr-8 text-[13px] text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)] focus:border-[var(--c-accent)] focus:outline-none transition-colors"
          />
          {search && (
            <button
              type="button"
              onClick={() => setSearch("")}
              aria-label="Clear voice search"
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded-md p-1 text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer"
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

            <div
              role="group"
              aria-label="Filter by gender"
              className="inline-flex h-9 items-center rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] p-0.5 text-xs"
            >
              <button
                type="button"
                onClick={() => setGenderFilter("all")}
                className={cn(
                  "h-full rounded-lg px-2.5 text-[11.5px] font-medium transition-colors cursor-pointer",
                  genderFilter === "all"
                    ? "bg-[var(--c-elevated)] text-[var(--c-ink)]"
                    : "text-[var(--c-ink-3)] hover:text-[var(--c-ink)]"
                )}
              >
                All
              </button>
              <button
                type="button"
                onClick={() => setGenderFilter("female")}
                title="Female voices"
                aria-label="Female voices"
                className={cn(
                  "inline-flex h-full items-center gap-1 rounded-lg px-2.5 text-[11.5px] font-medium transition-colors cursor-pointer",
                  genderFilter === "female"
                    ? "bg-[var(--c-elevated)] text-[var(--c-ink)]"
                    : "text-[var(--c-ink-3)] hover:text-[var(--c-ink)]"
                )}
              >
                <GenderIcon gender="female" className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Female</span>
              </button>
              <button
                type="button"
                onClick={() => setGenderFilter("male")}
                title="Male voices"
                aria-label="Male voices"
                className={cn(
                  "inline-flex h-full items-center gap-1 rounded-lg px-2.5 text-[11.5px] font-medium transition-colors cursor-pointer",
                  genderFilter === "male"
                    ? "bg-[var(--c-elevated)] text-[var(--c-ink)]"
                    : "text-[var(--c-ink-3)] hover:text-[var(--c-ink)]"
                )}
              >
                <GenderIcon gender="male" className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Male</span>
              </button>
            </div>

            {onToggleFavorite && (
              <button
                type="button"
                onClick={() => setFavoritesOnly((prev) => !prev)}
                title={STRINGS.voices.favoritesOnly}
                aria-label={STRINGS.voices.favoritesOnly}
                className={cn(
                  "inline-flex h-9 items-center gap-1.5 rounded-xl border px-3 text-xs font-medium transition-colors cursor-pointer",
                  favoritesOnly
                    ? "border-amber-500/45 bg-amber-500/12 text-amber-400"
                    : "border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                )}
              >
                <Star className={cn("h-3.5 w-3.5", favoritesOnly && "fill-current")} />
                <span className="hidden sm:inline">{STRINGS.voices.favoritesOnly}</span>
              </button>
            )}

            {mode === "picker" && onAddApiProvider && (
              <Button
                size="sm"
                variant="secondary"
                onClick={onAddApiProvider}
                className="h-9 rounded-xl text-xs"
              >
                <Plus className="h-3.5 w-3.5" />
                {STRINGS.voices.addApiProvider}
              </Button>
            )}
          </>
        )}
      </div>

      {/* Collapsible Provider Sections on Unified Surface Card */}
      {groups.length === 0 ? (
        <Squircle
          radius={16}
          borderWidth={1}
          borderColor="var(--c-border)"
          className="bg-[var(--c-surface)] py-10 text-center space-y-1.5"
        >
          <p className="text-sm font-medium text-[var(--c-ink)]">No voices match your filters</p>
          <p className="text-xs text-[var(--c-ink-2)]">
            Clear your search or filters to see all available voices.
          </p>
        </Squircle>
      ) : (
        <Squircle
          radius={16}
          borderWidth={1}
          borderColor="var(--c-border)"
          className="bg-[var(--c-surface)] divide-y divide-[var(--c-border)]"
        >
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
                        <Globe className="h-3.5 w-3.5 text-[var(--c-accent)]" />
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
                        <span className="text-[11px] font-medium text-[var(--c-accent)]">API</span>
                      )}
                    </div>
                  </button>

                  <div className="flex shrink-0 items-center gap-1">
                    {isKokoro && onOpenVoiceMixer && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => onOpenVoiceMixer()}
                        className="h-7 rounded-lg px-2.5 text-xs text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                      >
                        <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--c-accent)]" />
                        {STRINGS.voices.voiceMixer}
                      </Button>
                    )}

                    {onConfigureProvider && (
                      <button
                        type="button"
                        onClick={() => onConfigureProvider(group.provider)}
                        title={`${group.displayName} settings`}
                        aria-label={`${group.displayName} settings`}
                        className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] transition-colors cursor-pointer"
                      >
                        <Settings className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>

                {/* Hairline Voice Rows (Selected outlined via inset ring with zero height change) */}
                {isExpanded && group.voices.length > 0 && (
                  <div className="space-y-1 pb-3 pl-5 sm:pl-7">
                    {group.voices.map((v) => {
                      const voiceKey = makeVoiceKey(v.providerId, v.id);
                      const isSelected = isVoiceSelected(
                        v,
                        selectedProviderId,
                        selectedVoiceId
                      );
                      const isPlaying = playingKey === voiceKey;
                      const isLoading = loadingKey === voiceKey;
                      const previewVoice = v.isProfile && v.formula ? v.formula : v.id;
                      const cleanAccent = formatLanguageBadgeLabel(
                        v.language,
                        v.accentLabel
                      );

                      return (
                        <div
                          key={voiceKey}
                          className={cn(
                            "group flex items-center gap-3 rounded-xl px-2.5 py-2 transition-colors",
                            isSelected
                              ? "ring-1 ring-inset ring-[var(--c-accent)] bg-[var(--c-accent-soft)]/25"
                              : "hover:bg-[var(--c-hover)]"
                          )}
                        >
                          {/* Emerald Preview Button */}
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              void togglePreview(voiceKey, {
                                text: sampleText.trim() || "Hello! This is a quick voice preview.",
                                voice: previewVoice,
                                language: resolvePreviewLanguage(v),
                                speed: v.providerId === "supertonic" ? supertonicSpeed : 1.0,
                                tts_provider: v.providerId,
                                tts_model: v.modelId,
                                supertonic_total_steps: supertonicSteps,
                              });
                            }}
                            aria-label={
                              isPlaying
                                ? `Stop preview for ${v.display_name}`
                                : `Preview ${v.display_name}`
                            }
                            title={isPlaying ? "Stop preview" : "Preview voice"}
                            className={cn(
                              "flex h-7 w-7 shrink-0 items-center justify-center rounded-full transition-colors cursor-pointer",
                              isPlaying
                                ? "bg-[var(--c-accent)] text-white"
                                : "bg-[var(--c-accent-soft)] text-[var(--c-accent)] hover:bg-[var(--c-accent)]/25"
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

                          {/* Clickable Voice Info with Colored Flag & Gender Icons */}
                          <button
                            type="button"
                            onClick={() => onSelectVoice?.(v)}
                            className="min-w-0 flex-1 text-left cursor-pointer"
                          >
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="truncate text-[13px] font-medium text-[var(--c-ink)]">
                                {v.display_name || v.id}
                              </span>
                              {v.isProfile ? (
                                <span className="text-[11px] font-medium text-amber-400">
                                  Custom Mix
                                </span>
                              ) : (
                                <span className="font-mono text-[11px] text-[var(--c-ink-3)]">
                                  {v.id}
                                </span>
                              )}
                            </div>
                            <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11.5px] text-[var(--c-ink-3)]">
                              <span className="inline-flex items-center gap-1.5">
                                <LanguageFlagIcon
                                  code={v.language}
                                  label={v.language_label || cleanAccent}
                                />
                                <span>{cleanAccent}</span>
                              </span>
                              {v.gender && (
                                <span className="inline-flex items-center gap-1">
                                  <GenderIcon gender={v.gender} className="h-3 w-3" />
                                  <span>{v.gender}</span>
                                </span>
                              )}
                              {v.isProfile && v.formula && (
                                <span className="truncate max-w-60 font-mono text-[10.5px] opacity-80">
                                  {v.formula}
                                </span>
                              )}
                            </div>
                          </button>

                          {/* Row Actions */}
                          <div className="flex shrink-0 items-center gap-1">
                            {mode === "page" && onSelectVoice && !isSelected && (
                              <Button
                                size="sm"
                                variant="ghost"
                                onClick={() => onSelectVoice(v)}
                                className="h-7 rounded-lg px-2 text-[11.5px] opacity-0 group-hover:opacity-100 focus:opacity-100 transition-opacity"
                              >
                                {STRINGS.voices.useAsCurrent}
                              </Button>
                            )}

                            {v.isProfile && v.profileName && onOpenVoiceMixer && (
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  onOpenVoiceMixer(v.profileName);
                                }}
                                title={`Edit ${v.display_name} in Voice Mixer`}
                                aria-label={`Edit ${v.display_name}`}
                                className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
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
                                className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--c-ink-3)] hover:bg-red-500/10 hover:text-red-500 cursor-pointer"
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
                                  "flex h-7 w-7 items-center justify-center rounded-lg transition-colors cursor-pointer",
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
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            );
          })}
        </Squircle>
      )}
    </div>
  );
}
