import React, { useRef, useState } from "react";
import { AlertCircle, Check, CheckCircle2, Copy, Info, X } from "lucide-react";
import { CORNER_RADIUS, Squircle } from "../../lib/squircle";
import { useToast, type ToastRecord } from "../../lib/toast";
import { cn } from "./primitives";

interface DragState {
  startX: number;
  startTime: number;
  offsetX: number;
  dragging: boolean;
}

function ToastItem({
  item,
  onDismiss,
}: {
  item: ToastRecord;
  onDismiss: (id: string) => void;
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

  const swipeOpacity = drag.dragging
    ? Math.max(0.25, 1 - Math.abs(drag.offsetX) / 180)
    : undefined;

  const Icon =
    item.tone === "success"
      ? CheckCircle2
      : item.tone === "error"
        ? AlertCircle
        : Info;

  const borderColor =
    item.tone === "error"
      ? "rgba(239, 68, 68, 0.35)"
      : item.tone === "success"
        ? "rgba(16, 185, 129, 0.3)"
        : "var(--c-border-strong)";

  return (
    <div
      role="status"
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={finishDrag}
      onPointerCancel={finishDrag}
      style={{
        transform: item.closing
          ? "translateX(24px)"
          : drag.offsetX !== 0
            ? `translateX(${drag.offsetX}px)`
            : undefined,
        opacity: item.closing ? 0 : swipeOpacity,
        touchAction: "pan-y",
      }}
      className={cn(
        "pointer-events-auto w-full max-w-sm select-none",
        !drag.dragging && "transition-all duration-200 animate-toast-in",
      )}
    >
      <Squircle
        radius={CORNER_RADIUS.lg}
        borderWidth={1}
        borderColor={borderColor}
        shadow="xl"
        className="flex w-full items-start gap-2.5 bg-[var(--c-surface)]/96 px-3.5 py-2.5 backdrop-blur-md text-[var(--c-ink)]"
      >
        <Icon
          className={cn(
            "mt-0.5 h-4 w-4 shrink-0",
            item.tone === "error"
              ? "text-red-500"
              : item.tone === "success"
                ? "text-emerald-500"
                : "text-[var(--c-accent)]"
          )}
        />
        <div className="min-w-0 flex-1 space-y-0.5">
          <div className="text-[12.5px] font-medium leading-snug text-[var(--c-ink)]">
            {item.title}
          </div>
          {item.description && (
            <div className="text-[11.5px] leading-snug text-[var(--c-ink-2)]">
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
              className="mt-1 inline-flex text-[11.5px] font-medium text-[var(--c-accent)] hover:underline cursor-pointer"
            >
              {item.action.label}
            </button>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-0.5">
          <button
            type="button"
            onClick={() => void handleCopy()}
            aria-label="Copy notification"
            title="Copy message"
            className="rounded-md p-1 text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] transition-colors cursor-pointer"
          >
            {copied ? (
              <Check className="h-3.5 w-3.5 text-emerald-400" />
            ) : (
              <Copy className="h-3.5 w-3.5" />
            )}
          </button>
          <button
            type="button"
            onClick={() => onDismiss(item.id)}
            aria-label="Dismiss notification"
            className="rounded-md p-1 text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] transition-colors cursor-pointer"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </Squircle>
    </div>
  );
}

/**
 * Fixed viewport overlay rendering active swipe-dismissible toast notifications.
 */
export function ToastContainer() {
  const { toasts, dismiss } = useToast();
  if (toasts.length === 0) return null;

  return (
    <div
      aria-live="polite"
      className="pointer-events-none fixed bottom-20 right-4 z-[85] flex w-[calc(100vw-2rem)] max-w-sm flex-col items-end gap-2 sm:right-6"
    >
      {toasts.map((item) => (
        <ToastItem key={item.id} item={item} onDismiss={dismiss} />
      ))}
    </div>
  );
}
