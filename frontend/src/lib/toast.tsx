import React, { createContext, useContext, useEffect, useState, useSyncExternalStore } from "react";
import { MOTION } from "./motion";

/* #region toast-state-machine */

/** Maximum number of toasts mounted at once; the rest wait in FIFO order. */
export const MAX_VISIBLE_TOASTS = 4;

/** Copy of `MOTION.normal`; the JSX-free region cannot import modules. */
const MOTION_NORMAL_MS = 180;

export type ToastTone = "info" | "success" | "error";

/**
 * Lifecycle of a toast:
 *
 *   entering -> visible -> exiting -> removed
 *        \-> paused <-/         \-> (revived) -> visible
 *
 * `paused` covers both pointer hover/focus and a hidden document; the
 * reason is tracked internally so `resumeAll` only wakes the toasts the
 * document paused, never one the pointer is still holding.
 */
export type ToastPhase = "entering" | "visible" | "paused" | "exiting" | "removed";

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
  /** 0..1 progress for long-running work; renders a slim bar when set. */
  progress?: number;
}

export interface ToastRecord extends ToastInput {
  id: string;
  tone: ToastTone;
  durationMs: number;
  phase: ToastPhase;
  /**
   * Backward-compatible alias for `phase === "exiting"`. New code should
   * read `phase`; the field stays while older surfaces still branch on it.
   */
  closing: boolean;
  createdAt: number;
}

export interface ToastState {
  active: ToastRecord[];
  /** Toasts waiting for a free slot, oldest first. */
  queue: ToastRecord[];
}

export interface ToastContextValue {
  toasts: ToastRecord[];
  toast: (input: ToastInput) => string;
  success: (title: string, options?: Omit<ToastInput, "title" | "tone">) => string;
  error: (title: string, options?: Omit<ToastInput, "title" | "tone">) => string;
  dismiss: (id: string) => void;
  /** Pause auto-dismiss (hover/focus or a hidden document). */
  pause: (id: string) => void;
  /** Continue a paused auto-dismiss with the time it had left. */
  resume: (id: string) => void;
  /** The entrance animation finished (or was consumed by a drag). */
  markEntered: (id: string) => void;
  /** The exit animation finished and the toast can unmount. */
  markExited: (id: string) => void;
}

export interface ToastStoreOptions {
  now?: () => number;
  setTimeout?: (fn: () => void, ms: number) => unknown;
  clearTimeout?: (handle: unknown) => void;
  /** Length of the exit animation. */
  exitMs?: number;
  /** Safety net when no entrance animationend arrives. */
  enterFallbackMs?: number;
  /** Safety net when no exit animationend arrives. */
  exitFallbackMs?: number;
}

export interface ToastStore {
  getState: () => ToastState;
  subscribe: (listener: () => void) => () => void;
  toast: (input: ToastInput) => string;
  success: (title: string, options?: Omit<ToastInput, "title" | "tone">) => string;
  error: (title: string, options?: Omit<ToastInput, "title" | "tone">) => string;
  dismiss: (id: string) => void;
  pause: (id: string) => void;
  resume: (id: string) => void;
  /** Pause every settled toast because the document became hidden. */
  pauseAll: () => void;
  /** Resume the toasts a hidden document paused; pointer pauses stay. */
  resumeAll: () => void;
  markEntered: (id: string) => void;
  markExited: (id: string) => void;
  /** Drop every pending timer and toast (provider unmount). */
  dispose: () => void;
}

/**
 * Framework-free toast state machine, created through `createToastStore`
 * so tests can inject a clock and timers. No React, DOM or module imports
 * live in this region: the test runner strips its types and imports it as
 * standalone ESM.
 */
