import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowUp,
  Check,
  ChevronRight,
  Edit3,
  FileText,
  Folder,
  FolderPlus,
  HardDrive,
  Search,
} from "lucide-react";
import { api } from "../api/client";
import { useToast } from "../lib/toast";
import { Button, Modal, cn } from "./ui";

export interface FileBrowserModalProps {
  open: boolean;
  mode?: "file" | "folder";
  acceptExtensions?: string[];
  initialPath?: string;
  title?: string;
  onSelect: (path: string) => void;
  onClose: () => void;
}

function splitPathSegments(fullPath: string): { label: string; path: string }[] {
  if (!fullPath) return [];
  const isWinDrive = /^[a-zA-Z]:/.test(fullPath);
  if (fullPath.startsWith("/")) {
    const parts = fullPath.split("/").filter(Boolean);
    const out: { label: string; path: string }[] = [{ label: "/", path: "/" }];
    let acc = "";
    for (const part of parts) {
      acc += `/${part}`;
      out.push({ label: part, path: acc });
    }
    return out;
  }
  const sep = fullPath.includes("\\") ? "\\" : "/";
  const parts = fullPath.split(/[\\/]/).filter(Boolean);
  const out: { label: string; path: string }[] = [];
  parts.forEach((part, idx) => {
    const joined = parts.slice(0, idx + 1).join(sep);
    const resolved = isWinDrive && idx === 0 ? `${part}${sep}` : joined;
    out.push({ label: part, path: resolved });
  });
  return out;
}

/**
 * Clean interactive server-side file and folder selector modal with
 * clickable breadcrumb navigation, quick roots, inline folder creation,
 * search filtering, and full keyboard/mouse navigation.
 */
