/**
 * Shared motion tokens (single source of truth for animation timing).
 *
 * These mirror the CSS custom properties in `styles/globals.css`
 * (`--duration-fast`, `--duration-normal`, `--duration-slow`, `--ease-out`,
 * `--ease-in-out`). CSS keyframe animations use the tokens directly; the
 * JavaScript copies here exist only where a timer must match a CSS exit
 * animation (presence unmount delays, toast dismissal). Keep both in sync:
 * changing a value here without changing the token (or vice versa) makes
 * elements unmount mid-animation or linger after it.
 */
export const MOTION = {
  /** Hover/focus micro-transitions, dropdown and toast exits. */
  fast: 120,
  /** Popovers, drawers, toasts, page fade-ins. */
  normal: 180,
  /** Modals and panels entering. */
  slow: 220,
} as const;

/** Exit-animation length for `Modal` (matches `--duration-fast`). */
export const MODAL_EXIT_MS = MOTION.fast;

/** True when the user asked the OS/browser for reduced motion. */
export function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}