export function createToastStore(options: ToastStoreOptions = {}): ToastStore {
  const now = options.now ?? (() => Date.now());
  const setTimer =
    options.setTimeout ??
    ((fn: () => void, ms: number) => (globalThis.setTimeout(fn, ms) as unknown));
  const clearTimer =
    options.clearTimeout ?? ((handle: unknown) => globalThis.clearTimeout(handle as number));

  const enterFallbackMs = options.enterFallbackMs ?? (options.exitMs ?? MOTION_NORMAL_MS) + 100;
  const exitFallbackMs = options.exitFallbackMs ?? (options.exitMs ?? MOTION_NORMAL_MS) + 100;

  type TimerKind = "enter" | "dismiss" | "exit";
  type PauseReason = "pointer" | "document";

  interface TimerEntry {
    handle: unknown;
    kind: TimerKind;
    startedAt: number;
    budget: number;
  }

  interface Entry {
    /** True once the entrance finished; a revived toast then skips entering. */
    entered: boolean;
    pausedBy: PauseReason | null;
    /** Milliseconds left on the auto-dismiss clock. */
    remaining: number;
    /** Milliseconds left on the entrance fallback. */
    enterRemaining: number;
    timer: TimerEntry | null;
  }

  const entries = new Map<string, Entry>();
  const listeners = new Set<() => void>();
  let state: ToastState = { active: [], queue: [] };
  let counter = 0;
  let hiddenPaused = false;

  const notify = () => {
    for (const listener of listeners) listener();
  };

  const commit = (next: ToastState) => {
    state = next;
    notify();
  };

  const findActive = (id: string) => state.active.find((item) => item.id === id);
  const findQueued = (id: string) => state.queue.find((item) => item.id === id);

  const replaceActive = (id: string, update: (item: ToastRecord) => ToastRecord) => {
    commit({
      active: state.active.map((item) => (item.id === id ? update(item) : item)),
      queue: state.queue,
    });
  };

  const setPhase = (id: string, phase: ToastPhase) => {
    replaceActive(id, (item) => ({ ...item, phase, closing: phase === "exiting" }));
  };

  const stopTimer = (id: string) => {
    const entry = entries.get(id);
    if (!entry?.timer) return;
    clearTimer(entry.timer.handle);
    entry.timer = null;
  };

  const startTimer = (id: string, kind: TimerKind, budget: number, run: () => void) => {
    const entry = entries.get(id);
    if (!entry) return;
    stopTimer(id);
    const safeBudget = Math.max(0, budget);
    const handle = setTimer(() => {
      entry.timer = null;
      if (kind === "enter") entry.enterRemaining = 0;
      if (kind === "dismiss") entry.remaining = 0;
      run();
    }, safeBudget);
    entry.timer = { handle, kind, startedAt: now(), budget: safeBudget };
  };

  /** Bank the time a running timer had left, then stop it. */
  const freezeTimer = (id: string) => {
    const entry = entries.get(id);
    if (!entry?.timer) return;
    const elapsed = Math.max(0, now() - entry.timer.startedAt);
    const left = Math.max(0, entry.timer.budget - elapsed);
    if (entry.timer.kind === "enter") entry.enterRemaining = left;
    else if (entry.timer.kind === "dismiss") entry.remaining = left;
    stopTimer(id);
  };

  function dismiss(id: string) {
    const queued = findQueued(id);
    if (queued) {
      entries.delete(id);
      commit({ active: state.active, queue: state.queue.filter((item) => item.id !== id) });
      return;
    }
    const active = findActive(id);
    if (!active || active.phase === "exiting") return;
    stopTimer(id);
    setPhase(id, "exiting");
    startTimer(id, "exit", exitFallbackMs, () => markExited(id));
  }

  function markEntered(id: string) {
    const active = findActive(id);
    const entry = entries.get(id);
    if (!active || !entry || active.phase !== "entering") return;
    stopTimer(id);
    entry.entered = true;
    if (hiddenPaused) {
      entry.pausedBy = "document";
      entry.remaining = active.durationMs;
      setPhase(id, "paused");
      return;
    }
    entry.pausedBy = null;
    entry.remaining = active.durationMs;
    setPhase(id, "visible");
    if (active.durationMs > 0) {
      startTimer(id, "dismiss", active.durationMs, () => dismiss(id));
    }
  }

  function markExited(id: string) {
    const active = findActive(id);
    if (!active || active.phase !== "exiting") return;
    stopTimer(id);
    entries.delete(id);
    const rest = state.active.filter((item) => item.id !== id);
    const next = state.queue[0];
    if (!next) {
      commit({ active: rest, queue: state.queue });
      return;
    }
    const entry = entries.get(next.id);
    if (entry) {
      entry.entered = false;
      entry.pausedBy = null;
      entry.remaining = next.durationMs;
      entry.enterRemaining = enterFallbackMs;
    }
    commit({
      active: [...rest, { ...next, phase: "entering", closing: false }],
      queue: state.queue.slice(1),
    });
    startTimer(next.id, "enter", enterFallbackMs, () => markEntered(next.id));
  }

  function pause(id: string) {
    const active = findActive(id);
    const entry = entries.get(id);
    if (!active || !entry) return;
    if (active.phase !== "visible" && active.phase !== "entering") return;
    if (entry.pausedBy === "document") return;
    freezeTimer(id);
    entry.pausedBy = "pointer";
    setPhase(id, "paused");
  }

  function resume(id: string) {
    const active = findActive(id);
    const entry = entries.get(id);
    if (!active || !entry || active.phase !== "paused") return;
    if (hiddenPaused) return;
    entry.pausedBy = null;
    if (!entry.entered) {
      setPhase(id, "entering");
      startTimer(id, "enter", entry.enterRemaining, () => markEntered(id));
      return;
    }
    setPhase(id, "visible");
    if (active.durationMs > 0) {
      startTimer(id, "dismiss", entry.remaining, () => dismiss(id));
    }
  }

  function pauseAll() {
    hiddenPaused = true;
    for (const active of state.active) {
      const entry = entries.get(active.id);
      if (!entry) continue;
      if (active.phase !== "visible" && active.phase !== "entering") continue;
      freezeTimer(active.id);
      entry.pausedBy = "document";
      setPhase(active.id, "paused");
    }
  }

  function resumeAll() {
    hiddenPaused = false;
    for (const active of state.active) {
      const entry = entries.get(active.id);
      if (!entry || active.phase !== "paused" || entry.pausedBy !== "document") continue;
      resume(active.id);
    }
  }

  /**
   * Content updates reuse the existing record:
   * - an explicit `dedupeKey` matches by key;
   * - otherwise identical tone + title + description match, which turns a
   *   stream of progress notices into one live toast.
   */
  function updateExisting(
    existing: ToastRecord,
    input: ToastInput,
    tone: ToastTone,
    durationMs: number,
  ): string {
    const entry = entries.get(existing.id);
    if (!entry) return existing.id;
    const content: ToastRecord = {
      ...existing,
      title: input.title,
      description: input.description,
      tone,
      action: input.action,
      durationMs,
      progress: input.progress,
      closing: existing.closing,
    };

    if (findQueued(existing.id)) {
      commit({
        active: state.active,
        queue: state.queue.map((item) =>
          item.id === existing.id ? { ...content, phase: "entering", closing: false } : item,
        ),
      });
      return existing.id;
    }

    stopTimer(existing.id);
    entry.remaining = durationMs;
    entry.enterRemaining = enterFallbackMs;

    let phase: ToastPhase;
    if (existing.phase === "paused") phase = "paused";
    else if (entry.entered) phase = "visible";
    else phase = "entering";
    if (phase === "visible" && hiddenPaused) {
      phase = "paused";
      entry.pausedBy = "document";
    }

    replaceActive(existing.id, () => ({ ...content, phase, closing: false }));

    if (phase === "visible" && durationMs > 0) {
      startTimer(existing.id, "dismiss", durationMs, () => dismiss(existing.id));
    } else if (phase === "entering") {
      startTimer(existing.id, "enter", enterFallbackMs, () => markEntered(existing.id));
    }
    return existing.id;
  }

  function toast(input: ToastInput): string {
    const tone: ToastTone = input.tone ?? "info";
    const durationMs = input.durationMs ?? (tone === "error" ? 6000 : 4000);
    const key = input.dedupeKey ? input.dedupeKey : undefined;
    const matches = (item: ToastRecord) => {
      if (item.phase === "removed") return false;
      if (key) return item.dedupeKey === key;
      return (
        !item.dedupeKey &&
        item.tone === tone &&
        item.title === input.title &&
        (item.description ?? "") === (input.description ?? "")
      );
    };
    const existing = state.active.find(matches) ?? state.queue.find(matches);
    if (existing) return updateExisting(existing, input, tone, durationMs);

    counter += 1;
    const id = `toast-${now()}-${counter}`;
    const record: ToastRecord = {
      id,
      title: input.title,
      description: input.description,
      tone,
      action: input.action,
      durationMs,
      dedupeKey: key,
      progress: input.progress,
      phase: "entering",
      closing: false,
      createdAt: now(),
    };
    entries.set(id, {
      entered: false,
      pausedBy: null,
      remaining: durationMs,
      enterRemaining: enterFallbackMs,
      timer: null,
    });
    if (state.active.length < MAX_VISIBLE_TOASTS) {
      commit({ active: [...state.active, record], queue: state.queue });
      startTimer(id, "enter", enterFallbackMs, () => markEntered(id));
    } else {
      commit({ active: state.active, queue: [...state.queue, record] });
    }
    return id;
  }

  function success(title: string, extra?: Omit<ToastInput, "title" | "tone">): string {
    return toast({ ...extra, title, tone: "success" });
  }

  function error(title: string, extra?: Omit<ToastInput, "title" | "tone">): string {
    return toast({ ...extra, title, tone: "error" });
  }

  function dispose() {
    for (const id of Array.from(entries.keys())) {
      const entry = entries.get(id);
      if (entry?.timer) clearTimer(entry.timer.handle);
    }
    entries.clear();
    state = { active: [], queue: [] };
  }

  return {
    getState: () => state,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    toast,
    success,
    error,
    dismiss,
    pause,
    resume,
    pauseAll,
    resumeAll,
    markEntered,
    markExited,
    dispose,
  };
}

