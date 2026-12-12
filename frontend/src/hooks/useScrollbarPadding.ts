import { useCallback, useLayoutEffect, useState } from "react";

let cachedScrollbarWidth: number | null = null;

/**
 * Measure the width the platform scrollbar takes out of the content box.
 *
 * Classic scrollbars consume layout space; overlay scrollbars consume none.
 */
export function getScrollbarWidth(): number {
  if (cachedScrollbarWidth !== null) return cachedScrollbarWidth;
  if (typeof document === "undefined") return 0;

  const probe = document.createElement("div");
  probe.style.cssText =
    "position:absolute;top:-9999px;left:-9999px;width:100px;height:100px;overflow:scroll;";
  document.body.appendChild(probe);
  cachedScrollbarWidth = probe.offsetWidth - probe.clientWidth;
  probe.remove();
  return cachedScrollbarWidth;
}

/**
 * Keep the visual right padding of a scroll container equal to its other
 * edges. A classic scrollbar is laid out next to the padding box, so without
 * compensation the right gap becomes `padding + scrollbarWidth`.
 *
 * Uses a callback ref so listeners attach reliably even when the container
 * mounts conditionally after initial render (e.g. modals and drawers).
 * Pass `enabled={false}` for containers that never scroll themselves
 * (fill-layout modal bodies whose content owns the scrolling): no
 * gutter or padding compensation is applied at all.
 */
export function useScrollbarPadding<T extends HTMLElement>(basePadding: number, enabled = true) {
  const [node, setNode] = useState<T | null>(null);

  const ref = useCallback((el: T | null) => {
    setNode(el);
  }, []);

  const clear = useCallback(() => {
    if (!node) return;
    node.style.scrollbarGutter = "";
    node.style.paddingRight = "";
  }, [node]);

  const apply = useCallback(() => {
    if (!node) return;
    if (!enabled) {
      clear();
      return;
    }
    const scrollbarWidth = getScrollbarWidth();
    if (scrollbarWidth <= 0) return;

    node.style.scrollbarGutter = "stable";
    node.style.paddingRight = `${Math.max(0, basePadding - scrollbarWidth)}px`;
  }, [node, basePadding, enabled, clear]);

  const update = useCallback(() => {
    requestAnimationFrame(() => requestAnimationFrame(apply));
  }, [apply]);

  useLayoutEffect(() => {
    if (!node) return;
    if (!enabled) {
      clear();
      return;
    }

    apply();
    const frameId = requestAnimationFrame(() => {
      requestAnimationFrame(apply);
    });
    window.addEventListener("resize", apply);

    let ro: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(apply);
      ro.observe(node);
    }

    return () => {
      cancelAnimationFrame(frameId);
      window.removeEventListener("resize", apply);
      ro?.disconnect();
      clear();
    };
  }, [node, apply, enabled, clear]);

  return { ref, update };
}
