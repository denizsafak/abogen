import { useMemo, useRef, useState } from "react";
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
} from "lucide-react";
import { api } from "../api/client";
import { AddToLibraryModal } from "../components/books/AddToLibraryModal";
import { BookCard, type BookCardModel } from "../components/books/BookCard";
import { BookCover } from "../components/books/BookCover";
import { BookFoldersManager } from "../components/books/BookFoldersManager";
import {
  Alert,
  Button,
  ButtonLink,
  Card,
  EmptyState,
  Modal,
  PageHeader,
  ProgressBar,
  SearchInput,
  SegmentedControl,
  Select,
  SkeletonRows,
  UnderlineTabs,
  cn,
  useDialog,
} from "../components/ui";
import { useLiveReaderLauncher } from "../hooks/useLiveReaderLauncher";
import { STRINGS } from "../i18n/strings";
import { useBookPlayerCore } from "../lib/bookPlayer";
import { resolveBookTheme } from "../lib/bookTheme";
import { errorMessage } from "../lib/errors";
import { formatDuration } from "../lib/format";
import { invalidateLibrary } from "../lib/queryInvalidation";
import { useScrollMemoryKey } from "../lib/scrollMemory";
import { useToast } from "../lib/toast";
import {
  normalizeTimestampSeconds,
  pickLatestProgress,
  resolveProgressRatio,
  sortLibraryBooks,
  type LibrarySortOption,
} from "../lib/workflowUtils";

type StatusFilter = "all" | "active" | "ready" | "source" | "finished";

const BOOK_CARD_CALLBACK_KEYS = new Set([
  "onToggleFinished",
  "onPlay",
  "onReadLive",
  "onStage",
  "onReveal",
  "onDelete",
  "onRetry",
]);

function sameBookCardData(a: BookCardModel, b: BookCardModel): boolean {
  const aRecord = a as unknown as Record<string, unknown>;
  const bRecord = b as unknown as Record<string, unknown>;
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
  for (const key of keys) {
    if (BOOK_CARD_CALLBACK_KEYS.has(key)) continue;
    if (!Object.is(aRecord[key], bRecord[key])) return false;
  }
  return true;
}

/**
 * Minimal, folder-backed Library workspace:
 * - List view by default, scanned strictly from the user's Main Book Folders.
 * - Loading indicator appears on a book only while it is actively processing.
 */
