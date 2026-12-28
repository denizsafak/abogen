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
import { resolveBookTheme } from "../../lib/bookTheme";
import { formatDuration } from "../../lib/format";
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

const SOFT_BUTTON_CLASS =
  "border-transparent bg-[var(--c-hover)] text-[var(--c-ink)] hover:bg-[var(--c-border-strong)]/40";

/**
 * Minimal, borderless Library bookshelf item (grid) or clean row (list).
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
    !book.finished &&
    typeof book.playbackProgress === "number" &&
    book.playbackProgress > 0 &&
    book.playbackProgress < 1;

  const durationLabel =
    book.durationSeconds && book.durationSeconds > 0
      ? formatDuration(book.durationSeconds)
      : "";
  const chaptersLabel =
    book.chapterCount && book.chapterCount > 1
      ? t(STRINGS.library.chaptersCount, { count: book.chapterCount })
      : book.chapterCount === 1
        ? STRINGS.library.oneChapter
        : "";

  const formatTag =
    book.source === "folder_source" && book.extension
      ? book.extension.replace(".", "").toUpperCase()
      : "";
  const metaParts = [
    book.author,
    durationLabel || chaptersLabel,
    formatTag,
  ].filter(Boolean);
  const bookTheme = resolveBookTheme({
    title: book.title,
    author: book.author,
    extension: book.extension,
    kind: book.source,
  });

  const progressPct = Math.round((book.progress ?? 0) * 100);
  const playbackPct = Math.round((book.playbackProgress ?? 0) * 100);

  const coverNode = (size: "list" | "fill", className?: string) => {
    const cover = (
      <BookCover
        title={book.title}
        author={book.author}
        coverUrl={book.coverUrl}
        extension={book.extension}
        kind={book.source}
        themeId={bookTheme.id}
        size={size}
        className={className}
        decorative
      />
    );
    const targetUrl = book.detailUrl || book.readerUrl;
    if (targetUrl) {
      return (
        <Link
          to={targetUrl}
          className={cn(
            "block shrink-0 rounded-md ds-focus transition-opacity group-hover:opacity-95",
            size === "fill" && "w-full",
          )}
          tabIndex={-1}
          aria-hidden="true"
        >
          {cover}
        </Link>
      );
    }
    return <div className={cn("shrink-0", size === "fill" && "w-full")}>{cover}</div>;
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

  const renderPrimaryPlayButton = (compact = false) => {
    if (!book.hasAudio || !book.onPlay) return null;
    if (book.isPlayingThis) {
      return (
        <Button
          size="sm"
          variant="primary"
          onClick={book.onPlay}
          className={cn(
            "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-local-hover)]",
            compact && "flex-1 px-2.5",
          )}
        >
          <Pause className="h-3.5 w-3.5" aria-hidden="true" />
          Pause
        </Button>
      );
    }
    return (
      <Button
        size="sm"
        variant="ghost"
        onClick={book.onPlay}
        className={cn(SOFT_BUTTON_CLASS, compact && "flex-1 px-2.5")}
      >
        <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
        {hasResume ? STRINGS.library.resume : STRINGS.library.playBook}
      </Button>
    );
  };

  if (viewMode === "list") {
    return (
      <div
        data-book-theme={bookTheme.id}
        className="group flex flex-wrap items-center justify-between gap-4 rounded-md px-2 py-3 transition-colors hover:bg-[var(--c-hover)]"
      >
        <div className="flex min-w-0 flex-1 items-center gap-4">
          {coverNode("list")}
          <div className="min-w-0 flex-1 space-y-0.5">
            <div className="flex flex-wrap items-center gap-2">
              {titleLink("truncate text-[14.5px] font-semibold text-[var(--c-ink)]")}
              {book.finished && (
                <Badge tone="success">
                  <CheckCheck className="h-3 w-3" aria-hidden="true" />
                  {STRINGS.library.finished}
                </Badge>
              )}
              {isProcessing && (
                <span className="inline-flex items-center gap-1.5 text-[11.5px] font-medium text-[var(--c-ink-2)]">
                  <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                  <span className="tabular-nums">
                    {book.status === "pending"
                      ? "Queued"
                      : `${progressPct}%`}
                  </span>
                </span>
              )}
              {isPausedJob && <StatusBadge status="paused" />}
              {(book.status === "failed" || book.status === "cancelled") && (
                <StatusBadge status={book.status} />
              )}
            </div>

            {metaParts.length > 0 && (
              <div className="truncate text-xs tabular-nums text-[var(--c-ink-3)]">
                {metaParts.join(" · ")}
              </div>
            )}

            {isActive && (
              <div className="max-w-sm space-y-1 pt-1.5">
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
              <div className="flex max-w-sm items-center gap-2.5 pt-1.5">
                <div className="w-28 shrink-0">
                  <ProgressBar
                    value={book.playbackProgress ?? 0}
                    accent
                    label={`Reading progress for ${book.title}`}
                    valueText={`${playbackPct}%`}
                    className="h-1.5"
                  />
                </div>
                <span className="truncate text-[11.5px] font-medium tabular-nums text-[var(--c-ink-2)]">
                  {playbackPct}%
                  {book.savedChapterTitle ? ` · ${book.savedChapterTitle}` : ""}
                </span>
              </div>
            )}

            {book.warning && (
              <p className="line-clamp-1 pt-0.5 text-[11px] text-[var(--c-warning)]">{book.warning}</p>
            )}
            {book.error && (
              <p className="line-clamp-1 pt-0.5 text-xs text-[var(--c-danger)]">{book.error}</p>
            )}
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          {(book.status === "running" || book.status === "paused") && book.readerUrl && (
            <ButtonLink to={book.readerUrl} size="sm" variant="primary">
              <Headphones className="h-3.5 w-3.5" aria-hidden="true" />
              {STRINGS.library.listenLive}
            </ButtonLink>
          )}
          {renderPrimaryPlayButton(false)}
          {isReady && book.readerUrl && (
            <ButtonLink to={book.readerUrl} size="sm" variant="ghost">
              <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
              {STRINGS.library.readBook}
            </ButtonLink>
          )}
          {book.source === "folder_source" && book.onReadLive && (
            <Button
              size="sm"
              variant={book.isPlayingThis ? "primary" : "ghost"}
              disabled={book.isOpeningLive}
              onClick={book.onReadLive}
              className={cn(
                book.isPlayingThis
                  ? "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-local-hover)]"
                  : SOFT_BUTTON_CLASS,
              )}
            >
              {book.isOpeningLive ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
              ) : (
                <Radio className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {book.isOpeningLive
                ? "Opening..."
                : book.isPlayingThis
                  ? "Reading"
                  : hasResume
                    ? STRINGS.library.resume
                    : STRINGS.library.readLive}
            </Button>
          )}
          {(book.status === "failed" || book.status === "cancelled") && book.onRetry && (
            <Button size="sm" variant="ghost" className={SOFT_BUTTON_CLASS} onClick={book.onRetry}>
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
    <article
      data-book-theme={bookTheme.id}
      className="group flex min-w-0 flex-col"
    >
      {/* Prominent Borderless Hero Cover */}
      <div className="relative w-full overflow-hidden rounded-md">
        {coverNode("fill")}
        {!isActive && hasResume && (
          <div
            role="progressbar"
            aria-label={`Reading progress for ${book.title}`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={playbackPct}
            aria-valuetext={`${playbackPct}%`}
            className="pointer-events-none absolute inset-x-0 bottom-0 h-1.5 bg-black/35"
          >
            <div
              className="h-full bg-[var(--c-local)] transition-[width] duration-[var(--duration-normal)] ease-[var(--ease-out)]"
              style={{ width: `${playbackPct}%` }}
            />
          </div>
        )}
        {(isProcessing || isPausedJob || book.finished) && (
          <div className="pointer-events-none absolute right-2 top-2 flex flex-col items-end gap-1">
            {isProcessing && (
              <span className="inline-flex items-center gap-1 rounded-full bg-[var(--c-surface)]/90 px-2 py-0.5 text-[10.5px] font-medium tabular-nums text-[var(--c-ink)]">
                <Loader2 className="h-3 w-3 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                {book.status === "pending" ? "Queued" : `${progressPct}%`}
              </span>
            )}
            {isPausedJob && <StatusBadge status="paused" />}
            {book.finished && (
              <Badge tone="success">
                <CheckCheck className="h-3 w-3" aria-hidden="true" />
                {STRINGS.library.finished}
              </Badge>
            )}
          </div>
        )}
      </div>

      {/* Minimal Metadata Directly on Canvas */}
      <div className="mt-2.5 flex-1 space-y-1">
        {titleLink("line-clamp-2 break-words text-[13.5px] font-semibold leading-snug text-[var(--c-ink)]")}
        {metaParts.length > 0 && (
          <p className="truncate text-xs tabular-nums text-[var(--c-ink-3)]">
            {metaParts.join(" · ")}
          </p>
        )}
        {(book.status === "failed" || book.status === "cancelled") && (
          <div className="pt-0.5">
            <StatusBadge status={book.status} />
          </div>
        )}

        {isActive && (
          <div className="space-y-1 pt-1">
            <ProgressBar
              value={book.progress ?? 0}
              accent
              label={`Conversion progress for ${book.title}`}
              valueText={`${progressPct}%`}
              className="h-1"
            />
            {book.etrStr && (
              <p className="font-mono text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                {book.etrStr} left
              </p>
            )}
          </div>
        )}

        {!isActive && hasResume && (
          <p className="truncate text-[11.5px] font-medium tabular-nums text-[var(--c-ink-2)]">
            {playbackPct}%
            {book.savedChapterTitle ? ` · ${book.savedChapterTitle}` : ""}
          </p>
        )}

        {book.warning && (
          <p className="line-clamp-1 text-[11px] text-[var(--c-warning)]">{book.warning}</p>
        )}
        {book.error && (
          <p className="line-clamp-1 text-[11px] text-[var(--c-danger)]">{book.error}</p>
        )}
      </div>

      {/* Quiet Borderless Action Row */}
      <div className="mt-2 flex items-center gap-1">
        {(book.status === "running" || book.status === "paused") && book.readerUrl && (
          <ButtonLink to={book.readerUrl} size="sm" variant="ghost" className={cn(SOFT_BUTTON_CLASS, "flex-1 px-2.5")}>
            <Headphones className="h-3.5 w-3.5" aria-hidden="true" />
            {STRINGS.library.listenLive}
          </ButtonLink>
        )}
        {renderPrimaryPlayButton(true)}
        {book.source === "folder_source" && book.onReadLive && (
          <Button
            size="sm"
            variant={book.isPlayingThis ? "primary" : "ghost"}
            disabled={book.isOpeningLive}
            onClick={book.onReadLive}
            className={cn(
              "flex-1 px-2.5",
              book.isPlayingThis
                ? "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-local-hover)]"
                : SOFT_BUTTON_CLASS,
            )}
          >
            {book.isOpeningLive ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
            ) : (
              <Radio className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {book.isOpeningLive
              ? "Opening..."
              : book.isPlayingThis
                ? "Reading"
                : hasResume
                  ? STRINGS.library.resume
                  : STRINGS.library.readLive}
          </Button>
        )}
        {(book.status === "failed" || book.status === "cancelled") && book.onRetry && (
          <Button
            size="sm"
            variant="ghost"
            onClick={book.onRetry}
            className={cn(SOFT_BUTTON_CLASS, "flex-1 px-2.5")}
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            {STRINGS.library.retry}
          </Button>
        )}
        {isReady && book.readerUrl && (
          <ButtonLink
            to={book.readerUrl}
            size="sm"
            variant="ghost"
            aria-label={`Read ${book.title}`}
            title={STRINGS.library.readBook}
            className="px-2"
          >
            <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
          </ButtonLink>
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
