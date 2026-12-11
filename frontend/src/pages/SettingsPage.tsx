import { useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Archive,
  BookOpen,
  CheckCircle2,
  CircleDashed,
  Cpu,
  Download,
  FolderOpen,
  FolderPlus,
  Cloud,
  Headphones,
  Mic2,
  PlugZap,
  Plus,
  RefreshCw,
  RotateCcw,
  Settings as SettingsIcon,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
  Upload,
  Volume2,
} from "lucide-react";
import {
  api,
  type ApiProviderPreset,
  type ProviderDescriptor,
  type SettingSchemaItem,
} from "../api/client";
import type { ModelDownloadNotice } from "../api/sse";
import { FolderPicker } from "../components/FolderPicker";
import { ApiProviderModal } from "../components/models/ApiProviderModal";
import { SettingsField, SettingsGroupHeading } from "../components/settings/SettingsField";
import { DeferredValueInput } from "../components/settings/DeferredValueInput";
import {
  Badge,
  Button,
  Card,
  Input,
  ProgressBar,
  RestoreDefaultButton,
  SearchInput,
  Switch,
  Textarea,
  cn,
  useDialog,
} from "../components/ui";
import { LanguageSelect } from "../components/voices/LanguageSelect";
import { EngineLicenseAcceptanceModal } from "../components/voices/EngineLicenseAcceptanceModal";
import { ProviderSettingsModal } from "../components/voices/ProviderSettingsModal";
import { formatProviderName } from "../components/voices/voiceUtils";
import { STRINGS } from "../i18n/strings";
import {
  acceptedLicenseKeys,
  API_PROVIDER_TERMS,
  ENGINE_LICENSES,
  type EngineLicenseInfo,
} from "../lib/engineLicenses";
import { useSettings } from "../lib/settings";
import { useToast } from "../lib/toast";
import { useVoicePreview } from "../lib/voicePreviewPlayer";

type SettingsSectionId = string;

/** Icons for registry section ids (presentation only; labels, descriptions
 *  and category membership all come from the backend registry). */
