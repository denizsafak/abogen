import type { NavItem } from "epubjs";
import type { ReaderChapter } from "../../api/types";
import { Card, cn } from "../ui";

function formatClock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

interface ReaderTocProps {
  chapters: ReaderChapter[];
  epubToc: NavItem[];
  useEpubToc: boolean;
  currentTime: number;
  isLive: boolean;
  onSelectChapterTime: (startSeconds: number) => void;
  onSelectEpubHref: (href: string) => void;
}

export function ReaderToc({
  chapters,
  epubToc,
  useEpubToc,
  currentTime,
  isLive,
  onSelectChapterTime,
  onSelectEpubHref,
}: ReaderTocProps) {
  return (
    <Card className="flex w-64 shrink-0 flex-col overflow-hidden">
      <div className="border-b border-[var(--c-border)] px-3.5 py-2.5 text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
        Table of Contents
      </div>
      <div className="flex-1 overflow-y-auto p-2 space-y-0.5">
        {useEpubToc && epubToc.length > 0 ? (
          epubToc.map((item, idx) => (
            <button
              key={`${item.href}-${idx}`}
              type="button"
              onClick={() => onSelectEpubHref(item.href)}
              className="block w-full truncate rounded-xl px-2.5 py-2 text-left text-xs text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
            >
              {item.label}
            </button>
          ))
        ) : chapters.length === 0 ? (
          <p className="p-3 text-xs text-[var(--c-ink-3)]">
            {isLive ? "Preparing chapters..." : "Single continuous track"}
          </p>
        ) : (
          chapters.map((ch, idx) => {
            const active = currentTime >= ch.start && currentTime <= (ch.end || Infinity);
            return (
              <button
                key={`${ch.index}-${idx}`}
                type="button"
                onClick={() => onSelectChapterTime(ch.start)}
                className={cn(
                  "flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-left text-xs transition-colors cursor-pointer",
                  active
                    ? "bg-[var(--c-accent-soft)] text-[var(--c-accent)] font-medium"
                    : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
                )}
              >
                <span className="truncate">{ch.title || `Chapter ${idx + 1}`}</span>
                <span className="shrink-0 font-mono text-[10.5px] opacity-80">
                  {formatClock(ch.start)}
                </span>
              </button>
            );
          })
        )}
      </div>
    </Card>
  );
}
