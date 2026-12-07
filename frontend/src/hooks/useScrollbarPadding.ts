import { useCallback, useLayoutEffect, useRef } from "react";

let cachedScrollbarWidth: number | null = null;

/**
 * Measure the width the platform scrollbar takes out of the content box.
 *
 * Classic scrollbars consume layout space (typically 11px here); overlay
 * scrollbars (macOS, some touch devices) consume none.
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
 * `scrollbar-gutter: stable` reserves the gutter even when the content fits,
 * which prevents the padding (and layout) from shifting when the scrollbar
 * appears or disappears.
 *
 * Call `update()` again once the container's content has mounted, and on
 * resize, because whether it scrolls can change after the first layout pass.
 */
export function useScrollbarPadding<T extends HTMLElement>(basePadding: number) {
  const ref = useRef<T | null>(null);

  const apply = useCallback(() => {
    const el = ref.current;
    if (!el) return;

    const scrollbarWidth = getScrollbarWidth();
    if (scrollbarWidth <= 0) return;

    el.style.scrollbarGutter = "stable";
    el.style.paddingRight = `${Math.max(0, basePadding - scrollbarWidth)}px`;
  }, [basePadding]);

  /** Re-measure after the container's content has mounted. */
  const update = useCallback(() => {
    requestAnimationFrame(() => requestAnimationFrame(apply));
  }, [apply]);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;

    apply();
    // Popup content mounts (and can start scrolling) right after this layout
    // pass, so check again once the frame has been painted.
    const frameId = requestAnimationFrame(() => {
      requestAnimationFrame(apply);
    });
    window.addEventListener("resize", apply);

    return () => {
      cancelAnimationFrame(frameId);
      window.removeEventListener("resize", apply);
      el.style.scrollbarGutter = "";
      el.style.paddingRight = "";
    };
  }, [apply]);

  return { ref, update };
}