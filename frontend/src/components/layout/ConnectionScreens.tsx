import { useEffect, useRef, useState } from "react";
import { Check, Circle, KeyRound, Loader2, WifiOff } from "lucide-react";
import { Button } from "../ui";

/**
 * Full-screen connection screens, shown instead of the app shell whenever
 * the Abogen backend cannot be used: while the first connection is being
 * established (landing), when it never comes up or drops (lost), and
 * when the backend answers but this browser is not signed in
 * (unauthorized). Rendering the shell anyway in those states produced a
 * bare, data-less UI in fresh browsers (for example Firefox opened
 * without a session cookie, or the static files served without the
 * backend): every page fell back to defaults and nothing explained why.
 *
 * The shape follows the HORUS web UI's ConnectionScreens: centered
 * column, app mark, staged landing progress, and automatic
 * bounded-backoff retry (shown as a short "next check in Xs" countdown
 * that resets every attempt, never an ever-growing elapsed counter)
 * with manual escape hatches.
 */

function ConnectionShell({ children }: { children: React.ReactNode }) {
  return (
    <main className="flex min-h-dvh items-center justify-center bg-[var(--c-canvas)] p-6 text-[var(--c-ink)]">
      <div className="flex w-full max-w-sm flex-col items-center text-center">{children}</div>
    </main>
  );
}

function ReconnectingNote({
  attempt,
  nextRetryInSeconds,
  stillTryingHint,
}: {
  attempt: number;
  nextRetryInSeconds: number;
  stillTryingHint?: string;
}) {
  return (
    <div
      className="mt-6 flex flex-col items-center gap-2"
      role="status"
      aria-live="polite"
      aria-atomic="true"
    >
      <div className="flex items-center gap-2 text-[13px] text-[var(--c-ink-2)]">
        <span className="flex items-center gap-1" aria-hidden="true">
          <span className="live-pulse-dot h-1.5 w-1.5 rounded-full bg-[var(--c-accent)]" />
          <span
            className="live-pulse-dot h-1.5 w-1.5 rounded-full bg-[var(--c-accent)]"
            style={{ animationDelay: "0.2s" }}
          />
          <span
            className="live-pulse-dot h-1.5 w-1.5 rounded-full bg-[var(--c-accent)]"
            style={{ animationDelay: "0.4s" }}
          />
        </span>
        <span>
          Checking again automatically
          {nextRetryInSeconds > 0 ? ` \u00b7 next check in ${nextRetryInSeconds}s` : ""}
        </span>
      </div>
      {attempt >= 6 && stillTryingHint && (
        <p className="max-w-xs text-[12px] leading-relaxed text-[var(--c-ink-3)]">
          {stillTryingHint}
        </p>
      )}
    </div>
  );
}

const LANDING_STEPS = [
  "Connect to the Abogen backend",
  "Verify API access for this browser",
  "Ready",
] as const;

const LANDING_PROGRESS = [35, 72, 100] as const;

const LANDING_PHASE_TEXT: Array<{ label: string; detail: string }> = [
  {
    label: "Connecting",
    detail: "Reaching the Abogen backend on this device.",
  },
  {
    label: "Checking connection",
    detail: "Backend answered; verifying API access for this browser.",
  },
  {
    label: "Ready",
    detail: "Opening Abogen.",
  },
];

/**
 * Startup landing screen shown until the first successful backend
 * probe. Phase 0 = connecting, 1 = backend answered (sign-in check),
 * 2 = ready.
 */
