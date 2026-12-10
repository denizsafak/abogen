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
 * Sorted, de-duplicated chapter indices in the inclusive range between
 * two indices (the Shift+click / Shift+Arrow selection range).
 */
export function rangeIndices(from: number, to: number): number[] {
  const lo = Math.min(from, to);
  const hi = Math.max(from, to);
  return Array.from({ length: hi - lo + 1 }, (_, i) => lo + i);
}

/**
 * Move a block of chapters (by original indices) so it lands at
 * `insertIndex` in original coordinates: the block is inserted before
 * the chapter that originally sat at `insertIndex` (`chapters.length`
 * appends at the end). Relative order inside the block and of the
 * remaining chapters is preserved, edited text and enabled flags ride
 * along untouched, and `order` is re-indexed.
 */
export function moveChaptersBlock(
  chapters: ChapterEntry[],
  blockIndices: number[],
  insertIndex: number,
): ChapterEntry[] {
  const block = Array.from(new Set(blockIndices))
    .filter((i) => i >= 0 && i < chapters.length)
    .sort((a, b) => a - b);
  if (block.length === 0 || block.length === chapters.length) return chapters;
  const blockSet = new Set(block);
  const rest = chapters.filter((_, i) => !blockSet.has(i));
  // Convert original coordinates to post-removal coordinates: every
  // block chapter originally before the insertion point shifts it left.
  const before = block.filter((i) => i < insertIndex).length;
  const at = Math.max(0, Math.min(rest.length, insertIndex - before));
  const moved = [...rest.slice(0, at), ...block.map((i) => chapters[i]), ...rest.slice(at)];
  if (moved.every((ch, i) => ch === chapters[i])) return chapters;
  return moved.map((ch, idx) => (ch.order === idx ? ch : { ...ch, order: idx }));
}

/**
 * Remap chapter indices (selection/focus/anchor) after a reorder by
 * matching chapters on their stable `id` (falling back to object
 * identity for chapters without one). Indices that no longer resolve
 * are dropped; a focus index that cannot be remapped clamps into range.
 */
export function remapIndicesAfterReorder(
  before: ChapterEntry[],
  after: ChapterEntry[],
  indices: number[],
): number[] {
  const byId = new Map<string, number>();
  after.forEach((ch, idx) => {
    if (ch.id && !byId.has(ch.id)) byId.set(ch.id, idx);
  });
  const out: number[] = [];
  for (const idx of indices) {
    const ch = before[idx];
    if (!ch) continue;
    let next = ch.id ? byId.get(ch.id) : undefined;
    if (next === undefined) next = after.indexOf(ch);
    if (next !== undefined && next >= 0 && !out.includes(next)) out.push(next);
  }
  return out.sort((a, b) => a - b);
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
