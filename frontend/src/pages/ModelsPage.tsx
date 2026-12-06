import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  CheckCircle2,
  CircleDashed,
  Code2,
  Cpu,
  Download,
  FolderPlus,
  Globe,
  KeyRound,
  Pencil,
  PlugZap,
  Plus,
  RefreshCw,
  Sparkles,
  Square,
  Trash2,
} from "lucide-react";
import { api, type ProviderDescriptor } from "../api/client";
import type { ModelDownloadNotice } from "../api/sse";
import { ApiProviderModal } from "../components/models/ApiProviderModal";
import { Badge, Button, Card, Input, ProgressBar } from "../components/ui";

export function ModelsPage({ modelNotice }: { modelNotice: ModelDownloadNotice | null }) {
  const queryClient = useQueryClient();

  const [modalOpen, setModalOpen] = useState(false);
  const [modalTab, setModalTab] = useState<"visual" | "json">("visual");
  const [editingProvider, setEditingProvider] = useState<ProviderDescriptor | null>(null);

  const [pluginId, setPluginId] = useState("");
  const [pluginName, setPluginName] = useState("");
  const [pluginDesc, setPluginDesc] = useState("");
  const [showPluginDev, setShowPluginDev] = useState(false);

  const [busy, setBusy] = useState(false);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
  });

  const { data: cacheData, isLoading: cacheLoading } = useQuery({
    queryKey: ["models-status"],
    queryFn: api.getModelsStatus,
  });

  const providers = providersData?.providers ?? [];
  const localProviders = providers.filter((p) => p.source !== "api");
  const apiProviders = providers.filter((p) => p.source === "api");
  const presets = providersData?.presets ?? [];

  const defaultProvider = providersData?.default_provider ?? "kokoro";
  const voicesInstalled = (cacheData?.kokoro_voices ?? []).filter((v) => v.installed).length;
  const voicesTotal = cacheData?.kokoro_voices.length ?? 0;

  const openAddModal = (tab: "visual" | "json" = "visual") => {
    setEditingProvider(null);
    setModalTab(tab);
    setModalOpen(true);
  };

  const openEditModal = (provider: ProviderDescriptor) => {
    setEditingProvider(provider);
    setModalTab("visual");
    setModalOpen(true);
  };

  return (
    <div className="mx-auto max-w-5xl space-y-6 animate-fade-up">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">AI Models &amp; API Providers</h1>
          <p className="text-sm text-[var(--c-ink-2)]">
            Use fast built-in local engines offline, or connect OpenAI-compatible TTS APIs from any endpoint.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="secondary"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              setError(null);
              try {
                await api.reloadProviders();
                await queryClient.invalidateQueries({ queryKey: ["providers"] });
                setNotice("Reloaded built-in engines, plugins, and API providers.");
              } catch (err) {
                setError(err instanceof Error ? err.message : "Failed to reload providers");
              } finally {
                setBusy(false);
              }
            }}
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Reload
          </Button>
          <Button size="sm" variant="secondary" onClick={() => openAddModal("json")}>
            <Code2 className="h-3.5 w-3.5" />
            Edit JSON
          </Button>
          <Button size="sm" variant="accent" onClick={() => openAddModal("visual")}>
            <Plus className="h-3.5 w-3.5" />
            Add API Provider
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

      {/* API Providers */}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold">Connected API Providers ({apiProviders.length})</h2>
            <p className="text-xs text-[var(--c-ink-3)]">
              Stored in <code className="font-mono">{providersData?.api_providers_file ?? "api_providers.json"}</code>
            </p>
          </div>
        </div>

        {apiProviders.length === 0 ? (
          <Card className="p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-semibold">Add an OpenAI-Compatible Voice API</h3>
                <p className="text-xs text-[var(--c-ink-2)]">
                  Connect OpenAI TTS, a local Kokoro-FastAPI container, Speaches, Groq, or any custom{" "}
                  <code className="font-mono">/v1/audio/speech</code> endpoint in seconds.
                </p>
              </div>
              <Button size="sm" variant="accent" onClick={() => openAddModal("visual")}>
                <Plus className="h-3.5 w-3.5" />
                Connect Provider
              </Button>
            </div>
            {presets.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {presets.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => openAddModal("visual")}
                    className="inline-flex items-center gap-1.5 rounded-full border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/60 px-3 py-1.5 text-xs font-medium text-[var(--c-ink-2)] hover:text-[var(--c-ink)] cursor-pointer"
                  >
                    <Globe className="h-3 w-3 text-[var(--c-accent)]" />
                    {p.name}
                  </button>
                ))}
              </div>
            )}
          </Card>
        ) : (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
            {apiProviders.map((p) => {
              const isDefault = p.id === defaultProvider;
              return (
                <Card key={p.id} className="p-4 flex flex-col justify-between gap-3">
                  <div className="space-y-2">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0 flex items-center gap-2">
                        <Globe className="h-4 w-4 shrink-0 text-[var(--c-accent)]" />
                        <span className="truncate text-sm font-semibold">{p.name}</span>
                        <Badge tone="accent">API</Badge>
                        {p.enabled === false && <Badge tone="warning">Disabled</Badge>}
                      </div>
                      <div className="flex items-center gap-1">
                        {isDefault ? (
                          <Badge tone="success">
                            <Check className="h-3 w-3" /> Default
                          </Badge>
                        ) : (
                          p.enabled !== false && (
                            <Button
                              size="sm"
                              onClick={async () => {
                                await api.setDefaultProvider(
                                  p.id,
                                  p.default_voice || undefined,
                                  p.default_model || undefined
                                );
                                await queryClient.invalidateQueries({ queryKey: ["providers"] });
                                await queryClient.invalidateQueries({ queryKey: ["settings"] });
                                setNotice(`${p.name} is now your default provider.`);
                              }}
                            >
                              Set Default
                            </Button>
                          )
                        )}
                      </div>
                    </div>

                    <div className="truncate font-mono text-[11px] text-[var(--c-ink-2)]">
                      {p.base_url}
                    </div>

                    <div className="flex flex-wrap gap-1.5 text-[11px]">
                      {(p.models ?? []).map((m) => (
                        <Badge key={m.id}>{m.id}</Badge>
                      ))}
                      <Badge>{p.voices.length} voices</Badge>
                      {p.has_api_key && (
                        <Badge>
                          <KeyRound className="h-2.5 w-2.5" />
                          {p.api_key_masked}
                        </Badge>
                      )}
                    </div>
                  </div>

                  <div className="flex items-center justify-end gap-1.5 border-t border-[var(--c-border)] pt-2.5">
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={testingId === p.id}
                      onClick={async () => {
                        setTestingId(p.id);
                        setError(null);
                        setNotice(null);
                        try {
                          const res = await api.testApiProvider({
                            provider_id: p.id,
                            base_url: p.base_url || "",
                            use_saved_key: true,
                          });
                          if (res.ok) setNotice(`${p.name}: ${res.message}`);
                          else setError(`${p.name}: ${res.message}`);
                        } catch (err) {
                          setError(err instanceof Error ? err.message : "Connection test failed");
                        } finally {
                          setTestingId(null);
                        }
                      }}
                    >
                      <PlugZap className="h-3.5 w-3.5" />
                      {testingId === p.id ? "Testing..." : "Test"}
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => openEditModal(p)}>
                      <Pencil className="h-3.5 w-3.5" />
                      Edit
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="text-red-500 hover:bg-red-500/10 hover:text-red-500"
                      onClick={async () => {
                        await api.deleteApiProvider(p.id);
                        await queryClient.invalidateQueries({ queryKey: ["providers"] });
                        setNotice(`Removed API provider "${p.name}".`);
                      }}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                </Card>
              );
            })}
          </div>
        )}
      </div>

      {/* Local Built-in & Plugin Engines */}
      <div className="space-y-3">
        <h2 className="text-sm font-semibold">Local Voice Engines ({localProviders.length})</h2>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {localProviders.map((p) => {
            const isDefault = p.id === defaultProvider;
            return (
              <Card key={p.id} className="p-4 flex flex-col justify-between gap-3">
                <div className="space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Cpu className="h-4 w-4 text-emerald-500" />
                      <span className="text-sm font-semibold">{p.name}</span>
                      <Badge>{p.source === "user" ? "Plugin" : "Built-in"}</Badge>
                    </div>
                    {isDefault ? (
                      <Badge tone="success">
                        <Check className="h-3 w-3" /> Default
                      </Badge>
                    ) : (
                      <Button
                        size="sm"
                        onClick={async () => {
                          await api.setDefaultProvider(
                            p.id,
                            p.default_voice || undefined,
                            p.default_model || undefined
                          );
                          await queryClient.invalidateQueries({ queryKey: ["providers"] });
                          await queryClient.invalidateQueries({ queryKey: ["settings"] });
                          setNotice(`${p.name} is now your default engine.`);
                        }}
                      >
                        Set Default
                      </Button>
                    )}
                  </div>
                  <p className="text-xs text-[var(--c-ink-2)]">{p.description}</p>
                  <div className="flex flex-wrap gap-1.5 text-[11px]">
                    <Badge>{p.voices.length} voices</Badge>
                    <Badge>v{p.version}</Badge>
                    {p.parameters.map((param) => (
                      <Badge key={param.id}>{param.name}</Badge>
                    ))}
                  </div>
                </div>
              </Card>
            );
          })}
        </div>
      </div>

      {/* Offline Weights & Language Cache */}
      <Card className="p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold">Offline Weights &amp; Language Cache</h2>
            <p className="text-xs text-[var(--c-ink-2)]">
              Pre-download Kokoro weights, voices, and spaCy NLP models so everything works 100% offline.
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
              Cancel Download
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
          <div className="rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-3 space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium">{modelNotice.message}</span>
              <Badge>{modelNotice.status}</Badge>
            </div>
            {modelNotice.progress !== null && <ProgressBar value={modelNotice.progress} accent />}
          </div>
        )}

        {cacheLoading || !cacheData ? (
          <div className="py-6 text-center text-xs text-[var(--c-ink-3)]">
            Checking local cache...
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="space-y-2">
              <div className="flex items-center justify-between text-xs font-medium">
                <span>Kokoro Core Files</span>
                <Button
                  size="sm"
                  disabled={cacheData.downloading}
                  onClick={() => void api.startModelDownload(["model"])}
                >
                  Download
                </Button>
              </div>
              <div className="divide-y divide-[var(--c-border)] rounded-xl border border-[var(--c-border)]">
                {cacheData.kokoro_model.map((item) => (
                  <div key={item.id} className="flex items-center justify-between px-3 py-2 text-xs">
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

              <div className="pt-2 space-y-1.5">
                <div className="flex items-center justify-between text-xs">
                  <span>
                    Kokoro Voices ({voicesInstalled}/{voicesTotal})
                  </span>
                  <Button
                    size="sm"
                    disabled={cacheData.downloading}
                    onClick={() => void api.startModelDownload(["voices"])}
                  >
                    Download Voices
                  </Button>
                </div>
                <ProgressBar value={voicesTotal > 0 ? voicesInstalled / voicesTotal : 0} />
              </div>
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between text-xs font-medium">
                <span>spaCy Language Models</span>
                <Button
                  size="sm"
                  disabled={cacheData.downloading}
                  onClick={() => void api.startModelDownload(["spacy"])}
                >
                  Download
                </Button>
              </div>
              <div className="max-h-56 overflow-y-auto grid grid-cols-1 gap-1.5">
                {cacheData.spacy_models.map((item) => (
                  <div
                    key={item.id}
                    className="flex items-center justify-between rounded-xl border border-[var(--c-border)] px-3 py-1.5 text-xs"
                  >
                    <span className="font-mono">{item.label}</span>
                    {item.installed ? <Badge tone="success">Installed</Badge> : <Badge>Missing</Badge>}
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </Card>

      {/* Collapsible Python Plugin Scaffolding for Developers */}
      <Card className="p-4 space-y-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <FolderPlus className="h-4 w-4 text-[var(--c-ink-2)]" />
            <div>
              <h2 className="text-sm font-semibold">Custom Local Python Plugins (Developer)</h2>
              <p className="text-xs text-[var(--c-ink-3)]">
                Scaffold a Python engine inside{" "}
                <code className="font-mono">{providersData?.user_plugins_dir ?? "~/.abogen/plugins"}</code>
              </p>
            </div>
          </div>
          <Button size="sm" variant="ghost" onClick={() => setShowPluginDev((v) => !v)}>
            {showPluginDev ? "Hide" : "Expand"}
          </Button>
        </div>

        {showPluginDev && (
          <div className="space-y-3 border-t border-[var(--c-border)] pt-3">
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
              <Input
                value={pluginId}
                onChange={(e) => setPluginId(e.target.value)}
                placeholder="Plugin ID (e.g. piper_local)"
              />
              <Input
                value={pluginName}
                onChange={(e) => setPluginName(e.target.value)}
                placeholder="Display Name (e.g. Piper Local)"
              />
              <Input
                value={pluginDesc}
                onChange={(e) => setPluginDesc(e.target.value)}
                placeholder="Short description..."
              />
            </div>
            <Button
              size="sm"
              variant="primary"
              disabled={!pluginId.trim() || !pluginName.trim() || busy}
              onClick={async () => {
                setBusy(true);
                setError(null);
                setNotice(null);
                try {
                  const res = await api.scaffoldProvider({
                    id: pluginId.trim(),
                    name: pluginName.trim(),
                    description: pluginDesc.trim() || "Custom text-to-speech plugin",
                  });
                  setPluginId("");
                  setPluginName("");
                  setPluginDesc("");
                  await queryClient.invalidateQueries({ queryKey: ["providers"] });
                  setNotice(`Created starter plugin at ${res.created_dir} and loaded it.`);
                } catch (err) {
                  setError(
                    err instanceof Error ? err.message : "Failed to create plugin template"
                  );
                } finally {
                  setBusy(false);
                }
              }}
            >
              <Sparkles className="h-3.5 w-3.5" />
              Create Plugin Template
            </Button>
          </div>
        )}
      </Card>

      <ApiProviderModal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        presets={presets}
        editingProvider={editingProvider}
        initialTab={modalTab}
        onSaved={() => {
          setNotice("API provider configuration saved and activated.");
        }}
      />
    </div>
  );
}
