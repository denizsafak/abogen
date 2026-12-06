import { Link } from "react-router-dom";
import {
  ArrowLeft,
  BookOpen,
  Download,
  List,
  Search,
  Sparkles,
  Type,
  X,
} from "lucide-react";
import { Badge, Button, Input, cn } from "../ui";

export type ReaderPaperTheme = "app" | "paper" | "sepia" | "night";
export type ReaderViewMode = "synced" | "epub";
export type ReaderWidth = "compact" | "comfortable" | "wide";

interface ReaderToolbarProps {
  jobId: string;
  title: string;
  isLive: boolean;
  progress: number;
  hasEpub: boolean;
  hasAudioUrl: boolean;
  viewMode: ReaderViewMode;
  onViewModeChange: (mode: ReaderViewMode) => void;
  tocOpen: boolean;
  onToggleToc: () => void;
  paperTheme: ReaderPaperTheme;
  onPaperThemeChange: (theme: ReaderPaperTheme) => void;
  fontFamily: "serif" | "sans";
  onFontFamilyChange: (font: "serif" | "sans") => void;
  fontSizePx: number;
  onFontSizeChange: (size: number) => void;
  widthMode: ReaderWidth;
  onWidthModeChange: (w: ReaderWidth) => void;
  searchOpen: boolean;
  onToggleSearch: () => void;
  searchQuery: string;
  onSearchQueryChange: (q: string) => void;
  matchCount: number;
  activeMatchIdx: number;
  onNextMatch: () => void;
}

