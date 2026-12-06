import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import ePub, { type Book, type NavItem, type Rendition } from "epubjs";
import JSZip from "jszip";
import {
  ArrowDown,
  ArrowLeft,
  BookOpen,
  ChevronLeft,
  ChevronRight,
  Headphones,
  List,
  Loader2,
  Maximize2,
  Mic2,
  Minimize2,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  RotateCw,
  Search,
  Sparkles,
  Volume2,
  X,
} from "lucide-react";
import type {
  JobChapterDTO,
  ProviderDescriptor,
  ReaderChapter,
  ReaderCue,
  ReaderManifest,
} from "../../api/types";
import { STRINGS } from "../../i18n/strings";
import { Button, Card, Input, Switch, cn } from "../ui";

export type ReaderPaperTheme = "app" | "paper" | "sepia" | "contrast" | "amoled";
export type ReaderFontFamily = "serif" | "sans" | "mono";
export type ReaderWidth = "compact" | "comfortable" | "wide";

const THEME_CLASSES: Record<ReaderPaperTheme, string> = {
  app: "bg-[var(--c-surface)] text-[var(--c-ink)] border-[var(--c-border)]",
  paper: "bg-[#fcfbf8] text-[#1c1917] border-[#e7e2d8]",
  sepia: "bg-[#f4ecd8] text-[#3d3020] border-[#dfd2b5]",
  contrast: "bg-white text-black border-neutral-300",
  amoled: "bg-black text-[#f4f4f5] border-neutral-800",
};

const WIDTH_CLASSES: Record<ReaderWidth, string> = {
  compact: "max-w-xl",
  comfortable: "max-w-2xl",
  wide: "max-w-4xl",
};

const FONT_CLASSES: Record<ReaderFontFamily, string> = {
  serif: "reader-prose",
  sans: "reader-sans",
  mono: "font-mono",
};

export interface ReaderViewProps {
  manifest: ReaderManifest;
  jobChapters: JobChapterDTO[];
  providers: ProviderDescriptor[];
  playing: boolean;
  waitingForChunk: boolean;
  currentTime: number;
  duration: number;
  onTogglePlay: () => void;
  onSeek: (seconds: number) => void;
  onSkipBy: (delta: number) => void;
  onOpenChapterVoicePicker: (chapterIndex: number) => void;
  onRegenerateChapter: (chapterIndex: number) => void;
  onSavePronunciation: (word: string, pronunciation: string, regenerateChapterIndex?: number) => Promise<void>;
}

/**
 * Minimal, serene Book Player / Reader canvas with synced highlighting,
 * true Full-Screen focus mode, Appearance (Aa) popover, Chapters drawer,
 * and contextual inline pronunciation fix popover.
 */
