import { useCallback, useMemo, useRef, useState } from "react";
import { Search, X } from "lucide-react";
import type { LanguageItem } from "../../api/types";
import {
  compareLanguagesByPopularity,
  matchesLanguageQuery,
  resolveLanguageDisplay,
  resolveModelLanguages,
  type LanguageDisplayItem,
} from "../../lib/languageSystem";
import { Popover, cn } from "../ui";
import { LanguageFlagIcon } from "../voices/VoiceIcons";

export interface LanguageBadgeListProps {
  languages?: string[] | null;
  languageItems?: LanguageItem[] | null;
  /** Full provider-level language list (e.g. 646 for OmniVoice, 100 for Higgs Audio). */
  allLanguages?: { code: string; label: string; native_name?: string }[] | null;
  /** Optional total language count before ``allLanguages`` finishes loading. */
  totalCount?: number;
  /** `"compact"` shows up to `maxVisible` inline items + searchable `+N more` popover. */
  mode?: "compact" | "full";
  maxVisible?: number;
  className?: string;
}

const INITIAL_VISIBLE_COUNT = 60;
const SCROLL_LOAD_STEP = 80;

function LanguageItemChip({
  item,
  compact = false,
}: {
  item: LanguageDisplayItem;
  compact?: boolean;
}) {
  const title = item.dialectsCount
    ? `${item.label} (+${item.dialectsCount} regional dialects)`
    : `${item.label} (${item.code})`;
  return (
    <span
      title={title}
      className={cn(
        "inline-flex min-w-0 items-center gap-1.5 text-[11px] text-[var(--c-ink-2)]",
        compact
          ? "whitespace-nowrap"
          : "rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-2 py-0.5",
      )}
    >
      <LanguageFlagIcon
        code={item.multilingual ? "na" : item.country || item.code}
        label={item.label}
        decorative
        className={item.multilingual ? "h-3.5 w-3.5" : "h-[11px] w-[16px]"}
      />
      <span className="truncate">{item.label}</span>
      {item.dialectsCount ? (
        <span className="tabular-nums text-[10px] text-[var(--c-ink-3)]">
          +{item.dialectsCount}
        </span>
      ) : null}
    </span>
  );
}

function buildResolvedList(
  languages?: string[] | null,
  languageItems?: LanguageItem[] | null,
  allLanguages?: { code: string; label: string; native_name?: string }[] | null,
): LanguageDisplayItem[] {
  const base = resolveModelLanguages(languages, languageItems);
  const full = allLanguages ?? [];
  if (full.length <= base.length) {
    return base;
  }
  const seen = new Set<string>();
  const merged: LanguageDisplayItem[] = [];
  for (const entry of full) {
    const code = String(entry.code ?? "").trim();
    const label = String(entry.label ?? "").trim();
    if (!code) continue;
    const key = code.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    const resolved = resolveLanguageDisplay(code);
    merged.push({
      code,
      label: label || resolved?.label || code,
      country: resolved?.country && resolved.country !== "na" ? resolved.country : code,
      multilingual: false,
      nativeName: entry.native_name,
    });
  }
  merged.sort(compareLanguagesByPopularity);
  return merged;
}

/**
 * Displays a model's supported languages with crisp SVG flags / ISO badges,
 * full human-readable names, and an interactive searchable full-language list.
 */