export function FileBrowserModal({
  open,
  mode = "file",
  acceptExtensions,
  initialPath,
  title,
  onSelect,
  onClose,
}: FileBrowserModalProps) {
  const queryClient = useQueryClient();
  const { error: toastError } = useToast();

  const [currentPath, setCurrentPath] = useState<string | undefined>(initialPath);
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [highlightedIdx, setHighlightedIdx] = useState<number>(-1);
  const [filterText, setFilterText] = useState("");
  const [editingPath, setEditingPath] = useState(false);
  const [pathDraft, setPathDraft] = useState("");
  const [creatingFolder, setCreatingFolder] = useState(false);
  const [newFolderName, setNewFolderName] = useState("");
  const [mkdirBusy, setMkdirBusy] = useState(false);
  const listRef = useRef<HTMLDivElement | null>(null);

  const { data: rootsData } = useQuery({
    queryKey: ["fs-roots"],
    queryFn: api.listFsRoots,
    enabled: open,
  });

  const {
    data: listing,
    isLoading,
    error,
  } = useQuery({
    queryKey: ["fs-list", currentPath ?? "home"],
    queryFn: () => api.listFs(currentPath),
    enabled: open,
  });

  useEffect(() => {
    if (!open) {
      setCreatingFolder(false);
      setNewFolderName("");
      setEditingPath(false);
      setFilterText("");
      setHighlightedIdx(-1);
    }
  }, [open]);

  useEffect(() => {
    if (listing?.path) {
      setPathDraft(listing.path);
    }
  }, [listing?.path]);

  const rawEntries = listing?.entries ?? [];

  const entries = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    return rawEntries.filter((entry) => {
      if (!entry.is_dir) {
        if (mode === "folder") return false;
        if (acceptExtensions?.length) {
          const lower = entry.name.toLowerCase();
          if (!acceptExtensions.some((ext) => lower.endsWith(ext.toLowerCase()))) {
            return false;
          }
        }
      }
      if (!q) return true;
      return entry.name.toLowerCase().includes(q);
    });
  }, [rawEntries, filterText, mode, acceptExtensions]);

  useEffect(() => {
    setHighlightedIdx(entries.length > 0 ? 0 : -1);
  }, [listing?.path, filterText, entries.length]);

  const navigateTo = (targetPath: string | undefined) => {
    setCurrentPath(targetPath);
    setSelectedFile(null);
    setFilterText("");
    setEditingPath(false);
  };

  const handleCreateFolder = async () => {
    const name = newFolderName.trim();
    const base = listing?.path;
    if (!name || !base) return;
    setMkdirBusy(true);
    try {
      const created = await api.mkdirFs(base, name);
      setCreatingFolder(false);
      setNewFolderName("");
      await queryClient.invalidateQueries({ queryKey: ["fs-list"] });
      navigateTo(created.path);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not create folder.");
    } finally {
      setMkdirBusy(false);
    }
  };

  const handleListKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (creatingFolder || editingPath) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (entries.length === 0) return;
      setHighlightedIdx((prev) => Math.min(entries.length - 1, prev + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (entries.length === 0) return;
      setHighlightedIdx((prev) => Math.max(0, prev - 1));
    } else if (e.key === "Backspace" && listing?.parent) {
      e.preventDefault();
      navigateTo(listing.parent);
    } else if (e.key === "Enter" && highlightedIdx >= 0 && entries[highlightedIdx]) {
      e.preventDefault();
      const target = entries[highlightedIdx];
      if (target.is_dir) {
        navigateTo(target.path);
      } else {
        onSelect(target.path);
        onClose();
      }
    }
  };

  const breadcrumbs = useMemo(
    () => splitPathSegments(listing?.path ?? ""),
    [listing?.path],
  );

  const modalTitle =
    title || (mode === "folder" ? "Choose Folder" : "Browse Files");

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={modalTitle}
      maxWidth="max-w-2xl"
    >
      <div className="space-y-3">
        {/* Quick Roots Row */}
        {rootsData?.roots && rootsData.roots.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            {rootsData.roots.map((root) => {
              const active = listing?.path === root;
              const label =
                root === "/"
                  ? "/"
                  : root.split(/[\\/]/).filter(Boolean).pop() || root;
              return (
                <button
                  key={root}
                  type="button"
                  onClick={() => navigateTo(root)}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition cursor-pointer",
                    active
                      ? "border-[var(--c-accent)] bg-[var(--c-accent-soft)] text-[var(--c-accent)]"
                      : "border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink-2)] hover:border-[var(--c-border-strong)] hover:text-[var(--c-ink)]",
                  )}
                >
                  <HardDrive className="h-3 w-3 opacity-75" />
                  {label}
                </button>
              );
            })}
          </div>
        )}

        {/* Breadcrumb / Direct Path Bar */}
        <div className="flex items-center gap-1.5 rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/60 px-2.5 py-1.5">
          {listing?.parent && (
            <button
              type="button"
              onClick={() => navigateTo(listing.parent ?? undefined)}
              title="Up one folder"
              aria-label="Up one folder"
              className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
            >
              <ArrowUp className="h-3.5 w-3.5" />
            </button>
          )}

          {editingPath ? (
            <form
              className="flex flex-1 items-center gap-1.5"
              onSubmit={(e) => {
                e.preventDefault();
                if (pathDraft.trim()) navigateTo(pathDraft.trim());
              }}
            >
              <input
                autoFocus
                type="text"
                value={pathDraft}
                onChange={(e) => setPathDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Escape") setEditingPath(false);
                }}
                className="h-7 flex-1 rounded-md border border-[var(--c-accent)] bg-[var(--c-surface)] px-2 font-mono text-xs text-[var(--c-ink)] focus:outline-none"
              />
              <Button type="submit" size="sm" variant="primary" className="h-7 px-2.5 text-xs">
                Go
              </Button>
            </form>
          ) : (
            <div className="flex min-w-0 flex-1 items-center justify-between gap-2">
              <div className="flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto text-xs">
                {breadcrumbs.length === 0 ? (
                  <span className="truncate font-mono text-[var(--c-ink-3)]">
                    Loading...
                  </span>
                ) : (
                  breadcrumbs.map((seg, i) => (
                    <span key={seg.path} className="inline-flex shrink-0 items-center">
                      {i > 0 && (
                        <ChevronRight className="mx-0.5 h-3 w-3 text-[var(--c-ink-3)]" />
                      )}
                      <button
                        type="button"
                        onClick={() => navigateTo(seg.path)}
                        className={cn(
                          "rounded px-1.5 py-0.5 transition cursor-pointer",
                          i === breadcrumbs.length - 1
                            ? "font-medium text-[var(--c-ink)]"
                            : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
                        )}
                      >
                        {seg.label}
                      </button>
                    </span>
                  ))
                )}
              </div>
              <button
                type="button"
                onClick={() => setEditingPath(true)}
                title="Type a path"
                aria-label="Edit path"
                className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
              >
                <Edit3 className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </div>

        {/* Search & New Folder Toolbar */}
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative flex-1 min-w-[180px]">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--c-ink-3)]" />
            <input
              type="text"
              value={filterText}
              onChange={(e) => setFilterText(e.target.value)}
              placeholder="Filter items in this folder..."
              className="h-8 w-full rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] pl-8 pr-3 text-xs text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)] focus:border-[var(--c-accent)] focus:outline-none"
            />
          </div>

          {mode === "folder" && listing?.path && (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => setCreatingFolder((v) => !v)}
            >
              <FolderPlus className="h-3.5 w-3.5" />
              New Folder
            </Button>
          )}
        </div>

        {creatingFolder && (
          <form
            className="flex items-center gap-2 rounded-lg border border-[var(--c-border)] bg-[var(--c-elevated)]/40 p-2"
            onSubmit={(e) => {
              e.preventDefault();
              void handleCreateFolder();
            }}
          >
            <input
              autoFocus
              type="text"
              value={newFolderName}
              onChange={(e) => setNewFolderName(e.target.value)}
              placeholder="Folder name..."
              className="h-8 flex-1 rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 text-xs text-[var(--c-ink)] focus:border-[var(--c-accent)] focus:outline-none"
            />
            <Button
              type="submit"
              size="sm"
              variant="primary"
              disabled={mkdirBusy || !newFolderName.trim()}
            >
              {mkdirBusy ? "Creating..." : "Create"}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => {
                setCreatingFolder(false);
                setNewFolderName("");
              }}
            >
              Cancel
            </Button>
          </form>
        )}

        {/* Directory Listing */}
        <div
          ref={listRef}
          tabIndex={0}
          onKeyDown={handleListKeyDown}
          className="h-72 overflow-y-auto divide-y divide-[var(--c-border)] rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] focus:outline-none"
        >
          {isLoading ? (
            <div className="p-6 text-center text-xs text-[var(--c-ink-3)]">
              Loading directory...
            </div>
          ) : error ? (
            <div className="p-6 text-center text-xs text-red-500">
              {error instanceof Error ? error.message : "Failed to list directory"}
            </div>
          ) : entries.length === 0 ? (
            <div className="p-8 text-center text-xs text-[var(--c-ink-3)]">
              {filterText
                ? "No matching items in this folder."
                : mode === "folder"
                  ? "No subfolders here. You can select this folder below."
                  : "No matching files in this folder."}
            </div>
          ) : (
            entries.map((entry, idx) => {
              const selected = !entry.is_dir && selectedFile === entry.path;
              const focused = idx === highlightedIdx;
              return (
                <button
                  key={entry.path}
                  type="button"
                  onClick={() => {
                    setHighlightedIdx(idx);
                    if (entry.is_dir) {
                      navigateTo(entry.path);
                    } else {
                      setSelectedFile(entry.path);
                    }
                  }}
                  onDoubleClick={() => {
                    if (!entry.is_dir) {
                      onSelect(entry.path);
                      onClose();
                    }
                  }}
                  className={cn(
                    "flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-xs transition cursor-pointer",
                    selected
                      ? "bg-[var(--c-accent-soft)] text-[var(--c-accent)] font-medium"
                      : focused
                        ? "bg-[var(--c-hover)] text-[var(--c-ink)]"
                        : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
                  )}
                >
                  <div className="flex min-w-0 items-center gap-2.5">
                    {entry.is_dir ? (
                      <Folder className="h-4 w-4 shrink-0 text-[var(--c-accent)]" />
                    ) : (
                      <FileText className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" />
                    )}
                    <span className="truncate">{entry.name}</span>
                  </div>
                  {selected && <Check className="h-3.5 w-3.5 shrink-0" />}
                </button>
              );
            })
          )}
        </div>

        {/* Selected / Current Path Footer */}
        <div className="flex items-center justify-between gap-3 pt-1">
          <p className="min-w-0 flex-1 truncate font-mono text-[11px] text-[var(--c-ink-3)]">
            {mode === "folder"
              ? listing?.path || ""
              : selectedFile || listing?.path || ""}
          </p>
          <div className="flex shrink-0 items-center gap-2">
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            {mode === "folder" ? (
              <Button
                variant="primary"
                disabled={!listing?.path}
                onClick={() => {
                  if (listing?.path) {
                    onSelect(listing.path);
                    onClose();
                  }
                }}
              >
                <Check className="h-3.5 w-3.5" />
                Select Folder
              </Button>
            ) : (
              <Button
                variant="primary"
                disabled={!selectedFile}
                onClick={() => {
                  if (selectedFile) {
                    onSelect(selectedFile);
                    onClose();
                  }
                }}
              >
                Open File
              </Button>
            )}
          </div>
        </div>
      </div>
    </Modal>
  );
}