export function LandingScreen({
  phase,
  fileOrigin,
  attempt,
}: {
  phase: number;
  fileOrigin: boolean;
  attempt: number;
}) {
  const clampedPhase = Math.min(2, Math.max(0, phase));
  const phaseText = LANDING_PHASE_TEXT[clampedPhase];

  // Ease the bar toward the current phase target with a time-based floor
  // so it keeps creeping smoothly even if a phase stalls.
  const [displayedProgress, setDisplayedProgress] = useState(0);
  const phaseRef = useRef(clampedPhase);
  phaseRef.current = clampedPhase;
  const startedAtRef = useRef(performance.now());
  useEffect(() => {
    const timer = window.setInterval(() => {
      const phase = phaseRef.current;
      const elapsedMs = performance.now() - startedAtRef.current;
      const timeFloor = Math.min(88, (elapsedMs / 2600) * 88);
      const target = phase === 2 ? 100 : Math.max(LANDING_PROGRESS[phase], timeFloor);
      setDisplayedProgress((v) => {
        if (v >= target) return target;
        const step = Math.max(1, Math.round((target - v) * 0.08));
        return Math.min(target, v + step);
      });
    }, 40);
    return () => window.clearInterval(timer);
  }, []);
  const progress = Math.round(displayedProgress);

  return (
    <ConnectionShell>
      <div className="relative h-24 w-24">
        <svg
          className="connection-ring absolute inset-0 h-full w-full"
          viewBox="0 0 100 100"
          fill="none"
          aria-hidden="true"
        >
          <circle
            cx="50"
            cy="50"
            r="47"
            stroke="var(--c-border-strong)"
            strokeWidth="2"
            strokeDasharray="4 7"
          />
        </svg>
        <img
          src="/icon.png"
          alt=""
          className="absolute inset-0 m-auto h-16 w-16 rounded-md object-contain"
        />
      </div>

      <h1 className="mt-5 text-[22px] font-semibold tracking-tight">Abogen</h1>
      <p className="mt-1.5 text-[13.5px] text-[var(--c-ink-2)]">{phaseText.detail}</p>

      <div className="mt-7 h-2 w-full overflow-hidden rounded-full bg-[var(--c-hover)]">
        <div
          className="relative h-full overflow-hidden rounded-full bg-[var(--c-accent)] transition-[width] duration-[var(--duration-normal)] ease-[var(--ease-out)]"
          style={{ width: `${progress}%` }}
          role="progressbar"
          aria-valuenow={progress}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label={phaseText.label}
        />
      </div>
      <div className="mt-2 flex w-full items-center justify-between text-xs text-[var(--c-ink-3)] tabular-nums">
        <span>{phaseText.label}</span>
        <span>{progress}%</span>
      </div>

      <div className="mt-6 w-full space-y-2.5 text-left" aria-hidden="true">
        {LANDING_STEPS.map((step, i) => {
          const done = i < clampedPhase;
          const current = i === clampedPhase;
          return (
            <div key={step} className="flex items-center gap-2.5 text-[13px]">
              {done ? (
                <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-[var(--c-success-soft)] text-[var(--c-success)]">
                  <Check size={11} strokeWidth={3} />
                </span>
              ) : current ? (
                <Loader2 size={16} className="shrink-0 animate-spin text-[var(--c-accent)] motion-reduce:animate-none" />
              ) : (
                <Circle size={16} className="shrink-0 text-[var(--c-ink-3)]" />
              )}
              <span className={done || current ? "text-[var(--c-ink)]" : "text-[var(--c-ink-3)]"}>
                {step}
              </span>
            </div>
          );
        })}
      </div>

      {attempt >= 2 && clampedPhase === 0 && (
        <p className="mt-6 text-[12.5px] leading-relaxed text-[var(--c-ink-2)]">
          {fileOrigin
            ? "Still connecting - this page was opened from a local file, so it cannot reach the backend. Open Abogen through its web-server address (for example http://127.0.0.1:8808) instead, then this screen will continue on its own."
            : "Still connecting. Make sure the Abogen backend is running (abogen-server or the desktop app), then this screen will continue on its own."}
        </p>
      )}
    </ConnectionShell>
  );
}

/**
 * Shown when the backend cannot be reached at all: either it never
 * answered since page load, or an established connection dropped and
 * stayed down past a short grace period. Retries happen automatically
 * in the background (probe loop plus the SSE reconnect).
 */
