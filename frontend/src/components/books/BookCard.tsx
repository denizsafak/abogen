import React from "react";
import { Link } from "react-router-dom";
import {
  BookOpen,
  Check,
  CheckCheck,
  FolderOpen,
  Headphones,
  Loader2,
  Pause,
  Play,
  PlusCircle,
  Radio,
  RotateCcw,
  Trash2,
} from "lucide-react";
import { STRINGS, t } from "../../i18n/strings";
import { formatDuration, formatShortDate } from "../../lib/format";
import { BookCover } from "./BookCover";
import {
  ActionMenu,
  Badge,
  Button,
  ButtonLink,
  ProgressBar,
  StatusBadge,
  cn,
  type ActionMenuItem,
} from "../ui";

export interface BookCardModel {
  id: string;
  bookId: string;
  path?: string;
  source: "job" | "folder_audiobook" | "folder_source";
  title: string;
  author?: string;
  coverUrl?: string | null;
  status: string;
  extension?: string;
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
  isOpeningLive?: boolean;
  finished?: boolean;
  finishedBusy?: boolean;
  onToggleFinished?: () => void;
  onPlay?: () => void;
  onReadLive?: () => void;
  onStage?: () => void;
  onReveal?: () => void;
  onDelete?: () => void;
  onRetry?: () => void;
}

/**
 * Minimal, scannable Library row (default) or grid item.
 * Shows an inline loading indicator strictly while a book is actively processing.
 */
