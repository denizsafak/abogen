import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, Headphones, Loader2 } from "lucide-react";
import type { ReaderChapter, ReaderCue } from "../../api/types";
import { Button, cn } from "../ui";
import type { ReaderPaperTheme, ReaderWidth } from "./ReaderToolbar";

interface ReaderTranscriptProps {
  title: string;
  chapters: ReaderChapter[];
  cues: ReaderCue[];
  currentTime: number;
  playing: boolean;
  isLive: boolean;
  followAlong: boolean;
  paperTheme: ReaderPaperTheme;
  fontFamily: "serif" | "sans";
  fontSizePx: number;
  widthMode: ReaderWidth;
  searchQuery: string;
  activeMatchCueId: number | null;
  onSeekToTime: (seconds: number) => void;
}

const PAPER_CLASSES: Record<ReaderPaperTheme, string> = {
  app: "bg-[var(--c-surface)] text-[var(--c-ink)] border-[var(--c-border)]",
  paper: "bg-[#fcfbf8] text-[#1c1917] border-[#e7e2d8]",
  sepia: "bg-[#f4ecd8] text-[#3d3020] border-[#dfd2b5]",
  night: "bg-[#111214] text-[#e7e7ea] border-[#26282d]",
};

const WIDTH_CLASSES: Record<ReaderWidth, string> = {
  compact: "max-w-xl",
  comfortable: "max-w-2xl",
  wide: "max-w-4xl",
};

