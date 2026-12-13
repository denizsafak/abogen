import { Suspense, lazy, useEffect, useMemo, useRef, useState } from "react";
import { Navigate, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Archive,
  BookOpen,
  Cpu,
  Download,
  FolderOpen,
  Headphones,
  Mic2,
  RotateCcw,
  Settings as SettingsIcon,
  Sparkles,
  Upload,
  Volume2,
} from "lucide-react";
import {
  api,
  type SettingSchemaItem,
} from "../api/client";
import { FolderPicker } from "../components/FolderPicker";
import { SettingsField, SettingsGroupHeading } from "../components/settings/SettingsField";
import { DeferredValueInput } from "../components/settings/DeferredValueInput";
import { LoadingState } from "../components/ui";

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
  Button,
  Card,
  Input,
  SearchInput,
  Switch,
  cn,
  useDialog,
} from "../components/ui";
import { EngineLicenseAcceptanceModal } from "../components/voices/EngineLicenseAcceptanceModal";
import { STRINGS } from "../i18n/strings";
import {
  acceptedLicenseKeys,
  type EngineLicenseInfo,
} from "../lib/engineLicenses";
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

interface CustomSearchSetting {
  id: string;
  sectionId: SettingsSectionId;
  sectionLabel: string;
  title: string;
  description: string;
  keywords: string[];
}

