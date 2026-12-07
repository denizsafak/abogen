import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Archive,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronRight,
  CircleDashed,
  Code2,
  Cpu,
  Download,
  FolderOpen,
  FolderPlus,
  Globe,
  Headphones,
  KeyRound,
  Mic2,
  PlugZap,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Settings as SettingsIcon,
  ShieldCheck,
  Sparkles,
  Square,
  Trash2,
  Upload,
  Volume2,
  X,
} from "lucide-react";
import { api, type ProviderDescriptor, type SettingSchemaItem } from "../api/client";
import type { ModelDownloadNotice } from "../api/sse";
import { FolderPicker } from "../components/FolderPicker";
import { ApiProviderModal } from "../components/models/ApiProviderModal";
import { SettingsField } from "../components/settings/SettingsField";
import {
  Badge,
  Button,
  Card,
  Input,
  ProgressBar,
  Select,
  Switch,
  Textarea,
  cn,
} from "../components/ui";
import { LanguageSelect } from "../components/voices/LanguageSelect";
import { ProviderSettingsModal } from "../components/voices/ProviderSettingsModal";
import { VoicePickerModal } from "../components/voices/VoicePickerModal";
import { formatProviderName } from "../components/voices/voiceUtils";
import { STRINGS } from "../i18n/strings";
import { CORNER_RADIUS, Squircle } from "../lib/squircle";
import { useTheme, type ThemeMode } from "../lib/theme";
import { useToast } from "../lib/toast";
import { useVoicePreview } from "../lib/voicePreviewPlayer";

type SettingsSectionId =
  | "general"
  | "audio"
  | "pronunciations"
  | "providers"
  | "folders"
  | "reader"
  | "backup"
  | "system";

const SETTINGS_SECTIONS: {
  id: SettingsSectionId;
  label: string;
  description: string;
  categories: string[];
  icon: typeof BookOpen;
}[] = [
  {
    id: "general",
    label: "General & Output",
    description:
      "App appearance, default output folders, file formats, and chapter pacing defaults.",
    categories: ["ui", "output", "chapters"],
    icon: BookOpen,
  },
  {
    id: "audio",
    label: "Audio & Defaults",
    description:
      "Default narrator, language, speed, subtitles, text normalization, and optional AI cleanup.",
    categories: ["voice", "subtitles", "text", "speakers", "normalization", "llm"],
    icon: Mic2,
  },
  {
    id: "pronunciations",
    label: "Pronunciations",
    description: "Teach Abogen how to speak tricky names, acronyms, and word substitutions.",
    categories: ["substitutions"],
    icon: Volume2,
  },
  {
    id: "providers",
    label: "Providers & Models",
    description: "Local voice engines, connected OpenAI-compatible APIs, and offline model caches.",
    categories: [],
    icon: Globe,
  },
  {
    id: "folders",
    label: "Library & Integrations",
    description: "Link Main Book Folders for your Library and connect Audiobookshelf or Calibre.",
    categories: ["integrations"],
    icon: FolderOpen,
  },
  {
    id: "reader",
    label: "Reader",
    description: "Default Reader typography, page width, theme, highlighting, and auto-scroll.",
    categories: ["reader"],
    icon: Headphones,
  },
  {
    id: "backup",
    label: "Backup & Import",
    description:
      "Export your preferences, voice mixes, cast presets, and pronunciations or restore from a file.",
    categories: [],
    icon: Archive,
  },
  {
    id: "system",
    label: "System & Performance",
    description: "Hardware acceleration, WebUI port, custom plugins, and maintenance tools.",
    categories: ["performance", "system"],
    icon: Cpu,
  },
];

// Custom-rendered schema keys excluded from generic SettingField rows in sections,
// while still kept searchable via CUSTOM_SETTINGS_SEARCH_ITEMS below.
const HIDDEN_SCHEMA_KEYS = new Set([
  "default_tts_provider",
  "default_tts_model",
  "default_voice",
  "selected_format",
  "selected_voice",
  "selected_profile_name",
  "queue_override_settings",
  "book_folders",
  "favorite_voices",
  "disabled_voices",
]);