export function LanguageBadgeList({
  languages,
  languageItems,
  allLanguages,
  totalCount,
  mode = "compact",
  maxVisible = 4,
  className,
}: LanguageBadgeListProps) {
  const [query, setQuery] = useState("");
  const [visibleLimit, setVisibleLimit] = useState(INITIAL_VISIBLE_COUNT);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const items = useMemo(
    () => buildResolvedList(languages, languageItems, allLanguages),
    [languages, languageItems, allLanguages],
  );

  const filteredItems = useMemo(() => {
    const q = query.trim();
    if (!q) return items;
    return items.filter((item) =>
      matchesLanguageQuery(q, item.code, item.label, item.nativeName),
    );
  }, [items, query]);

  const handleScroll = useCallback(() => {
    const el = scrollContainerRef.current;
    if (!el) return;
    if (el.scrollTop + el.clientHeight >= el.scrollHeight - 160) {
      setVisibleLimit((prev) =>
        prev < filteredItems.length
          ? Math.min(filteredItems.length, prev + SCROLL_LOAD_STEP)
          : prev,
      );
    }
  }, [filteredItems.length]);

  if (items.length === 0) {
    return null;
  }

  const effectiveTotal = Math.max(items.length, totalCount ?? 0);

  if (mode === "full") {
    const showSearch = items.length > 12;
    const rendered =
      showSearch && filteredItems.length > visibleLimit
        ? filteredItems.slice(0, visibleLimit)
        : filteredItems;
    return (
      <div className={cn("space-y-2", className)}>
        {showSearch && (
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative flex min-w-0 flex-1 items-center">
              <Search
                className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-[var(--c-ink-3)]"
                aria-hidden="true"
              />
              <input
                type="text"
                value={query}
                onChange={(event) => {
                  setQuery(event.target.value);
                  setVisibleLimit(INITIAL_VISIBLE_COUNT);
                  if (scrollContainerRef.current) scrollContainerRef.current.scrollTop = 0;
                }}
                placeholder={`Search ${effectiveTotal} languages...`}
                aria-label={`Search ${effectiveTotal} languages`}
                className="h-8 w-full rounded-md border border-[var(--c-border)] bg-[var(--c-canvas)] pl-8 pr-7 text-xs text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)] focus:border-[var(--c-field-border-active)] focus:outline-none"
              />
              {query && (
                <button
                  type="button"
                  aria-label="Clear language search"
                  onClick={() => {
                    setQuery("");
                    setVisibleLimit(INITIAL_VISIBLE_COUNT);
                  }}
                  className="absolute right-2 inline-flex h-4 w-4 cursor-pointer items-center justify-center rounded-sm text-[var(--c-ink-3)] hover:text-[var(--c-ink)]"
                >
                  <X className="h-3 w-3" aria-hidden="true" />
                </button>
              )}
            </div>
            <span className="shrink-0 text-[11px] tabular-nums text-[var(--c-ink-3)]">
              {query.trim()
                ? `${filteredItems.length} of ${effectiveTotal}`
                : `${effectiveTotal} languages`}
            </span>
          </div>
        )}
        <div
          ref={scrollContainerRef}
          onScroll={showSearch ? handleScroll : undefined}
          className={cn(
            "flex flex-wrap items-center gap-1.5",
            showSearch && "max-h-56 overflow-y-auto overscroll-contain pr-1",
          )}
        >
          {rendered.length === 0 ? (
            <span className="text-xs text-[var(--c-ink-3)]">
              No matching languages
            </span>
          ) : (
            rendered.map((item) => (
              <LanguageItemChip
                key={`${item.code}:${item.label}`}
                item={item}
                compact={false}
              />
            ))
          )}
        </div>
      </div>
    );
  }

  const visible = items.slice(0, maxVisible);
  const hiddenCount = Math.max(0, effectiveTotal - visible.length);
  const popoverRendered =
    filteredItems.length > visibleLimit
      ? filteredItems.slice(0, visibleLimit)
      : filteredItems;

  return (
    <div className={cn("flex flex-wrap items-center gap-x-2.5 gap-y-1", className)}>
      {visible.map((item) => (
        <LanguageItemChip
          key={`${item.code}:${item.label}`}
          item={item}
          compact
        />
      ))}
      {hiddenCount > 0 && (
        <Popover
          ariaLabel={`All ${effectiveTotal} supported languages`}
          onOpenChange={(isOpen) => {
            if (!isOpen) {
              setQuery("");
              setVisibleLimit(INITIAL_VISIBLE_COUNT);
            }
          }}
          panelClassName="corner-outer-lg corner-gap-15 flex w-80 max-w-[calc(100vw-1rem)] flex-col overflow-hidden p-0"
          trigger={(triggerProps) => (
            <button
              {...triggerProps}
              type="button"
              className="ds-focus inline-flex cursor-pointer items-center rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-2 py-0.5 text-[10.5px] font-medium tabular-nums text-[var(--c-ink-3)] transition-colors hover:border-[var(--c-border-strong)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] motion-reduce:transition-none"
            >
              +{hiddenCount} more
            </button>
          )}
        >
          <div className="shrink-0 space-y-1.5 border-b border-[var(--c-border)] bg-[var(--c-surface)] p-2">
            <div className="flex items-center justify-between px-0.5 text-[10.5px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
              <span>Supported languages</span>
              <span className="tabular-nums">
                {query.trim()
                  ? `${filteredItems.length}/${effectiveTotal}`
                  : effectiveTotal}
              </span>
            </div>
            {items.length > 10 && (
              <div className="relative flex items-center">
                <Search
                  className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-[var(--c-ink-3)]"
                  aria-hidden="true"
                />
                <input
                  type="text"
                  value={query}
                  onChange={(event) => {
                    setQuery(event.target.value);
                    setVisibleLimit(INITIAL_VISIBLE_COUNT);
                    if (scrollContainerRef.current) scrollContainerRef.current.scrollTop = 0;
                  }}
                  placeholder={`Search ${effectiveTotal} languages...`}
                  aria-label={`Search ${effectiveTotal} languages`}
                  className="h-8 w-full rounded-concentric border border-[var(--c-border)] bg-[var(--c-canvas)] pl-8 pr-7 text-xs text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)] focus:border-[var(--c-field-border-active)] focus:outline-none"
                />
                {query && (
                  <button
                    type="button"
                    aria-label="Clear language search"
                    onClick={() => {
                      setQuery("");
                      setVisibleLimit(INITIAL_VISIBLE_COUNT);
                    }}
                    className="absolute right-2 inline-flex h-4 w-4 cursor-pointer items-center justify-center rounded-concentric text-[var(--c-ink-3)] hover:text-[var(--c-ink)]"
                  >
                    <X className="h-3 w-3" aria-hidden="true" />
                  </button>
                )}
              </div>
            )}
          </div>
          <div
            ref={scrollContainerRef}
            onScroll={handleScroll}
            className="max-h-64 overflow-y-auto overscroll-contain p-2.5"
          >
            {popoverRendered.length === 0 ? (
              <div className="py-2 text-center text-xs text-[var(--c-ink-3)]">
                No matching languages
              </div>
            ) : (
              <div className="grid grid-cols-2 gap-x-3 gap-y-1.5">
                {popoverRendered.map((item) => (
                  <LanguageItemChip
                    key={`all:${item.code}:${item.label}`}
                    item={item}
                    compact
                  />
                ))}
              </div>
            )}
          </div>
        </Popover>
      )}
    </div>
  );
}
