/**
 * Session-scoped view state for the Voices catalog page.
 *
 * The Voices page unmounts its catalog when the user switches inner tabs or
 * navigates to another workspace. Keeping the expanded/collapsed model groups
 * and the one-time first-visit reveal flag here lets the catalog restore the
 * user's exact layout when they come back, while still auto-revealing the
 * selected voice on the very first visit.
 *
 * Only booleans keyed by provider id are stored in sessionStorage, so the
 * state survives in-app navigation and reloads in this tab but never carries
 * over into another browser session.
 */

const STORAGE_KEY = "abogen.voicesCatalogState.v1";

export interface VoicesCatalogViewState {
  /** True after the first page visit has expanded and scrolled to the selection. */
  initialized: boolean;
  /** User-controlled expanded state for each provider group. */
  expanded: Record<string, boolean>;
}

interface StoredPayload {
  initialized?: unknown;
  expanded?: unknown;
}

let cached: VoicesCatalogViewState | null = null;

function sanitizeExpanded(raw: unknown): Record<string, boolean> {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
  const next: Record<string, boolean> = {};
  for (const [providerId, value] of Object.entries(raw as Record<string, unknown>)) {
    if (providerId.trim() && typeof value === "boolean") {
      next[providerId] = value;
    }
  }
  return next;
}

function cloneState(state: VoicesCatalogViewState): VoicesCatalogViewState {
  return {
    initialized: state.initialized,
    expanded: { ...state.expanded },
  };
}

function browserStorage(): Storage | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

/** Read the saved Voices catalog view state (empty state on first visit). */
export function loadVoicesCatalogViewState(): VoicesCatalogViewState {
  if (cached) return cloneState(cached);
  const storage = browserStorage();
  if (storage) {
    try {
      const raw = storage.getItem(STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw) as StoredPayload;
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          cached = {
            initialized: Boolean(parsed.initialized),
            expanded: sanitizeExpanded(parsed.expanded),
          };
          return cloneState(cached);
        }
      }
    } catch {
      // Corrupt JSON or blocked storage: start fresh in memory.
    }
  }
  cached = { initialized: false, expanded: {} };
  return cloneState(cached);
}

/** Persist the Voices catalog view state for the current browser session. */
export function saveVoicesCatalogViewState(
  state: VoicesCatalogViewState,
): VoicesCatalogViewState {
  cached = {
    initialized: Boolean(state.initialized),
    expanded: sanitizeExpanded(state.expanded),
  };
  const storage = browserStorage();
  if (storage) {
    try {
      storage.setItem(STORAGE_KEY, JSON.stringify(cached));
    } catch {
      // Quota or privacy mode: keep the in-memory copy for this session.
    }
  }
  return cloneState(cached);
}
