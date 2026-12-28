import {
  memo,
  useCallback,
  useDeferredValue,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Link, useSearchParams } from "react-router-dom";
import type { Book, NavItem, Rendition } from "epubjs";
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
  Mic2,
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
import type {
  JobChapterDTO,
  ProviderDescriptor,
  ReaderChapter,
  ReaderCue,
  ReaderManifest,
} from "../../api/types";
import { STRINGS } from "../../i18n/strings";
import { ApiVoiceBadge } from "../voices/VoiceIcons";
import { useSettings } from "../../lib/settings";
import { isTopmostOverlay, useOverlayLayer } from "../../lib/overlayStack";
import {
  Alert,
  Button,
  Input,
  Modal,
  Popover,
  SegmentedControl,
  Slider,
  Switch,
  ToggleChip,
  cn,
} from "../ui";
import {
  findActiveChapterIndex,
  findActiveCueIndex,
  findChapterCueMatches,
  formatPlaybackRate,
  formatWordSpacing,
  groupCuesIntoParagraphs,
  isReadableCueText,
  paceCueWords,
  sanitizeReaderText,
  splitTextHighlightSegments,
  wordSearchMatchMask,
  wordsMatchCueText,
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

/** Shared 44px mobile touch target that returns to the control height on desktop. */
const TOUCH_TARGET = "min-h-11 min-w-11 sm:min-h-0 sm:min-w-0";
const TEXT_TOUCH_TARGET = "min-h-11 sm:min-h-0";

const TOOLBAR_BUTTON_CLASS =
  "inline-flex h-[var(--control-height)] items-center justify-center gap-1.5 whitespace-nowrap rounded-md border border-transparent px-3 text-xs font-medium transition-colors cursor-pointer ds-focus disabled:cursor-not-allowed disabled:opacity-45";

const READER_COPY = {
  textAlignment: "Text alignment",
  highlightStyle: "Highlight style",
  previousPage: "Previous page",
  nextPage: "Next page",
  play: "Play",
  pause: "Pause",
  searchPlaceholder: "Find words or phrases...",
  searchEmpty: "0 matches",
  saveErrorTitle: "Could not save pronunciation",
  savingStatus: "Saving pronunciation rule...",
} as const;

function cleanPronunciationWord(value: string): string {
  return value.replace(/^[.,!?;:"'()]+|[.,!?;:"'()]+$/g, "");
}

export interface ReaderViewProps {
  manifest: ReaderManifest;
  jobChapters: JobChapterDTO[];
  providers: ProviderDescriptor[];
  canEditChapters?: boolean;
  isListenOnly?: boolean;
  listenOnlyActiveCueId?: number | null;
  listenOnlyVoiceLabel?: string;
  listenOnlyVoiceIsApi?: boolean;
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
  onCancelLiveJob?: () => void;
  cancellingLiveJob?: boolean;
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

interface CueSegmentProps {
  cue: ReaderCue;
  chapterIndex: number;
  isActive: boolean;
  isGenerating: boolean;
  isFocusedMatch: boolean;
  hasActiveCue: boolean;
  currentTime: number;
  normalizedSearch: string;
  highlightStyle: ReaderHighlightStyle;
  wordHighlight: boolean;
  canEditChapters: boolean;
  onSeekCue: (cue: ReaderCue) => void;
  onResetScrollAway: () => void;
  onOpenFixModal: (word: string, chapterIndex: number) => void;
  onRegisterCue: (id: number, node: HTMLSpanElement | null) => void;
}

/**
 * One memoized sentence cue. Word token arrays and search masks are computed
 * once per cue instead of on every playback tick, and inactive cues bail out of
 * re-rendering because their currentTime prop is held at -1.
 */
const CueSegment = memo(function CueSegment({
  cue,
  chapterIndex,
  isActive,
  isGenerating,
  isFocusedMatch,
  hasActiveCue,
  currentTime,
  normalizedSearch,
  highlightStyle,
  wordHighlight,
  canEditChapters,
  onSeekCue,
  onResetScrollAway,
  onOpenFixModal,
  onRegisterCue,
}: CueSegmentProps) {
  const cleanText = useMemo(() => sanitizeReaderText(cue.text), [cue.text]);
  const formattedWords = useMemo(() => {
    if (!wordHighlight) return null;
    const rawTimed =
      cue.words && cue.words.length > 0
        ? cue.words
            .map((w) => ({ ...w, text: sanitizeReaderText(w.text) }))
            .filter((w) => w.text.length > 0)
        : null;
    const timed = rawTimed && rawTimed.length > 0 ? formatWordSpacing(rawTimed) : null;
    if (timed && timed.length >= 1 && wordsMatchCueText(timed, cleanText)) {
      return timed;
    }
    const paced = paceCueWords(cleanText, cue.start, cue.end);
    if (paced.length > 0) return paced;
    return timed;
  }, [wordHighlight, cue.words, cleanText, cue.start, cue.end]);
  const wordSearchMask = useMemo(
    () =>
      formattedWords && normalizedSearch
        ? wordSearchMatchMask(formattedWords, normalizedSearch)
        : null,
    [formattedWords, normalizedSearch],
  );
  const isMatch = useMemo(
    () =>
      normalizedSearch.length > 0 &&
      cleanText.toLowerCase().includes(normalizedSearch),
    [cleanText, normalizedSearch],
  );
  const highlightSegments = useMemo(
    () =>
      !formattedWords && normalizedSearch
        ? splitTextHighlightSegments(cleanText, normalizedSearch)
        : null,
    [cleanText, formattedWords, normalizedSearch],
  );

  const activeWordIdx =
    isActive && formattedWords
      ? findActiveWordIndex(formattedWords, currentTime)
      : -1;
  const dimFocus =
    highlightStyle === "focus" && hasActiveCue && !isActive && !isGenerating;

  const activeCueClass =
    highlightStyle === "underline"
      ? "reader-cue-active underline decoration-2 decoration-[var(--c-accent)] underline-offset-[5px]"
      : highlightStyle === "pill"
        ? "reader-cue-active reader-cue-active-pill"
        : "reader-cue-active reader-cue-active-fill";

  const openFirstWordFix = useCallback(() => {
    const targetWord = cue.text.split(/\s+/)[0] || cue.text;
    onOpenFixModal(cleanPronunciationWord(targetWord), chapterIndex);
  }, [chapterIndex, cue.text, onOpenFixModal]);

  const handleActivate = useCallback(
    (checkSelection: boolean) => {
      if (checkSelection) {
        const sel = window.getSelection()?.toString().trim();
        if (sel) return;
      }
      onResetScrollAway();
      onSeekCue(cue);
    },
    [cue, onResetScrollAway, onSeekCue],
  );

  const handleClick = (e: React.MouseEvent<HTMLSpanElement>) => {
    if (e.altKey && canEditChapters) {
      e.preventDefault();
      openFirstWordFix();
      return;
    }
    handleActivate(true);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLSpanElement>) => {
    if (e.target !== e.currentTarget) return;
    if (e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    if (e.repeat) return;
    if (e.altKey && canEditChapters) {
      openFirstWordFix();
      return;
    }
    handleActivate(false);
  };

  const setRef = useCallback(
    (node: HTMLSpanElement | null) => onRegisterCue(cue.id, node),
    [cue.id, onRegisterCue],
  );

  return (
    <span
      ref={setRef}
      role="button"
      tabIndex={0}
      onClick={handleClick}
      onKeyDown={handleKeyDown}
      title={
        isGenerating
          ? "Preparing audio for this sentence..."
          : "Click to listen from here"
      }
      className={cn(
        "rounded-2xs cursor-pointer hover:bg-current/[0.05] ds-focus",
        isActive && activeCueClass,
        isGenerating && "reader-cue-generating abogen-sentence-loading",
        dimFocus && "opacity-40",
        isMatch && !isActive && "bg-[var(--c-warning)]/20",
        isFocusedMatch && "outline outline-1 outline-[var(--c-accent)]",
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
                      cleanPronunciationWord(w.text),
                      chapterIndex,
                    );
                  }}
                  className={cn(
                    wActive &&
                      (highlightStyle === "underline"
                        ? "reader-word-active reader-word-active-underline"
                        : "reader-word-active reader-word-active-solid"),
                    !wActive && wSearchMatch && "bg-[var(--c-warning)]/30 rounded-2xs",
                  )}
                >
                  {w.text}
                </span>
              </span>
            );
          })
        : highlightSegments
          ? highlightSegments.map((seg, si) =>
              seg.matched ? (
                <mark
                  key={si}
                  className="rounded-2xs bg-[var(--c-warning)]/30 text-inherit"
                >
                  {seg.text}
                </mark>
              ) : (
                <span key={si}>{seg.text}</span>
              ),
            )
          : cleanText}
    </span>
  );
});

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
    () => group.cues.filter((c) => !c.is_heading && isReadableCueText(c.text)),
    [group.cues],
  );
  const paragraphs = useMemo(
    () => groupCuesIntoParagraphs(visibleCues),
    [visibleCues],
  );

  return (
    <section
      data-chapter-index={group.chapterIndex}
      className="reader-chapter-section space-y-6"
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
              const isGenerating =
                isListenOnly && cue.status === "generating";
              const isFocusedMatch = cue.id === activeMatchCueId;

              return (
                <span key={cue.id}>
                  {cIdx > 0 && " "}
                  <CueSegment
                    cue={cue}
                    chapterIndex={group.chapterIndex}
                    isActive={isActive}
                    isGenerating={isGenerating}
                    isFocusedMatch={isFocusedMatch}
                    hasActiveCue={activeCueId !== null}
                    currentTime={isActive ? currentTime : -1}
                    normalizedSearch={normalizedSearch}
                    highlightStyle={highlightStyle}
                    wordHighlight={wordHighlight}
                    canEditChapters={canEditChapters}
                    onSeekCue={onSeekCue}
                    onResetScrollAway={onResetScrollAway}
                    onOpenFixModal={onOpenFixModal}
                    onRegisterCue={onRegisterCue}
                  />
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
  listenOnlyVoiceIsApi = false,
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
  onCancelLiveJob,
  cancellingLiveJob = false,
  onSavePronunciation,
}: ReaderViewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const pendingSectionRef = useRef<HTMLDivElement | null>(null);
  const epubViewerRef = useRef<HTMLDivElement | null>(null);
  const renditionRef = useRef<Rendition | null>(null);
  const cueRefs = useRef<Map<number, HTMLSpanElement>>(new Map());
  const chaptersButtonRef = useRef<HTMLButtonElement | null>(null);
  const chaptersCloseRef = useRef<HTMLButtonElement | null>(null);
  const wasChaptersOpenRef = useRef(false);
  const programmaticScrollAtRef = useRef(0);
  const persistTimerRef = useRef<number | null>(null);

  const [fullScreen, setFullScreen] = useState(false);
  const [searchParams, setSearchParams] = useSearchParams();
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
  const [textAlign, setTextAlign] = useState<ReaderTextAlign>("left");
  const [highlightStyle, setHighlightStyle] =
    useState<ReaderHighlightStyle>("fill");
  const [wordHighlight, setWordHighlight] = useState(true);
  const [followAlong, setFollowAlong] = useState(true);
  const [userScrolledAway, setUserScrolledAway] = useState(false);
  const hydratedPrefsRef = useRef(false);

  const [searchQuery, setSearchQuery] = useState("");
  const deferredSearchQuery = useDeferredValue(searchQuery);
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
  const [fixSavingMode, setFixSavingMode] = useState<"save" | "rebuild" | null>(
    null,
  );
  const [fixError, setFixError] = useState<string | null>(null);
  const savingPron = fixSavingMode !== null;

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

  const { setValues: setSettingValues } = useSettings();
  const persistReaderPref = useCallback(
    (patch: Record<string, unknown>) => {
      if (isListenOnly) return;
      if (persistTimerRef.current !== null) {
        window.clearTimeout(persistTimerRef.current);
      }
      // Debounced (reader sliders move continuously) and silent: these
      // are background reading preferences, written through the shared
      // store like every other setting.
      persistTimerRef.current = window.setTimeout(() => {
        persistTimerRef.current = null;
        void setSettingValues(patch, { notify: false });
      }, 300);
    },
    [isListenOnly, setSettingValues],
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
    window.requestAnimationFrame(() => {
      document
        .getElementById("reader-search-trigger")
        ?.focus({ preventScroll: true });
    });
  }, []);

  const cueById = useMemo(() => {
    const map = new Map<number, ReaderCue>();
    for (const cue of cues) {
      if (!map.has(cue.id)) map.set(cue.id, cue);
    }
    return map;
  }, [cues]);

  const activeCue = useMemo(() => {
    if (cues.length === 0) return null;
    if (isListenOnly && listenOnlyActiveCueId !== null) {
      return cueById.get(listenOnlyActiveCueId) ?? null;
    }
    if (!playing && currentTime <= 0.05) {
      return null;
    }
    const index = findActiveCueIndex(cues, currentTime);
    return index >= 0 ? cues[index] : null;
  }, [cues, cueById, isListenOnly, listenOnlyActiveCueId, playing, currentTime]);

  const activeCueId = activeCue?.id ?? null;
  const activeCueChapterIndex = activeCue?.chapter_index ?? null;

  const chapterOrdinalByIndex = useMemo(() => {
    const map = new Map<number, number>();
    chapters.forEach((chapter, index) => {
      if (!map.has(chapter.index)) map.set(chapter.index, index);
    });
    return map;
  }, [chapters]);

  const chapterMetaByIndex = useMemo(() => {
    const map = new Map<number, ReaderChapter>();
    for (const chapter of chapters) {
      if (!map.has(chapter.index)) map.set(chapter.index, chapter);
    }
    return map;
  }, [chapters]);

  const activeChapterIdx = useMemo(() => {
    if (chapters.length === 0) return 0;
    if (isListenOnly && activeCueChapterIndex !== null) {
      const matched = chapterOrdinalByIndex.get(activeCueChapterIndex);
      if (matched !== undefined) return matched;
    }
    return findActiveChapterIndex(chapters, currentTime);
  }, [
    chapters,
    chapterOrdinalByIndex,
    currentTime,
    isListenOnly,
    activeCueChapterIndex,
  ]);

  // Register fullscreen and mobile chapters drawer on the shared overlay stack
  // so Escape closes only the topmost layer (modals/popovers first).
  useOverlayLayer("reader-fullscreen", fullScreen, () => {
    setFullScreen(false);
    if (document.fullscreenElement) {
      void document.exitFullscreen().catch(() => {});
    }
  });
  useOverlayLayer("reader-chapters-drawer", chaptersOpen, () => {
    setChaptersOpen(false);
  });

  // Fullscreen API + Keyboard shortcuts
  useEffect(() => {
    const onFsChange = () => {
      if (!document.fullscreenElement && fullScreen) {
        setFullScreen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "f") {
        if (!isTopmostOverlay("reader-fullscreen") && !isTopmostOverlay("reader-chapters-drawer")) {
          // Allow search shortcut even inside Reader when no modal blocks it.
        }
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
  }, [fullScreen]);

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

  // Focus mode is entered from the player bar (?focus=1); the reader
  // toolbar intentionally has no focus button of its own (Esc exits).
  // Enter on the absent->present param transition (also covers clicking
  // the player button while already on this route), and drop the param
  // on exit so the next click re-triggers.
  const prevFocusParamRef = useRef<string | null>(null);
  useEffect(() => {
    const focus = searchParams.get("focus");
    const was = prevFocusParamRef.current;
    prevFocusParamRef.current = focus;
    if (focus === "1" && was !== "1" && !fullScreen) {
      void toggleFullScreen();
    }
  }, [searchParams, fullScreen]);

  const wasFullScreenRef = useRef(false);
  useEffect(() => {
    if (
      wasFullScreenRef.current &&
      !fullScreen &&
      searchParams.get("focus") === "1"
    ) {
      const next = new URLSearchParams(searchParams);
      next.delete("focus");
      setSearchParams(next, { replace: true });
    }
    wasFullScreenRef.current = fullScreen;
  }, [fullScreen, searchParams, setSearchParams]);

  // The shared Popover focuses its panel when opened; move focus into the
  // search field so typing and Enter match navigation work immediately.
  useEffect(() => {
    if (!searchOpen || viewMode !== "synced") return;
    const timer = window.setTimeout(() => {
      document.getElementById("reader-search-input")?.focus({
        preventScroll: true,
      });
    }, 0);
    return () => window.clearTimeout(timer);
  }, [searchOpen, viewMode]);

  // Move focus into the chapters drawer on open and return it to the trigger
  // when the drawer closes.
  useEffect(() => {
    const wasOpen = wasChaptersOpenRef.current;
    wasChaptersOpenRef.current = chaptersOpen;
    if (chaptersOpen) {
      const frame = window.requestAnimationFrame(() => {
        chaptersCloseRef.current?.focus({ preventScroll: true });
      });
      return () => window.cancelAnimationFrame(frame);
    }
    if (wasOpen) {
      chaptersButtonRef.current?.focus({ preventScroll: true });
    }
  }, [chaptersOpen]);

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
          ? "'JetBrains Mono', ui-monospace, SFMono-Regular, monospace"
          : fontFamily === "sans"
            ? "'Inter', system-ui, sans-serif"
            : "Georgia, 'Iowan Old Style', 'Palatino Linotype', 'Book Antiqua', serif";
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
  const applyEpubPreferencesRef = useRef(applyEpubPreferences);
  applyEpubPreferencesRef.current = applyEpubPreferences;

  // Dynamically load epubjs + jszip only when Original EPUB mode is opened,
  // and keep preference updates separate so resizing text never destroys the book.
  useEffect(() => {
    if (viewMode !== "epub" || !manifest.epub_url || !epubViewerRef.current) return;
    let cancelled = false;
    let activeBook: Book | null = null;
    const container = epubViewerRef.current;

    void Promise.all([import("epubjs"), import("jszip")]).then(
      ([epubModule, jszipModule]) => {
        if (cancelled || !container) return;
        const ePubFn = epubModule.default;
        const JSZipCtor = jszipModule.default;
        (window as unknown as Record<string, unknown>).JSZip = JSZipCtor;
        const book: Book = ePubFn(manifest.epub_url!);
        activeBook = book;
        const rendition = book.renderTo(container, {
          width: "100%",
          height: "100%",
          spread: "none",
          allowScriptedContent: false,
        });
        renditionRef.current = rendition;
        void rendition.display().then(() => applyEpubPreferencesRef.current(rendition));
        book.loaded.navigation
          .then((nav) => {
            if (!cancelled) setEpubToc(nav.toc ?? []);
          })
          .catch(() => {
            if (!cancelled) setEpubToc([]);
          });
      },
    );

    return () => {
      cancelled = true;
      renditionRef.current = null;
      try {
        activeBook?.destroy();
      } catch {
        // ignore
      }
    };
  }, [viewMode, manifest.epub_url]);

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
        const chMeta = chapterMetaByIndex.get(chapterIndex);
        return {
          chapterIndex,
          title:
            chMeta?.title ||
            (chapterIndex === 0 ? manifest.title : `Chapter ${chapterIndex + 1}`),
          cues: items,
        };
      });
  }, [cues, chapterMetaByIndex, manifest.title]);

  const matchingCueIds = useMemo(() => {
    const q = deferredSearchQuery.trim().toLowerCase();
    if (!q) return [];
    const groupedHits = findChapterCueMatches(groupedChapters, q);
    return groupedHits
      .map((h) => groupedChapters[h.chapterIndex]?.cues[h.cueIndex]?.id)
      .filter((id): id is number => id !== undefined);
  }, [groupedChapters, deferredSearchQuery]);

  const activeMatchCueId =
    matchingCueIds.length > 0
      ? matchingCueIds[matchIdx % matchingCueIds.length]
      : null;
  const activeMatchChapterIndex =
    activeMatchCueId !== null ? cueById.get(activeMatchCueId)?.chapter_index ?? null : null;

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
      word: cleanPronunciationWord(selected),
      chapterIndex,
      x: Math.min(window.innerWidth - 180, Math.max(16, rect.left)),
      y: Math.max(16, rect.top - 42),
    });
  }, [canEditChapters, activeChapterIdx]);

  const openFixModal = useCallback((word: string, chapterIndex: number) => {
    setSelectionWord(null);
    setFixModalWord({ word, chapterIndex });
    setFixPronunciation(word);
    setFixError(null);
    setFixSavingMode(null);
  }, []);

  const resetScrollAway = useCallback(() => {
    setUserScrolledAway(false);
  }, []);

  const registerCue = useCallback((id: number, node: HTMLSpanElement | null) => {
    if (node) cueRefs.current.set(id, node);
    else cueRefs.current.delete(id);
  }, []);

  const onSeekRef = useRef(onSeek);
  onSeekRef.current = onSeek;
  const onSelectCueRef = useRef(onSelectCue);
  onSelectCueRef.current = onSelectCue;
  const isListenOnlyRef = useRef(isListenOnly);
  isListenOnlyRef.current = isListenOnly;

  const handleSeekCue = useCallback((cue: ReaderCue) => {
    if (isListenOnlyRef.current && onSelectCueRef.current) {
      onSelectCueRef.current(cue.id);
    } else {
      onSeekRef.current(cue.start);
    }
  }, []);

  const handleSaveFix = async (regenerate: boolean) => {
    if (!fixModalWord || !fixModalWord.word.trim() || savingPron) return;
    setFixSavingMode(regenerate ? "rebuild" : "save");
    setFixError(null);
    try {
      await onSavePronunciation(
        fixModalWord.word.trim(),
        fixPronunciation.trim(),
        regenerate ? fixModalWord.chapterIndex : undefined,
      );
      setFixModalWord(null);
      setFixError(null);
    } catch (err) {
      setFixError(
        err instanceof Error && err.message
          ? err.message
          : "Could not save the pronunciation rule.",
      );
    } finally {
      setFixSavingMode(null);
    }
  };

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
    ? "/reader"
    : manifest.job_id
      ? `/books/${encodeURIComponent(manifest.job_id)}`
      : "/library";
  const normalizedSearch = deferredSearchQuery.trim().toLowerCase();
  const searchPending = deferredSearchQuery !== searchQuery;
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
              className="inline-flex h-8 w-8 items-center justify-center rounded-sm text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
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
            <span className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-[var(--c-accent-soft)] px-2.5 py-0.5 text-[11px] font-medium tabular-nums text-[var(--c-accent)]">
              <span className="h-1.5 w-1.5 rounded-full bg-[var(--c-accent)] live-pulse-dot" />
              Live · {Math.round(manifest.progress * 100)}%
            </span>
          ) : null}
        </div>

        <div className="relative flex items-center gap-1">
          {onChangeListenOnlyVoice && (
            <Button
              size="sm"
              variant="ghost"
              className={TOUCH_TARGET}
              onClick={onChangeListenOnlyVoice}
              title="Change narrator voice"
              aria-label="Change narrator voice"
            >
              <Mic2 className="h-3.5 w-3.5 text-[var(--c-accent)]" />
              <span className="hidden sm:inline max-w-28 truncate">
                {listenOnlyVoiceLabel || "Voice"}
              </span>
              {listenOnlyVoiceIsApi && (
                <span className="hidden sm:inline">
                  <ApiVoiceBadge />
                </span>
              )}
            </Button>
          )}

          {manifest.epub_url && (
            <Button
              size="sm"
              variant="ghost"
              className={cn(
                TOUCH_TARGET,
                viewMode === "epub" &&
                  "text-[var(--c-accent)] hover:text-[var(--c-accent)]",
              )}
              onClick={() =>
                setViewMode((m) => (m === "synced" ? "epub" : "synced"))
              }
              title="Switch between synced text and original EPUB pages"
              aria-label={
                viewMode === "epub"
                  ? "Switch to synced text"
                  : "Open EPUB pages"
              }
            >
              <BookOpen className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">
                {viewMode === "epub" ? "Synced" : "EPUB"}
              </span>
            </Button>
          )}

          {viewMode === "synced" && (
            <Popover
              ariaLabel={STRINGS.reader.searchInBook}
              align="end"
              open={searchOpen}
              onOpenChange={(open) => {
                setSearchOpen(open);
                if (open) {
                  setAppearanceOpen(false);
                } else if (!searchQuery.trim()) {
                  setMatchIdx(0);
                }
              }}
              panelClassName="w-80 max-w-[calc(100vw-1.5rem)] p-2.5 space-y-2"
              trigger={(triggerProps) => (
                <button
                  {...triggerProps}
                  id="reader-search-trigger"
                  type="button"
                  aria-haspopup="dialog"
                  aria-expanded={searchOpen}
                  title={STRINGS.reader.searchInBook}
                  aria-label={STRINGS.reader.searchInBook}
                  className={cn(
                    TOOLBAR_BUTTON_CLASS,
                    TOUCH_TARGET,
                    searchOpen || Boolean(normalizedSearch)
                      ? "text-[var(--c-accent)] hover:bg-[var(--c-hover)] hover:text-[var(--c-accent)]"
                      : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
                  )}
                >
                  <Search className="h-4 w-4" />
                </button>
              )}
            >
              <div className="relative min-w-0 flex-1">
                <Search
                  className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--c-ink-3)]"
                  aria-hidden="true"
                />
                <Input
                  id="reader-search-input"
                  type="text"
                  value={searchQuery}
                  onChange={(e) => {
                    setSearchQuery(e.target.value);
                    setMatchIdx(0);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && matchingCueIds.length > 0) {
                      e.preventDefault();
                      if (e.shiftKey) {
                        setMatchIdx(
                          (i) =>
                            (i - 1 + matchingCueIds.length) %
                            matchingCueIds.length,
                        );
                      } else {
                        setMatchIdx((i) => (i + 1) % matchingCueIds.length);
                      }
                    }
                  }}
                  placeholder={READER_COPY.searchPlaceholder}
                  aria-label="Search transcript"
                  className="h-11 pl-8 pr-12 text-xs sm:h-9 sm:pr-10"
                />
                <button
                  type="button"
                  onClick={clearSearch}
                  aria-label="Clear search"
                  title="Clear search and close"
                  className="absolute right-0.5 top-1/2 inline-flex h-8 w-8 -translate-y-1/2 cursor-pointer items-center justify-center rounded-xs text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>

              {searchQuery.trim() && (
                <div
                  className="flex items-center justify-between border-t border-[var(--c-border)] pt-1.5 text-[11px] text-[var(--c-ink-3)]"
                  aria-busy={searchPending}
                >
                  <span className="font-mono tabular-nums">
                    {searchPending
                      ? "Searching..."
                      : matchingCueIds.length === 0
                        ? READER_COPY.searchEmpty
                        : `${(matchIdx % matchingCueIds.length) + 1} of ${matchingCueIds.length}`}
                  </span>
                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      disabled={matchingCueIds.length === 0 || searchPending}
                      onClick={() =>
                        setMatchIdx(
                          (i) =>
                            (i - 1 + matchingCueIds.length) %
                            matchingCueIds.length,
                        )
                      }
                      aria-label="Previous match"
                      className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-xs hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] disabled:opacity-35 ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
                    >
                      <ChevronUp className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      disabled={matchingCueIds.length === 0 || searchPending}
                      onClick={() =>
                        setMatchIdx((i) => (i + 1) % matchingCueIds.length)
                      }
                      aria-label="Next match"
                      className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-xs hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] disabled:opacity-35 ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
                    >
                      <ChevronDown className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              )}
            </Popover>
          )}

          <Popover
            ariaLabel={STRINGS.reader.appearance}
            align="end"
            open={appearanceOpen}
            onOpenChange={(open) => {
              setAppearanceOpen(open);
              if (open) setSearchOpen(false);
            }}
            panelClassName="w-80 max-w-[calc(100vw-1.5rem)] p-4 space-y-4 text-xs"
            trigger={(triggerProps) => (
              <button
                {...triggerProps}
                type="button"
                aria-haspopup="dialog"
                aria-expanded={appearanceOpen}
                title={STRINGS.reader.appearance}
                aria-label={STRINGS.reader.appearance}
                className={cn(
                  TOOLBAR_BUTTON_CLASS,
                  TOUCH_TARGET,
                  appearanceOpen
                    ? "text-[var(--c-accent)] hover:bg-[var(--c-hover)] hover:text-[var(--c-accent)]"
                    : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
                )}
              >
                <span className="font-serif text-sm font-semibold">Aa</span>
              </button>
            )}
          >
            <div className="space-y-1.5">
              <div className="font-medium text-[var(--c-ink-2)]">
                {STRINGS.reader.readingTheme}
              </div>
              <SegmentedControl
                ariaLabel={STRINGS.reader.readingTheme}
                size="sm"
                layout="grid"
                columns={3}
                value={paperTheme}
                onChange={(v) => {
                  setPaperTheme(v as typeof paperTheme);
                  persistReaderPref({ reader_theme: v });
                }}
                options={[
                  { value: "app", label: "Auto" },
                  { value: "paper", label: "Paper" },
                  { value: "sepia", label: "Sepia" },
                  { value: "night", label: "Night" },
                  { value: "contrast", label: "Light" },
                  { value: "amoled", label: "Black" },
                ]}
              />
            </div>

            <div className="space-y-1.5">
              <div className="font-medium text-[var(--c-ink-2)]">
                {STRINGS.reader.fontFamily}
              </div>
              <SegmentedControl
                ariaLabel={STRINGS.reader.fontFamily}
                size="sm"
                value={fontFamily}
                onChange={(v) => {
                  setFontFamily(v as typeof fontFamily);
                  persistReaderPref({ reader_font_family: v });
                }}
                options={[
                  { value: "serif", label: "Serif" },
                  { value: "sans", label: "Sans" },
                  { value: "mono", label: "Mono" },
                ]}
              />
            </div>

            <div className="space-y-1">
              <div className="flex justify-between">
                <span className="font-medium text-[var(--c-ink-2)]">
                  {STRINGS.reader.fontSize}
                </span>
                <span className="font-mono tabular-nums">{fontSizePx}px</span>
              </div>
              <Slider
                aria-label={STRINGS.reader.fontSize}
                aria-valuetext={`${fontSizePx}px`}
                min={14}
                max={30}
                step={1}
                value={fontSizePx}
                onChange={(e) => {
                  const next = Number(e.target.value);
                  setFontSizePx(next);
                  persistReaderPref({ reader_font_size: next });
                }}
                className="w-full"
              />
            </div>

            <div className="space-y-1">
              <div className="flex justify-between">
                <span className="font-medium text-[var(--c-ink-2)]">
                  {STRINGS.reader.lineSpacing}
                </span>
                <span className="font-mono tabular-nums">
                  {lineSpacing.toFixed(2)}
                </span>
              </div>
              <Slider
                aria-label={STRINGS.reader.lineSpacing}
                aria-valuetext={lineSpacing.toFixed(2)}
                min={1.4}
                max={2.3}
                step={0.05}
                value={lineSpacing}
                onChange={(e) => {
                  const next = Number(e.target.value);
                  setLineSpacing(next);
                  persistReaderPref({ reader_line_spacing: next });
                }}
                className="w-full"
              />
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div className="space-y-1.5">
                <div className="font-medium text-[var(--c-ink-2)]">
                  {STRINGS.reader.textWidth}
                </div>
                <SegmentedControl
                  ariaLabel={STRINGS.reader.textWidth}
                  size="sm"
                  value={widthMode}
                  onChange={(v) => {
                    setWidthMode(v as typeof widthMode);
                    persistReaderPref({ reader_width: v });
                  }}
                  options={[
                    { value: "compact", label: "S", ariaLabel: "Compact width" },
                    {
                      value: "comfortable",
                      label: "M",
                      ariaLabel: "Comfortable width",
                    },
                    { value: "wide", label: "L", ariaLabel: "Wide width" },
                  ]}
                />
              </div>

              <div className="space-y-1.5">
                <div className="font-medium text-[var(--c-ink-2)]">
                  {READER_COPY.textAlignment}
                </div>
                <SegmentedControl
                  ariaLabel={READER_COPY.textAlignment}
                  size="sm"
                  value={textAlign}
                  onChange={(v) => {
                    setTextAlign(v as typeof textAlign);
                    persistReaderPref({ reader_text_align: v });
                  }}
                  options={[
                    { value: "left", label: "Left" },
                    { value: "justify", label: "Justify" },
                  ]}
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <div className="font-medium text-[var(--c-ink-2)]">
                {READER_COPY.highlightStyle}
              </div>
              <SegmentedControl
                ariaLabel={READER_COPY.highlightStyle}
                size="sm"
                value={highlightStyle}
                onChange={(v) => {
                  setHighlightStyle(v as typeof highlightStyle);
                  persistReaderPref({ reader_highlight_style: v });
                }}
                options={[
                  { value: "fill", label: "Fill" },
                  { value: "underline", label: "Line" },
                  { value: "pill", label: "Pill" },
                  { value: "focus", label: "Focus" },
                ]}
              />
            </div>

            {onChangePlaybackRate && (
              <div className="space-y-1.5 border-t border-[var(--c-border)] pt-3">
                <div className="flex justify-between">
                  <span className="font-medium text-[var(--c-ink-2)]">
                    Playback speed
                  </span>
                  <span className="font-mono tabular-nums">
                    {formatPlaybackRate(playbackRate)}
                  </span>
                </div>
                <div className="flex flex-wrap gap-1">
                  {SPEED_PRESETS.map((spd) => (
                    <ToggleChip
                      key={spd}
                      className="font-mono tabular-nums min-h-11 sm:min-h-0"
                      active={Math.abs(playbackRate - spd) < 0.02}
                      onClick={() => onChangePlaybackRate(spd)}
                    >
                      {formatPlaybackRate(spd)}
                    </ToggleChip>
                  ))}
                </div>
              </div>
            )}

            {onChangeListenOnlyVoice && (
              <div className="flex items-center justify-between border-t border-[var(--c-border)] pt-3">
                <span className="truncate text-[var(--c-ink-2)]">
                  Voice:{" "}
                  <strong className="text-[var(--c-ink)]">
                    {listenOnlyVoiceLabel}
                  </strong>
                  {listenOnlyVoiceIsApi && (
                    <span className="ml-1.5">
                      <ApiVoiceBadge />
                    </span>
                  )}
                </span>
                <Button
                  size="sm"
                  variant="secondary"
                  className={TEXT_TOUCH_TARGET}
                  onClick={() => {
                    setAppearanceOpen(false);
                    onChangeListenOnlyVoice();
                  }}
                >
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
          </Popover>

          <button
            ref={chaptersButtonRef}
            type="button"
            onClick={() => setChaptersOpen((o) => !o)}
            title={STRINGS.reader.chapters}
            aria-label={STRINGS.reader.chapters}
            aria-expanded={chaptersOpen}
            aria-controls={chaptersOpen ? "reader-chapters-panel" : undefined}
            className={cn(
              TOOLBAR_BUTTON_CLASS,
              TOUCH_TARGET,
              chaptersOpen
                ? "text-[var(--c-accent)] hover:bg-[var(--c-hover)] hover:text-[var(--c-accent)]"
                : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
            )}
          >
            <List className="h-4 w-4" />
            <span className="hidden md:inline">{STRINGS.reader.chapters}</span>
          </button>
        </div>

        {/* Hairline reading progress bar along bottom edge of header */}
        {duration > 0 && (
          <div className="pointer-events-none absolute inset-x-0 bottom-0 h-[1.5px] bg-transparent">
            <div
              className="h-full bg-[var(--c-accent)]/70 transition-all duration-[var(--duration-slow)] ease-[var(--ease-out)]"
              style={{ width: `${readPercent.toFixed(1)}%` }}
            />
          </div>
        )}
      </header>

      {/* Calm live-generation bar with direct Cancel control */}
      {manifest.is_live && !isListenOnly && (
        <div
          role="status"
          aria-live="polite"
          className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--c-border)] bg-[var(--c-surface)] px-4 py-2 text-xs sm:px-5"
        >
          <div className="flex min-w-0 items-center gap-2 text-[var(--c-ink-2)]">
            <Loader2
              className="h-3.5 w-3.5 shrink-0 animate-spin text-[var(--c-accent)] motion-reduce:animate-none"
              aria-hidden="true"
            />
            <span className="truncate tabular-nums">
              Generating audio: {Math.round(manifest.progress * 100)}% complete
              {sidebarChapters[activeChapterIdx]?.title
                ? ` - ${sidebarChapters[activeChapterIdx].title}`
                : ""}
            </span>
          </div>
          {onCancelLiveJob && (
            <Button
              size="sm"
              variant="secondary"
              disabled={cancellingLiveJob}
              onClick={onCancelLiveJob}
              className="min-h-11 sm:min-h-0"
            >
              {cancellingLiveJob ? "Cancelling..." : "Cancel"}
            </Button>
          )}
        </div>
      )}

      {/* Clear terminal status notice when a conversion was cancelled or failed */}
      {!isListenOnly &&
        (manifest.status === "cancelled" || manifest.status === "failed") && (
          <div className="shrink-0 border-b border-[var(--c-border)] bg-[var(--c-surface)] px-4 py-2.5 sm:px-5">
            <Alert
              tone={manifest.status === "cancelled" ? "warning" : "danger"}
              title={
                manifest.status === "cancelled"
                  ? "Conversion cancelled"
                  : "Conversion failed"
              }
              action={
                <div className="flex flex-wrap gap-2">
                  <Link
                    to="/library"
                    className="inline-flex h-8 items-center rounded-md border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 text-xs font-medium text-[var(--c-ink)] hover:bg-[var(--c-hover)] ds-focus"
                  >
                    Back to Library
                  </Link>
                  <Link
                    to="/new"
                    className="inline-flex h-8 items-center rounded-md border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 text-xs font-medium text-[var(--c-ink)] hover:bg-[var(--c-hover)] ds-focus"
                  >
                    Open Create
                  </Link>
                </div>
              }
            >
              {manifest.status === "cancelled"
                ? "Background generation stopped. No further audio will be created."
                : manifest.error || "An error stopped this conversion before it finished."}
            </Alert>
          </div>
        )}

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
            <aside
              id="reader-chapters-panel"
              aria-label={STRINGS.reader.chapters}
              tabIndex={-1}
              onKeyDown={(e) => {
                if (e.key === "Escape") {
                  e.preventDefault();
                  e.stopPropagation();
                  setChaptersOpen(false);
                }
              }}
              className="animate-fade-in absolute inset-y-0 left-0 z-40 flex w-72 shrink-0 flex-col border-r border-[var(--c-border)] bg-[var(--c-surface)] outline-none focus:outline-none lg:static"
            >
              <div className="flex h-10 shrink-0 items-center justify-between border-b border-[var(--c-border)] px-3.5">
                <span className="text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                  {STRINGS.reader.chapters}
                </span>
                <button
                  ref={chaptersCloseRef}
                  type="button"
                  onClick={() => setChaptersOpen(false)}
                  aria-label="Hide chapters"
                  title="Hide chapters"
                  className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-xs text-[var(--c-ink-3)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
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
                      className="w-full rounded-sm px-3 py-2 text-left text-xs text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer ds-focus min-h-11 sm:min-h-0"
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
                          "flex items-center justify-between gap-2 rounded-sm px-2.5 py-2 text-xs transition-colors",
                          isCur
                            ? "bg-[var(--c-accent-soft)]/70"
                            : "hover:bg-[var(--c-hover)]",
                        )}
                      >
                        <button
                          type="button"
                          aria-current={isCur ? "true" : undefined}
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
                          className="min-w-0 flex-1 rounded-xs text-left cursor-pointer ds-focus min-h-11 sm:min-h-0"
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
                              aria-label="Change chapter voice"
                              className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-xs text-[var(--c-ink-3)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
                            >
                              <Mic2 className="h-3 w-3" />
                            </button>
                            <button
                              type="button"
                              onClick={() => onRegenerateChapter(ch.index)}
                              title="Regenerate chapter"
                              aria-label="Regenerate chapter"
                              className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-xs text-[var(--c-ink-3)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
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
                aria-label={READER_COPY.previousPage}
                title={READER_COPY.previousPage}
                className={TOUCH_TARGET}
                onClick={() => void renditionRef.current?.prev()}
              >
                <ChevronLeft className="h-4 w-4" aria-hidden="true" />
              </Button>
              <Button
                size="sm"
                variant="secondary"
                aria-label={READER_COPY.nextPage}
                title={READER_COPY.nextPage}
                className={TOUCH_TARGET}
                onClick={() => void renditionRef.current?.next()}
              >
                <ChevronRight className="h-4 w-4" aria-hidden="true" />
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
                      <Loader2 className="h-5 w-5 animate-spin motion-reduce:animate-none" />
                    ) : manifest.status === "cancelled" || manifest.status === "failed" ? (
                      <X className="h-5 w-5" />
                    ) : (
                      <Headphones className="h-5 w-5" />
                    )}
                  </div>
                  <h2 className="text-lg font-semibold">{manifest.title}</h2>
                  <p className="max-w-md text-sm opacity-75">
                    {manifest.is_live
                      ? "Preparing the opening passage. Audio and synced text will appear here automatically."
                      : manifest.status === "cancelled"
                        ? "This conversion was cancelled before any readable text was ready."
                        : manifest.status === "failed"
                          ? manifest.error || "This conversion failed before any readable text was ready."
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
                      activeMatchCueId={
                        group.chapterIndex === activeMatchChapterIndex
                          ? activeMatchCueId
                          : null
                      }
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
                  <p className="text-xs opacity-65 tabular-nums">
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
                  className="pointer-events-auto rounded-full animate-popover-in"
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
        <div
          role="group"
          aria-label="Playback controls"
          className="animate-popover-in fixed bottom-5 left-1/2 z-[75] flex -translate-x-1/2 items-center gap-2 rounded-full border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-4 py-2"
        >
          <Button
            size="sm"
            variant="ghost"
            className={TEXT_TOUCH_TARGET}
            aria-label={STRINGS.player.skipBack}
            title={STRINGS.player.skipBack}
            onClick={() => onSkipBy(-15)}
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            15s
          </Button>
          <button
            type="button"
            onClick={onTogglePlay}
            aria-label={playing ? READER_COPY.pause : READER_COPY.play}
            title={playing ? READER_COPY.pause : READER_COPY.play}
            aria-busy={waitingForChunk}
            className={cn(
              "flex h-9 w-9 cursor-pointer items-center justify-center rounded-full transition-colors ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0 motion-reduce:transition-none",
              waitingForChunk
                ? "cursor-wait bg-[var(--c-local)] text-[var(--c-primary-ink)] opacity-60"
                : playing
                  ? "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-local-hover)]"
                  : "bg-[var(--c-primary)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary-hover)]",
            )}
          >
            {waitingForChunk ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            ) : playing ? (
              <Pause className="h-4 w-4 fill-current" aria-hidden="true" />
            ) : (
              <Play className="ml-0.5 h-4 w-4 fill-current" aria-hidden="true" />
            )}
          </button>
          <Button
            size="sm"
            variant="ghost"
            className={TEXT_TOUCH_TARGET}
            aria-label={STRINGS.player.skipForward}
            title={STRINGS.player.skipForward}
            onClick={() => onSkipBy(15)}
          >
            15s
            <RotateCw className="h-3.5 w-3.5" aria-hidden="true" />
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
          className="animate-popover-in fixed z-50 inline-flex items-center gap-1.5 rounded-full border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 py-1.5 text-xs font-medium text-[var(--c-ink)] hover:border-[var(--c-accent)] cursor-pointer ds-focus min-h-11 sm:min-h-0"
        >
          <Volume2 className="h-3.5 w-3.5 text-[var(--c-accent)]" />
          {STRINGS.reader.fixPronunciation}: &ldquo;{selectionWord.word}&rdquo;
        </button>
      )}

      {/* Contextual Pronunciation Fix Dialog on Unified Modal */}
      <Modal
        open={fixModalWord !== null}
        onClose={() => {
          if (savingPron) return;
          setFixModalWord(null);
          setFixError(null);
        }}
        title={STRINGS.reader.fixPronunciation}
        subtitle="Teach Abogen how to pronounce this word in future chapters or audiobooks."
        maxWidth="max-w-md"
        footer={
          fixModalWord && (
            <div className="flex flex-wrap items-center justify-end gap-2">
              <span
                role="status"
                aria-live="polite"
                className="mr-auto text-[11px] text-[var(--c-ink-3)]"
              >
                {savingPron ? READER_COPY.savingStatus : ""}
              </span>
              <Button
                size="sm"
                variant="ghost"
                className={TEXT_TOUCH_TARGET}
                disabled={savingPron}
                onClick={() => {
                  setFixModalWord(null);
                  setFixError(null);
                }}
              >
                Cancel
              </Button>
              <Button
                size="sm"
                variant="secondary"
                className={TEXT_TOUCH_TARGET}
                disabled={savingPron || !fixModalWord.word.trim()}
                aria-busy={fixSavingMode === "save"}
                onClick={() => void handleSaveFix(false)}
              >
                {fixSavingMode === "save" && (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                )}
                {STRINGS.reader.saveRule}
              </Button>
              <Button
                size="sm"
                variant="accent"
                className={TEXT_TOUCH_TARGET}
                disabled={savingPron || !fixModalWord.word.trim()}
                aria-busy={fixSavingMode === "rebuild"}
                onClick={() => void handleSaveFix(true)}
              >
                {fixSavingMode === "rebuild" && (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                )}
                {STRINGS.reader.saveAndRegenerate}
              </Button>
            </div>
          )
        }
      >
        {fixModalWord && (
          <div className="space-y-3" aria-busy={savingPron}>
            {fixError && (
              <Alert tone="danger" title={READER_COPY.saveErrorTitle}>
                {fixError}
              </Alert>
            )}
            <label className="block space-y-1">
              <span className="text-xs font-medium text-[var(--c-ink-2)]">
                {STRINGS.reader.wordLabel}
              </span>
              <Input
                value={fixModalWord.word}
                disabled={savingPron}
                onChange={(e) => {
                  setFixError(null);
                  setFixModalWord((prev) =>
                    prev ? { ...prev, word: e.target.value } : null,
                  );
                }}
              />
            </label>

            <label className="block space-y-1">
              <span className="text-xs font-medium text-[var(--c-ink-2)]">
                {STRINGS.reader.spokenAsLabel}
              </span>
              <Input
                autoFocus
                value={fixPronunciation}
                disabled={savingPron}
                onChange={(e) => {
                  setFixError(null);
                  setFixPronunciation(e.target.value);
                }}
                placeholder="Phonetic spelling (e.g. Ack-uh-ron)"
              />
            </label>
          </div>
        )}
      </Modal>
    </div>
  );
}
