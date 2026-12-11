import type { DraftDTO } from "../api/types";
import type { StudioOptionsState } from "../components/studio/BookSettingsPanel";

export type StudioIntakeTab = "upload" | "calibre" | "paste";

export interface StudioSessionState {
  intakeTab: StudioIntakeTab;
  stagedDraft: DraftDTO | null;
  pasteTitle: string;
  pasteText: string;
  options: StudioOptionsState | null;
  /** Global defaults the saved options were last reconciled against, so
   * untouched fields can follow default changes made on other pages
   * while this page was unmounted. */
  optionsBase: StudioOptionsState | null;
  optionsCustomized: boolean;
  calibreQuery: string;
  calibreHref: string | undefined;
}

const sessionState: StudioSessionState = {
  intakeTab: "upload",
  stagedDraft: null,
  pasteTitle: "",
  pasteText: "",
  options: null,
  optionsBase: null,
  optionsCustomized: false,
  calibreQuery: "",
  calibreHref: undefined,
};

/**
 * Return the in-memory New view session cache so navigating across tabs never
 * clears staged books, pasted text, or per-book settings during a session.
 * Book text and staged drafts are never persisted. The per-book options
 * (voice/provider/model and other setting choices, no book content) are
 * the one exception: they survive a full page refresh via localStorage
 * so a chosen narrator voice is not lost on reload.
 */
export function getStudioSession(): StudioSessionState {
  return sessionState;
}

const PERSISTED_OPTIONS_KEY = "abogen.studioOptions.v1";

function loadPersistedOptions(): Pick<
  StudioSessionState,
  "options" | "optionsBase"
> | null {
  try {
    const raw = localStorage.getItem(PERSISTED_OPTIONS_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as {
      options?: Partial<StudioOptionsState>;
      optionsBase?: Partial<StudioOptionsState> | null;
    };
    const opts = parsed?.options;
    if (!opts || typeof opts !== "object") return null;
    if (typeof opts.tts_provider !== "string" || typeof opts.voice !== "string") {
      return null;
    }
    return {
      options: opts as StudioOptionsState,
      optionsBase: (parsed.optionsBase ?? null) as StudioOptionsState | null,
    };
  } catch {
    return null;
  }
}

function persistOptions(): void {
  try {
    localStorage.setItem(
      PERSISTED_OPTIONS_KEY,
      JSON.stringify({
        options: sessionState.options,
        optionsBase: sessionState.optionsBase,
      }),
    );
  } catch {
    // Storage full/blocked (private mode): fall back to memory-only.
  }
}

// Seed from a previous browser session, if any (options only).
const persistedOptions = loadPersistedOptions();
if (persistedOptions) {
  sessionState.options = persistedOptions.options;
  sessionState.optionsBase = persistedOptions.optionsBase;
}

/** Update the in-memory New view session state. */
export function updateStudioSession(patch: Partial<StudioSessionState>): void {
  Object.assign(sessionState, patch);
  if ("options" in patch || "optionsBase" in patch) {
    persistOptions();
  }
}

/** Clear only the active staged draft from the in-memory New view session. */
export function clearStudioDraft(): void {
  sessionState.stagedDraft = null;
}