export function ConnectionLostScreen({
  neverConnected,
  detail,
  fileOrigin,
  retrying,
  attempt,
  nextRetryInSeconds,
  onRetry,
}: {
  neverConnected: boolean;
  detail: string | null;
  fileOrigin: boolean;
  retrying: boolean;
  attempt: number;
  nextRetryInSeconds: number;
  onRetry: () => void;
}) {

  return (
    <ConnectionShell>
      <div className="flex h-16 w-16 items-center justify-center rounded-full bg-[var(--c-hover)] text-[var(--c-ink-2)]">
        <WifiOff size={28} strokeWidth={1.7} aria-hidden="true" />
      </div>

      <h1 className="mt-5 text-[22px] font-semibold tracking-tight">
        {neverConnected ? "Cannot reach Abogen" : "Connection lost"}
      </h1>
      <p className="mt-2 text-[13.5px] leading-relaxed text-[var(--c-ink-2)]">
        {fileOrigin
          ? "This page was opened as a local file instead of through Abogen. Open Abogen's web address (such as http://127.0.0.1:8808) to continue."
          : neverConnected
            ? "Abogen is not responding yet. Make sure the app is running, and this page will open automatically once it is ready."
            : "Abogen lost touch with the app on your computer. Your place is safe, and this page will reconnect automatically when it comes back."}
      </p>
      {detail && (
        <details className="mt-3 w-full rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2 text-left">
          <summary className="cursor-pointer text-[11.5px] font-medium text-[var(--c-ink-3)]">
            Technical details
          </summary>
          <p className="mt-1.5 break-words font-mono text-[11px] leading-relaxed text-[var(--c-ink-2)]">
            {detail}
          </p>
        </details>
      )}

      <ReconnectingNote
        attempt={attempt}
        nextRetryInSeconds={nextRetryInSeconds}
        stillTryingHint="Still trying in the background. If you just started Abogen, give it a few seconds - this page will continue on its own as soon as the backend answers."
      />

      <div className="mt-8 flex flex-wrap items-center justify-center gap-2.5">
        <Button onClick={onRetry} disabled={retrying}>
          {retrying && <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />}
          Try again now
        </Button>
        <Button variant="ghost" onClick={() => window.location.reload()}>
          Reload page
        </Button>
      </div>
    </ConnectionShell>
  );
}

/**
 * Shown when a backend answered but rejects this browser's API calls
 * (HTTP 401: no/stale sign-in cookie). This is the fresh-Firefox case:
 * the shell loads, every data call fails, and previously the user was
 * left staring at default values with no way in.
 */
export function UnauthorizedScreen({
  detail,
  retrying,
  attempt,
  nextRetryInSeconds,
  onRetry,
  onUseDifferentToken,
}: {
  detail: string | null;
  retrying: boolean;
  attempt: number;
  nextRetryInSeconds: number;
  onRetry: () => void;
  onUseDifferentToken: () => void;
}) {

  return (
    <ConnectionShell>
      <div className="flex h-16 w-16 items-center justify-center rounded-full bg-[var(--c-hover)] text-[var(--c-ink-2)]">
        <KeyRound size={28} strokeWidth={1.7} aria-hidden="true" />
      </div>

      <h1 className="mt-5 text-[22px] font-semibold tracking-tight">Sign in to Abogen</h1>
      <p className="mt-2 text-[13.5px] leading-relaxed text-[var(--c-ink-2)]">
        This browser needs permission to connect. Open the link Abogen printed when it started, or paste your sign-in code below.
      </p>
      {detail && (
        <details className="mt-3 w-full rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-3 py-2 text-left">
          <summary className="cursor-pointer text-[11.5px] font-medium text-[var(--c-ink-3)]">
            Technical details
          </summary>
          <p className="mt-1.5 break-words font-mono text-[11px] leading-relaxed text-[var(--c-ink-2)]">
            {detail}
          </p>
        </details>
      )}

      <ReconnectingNote
        attempt={attempt}
        nextRetryInSeconds={nextRetryInSeconds}
        stillTryingHint="Sign in from another tab, or enter your sign-in code below. This page will open automatically once accepted."
      />

      <div className="mt-8 flex flex-wrap items-center justify-center gap-2.5">
        <Button onClick={onUseDifferentToken}>Enter sign-in code</Button>
        <Button variant="ghost" onClick={onRetry} disabled={retrying}>
          {retrying && <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />}
          Try again now
        </Button>
      </div>
    </ConnectionShell>
  );
}
