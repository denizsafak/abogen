import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { cn } from "../ui";

const MIN_TRIM_SECONDS = 0.1;

const clamp = (value: number, min: number, max: number) =>
  Math.min(max, Math.max(min, value));

const roundTenth = (value: number) => Math.round(value * 10) / 10;

/**
 * Lightweight waveform overview for a local reference clip.
 *
 * The clip is decoded with the Web Audio API (never uploaded), reduced to a
 * fixed set of peak bars, and the trim range is drawn as a crisp selection
 * with the parts outside it dimmed. The two selection edges are draggable
 * handles (pointer events cover mouse and touch) and keyboard sliders
 * (Left/Right in 0.1s steps, Shift + Left/Right in 1s steps). Decoding
 * failures fall back to a neutral bar strip so the trim controls stay usable
 * in browsers without Web Audio support.
 */
export function AudioWaveform({
  file,
  startSeconds,
  endSeconds,
  playbackTime,
  playing = false,
  className,
  onDuration,
  onTrimChange,
}: {
  file: File | null;
  startSeconds?: number;
  endSeconds?: number;
  playbackTime?: number;
  playing?: boolean;
  className?: string;
  onDuration?: (seconds: number) => void;
  onTrimChange?: (startSeconds: number, endSeconds: number) => void;
}) {
  const [peaks, setPeaks] = useState<number[] | null>(null);
  const [duration, setDuration] = useState(0);
  const [range, setRange] = useState({ start: 0, end: 0 });
  const [dragging, setDragging] = useState<"start" | "end" | null>(null);
  const trackRef = useRef<HTMLDivElement | null>(null);
  const onDurationRef = useRef(onDuration);
  onDurationRef.current = onDuration;
  const onTrimChangeRef = useRef(onTrimChange);
  onTrimChangeRef.current = onTrimChange;

  useEffect(() => {
    let cancelled = false;
    setPeaks(null);
    setDuration(0);
    if (!file) return;
    const AudioContextCtor =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext })
        .webkitAudioContext;
    if (!AudioContextCtor) return;

    const context = new AudioContextCtor();
    file
      .arrayBuffer()
      .then((buffer) => context.decodeAudioData(buffer))
      .then((audio) => {
        if (cancelled) return;
        const channel = audio.getChannelData(0);
        const bars = 96;
        const bucket = Math.max(1, Math.floor(channel.length / bars));
        const next: number[] = [];
        for (let index = 0; index < bars; index += 1) {
          let peak = 0;
          const start = index * bucket;
          const end = Math.min(channel.length, start + bucket);
          for (let sample = start; sample < end; sample += 1) {
            peak = Math.max(peak, Math.abs(channel[sample]));
          }
          next.push(peak);
        }
        const loudest = Math.max(...next, 0.0001);
        setPeaks(next.map((peak) => Math.max(0.04, peak / loudest)));
        setDuration(audio.duration);
        onDurationRef.current?.(audio.duration);
      })
      .catch(() => {
        if (!cancelled) setPeaks(null);
      })
      .finally(() => {
        void context.close().catch(() => undefined);
      });

    return () => {
      cancelled = true;
      void context.close().catch(() => undefined);
    };
  }, [file]);

  // Keep the internal selection in sync with the controlled props. Both
  // handles are clamped so the range can never invert or collapse to nothing.
  useEffect(() => {
    if (duration <= 0) {
      setRange({ start: 0, end: 0 });
      return;
    }
    const end = clamp(
      endSeconds !== undefined && endSeconds > 0 ? endSeconds : duration,
      Math.min(MIN_TRIM_SECONDS, duration),
      duration,
    );
    const start = clamp(startSeconds ?? 0, 0, Math.max(0, end - MIN_TRIM_SECONDS));
    setRange({ start, end });
  }, [duration, startSeconds, endSeconds]);

  const bars = useMemo(
    () => peaks ?? Array.from({ length: 96 }, (_, index) => 0.25 + ((index * 7) % 10) / 24),
    [peaks],
  );

  const startPct = duration > 0 ? clamp((range.start / duration) * 100, 0, 100) : 0;
  const endPct = duration > 0 ? clamp((range.end / duration) * 100, 0, 100) : 100;
  const trimmedSeconds = Math.max(0, range.end - range.start);

  const commit = (next: { start: number; end: number }) => {
    const rounded = {
      start: roundTenth(clamp(next.start, 0, duration)),
      end: roundTenth(clamp(next.end, 0, duration)),
    };
    if (rounded.end - rounded.start < MIN_TRIM_SECONDS) return;
    setRange(rounded);
    onTrimChangeRef.current?.(rounded.start, rounded.end);
  };

  const timeFromClientX = (clientX: number) => {
    const rect = trackRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0 || duration <= 0) return 0;
    return clamp((clientX - rect.left) / rect.width, 0, 1) * duration;
  };

  const dragHandleTo = (handle: "start" | "end", clientX: number) => {
    const time = timeFromClientX(clientX);
    if (handle === "start") {
      commit({ start: clamp(time, 0, range.end - MIN_TRIM_SECONDS), end: range.end });
    } else {
      commit({ start: range.start, end: clamp(time, range.start + MIN_TRIM_SECONDS, duration) });
    }
  };

  const nudgeHandle = (handle: "start" | "end", delta: number) => {
    if (duration <= 0) return;
    if (handle === "start") {
      commit({
        start: clamp(range.start + delta, 0, range.end - MIN_TRIM_SECONDS),
        end: range.end,
      });
    } else {
      commit({
        start: range.start,
        end: clamp(range.end + delta, range.start + MIN_TRIM_SECONDS, duration),
      });
    }
  };

  const onHandleKeyDown =
    (handle: "start" | "end") => (event: ReactKeyboardEvent<HTMLDivElement>) => {
      const step = event.shiftKey ? 1 : 0.1;
      if (event.key === "ArrowLeft" || event.key === "ArrowDown") {
        event.preventDefault();
        nudgeHandle(handle, -step);
      } else if (event.key === "ArrowRight" || event.key === "ArrowUp") {
        event.preventDefault();
        nudgeHandle(handle, step);
      } else if (event.key === "Home") {
        event.preventDefault();
        nudgeHandle(handle, -duration);
      } else if (event.key === "End") {
        event.preventDefault();
        nudgeHandle(handle, duration);
      }
    };

  const onHandlePointerDown =
    (handle: "start" | "end") => (event: ReactPointerEvent<HTMLDivElement>) => {
      if (duration <= 0) return;
      event.preventDefault();
      event.currentTarget.setPointerCapture(event.pointerId);
      setDragging(handle);
      dragHandleTo(handle, event.clientX);
    };

  const onHandlePointerMove =
    (handle: "start" | "end") => (event: ReactPointerEvent<HTMLDivElement>) => {
      if (dragging !== handle) return;
      dragHandleTo(handle, event.clientX);
    };

  const onHandlePointerEnd =
    (handle: "start" | "end") => (event: ReactPointerEvent<HTMLDivElement>) => {
      setDragging((current) => (current === handle ? null : current));
      if (event.currentTarget.hasPointerCapture(event.pointerId)) {
        event.currentTarget.releasePointerCapture(event.pointerId);
      }
    };

  const handleClass = (handle: "start" | "end") =>
    cn(
      "group absolute top-1/2 flex h-12 w-3.5 cursor-ew-resize touch-none items-center justify-center rounded-sm border-2 border-[var(--c-accent)] bg-[var(--c-surface)] ds-focus transition-colors motion-reduce:transition-none",
      duration <= 0 && "cursor-not-allowed opacity-50",
      dragging === handle && "bg-[var(--c-accent-soft)]",
    );

  const playTime =
    playbackTime !== undefined && duration > 0
      ? clamp(playbackTime, range.start, range.end)
      : null;
  const playPct =
    playTime !== null && duration > 0 ? clamp((playTime / duration) * 100, 0, 100) : null;
  const showPlayhead =
    playPct !== null && (playing || (playTime !== null && playTime > range.start + 0.02));

  // Keep each pill fully inside the box at the range ends (no half-clipped
  // handles when the parent clips overflow).
  const handleStyle = (percent: number) => {
    const shift = percent <= 1 ? 0 : percent >= 99 ? -100 : -50;
    return {
      left: `${percent}%`,
      transform: `translate(${shift}%, -50%)`,
    } as const;
  };

  return (
    <div className={cn("space-y-1.5", className)}>
      <div
        className="relative"
        role="group"
        aria-label="Reference audio trim range"
      >
        <div
          ref={trackRef}
          className="relative flex h-20 items-center gap-[2px] overflow-hidden rounded-lg border border-[var(--c-border)] bg-[var(--c-elevated)]/45 px-2.5"
        >
          {bars.map((peak, index) => {
            const barTime = duration > 0 ? ((index + 0.5) / bars.length) * duration : 0;
            const inRange = duration <= 0 || (barTime >= range.start && barTime <= range.end);
            const played =
              showPlayhead && playTime !== null && inRange && barTime <= playTime;
            return (
              <span
                key={index}
                aria-hidden="true"
                className={cn(
                  "min-w-[2px] flex-1 rounded-full transition-colors duration-[var(--duration-fast)] ease-[var(--ease-out)] motion-reduce:transition-none",
                  played
                    ? "bg-[var(--c-accent)]"
                    : inRange
                      ? "bg-[var(--c-ink-3)]"
                      : "bg-[var(--c-ink-3)]",
                )}
                style={{
                  height: `${Math.max(12, Math.round(peak * 86))}%`,
                  opacity: played ? 0.95 : inRange ? (peaks ? 0.55 : 0.28) : 0.16,
                }}
              />
            );
          })}

          {startPct > 0 && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-y-0 left-0 bg-[var(--c-canvas)]/65"
              style={{ width: `${startPct}%` }}
            />
          )}
          {endPct < 100 && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-y-0 right-0 bg-[var(--c-canvas)]/65"
              style={{ width: `${100 - endPct}%` }}
            />
          )}

          <span
            aria-hidden="true"
            className="pointer-events-none absolute inset-y-0 w-0.5 bg-[var(--c-accent)]"
            style={{ left: `${startPct}%` }}
          />
          <span
            aria-hidden="true"
            className="pointer-events-none absolute inset-y-0 w-0.5 bg-[var(--c-accent)]"
            style={{ left: `${endPct}%` }}
          />

          {showPlayhead && playPct !== null && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-y-0 w-0.5 bg-[var(--c-ink)]"
              style={{ left: `${playPct}%` }}
            />
          )}
        </div>

        <div
          role="slider"
          tabIndex={duration > 0 ? 0 : -1}
          aria-label="Trim start"
          aria-orientation="horizontal"
          aria-valuemin={0}
          aria-valuemax={roundTenth(duration)}
          aria-valuenow={roundTenth(range.start)}
          aria-valuetext={`${range.start.toFixed(1)} seconds`}
          aria-disabled={duration <= 0}
          onKeyDown={onHandleKeyDown("start")}
          onPointerDown={onHandlePointerDown("start")}
          onPointerMove={onHandlePointerMove("start")}
          onPointerUp={onHandlePointerEnd("start")}
          onPointerCancel={onHandlePointerEnd("start")}
          className={handleClass("start")}
          style={handleStyle(startPct)}
        >
          <span
            aria-hidden="true"
            className="pointer-events-none flex gap-px"
          >
            <span className="h-4 w-px bg-[var(--c-accent)]" />
            <span className="h-4 w-px bg-[var(--c-accent)]" />
          </span>
        </div>

        <div
          role="slider"
          tabIndex={duration > 0 ? 0 : -1}
          aria-label="Trim end"
          aria-orientation="horizontal"
          aria-valuemin={0}
          aria-valuemax={roundTenth(duration)}
          aria-valuenow={roundTenth(range.end)}
          aria-valuetext={`${range.end.toFixed(1)} seconds`}
          aria-disabled={duration <= 0}
          onKeyDown={onHandleKeyDown("end")}
          onPointerDown={onHandlePointerDown("end")}
          onPointerMove={onHandlePointerMove("end")}
          onPointerUp={onHandlePointerEnd("end")}
          onPointerCancel={onHandlePointerEnd("end")}
          className={handleClass("end")}
          style={handleStyle(endPct)}
        >
          <span
            aria-hidden="true"
            className="pointer-events-none flex gap-px"
          >
            <span className="h-4 w-px bg-[var(--c-accent)]" />
            <span className="h-4 w-px bg-[var(--c-accent)]" />
          </span>
        </div>
      </div>

      {duration > 0 && (
        <div className="flex items-center justify-between text-[11px] tabular-nums text-[var(--c-ink-3)]">
          <span>Start {range.start.toFixed(1)}s</span>
          <span className="font-medium text-[var(--c-ink-2)]">
            {trimmedSeconds.toFixed(1)}s selected
          </span>
          <span>End {range.end.toFixed(1)}s</span>
        </div>
      )}
    </div>
  );
}

