import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import ePub, { type Book, type NavItem, type Rendition } from "epubjs";
import JSZip from "jszip";
import {
  ArrowDown,
  ArrowLeft,
  BookOpen,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Headphones,
  List,
  Loader2,
  Maximize2,
  Mic2,
  Minimize2,
  Pause,
  Play,
  Radio,
  RefreshCw,
  RotateCcw,
  RotateCw,
  Search,
  Volume2,
  X,
} from "lucide-react";
import { api } from "../../api/client";
import type {
  JobChapterDTO,
  ProviderDescriptor,
  ReaderChapter,
  ReaderCue,
  ReaderManifest,
} from "../../api/types";
import { STRINGS } from "../../i18n/strings";
import { Squircle } from "../../lib/squircle";
import { Button, Input, Modal, Switch, cn } from "../ui";
import {
  findChapterCueMatches,
  formatWordSpacing,
  groupCuesIntoParagraphs,
  splitTextHighlightSegments,
  wordSearchMatchMask,
  type FormattedWordToken,
} from "./readerSearch";

export type ReaderPaperTheme =
  | "app"
  | "paper"
  | "sepia"
  | "night"
  | "contrast"
  | "amoled";
export type ReaderFontFamily = "serif" | "sans" | "mono";
export type ReaderWidth = "compact" | "comfortable" | "wide";
export type ReaderTextAlign = "left" | "justify";
export type ReaderHighlightStyle = "fill" | "underline" | "pill" | "focus";

const THEME_CLASSES: Record<ReaderPaperTheme, string> = {
  app: "bg-[var(--c-canvas)] text-[var(--c-ink)]",
  paper: "bg-[#fcfbf8] text-[#1c1917]",
  sepia: "bg-[#f4ecd8] text-[#3d3020]",
  night: "bg-[#1a1d24] text-[#e5e7eb]",
  contrast: "bg-white text-black",
  amoled: "bg-black text-[#f4f4f5]",
};

const EPUB_THEME_COLORS: Record<ReaderPaperTheme, { bg: string; fg: string } | null> = {
  app: null,
  paper: { bg: "#fcfbf8", fg: "#1c1917" },
  sepia: { bg: "#f4ecd8", fg: "#3d3020" },
  night: { bg: "#1a1d24", fg: "#e5e7eb" },
  contrast: { bg: "#ffffff", fg: "#000000" },
  amoled: { bg: "#000000", fg: "#f4f4f5" },
};

const WIDTH_CLASSES: Record<ReaderWidth, string> = {
  compact: "max-w-[54ch]",
  comfortable: "max-w-[64ch]",
  wide: "max-w-[76ch]",
};

const FONT_CLASSES: Record<ReaderFontFamily, string> = {
  serif: "reader-prose",
  sans: "reader-sans",
  mono: "reader-mono font-mono",
};

const SPEED_PRESETS = [0.75, 0.9, 1.0, 1.15, 1.25, 1.5, 1.75, 2.0];

export interface ReaderViewProps {
  manifest: ReaderManifest;
  jobChapters: JobChapterDTO[];
  providers: ProviderDescriptor[];
  canEditChapters?: boolean;
  isListenOnly?: boolean;
  listenOnlyActiveCueId?: number | null;
  listenOnlyVoiceLabel?: string;
  playing: boolean;
  waitingForChunk: boolean;
  currentTime: number;
  duration: number;
  playbackRate?: number;
  initialReaderSettings?: Record<string, unknown>;
  onChangePlaybackRate?: (rate: number) => void;
  onChangeListenOnlyVoice?: () => void;
  onTogglePlay: () => void;
  onSeek: (seconds: number) => void;
  onSelectCue?: (cueId: number) => void;
  onSelectChapter?: (chapterIndex: number) => void;
  onSkipBy: (delta: number) => void;
  onOpenChapterVoicePicker: (chapterIndex: number) => void;
  onRegenerateChapter: (chapterIndex: number) => void;
  onSavePronunciation: (
    word: string,
    pronunciation: string,
    regenerateChapterIndex?: number,
  ) => Promise<void>;
}

/**
 * Scroll an element smoothly inside its scroll container without scrolling
 * the outer viewport or AppShell.
 */
function scrollElementInContainer(
  container: HTMLDivElement | null,
  el: HTMLElement | null | undefined,
  behavior: ScrollBehavior,
  onProgrammaticScroll?: () => void,
) {
  if (!container || !el) return;
  const cRect = container.getBoundingClientRect();
  const eRect = el.getBoundingClientRect();
  const targetTop =
    container.scrollTop +
    (eRect.top - cRect.top) -
    cRect.height / 2 +
    eRect.height / 2;
  onProgrammaticScroll?.();
  container.scrollTo({
    top: Math.max(0, targetTop),
    behavior,
  });
}

/**
 * Determine a single non-flickering active word index inside an active cue.
 * Holds the most recently spoken word across tiny inter-word pauses instead
 * of flashing off between words.
 */
function findActiveWordIndex(
  words: FormattedWordToken[],
  currentTime: number,
): number {
  if (words.length === 0) return -1;
  let lastPassed = -1;
  for (let i = 0; i < words.length; i += 1) {
    const w = words[i];
    if (currentTime >= w.start && currentTime <= w.end) {
      return i;
    }
    if (w.start <= currentTime) {
      lastPassed = i;
    } else {
      break;
    }
  }
  return lastPassed;
}

interface ChapterGroupData {
  chapterIndex: number;
  title: string;
  cues: ReaderCue[];
}

