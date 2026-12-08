import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  BookOpen,
  FolderOpen,
  FolderPlus,
  LayoutGrid,
  List,
  Loader2,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../api/client";
import { FolderPicker } from "../components/FolderPicker";
import {
  BookCard,
  formatDurationShort,
  type BookCardModel,
} from "../components/books/BookCard";
import { BookCover } from "../components/books/BookCover";
import { Button, EmptyState, Input, Modal, SegmentedControl, Select, UnderlineTabs, cn } from "../components/ui";
import { STRINGS } from "../i18n/strings";
import { useBookPlayer } from "../lib/bookPlayer";
import { useToast } from "../lib/toast";

type StatusFilter = "all" | "active" | "ready" | "source";

/**
 * Minimal, folder-backed Library workspace:
 * - List view by default, scanned strictly from the user's Main Book Folders.
 * - Loading indicator appears on a book only while it is actively processing.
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
  const [viewMode, setViewMode] = useState<"list" | "grid">("list");
  const [foldersModalOpen, setFoldersModalOpen] = useState(false);
  const [newFolderPath, setNewFolderPath] = useState("");
  const [stagingPath, setStagingPath] = useState<string | null>(null);
  const [finishedBusyPath, setFinishedBusyPath] = useState<string | null>(null);

  const { data: jobsData } = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api.listJobs(),
    refetchOnWindowFocus: true,
  });

  const { data: foldersData } = useQuery({
    queryKey: ["book-folders"],
    queryFn: api.listBookFolders,
    refetchOnMount: "always",
  });

  const {
    data: libraryBooksData,
    isLoading: folderBooksLoading,
    isFetching: folderBooksFetching,
    refetch: refetchBooks,
  } = useQuery({
    queryKey: ["library-books", folderFilter],
    queryFn: () =>
      api.listLibraryBooks(
        folderFilter !== "all" ? { folder: folderFilter } : {},
      ),
    placeholderData: keepPreviousData,
    refetchOnMount: "always",
    refetchOnWindowFocus: true,
  });

  const folders = foldersData?.folders ?? [];
  const jobs = jobsData?.jobs ?? [];
  const folderBooks = libraryBooksData?.books ?? [];
  const scanWarnings = libraryBooksData?.warnings ?? [];

  const bookModels = useMemo<BookCardModel[]>(() => {
    const items: BookCardModel[] = [];

    // Only overlay active in-flight jobs (pending, running, paused) as loading items.
    // Completed/failed/cancelled items clear their loading indicator and come from folder scans.
    const activeJobs = jobs.filter((j) =>
      ["pending", "running", "paused"].includes(j.state.status),
    );
    if (folderFilter === "all") {
      for (const job of activeJobs) {
        const meta = job.book_meta;
        const st = job.state.status;
        const title = meta?.title || job.original_filename || "Untitled Book";
        const folderName = meta?.folder_path
          ? meta.folder_path.split(/[\\/]/).filter(Boolean).pop()
          : undefined;
        const bookId = `job:${job.id}`;
        const coverUrl = meta?.has_cover
          ? `/api/jobs/${encodeURIComponent(job.id)}/cover`
          : null;
        const readable = st === "running" || st === "paused";

        items.push({
          id: bookId,
          bookId,
          source: "job",
          title,
          author: meta?.author || "",
          coverUrl,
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
          readerUrl: readable
            ? `/books/${encodeURIComponent(job.id)}/reader`
            : undefined,
          hasAudio: false,
        });
      }
    }

    const activeTitles = new Set(
      activeJobs.map((j) => (j.result.audio_path ? j.result.audio_path : "")).filter(Boolean),
    );

    for (const fb of folderBooks) {
      if (activeTitles.has(fb.path)) continue;
      const folderName =
        fb.folder.split(/[\\/]/).filter(Boolean).pop() || fb.folder;
      const isAudio = fb.kind === "audiobook";
      const bookId = fb.book_id || `fs:${fb.path}`;

      // Prefer progress read directly from adjacent .abogen.json sidecar, with player state fallback
      const sidecarProg = fb.progress;
      const saved = sidecarProg
        ? {
            position_seconds: Number(sidecarProg.position_seconds ?? 0),
            duration_seconds: Number(sidecarProg.duration_seconds ?? fb.duration_seconds ?? 0),
            chapter_title: sidecarProg.chapter_title ? String(sidecarProg.chapter_title) : "",
            percent: Number(sidecarProg.percent ?? 0),
            completed: Boolean(sidecarProg.completed),
            last_played_at: Number(
              typeof sidecarProg.last_played_at === "string"
                ? Date.parse(sidecarProg.last_played_at) / 1000 || 0
                : sidecarProg.last_played_at ?? 0,
            ),
          }
        : getBookProgress(bookId, {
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
        warning: fb.sidecar_warning,
        detailUrl: fb.job_id ? `/books/${encodeURIComponent(fb.job_id)}` : undefined,
        readerUrl,
        hasAudio: isAudio,
        finished: Boolean(fb.finished),
        finishedBusy: finishedBusyPath === fb.path,
        onToggleFinished: async () => {
          const next = !fb.finished;
          setFinishedBusyPath(fb.path);
          // Optimistic update across every cached library query.
          queryClient.setQueriesData(
            { queryKey: ["library-books"] },
            (old: unknown) => {
              const prev = old as { books?: typeof folderBooks } | undefined;
              if (!prev?.books) return old;
              return {
                ...prev,
                books: prev.books.map((b) =>
                  b.path === fb.path ? { ...b, finished: next } : b,
                ),
              };
            },
          );
          try {
            await api.setBookFinished(fb.path, next);
            success(next ? "Marked as finished." : "Marked as not finished.");
          } catch (err) {
            toastError(
              err instanceof Error ? err.message : "Could not update finished state.",
            );
            await queryClient.invalidateQueries({ queryKey: ["library-books"] });
          } finally {
            setFinishedBusyPath(null);
          }
        },
        isStaging: stagingPath === fb.path,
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
                  err instanceof Error ? err.message : "Could not open book.",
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
    stagingPath,
    finishedBusyPath,
    togglePlay,
    loadBook,
    navigate,
    toastError,
    queryClient,
    success,
  ]);

  const continueListening = useMemo(
    () =>
      bookModels
        .filter(
          (b) =>
            b.hasAudio &&
            !b.finished &&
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
      } else if (statusFilter === "source") {
        if (b.status !== "folder_source") return false;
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
      success("Book folder added to Library.");
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to add folder");
    }
  };

  const handleRemoveFolder = async (path: string) => {
    await api.removeBookFolder(path);
    if (folderFilter === path) setFolderFilter("all");
    await queryClient.invalidateQueries({ queryKey: ["book-folders"] });
    await queryClient.invalidateQueries({ queryKey: ["library-books"] });
    success("Book folder removed from Library.");
  };

  const isLoading = folderBooksLoading && !libraryBooksData;

  return (
    <div className="mx-auto max-w-5xl space-y-6 animate-fade-up">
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
            variant="ghost"
            onClick={() => void refetchBooks()}
            title="Refresh folders"
            aria-label="Refresh folders"
          >
            <RefreshCw className={cn("h-3.5 w-3.5", folderBooksFetching && "animate-spin")} />
          </Button>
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

      {/* Non-blocking folder notices */}
      {scanWarnings.length > 0 && (
        <div className="flex items-start gap-2.5 border-l-2 border-amber-500 pl-3 py-1 text-xs text-[var(--c-ink-2)]">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-500" />
          <div className="space-y-0.5">
            {scanWarnings.slice(0, 3).map((w, i) => (
              <p key={i}>{w}</p>
            ))}
          </div>
        </div>
      )}

      {/* Lightweight Continue Listening Row */}
      {continueListening.length > 0 && !search.trim() && statusFilter === "all" && (
        <section className="space-y-2.5">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
            Continue Listening
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {continueListening.map((book) => {
              const pct = Math.round((book.playbackProgress ?? 0) * 100);
              const leftLabel = formatDurationShort(book.remainingSeconds);
              return (
                <div
                  key={`resume-${book.id}`}
                  className="flex items-center gap-3 rounded-xl border border-[var(--c-border)]/70 p-3 transition-colors hover:bg-[var(--c-hover)]"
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
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="truncate text-[13.5px] font-medium text-[var(--c-ink)]">
                      {book.title}
                    </div>
                    <div className="truncate text-[11.5px] text-[var(--c-ink-3)]">
                      {book.savedChapterTitle ? `${book.savedChapterTitle} · ` : ""}
                      {pct}%{leftLabel ? ` · ${leftLabel} left` : ""}
                    </div>
                    <div className="flex items-center gap-2 pt-0.5">
                      {book.onPlay && (
                        <Button
                          size="sm"
                          variant={book.isPlayingThis ? "primary" : "accent"}
                          onClick={book.onPlay}
                          className="rounded-[var(--radius-control)] px-2.5 text-xs"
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
                            className="rounded-[var(--radius-control)] px-2 text-xs"
                          >
                            <BookOpen className="h-3 w-3" />
                            Read
                          </Button>
                        </Link>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* Minimal Filter & View Bar */}
      <div className="flex flex-wrap items-stretch justify-between gap-3 border-b border-[var(--c-border)]">
        <div className="flex flex-wrap items-stretch gap-4">
          <UnderlineTabs
            ariaLabel="Filter library"
            bordered={false}
            className="gap-1 self-stretch"
            buttonClassName="flex items-center self-stretch px-2.5 pb-3 text-xs"
            value={statusFilter}
            onChange={(v) => setStatusFilter(v as StatusFilter)}
            options={[
              { value: "all", label: STRINGS.library.filterAll },
              { value: "ready", label: STRINGS.library.filterReady },
              { value: "active", label: STRINGS.library.filterInProgress },
              { value: "source", label: "Books" },
            ]}
          />

          <div className="relative my-3 w-56 max-w-full self-center">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--c-ink-3)]" />
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={STRINGS.library.searchPlaceholder}
              aria-label={STRINGS.library.searchPlaceholder}
              className="border-[var(--c-border)] bg-transparent pl-8 pr-7 focus:bg-transparent"
            />
            {search && (
              <button
                type="button"
                onClick={() => setSearch("")}
                aria-label="Clear search"
                className="absolute right-2 top-1/2 -translate-y-1/2 text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2 py-3">
          {folders.length > 1 && (
            <Select
              value={folderFilter}
              onChange={(e) => setFolderFilter(e.target.value)}
              aria-label="Filter by book folder"
              className="w-56 shrink-0"
            >
              <option value="all">{STRINGS.library.allSources}</option>
              {folders.map((f) => (
                <option key={f.path} value={f.path}>
                  {f.name} ({f.book_count + f.audiobook_count})
                </option>
              ))}
            </Select>
          )}

          <SegmentedControl
            ariaLabel="Library view"
            size="sm"
            className="w-auto shrink-0"
            buttonClassName="px-2"
            value={viewMode}
            onChange={(v) => setViewMode(v as "list" | "grid")}
            options={[
              { value: "list", icon: <List className="h-3.5 w-3.5" />, ariaLabel: "List view", title: "List view" },
              { value: "grid", icon: <LayoutGrid className="h-3.5 w-3.5" />, ariaLabel: "Grid view", title: "Grid view" },
            ]}
          />
        </div>
      </div>

      {/* Book List / Grid / Empty State */}
      {isLoading ? (
        <div className="flex items-center justify-center gap-2 py-16 text-sm text-[var(--c-ink-3)]">
          <Loader2 className="h-4 w-4 animate-spin" />
          <span>Scanning book folders...</span>
        </div>
      ) : folders.length === 0 && bookModels.length === 0 ? (
        <EmptyState
          icon={<FolderPlus className="h-6 w-6" />}
          title={STRINGS.library.emptyTitle}
          description={STRINGS.library.emptyDescription}
          action={
            <div className="flex flex-wrap justify-center gap-2.5">
              <Button variant="accent" onClick={() => setFoldersModalOpen(true)}>
                <FolderOpen className="h-4 w-4" />
                {STRINGS.library.linkFolder}
              </Button>
              <Link to="/">
                <Button variant="secondary">
                  <Plus className="h-4 w-4" />
                  {STRINGS.library.createFirst}
                </Button>
              </Link>
            </div>
          }
        />
      ) : bookModels.length === 0 ? (
        <EmptyState
          icon={<FolderOpen className="h-6 w-6" />}
          title="No books found in your folders"
          description="Add EPUB, PDF, text files, or saved audiobooks to your linked folders, or create a new audiobook."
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
                {STRINGS.library.foldersButton}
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
      ) : viewMode === "list" ? (
        <div className="divide-y divide-[var(--c-border)]">
          {filteredBooks.map((book) => (
            <BookCard key={book.id} book={book} viewMode="list" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {filteredBooks.map((book) => (
            <BookCard key={book.id} book={book} viewMode="grid" />
          ))}
        </div>
      )}

      {/* Main Book Folders Manager Modal */}
      <Modal
        open={foldersModalOpen}
        onClose={() => setFoldersModalOpen(false)}
        title="Main Book Folders"
        subtitle="Abogen scans only these folders for your books and audiobooks. Nothing is copied into app storage."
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
              placeholder="Choose a folder with books or audiobooks..."
              buttonLabel={STRINGS.library.addFolder}
              modalTitle="Choose Book Folder"
            />
          </div>

          <div className="divide-y divide-[var(--c-border)] border-y border-[var(--c-border)]">
            {folders.length === 0 ? (
              <div className="py-6 text-center text-xs text-[var(--c-ink-3)]">
                No book folders selected yet.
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
                      {(!folder.exists || folder.readable === false) && (
                        <span className="text-[11px] text-amber-500">
                          ({folder.error || "Unavailable"})
                        </span>
                      )}
                    </div>
                    <div className="mt-0.5 truncate font-mono text-[11px] text-[var(--c-ink-3)]">
                      {folder.path}
                    </div>
                    <div className="mt-0.5 text-[11px] text-[var(--c-ink-2)]">
                      {folder.book_count} books · {folder.audiobook_count} audiobooks
                      {folder.truncated ? " (showing first 1,500 items)" : ""}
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
