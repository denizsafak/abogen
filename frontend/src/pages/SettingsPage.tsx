import { Suspense, lazy, useEffect, useMemo, useState } from "react";
import { Navigate, Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronDown,
  Cpu,
  FileAudio,
  Filter,
  FolderOpen,
  Mic2,
  Palette,
  RotateCcw,
  Settings as SettingsIcon,
  Sparkles,
  Volume2,
} from "lucide-react";
import { api, type SettingSchemaItem } from "../api/client";
import { LlmSetupGuide } from "../components/settings/LlmSetupGuide";
import { SettingsField, SettingsGroupHeading } from "../components/settings/SettingsField";
import { providerLanguageOptions } from "../components/voices/voiceUtils";
import {
  Alert,
  Button,
  Card,
  EmptyState,
  LoadingState,
  PageHeader,
  SearchInput,
  ToggleChip,
  cn,
  useDialog,
} from "../components/ui";
import { STRINGS } from "../i18n/strings";
import { useSettings } from "../lib/settings";
import {
  buildSectionResetPatch,
  countModifiedBySection,
  getModifiedSettings,
} from "../lib/settingsCore";
import { useToast } from "../lib/toast";
import {
  SettingsSearchResults,
  type SettingsToolResult,
} from "./settings/SettingsSearchResults";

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

type SettingsSectionId = string;

/** Icons for registry section ids (presentation only; labels, descriptions
 *  and category membership all come from the backend registry). */
const SECTION_ICONS: Record<string, typeof Palette> = {
  appearance: Palette,
  audio: Mic2,
  output: FileAudio,
  pronunciations: Volume2,
  folders: FolderOpen,
  system: Cpu,
};