/**
 * Flat input-level meter backed by an AnalyserNode on a live MediaStream.
 * The context, source and analyser are torn down whenever recording stops or
 * the component unmounts, so no microphone pipeline leaks between takes.
 */
export function MicrophoneLevelMeter({
  stream,
  active,
  label = "Microphone input level",
  className,
}: {
  stream: MediaStream | null;
  active: boolean;
  label?: string;
  className?: string;
}) {
  const [level, setLevel] = useState(0);

  useEffect(() => {
    if (!active || !stream) {
      setLevel(0);
      return;
    }
    const AudioContextCtor =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext })
        .webkitAudioContext;
    if (!AudioContextCtor) return;

    const context = new AudioContextCtor();
    const analyser = context.createAnalyser();
    analyser.fftSize = 512;
    analyser.smoothingTimeConstant = 0.7;
    const source = context.createMediaStreamSource(stream);
    source.connect(analyser);
    const data = new Uint8Array(analyser.fftSize);
    let frame = 0;
    let lastSample = 0;

    const tick = (now: number) => {
      frame = window.requestAnimationFrame(tick);
      if (now - lastSample < 50) return;
      lastSample = now;
      analyser.getByteTimeDomainData(data);
      let sum = 0;
      for (let index = 0; index < data.length; index += 1) {
        const sample = (data[index] - 128) / 128;
        sum += sample * sample;
      }
      const rms = Math.sqrt(sum / data.length);
      setLevel((previous) => (rms > previous ? Math.min(1, rms * 3) : previous * 0.82));
    };

    void context.resume().catch(() => undefined);
    frame = window.requestAnimationFrame(tick);

    return () => {
      window.cancelAnimationFrame(frame);
      source.disconnect();
      analyser.disconnect();
      void context.close().catch(() => undefined);
    };
  }, [active, stream]);

  const percent = Math.round(clamp(level, 0, 1) * 100);

  return (
    <div
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent}
      aria-valuetext={`${percent}%`}
      className={cn(
        "h-1.5 w-full overflow-hidden rounded-full bg-[var(--c-elevated)]",
        className,
      )}
    >
      <div
        aria-hidden="true"
        className="h-full rounded-full bg-[var(--c-accent)] transition-[width] duration-[var(--duration-fast)] ease-[var(--ease-out)] motion-reduce:transition-none"
        style={{ width: `${percent}%` }}
      />
    </div>
  );
}

