import { useId, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  FolderOpen,
  Loader2,
  Plus,
  Trash2,
} from "lucide-react";
import { api, type ModelStorageFolder } from "../../api/client";
import { useToast } from "../../lib/toast";
import { FileBrowserModal } from "../FileBrowserModal";
import { Badge, Button, useDialog, cn } from "../ui";

export interface ModelFoldersControlProps {
  /**
   * ``compact`` fits the Models storage popover (no outer card, tighter
   * rows); ``full`` is the Settings > Library & Integrations layout.
   */
  mode?: "compact" | "full";
  className?: string;
}

/**
 * Shared model storage folders control (Task A3).
 *
 * Lists every folder Abogen may use for model weights and engine runtimes,
 * lets the user choose the default folder for new installs, add another
 * folder through the in-app browser (validated by the backend) and remove
 * a folder from the list. Removing a folder never deletes files on disk;
 * the confirmation says so in plain words.
 *
 * Used by the Models page storage popover and by Settings > Library &
 * Integrations, so both surfaces always show the same folders.
 */
export function ModelFoldersControl({
  mode = "compact",
  className,
}: ModelFoldersControlProps) {
  const queryClient = useQueryClient();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();
  const radioName = useId();
  const [browserOpen, setBrowserOpen] = useState(false);
  const [busyPath, setBusyPath] = useState<string | null>(null);
  const compact = mode === "compact";

  const { data, isPending, isError, refetch } = useQuery({
    queryKey: ["model-storage"],
    queryFn: api.getModelStorage,
    staleTime: 10_000,
  });

  const { data: caps } = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.getCapabilities,
    staleTime: 60_000,
  });

  const localMachine = Boolean(caps?.local_machine);
  const folders = data?.folders ?? [];

  const refreshFolders = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["model-storage"] }),
      queryClient.invalidateQueries({ queryKey: ["models-catalog"] }),
      queryClient.invalidateQueries({ queryKey: ["settings"] }),
    ]);
  };

  const handleAdd = async (path: string) => {
    if (!path.trim()) return;
    setBusyPath(path);
    try {
      await api.addModelStorageFolder(path);
      await refreshFolders();
      success("Storage folder added.");
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : "Could not add that storage folder.",
      );
    } finally {
      setBusyPath(null);
    }
  };

  const handleSetActive = async (folder: ModelStorageFolder) => {
    if (folder.is_active) return;
    setBusyPath(folder.path);
    try {
      await api.setActiveModelStorageFolder(folder.path);
      await refreshFolders();
      success("New installs will use this folder.");
    } catch (err) {
      toastError(
        err instanceof Error
          ? err.message
          : "Could not set the default storage folder.",
      );
    } finally {
      setBusyPath(null);
    }
  };

  const handleRemove = async (folder: ModelStorageFolder) => {
    const ok = await confirm({
      title: "Remove this folder from the list?",
      description:
        "Installed models in this folder stay on disk. Nothing is deleted, they simply stop being managed from Abogen until you add the folder again.",
      confirmLabel: "Remove from List",
      destructive: true,
    });
    if (!ok) return;
    setBusyPath(folder.path);
    try {
      await api.removeModelStorageFolder(folder.path);
      await refreshFolders();
      success("Folder removed from the list.");
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : "Could not remove that folder.",
      );
    } finally {
      setBusyPath(null);
    }
  };

  const handleOpen = async (folder: ModelStorageFolder) => {
    try {
      await api.openPath(folder.path);
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : "Could not open that folder.",
      );
    }
  };

  return (
    <div className={cn("space-y-2", className)}>
      {isPending ? (
        <p className="flex items-center gap-1.5 text-[11px] text-[var(--c-ink-3)]">
          <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
          Loading model folders...
        </p>
      ) : isError ? (
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--c-ink-3)]">
          <span>Could not load the model folders.</span>
          <Button size="sm" variant="ghost" className="h-7" onClick={() => void refetch()}>
            Retry
          </Button>
        </div>
      ) : folders.length === 0 ? (
        <p className="text-[11px] leading-relaxed text-[var(--c-ink-3)]">
          No model folders configured yet. Add one to choose where model
          weights and engine runtimes are stored.
        </p>
      ) : (
        <div
          className={cn(
            compact
              ? "space-y-2"
              : "divide-y divide-[var(--c-border)] rounded-lg border border-[var(--c-border)]",
          )}
        >
          {folders.map((folder) => {
            const busy = busyPath === folder.path;
            return (
              <div
                key={folder.path}
                className={cn(
                  "min-w-0",
                  compact
                    ? "space-y-1.5 rounded-md border border-[var(--c-border)] p-2.5"
                    : "flex flex-col gap-2 p-3 sm:flex-row sm:items-start sm:justify-between",
                )}
              >
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span
                      className="min-w-0 break-all font-mono text-[11px] font-medium text-[var(--c-ink)]"
                      title={folder.path}
                    >
                      {folder.path}
                    </span>
                    {folder.is_active && (
                      <span className="text-[10.5px] font-medium text-[var(--c-accent)]">
                        Active
                      </span>
                    )}
                    {!folder.available && (
                      <Badge tone="warning">Drive unavailable</Badge>
                    )}
                  </div>

                  {!folder.available && (
                    <p className="text-[10.5px] leading-relaxed text-[var(--c-warning)]">
                      {folder.error ||
                        "This drive is not connected. Reconnect it, or choose another folder for new installs."}
                    </p>
                  )}
                  {folder.available && !folder.writable && (
                    <p className="text-[10.5px] leading-relaxed text-[var(--c-warning)]">
                      This folder is read only. New installs need a writable
                      folder.
                    </p>
                  )}
                  {folder.warning && (
                    <p className="flex items-start gap-1.5 text-[10.5px] leading-relaxed text-[var(--c-warning)]">
                      <AlertTriangle
                        className="mt-0.5 h-3 w-3 shrink-0"
                        aria-hidden="true"
                      />
                      <span>{folder.warning}</span>
                    </p>
                  )}

                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                    {folder.used_label && <span>{folder.used_label} used</span>}
                    {folder.free_label && <span>{folder.free_label} free</span>}
                    {folder.model_count > 0 && (
                      <span>
                        {folder.model_count}{" "}
                        {folder.model_count === 1 ? "model" : "models"}
                      </span>
                    )}
                  </div>

                  <label
                    className={cn(
                      "flex w-fit items-center gap-1.5 text-[10.5px]",
                      folder.available && folder.writable
                        ? "cursor-pointer text-[var(--c-ink-2)]"
                        : "cursor-not-allowed text-[var(--c-ink-3)]",
                    )}
                  >
                    <input
                      type="radio"
                      name={radioName}
                      checked={folder.is_active}
                      disabled={busy || !folder.available || !folder.writable}
                      onChange={() => void handleSetActive(folder)}
                      className="h-3.5 w-3.5 cursor-pointer accent-[var(--c-accent)] ds-focus disabled:cursor-not-allowed"
                    />
                    Default for new installs
                  </label>
                </div>

                <div className="flex shrink-0 flex-wrap items-center gap-1">
                  {localMachine && (
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7"
                      disabled={!folder.available}
                      onClick={() => void handleOpen(folder)}
                    >
                      <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
                      Open folder
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-7 hover:text-[var(--c-danger)]"
                    disabled={busy}
                    aria-label={`Remove ${folder.path} from the list`}
                    title="Remove from list (files stay on disk)"
                    onClick={() => void handleRemove(folder)}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    Remove from list
                  </Button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      <div
        className={cn(
          "flex flex-wrap items-center gap-2",
          !compact && "border-t border-[var(--c-border)] pt-3",
        )}
      >
        <Button
          size="sm"
          variant="secondary"
          className={compact ? "h-8" : undefined}
          disabled={busyPath !== null}
          onClick={() => setBrowserOpen(true)}
        >
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          Add folder
        </Button>
        {!compact && (
          <p className="min-w-0 flex-1 text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
            The folder is checked before it is added. Removing a folder from
            this list never deletes model files on disk.
          </p>
        )}
      </div>

      <FileBrowserModal
        open={browserOpen}
        mode="folder"
        title="Add Model Storage Folder"
        onClose={() => setBrowserOpen(false)}
        onSelect={(path) => {
          setBrowserOpen(false);
          void handleAdd(path);
        }}
      />
    </div>
  );
}