/* #endregion toast-state-machine */

const ToastContext = createContext<ToastContextValue | null>(null);

/**
 * Global toast notification provider: one store for the whole app,
 * pausable auto-dismiss (hover, focus, or a hidden document), deduped
 * in-place updates, and pointer/touch swipe dismissal.
 */
export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [store] = useState(() =>
    createToastStore({
      now: () => Date.now(),
      setTimeout: (fn, ms) => window.setTimeout(fn, ms),
      clearTimeout: (handle) => window.clearTimeout(handle as number),
      exitMs: MOTION.normal,
      enterFallbackMs: MOTION.normal + 100,
      exitFallbackMs: MOTION.normal + 100,
    }),
  );
  const snapshot = useSyncExternalStore(store.subscribe, store.getState, store.getState);

  useEffect(() => {
    const handleVisibility = () => {
      if (document.hidden) store.pauseAll();
      else store.resumeAll();
    };
    handleVisibility();
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      document.removeEventListener("visibilitychange", handleVisibility);
      store.dispose();
    };
  }, [store]);

  const value: ToastContextValue = {
    toasts: snapshot.active,
    toast: store.toast,
    success: store.success,
    error: store.error,
    dismiss: store.dismiss,
    pause: store.pause,
    resume: store.resume,
    markEntered: store.markEntered,
    markExited: store.markExited,
  };

  return <ToastContext.Provider value={value}>{children}</ToastContext.Provider>;
}

/**
 * Access global swipe-dismissible toast notifications.
 */
export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error("useToast must be used inside ToastProvider");
  return ctx;
}
