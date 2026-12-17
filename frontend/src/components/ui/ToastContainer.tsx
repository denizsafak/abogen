import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { AlertCircle, Check, Copy, Info, X } from "lucide-react";
import { useToast, type ToastRecord, type ToastTone } from "../../lib/toast";
import { copyToClipboard } from "../../lib/clipboard";
import { MOTION, prefersReducedMotion } from "../../lib/motion";
import { cn } from "./primitives";

/**
 * Toast surface design (modern, minimal): one quiet neutral card for
 * every tone - no colored outlines, no backdrop blur, no shadows. Tone
 * is carried only by a small soft-tinted glyph chip; the title and
 * optional detail do the talking. Auto-dismiss pauses while the pointer
 * hovers or focus is inside, swipe still dismisses on touch, and the
 * copy button stays as a low-key utility for long error details.
 */

/** Horizontal travel that commits a swipe. */
const SWIPE_DISTANCE_PX = 72;
/** Flick speed (px per ms) that commits a swipe even below the distance. */
const SWIPE_VELOCITY_PX_MS = 0.45;

interface DragSession {
  pointerId: number;
  startX: number;
  lastX: number;
  lastAt: number;
  velocity: number;
  frame: number | null;
}

function clampProgress(value: number): number {
  return Math.max(0, Math.min(1, value));
}

function ToastGlyph({ tone }: { tone: ToastTone }) {
  const chip =
    tone === "success"
      ? "bg-[var(--c-success-soft)] text-[var(--c-success)]"
      : tone === "error"
        ? "bg-[var(--c-danger-soft)] text-[var(--c-danger)]"
        : "bg-[var(--c-hover)] text-[var(--c-ink-2)]";
  const Icon = tone === "success" ? Check : tone === "error" ? AlertCircle : Info;
  return (
    <span
      aria-hidden="true"
      className={cn(
        "mt-px inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full",
        chip,
      )}
    >
      <Icon className="h-3 w-3" strokeWidth={2.4} />
    </span>
  );
}