interface ToolSearchItem {
  id: string;
  sectionId: SettingsSectionId;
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
    sectionId: "folders",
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
    sectionId: "system",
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
 * Flat, scannable Settings workspace with zero hidden "advanced options" toggles,
 * live modified-settings filtering, per-section resets, and instant search.
 */
export function SettingsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const params = useParams<{ section?: string }>();
  const queryClient = useQueryClient();
  const {
    values: settingValues,
    setValues,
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

  const routeSection = params.section || searchParams.get("section") || "appearance";
  const urlSearch = searchParams.get("q") || "";
  const [activeSection, setActiveSection] = useState<SettingsSectionId>(routeSection);
  const [searchQuery, setSearchQuery] = useState(urlSearch);
  const [showModifiedOnly, setShowModifiedOnly] = useState(false);
  const [openAdvancedSections, setOpenAdvancedSections] = useState<Record<string, boolean>>({});
  const [llmCardOpen, setLlmCardOpen] = useState<boolean | null>(null);

  useEffect(() => {
    setActiveSection(routeSection);
  }, [routeSection]);

  useEffect(() => {
    if (urlSearch) {
      setSearchQuery(urlSearch);
      setShowModifiedOnly(false);
    }
  }, [urlSearch]);

  const clearSearch = () => {
    setSearchQuery("");
    if (searchParams.has("q")) {
      const next = new URLSearchParams(searchParams);
      next.delete("q");
      setSearchParams(next, { replace: true });
    }
  };

  const [llmModels, setLlmModels] = useState<{ id: string; label?: string }[]>([]);
  const [llmFetching, setLlmFetching] = useState(false);
  const [llmTesting, setLlmTesting] = useState(false);
  const [llmSample, setLlmSample] = useState(
    "I'll read the 1st edition at 3:30 p.m., Dr. Smith's favorite."
  );
  const [llmOut, setLlmOut] = useState<string | null>(null);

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

  const modifiedItems = useMemo(
    () => getModifiedSettings(allSchemaItems, settingValues),
    [allSchemaItems, settingValues],
  );
  const modifiedBySection = useMemo(
    () => countModifiedBySection(sections, allSchemaItems, settingValues),
    [sections, allSchemaItems, settingValues],
  );
  const totalModifiedCount = modifiedItems.length;

  useEffect(() => {
    if (showModifiedOnly && totalModifiedCount === 0) {
      setShowModifiedOnly(false);
    }
  }, [showModifiedOnly, totalModifiedCount]);

  const activeGroup =
    sections.find((sec) => sec.id === activeSection) ??
    sections[0] ?? { id: "appearance", label: "", description: "", categories: [] };

  const groupedSectionItems = useMemo(
    () =>
      activeGroup.categories
        .map((cat) => ({ category: cat, items: byCategory.get(cat) ?? [] }))
        .filter((group) => group.items.length > 0),
    [activeGroup, byCategory]
  );

  const activeSectionItems = useMemo(
    () => groupedSectionItems.flatMap((group) => group.items),
    [groupedSectionItems],
  );
  const activeSectionModifiedPatch = useMemo(
    () => buildSectionResetPatch(activeSectionItems, settingValues, schemaByKey),
    [activeSectionItems, settingValues, schemaByKey],
  );
  const activeSectionModifiedCount = modifiedBySection[activeGroup.id] ?? 0;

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

  const toolSearchResults = useMemo<SettingsToolResult[]>(() => {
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

  const speakerPresetNames = (speakerConfigsData?.configs ?? []).map((c) => c.name);

  const languageOptions = useMemo(() => {
    const providerId = String(settingValues.tts_provider || "kokoro");
    const provider = (providersData?.providers ?? []).find(
      (item) => item.id === providerId,
    );
    return providerLanguageOptions(
      provider,
      String(settingValues.language || "en-US"),
      schemaByKey.get("language")?.option_labels ?? {},
    );
  }, [providersData, settingValues.tts_provider, settingValues.language, schemaByKey]);

  const llmBaseUrl = String(settingValues.llm_base_url ?? "").trim();
  const llmOptionDisabled = (value: string) =>
    value === "llm" && llmStatus?.state !== "working";
  const llmOptionTitle = (value: string) =>
    value === "llm" && llmStatus?.state !== "working"
      ? "Configure the endpoint, choose a model and pass Test before selecting AI cleanup."
      : undefined;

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
      const rawKey = String(settingValues.llm_api_key ?? "");
      const res = await api.listLLMModels({
        base_url: settingValues.llm_base_url,
        api_key: rawKey.includes("\u2022") ? undefined : rawKey,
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
      const rawKey = String(settingValues.llm_api_key ?? "");
      const res = await api.previewLLM({
        text: llmSample,
        base_url: settingValues.llm_base_url,
        api_key: rawKey.includes("\u2022") ? undefined : rawKey,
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
    return <Navigate to="/settings/appearance" replace />;
  }

  const loadError = schemaQuery.error ?? settingsQuery.error;
  const isLoading = schemaQuery.isLoading || settingsQuery.isLoading;

  const handleResetSection = async () => {
    const keys = Object.keys(activeSectionModifiedPatch);
    if (keys.length === 0) return;
    await confirm({
      title: `Reset ${activeGroup.label} settings?`,
      description: `${activeSectionModifiedCount} customized ${
        activeSectionModifiedCount === 1 ? "setting" : "settings"
      } in ${activeGroup.label} will return to default values.`,
      confirmLabel: "Reset section",
      destructive: true,
      onConfirm: async () => {
        const ok = await setValues(activeSectionModifiedPatch, {
          notifyTitle: `${activeGroup.label} reset to defaults`,
        });
        if (!ok) throw new Error("Section settings could not be reset.");
      },
    });
  };

  const header = (
    <PageHeader
      title={STRINGS.settings.title}
      subtitle="Manage appearance, audio, folders, pronunciations, backups, and system options."
      actions={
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
      }
    />
  );

  return (
    <div className="mx-auto max-w-5xl space-y-5">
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
          <div className="flex flex-wrap items-center gap-2">
            <div className="min-w-0 flex-1">
              <SearchInput
                value={searchQuery}
                onChange={(val) => {
                  setSearchQuery(val);
                  if (val.trim()) setShowModifiedOnly(false);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Escape") clearSearch();
                }}
                placeholder={STRINGS.settings.searchPlaceholder}
                aria-label="Search settings"
                clearLabel="Clear settings search"
              />
            </div>
            {totalModifiedCount > 0 && (
              <ToggleChip
                active={showModifiedOnly && !isSearching}
                icon={<Filter className="h-3.5 w-3.5" aria-hidden="true" />}
                onClick={() => {
                  if (isSearching) clearSearch();
                  setShowModifiedOnly((prev) => !prev);
                }}
                ariaLabel={`Show ${totalModifiedCount} modified settings`}
                className="min-h-11 shrink-0 sm:min-h-0"
              >
                <span className="tabular-nums">Modified ({totalModifiedCount})</span>
              </ToggleChip>
            )}
          </div>

          {isSearching ? (
            <SettingsSearchResults
              query={searchQuery}
              sections={sections}
              categories={categories}
              schemaByKey={schemaByKey}
              sectionLabelForCategory={sectionLabelForCategory}
              searchResults={searchResults}
              toolSearchResults={toolSearchResults}
              speakerPresetNames={speakerPresetNames}
              llmModelChoices={llmModels}
              optionDisabled={llmOptionDisabled}
              optionTitle={llmOptionTitle}
              languageOptions={languageOptions}
              onClearSearch={clearSearch}
            />
          ) : showModifiedOnly ? (
            <div className="space-y-6">
              <div className="flex flex-wrap items-end justify-between gap-3 px-0.5">
                <div>
                  <h2 className="text-base font-semibold text-[var(--c-ink)]">
                    Modified settings
                  </h2>
                  <p className="mt-0.5 text-xs tabular-nums text-[var(--c-ink-2)]">
                    {totalModifiedCount}{" "}
                    {totalModifiedCount === 1 ? "setting differs" : "settings differ"}{" "}
                    from defaults.
                  </p>
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  className="min-h-11 sm:min-h-0"
                  onClick={() => setShowModifiedOnly(false)}
                >
                  Show all categories
                </Button>
              </div>
              {sections.map((sec) => {
                const secItems = modifiedItems.filter(
                  (item) => sectionLabelForCategory.get(item.category)?.id === sec.id,
                );
                if (secItems.length === 0) return null;
                return (
                  <div key={sec.id}>
                    <SettingsGroupHeading>{sec.label}</SettingsGroupHeading>
                    <Card className="px-5 py-4">
                      {secItems.map((item) => (
                        <SettingsField
                          key={item.key}
                          item={item}
                          speakerPresetNames={speakerPresetNames}
                          llmModelChoices={llmModels}
                          optionDisabled={llmOptionDisabled}
                          optionTitle={llmOptionTitle}
                          languageOptions={languageOptions}
                        />
                      ))}
                    </Card>
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-6 md:grid-cols-12">
              {/* Left Settings Navigation Rail directly on canvas */}
              <nav className="h-fit space-y-1 md:col-span-3" aria-label="Settings categories">
                {sections.map((sec) => {
                  const Icon = SECTION_ICONS[sec.id] ?? SettingsIcon;
                  const active = activeSection === sec.id;
                  const modCount = modifiedBySection[sec.id] ?? 0;
                  return (
                    <Link
                      key={sec.id}
                      to={`/settings/${encodeURIComponent(sec.id)}`}
                      onClick={() => setActiveSection(sec.id)}
                      aria-current={active ? "page" : undefined}
                      className={cn(
                        "flex min-h-10 w-full items-center gap-2.5 rounded-md border px-3 py-2 text-left text-[13px] font-medium transition-colors cursor-pointer ds-focus",
                        active
                          ? "border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink)]"
                          : "border-transparent text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
                      )}
                    >
                      <Icon
                        className={cn(
                          "h-4 w-4 shrink-0",
                          active ? "text-[var(--c-ink)]" : "text-[var(--c-ink-3)]"
                        )}
                      />
                      <span className="min-w-0 flex-1 truncate">{sec.label}</span>
                      {modCount > 0 && (
                        <span
                          className="shrink-0 rounded-full bg-[var(--c-accent-soft)] px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-[var(--c-ink)]"
                          title={`${modCount} modified`}
                        >
                          {modCount}
                        </span>
                      )}
                    </Link>
                  );
                })}
              </nav>

              {/* Active Section Body: consistent grouped Cards */}
              <div className="min-w-0 md:col-span-9 space-y-5">
                <div className="flex flex-wrap items-start justify-between gap-2 px-0.5">
                  <div>
                    <h2 className="text-base font-semibold text-[var(--c-ink)]">
                      {activeGroup.label}
                    </h2>
                    <p className="mt-0.5 text-xs text-[var(--c-ink-2)]">
                      {activeGroup.description}
                    </p>
                  </div>
                  {activeSectionModifiedCount > 0 &&
                    Object.keys(activeSectionModifiedPatch).length > 0 && (
                      <Button
                        size="sm"
                        variant="ghost"
                        className="min-h-11 shrink-0 sm:min-h-0"
                        onClick={() => void handleResetSection()}
                      >
                        <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                        Reset section
                      </Button>
                    )}
                </div>
                <div className="space-y-5">
                  {(() => {
                    const SYSTEM_CORE_KEYS = new Set([
                      "use_gpu",
                      "disable_kokoro_internet",
                      "gpu_fallback_policy",
                      "model_idle_unload_minutes",
                    ]);
                    const llmGroup =
                      activeSection === "folders"
                        ? groupedSectionItems.find((g) => g.category === "llm")
                        : undefined;
                    const sectionGroups =
                      activeSection === "folders"
                        ? groupedSectionItems.filter((g) => g.category !== "llm")
                        : groupedSectionItems;

                    const directGroups =
                      activeSection === "pronunciations"
                        ? sectionGroups.filter((g) => g.category !== "normalization")
                        : activeSection === "system"
                          ? [
                              {
                                category: "system_core",
                                items: sectionGroups
                                  .flatMap((g) => g.items)
                                  .filter((item) => SYSTEM_CORE_KEYS.has(item.key)),
                              },
                            ].filter((g) => g.items.length > 0)
                          : sectionGroups;

                    const collapsibleGroups =
                      activeSection === "pronunciations"
                        ? sectionGroups.filter((g) => g.category === "normalization")
                        : activeSection === "system"
                          ? sectionGroups
                              .map((g) => ({
                                category: g.category,
                                items: g.items.filter(
                                  (item) => !SYSTEM_CORE_KEYS.has(item.key),
                                ),
                              }))
                              .filter((g) => g.items.length > 0)
                          : [];

                    const collapsibleCount = collapsibleGroups.reduce(
                      (sum, g) => sum + g.items.length,
                      0,
                    );
                    const hasModifiedCollapsible = collapsibleGroups.some((g) =>
                      g.items.some((item) => modifiedItems.some((m) => m.key === item.key)),
                    );
                    const collapsibleOpen = Boolean(
                      openAdvancedSections[activeGroup.id] || hasModifiedCollapsible,
                    );
                    const collapsibleLabel =
                      activeSection === "pronunciations"
                        ? `Detailed text normalization rules (${collapsibleCount})`
                        : `Paths & server configuration (${collapsibleCount})`;
                    const llmModified = Boolean(
                      llmGroup?.items.some((item) =>
                        modifiedItems.some((m) => m.key === item.key),
                      ),
                    );
                    const isLlmOpen = llmCardOpen ?? Boolean(llmBaseUrl || llmModified);

                    const renderCardGroups = (groups: typeof groupedSectionItems) =>
                      groups.map((group) => (
                        <div key={group.category}>
                          <SettingsGroupHeading>
                            {group.category === "system_core"
                              ? "Hardware & General"
                              : categories[group.category] ?? group.category}
                          </SettingsGroupHeading>
                          <Card className="px-5 py-4">
                            {group.items.map((item) => (
                              <SettingsField
                                key={item.key}
                                item={item}
                                speakerPresetNames={speakerPresetNames}
                                llmModelChoices={llmModels}
                                optionDisabled={llmOptionDisabled}
                                optionTitle={llmOptionTitle}
                                languageOptions={languageOptions}
                              />
                            ))}
                          </Card>
                        </div>
                      ));

                    return (
                      <>
                        {activeSection === "pronunciations" && (
                          <Suspense fallback={<LoadingState label="Loading pronunciations..." />}>
                            <PronunciationsCategory />
                          </Suspense>
                        )}

                        {renderCardGroups(directGroups)}

                        {activeSection === "folders" && (
                          <Suspense fallback={<LoadingState label="Loading folder settings..." />}>
                            <FoldersCategory />
                          </Suspense>
                        )}

                        {activeSection === "folders" && llmGroup && (
                          <Card className="overflow-hidden">
                            <button
                              type="button"
                              aria-expanded={isLlmOpen}
                              onClick={() => setLlmCardOpen(!isLlmOpen)}
                              className="flex w-full cursor-pointer items-center justify-between gap-3 px-5 py-4 text-left transition-colors hover:bg-[var(--c-hover)] ds-focus"
                            >
                              <div className="flex min-w-0 items-center gap-2.5">
                                <Sparkles className="h-4 w-4 shrink-0 text-[var(--c-ink-2)]" aria-hidden="true" />
                                <div className="min-w-0">
                                  <span className="block text-[13.5px] font-medium text-[var(--c-ink)]">
                                    AI Text Cleanup (Optional)
                                  </span>
                                  <span className="block truncate text-xs text-[var(--c-ink-3)]">
                                    {llmStatus?.label ?? "Connect a local or hosted AI cleanup server"}
                                  </span>
                                </div>
                              </div>
                              <ChevronDown
                                className={cn(
                                  "h-4 w-4 shrink-0 text-[var(--c-ink-3)] transition-transform duration-[var(--duration-fast)] ease-[var(--ease-out)] motion-reduce:transition-none",
                                  isLlmOpen && "rotate-180",
                                )}
                                aria-hidden="true"
                              />
                            </button>
                            {isLlmOpen && (
                              <div className="space-y-4 border-t border-[var(--c-border)] px-5 pb-5 pt-4">
                                <div>
                                  {llmGroup.items.map((item) => (
                                    <SettingsField
                                      key={item.key}
                                      item={item}
                                      speakerPresetNames={speakerPresetNames}
                                      llmModelChoices={llmModels}
                                      optionDisabled={llmOptionDisabled}
                                      optionTitle={llmOptionTitle}
                                      languageOptions={languageOptions}
                                    />
                                  ))}
                                </div>
                                <LlmSetupGuide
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
                              </div>
                            )}
                          </Card>
                        )}

                        {activeSection === "system" && (
                          <div>
                            <SettingsGroupHeading>Backup & Restore</SettingsGroupHeading>
                            <Card className="p-5">
                              <Suspense fallback={<LoadingState label="Loading backup settings..." />}>
                                <BackupCategory />
                              </Suspense>
                            </Card>
                          </div>
                        )}

                        {activeSection === "system" && (
                          <Suspense fallback={<LoadingState label="Loading system settings..." />}>
                            <SystemCategory
                              userPluginsDir={
                                providersData?.user_plugins_dir ?? "~/.abogen/plugins"
                              }
                              localMachine={Boolean(caps?.local_machine)}
                            />
                          </Suspense>
                        )}

                        {collapsibleCount > 0 && (
                          <Card className="overflow-hidden">
                            <button
                              type="button"
                              aria-expanded={collapsibleOpen}
                              onClick={() =>
                                setOpenAdvancedSections((prev) => ({
                                  ...prev,
                                  [activeGroup.id]: !collapsibleOpen,
                                }))
                              }
                              className="flex w-full cursor-pointer items-center justify-between gap-3 px-5 py-4 text-left transition-colors hover:bg-[var(--c-hover)] ds-focus"
                            >
                              <span className="text-[13.5px] font-medium text-[var(--c-ink)] tabular-nums">
                                {collapsibleLabel}
                              </span>
                              <ChevronDown
                                className={cn(
                                  "h-4 w-4 shrink-0 text-[var(--c-ink-3)] transition-transform duration-[var(--duration-fast)] ease-[var(--ease-out)] motion-reduce:transition-none",
                                  collapsibleOpen && "rotate-180",
                                )}
                                aria-hidden="true"
                              />
                            </button>
                            {collapsibleOpen && (
                              <div className="space-y-5 border-t border-[var(--c-border)] px-5 pb-5 pt-4">
                                {collapsibleGroups.map((group) => (
                                  <div key={group.category}>
                                    {collapsibleGroups.length > 1 && (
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
                                          languageOptions={languageOptions}
                                        />
                                      ))}
                                    </div>
                                  </div>
                                ))}
                              </div>
                            )}
                          </Card>
                        )}
                      </>
                    );
                  })()}
                </div>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
