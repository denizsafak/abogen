import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  CheckCircle2,
  CircleDashed,
  Download,
  FolderPlus,
  RefreshCw,
  Sparkles,
  Square,
} from "lucide-react";
import { api } from "../api/client";
import type { ModelDownloadNotice } from "../api/sse";
import { Badge, Button, Card, Input, ProgressBar } from "../components/ui";

export function ModelsPage({ modelNotice }: { modelNotice: ModelDownloadNotice | null }) {
  const queryClient = useQueryClient();
  const [pluginId, setPluginId] = useState("");
  const [pluginName, setPluginName] = useState("");
  const [pluginDesc, setPluginDesc] = useState("");
  const [busy, setBusy] = useState(false);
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
  const defaultProvider = providersData?.default_provider ?? "kokoro";
  const voicesInstalled = (cacheData?.kokoro_voices ?? []).filter((v) => v.installed).length;
  const voicesTotal = cacheData?.kokoro_voices.length ?? 0;

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">AI Models &amp; Plugins</h1>
          <p className="text-sm text-[var(--text-muted)]">
            Switch your active AI voice engine, add custom model plugins, and manage offline downloads.
          </p>
        </div>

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
              setNotice("Rescanned built-in and custom plugin directories.");
            } catch (err) {
              setError(err instanceof Error ? err.message : "Failed to reload plugins");
            } finally {
              setBusy(false);
            }
          }}
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Reload Plugins
        </Button>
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

      {/* Installed AI Voice Providers */}
      <div className="space-y-3">
        <h2 className="text-sm font-semibold">Available AI Voice Engines ({providers.length})</h2>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {providers.map((p) => {
            const isDefault = p.id === defaultProvider;
            return (
              <Card key={p.id} className="p-4 flex flex-col justify-between gap-3">
                <div className="space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <Sparkles className="h-4 w-4 text-[var(--text-muted)]" />
                      <span className="text-sm font-semibold">{p.name}</span>
                      <Badge>{p.source}</Badge>
                    </div>
                    {isDefault ? (
                      <Badge tone="success">
                        <Check className="h-3 w-3" /> Default
                      </Badge>
                    ) : (
                      <Button
                        size="sm"
                        onClick={async () => {
                          await api.setDefaultProvider(p.id, p.default_voice || undefined);
                          await queryClient.invalidateQueries({ queryKey: ["providers"] });
                          await queryClient.invalidateQueries({ queryKey: ["settings"] });
                          setNotice(`${p.name} is now your default AI model.`);
                        }}
                      >
                        Set Default
                      </Button>
                    )}
                  </div>
                  <p className="text-xs text-[var(--text-muted)]">{p.description}</p>
                  <div className="flex flex-wrap gap-1.5 text-[11px] text-[var(--text-muted)]">
                    <Badge>{p.voices.length} voices</Badge>
                    <Badge>v{p.version}</Badge>
                    {p.parameters.map((param) => (
                      <Badge key={param.id}>
                        {param.name} ({param.type})
                      </Badge>
                    ))}
                  </div>
                  {p.path && (
                    <div className="truncate font-mono text-[11px] text-[var(--text-muted)]">
                      {p.path}
                    </div>
                  )}
                </div>
              </Card>
            );
          })}
        </div>
      </div>

      {/* Add Custom Model Plugin */}
      <Card className="p-5 space-y-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <FolderPlus className="h-4 w-4 text-[var(--text-muted)]" />
            <h2 className="text-sm font-semibold">Add a New AI Model Plugin</h2>
          </div>
          <p className="text-xs text-[var(--text-muted)]">
            Abogen loads custom Python TTS plugins automatically from{" "}
            <code className="font-mono text-[var(--text)]">
              {providersData?.user_plugins_dir ?? "~/.abogen/plugins"}
            </code>{" "}
            or <code className="font-mono">$ABOGEN_PLUGINS_DIR</code>. Generate a working starter template below.
          </p>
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
            placeholder="Display Name (e.g. Piper Local)"
          />
          <Input
            value={pluginDesc}
            onChange={(e) => setPluginDesc(e.target.value)}
            placeholder="Short description..."
          />
        </div>
        <div className="flex items-center justify-between">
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
                setError(err instanceof Error ? err.message : "Failed to create plugin template");
              } finally {
                setBusy(false);
              }
            }}
          >
            <FolderPlus className="h-3.5 w-3.5" />
            Create Model Plugin Template
          </Button>
        </div>

        {(providersData?.load_errors?.length ?? 0) > 0 && (
          <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 space-y-1 text-xs">
            <div className="font-semibold text-amber-600 dark:text-amber-400">
              Plugin load warnings
            </div>
            {providersData?.load_errors.map((le, idx) => (
              <div key={idx} className="font-mono text-[11px]">
                {le.name}: {le.error}
              </div>
            ))}
          </div>
        )}
      </Card>

      {/* Offline Weights & Language Cache */}
      <Card className="p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold">Offline Cache &amp; Pre-Downloads</h2>
            <p className="text-xs text-[var(--text-muted)]">
              Pre-download Kokoro weights, voices, and spaCy NLP models for air-gapped use.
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
          <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-elevated)] p-3 space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-medium">{modelNotice.message}</span>
              <Badge>{modelNotice.status}</Badge>
            </div>
            {modelNotice.progress !== null && <ProgressBar value={modelNotice.progress} />}
          </div>
        )}

        {cacheLoading || !cacheData ? (
          <div className="py-6 text-center text-xs text-[var(--text-muted)]">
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
              <div className="divide-y divide-[var(--border)] rounded-xl border border-[var(--border)]">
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
                    className="flex items-center justify-between rounded-xl border border-[var(--border)] px-3 py-1.5 text-xs"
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
    </div>
  );
}
