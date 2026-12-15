import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  FolderOpen,
  Loader2,
  Lock,
} from "lucide-react";
import { api } from "../../api/client";
import { useToast } from "../../lib/toast";
import { FileBrowserModal } from "../FileBrowserModal";
import { Badge, Button, cn } from "../ui";

export interface ModelFoldersControlProps {
  /**
   * ``compact`` fits the Models storage popover (no outer card, tighter
   * rows); ``full`` is the Settings > Library & Integrations layout.
   */
  mode?: "compact" | "full";
  className?: string;
}

/** Shown while any model or engine runtime is installed in the folder. */
const LOCKED_NOTICE =
  "Locked while models are installed. Remove all installed models to change this folder.";

/**
 * Single model storage folder control.
 *
 * Abogen stores every model weight and engine runtime in one folder. The
 * folder is chosen once, before the first model is installed, and is locked
 * afterwards: while anything is installed, the only way to change it is to
 * remove every installed model first. Choose and change both go through the
 * in-app browser and are validated by the backend.
 *
 * Used by the Models page storage popover and by Settings > Library &
 * Integrations, so both surfaces always show the same folder.
 */
export function ModelFoldersControl({
  mode = "compact",
  className,
}: ModelFoldersControlProps) {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const [browserOpen, setBrowserOpen] = useState(false);
  const [busy, setBusy] = useState(false);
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
  const folder = data?.folder ?? null;
  const folderPath =
    folder?.path ||
    data?.active_model_folder ||
    data?.models_dir ||
    "";
  const freeLabel = folder?.free_label || data?.disk_free_label || "";
  const installedCount =
    data?.installed_model_count ?? folder?.model_count ?? 0;
  const locked = Boolean(data?.locked);
  const configured = Boolean(data?.model_storage_configured);
  const canOpen =
    localMachine && Boolean(folderPath) && folder?.available !== false;

  const refreshStorage = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["model-storage"] }),
      queryClient.invalidateQueries({ queryKey: ["models-catalog"] }),
      queryClient.invalidateQueries({ queryKey: ["settings"] }),
    ]);
  };

  const handleChoose = async (path: string) => {
    if (!path.trim()) return;
    setBusy(true);
    try {
      await api.setActiveModelStorageFolder(path);
      await refreshStorage();
      success("Models will be stored in this folder.");
    } catch (err) {
      toastError(
        err instanceof Error
          ? err.message
          : "Could not use that folder for models.",
      );
    } finally {
      setBusy(false);
    }
  };

  const handleOpen = async () => {
    if (!folderPath) return;
    try {
      await api.openPath(folderPath);
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : "Could not open that folder.",
      );
    }
  };

  return (
    <div className={cn("space-y-2", className)}>
      {isPending ? (
        <p
          role="status"
          aria-live="polite"
          className="flex items-center gap-1.5 text-[11px] text-[var(--c-ink-3)]"
        >
          <Loader2
            className="h-3 w-3 animate-spin motion-reduce:animate-none"
            aria-hidden="true"
          />
          Loading model folder...
        </p>
      ) : isError ? (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--c-ink-3)]"
        >
          <span>Could not load the model folder.</span>
          <Button
            size="sm"
            variant="ghost"
            className="min-h-[44px] sm:min-h-0"
            onClick={() => void refetch()}
          >
            Retry
          </Button>
        </div>
      ) : (
        <div
          className={cn(
            "min-w-0 space-y-1.5",
            !compact && "rounded-lg border border-[var(--c-border)] p-3",
          )}
        >
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span
              className="min-w-0 break-all font-mono text-[11px] font-medium text-[var(--c-ink)]"
              title={folderPath}
            >
              {folderPath || "No models folder chosen yet"}
            </span>
            {locked && (
              <Badge tone="neutral">
                <Lock className="mr-1 h-3 w-3" aria-hidden="true" />
                Locked
              </Badge>
            )}
            {folder?.available === false && (
              <Badge tone="warning">Drive unavailable</Badge>
            )}
          </div>

          {folder?.available === false && (
            <p className="text-[10.5px] leading-relaxed text-[var(--c-warning)]">
              {folder.error ||
                "This drive is not connected. Reconnect it to use the installed models."}
            </p>
          )}
          {folder?.available === true && !folder.writable && (
            <p className="text-[10.5px] leading-relaxed text-[var(--c-warning)]">
              This folder is read only. Model installs need a writable folder.
            </p>
          )}
          {folder?.warning && (
            <p className="flex items-start gap-1.5 text-[10.5px] leading-relaxed text-[var(--c-warning)]">
              <AlertTriangle
                className="mt-0.5 h-3 w-3 shrink-0"
                aria-hidden="true"
              />
              <span>{folder.warning}</span>
            </p>
          )}

          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
            {freeLabel && <span>{freeLabel} free</span>}
            {installedCount > 0 && (
              <span>
                {installedCount}{" "}
                {installedCount === 1 ? "model installed" : "models installed"}
              </span>
            )}
          </div>

          {locked && (
            <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
              {data?.lock_reason || LOCKED_NOTICE}
            </p>
          )}

          <div className="flex flex-wrap items-center gap-1">
            {canOpen && (
              <Button
                size="sm"
                variant="ghost"
                className="min-h-[44px] sm:min-h-0"
                onClick={() => void handleOpen()}
              >
                <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
                Open folder
              </Button>
            )}
            {!locked && (
              <Button
                size="sm"
                variant="secondary"
                className="min-h-[44px] sm:min-h-0"
                disabled={busy}
                onClick={() => setBrowserOpen(true)}
              >
                {configured ? "Change folder" : "Choose folder"}
              </Button>
            )}
          </div>
        </div>
      )}

      <FileBrowserModal
        open={browserOpen}
        mode="folder"
        title="Choose Model Storage Folder"
        onClose={() => setBrowserOpen(false)}
        onSelect={(path) => {
          setBrowserOpen(false);
          void handleChoose(path);
        }}
      />
    </div>
  );
}
