import {
  Loader2,
  Pause,
  Play,
  RotateCcw,
  RotateCw,
  Volume2,
} from "lucide-react";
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

interface ReaderPlayerBarProps {
  playing: boolean;
  waitingForChunk: boolean;
  isLive: boolean;
  currentTime: number;
  duration: number;
  playbackRate: number;
  volume: number;
  followAlong: boolean;
  onTogglePlay: () => void;
  onSeek: (seconds: number) => void;
  onSkipBy: (deltaSeconds: number) => void;
  onPlaybackRateChange: (rate: number) => void;
  onVolumeChange: (vol: number) => void;
  onToggleFollowAlong: () => void;
}

export function ReaderPlayerBar({
  playing,
  waitingForChunk,
  isLive,
  currentTime,
  duration,
  playbackRate,
  volume,
  followAlong,
  onTogglePlay,
  onSeek,
  onSkipBy,
  onPlaybackRateChange,
  onVolumeChange,
  onToggleFollowAlong,
}: ReaderPlayerBarProps) {
  const safeDuration = Math.max(duration, 0.01);

  return (
    <Card className="px-4 py-3 space-y-2.5">
      {/* Timeline scrubber */}
      <div className="flex items-center gap-3">
        <span className="w-12 text-right font-mono text-[11px] text-[var(--c-ink-2)]">
          {formatClock(currentTime)}
        </span>
        <input
          type="range"
          min={0}
          max={safeDuration}
          step={0.1}
          value={Math.min(currentTime, safeDuration)}
          onChange={(e) => onSeek(Number(e.target.value))}
          aria-label="Audio timeline"
          className="h-1.5 flex-1 accent-[var(--c-accent)] cursor-pointer"
        />
        <span className="w-16 font-mono text-[11px] text-[var(--c-ink-2)]">
          {formatClock(duration)}
          {isLive ? " +" : ""}
        </span>
      </div>

      {/* Transport & speed controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => onSkipBy(-15)}
            title="Rewind 15s (Left Arrow)"
            className="inline-flex h-8 items-center gap-1 rounded-xl px-2.5 text-xs font-medium text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
          >
            <RotateCcw className="h-3.5 w-3.5" />
            15s
          </button>

          <button
            type="button"
            onClick={onTogglePlay}
            disabled={duration <= 0 && !isLive}
            title="Play / Pause (Space)"
            className="inline-flex h-9 w-9 items-center justify-center rounded-full bg-[var(--c-accent)] text-white shadow-sm hover:bg-[var(--c-accent-hover)] disabled:opacity-40 cursor-pointer"
          >
            {waitingForChunk ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : playing ? (
              <Pause className="h-4 w-4" />
            ) : (
              <Play className="h-4 w-4 ml-0.5" />
            )}
          </button>

          <button
            type="button"
            onClick={() => onSkipBy(15)}
            title="Forward 15s (Right Arrow)"
            className="inline-flex h-8 items-center gap-1 rounded-xl px-2.5 text-xs font-medium text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
          >
            15s
            <RotateCw className="h-3.5 w-3.5" />
          </button>

          {waitingForChunk && (
            <span className="text-xs text-[var(--c-accent)]">
              Buffering next live passage...
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={onToggleFollowAlong}
            className={cn(
              "rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer",
              followAlong
                ? "border-[var(--c-accent)]/40 bg-[var(--c-accent-soft)] text-[var(--c-accent)]"
                : "border-[var(--c-border)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
            )}
          >
            Auto-follow: {followAlong ? "On" : "Off"}
          </button>

          <select
            value={playbackRate}
            onChange={(e) => onPlaybackRateChange(Number(e.target.value))}
            aria-label="Playback speed"
            className="h-8 rounded-xl border border-[var(--c-border)] bg-[var(--c-elevated)]/60 px-2 font-mono text-xs text-[var(--c-ink)]"
          >
            {[0.75, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0].map((r) => (
              <option key={r} value={r}>
                {r.toFixed(2)}x
              </option>
            ))}
          </select>

          <div className="hidden sm:flex items-center gap-1.5 text-[var(--c-ink-2)]">
            <Volume2 className="h-3.5 w-3.5" />
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={volume}
              onChange={(e) => onVolumeChange(Number(e.target.value))}
              aria-label="Volume"
              className="w-20 accent-[var(--c-accent)] cursor-pointer"
            />
          </div>
        </div>
      </div>
    </Card>
  );
}
