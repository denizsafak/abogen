import { useCallback, useEffect, useRef, useState } from "react";

export const SIDEBAR_DEFAULT_WIDTH = 232;
export const SIDEBAR_MIN_WIDTH = 208;
export const SIDEBAR_MAX_WIDTH = 320;
export const SIDEBAR_COLLAPSED_WIDTH = 56;
const SIDEBAR_WIDTH_STORAGE_KEY = "abogen.sidebarWidth";
const SIDEBAR_COLLAPSED_STORAGE_KEY = "abogen.sidebarCollapsed";

function clampSidebarWidth(width: number): number {
  return Math.max(SIDEBAR_MIN_WIDTH, Math.min(SIDEBAR_MAX_WIDTH, Math.round(width)));
}

function readStoredSidebarWidth(): number {
  try {
    const raw = window.localStorage.getItem(SIDEBAR_WIDTH_STORAGE_KEY);
    const parsed = raw ? Number(raw) : NaN;
    return Number.isFinite(parsed) ? clampSidebarWidth(parsed) : SIDEBAR_DEFAULT_WIDTH;
  } catch {
    return SIDEBAR_DEFAULT_WIDTH;
  }
}

function readStoredCollapsed(): boolean {
  try {
    return window.localStorage.getItem(SIDEBAR_COLLAPSED_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

/**
 * Manages persisted sidebar width, collapse state, pointer dragging, and
 * keyboard resize controls for AppShell.
 */
export function useSidebarResize() {
  const [collapsed, setCollapsed] = useState<boolean>(() => readStoredCollapsed());
  const [sidebarWidth, setSidebarWidth] = useState<number>(() => readStoredSidebarWidth());
  const [resizing, setResizing] = useState(false);
  const resizeStartRef = useRef<{ x: number; width: number } | null>(null);

  useEffect(() => {
    try {
      window.localStorage.setItem(SIDEBAR_COLLAPSED_STORAGE_KEY, String(collapsed));
    } catch {
      // Storage unavailable (private mode); sidebar still works in-memory.
    }
  }, [collapsed]);

  useEffect(() => {
    try {
      window.localStorage.setItem(SIDEBAR_WIDTH_STORAGE_KEY, String(sidebarWidth));
    } catch {
      // Storage unavailable; keep the in-memory width.
    }
  }, [sidebarWidth]);

  const onResizePointerDown = useCallback(
    (event: React.PointerEvent<HTMLDivElement>) => {
      if (collapsed) return;
      event.preventDefault();
      resizeStartRef.current = { x: event.clientX, width: sidebarWidth };
      setResizing(true);
      const handle = event.currentTarget;
      handle.setPointerCapture(event.pointerId);
      const previousCursor = document.body.style.cursor;
      const previousSelect = document.body.style.userSelect;
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";
      const onMove = (moveEvent: PointerEvent) => {
        const start = resizeStartRef.current;
        if (!start) return;
        setSidebarWidth(clampSidebarWidth(start.width + (moveEvent.clientX - start.x)));
      };
      const onUp = () => {
        resizeStartRef.current = null;
        setResizing(false);
        document.body.style.cursor = previousCursor;
        document.body.style.userSelect = previousSelect;
        handle.removeEventListener("pointermove", onMove);
        handle.removeEventListener("pointerup", onUp);
        handle.removeEventListener("pointercancel", onUp);
      };
      handle.addEventListener("pointermove", onMove);
      handle.addEventListener("pointerup", onUp);
      handle.addEventListener("pointercancel", onUp);
    },
    [collapsed, sidebarWidth],
  );

  const onResizeKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      const delta = (event.key === "ArrowRight" ? 1 : -1) * (event.shiftKey ? 24 : 8);
      setSidebarWidth((width) => clampSidebarWidth(width + delta));
    } else if (event.key === "Home") {
      event.preventDefault();
      setSidebarWidth(SIDEBAR_MIN_WIDTH);
    } else if (event.key === "End") {
      event.preventDefault();
      setSidebarWidth(SIDEBAR_MAX_WIDTH);
    }
  };

  const resetWidth = () => setSidebarWidth(SIDEBAR_DEFAULT_WIDTH);

  return {
    collapsed,
    setCollapsed,
    sidebarWidth,
    resizing,
    onResizePointerDown,
    onResizeKeyDown,
    resetWidth,
  };
}
