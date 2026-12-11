/**
 * Shared multi-select logic for list surfaces (chapters, saved mixes).
 *
 * Both lists follow the same file-manager conventions, so the rules live
 * here once: plain click selects one, Shift+click selects the rendered
 * range from the anchor, Ctrl/Cmd+click toggles one item. Pure functions
 * only - callers own the state and pass the currently rendered id order.
 */

export interface SelectionClickModifiers {
  shiftKey?: boolean;
  ctrlKey?: boolean;
  metaKey?: boolean;
}

/** Rendered-order range between two ids, inclusive (either direction). */
export function rangeBetween<T>(renderedIds: readonly T[], a: T, b: T): T[] {
  const start = renderedIds.indexOf(a);
  const end = renderedIds.indexOf(b);
  if (start < 0 || end < 0) return [b];
  const [lo, hi] = start <= end ? [start, end] : [end, start];
  return renderedIds.slice(lo, hi + 1);
}

/** Toggle one id in a selection, keeping rendered order. */
export function toggleInSelection<T>(
  renderedIds: readonly T[],
  selected: readonly T[],
  id: T,
): T[] {
  const next = selected.includes(id)
    ? selected.filter((item) => item !== id)
    : [...selected, id];
  return renderedIds.filter((item) => next.includes(item));
}

export interface SelectionClickResult<T> {
  selected: T[];
  anchor: T | null;
}

/**
 * Selection after a click on `id`. Shift extends the range from the
 * anchor (anchor unchanged); Ctrl/Cmd toggles (anchor moves to `id`);
 * plain click selects only `id` (anchor moves to `id`).
 */
export function selectionOnClick<T>(
  renderedIds: readonly T[],
  selected: readonly T[],
  anchor: T | null,
  id: T,
  modifiers: SelectionClickModifiers,
): SelectionClickResult<T> {
  if (modifiers.shiftKey) {
    const from = anchor ?? id;
    return { selected: rangeBetween(renderedIds, from, id), anchor };
  }
  if (modifiers.ctrlKey || modifiers.metaKey) {
    return {
      selected: toggleInSelection(renderedIds, selected, id),
      anchor: id,
    };
  }
  return { selected: [id], anchor: id };
}

/**
 * Move the selected block one step in `orderedIds` (delta -1 up, +1 down).
 * Non-selected items keep their relative order; the block keeps its
 * internal order. Returns the new order (same array content at edges).
 */
export function moveSelectionInOrder<T>(
  orderedIds: readonly T[],
  selectedIds: readonly T[],
  delta: -1 | 1,
): T[] {
  const selected = new Set(selectedIds);
  const result = [...orderedIds];
  if (delta === 1) {
    for (let i = result.length - 2; i >= 0; i--) {
      if (selected.has(result[i]) && !selected.has(result[i + 1])) {
        [result[i], result[i + 1]] = [result[i + 1], result[i]];
      }
    }
  } else {
    for (let i = 1; i < result.length; i++) {
      if (selected.has(result[i]) && !selected.has(result[i - 1])) {
        [result[i], result[i - 1]] = [result[i - 1], result[i]];
      }
    }
  }
  return result;
}

/**
 * Move a block of ids to an insertion index of the original order.
 * `targetIndex` is where the block should land in the pre-move list
 * (0..length); the block keeps its internal order.
 */
export function moveBlockToIndex<T>(
  orderedIds: readonly T[],
  blockIds: readonly T[],
  targetIndex: number,
): T[] {
  const block = new Set(blockIds);
  const dragged = orderedIds.filter((id) => block.has(id));
  const rest = orderedIds.filter((id) => !block.has(id));
  const clamped = Math.max(0, Math.min(orderedIds.length, targetIndex));
  const beforeCount = orderedIds.slice(0, clamped).filter((id) => block.has(id)).length;
  const insertAt = clamped - beforeCount;
  return [...rest.slice(0, insertAt), ...dragged, ...rest.slice(insertAt)];
}

/**
 * Reconcile a session display order with a newly stored order.
 *
 * If the session order still matches the previously stored order (the
 * user has not reordered this session), adopt the new stored order,
 * keeping session-only items at their current indices. If the user has
 * reordered, their order wins unchanged.
 */
export function adoptStoredOrder<T>(
  sessionOrder: readonly T[],
  previousStoredOrder: readonly T[],
  nextStoredOrder: readonly T[],
): T[] {
  const prevStoredInSession = sessionOrder.filter((id) =>
    previousStoredOrder.includes(id),
  );
  const untouched =
    prevStoredInSession.length === previousStoredOrder.length &&
    prevStoredInSession.every((id, i) => id === previousStoredOrder[i]);
  if (!untouched) return [...sessionOrder];
  const next = [...nextStoredOrder];
  sessionOrder.forEach((id, idx) => {
    if (!nextStoredOrder.includes(id)) {
      next.splice(Math.min(idx, next.length), 0, id);
    }
  });
  return next;
}

/** The id `delta` steps from `current` in the rendered order (clamped). */
export function stepInList<T>(
  renderedIds: readonly T[],
  current: T,
  delta: -1 | 1,
): T | undefined {
  const idx = renderedIds.indexOf(current);
  if (idx < 0) return renderedIds[0];
  return renderedIds[Math.min(renderedIds.length - 1, Math.max(0, idx + delta))];
}