const CUSTOM_SETTINGS_SEARCH_ITEMS: CustomSearchSetting[] = [
  {
    id: "custom:ai-cleanup-test",
    sectionId: "audio",
    sectionLabel: "Audio",
    title: "AI Cleanup Connection & Test",
    description: "Fetch available models from your OpenAI-compatible server and test cleanup output.",
    keywords: ["llm", "ai cleanup", "fetch models", "test"],
  },
  {
    id: "custom:book-folders",
    sectionId: "folders",
    sectionLabel: "Library & Integrations",
    title: "Main Book Folders",
    description: "Choose the folders on disk scanned dynamically for books and audiobooks in your Library.",
    keywords: ["book_folders", "library", "folders", "scan", "directory", "path"],
  },
  {
    id: "custom:audiobookshelf",
    sectionId: "folders",
    sectionLabel: "Library & Integrations",
    title: "Audiobookshelf Integration",
    description: "Connect your Audiobookshelf server to upload finished audiobooks, covers, and chapters.",
    keywords: ["audiobookshelf", "abs", "upload", "token", "library_id", "integration"],
  },
  {
    id: "custom:calibre-opds",
    sectionId: "folders",
    sectionLabel: "Library & Integrations",
    title: "Calibre OPDS Library",
    description: "Browse and import e-books directly from your Calibre content server.",
    keywords: ["calibre", "opds", "library", "import", "ebook", "integration"],
  },
  {
    id: "custom:backup-import",
    sectionId: "backup",
    sectionLabel: "Backup & Import",
    title: "Backup & Import Settings",
    description: "Export preferences, voice mixes, cast presets, and pronunciations (excluding secrets) or restore from JSON.",
    keywords: ["backup", "export", "import", "restore", "json", "secrets", "settings"],
  },
  {
    id: "custom:custom-plugins-maintenance",
    sectionId: "system",
    sectionLabel: "System & Performance",
    title: "Custom Plugins & Cache Maintenance",
    description: "Scaffold local Python TTS plugins, clear temporary cache, or create a desktop shortcut.",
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
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  // Every control on this page reads and writes the one shared settings
  // store: changes apply and persist immediately, broadcast to every
  // other page showing the same setting, and notify (see lib/settings).
  // There is deliberately no page-local draft copy and no Save button.
  const {
    values: settingValues,
    setValue: setSetting,
    setIntegrationValue,
    resetAll,
    sections,
    categories,
    schemaByKey,
  } = useSettings();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();

  const { data: llmStatus } = useQuery({
    queryKey: ["llm-status"],
    queryFn: api.getLLMStatus,
    staleTime: 10_000,
  });

  const routeSection = params.section || searchParams.get("section") || "general";
  const [activeSection, setActiveSection] = useState<SettingsSectionId>(routeSection);
  const [searchQuery, setSearchQuery] = useState("");

  // Every category is addressable at /settings/<category>; the rail pushes a
  // new URL instead of keeping unshareable local state.
  useEffect(() => {
    setActiveSection(routeSection);
  }, [routeSection]);

  const selectSection = (sectionId: string) => {
    setActiveSection(sectionId);
    navigate(`/settings/${encodeURIComponent(sectionId)}`, { replace: false });
  };


  // Folders & Integrations state
  const [newFolderPath, setNewFolderPath] = useState("");

  // Developer plugin scaffold state
  const [pluginId, setPluginId] = useState("");
  const [pluginName, setPluginName] = useState("");
  const [pluginDesc, setPluginDesc] = useState("");

  // Pronunciations & Testers state

  // LLM state
  const [llmModels, setLlmModels] = useState<{ id: string; label?: string }[]>([]);
  const [llmFetching, setLlmFetching] = useState(false);
  const [reviewLicense, setReviewLicense] = useState<EngineLicenseInfo | null>(null);
  const [llmSample, setLlmSample] = useState(
    "I'll read the 1st edition at 3:30 p.m., Dr. Smith's favorite."
  );
  const [llmOut, setLlmOut] = useState<string | null>(null);

  // Backup/Import state (every setting is shown flat; there are no
  // collapsible disclosure sections anywhere in Settings)
  const [backupBusy, setBackupBusy] = useState(false);
  const [backupError, setBackupError] = useState<string | null>(null);
  const [backupSummary, setBackupSummary] = useState<{
    imported_sections: string[];
    warnings: string[];
    migrated_from_version: number;
    secrets_preserved: boolean;
  } | null>(null);
  const searchBackupInputRef = useRef<HTMLInputElement | null>(null);

  const { data: schemaData } = useQuery({
    queryKey: ["settings-schema"],
    queryFn: api.getSettingsSchema,
  });

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
  });

  const { data: foldersData } = useQuery({
    queryKey: ["book-folders"],
    queryFn: api.listBookFolders,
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

  const customSearchResults = useMemo(() => {
    if (searchTerms.length === 0) return [];
    return CUSTOM_SETTINGS_SEARCH_ITEMS.filter((entry) => {
      const hay = [
        entry.title,
        entry.description,
        entry.sectionLabel,
        ...entry.keywords,
      ]
        .join(" ")
        .toLowerCase();
      return searchTerms.every((term) => hay.includes(term));
    });
  }, [searchTerms]);

  const totalSearchHits = searchResults.length + customSearchResults.length;

  const setIntegrationField = (
    name: "audiobookshelf" | "calibre_opds",
    key: string,
    val: unknown,
    options?: { notifyTitle?: string; entryExtra?: Record<string, unknown> }
  ) => setIntegrationValue(name, key, val, options);


  const folders = foldersData?.folders ?? [];
  const speakerPresetNames = (speakerConfigsData?.configs ?? []).map((c) => c.name);

  const abs = ((settingValues.integrations as Record<string, Record<string, unknown>> | undefined)
    ?.audiobookshelf ?? {}) as Record<string, unknown>;
  const calibre = ((settingValues.integrations as Record<string, Record<string, unknown>> | undefined)
    ?.calibre_opds ?? {}) as Record<string, unknown>;

  // Defaults for nested integration fields, from the same schema
  // response (backend integration_defaults) - restore-to-default for
  // integrations uses the same shared button as registry settings.
  const integrationDefaults = schemaData?.integration_defaults ?? {};
  const integrationDefault = (name: string, field: string): unknown =>
    integrationDefaults[name]?.[field];
  const restoreIntegrationField = (
    name: "audiobookshelf" | "calibre_opds",
    field: string,
    label: string,
  ) => {
    const secretField = field === "api_token" || field === "password";
    void setIntegrationField(
      name,
      field,
      integrationDefault(name, field) ?? "",
      {
        notifyTitle: `${label} restored to default`,
        ...(secretField ? { entryExtra: { [`clear_${field}`]: true } } : {}),
      },
    );
  };


  // --- Shared tool handlers (used by the sections and by search results,
  // so a tool behaves identically wherever it is rendered) ---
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

  const linkBookFolder = async (path: string) => {
    setNewFolderPath(path);
    if (!path) return;
    try {
      await api.addBookFolder(path);
      setNewFolderPath("");
      await queryClient.invalidateQueries({ queryKey: ["book-folders"] });
      await queryClient.invalidateQueries({ queryKey: ["folder-books"] });
      await queryClient.invalidateQueries({ queryKey: ["library-books"] });
      success("Book folder linked to Library.");
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to add folder");
    }
  };

  const exportBackup = async () => {
    setBackupBusy(true);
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
      setBackupBusy(false);
    }
  };

  const importBackupFile = async (file: File) => {
    setBackupBusy(true);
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
        queryClient.invalidateQueries({ queryKey: ["providers"] }),
        queryClient.invalidateQueries({ queryKey: ["voice-profiles"] }),
        queryClient.invalidateQueries({ queryKey: ["book-folders"] }),
        queryClient.invalidateQueries({ queryKey: ["speaker-configs"] }),
        queryClient.invalidateQueries({ queryKey: ["pronunciations"] }),
      ]);
      success("Settings backup imported.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to import backup";
      setBackupError(msg);
      toastError(msg);
    } finally {
      setBackupBusy(false);
    }
  };

  const handleScaffoldPlugin = async () => {
    try {
      const res = await api.scaffoldProvider({
        id: pluginId.trim(),
        name: pluginName.trim(),
        description: pluginDesc.trim() || "Custom TTS plugin",
      });
      setPluginId("");
      setPluginName("");
      setPluginDesc("");
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      success(`Created starter plugin at ${res.created_dir}`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to scaffold plugin");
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

  /** Inline form for a non-setting tool result: the same control as on
   *  its page, never a link away. */
  const renderCustomTool = (entry: CustomSearchSetting) => {
    const heading = (
      <div className="min-w-0">
        <span className="text-[13.5px] font-medium text-[var(--c-ink)]">{entry.title}</span>
        <p className="mt-1 max-w-xl text-xs leading-relaxed text-[var(--c-ink-2)]">
          {entry.description}
        </p>
      </div>
    );
    if (entry.id === "custom:ai-cleanup-test") {
      return (
        <div key={entry.id} className="flex flex-col gap-3 border-b border-[var(--c-border)] py-4 last:border-b-0 sm:flex-row sm:items-center sm:justify-between">
          {heading}
          <div className="flex shrink-0 flex-col items-start gap-1 sm:items-end">
            <Button size="sm" variant="secondary" disabled={!llmBaseUrl || llmFetching} onClick={() => void fetchLlmModels()}>
              <Sparkles className="h-3.5 w-3.5" />
              {llmFetching ? "Fetching..." : "Fetch Available Models"}
            </Button>
            {!llmBaseUrl && (
              <span className="text-[11px] text-[var(--c-ink-3)]">Enter a base URL first</span>
            )}
          </div>
        </div>
      );
    }
    if (entry.id === "custom:book-folders") {
      return (
        <div key={entry.id} className="space-y-3 border-b border-[var(--c-border)] py-4 last:border-b-0">
          {heading}
          <FolderPicker value={newFolderPath} onChange={(path) => void linkBookFolder(path)} placeholder="Link a folder on disk..." buttonLabel={STRINGS.library.addFolder} modalTitle="Link Book Folder" />
          {folders.length > 0 && (
            <p className="truncate text-[11px] text-[var(--c-ink-3)]">{folders.map((f) => f.name).join(", ")}</p>
          )}
        </div>
      );
    }
    if (entry.id === "custom:audiobookshelf") {
      return (
        <div key={entry.id} className="space-y-3 border-b border-[var(--c-border)] py-4 last:border-b-0">
          <div className="flex items-center justify-between gap-3">
            {heading}
            <Switch checked={Boolean(abs.enabled)} onChange={(v) => setIntegrationField("audiobookshelf", "enabled", v)} label="Enable Audiobookshelf" />
          </div>
          <DeferredValueInput label="Server URL" defaultValue={String(integrationDefault("audiobookshelf", "base_url") ?? "")} onRestoreDefault={() => restoreIntegrationField("audiobookshelf", "base_url", "Audiobookshelf server URL")} savedValue={String(abs.base_url ?? "")} placeholder="https://abs.example.com" onSave={(text) => setIntegrationField("audiobookshelf", "base_url", text, { notifyTitle: "Audiobookshelf server URL updated" })} />
        </div>
      );
    }
    if (entry.id === "custom:calibre-opds") {
      return (
        <div key={entry.id} className="space-y-3 border-b border-[var(--c-border)] py-4 last:border-b-0">
          <div className="flex items-center justify-between gap-3">
            {heading}
            <Switch checked={Boolean(calibre.enabled)} onChange={(v) => setIntegrationField("calibre_opds", "enabled", v)} label="Enable Calibre OPDS" />
          </div>
          <DeferredValueInput label="Server URL" defaultValue={String(integrationDefault("calibre_opds", "base_url") ?? "")} onRestoreDefault={() => restoreIntegrationField("calibre_opds", "base_url", "Calibre OPDS server URL")} savedValue={String(calibre.base_url ?? "")} placeholder="https://opds.example.com" onSave={(text) => setIntegrationField("calibre_opds", "base_url", text, { notifyTitle: "Calibre OPDS server URL updated" })} />
        </div>
      );
    }
    if (entry.id === "custom:backup-import") {
      return (
        <div key={entry.id} className="flex flex-col gap-3 border-b border-[var(--c-border)] py-4 last:border-b-0 sm:flex-row sm:items-center sm:justify-between">
          {heading}
          <div className="flex shrink-0 flex-wrap gap-2">
            <input ref={searchBackupInputRef} type="file" accept=".json,application/json" className="hidden" onChange={async (e) => { const file = e.target.files?.[0]; e.target.value = ""; if (file) await importBackupFile(file); }} />
            <Button size="sm" variant="secondary" disabled={backupBusy} onClick={() => void exportBackup()}><Download className="h-3.5 w-3.5" />Export</Button>
            <Button size="sm" variant="secondary" disabled={backupBusy} onClick={() => searchBackupInputRef.current?.click()}><Upload className="h-3.5 w-3.5" />Import</Button>
          </div>
        </div>
      );
    }
    if (entry.id === "custom:custom-plugins-maintenance") {
      return (
        <div key={entry.id} className="space-y-3 border-b border-[var(--c-border)] py-4 last:border-b-0">
          {heading}
          <div className="flex flex-wrap items-center gap-2">
            <Input value={pluginId} onChange={(e) => setPluginId(e.target.value)} placeholder="Plugin ID (e.g. piper_local)" className="w-52" />
            <Input value={pluginName} onChange={(e) => setPluginName(e.target.value)} placeholder="Display Name" className="w-44" />
            <Button size="sm" variant="secondary" disabled={!pluginId.trim() || !pluginName.trim()} onClick={() => void handleScaffoldPlugin()}>Create Plugin Template</Button>
          </div>
        </div>
      );
    }
    return null;
  };

  /** Arrow keys move between result controls; Escape clears the search. */
  const handleSearchKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      setSearchQuery("");
      return;
    }
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    const focusables = Array.from(
      event.currentTarget.querySelectorAll<HTMLElement>(
        'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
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

  return (
    <div className="mx-auto max-w-6xl space-y-5 animate-fade-up">
      {/* Header + Save / Reset */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--c-ink)]">
            {STRINGS.settings.title}
          </h1>
          <p className="text-sm text-[var(--c-ink-2)]">{STRINGS.settings.subtitle}</p>
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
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

      {offlineRestartPending && (
        <div className="flex items-start gap-2.5 rounded-md border border-amber-500/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-700 dark:text-amber-300">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>
            Strict Offline Mode is {offlineDraft ? "enabled" : "disabled"} in your
            settings but {offlineActive ? "active" : "inactive"} in the running
            process. Restart Abogen for the change to take effect.
          </span>
        </div>
      )}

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
                {totalSearchHits === 1 ? "setting" : "settings"}
              </p>
            </div>
            <Button size="sm" variant="ghost" onClick={() => setSearchQuery("")}>
              Clear search
            </Button>
          </div>

          <Card className="p-5 space-y-6">
            {totalSearchHits === 0 ? (
              <div className="py-10 text-center text-sm text-[var(--c-ink-3)]">
                No settings matched &ldquo;{searchQuery}&rdquo;.
              </div>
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
                  const secTools = customSearchResults.filter(
                    (entry) => entry.sectionId === sec.id,
                  );
                  if (secItems.length === 0 && secTools.length === 0) return null;
                  return (
                    <div key={sec.id} className="space-y-5">
                      {secTools.length > 0 && (
                        <div>
                          <SettingsGroupHeading>{sec.label}</SettingsGroupHeading>
                          <div>{secTools.map((entry) => renderCustomTool(entry))}</div>
                        </div>
                      )}
                      {sec.categories.map((cat) => {
                        const catItems = secItems.filter((item) => item.category === cat);
                        if (catItems.length === 0) return null;
                        const catTitle = categories[cat] ?? cat;
                        return (
                          <div key={cat}>
                            <SettingsGroupHeading>
                              {catTitle === sec.label ? (
                                catTitle
                              ) : (
                                <>
                                  <span className="font-normal text-[var(--c-ink-3)]">
                                    {sec.label} /{" "}
                                  </span>
                                  {catTitle}
                                </>
                              )}
                            </SettingsGroupHeading>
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
                      {categories[searchResults.find((i) => !sectionLabelForCategory.has(i.category))?.category ?? ""] ?? "Other"}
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
                <button
                  key={sec.id}
                  type="button"
                  onClick={() => selectSection(sec.id)}
                  className={cn(
                    "flex w-full items-center gap-2.5 rounded-md px-3.5 py-2.5 text-left text-[13px] font-medium transition-colors cursor-pointer",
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
                </button>
              );
            })}
          </nav>

          {/* Active Section Body (Category header outside container) */}
          <div className="md:col-span-9 space-y-4">
            <div className="px-0.5">
              <h2 className="text-base font-semibold text-[var(--c-ink)]">
                {activeGroup.label}
              </h2>
              <p className="mt-0.5 text-xs text-[var(--c-ink-2)]">{activeGroup.description}</p>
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
                    onFetch={() => void fetchLlmModels()}
                    sample={llmSample}
                    onSampleChange={setLlmSample}
                    testDisabled={
                      !llmBaseUrl ||
                      !String(settingValues.llm_model ?? "").trim() ||
                      llmFetching
                    }
                    onTest={() => {
                      void (async () => {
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
                          toastError(
                            err instanceof Error ? err.message : "LLM test failed",
                          );
                        } finally {
                          await queryClient.invalidateQueries({
                            queryKey: ["llm-status"],
                          });
                        }
                      })();
                    }}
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
                    busy={backupBusy}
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
