import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  FolderOpen,
  FolderPlus,
  LayoutGrid,
  List,
  Plus,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { api, type JobDTO } from "../api/client";
import { FolderPicker } from "../components/FolderPicker";
import { BookCard, type BookCardModel } from "../components/books/BookCard";
import { Button, Card, EmptyState, Input, Modal, cn } from "../components/ui";
import { STRINGS } from "../i18n/strings";
import { useBookPlayer } from "../lib/bookPlayer";

type StatusFilter = "all" | "active" | "ready" | "failed";

/**
 * Primary home screen presenting audiobooks as rich book objects with cover art,
 * inline generation progress, status/folder filters, and configurable Book Folders.
 */
export function LibraryPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { loadBook } = useBookPlayer();

  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [folderFilter, setFolderFilter] = useState<string>("all");
  const [search, setSearch] = useState("");
  const [viewMode, setViewMode] = useState<"grid" | "list">("grid");
  const [foldersModalOpen, setFoldersModalOpen] = useState(false);
  const [newFolderPath, setNewFolderPath] = useState("");
  const [folderError, setFolderError] = useState<string | null>(null);
  const [stagingPath, setStagingPath] = useState<string | null>(null);

  const { data: jobsData, isLoading: jobsLoading } = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api.listJobs(),
  });

  const { data: foldersData } = useQuery({
    queryKey: ["book-folders"],
    queryFn: api.listBookFolders,
  });

  const { data: folderBooksData } = useQuery({
    queryKey: ["folder-books", folderFilter],
    queryFn: () =>
      api.listFolderBooks(
        folderFilter !== "all" && folderFilter !== "jobs"
          ? { folder: folderFilter }
          : {}
      ),
    enabled: folderFilter !== "jobs",
  });

  const folders = foldersData?.folders ?? [];
  const jobs = jobsData?.jobs ?? [];
  const folderBooks = folderFilter === "jobs" ? [] : (folderBooksData?.books ?? []);

  const bookModels = useMemo<BookCardModel[]>(() => {
    const items: BookCardModel[] = [];

    if (folderFilter === "all" || folderFilter === "jobs") {
      for (const job of jobs) {
        const meta = job.book_meta;
        const st = job.state.status;
        const title = meta?.title || job.original_filename || "Untitled Book";
        const folderName = meta?.folder_path
          ? meta.folder_path.split(/[\\/]/).filter(Boolean).pop()
          : undefined;
        items.push({
          id: `job:${job.id}`,
          source: "job",
          title,
          author: meta?.author || "",
          coverUrl: `/api/jobs/${encodeURIComponent(job.id)}/cover`,
          status: st,
          progress: job.state.progress,
          currentChapter: job.state.current_chapter,
          etrStr: job.state.etr_str,
          durationSeconds: meta?.duration_seconds,
          chapterCount: meta?.chapter_count,
          voiceLabel: meta?.voice_label || String(job.request.voice || ""),
          folderName,
          createdAt: job.created_at,
          error: job.state.error,
          detailUrl: `/books/${encodeURIComponent(job.id)}`,
          readerUrl: `/books/${encodeURIComponent(job.id)}/reader`,
          hasAudio: Boolean(job.result.audio_path),
          onPlay: job.result.audio_path
            ? () =>
                loadBook({
                  id: `job:${job.id}`,
                  jobId: job.id,
                  title,
                  author: meta?.author || "",
                  coverUrl: `/api/jobs/${encodeURIComponent(job.id)}/cover`,
                  audioUrl: `/api/jobs/${encodeURIComponent(job.id)}/artifacts/audio`,
                })
            : undefined,
          onRetry:
            st === "failed" || st === "cancelled"
              ? async () => {
                  await api.retryJob(job.id);
                  await queryClient.invalidateQueries({ queryKey: ["jobs"] });
                }
              : undefined,
        });
      }
    }

    const jobAudioPaths = new Set(
      jobs.map((j: JobDTO) => j.result.audio_path).filter(Boolean)
    );

    for (const fb of folderBooks) {
      if (jobAudioPaths.has(fb.path)) continue;
      const folderName = fb.folder.split(/[\\/]/).filter(Boolean).pop() || fb.folder;
      const isAudio = fb.kind === "audiobook";
      items.push({
        id: `fs:${fb.path}`,
        source: isAudio ? "folder_audiobook" : "folder_source",
        title: fb.title || fb.name,
        author: fb.author,
        coverUrl: null,
        status: isAudio ? "ready" : "folder_source",
        durationSeconds: fb.duration_seconds,
        chapterCount: fb.chapter_count,
        voiceLabel: fb.extension.toUpperCase(),
        folderName,
        createdAt: fb.modified_at,
        hasAudio: isAudio,
        onPlay: isAudio
          ? () =>
              loadBook({
                id: `fs:${fb.path}`,
                title: fb.title || fb.name,
                author: fb.author,
                audioUrl: `/api/library/folders/audio?path=${encodeURIComponent(fb.path)}`,
              })
          : undefined,
        onStage: !isAudio
          ? async () => {
              setStagingPath(fb.path);
              try {
                const draft = await api.createPathDraft(fb.path);
                navigate(`/new/${encodeURIComponent(draft.id)}`);
              } finally {
                setStagingPath(null);
              }
            }
          : undefined,
      });
    }

    return items;
  }, [jobs, folderBooks, folderFilter, loadBook, navigate, queryClient]);

  const filteredBooks = useMemo(() => {
    const q = search.trim().toLowerCase();
    return bookModels.filter((b) => {
      if (statusFilter === "active") {
        if (!["pending", "running", "paused"].includes(b.status)) return false;
      } else if (statusFilter === "ready") {
        if (!["completed", "ready"].includes(b.status)) return false;
      } else if (statusFilter === "failed") {
        if (!["failed", "cancelled"].includes(b.status)) return false;
      }
      if (!q) return true;
      const hay = `${b.title} ${b.author || ""} ${b.voiceLabel || ""} ${b.folderName || ""}`.toLowerCase();
      return hay.includes(q);
    });
  }, [bookModels, search, statusFilter]);

  const handleAddFolder = async (path: string) => {
    if (!path.trim()) return;
    setFolderError(null);
    try {
      await api.addBookFolder(path);
      setNewFolderPath("");
      await queryClient.invalidateQueries({ queryKey: ["book-folders"] });
      await queryClient.invalidateQueries({ queryKey: ["folder-books"] });
    } catch (err) {
      setFolderError(err instanceof Error ? err.message : "Failed to add folder");
    }
  };

  const handleRemoveFolder = async (path: string) => {
    await api.removeBookFolder(path);
    if (folderFilter === path) setFolderFilter("all");
    await queryClient.invalidateQueries({ queryKey: ["book-folders"] });
    await queryClient.invalidateQueries({ queryKey: ["folder-books"] });
  };

  return (
    <div className="mx-auto max-w-6xl space-y-5 animate-fade-up">
      {/* Header Row */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--c-ink)]">
            {STRINGS.library.title}
          </h1>
          <p className="text-sm text-[var(--c-ink-2)]">{STRINGS.library.subtitle}</p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="secondary"
            onClick={() => setFoldersModalOpen(true)}
          >
            <FolderOpen className="h-3.5 w-3.5" />
            {STRINGS.library.foldersButton}
            {folders.length > 0 && (
              <span className="rounded-full bg-[var(--c-elevated)] px-1.5 py-0.2 text-[10px] font-semibold">
                {folders.length}
              </span>
            )}
          </Button>
          <Link to="/new">
            <Button size="sm" variant="accent">
              <Plus className="h-3.5 w-3.5" />
              {STRINGS.nav.newAudiobook}
            </Button>
          </Link>
        </div>
      </div>

      {/* Search, Status Filters, Folder Filter, View Toggle */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-64 max-w-full">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--c-ink-3)]" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={STRINGS.library.searchPlaceholder}
              aria-label={STRINGS.library.searchPlaceholder}
              className="h-8 rounded-full pl-8 pr-8 text-xs"
            />
            {search && (
              <button
                type="button"
                onClick={() => setSearch("")}
                aria-label="Clear search"
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          <div className="inline-flex rounded-full border border-[var(--c-border)] bg-[var(--c-elevated)]/65 p-0.5">
            {(
              [
                ["all", STRINGS.library.filterAll],
                ["active", STRINGS.library.filterInProgress],
                ["ready", STRINGS.library.filterReady],
                ["failed", STRINGS.library.filterFailed],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setStatusFilter(key)}
                className={cn(
                  "rounded-full px-3 py-1 text-xs font-medium transition-colors cursor-pointer",
                  statusFilter === key
                    ? "bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                    : "text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                )}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="flex items-center gap-2">
          <select
            value={folderFilter}
            onChange={(e) => setFolderFilter(e.target.value)}
            aria-label="Filter by book folder"
            className="h-8 rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-3 text-xs font-medium text-[var(--c-ink)] focus:outline-none"
          >
            <option value="all">{STRINGS.library.allSources}</option>
            <option value="jobs">{STRINGS.library.abogenJobs}</option>
            {folders.map((f) => (
              <option key={f.path} value={f.path}>
                {f.name} ({f.book_count + f.audiobook_count})
              </option>
            ))}
          </select>

          <div className="inline-flex rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] p-0.5">
            <button
              type="button"
              onClick={() => setViewMode("grid")}
              aria-label="Grid view"
              title="Grid view"
              className={cn(
                "rounded-full p-1.5 transition-colors cursor-pointer",
                viewMode === "grid"
                  ? "bg-[var(--c-elevated)] text-[var(--c-ink)]"
                  : "text-[var(--c-ink-3)] hover:text-[var(--c-ink)]"
              )}
            >
              <LayoutGrid className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={() => setViewMode("list")}
              aria-label="List view"
              title="List view"
              className={cn(
                "rounded-full p-1.5 transition-colors cursor-pointer",
                viewMode === "list"
                  ? "bg-[var(--c-elevated)] text-[var(--c-ink)]"
                  : "text-[var(--c-ink-3)] hover:text-[var(--c-ink)]"
              )}
            >
              <List className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* Book Grid / List / Empty State */}
      {jobsLoading ? (
        <Card className="p-12 text-center text-sm text-[var(--c-ink-2)]">
          Loading your library...
        </Card>
      ) : bookModels.length === 0 ? (
        <EmptyState
          icon={<FolderPlus className="h-6 w-6" />}
          title={STRINGS.library.emptyTitle}
          description={STRINGS.library.emptyDescription}
          action={
            <div className="flex flex-wrap justify-center gap-2.5">
              <Link to="/new">
                <Button variant="accent">
                  <Plus className="h-4 w-4" />
                  {STRINGS.library.createFirst}
                </Button>
              </Link>
              <Button variant="secondary" onClick={() => setFoldersModalOpen(true)}>
                <FolderOpen className="h-4 w-4" />
                {STRINGS.library.linkFolder}
              </Button>
            </div>
          }
        />
      ) : filteredBooks.length === 0 ? (
        <EmptyState
          icon={<Search className="h-6 w-6" />}
          title={STRINGS.library.emptyFilteredTitle}
          description={STRINGS.library.emptyFilteredDescription}
          action={
            <Button
              variant="secondary"
              onClick={() => {
                setSearch("");
                setStatusFilter("all");
                setFolderFilter("all");
              }}
            >
              Reset Filters
            </Button>
          }
        />
      ) : viewMode === "grid" ? (
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
          {filteredBooks.map((book) => (
            <BookCard key={book.id} book={book} viewMode="grid" />
          ))}
        </div>
      ) : (
        <div className="space-y-2.5">
          {filteredBooks.map((book) => (
            <BookCard key={book.id} book={book} viewMode="list" />
          ))}
        </div>
      )}

      {stagingPath && (
        <div className="fixed bottom-20 right-6 z-50 rounded-full border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-4 py-2 text-xs shadow-lg">
          Opening book in Studio...
        </div>
      )}

      {/* Main Book Folders Manager Modal */}
      <Modal
        open={foldersModalOpen}
        onClose={() => setFoldersModalOpen(false)}
        title="Main Book Folders"
        subtitle="Link folders on disk to browse source books and play existing audiobooks right from your Library."
        maxWidth="max-w-xl"
      >
        <div className="space-y-4">
          <div className="space-y-2">
            <label className="text-xs font-medium text-[var(--c-ink-2)]">
              Add a Book Folder
            </label>
            <FolderPicker
              value={newFolderPath}
              onChange={(path) => {
                setNewFolderPath(path);
                if (path) void handleAddFolder(path);
              }}
              placeholder="Select a folder of EPUBs, PDFs, or audiobooks..."
              buttonLabel={STRINGS.library.addFolder}
            />
            {folderError && <p className="text-xs text-red-500">{folderError}</p>}
          </div>

          <div className="divide-y divide-[var(--c-border)] rounded-2xl border border-[var(--c-border)]">
            {folders.length === 0 ? (
              <div className="p-6 text-center text-xs text-[var(--c-ink-3)]">
                No book folders linked yet.
              </div>
            ) : (
              folders.map((folder) => (
                <div
                  key={folder.path}
                  className="flex items-center justify-between gap-3 p-3 text-xs"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <FolderOpen className="h-4 w-4 shrink-0 text-[var(--c-accent)]" />
                      <span className="truncate font-semibold text-[var(--c-ink)]">
                        {folder.name}
                      </span>
                      {!folder.exists && (
                        <span className="text-[11px] text-amber-500">(Unavailable)</span>
                      )}
                    </div>
                    <div className="mt-0.5 truncate font-mono text-[11px] text-[var(--c-ink-3)]">
                      {folder.path}
                    </div>
                    <div className="mt-0.5 text-[11px] text-[var(--c-ink-2)]">
                      {folder.book_count} books · {folder.audiobook_count} audiobooks
                    </div>
                  </div>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => void handleRemoveFolder(folder.path)}
                    aria-label={`Remove ${folder.name}`}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              ))
            )}
          </div>
        </div>
      </Modal>
    </div>
  );
}
