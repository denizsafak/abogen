import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Check,
  GripVertical,
  Search,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import { api, type ChapterEntry } from "../../api/client";
import { STRINGS } from "../../i18n/strings";
import { selectionOnClick } from "../../lib/listSelection";
import {
  Alert,
  Button,
  Checkbox,
  Input,
  ListRow,
  DragCountPill,
  Modal,
  SelectionPill,
  ModalFooter,
  Textarea,
  UnderlineTabs,
  cn,
  useDialog,
} from "../ui";
import {
  bulkToggleChapters,
  countWords,
  estimateDurationSeconds,
  formatEstimatedDuration,
  moveChaptersBlock,
  rangeIndices,
  remapIndicesAfterReorder,
} from "./chapterUtils";

/**
 * Props for {@link ChapterEditorModal}.
 *
 * This pop-up is only for selecting chapters and editing chapter texts. It
 * deliberately receives no provider/voice information and renders no voice
 * controls: opening or using it must never start (or even reference) a TTS
 * engine. The "Spoken Preview" tab shows cleaned *text* fetched from the
 * draft preview endpoint, which performs text normalization only.
 */
export interface ChapterEditorModalProps {
  open: boolean;
  draftId: string;
  initialChapters: ChapterEntry[];
  /** Playback speed used only for the on-screen duration estimate. */
  speed: number;
  onClose: () => void;
  onConfirm: (chapters: ChapterEntry[]) => Promise<void> | void;
}

/** Drag activation distance (px) before a handle press becomes a drag. */
const DRAG_THRESHOLD_PX = 5;
/** Edge distance (px) from a scroll container where auto-scroll kicks in. */
const DRAG_SCROLL_EDGE_PX = 56;
/** Max auto-scroll speed (px per frame) while dragging near an edge. */
const DRAG_SCROLL_MAX_PX = 18;
/** Two clicks within this window on one row count as a double click. */
const DOUBLE_CLICK_MS = 350;

/** Pointer-drag session tracked in a ref (DOM-driven, no re-render storm). */
interface ChapterDragSession {
  pointerId: number;
  startX: number;
  startY: number;
  lastClientY: number;
  /** Full-array indices of the dragged block, sorted. */
  block: number[];
  active: boolean;
  cancelled: boolean;
  /** Full-array insertion index (original coordinates), or null. */
  dropIndex: number | null;
}

/**
 * Split-pane chapter selection and text editor.
 *
 * Left pane: filterable chapter checklist. Two independent concepts live
 * on each row, and the UI keeps them visibly apart:
 * - *Checked* (the checkbox) means "included in the audiobook".
 * - *Selected* (the shared list-row active fill, plus a bulk-action bar)
 *   means "highlighted for actions" - check/uncheck/move apply to the
 *   whole selection. The chapter being edited is also the focus row
 *   (bold title, `aria-current`) inside that selection.
 *
 * Selection follows file-manager conventions: click selects one,
 * Shift+click selects the range from the anchor, Ctrl/Cmd+click toggles
 * one; Arrow keys move, Shift+Arrow extends, Ctrl/Cmd+A selects all,
 * Alt+Arrow reorders by keyboard. Rows also reorder by dragging only
 * their grip handle (mouse and touch), and a plain double click/double
 * tap toggles the checked state. On mobile the list flows with the modal
 * body instead of scrolling inside its own box, and the text boxes are
 * taller.
 *
 * Right pane: title field, word/duration stats, and the text editor
 * with a read-only "Spoken Preview" (cleaned text) tab. Both boxes stay
 * mounted and toggle visibility, so switching tabs never remounts (and
 * never flashes) mid-swap; cleaned text is cached per chapter + text.
 */
