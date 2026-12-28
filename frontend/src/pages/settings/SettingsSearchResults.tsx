import { useMemo } from "react";
import { Search } from "lucide-react";
import type { SettingSchemaItem, SettingsSectionDef } from "../../api/types";
import {
  SettingsField,
  SettingsGroupHeading,
} from "../../components/settings/SettingsField";
import { Button, ButtonLink, Card, EmptyState } from "../../components/ui";

export interface SettingsToolResult {
  id: string;
  sectionId: string;
  sectionLabel: string;
  title: string;
  description: string;
  keywords: string[];
}

export interface SettingsSearchResultsProps {
  query: string;
  sections: SettingsSectionDef[];
  categories: Record<string, string>;
  schemaByKey: Map<string, SettingSchemaItem>;
  sectionLabelForCategory: Map<string, { id: string; label: string }>;
  searchResults: SettingSchemaItem[];
  toolSearchResults: SettingsToolResult[];
  speakerPresetNames: string[];
  llmModelChoices: { id: string; label?: string }[];
  optionDisabled: (value: string) => boolean;
  optionTitle: (value: string) => string | undefined;
  languageOptions: { code: string; label: string }[];
  onClearSearch: () => void;
}

/** Arrow keys move between result controls; Escape clears the search. */
function handleSearchKeyDown(
  event: React.KeyboardEvent<HTMLDivElement>,
  onClearSearch: () => void,
) {
  if (event.key === "Escape") {
    onClearSearch();
    return;
  }
  if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
  const focusables = Array.from(
    event.currentTarget.querySelectorAll<HTMLElement>(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((el) => el.offsetParent !== null || el === document.activeElement);
  if (focusables.length === 0) return;
  const idx = focusables.indexOf(document.activeElement as HTMLElement);
  const next =
    event.key === "ArrowDown"
      ? focusables[Math.min(focusables.length - 1, idx + 1)]
      : focusables[Math.max(0, idx - 1)];
  if (next && next !== document.activeElement) {
    event.preventDefault();
    next.focus();
  }
}

/**
 * Flat, grouped inline search results for SettingsPage. Matching settings
 * render directly through SettingsField (showing their parent first when a
 * child setting matches on its own), while non-registry tools link straight
 * to the section that owns them.
 */
export function SettingsSearchResults({
  query,
  sections,
  categories,
  schemaByKey,
  sectionLabelForCategory,
  searchResults,
  toolSearchResults,
  speakerPresetNames,
  llmModelChoices,
  optionDisabled,
  optionTitle,
  languageOptions,
  onClearSearch,
}: SettingsSearchResultsProps) {
  const trimmed = query.trim();
  const totalSearchHits = searchResults.length + toolSearchResults.length;

  const searchResultKeys = useMemo(
    () => new Set(searchResults.map((item) => item.key)),
    [searchResults],
  );

  const renderSearchItem = (item: SettingSchemaItem) => {
    const parentItem = item.visible_when
      ? schemaByKey.get(item.visible_when.key)
      : undefined;
    const showParent = parentItem && !searchResultKeys.has(parentItem.key);
    return (
      <div key={item.key}>
        {showParent && (
          <SettingsField
            item={parentItem}
            speakerPresetNames={speakerPresetNames}
            llmModelChoices={llmModelChoices}
            optionDisabled={optionDisabled}
            optionTitle={optionTitle}
            languageOptions={languageOptions}
            forceVisible
            highlight={trimmed}
          />
        )}
        <SettingsField
          item={item}
          speakerPresetNames={speakerPresetNames}
          llmModelChoices={llmModelChoices}
          optionDisabled={optionDisabled}
          optionTitle={optionTitle}
          languageOptions={languageOptions}
          forceVisible
          highlight={trimmed}
        />
      </div>
    );
  };

  const renderToolResult = (entry: SettingsToolResult) => (
    <div
      key={entry.id}
      className="flex flex-col gap-3 border-b border-[var(--c-border)] py-4 last:border-b-0 sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="min-w-0">
        <span className="text-[13.5px] font-medium text-[var(--c-ink)]">
          {entry.title}
        </span>
        {entry.description && (
          <p className="mt-1 max-w-xl text-xs leading-relaxed text-[var(--c-ink-2)]">
            {entry.description}
          </p>
        )}
      </div>
      <ButtonLink
        size="sm"
        variant="secondary"
        to={`/settings/${encodeURIComponent(entry.sectionId)}`}
        onClick={onClearSearch}
        aria-label={`Open ${entry.sectionLabel} settings for ${entry.title}`}
        className="min-h-11 shrink-0 sm:min-h-0"
      >
        Open {entry.sectionLabel}
      </ButtonLink>
    </div>
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3 px-0.5">
        <div>
          <h2 className="text-base font-semibold text-[var(--c-ink)]">
            Results for &ldquo;{trimmed}&rdquo;
          </h2>
          <p className="mt-0.5 text-xs tabular-nums text-[var(--c-ink-2)]">
            {totalSearchHits} matching{" "}
            {totalSearchHits === 1 ? "result" : "results"}
          </p>
        </div>
        <Button
          size="sm"
          variant="ghost"
          className="min-h-11 sm:min-h-0"
          onClick={onClearSearch}
        >
          Clear search
        </Button>
      </div>

      <div className="space-y-6">
        {totalSearchHits === 0 ? (
          <EmptyState
            icon={<Search className="h-5 w-5" />}
            title="No matching settings"
            description={`No settings or tools matched "${trimmed}". Try a different word or clear the search.`}
            action={
              <Button
                size="sm"
                variant="secondary"
                className="min-h-11 sm:min-h-0"
                onClick={onClearSearch}
              >
                Clear search
              </Button>
            }
          />
        ) : (
          <div
            className="space-y-8"
            onKeyDown={(event) => handleSearchKeyDown(event, onClearSearch)}
            role="group"
            aria-label="Settings search results"
          >
            {sections.map((sec) => {
              const secItems = searchResults.filter(
                (item) => sectionLabelForCategory.get(item.category)?.id === sec.id,
              );
              const secTools = toolSearchResults.filter(
                (entry) => entry.sectionId === sec.id,
              );
              if (secItems.length === 0 && secTools.length === 0) return null;
              return (
                <div key={sec.id} className="space-y-3">
                  <SettingsGroupHeading>{sec.label}</SettingsGroupHeading>
                  {secTools.length > 0 && (
                    <Card className="px-5 py-2">{secTools.map((entry) => renderToolResult(entry))}</Card>
                  )}
                  {sec.categories.map((cat) => {
                    const catItems = secItems.filter((item) => item.category === cat);
                    if (catItems.length === 0) return null;
                    const catTitle = categories[cat] ?? cat;
                    return (
                      <Card key={cat} className="px-5 py-4 space-y-2">
                        {catTitle !== sec.label && (
                          <h4 className="text-xs font-semibold text-[var(--c-ink-2)]">
                            {catTitle}
                          </h4>
                        )}
                        <div>{catItems.map((item) => renderSearchItem(item))}</div>
                      </Card>
                    );
                  })}
                </div>
              );
            })}
            {searchResults.some(
              (item) => !sectionLabelForCategory.has(item.category),
            ) && (
              <div>
                <SettingsGroupHeading>
                  {categories[
                    searchResults.find(
                      (i) => !sectionLabelForCategory.has(i.category),
                    )?.category ?? ""
                  ] ?? "Other"}
                </SettingsGroupHeading>
                <Card className="px-5 py-4">
                  {searchResults
                    .filter((item) => !sectionLabelForCategory.has(item.category))
                    .map((item) => renderSearchItem(item))}
                </Card>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
