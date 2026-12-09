import { useEffect, useMemo, useState } from "react";
import { ArrowDown, ArrowUp, Check, Search, Sparkles } from "lucide-react";
import { api, type ChapterEntry } from "../../api/client";
import { STRINGS } from "../../i18n/strings";
import { Button, Checkbox, Input, Modal, ModalFooter, Textarea, UnderlineTabs, cn } from "../ui";
import {
  bulkToggleChapters,
  countWords,
  estimateDurationSeconds,
  formatEstimatedDuration,
  reorderChapters,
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

/**
 * Split-pane chapter selection and text editor.
 *
 * Left pane: filterable chapter checklist with enable toggles and reorder
 * buttons. Right pane: title field, word/duration stats, and the text editor
 * with a read-only "Spoken Preview" (cleaned text) tab.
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
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [search, setSearch] = useState("");
  const [textViewMode, setTextViewMode] = useState<"source" | "processed">("source");
  const [processedText, setProcessedText] = useState<string>("");
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [saving, setSaving] = useState(false);

  // Fresh editor state every time the pop-up opens.
  useEffect(() => {
    if (!open) return;
    setChapters(initialChapters);
    setSelectedIdx(0);
    setSearch("");
    setTextViewMode("source");
    setProcessedText("");
  }, [open, initialChapters]);

  const activeChapter = chapters[selectedIdx] ?? chapters[0];

  // "Spoken Preview" is a cleaned-text inspection only. The endpoint runs
  // text normalization (pronunciation rules + number/currency expansion);
  // it synthesizes no audio and loads no TTS pipeline.
  useEffect(() => {
    if (!open || textViewMode !== "processed" || !activeChapter) return;
    let cancelled = false;
    setLoadingPreview(true);
    api
      .previewProcessedChapters(draftId, {
        chapter_index: selectedIdx,
        text: activeChapter.text,
      })
      .then((res) => {
        if (!cancelled) {
          setProcessedText(res.chapters[0]?.processed_text ?? activeChapter.text);
        }
      })
      .catch(() => {
        if (!cancelled) setProcessedText(activeChapter.text);
      })
      .finally(() => {
        if (!cancelled) setLoadingPreview(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, textViewMode, draftId, activeChapter, selectedIdx]);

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

  const handleConfirm = async () => {
    setSaving(true);
    try {
      await onConfirm(chapters);
      onClose();
    } finally {
      setSaving(false);
    }
  };

  const moveChapter = (idx: number, delta: -1 | 1) => {
    const target = idx + delta;
    setChapters((prev) => reorderChapters(prev, idx, target));
    if (selectedIdx === idx) setSelectedIdx(target);
    else if (selectedIdx === target) setSelectedIdx(idx);
  };

  // Shared footer layout: summary on the left, Cancel/Save actions
  // right-aligned (the same layout every pop-up and dialog uses).
  const footerNode = (
    <ModalFooter
      start={
        <div className="text-xs text-[var(--c-ink-2)]">
          <span className="font-semibold text-[var(--c-ink)]">
            {enabledCount} of {chapters.length}
          </span>{" "}
          chapters included · ~{formatEstimatedDuration(totalEstimatedSec)} audio
        </div>
      }
    >
      <Button variant="ghost" onClick={onClose}>
        Cancel
      </Button>
      <Button
        variant="accent"
        disabled={saving || enabledCount === 0}
        onClick={() => void handleConfirm()}
      >
        <Check className="h-4 w-4" />
        {saving ? "Saving..." : STRINGS.studio.confirmChapters}
      </Button>
    </ModalFooter>
  );

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={STRINGS.studio.chapterModalTitle}
      subtitle={STRINGS.studio.chapterModalSubtitle}
      maxWidth="max-w-5xl"
      footer={footerNode}
    >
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

          <div className="max-h-[430px] divide-y divide-[var(--c-border)] overflow-y-auto border-y border-[var(--c-border)]">
            {filteredRows.length === 0 ? (
              <div className="py-10 text-center text-xs text-[var(--c-ink-3)]">
                No chapters match your search.
              </div>
            ) : (
              filteredRows.map(({ ch, idx }) => {
                const active = idx === selectedIdx;
                const words = countWords(ch.text);
                const dur = formatEstimatedDuration(
                  estimateDurationSeconds(ch.characters || ch.text.length, speed)
                );
                return (
                  <div
                    key={ch.id || idx}
                    onClick={() => setSelectedIdx(idx)}
                    className={cn(
                      "flex items-center gap-2.5 px-2.5 py-2.5 transition-colors cursor-pointer",
                      active ? "bg-[var(--c-accent-soft)]/55" : "hover:bg-[var(--c-hover)]",
                      !ch.enabled && "opacity-50"
                    )}
                  >
                    <Checkbox
                      checked={ch.enabled}
                      onClick={(e) => e.stopPropagation()}
                      onChange={(e) =>
                        setChapters((prev) =>
                          prev.map((item, i) =>
                            i === idx ? { ...item, enabled: e.target.checked } : item
                          )
                        )
                      }
                      aria-label={`Include ${ch.title}`}
                    />
                    {/* Real button so the chapter is selectable by keyboard too. */}
                    <button
                      type="button"
                      onClick={() => setSelectedIdx(idx)}
                      aria-pressed={active}
                      className="min-w-0 flex-1 text-left cursor-pointer ds-focus"
                    >
                      <span className="block truncate text-xs font-medium text-[var(--c-ink)]">
                        {ch.title || `Chapter ${idx + 1}`}
                      </span>
                      <span className="mt-0.5 flex items-center gap-2 text-[11px] text-[var(--c-ink-3)]">
                        <span>{words.toLocaleString()} words</span>
                        <span>~{dur}</span>
                      </span>
                    </button>
                    <div
                      className="flex items-center gap-0.5"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <button
                        type="button"
                        disabled={idx === 0}
                        onClick={() => moveChapter(idx, -1)}
                        title="Move chapter up"
                        aria-label={`Move ${ch.title} up`}
                        className="flex h-6 w-6 items-center justify-center rounded-xs text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] disabled:opacity-30 cursor-pointer ds-focus"
                      >
                        <ArrowUp className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        disabled={idx === chapters.length - 1}
                        onClick={() => moveChapter(idx, 1)}
                        title="Move chapter down"
                        aria-label={`Move ${ch.title} down`}
                        className="flex h-6 w-6 items-center justify-center rounded-xs text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] disabled:opacity-30 cursor-pointer ds-focus"
                      >
                        <ArrowDown className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>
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
                      i === selectedIdx ? { ...item, title: e.target.value } : item
                    )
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

                <div className="flex items-center gap-2 pb-2 text-[11px] text-[var(--c-ink-3)]">
                  <span>{countWords(activeChapter.text).toLocaleString()} words</span>
                  <span>
                    ~
                    {formatEstimatedDuration(
                      estimateDurationSeconds(activeChapter.text.length, speed)
                    )}
                  </span>
                </div>
              </div>

              {/* The preview box mirrors the editor geometry (padding,
                  font, line height, min-height, flex fill) so the two
                  views line up text-for-text; only the existing
                  background/border colours are kept distinct. */}
              {textViewMode === "source" ? (
                <Textarea
                  rows={15}
                  value={activeChapter.text}
                  onChange={(e) => {
                    const nextText = e.target.value;
                    setChapters((prev) =>
                      prev.map((item, i) =>
                        i === selectedIdx
                          ? { ...item, text: nextText, characters: nextText.length }
                          : item
                      )
                    );
                  }}
                  aria-label="Chapter text"
                  placeholder="Chapter text..."
                  className="min-h-[340px] flex-1 font-sans text-[13px] leading-relaxed"
                />
              ) : (
                <div className="min-h-[340px] flex-1 overflow-y-auto rounded-md border border-[var(--c-border)] p-3 font-sans text-[13px] leading-relaxed whitespace-pre-wrap text-[var(--c-ink)]">
                  {loadingPreview
                    ? "Preparing cleaned spoken text..."
                    : processedText || activeChapter.text}
                </div>
              )}
            </>
          ) : (
            <div className="py-20 text-center text-xs text-[var(--c-ink-3)]">
              No chapters extracted for this file.
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}
