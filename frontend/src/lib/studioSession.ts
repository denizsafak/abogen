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
 * Never persists book text or metadata to disk or localStorage.
 */
export function getStudioSession(): StudioSessionState {
  return sessionState;
}

/** Update the in-memory New view session state. */
export function updateStudioSession(patch: Partial<StudioSessionState>): void {
  Object.assign(sessionState, patch);
}

/** Clear only the active staged draft from the in-memory New view session. */
export function clearStudioDraft(): void {
  sessionState.stagedDraft = null;
}
