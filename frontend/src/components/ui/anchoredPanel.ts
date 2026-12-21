import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type DependencyList,
  type RefObject,
} from "react";
import { usePresence } from "../../hooks/usePresence";
import { MOTION } from "../../lib/motion";

/**
 * Shared internals for anchored pop-up panels (Dropdown, ActionMenu,
 * Popover). Keeping placement, re-anchoring, outside-click and presence
 * logic in one place makes every menu and popover behave alike without
 * changing any component's public API or keyboard semantics.
 */

/** Minimum gap between an anchored panel and the viewport edges. */
export const ANCHORED_VIEWPORT_MARGIN = 8;
/** Gap between the trigger and its anchored panel. */
export const ANCHORED_GAP = 6;
/** Smallest usable panel height before scrolling instead of shrinking further. */
export const ANCHORED_MIN_HEIGHT = 80;
/** Exit animation length shared by dropdowns, action menus and popovers. */
export const ANCHORED_PANEL_EXIT_MS = MOTION.fast;

export type AnchoredPlacement = "above" | "below";

export interface AnchoredLayoutInput {
  triggerRect: Pick<DOMRect, "top" | "left" | "right" | "bottom">;
  viewportWidth: number;
  viewportHeight: number;
  /** Desired panel width before viewport clamping. */
  width: number;
  /** Natural panel content height before viewport or height-cap clamping. */
  contentHeight: number;
  /** Optional height cap (menus use their own max height, popovers do not). */
  maxHeightCap?: number;
  /** Trigger edge the panel aligns to horizontally. */
  align?: "start" | "end";
  margin?: number;
  gap?: number;
  minHeight?: number;
}

export interface AnchoredLayout {
  left: number;
  top: number;
  width: number;
  maxHeight: number;
  placement: AnchoredPlacement;
}

/**
 * Place an anchored panel: align to the trigger's start or end edge, open
 * below when it fits, above when it fits there instead, or on the roomier
 * side with internal scrolling when neither side fits. The panel always
 * stays inside the viewport.
 */
export function placeAnchoredPanel({
  triggerRect,
  viewportWidth,
  viewportHeight,
  width,
  contentHeight,
  maxHeightCap = Number.POSITIVE_INFINITY,
  align = "start",
  margin = ANCHORED_VIEWPORT_MARGIN,
  gap = ANCHORED_GAP,
  minHeight = ANCHORED_MIN_HEIGHT,
}: AnchoredLayoutInput): AnchoredLayout {
  const clampedWidth = Math.min(width, viewportWidth - margin * 2);
  const rawLeft =
    align === "end" ? triggerRect.right - clampedWidth : triggerRect.left;
  const left = Math.max(
    margin,
    Math.min(rawLeft, viewportWidth - clampedWidth - margin),
  );

  const desiredHeight = Math.min(
    contentHeight,
    maxHeightCap,
    viewportHeight - margin * 2,
  );
  const spaceBelow = viewportHeight - triggerRect.bottom - margin - gap;
  const spaceAbove = triggerRect.top - margin - gap;

  let placement: AnchoredPlacement;
  let maxHeight = desiredHeight;
  let top: number;
  if (desiredHeight <= spaceBelow) {
    placement = "below";
    top = triggerRect.bottom + gap;
  } else if (desiredHeight <= spaceAbove) {
    placement = "above";
    top = triggerRect.top - gap - desiredHeight;
  } else if (spaceBelow >= spaceAbove) {
    placement = "below";
    maxHeight = Math.max(Math.min(spaceBelow, desiredHeight), minHeight);
    top = triggerRect.bottom + gap;
  } else {
    placement = "above";
    maxHeight = Math.max(Math.min(spaceAbove, desiredHeight), minHeight);
    top = triggerRect.top - gap - maxHeight;
  }
  top = Math.max(
    margin,
    Math.min(
      top,
      Math.max(margin, viewportHeight - margin - maxHeight),
    ),
  );

  return { left, top, width: clampedWidth, maxHeight, placement };
}

