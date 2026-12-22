import type { BookFolderInfo } from "../api/types";
import type { StudioOptionsState } from "../components/studio/BookSettingsPanel";
import { STRINGS } from "../i18n/strings.ts";

export type BookWorkflowMode =
  | "read_live"
  | "convert_live"
  | "convert_save"
  | "save_library";

export type SaveDestination = "library" | "custom";

export type LibrarySortOption = "recent" | "title" | "author";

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
 * Map the active workflow mode and submission state to the single primary CTA label.
 */
export function workflowPrimaryCta(
  mode: BookWorkflowMode,
  submitting: "listen" | "live" | "queue" | "library" | null,
): { label: string; busy: boolean } {
  switch (mode) {
    case "read_live":
      return {
        label: submitting === "listen" ? "Opening..." : STRINGS.studio.ctaReadLive,
        busy: submitting === "listen",
      };
    case "convert_live":
      return {
        label: submitting === "live" ? "Starting..." : STRINGS.studio.ctaConvertLive,
        busy: submitting === "live",
      };
    case "convert_save":
      return {
        label: submitting === "queue" ? "Queueing..." : STRINGS.studio.ctaConvertSave,
        busy: submitting === "queue",
      };
    case "save_library":
      return {
        label: submitting === "library" ? "Saving..." : STRINGS.studio.ctaSaveLibrary,
        busy: submitting === "library",
      };
  }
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
 * Parse a `?mode=` query param into a valid BookWorkflowMode when supported.
 */
export function parseWorkflowModeParam(raw: string | null): BookWorkflowMode | null {
  if (
    raw === "read_live" ||
    raw === "convert_live" ||
    raw === "convert_save" ||
    raw === "save_library"
  ) {
    return raw;
  }
  return null;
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
