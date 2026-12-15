import { useEffect, useLayoutEffect } from "react";
import { useLocation } from "react-router-dom";
import { activateScrollKey } from "../../lib/scrollMemory";

/**
 * Keep each route and inner tab's scroll position across navigation.
 *
 * The shell scrolls `<main>` instead of the window, so the router would
 * otherwise reuse the previous offset for every page. Scroll offsets are
 * saved and restored per route key in sessionStorage (see
 * `lib/scrollMemory.ts`), while History API's native window restoration is
 * disabled so the browser cannot fight the custom scroll container.
 */
export function ScrollManager() {
  const location = useLocation();

  useEffect(() => {
    if (typeof window === "undefined" || !("scrollRestoration" in window.history)) {
      return;
    }
    const previous = window.history.scrollRestoration;
    window.history.scrollRestoration = "manual";
    return () => {
      window.history.scrollRestoration = previous;
    };
  }, []);

  useLayoutEffect(() => {
    activateScrollKey(`${location.pathname}${location.search}`);
  }, [location.pathname, location.search]);

  return null;
}
