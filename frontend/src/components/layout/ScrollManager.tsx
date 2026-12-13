import { useEffect } from "react";
import { useLocation } from "react-router-dom";

/**
 * Reset the app shell's scroll container when the route changes.
 *
 * The shell scrolls `<main>` instead of the window, so a router navigation
 * otherwise keeps the previous page's scroll offset. Deep links such as
 * `/settings/audio` and route changes triggered from the Activity drawer both
 * land at the top of the new view.
 */
export function ScrollManager() {
  const location = useLocation();

  useEffect(() => {
    const main = document.querySelector<HTMLElement>("main");
    if (main) {
      main.scrollTop = 0;
      main.scrollLeft = 0;
      return;
    }
    window.scrollTo(0, 0);
  }, [location.pathname, location.search]);

  return null;
}