/**
 * Plain-language advice for a reference clip's length. The default range
 * matches the general cloning guidance (6 to 20 seconds, hard limits at 3 and
 * 30 seconds); engines with their own recommendation pass it as
 * `recommendedRange` and the copy follows it.
 */
export function clipLengthAdvice(
  duration: number,
  recommendedRange: [number, number] = [6, 20],
): {
  tone: "ok" | "warning" | "danger";
  message: string;
} {
  const [recommendedMin, recommendedMax] = recommendedRange;
  const hardMin = Math.min(3, recommendedMin);
  const hardMax = Math.max(30, recommendedMax);
  if (!duration) {
    return { tone: "ok", message: "Choose a clip; the length check runs after decoding." };
  }
  if (duration < hardMin) {
    return {
      tone: "danger",
      message: `This clip is ${duration.toFixed(1)}s. Cloning needs at least ${hardMin} seconds.`,
    };
  }
  if (duration > hardMax) {
    return {
      tone: "danger",
      message: `This clip is ${duration.toFixed(1)}s. Trim it to ${hardMax} seconds or less.`,
    };
  }
  if (duration < recommendedMin) {
    return {
      tone: "warning",
      message: `Short clip. ${recommendedMin} to ${recommendedMax} seconds of clean speech usually clones best.`,
    };
  }
  if (duration > recommendedMax) {
    return {
      tone: "warning",
      message: `Long clip. Trim to the cleanest ${recommendedMin} to ${recommendedMax} seconds for the best result.`,
    };
  }
  return { tone: "ok", message: "Good length for a reference clip." };
}
