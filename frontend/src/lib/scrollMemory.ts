import { useLayoutEffect } from "react";
import { useLocation } from "react-router-dom";

/**
 * Session-scoped scroll restoration for the app shell's <main> scroller.
 *
 * The shell scrolls <main> instead of the window, so the browser's native
 * history.scrollRestoration does not cover it. This module stores only
 * numeric scroll offsets, keyed by route and optional inner tab, in
 * sessionStorage: the standard per-tab store that survives in-app navigation
 * and reloads but clears when the browser session ends. No page content or
 * user text is stored.
 */

const STORAGE_KEY = "abogen.scrollPositions.v1";
const MAX_STORED_KEYS = 120;
const RESTORE_WINDOW_MS = 3_000;
const RESTORE_RETRY_MS = 100;

interface ScrollPosition {
  top: number;
  left: number;
}

type PositionMap = Record<string, ScrollPosition>;

let positions: PositionMap | null = null;
let activeKey: string | null = null;
let lastPosition: ScrollPosition = { top: 0, left: 0 };
let listeningTarget: EventTarget | null = null;
let globalListenersBound = false;
let persistTimer: number | null = null;
let restoreTimer: number | null = null;
let restoreCleanup: (() => void) | null = null;
let restoringKey: string | null = null;

function isBrowser(): boolean {
  return typeof window !== "undefined" && typeof document !== "undefined";
}

function cleanNumber(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) && value > 0
    ? Math.round(value)
    : 0;
}

function readPositions(): PositionMap {
  if (positions) return positions;
  positions = {};
  if (!isBrowser()) return positions;
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return positions;
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return positions;
    }
    for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
      if (!value || typeof value !== "object" || Array.isArray(value)) continue;
      const record = value as Record<string, unknown>;
      positions[key] = {
        top: cleanNumber(record.top),
        left: cleanNumber(record.left),
      };
    }
  } catch {
    // Storage can be unavailable in private mode; keep in-memory positions.
  }
  return positions;
}

function prunePositions(map: PositionMap): void {
  const keys = Object.keys(map);
  if (keys.length <= MAX_STORED_KEYS) return;
  for (const key of keys.slice(0, keys.length - MAX_STORED_KEYS)) {
    delete map[key];
  }
}

function persistNow(): void {
  if (!isBrowser()) return;
  if (persistTimer !== null) {
    window.clearTimeout(persistTimer);
    persistTimer = null;
  }
  const map = readPositions();
  prunePositions(map);
  try {
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(map));
  } catch {
    // Quota or privacy mode: positions still work for this in-memory session.
  }
}

function schedulePersist(): void {
  if (!isBrowser() || persistTimer !== null) return;
  persistTimer = window.setTimeout(() => {
    persistTimer = null;
    persistNow();
  }, 120);
}

function getScrollContainer(): HTMLElement | null {
  if (!isBrowser()) return null;
  return document.querySelector<HTMLElement>("main");
}

function readScrollPosition(): ScrollPosition {
  if (!isBrowser()) return { top: 0, left: 0 };
  const main = getScrollContainer();
  if (main) {
    return {
      top: Math.max(0, Math.round(main.scrollTop)),
      left: Math.max(0, Math.round(main.scrollLeft)),
    };
  }
  return {
    top: Math.max(0, Math.round(window.scrollY || 0)),
    left: Math.max(0, Math.round(window.scrollX || 0)),
  };
}

function recordActiveScroll(): void {
  if (!activeKey) return;
  const current = readScrollPosition();
  lastPosition = current;
  const map = readPositions();
  map[activeKey] = current;
  schedulePersist();
}

function handleScroll(): void {
  if (!activeKey) return;
  if (restoringKey === activeKey) return;
  recordActiveScroll();
}

function handlePageHide(): void {
  if (activeKey && restoringKey !== activeKey) {
    const current = readScrollPosition();
    lastPosition = current;
    readPositions()[activeKey] = current;
  }
  persistNow();
}

function bindGlobalListeners(): void {
  if (!isBrowser() || globalListenersBound) return;
  globalListenersBound = true;
  window.addEventListener("pagehide", handlePageHide);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") handlePageHide();
  });
}

function bindScrollListener(): void {
  if (!isBrowser()) return;
  bindGlobalListeners();
  const target: EventTarget = getScrollContainer() ?? window;
  if (listeningTarget === target) return;
  if (listeningTarget) {
    listeningTarget.removeEventListener("scroll", handleScroll);
  }
  listeningTarget = target;
  target.addEventListener("scroll", handleScroll, { passive: true });
}