export function ReaderView({
  manifest,
  jobChapters,
  playing,
  currentTime,
  onTogglePlay,
  onSeek,
  onSkipBy,
  onOpenChapterVoicePicker,
  onRegenerateChapter,
  onSavePronunciation,
}: ReaderViewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const epubViewerRef = useRef<HTMLDivElement | null>(null);
  const renditionRef = useRef<Rendition | null>(null);
  const cueRefs = useRef<Map<number, HTMLSpanElement>>(new Map());
  const appearanceRef = useRef<HTMLDivElement | null>(null);

  const [fullScreen, setFullScreen] = useState(false);
  const [chaptersOpen, setChaptersOpen] = useState(false);
  const [appearanceOpen, setAppearanceOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [viewMode, setViewMode] = useState<"synced" | "epub">("synced");
  const [epubToc, setEpubToc] = useState<NavItem[]>([]);

  const [paperTheme, setPaperTheme] = useState<ReaderPaperTheme>("app");
  const [fontFamily, setFontFamily] = useState<ReaderFontFamily>("serif");
  const [fontSizePx, setFontSizePx] = useState(19);
  const [lineSpacing, setLineSpacing] = useState(1.85);
  const [widthMode, setWidthMode] = useState<ReaderWidth>("comfortable");
  const [followAlong, setFollowAlong] = useState(true);
  const [userScrolledAway, setUserScrolledAway] = useState(false);

  const [searchQuery, setSearchQuery] = useState("");
  const [matchIdx, setMatchIdx] = useState(0);

  // Contextual pronunciation fix popover
  const [selectionWord, setSelectionWord] = useState<{
    word: string;
    chapterIndex: number;
    x: number;
    y: number;
  } | null>(null);
  const [fixModalWord, setFixModalWord] = useState<{
    word: string;
    chapterIndex: number;
  } | null>(null);
  const [fixPronunciation, setFixPronunciation] = useState("");
  const [savingPron, setSavingPron] = useState(false);

  const cues = manifest.cues ?? [];
  const chapters: ReaderChapter[] = manifest.chapters ?? manifest.metadata?.chapters ?? [];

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

  const activeChapterIdx = useMemo(() => {
    if (chapters.length === 0) return 0;
    const hit = chapters.findIndex(
      (c) => currentTime >= c.start && currentTime < (c.end > c.start ? c.end : Number.POSITIVE_INFINITY)
    );
    return hit === -1 ? 0 : hit;
  }, [chapters, currentTime]);

  // Fullscreen API + Escape exit
  useEffect(() => {
    const onFsChange = () => {
      if (!document.fullscreenElement && fullScreen) {
        setFullScreen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && fullScreen) {
        setFullScreen(false);
        if (document.fullscreenElement) {
          void document.exitFullscreen().catch(() => {});
        }
      } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "f") {
        e.preventDefault();
        setSearchOpen(true);
      }
    };
    document.addEventListener("fullscreenchange", onFsChange);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("fullscreenchange", onFsChange);
      window.removeEventListener("keydown", onKey);
    };
  }, [fullScreen]);

  const toggleFullScreen = async () => {
    if (!fullScreen) {
      setFullScreen(true);
      try {
        if (containerRef.current && containerRef.current.requestFullscreen) {
          await containerRef.current.requestFullscreen();
        }
      } catch {
        // Fallback full-viewport overlay already active via fullScreen state
      }
    } else {
      setFullScreen(false);
      if (document.fullscreenElement) {
        await document.exitFullscreen().catch(() => {});
      }
    }
  };

  // Close Aa popover on outside click
  useEffect(() => {
    if (!appearanceOpen) return;
    const onDown = (e: MouseEvent) => {
      if (!appearanceRef.current?.contains(e.target as Node)) setAppearanceOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [appearanceOpen]);

  // Auto-scroll active sentence
  useEffect(() => {
    if (!followAlong || userScrolledAway || activeCueId === null) return;
    const el = cueRefs.current.get(activeCueId);
    if (el) {
      el.scrollIntoView({ behavior: playing ? "smooth" : "auto", block: "center" });
    }
  }, [activeCueId, followAlong, userScrolledAway, playing]);

  // EPUB 3 render when selected
  useEffect(() => {
    if (viewMode !== "epub" || !manifest.epub_url || !epubViewerRef.current) return;
    (window as unknown as Record<string, unknown>).JSZip = JSZip;
    const book: Book = ePub(manifest.epub_url);
    const rendition = book.renderTo(epubViewerRef.current, {
      width: "100%",
      height: "100%",
      spread: "none",
    });
    renditionRef.current = rendition;
    void rendition.display();
    book.loaded.navigation
      .then((nav) => setEpubToc(nav.toc ?? []))
      .catch(() => setEpubToc([]));
    return () => {
      renditionRef.current = null;
      try {
        book.destroy();
      } catch {
        // ignore
      }
    };
  }, [viewMode, manifest.epub_url]);

  useEffect(() => {
    if (renditionRef.current) {
      renditionRef.current.themes.fontSize(`${Math.round((fontSizePx / 18) * 100)}%`);
    }
  }, [fontSizePx]);

  const matchingCueIds = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return [];
    return cues.filter((c) => c.text.toLowerCase().includes(q)).map((c) => c.id);
  }, [cues, searchQuery]);

  const activeMatchCueId =
    matchingCueIds.length > 0 ? matchingCueIds[matchIdx % matchingCueIds.length] : null;

  useEffect(() => {
    if (activeMatchCueId === null) return;
    cueRefs.current.get(activeMatchCueId)?.scrollIntoView({ behavior: "smooth", block: "center" });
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
          title:
            chMeta?.title || (chapterIndex === 0 ? manifest.title : `Chapter ${chapterIndex + 1}`),
          cues: items,
        };
      });
  }, [cues, chapters, manifest.title]);

  const handleTextSelection = (chapterIndex: number) => {
    const sel = window.getSelection();
    const selected = sel?.toString().trim() ?? "";
    if (!selected || selected.length > 48 || !sel || sel.rangeCount === 0) {
      setSelectionWord(null);
      return;
    }
    const rect = sel.getRangeAt(0).getBoundingClientRect();
    setSelectionWord({
      word: selected.replace(/^[.,!?;:"'()]+|[.,!?;:"'()]+$/g, ""),
      chapterIndex,
      x: Math.min(window.innerWidth - 180, Math.max(16, rect.left)),
      y: Math.max(16, rect.top - 42),
    });
  };

  const openFixModal = (word: string, chapterIndex: number) => {
    setSelectionWord(null);
    setFixModalWord({ word, chapterIndex });
    setFixPronunciation(word);
  };

  const normalizedSearch = searchQuery.trim().toLowerCase();

  return (
    <div
      ref={containerRef}
      className={cn(
        "relative flex flex-col gap-3",
        fullScreen
          ? "fixed inset-0 z-[70] h-screen w-screen bg-[var(--c-canvas)] p-3 sm:p-5"
          : "h-[calc(100vh-8.5rem)]"
      )}
    >
      {/* Minimal Calm Reader Header */}
      <div
        className={cn(
          "flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2 transition-opacity",
          fullScreen && "opacity-75 hover:opacity-100 focus-within:opacity-100"
        )}
      >
        <div className="flex min-w-0 items-center gap-2">
          {!fullScreen && (
            <Link to={`/books/${encodeURIComponent(manifest.job_id)}`}>
              <Button size="sm" variant="ghost" title="Back to book details">
                <ArrowLeft className="h-4 w-4" />
              </Button>
            </Link>
          )}
          <h1 className="truncate text-sm font-semibold text-[var(--c-ink)]">{manifest.title}</h1>
          {manifest.is_live && (
            <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[var(--c-accent-soft)] px-2 py-0.5 text-[11px] font-medium text-[var(--c-accent)]">
              <span className="h-1.5 w-1.5 rounded-full bg-[var(--c-accent)] live-pulse-dot" />
              Live · {Math.round(manifest.progress * 100)}%
            </span>
          )}
        </div>

        <div className="relative flex items-center gap-1" ref={appearanceRef}>
          {manifest.epub_url && (
            <Button
              size="sm"
              variant={viewMode === "epub" ? "secondary" : "ghost"}
              onClick={() => setViewMode((m) => (m === "synced" ? "epub" : "synced"))}
              title="Switch between synced transcript and EPUB layout"
            >
              <BookOpen className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">
                {viewMode === "epub" ? "Synced" : "EPUB"}
              </span>
            </Button>
          )}

          <Button
            size="sm"
            variant={chaptersOpen ? "secondary" : "ghost"}
            onClick={() => setChaptersOpen((o) => !o)}
            title={STRINGS.reader.chapters}
          >
            <List className="h-4 w-4" />
            <span className="hidden sm:inline">{STRINGS.reader.chapters}</span>
          </Button>

          {viewMode === "synced" && (
            <>
              <Button
                size="sm"
                variant={appearanceOpen ? "secondary" : "ghost"}
                onClick={() => setAppearanceOpen((o) => !o)}
                title={STRINGS.reader.appearance}
                aria-label={STRINGS.reader.appearance}
              >
                <span className="font-serif text-sm font-semibold">Aa</span>
              </Button>

              <Button
                size="sm"
                variant={searchOpen ? "secondary" : "ghost"}
                onClick={() => setSearchOpen((o) => !o)}
                title={STRINGS.reader.searchInBook}
                aria-label={STRINGS.reader.searchInBook}
              >
                <Search className="h-4 w-4" />
              </Button>
            </>
          )}

          <Button
            size="sm"
            variant={fullScreen ? "secondary" : "ghost"}
            onClick={() => void toggleFullScreen()}
            title={fullScreen ? STRINGS.reader.exitFullScreen : STRINGS.reader.fullScreen}
            aria-label={fullScreen ? STRINGS.reader.exitFullScreen : STRINGS.reader.fullScreen}
          >
            {fullScreen ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
          </Button>

          {/* Appearance (Aa) Popover */}
          {appearanceOpen && (
            <div className="absolute right-0 top-11 z-50 w-72 rounded-2xl border border-[var(--c-border-strong)] bg-[var(--c-surface)] p-4 shadow-2xl space-y-4 text-xs">
              <div className="space-y-1.5">
                <div className="font-medium text-[var(--c-ink-2)]">{STRINGS.reader.readingTheme}</div>
                <div className="grid grid-cols-5 gap-1">
                  {(
                    [
                      ["app", "Auto"],
                      ["paper", "Paper"],
                      ["sepia", "Sepia"],
                      ["contrast", "Light"],
                      ["amoled", "Black"],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      onClick={() => setPaperTheme(id)}
                      className={cn(
                        "rounded-lg border py-1.5 text-[11px] font-medium cursor-pointer",
                        paperTheme === id
                          ? "border-[var(--c-accent)] bg-[var(--c-accent-soft)] text-[var(--c-accent)]"
                          : "border-[var(--c-border)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="font-medium text-[var(--c-ink-2)]">{STRINGS.reader.fontFamily}</div>
                <div className="grid grid-cols-3 gap-1">
                  {(
                    [
                      ["serif", "Serif"],
                      ["sans", "Sans"],
                      ["mono", "Mono"],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      onClick={() => setFontFamily(id)}
                      className={cn(
                        "rounded-lg py-1.5 text-xs font-medium cursor-pointer",
                        fontFamily === id
                          ? "bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                          : "bg-[var(--c-elevated)] text-[var(--c-ink-2)]"
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-1">
                <div className="flex justify-between">
                  <span className="font-medium text-[var(--c-ink-2)]">{STRINGS.reader.fontSize}</span>
                  <span className="font-mono">{fontSizePx}px</span>
                </div>
                <input
                  type="range"
                  min={14}
                  max={28}
                  step={1}
                  value={fontSizePx}
                  onChange={(e) => setFontSizePx(Number(e.target.value))}
                  className="w-full accent-[var(--c-accent)]"
                />
              </div>

              <div className="space-y-1">
                <div className="flex justify-between">
                  <span className="font-medium text-[var(--c-ink-2)]">{STRINGS.reader.lineSpacing}</span>
                  <span className="font-mono">{lineSpacing.toFixed(2)}</span>
                </div>
                <input
                  type="range"
                  min={1.4}
                  max={2.3}
                  step={0.05}
                  value={lineSpacing}
                  onChange={(e) => setLineSpacing(Number(e.target.value))}
                  className="w-full accent-[var(--c-accent)]"
                />
              </div>

              <div className="space-y-1.5">
                <div className="font-medium text-[var(--c-ink-2)]">{STRINGS.reader.textWidth}</div>
                <div className="grid grid-cols-3 gap-1">
                  {(
                    [
                      ["compact", "Narrow"],
                      ["comfortable", "Medium"],
                      ["wide", "Wide"],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      onClick={() => setWidthMode(id)}
                      className={cn(
                        "rounded-lg py-1 text-[11px] font-medium cursor-pointer",
                        widthMode === id
                          ? "bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                          : "bg-[var(--c-elevated)] text-[var(--c-ink-2)]"
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="flex items-center justify-between pt-1">
                <span className="text-[var(--c-ink-2)]">{STRINGS.reader.autoScroll}</span>
                <Switch
                  checked={followAlong}
                  onChange={(v) => {
                    setFollowAlong(v);
                    setUserScrolledAway(false);
                  }}
                  label={STRINGS.reader.autoScroll}
                />
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Inline Search Bar */}
      {searchOpen && viewMode === "synced" && (
        <div className="flex items-center gap-2 rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-1.5">
          <Search className="h-3.5 w-3.5 text-[var(--c-ink-3)]" />
          <Input
            autoFocus
            value={searchQuery}
            onChange={(e) => {
              setSearchQuery(e.target.value);
              setMatchIdx(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && matchingCueIds.length > 0) {
                setMatchIdx((i) => (i + 1) % matchingCueIds.length);
              }
            }}
            placeholder="Find words or quotes..."
            className="h-7 flex-1 border-none bg-transparent text-xs focus:bg-transparent"
          />
          {searchQuery && (
            <span className="font-mono text-[11px] text-[var(--c-ink-3)]">
              {matchingCueIds.length === 0
                ? "0"
                : `${(matchIdx % matchingCueIds.length) + 1} / ${matchingCueIds.length}`}
            </span>
          )}
          {matchingCueIds.length > 0 && (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => setMatchIdx((i) => (i + 1) % matchingCueIds.length)}
            >
              Next
            </Button>
          )}
          <Button size="sm" variant="ghost" onClick={() => setSearchOpen(false)}>
            <X className="h-3.5 w-3.5" />
          </Button>
        </div>
      )}

      {/* Main Reading Canvas + Optional Chapters Slide-Over */}
      <div className="relative flex min-h-0 flex-1 gap-3">
        {viewMode === "epub" && manifest.epub_url ? (
          <Card className="relative flex-1 overflow-hidden bg-white dark:bg-[#171819]">
            <div ref={epubViewerRef} className="h-full w-full" />
            <div className="absolute bottom-3 right-3 flex gap-1.5">
              <Button size="sm" variant="secondary" onClick={() => void renditionRef.current?.prev()}>
                <ChevronLeft className="h-4 w-4" />
              </Button>
              <Button size="sm" variant="secondary" onClick={() => void renditionRef.current?.next()}>
                <ChevronRight className="h-4 w-4" />
              </Button>
            </div>
          </Card>
        ) : (
          <div
            onWheel={() => {
              if (followAlong && playing) setUserScrolledAway(true);
            }}
            onTouchMove={() => {
              if (followAlong && playing) setUserScrolledAway(true);
            }}
            onMouseUp={() => handleTextSelection(activeChapterIdx)}
            className={cn(
              "relative flex-1 overflow-y-auto rounded-2xl border px-6 py-10 sm:px-12 sm:py-14 transition-colors",
              THEME_CLASSES[paperTheme]
            )}
          >
            <article
              className={cn("mx-auto space-y-8", WIDTH_CLASSES[widthMode], FONT_CLASSES[fontFamily])}
              style={{ fontSize: `${fontSizePx}px` }}
            >
              {groupedChapters.length === 0 ? (
                <div className="flex flex-col items-center justify-center py-20 text-center space-y-3">
                  <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-[var(--c-accent-soft)] text-[var(--c-accent)]">
                    {manifest.is_live ? (
                      <Loader2 className="h-5 w-5 animate-spin" />
                    ) : (
                      <Headphones className="h-5 w-5" />
                    )}
                  </div>
                  <h2 className="text-lg font-semibold">{manifest.title}</h2>
                  <p className="max-w-md text-sm opacity-75">
                    {manifest.is_live
                      ? "Synthesizing the first passage now. Audio and text will stream here automatically."
                      : "Audio is ready in the player bar below. Enable Subtitles or EPUB 3 during conversion for synchronized text."}
                  </p>
                </div>
              ) : (
                groupedChapters.map((group) => (
                  <section key={group.chapterIndex} className="space-y-4">
                    <h2 className="border-b border-current/15 pb-2 text-[1.25em] font-semibold tracking-tight">
                      {group.title}
                    </h2>
                    <p style={{ lineHeight: lineSpacing }}>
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
                            onClick={(e) => {
                              if (e.altKey) {
                                e.preventDefault();
                                const targetWord = cue.text.split(/\s+/)[0] || cue.text;
                                openFixModal(
                                  targetWord.replace(/^[.,!?;:"'()]+|[.,!?;:"'()]+$/g, ""),
                                  group.chapterIndex
                                );
                                return;
                              }
                              const sel = window.getSelection()?.toString().trim();
                              if (sel) return;
                              setUserScrolledAway(false);
                              onSeek(cue.start);
                            }}
                            title="Click to listen from here (select any word to fix pronunciation)"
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
                                      onContextMenu={(e) => {
                                        e.preventDefault();
                                        openFixModal(
                                          w.text.replace(/^[.,!?;:"'()]+|[.,!?;:"'()]+$/g, ""),
                                          group.chapterIndex
                                        );
                                      }}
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
                  Jump to current line
                </Button>
              </div>
            )}
          </div>
        )}

        {/* Slide-Over Chapters Drawer */}
        {chaptersOpen && (
          <aside className="w-80 shrink-0 flex flex-col rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] overflow-hidden">
            <div className="flex items-center justify-between border-b border-[var(--c-border)] px-3.5 py-2.5">
              <span className="text-xs font-semibold">{STRINGS.reader.chapters}</span>
              <button
                type="button"
                onClick={() => setChaptersOpen(false)}
                className="rounded p-1 text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto divide-y divide-[var(--c-border)]/70 p-1.5">
              {viewMode === "epub" && epubToc.length > 0 ? (
                epubToc.map((item, i) => (
                  <button
                    key={item.id || i}
                    type="button"
                    onClick={() => void renditionRef.current?.display(item.href)}
                    className="w-full rounded-xl px-3 py-2 text-left text-xs hover:bg-[var(--c-hover)] cursor-pointer"
                  >
                    {item.label}
                  </button>
                ))
              ) : (
                (jobChapters.length > 0 ? jobChapters : chapters).map((ch, idx) => {
                  const isCur = idx === activeChapterIdx;
                  return (
                    <div
                      key={idx}
                      className={cn(
                        "flex items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-xs",
                        isCur ? "bg-[var(--c-accent-soft)]/70" : "hover:bg-[var(--c-hover)]"
                      )}
                    >
                      <button
                        type="button"
                        onClick={() => onSeek(ch.start)}
                        className="min-w-0 flex-1 text-left cursor-pointer"
                      >
                        <div
                          className={cn(
                            "truncate font-medium",
                            isCur ? "text-[var(--c-accent)]" : "text-[var(--c-ink)]"
                          )}
                        >
                          {ch.title}
                        </div>
                      </button>
                      <div className="flex shrink-0 items-center gap-0.5">
                        <button
                          type="button"
                          onClick={() => onOpenChapterVoicePicker(idx)}
                          title="Change chapter voice"
                          className="rounded p-1 text-[var(--c-ink-3)] hover:bg-[var(--c-elevated)] hover:text-[var(--c-ink)] cursor-pointer"
                        >
                          <Mic2 className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          onClick={() => onRegenerateChapter(idx)}
                          title="Regenerate chapter"
                          className="rounded p-1 text-[var(--c-ink-3)] hover:bg-[var(--c-elevated)] hover:text-[var(--c-ink)] cursor-pointer"
                        >
                          <RefreshCw className="h-3 w-3" />
                        </button>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </aside>
        )}
      </div>

      {/* Floating Compact Transport in Full-Screen Focus Mode */}
      {fullScreen && (
        <div className="fixed bottom-5 left-1/2 z-[75] flex -translate-x-1/2 items-center gap-2 rounded-full border border-[var(--c-border-strong)] bg-[var(--c-surface)]/95 px-4 py-2 shadow-2xl backdrop-blur-md">
          <Button size="sm" variant="ghost" onClick={() => onSkipBy(-15)}>
            <RotateCcw className="h-3.5 w-3.5" />
            15s
          </Button>
          <button
            type="button"
            onClick={onTogglePlay}
            className="flex h-9 w-9 items-center justify-center rounded-full bg-[var(--c-accent)] text-white cursor-pointer"
          >
            {playing ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4 ml-0.5" />}
          </button>
          <Button size="sm" variant="ghost" onClick={() => onSkipBy(15)}>
            15s
            <RotateCw className="h-3.5 w-3.5" />
          </Button>
        </div>
      )}

      {/* Selection Floating Pill for Quick Pronunciation Fix */}
      {selectionWord && selectionWord.word && (
        <button
          type="button"
          style={{ left: selectionWord.x, top: selectionWord.y }}
          onClick={() => openFixModal(selectionWord.word, selectionWord.chapterIndex)}
          className="fixed z-50 inline-flex items-center gap-1.5 rounded-full border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 py-1.5 text-xs font-medium text-[var(--c-ink)] shadow-xl hover:border-[var(--c-accent)] cursor-pointer"
        >
          <Volume2 className="h-3.5 w-3.5 text-[var(--c-accent)]" />
          {STRINGS.reader.fixPronunciation}: &ldquo;{selectionWord.word}&rdquo;
        </button>
      )}

      {/* Lightweight Contextual Pronunciation Fix Popover/Dialog */}
      {fixModalWord && (
        <div
          className="fixed inset-0 z-[80] flex items-center justify-center bg-black/45 p-4"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setFixModalWord(null);
          }}
        >
          <Card className="w-full max-w-md p-5 space-y-4 shadow-2xl">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Sparkles className="h-4 w-4 text-[var(--c-accent)]" />
                <h3 className="text-sm font-semibold">{STRINGS.reader.fixPronunciation}</h3>
              </div>
              <button
                type="button"
                onClick={() => setFixModalWord(null)}
                className="rounded p-1 text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-3">
              <label className="block space-y-1">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">
                  {STRINGS.reader.wordLabel}
                </span>
                <Input
                  value={fixModalWord.word}
                  onChange={(e) =>
                    setFixModalWord((prev) => (prev ? { ...prev, word: e.target.value } : null))
                  }
                />
              </label>

              <label className="block space-y-1">
                <span className="text-xs font-medium text-[var(--c-ink-2)]">
                  {STRINGS.reader.spokenAsLabel}
                </span>
                <Input
                  autoFocus
                  value={fixPronunciation}
                  onChange={(e) => setFixPronunciation(e.target.value)}
                  placeholder="Phonetic spelling (e.g. Ack-uh-ron)"
                />
              </label>
            </div>

            <div className="flex flex-wrap justify-end gap-2">
              <Button
                size="sm"
                variant="secondary"
                disabled={savingPron || !fixModalWord.word.trim()}
                onClick={async () => {
                  setSavingPron(true);
                  try {
                    await onSavePronunciation(fixModalWord.word.trim(), fixPronunciation.trim());
                    setFixModalWord(null);
                  } finally {
                    setSavingPron(false);
                  }
                }}
              >
                {STRINGS.reader.saveRule}
              </Button>
              <Button
                size="sm"
                variant="accent"
                disabled={savingPron || !fixModalWord.word.trim()}
                onClick={async () => {
                  setSavingPron(true);
                  try {
                    await onSavePronunciation(
                      fixModalWord.word.trim(),
                      fixPronunciation.trim(),
                      fixModalWord.chapterIndex
                    );
                    setFixModalWord(null);
                  } finally {
                    setSavingPron(false);
                  }
                }}
              >
                {STRINGS.reader.saveAndRegenerate}
              </Button>
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}
