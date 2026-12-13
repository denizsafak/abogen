import { useState } from "react";
import { FolderPlus, Trash2 } from "lucide-react";
import { api } from "../../api/client";
import { Button, Input, useDialog } from "../../components/ui";
import {
  API_PROVIDER_TERMS,
  ENGINE_LICENSES,
  type EngineLicenseInfo,
} from "../../lib/engineLicenses";
import { useToast } from "../../lib/toast";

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
            <h3 className="text-sm font-semibold">Custom local Python plugins</h3>
            <p className="text-xs text-[var(--c-ink-3)]">
              Scaffold a starter plugin inside{" "}
              <code className="font-mono">{userPluginsDir}</code>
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
          onClick={() => void scaffold()}
        >
          Create plugin template
        </Button>
      </div>

      {localMachine && (
        <div className="flex flex-wrap gap-2 border-t border-[var(--c-border)] pt-4">
          <Button
            size="sm"
            variant="secondary"
            onClick={async () => {
              await confirm({
                title: "Clear temporary cache?",
                description:
                  "Temporary cached files will be removed. Downloaded models and voices are kept.",
                confirmLabel: "Clear cache",
                onConfirm: async () => {
                  const res = await api.clearCache();
                  success(`Cleared ${res.cleared_entries} cached items.`);
                },
              });
            }}
          >
            <Trash2 className="h-3.5 w-3.5" />
            Clear temporary cache
          </Button>
          <Button
            size="sm"
            variant="secondary"
            onClick={async () => {
              try {
                const res = await api.createShortcut();
                success(`Shortcut created at ${res.path}`);
              } catch (err) {
                toastError(
                  err instanceof Error ? err.message : "Could not create shortcut",
                );
              }
            }}
          >
            Create desktop shortcut
          </Button>
        </div>
      )}

      <div className="space-y-3 border-t border-[var(--c-border)] pt-4">
        <div>
          <h3 className="text-sm font-semibold">Licenses &amp; terms</h3>
          <p className="mt-0.5 text-xs text-[var(--c-ink-3)]">
            License terms for the voice engines and providers Abogen works with.
            Full details and re-check dates: docs/licensing-and-terms.md.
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
                  <div className="text-[13px] font-medium text-[var(--c-ink)]">
                    {info.engineName}
                    {info.requiresAcceptance && (
                      <span className="ml-2 text-[11px] font-normal text-[var(--c-ink-3)]">
                        {accepted ? "Terms accepted" : "Acceptance on first use"}
                      </span>
                    )}
                  </div>
                  <div className="text-[11px] text-[var(--c-ink-3)]">
                    {info.licenseName}
                  </div>
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => onReviewLicense(info)}
                >
                  Review terms
                </Button>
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
                rel="noreferrer"
                className="text-xs font-medium text-[var(--c-accent)] hover:underline ds-focus"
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
