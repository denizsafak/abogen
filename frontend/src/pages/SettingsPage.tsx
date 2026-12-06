import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderSearch, RotateCcw, Save, Sparkles, Trash2, Volume2 } from "lucide-react";
import { api, type SettingSchemaItem } from "../api/client";
import { Button, Card, Input, Select, Switch, Textarea, cn } from "../components/ui";
import { useAudioDock } from "../lib/audio";
import { useTheme, type ThemeMode } from "../lib/theme";

const SETTING_GROUPS = [
  {
    id: "general",
    label: "General & Output",
    description: "Default voice engine, audio format, save folders, and chapter behavior.",
    categories: ["output", "voice", "chapters"],
  },
  {
    id: "subtitles",
    label: "Subtitles & Speech",
    description: "Caption generation, timing alignment, and dialogue chunking.",
    categories: ["subtitles", "speakers", "text"],
  },
  {
    id: "normalization",
    label: "Text Normalization",
    description: "How numbers, abbreviations, apostrophes, and custom substitutions read aloud.",
    categories: ["normalization", "substitutions"],
  },
  {
    id: "llm",
    label: "AI Normalization",
    description: "Connect a local or remote LLM API endpoint for smart disambiguation.",
    categories: ["llm"],
  },
  {
    id: "integrations",
    label: "Library Integrations",
    description: "Connect Audiobookshelf uploads and Calibre OPDS book browsing.",
    categories: ["integrations"],
  },
  {
    id: "system",
    label: "Performance & System",
    description: "Hardware acceleration, theme appearance, offline mode, and local maintenance.",
    categories: ["performance", "ui", "system"],
  },
] as const;