export function ReaderToolbar({
  jobId,
  title,
  isLive,
  progress,
  hasEpub,
  hasAudioUrl,
  viewMode,
  onViewModeChange,
  tocOpen,
  onToggleToc,
  paperTheme,
  onPaperThemeChange,
  fontFamily,
  onFontFamilyChange,
  fontSizePx,
  onFontSizeChange,
  widthMode,
  onWidthModeChange,
  searchOpen,
  onToggleSearch,
  searchQuery,
  onSearchQueryChange,
  matchCount,
  activeMatchIdx,
  onNextMatch,
}: ReaderToolbarProps) {
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2">
        <div className="flex min-w-0 items-center gap-2">
          <Link to={`/jobs/${encodeURIComponent(jobId)}`}>
            <Button size="sm" variant="ghost" title="Back to conversion details">
              <ArrowLeft className="h-4 w-4" />
            </Button>
          </Link>
          <Button
            size="sm"
            variant={tocOpen ? "secondary" : "ghost"}
            onClick={onToggleToc}
            title="Toggle chapters"
          >
            <List className="h-4 w-4" />
            <span className="hidden sm:inline">Chapters</span>
          </Button>
          <h1 className="truncate text-sm font-semibold text-[var(--c-ink)]">{title}</h1>
          {isLive ? (
            <Badge tone="accent">
              <span className="h-1.5 w-1.5 rounded-full bg-[var(--c-accent)] live-pulse-dot" />
              Live · {Math.round(progress * 100)}%
            </Badge>
          ) : (
            <Badge tone="success">Ready</Badge>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {hasEpub && (
            <div className="inline-flex rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/60 p-0.5">
              <button
                type="button"
                onClick={() => onViewModeChange("synced")}
                className={cn(
                  "inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer",
                  viewMode === "synced"
                    ? "bg-[var(--c-surface)] text-[var(--c-ink)] shadow-sm"
                    : "text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                )}
              >
                <Sparkles className="h-3 w-3" />
                Synced Book
              </button>
              <button
                type="button"
                onClick={() => onViewModeChange("epub")}
                className={cn(
                  "inline-flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer",
                  viewMode === "epub"
                    ? "bg-[var(--c-surface)] text-[var(--c-ink)] shadow-sm"
                    : "text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                )}
              >
                <BookOpen className="h-3 w-3" />
                EPUB View
              </button>
            </div>
          )}

          {viewMode === "synced" && (
            <>
              <div
                className="hidden sm:inline-flex items-center gap-1 rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/50 p-0.5"
                title="Page reading theme"
              >
                {(
                  [
                    ["app", "Auto"],
                    ["paper", "Paper"],
                    ["sepia", "Sepia"],
                    ["night", "Night"],
                  ] as const
                ).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    onClick={() => onPaperThemeChange(id)}
                    className={cn(
                      "rounded-lg px-2 py-1 text-[11px] font-medium transition-colors cursor-pointer",
                      paperTheme === id
                        ? "bg-[var(--c-surface)] text-[var(--c-ink)] shadow-sm"
                        : "text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <Button
                size="sm"
                variant="ghost"
                onClick={() =>
                  onFontFamilyChange(fontFamily === "serif" ? "sans" : "serif")
                }
                title={`Switch to ${fontFamily === "serif" ? "Sans-serif" : "Book Serif"} font`}
              >
                <Type className="h-3.5 w-3.5" />
                <span className="hidden md:inline">
                  {fontFamily === "serif" ? "Serif" : "Sans"}
                </span>
              </Button>

              <div className="inline-flex items-center rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)]">
                <button
                  type="button"
                  onClick={() => onFontSizeChange(Math.max(14, fontSizePx - 2))}
                  className="px-2 py-1 text-xs font-medium text-[var(--c-ink-2)] hover:text-[var(--c-ink)] cursor-pointer"
                  title="Decrease text size"
                >
                  A-
                </button>
                <span className="px-1 font-mono text-[11px] text-[var(--c-ink-3)]">
                  {fontSizePx}
                </span>
                <button
                  type="button"
                  onClick={() => onFontSizeChange(Math.min(28, fontSizePx + 2))}
                  className="px-2 py-1 text-xs font-medium text-[var(--c-ink-2)] hover:text-[var(--c-ink)] cursor-pointer"
                  title="Increase text size"
                >
                  A+
                </button>
              </div>

              <select
                value={widthMode}
                onChange={(e) => onWidthModeChange(e.target.value as ReaderWidth)}
                aria-label="Reading column width"
                className="hidden lg:block h-8 rounded-xl border border-[var(--c-border)] bg-[var(--c-surface)] px-2 text-xs text-[var(--c-ink)]"
              >
                <option value="compact">Narrow</option>
                <option value="comfortable">Comfortable</option>
                <option value="wide">Wide</option>
              </select>

              <Button
                size="sm"
                variant={searchOpen ? "secondary" : "ghost"}
                onClick={onToggleSearch}
                title="Find in book"
              >
                <Search className="h-3.5 w-3.5" />
              </Button>
            </>
          )}

          {hasAudioUrl && (
            <a
              href={`/api/jobs/${encodeURIComponent(jobId)}/artifacts/audio`}
              download
            >
              <Button size="sm" variant="secondary" title="Download full audiobook">
                <Download className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">Download</span>
              </Button>
            </a>
          )}
        </div>
      </div>

      {searchOpen && viewMode === "synced" && (
        <div className="flex items-center gap-2 rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2">
          <Search className="h-3.5 w-3.5 text-[var(--c-ink-3)]" />
          <Input
            autoFocus
            value={searchQuery}
            onChange={(e) => onSearchQueryChange(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") onNextMatch();
            }}
            placeholder="Find words or quotes in this book..."
            className="h-8 flex-1 border-none bg-transparent text-xs focus:bg-transparent"
          />
          {searchQuery && (
            <span className="font-mono text-[11px] text-[var(--c-ink-3)]">
              {matchCount === 0 ? "0 matches" : `${activeMatchIdx + 1} / ${matchCount}`}
            </span>
          )}
          {matchCount > 0 && (
            <Button size="sm" variant="secondary" onClick={onNextMatch}>
              Next
            </Button>
          )}
          <Button size="sm" variant="ghost" onClick={onToggleSearch}>
            <X className="h-3.5 w-3.5" />
          </Button>
        </div>
      )}
    </div>
  );
}
