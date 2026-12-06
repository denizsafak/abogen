import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw, Save, Sparkles, Trash2 } from "lucide-react";
import { api, type SettingSchemaItem } from "../api/client";
import { Button, Card, Input, Select, Switch, Textarea, cn } from "../components/ui";
import { useTheme, type ThemeMode } from "../lib/theme";

const CATEGORY_ORDER = [
  "output",
  "voice",
  "chapters",
  "subtitles",
  "performance",
  "text",
  "speakers",
  "normalization",
  "substitutions",
  "llm",
  "ui",
  "system",
  "integrations",
];

export function SettingsPage() {
  const queryClient = useQueryClient();
  const { setTheme } = useTheme();
  const [activeCategory, setActiveCategory] = useState("output");
  const [draftValues, setDraftValues] = useState<Record<string, unknown>>({});
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [llmModels, setLlmModels] = useState<string[]>([]);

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

  const grouped = useMemo(() => {
    const map = new Map<string, SettingSchemaItem[]>();
    for (const item of schemaData?.schema ?? []) {
      const list = map.get(item.category) ?? [];
      list.push(item);
      map.set(item.category, list);
    }
    return map;
  }, [schemaData]);

  const categories = CATEGORY_ORDER.filter(
    (c) => c === "integrations" || (grouped.get(c)?.length ?? 0) > 0
  );

  const setField = (key: string, val: unknown) => {
    setDraftValues((prev) => ({ ...prev, [key]: val }));
  };

  const setIntegrationField = (name: "audiobookshelf" | "calibre_opds", key: string, val: unknown) => {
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
    <div className="mx-auto max-w-5xl space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Settings</h1>
          <p className="text-sm text-[var(--text-muted)]">
            Generated directly from the shared core settings registry.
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
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-sm text-emerald-600 dark:text-emerald-400">
          {notice}
        </div>
      )}
      {error && (
        <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-2.5 text-sm text-red-500">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 md:grid-cols-4">
        <Card className="p-2 h-fit space-y-1">
          {categories.map((cat) => (
            <button
              key={cat}
              type="button"
              onClick={() => setActiveCategory(cat)}
              className={cn(
                "w-full rounded-lg px-3 py-2 text-left text-sm font-medium capitalize cursor-pointer",
                activeCategory === cat
                  ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                  : "text-[var(--text-muted)] hover:bg-[var(--surface-elevated)]"
              )}
            >
              {cat}
            </button>
          ))}
        </Card>

        <Card className="p-4 md:col-span-3 space-y-4">
          {activeCategory === "integrations" ? (
            <div className="space-y-6">
              <div className="space-y-3">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold">Audiobookshelf</h2>
                  <Switch
                    checked={Boolean(abs.enabled)}
                    onChange={(v) => setIntegrationField("audiobookshelf", "enabled", v)}
                  />
                </div>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <Input
                    value={String(abs.base_url ?? "")}
                    onChange={(e) => setIntegrationField("audiobookshelf", "base_url", e.target.value)}
                    placeholder="Base URL (https://abs.local)"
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
                    placeholder="Folder ID"
                  />
                </div>
                <Button
                  size="sm"
                  onClick={async () => {
                    setError(null);
                    setNotice(null);
                    try {
                      const res = await api.testAudiobookshelf(abs);
                      setNotice(res.message);
                    } catch (err) {
                      setError(err instanceof Error ? err.message : "Test failed");
                    }
                  }}
                >
                  Test Audiobookshelf
                </Button>
              </div>

              <div className="border-t border-[var(--border)] pt-4 space-y-3">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold">Calibre OPDS</h2>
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
                    placeholder="Password"
                  />
                </div>
                <Button
                  size="sm"
                  onClick={async () => {
                    setError(null);
                    setNotice(null);
                    try {
                      const res = await api.testCalibre(calibre);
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
          ) : (
            <div className="space-y-4">
              {(grouped.get(activeCategory) ?? []).map((item) => {
                const value = draftValues[item.key];
                return (
                  <div
                    key={item.key}
                    className="flex flex-col gap-2 border-b border-[var(--border)] pb-3 last:border-b-0 sm:flex-row sm:items-center sm:justify-between"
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

              {activeCategory === "llm" && (
                <div className="border-t border-[var(--border)] pt-3 space-y-2">
                  <Button
                    size="sm"
                    onClick={async () => {
                      try {
                        const res = await api.listLLMModels({
                          base_url: draftValues.llm_base_url,
                          api_key: draftValues.llm_api_key,
                          timeout: draftValues.llm_timeout,
                        });
                        setLlmModels(res.models);
                        setNotice(`Loaded ${res.models.length} LLM models.`);
                      } catch (err) {
                        setError(err instanceof Error ? err.message : "Failed to fetch models");
                      }
                    }}
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    Fetch LLM Models
                  </Button>
                  {llmModels.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {llmModels.map((m) => (
                        <Button
                          key={m}
                          size="sm"
                          variant="ghost"
                          onClick={() => setField("llm_model", m)}
                        >
                          {m}
                        </Button>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {activeCategory === "system" && caps?.local_machine && (
                <div className="flex flex-wrap gap-2 border-t border-[var(--border)] pt-3">
                  <Button
                    size="sm"
                    onClick={async () => {
                      const res = await api.clearCache();
                      setNotice(`Cleared ${res.cleared_entries} cache entries.`);
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    Clear Cache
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
