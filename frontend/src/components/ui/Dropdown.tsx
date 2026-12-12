import React, { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown, MoreHorizontal, MoreVertical } from "lucide-react";
import { clsx } from "clsx";
import { twMerge } from "tailwind-merge";
import { usePresence } from "../../hooks/usePresence";

/** Local class-name helper (kept here to avoid a circular import with primitives). */
function cn(...inputs: Parameters<typeof clsx>) {
  return twMerge(clsx(inputs));
}

/** One action shown by the shared {@link ActionMenu}. */
export interface ActionMenuItem {
  id: string;
  label: string;
  /** Optional leading icon node. */
  icon?: React.ReactNode;
  onSelect: () => void;
  disabled?: boolean;
  /** Destructive actions (delete/discard) render in the danger tone. */
  destructive?: boolean;
}

export interface ActionMenuProps {
  items: ActionMenuItem[];
  /** Accessible name for the three-dot trigger button. */
  ariaLabel: string;
  /** Tooltip for the trigger button; defaults to the accessible name. */
  title?: string;
  /**
   * Trigger dots orientation: `"vertical"` (default, for list rows) or
   * `"horizontal"` (for toolbar/header overflow next to a close button).
   */
  orientation?: "vertical" | "horizontal";
  disabled?: boolean;
  /** Controlled open state; omit for uncontrolled (internal) state. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** Classes for the root wrapper around the trigger. */
  className?: string;
  /** Classes for the trigger button; size defaults to the icon control token. */
  triggerClassName?: string;
  menuClassName?: string;
}

interface ActionMenuPosition {
  left: number;
  top: number;
  width: number;
  maxHeight: number;
  placement: "below" | "above";
  scrollable: boolean;
}

/**
 * Measure where an action menu should sit: its right edge aligned with
 * the trigger's right edge (triggers live at the right edge of rows and
 * headers), fully below the trigger when it fits there, fully above it
 * when it does not (or on whichever side has more room when neither fits
 * completely, with internal scrolling). Width fits the widest item,
 * capped to the viewport.
 */
function measureActionMenu(
  trigger: HTMLElement,
  items: ActionMenuItem[],
): ActionMenuPosition {
  const rect = trigger.getBoundingClientRect();
  const viewportWidth = window.innerWidth;
  const viewportHeight = window.innerHeight;

  const widestItem = items.reduce((widest, item) => {
    const iconAllowance = item.icon ? 28 : 0;
    return Math.max(widest, measureLabelWidth(item.label) + iconAllowance);
  }, 0);
  const desiredWidth = Math.max(rect.width, 176, widestItem + 44);
  const width = Math.min(desiredWidth, viewportWidth - VIEWPORT_MARGIN * 2);
  const left = Math.max(
    VIEWPORT_MARGIN,
    Math.min(rect.right - width, viewportWidth - width - VIEWPORT_MARGIN),
  );

  const contentHeight = MENU_PADDING * 2 + Math.max(items.length, 1) * OPTION_ROW_HEIGHT;
  const desiredHeight = Math.min(
    contentHeight,
    MENU_MAX_HEIGHT,
    viewportHeight - VIEWPORT_MARGIN * 2,
  );

  const GAP = 6;
  const spaceBelow = viewportHeight - rect.bottom - VIEWPORT_MARGIN - GAP;
  const spaceAbove = rect.top - VIEWPORT_MARGIN - GAP;

  let placement: "below" | "above";
  let maxHeight = desiredHeight;
  let top: number;
  if (desiredHeight <= spaceBelow) {
    placement = "below";
    top = rect.bottom + GAP;
  } else if (desiredHeight <= spaceAbove) {
    placement = "above";
    top = rect.top - GAP - desiredHeight;
  } else if (spaceBelow >= spaceAbove) {
    placement = "below";
    maxHeight = Math.max(Math.min(spaceBelow, desiredHeight), 80);
    top = rect.bottom + GAP;
  } else {
    placement = "above";
    maxHeight = Math.max(Math.min(spaceAbove, desiredHeight), 80);
    top = rect.top - GAP - maxHeight;
  }
  top = Math.max(
    VIEWPORT_MARGIN,
    Math.min(top, Math.max(VIEWPORT_MARGIN, viewportHeight - VIEWPORT_MARGIN - maxHeight)),
  );

  return {
    left,
    top,
    width,
    maxHeight,
    placement,
    scrollable: contentHeight > maxHeight + 1,
  };
}

