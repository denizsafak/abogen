import React, { useRef, useState } from "react";
import { AlertCircle, Check, Copy, Info, X } from "lucide-react";
import { CORNER_RADIUS, Squircle } from "../../lib/squircle";
import { useToast, type ToastRecord, type ToastTone } from "../../lib/toast";
import { cn } from "./primitives";

/**
 * Toast surface design (modern, minimal): one quiet neutral card for
 * every tone - no colored outlines, no backdrop blur, no shadows. Tone
 * is carried only by a small soft-tinted glyph chip; the title and
 * optional detail do the talking. Auto-dismiss pauses while the pointer
 * hovers or focus is inside, swipe still dismisses on touch, and the
 * copy button stays as a low-key utility for long error details.
 */

interface DragState {
  startX: number;
  startTime: number;
  offsetX: number;
  dragging: boolean;
}

function ToastGlyph({ tone }: { tone: ToastTone }) {
  const chip =
    tone === "success"
      ? "bg-emerald-500/12 text-emerald-600 dark:text-emerald-400"
      : tone === "error"
        ? "bg-red-500/12 text-red-600 dark:text-red-400"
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
}: {
  item: ToastRecord;
  onDismiss: (id: string) => void;
  onPause: (id: string) => void;
  onResume: (id: string) => void;
}) {
  const [drag, setDrag] = useState<DragState>({
    startX: 0,
    startTime: 0,
    offsetX: 0,
    dragging: false,
  });
  const pointerIdRef = useRef<number | null>(null);
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    const text = [item.title, item.description].filter(Boolean).join("\n");
    if (!text) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
      } else {
        throw new Error("Clipboard API unavailable");
      }
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try {
        document.execCommand("copy");
      } finally {
        document.body.removeChild(ta);
      }
    }
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    const target = e.target as HTMLElement | null;
    if (target?.closest("button, a")) return;
    pointerIdRef.current = e.pointerId;
    e.currentTarget.setPointerCapture(e.pointerId);
    setDrag({
      startX: e.clientX,
      startTime: performance.now(),
      offsetX: 0,
      dragging: true,
    });
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!drag.dragging || pointerIdRef.current !== e.pointerId) return;
    setDrag((prev) => ({
      ...prev,
      offsetX: e.clientX - prev.startX,
    }));
  };

  const finishDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!drag.dragging || pointerIdRef.current !== e.pointerId) return;
    pointerIdRef.current = null;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      // ignore if capture already released
    }
    const elapsed = Math.max(1, performance.now() - drag.startTime);
    const velocity = Math.abs(drag.offsetX) / elapsed;
    if (Math.abs(drag.offsetX) > 72 || velocity > 0.45) {
      onDismiss(item.id);
    } else {
      setDrag({ startX: 0, startTime: 0, offsetX: 0, dragging: false });
    }
  };

  const swipeOpacity = drag.dragging && !item.closing
    ? Math.max(0.25, 1 - Math.abs(drag.offsetX) / 180)
    : undefined;

  const iconButtonClass =
    "inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-[var(--c-ink-3)] opacity-70 transition-opacity duration-[var(--duration-fast)] ease-[var(--ease-out)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] hover:opacity-100 ds-focus";

  return (
    <div
      role={item.tone === "error" ? "alert" : "status"}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={finishDrag}
      onPointerCancel={finishDrag}
      onMouseEnter={() => onPause(item.id)}
      onMouseLeave={() => onResume(item.id)}
      onFocus={() => onPause(item.id)}
      onBlur={() => onResume(item.id)}
      style={{
        transform:
          !item.closing && drag.offsetX !== 0 ? `translateX(${drag.offsetX}px)` : undefined,
        opacity: swipeOpacity,
        touchAction: "pan-y",
      }}
      className={cn(
        "pointer-events-auto w-full select-none",
        item.closing
          ? "animate-toast-out pointer-events-none"
          : !drag.dragging && "animate-toast-in",
      )}
    >
      <Squircle
        radius={CORNER_RADIUS.lg}
        borderWidth={1}
        borderColor="var(--c-border)"
        className="flex w-full items-start gap-2.5 bg-[var(--c-surface)] px-3.5 py-3 text-[var(--c-ink)]"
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
              className="mt-1.5 inline-flex items-center rounded-full bg-[var(--c-hover)] px-2 py-0.5 text-[11px] font-medium text-[var(--c-ink)] transition-colors duration-[var(--duration-fast)] ease-[var(--ease-out)] hover:bg-[var(--c-active)] cursor-pointer ds-focus"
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
              <Check className="h-3.5 w-3.5 text-emerald-500" />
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
      </Squircle>
    </div>
  );
}

/**
 * Fixed viewport overlay rendering active swipe-dismissible toast
 * notifications (minimal neutral cards; see ToastGlyph note above).
 */
export function ToastContainer() {
  const { toasts, dismiss, pause, resume } = useToast();
  if (toasts.length === 0) return null;

  return (
    <div
      aria-live="polite"
      aria-label="Notifications"
      className="pointer-events-none fixed bottom-20 right-4 z-[85] flex w-[calc(100vw-2rem)] max-w-[360px] flex-col items-end gap-2 sm:right-5"
    >
      {toasts.map((item) => (
        <ToastItem
          key={item.id}
          item={item}
          onDismiss={dismiss}
          onPause={pause}
          onResume={resume}
        />
      ))}
    </div>
  );
}