export function ReaderTranscript({
  title,
  chapters,
  cues,
  currentTime,
  playing,
  isLive,
  followAlong,
  paperTheme,
  fontFamily,
  fontSizePx,
  widthMode,
  searchQuery,
  activeMatchCueId,
  onSeekToTime,
}: ReaderTranscriptProps) {
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const cueRefs = useRef<Map<number, HTMLSpanElement>>(new Map());
  const [userScrolledAway, setUserScrolledAway] = useState(false);

  const activeCueId = useMemo(() => {
    if (cues.length === 0) return null;
    const hit = cues.find((c) => currentTime >= c.start && currentTime <= c.end);
    if (hit) return hit.id;
    let lastPassed: ReaderCue | null = null;
    for (const c of cues) {
      if (c.start <= currentTime) lastPassed = c;
      else break;
    }
    return lastPassed?.id ?? cues[0].id;
  }, [cues, currentTime]);

  // Auto-scroll to active spoken sentence unless user manually scrolled away
  useEffect(() => {
    if (!followAlong || userScrolledAway || activeCueId === null) return;
    const el = cueRefs.current.get(activeCueId);
    if (el) {
      el.scrollIntoView({ behavior: playing ? "smooth" : "auto", block: "center" });
    }
  }, [activeCueId, followAlong, userScrolledAway, playing]);

  // Scroll to search match
  useEffect(() => {
    if (activeMatchCueId === null) return;
    const el = cueRefs.current.get(activeMatchCueId);
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [activeMatchCueId]);

  const groupedChapters = useMemo(() => {
    if (cues.length === 0) return [];
    const byChapter = new Map<number, ReaderCue[]>();
    for (const cue of cues) {
      const idx = cue.chapter_index ?? 0;
      const arr = byChapter.get(idx) ?? [];
      arr.push(cue);
      byChapter.set(idx, arr);
    }
    return Array.from(byChapter.entries())
      .sort((a, b) => a[0] - b[0])
      .map(([chapterIndex, items]) => {
        const chMeta = chapters.find((c) => c.index === chapterIndex);
        return {
          chapterIndex,
          title: chMeta?.title || (chapterIndex === 0 ? title : `Chapter ${chapterIndex + 1}`),
          cues: items,
        };
      });
  }, [cues, chapters, title]);

  const normalizedSearch = searchQuery.trim().toLowerCase();

  return (
    <div
      ref={scrollContainerRef}
      onWheel={() => {
        if (followAlong && playing) setUserScrolledAway(true);
      }}
      onTouchMove={() => {
        if (followAlong && playing) setUserScrolledAway(true);
      }}
      className={cn(
        "relative flex-1 overflow-y-auto rounded-2xl border px-5 py-8 sm:px-10 sm:py-12 transition-colors",
        PAPER_CLASSES[paperTheme]
      )}
    >
      <article
        className={cn(
          "mx-auto space-y-8",
          WIDTH_CLASSES[widthMode],
          fontFamily === "serif" ? "reader-prose" : "reader-sans"
        )}
        style={{ fontSize: `${fontSizePx}px` }}
      >
        {groupedChapters.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-20 text-center space-y-3">
            <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-[var(--c-accent-soft)] text-[var(--c-accent)]">
              {isLive ? (
                <Loader2 className="h-5 w-5 animate-spin" />
              ) : (
                <Headphones className="h-5 w-5" />
              )}
            </div>
            <h2 className="text-lg font-semibold">{title}</h2>
            <p className="max-w-md text-sm opacity-75">
              {isLive
                ? "Synthesizing the first passage now. Audio and text will appear here in a moment so you can read & listen live."
                : "Audio is ready below. Enable Subtitles or EPUB 3 during conversion to view synchronized book text."}
            </p>
          </div>
        ) : (
          groupedChapters.map((group) => (
            <section key={group.chapterIndex} className="space-y-4">
              <h2 className="border-b border-current/15 pb-2 text-[1.25em] font-semibold tracking-tight">
                {group.title}
              </h2>
              <p className="leading-[1.9]">
                {group.cues.map((cue) => {
                  const isActive = cue.id === activeCueId;
                  const isMatch =
                    normalizedSearch.length > 0 &&
                    cue.text.toLowerCase().includes(normalizedSearch);
                  const isFocusedMatch = cue.id === activeMatchCueId;

                  return (
                    <span
                      key={cue.id}
                      ref={(node) => {
                        if (node) cueRefs.current.set(cue.id, node);
                        else cueRefs.current.delete(cue.id);
                      }}
                      onClick={() => {
                        setUserScrolledAway(false);
                        onSeekToTime(cue.start);
                      }}
                      title="Click to listen from here"
                      className={cn(
                        "inline rounded-md px-0.5 py-0.5 transition-colors cursor-pointer hover:bg-[var(--c-accent-soft)]",
                        isActive &&
                          "bg-[var(--c-accent-soft)] underline decoration-[var(--c-accent)]/60 decoration-2 underline-offset-4",
                        isMatch && !isActive && "bg-amber-400/25",
                        isFocusedMatch && "ring-2 ring-[var(--c-accent)]"
                      )}
                    >
                      {cue.words && cue.words.length > 0 && isActive
                        ? cue.words.map((w, wi) => {
                            const wActive = currentTime >= w.start && currentTime <= w.end;
                            return (
                              <span
                                key={wi}
                                className={cn(
                                  wActive && "font-semibold text-[var(--c-accent)]"
                                )}
                              >
                                {w.text}{" "}
                              </span>
                            );
                          })
                        : `${cue.text} `}
                    </span>
                  );
                })}
              </p>
            </section>
          ))
        )}

        {isLive && groupedChapters.length > 0 && (
          <div className="flex items-center gap-2.5 rounded-xl border border-current/15 px-4 py-3 text-xs opacity-80">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--c-accent)]" />
            <span>Generating next passage live - keep reading or listening...</span>
          </div>
        )}
      </article>

      {userScrolledAway && playing && activeCueId !== null && (
        <div className="sticky bottom-4 flex justify-center pointer-events-none">
          <Button
            size="sm"
            variant="accent"
            onClick={() => {
              setUserScrolledAway(false);
              cueRefs.current.get(activeCueId)?.scrollIntoView({
                behavior: "smooth",
                block: "center",
              });
            }}
            className="pointer-events-auto shadow-lg rounded-full"
          >
            <ArrowDown className="h-3.5 w-3.5" />
            Jump to current reading line
          </Button>
        </div>
      )}
    </div>
  );
}