const SECTION_ICONS: Record<string, typeof BookOpen> = {
  general: BookOpen,
  audio: Mic2,
  pronunciations: Volume2,
  providers: Cloud,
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
    id: "custom:voice-engines-models",
    sectionId: "providers",
    sectionLabel: "Providers & Models",
    title: "Local Voice Engines & spaCy Models",
    description: "Check or download Kokoro, Supertonic, and spaCy language model caches.",
    keywords: ["kokoro", "supertonic", "spacy", "models", "download", "cache", "offline", "voices"],
  },
  {
    id: "custom:api-providers",
    sectionId: "providers",
    sectionLabel: "Providers & Models",
    title: "Connected OpenAI-Compatible API Providers",
    description: "Add, edit, or test external text-to-speech endpoints and API keys.",
    keywords: ["api", "openai", "elevenlabs", "endpoint", "remote", "provider", "key"],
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

const PRONUNCIATION_LANGS = ["en", "es", "fr", "hi", "it", "ja", "pt", "zh"];

/**
 * Flat, scannable Settings workspace with zero hidden "advanced options" toggles
 * and clean visual controls across all categories.
 */
export function SettingsPage({
  modelNotice = null,
}: {
  modelNotice?: ModelDownloadNotice | null;
}) {
  const [searchParams] = useSearchParams();
  const queryClient = useQueryClient();
  // Every control on this page reads and writes the one shared settings
  // store: changes apply and persist immediately, broadcast to every
  // other page showing the same setting, and notify (see lib/settings).
  // There is deliberately no page-local draft copy and no Save button.
  const {
    values: settingValues,
    setIntegrationValue,
    resetAll,
    sections,
    categories,
    schemaByKey,
  } = useSettings();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();
  const { playingKey, togglePreview } = useVoicePreview();

  const initialSection = (searchParams.get("section") as SettingsSectionId) || "general";
  const [activeSection, setActiveSection] = useState<SettingsSectionId>(initialSection);
  const [searchQuery, setSearchQuery] = useState("");


  // Folders & Integrations state
  const [newFolderPath, setNewFolderPath] = useState("");
  const [absFolders, setAbsFolders] = useState<{ id: string; name?: string; fullPath?: string }[]>([]);

  // Providers & Cache state
  const [apiModalOpen, setApiModalOpen] = useState(false);
  const [editingProvider, setEditingProvider] = useState<ProviderDescriptor | null>(null);
  const [configurePreset, setConfigurePreset] = useState<ApiProviderPreset | null>(null);
  const [settingsProvider, setSettingsProvider] = useState<ProviderDescriptor | null>(null);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [providerTestResults, setProviderTestResults] = useState<
    Record<string, { ok: boolean; message: string }>
  >({});
  const [providerBusy, setProviderBusy] = useState(false);

  // Developer plugin scaffold state
  const [pluginId, setPluginId] = useState("");
  const [pluginName, setPluginName] = useState("");
  const [pluginDesc, setPluginDesc] = useState("");

  // Pronunciations & Testers state
  const [pronLang, setPronLang] = useState("en");
  const [pronToken, setPronToken] = useState("");
  const [pronSpoken, setPronSpoken] = useState("");
  const [pronVoice, setPronVoice] = useState("");
  const [normSample, setNormSample] = useState(
    "Dr. Evans paid $240 in 1998 for St. Jude's 2nd volume."
  );
  const [normOut, setNormOut] = useState<string | null>(null);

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
  const backupFileInputRef = useRef<HTMLInputElement | null>(null);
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

  const { data: cacheData, isLoading: cacheLoading } = useQuery({
    queryKey: ["models-status"],
    queryFn: api.getModelsStatus,
  });

  const { data: pronunciationsData } = useQuery({
    queryKey: ["pronunciations", pronLang],
    queryFn: () => api.listPronunciations(pronLang),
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

  const providers = providersData?.providers ?? [];
  const localProviders = providers.filter((p) => p.source !== "api");
  const apiProviders = providers.filter((p) => p.source === "api");
  const presets = providersData?.presets ?? [];
  // Provider list rows: every preset gets a row (Configure when not set
  // up, Configured + actions once configured); configured providers
  // without a matching preset (custom endpoints) get their own row too.
  // The heading count below counts configured providers only.
  const providerListItems: { preset?: ApiProviderPreset; configured?: ProviderDescriptor }[] = [
    ...presets
      .filter((p) => p.id !== "custom_api")
      .map((preset) => ({
        preset,
        configured: apiProviders.find((p) => p.preset === preset.id || p.id === preset.id),
      })),
    ...apiProviders
      .filter(
        (p) =>
          !presets.some(
            (preset) =>
              preset.id !== "custom_api" && (p.preset === preset.id || p.id === preset.id),
          ),
      )
      .map((configured) => ({ configured })),
  ];
  const selectedProviderId = String(settingValues.tts_provider || "kokoro");
  const selectedVoiceId = String(settingValues.voice || "af_heart");

  const folders = foldersData?.folders ?? [];
  const speakerPresetNames = (speakerConfigsData?.configs ?? []).map((c) => c.name);
  const voicesInstalled = (cacheData?.kokoro_voices ?? []).filter((v) => v.installed).length;
  const voicesTotal = cacheData?.kokoro_voices.length ?? 0;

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
  const renderIntegrationRestore = (
    name: "audiobookshelf" | "calibre_opds",
    field: string,
    label: string,
  ) => {
    const current =
      name === "audiobookshelf" ? abs[field] : calibre[field];
    const modified =
      JSON.stringify(current ?? integrationDefault(name, field)) !==
      JSON.stringify(integrationDefault(name, field));
    return (
      <RestoreDefaultButton
        title={label}
        visible={modified}
        onRestore={() => restoreIntegrationField(name, field, label)}
      />
    );
  };


  // --- Shared tool handlers (used by the sections and by search results,
  // so a tool behaves identically wherever it is rendered) ---
  const llmBaseUrl = String(settingValues.llm_base_url ?? "").trim();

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
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to fetch LLM models");
    } finally {
      setLlmFetching(false);
    }
  };

  /** Start or cancel the offline model/voice download (shared by the
   *  Providers section and the search-result tool form). */
  const toggleModelDownload = async () => {
    if (cacheData?.downloading) {
      await api.cancelModelDownload();
    } else {
      await api.startModelDownload();
    }
    await queryClient.invalidateQueries({ queryKey: ["models-status"] });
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
            forceVisible
            highlight={searchQuery.trim()}
          />
        )}
        <SettingsField
          item={item}
          speakerPresetNames={speakerPresetNames}
          llmModelChoices={llmModels}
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
    if (entry.id === "custom:voice-engines-models") {
      return (
        <div key={entry.id} className="space-y-3 border-b border-[var(--c-border)] py-4 last:border-b-0">
          {heading}
          {cacheData && (
            <p className="text-[11px] text-[var(--c-ink-3)]">
              {voicesInstalled} of {voicesTotal} Kokoro voices installed
            </p>
          )}
          <div className="flex flex-wrap items-center gap-2">
            {localProviders
              .filter((prov) => prov.id !== "kokoro")
              .map((prov) => (
                <Button key={prov.id} size="sm" variant="secondary" onClick={() => setSettingsProvider(prov)}>
                  {formatProviderName(prov)} settings
                </Button>
              ))}
            {cacheData?.downloading ? (
              <Button size="sm" variant="danger" onClick={() => void toggleModelDownload()}>
                <Square className="h-3.5 w-3.5" />
                Cancel download
              </Button>
            ) : (
              <Button size="sm" variant="secondary" onClick={() => void toggleModelDownload()}>
                <Download className="h-3.5 w-3.5" />
                Download all missing
              </Button>
            )}
          </div>
        </div>
      );
    }
    if (entry.id === "custom:api-providers") {
      return (
        <div key={entry.id} className="flex flex-col gap-3 border-b border-[var(--c-border)] py-4 last:border-b-0 sm:flex-row sm:items-center sm:justify-between">
          {heading}
          <Button size="sm" variant="secondary" className="shrink-0" onClick={() => { setEditingProvider(null); setConfigurePreset(null); setApiModalOpen(true); }}>
            <Plus className="h-3.5 w-3.5" />
            Add API Provider
          </Button>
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
                  onClick={() => setActiveSection(sec.id)}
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
                      />
                    ))}
                  </div>
                </div>
              ))}

              {/* AI cleanup: fetch models + test (guarded; see fetchLlmModels) */}
              {activeSection === "audio" && (
                <div className="border-t border-[var(--c-border)] pt-4 space-y-3">
                  <div className="text-xs font-semibold text-[var(--c-ink)]">
                    AI Cleanup Connection &amp; Test
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={!llmBaseUrl || llmFetching}
                      onClick={() => void fetchLlmModels()}
                    >
                      <Sparkles className="h-3.5 w-3.5" />
                      {llmFetching ? "Fetching..." : "Fetch Available Models"}
                    </Button>
                    {!llmBaseUrl && (
                      <span className="self-center text-[11px] text-[var(--c-ink-3)]">
                        Enter a base URL first
                      </span>
                    )}
                  </div>
                  <Textarea
                    rows={2}
                    value={llmSample}
                    onChange={(e) => setLlmSample(e.target.value)}
                  />
                  <Button
                    size="sm"
                    onClick={async () => {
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
                      } catch (err) {
                        toastError(err instanceof Error ? err.message : "LLM test failed");
                      }
                    }}
                  >
                    Test AI Cleanup
                  </Button>
                  {llmOut !== null && (
                    <div className="rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-3 font-mono text-xs">
                      {llmOut}
                    </div>
                  )}
                </div>
              )}

              {/* Book Folders & Connected Libraries */}
              {activeSection === "folders" && (
                <div className="space-y-6">
                  <div className="space-y-3">
                    <div>
                      <h3 className="text-sm font-semibold">Main Book Folders</h3>
                      <p className="text-xs text-[var(--c-ink-2)]">
                        Folders scanned for EPUB/PDF books and existing audiobooks in your Library.
                      </p>
                    </div>
                    <FolderPicker
                      value={newFolderPath}
                      onChange={(path) => void linkBookFolder(path)}
                      placeholder="Link a folder on disk..."
                      buttonLabel={STRINGS.library.addFolder}
                      modalTitle="Link Book Folder"
                    />
                    <div className="overflow-hidden divide-y divide-[var(--c-border)] rounded-lg border border-[var(--c-border)]">
                      {folders.length === 0 ? (
                        <div className="p-5 text-center text-xs text-[var(--c-ink-3)]">
                          No main book folders configured yet.
                        </div>
                      ) : (
                        folders.map((folder) => (
                          <div
                            key={folder.path}
                            className="flex items-center justify-between gap-3 p-3 text-xs"
                          >
                            <div className="min-w-0">
                              <div className="font-semibold text-[var(--c-ink)]">{folder.name}</div>
                              <div className="truncate font-mono text-[11px] text-[var(--c-ink-3)]">
                                {folder.path}
                              </div>
                            </div>
                            <Button
                              size="sm"
                              variant="ghost"
                              aria-label={`Remove ${folder.name} folder`}
                              onClick={async () => {
                                await confirm({
                                  title: `Remove "${folder.name}"?`,
                                  description:
                                    "Books in this folder will no longer appear in your Library. Files on disk are not deleted.",
                                  confirmLabel: "Remove Folder",
                                  destructive: true,
                                  onConfirm: async () => {
                                    await api.removeBookFolder(folder.path);
                                    await queryClient.invalidateQueries({ queryKey: ["book-folders"] });
                                  },
                                });
                              }}
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        ))
                      )}
                    </div>
                  </div>

                  {/* Audiobookshelf */}
                  <div className="border-t border-[var(--c-border)] pt-5 space-y-3">
                    <div className="flex items-center justify-between">
                      <div>
                        <h3 className="flex items-center gap-1.5 text-sm font-semibold">Audiobookshelf {renderIntegrationRestore("audiobookshelf", "enabled", "Audiobookshelf")}</h3>
                        <p className="text-xs text-[var(--c-ink-2)]">
                          Push finished audiobooks, covers, and chapters to your Audiobookshelf server.
                        </p>
                      </div>
                      <Switch
                        checked={Boolean(abs.enabled)}
                        onChange={(v) => setIntegrationField("audiobookshelf", "enabled", v)}
                        label="Enable Audiobookshelf"
                      />
                    </div>
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <DeferredValueInput
                        label="Server URL"
                        defaultValue={String(integrationDefault("audiobookshelf", "base_url") ?? "")}
                        onRestoreDefault={() => restoreIntegrationField("audiobookshelf", "base_url", "Audiobookshelf server URL")}
                        savedValue={String(abs.base_url ?? "")}
                        placeholder="https://abs.example.com"
                        onSave={(text) =>
                          setIntegrationField("audiobookshelf", "base_url", text, {
                            notifyTitle: "Audiobookshelf server URL updated",
                          })
                        }
                      />
                      <DeferredValueInput
                        label="API Token"
                        defaultValue={String(integrationDefault("audiobookshelf", "api_token") ?? "")}
                        onRestoreDefault={() => restoreIntegrationField("audiobookshelf", "api_token", "Audiobookshelf API token")}
                        secret
                        savedValue={String(abs.api_token ?? "")}
                        placeholder="Leave blank to keep saved token"
                        onSave={(text) =>
                          setIntegrationField("audiobookshelf", "api_token", text, {
                            notifyTitle: "Audiobookshelf API token updated",
                          })
                        }
                      />
                      <DeferredValueInput
                        label="Library ID"
                        defaultValue={String(integrationDefault("audiobookshelf", "library_id") ?? "")}
                        onRestoreDefault={() => restoreIntegrationField("audiobookshelf", "library_id", "Audiobookshelf library ID")}
                        savedValue={String(abs.library_id ?? "")}
                        onSave={(text) =>
                          setIntegrationField("audiobookshelf", "library_id", text, {
                            notifyTitle: "Audiobookshelf library ID updated",
                          })
                        }
                      />
                      <DeferredValueInput
                        label="Folder"
                        defaultValue={String(integrationDefault("audiobookshelf", "folder_id") ?? "")}
                        onRestoreDefault={() => restoreIntegrationField("audiobookshelf", "folder_id", "Audiobookshelf folder")}
                        savedValue={String(abs.folder_id ?? "")}
                        onSave={(text) =>
                          setIntegrationField("audiobookshelf", "folder_id", text, {
                            notifyTitle: "Audiobookshelf folder updated",
                          })
                        }
                      />
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2 text-xs text-[var(--c-ink-2)]">
                        <Switch
                          checked={Boolean(abs.auto_send)}
                          onChange={(v) => setIntegrationField("audiobookshelf", "auto_send", v)}
                          label="Automatically send finished jobs"
                        />
                        <span className="flex items-center gap-1.5">Automatically upload finished books {renderIntegrationRestore("audiobookshelf", "auto_send", "Automatically send finished jobs")}</span>
                      </div>
                      <div className="flex gap-2">
                        <Button
                          size="sm"
                          onClick={async () => {
                            try {
                              const res = await api.testAudiobookshelf({
                                ...abs,
                                use_saved_token: true,
                              });
                              success(res.message);
                            } catch (err) {
                              toastError(err instanceof Error ? err.message : "Test failed");
                            }
                          }}
                        >
                          Test Connection
                        </Button>
                        <Button
                          size="sm"
                          onClick={async () => {
                            try {
                              const res = await api.getAudiobookshelfFolders({
                                ...abs,
                                use_saved_token: true,
                              });
                              setAbsFolders(res.folders);
                            } catch (err) {
                              toastError(err instanceof Error ? err.message : "Failed to load folders");
                            }
                          }}
                        >
                          Load Folders
                        </Button>
                      </div>
                    </div>
                    {absFolders.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {absFolders.map((f) => (
                          <Button
                            key={f.id}
                            size="sm"
                            variant="ghost"
                            onClick={() => setIntegrationField("audiobookshelf", "folder_id", f.id)}
                          >
                            {f.name || f.fullPath || f.id}
                          </Button>
                        ))}
                      </div>
                    )}

                    <div className="border-t border-[var(--c-border)]/70 pt-3">
                      <h4 className="pb-2 text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                        Delivery options
                      </h4>
                      <div className="space-y-3">
                          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                            <DeferredValueInput
                              label="Collection ID (optional)"
                              defaultValue={String(integrationDefault("audiobookshelf", "collection_id") ?? "")}
                              onRestoreDefault={() => restoreIntegrationField("audiobookshelf", "collection_id", "Audiobookshelf collection ID")}
                              savedValue={String(abs.collection_id ?? "")}
                              placeholder="Add uploaded items to a collection"
                              onSave={(text) =>
                                setIntegrationField("audiobookshelf", "collection_id", text, {
                                  notifyTitle: "Audiobookshelf collection ID updated",
                                })
                              }
                            />
                            <DeferredValueInput
                              label="Request Timeout (seconds)"
                              defaultValue={String(integrationDefault("audiobookshelf", "timeout") ?? 30)}
                              onRestoreDefault={() => restoreIntegrationField("audiobookshelf", "timeout", "Audiobookshelf request timeout")}
                              inputType="number"
                              savedValue={String(abs.timeout ?? integrationDefault("audiobookshelf", "timeout") ?? 30)}
                              validate={(text) => {
                                const value = Number(text);
                                if (!Number.isInteger(value) || value < 5 || value > 300) {
                                  return "Request timeout must be a whole number between 5 and 300 seconds.";
                                }
                                return null;
                              }}
                              onSave={(text) =>
                                setIntegrationField("audiobookshelf", "timeout", Number(text), {
                                  notifyTitle: "Audiobookshelf request timeout updated",
                                })
                              }
                            />
                          </div>
                          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                            {(
                              [
                                ["send_cover", "Upload cover image"],
                                ["send_chapters", "Upload chapter metadata"],
                                ["send_subtitles", "Upload subtitle files"],
                                ["verify_ssl", "Verify SSL certificates"],
                              ] as const
                            ).map(([fieldKey, label]) => (
                              <div
                                key={fieldKey}
                                className="flex items-center justify-between gap-3 py-1.5 text-xs text-[var(--c-ink-2)]"
                              >
                                <span className="flex items-center gap-1.5">{label} {renderIntegrationRestore("audiobookshelf", fieldKey, label)}</span>
                                <Switch
                                  checked={Boolean(abs[fieldKey] ?? true)}
                                  onChange={(v) => setIntegrationField("audiobookshelf", fieldKey, v)}
                                  label={label}
                                />
                              </div>
                            ))}
                          </div>
                      </div>
                    </div>
                  </div>

                  {/* Calibre OPDS */}
                  <div className="border-t border-[var(--c-border)] pt-5 space-y-3">
                    <div className="flex items-center justify-between">
                      <div>
                        <h3 className="flex items-center gap-1.5 text-sm font-semibold">Calibre OPDS {renderIntegrationRestore("calibre_opds", "enabled", "Calibre OPDS")}</h3>
                        <p className="text-xs text-[var(--c-ink-2)]">
                          Browse your Calibre catalog inside New Audiobook.
                        </p>
                      </div>
                      <Switch
                        checked={Boolean(calibre.enabled)}
                        onChange={(v) => setIntegrationField("calibre_opds", "enabled", v)}
                        label="Enable Calibre OPDS"
                      />
                    </div>
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                      <DeferredValueInput
                        label="OPDS URL"
                        defaultValue={String(integrationDefault("calibre_opds", "base_url") ?? "")}
                        onRestoreDefault={() => restoreIntegrationField("calibre_opds", "base_url", "Calibre OPDS URL")}
                        savedValue={String(calibre.base_url ?? "")}
                        placeholder="http://localhost:8080/opds"
                        onSave={(text) =>
                          setIntegrationField("calibre_opds", "base_url", text, {
                            notifyTitle: "Calibre OPDS URL updated",
                          })
                        }
                      />
                      <DeferredValueInput
                        label="Username"
                        defaultValue={String(integrationDefault("calibre_opds", "username") ?? "")}
                        onRestoreDefault={() => restoreIntegrationField("calibre_opds", "username", "Calibre username")}
                        savedValue={String(calibre.username ?? "")}
                        onSave={(text) =>
                          setIntegrationField("calibre_opds", "username", text, {
                            notifyTitle: "Calibre username updated",
                          })
                        }
                      />
                      <DeferredValueInput
                        label="Password"
                        defaultValue={String(integrationDefault("calibre_opds", "password") ?? "")}
                        onRestoreDefault={() => restoreIntegrationField("calibre_opds", "password", "Calibre password")}
                        secret
                        savedValue={String(calibre.password ?? "")}
                        onSave={(text) =>
                          setIntegrationField("calibre_opds", "password", text, {
                            notifyTitle: "Calibre password updated",
                          })
                        }
                      />
                    </div>
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2 text-xs text-[var(--c-ink-2)]">
                        <Switch
                          checked={Boolean(calibre.verify_ssl ?? true)}
                          onChange={(v) => setIntegrationField("calibre_opds", "verify_ssl", v)}
                          label="Verify SSL certificates"
                        />
                        <span className="flex items-center gap-1.5">Verify SSL certificates {renderIntegrationRestore("calibre_opds", "verify_ssl", "Verify SSL certificates")}</span>
                      </div>
                      <Button
                        size="sm"
                        onClick={async () => {
                          try {
                            const res = await api.testCalibre({
                              ...calibre,
                              use_saved_password: true,
                            });
                            success(res.message);
                          } catch (err) {
                            toastError(err instanceof Error ? err.message : "Test failed");
                          }
                        }}
                      >
                        Test Calibre OPDS
                      </Button>
                    </div>
                  </div>
                </div>
              )}

              {/* Providers & APIs */}
              {activeSection === "providers" && (
                <div className="space-y-6">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="text-xs text-[var(--c-ink-2)]">
                      Connect OpenAI-compatible voice APIs or manage local offline voice models.
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={providerBusy}
                        onClick={async () => {
                          setProviderBusy(true);
                          try {
                            await api.reloadProviders();
                            await queryClient.invalidateQueries({ queryKey: ["providers"] });
                            success("Reloaded providers.");
                          } finally {
                            setProviderBusy(false);
                          }
                        }}
                      >
                        <RefreshCw className="h-3.5 w-3.5" />
                        Reload
                      </Button>
                      <Button
                        size="sm"
                        variant="accent"
                        onClick={() => {
                          setEditingProvider(null);
                          setConfigurePreset(null);
                          setApiModalOpen(true);
                        }}
                      >
                        <Plus className="h-3.5 w-3.5" />
                        Add Custom Provider
                      </Button>
                    </div>
                  </div>

                  <p className="text-[11px] leading-relaxed text-[var(--c-ink-3)]">
                    Privacy notice: Cloud API providers receive your book&apos;s text (in
                    chunks) and your API key every time you synthesize with them, and may
                    log or retain that text under their own privacy policy. Local servers
                    (for example a Kokoro-FastAPI or Speaches instance on your own machine
                    or LAN) keep the text inside your network. Built-in offline engines
                    never send book text anywhere; downloading their models or voices
                    contacts Hugging Face with only the model names (no book text).
                  </p>

                  {/* API Providers: same single-column hairline list design
                      as Local Voice Engines below. Every preset gets a row
                      (Configure while unconfigured); configured ones show a
                      green icon once configured. The count counts configured only. */}
                  <div className="space-y-2.5">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                      API Providers ({apiProviders.length})
                    </h3>
                    <div className="divide-y divide-[var(--c-border)] border-y border-[var(--c-border)]">
                      {providerListItems.map((item) => {
                        const configured = item.configured;
                        const preset = item.preset;
                        const title = configured?.name || preset?.name || "API Provider";
                        const description = configured?.description || preset?.description || "";
                        const testResult = configured
                          ? providerTestResults[configured.id]
                          : undefined;
                        return (
                          <div
                            key={configured?.id || preset?.id || title}
                            className="flex items-start justify-between gap-4 py-3"
                          >
                            <div className="min-w-0 flex-1 space-y-0.5">
                              <div className="flex flex-wrap items-center gap-2">
                                <Cloud
                                  className={cn(
                                    "h-4 w-4 shrink-0",
                                    configured ? "text-emerald-500" : "text-[var(--c-accent)]",
                                  )}
                                />
                                <span className="text-sm font-medium text-[var(--c-ink)]">
                                  {title}
                                </span>
                                {configured && (
                                  <span className="text-xs text-[var(--c-ink-3)]">
                                    {configured.voices.length} voices
                                  </span>
                                )}
                              </div>
                              {description && (
                                <p className="text-xs text-[var(--c-ink-2)]">{description}</p>
                              )}
                              {testResult && !testResult.ok && (
                                <p className="text-xs text-red-500">{testResult.message}</p>
                              )}
                            </div>
                            <div className="flex shrink-0 flex-wrap items-center justify-end gap-1">
                              {!configured && preset && (
                                <Button
                                  size="sm"
                                  variant="ghost"
                                  onClick={() => {
                                    setEditingProvider(null);
                                    setConfigurePreset(preset);
                                    setApiModalOpen(true);
                                  }}
                                >
                                  <SettingsIcon className="h-3.5 w-3.5" />
                                  Configure
                                </Button>
                              )}
                              {configured && (
                                <>
                                  <Button
                                    size="sm"
                                    variant="ghost"
                                    disabled={testingId === configured.id}
                                    onClick={async () => {
                                      setTestingId(configured.id);
                                      try {
                                        const res = await api.testApiProvider({
                                          provider_id: configured.id,
                                          base_url: configured.base_url || "",
                                          adapter: configured.adapter,
                                          preset: configured.preset,
                                          use_saved_key: true,
                                        });
                                        setProviderTestResults((prev) => ({
                                          ...prev,
                                          [configured.id]: { ok: res.ok, message: res.message },
                                        }));
                                        if (res.ok) success(`${configured.name}: ${res.message}`);
                                        else toastError(`${configured.name}: ${res.message}`);
                                      } finally {
                                        setTestingId(null);
                                      }
                                    }}
                                  >
                                    <PlugZap className="h-3.5 w-3.5" />
                                    {testingId === configured.id ? "Testing..." : "Test"}
                                  </Button>
                                  <Button
                                    size="sm"
                                    variant="ghost"
                                    aria-label={`Edit ${configured.name}`}
                                    title="Edit provider"
                                    onClick={() => {
                                      setConfigurePreset(null);
                                      setEditingProvider(configured);
                                      setApiModalOpen(true);
                                    }}
                                  >
                                    <SettingsIcon className="h-3.5 w-3.5" />
                                    Edit
                                  </Button>
                                  <button
                                    type="button"
                                    aria-label={`Remove ${configured.name}`}
                                    title="Remove API provider"
                                    onClick={async () => {
                                      await confirm({
                                        title: `Remove "${configured.name}"?`,
                                        description:
                                          "This API provider and its saved connection settings will be removed.",
                                        confirmLabel: "Remove Provider",
                                        destructive: true,
                                        onConfirm: async () => {
                                          await api.deleteApiProvider(configured.id);
                                          await queryClient.invalidateQueries({ queryKey: ["providers"] });
                                          success(`Removed ${configured.name}.`);
                                        },
                                      });
                                    }}
                                    className="flex h-7 w-7 cursor-pointer items-center justify-center rounded-sm text-[var(--c-ink-3)] hover:bg-red-500/10 hover:text-red-500 ds-focus"
                                  >
                                    <Trash2 className="h-3.5 w-3.5" />
                                  </button>
                                </>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  {/* Local Voice Engines (Single-column hairline list) */}
                  <div className="space-y-2.5">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                      Local Voice Engines ({localProviders.length})
                    </h3>
                    <div className="divide-y divide-[var(--c-border)] border-y border-[var(--c-border)]">
                      {localProviders.map((p) => (
                        <div
                          key={p.id}
                          className="flex items-start justify-between gap-4 py-3"
                        >
                          <div className="min-w-0 space-y-0.5">
                            <div className="flex items-center gap-2">
                              <Cpu className="h-4 w-4 shrink-0 text-emerald-500" />
                              <span className="text-sm font-medium text-[var(--c-ink)]">
                                {formatProviderName(p)}
                              </span>
                              <span className="text-xs text-[var(--c-ink-3)]">
                                {p.voices.length} voices
                              </span>
                            </div>
                            <p className="text-xs text-[var(--c-ink-2)]">{p.description}</p>
                          </div>
                          {p.id !== "kokoro" && (
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => setSettingsProvider(p)}
                            aria-label={`${formatProviderName(p)} settings`}
                            title={`${formatProviderName(p)} settings`}
                          >
                            <SettingsIcon className="h-3.5 w-3.5" />
                            Settings
                          </Button>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* Offline Model & Language Cache */}
                  <div className="border-t border-[var(--c-border)] pt-5 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h3 className="text-sm font-semibold">Offline Model &amp; Voice Cache</h3>
                        <p className="text-xs text-[var(--c-ink-2)]">
                          Pre-download Kokoro weights, voices, and spaCy models for offline use.
                        </p>
                      </div>
                      {cacheData?.downloading ? (
                        <Button
                          size="sm"
                          variant="danger"
                          onClick={() => void toggleModelDownload()}
                        >
                          <Square className="h-3.5 w-3.5" />
                          Cancel
                        </Button>
                      ) : (
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => void toggleModelDownload()}
                        >
                          <Download className="h-3.5 w-3.5" />
                          Download All Missing
                        </Button>
                      )}
                    </div>

                    {modelNotice && (
                      <div className="rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-3 space-y-1.5">
                        <div className="flex justify-between text-xs">
                          <span>{modelNotice.message}</span>
                          <Badge>{modelNotice.status}</Badge>
                        </div>
                        {modelNotice.progress !== null && (
                          <ProgressBar value={modelNotice.progress} accent />
                        )}
                      </div>
                    )}

                    {!cacheLoading && cacheData && (
                      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 text-xs">
                        <div className="space-y-2">
                          <div className="font-medium">Kokoro Core Files</div>
                          <div className="overflow-hidden divide-y divide-[var(--c-border)] rounded-md border border-[var(--c-border)]">
                            {cacheData.kokoro_model.map((item) => (
                              <div key={item.id} className="flex items-center justify-between px-3 py-2">
                                <span className="font-mono">{item.label}</span>
                                {item.installed ? (
                                  <Badge tone="success">
                                    <CheckCircle2 className="h-3 w-3" /> Cached
                                  </Badge>
                                ) : (
                                  <Badge>
                                    <CircleDashed className="h-3 w-3" /> Missing
                                  </Badge>
                                )}
                              </div>
                            ))}
                          </div>
                          <div className="space-y-1 pt-1">
                            <div className="flex justify-between">
                              <span>
                                Voices ({voicesInstalled}/{voicesTotal})
                              </span>
                            </div>
                            <ProgressBar
                              value={voicesTotal > 0 ? voicesInstalled / voicesTotal : 0}
                            />
                          </div>
                        </div>

                        <div className="space-y-2">
                          <div className="font-medium">spaCy Language Models</div>
                          <div className="max-h-48 overflow-y-auto space-y-1">
                            {cacheData.spacy_models.map((item) => (
                              <div
                                key={item.id}
                                className="flex items-center justify-between rounded-md border border-[var(--c-border)] px-3 py-1.5"
                              >
                                <span className="font-mono">{item.label}</span>
                                {item.installed ? (
                                  <Badge tone="success">Installed</Badge>
                                ) : (
                                  <Badge>Missing</Badge>
                                )}
                              </div>
                            ))}
                          </div>
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              )}

              {/* Pronunciations */}
              {activeSection === "pronunciations" && (
                <div className="space-y-5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="text-xs font-semibold">Global Pronunciation Dictionary</div>
                    <LanguageSelect
                      value={pronLang}
                      onChange={(val) => setPronLang(val)}
                      options={PRONUNCIATION_LANGS.map((l) => ({
                        code: l,
                        label: l.toUpperCase(),
                      }))}
                      ariaLabel="Pronunciation dictionary language"
                      className="w-32"
                    />
                  </div>

                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                    <Input
                      value={pronToken}
                      onChange={(e) => setPronToken(e.target.value)}
                      placeholder="Word (e.g. Acheron)"
                    />
                    <Input
                      value={pronSpoken}
                      onChange={(e) => setPronSpoken(e.target.value)}
                      placeholder="Speak as (e.g. Ack-uh-ron)"
                    />
                    <Input
                      value={pronVoice}
                      onChange={(e) => setPronVoice(e.target.value)}
                      placeholder="Voice filter (optional)"
                    />
                  </div>
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={!pronToken.trim()}
                    onClick={async () => {
                      await api.savePronunciation({
                        language: pronLang,
                        token: pronToken.trim(),
                        pronunciation: pronSpoken.trim(),
                        voice: pronVoice.trim() || null,
                      });
                      setPronToken("");
                      setPronSpoken("");
                      setPronVoice("");
                      await queryClient.invalidateQueries({ queryKey: ["pronunciations", pronLang] });
                    }}
                  >
                    <Plus className="h-3.5 w-3.5" />
                    Add Pronunciation Rule
                  </Button>

                  <div className="max-h-64 divide-y divide-[var(--c-border)] overflow-y-auto rounded-md border border-[var(--c-border)]">
                    {(pronunciationsData?.overrides ?? []).length === 0 ? (
                      <div className="p-5 text-center text-xs text-[var(--c-ink-3)]">
                        No pronunciation rules saved for {pronLang.toUpperCase()}.
                      </div>
                    ) : (
                      (pronunciationsData?.overrides ?? []).map((item, idx) => {
                        const tok = String(item.token ?? "");
                        return (
                          <div
                            key={`${tok}-${idx}`}
                            className="flex items-center justify-between p-2.5 text-xs"
                          >
                            <div>
                              <span className="font-medium">{tok}</span>
                              <span className="mx-2 text-[var(--c-ink-3)]">-&gt;</span>
                              <span className="font-mono">{String(item.pronunciation ?? "")}</span>
                            </div>
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={async () => {
                                await api.deletePronunciation(tok, pronLang);
                                await queryClient.invalidateQueries({
                                  queryKey: ["pronunciations", pronLang],
                                });
                              }}
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        );
                      })
                    )}
                  </div>

                  {/* Live Cleanup Tester */}
                  <div className="border-t border-[var(--c-border)] pt-4 space-y-2.5">
                    <div className="text-xs font-semibold">Live Text Cleanup Tester</div>
                    <Textarea
                      rows={2}
                      value={normSample}
                      onChange={(e) => setNormSample(e.target.value)}
                    />
                    <div className="flex flex-wrap gap-2">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={async () => {
                          const res = await api.previewNormalization(normSample);
                          setNormOut(res.normalized_text);
                        }}
                      >
                        <Sparkles className="h-3.5 w-3.5" />
                        Preview Cleaned Text
                      </Button>
                      {normOut && (
                        <Button
                          size="sm"
                          onClick={() =>
                            void togglePreview("settings:norm", {
                              text: normOut,
                              voice: selectedVoiceId,
                              tts_provider: selectedProviderId,
                            })
                          }
                        >
                          <Volume2 className="h-3.5 w-3.5" />
                          {playingKey === "settings:norm" ? "Stop" : "Listen"}
                        </Button>
                      )}
                    </div>
                    {normOut !== null && (
                      <div className="rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-3 font-mono text-xs">
                        {normOut}
                      </div>
                    )}
                  </div>
                </div>
              )}

              {/* System & Developer */}
              {activeSection === "backup" && (
                <div className="space-y-5">
                  <div className="flex items-start gap-3 rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/40 p-3.5 text-xs text-[var(--c-ink-2)]">
                    <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-[var(--c-accent)]" />
                    <div className="space-y-1">
                      <div className="font-semibold text-[var(--c-ink)]">
                        Secrets are excluded from exports
                      </div>
                      <p className="leading-relaxed">
                        Exported backup files never include API keys, integration passwords,
                        Audiobookshelf tokens, or custom HTTP authorization headers. When you import
                        a backup, your existing local secrets stay untouched.
                      </p>
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                    <div className="space-y-3 border-b border-[var(--c-border)] pb-4 sm:border-b-0 sm:border-r sm:pb-0 sm:pr-4">
                      <div>
                        <h3 className="text-sm font-semibold text-[var(--c-ink)]">
                          Export Settings Backup
                        </h3>
                        <p className="mt-1 text-xs leading-relaxed text-[var(--c-ink-2)]">
                          Save your preferences, Reader style, voice mixes, cast presets,
                          pronunciations, and non-secret integration settings to a JSON file.
                        </p>
                      </div>
                      <Button
                        variant="primary"
                        size="sm"
                        disabled={backupBusy}
                        onClick={() => void exportBackup()}
                      >
                        <Download className="h-3.5 w-3.5" />
                        Export Settings Backup
                      </Button>
                    </div>

                    <div className="space-y-3">
                      <div>
                        <h3 className="text-sm font-semibold text-[var(--c-ink)]">
                          Import Settings Backup
                        </h3>
                        <p className="mt-1 text-xs leading-relaxed text-[var(--c-ink-2)]">
                          Restore preferences from a previous backup file. Invalid files are rejected
                          upfront so your current setup is never left half-applied.
                        </p>
                      </div>
                      <input
                        ref={backupFileInputRef}
                        type="file"
                        accept=".json,application/json"
                        className="hidden"
                        onChange={async (e) => {
                          const file = e.target.files?.[0];
                          e.target.value = "";
                          if (file) await importBackupFile(file);
                        }}
                      />
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={backupBusy}
                        onClick={() => backupFileInputRef.current?.click()}
                      >
                        <Upload className="h-3.5 w-3.5" />
                        {backupBusy ? "Importing..." : "Choose Backup File"}
                      </Button>
                    </div>
                  </div>

                  {backupError && (
                    <div className="rounded-md border border-red-500/30 bg-red-500/10 px-3.5 py-2.5 text-xs text-red-500">
                      {backupError}
                    </div>
                  )}

                  {backupSummary && (
                    <div className="rounded-md border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-3 text-xs text-emerald-700 dark:text-emerald-300 space-y-1">
                      <div className="font-semibold">
                        Backup imported successfully (schema v{backupSummary.migrated_from_version})
                      </div>
                      <div>
                        Sections applied:{" "}
                        {backupSummary.imported_sections.length > 0
                          ? backupSummary.imported_sections.join(", ")
                          : "settings"}
                      </div>
                      {backupSummary.secrets_preserved && (
                        <div>Existing local secrets and API keys were preserved.</div>
                      )}
                      {backupSummary.warnings.length > 0 && (
                        <ul className="list-disc pl-4 pt-1 text-amber-700 dark:text-amber-300">
                          {backupSummary.warnings.map((w, idx) => (
                            <li key={idx}>{w}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  )}
                </div>
              )}

              {activeSection === "system" && (
                <div className="space-y-5 border-t border-[var(--c-border)] pt-4">
                  <div className="space-y-3">
                    <div className="flex items-center gap-2">
                      <FolderPlus className="h-4 w-4 text-[var(--c-ink-2)]" />
                      <div>
                        <h3 className="text-sm font-semibold">Custom Local Python Plugins</h3>
                        <p className="text-xs text-[var(--c-ink-3)]">
                          Scaffold a starter plugin inside{" "}
                          <code className="font-mono">
                            {providersData?.user_plugins_dir ?? "~/.abogen/plugins"}
                          </code>
                        </p>
                      </div>
                    </div>
                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                      <Input
                        value={pluginId}
                        onChange={(e) => setPluginId(e.target.value)}
                        placeholder="Plugin ID (e.g. piper_local)"
                      />
                      <Input
                        value={pluginName}
                        onChange={(e) => setPluginName(e.target.value)}
                        placeholder="Display Name"
                      />
                      <Input
                        value={pluginDesc}
                        onChange={(e) => setPluginDesc(e.target.value)}
                        placeholder="Short description..."
                      />
                    </div>
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={!pluginId.trim() || !pluginName.trim()}
                      onClick={() => void handleScaffoldPlugin()}
                    >
                      Create Plugin Template
                    </Button>
                  </div>

                  {caps?.local_machine && (
                    <div className="flex flex-wrap gap-2 border-t border-[var(--c-border)] pt-4">
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={async () => {
                          await confirm({
                            title: "Clear temporary cache?",
                            description:
                              "Temporary cached files will be removed. Downloaded models and voices are kept.",
                            confirmLabel: "Clear Cache",
                            onConfirm: async () => {
                              const res = await api.clearCache();
                              success(`Cleared ${res.cleared_entries} cached items.`);
                            },
                          });
                        }}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                        Clear Temporary Cache
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={async () => {
                          const res = await api.createShortcut();
                          success(`Shortcut created at ${res.path}`);
                        }}
                      >
                        Create Desktop Shortcut
                      </Button>
                    </div>
                  )}

                  {/* Licenses & terms: the one reviewable list (see
                      docs/licensing-and-terms.md). Acceptance for engines
                      with use-based restrictions is recorded in the
                      shared accepted_engine_licenses setting. */}
                  <div className="space-y-3 border-t border-[var(--c-border)] pt-4">
                    <div>
                      <h3 className="text-sm font-semibold">Licenses &amp; Terms</h3>
                      <p className="mt-0.5 text-xs text-[var(--c-ink-3)]">
                        License terms for the voice engines and providers Abogen works with.
                        Full details and re-check dates: docs/licensing-and-terms.md.
                      </p>
                    </div>
                    <div className="divide-y divide-[var(--c-border)]">
                      {ENGINE_LICENSES.map((info) => {
                        const accepted = acceptedLicenseKeys(
                          settingValues.accepted_engine_licenses,
                        ).includes(info.acceptanceKey);
                        return (
                          <div key={info.engineId} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                            <div className="min-w-0">
                              <div className="text-[13px] font-medium text-[var(--c-ink)]">
                                {info.engineName}
                                {info.requiresAcceptance && (
                                  <span className="ml-2 text-[11px] font-normal text-[var(--c-ink-3)]">
                                    {accepted ? "Terms accepted" : "Acceptance on first use"}
                                  </span>
                                )}
                              </div>
                              <div className="text-[11px] text-[var(--c-ink-3)]">{info.licenseName}</div>
                            </div>
                            <Button size="sm" variant="ghost" onClick={() => setReviewLicense(info)}>
                              Review terms
                            </Button>
                          </div>
                        );
                      })}
                      {API_PROVIDER_TERMS.map((term) => (
                        <div key={term.name} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                          <div className="min-w-0">
                            <div className="text-[13px] font-medium text-[var(--c-ink)]">{term.name}</div>
                            <div className="text-[11px] text-[var(--c-ink-3)]">{term.terms} - contracted directly with the provider using your own key</div>
                          </div>
                          <a href={term.url} target="_blank" rel="noreferrer" className="text-xs font-medium text-[var(--c-accent)] hover:underline ds-focus">
                            Official terms
                          </a>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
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
        onClose={() => setReviewLicense(null)}
      />

      <ApiProviderModal
        open={apiModalOpen}
        onClose={() => setApiModalOpen(false)}
        presets={presets}
        editingProvider={editingProvider}
        configurePreset={configurePreset}
        onSaved={() => {
          success("API provider configuration saved.");
        }}
      />

      <ProviderSettingsModal
        open={settingsProvider !== null}
        provider={settingsProvider}
        onClose={() => setSettingsProvider(null)}
      />
    </div>
  );
}