const NON_CONFIGURABLE_SEARCH_KEYS = new Set([
  "selected_format",
  "selected_voice",
  "selected_profile_name",
  "queue_override_settings",
]);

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
    id: "custom:default-voice",
    sectionId: "audio",
    sectionLabel: "Audio & Defaults",
    title: "Default Narrator Voice & Provider",
    description: "Choose the default speech engine, voice model, and narrator for new books.",
    keywords: ["default_voice", "default_tts_provider", "default_tts_model", "kokoro", "supertonic", "speaker"],
  },
  {
    id: "custom:ai-cleanup-test",
    sectionId: "audio",
    sectionLabel: "Audio & Defaults",
    title: "AI Cleanup Connection & Test",
    description: "Fetch available models from your OpenAI-compatible server and test cleanup output.",
    keywords: ["llm", "ai cleanup", "fetch models", "test"],
  },
  {
    id: "custom:pronunciation-dictionary",
    sectionId: "pronunciations",
    sectionLabel: "Pronunciations",
    title: "Custom Pronunciation Dictionary",
    description: "Add per-language spoken overrides for names, acronyms, and tricky terms.",
    keywords: ["pronunciation", "dictionary", "phoneme", "acronym", "language", "substitutions"],
  },
  {
    id: "custom:normalization-preview",
    sectionId: "pronunciations",
    sectionLabel: "Pronunciations",
    title: "Normalization Previewer",
    description: "Test how numbers, currency, dates, and contractions are spoken aloud.",
    keywords: ["normalization", "preview", "test", "contractions", "numbers"],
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
  const { setTheme } = useTheme();
  const { success, error: toastError } = useToast();
  const { playingKey, togglePreview } = useVoicePreview();

  const initialSection = (searchParams.get("section") as SettingsSectionId) || "general";
  const [activeSection, setActiveSection] = useState<SettingsSectionId>(
    SETTINGS_SECTIONS.some((s) => s.id === initialSection) ? initialSection : "general"
  );
  const [searchQuery, setSearchQuery] = useState("");

  const [draftValues, setDraftValues] = useState<Record<string, unknown>>({});
  const [savedSnapshot, setSavedSnapshot] = useState<string>("");
  const [saving, setSaving] = useState(false);

  const [voicePickerOpen, setVoicePickerOpen] = useState(false);

  // Folders & Integrations state
  const [newFolderPath, setNewFolderPath] = useState("");
  const [absFolders, setAbsFolders] = useState<{ id: string; name?: string; fullPath?: string }[]>([]);

  // Providers & Cache state
  const [apiModalOpen, setApiModalOpen] = useState(false);
  const [apiModalTab, setApiModalTab] = useState<"visual" | "json">("visual");
  const [editingProvider, setEditingProvider] = useState<ProviderDescriptor | null>(null);
  const [settingsProvider, setSettingsProvider] = useState<ProviderDescriptor | null>(null);
  const [testingId, setTestingId] = useState<string | null>(null);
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
  const [llmSample, setLlmSample] = useState(
    "I'll read the 1st edition at 3:30 p.m., Dr. Smith's favorite."
  );
  const [llmOut, setLlmOut] = useState<string | null>(null);

  // Advanced disclosure & Backup/Import state
  const [advancedSections, setAdvancedSections] = useState<Record<string, boolean>>({});
  const [absAdvancedOpen, setAbsAdvancedOpen] = useState(false);
  const [backupBusy, setBackupBusy] = useState(false);
  const [backupError, setBackupError] = useState<string | null>(null);
  const [backupSummary, setBackupSummary] = useState<{
    imported_sections: string[];
    warnings: string[];
    migrated_from_version: number;
    secrets_preserved: boolean;
  } | null>(null);
  const backupFileInputRef = useRef<HTMLInputElement | null>(null);

  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: api.getSettings,
  });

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

  useEffect(() => {
    if (settingsData?.settings) {
      const cloned = structuredClone(settingsData.settings);
      setDraftValues(cloned);
      setSavedSnapshot(JSON.stringify(cloned));
    }
  }, [settingsData]);

  const isDirty = useMemo(
    () => savedSnapshot !== "" && JSON.stringify(draftValues) !== savedSnapshot,
    [draftValues, savedSnapshot]
  );

  const allSchemaItems = schemaData?.schema ?? [];

  const schemaItems = useMemo(
    () => allSchemaItems.filter((item) => !HIDDEN_SCHEMA_KEYS.has(item.key)),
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
    SETTINGS_SECTIONS.find((s) => s.id === activeSection) ?? SETTINGS_SECTIONS[0];

  const sectionItems = useMemo(() => {
    const out: SettingSchemaItem[] = [];
    for (const cat of activeGroup.categories) {
      for (const item of byCategory.get(cat) ?? []) {
        out.push(item);
      }
    }
    return out;
  }, [activeGroup, byCategory]);

  const primarySectionItems = useMemo(
    () => sectionItems.filter((item) => !item.advanced),
    [sectionItems]
  );
  const advancedSectionItems = useMemo(
    () => sectionItems.filter((item) => Boolean(item.advanced)),
    [sectionItems]
  );

  const sectionLabelForCategory = useMemo(() => {
    const map = new Map<string, { id: SettingsSectionId; label: string }>();
    for (const sec of SETTINGS_SECTIONS) {
      for (const cat of sec.categories) {
        map.set(cat, { id: sec.id, label: sec.label });
      }
    }
    return map;
  }, []);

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
      .filter((item) => !NON_CONFIGURABLE_SEARCH_KEYS.has(item.key))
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

  const setField = (key: string, val: unknown) => {
    setDraftValues((prev) => ({ ...prev, [key]: val }));
  };

  const setIntegrationField = (
    name: "audiobookshelf" | "calibre_opds",
    key: string,
    val: unknown
  ) => {
    setDraftValues((prev) => {
      const ints = (prev.integrations as Record<string, Record<string, unknown>> | undefined) ?? {};
      return {
        ...prev,
        integrations: {
          ...ints,
          [name]: {
            ...(ints[name] ?? {}),
            [key]: val,
          },
        },
      };
    });
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const res = await api.patchSettings(draftValues);
      const cloned = structuredClone(res.settings);
      setDraftValues(cloned);
      setSavedSnapshot(JSON.stringify(cloned));
      if (
        res.settings.theme === "light" ||
        res.settings.theme === "dark" ||
        res.settings.theme === "system"
      ) {
        setTheme(res.settings.theme as ThemeMode);
      }
      await queryClient.invalidateQueries({ queryKey: ["settings"] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      success("All changes saved.");
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to save settings");
    } finally {
      setSaving(false);
    }
  };

  const providers = providersData?.providers ?? [];
  const localProviders = providers.filter((p) => p.source !== "api");
  const apiProviders = providers.filter((p) => p.source === "api");
  const presets = providersData?.presets ?? [];
  const defaultProviderId = String(draftValues.default_tts_provider || "kokoro");
  const defaultVoiceId = String(draftValues.default_voice || "af_heart");
  const activeProviderMeta = providers.find((p) => p.id === defaultProviderId);
  const activeVoiceMeta = activeProviderMeta?.voices.find((v) => v.id === defaultVoiceId);

  const folders = foldersData?.folders ?? [];
  const speakerPresetNames = (speakerConfigsData?.configs ?? []).map((c) => c.name);
  const voicesInstalled = (cacheData?.kokoro_voices ?? []).filter((v) => v.installed).length;
  const voicesTotal = cacheData?.kokoro_voices.length ?? 0;

  const abs = ((draftValues.integrations as Record<string, Record<string, unknown>> | undefined)
    ?.audiobookshelf ?? {}) as Record<string, unknown>;
  const calibre = ((draftValues.integrations as Record<string, Record<string, unknown>> | undefined)
    ?.calibre_opds ?? {}) as Record<string, unknown>;

  const isSearching = searchQuery.trim().length > 0;

  const offlineDraft = Boolean(draftValues.disable_kokoro_internet);
  const offlineActive = Boolean(caps?.offline_mode_active);
  const offlineRestartPending =
    caps !== undefined &&
    draftValues.disable_kokoro_internet !== undefined &&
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
              if (!window.confirm("Reset all settings back to defaults?")) return;
              const res = await api.resetSettings();
              const cloned = structuredClone(res.settings);
              setDraftValues(cloned);
              setSavedSnapshot(JSON.stringify(cloned));
              await queryClient.invalidateQueries({ queryKey: ["settings"] });
              success("Settings reset to defaults.");
            }}
          >
            <RotateCcw className="h-3.5 w-3.5" />
            {STRINGS.settings.resetDefaults}
          </Button>
          <Button
            variant={isDirty ? "accent" : "primary"}
            size="sm"
            disabled={saving}
            onClick={() => void handleSave()}
          >
            <Save className="h-3.5 w-3.5" />
            {saving
              ? STRINGS.settings.saving
              : isDirty
                ? STRINGS.settings.saveChanges
                : STRINGS.settings.saved}
          </Button>
        </div>
      </div>

      {offlineRestartPending && (
        <div className="flex items-start gap-2.5 rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-700 dark:text-amber-300">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>
            Strict Offline Mode is {offlineDraft ? "enabled" : "disabled"} in your
            settings but {offlineActive ? "active" : "inactive"} in the running
            process.{" "}
            {isDirty ? "Save your changes, then restart" : "Restart"} Abogen for the
            change to take effect.
          </span>
        </div>
      )}

      {/* Instant Settings Search */}
      <div className="relative">
        <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--c-ink-3)]" />
        <Input
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder={STRINGS.settings.searchPlaceholder}
          aria-label="Search settings"
          className="h-10 rounded-2xl pl-10 pr-10 text-sm"
        />
        {searchQuery && (
          <button
            type="button"
            onClick={() => setSearchQuery("")}
            aria-label="Clear settings search"
            className="absolute right-3 top-1/2 -translate-y-1/2 rounded-md p-1 text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        )}
      </div>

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

          <Card className="p-5 space-y-4">
            {totalSearchHits === 0 ? (
              <div className="py-10 text-center text-sm text-[var(--c-ink-3)]">
                No settings matched &ldquo;{searchQuery}&rdquo;.
              </div>
            ) : (
              <div className="space-y-4">
                {customSearchResults.length > 0 && (
                  <div className="divide-y divide-[var(--c-border)]">
                    {customSearchResults.map((entry) => (
                      <div
                        key={entry.id}
                        className="flex flex-col gap-3 py-3.5 first:pt-0 sm:flex-row sm:items-center sm:justify-between"
                      >
                        <div className="min-w-0 flex-1 sm:pr-6">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-[13.5px] font-medium text-[var(--c-ink)]">
                              {entry.title}
                            </span>
                            <Badge>{entry.sectionLabel}</Badge>
                          </div>
                          <p className="mt-1 max-w-xl text-xs leading-relaxed text-[var(--c-ink-2)]">
                            {entry.description}
                          </p>
                        </div>
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => {
                            setActiveSection(entry.sectionId);
                            setSearchQuery("");
                          }}
                        >
                          Open in {entry.sectionLabel}
                          <ChevronRight className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    ))}
                  </div>
                )}

                {searchResults.length > 0 && (
                  <div>
                    {searchResults.map((item) => {
                      const matchedSec = sectionLabelForCategory.get(item.category);
                      if (HIDDEN_SCHEMA_KEYS.has(item.key) && matchedSec) {
                        return (
                          <div
                            key={item.key}
                            className="flex flex-col gap-3 border-b border-[var(--c-border)] py-4 last:border-b-0 sm:flex-row sm:items-center sm:justify-between"
                          >
                            <div className="min-w-0 flex-1 sm:pr-6">
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="text-[13.5px] font-medium text-[var(--c-ink)]">
                                  {item.label || item.key}
                                </span>
                                <Badge>{matchedSec.label}</Badge>
                              </div>
                              {(item.help_text || item.description) && (
                                <p className="mt-1 max-w-xl text-xs leading-relaxed text-[var(--c-ink-2)]">
                                  {item.help_text || item.description}
                                </p>
                              )}
                            </div>
                            <Button
                              size="sm"
                              variant="secondary"
                              onClick={() => {
                                setActiveSection(matchedSec.id);
                                setSearchQuery("");
                              }}
                            >
                              Open in {matchedSec.label}
                              <ChevronRight className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        );
                      }
                      return (
                        <SettingsField
                          key={item.key}
                          item={item}
                          value={draftValues[item.key]}
                          onChange={(val) => setField(item.key, val)}
                          categoryLabel={matchedSec?.label ?? item.category}
                          speakerPresetNames={speakerPresetNames}
                          llmModelChoices={llmModels}
                        />
                      );
                    })}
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
            {SETTINGS_SECTIONS.map((sec) => {
              const Icon = sec.icon;
              const active = activeSection === sec.id;
              return (
                <button
                  key={sec.id}
                  type="button"
                  onClick={() => setActiveSection(sec.id)}
                  className={cn(
                    "flex w-full items-center gap-2.5 rounded-xl px-3.5 py-2.5 text-left text-[13px] font-medium transition-colors cursor-pointer",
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

              {/* Audio & Defaults: Unified Voice Picker Card */}
              {activeSection === "audio" && (
                <Squircle
                  radius={CORNER_RADIUS.lg}
                  borderWidth={1}
                  borderColor="var(--c-border)"
                  className="space-y-3 bg-[var(--c-elevated)]/45 p-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex items-center gap-3 min-w-0">
                      <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-[var(--c-accent-soft)] text-[var(--c-accent)]">
                        <Mic2 className="h-5 w-5" />
                      </div>
                      <div className="min-w-0">
                        <div className="text-xs font-medium text-[var(--c-ink-2)]">
                          Default Narrator Voice &amp; Provider
                        </div>
                        <div className="truncate text-sm font-semibold text-[var(--c-ink)]">
                          {activeVoiceMeta?.display_name || defaultVoiceId} ·{" "}
                          {activeProviderMeta
                            ? formatProviderName(activeProviderMeta)
                            : defaultProviderId}
                        </div>
                      </div>
                    </div>
                    <Button size="sm" variant="secondary" onClick={() => setVoicePickerOpen(true)}>
                      Change Voice
                    </Button>
                  </div>

                  {(activeProviderMeta?.models?.length ?? 0) > 1 && (
                    <div className="flex flex-col gap-2 border-t border-[var(--c-border)] pt-3 sm:flex-row sm:items-center sm:justify-between">
                      <div>
                        <div className="text-xs font-medium text-[var(--c-ink)]">Default Model</div>
                        <div className="text-[11px] text-[var(--c-ink-3)]">
                          Select which model variant {formatProviderName(activeProviderMeta!)} uses by default.
                        </div>
                      </div>
                      <Select
                        value={String(
                          draftValues.default_tts_model ||
                            activeProviderMeta?.default_model ||
                            activeProviderMeta?.models?.[0]?.id ||
                            ""
                        )}
                        onChange={(e) => setField("default_tts_model", e.target.value)}
                        aria-label="Default Model"
                        className="sm:w-64"
                      >
                        {(activeProviderMeta?.models ?? []).map((m) => (
                          <option key={m.id} value={m.id}>
                            {m.name || m.id}
                          </option>
                        ))}
                      </Select>
                    </div>
                  )}
                </Squircle>
              )}

              {/* Primary Schema Fields + Collapsible Advanced Disclosure */}
              {primarySectionItems.length > 0 && (
                <div>
                  {primarySectionItems.map((item) => (
                    <SettingsField
                      key={item.key}
                      item={item}
                      value={draftValues[item.key]}
                      onChange={(val) => setField(item.key, val)}
                      speakerPresetNames={speakerPresetNames}
                      llmModelChoices={llmModels}
                    />
                  ))}
                </div>
              )}

              {advancedSectionItems.length > 0 && (
                <div className="border-t border-[var(--c-border)] pt-3">
                  <button
                    type="button"
                    onClick={() =>
                      setAdvancedSections((prev) => ({
                        ...prev,
                        [activeSection]: !prev[activeSection],
                      }))
                    }
                    className="flex w-full items-center justify-between py-1.5 text-left text-xs font-medium text-[var(--c-ink-2)] hover:text-[var(--c-ink)] cursor-pointer"
                  >
                    <span>
                      Advanced options ({advancedSectionItems.length})
                    </span>
                    <ChevronRight
                      className={cn(
                        "h-4 w-4 transition-transform",
                        advancedSections[activeSection] && "rotate-90"
                      )}
                    />
                  </button>
                  {advancedSections[activeSection] && (
                    <div className="mt-2 border-t border-[var(--c-border)]/70">
                      {advancedSectionItems.map((item) => (
                        <SettingsField
                          key={item.key}
                          item={item}
                          value={draftValues[item.key]}
                          onChange={(val) => setField(item.key, val)}
                          speakerPresetNames={speakerPresetNames}
                          llmModelChoices={llmModels}
                        />
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Audio & Defaults: LLM Model Fetch & Test */}
              {activeSection === "audio" && (
                <div className="border-t border-[var(--c-border)] pt-4 space-y-3">
                  <div className="text-xs font-semibold text-[var(--c-ink)]">
                    AI Cleanup Connection &amp; Test
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={async () => {
                        try {
                          const res = await api.listLLMModels({
                            base_url: draftValues.llm_base_url,
                            api_key: draftValues.llm_api_key,
                            timeout: draftValues.llm_timeout,
                          });
                          const list = (res.models ?? []).map((m) =>
                            typeof m === "string" ? { id: m, label: m } : m
                          );
                          setLlmModels(list);
                          success(`Loaded ${list.length} models from LLM endpoint.`);
                        } catch (err) {
                          toastError(err instanceof Error ? err.message : "Failed to fetch LLM models");
                        }
                      }}
                    >
                      <Sparkles className="h-3.5 w-3.5" />
                      Fetch Available Models
                    </Button>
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
                          base_url: draftValues.llm_base_url,
                          api_key: draftValues.llm_api_key,
                          model: draftValues.llm_model,
                          prompt: draftValues.llm_prompt,
                          timeout: draftValues.llm_timeout,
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
                    <div className="rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-3 font-mono text-xs">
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
                      onChange={async (path) => {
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
                      }}
                      placeholder="Link a folder on disk..."
                      buttonLabel={STRINGS.library.addFolder}
                      modalTitle="Link Book Folder"
                    />
                    <Squircle
                      radius={CORNER_RADIUS.lg}
                      borderWidth={1}
                      borderColor="var(--c-border)"
                      className="divide-y divide-[var(--c-border)]"
                    >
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
                              onClick={async () => {
                                await api.removeBookFolder(folder.path);
                                await queryClient.invalidateQueries({ queryKey: ["book-folders"] });
                              }}
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </Button>
                          </div>
                        ))
                      )}
                    </Squircle>
                  </div>

                  {/* Audiobookshelf */}
                  <div className="border-t border-[var(--c-border)] pt-5 space-y-3">
                    <div className="flex items-center justify-between">
                      <div>
                        <h3 className="text-sm font-semibold">Audiobookshelf</h3>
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
                      <label className="space-y-1">
                        <span className="text-xs font-medium text-[var(--c-ink-2)]">Server URL</span>
                        <Input
                          value={String(abs.base_url ?? "")}
                          onChange={(e) => setIntegrationField("audiobookshelf", "base_url", e.target.value)}
                          placeholder="https://abs.example.com"
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="text-xs font-medium text-[var(--c-ink-2)]">API Token</span>
                        <Input
                          type="password"
                          value={String(abs.api_token ?? "")}
                          onChange={(e) => setIntegrationField("audiobookshelf", "api_token", e.target.value)}
                          placeholder="Leave blank to keep saved token"
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="text-xs font-medium text-[var(--c-ink-2)]">Library ID</span>
                        <Input
                          value={String(abs.library_id ?? "")}
                          onChange={(e) => setIntegrationField("audiobookshelf", "library_id", e.target.value)}
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="text-xs font-medium text-[var(--c-ink-2)]">Folder</span>
                        <Input
                          value={String(abs.folder_id ?? "")}
                          onChange={(e) => setIntegrationField("audiobookshelf", "folder_id", e.target.value)}
                        />
                      </label>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2 text-xs text-[var(--c-ink-2)]">
                        <Switch
                          checked={Boolean(abs.auto_send)}
                          onChange={(v) => setIntegrationField("audiobookshelf", "auto_send", v)}
                          label="Automatically send finished jobs"
                        />
                        <span>Automatically upload finished books</span>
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
                      <button
                        type="button"
                        onClick={() => setAbsAdvancedOpen((v) => !v)}
                        className="flex w-full items-center justify-between py-1 text-left text-xs font-medium text-[var(--c-ink-2)] hover:text-[var(--c-ink)] cursor-pointer"
                      >
                        <span>Advanced Audiobookshelf options</span>
                        <ChevronRight
                          className={cn(
                            "h-4 w-4 transition-transform",
                            absAdvancedOpen && "rotate-90"
                          )}
                        />
                      </button>
                      {absAdvancedOpen && (
                        <div className="mt-3 space-y-3">
                          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                            <label className="space-y-1">
                              <span className="text-xs font-medium text-[var(--c-ink-2)]">
                                Collection ID (optional)
                              </span>
                              <Input
                                value={String(abs.collection_id ?? "")}
                                onChange={(e) =>
                                  setIntegrationField("audiobookshelf", "collection_id", e.target.value)
                                }
                                placeholder="Add uploaded items to a collection"
                              />
                            </label>
                            <label className="space-y-1">
                              <span className="text-xs font-medium text-[var(--c-ink-2)]">
                                Request Timeout (seconds)
                              </span>
                              <Input
                                type="number"
                                min={5}
                                max={300}
                                value={String(abs.timeout ?? 60)}
                                onChange={(e) =>
                                  setIntegrationField(
                                    "audiobookshelf",
                                    "timeout",
                                    Math.max(5, parseInt(e.target.value || "60", 10))
                                  )
                                }
                              />
                            </label>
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
                                <span>{label}</span>
                                <Switch
                                  checked={Boolean(abs[fieldKey] ?? true)}
                                  onChange={(v) => setIntegrationField("audiobookshelf", fieldKey, v)}
                                  label={label}
                                />
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Calibre OPDS */}
                  <div className="border-t border-[var(--c-border)] pt-5 space-y-3">
                    <div className="flex items-center justify-between">
                      <div>
                        <h3 className="text-sm font-semibold">Calibre OPDS</h3>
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
                      <label className="space-y-1">
                        <span className="text-xs font-medium text-[var(--c-ink-2)]">OPDS URL</span>
                        <Input
                          value={String(calibre.base_url ?? "")}
                          onChange={(e) => setIntegrationField("calibre_opds", "base_url", e.target.value)}
                          placeholder="http://localhost:8080/opds"
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="text-xs font-medium text-[var(--c-ink-2)]">Username</span>
                        <Input
                          value={String(calibre.username ?? "")}
                          onChange={(e) => setIntegrationField("calibre_opds", "username", e.target.value)}
                        />
                      </label>
                      <label className="space-y-1">
                        <span className="text-xs font-medium text-[var(--c-ink-2)]">Password</span>
                        <Input
                          type="password"
                          value={String(calibre.password ?? "")}
                          onChange={(e) => setIntegrationField("calibre_opds", "password", e.target.value)}
                        />
                      </label>
                    </div>
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2 text-xs text-[var(--c-ink-2)]">
                        <Switch
                          checked={Boolean(calibre.verify_ssl ?? true)}
                          onChange={(v) => setIntegrationField("calibre_opds", "verify_ssl", v)}
                          label="Verify SSL certificates"
                        />
                        <span>Verify SSL certificates</span>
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
                        variant="secondary"
                        onClick={() => {
                          setEditingProvider(null);
                          setApiModalTab("json");
                          setApiModalOpen(true);
                        }}
                      >
                        <Code2 className="h-3.5 w-3.5" />
                        Edit JSON
                      </Button>
                      <Button
                        size="sm"
                        variant="accent"
                        onClick={() => {
                          setEditingProvider(null);
                          setApiModalTab("visual");
                          setApiModalOpen(true);
                        }}
                      >
                        <Plus className="h-3.5 w-3.5" />
                        Add API Provider
                      </Button>
                    </div>
                  </div>

                  {/* Connected APIs (Single-column hairline list) */}
                  <div className="space-y-2.5">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                      API Providers ({apiProviders.length})
                    </h3>
                    {apiProviders.length === 0 ? (
                      <div className="border-y border-[var(--c-border)] py-5 text-xs text-[var(--c-ink-3)]">
                        No API providers connected yet. Click &ldquo;Add API Provider&rdquo; to connect OpenAI or any compatible endpoint.
                      </div>
                    ) : (
                      <div className="divide-y divide-[var(--c-border)] border-y border-[var(--c-border)]">
                        {apiProviders.map((p) => (
                          <div
                            key={p.id}
                            className="flex flex-wrap items-center justify-between gap-3 py-3"
                          >
                            <div className="min-w-0 flex-1 space-y-1">
                              <div className="flex flex-wrap items-center gap-2">
                                <Globe className="h-4 w-4 shrink-0 text-[var(--c-accent)]" />
                                <span className="truncate text-sm font-medium text-[var(--c-ink)]">
                                  {p.name}
                                </span>
                                {p.id === defaultProviderId && (
                                  <Badge tone="success">
                                    <Check className="h-3 w-3" /> Default
                                  </Badge>
                                )}
                                <span className="text-xs text-[var(--c-ink-3)]">
                                  {p.voices.length} voices
                                </span>
                                {p.has_api_key && (
                                  <span className="inline-flex items-center gap-1 font-mono text-[11px] text-[var(--c-ink-3)]">
                                    <KeyRound className="h-3 w-3" />
                                    {p.api_key_masked}
                                  </span>
                                )}
                              </div>
                              <div className="truncate font-mono text-[11px] text-[var(--c-ink-3)]">
                                {p.base_url}
                              </div>
                            </div>

                            <div className="flex shrink-0 items-center gap-1">
                              {p.id !== defaultProviderId && (
                                <Button
                                  size="sm"
                                  variant="ghost"
                                  onClick={async () => {
                                    await api.setDefaultProvider(
                                      p.id,
                                      p.default_voice || undefined,
                                      p.default_model || undefined,
                                    );
                                    await queryClient.invalidateQueries({ queryKey: ["providers"] });
                                    success(`Default provider set to ${p.name}.`);
                                  }}
                                >
                                  Set Default
                                </Button>
                              )}
                              <Button
                                size="sm"
                                variant="ghost"
                                disabled={testingId === p.id}
                                onClick={async () => {
                                  setTestingId(p.id);
                                  try {
                                    const res = await api.testApiProvider({
                                      provider_id: p.id,
                                      base_url: p.base_url || "",
                                      use_saved_key: true,
                                    });
                                    if (res.ok) success(`${p.name}: ${res.message}`);
                                    else toastError(`${p.name}: ${res.message}`);
                                  } finally {
                                    setTestingId(null);
                                  }
                                }}
                              >
                                <PlugZap className="h-3.5 w-3.5" />
                                {testingId === p.id ? "Testing..." : "Test"}
                              </Button>
                              <button
                                type="button"
                                aria-label={`Configure ${p.name}`}
                                title="Provider settings"
                                onClick={() => {
                                  setEditingProvider(p);
                                  setApiModalTab("visual");
                                  setApiModalOpen(true);
                                }}
                                className="rounded-md p-1.5 text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
                              >
                                <SettingsIcon className="h-3.5 w-3.5" />
                              </button>
                              <button
                                type="button"
                                aria-label={`Remove ${p.name}`}
                                title="Remove API provider"
                                onClick={async () => {
                                  await api.deleteApiProvider(p.id);
                                  await queryClient.invalidateQueries({ queryKey: ["providers"] });
                                  success(`Removed ${p.name}.`);
                                }}
                                className="rounded-md p-1.5 text-[var(--c-ink-3)] hover:bg-red-500/10 hover:text-red-500 cursor-pointer"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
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
                          <button
                            type="button"
                            onClick={() => setSettingsProvider(p)}
                            aria-label={`${formatProviderName(p)} settings`}
                            title={`${formatProviderName(p)} settings`}
                            className="shrink-0 rounded-md p-1.5 text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
                          >
                            <SettingsIcon className="h-4 w-4" />
                          </button>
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
                          onClick={async () => {
                            await api.cancelModelDownload();
                            await queryClient.invalidateQueries({ queryKey: ["models-status"] });
                          }}
                        >
                          <Square className="h-3.5 w-3.5" />
                          Cancel
                        </Button>
                      ) : (
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={async () => {
                            await api.startModelDownload();
                            await queryClient.invalidateQueries({ queryKey: ["models-status"] });
                          }}
                        >
                          <Download className="h-3.5 w-3.5" />
                          Download All Missing
                        </Button>
                      )}
                    </div>

                    {modelNotice && (
                      <div className="rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-3 space-y-1.5">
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
                          <div className="divide-y divide-[var(--c-border)] rounded-xl border border-[var(--c-border)]">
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
                                className="flex items-center justify-between rounded-xl border border-[var(--c-border)] px-3 py-1.5"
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

                  <div className="max-h-64 divide-y divide-[var(--c-border)] overflow-y-auto rounded-xl border border-[var(--c-border)]">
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
                              voice: defaultVoiceId,
                              tts_provider: defaultProviderId,
                            })
                          }
                        >
                          <Volume2 className="h-3.5 w-3.5" />
                          {playingKey === "settings:norm" ? "Stop" : "Listen"}
                        </Button>
                      )}
                    </div>
                    {normOut !== null && (
                      <div className="rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-3 font-mono text-xs">
                        {normOut}
                      </div>
                    )}
                  </div>
                </div>
              )}

              {/* System & Developer */}
              {activeSection === "backup" && (
                <div className="space-y-5">
                  <div className="flex items-start gap-3 rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/40 p-3.5 text-xs text-[var(--c-ink-2)]">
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
                        onClick={async () => {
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
                            const msg =
                              err instanceof Error ? err.message : "Failed to export settings";
                            setBackupError(msg);
                            toastError(msg);
                          } finally {
                            setBackupBusy(false);
                          }
                        }}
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
                          if (!file) return;
                          setBackupBusy(true);
                          setBackupError(null);
                          setBackupSummary(null);
                          try {
                            const text = await file.text();
                            const parsed = JSON.parse(text) as unknown;
                            if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
                              throw new Error("Backup file must contain a JSON object.");
                            }
                            const res = await api.importSettingsBackup(
                              parsed as Record<string, unknown>
                            );
                            const cloned = structuredClone(res.settings);
                            setDraftValues(cloned);
                            setSavedSnapshot(JSON.stringify(cloned));
                            if (
                              res.settings.theme === "light" ||
                              res.settings.theme === "dark" ||
                              res.settings.theme === "system"
                            ) {
                              setTheme(res.settings.theme as ThemeMode);
                            }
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
                            const msg =
                              err instanceof Error ? err.message : "Failed to import backup";
                            setBackupError(msg);
                            toastError(msg);
                          } finally {
                            setBackupBusy(false);
                          }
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
                    <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-3.5 py-2.5 text-xs text-red-500">
                      {backupError}
                    </div>
                  )}

                  {backupSummary && (
                    <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-3 text-xs text-emerald-700 dark:text-emerald-300 space-y-1">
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
                      onClick={async () => {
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
                      }}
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
                          const res = await api.clearCache();
                          success(`Cleared ${res.cleared_entries} cached items.`);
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
                </div>
              )}
            </Card>
          </div>
        </div>
      )}

      <VoicePickerModal
        open={voicePickerOpen}
        onClose={() => setVoicePickerOpen(false)}
        providers={providers}
        selectedProviderId={defaultProviderId}
        selectedVoiceId={defaultVoiceId}
        favoriteVoices={providersData?.favorite_voices ?? []}
        onSelect={({ providerId, modelId, voiceId }) => {
          setField("default_tts_provider", providerId);
          setField("default_tts_model", modelId);
          setField("default_voice", voiceId);
        }}
      />

      <ApiProviderModal
        open={apiModalOpen}
        onClose={() => setApiModalOpen(false)}
        presets={presets}
        editingProvider={editingProvider}
        initialTab={apiModalTab}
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
