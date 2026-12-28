import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { useSettings } from "./settings";

export type ThemeMode = "system" | "light" | "dark";

interface ThemeContextValue {
  theme: ThemeMode;
  resolvedTheme: "light" | "dark";
  setTheme: (next: ThemeMode) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

function getSystemDark(): boolean {
  if (typeof window === "undefined" || !window.matchMedia) return false;
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}

function normalizeThemeMode(value: unknown): ThemeMode {
  if (value === "light" || value === "dark" || value === "system") return value;
  return "system";
}

/** localStorage key mirroring the server theme for pre-paint application. */
const THEME_STORAGE_KEY = "abogen.theme";

function readStoredThemeMode(): ThemeMode {
  try {
    return normalizeThemeMode(window.localStorage.getItem(THEME_STORAGE_KEY));
  } catch {
    return "system";
  }
}

/**
 * Applies the shared `theme` setting to the document. The setting itself
 * lives in the shared settings store (`useSettings`): this provider only
 * resolves the stored mode against the OS preference and toggles the
 * `dark` class. `setTheme` writes through the store like every other
 * setting (silently, because the sidebar/cmd palette toggle already gives
 * immediate visual feedback); the Settings page control writes the same
 * key with a notification, and both stay in sync through the one cache.
 *
 * Must be used inside `SettingsProvider`.
 */
export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const { values, setValue } = useSettings();
  const [theme, setThemeState] = useState<ThemeMode>(() => readStoredThemeMode());
  const [systemDark, setSystemDark] = useState<boolean>(getSystemDark);

  useEffect(() => {
    const serverTheme = values.theme;
    if (serverTheme !== undefined) {
      setThemeState(normalizeThemeMode(serverTheme));
    }
  }, [values.theme]);

  useEffect(() => {
    if (!window.matchMedia) return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => setSystemDark(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const resolvedTheme: "light" | "dark" =
    theme === "system" ? (systemDark ? "dark" : "light") : theme;

  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle("dark", resolvedTheme === "dark");
  }, [resolvedTheme]);

  useEffect(() => {
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // Storage unavailable; the server setting still applies after load.
    }
  }, [theme]);

  const setTheme = useCallback(
    (next: ThemeMode) => {
      setThemeState(next);
      void setValue("theme", next, { notify: false });
    },
    [setValue],
  );

  const value = useMemo(
    () => ({ theme, resolvedTheme, setTheme }),
    [theme, resolvedTheme, setTheme],
  );

  return (
    <ThemeContext.Provider value={value}>
      {children}
    </ThemeContext.Provider>
  );
}

/**
 * Access current theme mode, resolved light/dark appearance, and setter.
 */
export function useTheme(): ThemeContextValue {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error("useTheme must be used inside ThemeProvider");
  return ctx;
}