export const BookCard = React.memo(function BookCard({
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

  const durationLabel =
    book.durationSeconds && book.durationSeconds > 0
      ? formatDuration(book.durationSeconds)
      : "";
  const dateLabel = formatShortDate(book.createdAt);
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

  const progressPct = Math.round((book.progress ?? 0) * 100);
  const playbackPct = Math.round((book.playbackProgress ?? 0) * 100);

  const coverNode = (size: "sm" | "md") => {
    const cover = (
      <BookCover
        title={book.title}
        author={book.author}
        coverUrl={book.coverUrl}
        size={size}
        decorative
      />
    );
    const targetUrl = book.detailUrl || book.readerUrl;
    if (targetUrl) {
      return (
        <Link
          to={targetUrl}
          className="shrink-0 rounded-xs ds-focus"
          tabIndex={-1}
          aria-hidden="true"
        >
          {cover}
        </Link>
      );
    }
    return <div className="shrink-0">{cover}</div>;
  };

  const titleLink = (className: string) => {
    if (book.detailUrl) {
      return (
        <Link
          to={book.detailUrl}
          className={cn(className, "rounded-sm ds-focus hover:underline")}
        >
          {book.title}
        </Link>
      );
    }
    if (book.readerUrl) {
      return (
        <Link
          to={book.readerUrl}
          className={cn(className, "rounded-sm ds-focus hover:underline")}
        >
          {book.title}
        </Link>
      );
    }
    return <span className={className}>{book.title}</span>;
  };

  const buildOverflowItems = (): ActionMenuItem[] => {
    const items: ActionMenuItem[] = [];
    if (book.source === "folder_source" && book.onStage) {
      items.push({
        id: "stage",
        label: STRINGS.library.stageInStudio,
        icon: <PlusCircle className="h-3.5 w-3.5" aria-hidden="true" />,
        onSelect: book.onStage,
        disabled: book.isStaging,
      });
    }
    if (book.onToggleFinished) {
      items.push({
        id: "finished",
        label: book.finished ? STRINGS.library.unmarkFinished : STRINGS.library.markFinished,
        icon: book.finished ? (
          <CheckCheck className="h-3.5 w-3.5" aria-hidden="true" />
        ) : (
          <Check className="h-3.5 w-3.5" aria-hidden="true" />
        ),
        onSelect: book.onToggleFinished,
        disabled: book.finishedBusy,
      });
    }
    if (book.onReveal) {
      items.push({
        id: "reveal",
        label: "Reveal in Folder",
        icon: <FolderOpen className="h-3.5 w-3.5" aria-hidden="true" />,
        onSelect: book.onReveal,
      });
    }
    if (book.onDelete) {
      items.push({
        id: "delete",
        label: STRINGS.library.removeFromLibrary,
        icon: <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />,
        onSelect: book.onDelete,
        destructive: true,
      });
    }
    return items;
  };

  const overflowItems = buildOverflowItems();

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
          <Pause className="h-3.5 w-3.5" aria-hidden="true" />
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
        <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
        {hasResume ? STRINGS.library.resume : STRINGS.library.playBook}
      </Button>
    );
  };

  if (viewMode === "list") {
    return (
      <div className="group flex flex-wrap items-center justify-between gap-4 rounded-md px-3 py-3 -mx-3 transition-colors hover:bg-[var(--c-hover)]">
        <div className="flex min-w-0 flex-1 items-center gap-3.5">
          {coverNode("sm")}
          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              {titleLink("truncate text-[14px] font-medium text-[var(--c-ink)]")}
              {book.source === "folder_source" && book.extension && (
                <Badge>{book.extension.replace(".", "").toUpperCase()}</Badge>
              )}
              {book.finished && (
                <Badge tone="success">
                  <CheckCheck className="h-3 w-3" aria-hidden="true" />
                  {STRINGS.library.finished}
                </Badge>
              )}
              {isProcessing && (
                <span className="inline-flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--c-accent)]">
                  <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                  <span>
                    {book.status === "pending"
                      ? "Waiting in queue"
                      : `Adding to library · ${progressPct}%`}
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
                <span className="truncate tabular-nums">{metaParts.join(" · ")}</span>
              )}
            </div>

            {isActive && (
              <div className="pt-1 space-y-1 max-w-md">
                <ProgressBar
                  value={book.progress ?? 0}
                  accent
                  label={`Conversion progress for ${book.title}`}
                  valueText={`${progressPct}%`}
                />
                <div className="flex items-center justify-between gap-3 text-[11px] text-[var(--c-ink-3)]">
                  <span className="truncate">
                    {book.currentChapter || (book.status === "pending" ? "Queued" : "Preparing audio...")}
                  </span>
                  {book.etrStr && (
                    <span className="shrink-0 font-mono tabular-nums">{book.etrStr} left</span>
                  )}
                </div>
              </div>
            )}

            {!isActive && hasResume && (
              <div className="pt-1 flex items-center gap-2.5 max-w-xs">
                <div className="flex-1">
                  <ProgressBar
                    value={book.playbackProgress ?? 0}
                    accent
                    label={`Listening progress for ${book.title}`}
                    valueText={`${playbackPct}% listened`}
                    className="h-1"
                  />
                </div>
                <span className="text-[11px] font-mono tabular-nums text-[var(--c-ink-3)]">
                  {playbackPct}%
                </span>
              </div>
            )}

            {book.warning && (
              <p className="text-[11px] text-[var(--c-warning)] line-clamp-1">{book.warning}</p>
            )}
            {book.error && (
              <p className="text-xs text-[var(--c-danger)] line-clamp-1">{book.error}</p>
            )}
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          {(book.status === "running" || book.status === "paused") && book.readerUrl && (
            <ButtonLink to={book.readerUrl} size="sm" variant="accent">
              <Headphones className="h-3.5 w-3.5" aria-hidden="true" />
              {STRINGS.library.listenLive}
            </ButtonLink>
          )}
          {renderPrimaryPlayButton(false)}
          {isReady && book.readerUrl && (
            <ButtonLink to={book.readerUrl} size="sm" variant="secondary">
              <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
              {STRINGS.library.readBook}
            </ButtonLink>
          )}
          {book.source === "folder_source" && book.onReadLive && (
            <Button
              size="sm"
              variant="primary"
              disabled={book.isOpeningLive}
              onClick={book.onReadLive}
            >
              {book.isOpeningLive ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
              ) : (
                <Radio className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {book.isOpeningLive ? "Opening..." : STRINGS.library.readLive}
            </Button>
          )}
          {book.source === "folder_source" && book.onStage && (
            <Button
              size="sm"
              variant="secondary"
              disabled={book.isStaging}
              onClick={book.onStage}
            >
              {book.isStaging ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
              ) : (
                <PlusCircle className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {book.isStaging ? "Opening..." : STRINGS.library.convertBook}
            </Button>
          )}
          {(book.status === "failed" || book.status === "cancelled") && book.onRetry && (
            <Button size="sm" variant="secondary" onClick={book.onRetry}>
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              {STRINGS.library.retry}
            </Button>
          )}
          {overflowItems.length > 0 && (
            <ActionMenu
              items={overflowItems}
              ariaLabel={`More actions for ${book.title}`}
              orientation="vertical"
            />
          )}
        </div>
      </div>
    );
  }

  return (
    <article className="group flex flex-col justify-between rounded-lg border border-[var(--c-border)]/70 p-4 transition-colors hover:bg-[var(--c-hover)]/45">
      <div className="space-y-3">
        <div className="flex items-start gap-3.5">
          {coverNode("md")}

          <div className="min-w-0 flex-1 space-y-1">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0 space-y-1">
                {titleLink("line-clamp-2 text-[14.5px] font-semibold leading-snug text-[var(--c-ink)]")}
                <div className="flex flex-wrap items-center gap-1.5">
                  {book.source === "folder_source" && book.extension && (
                    <Badge>{book.extension.replace(".", "").toUpperCase()}</Badge>
                  )}
                  {book.finished && (
                    <Badge tone="success">
                      <CheckCheck className="h-3 w-3" aria-hidden="true" />
                      {STRINGS.library.finished}
                    </Badge>
                  )}
                </div>
              </div>
              {isProcessing && <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin motion-reduce:animate-none text-[var(--c-accent)]" aria-hidden="true" />}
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
              <p className="line-clamp-2 pt-0.5 text-[11.5px] tabular-nums text-[var(--c-ink-3)]">
                {metaParts.join(" · ")}
              </p>
            )}
          </div>
        </div>

        {isActive && (
          <div className="space-y-1 pt-1">
            <ProgressBar
              value={book.progress ?? 0}
              accent
              label={`Conversion progress for ${book.title}`}
              valueText={`${progressPct}%`}
            />
            <div className="flex items-center justify-between gap-2 text-[11px] text-[var(--c-ink-3)]">
              <span className="truncate">
                {progressPct}%
                {book.currentChapter ? ` · ${book.currentChapter}` : ""}
              </span>
              {book.etrStr && (
                <span className="shrink-0 font-mono tabular-nums">{book.etrStr} left</span>
              )}
            </div>
          </div>
        )}

        {!isActive && hasResume && (
          <div className="flex items-center gap-2 pt-1">
            <div className="flex-1">
              <ProgressBar
                value={book.playbackProgress ?? 0}
                accent
                label={`Listening progress for ${book.title}`}
                valueText={`${playbackPct}% listened`}
                className="h-1"
              />
            </div>
            <span className="text-[10.5px] font-mono tabular-nums text-[var(--c-ink-3)]">
              {playbackPct}%
            </span>
          </div>
        )}

        {book.warning && (
          <p className="text-[11px] text-[var(--c-warning)] line-clamp-2">{book.warning}</p>
        )}
        {book.error && (
          <p className="text-[11.5px] text-[var(--c-danger)] line-clamp-2">{book.error}</p>
        )}
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-1.5 border-t border-[var(--c-border)]/70 pt-3">
        {(book.status === "running" || book.status === "paused") && book.readerUrl && (
          <ButtonLink to={book.readerUrl} size="sm" variant="accent" className="flex-1">
            <Headphones className="h-3.5 w-3.5" aria-hidden="true" />
            {STRINGS.library.listenLive}
          </ButtonLink>
        )}
        {renderPrimaryPlayButton(true)}
        {isReady && book.readerUrl && (
          <ButtonLink to={book.readerUrl} size="sm" variant="secondary">
            <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
            {STRINGS.library.readBook}
          </ButtonLink>
        )}
        {book.source === "folder_source" && book.onReadLive && (
          <Button
            size="sm"
            variant="primary"
            disabled={book.isOpeningLive}
            onClick={book.onReadLive}
            className="flex-1"
          >
            {book.isOpeningLive ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
            ) : (
              <Radio className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {book.isOpeningLive ? "Opening..." : STRINGS.library.readLive}
          </Button>
        )}
        {book.source === "folder_source" && book.onStage && (
          <Button
            size="sm"
            variant="secondary"
            disabled={book.isStaging}
            onClick={book.onStage}
          >
            {book.isStaging ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
            ) : (
              <PlusCircle className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {book.isStaging ? "Opening..." : STRINGS.library.convertBook}
          </Button>
        )}
        {(book.status === "failed" || book.status === "cancelled") && book.onRetry && (
          <Button
            size="sm"
            variant="secondary"
            onClick={book.onRetry}
            className="flex-1"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            {STRINGS.library.retry}
          </Button>
        )}
        {overflowItems.length > 0 && (
          <ActionMenu
            items={overflowItems}
            ariaLabel={`More actions for ${book.title}`}
            orientation="horizontal"
          />
        )}
      </div>
    </article>
  );
});