function ToastItem({
  item,
  onDismiss,
  onPause,
  onResume,
  onEntered,
  onExited,
}: {
  item: ToastRecord;
  onDismiss: (id: string) => void;
  onPause: (id: string) => void;
  onResume: (id: string) => void;
  onEntered: (id: string) => void;
  onExited: (id: string) => void;
}) {
  const wrapperRef = useRef<HTMLDivElement>(null);
  const previousTopRef = useRef<number | null>(null);
  const dragRef = useRef<DragSession | null>(null);
  const swipedRef = useRef(false);
  const exitTimerRef = useRef<number | null>(null);
  const copiedTimerRef = useRef<number | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    return () => {
      if (exitTimerRef.current !== null) window.clearTimeout(exitTimerRef.current);
      if (copiedTimerRef.current !== null) window.clearTimeout(copiedTimerRef.current);
    };
  }, []);

  /**
   * FLIP stack repositioning: when a sibling leaves, measure the new
   * layout position, put the element back where it was with a transform,
   * then animate that transform to zero. Layout never animates.
   */
  useLayoutEffect(() => {
    const element = wrapperRef.current;
    if (!element) return;
    const nextTop = element.getBoundingClientRect().top;
    const previousTop = previousTopRef.current;
    previousTopRef.current = nextTop;
    // A drag owns the transform channel; do not fight it.
    if (dragRef.current) return;
    if (previousTop === null || Math.abs(previousTop - nextTop) < 0.5) return;
    if (prefersReducedMotion()) return;

    const deltaY = previousTop - nextTop;
    element.style.transition = "none";
    element.style.transform = `translate3d(0, ${deltaY}px, 0)`;
    const frame = window.requestAnimationFrame(() => {
      element.style.transition = "transform var(--duration-normal) var(--ease-out)";
      element.style.transform = "translate3d(0, 0, 0)";
    });
    const handleTransitionEnd = (event: TransitionEvent) => {
      if (event.target !== element || event.propertyName !== "transform") return;
      if (dragRef.current) return;
      element.style.transition = "";
      element.style.transform = "";
      element.removeEventListener("transitionend", handleTransitionEnd);
    };
    element.addEventListener("transitionend", handleTransitionEnd);
    return () => {
      window.cancelAnimationFrame(frame);
      element.removeEventListener("transitionend", handleTransitionEnd);
    };
  });

  const handleCopy = async () => {
    const text = [item.title, item.description].filter(Boolean).join("\n");
    if (!text) return;
    const didCopy = await copyToClipboard(text);
    if (!didCopy) return;
    setCopied(true);
    if (copiedTimerRef.current !== null) window.clearTimeout(copiedTimerRef.current);
    copiedTimerRef.current = window.setTimeout(() => setCopied(false), 1500);
  };

  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.pointerType === "mouse" && event.button !== 0) return;
    const target = event.target as HTMLElement | null;
    if (target?.closest("button, a")) return;
    const element = wrapperRef.current;
    if (!element) return;
    // The pointer now owns the transform channel: settle any FLIP or
    // entrance transform first so the drag starts from the rest pose.
    element.style.transition = "none";
    element.style.transform = "translate3d(0, 0, 0)";
    element.style.opacity = "1";
    try {
      element.setPointerCapture(event.pointerId);
    } catch {
      // Capture is best effort on older engines.
    }
    dragRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      lastX: event.clientX,
      lastAt: performance.now(),
      velocity: 0,
      frame: null,
    };
    // A drag consumes the entrance, so snap-back never replays it.
    if (item.phase === "entering") onEntered(item.id);
    onPause(item.id);
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const at = performance.now();
    const elapsed = Math.max(1, at - drag.lastAt);
    drag.velocity = Math.abs(event.clientX - drag.lastX) / elapsed;
    drag.lastX = event.clientX;
    drag.lastAt = at;
    if (drag.frame !== null) return;
    drag.frame = window.requestAnimationFrame(() => {
      const current = dragRef.current;
      if (!current) return;
      current.frame = null;
      const element = wrapperRef.current;
      if (!element) return;
      const dx = current.lastX - current.startX;
      element.style.transform = `translate3d(${dx}px, 0, 0)`;
      element.style.opacity = `${Math.max(0.25, 1 - Math.abs(dx) / 180)}`;
    });
  };

  const finishDrag = (event: React.PointerEvent<HTMLDivElement>, cancelled: boolean) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    dragRef.current = null;
    if (drag.frame !== null) window.cancelAnimationFrame(drag.frame);
    try {
      event.currentTarget.releasePointerCapture(event.pointerId);
    } catch {
      // Capture may already be released (pointercancel).
    }
    const element = wrapperRef.current;
    if (!element) return;
    const dx = drag.lastX - drag.startX;
    const committed =
      !cancelled &&
      (Math.abs(dx) > SWIPE_DISTANCE_PX || drag.velocity > SWIPE_VELOCITY_PX_MS);
    const reduced = prefersReducedMotion();
    const motion = `transform var(--duration-normal) var(--ease-out), opacity var(--duration-normal) var(--ease-out)`;

    if (!committed) {
      element.style.transition = reduced ? "none" : motion;
      element.style.transform = "translate3d(0, 0, 0)";
      element.style.opacity = "1";
      onResume(item.id);
      return;
    }

    const direction = dx >= 0 ? 1 : -1;
    swipedRef.current = true;
    if (reduced) {
      element.style.transition = "none";
      element.style.transform = `translate3d(${direction * (element.offsetWidth + 64)}px, 0, 0)`;
      element.style.opacity = "0";
      onDismiss(item.id);
      onExited(item.id);
      return;
    }
    element.style.transition = motion;
    element.style.transform = `translate3d(${direction * (element.offsetWidth + 64)}px, 0, 0)`;
    element.style.opacity = "0";
    onDismiss(item.id);
    // The off-screen slide replaces the keyframe exit; finish it before
    // the store drops the record so FLIP can move the stack in step.
    exitTimerRef.current = window.setTimeout(() => onExited(item.id), MOTION.normal);
  };

  const handleAnimationEnd = (event: React.AnimationEvent<HTMLDivElement>) => {
    if (event.target !== event.currentTarget) return;
    if (item.phase === "entering") onEntered(item.id);
    else if (item.phase === "exiting") onExited(item.id);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== "Escape") return;
    event.stopPropagation();
    onDismiss(item.id);
  };

  const entering = item.phase === "entering";
  const exiting = item.phase === "exiting";
  const progress = item.progress === undefined ? undefined : clampProgress(item.progress);

  const iconButtonClass =
    "inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-xs text-[var(--c-ink-3)] opacity-70 transition-opacity duration-[var(--duration-fast)] ease-[var(--ease-out)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] hover:opacity-100 ds-focus";

  return (
    <div
      ref={wrapperRef}
      role={item.tone === "error" ? "alert" : "status"}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={(event) => finishDrag(event, false)}
      onPointerCancel={(event) => finishDrag(event, true)}
      onMouseEnter={() => {
        if (!dragRef.current) onPause(item.id);
      }}
      onMouseLeave={() => {
        if (!dragRef.current) onResume(item.id);
      }}
      onFocus={() => onPause(item.id)}
      onBlur={() => onResume(item.id)}
      onKeyDown={handleKeyDown}
      onAnimationEnd={handleAnimationEnd}
      style={{ touchAction: "pan-y" }}
      className={cn(
        "pointer-events-auto w-full select-none will-change-transform",
        entering && "animate-toast-in",
        exiting && "pointer-events-none",
        exiting && !swipedRef.current && "animate-toast-out",
      )}
    >
      <div className="w-full overflow-hidden rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink)]">
        <div
          className={cn(
            "flex w-full gap-2.5 px-3.5 py-3",
            item.description ? "items-start" : "items-center",
          )}
        >
          <ToastGlyph tone={item.tone} />
          <div className="min-w-0 flex-1">
            <div className="text-[13px] font-medium leading-snug text-[var(--c-ink)]">
              {item.title}
            </div>
            {item.description && (
              <div className="mt-0.5 break-words text-[12px] leading-snug text-[var(--c-ink-2)]">
                {item.description}
              </div>
            )}
            {item.action && (
              <button
                type="button"
                onClick={() => {
                  item.action?.onClick();
                  onDismiss(item.id);
                }}
                className="mt-1.5 inline-flex items-center rounded-full border border-[var(--c-border)] bg-[var(--c-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--c-ink)] transition-colors duration-[var(--duration-fast)] ease-[var(--ease-out)] hover:bg-[var(--c-hover)] cursor-pointer ds-focus"
              >
                {item.action.label}
              </button>
            )}
          </div>
          <div className="-mr-1 flex shrink-0 items-center gap-0.5">
            <button
              type="button"
              onClick={() => void handleCopy()}
              aria-label="Copy notification"
              title="Copy message"
              className={iconButtonClass}
            >
              {copied ? (
                <Check className="h-3.5 w-3.5 text-[var(--c-success)]" />
              ) : (
                <Copy className="h-3.5 w-3.5" />
              )}
            </button>
            <button
              type="button"
              onClick={() => onDismiss(item.id)}
              aria-label="Dismiss notification"
              className={iconButtonClass}
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
        {progress !== undefined && (
          <div
            role="progressbar"
            aria-label="Progress"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(progress * 100)}
            className="h-0.5 w-full bg-[var(--c-hover)]"
          >
            <div
              className="h-full bg-[var(--c-ink-3)] transition-[width] duration-[var(--duration-normal)] ease-[var(--ease-out)] motion-reduce:transition-none"
              style={{ width: `${progress * 100}%` }}
            />
          </div>
        )}
      </div>
    </div>
  );
}

