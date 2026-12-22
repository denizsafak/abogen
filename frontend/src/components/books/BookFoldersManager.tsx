import { useId, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { FolderOpen, FolderPlus, Loader2, Trash2 } from "lucide-react";
import { api, type BookFolderInfo } from "../../api/client";
import { STRINGS } from "../../i18n/strings";
import { invalidateLibrary } from "../../lib/queryInvalidation";
import { useToast } from "../../lib/toast";
import { FolderPicker } from "../FolderPicker";
import { Alert, Button, IconButton, LoadingState, useDialog } from "../ui";

export interface BookFoldersManagerProps {
  folders: BookFolderInfo[];
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  onFolderRemoved?: (path: string) => void;
  className?: string;
}

/**
 * Manage the Main Book Folders linked to the Library: add a folder through
 * the in-app picker and remove one after confirmation. Shared folder state
 * and folder list rendering live here so the Library modal and the settings
 * category can use one behaviour and one error/toast pattern.
 */
export function BookFoldersManager({
  folders,
  loading = false,
  error = null,
  onRetry,
  onFolderRemoved,
  className,
}: BookFoldersManagerProps) {
  const queryClient = useQueryClient();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();
  const rawId = useId();
  const pickerLabelId = `book-folder-picker-${rawId.replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const [newFolderPath, setNewFolderPath] = useState("");
  const [adding, setAdding] = useState(false);
  const [creatingDefault, setCreatingDefault] = useState(false);
  const [removingPath, setRemovingPath] = useState<string | null>(null);
  const [actionError, setActionError] = useState<{
    title: string;
    message: string;
  } | null>(null);

  const handleAddFolder = async (path: string) => {
    const cleanPath = path.trim();
    if (!cleanPath || adding) return;
    setAdding(true);
    setActionError(null);
    try {
      await api.addBookFolder(cleanPath);
      setNewFolderPath("");
      await invalidateLibrary(queryClient);
      success("Book folder added to Library.");
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to add folder";
      setActionError({ title: "Could not add folder", message });
      toastError(message);
    } finally {
      setAdding(false);
    }
  };

  const handleCreateDefaultFolder = async () => {
    if (creatingDefault || adding) return;
    setCreatingDefault(true);
    setActionError(null);
    try {
      await api.createDefaultLibraryFolder();
      await invalidateLibrary(queryClient);
      success("Created and linked your default Library folder.");
    } catch (err) {
      const message =
        err instanceof Error ? err.message : "Failed to create Library folder";
      setActionError({ title: "Could not create folder", message });
      toastError(message);
    } finally {
      setCreatingDefault(false);
    }
  };

  const handleRemoveFolder = async (folder: BookFolderInfo) => {
    if (removingPath) return;
    const confirmed = await confirm({
      title: `Remove "${folder.name}"?`,
      description:
        "Books in this folder will no longer appear in your Library. Files on disk are not deleted.",
      confirmLabel: "Remove Folder",
      destructive: true,
    });
    if (!confirmed) return;
    setRemovingPath(folder.path);
    setActionError(null);
    try {
      await api.removeBookFolder(folder.path);
      await invalidateLibrary(queryClient);
      onFolderRemoved?.(folder.path);
      success("Book folder removed from Library.");
    } catch (err) {
      const message =
        err instanceof Error ? err.message : "Failed to remove folder";
      setActionError({ title: "Could not remove folder", message });
      toastError(message);
    } finally {
      setRemovingPath(null);
    }
  };

  return (
    <div className={className ?? "space-y-4"}>
      <div className="space-y-2">
        <div
          id={pickerLabelId}
          className="text-xs font-medium text-[var(--c-ink-2)]"
        >
          Add a Book Folder
        </div>
        <div role="group" aria-labelledby={pickerLabelId}>
          <FolderPicker
            value={newFolderPath}
            onChange={(path) => {
              if (adding) return;
              setNewFolderPath(path);
              if (path) void handleAddFolder(path);
            }}
            placeholder="Choose a folder with books or audiobooks..."
            buttonLabel={adding ? "Adding..." : STRINGS.library.addFolder}
            modalTitle="Choose Book Folder"
          />
        </div>
      </div>

      {actionError && (
        <Alert tone="danger" title={actionError.title}>
          {actionError.message}
        </Alert>
      )}

      {error && (
        <Alert
          tone="danger"
          title="Could not load book folders"
          action={
            onRetry ? (
              <Button size="sm" variant="secondary" onClick={onRetry}>
                Retry
              </Button>
            ) : undefined
          }
        >
          <p>{error}</p>
        </Alert>
      )}

      {loading ? (
        <LoadingState label="Loading book folders..." className="py-6" />
      ) : error && folders.length === 0 ? null : folders.length === 0 ? (
        <div className="space-y-3 border-y border-[var(--c-border)] py-6 text-center">
          <p className="text-xs text-[var(--c-ink-3)]">
            No book folders selected yet.
          </p>
          <Button
            size="sm"
            variant="secondary"
            disabled={creatingDefault}
            aria-busy={creatingDefault || undefined}
            onClick={() => void handleCreateDefaultFolder()}
          >
            {creatingDefault ? (
              <Loader2
                className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                aria-hidden="true"
              />
            ) : (
              <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {STRINGS.library.createDefaultLibrary}
          </Button>
        </div>
      ) : (
        <ul
          aria-label="Main book folders"
          className="divide-y divide-[var(--c-border)] border-y border-[var(--c-border)]"
        >
          {folders.map((folder) => {
            const unavailable = !folder.exists || folder.readable === false;
            const busy = removingPath === folder.path;
            return (
              <li
                key={folder.path}
                className="flex items-center justify-between gap-3 py-3 text-xs"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <FolderOpen
                      className="h-4 w-4 shrink-0 text-[var(--c-accent)]"
                      aria-hidden="true"
                    />
                    <span className="truncate font-medium text-[var(--c-ink)]">
                      {folder.name}
                    </span>
                    {unavailable && (
                      <span className="text-[11px] text-[var(--c-warning)]">
                        ({folder.error || "Unavailable"})
                      </span>
                    )}
                  </div>
                  <div className="mt-0.5 truncate font-mono text-[11px] text-[var(--c-ink-3)]">
                    {folder.path}
                  </div>
                  <div className="mt-0.5 text-[11px] tabular-nums text-[var(--c-ink-2)]">
                    {folder.book_count} books · {folder.audiobook_count} audiobooks
                    {folder.truncated ? " (showing first 1,500 items)" : ""}
                  </div>
                </div>
                <IconButton
                  disabled={busy || removingPath !== null}
                  aria-busy={busy || undefined}
                  onClick={() => void handleRemoveFolder(folder)}
                  aria-label={`Remove ${folder.name} folder`}
                  title={`Remove ${folder.name} folder`}
                  className="min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
                >
                  {busy ? (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                  ) : (
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                </IconButton>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
