import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";
import { GripVertical } from "lucide-react";
import { createPortal } from "react-dom";
import { cn } from "./primitives";

/** One icon action in a {@link SelectionPill}. */
export interface SelectionPillAction {
  id: string;
  /** Accessible label and tooltip text. */
  label: string;
  icon: ReactNode;
  onClick: () => void;
  disabled?: boolean;
  destructive?: boolean;
}

export interface SelectionPillProps {
  /** Show the pill (callers pass whether a multi-selection exists). */
  open: boolean;
  /** Selected-item count shown at the pill's start. */
  count: number;
  actions: SelectionPillAction[];
  /** Called on Escape: clear the selection back to a single item. */
  onClose: () => void;
  /**
   * Scroll container the pill is absolutely positioned inside. It must
   * establish the offset parent (position: relative) and be the element
   * that scrolls, so the pill follows scrolling with its anchor row.
   */
  containerRef: RefObject<HTMLElement | null>;
  /**
   * Anchor row identity: the row carrying
   * `data-selection-anchor={anchorId}` inside the container. Callers pass
   * the selection *focus* row (the most recently clicked/arrowed-to
   * item), so the pill follows the moving end of the selection in both
   * directions. The pill floats above that row, clamped to the viewport.
   */
  anchorId: string | number | null;
  /** Accessible group label (defaults to "Selection actions"). */
  ariaLabel?: string;
  className?: string;
}

/**
 * The one floating multi-selection pill, shared by the chapters list and
 * the voice mixer. It anchors above the last selected row, stays inside
 * the scroll container's visible area, follows scrolling, enters/exits
 * with the shared popover-scale motion, and closes on Escape.
 *
 * Flat design rule applies: border + elevated surface, no shadow.
 */