/**
 * Measure and keep an anchored panel positioned while open. A rAF loop
 * watches the trigger rect (and, when `panelRef` is given, the panel's
 * measured size) and re-measures only when something actually moved; this
 * covers CSS-transform entrance animations on hosting panels (modals and
 * drawers), which fire no scroll or resize events. Scroll and resize
 * listeners handle the common cases immediately; the loop stops on close.
 */
export function useAnchoredPanelPosition<P>({
  open,
  triggerRef,
  panelRef,
  measure,
  deps = [],
}: {
  open: boolean;
  triggerRef: RefObject<HTMLElement | null>;
  panelRef?: RefObject<HTMLElement | null>;
  measure: (trigger: HTMLElement, panel: HTMLElement | null) => P | null;
  /** Extra values that trigger a fresh measurement (content, options, alignment). */
  deps?: DependencyList;
}): P | null {
  const [position, setPosition] = useState<P | null>(null);
  const measureRef = useRef(measure);
  measureRef.current = measure;
  const activePanelRef = panelRef ?? null;

  useLayoutEffect(() => {
    if (!open) return;
    let raf = 0;
    let lastKey = "";
    const update = (force = false) => {
      const trigger = triggerRef.current;
      if (!trigger) return;
      const panel = activePanelRef?.current ?? null;
      const rect = trigger.getBoundingClientRect();
      let key = `${rect.top}:${rect.left}:${rect.width}:${rect.height}`;
      if (activePanelRef) {
        key += `:${panel?.offsetWidth ?? 0}:${panel?.scrollHeight ?? 0}`;
      }
      if (force || key !== lastKey) {
        lastKey = key;
        const next = measureRef.current(trigger, panel);
        if (next !== null) setPosition(next);
      }
    };
    update(true);
    const loop = () => {
      update();
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    const onResize = () => update(true);
    const onScroll = (event: Event) => {
      const target = event.target;
      const trigger = triggerRef.current;
      // Ignore scrolling inside the panel itself or unrelated containers;
      // only scrolling an ancestor of the trigger can move the anchor.
      if (
        trigger &&
        target instanceof Node &&
        target !== document &&
        target !== document.documentElement &&
        !target.contains(trigger)
      ) {
        return;
      }
      update(true);
    };
    window.addEventListener("resize", onResize);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", onScroll, true);
    };
    // The caller passes the content values that should retrigger measurement.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, triggerRef, activePanelRef, ...deps]);

  return position;
}

/**
 * Close a panel when a pointer goes down outside all of its elements.
 * Escape handling stays in the shared overlay stack so nested overlays close
 * one layer at a time.
 */
export function useOutsideClick(
  open: boolean,
  insideRefs: ReadonlyArray<RefObject<HTMLElement | null>>,
  onOutside: () => void,
  ignoreSelector?: string,
): void {
  const refsRef = useRef(insideRefs);
  refsRef.current = insideRefs;
  const onOutsideRef = useRef(onOutside);
  onOutsideRef.current = onOutside;
  const ignoreSelectorRef = useRef(ignoreSelector);
  ignoreSelectorRef.current = ignoreSelector;

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent | TouchEvent) => {
      const target = event.target as Node;
      if (refsRef.current.some((ref) => ref.current?.contains(target))) {
        return;
      }
      if (
        ignoreSelectorRef.current &&
        target instanceof Element &&
        target.closest(ignoreSelectorRef.current)
      ) {
        return;
      }
      onOutsideRef.current();
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("touchstart", onPointerDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("touchstart", onPointerDown);
    };
  }, [open]);
}

/** Mount/unmount presence for anchored menus and popovers. */
export function useAnchoredPanelPresence(open: boolean) {
  return usePresence(open, ANCHORED_PANEL_EXIT_MS);
}
