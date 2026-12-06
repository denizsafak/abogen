import { useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Cpu,
  Globe,
  Loader2,
  MoreHorizontal,
  Play,
  Plus,
  Search,
  SlidersHorizontal,
  Sparkles,
  Square,
  Star,
  X,
} from "lucide-react";
import type { ProviderDescriptor } from "../../api/types";
import { STRINGS } from "../../i18n/strings";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { Badge, Button, Select, Switch, cn } from "../ui";
import {
  extractAvailableLanguages,
  groupAndFilterVoices,
  makeVoiceKey,
  type EnrichedVoiceItem,
} from "./voiceUtils";

export interface ProviderVoiceAccordionProps {
  providers: ProviderDescriptor[];
  selectedProviderId?: string;
  selectedVoiceId?: string;
  favoriteVoices?: string[];
  disabledVoices?: string[];
  sampleText?: string;
  mode?: "picker" | "catalog";
  showFilters?: boolean;
  onSelectVoice?: (voice: EnrichedVoiceItem) => void;
  onToggleFavorite?: (voiceKey: string) => void;
  onToggleEnabled?: (voiceKey: string, nextEnabled: boolean) => void;
  onBlendProvider?: (providerId: string) => void;
  onConfigureProvider?: (provider: ProviderDescriptor) => void;
  onAddApiProvider?: () => void;
  className?: string;
}

/**
 * Unified Provider -> Voices collapsible accordion list used by both the
 * Voices catalog page and the VoicePickerModal across the studio.
 */
