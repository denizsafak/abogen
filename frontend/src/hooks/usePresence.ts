import { useEffect, useRef, useState } from "react";
import { prefersReducedMotion } from "../lib/motion";

/** Lifecycle phase of a presence-driven surface (modal, drawer, dropdown). */
export type PresencePhase = "closed" | "open" | "closing";

/**
 * Mount/unmount presence for menus, drawers and modals, driven by CSS
 * keyframe animations instead of JS-driven transitions.
 *
 * The previous implementation rendered the surface with hidden classes and
 * flipped them to visible classes on a double `requestAnimationFrame`.
 * That made the entrance fragile: a surface mounted already-open, or
 * reopened quickly, could skip the transition entirely (its starting
 * styles never committed a frame), and exit animations competed with the
 * fill mode of the entrance keyframes.
 *
 * This version keeps three phases instead. On open the phase becomes
 * `"open"` immediately, so the mount-time `*-in` keyframe animation always
 * plays - on first open, on mount-with-`open=true`, and on quick reopen.
 * On close the phase becomes `"closing"` (the `*-out` animation plays)
 * and the surface unmounts only after the exit duration elapses.
 * Reopening during `"closing"` cancels the unmount timer and switches the
 * animation name back to `*-in`, restarting it cleanly. Under
 * reduced-motion the exit is immediate.
 *
 * `durationMs` is the exit-animation length and must match the CSS token
 * for the surface's `*-out` animation (see `lib/motion.ts`).
 */
export function usePresence(open: boolean, durationMs = 120) {
  const [phase, setPhase] = useState<PresencePhase>(open ? "open" : "closed");
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    if (open) {
      setPhase("open");
      return;
    }
    setPhase((prev) => (prev === "closed" ? prev : "closing"));
    const exitMs = prefersReducedMotion() ? 0 : durationMs;
    if (exitMs <= 0) {
      setPhase("closed");
      return;
    }
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null;
      setPhase("closed");
    }, exitMs);
    return () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
  }, [open, durationMs]);

  return {
    mounted: phase !== "closed",
    visible: phase === "open",
    closing: phase === "closing",
    phase,
  };
}