export function ChapterEditorModal({
  open,
  draftId,
  initialChapters,
  speed,
  onClose,
  onConfirm,
}: ChapterEditorModalProps) {
  const [chapters, setChapters] = useState<ChapterEntry[]>(initialChapters);
  /** Chapter shown in the editor (the "focus" row). */
  const [focusIdx, setFocusIdx] = useState(0);
  /** Bulk-action selection: full-array indices highlighted for actions. */
  const [selectedSet, setSelectedSet] = useState<number[]>([0]);
  /** Anchor chapter for Shift range selection. */
  const [anchorIdx, setAnchorIdx] = useState<number | null>(0);
  const [search, setSearch] = useState("");
  const [textViewMode, setTextViewMode] = useState<"source" | "processed">("source");
  const [processedEntry, setProcessedEntry] = useState<{ key: string; text: string } | null>(
    null,
  );
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewRetry, setPreviewRetry] = useState(0);
  const { confirm } = useDialog();
  /** Screen-reader announcements for selection and reorder outcomes. */
  const [announcement, setAnnouncement] = useState("");
  /** Drop indicator position while dragging: top offset inside the list. */
  const [dropLineTop, setDropLineTop] = useState<number | null>(null);
  const [draggedBlock, setDraggedBlock] = useState<number[]>([]);
  const [dragCountPos, setDragCountPos] = useState<{ x: number; y: number; count: number } | null>(null);

  const listRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<ChapterDragSession | null>(null);
  const dragFrameRef = useRef<number | null>(null);
  const suppressNextClickRef = useRef(false);
  const lastTapRef = useRef<{ idx: number; time: number } | null>(null);
  /** Last double-click toggle, so the manual and native paths never both fire. */
  const lastToggleRef = useRef<{ idx: number; time: number } | null>(null);
  /** Cleaned spoken text per chapter+text, so tab switches are instant. */
  const processedCacheRef = useRef(new Map<string, string>());

  // Fresh editor state every time the pop-up opens.
  useEffect(() => {
    if (!open) return;
    setChapters(initialChapters);
    setFocusIdx(0);
    setSelectedSet(initialChapters.length > 0 ? [0] : []);
    setAnchorIdx(0);
    setSearch("");
    setTextViewMode("source");
    setProcessedEntry(null);
    setSaveError(null);
    setPreviewError(null);
    setPreviewLoading(false);
    setAnnouncement("");
    setDropLineTop(null);
    setDraggedBlock([]);
    dragRef.current = null;
    processedCacheRef.current.clear();
    lastTapRef.current = null;
  }, [open, initialChapters]);

  const activeChapter = chapters[focusIdx] ?? chapters[0];

  // "Spoken Preview" is a cleaned-text inspection only. The endpoint runs
  // text normalization (pronunciation rules + number/currency expansion);
  // it synthesizes no audio and loads no TTS pipeline. Results are cached
  // by chapter + text, and while a fetch is in flight the box simply keeps
  // showing the previous/source text - no loading placeholder flash.
  const previewCacheKey = activeChapter
    ? `${focusIdx}:${activeChapter.text}`
    : "";
  useEffect(() => {
    if (!open || textViewMode !== "processed" || !activeChapter) return;
    const cached = processedCacheRef.current.get(previewCacheKey);
    if (cached !== undefined) {
      setPreviewError(null);
      setPreviewLoading(false);
      setProcessedEntry({ key: previewCacheKey, text: cached });
      return;
    }
    let cancelled = false;
    setPreviewError(null);
    setPreviewLoading(true);
    api
      .previewProcessedChapters(draftId, {
        chapter_index: focusIdx,
        text: activeChapter.text,
      })
      .then((res) => {
        if (cancelled) return;
        const cleaned = res.chapters[0]?.processed_text ?? activeChapter.text;
        processedCacheRef.current.set(previewCacheKey, cleaned);
        setProcessedEntry({ key: previewCacheKey, text: cleaned });
        setPreviewError(null);
        setPreviewLoading(false);
      })
      .catch(() => {
        if (cancelled) return;
        setPreviewError(
          "Could not load the cleaned spoken preview. Showing the original chapter text.",
        );
        setPreviewLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [
    open,
    textViewMode,
    draftId,
    activeChapter,
    focusIdx,
    previewCacheKey,
    previewRetry,
  ]);

  const filteredRows = useMemo(() => {
    const q = search.trim().toLowerCase();
    return chapters
      .map((ch, idx) => ({ ch, idx }))
      .filter(({ ch }) => (!q ? true : ch.title.toLowerCase().includes(q)));
  }, [chapters, search]);

  const enabledCount = chapters.filter((c) => c.enabled).length;
  const totalSelectedChars = chapters
    .filter((c) => c.enabled)
    .reduce((acc, c) => acc + (c.characters || c.text.length), 0);
  const totalEstimatedSec = estimateDurationSeconds(totalSelectedChars, speed);
  const selectedCount = selectedSet.length;

  const isDirty = useMemo(
    () => JSON.stringify(chapters) !== JSON.stringify(initialChapters),
    [chapters, initialChapters],
  );

  const handleConfirm = async () => {
    if (saving) return;
    setSaving(true);
    setSaveError(null);
    try {
      await onConfirm(chapters);
      onClose();
    } catch (err) {
      setSaveError(
        err instanceof Error ? err.message : "Could not save chapter changes.",
      );
    } finally {
      setSaving(false);
    }
  };

  const requestClose = async () => {
    if (saving) return;
    if (isDirty) {
      const discard = await confirm({
        title: "Discard chapter changes?",
        description:
          "Your changes to chapter titles, text, order, or selection will be lost.",
        confirmLabel: "Discard changes",
        cancelLabel: "Keep editing",
        destructive: true,
      });
      if (!discard) return;
    }
    onClose();
  };

  const announce = (message: string) => setAnnouncement(message);

  const toggleEnabled = (idx: number) => {
    setChapters((prev) =>
      prev.map((item, i) => (i === idx ? { ...item, enabled: !item.enabled } : item)),
    );
  };

  const setEnabledFor = (indices: number[], enabled: boolean) => {
    const targets = new Set(indices);
    setChapters((prev) =>
      prev.map((item, i) => (targets.has(i) ? { ...item, enabled } : item)),
    );
  };

  /**
   * File-manager mouse/touch selection on a row. Plain click selects one
   * chapter (and a fast second plain click on the same row toggles its
   * checked state - double click/double tap); Shift+click selects the
   * range from the anchor; Ctrl/Cmd+click toggles one chapter.
   */
  const handleRowClick = (event: React.MouseEvent, idx: number) => {
    if (suppressNextClickRef.current) {
      suppressNextClickRef.current = false;
      return;
    }
    if (event.shiftKey || event.ctrlKey || event.metaKey) {
      const allIds = chapters.map((_, i) => i);
      const result = selectionOnClick(allIds, selectedSet, anchorIdx, idx, event);
      setSelectedSet(result.selected);
      if (result.anchor !== null) setAnchorIdx(result.anchor);
      setFocusIdx(idx);
      lastTapRef.current = null;
      return;
    }
    const now = Date.now();
    const last = lastTapRef.current;
    setFocusIdx(idx);
    setSelectedSet([idx]);
    setAnchorIdx(idx);
    if (last && last.idx === idx && now - last.time <= DOUBLE_CLICK_MS) {
      lastTapRef.current = null;
      lastToggleRef.current = { idx, time: now };
      toggleEnabled(idx);
      announce(
        `${chapters[idx]?.title || `Chapter ${idx + 1}`} ${chapters[idx]?.enabled ? "excluded from" : "included in"} the audiobook`,
      );
    } else {
      lastTapRef.current = { idx, time: now };
    }
  };

  /** Native double click (mouse) toggles the checked state on the row body. */
  const handleRowDoubleClick = (event: React.MouseEvent, idx: number) => {
    if (event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) return;
    // The checkbox and the drag handle have their own semantics; a double
    // click starting there must not also toggle via the row.
    const target = event.target as HTMLElement;
    if (target.closest("input") || target.closest("[data-chapter-grip]")) return;
    event.preventDefault();
    // The manual double-tap path in handleRowClick handles fast double
    // clicks (and touch double taps, where dblclick may never fire). If
    // it already toggled, do not toggle a second time here.
    const lastToggle = lastToggleRef.current;
    if (lastToggle && lastToggle.idx === idx && Date.now() - lastToggle.time <= 600) return;
    lastToggleRef.current = { idx, time: Date.now() };
    toggleEnabled(idx);
    announce(
      `${chapters[idx]?.title || `Chapter ${idx + 1}`} ${chapters[idx]?.enabled ? "excluded from" : "included in"} the audiobook`,
    );
  };

  /** Reorder chapters and remap focus/selection/anchor by chapter id. */
  const applyReorder = (
    next: ChapterEntry[],
    message: string,
  ) => {
    if (next === chapters) return;
    setChapters(next);
    setFocusIdx((prev) => {
      const remapped = remapIndicesAfterReorder(chapters, next, [prev]);
      return remapped[0] ?? Math.min(prev, Math.max(0, next.length - 1));
    });
    setSelectedSet((prev) => remapIndicesAfterReorder(chapters, next, prev));
    setAnchorIdx((prev) => {
      if (prev === null) return null;
      return remapIndicesAfterReorder(chapters, next, [prev])[0] ?? prev;
    });
    announce(message);
  };

  /** Move the selected block (or one row) one step up/down. */
  const moveBlockBy = (delta: -1 | 1) => {
    const block = selectedSet.length > 0 ? [...selectedSet].sort((a, b) => a - b) : [focusIdx];
    const insertAt =
      delta === 1 ? block[block.length - 1] + 2 : block[0] - 1;
    const next = moveChaptersBlock(chapters, block, insertAt);
    const label =
      block.length === 1
        ? chapters[block[0]]?.title || `Chapter ${block[0] + 1}`
        : `${block.length} chapters`;
    const firstAfter = remapIndicesAfterReorder(chapters, next, [block[0]])[0] ?? block[0];
    applyReorder(
      next,
      `Moved ${label} ${delta === 1 ? "down" : "up"} to position ${firstAfter + 1} of ${next.length}`,
    );
  };

  /** Move one row (and the selection block it belongs to) one step. */
  const moveChapter = (idx: number, delta: -1 | 1) => {
    const block = selectedSet.includes(idx) && selectedSet.length > 0
      ? [...selectedSet].sort((a, b) => a - b)
      : [idx];
    const insertAt = delta === 1 ? block[block.length - 1] + 2 : block[0] - 1;
    const next = moveChaptersBlock(chapters, block, insertAt);
    applyReorder(
      next,
      block.length === 1
        ? `${chapters[idx]?.title || `Chapter ${idx + 1}`} moved ${delta === 1 ? "down" : "up"}`
        : `Moved ${block.length} chapters ${delta === 1 ? "down" : "up"}`,
    );
  };

  // Keyboard selection/reordering on the list (roving focus on the rows).
  const handleListKeyDown = (event: React.KeyboardEvent) => {
    const rendered = filteredRows.map((r) => r.idx);
    if (rendered.length === 0) return;
    const focusPos = Math.max(0, rendered.indexOf(focusIdx));

    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "a") {
      event.preventDefault();
      setSelectedSet(chapters.map((_, i) => i));
      announce(`Selected all ${chapters.length} chapters`);
      return;
    }

    if (event.altKey && (event.key === "ArrowUp" || event.key === "ArrowDown")) {
      event.preventDefault();
      moveBlockBy(event.key === "ArrowDown" ? 1 : -1);
      return;
    }

    const isArrow = event.key === "ArrowDown" || event.key === "ArrowUp";
    const isHomeEnd = event.key === "Home" || event.key === "End";
    if (!isArrow && !isHomeEnd) return;
    event.preventDefault();
    const nextPos = isHomeEnd
      ? event.key === "Home"
        ? 0
        : rendered.length - 1
      : Math.min(rendered.length - 1, Math.max(0, focusPos + (event.key === "ArrowDown" ? 1 : -1)));
    const nextIdx = rendered[nextPos];
    if (event.shiftKey) {
      const anchor = anchorIdx ?? focusIdx;
      setSelectedSet(rangeIndices(anchor, nextIdx));
    } else {
      setSelectedSet([nextIdx]);
      setAnchorIdx(nextIdx);
    }
    setFocusIdx(nextIdx);
    // Keep the newly focused row reachable by keyboard.
    requestAnimationFrame(() => {
      listRef.current
        ?.querySelector<HTMLElement>(`[data-chapter-focus="${nextIdx}"]`)
        ?.focus({ preventScroll: true });
    });
  };

  // ---- Drag to reorder (pointer events on the grip handle only) ----

  const rowElements = (): HTMLElement[] =>
    listRef.current
      ? Array.from(listRef.current.querySelectorAll<HTMLElement>("[data-chapter-index]"))
      : [];

  const insertionIndexForClientY = (clientY: number): number => {
    for (const row of rowElements()) {
      const rect = row.getBoundingClientRect();
      if (clientY < rect.top + rect.height / 2) {
        return Number(row.dataset.chapterIndex);
      }
    }
    return chapters.length;
  };

  const dropLineTopForInsert = (insertIndex: number): number | null => {
    const rows = rowElements();
    if (rows.length === 0) return null;
    const before = rows.find((row) => Number(row.dataset.chapterIndex) === insertIndex);
    if (before) return before.offsetTop;
    const last = rows[rows.length - 1];
    return last.offsetTop + last.offsetHeight;
  };

  const updateDropIndicator = (clientY: number) => {
    const drag = dragRef.current;
    if (!drag || drag.cancelled) return;
    const insertAt = insertionIndexForClientY(clientY);
    drag.dropIndex = insertAt;
    setDropLineTop(dropLineTopForInsert(insertAt));
  };

  const findScroller = (from: HTMLElement): HTMLElement | null => {
    let node: HTMLElement | null = from;
    while (node) {
      if (node.scrollHeight > node.clientHeight + 4) {
        const overflowY = window.getComputedStyle(node).overflowY;
        if (overflowY === "auto" || overflowY === "scroll") return node;
      }
      node = node.parentElement;
    }
    return null;
  };

  const stopAutoScroll = () => {
    if (dragFrameRef.current !== null) {
      cancelAnimationFrame(dragFrameRef.current);
      dragFrameRef.current = null;
    }
  };

  /** rAF loop: edge auto-scroll while dragging, then refresh the drop line. */
  const runAutoScrollLoop = () => {
    const drag = dragRef.current;
    if (!drag || !drag.active || drag.cancelled) {
      dragFrameRef.current = null;
      return;
    }
    const list = listRef.current;
    if (list) {
      const scroller = findScroller(list);
      if (scroller) {
        const rect = scroller.getBoundingClientRect();
        const y = drag.lastClientY;
        let dy = 0;
        if (y < rect.top + DRAG_SCROLL_EDGE_PX) {
          dy = -Math.max(2, Math.round(DRAG_SCROLL_MAX_PX * (1 - (y - rect.top) / DRAG_SCROLL_EDGE_PX)));
        } else if (y > rect.bottom - DRAG_SCROLL_EDGE_PX) {
          dy = Math.max(2, Math.round(DRAG_SCROLL_MAX_PX * (1 - (rect.bottom - y) / DRAG_SCROLL_EDGE_PX)));
        }
        if (dy !== 0) scroller.scrollBy(0, dy);
      }
    }
    updateDropIndicator(drag.lastClientY);
    dragFrameRef.current = requestAnimationFrame(runAutoScrollLoop);
  };

  const endDrag = (commit: boolean) => {
    const drag = dragRef.current;
    stopAutoScroll();
    dragRef.current = null;
    setDropLineTop(null);
    setDraggedBlock([]);
    setDragCountPos(null);
    if (!drag || drag.cancelled || !commit || !drag.active || drag.dropIndex === null) {
      return;
    }
    const next = moveChaptersBlock(chapters, drag.block, drag.dropIndex);
    if (next === chapters) return;
    const firstMoved = remapIndicesAfterReorder(chapters, next, [drag.block[0]]);
    const label =
      drag.block.length === 1
        ? chapters[drag.block[0]]?.title || `Chapter ${drag.block[0] + 1}`
        : `${drag.block.length} chapters`;
    applyReorder(
      next,
      `Moved ${label} to position ${(firstMoved[0] ?? drag.block[0]) + 1} of ${next.length}`,
    );
  };

  const handleGripPointerDown = (
    event: React.PointerEvent<HTMLButtonElement>,
    idx: number,
  ) => {
    if (event.button !== undefined && event.button !== 0) return;
    // Selecting follows the same rules as a row click (minus double-tap).
    if (event.shiftKey) {
      const anchor = anchorIdx ?? focusIdx;
      setSelectedSet(rangeIndices(anchor, idx));
      setFocusIdx(idx);
    } else if (event.ctrlKey || event.metaKey) {
      setSelectedSet((prev) =>
        prev.includes(idx) ? prev.filter((i) => i !== idx) : [...prev, idx].sort((a, b) => a - b),
      );
      setFocusIdx(idx);
      setAnchorIdx(idx);
    } else if (!selectedSet.includes(idx)) {
      setSelectedSet([idx]);
      setFocusIdx(idx);
      setAnchorIdx(idx);
    } else {
      setFocusIdx(idx);
    }
    const block = (selectedSet.includes(idx) ? selectedSet : [idx]).slice().sort((a, b) => a - b);
    startDragSession(event, block);
  };

  /** Begin a drag session for `block` (shared by row grips and the pill grip). */
  const startDragSession = (
    event: React.PointerEvent<HTMLButtonElement>,
    block: number[],
  ) => {
    dragRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      lastClientY: event.clientY,
      block,
      active: false,
      cancelled: false,
      dropIndex: null,
    };
    try {
      event.currentTarget.setPointerCapture?.(event.pointerId);
    } catch {
      // Synthetic or already-released pointers: drag tracking falls back
      // to the grip's own move/up handlers without capture.
    }
  };

  const handleGripPointerMove = (event: React.PointerEvent<HTMLButtonElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId || drag.cancelled) return;
    drag.lastClientY = event.clientY;
    if (!drag.active) {
      const dist = Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY);
      if (dist < DRAG_THRESHOLD_PX) return;
      drag.active = true;
      setDraggedBlock(drag.block);
      runAutoScrollLoop();
    }
    setDragCountPos({ x: event.clientX, y: event.clientY, count: drag.block.length });
    updateDropIndicator(event.clientY);
  };

  const handleGripPointerUp = (event: React.PointerEvent<HTMLButtonElement>) => {
    const drag = dragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    if (drag.active) suppressNextClickRef.current = true;
    endDrag(true);
  };

  const handleGripPointerCancel = () => {
    endDrag(false);
  };

  // Escape cancels an in-progress drag (second Escape still closes modal
  // via the shared Modal handler once no drag is active). Capture phase
  // on window so it runs before the selection pill's Escape handler and
  // the Modal's close handler.
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      const drag = dragRef.current;
      if (event.key === "Escape" && drag && drag.active) {
        event.preventDefault();
        event.stopPropagation();
        drag.cancelled = true;
        suppressNextClickRef.current = true;
        setDropLineTop(null);
        setDraggedBlock([]);
        setDragCountPos(null);
        stopAutoScroll();
        dragRef.current = null;
        announce("Drag cancelled");
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      stopAutoScroll();
    };
  }, [open]);

  // Shared footer layout: summary on the left, Cancel/Save actions
  // right-aligned (the same layout every pop-up and dialog uses).
  const footerNode = (
    <ModalFooter
      start={
        <div className="text-xs tabular-nums text-[var(--c-ink-2)]">
          <span className="font-semibold text-[var(--c-ink)]">
            {enabledCount} of {chapters.length}
          </span>{" "}
          chapters included · ~{formatEstimatedDuration(totalEstimatedSec)} audio
        </div>
      }
    >
      <Button
        variant="ghost"
        disabled={saving}
        className="min-h-11 sm:min-h-0"
        onClick={() => void requestClose()}
      >
        Cancel
      </Button>
      <Button
        variant="accent"
        disabled={saving || enabledCount === 0}
        aria-busy={saving || undefined}
        className="min-h-11 sm:min-h-0"
        onClick={() => void handleConfirm()}
      >
        <Check className="h-4 w-4" />
        {saving ? "Saving..." : STRINGS.studio.confirmChapters}
      </Button>
    </ModalFooter>
  );

  // The editor and preview boxes share one geometry (padding, font, line
  // height and the same fixed height / max height) so the two views line
  // up text-for-text and switching tabs never changes layout. Tall on
  // mobile (viewport relative) and on desktop alike.
  const editorBoxClass =
    "h-[46vh] max-h-[46vh] shrink-0 font-sans text-[13px] leading-relaxed lg:h-[400px] lg:max-h-[400px]";

  const focusRendered = filteredRows.find((r) => r.idx === focusIdx);
  const rovingIdx = focusRendered ? focusIdx : (filteredRows[0]?.idx ?? -1);

  return (
    <Modal
      open={open}
      onClose={() => void requestClose()}
      title={STRINGS.studio.chapterModalTitle}
      subtitle={STRINGS.studio.chapterModalSubtitle}
      maxWidth="max-w-5xl"
      footer={footerNode}
    >
      {saveError && (
        <Alert tone="danger" title="Could not save chapters" className="mb-4">
          {saveError}
        </Alert>
      )}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Left Pane: Chapter Checklist, Filter, Reorder */}
        <div className="lg:col-span-5 flex flex-col gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative flex-1 min-w-36">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--c-ink-3)]" />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Filter chapters..."
                aria-label="Filter chapters"
                className="pl-8 text-xs"
              />
            </div>
            <div className="flex gap-1">
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setChapters((c) => bulkToggleChapters(c, "all"))}
              >
                {STRINGS.studio.selectAll}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setChapters((c) => bulkToggleChapters(c, "none"))}
              >
                {STRINGS.studio.selectNone}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => setChapters((c) => bulkToggleChapters(c, "invert"))}
              >
                {STRINGS.studio.invertSelection}
              </Button>
            </div>
          </div>

          <div
            ref={listRef}
            className="relative space-y-0.5 px-2 py-2 lg:max-h-[430px] lg:overflow-y-auto"
          >
            <div
              role="grid"
              aria-multiselectable="true"
              aria-label="Chapters. Checked means included in the audiobook. Highlighted means selected for bulk actions. Drag the handle or press Alt+Arrow keys to reorder. Double-click a chapter to check or uncheck it."
              onKeyDown={handleListKeyDown}
              className="space-y-0.5"
            >
            {filteredRows.length === 0 ? (
              <div role="row">
                <div
                  role="gridcell"
                  className="py-10 text-center text-xs text-[var(--c-ink-3)]"
                >
                  No chapters match your search.
                </div>
              </div>
            ) : (
              filteredRows.map(({ ch, idx }) => {
                const isSelectedRow = selectedSet.includes(idx);
                const isFocusRow = idx === focusIdx;
                const isDragged = draggedBlock.includes(idx);
                const words = countWords(ch.text);
                const dur = formatEstimatedDuration(
                  estimateDurationSeconds(ch.characters || ch.text.length, speed),
                );
                return (
                  <ListRow
                    key={ch.id || idx}
                    active={isSelectedRow}
                    onClick={(e) => handleRowClick(e, idx)}
                    onDoubleClick={(e) => handleRowDoubleClick(e, idx)}
                    data-chapter-index={idx}
                    data-selection-anchor={idx}
                    role="row"
                    aria-selected={isSelectedRow}
                    aria-current={isFocusRow || undefined}
                    aria-label={`${ch.title || `Chapter ${idx + 1}`}${isFocusRow ? ", editing" : ""}${ch.enabled ? ", included" : ", not included"}`}
                    className={cn(
                      "relative gap-2 px-2.5 py-2 select-none",
                      isDragged && "opacity-60",
                      !ch.enabled && "opacity-50",
                    )}
                  >
                    <div role="gridcell" className="flex shrink-0 items-center gap-1.5">
                      <button
                        type="button"
                        data-chapter-grip=""
                        tabIndex={-1}
                        onPointerDown={(e) => handleGripPointerDown(e, idx)}
                        onPointerMove={handleGripPointerMove}
                        onPointerUp={handleGripPointerUp}
                        onPointerCancel={handleGripPointerCancel}
                        onClick={(e) => e.stopPropagation()}
                        title="Drag to reorder"
                        aria-label={`Drag to reorder ${ch.title || `Chapter ${idx + 1}`}`}
                        className="flex h-11 w-11 shrink-0 cursor-grab touch-none items-center justify-center rounded-sm text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] active:cursor-grabbing ds-focus sm:h-8 sm:w-6"
                      >
                        <GripVertical className="h-4 w-4" aria-hidden="true" />
                      </button>
                      <Checkbox
                        checked={ch.enabled}
                        onClick={(e) => e.stopPropagation()}
                        onChange={(e) =>
                          setChapters((prev) =>
                            prev.map((item, i) =>
                              i === idx ? { ...item, enabled: e.target.checked } : item,
                            ),
                          )
                        }
                        aria-label={`Include ${ch.title}`}
                      />
                    </div>
                    <div role="gridcell" className="min-w-0 flex-1">
                      {/* Real button so the chapter is selectable by keyboard too. */}
                      <button
                        type="button"
                        data-chapter-focus={idx}
                        tabIndex={idx === rovingIdx ? 0 : -1}
                        onClick={(e) => {
                          e.stopPropagation();
                          handleRowClick(e, idx);
                        }}
                        aria-pressed={isSelectedRow}
                        className="min-h-11 w-full min-w-0 text-left cursor-pointer rounded-sm ds-focus"
                      >
                        <span
                          className={cn(
                            "block truncate text-xs text-[var(--c-ink)]",
                            isFocusRow && "font-semibold",
                          )}
                        >
                          {ch.title || `Chapter ${idx + 1}`}
                        </span>
                        <span className="mt-0.5 flex items-center gap-2 text-[11px] tabular-nums text-[var(--c-ink-3)]">
                          <span>{words.toLocaleString()} words</span>
                          <span>~{dur}</span>
                          {ch.enabled ? (
                            <span className="font-medium text-[var(--c-ink-2)]">Included</span>
                          ) : (
                            <span>Not included</span>
                          )}
                        </span>
                      </button>
                    </div>
                    <div
                      role="gridcell"
                      className="flex items-center gap-0.5"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <button
                        type="button"
                        disabled={idx === 0}
                        onClick={() => moveChapter(idx, -1)}
                        title="Move chapter up"
                        aria-label={`Move ${ch.title} up`}
                        className="flex h-11 w-11 items-center justify-center rounded-xs text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] disabled:opacity-30 cursor-pointer ds-focus sm:h-7 sm:w-7"
                      >
                        <ArrowUp className="h-3 w-3" aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        disabled={idx === chapters.length - 1}
                        onClick={() => moveChapter(idx, 1)}
                        title="Move chapter down"
                        aria-label={`Move ${ch.title} down`}
                        className="flex h-11 w-11 items-center justify-center rounded-xs text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] disabled:opacity-30 cursor-pointer ds-focus sm:h-7 sm:w-7"
                      >
                        <ArrowDown className="h-3 w-3" aria-hidden="true" />
                      </button>
                    </div>
                  </ListRow>
                );
              })
            )}
            </div>
            {dropLineTop !== null && (
              <div
                className="pointer-events-none absolute inset-x-2 h-0.5 rounded-full bg-[var(--c-accent)]"
                style={{ top: dropLineTop - 1 }}
                aria-hidden="true"
              />
            )}
            <SelectionPill
              open={selectedCount > 1 && draggedBlock.length === 0}
              count={selectedCount}
              containerRef={listRef}
              anchorId={selectedCount > 0 ? focusIdx : null}
              ariaLabel="Selected chapters actions"
              onClose={() => {
                setSelectedSet([focusIdx]);
                setAnchorIdx(focusIdx);
              }}
              actions={[
                {
                  id: "check",
                  label: "Check selected chapters",
                  icon: <Check className="h-4 w-4" />,
                  onClick: () => setEnabledFor(selectedSet, true),
                },
                {
                  id: "uncheck",
                  label: "Uncheck selected chapters",
                  icon: <Square className="h-3.5 w-3.5" />,
                  onClick: () => setEnabledFor(selectedSet, false),
                },
                {
                  id: "move-up",
                  label: "Move selected chapters up",
                  icon: <ArrowUp className="h-4 w-4" />,
                  onClick: () => moveBlockBy(-1),
                },
                {
                  id: "move-down",
                  label: "Move selected chapters down",
                  icon: <ArrowDown className="h-4 w-4" />,
                  onClick: () => moveBlockBy(1),
                },
                {
                  id: "clear",
                  label: "Clear selection",
                  icon: <X className="h-4 w-4" />,
                  onClick: () => {
                    setSelectedSet([focusIdx]);
                    setAnchorIdx(focusIdx);
                  },
                },
              ]}
            />

          </div>
          <span className="sr-only" role="status" aria-live="polite">
            {announcement}
          </span>
        </div>

        {/* Right Pane: Selected Chapter Title & Text Editor */}
        <div className="lg:col-span-7 flex flex-col gap-3">
          {activeChapter ? (
            <>
              <Input
                value={activeChapter.title}
                onChange={(e) =>
                  setChapters((prev) =>
                    prev.map((item, i) =>
                      i === focusIdx ? { ...item, title: e.target.value } : item,
                    ),
                  )
                }
                aria-label="Chapter title"
                className="font-medium"
              />

              <div className="flex flex-wrap items-end justify-between gap-2 border-b border-[var(--c-border)]">
                <UnderlineTabs
                  ariaLabel="Chapter text view"
                  bordered={false}
                  buttonClassName="pb-2 text-xs"
                  value={textViewMode}
                  onChange={(v) => setTextViewMode(v as "source" | "processed")}
                  options={[
                    { value: "source", label: STRINGS.studio.sourceTextMode },
                    {
                      value: "processed",
                      label: STRINGS.studio.processedPreviewMode,
                      icon: <Sparkles className="h-3 w-3 text-[var(--c-accent)]" />,
                    },
                  ]}
                />

                <div className="flex items-center gap-2 pb-2 text-[11px] tabular-nums text-[var(--c-ink-3)]">
                  <span>{countWords(activeChapter.text).toLocaleString()} words</span>
                  <span>
                    ~
                    {formatEstimatedDuration(
                      estimateDurationSeconds(activeChapter.text.length, speed),
                    )}
                  </span>
                </div>
              </div>

              {textViewMode === "processed" && previewError && (
                <Alert
                  tone="warning"
                  title="Spoken preview could not be updated"
                  action={
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => {
                        processedCacheRef.current.delete(previewCacheKey);
                        setPreviewRetry((count) => count + 1);
                      }}
                    >
                      Try again
                    </Button>
                  }
                >
                  {previewError}
                </Alert>
              )}

              {/* Both boxes stay mounted and toggle visibility: switching
                  tabs never remounts anything, so there is no flash or
                  layout shift. The preview shows the cleaned text from
                  cache (or the source text while it loads). */}
              <Textarea
                rows={15}
                value={activeChapter.text}
                onChange={(e) => {
                  const nextText = e.target.value;
                  setChapters((prev) =>
                    prev.map((item, i) =>
                      i === focusIdx
                        ? { ...item, text: nextText, characters: nextText.length }
                        : item,
                    ),
                  );
                }}
                aria-label="Chapter text"
                placeholder="Chapter text..."
                className={cn(
                  editorBoxClass,
                  textViewMode === "processed" && "hidden",
                )}
              />
              <div
                role="region"
                aria-label="Spoken preview of chapter text"
                aria-busy={previewLoading || undefined}
                className={cn(
                  editorBoxClass,
                  "overflow-y-auto rounded-md border border-[var(--c-border)] p-3 whitespace-pre-wrap text-[var(--c-ink)]",
                  textViewMode === "source" && "hidden",
                )}
              >
                {processedEntry?.key === previewCacheKey
                  ? processedEntry.text
                  : activeChapter.text}
              </div>
            </>
          ) : (
            <div className="py-20 text-center text-xs text-[var(--c-ink-3)]">
              No chapters extracted for this file.
            </div>
          )}
        </div>
      </div>
      {dragCountPos && (
        <DragCountPill
          x={dragCountPos.x}
          y={dragCountPos.y}
          count={dragCountPos.count}
          singular="chapter"
          plural="chapters"
        />
      )}
    </Modal>
  );
}
