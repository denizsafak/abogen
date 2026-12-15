import { Suspense, lazy, useEffect, useMemo, useState } from "react";
import { Navigate, Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Archive,
  BookOpen,
  Cpu,
  FolderOpen,
  Headphones,
  Mic2,
  RotateCcw,
  Search,
  Settings as SettingsIcon,
  Volume2,
} from "lucide-react";
import { api, type SettingSchemaItem } from "../api/client";
import { SettingsField, SettingsGroupHeading } from "../components/settings/SettingsField";

const GeneralCategory = lazy(() =>
  import("./settings/GeneralCategory").then((m) => ({ default: m.GeneralCategory })),
);
const ReaderCategory = lazy(() =>
  import("./settings/ReaderCategory").then((m) => ({ default: m.ReaderCategory })),
);
const AudioCategory = lazy(() =>
  import("./settings/AudioCategory").then((m) => ({ default: m.AudioCategory })),
);
const FoldersCategory = lazy(() =>
  import("./settings/FoldersCategory").then((m) => ({ default: m.FoldersCategory })),
);
const PronunciationsCategory = lazy(() =>
  import("./settings/PronunciationsCategory").then((m) => ({
    default: m.PronunciationsCategory,
  })),
);
const BackupCategory = lazy(() =>
  import("./settings/BackupCategory").then((m) => ({ default: m.BackupCategory })),
);
const SystemCategory = lazy(() =>
  import("./settings/SystemCategory").then((m) => ({ default: m.SystemCategory })),
);
import {
  Alert,
  Button,
  ButtonLink,
  Card,
  EmptyState,
  LoadingState,
  SearchInput,
  cn,
  useDialog,
} from "../components/ui";
import { EngineLicenseAcceptanceModal } from "../components/voices/EngineLicenseAcceptanceModal";
import { STRINGS } from "../i18n/strings";
import {
  acceptedLicenseKeys,
  type EngineLicenseInfo,
} from "../lib/engineLicenses";
import {
  invalidateLibrary,
  invalidateProviders,
  invalidateVoices,
} from "../lib/queryInvalidation";
import { useSettings } from "../lib/settings";
import { useToast } from "../lib/toast";

type SettingsSectionId = string;

/** Icons for registry section ids (presentation only; labels, descriptions
 *  and category membership all come from the backend registry). */
const SECTION_ICONS: Record<string, typeof BookOpen> = {
  general: BookOpen,
  audio: Mic2,
  pronunciations: Volume2,
  folders: FolderOpen,
  reader: Headphones,
  backup: Archive,
  system: Cpu,
};

interface ToolSearchItem {
  id: string;
  sectionId: SettingsSectionId;
  /** Registry setting whose label/help describe this tool, when one exists. */
  settingKey?: string;
  title?: string;
  description?: string;
  keywords: string[];
}

/**
 * Searchable tools that are not registry settings themselves. They jump to
 * the section that owns the real tool instead of rendering a second, partial
 * copy of its controls in the search results.
 */
const TOOL_SEARCH_ITEMS: ToolSearchItem[] = [
  {
    id: "tool:ai-cleanup",
    sectionId: "audio",
    title: "AI Cleanup setup and connection test",
    description:
      "Choose an OpenAI-compatible or local AI cleanup server, fetch its model list, and test cleaned output.",
    keywords: ["llm", "ai cleanup", "fetch models", "test", "setup"],
  },
  {
    id: "tool:book-folders",
    sectionId: "folders",
    settingKey: "book_folders",
    keywords: ["book_folders", "library", "folders", "scan", "directory", "path"],
  },
  {
    id: "tool:audiobookshelf",
    sectionId: "folders",
    title: "Audiobookshelf integration",
    description:
      "Connect an Audiobookshelf server, choose folders, and test delivery settings.",
    keywords: ["audiobookshelf", "abs", "upload", "token", "library_id", "integration"],
  },
  {
    id: "tool:calibre-opds",
    sectionId: "folders",
    title: "Calibre OPDS library",
    description:
      "Connect a Calibre OPDS catalog and browse its books from New Audiobook.",
    keywords: ["calibre", "opds", "library", "import", "ebook", "integration"],
  },
  {
    id: "tool:backup-import",
    sectionId: "backup",
    keywords: ["backup", "export", "import", "restore", "json", "secrets"],
  },
  {
    id: "tool:plugins-cache",
    sectionId: "system",
    title: "Custom plugins and cache maintenance",
    description:
      "Scaffold a local Python TTS plugin, clear cached files, or create a desktop shortcut.",
    keywords: ["plugins", "python", "scaffold", "cache", "clear", "shortcut", "maintenance"],
  },
];

