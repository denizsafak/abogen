import { useEffect, useState } from "react";
import { ArrowUp, FileText, Folder, Home } from "lucide-react";
import { api, type FsListResponse } from "../api/client";
import { Button, Modal } from "./ui";

interface FileBrowserModalProps {
  open: boolean;
  mode: "file" | "folder";
  onClose: () => void;
  onSelect: (path: string) => void;
  acceptExtensions?: string[];
}

export function FileBrowserModal({
  open,
  mode,
  onClose,
  onSelect,
  acceptExtensions,
}: FileBrowserModalProps) {
  const [roots, setRoots] = useState<string[]>([]);
  const [listing, setListing] = useState<FsListResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const loadPath = async (target?: string) => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.listFs(target);
      setListing(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to browse directory");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!open) return;
    api
      .listFsRoots()
      .then((res) => setRoots(res.roots))
      .catch(() => setRoots([]));
    void loadPath();
  }, [open]);

  const isAllowedFile = (name: string) => {
    if (!acceptExtensions || acceptExtensions.length === 0) return true;
    const lower = name.toLowerCase();
    return acceptExtensions.some((ext) => lower.endsWith(ext.toLowerCase()));
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={mode === "folder" ? "Choose Output Folder" : "Choose Input File"}
      maxWidth="max-w-2xl"
    >
      <div className="space-y-3">
        {roots.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {roots.map((root) => (
              <Button key={root} size="sm" variant="secondary" onClick={() => void loadPath(root)}>
                <Home className="h-3.5 w-3.5" />
                <span className="max-w-44 truncate">{root}</span>
              </Button>
            ))}
          </div>
        )}

        <div className="flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface-elevated)] px-3 py-1.5 text-xs">
          <Button
            size="sm"
            variant="ghost"
            disabled={!listing?.parent || loading}
            onClick={() => listing?.parent && void loadPath(listing.parent)}
          >
            <ArrowUp className="h-3.5 w-3.5" />
            Up
          </Button>
          <span className="truncate font-mono text-[var(--text-muted)]">
            {listing?.path ?? "Loading..."}
          </span>
        </div>

        {error && (
          <div className="rounded-lg bg-red-500/10 px-3 py-2 text-xs text-red-500">{error}</div>
        )}

        <div className="max-h-80 overflow-y-auto rounded-lg border border-[var(--border)] divide-y divide-[var(--border)]">
          {loading && !listing ? (
            <div className="p-6 text-center text-xs text-[var(--text-muted)]">Loading...</div>
          ) : listing && listing.entries.length === 0 ? (
            <div className="p-6 text-center text-xs text-[var(--text-muted)]">
              Empty directory
            </div>
          ) : (
            listing?.entries.map((entry) => {
              const selectable = entry.is_dir || (mode === "file" && isAllowedFile(entry.name));
              return (
                <button
                  key={entry.path}
                  type="button"
                  disabled={!selectable}
                  onClick={() => {
                    if (entry.is_dir) {
                      void loadPath(entry.path);
                    } else if (mode === "file") {
                      onSelect(entry.path);
                      onClose();
                    }
                  }}
                  className="flex w-full items-center justify-between px-3 py-2 text-left text-sm hover:bg-[var(--surface-elevated)] disabled:opacity-40 cursor-pointer"
                >
                  <span className="flex items-center gap-2 truncate">
                    {entry.is_dir ? (
                      <Folder className="h-4 w-4 shrink-0 text-[var(--accent)]" />
                    ) : (
                      <FileText className="h-4 w-4 shrink-0 text-[var(--text-muted)]" />
                    )}
                    <span className="truncate">{entry.name}</span>
                  </span>
                  {entry.size != null && (
                    <span className="ml-2 shrink-0 text-xs text-[var(--text-muted)]">
                      {(entry.size / 1024).toFixed(0)} KB
                    </span>
                  )}
                </button>
              );
            })
          )}
        </div>

        <div className="flex justify-end gap-2 pt-1">
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          {mode === "folder" && listing?.path && (
            <Button
              variant="primary"
              onClick={() => {
                onSelect(listing.path);
                onClose();
              }}
            >
              Select This Folder
            </Button>
          )}
        </div>
      </div>
    </Modal>
  );
}
