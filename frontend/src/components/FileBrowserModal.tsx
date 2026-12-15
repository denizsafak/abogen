import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowUp,
  Check,
  ChevronRight,
  Edit3,
  FileText,
  Folder,
  FolderOpen,
  FolderPlus,
  HardDrive,
  Loader2,
  Search,
} from "lucide-react";
import { api } from "../api/client";
import { useToast } from "../lib/toast";
import { Button, IconButton, Input, Modal, ModalFooter, ToggleChip, cn } from "./ui";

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

function rootLabel(root: string): string {
  if (root === "/") return "Computer";
  if (/^[a-zA-Z]:[\\/]?$/.test(root)) return `${root.replace(/[\\/]?$/, "")} drive`;
  return root.split(/[\\/]/).filter(Boolean).pop() || root;
}

function baseName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() || path;
}

/**
 * Minimal, familiar file/folder browser (Task C3), built from the shared
 * controls: a Places sidebar for quick jumps, a breadcrumb path bar with
 * up/edit, a filter box, a keyboard-navigable list, and a footer that
 * always shows exactly what will be selected before confirming.
 * Empty, missing and unreadable folders get clear, recoverable states.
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
  const listboxId = `file-browser-listbox-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;

  const { data: rootsData } = useQuery({
    queryKey: ["fs-roots"],
    queryFn: api.listFsRoots,
    enabled: open,
  });

  const {
    data: listing,
    isLoading,
    error,
    refetch,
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
      setSelectedFile(null);
    }
  }, [open]);

  useEffect(() => {
    if (listing?.path) setPathDraft(listing.path);
  }, [listing?.path]);

  const rawEntries = listing?.entries ?? [];

  const entries = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    return rawEntries.filter((entry) => {
      if (!entry.is_dir) {
        if (mode === "folder") return false;
        if (acceptExtensions?.length) {
          const lower = entry.name.toLowerCase();
          if (!acceptExtensions.some((ext) => lower.endsWith(ext.toLowerCase()))) return false;
        }
      }
      if (!q) return true;
      return entry.name.toLowerCase().includes(q);
    });
  }, [rawEntries, filterText, mode, acceptExtensions]);

  useEffect(() => {
    setHighlightedIdx(entries.length > 0 ? 0 : -1);
  }, [listing?.path, filterText, entries.length]);

  useEffect(() => {
    if (highlightedIdx < 0) return;
    listRef.current
      ?.querySelector(`[data-file-option-index="${highlightedIdx}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [highlightedIdx]);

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
    } else if (e.key === "Home") {
      e.preventDefault();
      if (entries.length) setHighlightedIdx(0);
    } else if (e.key === "End") {
      e.preventDefault();
      if (entries.length) setHighlightedIdx(entries.length - 1);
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

  const breadcrumbs = useMemo(() => splitPathSegments(listing?.path ?? ""), [listing?.path]);

  const modalTitle = title || (mode === "folder" ? "Choose Folder" : "Browse Files");

  const selectedPath = mode === "folder" ? listing?.path ?? null : selectedFile;
  const confirmDisabled = !selectedPath;
  const confirm = () => {
    if (!selectedPath) return;
    onSelect(selectedPath);
    onClose();
  };

  const footer = (
    <ModalFooter
      start={
        <div className="min-w-0 flex-1">
          <div className="truncate text-xs font-medium text-[var(--c-ink)]">
            {mode === "folder"
              ? selectedPath
                ? `Folder: ${baseName(selectedPath)}`
                : "No folder selected"
              : selectedFile
                ? `File: ${baseName(selectedFile)}`
                : "No file selected"}
          </div>
          <div className="truncate font-mono text-[11px] text-[var(--c-ink-3)]" title={selectedPath ?? undefined}>
            {selectedPath ?? "Open a folder to choose where to look"}
          </div>
        </div>
      }
    >
      <Button variant="ghost" onClick={onClose}>
        Cancel
      </Button>
      <Button variant="primary" disabled={confirmDisabled} onClick={confirm}>
        <Check className="h-3.5 w-3.5" />
        {mode === "folder" ? "Select This Folder" : "Open File"}
      </Button>
    </ModalFooter>
  );

  const emptyMessage = filterText
    ? "No matching items in this folder. Try a different filter."
    : mode === "folder"
      ? "This folder has no subfolders. You can select this folder with the button below."
      : "No matching files in this folder.";

  return (
    <Modal open={open} onClose={onClose} title={modalTitle} maxWidth="max-w-3xl" footer={footer}>
      <div className="flex gap-4">
        {/* Places sidebar: quick jumps to common locations */}
        {rootsData?.roots && rootsData.roots.length > 0 && (
          <nav className="hidden w-44 shrink-0 space-y-1 sm:block" aria-label="Places">
            <div className="px-2 pb-1 text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
              Places
            </div>
            {rootsData.roots.map((root) => {
              const active = listing?.path === root;
              return (
                <button
                  key={root}
                  type="button"
                  onClick={() => navigateTo(root)}
                  title={root}
                  aria-current={active ? "true" : undefined}
                  className={cn(
                    "flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-[13px] transition-colors cursor-pointer ds-focus",
                    active
                      ? "bg-[var(--c-accent-soft)] font-medium text-[var(--c-accent)]"
                      : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
                  )}
                >
                  <HardDrive className="h-3.5 w-3.5 shrink-0 opacity-75" />
                  <span className="truncate">{rootLabel(root)}</span>
                </button>
              );
            })}
            {listing?.parent && (
              <button
                type="button"
                onClick={() => navigateTo(listing.parent ?? undefined)}
                className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-[13px] text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer ds-focus"
              >
                <ArrowUp className="h-3.5 w-3.5 shrink-0 opacity-75" />
                <span className="truncate">Up one level</span>
              </button>
            )}
          </nav>
        )}

        <div className="min-w-0 flex-1 space-y-3">
          {/* Breadcrumb / direct path bar */}
          <div className="corner-outer-md corner-gap-15 flex items-center gap-1.5 rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/60 px-1.5 py-1.5">
            {listing?.parent && (
              <IconButton
                onClick={() => navigateTo(listing.parent ?? undefined)}
                title="Up one folder"
                aria-label="Up one folder"
                className="rounded-sm"
              >
                <ArrowUp className="h-3.5 w-3.5" />
              </IconButton>
            )}

            {editingPath ? (
              <form
                className="flex flex-1 items-center gap-1.5"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (pathDraft.trim()) navigateTo(pathDraft.trim());
                }}
              >
                <Input
                  autoFocus
                  type="text"
                  value={pathDraft}
                  onChange={(e) => setPathDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Escape") {
                      e.preventDefault();
                      e.stopPropagation();
                      setEditingPath(false);
                    }
                  }}
                  aria-label="Folder path"
                  className="flex-1 font-mono text-xs"
                />
                <Button type="submit" variant="primary">
                  Go
                </Button>
              </form>
            ) : (
              <div className="flex min-w-0 flex-1 items-center justify-between gap-2">
                <nav className="flex min-w-0 flex-1 items-center gap-0.5 overflow-x-auto text-[13px]" aria-label="Breadcrumb">
                  {breadcrumbs.length === 0 ? (
                    <span className="truncate text-[var(--c-ink-3)]">
                      {isLoading ? "Loading..." : "Unknown location"}
                    </span>
                  ) : (
                    breadcrumbs.map((seg, i) => (
                      <span key={seg.path} className="inline-flex shrink-0 items-center">
                        {i > 0 && <ChevronRight className="mx-0.5 h-3 w-3 text-[var(--c-ink-3)]" aria-hidden="true" />}
                        <button
                          type="button"
                          onClick={() => navigateTo(seg.path)}
                          aria-current={i === breadcrumbs.length - 1 ? "page" : undefined}
                          className={cn(
                            "rounded-concentric px-1.5 py-1 transition-colors cursor-pointer ds-focus",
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
                </nav>
                <IconButton
                  onClick={() => setEditingPath(true)}
                  title="Type a path"
                  aria-label="Edit path"
                  className="rounded-sm"
                >
                  <Edit3 className="h-3.5 w-3.5" />
                </IconButton>
              </div>
            )}
          </div>

          {/* Mobile places (the sidebar is hidden on small screens) */}
          {rootsData?.roots && rootsData.roots.length > 0 && (
            <div
              role="group"
              aria-label="Quick locations"
              className="flex flex-wrap items-center gap-1.5 sm:hidden"
            >
              {rootsData.roots.map((root) => (
                <ToggleChip
                  key={root}
                  active={listing?.path === root}
                  onClick={() => navigateTo(root)}
                  icon={<HardDrive className="h-3 w-3 opacity-75" />}
                >
                  {rootLabel(root)}
                </ToggleChip>
              ))}
            </div>
          )}

          {/* Filter & new folder */}
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[180px] flex-1">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--c-ink-3)]" />
              <Input
                type="text"
                value={filterText}
                onChange={(e) => setFilterText(e.target.value)}
                placeholder="Filter items in this folder..."
                aria-label="Filter items in this folder"
                className="pl-9"
              />
            </div>
            {mode === "folder" && listing?.path && (
              <Button
                variant="secondary"
                onClick={() => setCreatingFolder((v) => !v)}
                aria-expanded={creatingFolder}
              >
                <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
                New Folder
              </Button>
            )}
          </div>

          {creatingFolder && (
            <form
              className="flex items-center gap-2 rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/40 p-2"
              onSubmit={(e) => {
                e.preventDefault();
                void handleCreateFolder();
              }}
            >
              <Input
                autoFocus
                type="text"
                value={newFolderName}
                onChange={(e) => setNewFolderName(e.target.value)}
                placeholder="Folder name..."
                aria-label="New folder name"
                className="flex-1"
              />
              <Button type="submit" variant="primary" disabled={mkdirBusy || !newFolderName.trim()}>
                {mkdirBusy ? "Creating..." : "Create"}
              </Button>
              <Button
                type="button"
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

          {/* Directory listing */}
          <div className="h-72 overflow-y-auto rounded-md border border-[var(--c-border)] bg-[var(--c-surface)]">
            {isLoading ? (
              <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center text-[13px] text-[var(--c-ink-3)]">
                <Loader2 className="h-5 w-5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                Loading directory...
              </div>
            ) : error ? (
              <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center">
                <AlertTriangle className="h-5 w-5 text-[var(--c-warning)]" aria-hidden="true" />
                <p className="text-[13px] font-medium text-[var(--c-ink)]">
                  This folder cannot be opened
                </p>
                <p className="max-w-sm text-xs text-[var(--c-ink-2)]">
                  {error instanceof Error ? error.message : "Failed to list directory"}
                </p>
                <div className="mt-1 flex gap-2">
                  <Button variant="secondary" onClick={() => void refetch()}>
                    Retry
                  </Button>
                  {listing?.parent && (
                    <Button variant="ghost" onClick={() => navigateTo(listing.parent ?? undefined)}>
                      Go up
                    </Button>
                  )}
                </div>
              </div>
            ) : entries.length === 0 ? (
              <div className="flex h-full flex-col items-center justify-center gap-2 p-8 text-center">
                <FolderOpen className="h-6 w-6 text-[var(--c-ink-3)]" aria-hidden="true" />
                <p className="max-w-sm text-[13px] text-[var(--c-ink-2)]">{emptyMessage}</p>
                {filterText && (
                  <Button variant="secondary" onClick={() => setFilterText("")}>
                    Clear filter
                  </Button>
                )}
              </div>
            ) : (
              <div
                ref={listRef}
                id={listboxId}
                role="listbox"
                aria-label={mode === "folder" ? "Folders" : "Files and folders"}
                aria-activedescendant={
                  highlightedIdx >= 0 ? `${listboxId}-option-${highlightedIdx}` : undefined
                }
                tabIndex={0}
                onKeyDown={handleListKeyDown}
                className="h-full outline-none ds-focus"
              >
                {entries.map((entry, idx) => {
                  const selected = !entry.is_dir && selectedFile === entry.path;
                  const focused = idx === highlightedIdx;
                  return (
                    <div
                      key={entry.path}
                      id={`${listboxId}-option-${idx}`}
                      role="option"
                      aria-selected={selected}
                      data-file-option-index={idx}
                      tabIndex={-1}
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
                        "flex w-full cursor-pointer items-center justify-between gap-3 px-3 py-2.5 text-left text-[13px] transition-colors ds-focus",
                        selected
                          ? "bg-[var(--c-accent-soft)] font-medium text-[var(--c-accent)]"
                          : focused
                            ? "bg-[var(--c-hover)] text-[var(--c-ink)]"
                            : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
                      )}
                    >
                      <span className="flex min-w-0 items-center gap-2.5">
                        <span
                          className={cn(
                            "flex h-7 w-7 shrink-0 items-center justify-center rounded-sm",
                            entry.is_dir
                              ? "bg-[var(--c-accent-soft)] text-[var(--c-accent)]"
                              : "bg-[var(--c-elevated)] text-[var(--c-ink-3)]",
                          )}
                        >
                          {entry.is_dir ? (
                            <Folder className="h-4 w-4" aria-hidden="true" />
                          ) : (
                            <FileText className="h-4 w-4" aria-hidden="true" />
                          )}
                        </span>
                        <span className="truncate">{entry.name}</span>
                      </span>
                      {entry.is_dir ? (
                        <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
                      ) : (
                        selected && <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>
    </Modal>
  );
}
