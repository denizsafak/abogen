import React, { useEffect, useId, useRef } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";
import { usePresence } from "../../hooks/usePresence";
import { useScrollbarPadding } from "../../hooks/useScrollbarPadding";
import { useScrollLock } from "../../hooks/useScrollLock";
import { MODAL_EXIT_MS } from "../../lib/motion";
import { IconButton, cn } from "./primitives";

/**
 * Stack of currently open modals, oldest first. Only the topmost modal
 * traps Tab and responds to Escape, so nested pop-ups (a voice picker
 * opened from the chapter editor, an API dialog opened from the picker)
 * close one layer at a time instead of all layers at once, and focus
 * returns into the layer underneath.
 */
const modalStack: string[] = [];

function focusableElements(container: HTMLElement): HTMLElement[] {
  return Array.from(
    container.querySelectorAll<HTMLElement>(
      'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"]):not([disabled])',
    ),
  ).filter((el) => !el.hasAttribute("disabled") && el.offsetParent !== null || el === document.activeElement);
}

/**
 * The shared footer layout for every pop-up and dialog: optional
 * informational content on the left, actions right-aligned on the right
 * (Cancel/Save always sit at the right edge). Used by `Modal` footers and
 * by the in-app `Dialog` system.
 */
export function ModalFooter({
  start,
  children,
  className,
}: {
  /** Optional left-side content (for example a selection summary). */
  start?: React.ReactNode;
  /** Action buttons, rendered right-aligned. */
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-wrap items-center gap-3", className)}>
      {start}
      <div className="ml-auto flex flex-wrap items-center justify-end gap-2">{children}</div>
    </div>
  );
}

/**
 * Unified modal container at the `xl` radius level with consistent
 * header/body/footer padding, Escape handling, scrollbar-gutter
 * compensation, a Tab focus trap, initial focus, and focus return to the
 * element that opened it.
 *
 * Entrance/exit use the shared `animate-modal-*` / `animate-backdrop-*`
 * keyframe animations (see `styles/globals.css` and `usePresence`), so the
 * animation plays on every open - including first open and quick reopen -
 * and respects reduced-motion preferences.
 */
