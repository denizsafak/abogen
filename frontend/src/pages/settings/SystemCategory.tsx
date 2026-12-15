import { useState } from "react";
import { FolderPlus, Trash2 } from "lucide-react";
import { api } from "../../api/client";
import { Alert, Badge, Button, Input, useDialog } from "../../components/ui";
import {
  API_PROVIDER_TERMS,
  ENGINE_LICENSES,
  type EngineLicenseInfo,
} from "../../lib/engineLicenses";
import { useToast } from "../../lib/toast";

const LICENSING_DOCS_URL =
  "https://github.com/denizsafak/abogen/blob/main/docs/licensing-and-terms.md";

/**
 * System & Maintenance category: custom plugin scaffolding, local maintenance
 * actions, and the one reviewable license list.
 */
export function SystemCategory({
  userPluginsDir,
  localMachine,
  acceptedLicenses,
  onReviewLicense,
}: {
  userPluginsDir: string;
  localMachine: boolean;
  acceptedLicenses: string[];
  onReviewLicense: (info: EngineLicenseInfo) => void;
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

      <div className="space-y-3 border-t border-[var(--c-border)] pt-4">
        <div>
          <h3 className="text-sm font-semibold text-[var(--c-ink)]">
            Licenses &amp; terms
          </h3>
          <p className="mt-0.5 text-xs leading-relaxed text-[var(--c-ink-3)]">
            License terms for the voice engines and providers Abogen works with.
            Full details and re-check dates are in the{" "}
            <a
              href={LICENSING_DOCS_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-[var(--c-accent)] underline-offset-2 hover:underline ds-focus"
            >
              licensing notes
              <span className="sr-only"> (opens in a new tab)</span>
            </a>
            .
          </p>
        </div>
        <div className="divide-y divide-[var(--c-border)]">
          {ENGINE_LICENSES.map((info) => {
            const accepted = acceptedLicenses.includes(info.acceptanceKey);
            return (
              <div
                key={info.engineId}
                className="flex flex-wrap items-center justify-between gap-2 py-2.5"
              >
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2 text-[13px] font-medium text-[var(--c-ink)]">
                    <span>{info.engineName}</span>
                    {info.requiresAcceptance && (
                      <Badge tone={accepted ? "success" : "neutral"}>
                        {accepted ? "Terms accepted" : "Acceptance on first use"}
                      </Badge>
                    )}
                  </div>
                  <div className="text-[11px] text-[var(--c-ink-3)]">
                    {info.licenseName}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-1">
                  {info.licenseUrl && (
                    <a
                      href={info.licenseUrl}
                      target="_blank"
                      rel="noopener noreferrer"
                      aria-label={`Open ${info.engineName} license terms (opens in a new tab)`}
                      className="inline-flex min-h-11 items-center rounded-md px-2.5 text-xs font-medium text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus sm:min-h-0"
                    >
                      License
                    </a>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    className="min-h-11 sm:min-h-0"
                    aria-label={`Review license terms for ${info.engineName}`}
                    onClick={() => onReviewLicense(info)}
                  >
                    Review terms
                  </Button>
                </div>
              </div>
            );
          })}
          {API_PROVIDER_TERMS.map((term) => (
            <div
              key={term.name}
              className="flex flex-wrap items-center justify-between gap-2 py-2.5"
            >
              <div className="min-w-0">
                <div className="text-[13px] font-medium text-[var(--c-ink)]">
                  {term.name}
                </div>
                <div className="text-[11px] text-[var(--c-ink-3)]">
                  {term.terms} - contracted directly with the provider using your
                  own key
                </div>
              </div>
              <a
                href={term.url}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={`${term.name} official terms (opens in a new tab)`}
                className="inline-flex min-h-11 items-center rounded-md px-2.5 text-xs font-medium text-[var(--c-accent)] underline-offset-2 hover:underline ds-focus sm:min-h-0"
              >
                Official terms
              </a>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