export function SelectionPill({
  open,
  count,
  actions,
  onClose,
  containerRef,
  anchorId,
  ariaLabel = "Selection actions",
  className,
}: SelectionPillProps) {
  const pillRef = useRef<HTMLDivElement | null>(null);
  const [mounted, setMounted] = useState(false);
  const [position, setPosition] = useState<{ top: number; left: number } | null>(null);
  // User-dragged position (via the pill's own grip). Reset whenever the
  // anchor changes or the pill is dismissed, so it re-anchors cleanly.
  const [customPos, setCustomPos] = useState<{ top: number; left: number } | null>(null);
  const pillDragRef = useRef<{
    pointerId: number;
    startClientX: number;
    startClientY: number;
    startTop: number;
    startLeft: number;
  } | null>(null);

  // Layout effects run before paint: resetting/measuring here means a
  // re-shown pill (e.g. after an item drag) is already at its anchored
  // position on the first painted frame - no jump from a stale spot.
  useLayoutEffect(() => {
    setCustomPos(null);
  }, [anchorId]);

  // Live mirror of `open` for the measure guard: while the pill is
  // hiding (exit animation), its position must freeze in place instead
  // of snapping to a re-measured spot.
  const openRef = useRef(open);
  openRef.current = open;

  useLayoutEffect(() => {
    // Fresh appearance starts anchored again (any dragged position from
    // a previous showing is forgotten).
    if (open) setCustomPos(null);
  }, [open]);

  // Exit animation: stay mounted briefly after `open` flips false.
  useEffect(() => {
    if (open) {
      setMounted(true);
      return;
    }
    const timer = window.setTimeout(() => setMounted(false), 190);
    return () => window.clearTimeout(timer);
  }, [open]);

  /** Clamp a pill position (container content coords) to the visible area. */
  const clampPosition = useCallback(
    (top: number, left: number, pillWidth: number, pillHeight: number) => {
      const container = containerRef.current;
      if (!container) return { top, left };
      const gap = 8;
      const viewTop = container.scrollTop + gap;
      const viewBottom = Math.max(
        viewTop,
        container.scrollTop + container.clientHeight - pillHeight - gap,
      );
      const viewLeft = container.scrollLeft + gap;
      const viewRight = Math.max(
        viewLeft,
        container.scrollLeft + container.clientWidth - pillWidth - gap,
      );
      return {
        top: Math.min(viewBottom, Math.max(viewTop, top)),
        left: Math.min(viewRight, Math.max(viewLeft, left)),
      };
    },
    [containerRef],
  );

  const measure = useCallback(() => {
    // Frozen while hiding: keep the last rendered position so the exit
    // animation fades in place instead of jumping to a re-measured spot.
    if (!openRef.current) return;
    const container = containerRef.current;
    const pill = pillRef.current;
    if (!container || !pill || anchorId === null) {
      setPosition(null);
      return;
    }
    if (customPos) {
      // User moved the pill by its grip: keep that spot (still clamped
      // to the visible area as the container scrolls/resizes).
      const rect = pill.getBoundingClientRect();
      setPosition(clampPosition(customPos.top, customPos.left, rect.width, rect.height));
      return;
    }
    const anchor = container.querySelector<HTMLElement>(
      `[data-selection-anchor="${CSS.escape(String(anchorId))}"]`,
    );
    if (!anchor) {
      setPosition(null);
      return;
    }
    const cRect = container.getBoundingClientRect();
    const aRect = anchor.getBoundingClientRect();
    const pillRect = pill.getBoundingClientRect();
    const gap = 8;
    const contentTop = aRect.top - cRect.top + container.scrollTop;
    const contentCenterX = aRect.left - cRect.left + container.scrollLeft + aRect.width / 2;
    setPosition(
      clampPosition(
        contentTop - pillRect.height - gap,
        contentCenterX - pillRect.width / 2,
        pillRect.width,
        pillRect.height,
      ),
    );
  }, [containerRef, anchorId, customPos, clampPosition]);

  // ---- Drag the pill itself by its grip (repositions only the pill) ----

  const handleGripPointerDown = (event: React.PointerEvent<HTMLButtonElement>) => {
    if (event.button !== undefined && event.button !== 0) return;
    const container = containerRef.current;
    const pill = pillRef.current;
    if (!container || !pill) return;
    const cRect = container.getBoundingClientRect();
    const pRect = pill.getBoundingClientRect();
    pillDragRef.current = {
      pointerId: event.pointerId,
      startClientX: event.clientX,
      startClientY: event.clientY,
      startTop: pRect.top - cRect.top + container.scrollTop,
      startLeft: pRect.left - cRect.left + container.scrollLeft,
    };
    try {
      event.currentTarget.setPointerCapture?.(event.pointerId);
    } catch {
      // Synthetic or already-released pointers: grip handlers still track.
    }
  };

  const handleGripPointerMove = (event: React.PointerEvent<HTMLButtonElement>) => {
    const drag = pillDragRef.current;
    const pill = pillRef.current;
    if (!drag || !pill || drag.pointerId !== event.pointerId) return;
    const rect = pill.getBoundingClientRect();
    const next = clampPosition(
      drag.startTop + (event.clientY - drag.startClientY),
      drag.startLeft + (event.clientX - drag.startClientX),
      rect.width,
      rect.height,
    );
    setCustomPos(next);
    setPosition(next);
  };

  const handleGripPointerUp = (event: React.PointerEvent<HTMLButtonElement>) => {
    if (pillDragRef.current?.pointerId === event.pointerId) {
      pillDragRef.current = null;
    }
  };

  // Re-measure on open/anchor change and whenever the container scrolls
  // or resizes, so the pill tracks its row. Layout effect: the corrected
  // position lands before paint, so re-showing never flashes a stale spot.
  useLayoutEffect(() => {
    if (!mounted) return;
    measure();
    const container = containerRef.current;
    if (!container) return;
    const frame = requestAnimationFrame(measure);
    container.addEventListener("scroll", measure, { passive: true });
    window.addEventListener("resize", measure);
    const observer = new ResizeObserver(measure);
    observer.observe(container);
    return () => {
      cancelAnimationFrame(frame);
      container.removeEventListener("scroll", measure);
      window.removeEventListener("resize", measure);
      observer.disconnect();
    };
  }, [mounted, measure, containerRef]);

  // Escape dismisses back to a single selection.
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // Capture phase at the document: stop the event here so the
      // surrounding Modal's Escape-to-close handler never fires. Escape
      // dismisses only the pill (back to a single selection).
      event.preventDefault();
      event.stopPropagation();
      onClose();
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [open, onClose]);

  if (!mounted) return null;

  const exiting = !open;
  return (
    <div
      ref={pillRef}
      role="toolbar"
      aria-label={ariaLabel}
      className={cn(
        "absolute z-20 flex h-[var(--control-height)] items-center gap-0.5 rounded-full border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-1.5",
        exiting ? "animate-selection-pill-out" : "animate-selection-pill-in",
        position === null && "invisible",
        className,
      )}
      style={
        position
          ? { top: position.top, left: position.left }
          : { top: 0, left: 0 }
      }
    >
      <button
        type="button"
        tabIndex={-1}
        onPointerDown={handleGripPointerDown}
        onPointerMove={handleGripPointerMove}
        onPointerUp={handleGripPointerUp}
        onPointerCancel={handleGripPointerUp}
        onClick={(e) => e.stopPropagation()}
        title="Drag to move this pill"
        aria-label="Drag to move selection pill"
        className="flex h-8 w-6 shrink-0 cursor-grab touch-none items-center justify-center rounded-full text-[var(--c-ink-3)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] active:cursor-grabbing ds-focus"
      >
        <GripVertical className="h-4 w-4" aria-hidden="true" />
      </button>
      <span className="h-4 w-px bg-[var(--c-border)]" aria-hidden="true" />
      <span className="px-1.5 text-xs font-medium whitespace-nowrap text-[var(--c-ink)]">
        {count} selected
      </span>
      <span className="h-4 w-px bg-[var(--c-border)]" aria-hidden="true" />
      {actions.map((action) => (
        <button
          key={action.id}
          type="button"
          disabled={action.disabled}
          onClick={action.onClick}
          aria-label={action.label}
          title={action.label}
          className={cn(
            "flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-full text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus disabled:cursor-not-allowed disabled:opacity-45",
            action.destructive && "hover:text-red-500",
          )}
        >
          {action.icon}
        </button>
      ))}
    </div>
  );
}

export interface DragCountPillProps {
  /** Viewport cursor/finger position the pill floats above. */
  x: number;
  y: number;
  count: number;
  singular: string;
  plural: string;
}

/**
 * Small count pill that follows the cursor/finger while dragging list
 * items (row grips and the selection pill's own grip). Rendered through
 * a portal to <body>: modal panels carry entrance transforms, which
 * would otherwise become the containing block for position:fixed and
 * offset the pill from the pointer.
 */
export function DragCountPill({ x, y, count, singular, plural }: DragCountPillProps) {
  if (count < 1) return null;
  return createPortal(
    <div
      aria-hidden="true"
      className="pointer-events-none fixed z-[90] flex h-[var(--control-height)] items-center rounded-full border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 text-xs font-medium whitespace-nowrap text-[var(--c-ink)]"
      style={{ left: x, top: y, transform: "translate(-50%, -150%)" }}
    >
      {count} {count === 1 ? singular : plural}
    </div>,
    document.body,
  );
}
