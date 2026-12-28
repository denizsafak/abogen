import {
  memo,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";
import { useNavigate } from "react-router-dom";
import {
  Check,
  Gauge,
  Loader2,
  Maximize2,
  Moon,
  Pause,
  Play,
  RotateCcw,
  RotateCw,
  SkipBack,
  SkipForward,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import { STRINGS } from "../../i18n/strings";
import {
  useBookPlayerCore,
  useBookPlayerProgress,
  useBookPlayerVolume,
  type SleepTimerState,
} from "../../lib/bookPlayer";
import { formatClockTime } from "../../lib/format";
import { BookCover } from "../books/BookCover";
import { formatPlaybackRate } from "../reader/readerSearch";
import { Popover, Slider, ToggleChip, cn } from "../ui";

const SPEED_OPTIONS = [0.75, 0.9, 1.0, 1.15, 1.25, 1.5, 1.75, 2.0];

const SLEEP_MINUTE_OPTIONS = [15, 30, 45, 60];

const PlayerScrubber = memo(function PlayerScrubber({
  isListenOnly,
  sentenceCount,
  safeDuration,
  duration,
  isLive,
  playing,
  seek,
}: {
  isListenOnly: boolean;
  sentenceCount: number;
  safeDuration: number;
  duration: number;
  isLive: boolean;
  playing: boolean;
  seek: (seconds: number, autoPlay?: boolean) => void;
}) {
  const { currentTime, listenCursor } = useBookPlayerProgress();
  const remaining = Math.max(0, duration - currentTime);

  return (
    <div className="flex w-full items-center gap-2">
      <span className="w-11 text-right font-mono text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
        {isListenOnly ? String(listenCursor + 1) : formatClockTime(currentTime)}
      </span>
      <Slider
        min={0}
        max={safeDuration}
        step={isListenOnly ? 1 : 0.25}
        value={Math.min(isListenOnly ? listenCursor : currentTime, safeDuration)}
        onChange={(e) => seek(Number(e.target.value), playing)}
        aria-label="Playback position"
        className="h-1 flex-1 cursor-pointer"
      />
      <span className="w-12 font-mono text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
        {isListenOnly
          ? `/ ${sentenceCount}`
          : duration > 0
            ? `-${formatClockTime(remaining)}`
            : isLive
              ? "Live"
              : "0:00"}
      </span>
    </div>
  );
});

const PlayerSleepLabel = memo(function PlayerSleepLabel({
  sleepTimer,
}: {
  sleepTimer: SleepTimerState;
}) {
  const { sleepRemainingSec } = useBookPlayerProgress();
  if (sleepTimer.mode === "minutes" && sleepRemainingSec !== null) {
    return (
      <span className="font-mono text-[10px] tabular-nums">
        {Math.ceil(sleepRemainingSec / 60)}m
      </span>
    );
  }
  if (sleepTimer.mode === "chapter_end") {
    return <span className="text-[10px]">Ch</span>;
  }
  return null;
});

const PlayerVolumeControl = memo(function PlayerVolumeControl() {
  const { volume, muted, setVolume, toggleMute } = useBookPlayerVolume();
  const [showVolumePct, setShowVolumePct] = useState(false);
  const volumePctTimerRef = useRef<number | null>(null);

  const showVolumePctBriefly = () => {
    setShowVolumePct(true);
    if (volumePctTimerRef.current) window.clearTimeout(volumePctTimerRef.current);
    volumePctTimerRef.current = window.setTimeout(
      () => setShowVolumePct(false),
      900,
    );
  };

  useEffect(() => {
    return () => {
      if (volumePctTimerRef.current) {
        window.clearTimeout(volumePctTimerRef.current);
      }
    };
  }, []);

  return (
    <div className="flex items-center gap-1.5">
      <button
        type="button"
        onClick={toggleMute}
        title={muted ? "Unmute" : "Mute"}
        aria-label={muted ? "Unmute" : "Mute"}
        aria-pressed={muted}
        className="flex h-7 w-7 cursor-pointer items-center justify-center rounded-sm text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
      >
        {muted || volume === 0 ? (
          <VolumeX className="h-3.5 w-3.5" aria-hidden="true" />
        ) : (
          <Volume2 className="h-3.5 w-3.5" aria-hidden="true" />
        )}
      </button>
      <div className="relative">
        <div
          aria-hidden="true"
          style={{
            left: `calc(8px + (100% - 16px) * ${muted ? 0 : volume})`,
          }}
          className={cn(
            "pointer-events-none absolute -top-6 -translate-x-1/2 rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-1.5 py-0.5 font-mono text-[10px] leading-none tabular-nums text-[var(--c-ink)] transition-all duration-[var(--duration-fast)] ease-[var(--ease-out)] motion-reduce:transition-none",
            showVolumePct
              ? "translate-y-0 opacity-100"
              : "translate-y-1 opacity-0",
          )}
        >
          {Math.round((muted ? 0 : volume) * 100)}%
        </div>
        <Slider
          min={0}
          max={1}
          step={0.05}
          value={muted ? 0 : volume}
          onChange={(e) => setVolume(Number(e.target.value))}
          onPointerDown={() => setShowVolumePct(true)}
          onWheel={() => showVolumePctBriefly()}
          onPointerUp={() => setShowVolumePct(false)}
          onPointerCancel={() => setShowVolumePct(false)}
          onFocus={() => setShowVolumePct(true)}
          onBlur={() => setShowVolumePct(false)}
          aria-label="Volume"
          aria-valuetext={`${Math.round((muted ? 0 : volume) * 100)}%`}
          className="w-16 cursor-pointer sm:w-24"
        />
      </div>
    </div>
  );
});

/**
 * Spotify-like persistent bottom audio player bar for audiobooks ONLY.
 * Appears cleanly whenever a book is actively playing, paused mid-session,
 * or live-streaming during generation.
 */
export const BookPlayerBar = memo(function BookPlayerBar() {
  const navigate = useNavigate();
  const {
    activeBook,
    chapters,
    currentChapterIndex,
    playing,
    waitingForChunk,
    isLive,
    duration,
    playbackRate,
    sleepTimer,
    listenSession,
    togglePlay,
    seek,
    skipBy,
    nextChapter,
    prevChapter,
    setPlaybackRate,
    setSleepTimerMinutes,
    setSleepAtChapterEnd,
    closePlayer,
  } = useBookPlayerCore();

  const [openPopover, setOpenPopover] = useState<"speed" | "sleep" | null>(null);

  if (!activeBook) return null;

  const isListenOnly = Boolean(activeBook.listenSessionId && listenSession);
  const safeDuration = isListenOnly
    ? Math.max((listenSession?.sentences.length ?? 1) - 1, 1)
    : Math.max(duration, 0.01);
  const currentChapter = chapters[currentChapterIndex];
  const speedLabel = formatPlaybackRate(playbackRate);
  const readerPath = activeBook.listenSessionId
    ? `/listen/${encodeURIComponent(activeBook.listenSessionId)}`
    : activeBook.jobId
      ? `/books/${encodeURIComponent(activeBook.jobId)}/reader`
      : activeBook.audioPath && activeBook.readable
        ? `/library/reader?path=${encodeURIComponent(activeBook.audioPath)}`
        : null;

  const closeSleepMenu = () => {
    setOpenPopover(null);
    window.requestAnimationFrame(() => {
      document.getElementById("player-sleep-trigger")?.focus({
        preventScroll: true,
      });
    });
  };

  const handleSleepMenuKeyDown = (
    event: ReactKeyboardEvent<HTMLDivElement>,
  ) => {
    const items = Array.from(
      event.currentTarget.querySelectorAll<HTMLButtonElement>(
        '[role="menuitemradio"]:not([disabled])',
      ),
    );
    if (items.length === 0) return;
    const currentIndex = items.indexOf(
      document.activeElement as HTMLButtonElement,
    );
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const delta = event.key === "ArrowDown" ? 1 : -1;
      const nextIndex =
        currentIndex === -1
          ? delta === 1
            ? 0
            : items.length - 1
          : (currentIndex + delta + items.length) % items.length;
      items[nextIndex].focus();
    } else if (event.key === "Home") {
      event.preventDefault();
      items[0].focus();
    } else if (event.key === "End") {
      event.preventDefault();
      items[items.length - 1].focus();
    }
  };

  const sleepOptions = [
    {
      key: "off",
      label: STRINGS.player.sleepOff,
      active: sleepTimer.mode === "off",
      onClick: () => setSleepTimerMinutes(null),
    },
    ...SLEEP_MINUTE_OPTIONS.map((minutes) => ({
      key: `${minutes}`,
      label: `${minutes} minutes`,
      active: sleepTimer.mode === "minutes" && sleepTimer.minutes === minutes,
      onClick: () => setSleepTimerMinutes(minutes),
    })),
    {
      key: "chapter_end",
      label: STRINGS.player.sleepChapterEnd,
      active: sleepTimer.mode === "chapter_end",
      onClick: () => setSleepAtChapterEnd(),
    },
  ];

  return (
    <div
      className="relative z-30 shrink-0 border-t border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2.5 md:px-5"
      role="region"
      aria-label="Audiobook Player"
    >
      <div className="flex w-full flex-col gap-2 lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)_minmax(0,1fr)] lg:items-center lg:gap-4">
        {/* Left: Cover + Book & Chapter Title */}
        <div className="flex min-w-0 items-center justify-between gap-2.5">
          <button
            type="button"
            onClick={() => {
              if (readerPath) navigate(readerPath);
            }}
            disabled={!readerPath}
            title={readerPath ? STRINGS.player.expandReader : undefined}
            className={cn(
              "group flex min-w-0 items-center gap-3 rounded-md text-left ds-focus min-h-11 sm:min-h-0",
              readerPath ? "cursor-pointer" : "cursor-default",
            )}
          >
            <BookCover
              title={activeBook.title}
              author={activeBook.author}
              coverUrl={activeBook.coverUrl}
              size="sm"
            />
            <div className="min-w-0">
              <div className="flex items-center gap-1.5">
                <span
                  className={cn(
                    "truncate text-[13px] font-semibold text-[var(--c-ink)]",
                    readerPath && "group-hover:underline underline-offset-2",
                  )}
                >
                  {activeBook.title}
                </span>
                {isLive && !isListenOnly && (
                  <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[var(--c-accent-soft)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--c-accent)]">
                    <span className="h-1.5 w-1.5 rounded-full bg-[var(--c-accent)] live-pulse-dot" />
                    Live
                  </span>
                )}
              </div>
              <div className="truncate text-[11.5px] text-[var(--c-ink-2)]">
                {waitingForChunk
                  ? STRINGS.player.bufferingLive
                  : currentChapter?.title ||
                    activeBook.author ||
                    STRINGS.player.nowPlaying}
              </div>
            </div>
          </button>

          {/* Compact close on small screens */}
          <button
            type="button"
            onClick={closePlayer}
            title={isListenOnly ? "Exit Listen Only" : STRINGS.player.closePlayer}
            aria-label={
              isListenOnly ? "Exit Listen Only" : STRINGS.player.closePlayer
            }
            className="flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-sm text-[var(--c-ink-3)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0 lg:hidden"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        {/* Center: Transport + Scrubber */}
        <div className="flex flex-col items-center gap-1">
          <div className="flex items-center gap-1.5 sm:gap-2.5">
            {chapters.length > 1 && (
              <button
                type="button"
                onClick={prevChapter}
                title={STRINGS.player.previousChapter}
                aria-label={STRINGS.player.previousChapter}
                className="flex h-7 w-7 cursor-pointer items-center justify-center rounded-full text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
              >
                <SkipBack className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
              </button>
            )}

            <button
              type="button"
              onClick={() => skipBy(-15)}
              title={STRINGS.player.skipBack}
              aria-label={STRINGS.player.skipBack}
              className="inline-flex h-7 cursor-pointer items-center gap-0.5 rounded-full px-2 text-[11px] font-medium text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="tabular-nums">15</span>
            </button>

            <button
              type="button"
              onClick={togglePlay}
              disabled={duration <= 0 && !isLive}
              title={
                waitingForChunk
                  ? "Pause loading (Space)"
                  : playing
                    ? "Pause (Space)"
                    : "Play (Space)"
              }
              aria-label={
                waitingForChunk ? "Pause loading" : playing ? "Pause" : "Play"
              }
              aria-busy={waitingForChunk}
              className={cn(
                "flex h-9 w-9 cursor-pointer items-center justify-center rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-40 ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0 motion-reduce:transition-none",
                waitingForChunk
                  ? "bg-[var(--c-local)] text-[var(--c-primary-ink)] opacity-75 hover:opacity-90"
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

            <button
              type="button"
              onClick={() => skipBy(15)}
              title={STRINGS.player.skipForward}
              aria-label={STRINGS.player.skipForward}
              className="inline-flex h-7 cursor-pointer items-center gap-0.5 rounded-full px-2 text-[11px] font-medium text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
            >
              <span className="tabular-nums">15</span>
              <RotateCw className="h-3.5 w-3.5" aria-hidden="true" />
            </button>

            {chapters.length > 1 && (
              <button
                type="button"
                onClick={nextChapter}
                title={STRINGS.player.nextChapter}
                aria-label={STRINGS.player.nextChapter}
                className="flex h-7 w-7 cursor-pointer items-center justify-center rounded-full text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
              >
                <SkipForward className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
              </button>
            )}
          </div>

          <PlayerScrubber
            isListenOnly={isListenOnly}
            sentenceCount={listenSession?.sentences.length ?? 0}
            safeDuration={safeDuration}
            duration={duration}
            isLive={isLive}
            playing={playing}
            seek={seek}
          />
        </div>

        {/* Right: Speed, Sleep Timer, Volume, Chapters, Expand Reader */}
        <div className="relative flex items-center justify-between gap-1.5 lg:justify-end">
          <Popover
            ariaLabel={STRINGS.player.playbackSpeed}
            align="end"
            open={openPopover === "speed"}
            onOpenChange={(open) => setOpenPopover(open ? "speed" : null)}
            panelClassName="w-56 max-w-[calc(100vw-1rem)] p-3 space-y-2.5"
            trigger={(triggerProps) => (
              <button
                {...triggerProps}
                type="button"
                aria-haspopup="dialog"
                aria-expanded={openPopover === "speed"}
                title={`${STRINGS.player.playbackSpeed} ${speedLabel}`}
                aria-label={`${STRINGS.player.playbackSpeed} ${speedLabel}`}
                className={cn(
                  "inline-flex h-7 cursor-pointer items-center gap-1 rounded-full border px-2 transition-colors ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0",
                  playbackRate !== 1
                    ? "border-transparent text-[var(--c-accent)]"
                    : "border-transparent text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
                )}
              >
                <Gauge className="h-3.5 w-3.5" aria-hidden="true" />
                {playbackRate !== 1 && (
                  <span className="font-mono text-[10px] tabular-nums">
                    {speedLabel}
                  </span>
                )}
              </button>
            )}
          >
            <div className="flex items-center justify-between text-xs font-semibold">
              <span>{STRINGS.player.playbackSpeed}</span>
              <span className="font-mono tabular-nums text-[var(--c-accent)]">
                {speedLabel}
              </span>
            </div>
            <Slider
              aria-label={STRINGS.player.playbackSpeed}
              aria-valuetext={speedLabel}
              min={0.5}
              max={2.5}
              step={0.05}
              value={playbackRate}
              onChange={(e) => setPlaybackRate(Number(e.target.value))}
              className="w-full"
            />
            <div
              className="grid grid-cols-4 gap-1"
              role="group"
              aria-label={STRINGS.player.playbackSpeed}
            >
              {SPEED_OPTIONS.map((rate) => (
                <ToggleChip
                  key={rate}
                  className="justify-center font-mono tabular-nums min-h-11 sm:min-h-0"
                  active={Math.abs(playbackRate - rate) < 0.01}
                  onClick={() => setPlaybackRate(rate)}
                >
                  {formatPlaybackRate(rate)}
                </ToggleChip>
              ))}
            </div>
          </Popover>

          <Popover
            ariaLabel={STRINGS.player.sleepTimerLabel}
            align="end"
            open={openPopover === "sleep"}
            onOpenChange={(open) => setOpenPopover(open ? "sleep" : null)}
            panelClassName="w-48 p-1.5 space-y-0.5"
            trigger={(triggerProps) => (
              <button
                {...triggerProps}
                id="player-sleep-trigger"
                type="button"
                aria-haspopup="dialog"
                aria-expanded={openPopover === "sleep"}
                title={STRINGS.player.sleepTimerLabel}
                aria-label={STRINGS.player.sleepTimerLabel}
                className={cn(
                  "inline-flex h-7 cursor-pointer items-center gap-1 rounded-full border px-2 text-[11px] font-medium transition-colors ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0",
                  sleepTimer.mode !== "off"
                    ? "border-transparent text-[var(--c-accent)]"
                    : "border-transparent text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
                )}
              >
                <Moon className="h-3.5 w-3.5" aria-hidden="true" />
                <PlayerSleepLabel sleepTimer={sleepTimer} />
              </button>
            )}
          >
            <div className="px-2.5 py-1 text-[11px] font-semibold text-[var(--c-ink-3)]">
              {STRINGS.player.sleepTimerLabel}
            </div>
            <div
              role="menu"
              aria-label={STRINGS.player.sleepTimerLabel}
              onKeyDown={handleSleepMenuKeyDown}
              className="space-y-0.5"
            >
              {sleepOptions.map((opt) => (
                <button
                  key={opt.key}
                  type="button"
                  role="menuitemradio"
                  aria-checked={opt.active}
                  onClick={() => {
                    opt.onClick();
                    closeSleepMenu();
                  }}
                  className={cn(
                    "flex w-full cursor-pointer items-center justify-between rounded-concentric px-2.5 py-1.5 text-left text-xs transition-colors ds-focus min-h-11 sm:min-h-0",
                    opt.active
                      ? "bg-[var(--c-hover)] font-medium text-[var(--c-ink)]"
                      : "text-[var(--c-ink)] hover:bg-[var(--c-hover)]",
                  )}
                >
                  <span>{opt.label}</span>
                  {opt.active && (
                    <Check className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                </button>
              ))}
            </div>
          </Popover>

          {/* Volume */}
          <PlayerVolumeControl />

          {readerPath && (
            <button
              type="button"
              onClick={() =>
                navigate(
                  `${readerPath}${readerPath.includes("?") ? "&" : "?"}focus=1`,
                )
              }
              title={STRINGS.player.expandReader}
              aria-label={STRINGS.player.expandReader}
              className="flex h-7 w-7 cursor-pointer items-center justify-center rounded-sm text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
            >
              <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          )}

          <button
            type="button"
            onClick={closePlayer}
            title={isListenOnly ? "Exit Listen Only" : STRINGS.player.closePlayer}
            aria-label={
              isListenOnly ? "Exit Listen Only" : STRINGS.player.closePlayer
            }
            className="hidden h-7 w-7 cursor-pointer items-center justify-center rounded-sm text-[var(--c-ink-3)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus min-h-11 min-w-11 sm:min-h-0 sm:min-w-0 lg:flex"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      </div>
    </div>
  );
});
