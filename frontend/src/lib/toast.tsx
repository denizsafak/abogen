import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { MOTION } from "./motion";

export type ToastTone = "info" | "success" | "error";

export interface ToastAction {
  label: string;
  onClick: () => void;
}

export interface ToastInput {
  title: string;
  description?: string;
  tone?: ToastTone;
  action?: ToastAction;
  durationMs?: number;
  /**
   * When set, a new toast with the same key updates the existing one in
   * place (same id, refreshed auto-dismiss timer) instead of stacking a
   * second notification. Used for repeated setting changes: dragging a
   * slider or toggling repeatedly updates one notification.
   */
  dedupeKey?: string;
}

export interface ToastRecord extends ToastInput {
  id: string;
  tone: ToastTone;
  durationMs: number;
  closing?: boolean;
}

interface ToastContextValue {
  toasts: ToastRecord[];
  toast: (input: ToastInput) => string;
  success: (title: string, options?: Omit<ToastInput, "title" | "tone">) => string;
  error: (title: string, options?: Omit<ToastInput, "title" | "tone">) => string;
  dismiss: (id: string) => void;
  /** Pause auto-dismiss (hover/focus); `resume` continues with the remaining time. */
  pause: (id: string) => void;
  resume: (id: string) => void;
}

interface TimerMeta {
  handle?: number;
  startedAt: number;
  remaining: number;
}

const ToastContext = createContext<ToastContextValue | null>(null);

/**
 * Global toast notification provider supporting auto-dismiss (pausable
 * by hovering or focusing a toast so it can be read or acted on),
 * deduped in-place updates, and pointer/touch swipe dismissal.
 */
export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<ToastRecord[]>([]);
  const timersRef = useRef<Map<string, TimerMeta>>(new Map());
  const counterRef = useRef(0);

  useEffect(() => {
    const timers = timersRef.current;
    return () => {
      for (const meta of timers.values()) {
        if (meta.handle !== undefined) window.clearTimeout(meta.handle);
      }
      timers.clear();
    };
  }, []);

  const dismiss = useCallback((id: string) => {
    const existing = timersRef.current.get(id);
    if (existing?.handle !== undefined) {
      window.clearTimeout(existing.handle);
      existing.handle = undefined;
    }
    setToasts((prev) => {
      if (!prev.some((t) => t.id === id && !t.closing)) return prev;
      return prev.map((t) => (t.id === id ? { ...t, closing: true } : t));
    });
    window.setTimeout(() => {
      timersRef.current.delete(id);
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, MOTION.normal);
  }, []);

  const schedule = useCallback(
    (id: string, ms: number) => {
      const existing = timersRef.current.get(id);
      if (existing?.handle !== undefined) window.clearTimeout(existing.handle);
      const meta: TimerMeta = { startedAt: Date.now(), remaining: ms };
      if (ms > 0) {
        meta.handle = window.setTimeout(() => dismiss(id), ms);
      }
      timersRef.current.set(id, meta);
    },
    [dismiss],
  );

  const pause = useCallback((id: string) => {
    const meta = timersRef.current.get(id);
    if (!meta || meta.handle === undefined) return;
    window.clearTimeout(meta.handle);
    meta.handle = undefined;
    meta.remaining = Math.max(0, meta.remaining - (Date.now() - meta.startedAt));
  }, []);

  const resume = useCallback(
    (id: string) => {
      const meta = timersRef.current.get(id);
      if (!meta || meta.handle !== undefined) return;
      // A paused toast that already used up its time dismisses promptly
      // instead of lingering; keep a small readable minimum.
      schedule(id, Math.max(600, meta.remaining));
    },
    [schedule],
  );

  const toast = useCallback(
    (input: ToastInput): string => {
      const durationMs = input.durationMs ?? (input.tone === "error" ? 6000 : 4000);

      // Deduped update: reuse the visible toast with this key, refresh
      // its content and auto-dismiss timer, and keep it from stacking.
      if (input.dedupeKey) {
        let existingId: string | null = null;
        setToasts((prev) => {
          const existing = prev.find((t) => t.dedupeKey === input.dedupeKey && !t.closing);
          if (!existing) return prev;
          existingId = existing.id;
          return prev.map((t) =>
            t.id === existing.id
              ? { ...t, ...input, id: existing.id, tone: input.tone ?? t.tone, durationMs }
              : t,
          );
        });
        if (existingId) {
          schedule(existingId, durationMs);
          return existingId;
        }
      }

      counterRef.current += 1;
      const id = `toast-${Date.now()}-${counterRef.current}`;
      const record: ToastRecord = {
        ...input,
        id,
        tone: input.tone ?? "info",
        durationMs,
      };
      setToasts((prev) => [...prev.slice(-3), record]);
      schedule(id, durationMs);
      return id;
    },
    [schedule],
  );

  const success = useCallback(
    (title: string, options?: Omit<ToastInput, "title" | "tone">) =>
      toast({ title, tone: "success", ...options }),
    [toast],
  );

  const error = useCallback(
    (title: string, options?: Omit<ToastInput, "title" | "tone">) =>
      toast({ title, tone: "error", ...options }),
    [toast],
  );

  return (
    <ToastContext.Provider value={{ toasts, toast, success, error, dismiss, pause, resume }}>
      {children}
    </ToastContext.Provider>
  );
}

/**
 * Access global swipe-dismissible toast notifications.
 */
export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error("useToast must be used inside ToastProvider");
  return ctx;
}
