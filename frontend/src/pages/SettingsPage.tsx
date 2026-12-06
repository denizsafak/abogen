import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  ChevronDown,
  ChevronUp,
  Cpu,
  FolderSearch,
  Library,
  Mic2,
  RotateCcw,
  Save,
  Search,
  Sliders,
  Sparkles,
  Subtitles,
  Trash2,
  Volume2,
  Wand2,
  X,
} from "lucide-react";
import { api, type SettingSchemaItem } from "../api/client";
import { ModelPicker } from "../components/models/ModelPicker";
import { SettingRow } from "../components/settings/SettingRow";
import { Badge, Button, Card, Input, Select, Switch, Textarea, cn } from "../components/ui";
import { useAudioDock } from "../lib/audio";
import { useTheme, type ThemeMode } from "../lib/theme";

const SETTING_GROUPS = [
  {
    id: "general",
    label: "General & Output",
    description: "Choose default audio formats, save folders, and how chapters pause and title themselves.",
    categories: ["output", "chapters"],
    icon: BookOpen,
  },
  {
    id: "voice",
    label: "Voice & AI Models",
    description: "Pick your default TTS provider, AI model, narrator voice, and speaking pace.",
    categories: ["voice"],
    icon: Mic2,
  },
  {
    id: "subtitles",
    label: "Subtitles & Reader",
    description: "Control synced captions, karaoke highlighting, and speaker dialogue segmentation.",
    categories: ["subtitles", "speakers", "text"],
    icon: Subtitles,
  },
  {
    id: "normalization",
    label: "Text Cleanup",
    description: "Control how numbers, currency, titles, and contractions are spoken aloud.",
    categories: ["normalization", "substitutions"],
    icon: Wand2,
  },
  {
    id: "llm",
    label: "AI Cleanup (LLM)",
    description: "Optional OpenAI-compatible LLM endpoint for smart apostrophe and acronym disambiguation.",
    categories: ["llm"],
    icon: Sparkles,
  },
  {
    id: "integrations",
    label: "Connected Libraries",
    description: "Connect Audiobookshelf auto-uploads and Calibre OPDS book browsing.",
    categories: ["integrations"],
    icon: Library,
  },
  {
    id: "system",
    label: "System & Speed",
    description: "Appearance theme, GPU acceleration, offline air-gapped mode, and maintenance tools.",
    categories: ["performance", "ui", "system"],
    icon: Cpu,
  },
] as const;

