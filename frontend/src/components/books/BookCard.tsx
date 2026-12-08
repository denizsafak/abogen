import { Link } from "react-router-dom";
import {
  BookOpen,
  Check,
  CheckCheck,
  Headphones,
  Loader2,
  Pause,
  Play,
  PlusCircle,
  RotateCcw,
} from "lucide-react";
import { STRINGS, t } from "../../i18n/strings";
import { BookCover } from "./BookCover";
import { Badge, Button, ProgressBar, StatusBadge, cn } from "../ui";

export interface BookCardModel {
  id: string;
  bookId: string;
  source: "job" | "folder_audiobook" | "folder_source";
  title: string;
  author?: string;
  coverUrl?: string | null;
  status: string;
  progress?: number;
  playbackProgress?: number;
  lastPlayedAt?: number;
  savedChapterTitle?: string;
  remainingSeconds?: number;
  isPlayingThis?: boolean;
  currentChapter?: string;
  etrStr?: string;
  durationSeconds?: number | null;
  chapterCount?: number | null;
  voiceLabel?: string;
  folderName?: string;
  createdAt?: number;
  error?: string | null;
  warning?: string | null;
  detailUrl?: string;
  readerUrl?: string;
  hasAudio?: boolean;
  isStaging?: boolean;
  finished?: boolean;
  finishedBusy?: boolean;
  onToggleFinished?: () => void;
  onPlay?: () => void;
  onStage?: () => void;
  onRetry?: () => void;
}

export function formatDurationShort(seconds?: number | null): string {
  if (!seconds || seconds <= 0) return "";
  const totalMins = Math.max(1, Math.round(seconds / 60));
  const hrs = Math.floor(totalMins / 60);
  const mins = totalMins % 60;
  if (hrs > 0) return `${hrs}h ${mins}m`;
  return `${mins}m`;
}

