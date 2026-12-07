import { useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import {
  List,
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
import { useBookPlayer } from "../../lib/bookPlayer";
import { useScrollbarPadding } from "../../hooks/useScrollbarPadding";
import { Squircle } from "../../lib/squircle";
import { BookCover } from "../books/BookCover";
import { cn } from "../ui";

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

const SPEED_OPTIONS = [0.75, 0.9, 1.0, 1.15, 1.25, 1.5, 1.75, 2.0];

/**
 * Spotify-like persistent bottom audio player bar for audiobooks ONLY.
 * Appears cleanly whenever a book is actively playing, paused mid-session,
 * or live-streaming during generation.
 */
export function BookPlayerBar() {
  const navigate = useNavigate();
  const location = useLocation();
  const {
    activeBook,
    chapters,
    currentChapterIndex,
    playing,
    waitingForChunk,
    isLive,
    currentTime,
    duration,
    playbackRate,
    volume,
    muted,
    sleepTimer,
    sleepRemainingSec,
    listenSession,
    listenCursor,
    selectListenOnlyChapter,
    togglePlay,
    seek,
    skipBy,
    nextChapter,
    prevChapter,
    setPlaybackRate,
    setVolume,
    toggleMute,
    setSleepTimerMinutes,
    setSleepAtChapterEnd,
    closePlayer,
  } = useBookPlayer();

  const [openPopover, setOpenPopover] = useState<"speed" | "sleep" | "chapters" | null>(null);
  const chaptersRef = useScrollbarPadding<HTMLDivElement>(6).ref;
  const popoverRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!openPopover) return;
    const onDown = (e: MouseEvent) => {
      if (!popoverRef.current?.contains(e.target as Node)) {
        setOpenPopover(null);
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [openPopover]);

  if (!activeBook) return null;

  const isListenOnly = Boolean(activeBook.listenSessionId && listenSession);
  const safeDuration = isListenOnly
    ? Math.max((listenSession?.sentences.length ?? 1) - 1, 1)
    : Math.max(duration, 0.01);
  const currentChapter = chapters[currentChapterIndex];
  const remaining = Math.max(0, duration - currentTime);
  const readerPath = activeBook.listenSessionId
    ? `/listen/${encodeURIComponent(activeBook.listenSessionId)}`
    : activeBook.jobId
      ? `/books/${encodeURIComponent(activeBook.jobId)}/reader`
      : activeBook.audioPath && activeBook.readable
        ? `/library/reader?path=${encodeURIComponent(activeBook.audioPath)}`
        : null;
  const onReaderRoute = readerPath ? location.pathname + location.search === readerPath : false;

  return (
    <div
      className="relative z-30 shrink-0 border-t border-[var(--c-border)] bg-[var(--c-sidebar)]/95 px-3 py-2.5 backdrop-blur-md md:px-5"
      role="region"
      aria-label="Audiobook Player"
    >
      <div className="mx-auto flex max-w-7xl flex-col gap-2 lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)_minmax(0,1fr)] lg:items-center lg:gap-4">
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
              "group flex min-w-0 items-center gap-3 text-left",
              readerPath ? "cursor-pointer" : "cursor-default"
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
                    readerPath && "group-hover:underline underline-offset-2"
                  )}
                >
                  {activeBook.title}
                </span>
                {isLive && (
                  <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-[var(--c-accent-soft)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--c-accent)]">
                    <span className="h-1.5 w-1.5 rounded-full bg-[var(--c-accent)] live-pulse-dot" />
                    {isListenOnly ? "Listen Only" : "Live"}
                  </span>
                )}
              </div>
              <div className="truncate text-[11.5px] text-[var(--c-ink-2)]">
                {waitingForChunk
                  ? STRINGS.player.bufferingLive
                  : currentChapter?.title || activeBook.author || STRINGS.player.nowPlaying}
              </div>
            </div>
          </button>

          {/* Compact close on small screens */}
          <button
            type="button"
            onClick={closePlayer}
            title={isListenOnly ? "Exit Listen Only" : STRINGS.player.closePlayer}
            aria-label={isListenOnly ? "Exit Listen Only" : STRINGS.player.closePlayer}
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] lg:hidden cursor-pointer"
          >
            <X className="h-4 w-4" />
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
                className="flex h-7 w-7 items-center justify-center rounded-full text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
              >
                <SkipBack className="h-3.5 w-3.5" />
              </button>
            )}

            <button
              type="button"
              onClick={() => skipBy(-15)}
              title={STRINGS.player.skipBack}
              aria-label={STRINGS.player.skipBack}
              className="inline-flex h-7 items-center gap-0.5 rounded-full px-2 text-[11px] font-medium text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              <span>15</span>
            </button>

            <button
              type="button"
              onClick={togglePlay}
              disabled={duration <= 0 && !isLive}
              title={playing ? "Pause (Space)" : "Play (Space)"}
              aria-label={playing ? "Pause" : "Play"}
              className="flex h-9 w-9 items-center justify-center rounded-full bg-[var(--c-accent)] text-white shadow-sm transition-all hover:scale-105 hover:bg-[var(--c-accent-hover)] disabled:opacity-40 cursor-pointer"
            >
              {waitingForChunk ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : playing ? (
                <Pause className="h-4 w-4" />
              ) : (
                <Play className="h-4 w-4 ml-0.5 fill-current" />
              )}
            </button>

            <button
              type="button"
              onClick={() => skipBy(15)}
              title={STRINGS.player.skipForward}
              aria-label={STRINGS.player.skipForward}
              className="inline-flex h-7 items-center gap-0.5 rounded-full px-2 text-[11px] font-medium text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
            >
              <span>15</span>
              <RotateCw className="h-3.5 w-3.5" />
            </button>

            {chapters.length > 1 && (
              <button
                type="button"
                onClick={nextChapter}
                title={STRINGS.player.nextChapter}
                aria-label={STRINGS.player.nextChapter}
                className="flex h-7 w-7 items-center justify-center rounded-full text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
              >
                <SkipForward className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          <div className="flex w-full items-center gap-2">
            <span className="w-11 text-right font-mono text-[10.5px] text-[var(--c-ink-3)]">
              {isListenOnly ? String(listenCursor + 1) : formatClock(currentTime)}
            </span>
            <input
              type="range"
              min={0}
              max={safeDuration}
              step={isListenOnly ? 1 : 0.25}
              value={Math.min(isListenOnly ? listenCursor : currentTime, safeDuration)}
              onChange={(e) => seek(Number(e.target.value), playing)}
              aria-label="Playback position"
              className="h-1 flex-1 accent-[var(--c-accent)] cursor-pointer"
            />
            <span className="w-12 font-mono text-[10.5px] text-[var(--c-ink-3)]">
              {isListenOnly
                ? `/ ${listenSession?.sentences.length ?? 0}`
                : duration > 0
                  ? `-${formatClock(remaining)}`
                  : isLive
                    ? "Live"
                    : "0:00"}
            </span>
          </div>
        </div>

        {/* Right: Speed, Sleep Timer, Volume, Chapters, Expand Reader */}
        <div
          ref={popoverRef}
          className="relative flex items-center justify-between gap-1.5 lg:justify-end"
        >
          {/* Speed pill */}
          <button
            type="button"
            onClick={() => setOpenPopover((cur) => (cur === "speed" ? null : "speed"))}
            title={STRINGS.player.playbackSpeed}
            className="h-7 rounded-full border border-[var(--c-border)] bg-[var(--c-elevated)]/70 px-2.5 font-mono text-[11px] font-medium text-[var(--c-ink)] hover:bg-[var(--c-elevated)] cursor-pointer"
          >
            {playbackRate.toFixed(playbackRate % 0.25 === 0 ? 2 : 1)}x
          </button>

          {/* Sleep timer */}
          <button
            type="button"
            onClick={() => setOpenPopover((cur) => (cur === "sleep" ? null : "sleep"))}
            title={STRINGS.player.sleepTimerLabel}
            aria-label={STRINGS.player.sleepTimerLabel}
            className={cn(
              "inline-flex h-7 items-center gap-1 rounded-full border px-2 text-[11px] font-medium transition-colors cursor-pointer",
              sleepTimer.mode !== "off"
                ? "border-[var(--c-accent)]/50 bg-[var(--c-accent-soft)] text-[var(--c-accent)]"
                : "border-transparent text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
            )}
          >
            <Moon className="h-3.5 w-3.5" />
            {sleepTimer.mode === "minutes" && sleepRemainingSec !== null && (
              <span className="font-mono text-[10px]">
                {Math.ceil(sleepRemainingSec / 60)}m
              </span>
            )}
            {sleepTimer.mode === "chapter_end" && (
              <span className="text-[10px]">Ch</span>
            )}
          </button>

          {/* Chapters quick toggle */}
          {chapters.length > 0 && (
            <button
              type="button"
              onClick={() => setOpenPopover((cur) => (cur === "chapters" ? null : "chapters"))}
              title="Chapters"
              aria-label="Chapters"
              className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
            >
              <List className="h-3.5 w-3.5" />
            </button>
          )}

          {/* Volume */}
          <div className="hidden sm:flex items-center gap-1.5">
            <button
              type="button"
              onClick={toggleMute}
              aria-label={muted ? "Unmute" : "Mute"}
              className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
            >
              {muted || volume === 0 ? (
                <VolumeX className="h-3.5 w-3.5" />
              ) : (
                <Volume2 className="h-3.5 w-3.5" />
              )}
            </button>
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={muted ? 0 : volume}
              onChange={(e) => setVolume(Number(e.target.value))}
              aria-label="Volume"
              className="w-16 accent-[var(--c-accent)] cursor-pointer"
            />
          </div>

          {readerPath && !onReaderRoute && (
            <button
              type="button"
              onClick={() => navigate(readerPath)}
              title={STRINGS.player.expandReader}
              aria-label={STRINGS.player.expandReader}
              className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
            >
              <Maximize2 className="h-3.5 w-3.5" />
            </button>
          )}

          <button
            type="button"
            onClick={closePlayer}
            title={isListenOnly ? "Exit Listen Only" : STRINGS.player.closePlayer}
            aria-label={isListenOnly ? "Exit Listen Only" : STRINGS.player.closePlayer}
            className="hidden lg:flex h-7 w-7 items-center justify-center rounded-lg text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
          >
            <X className="h-3.5 w-3.5" />
          </button>

          {/* Popovers */}
          {openPopover === "speed" && (
            <Squircle
              radius={14}
              borderWidth={1}
              borderColor="var(--c-border-strong)"
              shadow="2xl"
              wrapperClassName="animate-popover-in absolute bottom-11 right-0 z-40 w-56"
              className="w-full bg-[var(--c-surface)] p-3 space-y-2.5"
            >
              <div className="flex items-center justify-between text-xs font-semibold">
                <span>{STRINGS.player.playbackSpeed}</span>
                <span className="font-mono text-[var(--c-accent)]">
                  {playbackRate.toFixed(2)}x
                </span>
              </div>
              <input
                type="range"
                min={0.5}
                max={2.5}
                step={0.05}
                value={playbackRate}
                onChange={(e) => setPlaybackRate(Number(e.target.value))}
                className="w-full accent-[var(--c-accent)]"
              />
              <div className="grid grid-cols-4 gap-1">
                {SPEED_OPTIONS.map((rate) => (
                  <button
                    key={rate}
                    type="button"
                    onClick={() => setPlaybackRate(rate)}
                    className={cn(
                      "rounded-lg py-1 font-mono text-[11px] transition-colors cursor-pointer",
                      Math.abs(playbackRate - rate) < 0.01
                        ? "bg-[var(--c-accent)] text-white"
                        : "bg-[var(--c-elevated)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                    )}
                  >
                    {rate}x
                  </button>
                ))}
              </div>
            </Squircle>
          )}

          {openPopover === "sleep" && (
            <Squircle
              radius={14}
              borderWidth={1}
              borderColor="var(--c-border-strong)"
              shadow="2xl"
              wrapperClassName="animate-popover-in absolute bottom-11 right-0 z-40 w-48"
              className="w-full bg-[var(--c-surface)] p-1.5 space-y-0.5"
            >
              <div className="px-2.5 py-1 text-[11px] font-semibold text-[var(--c-ink-3)]">
                {STRINGS.player.sleepTimerLabel}
              </div>
              {[
                { label: STRINGS.player.sleepOff, onClick: () => setSleepTimerMinutes(null), active: sleepTimer.mode === "off" },
                { label: "15 minutes", onClick: () => setSleepTimerMinutes(15), active: sleepTimer.mode === "minutes" && sleepTimer.minutes === 15 },
                { label: "30 minutes", onClick: () => setSleepTimerMinutes(30), active: sleepTimer.mode === "minutes" && sleepTimer.minutes === 30 },
                { label: "45 minutes", onClick: () => setSleepTimerMinutes(45), active: sleepTimer.mode === "minutes" && sleepTimer.minutes === 45 },
                { label: "60 minutes", onClick: () => setSleepTimerMinutes(60), active: sleepTimer.mode === "minutes" && sleepTimer.minutes === 60 },
                { label: STRINGS.player.sleepChapterEnd, onClick: () => setSleepAtChapterEnd(), active: sleepTimer.mode === "chapter_end" },
              ].map((opt) => (
                <button
                  key={opt.label}
                  type="button"
                  onClick={() => {
                    opt.onClick();
                    setOpenPopover(null);
                  }}
                  className={cn(
                    "flex w-full items-center justify-between rounded-xl px-2.5 py-1.5 text-left text-xs transition-colors cursor-pointer",
                    opt.active
                      ? "bg-[var(--c-accent-soft)] text-[var(--c-accent)] font-medium"
                      : "text-[var(--c-ink)] hover:bg-[var(--c-hover)]"
                  )}
                >
                  <span>{opt.label}</span>
                </button>
              ))}
            </Squircle>
          )}

          {openPopover === "chapters" && (
            <Squircle
              radius={14}
              borderWidth={1}
              borderColor="var(--c-border-strong)"
              shadow="2xl"
              wrapperClassName="animate-popover-in absolute bottom-11 right-0 z-40 w-72"
              innerRef={chaptersRef}
              className="max-h-72 w-full overflow-x-hidden overflow-y-auto bg-[var(--c-surface)] p-1.5 space-y-0.5"
            >
              <div className="px-2.5 py-1 text-[11px] font-semibold text-[var(--c-ink-3)]">
                Chapters ({chapters.length})
              </div>
              {chapters.map((ch, idx) => {
                const isCurrent = idx === currentChapterIndex;
                return (
                  <button
                    key={`${ch.index}-${idx}`}
                    type="button"
                    onClick={() => {
                      if (isListenOnly) {
                        selectListenOnlyChapter(ch.index ?? idx);
                      } else {
                        seek(ch.start, true);
                      }
                      setOpenPopover(null);
                    }}
                    className={cn(
                      "flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-1.5 text-left text-xs transition-colors cursor-pointer",
                      isCurrent
                        ? "bg-[var(--c-accent-soft)] text-[var(--c-accent)] font-medium"
                        : "text-[var(--c-ink)] hover:bg-[var(--c-hover)]"
                    )}
                  >
                    <span className="truncate">{ch.title}</span>
                    {!isListenOnly && (
                      <span className="shrink-0 font-mono text-[10px] text-[var(--c-ink-3)]">
                        {formatClock(ch.start)}
                      </span>
                    )}
                  </button>
                );
              })}
            </Squircle>
          )}
        </div>
      </div>
    </div>
  );
}