export function SettingsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { setTheme } = useTheme();
  const { playWavBlob } = useAudioDock();

  const [activeGroupId, setActiveGroupId] = useState<string>("general");
  const [searchQuery, setSearchQuery] = useState("");
  const [showAdvanced, setShowAdvanced] = useState(false);

  const [draftValues, setDraftValues] = useState<Record<string, unknown>>({});
  const [savedSnapshot, setSavedSnapshot] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [llmModels, setLlmModels] = useState<{ id: string; label?: string }[]>([]);
  const [llmSample, setLlmSample] = useState(
    "I'll read the 1st edition at 3:30 p.m., Dr. Smith's favorite."
  );
  const [llmPreviewOut, setLlmPreviewOut] = useState<string | null>(null);

  const [normSample, setNormSample] = useState(
    "Dr. Evans paid $240 in 1998 for St. Jude's 2nd volume."
  );
  const [normPreviewOut, setNormPreviewOut] = useState<string | null>(null);
  const [absFolders, setAbsFolders] = useState<{ id: string; name?: string; fullPath?: string }[]>([]);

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

  const schemaItems = schemaData?.schema ?? [];

  const categoryToGroupLabel = useMemo(() => {
    const map = new Map<string, string>();
    for (const grp of SETTING_GROUPS) {
      for (const cat of grp.categories) {
        map.set(cat, grp.label);
      }
    }
    return map;
  }, []);

  const byCategory = useMemo(() => {
    const map = new Map<string, SettingSchemaItem[]>();
    for (const item of schemaItems) {
      const list = map.get(item.category) ?? [];
      list.push(item);
      map.set(item.category, list);
    }
    return map;
  }, [schemaItems]);

  const activeGroup = SETTING_GROUPS.find((g) => g.id === activeGroupId) ?? SETTING_GROUPS[0];

  const groupItems = useMemo(() => {
    const collected: SettingSchemaItem[] = [];
    for (const cat of activeGroup.categories) {
      for (const item of byCategory.get(cat) ?? []) {
        collected.push(item);
      }
    }
    return collected;
  }, [activeGroup, byCategory]);

  const basicItems = useMemo(() => groupItems.filter((i) => !i.advanced), [groupItems]);
  const advancedItems = useMemo(() => groupItems.filter((i) => i.advanced), [groupItems]);

  const searchResults = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return [];
    return schemaItems.filter((item) => {
      const hay = [
        item.label ?? "",
        item.description ?? "",
        item.help_text ?? "",
        item.key,
        item.category,
        ...(item.keywords ?? []),
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
  }, [schemaItems, searchQuery]);

  const matchesIntegrationsSearch = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return false;
    return (
      "audiobookshelf calibre opds library upload url token".includes(q) ||
      q.includes("audiobook") ||
      q.includes("calibre")
    );
  }, [searchQuery]);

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
    setError(null);
    setNotice(null);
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
      setNotice("All changes saved.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save settings");
    } finally {
      setSaving(false);
    }
  };

  const abs = ((draftValues.integrations as Record<string, Record<string, unknown>> | undefined)
    ?.audiobookshelf ?? {}) as Record<string, unknown>;
  const calibre = ((draftValues.integrations as Record<string, Record<string, unknown>> | undefined)
    ?.calibre_opds ?? {}) as Record<string, unknown>;

  const providers = providersData?.providers ?? [];

  const renderIntegrationsBlock = () => (
    <div className="space-y-6">
      {/* Audiobookshelf */}
      <div className="space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <h3 className="text-sm font-semibold">Audiobookshelf</h3>
            <p className="text-xs text-[var(--c-ink-2)]">
              Automatically push finished audiobooks, covers, and chapters to your Audiobookshelf server.
            </p>
          </div>
          <Switch
            checked={Boolean(abs.enabled)}
            onChange={(v) => setIntegrationField("audiobookshelf", "enabled", v)}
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
              placeholder="lib_..."
            />
          </label>
          <label className="space-y-1">
            <span className="text-xs font-medium text-[var(--c-ink-2)]">Folder ID or Path</span>
            <Input
              value={String(abs.folder_id ?? "")}
              onChange={(e) => setIntegrationField("audiobookshelf", "folder_id", e.target.value)}
              placeholder="fol_..."
            />
          </label>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="flex items-center gap-2 text-xs text-[var(--c-ink-2)]">
            <input
              type="checkbox"
              checked={Boolean(abs.auto_upload)}
              onChange={(e) =>
                setIntegrationField("audiobookshelf", "auto_upload", e.target.checked)
              }
            />
            <span>Automatically upload finished jobs</span>
          </label>

          <div className="flex gap-2">
            <Button
              size="sm"
              onClick={async () => {
                setError(null);
                setNotice(null);
                try {
                  const res = await api.testAudiobookshelf({
                    ...abs,
                    use_saved_token: true,
                  });
                  setNotice(res.message);
                } catch (err) {
                  setError(err instanceof Error ? err.message : "Connection test failed");
                }
              }}
            >
              Test Connection
            </Button>
            <Button
              size="sm"
              onClick={async () => {
                setError(null);
                try {
                  const res = await api.getAudiobookshelfFolders({
                    ...abs,
                    use_saved_token: true,
                  });
                  setAbsFolders(res.folders);
                  setNotice(`Found ${res.folders.length} library folders.`);
                } catch (err) {
                  setError(err instanceof Error ? err.message : "Failed to load folders");
                }
              }}
            >
              <FolderSearch className="h-3.5 w-3.5" />
              Browse Folders
            </Button>
          </div>
        </div>

        {absFolders.length > 0 && (
          <div className="flex flex-wrap gap-1.5 pt-1">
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
      </div>

      {/* Calibre OPDS */}
      <div className="border-t border-[var(--c-border)] pt-5 space-y-3">
        <div className="flex items-center justify-between">
          <div>
            <h3 className="text-sm font-semibold">Calibre OPDS</h3>
            <p className="text-xs text-[var(--c-ink-2)]">
              Browse your Calibre library and import ebooks directly into Studio.
            </p>
          </div>
          <Switch
            checked={Boolean(calibre.enabled)}
            onChange={(v) => setIntegrationField("calibre_opds", "enabled", v)}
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
              placeholder="Optional"
            />
          </label>
          <label className="space-y-1">
            <span className="text-xs font-medium text-[var(--c-ink-2)]">Password</span>
            <Input
              type="password"
              value={String(calibre.password ?? "")}
              onChange={(e) => setIntegrationField("calibre_opds", "password", e.target.value)}
              placeholder="Blank keeps saved"
            />
          </label>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="flex items-center gap-2 text-xs text-[var(--c-ink-2)]">
            <input
              type="checkbox"
              checked={Boolean(calibre.verify_ssl ?? true)}
              onChange={(e) =>
                setIntegrationField("calibre_opds", "verify_ssl", e.target.checked)
              }
            />
            <span>Verify TLS/SSL certificates</span>
          </label>
          <Button
            size="sm"
            onClick={async () => {
              setError(null);
              setNotice(null);
              try {
                const res = await api.testCalibre({ ...calibre, use_saved_password: true });
                setNotice(res.message);
              } catch (err) {
                setError(err instanceof Error ? err.message : "Test failed");
              }
            }}
          >
            Test Calibre OPDS
          </Button>
        </div>
      </div>
    </div>
  );

  const isSearching = searchQuery.trim().length > 0;

  return (
    <div className="mx-auto max-w-5xl space-y-5 animate-fade-up">
      {/* Header + Search Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Settings</h1>
          <p className="text-sm text-[var(--c-ink-2)]">
            Every option explained in plain language. Search below or browse by category.
          </p>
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
              setNotice("Settings reset to defaults.");
            }}
          >
            <RotateCcw className="h-3.5 w-3.5" />
            Reset Defaults
          </Button>
          <Button
            variant={isDirty ? "accent" : "primary"}
            size="sm"
            disabled={saving}
            onClick={() => void handleSave()}
          >
            <Save className="h-3.5 w-3.5" />
            {saving ? "Saving..." : isDirty ? "Save Changes" : "Saved"}
          </Button>
        </div>
      </div>

      {/* Instant Settings Search */}
      <div className="relative">
        <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--c-ink-3)]" />
        <Input
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder='Search any setting - e.g. "speed", "dark mode", "subtitles", "GPU", "OpenAI", "numbers"...'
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

      {notice && (
        <div className="rounded-2xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-600 dark:text-emerald-400">
          {notice}
        </div>
      )}
      {error && (
        <div className="rounded-2xl border border-red-500/30 bg-red-500/10 px-4 py-2.5 text-xs text-red-500">
          {error}
        </div>
      )}

      {isSearching ? (
        <Card className="p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="text-base font-semibold">
                Search results for &ldquo;{searchQuery.trim()}&rdquo;
              </h2>
              <p className="text-xs text-[var(--c-ink-2)]">
                Found {searchResults.length} matching{" "}
                {searchResults.length === 1 ? "setting" : "settings"}
                {matchesIntegrationsSearch ? " plus Connected Libraries" : ""}.
              </p>
            </div>
            <Button size="sm" variant="ghost" onClick={() => setSearchQuery("")}>
              Back to categories
            </Button>
          </div>

          {searchResults.length === 0 && !matchesIntegrationsSearch ? (
            <div className="py-10 text-center text-sm text-[var(--c-ink-3)]">
              No settings matched &ldquo;{searchQuery}&rdquo;. Try words like{" "}
              <span className="font-medium text-[var(--c-ink-2)]">format</span>,{" "}
              <span className="font-medium text-[var(--c-ink-2)]">voice</span>,{" "}
              <span className="font-medium text-[var(--c-ink-2)]">gpu</span>, or{" "}
              <span className="font-medium text-[var(--c-ink-2)]">subtitles</span>.
            </div>
          ) : (
            <div>
              {searchResults.map((item) => (
                <SettingRow
                  key={item.key}
                  item={item}
                  value={draftValues[item.key]}
                  onChange={(val) => setField(item.key, val)}
                  categoryLabel={categoryToGroupLabel.get(item.category) ?? item.category}
                />
              ))}
              {matchesIntegrationsSearch && (
                <div className="mt-4 border-t border-[var(--c-border)] pt-5">
                  {renderIntegrationsBlock()}
                </div>
              )}
            </div>
          )}
        </Card>
      ) : (
        <div className="grid grid-cols-1 gap-5 md:grid-cols-4">
          {/* Category Rail */}
          <div className="space-y-1">
            {SETTING_GROUPS.map((grp) => {
              const Icon = grp.icon;
              const active = activeGroupId === grp.id;
              return (
                <button
                  key={grp.id}
                  type="button"
                  onClick={() => {
                    setActiveGroupId(grp.id);
                    setShowAdvanced(false);
                  }}
                  className={cn(
                    "flex w-full items-center gap-2.5 rounded-xl px-3.5 py-2.5 text-left text-xs font-medium transition-colors cursor-pointer",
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
                  <span>{grp.label}</span>
                </button>
              );
            })}
          </div>

          {/* Active Category Panel */}
          <Card className="p-5 md:col-span-3 space-y-5">
            <div className="border-b border-[var(--c-border)] pb-3.5">
              <h2 className="text-base font-semibold">{activeGroup.label}</h2>
              <p className="mt-0.5 text-xs text-[var(--c-ink-2)]">{activeGroup.description}</p>
            </div>

            {activeGroupId === "voice" && providers.length > 0 && (
              <div className="rounded-2xl border border-[var(--c-border)] bg-[var(--c-elevated)]/40 p-4 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-xs font-semibold">Quick Default Model Picker</div>
                    <div className="text-[11px] text-[var(--c-ink-2)]">
                      Pick from all local engines and connected OpenAI-compatible APIs in one menu.
                    </div>
                  </div>
                  <Button size="sm" variant="ghost" onClick={() => navigate("/models")}>
                    Manage APIs
                  </Button>
                </div>
                <ModelPicker
                  fullWidth
                  providers={providers}
                  providerId={String(draftValues.default_tts_provider || "kokoro")}
                  modelId={String(draftValues.default_tts_model || "")}
                  onChange={(pid, mid) => {
                    setField("default_tts_provider", pid);
                    setField("default_tts_model", mid);
                    const meta = providers.find((p) => p.id === pid);
                    if (meta?.default_voice) setField("default_voice", meta.default_voice);
                  }}
                  onManageModels={() => navigate("/models")}
                />
              </div>
            )}

            {activeGroupId === "integrations" ? (
              renderIntegrationsBlock()
            ) : (
              <div>
                {basicItems.map((item) => (
                  <SettingRow
                    key={item.key}
                    item={item}
                    value={draftValues[item.key]}
                    onChange={(val) => setField(item.key, val)}
                  />
                ))}

                {advancedItems.length > 0 && (
                  <div className="mt-3 pt-3 border-t border-[var(--c-border)]">
                    <button
                      type="button"
                      onClick={() => setShowAdvanced((v) => !v)}
                      className="flex items-center gap-2 text-xs font-medium text-[var(--c-ink-2)] hover:text-[var(--c-ink)] cursor-pointer"
                    >
                      <Sliders className="h-3.5 w-3.5" />
                      <span>
                        {showAdvanced ? "Hide" : "Show"} {advancedItems.length} advanced{" "}
                        {advancedItems.length === 1 ? "option" : "options"}
                      </span>
                      {showAdvanced ? (
                        <ChevronUp className="h-3.5 w-3.5" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5" />
                      )}
                    </button>
                    {showAdvanced && (
                      <div className="mt-2">
                        {advancedItems.map((item) => (
                          <SettingRow
                            key={item.key}
                            item={item}
                            value={draftValues[item.key]}
                            onChange={(val) => setField(item.key, val)}
                          />
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {activeGroupId === "normalization" && (
                  <div className="mt-4 border-t border-[var(--c-border)] pt-4 space-y-2.5">
                    <div className="text-xs font-semibold">Live Text Cleanup Tester</div>
                    <Textarea
                      rows={3}
                      value={normSample}
                      onChange={(e) => setNormSample(e.target.value)}
                    />
                    <div className="flex flex-wrap gap-2">
                      <Button
                        size="sm"
                        onClick={async () => {
                          setError(null);
                          try {
                            const res = await api.previewNormalization(normSample);
                            setNormPreviewOut(res.normalized_text);
                          } catch (err) {
                            setError(
                              err instanceof Error ? err.message : "Normalization test failed"
                            );
                          }
                        }}
                      >
                        <Sparkles className="h-3.5 w-3.5" />
                        Preview Cleaned Text
                      </Button>
                      {normPreviewOut && (
                        <Button
                          size="sm"
                          onClick={async () => {
                            const blob = await api.previewVoice({
                              text: normPreviewOut,
                              voice: String(draftValues.default_voice || "af_heart"),
                              tts_provider: String(draftValues.default_tts_provider || "kokoro"),
                              tts_model: String(draftValues.default_tts_model || ""),
                            });
                            playWavBlob(blob, "Normalization Audio Preview");
                          }}
                        >
                          <Volume2 className="h-3.5 w-3.5" />
                          Listen
                        </Button>
                      )}
                    </div>
                    {normPreviewOut !== null && (
                      <div className="rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-3 font-mono text-xs">
                        {normPreviewOut}
                      </div>
                    )}
                  </div>
                )}

                {activeGroupId === "llm" && (
                  <div className="mt-4 border-t border-[var(--c-border)] pt-4 space-y-3">
                    <div className="flex flex-wrap gap-2">
                      <Button
                        size="sm"
                        onClick={async () => {
                          setError(null);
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
                            setNotice(`Loaded ${list.length} models from endpoint.`);
                          } catch (err) {
                            setError(
                              err instanceof Error ? err.message : "Failed to fetch models"
                            );
                          }
                        }}
                      >
                        <Sparkles className="h-3.5 w-3.5" />
                        Fetch Available Models
                      </Button>
                      {llmModels.length > 0 && (
                        <Select
                          value={String(draftValues.llm_model ?? "")}
                          onChange={(e) => setField("llm_model", e.target.value)}
                          className="h-8 w-64 text-xs"
                        >
                          {llmModels.map((m) => (
                            <option key={m.id} value={m.id}>
                              {m.label || m.id}
                            </option>
                          ))}
                        </Select>
                      )}
                    </div>

                    <div className="space-y-2">
                      <div className="text-xs font-semibold">Test AI Cleanup Prompt</div>
                      <Textarea
                        rows={2}
                        value={llmSample}
                        onChange={(e) => setLlmSample(e.target.value)}
                      />
                      <Button
                        size="sm"
                        onClick={async () => {
                          setError(null);
                          try {
                            const res = await api.previewLLM({
                              text: llmSample,
                              base_url: draftValues.llm_base_url,
                              api_key: draftValues.llm_api_key,
                              model: draftValues.llm_model,
                              prompt: draftValues.llm_prompt,
                              context_mode: draftValues.llm_context_mode,
                              timeout: draftValues.llm_timeout,
                            });
                            setLlmPreviewOut(res.normalized_text);
                          } catch (err) {
                            setError(err instanceof Error ? err.message : "LLM preview failed");
                          }
                        }}
                      >
                        Run Prompt Test
                      </Button>
                      {llmPreviewOut !== null && (
                        <div className="rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-3 font-mono text-xs">
                          {llmPreviewOut}
                        </div>
                      )}
                    </div>
                  </div>
                )}

                {activeGroupId === "system" && caps?.local_machine && (
                  <div className="mt-4 flex flex-wrap gap-2 border-t border-[var(--c-border)] pt-4">
                    <Button
                      size="sm"
                      onClick={async () => {
                        const res = await api.clearCache();
                        setNotice(`Cleared ${res.cleared_entries} temporary cache entries.`);
                      }}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Clear Temporary Cache
                    </Button>
                    <Button
                      size="sm"
                      onClick={async () => {
                        const res = await api.createShortcut();
                        setNotice(`Desktop shortcut created: ${res.path}`);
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
      )}

      {/* Floating Unsaved Changes Bar */}
      {isDirty && (
        <div className="sticky bottom-4 z-30 flex items-center justify-between gap-3 rounded-2xl border border-[var(--c-accent)]/40 bg-[var(--c-surface)] px-4 py-3 shadow-xl">
          <div className="flex items-center gap-2 text-xs">
            <Badge tone="accent">Unsaved changes</Badge>
            <span className="text-[var(--c-ink-2)]">
              Save your changes to apply them to future audiobooks.
            </span>
          </div>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                if (settingsData?.settings) {
                  setDraftValues(structuredClone(settingsData.settings));
                }
              }}
            >
              Discard
            </Button>
            <Button
              size="sm"
              variant="accent"
              disabled={saving}
              onClick={() => void handleSave()}
            >
              <Save className="h-3.5 w-3.5" />
              {saving ? "Saving..." : "Save Changes"}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