export function LibraryPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const {
    activeBook,
    playing,
    listenSession,
    togglePlay,
    loadBook,
    getBookProgress,
  } = useBookPlayerCore();
  const { success, error: toastError } = useToast();
  const { confirm } = useDialog();
  const { busyKey: liveBusyKey, launchPath } = useLiveReaderLauncher();

  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  useScrollMemoryKey(`library:${statusFilter}`);
  const [folderFilter, setFolderFilter] = useState<string>("all");
  const [sortBy, setSortBy] = useState<LibrarySortOption>("recent");
  const [search, setSearch] = useState("");
  const [viewMode, setViewModeState] = useState<"list" | "grid">(() => {
    try {
      const saved = window.localStorage.getItem("abogen.libraryViewMode");
      return saved === "grid" || saved === "list" ? saved : "list";
    } catch {
      return "list";
    }
  });
  const setViewMode = (next: "list" | "grid") => {
    setViewModeState(next);
    try {
      window.localStorage.setItem("abogen.libraryViewMode", next);
    } catch {
      // ignore storage errors
    }
  };
  const [foldersModalOpen, setFoldersModalOpen] = useState(false);
  const [addModalOpen, setAddModalOpen] = useState(false);
  const [stagingPath, setStagingPath] = useState<string | null>(null);
  const [finishedBusyPath, setFinishedBusyPath] = useState<string | null>(null);
  const cardCacheRef = useRef(new Map<string, BookCardModel>());

  const { data: caps } = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.getCapabilities,
    staleTime: 60_000,
  });

  const {
    data: jobsData,
    isError: jobsError,
    error: jobsQueryError,
    isFetching: jobsFetching,
    refetch: refetchJobs,
  } = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api.listJobs(),
    staleTime: 30_000,
  });

  const {
    data: foldersData,
    isLoading: foldersLoading,
    isError: foldersError,
    error: foldersQueryError,
    isFetching: foldersFetching,
    refetch: refetchFolders,
  } = useQuery({
    queryKey: ["book-folders"],
    queryFn: api.listBookFolders,
    staleTime: 30_000,
  });

  const {
    data: libraryBooksData,
    isLoading: folderBooksLoading,
    isFetching: folderBooksFetching,
    isError: booksError,
    error: booksQueryError,
    refetch: refetchBooks,
  } = useQuery({
    queryKey: ["library-books", folderFilter],
    queryFn: () =>
      api.listLibraryBooks(
        folderFilter !== "all" ? { folder: folderFilter } : {},
      ),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
  });

  const folders = useMemo(() => foldersData?.folders ?? [], [foldersData]);
  const jobs = useMemo(() => jobsData?.jobs ?? [], [jobsData]);
  const folderBooks = useMemo(
    () => libraryBooksData?.books ?? [],
    [libraryBooksData],
  );
  const scanWarnings = useMemo(() => {
    const warnings = libraryBooksData?.warnings ?? [];
    const folderErrors = (libraryBooksData?.folder_statuses ?? [])
      .filter(
        (status) =>
          Boolean(status.error) &&
          !warnings.some((warning) => warning.includes(String(status.error))),
      )
      .map((status) => `${status.name}: ${status.error}`);
    return [...warnings, ...folderErrors];
  }, [libraryBooksData]);
  const scanHasErrors = useMemo(
    () =>
      (libraryBooksData?.folder_statuses ?? []).some(
        (status) => Boolean(status.error) || !status.exists || !status.readable,
      ),
    [libraryBooksData],
  );

  const latestLibraryRef = useRef({
    activeBook,
    playing,
    folderBooks,
    caps,
    togglePlay,
    loadBook,
    launchPath,
    navigate,
    queryClient,
    confirm,
    success,
    toastError,
    setFinishedBusyPath,
    setStagingPath,
  });
  latestLibraryRef.current = {
    activeBook,
    playing,
    folderBooks,
    caps,
    togglePlay,
    loadBook,
    launchPath,
    navigate,
    queryClient,
    confirm,
    success,
    toastError,
    setFinishedBusyPath,
    setStagingPath,
  };

  const bookModels = useMemo<BookCardModel[]>(() => {
    const items: BookCardModel[] = [];
    const previousCache = cardCacheRef.current;
    const nextCache = new Map<string, BookCardModel>();
    const remember = (
      data: BookCardModel,
      buildCallbacks: () => Pick<
        BookCardModel,
        | "onToggleFinished"
        | "onPlay"
        | "onReadLive"
        | "onStage"
        | "onReveal"
        | "onDelete"
      > = () => ({}),
    ): BookCardModel => {
      const previous = previousCache.get(data.id);
      if (previous && sameBookCardData(previous, data)) {
        nextCache.set(data.id, previous);
        return previous;
      }
      const model = { ...data, ...buildCallbacks() };
      nextCache.set(data.id, model);
      return model;
    };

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

        items.push(
          remember({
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
          }),
        );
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

      // Pick whichever progress snapshot is fresher (disk sidecar vs live player state)
      const saved = pickLatestProgress(
        fb.progress,
        getBookProgress(bookId, {
          jobId: fb.job_id,
          audioPath: fb.path,
        }),
        fb.duration_seconds ?? 0,
      );
      const playbackRatio = resolveProgressRatio(saved, fb.duration_seconds ?? 0);
      const remainingSeconds =
        isAudio &&
        playbackRatio !== undefined &&
        saved &&
        saved.duration_seconds > saved.position_seconds
          ? saved.duration_seconds - saved.position_seconds
          : undefined;
      const readable = Boolean(fb.subtitle_path || fb.has_subtitles);
      const readerUrl = readable
        ? `/library/reader?path=${encodeURIComponent(fb.path)}`
        : undefined;
      const isPlayingThis = isAudio
        ? playing &&
          (activeBook?.id === bookId ||
            activeBook?.audioPath === fb.path ||
            (Boolean(fb.job_id) && activeBook?.jobId === fb.job_id))
        : Boolean(
            listenSession &&
              (listenSession.book_id === bookId ||
                listenSession.source_path === fb.path),
          );

      const data: BookCardModel = {
        id: `fs:${fb.path}`,
        bookId,
        path: fb.path,
        source: isAudio ? "folder_audiobook" : "folder_source",
        title: fb.title || fb.name,
        author: fb.author,
        coverUrl: fb.cover_url ?? null,
        status: isAudio ? "ready" : "folder_source",
        extension: fb.extension,
        playbackProgress: playbackRatio,
        lastPlayedAt: normalizeTimestampSeconds(saved?.last_played_at),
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
        isStaging: stagingPath === fb.path,
        isOpeningLive: liveBusyKey === `path:${fb.path}`,
      };
      items.push(
        remember(data, () => ({
          onToggleFinished: async () => {
            const latest = latestLibraryRef.current;
            const next = !fb.finished;
            latest.setFinishedBusyPath(fb.path);
            // Optimistic update across every cached library query.
            latest.queryClient.setQueriesData(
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
              latest.success(next ? "Marked as finished." : "Marked as not finished.");
            } catch (err) {
              latest.toastError(
                err instanceof Error ? err.message : "Could not update finished state.",
              );
              await invalidateLibrary(latest.queryClient);
            } finally {
              latest.setFinishedBusyPath(null);
            }
          },
          onPlay: isAudio
            ? () => {
                const latest = latestLibraryRef.current;
                const liveBook =
                  latest.folderBooks.find((b) => b.path === fb.path) ?? fb;
                const liveBookId = liveBook.book_id || `fs:${liveBook.path}`;
                const liveReadable = Boolean(
                  liveBook.subtitle_path || liveBook.has_subtitles,
                );
                const liveIsPlaying =
                  latest.playing &&
                  (latest.activeBook?.id === liveBookId ||
                    latest.activeBook?.audioPath === liveBook.path ||
                    (Boolean(liveBook.job_id) &&
                      latest.activeBook?.jobId === liveBook.job_id));
                if (liveIsPlaying) {
                  latest.togglePlay();
                } else {
                  latest.loadBook({
                    id: liveBookId,
                    bookId: liveBookId,
                    jobId: liveBook.job_id ?? undefined,
                    audioPath: liveBook.path,
                    readable: liveReadable,
                    title: liveBook.title || liveBook.name,
                    author: liveBook.author,
                    coverUrl: liveBook.cover_url ?? null,
                    audioUrl: `/api/library/folders/audio?path=${encodeURIComponent(liveBook.path)}`,
                  });
                }
              }
            : undefined,
          onReadLive: !isAudio
            ? () => {
                void latestLibraryRef.current.launchPath(fb.path);
              }
            : undefined,
          onStage: !isAudio
            ? async () => {
                const latest = latestLibraryRef.current;
                latest.setStagingPath(fb.path);
                try {
                  const draft = await api.createPathDraft(fb.path);
                  latest.navigate(`/new/${encodeURIComponent(draft.id)}`);
                } catch (err) {
                  latest.toastError(
                    err instanceof Error ? err.message : "Could not open book.",
                  );
                } finally {
                  latest.setStagingPath(null);
                }
              }
            : undefined,
          onReveal: caps?.local_machine
            ? async () => {
                const latest = latestLibraryRef.current;
                try {
                  await api.openPath(fb.path);
                } catch (err) {
                  latest.toastError(
                    err instanceof Error ? err.message : "Could not open file location.",
                  );
                }
              }
            : undefined,
          onDelete: async () => {
            const latest = latestLibraryRef.current;
            const title = fb.title || fb.name;
            const confirmed = await latest.confirm({
              title: `Remove "${title}" from Library?`,
              description:
                "This deletes the file from your book folder on disk. This cannot be undone.",
              confirmLabel: STRINGS.library.removeFromLibrary,
              destructive: true,
            });
            if (!confirmed) return;
            try {
              await api.deleteLibraryBook(fb.path);
              await invalidateLibrary(latest.queryClient);
              latest.success(`Removed "${title}" from Library.`);
            } catch (err) {
              latest.toastError(
                err instanceof Error ? err.message : "Could not remove book.",
              );
            }
          },
        })),
      );
    }

    cardCacheRef.current = nextCache;
    return items;
  }, [
    jobs,
    folderBooks,
    folderFilter,
    getBookProgress,
    activeBook?.id,
    activeBook?.jobId,
    activeBook?.audioPath,
    listenSession?.book_id,
    listenSession?.source_path,
    playing,
    caps?.local_machine,
    stagingPath,
    liveBusyKey,
    finishedBusyPath,
  ]);

  const continueListening = useMemo(
    () =>
      bookModels
        .filter(
          (b) =>
            (b.hasAudio || b.source === "folder_source") &&
            !b.finished &&
            typeof b.playbackProgress === "number" &&
            b.playbackProgress > 0 &&
            !["running", "pending", "paused"].includes(b.status),
        )
        .sort((a, b) => (b.lastPlayedAt ?? 0) - (a.lastPlayedAt ?? 0))
        .slice(0, 3),
    [bookModels],
  );

  const statusCounts = useMemo(() => {
    const ready = bookModels.filter((b) => ["completed", "ready"].includes(b.status)).length;
    const source = bookModels.filter((b) => b.status === "folder_source").length;
    const active = bookModels.filter((b) => ["pending", "running", "paused"].includes(b.status)).length;
    const finished = bookModels.filter((b) => Boolean(b.finished)).length;
    return { all: bookModels.length, ready, source, active, finished };
  }, [bookModels]);

  const filteredBooks = useMemo(() => {
    const q = search.trim().toLowerCase();
    const matched = bookModels.filter((b) => {
      if (statusFilter === "active") {
        if (!["pending", "running", "paused"].includes(b.status)) return false;
      } else if (statusFilter === "ready") {
        if (!["completed", "ready"].includes(b.status)) return false;
      } else if (statusFilter === "source") {
        if (b.status !== "folder_source") return false;
      } else if (statusFilter === "finished") {
        if (!b.finished) return false;
      }
      if (!q) return true;
      const hay =
        `${b.title} ${b.author || ""} ${b.voiceLabel || ""} ${b.folderName || ""}`.toLowerCase();
      return hay.includes(q);
    });
    return sortLibraryBooks(matched, sortBy);
  }, [bookModels, search, statusFilter, sortBy]);

  const isLoading =
    (folderBooksLoading && !libraryBooksData) ||
    (foldersLoading && !foldersData);
  const anyRefreshing = folderBooksFetching || foldersFetching || jobsFetching;

  const refreshLibrary = () => {
    void refetchBooks();
    void refetchJobs();
    void refetchFolders();
  };

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      {/* Header Row */}
      <PageHeader
        title={STRINGS.library.title}
        subtitle={
          !isLoading && bookModels.length > 0
            ? `${statusCounts.ready} ${statusCounts.ready === 1 ? "audiobook" : "audiobooks"} · ${statusCounts.source} ${statusCounts.source === 1 ? "book" : "books"}${folders.length > 0 ? ` across ${folders.length} ${folders.length === 1 ? "folder" : "folders"}` : ""}`
            : STRINGS.library.subtitle
        }
        actions={
          <>
            <Button
              size="sm"
              variant="ghost"
              onClick={refreshLibrary}
              title="Refresh library"
              aria-label="Refresh library"
              className="min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
            >
              <RefreshCw
                className={cn(
                  "h-3.5 w-3.5",
                  anyRefreshing && "animate-spin motion-reduce:animate-none",
                )}
                aria-hidden="true"
              />
            </Button>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => setFoldersModalOpen(true)}
            >
              <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />
              {STRINGS.library.foldersButton}
              {folders.length > 0 && (
                <span className="ml-0.5 text-[11px] font-mono tabular-nums text-[var(--c-ink-3)]">
                  ({folders.length})
                </span>
              )}
            </Button>
            <Button
              size="sm"
              variant="accent"
              onClick={() => setAddModalOpen(true)}
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              {STRINGS.library.addBooks}
            </Button>
          </>
        }
      />

      {/* Retryable query errors and non-blocking folder notices */}
      {(scanWarnings.length > 0 || jobsError || foldersError || booksError) && (
        <div className="space-y-2">
          {scanWarnings.length > 0 && (
            <Alert
              tone={scanHasErrors ? "danger" : "warning"}
              title={scanHasErrors ? "Some folders could not be scanned" : "Folder notice"}
              action={
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={folderBooksFetching}
                  onClick={() => void refetchBooks()}
                >
                  {folderBooksFetching && (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                  )}
                  Scan again
                </Button>
              }
            >
              <div className="space-y-0.5">
                {scanWarnings.map((warning, index) => (
                  <p key={`${index}-${warning}`}>{warning}</p>
                ))}
              </div>
            </Alert>
          )}
          {jobsError && (
            <Alert
              tone="danger"
              title="Could not load active conversions"
              action={
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={jobsFetching}
                  onClick={() => void refetchJobs()}
                >
                  {jobsFetching && (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                  )}
                  Retry
                </Button>
              }
            >
              <p>
                {errorMessage(
                  jobsQueryError,
                  "Active conversion jobs could not be loaded.",
                )}
              </p>
            </Alert>
          )}
          {foldersError && (
            <Alert
              tone="danger"
              title="Could not load book folders"
              action={
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={foldersFetching}
                  onClick={() => void refetchFolders()}
                >
                  {foldersFetching && (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                  )}
                  Retry
                </Button>
              }
            >
              <p>
                {errorMessage(
                  foldersQueryError,
                  "Your linked book folders could not be loaded.",
                )}
              </p>
            </Alert>
          )}
          {booksError && (
            <Alert
              tone="danger"
              title="Could not load library books"
              action={
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={folderBooksFetching}
                  onClick={() => void refetchBooks()}
                >
                  {folderBooksFetching && (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                  )}
                  Retry
                </Button>
              }
            >
              <p>
                {errorMessage(
                  booksQueryError,
                  "Books in your linked folders could not be scanned.",
                )}
              </p>
            </Alert>
          )}
        </div>
      )}

      {/* Lightweight Continue Reading Row */}
      {continueListening.length > 0 && !search.trim() && statusFilter === "all" && (
        <section className="space-y-2.5">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
            Continue Reading
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {continueListening.map((book) => {
              const pct = Math.round((book.playbackProgress ?? 0) * 100);
              const leftLabel =
                book.remainingSeconds && book.remainingSeconds > 0
                  ? formatDuration(book.remainingSeconds)
                  : "";
              const bookTheme = resolveBookTheme({
                title: book.title,
                author: book.author,
                extension: book.extension,
                kind: book.source,
              });
              return (
                <div
                  key={`resume-${book.id}`}
                  data-book-theme={bookTheme.id}
                  className="flex items-center gap-3.5 rounded-lg bg-[var(--c-surface)]/80 p-3.5 transition-colors hover:bg-[var(--c-surface)]"
                >
                  {book.detailUrl ? (
                    <Link
                      to={book.detailUrl}
                      className="shrink-0 rounded-sm ds-focus"
                      aria-label={`Open ${book.title}`}
                    >
                      <BookCover
                        title={book.title}
                        author={book.author}
                        coverUrl={book.coverUrl}
                        extension={book.extension}
                        kind={book.source}
                        themeId={bookTheme.id}
                        size="list"
                        decorative
                      />
                    </Link>
                  ) : (
                    <BookCover
                      title={book.title}
                      author={book.author}
                      coverUrl={book.coverUrl}
                      extension={book.extension}
                      kind={book.source}
                      themeId={bookTheme.id}
                      size="list"
                      decorative
                    />
                  )}
                  <div className="min-w-0 flex-1 space-y-1.5">
                    <div className="truncate text-[13.5px] font-medium text-[var(--c-ink)]">
                      {book.title}
                    </div>
                    <div className="truncate text-[11.5px] tabular-nums text-[var(--c-ink-3)]">
                      {pct}%
                      {book.savedChapterTitle ? ` · ${book.savedChapterTitle}` : ""}
                      {leftLabel ? ` · ${leftLabel} left` : ""}
                    </div>
                    <ProgressBar
                      value={book.playbackProgress ?? 0}
                      accent
                      label={`Reading progress for ${book.title}`}
                      valueText={`${pct}%`}
                      className="h-1"
                    />
                    <div className="flex items-center gap-2 pt-0.5">
                      {book.onPlay ? (
                        <Button
                          size="sm"
                          variant="primary"
                          onClick={book.onPlay}
                          className={cn(
                            "rounded-md px-2.5 text-xs",
                            book.isPlayingThis &&
                              "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-local-hover)]",
                          )}
                        >
                          {book.isPlayingThis ? (
                            <>
                              <Pause className="h-3 w-3" aria-hidden="true" />
                              Pause
                            </>
                          ) : (
                            <>
                              <Play className="h-3 w-3 fill-current" aria-hidden="true" />
                              {STRINGS.library.resume}
                            </>
                          )}
                        </Button>
                      ) : book.onReadLive ? (
                        <Button
                          size="sm"
                          variant="primary"
                          disabled={book.isOpeningLive}
                          onClick={book.onReadLive}
                          className={cn(
                            "rounded-md px-2.5 text-xs",
                            book.isPlayingThis &&
                              "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-local-hover)]",
                          )}
                        >
                          {book.isOpeningLive ? (
                            <Loader2 className="h-3 w-3 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                          ) : (
                            <Play className="h-3 w-3 fill-current" aria-hidden="true" />
                          )}
                          {book.isPlayingThis ? "Reading" : STRINGS.library.resume}
                        </Button>
                      ) : null}
                      {book.readerUrl && (
                        <ButtonLink
                          to={book.readerUrl}
                          size="sm"
                          variant="ghost"
                          className="rounded-md px-2 text-xs"
                        >
                          <BookOpen className="h-3 w-3" aria-hidden="true" />
                          Read
                        </ButtonLink>
                      )}
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* Search + categories, grouped with compact spacing */}
      <div className="space-y-3">
      {/* Search above the categories (shared SearchInput). */}
      <SearchInput
        value={search}
        onChange={setSearch}
        placeholder={STRINGS.library.searchPlaceholder}
        aria-label={STRINGS.library.searchPlaceholder}
      />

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
              { value: "all", label: `${STRINGS.library.filterAll} (${statusCounts.all})` },
              { value: "ready", label: `${STRINGS.library.filterReady} (${statusCounts.ready})` },
              { value: "source", label: `${STRINGS.library.filterBooks} (${statusCounts.source})` },
              ...(statusCounts.active > 0
                ? [{ value: "active", label: `${STRINGS.library.filterInProgress} (${statusCounts.active})` }]
                : []),
              ...(statusCounts.finished > 0
                ? [{ value: "finished", label: `${STRINGS.library.filterFinished} (${statusCounts.finished})` }]
                : []),
            ]}
          />
        </div>

        <div className="flex flex-wrap items-center gap-2 py-3">
          {folders.length > 1 && (
            <Select
              value={folderFilter}
              onChange={(e) => setFolderFilter(e.target.value)}
              aria-label="Filter by book folder"
              className="w-48 shrink-0"
            >
              <option value="all">{STRINGS.library.allSources}</option>
              {folders.map((f) => (
                <option key={f.path} value={f.path}>
                  {f.name} ({f.book_count + f.audiobook_count})
                </option>
              ))}
            </Select>
          )}

          <Select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as LibrarySortOption)}
            aria-label="Sort library"
            className="w-40 shrink-0"
          >
            <option value="recent">Recently updated</option>
            <option value="title">Title (A-Z)</option>
            <option value="author">Author (A-Z)</option>
          </Select>

          <SegmentedControl
            ariaLabel="Library view"
            size="sm"
            className="w-auto shrink-0"
            buttonClassName="px-2"
            value={viewMode}
            onChange={(v) => setViewMode(v as "list" | "grid")}
            options={[
              { value: "list", icon: <List className="h-3.5 w-3.5" aria-hidden="true" />, ariaLabel: "List view", title: "List view" },
              { value: "grid", icon: <LayoutGrid className="h-3.5 w-3.5" aria-hidden="true" />, ariaLabel: "Grid view", title: "Grid view" },
            ]}
          />
        </div>
      </div>
      </div>

      {/* Book List / Grid / Empty State */}
      {isLoading ? (
        <Card className="overflow-hidden">
          <div className="flex items-center gap-2 border-b border-[var(--c-border)] px-4 py-3 text-xs text-[var(--c-ink-3)]">
            <Loader2
              className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none text-[var(--c-accent)]"
              aria-hidden="true"
            />
            <span>Scanning book folders...</span>
          </div>
          <SkeletonRows rows={5} label="Scanning book folders..." />
        </Card>
      ) : booksError && !libraryBooksData ? null : foldersError &&
        !foldersData &&
        bookModels.length === 0 ? null : folders.length === 0 &&
        bookModels.length === 0 ? (
        <EmptyState
          icon={<FolderPlus className="h-6 w-6" />}
          title={STRINGS.library.emptyTitle}
          description={STRINGS.library.emptyDescription}
          action={
            <div className="flex flex-wrap justify-center gap-2.5">
              <Button variant="accent" onClick={() => setAddModalOpen(true)}>
                <Plus className="h-4 w-4" aria-hidden="true" />
                {STRINGS.library.addBooks}
              </Button>
              <Button variant="secondary" onClick={() => setFoldersModalOpen(true)}>
                <FolderOpen className="h-4 w-4" aria-hidden="true" />
                {STRINGS.library.linkFolder}
              </Button>
            </div>
          }
        />
      ) : bookModels.length === 0 && scanWarnings.length > 0 ? (
        <EmptyState
          icon={<AlertTriangle className="h-6 w-6" />}
          title="Library scan incomplete"
          description="Some linked folders could not be scanned. Review the notices above, check folder access, then scan again."
          action={
            <Button variant="secondary" onClick={() => void refetchBooks()}>
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
              Scan again
            </Button>
          }
        />
      ) : bookModels.length === 0 ? (
        <EmptyState
          icon={<FolderOpen className="h-6 w-6" />}
          title="No books found in your folders"
          description="Add EPUB, PDF, text files, or saved audiobooks to your linked folders, or create a new audiobook."
          action={
            <div className="flex flex-wrap justify-center gap-2.5">
              <Button variant="accent" onClick={() => setAddModalOpen(true)}>
                <Plus className="h-4 w-4" aria-hidden="true" />
                {STRINGS.library.addBooks}
              </Button>
              <Button variant="secondary" onClick={() => setFoldersModalOpen(true)}>
                <FolderOpen className="h-4 w-4" aria-hidden="true" />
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
        <div className="grid grid-cols-2 gap-x-5 gap-y-8 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5">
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
        subtitle="Abogen scans these folders for your books and audiobooks. You can also upload books directly via Add Books."
        maxWidth="max-w-xl"
      >
        <BookFoldersManager
          folders={folders}
          loading={foldersLoading && !foldersData}
          error={
            foldersError
              ? errorMessage(foldersQueryError, "Failed to load book folders.")
              : null
          }
          onRetry={() => void refetchFolders()}
          onFolderRemoved={(path) => {
            if (folderFilter === path) setFolderFilter("all");
          }}
        />
      </Modal>

      <AddToLibraryModal
        open={addModalOpen}
        onClose={() => setAddModalOpen(false)}
        folders={folders}
        foldersLoading={foldersLoading && !foldersData}
        foldersError={
          foldersError
            ? errorMessage(foldersQueryError, "Failed to load book folders.")
            : null
        }
        onRetryFolders={() => void refetchFolders()}
        onFolderRemoved={(path) => {
          if (folderFilter === path) setFolderFilter("all");
        }}
      />
    </div>
  );
}
