import { useEffect, useRef } from "react";

/**
 * Shared topmost-overlay stack for modals, popovers, dropdowns, action menus,
 * selection pills and the mobile navigation drawer.
 *
 * One window-level Escape listener dispatches to the topmost layer only, so a
 * nested popover inside a modal closes first and the next Escape closes the
 * modal. Layers that close on Escape register here instead of installing their
 * own window/document listeners, which previously could close several layers
 * at once.
 */

export interface OverlayLayer {
  id: string;
  onEscape: () => void;
}

const overlayStack: OverlayLayer[] = [];
let listenerAttached = false;

function handleOverlayKeyDown(event: KeyboardEvent) {
  if (event.key !== "Escape" || event.defaultPrevented) return;
  const top = overlayStack[overlayStack.length - 1];
  if (!top) return;
  event.preventDefault();
  event.stopPropagation();
  event.stopImmediatePropagation();
  top.onEscape();
}

function attachListener() {
  if (listenerAttached || typeof window === "undefined") return;
  window.addEventListener("keydown", handleOverlayKeyDown);
  listenerAttached = true;
}

function detachListener() {
  if (!listenerAttached || overlayStack.length > 0 || typeof window === "undefined") return;
  window.removeEventListener("keydown", handleOverlayKeyDown);
  listenerAttached = false;
}

/** Register an overlay layer and return its cleanup function. */
export function pushOverlay(layer: OverlayLayer): () => void {
  const existing = overlayStack.findIndex((entry) => entry.id === layer.id);
  if (existing >= 0) overlayStack.splice(existing, 1);
  overlayStack.push(layer);
  attachListener();
  let released = false;
  return () => {
    if (released) return;
    released = true;
    const index = overlayStack.indexOf(layer);
    if (index >= 0) overlayStack.splice(index, 1);
    detachListener();
  };
}

/** True when `id` is the newest active overlay layer. */
export function isTopmostOverlay(id: string): boolean {
  return overlayStack.length > 0 && overlayStack[overlayStack.length - 1].id === id;
}

/** Id of the newest active overlay layer, if any. */
export function getTopmostOverlayId(): string | null {
  return overlayStack.length > 0 ? overlayStack[overlayStack.length - 1].id : null;
}

/** React hook: register a layer while `active` and call `onEscape` when topmost. */
export function useOverlayLayer(id: string, active: boolean, onEscape: () => void): void {
  const onEscapeRef = useRef(onEscape);
  onEscapeRef.current = onEscape;

  useEffect(() => {
    if (!active) return;
    return pushOverlay({
      id,
      onEscape: () => onEscapeRef.current(),
    });
  }, [active, id]);
}

const FOCUSABLE_SELECTOR =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"]):not([disabled])';

/** Visible, enabled, tabbable descendants of `container`, in DOM order. */
export function getFocusableElements(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
    (element) =>
      !element.hasAttribute("disabled") &&
      !element.closest("[inert]") &&
      element.tabIndex >= 0 &&
      (element.offsetParent !== null || element === document.activeElement),
  );
}

export interface FocusTrapKeyEvent {
  key: string;
  shiftKey: boolean;
  preventDefault(): void;
}

/**
 * Wrap Tab and Shift+Tab inside `container`. Returns false for other keys so
 * callers can compose it with their own key handling.
 */
export function trapTabKey(event: FocusTrapKeyEvent, container: HTMLElement): boolean {
  if (event.key !== "Tab") return false;
  const items = getFocusableElements(container);
  if (items.length === 0) {
    event.preventDefault();
    container.focus({ preventScroll: true });
    return true;
  }
  const first = items[0];
  const last = items[items.length - 1];
  const active = document.activeElement as HTMLElement | null;
  if (!active || !container.contains(active)) {
    event.preventDefault();
    first.focus({ preventScroll: true });
  } else if (event.shiftKey && active === first) {
    event.preventDefault();
    last.focus({ preventScroll: true });
  } else if (!event.shiftKey && active === last) {
    event.preventDefault();
    first.focus({ preventScroll: true });
  }
  return true;
}