export function ProviderVoiceAccordion({
  providers,
  selectedProviderId,
  selectedVoiceId,
  favoriteVoices = [],
  disabledVoices = [],
  sampleText = "Hello! This is a quick sample of my narrator voice.",
  mode = "picker",
  showFilters = true,
  onSelectVoice,
  onToggleFavorite,
  onToggleEnabled,
  onBlendProvider,
  onConfigureProvider,
  onAddApiProvider,
  className,
}: ProviderVoiceAccordionProps) {
  const { playingKey, loadingKey, error: previewError, togglePreview } = useVoicePreview();
  const [search, setSearch] = useState("");
  const [languageFilter, setLanguageFilter] = useState("all");
  const [genderFilter, setGenderFilter] = useState("all");
  const [favoritesOnly, setFavoritesOnly] = useState(false);
  const [showDisabled, setShowDisabled] = useState(mode === "catalog");
  const [collapsedMap, setCollapsedMap] = useState<Record<string, boolean>>({});
  const [menuProviderId, setMenuProviderId] = useState<string | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!menuProviderId) return;
    const onDown = (e: MouseEvent) => {
      if (!menuRef.current?.contains(e.target as Node)) {
        setMenuProviderId(null);
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [menuProviderId]);

  const favoriteSet = useMemo(() => new Set(favoriteVoices), [favoriteVoices]);
  const disabledSet = useMemo(() => new Set(disabledVoices), [disabledVoices]);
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
          showDisabled,
        },
        favoriteSet,
        disabledSet
      ),
    [providers, search, languageFilter, genderFilter, favoritesOnly, showDisabled, favoriteSet, disabledSet]
  );

  const isFiltering =
    search.trim().length > 0 ||
    languageFilter !== "all" ||
    genderFilter !== "all" ||
    favoritesOnly;

  return (
    <div className={cn("space-y-3", className)}>
      {/* Search & Filter Strip */}
      <div className="space-y-2.5">
        <div className="relative">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--c-ink-3)]" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={STRINGS.voices.searchPlaceholder}
            aria-label={STRINGS.voices.searchPlaceholder}
            className="h-10 w-full rounded-xl border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/60 pl-9 pr-9 text-[13px] text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)] focus:border-[var(--c-accent)] focus:bg-[var(--c-surface)] focus:outline-none transition-colors"
          />
          {search && (
            <button
              type="button"
              onClick={() => setSearch("")}
              aria-label="Clear voice search"
              className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md p-1 text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {showFilters && (
          <div className="flex flex-wrap items-center gap-2">
            <Select
              value={languageFilter}
              onChange={(e) => setLanguageFilter(e.target.value)}
              aria-label="Filter by language"
              className="h-8 w-auto min-w-34 rounded-full px-3 text-xs"
            >
              <option value="all">{STRINGS.voices.allLanguages}</option>
              {languages.map((lang) => (
                <option key={lang.code} value={lang.code}>
                  {lang.label}
                </option>
              ))}
            </Select>

            <div className="inline-flex rounded-full border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-0.5 text-xs">
              {[
                ["all", "All"],
                ["female", "Female"],
                ["male", "Male"],
              ].map(([val, label]) => (
                <button
                  key={val}
                  type="button"
                  onClick={() => setGenderFilter(val)}
                  className={cn(
                    "rounded-full px-2.5 py-1 text-[11.5px] font-medium transition-colors cursor-pointer",
                    genderFilter === val
                      ? "bg-[var(--c-surface)] text-[var(--c-ink)] shadow-xs"
                      : "text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                  )}
                >
                  {label}
                </button>
              ))}
            </div>

            {onToggleFavorite && (
              <button
                type="button"
                onClick={() => setFavoritesOnly((prev) => !prev)}
                className={cn(
                  "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors cursor-pointer",
                  favoritesOnly
                    ? "border-amber-500/50 bg-amber-500/12 text-amber-500"
                    : "border-[var(--c-border)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                )}
              >
                <Star className={cn("h-3 w-3", favoritesOnly && "fill-current")} />
                {STRINGS.voices.favoritesOnly}
              </button>
            )}

            {mode === "catalog" && (
              <button
                type="button"
                onClick={() => setShowDisabled((prev) => !prev)}
                className={cn(
                  "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors cursor-pointer",
                  showDisabled
                    ? "border-[var(--c-border-strong)] bg-[var(--c-elevated)] text-[var(--c-ink)]"
                    : "border-[var(--c-border)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                )}
              >
                {STRINGS.voices.showDisabled}
              </button>
            )}

            {onAddApiProvider && (
              <Button
                size="sm"
                variant="ghost"
                onClick={onAddApiProvider}
                className="ml-auto rounded-full text-xs"
              >
                <Plus className="h-3.5 w-3.5" />
                {STRINGS.voices.addApiProvider}
              </Button>
            )}
          </div>
        )}
      </div>

      {previewError && (
        <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-500">
          {previewError}
        </div>
      )}

      {/* Collapsible Provider Sections */}
      {groups.length === 0 ? (
        <div className="rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] px-6 py-10 text-center space-y-2">
          <p className="text-sm font-medium text-[var(--c-ink)]">No voices match your filters</p>
          <p className="text-xs text-[var(--c-ink-2)]">
            Clear your search or filter chips to see all provider voices.
          </p>
        </div>
      ) : (
        <div className="space-y-2.5">
          {groups.map((group) => {
            const pid = group.provider.id;
            const isExpanded = isFiltering ? true : !collapsedMap[pid];
            const isApi = group.kind === "openai-compatible";
            const supportsBlend = pid === "kokoro";
            const hasMenu = Boolean(onBlendProvider && supportsBlend) || Boolean(onConfigureProvider) || Boolean(onAddApiProvider);

            return (
              <section
                key={pid}
                className="rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] overflow-visible"
              >
                {/* Provider Header */}
                <div className="flex items-center justify-between gap-2 px-3.5 py-2.5">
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
                    <span
                      className={cn(
                        "flex h-7 w-7 shrink-0 items-center justify-center rounded-lg",
                        isApi
                          ? "bg-[var(--c-accent-soft)] text-[var(--c-accent)]"
                          : "bg-[var(--c-elevated)] text-[var(--c-ink-2)]"
                      )}
                    >
                      {isApi ? <Globe className="h-3.5 w-3.5" /> : <Cpu className="h-3.5 w-3.5" />}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="truncate text-[13.5px] font-semibold text-[var(--c-ink)]">
                          {group.displayName}
                        </span>
                        <span className="rounded-full bg-[var(--c-elevated)] px-2 py-0.5 text-[10.5px] font-medium text-[var(--c-ink-3)]">
                          {group.voices.length}
                          {group.voices.length !== group.totalVoices
                            ? ` / ${group.totalVoices}`
                            : ""}
                        </span>
                        {isApi && <Badge tone="accent">API</Badge>}
                      </div>
                    </div>
                  </button>

                  {hasMenu && (
                    <div className="relative" ref={menuProviderId === pid ? menuRef : undefined}>
                      <button
                        type="button"
                        onClick={() =>
                          setMenuProviderId((cur) => (cur === pid ? null : pid))
                        }
                        aria-label={`${group.displayName} actions`}
                        className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
                      >
                        <MoreHorizontal className="h-4 w-4" />
                      </button>

                      {menuProviderId === pid && (
                        <div className="absolute right-0 top-8 z-30 w-48 rounded-xl border border-[var(--c-border-strong)] bg-[var(--c-surface)] p-1 shadow-xl">
                          {supportsBlend && onBlendProvider && (
                            <button
                              type="button"
                              onClick={() => {
                                setMenuProviderId(null);
                                onBlendProvider(pid);
                              }}
                              className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs text-[var(--c-ink)] hover:bg-[var(--c-hover)] cursor-pointer"
                            >
                              <Sparkles className="h-3.5 w-3.5 text-[var(--c-accent)]" />
                              {STRINGS.voices.blendAction}
                            </button>
                          )}
                          {onConfigureProvider && (
                            <button
                              type="button"
                              onClick={() => {
                                setMenuProviderId(null);
                                onConfigureProvider(group.provider);
                              }}
                              className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs text-[var(--c-ink)] hover:bg-[var(--c-hover)] cursor-pointer"
                            >
                              <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--c-ink-2)]" />
                              {STRINGS.voices.configureProvider}
                            </button>
                          )}
                          {onAddApiProvider && (
                            <button
                              type="button"
                              onClick={() => {
                                setMenuProviderId(null);
                                onAddApiProvider();
                              }}
                              className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs text-[var(--c-ink)] hover:bg-[var(--c-hover)] cursor-pointer"
                            >
                              <Plus className="h-3.5 w-3.5 text-[var(--c-ink-2)]" />
                              {STRINGS.voices.addApiProvider}
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </div>

                {/* Nested Voice List */}
                {isExpanded && group.voices.length > 0 && (
                  <div className="border-t border-[var(--c-border)] bg-[var(--c-canvas)]/45 p-1.5">
                    <div className="divide-y divide-[var(--c-border)]/60 rounded-xl border border-[var(--c-border)]/70 bg-[var(--c-surface)]/80 overflow-hidden">
                      {group.voices.map((v) => {
                        const voiceKey = makeVoiceKey(v.providerId, v.id);
                        const isSelected =
                          selectedProviderId === v.providerId && selectedVoiceId === v.id;
                        const isPlaying = playingKey === voiceKey;
                        const isLoading = loadingKey === voiceKey;

                        return (
                          <div
                            key={voiceKey}
                            className={cn(
                              "group flex items-center gap-2.5 px-3 py-2 transition-colors",
                              isSelected
                                ? "bg-[var(--c-accent-soft)]/70"
                                : "hover:bg-[var(--c-hover)]",
                              v.isDisabled && "opacity-55"
                            )}
                          >
                            {/* Inline Audio Preview Button */}
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                void togglePreview(voiceKey, {
                                  text: sampleText.trim() || "Hello! This is a quick voice preview.",
                                  voice: v.id,
                                  language: v.language || "en-US",
                                  speed: 1.0,
                                  tts_provider: v.providerId,
                                  tts_model: v.modelId,
                                  supertonic_total_steps: 5,
                                });
                              }}
                              aria-label={isPlaying ? `Stop preview for ${v.display_name}` : `Preview ${v.display_name}`}
                              title={isPlaying ? "Stop preview" : "Preview voice inline"}
                              className={cn(
                                "flex h-8 w-8 shrink-0 items-center justify-center rounded-full border transition-colors cursor-pointer",
                                isPlaying
                                  ? "border-transparent bg-[var(--c-accent)] text-white"
                                  : "border-[var(--c-border-strong)] bg-[var(--c-elevated)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                              )}
                            >
                              {isLoading ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : isPlaying ? (
                                <Square className="h-3 w-3 fill-current" />
                              ) : (
                                <Play className="h-3.5 w-3.5 ml-0.5" />
                              )}
                            </button>

                            {/* Clickable Voice Label & Metadata */}
                            <button
                              type="button"
                              onClick={() => onSelectVoice?.(v)}
                              className="min-w-0 flex-1 text-left cursor-pointer"
                            >
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="truncate text-[13px] font-medium text-[var(--c-ink)]">
                                  {v.display_name || v.id}
                                </span>
                                <span className="rounded bg-[var(--c-elevated)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--c-ink-3)]">
                                  {v.id}
                                </span>
                                {isSelected && (
                                  <Badge tone="accent">
                                    <Check className="h-2.5 w-2.5" />
                                    {STRINGS.voices.currentVoiceBadge}
                                  </Badge>
                                )}
                              </div>
                              <div className="mt-0.5 truncate text-[11.5px] text-[var(--c-ink-2)]">
                                {v.accentLabel}
                                {v.gender && v.gender !== "Neutral" ? ` · ${v.gender}` : ""}
                              </div>
                            </button>

                            {/* Actions: Use as Current / Favorite / Enable-Disable */}
                            <div className="flex shrink-0 items-center gap-1.5">
                              {mode === "catalog" && onSelectVoice && !isSelected && (
                                <Button
                                  size="sm"
                                  variant="secondary"
                                  onClick={() => onSelectVoice(v)}
                                  className="h-7 rounded-lg px-2.5 text-[11px]"
                                >
                                  {STRINGS.voices.useAsCurrent}
                                </Button>
                              )}

                              {onToggleFavorite && (
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    onToggleFavorite(voiceKey);
                                  }}
                                  aria-label={v.isFavorite ? "Remove from favorites" : "Add to favorites"}
                                  title={v.isFavorite ? "Remove from favorites" : "Favorite"}
                                  className={cn(
                                    "flex h-7 w-7 items-center justify-center rounded-lg transition-colors cursor-pointer",
                                    v.isFavorite
                                      ? "text-amber-500 hover:bg-amber-500/10"
                                      : "text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
                                  )}
                                >
                                  <Star className={cn("h-3.5 w-3.5", v.isFavorite && "fill-current")} />
                                </button>
                              )}

                              {mode === "catalog" && onToggleEnabled && (
                                <Switch
                                  checked={!v.isDisabled}
                                  onChange={(next) => onToggleEnabled(voiceKey, next)}
                                  label={`Enable ${v.display_name || v.id}`}
                                />
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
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
