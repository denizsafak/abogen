import { useEffect } from "react";

let lockCount = 0;
let lastTouchY = 0;
let lastTouchX = 0;

const ALLOWED_OVERLAY_SELECTOR =
  '[role="dialog"], [data-scroll-lock-allow], [role="listbox"], [role="menu"]';

const SCROLL_KEYS = new Set([
  "ArrowUp",
  "ArrowDown",
  "PageUp",
  "PageDown",
  "Home",
  "End",
  " ",
]);

function isEditableElement(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
}

function canScrollInDirection(el: HTMLElement, deltaX: number, deltaY: number): boolean {
  const style = window.getComputedStyle(el);
  if (Math.abs(deltaY) >= Math.abs(deltaX) && deltaY !== 0) {
    const oy = style.overflowY;
    if ((oy === "auto" || oy === "scroll") && el.scrollHeight > el.clientHeight + 1) {
      if (deltaY < 0 && el.scrollTop > 0) return true;
      if (deltaY > 0 && el.scrollTop + el.clientHeight < el.scrollHeight - 1) return true;
    }
  }
  if (deltaX !== 0) {
    const ox = style.overflowX;
    if ((ox === "auto" || ox === "scroll") && el.scrollWidth > el.clientWidth + 1) {
      if (deltaX < 0 && el.scrollLeft > 0) return true;
      if (deltaX > 0 && el.scrollLeft + el.clientWidth < el.scrollWidth - 1) return true;
    }
  }
  return false;
}

function allowScrollEvent(target: EventTarget | null, deltaX: number, deltaY: number): boolean {
  if (!(target instanceof Element)) return false;
  const overlay = target.closest(ALLOWED_OVERLAY_SELECTOR);
  if (!overlay) return false;
  let current: HTMLElement | null =
    target instanceof HTMLElement ? target : target.parentElement;
  while (current) {
    if (canScrollInDirection(current, deltaX, deltaY)) {
      return true;
    }
    if (current === overlay) break;
    current = current.parentElement;
  }
  return false;
}

function handleWheel(event: WheelEvent): void {
  if (lockCount <= 0 || event.ctrlKey) return;
  if (allowScrollEvent(event.target, event.deltaX, event.deltaY)) return;
  event.preventDefault();
}

function handleTouchStart(event: TouchEvent): void {
  if (event.touches.length !== 1) return;
  const touch = event.touches[0];
  if (!touch) return;
  lastTouchX = touch.clientX;
  lastTouchY = touch.clientY;
}

function handleTouchMove(event: TouchEvent): void {
  if (lockCount <= 0 || event.touches.length !== 1) return;
  const touch = event.touches[0];
  if (!touch) return;
  const deltaX = lastTouchX - touch.clientX;
  const deltaY = lastTouchY - touch.clientY;
  lastTouchX = touch.clientX;
  lastTouchY = touch.clientY;
  if (allowScrollEvent(event.target, deltaX, deltaY)) return;
  event.preventDefault();
}

function handleKeyDown(event: KeyboardEvent): void {
  if (lockCount <= 0) return;
  if (!SCROLL_KEYS.has(event.key)) return;
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if (isEditableElement(event.target)) return;
  const target = event.target instanceof Element ? event.target : null;
  if (target && target.closest(ALLOWED_OVERLAY_SELECTOR)) return;
  event.preventDefault();
}

function attachListeners(): void {
  window.addEventListener("wheel", handleWheel, { passive: false, capture: true });
  window.addEventListener("touchstart", handleTouchStart, { passive: true, capture: true });
  window.addEventListener("touchmove", handleTouchMove, { passive: false, capture: true });
  window.addEventListener("keydown", handleKeyDown, { capture: true });
}

function detachListeners(): void {
  window.removeEventListener("wheel", handleWheel, { capture: true });
  window.removeEventListener("touchstart", handleTouchStart, { capture: true });
  window.removeEventListener("touchmove", handleTouchMove, { capture: true });
  window.removeEventListener("keydown", handleKeyDown, { capture: true });
}

/**
 * Prevent the page underneath an open overlay from scrolling WITHOUT hiding
 * the underlying scrollbar or mutating ``overflow`` on ``body`` or ``<main>``.
 *
 * Keeps the scrollbar visible and eliminates horizontal layout shift while
 * still containing wheel, touch, and keyboard scroll gestures to scrollable
 * containers inside the active dialog, drawer, menu, or popover.
 */
export function useScrollLock(active = true) {
  useEffect(() => {
    if (!active || typeof window === "undefined") return;
    if (lockCount === 0) {
      attachListeners();
    }
    lockCount += 1;
    return () => {
      lockCount = Math.max(0, lockCount - 1);
      if (lockCount === 0) {
        detachListeners();
      }
    };
  }, [active]);
}