function formatDateShort(ts?: number): string {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/**
 * Minimal, scannable Library row (default) or grid item.
 * Shows an inline loading indicator strictly while a book is actively processing.
 */
export function BookCard({
  book,
  viewMode,
}: {
  book: BookCardModel;
  viewMode: "grid" | "list";
}) {
  const isProcessing = book.status === "running" || book.status === "pending";
  const isPausedJob = book.status === "paused";
  const isActive = isProcessing || isPausedJob;
  const isReady = book.status === "completed" || book.status === "ready";
  const hasResume =
    typeof book.playbackProgress === "number" &&
    book.playbackProgress > 0.005 &&
    book.playbackProgress < 0.99;

  const durationLabel = formatDurationShort(book.durationSeconds);
  const dateLabel = formatDateShort(book.createdAt);
  const chaptersLabel =
    book.chapterCount && book.chapterCount > 1
      ? t(STRINGS.library.chaptersCount, { count: book.chapterCount })
      : book.chapterCount === 1
        ? STRINGS.library.oneChapter
        : "";

  const metaParts = [
    durationLabel,
    chaptersLabel,
    book.voiceLabel,
    book.folderName,
    dateLabel,
  ].filter(Boolean);

  const coverNode = (size: "sm" | "md") => {
    const img = (
      <BookCover
        title={book.title}
        author={book.author}
        coverUrl={book.coverUrl}
        size={size}
      />
    );
    const targetUrl = book.detailUrl || book.readerUrl;
    if (targetUrl) {
      return (
        <Link to={targetUrl} className="shrink-0">
          {img}
        </Link>
      );
    }
    return <div className="shrink-0">{img}</div>;
  };

  const titleLink = (className: string) => {
    if (book.detailUrl) {
      return (
        <Link to={book.detailUrl} className={cn(className, "hover:underline")}>
          {book.title}
        </Link>
      );
    }
    if (book.readerUrl) {
      return (
        <Link to={book.readerUrl} className={cn(className, "hover:underline")}>
          {book.title}
        </Link>
      );
    }
    return <span className={className}>{book.title}</span>;
  };

  const renderFinishedToggle = (fullWidth = false) => {
    if (!book.onToggleFinished) return null;
    return (
      <Button
        size="sm"
        variant={book.finished ? "secondary" : "ghost"}
        className={cn(fullWidth && "flex-1")}
        disabled={book.finishedBusy}
        aria-pressed={Boolean(book.finished)}
        aria-label={book.finished ? STRINGS.library.unmarkFinished : STRINGS.library.markFinished}
        title={book.finished ? STRINGS.library.unmarkFinished : STRINGS.library.markFinished}
        onClick={book.onToggleFinished}
      >
        {book.finishedBusy ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
        ) : book.finished ? (
          <CheckCheck className="h-3.5 w-3.5" />
        ) : (
          <Check className="h-3.5 w-3.5" />
        )}
        {book.finished ? STRINGS.library.finished : STRINGS.library.markFinished}
      </Button>
    );
  };

  const renderPrimaryPlayButton = (fullWidth = false) => {
    if (!book.hasAudio || !book.onPlay) return null;
    if (book.isPlayingThis) {
      return (
        <Button
          size="sm"
          variant="primary"
          onClick={book.onPlay}
          className={cn(fullWidth && "flex-1")}
        >
          <Pause className="h-3.5 w-3.5" />
          Pause
        </Button>
      );
    }
    return (
      <Button
        size="sm"
        variant={hasResume ? "accent" : "primary"}
        onClick={book.onPlay}
        className={cn(fullWidth && "flex-1")}
      >
        <Play className="h-3.5 w-3.5 fill-current" />
        {hasResume ? STRINGS.library.resume : STRINGS.library.playBook}
      </Button>
    );
  };

  if (viewMode === "list") {
    return (
      <div className="group flex flex-wrap items-center justify-between gap-4 rounded-xl px-3 py-3 -mx-3 transition-colors hover:bg-[var(--c-hover)]">
        <div className="flex min-w-0 flex-1 items-center gap-3.5">
          {coverNode("sm")}
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              {titleLink("truncate text-[14px] font-medium text-[var(--c-ink)]")}
              {book.finished && (
                <Badge tone="success">
                  <CheckCheck className="h-3 w-3" aria-hidden="true" />
                  {STRINGS.library.finished}
                </Badge>
              )}
              {isProcessing && (
                <span className="inline-flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--c-accent)]">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  <span>
                    {book.status === "pending"
                      ? "Waiting in queue"
                      : `Adding to library · ${Math.round((book.progress ?? 0) * 100)}%`}
                  </span>
                </span>
              )}
              {isPausedJob && <StatusBadge status="paused" />}
              {(book.status === "failed" || book.status === "cancelled") && (
                <StatusBadge status={book.status} />
              )}
            </div>

            <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-[var(--c-ink-3)]">
              {book.author && (
                <span className="truncate text-[var(--c-ink-2)]">{book.author}</span>
              )}
              {book.author && metaParts.length > 0 && <span aria-hidden="true">·</span>}
              {metaParts.length > 0 && (
                <span className="truncate">{metaParts.join(" · ")}</span>
              )}
            </div>

            {isActive && (
              <div className="pt-1 space-y-1 max-w-md">
                <ProgressBar value={book.progress ?? 0} accent />
                <div className="flex items-center justify-between gap-3 text-[11px] text-[var(--c-ink-3)]">
                  <span className="truncate">
                    {book.currentChapter || (book.status === "pending" ? "Queued" : "Preparing audio...")}
                  </span>
                  {book.etrStr && <span className="shrink-0 font-mono">{book.etrStr} left</span>}
                </div>
              </div>
            )}

            {!isActive && hasResume && (
              <div className="pt-1 flex items-center gap-2.5 max-w-xs">
                <div className="h-1 flex-1 overflow-hidden rounded-full bg-[var(--c-border-strong)]/60">
                  <div
                    className="h-full rounded-full bg-[var(--c-accent)]"
                    style={{
                      width: `${Math.round((book.playbackProgress ?? 0) * 100)}%`,
                    }}
                  />
                </div>
                <span className="text-[11px] font-mono text-[var(--c-ink-3)]">
                  {Math.round((book.playbackProgress ?? 0) * 100)}%
                </span>
              </div>
            )}

            {book.warning && (
              <p className="text-[11px] text-amber-500 line-clamp-1">{book.warning}</p>
            )}
            {book.error && (
              <p className="text-xs text-red-500 line-clamp-1">{book.error}</p>
            )}
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          {(book.status === "running" || book.status === "paused") && book.readerUrl && (
            <Link to={book.readerUrl}>
              <Button size="sm" variant="accent">
                <Headphones className="h-3.5 w-3.5" />
                {STRINGS.library.listenLive}
              </Button>
            </Link>
          )}
          {renderPrimaryPlayButton(false)}
          {renderFinishedToggle(false)}
          {isReady && book.readerUrl && (
            <Link to={book.readerUrl}>
              <Button size="sm" variant="secondary">
                <BookOpen className="h-3.5 w-3.5" />
                {STRINGS.library.readBook}
              </Button>
            </Link>
          )}
          {book.source === "folder_source" && book.onStage && (
            <Button
              size="sm"
              variant="secondary"
              disabled={book.isStaging}
              onClick={book.onStage}
            >
              {book.isStaging ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <PlusCircle className="h-3.5 w-3.5" />
              )}
              {book.isStaging ? "Opening..." : STRINGS.library.stageInStudio}
            </Button>
          )}
          {(book.status === "failed" || book.status === "cancelled") && book.onRetry && (
            <Button size="sm" variant="secondary" onClick={book.onRetry}>
              <RotateCcw className="h-3.5 w-3.5" />
              {STRINGS.library.retry}
            </Button>
          )}
        </div>
      </div>
    );
  }

  return (
    <article className="group flex flex-col justify-between rounded-2xl border border-[var(--c-border)]/70 p-4 transition-colors hover:bg-[var(--c-hover)]/45">
      <div className="space-y-3">
        <div className="flex items-start gap-3.5">
          {coverNode("md")}

          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0 space-y-1">
                {titleLink("line-clamp-2 text-[14.5px] font-semibold leading-snug text-[var(--c-ink)]")}
                {book.finished && (
                  <Badge tone="success">
                    <CheckCheck className="h-3 w-3" aria-hidden="true" />
                    {STRINGS.library.finished}
                  </Badge>
                )}
              </div>
              {isProcessing && (
                <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-[var(--c-accent)]" />
              )}
              {(isPausedJob || book.status === "failed" || book.status === "cancelled") && (
                <StatusBadge status={book.status} />
              )}
            </div>

            {book.author && (
              <div className="truncate text-xs text-[var(--c-ink-2)]">
                {book.author}
              </div>
            )}

            {metaParts.length > 0 && (
              <p className="line-clamp-2 pt-0.5 text-[11.5px] text-[var(--c-ink-3)]">
                {metaParts.join(" · ")}
              </p>
            )}
          </div>
        </div>

        {isActive && (
          <div className="space-y-1 pt-1">
            <ProgressBar value={book.progress ?? 0} accent />
            <div className="flex items-center justify-between gap-2 text-[11px] text-[var(--c-ink-3)]">
              <span className="truncate">
                {Math.round((book.progress ?? 0) * 100)}%
                {book.currentChapter ? ` · ${book.currentChapter}` : ""}
              </span>
              {book.etrStr && (
                <span className="shrink-0 font-mono">{book.etrStr} left</span>
              )}
            </div>
          </div>
        )}

        {!isActive && hasResume && (
          <div className="flex items-center gap-2 pt-1">
            <div className="h-1 flex-1 overflow-hidden rounded-full bg-[var(--c-border-strong)]/60">
              <div
                className="h-full rounded-full bg-[var(--c-accent)]"
                style={{
                  width: `${Math.round((book.playbackProgress ?? 0) * 100)}%`,
                }}
              />
            </div>
            <span className="text-[10.5px] font-mono text-[var(--c-ink-3)]">
              {Math.round((book.playbackProgress ?? 0) * 100)}%
            </span>
          </div>
        )}

        {book.warning && (
          <p className="text-[11px] text-amber-500 line-clamp-2">{book.warning}</p>
        )}
        {book.error && (
          <p className="text-[11.5px] text-red-500 line-clamp-2">{book.error}</p>
        )}
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-1.5 border-t border-[var(--c-border)]/70 pt-3">
        {(book.status === "running" || book.status === "paused") && book.readerUrl && (
          <Link to={book.readerUrl} className="flex-1">
            <Button size="sm" variant="accent" className="w-full">
              <Headphones className="h-3.5 w-3.5" />
              {STRINGS.library.listenLive}
            </Button>
          </Link>
        )}
        {renderPrimaryPlayButton(true)}
        {renderFinishedToggle(true)}
        {isReady && book.readerUrl && (
          <Link to={book.readerUrl}>
            <Button size="sm" variant="secondary">
              <BookOpen className="h-3.5 w-3.5" />
              {STRINGS.library.readBook}
            </Button>
          </Link>
        )}
        {book.source === "folder_source" && book.onStage && (
          <Button
            size="sm"
            variant="secondary"
            disabled={book.isStaging}
            onClick={book.onStage}
            className="w-full"
          >
            {book.isStaging ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <PlusCircle className="h-3.5 w-3.5" />
            )}
            {book.isStaging ? "Opening..." : STRINGS.library.stageInStudio}
          </Button>
        )}
        {(book.status === "failed" || book.status === "cancelled") && book.onRetry && (
          <Button
            size="sm"
            variant="secondary"
            onClick={book.onRetry}
            className="flex-1"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            {STRINGS.library.retry}
          </Button>
        )}
      </div>
    </article>
  );
}
