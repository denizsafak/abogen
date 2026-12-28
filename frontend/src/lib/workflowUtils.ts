import type { BookFolderInfo } from "../api/types";
import type { StudioOptionsState } from "../components/studio/BookSettingsPanel";

export type BookWorkflowMode =
  | "read_live"
  | "convert_live"
  | "convert_save"
  | "save_library";

export type SaveDestination = "library" | "custom";

export type LibrarySortOption = "recent" | "title" | "author";

export interface NormalizedProgressSnapshot {
  position_seconds: number;
  duration_seconds: number;
  chapter_title: string;
  cue_index?: number | null;
  percent: number;
  completed: boolean;
  last_played_at: number;
}

/**
 * Convert an ISO timestamp string or numeric epoch seconds into epoch seconds.
 */
export function normalizeTimestampSeconds(raw?: string | number | null): number {
  if (typeof raw === "number") {
    return Number.isFinite(raw) ? raw : 0;
  }
  if (typeof raw === "string" && raw.trim()) {
    const parsed = Date.parse(raw);
    return Number.isFinite(parsed) ? parsed / 1000 : 0;
  }
  return 0;
}

function normalizeSnapshot(
  raw?: Partial<{
    position_seconds: number;
    duration_seconds: number;
    chapter_title: string;
    cue_index?: number | null;
    percent: number;
    completed: boolean;
    last_played_at: string | number | null;
  }> | null,
  fallbackDuration = 0,
): NormalizedProgressSnapshot | undefined {
  if (!raw) return undefined;
  return {
    position_seconds: Number(raw.position_seconds ?? 0),
    duration_seconds: Number(raw.duration_seconds ?? fallbackDuration ?? 0),
    chapter_title: raw.chapter_title ? String(raw.chapter_title) : "",
    cue_index: typeof raw.cue_index === "number" ? raw.cue_index : null,
    percent: Number(raw.percent ?? 0),
    completed: Boolean(raw.completed),
    last_played_at: normalizeTimestampSeconds(raw.last_played_at),
  };
}

/**
 * Choose whichever progress snapshot is fresher between disk sidecar metadata
 * and live player state (preferring live state on ties so recent navigation
 * back to Library immediately reflects the latest position).
 */
export function pickLatestProgress(
  sidecar?: Partial<{
    position_seconds: number;
    duration_seconds: number;
    chapter_title: string;
    cue_index?: number | null;
    percent: number;
    completed: boolean;
    last_played_at: string | number | null;
  }> | null,
  live?: Partial<{
    position_seconds: number;
    duration_seconds: number;
    chapter_title: string;
    cue_index?: number | null;
    percent: number;
    completed: boolean;
    last_played_at: string | number | null;
  }> | null,
  fallbackDuration = 0,
): NormalizedProgressSnapshot | undefined {
  const sc = normalizeSnapshot(sidecar, fallbackDuration);
  const lv = normalizeSnapshot(live, fallbackDuration);
  if (!sc) return lv;
  if (!lv) return sc;
  return lv.last_played_at >= sc.last_played_at ? lv : sc;
}

/**
 * Resolve a displayable 0..1 progress ratio for either an audiobook (seconds)
 * or a live-read source book (sentences / percent). Returns undefined when
 * unstarted or completed.
 */
export function resolveProgressRatio(
  progress?: Partial<NormalizedProgressSnapshot> | null,
  fallbackDuration = 0,
): number | undefined {
  if (!progress || progress.completed) return undefined;
  const pos = Number(progress.position_seconds ?? 0);
  const dur = Number(progress.duration_seconds ?? fallbackDuration ?? 0);
  const pct = Number(progress.percent ?? 0);
  let ratio = 0;
  if (dur > 0 && pos > 0) {
    ratio = pos / dur;
  } else if (pct > 0) {
    ratio = pct / 100;
  }
  if (!Number.isFinite(ratio) || ratio <= 0.001) return undefined;
  if (ratio >= 0.995) return undefined;
  return Math.min(0.99, Math.max(0.01, ratio));
}

/**
 * Normalize a filesystem path for cross-platform prefix comparison.
 */
function normalizePathForCompare(raw: string): string {
  const unified = raw.trim().replace(/\\/g, "/").replace(/\/+$/, "");
  return /^[a-zA-Z]:\//.test(unified) ? unified.toLowerCase() : unified;
}

/**
 * Return true when `sourcePath` lives inside one of the linked Library folders.
 */
export function isBookInsideFolders(
  sourcePath: string | null | undefined,
  folders: readonly Pick<BookFolderInfo, "path">[],
): boolean {
  if (!sourcePath || folders.length === 0) return false;
  const candidate = normalizePathForCompare(sourcePath);
  if (!candidate) return false;
  return folders.some((folder) => {
    const root = normalizePathForCompare(folder.path);
    if (!root) return false;
    return candidate === root || candidate.startsWith(`${root}/`);
  });
}

/**
 * Resolve draft commit overrides so "Save in Library" targets the selected
 * Library folder without overriding custom export settings when "custom" is chosen.
 */
export function resolveCommitOverrides(
  options: StudioOptionsState,
  destination: SaveDestination,
  selectedLibraryFolder?: string | null,
): Record<string, unknown> {
  const cleanLibFolder = (selectedLibraryFolder || "").trim();
  if (destination === "library" && cleanLibFolder) {
    return {
      ...options,
      save_mode: "choose_output_folder",
      output_folder: cleanLibFolder,
    };
  }
  return {
    ...options,
    output_folder:
      options.save_mode === "choose_output_folder" && options.output_folder
        ? options.output_folder
        : null,
  };
}

/**
 * Sort any array of library-like items without mutating the input array.
 */
export function sortLibraryBooks<
  T extends {
    title: string;
    author?: string;
    createdAt?: number;
    modified_at?: number;
  },
>(items: readonly T[], sortBy: LibrarySortOption): T[] {
  const copy = [...items];
  const collator = new Intl.Collator(undefined, { sensitivity: "base", numeric: true });
  if (sortBy === "title") {
    return copy.sort((a, b) => collator.compare(a.title || "", b.title || ""));
  }
  if (sortBy === "author") {
    return copy.sort((a, b) => {
      const byAuthor = collator.compare(a.author || "", b.author || "");
      return byAuthor !== 0 ? byAuthor : collator.compare(a.title || "", b.title || "");
    });
  }
  return copy.sort(
    (a, b) =>
      Number(b.createdAt ?? b.modified_at ?? 0) -
      Number(a.createdAt ?? a.modified_at ?? 0),
  );
}

/**
 * Return the active reader route for a BookPlayer track, or null when unreadable.
 */
export function readerRouteForActiveBook(activeBook: {
  listenSessionId?: string;
  jobId?: string;
  audioPath?: string;
  readable?: boolean;
} | null): string | null {
  if (!activeBook) return null;
  if (activeBook.listenSessionId) {
    return `/listen/${encodeURIComponent(activeBook.listenSessionId)}`;
  }
  if (activeBook.jobId) {
    return `/books/${encodeURIComponent(activeBook.jobId)}/reader`;
  }
  if (activeBook.audioPath && activeBook.readable) {
    return `/library/reader?path=${encodeURIComponent(activeBook.audioPath)}`;
  }
  return null;
}
