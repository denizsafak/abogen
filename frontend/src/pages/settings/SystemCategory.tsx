import { useState } from "react";
import { FolderPlus, Trash2 } from "lucide-react";
import { api } from "../../api/client";
import { Alert, Button, Input, useDialog } from "../../components/ui";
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
