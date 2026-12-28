import { useState } from "react";
import { ChevronDown, Cpu, FolderPlus, Trash2 } from "lucide-react";
import { api } from "../../api/client";
import { Alert, Button, ButtonLink, Card, Input, cn, useDialog } from "../../components/ui";
import { useToast } from "../../lib/toast";

/**
 * System & Maintenance category: links to Models for runtime/aligner setup,
 * local maintenance actions, and an advanced plugin scaffold tool.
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
  const [pluginOpen, setPluginOpen] = useState(false);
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
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-4">
        <div className="flex min-w-0 items-center gap-2.5">
          <Cpu className="h-4 w-4 shrink-0 text-[var(--c-ink-2)]" aria-hidden="true" />
          <div className="min-w-0">
            <h3 className="text-sm font-semibold text-[var(--c-ink)]">
              Voice engines & downloads
            </h3>
            <p className="text-xs text-[var(--c-ink-2)]">
              Install voices, update the speech runtime, and manage timing models in Models.
            </p>
          </div>
        </div>
        <ButtonLink to="/models" size="sm" variant="secondary">
          Open Models
        </ButtonLink>
      </div>

      {localMachine && (
        <div className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)]">
          <button
            type="button"
            aria-expanded={pluginOpen}
            onClick={() => setPluginOpen((prev) => !prev)}
            className="flex w-full cursor-pointer items-center justify-between gap-3 rounded-lg px-4 py-3 text-left transition-colors hover:bg-[var(--c-hover)] ds-focus"
          >
            <div className="flex items-center gap-2">
              <FolderPlus className="h-4 w-4 text-[var(--c-ink-2)]" aria-hidden="true" />
              <span className="text-[13px] font-medium text-[var(--c-ink)]">
                Developer: Custom Python plugins
              </span>
            </div>
            <ChevronDown
              className={cn(
                "h-4 w-4 shrink-0 text-[var(--c-ink-3)] transition-transform duration-[var(--duration-fast)] ease-[var(--ease-out)] motion-reduce:transition-none",
                pluginOpen && "rotate-180",
              )}
              aria-hidden="true"
            />
          </button>
          {pluginOpen && (
            <div className="space-y-3 border-t border-[var(--c-border)] px-4 pb-4 pt-3">
              <p className="text-xs text-[var(--c-ink-3)]">
                Scaffold a starter plugin inside{" "}
                <code className="font-mono text-[var(--c-ink-2)]">{userPluginsDir}</code>
              </p>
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
          )}
        </div>
      )}

      {localMachine && (
        <Card className="space-y-3 p-5">
          <div>
            <h3 className="text-sm font-semibold text-[var(--c-ink)]">Maintenance</h3>
            <p className="mt-0.5 text-xs text-[var(--c-ink-2)]">
              Clear temporary preview caches or add a desktop launch shortcut.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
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
        </Card>
      )}

    </div>
  );
}