/**
 * Flat, scannable Settings workspace with zero hidden "advanced options" toggles
 * and clean visual controls across all categories.
 */
export function SettingsPage() {
  const [searchParams] = useSearchParams();
  const params = useParams<{ section?: string }>();
  const queryClient = useQueryClient();
  // Every control on this page reads and writes the one shared settings
  // store: changes apply and persist immediately, broadcast to every
  // other page showing the same setting, and notify (see lib/settings).
  // There is deliberately no page-local draft copy and no Save button.
  const {
    values: settingValues,
    setValue: setSetting,
    resetAll,
    sections,
    categories,
    schemaByKey,
  } = useSettings();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();

  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: api.getSettings,
    staleTime: 30_000,
  });

  const schemaQuery = useQuery({
    queryKey: ["settings-schema"],
    queryFn: api.getSettingsSchema,
    staleTime: 300_000,
  });

  const { data: llmStatus } = useQuery({
    queryKey: ["llm-status"],
    queryFn: api.getLLMStatus,
    staleTime: 10_000,
  });

  const routeSection = params.section || searchParams.get("section") || "general";
  const [activeSection, setActiveSection] = useState<SettingsSectionId>(routeSection);
  const [searchQuery, setSearchQuery] = useState("");

  // Every category is addressable at /settings/<category>; the rail uses
  // canonical links instead of unshareable local state.
  useEffect(() => {
    setActiveSection(routeSection);
  }, [routeSection]);

  const [reviewLicense, setReviewLicense] = useState<EngineLicenseInfo | null>(null);
  const [llmModels, setLlmModels] = useState<{ id: string; label?: string }[]>([]);
  const [llmFetching, setLlmFetching] = useState(false);
  const [llmTesting, setLlmTesting] = useState(false);
  const [llmSample, setLlmSample] = useState(
    "I'll read the 1st edition at 3:30 p.m., Dr. Smith's favorite."
  );
  const [llmOut, setLlmOut] = useState<string | null>(null);

  const [backupBusyAction, setBackupBusyAction] = useState<
    "export" | "import" | null
  >(null);
  const [backupError, setBackupError] = useState<string | null>(null);
  const [backupSummary, setBackupSummary] = useState<{
    imported_sections: string[];
    warnings: string[];
    migrated_from_version: number;
    secrets_preserved: boolean;
  } | null>(null);

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
  });

  const { data: speakerConfigsData } = useQuery({
    queryKey: ["speaker-configs"],
    queryFn: api.getSpeakerConfigs,
  });

  const { data: caps } = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.getCapabilities,
    staleTime: 60_000,
  });

  const schemaData = schemaQuery.data;
  const allSchemaItems = schemaData?.schema ?? [];

  const schemaItems = useMemo(
    () => allSchemaItems.filter((item) => !item.hidden_in_settings),
    [allSchemaItems]
  );

  const byCategory = useMemo(() => {
    const map = new Map<string, SettingSchemaItem[]>();
    for (const item of schemaItems) {
      const list = map.get(item.category) ?? [];
      list.push(item);
      map.set(item.category, list);
    }
    return map;
  }, [schemaItems]);

  const activeGroup =
    sections.find((sec) => sec.id === activeSection) ??
    sections[0] ?? { id: "general", label: "", description: "", categories: [] };

  // Every schema item in the section renders flat, grouped by category
  // with a small heading when the section spans several categories. The
  // registry `advanced` flag is ignored by this page: no setting hides
  // behind a disclosure anywhere in the app.
  const groupedSectionItems = useMemo(
    () =>
      activeGroup.categories
        .map((cat) => ({ category: cat, items: byCategory.get(cat) ?? [] }))
        .filter((group) => group.items.length > 0),
    [activeGroup, byCategory]
  );

  const sectionLabelForCategory = useMemo(() => {
    const map = new Map<string, { id: SettingsSectionId; label: string }>();
    for (const sec of sections) {
      for (const cat of sec.categories) {
        map.set(cat, { id: sec.id, label: sec.label });
      }
    }
    return map;
  }, [sections]);

  const searchTerms = useMemo(
    () =>
      searchQuery
        .trim()
        .toLowerCase()
        .split(/\s+/)
        .filter(Boolean),
    [searchQuery]
  );

  const searchResults = useMemo(() => {
    if (searchTerms.length === 0) return [];
    return allSchemaItems
      // Settings edited by a dedicated surface stay out of generic
      // search unless they render as a simple inline control (voice
      // picker, slider). The voice item covers provider/model.
      .filter(
        (item) =>
          !item.hidden_in_settings ||
          item.widget === "slider" ||
          item.key === "voice",
      )
      .filter((item) => !(item.widget === "voice" && item.key !== "voice"))
      .filter((item) => {
        const secLabel = sectionLabelForCategory.get(item.category)?.label ?? "";
        const optionText = [
          ...(item.valid_values ?? []),
          ...Object.values(item.option_labels ?? {}),
        ];
        const hay = [
          item.label ?? "",
          item.description ?? "",
          item.help_text ?? "",
          item.key,
          item.category,
          secLabel,
          ...(item.keywords ?? []),
          ...optionText,
        ]
          .join(" ")
          .toLowerCase();
        return searchTerms.every((term) => hay.includes(term));
      });
  }, [allSchemaItems, searchTerms, sectionLabelForCategory]);

  const toolSearchResults = useMemo(() => {
    if (searchTerms.length === 0) return [];
    return TOOL_SEARCH_ITEMS.map((tool) => {
      const section = sections.find((sec) => sec.id === tool.sectionId);
      const item = tool.settingKey ? schemaByKey.get(tool.settingKey) : undefined;
      const sectionLabel = section?.label ?? tool.sectionId;
      const title =
        item?.label || tool.title || section?.label || "Settings tool";
      const description =
        item?.help_text ||
        (item?.label && item.description !== item.label ? item.description : "") ||
        tool.description ||
        section?.description ||
        "";
      return {
        id: tool.id,
        sectionId: tool.sectionId,
        sectionLabel,
        title,
        description,
        keywords: tool.keywords,
      };
    }).filter((tool) => {
      const hay = [
        tool.title,
        tool.description,
        tool.sectionLabel,
        ...tool.keywords,
      ]
        .join(" ")
        .toLowerCase();
      return searchTerms.every((term) => hay.includes(term));
    });
  }, [searchTerms, sections, schemaByKey]);

  const totalSearchHits = searchResults.length + toolSearchResults.length;

  const speakerPresetNames = (speakerConfigsData?.configs ?? []).map((c) => c.name);

  // --- Shared tool handlers (used by the sections and the LLM streaming
  // status) ---
  const llmBaseUrl = String(settingValues.llm_base_url ?? "").trim();
  const llmOptionDisabled = (value: string) =>
    value === "llm" && llmStatus?.state !== "working";
  const llmOptionTitle = (value: string) =>
    value === "llm" && llmStatus?.state !== "working"
      ? "Configure the endpoint, choose a model and pass Test before selecting AI cleanup."
      : undefined;

  /**
   * Fetch LLM models exactly once per explicit user action. Never called
   * on mount, render, or per keystroke: with no base URL it explains why
   * inline instead of issuing a request the server must reject, and the
   * busy flag makes repeat clicks a no-op rather than a request storm.
   */
  const fetchLlmModels = async () => {
    if (llmFetching) return;
    if (!llmBaseUrl) {
      toastError("Enter a base URL first", {
        description: "Add your LLM server URL in the AI Cleanup settings, then fetch models.",
      });
      return;
    }
    setLlmFetching(true);
    try {
      const res = await api.listLLMModels({
        base_url: settingValues.llm_base_url,
        api_key: settingValues.llm_api_key,
        timeout: settingValues.llm_timeout,
      });
      const list = (res.models ?? []).map((m) =>
        typeof m === "string" ? { id: m, label: m } : m,
      );
      setLlmModels(list);
      success(`Loaded ${list.length} models from LLM endpoint.`);
      await queryClient.invalidateQueries({ queryKey: ["llm-status"] });
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to fetch LLM models");
      await queryClient.invalidateQueries({ queryKey: ["llm-status"] });
    } finally {
      setLlmFetching(false);
    }
  };

  const testLlmCleanup = async () => {
    if (llmTesting) return;
    setLlmTesting(true);
    try {
      const res = await api.previewLLM({
        text: llmSample,
        base_url: settingValues.llm_base_url,
        api_key: settingValues.llm_api_key,
        model: settingValues.llm_model,
        prompt: settingValues.llm_prompt,
        timeout: settingValues.llm_timeout,
      });
      setLlmOut(res.normalized_text);
      success("AI cleanup answered.");
    } catch (err) {
      toastError(err instanceof Error ? err.message : "LLM test failed");
    } finally {
      setLlmTesting(false);
      await queryClient.invalidateQueries({ queryKey: ["llm-status"] });
    }
  };

  const exportBackup = async () => {
    setBackupBusyAction("export");
    setBackupError(null);
    try {
      const blob = await api.exportSettingsBackup();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "abogen-settings-backup.json";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      success("Settings backup downloaded.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to export settings";
      setBackupError(msg);
      toastError(msg);
    } finally {
      setBackupBusyAction(null);
    }
  };

  const importBackupFile = async (file: File) => {
    setBackupBusyAction("import");
    setBackupError(null);
    setBackupSummary(null);
    try {
      const text = await file.text();
      const parsed = JSON.parse(text) as unknown;
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error("Backup file must contain a JSON object.");
      }
      const res = await api.importSettingsBackup(parsed as Record<string, unknown>);
      setBackupSummary({
        imported_sections: res.imported_sections,
        warnings: res.warnings,
        migrated_from_version: res.migrated_from_version,
        secrets_preserved: res.secrets_preserved,
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["settings"] }),
        queryClient.invalidateQueries({ queryKey: ["pronunciations"] }),
        invalidateProviders(queryClient),
        invalidateVoices(queryClient),
        invalidateLibrary(queryClient),
      ]);
      success("Settings backup imported.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to import backup";
      setBackupError(msg);
      toastError(msg);
    } finally {
      setBackupBusyAction(null);
    }
  };

  const searchResultKeys = useMemo(
    () => new Set(searchResults.map((item) => item.key)),
    [searchResults],
  );

  /** One search result setting, rendered inline through the shared field.
   *  A child setting whose parent is not itself a result renders the
   *  parent first, so the "shown when" context is visible and editable. */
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
            llmModelChoices={llmModels}
            optionDisabled={llmOptionDisabled}
            optionTitle={llmOptionTitle}
            forceVisible
            highlight={searchQuery.trim()}
          />
        )}
        <SettingsField
          item={item}
          speakerPresetNames={speakerPresetNames}
          llmModelChoices={llmModels}
          optionDisabled={llmOptionDisabled}
          optionTitle={llmOptionTitle}
          forceVisible
          highlight={searchQuery.trim()}
        />
      </div>
    );
  };

  /** A tool hit links to the section that owns the real tool. */
  const renderToolResult = (entry: {
    id: string;
    sectionId: SettingsSectionId;
    sectionLabel: string;
    title: string;
    description: string;
  }) => (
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
        onClick={() => setSearchQuery("")}
        aria-label={`Open ${entry.sectionLabel} settings for ${entry.title}`}
        className="min-h-11 shrink-0 sm:min-h-0"
      >
        Open {entry.sectionLabel}
      </ButtonLink>
    </div>
  );

  /** Arrow keys move between result controls; Escape clears the search. */
  const handleSearchKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      setSearchQuery("");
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
  };

  const isSearching = searchQuery.trim().length > 0;

  const offlineDraft = Boolean(settingValues.disable_kokoro_internet);
  const offlineActive = Boolean(caps?.offline_mode_active);
  const offlineRestartPending =
    caps !== undefined &&
    settingValues.disable_kokoro_internet !== undefined &&
    offlineDraft !== offlineActive;

  if (searchParams.get("section") === "providers" || params.section === "providers") {
    return <Navigate to="/models" replace />;
  }

  if (
    sections.length > 0 &&
    !sections.some((section) => section.id === activeSection)
  ) {
    return <Navigate to="/settings/general" replace />;
  }

  const loadError = schemaQuery.error ?? settingsQuery.error;
  const isLoading = schemaQuery.isLoading || settingsQuery.isLoading;

  const header = (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-[var(--c-ink)]">
          {STRINGS.settings.title}
        </h1>
        <p className="text-sm text-[var(--c-ink-2)]">
          Manage app appearance, audio, folders, pronunciations, backups, and
          system options.
        </p>
      </div>

      <div className="flex items-center gap-2">
        <Button
          variant="secondary"
          size="sm"
          disabled={isLoading || Boolean(loadError)}
          className="min-h-11 sm:min-h-0"
          onClick={async () => {
            await confirm({
              title: "Reset all settings to defaults?",
              description:
                "Every preference returns to its default value. This cannot be undone.",
              confirmLabel: STRINGS.settings.resetDefaults,
              destructive: true,
              onConfirm: async () => {
                const ok = await resetAll();
                if (!ok) throw new Error("Settings could not be reset.");
              },
            });
          }}
        >
          <RotateCcw className="h-3.5 w-3.5" />
          {STRINGS.settings.resetDefaults}
        </Button>
      </div>
    </div>
  );

  return (
    <div className="mx-auto max-w-6xl space-y-5 animate-fade-up">
      {header}

      {offlineRestartPending && (
        <Alert tone="warning" title="Restart required for Strict Offline Mode">
          Strict Offline Mode is {offlineDraft ? "enabled" : "disabled"} in
          your settings but {offlineActive ? "active" : "inactive"} in the
          running process. Restart Abogen for the change to take effect.
        </Alert>
      )}

      {loadError ? (
        <Alert
          tone="danger"
          title="Could not load settings"
          action={
            <Button
              size="sm"
              className="min-h-11 sm:min-h-0"
              onClick={() => {
                void settingsQuery.refetch();
                void schemaQuery.refetch();
              }}
            >
              Try again
            </Button>
          }
        >
          {loadError instanceof Error
            ? loadError.message
            : "The settings schema or saved values could not be loaded."}
        </Alert>
      ) : isLoading ? (
        <LoadingState label="Loading settings..." />
      ) : sections.length === 0 ? (
        <EmptyState
          icon={<SettingsIcon className="h-5 w-5" />}
          title="No settings available"
          description="The settings schema did not include any sections."
        />
      ) : (
        <>
          {/* Instant Settings Search (shared SearchInput) */}
          <SearchInput
            value={searchQuery}
            onChange={setSearchQuery}
            onKeyDown={(e) => {
              if (e.key === "Escape") setSearchQuery("");
            }}
            placeholder={STRINGS.settings.searchPlaceholder}
            aria-label="Search settings"
            clearLabel="Clear settings search"
          />

          {isSearching ? (
            <div className="space-y-4">
              <div className="flex flex-wrap items-end justify-between gap-3 px-0.5">
                <div>
                  <h2 className="text-base font-semibold text-[var(--c-ink)]">
                    Results for &ldquo;{searchQuery.trim()}&rdquo;
                  </h2>
                  <p className="mt-0.5 text-xs text-[var(--c-ink-2)]">
                    {totalSearchHits} matching{" "}
                    {totalSearchHits === 1 ? "result" : "results"}
                  </p>
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  className="min-h-11 sm:min-h-0"
                  onClick={() => setSearchQuery("")}
                >
                  Clear search
                </Button>
              </div>

              <Card className="p-5 space-y-6">
                {totalSearchHits === 0 ? (
                  <EmptyState
                    icon={<Search className="h-5 w-5" />}
                    title="No matching settings"
                    description={`No settings or tools matched "${searchQuery.trim()}". Try a different word or clear the search.`}
                    action={
                      <Button
                        size="sm"
                        variant="secondary"
                        className="min-h-11 sm:min-h-0"
                        onClick={() => setSearchQuery("")}
                      >
                        Clear search
                      </Button>
                    }
                  />
                ) : (
                  <div
                    className="space-y-8"
                    onKeyDown={handleSearchKeyDown}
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
                        <div key={sec.id} className="space-y-4">
                          <SettingsGroupHeading>{sec.label}</SettingsGroupHeading>
                          {secTools.length > 0 && (
                            <div>{secTools.map((entry) => renderToolResult(entry))}</div>
                          )}
                          {sec.categories.map((cat) => {
                            const catItems = secItems.filter((item) => item.category === cat);
                            if (catItems.length === 0) return null;
                            const catTitle = categories[cat] ?? cat;
                            return (
                              <div key={cat} className="space-y-2">
                                {catTitle !== sec.label && (
                                  <h4 className="text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                                    {catTitle}
                                  </h4>
                                )}
                                <div>{catItems.map((item) => renderSearchItem(item))}</div>
                              </div>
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
                        <div>
                          {searchResults
                            .filter((item) => !sectionLabelForCategory.has(item.category))
                            .map((item) => renderSearchItem(item))}
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </Card>
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-5 md:grid-cols-12">
              {/* Left Settings Navigation Rail */}
              <nav className="md:col-span-3 space-y-1" aria-label="Settings categories">
                {sections.map((sec) => {
                  const Icon = SECTION_ICONS[sec.id] ?? SettingsIcon;
                  const active = activeSection === sec.id;
                  return (
                    <Link
                      key={sec.id}
                      to={`/settings/${encodeURIComponent(sec.id)}`}
                      onClick={() => setActiveSection(sec.id)}
                      aria-current={active ? "page" : undefined}
                      className={cn(
                        "flex min-h-11 w-full items-center gap-2.5 rounded-md px-3.5 py-2.5 text-left text-[13px] font-medium transition-colors cursor-pointer ds-focus",
                        active
                          ? "bg-[var(--c-active)] text-[var(--c-ink)]"
                          : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
                      )}
                    >
                      <Icon
                        className={cn(
                          "h-4 w-4 shrink-0",
                          active ? "text-[var(--c-accent)]" : "text-[var(--c-ink-3)]"
                        )}
                      />
                      <span>{sec.label}</span>
                    </Link>
                  );
                })}
              </nav>

              {/* Active Section Body (Category header outside container) */}
              <div className="md:col-span-9 space-y-4">
                <div className="px-0.5">
                  <h2 className="text-base font-semibold text-[var(--c-ink)]">
                    {activeGroup.label}
                  </h2>
                  <p className="mt-0.5 text-xs text-[var(--c-ink-2)]">
                    {activeGroup.description}
                  </p>
                </div>
                <Card className="p-5 space-y-5">
                  {/* All schema fields for this section, flat and grouped by
                      category - nothing hides behind a disclosure. */}
                  {groupedSectionItems.map((group) => (
                    <div key={group.category}>
                      {groupedSectionItems.length > 1 && (
                        <SettingsGroupHeading>
                          {categories[group.category] ?? group.category}
                        </SettingsGroupHeading>
                      )}
                      <div>
                        {group.items.map((item) => (
                          <SettingsField
                            key={item.key}
                            item={item}
                            speakerPresetNames={speakerPresetNames}
                            llmModelChoices={llmModels}
                            optionDisabled={llmOptionDisabled}
                            optionTitle={llmOptionTitle}
                          />
                        ))}
                      </div>
                    </div>
                  ))}

                  {activeSection === "general" && (
                    <Suspense fallback={<LoadingState label="Loading general settings..." />}>
                      <GeneralCategory />
                    </Suspense>
                  )}

                  {activeSection === "reader" && (
                    <Suspense fallback={<LoadingState label="Loading reader settings..." />}>
                      <ReaderCategory />
                    </Suspense>
                  )}

                  {activeSection === "audio" && (
                    <Suspense fallback={<LoadingState label="Loading audio settings..." />}>
                      <AudioCategory
                        baseUrl={llmBaseUrl}
                        status={llmStatus}
                        fetching={llmFetching}
                        testing={llmTesting}
                        onFetch={() => void fetchLlmModels()}
                        sample={llmSample}
                        onSampleChange={setLlmSample}
                        testDisabled={
                          !llmBaseUrl ||
                          !String(settingValues.llm_model ?? "").trim() ||
                          llmTesting ||
                          !llmSample.trim()
                        }
                        onTest={() => void testLlmCleanup()}
                        output={llmOut}
                      />
                    </Suspense>
                  )}

                  {activeSection === "folders" && (
                    <Suspense fallback={<LoadingState label="Loading folder settings..." />}>
                      <FoldersCategory />
                    </Suspense>
                  )}

                  {activeSection === "pronunciations" && (
                    <Suspense fallback={<LoadingState label="Loading pronunciations..." />}>
                      <PronunciationsCategory />
                    </Suspense>
                  )}

                  {activeSection === "backup" && (
                    <Suspense fallback={<LoadingState label="Loading backup settings..." />}>
                      <BackupCategory
                        busy={backupBusyAction !== null}
                        busyAction={backupBusyAction}
                        error={backupError}
                        summary={backupSummary}
                        onExport={() => void exportBackup()}
                        onImport={(file) => void importBackupFile(file)}
                      />
                    </Suspense>
                  )}

                  {activeSection === "system" && (
                    <Suspense fallback={<LoadingState label="Loading system settings..." />}>
                      <SystemCategory
                        userPluginsDir={
                          providersData?.user_plugins_dir ?? "~/.abogen/plugins"
                        }
                        localMachine={Boolean(caps?.local_machine)}
                        acceptedLicenses={acceptedLicenseKeys(
                          settingValues.accepted_engine_licenses,
                        )}
                        onReviewLicense={setReviewLicense}
                      />
                    </Suspense>
                  )}
                </Card>
              </div>
            </div>
          )}
        </>
      )}

      <EngineLicenseAcceptanceModal
        info={reviewLicense}
        open={reviewLicense !== null}
        accepted={
          reviewLicense !== null &&
          acceptedLicenseKeys(settingValues.accepted_engine_licenses).includes(
            reviewLicense.acceptanceKey,
          )
        }
        onClose={() => {
          setReviewLicense(null);
        }}
        onAccept={() => {
          if (!reviewLicense) return;
          const next = Array.from(
            new Set([
              ...acceptedLicenseKeys(settingValues.accepted_engine_licenses),
              reviewLicense.acceptanceKey,
            ]),
          );
          void setSetting("accepted_engine_licenses", next, { notify: false });
          setReviewLicense(null);
        }}
      />
    </div>
  );
}
