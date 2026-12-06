import { Link } from "react-router-dom";
import {
  BookOpen,
  Clock,
  FolderOpen,
  Headphones,
  Layers,
  Mic2,
  Play,
  RotateCcw,
} from "lucide-react";
import { STRINGS, t } from "../../i18n/strings";
import { BookCover } from "./BookCover";
import { Button, ProgressBar, StatusBadge, cn } from "../ui";

export interface BookCardModel {
  id: string;
  source: "job" | "folder_audiobook" | "folder_source";
  title: string;
  author?: string;
  coverUrl?: string | null;
  status: string;
  progress?: number;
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

function formatDurationShort(seconds?: number | null): string {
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
 * Rich audiobook card supporting both grid and list layouts, cover art,
 * metadata, inline generation progress, and clear status badges.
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
  const durationLabel = formatDurationShort(book.durationSeconds);
  const dateLabel = formatDateShort(book.createdAt);
  const chaptersLabel =
    book.chapterCount && book.chapterCount > 1
      ? t(STRINGS.library.chaptersCount, { count: book.chapterCount })
      : book.chapterCount === 1
        ? STRINGS.library.oneChapter
        : "";

  if (viewMode === "list") {
    return (
      <div className="group flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] p-3.5 transition-colors hover:border-[var(--c-border-strong)]">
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
                  className="truncate text-[14px] font-semibold text-[var(--c-ink)] hover:underline"
                >
                  {book.title}
                </Link>
              ) : (
                <span className="truncate text-[14px] font-semibold text-[var(--c-ink)]">
                  {book.title}
                </span>
              )}
              {book.source === "job" && <StatusBadge status={book.status} />}
              {book.folderName && (
                <span className="inline-flex items-center gap-1 rounded-full bg-[var(--c-elevated)] px-2 py-0.5 text-[10.5px] text-[var(--c-ink-2)]">
                  <FolderOpen className="h-3 w-3" />
                  {book.folderName}
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-[var(--c-ink-2)]">
              {book.author && <span className="truncate">{book.author}</span>}
              {durationLabel && (
                <span className="inline-flex items-center gap-1">
                  <Clock className="h-3 w-3 text-[var(--c-ink-3)]" />
                  {durationLabel}
                </span>
              )}
              {chaptersLabel && <span>{chaptersLabel}</span>}
              {book.voiceLabel && (
                <span className="inline-flex items-center gap-1">
                  <Mic2 className="h-3 w-3 text-[var(--c-ink-3)]" />
                  {book.voiceLabel}
                </span>
              )}
              {dateLabel && <span className="text-[var(--c-ink-3)]">{dateLabel}</span>}
            </div>

            {isActive && (
              <div className="pt-1 space-y-1 max-w-md">
                <ProgressBar value={book.progress ?? 0} accent />
                <div className="flex items-center justify-between text-[11px] text-[var(--c-ink-2)]">
                  <span className="truncate">
                    {Math.round((book.progress ?? 0) * 100)}%
                    {book.currentChapter ? ` · ${book.currentChapter}` : ""}
                  </span>
                  {book.etrStr && <span className="font-mono">ETR {book.etrStr}</span>}
                </div>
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
          {book.hasAudio && book.onPlay && (
            <Button size="sm" variant="primary" onClick={book.onPlay}>
              <Play className="h-3.5 w-3.5" />
              {STRINGS.library.playBook}
            </Button>
          )}
          {isReady && book.readerUrl && (
            <Link to={book.readerUrl}>
              <Button size="sm" variant="secondary">
                <BookOpen className="h-3.5 w-3.5" />
                {STRINGS.library.readBook}
              </Button>
            </Link>
          )}
          {book.source === "folder_source" && book.onStage && (
            <Button size="sm" variant="accent" onClick={book.onStage}>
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
    <div
      className={cn(
        "group flex flex-col justify-between rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] p-4 transition-all hover:border-[var(--c-border-strong)]"
      )}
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
          ) : (
            <BookCover
              title={book.title}
              author={book.author}
              coverUrl={book.coverUrl}
              size="md"
            />
          )}

          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex items-start justify-between gap-2">
              {book.status !== "folder_source" && (
                <StatusBadge
                  status={book.source === "folder_audiobook" ? "ready" : book.status}
                />
              )}
              {book.folderName && (
                <span className="inline-flex max-w-28 items-center gap-1 truncate rounded-full bg-[var(--c-elevated)] px-2 py-0.5 text-[10.5px] text-[var(--c-ink-2)]">
                  <FolderOpen className="h-3 w-3 shrink-0" />
                  <span className="truncate">{book.folderName}</span>
                </span>
              )}
            </div>

            {book.detailUrl ? (
              <Link
                to={book.detailUrl}
                className="line-clamp-2 text-[14.5px] font-semibold leading-snug text-[var(--c-ink)] hover:underline"
              >
                {book.title}
              </Link>
            ) : (
              <h3 className="line-clamp-2 text-[14.5px] font-semibold leading-snug text-[var(--c-ink)]">
                {book.title}
              </h3>
            )}

            {book.author && (
              <div className="truncate text-xs text-[var(--c-ink-2)]">{book.author}</div>
            )}

            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 pt-0.5 text-[11.5px] text-[var(--c-ink-2)]">
              {durationLabel && <span>{durationLabel}</span>}
              {chaptersLabel && <span>{chaptersLabel}</span>}
              {book.voiceLabel && (
                <span className="truncate max-w-32 text-[var(--c-ink-3)]">
                  {book.voiceLabel}
                </span>
              )}
              {dateLabel && <span className="text-[var(--c-ink-3)]">{dateLabel}</span>}
            </div>
          </div>
        </div>

        {isActive && (
          <div className="rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/45 p-2.5 space-y-1.5">
            <ProgressBar value={book.progress ?? 0} accent />
            <div className="flex items-center justify-between gap-2 text-[11px] text-[var(--c-ink-2)]">
              <span className="truncate">
                {Math.round((book.progress ?? 0) * 100)}%
                {book.currentChapter ? ` · ${book.currentChapter}` : ""}
              </span>
              {book.etrStr && <span className="shrink-0 font-mono">ETR {book.etrStr}</span>}
            </div>
          </div>
        )}

        {book.error && (
          <div className="rounded-xl bg-red-500/10 px-2.5 py-1.5 text-[11.5px] text-red-500 line-clamp-2">
            {book.error}
          </div>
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
        {book.hasAudio && book.onPlay && (
          <Button size="sm" variant="primary" onClick={book.onPlay} className="flex-1">
            <Play className="h-3.5 w-3.5" />
            {STRINGS.library.playBook}
          </Button>
        )}
        {isReady && book.readerUrl && (
          <Link to={book.readerUrl}>
            <Button size="sm" variant="secondary">
              <BookOpen className="h-3.5 w-3.5" />
              {STRINGS.library.readBook}
            </Button>
          </Link>
        )}
        {book.source === "folder_source" && book.onStage && (
          <Button size="sm" variant="accent" onClick={book.onStage} className="w-full">
            <Layers className="h-3.5 w-3.5" />
            {STRINGS.library.stageInStudio}
          </Button>
        )}
        {book.status === "failed" && book.onRetry && (
          <Button size="sm" variant="secondary" onClick={book.onRetry} className="flex-1">
            <RotateCcw className="h-3.5 w-3.5" />
            {STRINGS.library.retry}
          </Button>
        )}
      </div>
    </div>
  );
}
