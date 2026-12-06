import { Link } from "react-router-dom";
import {
  BookOpen,
  Headphones,
  Layers,
  Pause,
  Play,
  RotateCcw,
} from "lucide-react";
import { STRINGS, t } from "../../i18n/strings";
import { Squircle } from "../../lib/squircle";
import { BookCover } from "./BookCover";
import { Button, ProgressBar, StatusBadge, cn } from "../ui";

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
  detailUrl?: string;
  readerUrl?: string;
  hasAudio?: boolean;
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
 * Editorial audiobook item supporting both clean grid cards and hairline list rows
 * with unified Play / Resume / Pause / Read controls and progress tracking.
 */
export function BookCard({
  book,
  viewMode,
}: {
  book: BookCardModel;
  viewMode: "grid" | "list";
}) {
  const isActive = ["running", "pending", "paused"].includes(book.status);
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
      <div className="group flex flex-wrap items-center justify-between gap-4 rounded-xl px-2.5 py-3.5 -mx-2.5 transition-colors hover:bg-[var(--c-hover)]/50">
        <div className="flex min-w-0 flex-1 items-center gap-3.5">
          <BookCover
            title={book.title}
            author={book.author}
            coverUrl={book.coverUrl}
            size="sm"
          />
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              {book.detailUrl ? (
                <Link
                  to={book.detailUrl}
                  className="truncate text-sm font-medium text-[var(--c-ink)] hover:underline"
                >
                  {book.title}
                </Link>
              ) : book.readerUrl ? (
                <Link
                  to={book.readerUrl}
                  className="truncate text-sm font-medium text-[var(--c-ink)] hover:underline"
                >
                  {book.title}
                </Link>
              ) : (
                <span className="truncate text-sm font-medium text-[var(--c-ink)]">
                  {book.title}
                </span>
              )}
              {isActive && <StatusBadge status={book.status} />}
              {book.status === "failed" && <StatusBadge status="failed" />}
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
                <div className="flex items-center justify-between text-[11px] text-[var(--c-ink-3)]">
                  <span className="truncate">
                    {Math.round((book.progress ?? 0) * 100)}%
                    {book.currentChapter ? ` · ${book.currentChapter}` : ""}
                  </span>
                  {book.etrStr && <span className="font-mono">ETR {book.etrStr}</span>}
                </div>
              </div>
            )}

            {!isActive && hasResume && (
              <div className="pt-1 flex items-center gap-2.5 max-w-sm">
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
          {isReady && book.readerUrl && (
            <Link to={book.readerUrl}>
              <Button size="sm" variant="secondary">
                <BookOpen className="h-3.5 w-3.5" />
                {STRINGS.library.readBook}
              </Button>
            </Link>
          )}
          {book.source === "folder_source" && book.onStage && (
            <Button size="sm" variant="secondary" onClick={book.onStage}>
              <Layers className="h-3.5 w-3.5" />
              {STRINGS.library.stageInStudio}
            </Button>
          )}
          {book.status === "failed" && book.onRetry && (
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
    <Squircle
      as="article"
      radius={16}
      borderWidth={1}
      borderColor="var(--c-border)"
      className="group flex flex-col justify-between bg-[var(--c-surface)] p-4 transition-colors"
    >
      <div className="space-y-3">
        <div className="flex items-start gap-3.5">
          {book.detailUrl ? (
            <Link to={book.detailUrl} className="shrink-0">
              <BookCover
                title={book.title}
                author={book.author}
                coverUrl={book.coverUrl}
                size="md"
              />
            </Link>
          ) : book.readerUrl ? (
            <Link to={book.readerUrl} className="shrink-0">
              <BookCover
                title={book.title}
                author={book.author}
                coverUrl={book.coverUrl}
                size="md"
              />
            </Link>
          ) : (
            <BookCover
              title={book.title}
              author={book.author}
              coverUrl={book.coverUrl}
              size="md"
            />
          )}

          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex items-start justify-between gap-2">
              {book.detailUrl ? (
                <Link
                  to={book.detailUrl}
                  className="line-clamp-2 text-[14.5px] font-semibold leading-snug text-[var(--c-ink)] hover:underline"
                >
                  {book.title}
                </Link>
              ) : book.readerUrl ? (
                <Link
                  to={book.readerUrl}
                  className="line-clamp-2 text-[14.5px] font-semibold leading-snug text-[var(--c-ink)] hover:underline"
                >
                  {book.title}
                </Link>
              ) : (
                <h3 className="line-clamp-2 text-[14.5px] font-semibold leading-snug text-[var(--c-ink)]">
                  {book.title}
                </h3>
              )}
              {(isActive || book.status === "failed") && (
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
                <span className="shrink-0 font-mono">ETR {book.etrStr}</span>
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
            onClick={book.onStage}
            className="w-full"
          >
            <Layers className="h-3.5 w-3.5" />
            {STRINGS.library.stageInStudio}
          </Button>
        )}
        {book.status === "failed" && book.onRetry && (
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
    </Squircle>
  );
}
