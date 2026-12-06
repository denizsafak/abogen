import type { ChapterEntry } from "../../api/types";

/**
 * Count words in a chapter text block.
 */
export function countWords(text: string): number {
  const trimmed = (text || "").trim();
  if (!trimmed) return 0;
  return trimmed.split(/\s+/).length;
}

/**
 * Estimate spoken audio duration in seconds from character count and playback speed.
 */
export function estimateDurationSeconds(characters: number, speed = 1.0): number {
  if (!characters || characters <= 0) return 0;
  const safeSpeed = Math.max(0.5, speed || 1.0);
  return Math.round(characters / (15.0 * safeSpeed));
}

/**
 * Format duration in seconds into a concise human string (`~1h 12m` or `~4m`).
 */
export function formatEstimatedDuration(seconds: number): string {
  if (seconds <= 0) return "0m";
  if (seconds < 60) return `${seconds}s`;
  const totalMins = Math.max(1, Math.round(seconds / 60));
  const hrs = Math.floor(totalMins / 60);
  const mins = totalMins % 60;
  if (hrs > 0) return `${hrs}h ${mins}m`;
  return `${mins}m`;
}

/**
 * Move a chapter up or down in the list and re-index `order`.
 */
export function reorderChapters(
  chapters: ChapterEntry[],
  fromIndex: number,
  toIndex: number
): ChapterEntry[] {
  if (
    fromIndex < 0 ||
    toIndex < 0 ||
    fromIndex >= chapters.length ||
    toIndex >= chapters.length ||
    fromIndex === toIndex
  ) {
    return chapters;
  }
  const copy = chapters.slice();
  const [moved] = copy.splice(fromIndex, 1);
  copy.splice(toIndex, 0, moved);
  return copy.map((ch, idx) => ({ ...ch, order: idx }));
}

/**
 * Set chapter enabled flags via mode: "all" | "none" | "invert".
 */
export function bulkToggleChapters(
  chapters: ChapterEntry[],
  mode: "all" | "none" | "invert"
): ChapterEntry[] {
  return chapters.map((ch) => ({
    ...ch,
    enabled: mode === "all" ? true : mode === "none" ? false : !ch.enabled,
  }));
}

/**
 * Check whether an option differs from the user's saved default setting.
 */
export function isOptionCustomized(
  currentValue: unknown,
  defaultValue: unknown
): boolean {
  if (currentValue === undefined) return false;
  if (defaultValue === undefined) return currentValue !== "" && currentValue !== null;
  return String(currentValue) !== String(defaultValue);
}