export function SettingsPage() {
  const queryClient = useQueryClient();
  const { setTheme } = useTheme();
  const { playWavBlob } = useAudioDock();

  const [activeGroupId, setActiveGroupId] = useState<string>("general");
  const [draftValues, setDraftValues] = useState<Record<string, unknown>>({});
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [llmModels, setLlmModels] = useState<string[]>([]);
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

  const { data: caps } = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.getCapabilities,
    staleTime: 60_000,
  });

  useEffect(() => {
    if (settingsData?.settings) {
      setDraftValues(structuredClone(settingsData.settings));
    }
  }, [settingsData]);

  const byCategory = useMemo(() => {
    const map = new Map<string, SettingSchemaItem[]>();
    for (const item of schemaData?.schema ?? []) {
      const list = map.get(item.category) ?? [];
      list.push(item);
      map.set(item.category, list);
    }
    return map;
  }, [schemaData]);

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
      setDraftValues(structuredClone(res.settings));
      if (
        res.settings.theme === "light" ||
        res.settings.theme === "dark" ||
        res.settings.theme === "system"
      ) {
        setTheme(res.settings.theme as ThemeMode);
      }
      await queryClient.invalidateQueries({ queryKey: ["settings"] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      setNotice("Settings saved.");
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

  return (
    <div className="mx-auto max-w-5xl space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Settings</h1>
          <p className="text-sm text-[var(--text-muted)]">
            Configure defaults, text normalization, and connected libraries.
          </p>
        </div>

        <div className="flex gap-2">
          <Button
            variant="secondary"
            onClick={async () => {
              const res = await api.resetSettings();
              setDraftValues(structuredClone(res.settings));
              await queryClient.invalidateQueries({ queryKey: ["settings"] });
              setNotice("Settings reset to defaults.");
            }}
          >
            <RotateCcw className="h-4 w-4" />
            Reset
          </Button>
          <Button variant="primary" disabled={saving} onClick={() => void handleSave()}>
            <Save className="h-4 w-4" />
            {saving ? "Saving..." : "Save Changes"}
          </Button>
        </div>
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

      <div className="grid grid-cols-1 gap-5 md:grid-cols-4">
        <div className="space-y-1">
          {SETTING_GROUPS.map((grp) => (
            <button
              key={grp.id}
              type="button"
              onClick={() => setActiveGroupId(grp.id)}
              className={cn(
                "w-full rounded-xl px-3.5 py-2.5 text-left text-xs font-medium transition-colors cursor-pointer",
                activeGroupId === grp.id
                  ? "bg-[var(--accent)] text-[var(--accent-ink)]"
                  : "text-[var(--text-muted)] hover:bg-[var(--surface-elevated)] hover:text-[var(--text)]"
              )}
            >
              {grp.label}
            </button>
          ))}
        </div>

        <Card className="p-5 md:col-span-3 space-y-5">
          <div>
            <h2 className="text-base font-semibold">{activeGroup.label}</h2>
            <p className="text-xs text-[var(--text-muted)]">{activeGroup.description}</p>
          </div>

          {activeGroupId === "integrations" ? (
            <div className="space-y-6">
              {/* Audiobookshelf */}
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="text-sm font-semibold">Audiobookshelf</h3>
                    <p className="text-xs text-[var(--text-muted)]">
                      Upload completed audiobooks directly to your Audiobookshelf server.
                    </p>
                  </div>
                  <Switch
                    checked={Boolean(abs.enabled)}
                    onChange={(v) => setIntegrationField("audiobookshelf", "enabled", v)}
                  />
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <Input
                    value={String(abs.base_url ?? "")}
                    onChange={(e) => setIntegrationField("audiobookshelf", "base_url", e.target.value)}
                    placeholder="Server URL (e.g. https://abs.local)"
                  />
                  <Input
                    type="password"
                    value={String(abs.api_token ?? "")}
                    onChange={(e) => setIntegrationField("audiobookshelf", "api_token", e.target.value)}
                    placeholder="API Token (leave blank to keep saved)"
                  />
                  <Input
                    value={String(abs.library_id ?? "")}
                    onChange={(e) => setIntegrationField("audiobookshelf", "library_id", e.target.value)}
                    placeholder="Library ID"
                  />
                  <Input
                    value={String(abs.folder_id ?? "")}
                    onChange={(e) => setIntegrationField("audiobookshelf", "folder_id", e.target.value)}
                    placeholder="Folder ID or Name"
                  />
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2">
                  <label className="flex items-center gap-2 text-xs">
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
                          setError(err instanceof Error ? err.message : "Test failed");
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
              <div className="border-t border-[var(--border)] pt-5 space-y-3">
                <div className="flex items-center justify-between">
                  <div>
                    <h3 className="text-sm font-semibold">Calibre OPDS</h3>
                    <p className="text-xs text-[var(--text-muted)]">
                      Browse and import ebooks from your Calibre content server.
                    </p>
                  </div>
                  <Switch
                    checked={Boolean(calibre.enabled)}
                    onChange={(v) => setIntegrationField("calibre_opds", "enabled", v)}
                  />
                </div>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                  <Input
                    value={String(calibre.base_url ?? "")}
                    onChange={(e) => setIntegrationField("calibre_opds", "base_url", e.target.value)}
                    placeholder="OPDS Base URL"
                  />
                  <Input
                    value={String(calibre.username ?? "")}
                    onChange={(e) => setIntegrationField("calibre_opds", "username", e.target.value)}
                    placeholder="Username"
                  />
                  <Input
                    type="password"
                    value={String(calibre.password ?? "")}
                    onChange={(e) => setIntegrationField("calibre_opds", "password", e.target.value)}
                    placeholder="Password (blank keeps saved)"
                  />
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <label className="flex items-center gap-2 text-xs">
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
          ) : (
            <div className="space-y-4">
              {groupItems.map((item) => {
                const value = draftValues[item.key];
                return (
                  <div
                    key={item.key}
                    className="flex flex-col gap-2 border-b border-[var(--border)] pb-3.5 last:border-b-0 sm:flex-row sm:items-center sm:justify-between"
                  >
                    <div className="min-w-0 pr-4">
                      <div className="text-sm font-medium">{item.description || item.key}</div>
                      <div className="font-mono text-[11px] text-[var(--text-muted)]">{item.key}</div>
                    </div>

                    <div className="shrink-0 sm:w-64">
                      {item.widget === "toggle" ? (
                        <div className="flex justify-end">
                          <Switch
                            checked={Boolean(value)}
                            onChange={(v) => setField(item.key, v)}
                          />
                        </div>
                      ) : item.widget === "select" && item.valid_values ? (
                        <Select
                          value={String(value ?? item.default ?? "")}
                          onChange={(e) => setField(item.key, e.target.value)}
                        >
                          {item.valid_values.map((v) => (
                            <option key={v} value={v}>
                              {v}
                            </option>
                          ))}
                        </Select>
                      ) : item.widget === "textarea" ? (
                        <Textarea
                          rows={3}
                          value={String(value ?? "")}
                          onChange={(e) => setField(item.key, e.target.value)}
                        />
                      ) : item.widget === "slider" ? (
                        <div className="flex items-center gap-2">
                          <input
                            type="range"
                            min={item.min_value ?? 0.5}
                            max={item.max_value ?? 3.0}
                            step={0.05}
                            value={Number(value ?? item.default ?? 1)}
                            onChange={(e) => setField(item.key, Number(e.target.value))}
                            className="flex-1 accent-[var(--accent)]"
                          />
                          <span className="w-10 text-right font-mono text-xs">
                            {Number(value ?? item.default ?? 1).toFixed(2)}
                          </span>
                        </div>
                      ) : item.widget === "number" ? (
                        <Input
                          type="number"
                          value={String(value ?? item.default ?? 0)}
                          min={item.min_value ?? undefined}
                          max={item.max_value ?? undefined}
                          step={item.type === "float" ? "0.1" : "1"}
                          onChange={(e) =>
                            setField(
                              item.key,
                              item.type === "int"
                                ? parseInt(e.target.value || "0", 10)
                                : parseFloat(e.target.value || "0")
                            )
                          }
                        />
                      ) : item.widget === "list" ? (
                        <Input
                          value={Array.isArray(value) ? value.join(", ") : String(value ?? "")}
                          onChange={(e) =>
                            setField(
                              item.key,
                              e.target.value
                                .split(",")
                                .map((s) => s.trim())
                                .filter(Boolean)
                            )
                          }
                        />
                      ) : (
                        <Input
                          type={item.widget === "secret" ? "password" : "text"}
                          value={String(value ?? "")}
                          onChange={(e) => setField(item.key, e.target.value)}
                        />
                      )}
                    </div>
                  </div>
                );
              })}

              {activeGroupId === "normalization" && (
                <div className="border-t border-[var(--border)] pt-4 space-y-2.5">
                  <div className="text-xs font-semibold">Live Normalization Tester</div>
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
                          setError(err instanceof Error ? err.message : "Normalization test failed");
                        }
                      }}
                    >
                      <Sparkles className="h-3.5 w-3.5" />
                      Preview Normalized Text
                    </Button>
                    {normPreviewOut && (
                      <Button
                        size="sm"
                        onClick={async () => {
                          const blob = await api.previewVoice({
                            text: normPreviewOut,
                            voice: String(draftValues.default_voice || "af_heart"),
                            tts_provider: String(draftValues.default_tts_provider || "kokoro"),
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
                    <div className="rounded-xl border border-[var(--border)] bg-[var(--sidebar-bg)] p-3 font-mono text-xs">
                      {normPreviewOut}
                    </div>
                  )}
                </div>
              )}

              {activeGroupId === "llm" && (
                <div className="border-t border-[var(--border)] pt-4 space-y-3">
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
                          setLlmModels(res.models);
                          setNotice(`Loaded ${res.models.length} models from endpoint.`);
                        } catch (err) {
                          setError(err instanceof Error ? err.message : "Failed to fetch models");
                        }
                      }}
                    >
                      <Sparkles className="h-3.5 w-3.5" />
                      Refresh Endpoint Models
                    </Button>
                    {llmModels.length > 0 && (
                      <Select
                        value={String(draftValues.llm_model ?? "")}
                        onChange={(e) => setField("llm_model", e.target.value)}
                        className="h-8 w-64 text-xs"
                      >
                        {llmModels.map((m) => (
                          <option key={m} value={m}>
                            {m}
                          </option>
                        ))}
                      </Select>
                    )}
                  </div>

                  <div className="space-y-2">
                    <div className="text-xs font-semibold">Test AI Normalization Prompt</div>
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
                      <div className="rounded-xl border border-[var(--border)] bg-[var(--sidebar-bg)] p-3 font-mono text-xs">
                        {llmPreviewOut}
                      </div>
                    )}
                  </div>
                </div>
              )}

              {activeGroupId === "system" && caps?.local_machine && (
                <div className="flex flex-wrap gap-2 border-t border-[var(--border)] pt-4">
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
                      setNotice(`Shortcut created: ${res.path}`);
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
  );
}
