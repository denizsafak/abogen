import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  FolderOpen,
  FolderPlus,
  LayoutGrid,
  List,
  Pause,
  Play,
  Plus,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { api, type JobDTO } from "../api/client";
import { FolderPicker } from "../components/FolderPicker";
import {
  BookCard,
  formatDurationShort,
  type BookCardModel,
} from "../components/books/BookCard";
import { BookCover } from "../components/books/BookCover";
import { Button, EmptyState, Input, Modal, cn } from "../components/ui";
import { Squircle } from "../lib/squircle";
import { STRINGS } from "../i18n/strings";
import { useBookPlayer } from "../lib/bookPlayer";
import { useToast } from "../lib/toast";

type StatusFilter = "all" | "active" | "ready" | "failed";

/**
 * Calm, file-backed Library workspace powered by disk sidecar scanning, active
 * jobs, and a backend-persisted Continue Listening shelf.
 */
export function LibraryPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { activeBook, playing, togglePlay, loadBook, getBookProgress } =
    useBookPlayer();
  const { success, error: toastError } = useToast();

  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [folderFilter, setFolderFilter] = useState<string>("all");
  const [search, setSearch] = useState("");
  const [viewMode, setViewMode] = useState<"grid" | "list">("grid");
  const [foldersModalOpen, setFoldersModalOpen] = useState(false);
  const [newFolderPath, setNewFolderPath] = useState("");
  const [stagingPath, setStagingPath] = useState<string | null>(null);

  const { data: jobsData, isLoading: jobsLoading } = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api.listJobs(),
  });

  const { data: foldersData } = useQuery({
    queryKey: ["book-folders"],
    queryFn: api.listBookFolders,
  });

  const { data: libraryBooksData, isLoading: folderBooksLoading } = useQuery({
    queryKey: ["library-books", folderFilter],
    queryFn: () =>
      api.listLibraryBooks(
        folderFilter !== "all" && folderFilter !== "jobs"
          ? { folder: folderFilter }
          : {},
      ),
    enabled: folderFilter !== "jobs",
  });

  const folders = foldersData?.folders ?? [];
  const jobs = jobsData?.jobs ?? [];
  const folderBooks =
    folderFilter === "jobs" ? [] : (libraryBooksData?.books ?? []);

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
        const bookId = `job:${job.id}`;
        const saved = getBookProgress(bookId, {
          jobId: job.id,
          audioPath: job.result.audio_path,
        });
        const hasPartial =
          Boolean(saved) &&
          (saved?.position_seconds ?? 0) > 2 &&
          !saved?.completed;
        const playbackRatio =
          hasPartial && saved && saved.duration_seconds > 0
            ? Math.min(0.99, Math.max(0.01, saved.position_seconds / saved.duration_seconds))
            : hasPartial && saved && meta?.duration_seconds && meta.duration_seconds > 0
              ? Math.min(0.99, Math.max(0.01, saved.position_seconds / meta.duration_seconds))
              : undefined;
        const remainingSeconds =
          hasPartial && saved && saved.duration_seconds > saved.position_seconds
            ? saved.duration_seconds - saved.position_seconds
            : undefined;
        const readable =
          st === "completed" || st === "running" || st === "paused";

        const isPlayingThis =
          playing &&
          (activeBook?.jobId === job.id ||
            activeBook?.id === bookId ||
            (Boolean(job.result.audio_path) &&
              activeBook?.audioPath === job.result.audio_path));

        items.push({
          id: bookId,
          bookId,
          source: "job",
          title,
          author: meta?.author || "",
          coverUrl: `/api/jobs/${encodeURIComponent(job.id)}/cover`,
          status: st,
          progress: job.state.progress,
          playbackProgress: playbackRatio,
          lastPlayedAt: saved?.last_played_at,
          savedChapterTitle: saved?.chapter_title,
          remainingSeconds,
          isPlayingThis,
          currentChapter: job.state.current_chapter,
          etrStr: job.state.etr_str,
          durationSeconds: meta?.duration_seconds,
          chapterCount: meta?.chapter_count,
          voiceLabel: meta?.voice_label || String(job.request.voice || ""),
          folderName,
          createdAt: job.created_at,
          error: job.state.error,
          detailUrl: `/books/${encodeURIComponent(job.id)}`,
          readerUrl: readable
            ? `/books/${encodeURIComponent(job.id)}/reader`
            : undefined,
          hasAudio: Boolean(job.result.audio_path),
          onPlay: job.result.audio_path
            ? () => {
                if (isPlayingThis) {
                  togglePlay();
                } else {
                  loadBook({
                    id: bookId,
                    bookId,
                    jobId: job.id,
                    audioPath: job.result.audio_path ?? undefined,
                    readable,
                    title,
                    author: meta?.author || "",
                    coverUrl: `/api/jobs/${encodeURIComponent(job.id)}/cover`,
                    audioUrl: `/api/jobs/${encodeURIComponent(job.id)}/artifacts/audio`,
                  });
                }
              }
            : undefined,
          onRetry:
            st === "failed" || st === "cancelled"
              ? async () => {
                  try {
                    await api.retryJob(job.id);
                    await queryClient.invalidateQueries({ queryKey: ["jobs"] });
                    success(`Re-queued "${title}".`);
                  } catch (err) {
                    toastError(
                      err instanceof Error ? err.message : "Failed to retry job",
                    );
                  }
                }
              : undefined,
        });
      }
    }

    const jobAudioPaths = new Set(
      jobs.map((j: JobDTO) => j.result.audio_path).filter(Boolean),
    );

    for (const fb of folderBooks) {
      if (jobAudioPaths.has(fb.path)) continue;
      const folderName =
        fb.folder.split(/[\\/]/).filter(Boolean).pop() || fb.folder;
      const isAudio = fb.kind === "audiobook";
      const bookId = fb.book_id || `fs:${fb.path}`;
      const saved = getBookProgress(bookId, {
        jobId: fb.job_id,
        audioPath: fb.path,
      });
      const hasPartial =
        Boolean(saved) &&
        (saved?.position_seconds ?? 0) > 2 &&
        !saved?.completed;
      const playbackRatio =
        hasPartial && saved && saved.duration_seconds > 0
          ? Math.min(0.99, Math.max(0.01, saved.position_seconds / saved.duration_seconds))
          : hasPartial && saved && fb.duration_seconds && fb.duration_seconds > 0
            ? Math.min(0.99, Math.max(0.01, saved.position_seconds / fb.duration_seconds))
            : undefined;
      const remainingSeconds =
        hasPartial && saved && saved.duration_seconds > saved.position_seconds
          ? saved.duration_seconds - saved.position_seconds
          : undefined;
      const readable = Boolean(fb.subtitle_path || fb.has_subtitles);
      const readerUrl = readable
        ? `/library/reader?path=${encodeURIComponent(fb.path)}`
        : undefined;
      const isPlayingThis =
        playing &&
        (activeBook?.id === bookId ||
          activeBook?.audioPath === fb.path ||
          (Boolean(fb.job_id) && activeBook?.jobId === fb.job_id));

      items.push({
        id: `fs:${fb.path}`,
        bookId,
        source: isAudio ? "folder_audiobook" : "folder_source",
        title: fb.title || fb.name,
        author: fb.author,
        coverUrl: fb.cover_url ?? null,
        status: isAudio ? "ready" : "folder_source",
        playbackProgress: playbackRatio,
        lastPlayedAt: saved?.last_played_at,
        savedChapterTitle: saved?.chapter_title,
        remainingSeconds,
        isPlayingThis,
        durationSeconds: fb.duration_seconds,
        chapterCount: fb.chapter_count,
        voiceLabel: fb.voice_label || fb.extension.toUpperCase(),
        folderName,
        createdAt: fb.modified_at,
        detailUrl: fb.job_id ? `/books/${encodeURIComponent(fb.job_id)}` : undefined,
        readerUrl,
        hasAudio: isAudio,
        onPlay: isAudio
          ? () => {
              if (isPlayingThis) {
                togglePlay();
              } else {
                loadBook({
                  id: bookId,
                  bookId,
                  jobId: fb.job_id ?? undefined,
                  audioPath: fb.path,
                  readable,
                  title: fb.title || fb.name,
                  author: fb.author,
                  coverUrl: fb.cover_url ?? null,
                  audioUrl: `/api/library/folders/audio?path=${encodeURIComponent(fb.path)}`,
                });
              }
            }
          : undefined,
        onStage: !isAudio
          ? async () => {
              setStagingPath(fb.path);
              try {
                const draft = await api.createPathDraft(fb.path);
                navigate(`/new/${encodeURIComponent(draft.id)}`);
              } catch (err) {
                toastError(
                  err instanceof Error ? err.message : "Could not stage book.",
                );
              } finally {
                setStagingPath(null);
              }
            }
          : undefined,
      });
    }

    return items;
  }, [
    jobs,
    folderBooks,
    folderFilter,
    getBookProgress,
    activeBook?.id,
    activeBook?.jobId,
    activeBook?.audioPath,
    playing,
    togglePlay,
    loadBook,
    navigate,
    queryClient,
    success,
    toastError,
  ]);

  const continueListening = useMemo(
    () =>
      bookModels
        .filter(
          (b) =>
            b.hasAudio &&
            typeof b.playbackProgress === "number" &&
            b.playbackProgress > 0 &&
            !["running", "pending", "paused"].includes(b.status),
        )
        .sort((a, b) => (b.lastPlayedAt ?? 0) - (a.lastPlayedAt ?? 0))
        .slice(0, 3),
    [bookModels],
  );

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
      const hay =
        `${b.title} ${b.author || ""} ${b.voiceLabel || ""} ${b.folderName || ""}`.toLowerCase();
      return hay.includes(q);
    });
  }, [bookModels, search, statusFilter]);

  const handleAddFolder = async (path: string) => {
    if (!path.trim()) return;
    try {
      await api.addBookFolder(path);
      setNewFolderPath("");
      await queryClient.invalidateQueries({ queryKey: ["book-folders"] });
      await queryClient.invalidateQueries({ queryKey: ["library-books"] });
      success("Book folder linked to Library.");
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to add folder");
    }
  };

  const handleRemoveFolder = async (path: string) => {
    await api.removeBookFolder(path);
    if (folderFilter === path) setFolderFilter("all");
    await queryClient.invalidateQueries({ queryKey: ["book-folders"] });
    await queryClient.invalidateQueries({ queryKey: ["library-books"] });
    success("Book folder removed.");
  };

  const isLoading = jobsLoading || folderBooksLoading;

  return (
    <div className="mx-auto max-w-6xl space-y-6 animate-fade-up">
      {/* Header Row */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--c-ink)]">
            {STRINGS.library.title}
          </h1>
          <p className="text-sm text-[var(--c-ink-2)]">
            {STRINGS.library.subtitle}
          </p>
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
              <span className="ml-0.5 text-[11px] font-mono text-[var(--c-ink-3)]">
                ({folders.length})
              </span>
            )}
          </Button>
          <Link to="/">
            <Button size="sm" variant="accent">
              <Plus className="h-3.5 w-3.5" />
              {STRINGS.nav.newAudiobook}
            </Button>
          </Link>
        </div>
      </div>

      {/* Continue Listening Shelf */}
      {continueListening.length > 0 && !search.trim() && statusFilter === "all" && (
        <section className="space-y-3">
          <div className="text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
            Continue Listening
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {continueListening.map((book) => {
              const pct = Math.round((book.playbackProgress ?? 0) * 100);
              const leftLabel = formatDurationShort(book.remainingSeconds);
              return (
                <Squircle
                  key={`resume-${book.id}`}
                  radius={16}
                  borderWidth={1}
                  borderColor="var(--c-border)"
                  className="flex items-center gap-3.5 bg-[var(--c-surface)] p-3.5 transition-colors"
                >
                  {book.detailUrl ? (
                    <Link to={book.detailUrl} className="shrink-0">
                      <BookCover
                        title={book.title}
                        author={book.author}
                        coverUrl={book.coverUrl}
                        size="sm"
                      />
                    </Link>
                  ) : (
                    <BookCover
                      title={book.title}
                      author={book.author}
                      coverUrl={book.coverUrl}
                      size="sm"
                    />
                  )}
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="min-w-0">
                      {book.detailUrl ? (
                        <Link
                          to={book.detailUrl}
                          className="block truncate text-[13.5px] font-semibold text-[var(--c-ink)] hover:underline"
                        >
                          {book.title}
                        </Link>
                      ) : (
                        <div className="truncate text-[13.5px] font-semibold text-[var(--c-ink)]">
                          {book.title}
                        </div>
                      )}
                      <div className="truncate text-[11.5px] text-[var(--c-ink-3)]">
                        {book.savedChapterTitle ? `${book.savedChapterTitle} · ` : ""}
                        {pct}%{leftLabel ? ` · ${leftLabel} left` : ""}
                      </div>
                    </div>

                    <div className="h-1 w-full overflow-hidden rounded-full bg-[var(--c-border-strong)]/60">
                      <div
                        className="h-full rounded-full bg-[var(--c-accent)]"
                        style={{ width: `${pct}%` }}
                      />
                    </div>

                    <div className="flex items-center gap-1.5 pt-0.5">
                      {book.onPlay && (
                        <Button
                          size="sm"
                          variant={book.isPlayingThis ? "primary" : "accent"}
                          onClick={book.onPlay}
                          className="h-7 rounded-lg px-2.5 text-xs"
                        >
                          {book.isPlayingThis ? (
                            <>
                              <Pause className="h-3 w-3" />
                              Pause
                            </>
                          ) : (
                            <>
                              <Play className="h-3 w-3 fill-current" />
                              {STRINGS.library.resume}
                            </>
                          )}
                        </Button>
                      )}
                      {book.readerUrl && (
                        <Link to={book.readerUrl}>
                          <Button
                            size="sm"
                            variant="ghost"
                            className="h-7 rounded-lg px-2 text-xs"
                          >
                            <BookOpen className="h-3 w-3" />
                            Read
                          </Button>
                        </Link>
                      )}
                    </div>
                  </div>
                </Squircle>
              );
            })}
          </div>
        </section>
      )}

      {/* Minimal Filter & View Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-[var(--c-border)] pb-4">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-64 max-w-full">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--c-ink-3)]" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={STRINGS.library.searchPlaceholder}
              aria-label={STRINGS.library.searchPlaceholder}
              className="h-9 rounded-xl border-[var(--c-border)] bg-[var(--c-surface)] pl-8 pr-8 text-xs"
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

          <div className="inline-flex h-9 items-center rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] p-0.5">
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
                  "h-full rounded-lg px-3 text-xs font-medium transition-colors cursor-pointer",
                  statusFilter === key
                    ? "bg-[var(--c-elevated)] text-[var(--c-ink)]"
                    : "text-[var(--c-ink-3)] hover:text-[var(--c-ink)]",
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
            className="h-9 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] px-3 text-xs font-medium text-[var(--c-ink)] focus:outline-none"
          >
            <option value="all">{STRINGS.library.allSources}</option>
            <option value="jobs">{STRINGS.library.abogenJobs}</option>
            {folders.map((f) => (
              <option key={f.path} value={f.path}>
                {f.name} ({f.book_count + f.audiobook_count})
              </option>
            ))}
          </select>

          <div className="inline-flex h-9 items-center rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] p-0.5">
            <button
              type="button"
              onClick={() => setViewMode("grid")}
              aria-label="Grid view"
              title="Grid view"
              className={cn(
                "flex h-full items-center rounded-lg px-2 transition-colors cursor-pointer",
                viewMode === "grid"
                  ? "bg-[var(--c-elevated)] text-[var(--c-ink)]"
                  : "text-[var(--c-ink-3)] hover:text-[var(--c-ink)]",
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
                "flex h-full items-center rounded-lg px-2 transition-colors cursor-pointer",
                viewMode === "list"
                  ? "bg-[var(--c-elevated)] text-[var(--c-ink)]"
                  : "text-[var(--c-ink-3)] hover:text-[var(--c-ink)]",
              )}
            >
              <List className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* Book Grid / List / Empty State */}
      {isLoading ? (
        <div className="py-12 text-center text-sm text-[var(--c-ink-3)]">
          Loading your library...
        </div>
      ) : bookModels.length === 0 ? (
        <EmptyState
          icon={<FolderPlus className="h-6 w-6" />}
          title={STRINGS.library.emptyTitle}
          description={STRINGS.library.emptyDescription}
          action={
            <div className="flex flex-wrap justify-center gap-2.5">
              <Link to="/">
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
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {filteredBooks.map((book) => (
            <BookCard key={book.id} book={book} viewMode="grid" />
          ))}
        </div>
      ) : (
        <div className="divide-y divide-[var(--c-border)] border-b border-[var(--c-border)]">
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
        subtitle="Link folders on disk to scan EPUB/PDF books and saved audiobooks."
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
              modalTitle="Link Book Folder"
            />
          </div>

          <div className="divide-y divide-[var(--c-border)] border-y border-[var(--c-border)]">
            {folders.length === 0 ? (
              <div className="py-6 text-center text-xs text-[var(--c-ink-3)]">
                No book folders linked yet.
              </div>
            ) : (
              folders.map((folder) => (
                <div
                  key={folder.path}
                  className="flex items-center justify-between gap-3 py-3 text-xs"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <FolderOpen className="h-4 w-4 shrink-0 text-[var(--c-accent)]" />
                      <span className="truncate font-medium text-[var(--c-ink)]">
                        {folder.name}
                      </span>
                      {!folder.exists && (
                        <span className="text-[11px] text-amber-500">
                          (Unavailable)
                        </span>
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