/** One option shown by the shared {@link Dropdown}. */
export interface DropdownOption {
  value: string;
  label: React.ReactNode;
  disabled?: boolean;
  /** Optional leading node (for example a language flag icon). */
  icon?: React.ReactNode;
}

export interface DropdownProps {
  value: string;
  onValueChange: (value: string) => void;
  options: DropdownOption[];
  disabled?: boolean;
  placeholder?: string;
  /** Accessible name for the trigger button. */
  ariaLabel?: string;
  id?: string;
  className?: string;
  /** Classes for the trigger button; width/height come from the control tokens. */
  triggerClassName?: string;
  menuClassName?: string;
}

interface MenuPosition {
  left: number;
  top: number;
  width: number;
  maxHeight: number;
  placement: "below" | "above";
  /** Scroll offset that centers the anchored (selected) row in the menu. */
  scrollTop: number;
  triggerTop: number;
  /** True only when the option list actually overflows the menu height. */
  scrollable: boolean;
}

const MENU_MAX_HEIGHT = 288;
const MENU_MAX_WIDTH = 560;
const VIEWPORT_MARGIN = 8;
const MENU_PADDING = 6;
const OPTION_ROW_HEIGHT = 36;

let textMeasurer: CanvasRenderingContext2D | null = null;

/** Approximate rendered width of an option label, for native-style sizing. */
function measureLabelWidth(label: React.ReactNode): number {
  if (typeof label !== "string") return 0;
  if (!textMeasurer && typeof document !== "undefined") {
    textMeasurer = document.createElement("canvas").getContext("2d");
  }
  if (!textMeasurer) return 0;
  textMeasurer.font = "400 13px Inter, system-ui, sans-serif";
  return textMeasurer.measureText(label).width;
}

/**
 * Measure where the menu should sit: fully below the trigger when it
 * fits there, fully above it when it does not (or on whichever side has
 * more room when neither fits completely, with internal scrolling).
 * The selected row is scrolled into view. Width fits the widest option
 * (at least the trigger width), capped to the viewport.
 */
