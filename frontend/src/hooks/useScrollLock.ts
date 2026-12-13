import { useEffect } from "react";

let lockCount = 0;
let previousBodyOverflow = "";
let previousBodyPaddingRight = "";
let previousMainOverflow = "";

/**
 * Freeze the app's scroll containers while an overlay is open.
 *
 * The app shell scrolls its `<main>` element, not `<body>`, so locking only
 * the body still lets the page move behind dialogs. This locks both and
 * preserves the original inline styles for every nested overlay, then restores
 * them when the last overlay closes.
 */
export function useScrollLock(active = true) {
  useEffect(() => {
    if (!active || typeof document === "undefined") return;
    const body = document.body;
    const main = document.querySelector<HTMLElement>("main");
    if (lockCount === 0) {
      previousBodyOverflow = body.style.overflow;
      previousBodyPaddingRight = body.style.paddingRight;
      previousMainOverflow = main?.style.overflow ?? "";
      const scrollbarGap = window.innerWidth - document.documentElement.clientWidth;
      body.style.overflow = "hidden";
      if (scrollbarGap > 0) {
        body.style.paddingRight = `${scrollbarGap}px`;
      }
      if (main) main.style.overflow = "hidden";
    }
    lockCount += 1;
    return () => {
      lockCount = Math.max(0, lockCount - 1);
      if (lockCount > 0) return;
      body.style.overflow = previousBodyOverflow;
      body.style.paddingRight = previousBodyPaddingRight;
      const currentMain = document.querySelector<HTMLElement>("main");
      if (currentMain) currentMain.style.overflow = previousMainOverflow;
    };
  }, [active]);
}