function stopRestoreTimers(): void {
  if (restoreTimer !== null) {
    window.clearTimeout(restoreTimer);
    restoreTimer = null;
  }
  if (restoreCleanup) {
    restoreCleanup();
    restoreCleanup = null;
  }
  restoringKey = null;
}

function finishRestore(key: string, actual: ScrollPosition): void {
  if (activeKey === key) {
    lastPosition = actual;
    const map = readPositions();
    map[key] = actual;
    schedulePersist();
  }
  stopRestoreTimers();
}

function restoreScroll(key: string): void {
  if (!isBrowser()) return;
  stopRestoreTimers();
  const target = readPositions()[key] ?? { top: 0, left: 0 };
  if (target.top === 0 && target.left === 0) {
    const scroller = getScrollContainer();
    if (scroller) {
      scroller.scrollTop = 0;
      scroller.scrollLeft = 0;
    } else {
      window.scrollTo(0, 0);
    }
    finishRestore(key, { top: 0, left: 0 });
    return;
  }
  // Preserve the desired target if the user navigates away before async page
  // content grows enough to reach it.
  lastPosition = target;
  restoringKey = key;
  const startedAt = window.performance.now();

  const cancelOnIntent = () => {
    if (restoringKey !== key) return;
    stopRestoreTimers();
    recordActiveScroll();
  };
  const intentTargets: EventTarget[] = [window];
  const main = getScrollContainer();
  if (main) intentTargets.push(main);
  for (const targetEl of intentTargets) {
    targetEl.addEventListener("wheel", cancelOnIntent, { passive: true });
    targetEl.addEventListener("touchstart", cancelOnIntent, { passive: true });
    targetEl.addEventListener("pointerdown", cancelOnIntent, { passive: true });
    targetEl.addEventListener("keydown", cancelOnIntent);
  }
  restoreCleanup = () => {
    for (const targetEl of intentTargets) {
      targetEl.removeEventListener("wheel", cancelOnIntent);
      targetEl.removeEventListener("touchstart", cancelOnIntent);
      targetEl.removeEventListener("pointerdown", cancelOnIntent);
      targetEl.removeEventListener("keydown", cancelOnIntent);
    }
  };

  const attempt = () => {
    if (restoringKey !== key) return;
    const scroller = getScrollContainer();
    if (scroller) {
      const maxTop = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
      const maxLeft = Math.max(0, scroller.scrollWidth - scroller.clientWidth);
      const nextTop = Math.min(target.top, maxTop);
      const nextLeft = Math.min(target.left, maxLeft);
      scroller.scrollTop = nextTop;
      scroller.scrollLeft = nextLeft;
      const reached =
        Math.abs(nextTop - target.top) < 1 && Math.abs(nextLeft - target.left) < 1;
      if (reached || window.performance.now() - startedAt >= RESTORE_WINDOW_MS) {
        finishRestore(key, { top: nextTop, left: nextLeft });
        return;
      }
    } else {
      const documentRoot = document.documentElement;
      const maxTop = Math.max(0, documentRoot.scrollHeight - window.innerHeight);
      const maxLeft = Math.max(0, documentRoot.scrollWidth - window.innerWidth);
      const nextTop = Math.min(target.top, maxTop);
      const nextLeft = Math.min(target.left, maxLeft);
      window.scrollTo(nextLeft, nextTop);
      const reached =
        Math.abs(window.scrollY - target.top) < 1 &&
        Math.abs(window.scrollX - target.left) < 1;
      if (reached || window.performance.now() - startedAt >= RESTORE_WINDOW_MS) {
        finishRestore(key, { top: nextTop, left: nextLeft });
        return;
      }
    }
    restoreTimer = window.setTimeout(attempt, RESTORE_RETRY_MS);
  };
  attempt();
}

/**
 * Switch the active scroll-memory key. Saves the outgoing key's position,
 * then restores the incoming key (or scrolls to the top for a fresh route).
 */
export function activateScrollKey(key: string | null): void {
  if (!isBrowser()) return;
  if (activeKey === key) {
    bindScrollListener();
    return;
  }
  const map = readPositions();
  if (activeKey) {
    map[activeKey] = lastPosition;
    schedulePersist();
  }
  stopRestoreTimers();
  activeKey = key;
  bindScrollListener();
  if (!key) return;
  restoreScroll(key);
}

/**
 * Declare that the active page's inner tab owns its own scroll position.
 * The key combines the current route with the caller's tab scope, so
 * switching tabs restores each tab's own offset while route changes still
 * flow through ScrollManager.
 */
export function useScrollMemoryKey(scope: string): void {
  const location = useLocation();
  const key = `${location.pathname}${location.search}::${scope}`;
  useLayoutEffect(() => {
    activateScrollKey(key);
  }, [key]);
}