/** Semantic regions for the persistent bottom chrome owned by AppShell. */
const BOTTOM_BAR_SELECTORS = [
  '[aria-label="Audiobook Player"]',
  'nav[aria-label="Mobile navigation"]',
];

/**
 * Height currently occupied by persistent bottom bars (player bar plus the
 * mobile navigation when visible). The bars live in normal flex flow inside
 * the app shell, so their top edges give the exact occlusion without
 * hardcoding bar heights that change across breakpoints and content.
 */
function measureBottomBarInset(): number {
  if (typeof window === "undefined" || typeof document === "undefined") return 0;
  const viewportHeight = window.innerHeight;
  let top = viewportHeight;
  let found = false;
  for (const selector of BOTTOM_BAR_SELECTORS) {
    const element = document.querySelector<HTMLElement>(selector);
    if (!element) continue;
    const rect = element.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    if (rect.bottom <= 0 || rect.top >= viewportHeight) continue;
    found = true;
    top = Math.min(top, rect.top);
  }
  if (!found) return 0;
  return Math.max(0, Math.round(viewportHeight - top));
}

/**
 * Track how far the toast stack must sit above persistent bottom chrome.
 * Re-measures on window/visual-viewport resize, bar resize and DOM changes
 * (the player bar mounts when a book becomes active and unmounts on close).
 */
