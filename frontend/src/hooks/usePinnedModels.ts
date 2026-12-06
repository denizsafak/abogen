import { useCallback, useEffect, useState } from "react";

const STORAGE_KEY = "abogen.pinnedModels";

function loadPinned(): string[] {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return ["kokoro::kokoro-82m"];
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      return parsed.filter((x): x is string => typeof x === "string");
    }
  } catch {
    // ignore
  }
  return ["kokoro::kokoro-82m"];
}

/** Persist pinned provider::model pairs across ModelPicker instances. */
export function usePinnedModels() {
  const [pinned, setPinned] = useState<string[]>(loadPinned);

  useEffect(() => {
    const onSync = () => setPinned(loadPinned());
    window.addEventListener("abogen:pinned-models", onSync);
    return () => window.removeEventListener("abogen:pinned-models", onSync);
  }, []);

  const togglePin = useCallback((key: string) => {
    setPinned((prev) => {
      const next = prev.includes(key) ? prev.filter((item) => item !== key) : [...prev, key];
      try {
        window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
        window.dispatchEvent(new Event("abogen:pinned-models"));
      } catch {
        // ignore
      }
      return next;
    });
  }, []);

  return { pinned, togglePin };
}
