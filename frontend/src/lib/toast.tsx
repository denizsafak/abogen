import React, { createContext, useCallback, useContext, useRef, useState } from "react";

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
}

const ToastContext = createContext<ToastContextValue | null>(null);

/**
 * Global toast notification provider supporting auto-dismiss and pointer/touch
 * swipe dismissal without cluttering page layouts with inline status banners.
 */
export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<ToastRecord[]>([]);
  const timersRef = useRef<Map<string, number>>(new Map());
  const counterRef = useRef(0);

  const dismiss = useCallback((id: string) => {
    const existingTimer = timersRef.current.get(id);
    if (existingTimer !== undefined) {
      window.clearTimeout(existingTimer);
      timersRef.current.delete(id);
    }
    setToasts((prev) => prev.map((t) => (t.id === id ? { ...t, closing: true } : t)));
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 180);
  }, []);

  const toast = useCallback(
    (input: ToastInput): string => {
      counterRef.current += 1;
      const id = `toast-${Date.now()}-${counterRef.current}`;
      const durationMs = input.durationMs ?? (input.tone === "error" ? 6000 : 4000);
      const record: ToastRecord = {
        ...input,
        id,
        tone: input.tone ?? "info",
        durationMs,
      };
      setToasts((prev) => [...prev.slice(-3), record]);
      if (durationMs > 0) {
        const timer = window.setTimeout(() => dismiss(id), durationMs);
        timersRef.current.set(id, timer);
      }
      return id;
    },
    [dismiss]
  );

  const success = useCallback(
    (title: string, options?: Omit<ToastInput, "title" | "tone">) =>
      toast({ title, tone: "success", ...options }),
    [toast]
  );

  const error = useCallback(
    (title: string, options?: Omit<ToastInput, "title" | "tone">) =>
      toast({ title, tone: "error", ...options }),
    [toast]
  );

  return (
    <ToastContext.Provider value={{ toasts, toast, success, error, dismiss }}>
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