function useBottomBarInset(enabled: boolean): number {
  const [inset, setInset] = useState(0);

  useLayoutEffect(() => {
    if (!enabled || typeof window === "undefined" || typeof document === "undefined") {
      setInset(0);
      return;
    }
    const update = () => {
      const next = measureBottomBarInset();
      setInset((previous) => (previous === next ? previous : next));
    };
    update();
    window.addEventListener("resize", update);
    window.visualViewport?.addEventListener("resize", update);
    const resizeObserver =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(update) : null;
    const observed = new Set<Element>();
    const observeBars = () => {
      if (!resizeObserver) return;
      const bars = BOTTOM_BAR_SELECTORS.map((selector) =>
        document.querySelector(selector),
      ).filter((element): element is Element => element !== null);
      for (const bar of bars) {
        if (!observed.has(bar)) {
          resizeObserver.observe(bar);
          observed.add(bar);
        }
      }
      for (const bar of Array.from(observed)) {
        if (!bars.includes(bar)) {
          resizeObserver.unobserve(bar);
          observed.delete(bar);
        }
      }
    };
    observeBars();
    let mutationObserver: MutationObserver | null = null;
    if (typeof MutationObserver !== "undefined") {
      mutationObserver = new MutationObserver(() => {
        observeBars();
        update();
      });
      mutationObserver.observe(document.body, { childList: true, subtree: true });
    }
    return () => {
      window.removeEventListener("resize", update);
      window.visualViewport?.removeEventListener("resize", update);
      resizeObserver?.disconnect();
      mutationObserver?.disconnect();
    };
  }, [enabled]);

  return inset;
}

/**
 * Fixed viewport overlay rendering active swipe-dismissible toast
 * notifications (minimal neutral cards; see ToastGlyph note above).
 */
export function ToastContainer() {
  const { toasts, dismiss, pause, resume, markEntered, markExited } = useToast();
  const bottomBarInset = useBottomBarInset(toasts.length > 0);
  if (toasts.length === 0) return null;

  return (
    <div
      aria-live="polite"
      aria-label="Notifications"
      className="pointer-events-none fixed right-4 z-[85] flex w-[calc(100vw-2rem)] max-w-[360px] flex-col items-end gap-2 sm:right-5"
      style={{
        bottom: `calc(${bottomBarInset}px + var(--space-4) + env(safe-area-inset-bottom, 0px))`,
      }}
    >
      {toasts.map((item) => (
        <ToastItem
          key={item.id}
          item={item}
          onDismiss={dismiss}
          onPause={pause}
          onResume={resume}
          onEntered={markEntered}
          onExited={markExited}
        />
      ))}
    </div>
  );
}
