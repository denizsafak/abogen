import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Cpu, FolderPlus, Loader2, Trash2 } from "lucide-react";
import { api } from "../../api/client";
import { Alert, Button, Input, ProgressBar, useDialog } from "../../components/ui";
import { findVariantActivityProgress } from "../../components/models/setupSteps";
import { useToast } from "../../lib/toast";

/**
 * System & Maintenance category: custom plugin scaffolding and local
 * maintenance actions.
 */
export function SystemCategory({
  userPluginsDir,
  localMachine,
}: {
  userPluginsDir: string;
  localMachine: boolean;
}) {
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();
  const queryClient = useQueryClient();
  const audioCppQuery = useQuery({
    queryKey: ["models-audiocpp"],
    queryFn: api.getAudioCppStatus,
    staleTime: 10_000,
  });
  const audioCpp = audioCppQuery.data;
  const espeak = audioCpp?.espeak;
  const japanese = audioCpp?.japanese;
  const [phonemizerBusy, setPhonemizerBusy] = useState(false);
  const [alignerStarting, setAlignerStarting] = useState(false);
  const [alignerError, setAlignerError] = useState<string | null>(null);
  const { data: activityData } = useQuery({
    queryKey: ["activity", "models"],
    queryFn: () => api.getActivity({ limit: 60 }),
    staleTime: 2_000,
    refetchInterval: (query) => {
      const items = query.state.data?.items ?? [];
      return items.some((item) => item.active) ? 2_000 : false;
    },
  });
  const alignerVariantId = audioCpp?.aligner?.variant_id ?? "";
  const alignerLive = findVariantActivityProgress({
    variantId: alignerVariantId,
    engineId: audioCpp?.aligner?.engine_id,
    activityItems: activityData?.items ?? [],
  });
  const alignerBusy = Boolean(alignerLive || alignerStarting);
  useEffect(() => {
    if (alignerLive || audioCpp?.aligner?.installed) {
      setAlignerStarting(false);
    }
  }, [alignerLive, audioCpp?.aligner?.installed]);
  const [pluginId, setPluginId] = useState("");
  const [pluginName, setPluginName] = useState("");
  const [pluginDesc, setPluginDesc] = useState("");
  const [busy, setBusy] = useState(false);
  const [shortcutBusy, setShortcutBusy] = useState(false);
  const [cacheBusy, setCacheBusy] = useState(false);
  const [cacheError, setCacheError] = useState<string | null>(null);

  const scaffold = async () => {
    if (!pluginId.trim() || !pluginName.trim()) return;
    setBusy(true);
    try {
      await api.scaffoldProvider({
        id: pluginId.trim(),
        name: pluginName.trim(),
        description: pluginDesc.trim() || "Custom TTS plugin",
      });
      success("Plugin template created.");
      setPluginId("");
      setPluginName("");
      setPluginDesc("");
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to create plugin");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="space-y-3 rounded-lg border border-[var(--c-border)] p-4">
        <div className="flex items-center gap-2">
          <Cpu className="h-4 w-4 text-[var(--c-ink-2)]" />
          <div>
            <h3 className="text-sm font-semibold text-[var(--c-ink)]">
              audio.cpp engine runtime
            </h3>
            <p className="text-xs text-[var(--c-ink-3)]">
              All local voices and the shared forced aligner run through one
              audio.cpp server. No per-engine Python virtual environments are
              created.
            </p>
          </div>
        </div>
        {audioCppQuery.isLoading && (
          <p className="text-xs text-[var(--c-ink-3)]">Checking the audio.cpp runtime...</p>
        )}
        {audioCpp && (
          <div className="space-y-2 text-xs text-[var(--c-ink-2)]">
            <div className="flex flex-wrap gap-x-4 gap-y-1">
              <span>
                Version: <strong className="font-medium text-[var(--c-ink)]">{audioCpp.version || "not installed"}</strong>
              </span>
              <span>
                Backend: <strong className="font-medium text-[var(--c-ink)]">{(audioCpp.selection?.backend || audioCpp.requested || "auto").toUpperCase()}</strong>
              </span>
              <span className="break-all">
                {audioCpp.binary_path || "Managed binary downloads automatically from GitHub releases"}
              </span>
            </div>
            {audioCpp.selection?.reason && (
              <p className="text-[11px] text-[var(--c-ink-3)]">{audioCpp.selection.reason}</p>
            )}
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2.5">
              <div className="min-w-0 space-y-1">
                <div className="text-[12px] font-medium text-[var(--c-ink)]">
                  Phonemizer provisioning
                </div>
                <div className="text-[11px] text-[var(--c-ink-2)]">
                  eSpeak NG:{" "}
                  <strong className="font-medium text-[var(--c-ink)]">
                    {espeak?.available
                      ? `Active (${espeak.source || espeak.mode || "detected"})`
                      : "Not available"}
                  </strong>
                  {espeak?.library_path || espeak?.data_path ? (
                    <span className="ml-1 break-all font-mono text-[10.5px] text-[var(--c-ink-3)]">
                      {espeak.library_path || espeak.data_path}
                    </span>
                  ) : null}
                </div>
                <div className="text-[11px] text-[var(--c-ink-2)]">
                  Japanese Kokoro:{" "}
                  <strong className="font-medium text-[var(--c-ink)]">
                    {japanese?.backend || "Checking..."}
                  </strong>
                  {japanese?.mecab_library_path && (
                    <span className="ml-1 break-all font-mono text-[10.5px] text-[var(--c-ink-3)]">
                      {japanese.mecab_library_path}
                    </span>
                  )}
                </div>
                {japanese?.reason && !japanese.available && (
                  <p className="text-[11px] text-[var(--c-warning)]">{japanese.reason}</p>
                )}
              </div>
              <Button
                size="sm"
                variant="secondary"
                disabled={phonemizerBusy}
                onClick={async () => {
                  setPhonemizerBusy(true);
                  try {
                    await api.checkPhonemizers();
                    await queryClient.invalidateQueries({ queryKey: ["models-audiocpp"] });
                    success("Phonemizer checks refreshed.");
                  } catch (err) {
                    toastError(
                      err instanceof Error ? err.message : "Could not refresh phonemizer checks.",
                    );
                  } finally {
                    setPhonemizerBusy(false);
                  }
                }}
              >
                {phonemizerBusy ? "Checking..." : "Check again"}
              </Button>
            </div>
            {espeak && !espeak.available && (
              <Alert tone="warning" title="eSpeak NG is needed for some local engines">
                <p>{espeak.reason}</p>
                <p className="mt-1">{espeak.setup_instructions}</p>
                <p className="mt-1 text-[11px]">
                  Engines that do not use eSpeak NG, including Supertonic,
                  Qwen3-TTS, Chatterbox, VoxCPM 2 and the forced aligner, work
                  without it.
                </p>
              </Alert>
            )}
            {audioCpp.aligner && (
              <div className="space-y-2 rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="text-[12px] font-medium text-[var(--c-ink)]">
                      {audioCpp.aligner.name}
                    </div>
                    <div className="text-[11px] text-[var(--c-ink-3)]">
                      {audioCpp.aligner.installed
                        ? `Installed (${audioCpp.aligner.size_label}) - powers exact word timestamps for every engine`
                        : `Not downloaded (${audioCpp.aligner.size_label}) - subtitles fall back to sentence timing until installed`}
                    </div>
                  </div>
                  {!audioCpp.aligner.installed && !alignerBusy && (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={async () => {
                        setAlignerError(null);
                        setAlignerStarting(true);
                        try {
                          const res = await api.installVariant(audioCpp.aligner!.variant_id);
                          if (!res.started && !res.already_installed) {
                            setAlignerError(
                              res.message || "Could not start the aligner download.",
                            );
                            setAlignerStarting(false);
                            return;
                          }
                          success("Qwen3 Forced Aligner download started.");
                          await Promise.allSettled([
                            queryClient.invalidateQueries({ queryKey: ["models-audiocpp"] }),
                            queryClient.invalidateQueries({ queryKey: ["models-catalog"] }),
                            queryClient.invalidateQueries({ queryKey: ["activity", "models"] }),
                          ]);
                          setAlignerStarting(false);
                        } catch (err) {
                          setAlignerStarting(false);
                          setAlignerError(
                            err instanceof Error
                              ? err.message
                              : "Could not start the aligner download.",
                          );
                        }
                      }}
                    >
                      Download Qwen3 Forced Aligner 0.6B
                    </Button>
                  )}
                </div>
                {!audioCpp.aligner.installed && alignerBusy && (
                  <div className="space-y-1.5" role="status" aria-live="polite">
                    <div className="flex items-center justify-between gap-2 text-[11px]">
                      <span className="inline-flex min-w-0 items-center gap-1.5 text-[var(--c-ink-2)]">
                        <Loader2
                          className="h-3.5 w-3.5 shrink-0 animate-spin text-[var(--c-accent)] motion-reduce:animate-none"
                          aria-hidden="true"
                        />
                        <span className="truncate font-medium text-[var(--c-ink)]">
                          {alignerLive
                            ? alignerLive.label
                            : "Starting the aligner download..."}
                        </span>
                      </span>
                      {alignerLive && (
                        <span className="shrink-0 tabular-nums text-[var(--c-ink-3)]">
                          {alignerLive.percent}%
                        </span>
                      )}
                    </div>
                    <ProgressBar
                      value={alignerLive?.progress ?? 0}
                      accent
                      label={`${audioCpp.aligner.name} download progress`}
                      className="h-1"
                    />
                  </div>
                )}
                {alignerError && (
                  <p className="text-[11px] text-[var(--c-danger)]" role="alert">
                    {alignerError}
                  </p>
                )}
              </div>
            )}
          </div>
        )}
      </div>

      <div className="space-y-3">
        <div className="flex items-center gap-2">
          <FolderPlus className="h-4 w-4 text-[var(--c-ink-2)]" />
          <div>
            <h3 className="text-sm font-semibold text-[var(--c-ink)]">
              Custom local Python plugins
            </h3>
            <p className="text-xs text-[var(--c-ink-3)]">
              Scaffold a starter plugin inside{" "}
              <code className="font-mono text-[var(--c-ink-2)]">{userPluginsDir}</code>
            </p>
          </div>
        </div>
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
          <Input
            value={pluginId}
            onChange={(event) => setPluginId(event.target.value)}
            placeholder="Plugin ID (e.g. piper_local)"
            aria-label="Plugin ID"
          />
          <Input
            value={pluginName}
            onChange={(event) => setPluginName(event.target.value)}
            placeholder="Display name"
            aria-label="Plugin display name"
          />
          <Input
            value={pluginDesc}
            onChange={(event) => setPluginDesc(event.target.value)}
            placeholder="Short description..."
            aria-label="Plugin description"
          />
        </div>
        <Button
          size="sm"
          variant="secondary"
          disabled={busy || !pluginId.trim() || !pluginName.trim()}
          aria-busy={busy || undefined}
          className="min-h-11 sm:min-h-0"
          onClick={() => void scaffold()}
        >
          {busy ? "Creating..." : "Create plugin template"}
        </Button>
      </div>

      {localMachine && (
        <div className="flex flex-wrap gap-2 border-t border-[var(--c-border)] pt-4">
          <Button
            size="sm"
            variant="secondary"
            disabled={cacheBusy}
            aria-busy={cacheBusy || undefined}
            className="min-h-11 sm:min-h-0"
            onClick={async () => {
              await confirm({
                title: "Clear cached files?",
                description:
                  "Removes Abogen's temporary preview and cache files only. Generated audiobooks and outputs, downloaded models, saved web uploads, and settings are kept.",
                confirmLabel: "Clear cache",
                destructive: true,
                onConfirm: async () => {
                  setCacheBusy(true);
                  setCacheError(null);
                  try {
                    const res = await api.clearCache();
                    success(
                      `Cleared ${res.cleared_entries} cached ${
                        res.cleared_entries === 1 ? "entry" : "entries"
                      }.`,
                    );
                  } catch (err) {
                    const message =
                      err instanceof Error
                        ? err.message
                        : "Could not clear cached files.";
                    setCacheError(message);
                    throw new Error(message);
                  } finally {
                    setCacheBusy(false);
                  }
                },
              });
            }}
          >
            <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
            {cacheBusy ? "Clearing..." : "Clear cached files"}
          </Button>
          <Button
            size="sm"
            variant="secondary"
            disabled={shortcutBusy}
            aria-busy={shortcutBusy || undefined}
            className="min-h-11 sm:min-h-0"
            onClick={async () => {
              setShortcutBusy(true);
              try {
                const res = await api.createShortcut();
                success(`Shortcut created at ${res.path}`);
              } catch (err) {
                toastError(
                  err instanceof Error ? err.message : "Could not create shortcut",
                );
              } finally {
                setShortcutBusy(false);
              }
            }}
          >
            {shortcutBusy ? "Creating..." : "Create desktop shortcut"}
          </Button>
          {cacheError && (
            <Alert tone="danger" title="Could not clear cached files" className="w-full">
              {cacheError}
            </Alert>
          )}
        </div>
      )}

    </div>
  );
}