const ChapterSection = memo(function ChapterSection({
  group,
  orderNumber,
  activeCueId,
  activeMatchCueId,
  normalizedSearch,
  currentTime,
  lineSpacing,
  textAlign,
  highlightStyle,
  wordHighlight,
  canEditChapters,
  isListenOnly,
  onSeekCue,
  onResetScrollAway,
  onOpenFixModal,
  onRegisterCue,
}: {
  group: ChapterGroupData;
  orderNumber: number;
  activeCueId: number | null;
  activeMatchCueId: number | null;
  normalizedSearch: string;
  currentTime: number;
  lineSpacing: number;
  textAlign: ReaderTextAlign;
  highlightStyle: ReaderHighlightStyle;
  wordHighlight: boolean;
  canEditChapters: boolean;
  isListenOnly: boolean;
  onSeekCue: (cue: ReaderCue) => void;
  onResetScrollAway: () => void;
  onOpenFixModal: (word: string, chapterIndex: number) => void;
  onRegisterCue: (id: number, node: HTMLSpanElement | null) => void;
}) {
  const visibleCues = useMemo(
    () => group.cues.filter((c) => !c.is_heading),
    [group.cues],
  );
  const paragraphs = useMemo(
    () => groupCuesIntoParagraphs(visibleCues),
    [visibleCues],
  );

  return (
    <section
      data-chapter-index={group.chapterIndex}
      className="space-y-6"
    >
      <div className="border-b border-current/12 pb-3 space-y-1">
        <div className="font-sans text-[10.5px] font-semibold uppercase tracking-[0.14em] opacity-45">
          Chapter {orderNumber}
        </div>
        <h2 className="text-[1.35em] font-semibold tracking-tight leading-snug">
          {group.title}
        </h2>
      </div>

      <div className="space-y-5">
        {paragraphs.map((para, pIdx) => (
          <p
            key={para[0]?.id ?? pIdx}
            style={{ lineHeight: lineSpacing, textAlign }}
            className="text-pretty"
          >
            {para.map((cue, cIdx) => {
              const isActive = cue.id === activeCueId;
              const isGenerating = isListenOnly && cue.status === "generating";
              const isMatch =
                normalizedSearch.length > 0 &&
                cue.text.toLowerCase().includes(normalizedSearch);
              const isFocusedMatch = cue.id === activeMatchCueId;
              const formattedWords =
                wordHighlight && cue.words && cue.words.length > 0
                  ? formatWordSpacing(cue.words)
                  : null;
              const activeWordIdx =
                isActive && formattedWords
                  ? findActiveWordIndex(formattedWords, currentTime)
                  : -1;
              const wordSearchMask =
                formattedWords && normalizedSearch
                  ? wordSearchMatchMask(formattedWords, normalizedSearch)
                  : null;

              const dimFocus =
                highlightStyle === "focus" && activeCueId !== null && !isActive && !isGenerating;

              const activeCueClass =
                highlightStyle === "underline"
                  ? "underline decoration-2 decoration-[var(--c-accent)] underline-offset-4"
                  : highlightStyle === "pill"
                    ? "rounded-md bg-[var(--c-accent)]/16 px-1 -mx-0.5"
                    : "rounded-[3px] bg-[var(--c-accent)]/10";

              return (
                <span key={cue.id}>
                  {cIdx > 0 && " "}
                  <span
                    ref={(node) => onRegisterCue(cue.id, node)}
                    onClick={(e) => {
                      if (e.altKey && canEditChapters) {
                        e.preventDefault();
                        const targetWord = cue.text.split(/\s+/)[0] || cue.text;
                        onOpenFixModal(
                          targetWord.replace(/^[.,!?;:"'()]+|[.,!?;:"'()]+$/g, ""),
                          group.chapterIndex,
                        );
                        return;
                      }
                      const sel = window.getSelection()?.toString().trim();
                      if (sel) return;
                      onResetScrollAway();
                      onSeekCue(cue);
                    }}
                    title={
                      isGenerating
                        ? "Preparing audio for this sentence..."
                        : "Click to listen from here"
                    }
                    className={cn(
                      "rounded-[3px] transition-all duration-150 cursor-pointer hover:bg-current/[0.06]",
                      isActive && activeCueClass,
                      isGenerating && "abogen-sentence-loading",
                      dimFocus && "opacity-55",
                      isMatch && !isActive && "bg-amber-400/20",
                      isFocusedMatch && "ring-1 ring-[var(--c-accent)]",
                    )}
                  >
                    {formattedWords
                      ? formattedWords.map((w, wi) => {
                          const wActive = isActive && wi === activeWordIdx;
                          const wSearchMatch = Boolean(wordSearchMask?.[wi]);

                          return (
                            <span key={wi}>
                              {w.spaceBefore && " "}
                              <span
                                onContextMenu={(e) => {
                                  if (!canEditChapters) return;
                                  e.preventDefault();
                                  onOpenFixModal(
                                    w.text.replace(
                                      /^[.,!?;:"'()]+|[.,!?;:"'()]+$/g,
                                      "",
                                    ),
                                    group.chapterIndex,
                                  );
                                }}
                                className={cn(
                                  "rounded-[3px] transition-colors duration-100",
                                  wActive &&
                                    (highlightStyle === "underline"
                                      ? "bg-[var(--c-accent)]/18"
                                      : "bg-[var(--c-accent)]/28"),
                                  !wActive && wSearchMatch && "bg-amber-400/30",
                                )}
                              >
                                {w.text}
                              </span>
                            </span>
                          );
                        })
                      : normalizedSearch
                        ? splitTextHighlightSegments(
                            cue.text,
                            normalizedSearch,
                          ).map((seg, si) =>
                            seg.matched ? (
                              <mark
                                key={si}
                                className="rounded-[2px] bg-amber-400/35 text-inherit"
                              >
                                {seg.text}
                              </mark>
                            ) : (
                              <span key={si}>{seg.text}</span>
                            ),
                          )
                        : cue.text}
                  </span>
                </span>
              );
            })}
          </p>
        ))}
      </div>
    </section>
  );
});

/**
 * Minimal, customizable Book Reader and Synchronized Player view.
 * Places the Chapters button on the right side of the top bar while keeping
 * the collapsible Chapters drawer on the left. Supports standard/live books
 * and zero-storage Listen Only sessions.
 */
export function ReaderView({
  manifest,
  jobChapters,
  canEditChapters = true,
  isListenOnly = false,
  listenOnlyActiveCueId = null,
  listenOnlyVoiceLabel,
  playing,
  waitingForChunk,
  currentTime,
  duration,
  playbackRate = 1.0,
  initialReaderSettings,
  onChangePlaybackRate,
  onChangeListenOnlyVoice,
  onTogglePlay,
  onSeek,
  onSelectCue,
  onSelectChapter,
  onSkipBy,
  onOpenChapterVoicePicker,
  onRegenerateChapter,
  onSavePronunciation,
}: ReaderViewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const pendingSectionRef = useRef<HTMLDivElement | null>(null);
  const epubViewerRef = useRef<HTMLDivElement | null>(null);
  const renditionRef = useRef<Rendition | null>(null);
  const cueRefs = useRef<Map<number, HTMLSpanElement>>(new Map());
  const controlsRef = useRef<HTMLDivElement | null>(null);
  const programmaticScrollAtRef = useRef(0);
  const persistTimerRef = useRef<number | null>(null);

  const [fullScreen, setFullScreen] = useState(false);
  const [chaptersOpen, setChaptersOpen] = useState(() =>
    typeof window !== "undefined" ? window.innerWidth >= 1024 : true,
  );
  const [appearanceOpen, setAppearanceOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [viewMode, setViewMode] = useState<"synced" | "epub">("synced");
  const [epubToc, setEpubToc] = useState<NavItem[]>([]);

  const [paperTheme, setPaperTheme] = useState<ReaderPaperTheme>("app");
  const [fontFamily, setFontFamily] = useState<ReaderFontFamily>("serif");
  const [fontSizePx, setFontSizePx] = useState(19);
  const [lineSpacing, setLineSpacing] = useState(1.85);
  const [widthMode, setWidthMode] = useState<ReaderWidth>("comfortable");
  const [textAlign, setTextAlign] = useState<ReaderTextAlign>("left");
  const [highlightStyle, setHighlightStyle] =
    useState<ReaderHighlightStyle>("fill");
  const [wordHighlight, setWordHighlight] = useState(true);
  const [followAlong, setFollowAlong] = useState(true);
  const [userScrolledAway, setUserScrolledAway] = useState(false);
  const hydratedPrefsRef = useRef(false);

  const [searchQuery, setSearchQuery] = useState("");
  const [matchIdx, setMatchIdx] = useState(0);
  const [pendingNoticeChapter, setPendingNoticeChapter] = useState<string | null>(
    null,
  );

  // Contextual pronunciation fix dialog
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

  // Hydrate Reader settings once from Settings API response
  useEffect(() => {
    if (!initialReaderSettings || hydratedPrefsRef.current) return;
    hydratedPrefsRef.current = true;
    const s = initialReaderSettings;
    if (
      typeof s.reader_theme === "string" &&
      s.reader_theme in THEME_CLASSES
    ) {
      setPaperTheme(s.reader_theme as ReaderPaperTheme);
    }
    if (
      typeof s.reader_font_family === "string" &&
      s.reader_font_family in FONT_CLASSES
    ) {
      setFontFamily(s.reader_font_family as ReaderFontFamily);
    }
    if (typeof s.reader_font_size === "number") {
      setFontSizePx(Math.min(30, Math.max(14, s.reader_font_size)));
    }
    if (typeof s.reader_line_spacing === "number") {
      setLineSpacing(Math.min(2.3, Math.max(1.4, s.reader_line_spacing)));
    }
    if (
      typeof s.reader_width === "string" &&
      s.reader_width in WIDTH_CLASSES
    ) {
      setWidthMode(s.reader_width as ReaderWidth);
    }
    if (s.reader_text_align === "left" || s.reader_text_align === "justify") {
      setTextAlign(s.reader_text_align);
    }
    if (
      s.reader_highlight_style === "fill" ||
      s.reader_highlight_style === "underline" ||
      s.reader_highlight_style === "pill" ||
      s.reader_highlight_style === "focus"
    ) {
      setHighlightStyle(s.reader_highlight_style);
    }
    if (typeof s.reader_word_highlight === "boolean") {
      setWordHighlight(s.reader_word_highlight);
    }
    if (typeof s.reader_auto_scroll === "boolean") {
      setFollowAlong(s.reader_auto_scroll);
    }
  }, [initialReaderSettings]);

  const persistReaderPref = useCallback(
    (patch: Record<string, unknown>) => {
      if (isListenOnly) return;
      if (persistTimerRef.current !== null) {
        window.clearTimeout(persistTimerRef.current);
      }
      persistTimerRef.current = window.setTimeout(() => {
        persistTimerRef.current = null;
        void api.patchSettings(patch).catch(() => {});
      }, 300);
    },
    [isListenOnly],
  );

  useEffect(() => {
    return () => {
      if (persistTimerRef.current !== null) {
        window.clearTimeout(persistTimerRef.current);
      }
    };
  }, []);

  const cues = manifest.cues ?? [];
  const chapters: ReaderChapter[] =
    manifest.chapters ?? manifest.metadata?.chapters ?? [];

  const clearSearch = useCallback(() => {
    setSearchQuery("");
    setMatchIdx(0);
    setSearchOpen(false);
  }, []);

  const activeCue = useMemo(() => {
    if (cues.length === 0) return null;
    if (isListenOnly && listenOnlyActiveCueId !== null) {
      return cues.find((c) => c.id === listenOnlyActiveCueId) ?? null;
    }
    if (!playing && currentTime <= 0.05) {
      return null;
    }
    const hit = cues.find((c) => currentTime >= c.start && currentTime <= c.end);
    if (hit) return hit;
    let lastPassed: ReaderCue | null = null;
    for (const c of cues) {
      if (c.start <= currentTime) lastPassed = c;
      else break;
    }
    return lastPassed ?? cues[0];
  }, [cues, isListenOnly, listenOnlyActiveCueId, playing, currentTime]);

  const activeCueId = activeCue?.id ?? null;
  const activeCueChapterIndex = activeCue?.chapter_index ?? null;

  const activeChapterIdx = useMemo(() => {
    if (chapters.length === 0) return 0;
    if (isListenOnly && activeCueChapterIndex !== null) {
      const matched = chapters.findIndex((c) => c.index === activeCueChapterIndex);
      if (matched !== -1) return matched;
    }
    const hit = chapters.findIndex(
      (c) =>
        currentTime >= c.start &&
        currentTime < (c.end > c.start ? c.end : Number.POSITIVE_INFINITY),
    );
    if (hit !== -1) return hit;
    let lastPassed = 0;
    for (let i = 0; i < chapters.length; i += 1) {
      if ((chapters[i].start ?? 0) <= currentTime) lastPassed = i;
    }
    return lastPassed;
  }, [chapters, currentTime, isListenOnly, activeCueChapterIndex]);

  // Fullscreen API + Keyboard shortcuts
  useEffect(() => {
    const onFsChange = () => {
      if (!document.fullscreenElement && fullScreen) {
        setFullScreen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (searchOpen) {
          e.preventDefault();
          clearSearch();
          return;
        }
        if (appearanceOpen) {
          setAppearanceOpen(false);
          return;
        }
        if (fullScreen) {
          setFullScreen(false);
          if (document.fullscreenElement) {
            void document.exitFullscreen().catch(() => {});
          }
        }
      } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "f") {
        e.preventDefault();
        setAppearanceOpen(false);
        setSearchOpen(true);
      }
    };
    document.addEventListener("fullscreenchange", onFsChange);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("fullscreenchange", onFsChange);
      window.removeEventListener("keydown", onKey);
    };
  }, [fullScreen, searchOpen, appearanceOpen, clearSearch]);

  const toggleFullScreen = async () => {
    if (!fullScreen) {
      setFullScreen(true);
      try {
        if (containerRef.current?.requestFullscreen) {
          await containerRef.current.requestFullscreen();
        }
      } catch {
        // Overlay fullscreen already active
      }
    } else {
      setFullScreen(false);
      if (document.fullscreenElement) {
        await document.exitFullscreen().catch(() => {});
      }
    }
  };

  useEffect(() => {
    if (!appearanceOpen && !searchOpen) return;
    const onDown = (e: MouseEvent) => {
      if (!controlsRef.current?.contains(e.target as Node)) {
        setAppearanceOpen(false);
        if (searchOpen && !searchQuery.trim()) {
          clearSearch();
        }
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [appearanceOpen, searchOpen, searchQuery, clearSearch]);

  // Auto-scroll active sentence inside transcript container only
  useEffect(() => {
    if (!followAlong || userScrolledAway || activeCueId === null) return;
    const el = cueRefs.current.get(activeCueId);
    scrollElementInContainer(
      scrollContainerRef.current,
      el,
      playing ? "smooth" : "auto",
      () => {
        programmaticScrollAtRef.current = Date.now();
      },
    );
  }, [activeCueId, followAlong, userScrolledAway, playing]);

  const applyEpubPreferences = useCallback(
    (rendition: Rendition | null) => {
      if (!rendition) return;
      rendition.themes.fontSize(`${Math.round((fontSizePx / 18) * 100)}%`);
      const palette = EPUB_THEME_COLORS[paperTheme];
      const fontStack =
        fontFamily === "mono"
          ? "'IBM Plex Mono', ui-monospace, monospace"
          : fontFamily === "sans"
            ? "'IBM Plex Sans', ui-sans-serif, system-ui, sans-serif"
            : "'Source Serif 4', ui-serif, Georgia, serif";
      try {
        rendition.themes.override("font-family", fontStack);
        rendition.themes.override("line-height", String(lineSpacing));
        rendition.themes.override("text-align", textAlign);
        if (palette) {
          rendition.themes.override("background", palette.bg);
          rendition.themes.override("color", palette.fg);
        }
      } catch {
        // ignore if rendition has not finished attaching
      }
    },
    [fontSizePx, paperTheme, fontFamily, lineSpacing, textAlign],
  );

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
    void rendition.display().then(() => applyEpubPreferences(rendition));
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
  }, [viewMode, manifest.epub_url, applyEpubPreferences]);

  useEffect(() => {
    applyEpubPreferences(renditionRef.current);
  }, [applyEpubPreferences]);

  const groupedChapters = useMemo<ChapterGroupData[]>(() => {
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
            chMeta?.title ||
            (chapterIndex === 0 ? manifest.title : `Chapter ${chapterIndex + 1}`),
          cues: items,
        };
      });
  }, [cues, chapters, manifest.title]);

  const matchingCueIds = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return [];
    const groupedHits = findChapterCueMatches(groupedChapters, q);
    return groupedHits
      .map((h) => groupedChapters[h.chapterIndex]?.cues[h.cueIndex]?.id)
      .filter((id): id is number => id !== undefined);
  }, [groupedChapters, searchQuery]);

  const activeMatchCueId =
    matchingCueIds.length > 0
      ? matchingCueIds[matchIdx % matchingCueIds.length]
      : null;

  useEffect(() => {
    if (activeMatchCueId === null) return;
    scrollElementInContainer(
      scrollContainerRef.current,
      cueRefs.current.get(activeMatchCueId),
      "smooth",
      () => {
        programmaticScrollAtRef.current = Date.now();
      },
    );
  }, [activeMatchCueId]);

  const sidebarChapters = useMemo(() => {
    const source = jobChapters.length > 0 ? jobChapters : chapters;
    return source.map((c, idx) => {
      const baseReady = "ready" in c ? (c.ready ?? true) : c.status === "ready";
      const ready =
        isListenOnly ||
        (baseReady &&
          (!manifest.is_live ||
            groupedChapters.some((g) => g.chapterIndex === idx)));
      const status = isListenOnly
        ? "ready"
        : ready
          ? "ready"
          : c.status === "generating"
            ? "generating"
            : "pending";
      return {
        index: c.index ?? idx,
        title: c.title || `Chapter ${idx + 1}`,
        start: Number(c.start ?? 0),
        end: Number(c.end ?? 0),
        ready,
        status,
      };
    });
  }, [jobChapters, chapters, manifest.is_live, groupedChapters, isListenOnly]);

  const pendingChapters = useMemo(
    () => sidebarChapters.filter((ch) => ch.status !== "ready"),
    [sidebarChapters],
  );

  const handleTextSelection = useCallback(() => {
    if (!canEditChapters) {
      setSelectionWord(null);
      return;
    }
    const sel = window.getSelection();
    const selected = sel?.toString().trim() ?? "";
    if (!selected || selected.length > 48 || !sel || sel.rangeCount === 0) {
      setSelectionWord(null);
      return;
    }
    const anchor = sel.anchorNode;
    const anchorEl =
      anchor instanceof Element ? anchor : anchor?.parentElement ?? null;
    const sectionEl = anchorEl?.closest("[data-chapter-index]");
    const rawChapterAttr = sectionEl?.getAttribute("data-chapter-index");
    const chapterIndex =
      rawChapterAttr !== null && rawChapterAttr !== undefined
        ? Number(rawChapterAttr) || 0
        : activeChapterIdx;

    const rect = sel.getRangeAt(0).getBoundingClientRect();
    setSelectionWord({
      word: selected.replace(/^[.,!?;:"'()]+|[.,!?;:"'()]+$/g, ""),
      chapterIndex,
      x: Math.min(window.innerWidth - 180, Math.max(16, rect.left)),
      y: Math.max(16, rect.top - 42),
    });
  }, [canEditChapters, activeChapterIdx]);

  const openFixModal = useCallback((word: string, chapterIndex: number) => {
    setSelectionWord(null);
    setFixModalWord({ word, chapterIndex });
    setFixPronunciation(word);
  }, []);

  const resetScrollAway = useCallback(() => {
    setUserScrolledAway(false);
  }, []);

  const registerCue = useCallback((id: number, node: HTMLSpanElement | null) => {
    if (node) cueRefs.current.set(id, node);
    else cueRefs.current.delete(id);
  }, []);

  const handleSeekCue = useCallback(
    (cue: ReaderCue) => {
      if (isListenOnly && onSelectCue) {
        onSelectCue(cue.id);
      } else {
        onSeek(cue.start);
      }
    },
    [isListenOnly, onSelectCue, onSeek],
  );

  const scrollToPendingState = (chapterTitle?: string) => {
    if (chapterTitle) setPendingNoticeChapter(chapterTitle);
    setUserScrolledAway(true);
    if (pendingSectionRef.current) {
      scrollElementInContainer(
        scrollContainerRef.current,
        pendingSectionRef.current,
        "smooth",
        () => {
          programmaticScrollAtRef.current = Date.now();
        },
      );
    }
  };

  const backTarget = isListenOnly
    ? "/new"
    : manifest.job_id
      ? `/books/${encodeURIComponent(manifest.job_id)}`
      : "/library";
  const normalizedSearch = searchQuery.trim().toLowerCase();
  const readPercent =
    duration > 0 ? Math.min(100, Math.max(0, (currentTime / duration) * 100)) : 0;

  return (
    <div
      ref={containerRef}
      className={cn(
        "relative flex flex-col overflow-hidden bg-[var(--c-canvas)]",
        fullScreen ? "fixed inset-0 z-[70] h-screen w-screen" : "h-full min-h-0 flex-1",
      )}
    >
      {/* Minimal Top Reader Bar (Chapters button on RIGHT, panel stays on LEFT) */}
      <header
        className={cn(
          "relative z-40 flex h-12 shrink-0 items-center justify-between gap-2 border-b border-[var(--c-border)] bg-[var(--c-surface)] px-3 sm:px-5 transition-opacity",
          fullScreen && "opacity-85 hover:opacity-100 focus-within:opacity-100",
        )}
      >
        <div className="flex min-w-0 items-center gap-2">
          {!fullScreen && (
            <Link
              to={backTarget}
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
              title="Back"
              aria-label="Back"
            >
              <ArrowLeft className="h-4 w-4" />
            </Link>
          )}

          <div className="min-w-0 flex items-center gap-2">
            <h1 className="truncate text-sm font-medium text-[var(--c-ink)]">
              {manifest.title}
            </h1>
            {sidebarChapters[activeChapterIdx] && (
              <span className="hidden sm:inline truncate text-xs text-[var(--c-ink-3)]">
                · {sidebarChapters[activeChapterIdx].title}
              </span>
            )}
          </div>

          {isListenOnly ? (
            <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-[var(--c-accent-soft)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--c-accent)]">
              <Radio className="h-3 w-3" />
              Listen Only
            </span>
          ) : manifest.is_live ? (
            <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-[var(--c-accent-soft)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--c-accent)]">
              <span className="h-1.5 w-1.5 rounded-full bg-[var(--c-accent)] live-pulse-dot" />
              Live · {Math.round(manifest.progress * 100)}%
            </span>
          ) : null}
        </div>

        <div ref={controlsRef} className="relative flex items-center gap-1">
          {onChangeListenOnlyVoice && (
            <Button
              size="sm"
              variant="ghost"
              onClick={onChangeListenOnlyVoice}
              title="Change narrator voice"
              aria-label="Change narrator voice"
            >
              <Mic2 className="h-3.5 w-3.5 text-[var(--c-accent)]" />
              <span className="hidden sm:inline max-w-28 truncate">
                {listenOnlyVoiceLabel || "Voice"}
              </span>
            </Button>
          )}

          {manifest.epub_url && (
            <Button
              size="sm"
              variant={viewMode === "epub" ? "secondary" : "ghost"}
              onClick={() =>
                setViewMode((m) => (m === "synced" ? "epub" : "synced"))
              }
              title="Switch between synced text and original EPUB pages"
            >
              <BookOpen className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">
                {viewMode === "epub" ? "Synced" : "EPUB"}
              </span>
            </Button>
          )}

          {viewMode === "synced" && (
            <Button
              size="sm"
              variant={searchOpen || Boolean(normalizedSearch) ? "secondary" : "ghost"}
              onClick={() => {
                setAppearanceOpen(false);
                if (searchOpen) {
                  clearSearch();
                } else {
                  setSearchOpen(true);
                }
              }}
              title={STRINGS.reader.searchInBook}
              aria-label={STRINGS.reader.searchInBook}
            >
              <Search className="h-4 w-4" />
            </Button>
          )}

          <Button
            size="sm"
            variant={appearanceOpen ? "secondary" : "ghost"}
            onClick={() => {
              setSearchOpen(false);
              setAppearanceOpen((o) => !o);
            }}
            title={STRINGS.reader.appearance}
            aria-label={STRINGS.reader.appearance}
          >
            <span className="font-serif text-sm font-semibold">Aa</span>
          </Button>

          <Button
            size="sm"
            variant={fullScreen ? "secondary" : "ghost"}
            onClick={() => void toggleFullScreen()}
            title={
              fullScreen ? STRINGS.reader.exitFullScreen : STRINGS.reader.fullScreen
            }
            aria-label={
              fullScreen ? STRINGS.reader.exitFullScreen : STRINGS.reader.fullScreen
            }
          >
            {fullScreen ? (
              <Minimize2 className="h-4 w-4" />
            ) : (
              <Maximize2 className="h-4 w-4" />
            )}
          </Button>

          <Button
            size="sm"
            variant={chaptersOpen ? "secondary" : "ghost"}
            onClick={() => setChaptersOpen((o) => !o)}
            title={STRINGS.reader.chapters}
            aria-label={STRINGS.reader.chapters}
          >
            <List className="h-4 w-4" />
            <span className="hidden md:inline">{STRINGS.reader.chapters}</span>
          </Button>

          {/* Search Popover */}
          {searchOpen && viewMode === "synced" && (
            <Squircle
              radius={14}
              borderWidth={1}
              borderColor="var(--c-border-strong)"
              shadow="2xl"
              wrapperClassName="animate-popover-in absolute right-0 top-11 z-50 w-80 max-w-[calc(100vw-2rem)]"
              className="w-full bg-[var(--c-surface)] p-2.5 space-y-2"
            >
              <div className="flex items-center gap-1.5">
                <Search className="h-3.5 w-3.5 shrink-0 text-[var(--c-ink-3)]" />
                <input
                  autoFocus
                  type="text"
                  value={searchQuery}
                  onChange={(e) => {
                    setSearchQuery(e.target.value);
                    setMatchIdx(0);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Escape") {
                      e.preventDefault();
                      clearSearch();
                    } else if (e.key === "Enter" && matchingCueIds.length > 0) {
                      e.preventDefault();
                      if (e.shiftKey) {
                        setMatchIdx(
                          (i) =>
                            (i - 1 + matchingCueIds.length) % matchingCueIds.length,
                        );
                      } else {
                        setMatchIdx((i) => (i + 1) % matchingCueIds.length);
                      }
                    }
                  }}
                  placeholder="Find words or phrases..."
                  aria-label="Search transcript"
                  className="h-7 min-w-0 flex-1 bg-transparent text-xs text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)] focus:outline-none"
                />
                <button
                  type="button"
                  onClick={clearSearch}
                  aria-label="Clear search"
                  title="Clear search and close"
                  className="rounded-md p-1 text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>

              {searchQuery.trim() && (
                <div className="flex items-center justify-between border-t border-[var(--c-border)] pt-1.5 text-[11px] text-[var(--c-ink-3)]">
                  <span className="font-mono">
                    {matchingCueIds.length === 0
                      ? "0 matches"
                      : `${(matchIdx % matchingCueIds.length) + 1} of ${matchingCueIds.length}`}
                  </span>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      disabled={matchingCueIds.length === 0}
                      onClick={() =>
                        setMatchIdx(
                          (i) =>
                            (i - 1 + matchingCueIds.length) % matchingCueIds.length,
                        )
                      }
                      aria-label="Previous match"
                      className="rounded p-1 hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] disabled:opacity-35 cursor-pointer"
                    >
                      <ChevronUp className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      disabled={matchingCueIds.length === 0}
                      onClick={() =>
                        setMatchIdx((i) => (i + 1) % matchingCueIds.length)
                      }
                      aria-label="Next match"
                      className="rounded p-1 hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] disabled:opacity-35 cursor-pointer"
                    >
                      <ChevronDown className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              )}
            </Squircle>
          )}

          {/* Rich Appearance & Playback Popover */}
          {appearanceOpen && (
            <Squircle
              radius={16}
              borderWidth={1}
              borderColor="var(--c-border-strong)"
              shadow="2xl"
              wrapperClassName="animate-popover-in absolute right-0 top-11 z-50 w-80 max-w-[calc(100vw-1.5rem)]"
              className="w-full max-h-[min(32rem,calc(100dvh-18rem))] overflow-y-auto bg-[var(--c-surface)] p-4 space-y-4 text-xs"
            >
              <div className="space-y-1.5">
                <div className="font-medium text-[var(--c-ink-2)]">
                  {STRINGS.reader.readingTheme}
                </div>
                <div className="grid grid-cols-3 gap-1">
                  {(
                    [
                      ["app", "Auto"],
                      ["paper", "Paper"],
                      ["sepia", "Sepia"],
                      ["night", "Night"],
                      ["contrast", "Light"],
                      ["amoled", "Black"],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      onClick={() => {
                        setPaperTheme(id);
                        persistReaderPref({ reader_theme: id });
                      }}
                      className={cn(
                        "rounded-lg border py-1.5 text-[11px] font-medium cursor-pointer",
                        paperTheme === id
                          ? "border-[var(--c-accent)] bg-[var(--c-accent-soft)] text-[var(--c-accent)]"
                          : "border-[var(--c-border)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]",
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="font-medium text-[var(--c-ink-2)]">
                  {STRINGS.reader.fontFamily}
                </div>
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
                      onClick={() => {
                        setFontFamily(id);
                        persistReaderPref({ reader_font_family: id });
                      }}
                      className={cn(
                        "rounded-lg py-1.5 text-xs font-medium cursor-pointer",
                        fontFamily === id
                          ? "bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                          : "bg-[var(--c-elevated)] text-[var(--c-ink-2)]",
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="space-y-1">
                <div className="flex justify-between">
                  <span className="font-medium text-[var(--c-ink-2)]">
                    {STRINGS.reader.fontSize}
                  </span>
                  <span className="font-mono">{fontSizePx}px</span>
                </div>
                <input
                  type="range"
                  min={14}
                  max={30}
                  step={1}
                  value={fontSizePx}
                  onChange={(e) => {
                    const next = Number(e.target.value);
                    setFontSizePx(next);
                    persistReaderPref({ reader_font_size: next });
                  }}
                  className="w-full accent-[var(--c-accent)]"
                />
              </div>

              <div className="space-y-1">
                <div className="flex justify-between">
                  <span className="font-medium text-[var(--c-ink-2)]">
                    {STRINGS.reader.lineSpacing}
                  </span>
                  <span className="font-mono">{lineSpacing.toFixed(2)}</span>
                </div>
                <input
                  type="range"
                  min={1.4}
                  max={2.3}
                  step={0.05}
                  value={lineSpacing}
                  onChange={(e) => {
                    const next = Number(e.target.value);
                    setLineSpacing(next);
                    persistReaderPref({ reader_line_spacing: next });
                  }}
                  className="w-full accent-[var(--c-accent)]"
                />
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div className="space-y-1.5">
                  <div className="font-medium text-[var(--c-ink-2)]">
                    {STRINGS.reader.textWidth}
                  </div>
                  <div className="grid grid-cols-3 gap-1">
                    {(
                      [
                        ["compact", "S"],
                        ["comfortable", "M"],
                        ["wide", "L"],
                      ] as const
                    ).map(([id, label]) => (
                      <button
                        key={id}
                        type="button"
                        onClick={() => {
                          setWidthMode(id);
                          persistReaderPref({ reader_width: id });
                        }}
                        className={cn(
                          "rounded-lg py-1 text-[11px] font-medium cursor-pointer",
                          widthMode === id
                            ? "bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                            : "bg-[var(--c-elevated)] text-[var(--c-ink-2)]",
                        )}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="space-y-1.5">
                  <div className="font-medium text-[var(--c-ink-2)]">Align</div>
                  <div className="grid grid-cols-2 gap-1">
                    {(
                      [
                        ["left", "Left"],
                        ["justify", "Justify"],
                      ] as const
                    ).map(([id, label]) => (
                      <button
                        key={id}
                        type="button"
                        onClick={() => {
                          setTextAlign(id);
                          persistReaderPref({ reader_text_align: id });
                        }}
                        className={cn(
                          "rounded-lg py-1 text-[11px] font-medium cursor-pointer",
                          textAlign === id
                            ? "bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                            : "bg-[var(--c-elevated)] text-[var(--c-ink-2)]",
                        )}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              <div className="space-y-1.5">
                <div className="font-medium text-[var(--c-ink-2)]">
                  Highlight Style
                </div>
                <div className="grid grid-cols-4 gap-1">
                  {(
                    [
                      ["fill", "Fill"],
                      ["underline", "Line"],
                      ["pill", "Pill"],
                      ["focus", "Focus"],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      onClick={() => {
                        setHighlightStyle(id);
                        persistReaderPref({ reader_highlight_style: id });
                      }}
                      className={cn(
                        "rounded-lg py-1 text-[11px] font-medium cursor-pointer",
                        highlightStyle === id
                          ? "bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                          : "bg-[var(--c-elevated)] text-[var(--c-ink-2)]",
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              {onChangePlaybackRate && (
                <div className="space-y-1.5 border-t border-[var(--c-border)] pt-3">
                  <div className="flex justify-between">
                    <span className="font-medium text-[var(--c-ink-2)]">
                      Playback Speed
                    </span>
                    <span className="font-mono">{playbackRate.toFixed(2)}x</span>
                  </div>
                  <div className="flex flex-wrap gap-1">
                    {SPEED_PRESETS.map((spd) => (
                      <button
                        key={spd}
                        type="button"
                        onClick={() => onChangePlaybackRate(spd)}
                        className={cn(
                          "rounded-md px-2 py-0.5 font-mono text-[11px] cursor-pointer",
                          Math.abs(playbackRate - spd) < 0.02
                            ? "bg-[var(--c-accent)] text-white"
                            : "bg-[var(--c-elevated)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]",
                        )}
                      >
                        {spd}x
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {onChangeListenOnlyVoice && (
                <div className="flex items-center justify-between border-t border-[var(--c-border)] pt-3">
                  <span className="truncate text-[var(--c-ink-2)]">
                    Voice: <strong className="text-[var(--c-ink)]">{listenOnlyVoiceLabel}</strong>
                  </span>
                  <Button size="sm" variant="secondary" onClick={onChangeListenOnlyVoice}>
                    Change
                  </Button>
                </div>
              )}

              <div className="space-y-2 border-t border-[var(--c-border)] pt-3">
                <div className="flex items-center justify-between">
                  <span className="text-[var(--c-ink-2)]">
                    Word-by-word highlight
                  </span>
                  <Switch
                    checked={wordHighlight}
                    onChange={(v) => {
                      setWordHighlight(v);
                      persistReaderPref({ reader_word_highlight: v });
                    }}
                    label="Word-by-word highlight"
                  />
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-[var(--c-ink-2)]">
                    {STRINGS.reader.autoScroll}
                  </span>
                  <Switch
                    checked={followAlong}
                    onChange={(v) => {
                      setFollowAlong(v);
                      setUserScrolledAway(false);
                      persistReaderPref({ reader_auto_scroll: v });
                    }}
                    label={STRINGS.reader.autoScroll}
                  />
                </div>
              </div>
            </Squircle>
          )}
        </div>

        {/* Hairline reading progress bar along bottom edge of header */}
        {duration > 0 && (
          <div className="pointer-events-none absolute inset-x-0 bottom-0 h-[1.5px] bg-transparent">
            <div
              className="h-full bg-[var(--c-accent)]/70 transition-all duration-300"
              style={{ width: `${readPercent.toFixed(1)}%` }}
            />
          </div>
        )}
      </header>

      {/* Main Split Studio: Left Collapsible Chapters + Independently Scrollable Canvas */}
      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        {/* Left Chapters Sidebar */}
        {chaptersOpen && (
          <>
            <div
              onClick={() => setChaptersOpen(false)}
              className="fixed inset-0 z-30 bg-black/45 animate-fade-in lg:hidden"
              aria-hidden="true"
            />
            <aside className="animate-fade-in absolute inset-y-0 left-0 z-40 flex w-72 shrink-0 flex-col border-r border-[var(--c-border)] bg-[var(--c-surface)] lg:static">
              <div className="flex h-10 shrink-0 items-center justify-between border-b border-[var(--c-border)] px-3.5">
                <span className="text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                  {STRINGS.reader.chapters}
                </span>
                <button
                  type="button"
                  onClick={() => setChaptersOpen(false)}
                  aria-label="Hide chapters"
                  className="rounded p-1 text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>

              <div className="flex-1 overflow-y-auto divide-y divide-[var(--c-border)]/50 p-1.5">
                {viewMode === "epub" && epubToc.length > 0 ? (
                  epubToc.map((item, i) => (
                    <button
                      key={item.id || i}
                      type="button"
                      onClick={() => void renditionRef.current?.display(item.href)}
                      className="w-full rounded-lg px-3 py-2 text-left text-xs text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
                    >
                      {item.label}
                    </button>
                  ))
                ) : (
                  sidebarChapters.map((ch) => {
                    const isCur = ch.index === activeChapterIdx && ch.status === "ready";
                    const isGenerating = ch.status === "generating";
                    const isPending = ch.status === "pending";

                    return (
                      <div
                        key={ch.index}
                        className={cn(
                          "flex items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-xs transition-colors",
                          isCur
                            ? "bg-[var(--c-accent-soft)]/70"
                            : "hover:bg-[var(--c-hover)]",
                        )}
                      >
                        <button
                          type="button"
                          onClick={() => {
                            if (isListenOnly && onSelectChapter) {
                              setUserScrolledAway(false);
                              onSelectChapter(ch.index);
                            } else if (ch.status === "ready") {
                              setPendingNoticeChapter(null);
                              onSeek(ch.start);
                            } else {
                              scrollToPendingState(ch.title);
                            }
                            if (window.innerWidth < 1024) setChaptersOpen(false);
                          }}
                          className="min-w-0 flex-1 text-left cursor-pointer"
                        >
                          <div className="flex items-center gap-2">
                            {isGenerating ? (
                              <Loader2 className="h-3 w-3 shrink-0 animate-spin text-[var(--c-accent)]" />
                            ) : isPending ? (
                              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--c-ink-3)]/50" />
                            ) : null}
                            <span
                              className={cn(
                                "truncate font-medium",
                                isCur
                                  ? "text-[var(--c-accent)]"
                                  : isPending || isGenerating
                                    ? "text-[var(--c-ink-3)]"
                                    : "text-[var(--c-ink)]",
                              )}
                            >
                              {ch.title}
                            </span>
                          </div>
                          {(isGenerating || isPending) && (
                            <div className="mt-0.5 pl-4 text-[10.5px] text-[var(--c-ink-3)]">
                              {isGenerating ? "Generating..." : "Pending"}
                            </div>
                          )}
                        </button>

                        {canEditChapters && !isListenOnly && ch.status === "ready" && (
                          <div className="flex shrink-0 items-center gap-0.5">
                            <button
                              type="button"
                              onClick={() => onOpenChapterVoicePicker(ch.index)}
                              title="Change chapter voice"
                              className="rounded p-1 text-[var(--c-ink-3)] hover:bg-[var(--c-elevated)] hover:text-[var(--c-ink)] cursor-pointer"
                            >
                              <Mic2 className="h-3 w-3" />
                            </button>
                            <button
                              type="button"
                              onClick={() => onRegenerateChapter(ch.index)}
                              title="Regenerate chapter"
                              className="rounded p-1 text-[var(--c-ink-3)] hover:bg-[var(--c-elevated)] hover:text-[var(--c-ink)] cursor-pointer"
                            >
                              <RefreshCw className="h-3 w-3" />
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            </aside>
          </>
        )}

        {/* Independently Scrollable Reading Content */}
        {viewMode === "epub" && manifest.epub_url ? (
          <div
            className={cn(
              "relative flex-1 overflow-hidden",
              THEME_CLASSES[paperTheme],
            )}
          >
            <div ref={epubViewerRef} className="h-full w-full" />
            <div className="absolute bottom-3 right-3 flex gap-1.5">
              <Button
                size="sm"
                variant="secondary"
                onClick={() => void renditionRef.current?.prev()}
              >
                <ChevronLeft className="h-4 w-4" />
              </Button>
              <Button
                size="sm"
                variant="secondary"
                onClick={() => void renditionRef.current?.next()}
              >
                <ChevronRight className="h-4 w-4" />
              </Button>
            </div>
          </div>
        ) : (
          <div
            ref={scrollContainerRef}
            onScroll={() => {
              if (Date.now() - programmaticScrollAtRef.current < 350) return;
              if (followAlong && playing) setUserScrolledAway(true);
            }}
            onWheel={() => {
              if (followAlong && playing) setUserScrolledAway(true);
            }}
            onTouchMove={() => {
              if (followAlong && playing) setUserScrolledAway(true);
            }}
            onMouseUp={handleTextSelection}
            className={cn(
              "relative flex-1 overflow-y-auto px-6 py-12 sm:px-14 sm:py-16 transition-colors",
              THEME_CLASSES[paperTheme],
            )}
          >
            <article
              className={cn(
                "mx-auto space-y-14 antialiased",
                WIDTH_CLASSES[widthMode],
                FONT_CLASSES[fontFamily],
              )}
              style={{ fontSize: `${fontSizePx}px` }}
            >
              {groupedChapters.length === 0 ? (
                <div className="flex flex-col items-center justify-center py-20 text-center space-y-3">
                  <div className="flex h-11 w-11 items-center justify-center rounded-full bg-[var(--c-accent-soft)] text-[var(--c-accent)]">
                    {manifest.is_live ? (
                      <Loader2 className="h-5 w-5 animate-spin" />
                    ) : (
                      <Headphones className="h-5 w-5" />
                    )}
                  </div>
                  <h2 className="text-lg font-semibold">{manifest.title}</h2>
                  <p className="max-w-md text-sm opacity-75">
                    {manifest.is_live
                      ? "Preparing the opening passage. Audio and synced text will appear here automatically."
                      : "Audio is ready in the player bar below. Subtitles are required for synchronized reading."}
                  </p>
                </div>
              ) : (
                groupedChapters.map((group, gi) => {
                  const isChapterActive = group.chapterIndex === activeCueChapterIndex;
                  return (
                    <ChapterSection
                      key={group.chapterIndex}
                      group={group}
                      orderNumber={gi + 1}
                      activeCueId={
                        isChapterActive || isListenOnly ? activeCueId : null
                      }
                      activeMatchCueId={activeMatchCueId}
                      normalizedSearch={normalizedSearch}
                      currentTime={isChapterActive ? currentTime : -1}
                      lineSpacing={lineSpacing}
                      textAlign={textAlign}
                      highlightStyle={highlightStyle}
                      wordHighlight={wordHighlight}
                      canEditChapters={canEditChapters && !isListenOnly}
                      isListenOnly={isListenOnly}
                      onSeekCue={handleSeekCue}
                      onResetScrollAway={resetScrollAway}
                      onOpenFixModal={openFixModal}
                      onRegisterCue={registerCue}
                    />
                  );
                })
              )}

              {manifest.is_live && !isListenOnly && (pendingChapters.length > 0 || groupedChapters.length > 0) && (
                <div
                  ref={pendingSectionRef}
                  className="border-t border-current/15 pt-8 pb-12 text-center space-y-2"
                >
                  <div className="inline-flex items-center gap-2 text-xs font-medium text-[var(--c-accent)]">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    <span>
                      {pendingNoticeChapter
                        ? `Still generating "${pendingNoticeChapter}"...`
                        : "Still generating upcoming chapters..."}
                    </span>
                  </div>
                  <p className="text-xs opacity-65">
                    {Math.round(manifest.progress * 100)}% complete · New text and
                    audio stream here automatically as each section finishes.
                  </p>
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
                    scrollElementInContainer(
                      scrollContainerRef.current,
                      cueRefs.current.get(activeCueId),
                      "smooth",
                      () => {
                        programmaticScrollAtRef.current = Date.now();
                      },
                    );
                  }}
                  className="pointer-events-auto shadow-lg rounded-full animate-popover-in"
                >
                  <ArrowDown className="h-3.5 w-3.5" />
                  Jump to current line
                </Button>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Compact Transport in Full-Screen Focus Mode (non-listen-only) */}
      {fullScreen && !isListenOnly && (
        <div className="animate-popover-in fixed bottom-5 left-1/2 z-[75] flex -translate-x-1/2 items-center gap-2 rounded-full border border-[var(--c-border-strong)] bg-[var(--c-surface)]/95 px-4 py-2 shadow-2xl backdrop-blur-md">
          <Button size="sm" variant="ghost" onClick={() => onSkipBy(-15)}>
            <RotateCcw className="h-3.5 w-3.5" />
            15s
          </Button>
          <button
            type="button"
            onClick={onTogglePlay}
            className="flex h-9 w-9 items-center justify-center rounded-full bg-[var(--c-accent)] text-white transition-colors hover:bg-[var(--c-accent-hover)] cursor-pointer"
          >
            {waitingForChunk ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : playing ? (
              <Pause className="h-4 w-4" />
            ) : (
              <Play className="h-4 w-4 ml-0.5 fill-current" />
            )}
          </button>
          <Button size="sm" variant="ghost" onClick={() => onSkipBy(15)}>
            15s
            <RotateCw className="h-3.5 w-3.5" />
          </Button>
        </div>
      )}

      {/* Selection Floating Pill for Quick Pronunciation Fix */}
      {canEditChapters && !isListenOnly && selectionWord && selectionWord.word && (
        <button
          type="button"
          style={{ left: selectionWord.x, top: selectionWord.y }}
          onClick={() =>
            openFixModal(selectionWord.word, selectionWord.chapterIndex)
          }
          className="animate-popover-in fixed z-50 inline-flex items-center gap-1.5 rounded-full border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 py-1.5 text-xs font-medium text-[var(--c-ink)] shadow-xl hover:border-[var(--c-accent)] cursor-pointer"
        >
          <Volume2 className="h-3.5 w-3.5 text-[var(--c-accent)]" />
          {STRINGS.reader.fixPronunciation}: &ldquo;{selectionWord.word}&rdquo;
        </button>
      )}

      {/* Contextual Pronunciation Fix Dialog on Unified Modal */}
      <Modal
        open={fixModalWord !== null}
        onClose={() => setFixModalWord(null)}
        title={STRINGS.reader.fixPronunciation}
        subtitle="Teach Abogen how to pronounce this word in future chapters or audiobooks."
        maxWidth="max-w-md"
        footer={
          fixModalWord && (
            <div className="flex flex-wrap justify-end gap-2">
              <Button
                size="sm"
                variant="secondary"
                disabled={savingPron || !fixModalWord.word.trim()}
                onClick={async () => {
                  setSavingPron(true);
                  try {
                    await onSavePronunciation(
                      fixModalWord.word.trim(),
                      fixPronunciation.trim(),
                    );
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
                      fixModalWord.chapterIndex,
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
          )
        }
      >
        {fixModalWord && (
          <div className="space-y-3">
            <label className="block space-y-1">
              <span className="text-xs font-medium text-[var(--c-ink-2)]">
                {STRINGS.reader.wordLabel}
              </span>
              <Input
                value={fixModalWord.word}
                onChange={(e) =>
                  setFixModalWord((prev) =>
                    prev ? { ...prev, word: e.target.value } : null,
                  )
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
        )}
      </Modal>
    </div>
  );
}