function measureMenu(
  trigger: HTMLElement,
  options: DropdownOption[],
  anchorIndex: number,
): MenuPosition {
  const rect = trigger.getBoundingClientRect();
  const viewportWidth = window.innerWidth;
  const viewportHeight = window.innerHeight;

  const widestOption = options.reduce((widest, opt) => {
    const iconAllowance = opt.icon ? 30 : 0;
    return Math.max(widest, measureLabelWidth(opt.label) + iconAllowance);
  }, 0);
  const desiredWidth = Math.max(rect.width, widestOption + 20 + MENU_PADDING * 2 + 24);
  const width = Math.min(
    desiredWidth,
    Math.max(MENU_MAX_WIDTH, rect.width),
    viewportWidth - VIEWPORT_MARGIN * 2,
  );
  const left = Math.max(
    VIEWPORT_MARGIN,
    Math.min(rect.left, viewportWidth - width - VIEWPORT_MARGIN),
  );

  const contentHeight = MENU_PADDING * 2 + Math.max(options.length, 1) * OPTION_ROW_HEIGHT;
  const desiredHeight = Math.min(
    contentHeight,
    MENU_MAX_HEIGHT,
    viewportHeight - VIEWPORT_MARGIN * 2,
  );

  const GAP = 6;
  const spaceBelow = viewportHeight - rect.bottom - VIEWPORT_MARGIN - GAP;
  const spaceAbove = rect.top - VIEWPORT_MARGIN - GAP;

  let placement: "below" | "above";
  let maxHeight = desiredHeight;
  let top: number;
  if (desiredHeight <= spaceBelow) {
    placement = "below";
    top = rect.bottom + GAP;
  } else if (desiredHeight <= spaceAbove) {
    placement = "above";
    top = rect.top - GAP - desiredHeight;
  } else if (spaceBelow >= spaceAbove) {
    // Neither side fits everything: use the roomier side and scroll.
    placement = "below";
    maxHeight = Math.max(Math.min(spaceBelow, desiredHeight), 80);
    top = rect.bottom + GAP;
  } else {
    placement = "above";
    maxHeight = Math.max(Math.min(spaceAbove, desiredHeight), 80);
    top = rect.top - GAP - maxHeight;
  }
  top = Math.max(
    VIEWPORT_MARGIN,
    Math.min(top, Math.max(VIEWPORT_MARGIN, viewportHeight - VIEWPORT_MARGIN - maxHeight)),
  );

  // Center the selected row in the (scrollable) menu when it is not
  // already fully visible at scrollTop 0.
  const anchoredRowTop = MENU_PADDING + Math.max(anchorIndex, 0) * OPTION_ROW_HEIGHT;
  const scrollTop =
    anchorIndex >= 0
      ? Math.max(
          0,
          Math.min(
            anchoredRowTop + OPTION_ROW_HEIGHT / 2 - maxHeight / 2,
            Math.max(0, contentHeight - maxHeight),
          ),
        )
      : 0;

  return {
    left,
    top,
    width,
    maxHeight,
    placement,
    scrollTop,
    triggerTop: rect.top,
    scrollable: contentHeight > maxHeight + 1,
  };
}

/**
 * The one dropdown used across the app (Task B4).
 *
 * Rendered in a portal so pop-ups and panels never clip it, it stays inside
 * the window, scrolls when the list is long, closes on outside click and
 * Escape, and supports full keyboard navigation: arrows, Home/End,
 * Enter/Space to select, Escape to close, Tab to leave, and type-to-search.
 * Open/close animation uses the shared duration/easing tokens.
 */