export function Modal({
  open,
  onClose,
  title,
  subtitle,
  maxWidth = "max-w-2xl",
  height,
  bodyLayout = "scroll",
  bodyClassName,
  footer,
  headerActions,
  closeActions,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  maxWidth?: string;
  /** Panel height class (for example `h-[min(40rem,90dvh)]`); only meaningful with `bodyLayout="fill"`. */
  height?: string;
  /**
   * Body layout mode. `"scroll"` (default): the body is the scroll
   * container with the shared `p-5` padding and scrollbar compensation.
   * `"fill"`: the body never scrolls (`overflow-hidden`, no padding);
   * the content fills the body height and owns its internal scroll
   * regions - the app-shell pattern for workspace pop-ups. Pair it
   * with `height` so the panel has a definite size.
   */
  bodyLayout?: "scroll" | "fill";
  bodyClassName?: string;
  footer?: React.ReactNode;
  /**
   * Optional controls that sit in the header row beside the close
   * button (for example a language picker and a preview button that
   * belong with the pop-up's title). They wrap below the title on
   * narrow panels instead of squeezing it.
   */
  headerActions?: React.ReactNode;
  /**
   * Optional controls pinned beside the close button itself (for
   * example a horizontal three-dot overflow menu). Unlike
   * `headerActions`, these never wrap to a second row: they stay on
   * the title row, immediately left of the X, at every width.
   */
  closeActions?: React.ReactNode;
  children: React.ReactNode;
}) {
  const { mounted, closing } = usePresence(open, MODAL_EXIT_MS);
  const { ref: bodyRef, update } = useScrollbarPadding<HTMLDivElement>(20, bodyLayout === "scroll");
  useScrollLock(open || mounted);
  const overlayRef = useRef<HTMLDivElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);
  const modalId = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const titleId = `modal-title-${modalId}`;
  const subtitleId = `modal-subtitle-${modalId}`;

  useEffect(() => {
    if (mounted) update();
  }, [open, mounted, children, update]);

  // Register in the modal stack while open; only the topmost layer
  // handles Escape/Tab. Opening saves the focused element so closing can
  // return focus to whatever opened this modal.
  useEffect(() => {
    if (!open) return;
    if (typeof document !== "undefined" && !modalStack.includes(modalId)) {
      modalStack.push(modalId);
    }
    if (returnFocusRef.current === null && typeof document !== "undefined") {
      const active = document.activeElement;
      returnFocusRef.current = active instanceof HTMLElement ? active : null;
    }
    return () => {
      const idx = modalStack.indexOf(modalId);
      if (idx >= 0) modalStack.splice(idx, 1);
    };
  }, [open, modalId]);

  // Initial focus: prefer `[data-autofocus]` (for example a dialog's safe
  // button or a prompt input), then the first focusable control, then the
  // panel itself.
  useEffect(() => {
    if (!open || closing) return;
    const panel = panelRef.current;
    if (!panel) return;
    const preferred =
      panel.querySelector<HTMLElement>("[data-autofocus]") ??
      focusableElements(panel).find((el) => !el.hasAttribute("data-dismiss-focus")) ??
      null;
    (preferred ?? panel).focus({ preventScroll: true });
  }, [open, closing, mounted]);

  // Restore focus to the opener when this layer closes for good.
  useEffect(() => {
    if (open) return;
    const target = returnFocusRef.current;
    returnFocusRef.current = null;
    if (target && typeof document !== "undefined" && document.contains(target)) {
      target.focus({ preventScroll: true });
    }
  }, [open]);

  // Escape closes only the topmost modal; Tab is trapped inside it.
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (modalStack[modalStack.length - 1] !== modalId) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        onClose();
        return;
      }
      if (e.key !== "Tab") return;
      const panel = panelRef.current;
      if (!panel) return;
      const items = focusableElements(panel);
      if (items.length === 0) {
        e.preventDefault();
        panel.focus({ preventScroll: true });
        return;
      }
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement as HTMLElement | null;
      if (!active || !panel.contains(active)) {
        e.preventDefault();
        first.focus({ preventScroll: true });
      } else if (e.shiftKey && active === first) {
        e.preventDefault();
        last.focus({ preventScroll: true });
      } else if (!e.shiftKey && active === last) {
        e.preventDefault();
        first.focus({ preventScroll: true });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose, modalId]);

  if (!mounted || typeof document === "undefined") return null;

  const handleOverlayMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    if (closing) return;
    if (e.target === e.currentTarget) onClose();
  };

  return createPortal(
    <div
      ref={overlayRef}
      className={cn(
        "fixed inset-0 z-[80] flex items-center justify-center bg-black/55 p-3 backdrop-blur-[2px] sm:p-5",
        closing ? "animate-backdrop-out pointer-events-none" : "animate-backdrop-in",
      )}
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      aria-describedby={subtitle ? subtitleId : undefined}
      onMouseDown={handleOverlayMouseDown}
    >
      <div
        ref={panelRef}
        tabIndex={-1}
        className={cn(
          "corner-outer-xl flex max-h-[90dvh] w-full flex-col overflow-hidden rounded-xl border border-[var(--c-border-strong)] bg-[var(--c-surface)] outline-none focus:outline-none",
          closing ? "animate-modal-out" : "animate-modal-in",
          maxWidth,
          height,
        )}
      >
        {/* Title takes the first row with the close button pinned at
            the top-right (close actions, when given, sit immediately
            left of it on that same row at every width); wide header
            actions sit beside them on wide panels and wrap to their
            own row below on narrow ones, so the close button never
            leaves the corner. */}
        <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-b border-[var(--c-border)] px-5 py-4">
          <div className="order-1 min-w-0 flex-1">
            <h3 id={titleId} className="text-[15px] font-semibold text-[var(--c-ink)]">
              {title}
            </h3>
            {subtitle && (
              <p id={subtitleId} className="mt-0.5 text-xs text-[var(--c-ink-2)]">
                {subtitle}
              </p>
            )}
          </div>
          {headerActions && (
            <div className="order-3 flex w-full flex-wrap items-center gap-2 sm:order-2 sm:w-auto">
              {headerActions}
            </div>
          )}
          <div className="order-2 flex shrink-0 items-center gap-3 sm:order-3">
            {closeActions}
            <IconButton
              onClick={onClose}
              aria-label="Close modal"
              data-dismiss-focus=""
              className="min-h-[44px] min-w-[44px] rounded-sm sm:min-h-0 sm:min-w-0"
            >
              <X size={16} />
            </IconButton>
          </div>
        </div>
        <div
          ref={bodyRef}
          className={cn(
            "min-h-0 flex-1",
            bodyLayout === "fill" ? "overflow-hidden" : "overflow-x-hidden overflow-y-auto p-5",
            bodyClassName
          )}
          tabIndex={-1}
        >
          {children}
        </div>
        {footer && (
          <div className="shrink-0 border-t border-[var(--c-border)] px-5 py-3.5">{footer}</div>
        )}
      </div>
    </div>,
    document.body,
  );
}