export function Dropdown({
  value,
  onValueChange,
  options,
  disabled,
  placeholder = "Select...",
  ariaLabel,
  id,
  className,
  triggerClassName,
  menuClassName,
}: DropdownProps) {
  const reactId = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const triggerId = id ?? `dropdown-${reactId}`;
  const menuId = `${triggerId}-menu`;

  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const [open, setOpen] = useState(false);
  const [highlighted, setHighlighted] = useState(-1);
  const [position, setPosition] = useState<MenuPosition | null>(null);
  const anchorRef = useRef(-1);
  const lastTriggerTopRef = useRef<string | null>(null);
  const typeaheadRef = useRef<{ text: string; timer: number | null }>({ text: "", timer: null });

  const { mounted, closing } = usePresence(open, 120);

  const selectedIndex = useMemo(
    () => options.findIndex((opt) => opt.value === value),
    [options, value],
  );
  const selected = selectedIndex >= 0 ? options[selectedIndex] : undefined;

  const firstEnabled = useCallback(
    () => options.findIndex((opt) => !opt.disabled),
    [options],
  );
  const lastEnabled = useCallback(() => {
    for (let i = options.length - 1; i >= 0; i -= 1) {
      if (!options[i].disabled) return i;
    }
    return -1;
  }, [options]);

  const moveHighlight = useCallback(
    (from: number, delta: 1 | -1) => {
      if (options.length === 0) return -1;
      let next = from;
      for (let count = 0; count < options.length; count += 1) {
        next = (next + delta + options.length) % options.length;
        if (!options[next].disabled) return next;
      }
      return from;
    },
    [options],
  );

  const openMenu = useCallback(
    (highlightIndex?: number) => {
      if (disabled) return;
      const highlight = highlightIndex ?? (selectedIndex >= 0 ? selectedIndex : firstEnabled());
      anchorRef.current = selectedIndex >= 0 ? selectedIndex : highlight;
      lastTriggerTopRef.current = null;
      const trigger = triggerRef.current;
      if (trigger) setPosition(measureMenu(trigger, options, anchorRef.current));
      setHighlighted(highlight);
      setOpen(true);
    },
    [disabled, options, selectedIndex, firstEnabled],
  );

  const closeMenu = useCallback((returnFocus = false) => {
    setOpen(false);
    if (returnFocus) triggerRef.current?.focus();
  }, []);

  const selectIndex = useCallback(
    (index: number) => {
      const opt = options[index];
      if (!opt || opt.disabled) return;
      onValueChange(opt.value);
      closeMenu(true);
    },
    [options, onValueChange, closeMenu],
  );

  // Keep the menu anchored while open. A rAF loop watches the trigger
  // rect and re-measures only when it actually moved - this covers
  // CSS-transform entrance animations on hosting panels (modal/drawer),
  // which fire no scroll/resize events. Scroll/resize listeners handle
  // the common cases immediately; the loop stops when the menu closes.
  useLayoutEffect(() => {
    if (!open) return;
    let raf = 0;
    let lastRectKey = "";
    const update = (force = false) => {
      const trigger = triggerRef.current;
      if (!trigger) return;
      const rect = trigger.getBoundingClientRect();
      const rectKey = `${rect.top}:${rect.left}:${rect.width}:${rect.height}`;
      if (force || rectKey !== lastRectKey) {
        lastRectKey = rectKey;
        setPosition(measureMenu(trigger, options, anchorRef.current));
      }
    };
    update(true);
    const loop = () => {
      update();
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    const onScrollOrResize = () => update(true);
    window.addEventListener("resize", onScrollOrResize);
    window.addEventListener("scroll", onScrollOrResize, true);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", onScrollOrResize);
      window.removeEventListener("scroll", onScrollOrResize, true);
    };
  }, [open, options]);

  // Scroll the list so the anchored (selected) row is centered in view,
  // re-applying only when the trigger itself moved (not on menu scrolling).
  useEffect(() => {
    if (!open || !mounted || !position) return;
    const positionKey = `${position.triggerTop}:${position.maxHeight}`;
    if (lastTriggerTopRef.current === positionKey) return;
    lastTriggerTopRef.current = positionKey;
    if (menuRef.current) menuRef.current.scrollTop = position.scrollTop;
  }, [open, mounted, position]);

  // Outside click and Escape close the menu without closing hosting modals.
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent | TouchEvent) => {
      const target = event.target as Node;
      if (rootRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        event.preventDefault();
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("touchstart", onPointerDown);
    window.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("touchstart", onPointerDown);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [open]);

  // Move keyboard focus into the listbox while it is open so arrows, Enter
  // and type-to-search work without tabbing through every option.
  useEffect(() => {
    if (open && mounted) menuRef.current?.focus({ preventScroll: true });
  }, [open, mounted]);

  // Keep the highlighted option in view while navigating.
  useEffect(() => {
    if (!open || highlighted < 0) return;
    menuRef.current
      ?.querySelector(`[data-dropdown-index="${highlighted}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [open, highlighted]);

  const onTriggerKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    if (disabled) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!open) {
        openMenu(event.key === "ArrowUp" ? lastEnabled() : undefined);
      } else {
        setHighlighted((prev) => moveHighlight(prev, event.key === "ArrowDown" ? 1 : -1));
      }
    } else if (event.key === "Home" && open) {
      event.preventDefault();
      setHighlighted(firstEnabled());
    } else if (event.key === "End" && open) {
      event.preventDefault();
      setHighlighted(lastEnabled());
    }
  };

  const onMenuKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setHighlighted((prev) => moveHighlight(prev, 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setHighlighted((prev) => moveHighlight(prev, -1));
    } else if (event.key === "Home") {
      event.preventDefault();
      setHighlighted(firstEnabled());
    } else if (event.key === "End") {
      event.preventDefault();
      setHighlighted(lastEnabled());
    } else if (event.key === "PageDown") {
      event.preventDefault();
      setHighlighted((prev) => {
        let next = prev;
        for (let i = 0; i < 8; i += 1) next = moveHighlight(next, 1);
        return next;
      });
    } else if (event.key === "PageUp") {
      event.preventDefault();
      setHighlighted((prev) => {
        let next = prev;
        for (let i = 0; i < 8; i += 1) next = moveHighlight(next, -1);
        return next;
      });
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (highlighted >= 0) selectIndex(highlighted);
    } else if (event.key === "Tab") {
      setOpen(false);
    } else if (event.key.length === 1) {
      // Type-to-search: jump to the next option starting with what was typed.
      const state = typeaheadRef.current;
      state.text = (state.text + event.key).toLowerCase();
      if (state.timer) window.clearTimeout(state.timer);
      state.timer = window.setTimeout(() => {
        state.text = "";
        state.timer = null;
      }, 500);
      const query = state.text;
      const order = options.map((_, i) => i);
      order.sort((a, b) => {
        const rank = (i: number) => ((i - highlighted - 1 + options.length) % options.length + options.length) % options.length;
        return rank(a) - rank(b);
      });
      const match = order.find((i) => {
        if (options[i].disabled) return false;
        const label = typeof options[i].label === "string" ? options[i].label : String(options[i].value);
        return label.toLowerCase().startsWith(query);
      });
      if (match !== undefined) setHighlighted(match);
    }
  };

  const highlightedId = highlighted >= 0 ? `${menuId}-option-${highlighted}` : undefined;

  return (
    <div ref={rootRef} className={cn("relative", className)}>
      <button
        ref={triggerRef}
        id={triggerId}
        type="button"
        disabled={disabled}
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={mounted ? menuId : undefined}
        aria-activedescendant={open ? highlightedId : undefined}
        onClick={() => (open ? closeMenu() : openMenu())}
        onKeyDown={onTriggerKeyDown}
        className={cn(
          "flex h-[var(--control-height)] w-full cursor-pointer items-center justify-between gap-2 rounded-md border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/60 px-3 text-left text-[13.5px] text-[var(--c-ink)] transition-colors hover:border-[var(--c-ink-3)] focus-visible:border-[var(--c-focus-border)] focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-45",
          triggerClassName,
        )}
      >
        <span className="flex min-w-0 items-center gap-2">
          {selected?.icon}
          <span className={cn("truncate", !selected && "text-[var(--c-ink-3)]")}>
            {selected ? selected.label : placeholder}
          </span>
        </span>
        <ChevronDown
          className={cn(
            "h-3.5 w-3.5 shrink-0 text-[var(--c-ink-3)] transition-transform duration-[var(--duration-fast)] ease-[var(--ease-out)]",
            open && "rotate-180",
          )}
          aria-hidden="true"
        />
      </button>

      {mounted &&
        position &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={menuRef}
            id={menuId}
            role="listbox"
            aria-labelledby={triggerId}
            aria-activedescendant={highlightedId}
            tabIndex={-1}
            onKeyDown={onMenuKeyDown}
            // The menu is portalled; keep keyboard focus in it while open so
            // arrow keys work without extra tab stops on every option.
            onMouseDown={(event) => event.preventDefault()}
            className={cn(
              "corner-outer-md corner-gap-15 fixed z-[120] overflow-x-hidden rounded-md border border-[var(--c-border-strong)] bg-[var(--c-surface)] p-1.5 outline-none focus:outline-none",
              closing ? "animate-dropdown-out pointer-events-none" : "animate-dropdown-in",
              menuClassName,
            )}
            style={{
              left: position.left,
              top: position.top,
              width: position.width,
              maxHeight: position.maxHeight,
              // Scrollbar only when the list actually overflows; a
              // permanently scrollable menu shows a stray scrollbar
              // track on platforms with classic scrollbars.
              overflowY: position.scrollable ? "auto" : "hidden",
              transformOrigin: position.placement === "above" ? "bottom center" : "top center",
            }}
          >
            {options.length === 0 ? (
              <div className="px-2.5 py-2 text-xs text-[var(--c-ink-3)]">No options</div>
            ) : (
              options.map((opt, index) => {
                const isSelected = opt.value === value;
                const isHighlighted = index === highlighted;
                return (
                  <button
                    key={`${opt.value}-${index}`}
                    id={`${menuId}-option-${index}`}
                    type="button"
                    role="option"
                    aria-selected={isSelected}
                    aria-disabled={opt.disabled || undefined}
                    data-dropdown-index={index}
                    disabled={opt.disabled}
                    onMouseEnter={() => {
                      if (!opt.disabled) setHighlighted(index);
                    }}
                    onClick={() => selectIndex(index)}
                    className={cn(
                      "flex w-full items-center justify-between gap-2 rounded-concentric px-2.5 py-2 text-left text-[13px] transition-colors",
                      opt.disabled
                        ? "cursor-not-allowed text-[var(--c-ink-3)] opacity-50"
                        : "cursor-pointer",
                      isSelected
                        ? "bg-[var(--c-active)] font-medium text-[var(--c-ink)]"
                        : "text-[var(--c-ink)]",
                      isHighlighted && !opt.disabled && !isSelected && "bg-[var(--c-hover)]",
                      isHighlighted && isSelected && "bg-[var(--c-active)]",
                    )}
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      {opt.icon}
                      <span className="truncate">{opt.label}</span>
                    </span>
                    {isSelected && <Check className="h-3.5 w-3.5 shrink-0 text-[var(--c-ink-2)]" aria-hidden="true" />}
                  </button>
                );
              })
            )}
          </div>,
          document.body,
        )}
    </div>
  );
}

/**
 * The three-dot action menu: the imperative-action sibling of
 * {@link Dropdown}. `Dropdown` is a single-choice select (a selected
 * value with a checkmark), which does not fit menus of actions such as
 * Export/Rename/Delete, so this component shares its portal rendering,
 * viewport-safe placement, outside-click/Escape handling, keyboard
 * navigation and entrance/exit motion, but renders a `menu` of items
 * behind a three-dot trigger instead. The menu aligns its right
 * edge with the trigger, so triggers at a row or header's right edge
 * open inward. Open state is internal unless controlled via
 * `open`/`onOpenChange` (for callers that must react to the menu being
 * open, such as keeping a hover-revealed trigger visible).
 */
export function ActionMenu({
  items,
  ariaLabel,
  title,
  orientation = "vertical",
  disabled,
  open: openProp,
  onOpenChange,
  className,
  triggerClassName,
  menuClassName,
}: ActionMenuProps) {
  const reactId = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const triggerId = `action-menu-${reactId}`;
  const menuId = `${triggerId}-menu`;

  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const [internalOpen, setInternalOpen] = useState(false);
  const open = openProp ?? internalOpen;
  const [highlighted, setHighlighted] = useState(-1);
  const [position, setPosition] = useState<ActionMenuPosition | null>(null);

  const { mounted, closing } = usePresence(open, 120);

  const setOpen = useCallback(
    (next: boolean) => {
      if (openProp === undefined) setInternalOpen(next);
      onOpenChange?.(next);
    },
    [openProp, onOpenChange],
  );

  const firstEnabled = useCallback(
    () => items.findIndex((item) => !item.disabled),
    [items],
  );
  const lastEnabled = useCallback(() => {
    for (let i = items.length - 1; i >= 0; i -= 1) {
      if (!items[i].disabled) return i;
    }
    return -1;
  }, [items]);

  const moveHighlight = useCallback(
    (from: number, delta: 1 | -1) => {
      if (items.length === 0) return -1;
      let next = from;
      for (let count = 0; count < items.length; count += 1) {
        next = (next + delta + items.length) % items.length;
        if (!items[next].disabled) return next;
      }
      return from;
    },
    [items],
  );

  // No item is highlighted on open: unlike the select Dropdown there is
  // no selected value to anchor on, so the first highlight comes only
  // from hovering an item or navigating with the arrow keys. Callers
  // opening from ArrowDown/ArrowUp on the trigger pass that first/last
  // item explicitly.
  const openMenu = useCallback(
    (highlightIndex = -1) => {
      if (disabled) return;
      const trigger = triggerRef.current;
      if (trigger) setPosition(measureActionMenu(trigger, items));
      setHighlighted(highlightIndex);
      setOpen(true);
    },
    [disabled, items, setOpen],
  );

  const closeMenu = useCallback(
    (returnFocus = false) => {
      setOpen(false);
      if (returnFocus) triggerRef.current?.focus();
    },
    [setOpen],
  );

  const selectIndex = useCallback(
    (index: number) => {
      const item = items[index];
      if (!item || item.disabled) return;
      // Return focus to the trigger first, so a dialog opened by the
      // action returns focus here when it closes.
      closeMenu(true);
      item.onSelect();
    },
    [items, closeMenu],
  );

  // Keep the menu anchored while open (scrolling list, modal entrance
  // transform); mirrors the Dropdown re-measure loop.
  useLayoutEffect(() => {
    if (!open) return;
    let raf = 0;
    let lastRectKey = "";
    const update = (force = false) => {
      const trigger = triggerRef.current;
      if (!trigger) return;
      const rect = trigger.getBoundingClientRect();
      const rectKey = `${rect.top}:${rect.left}:${rect.width}:${rect.height}:${rect.right}`;
      if (force || rectKey !== lastRectKey) {
        lastRectKey = rectKey;
        setPosition(measureActionMenu(trigger, items));
      }
    };
    update(true);
    const loop = () => {
      update();
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    const onScrollOrResize = () => update(true);
    window.addEventListener("resize", onScrollOrResize);
    window.addEventListener("scroll", onScrollOrResize, true);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", onScrollOrResize);
      window.removeEventListener("scroll", onScrollOrResize, true);
    };
  }, [open, items]);

  // Outside click and Escape close the menu without closing hosting modals.
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent | TouchEvent) => {
      const target = event.target as Node;
      if (rootRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        event.preventDefault();
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("touchstart", onPointerDown);
    window.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("touchstart", onPointerDown);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [open, setOpen]);

  // Move keyboard focus into the menu while it is open so arrows and
  // Enter work without tabbing through every item.
  useEffect(() => {
    if (open && mounted) menuRef.current?.focus({ preventScroll: true });
  }, [open, mounted]);

  // Keep the highlighted item in view while navigating.
  useEffect(() => {
    if (!open || highlighted < 0) return;
    menuRef.current
      ?.querySelector(`[data-action-menu-index="${highlighted}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [open, highlighted]);

  const onTriggerKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    if (disabled) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!open) {
        openMenu(event.key === "ArrowUp" ? lastEnabled() : firstEnabled());
      } else {
        setHighlighted((prev) => moveHighlight(prev, event.key === "ArrowDown" ? 1 : -1));
      }
    }
  };

  const onMenuKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setHighlighted((prev) => moveHighlight(prev, 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setHighlighted((prev) => moveHighlight(prev, -1));
    } else if (event.key === "Home") {
      event.preventDefault();
      setHighlighted(firstEnabled());
    } else if (event.key === "End") {
      event.preventDefault();
      setHighlighted(lastEnabled());
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (highlighted >= 0) selectIndex(highlighted);
    } else if (event.key === "Tab") {
      setOpen(false);
    }
  };

  const highlightedId = highlighted >= 0 ? `${menuId}-item-${highlighted}` : undefined;

  return (
    <div ref={rootRef} className={cn("relative shrink-0", className)}>
      <button
        ref={triggerRef}
        id={triggerId}
        type="button"
        disabled={disabled}
        aria-label={ariaLabel}
        title={title ?? ariaLabel}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={mounted ? menuId : undefined}
        onClick={(event) => {
          // Rows treat button clicks as their own; never select the row.
          event.stopPropagation();
          if (open) closeMenu();
          else openMenu();
        }}
        onKeyDown={onTriggerKeyDown}
        className={cn(
          "flex h-[var(--control-height-icon)] w-[var(--control-height-icon)] cursor-pointer items-center justify-center rounded-md text-[var(--c-ink-3)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus disabled:cursor-not-allowed disabled:opacity-45",
          triggerClassName,
        )}
      >
        {orientation === "horizontal" ? (
          <MoreHorizontal className="h-4 w-4" aria-hidden="true" />
        ) : (
          <MoreVertical className="h-4 w-4" aria-hidden="true" />
        )}
      </button>

      {mounted &&
        position &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={menuRef}
            id={menuId}
            role="menu"
            aria-labelledby={triggerId}
            aria-activedescendant={highlightedId}
            tabIndex={-1}
            onKeyDown={onMenuKeyDown}
            // The menu is portalled; keep keyboard focus in it while open so
            // arrow keys work without extra tab stops on every item.
            onMouseDown={(event) => event.preventDefault()}
            className={cn(
              "corner-outer-md corner-gap-15 fixed z-[120] overflow-x-hidden rounded-md border border-[var(--c-border-strong)] bg-[var(--c-surface)] p-1.5 outline-none focus:outline-none",
              closing ? "animate-dropdown-out pointer-events-none" : "animate-dropdown-in",
              menuClassName,
            )}
            style={{
              left: position.left,
              top: position.top,
              width: position.width,
              maxHeight: position.maxHeight,
              overflowY: position.scrollable ? "auto" : "hidden",
              transformOrigin: position.placement === "above" ? "bottom center" : "top center",
            }}
          >
            {items.length === 0 ? (
              <div className="px-2.5 py-2 text-xs text-[var(--c-ink-3)]">No actions</div>
            ) : (
              items.map((item, index) => {
                const isHighlighted = index === highlighted;
                return (
                  <button
                    key={item.id}
                    id={`${menuId}-item-${index}`}
                    type="button"
                    role="menuitem"
                    aria-disabled={item.disabled || undefined}
                    data-action-menu-index={index}
                    disabled={item.disabled}
                    onMouseEnter={() => {
                      if (!item.disabled) setHighlighted(index);
                    }}
                    onClick={(event) => {
                      // Portalled clicks bubble through the React tree to
                      // hosting rows; keep the selection to this action.
                      event.stopPropagation();
                      selectIndex(index);
                    }}
                    className={cn(
                      "flex w-full items-center gap-2 rounded-concentric px-2.5 py-2 text-left text-[13px] transition-colors",
                      item.disabled
                        ? "cursor-not-allowed text-[var(--c-ink-3)] opacity-50"
                        : "cursor-pointer text-[var(--c-ink)]",
                      isHighlighted && !item.disabled && "bg-[var(--c-hover)]",
                      item.destructive &&
                        !item.disabled &&
                        "text-red-600 hover:bg-red-500/10 dark:text-red-400",
                    )}
                  >
                    {item.icon}
                    <span className="truncate">{item.label}</span>
                  </button>
                );
              })
            )}
          </div>,
          document.body,
        )}
    </div>
  );
}
