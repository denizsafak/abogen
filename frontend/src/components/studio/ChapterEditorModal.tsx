import { useEffect, useMemo, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Check,
  Loader2,
  Mic2,
  Play,
  RotateCcw,
  Search,
  Sparkles,
  Square,
} from "lucide-react";
import { api, type ChapterEntry, type ProviderDescriptor } from "../../api/client";
import { STRINGS } from "../../i18n/strings";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { Button, Input, Modal, Textarea, cn } from "../ui";
import { VoicePickerModal } from "../voices/VoicePickerModal";
import {
  bulkToggleChapters,
  countWords,
  estimateDurationSeconds,
  formatEstimatedDuration,
  reorderChapters,
} from "./chapterUtils";

export interface ChapterEditorModalProps {
  open: boolean;
  draftId: string;
  initialChapters: ChapterEntry[];
  providers: ProviderDescriptor[];
  defaultProviderId: string;
  defaultVoiceId: string;
  speed: number;
  favoriteVoices?: string[];
  onClose: () => void;
  onConfirm: (chapters: ChapterEntry[]) => Promise<void> | void;
}

/**
 * Minimal split-pane Chapter Selection and Processed Text Editor modal.
 * Supports chapter toggling, reordering, inline text edits, per-chapter voice
 * overrides with audio preview, and cleaned-text inspection.
 */
export function ChapterEditorModal({
  open,
  draftId,
  initialChapters,
  providers,
  defaultProviderId,
  defaultVoiceId,
  speed,
  favoriteVoices = [],
  onClose,
  onConfirm,
}: ChapterEditorModalProps) {
  const { error: toastError } = useToast();
  const {
    playingKey,
    loadingKey,
    error: previewError,
    togglePreview,
    stopPreview,
    clearError,
  } = useVoicePreview();

  const [chapters, setChapters] = useState<ChapterEntry[]>(initialChapters);
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [search, setSearch] = useState("");
  const [textViewMode, setTextViewMode] = useState<"source" | "processed">("source");
  const [processedText, setProcessedText] = useState<string>("");
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [saving, setSaving] = useState(false);
  const [voiceTargetIdx, setVoiceTargetIdx] = useState<number | null>(null);
  const [chapterProviders, setChapterProviders] = useState<
    Record<string, { providerId: string; modelId?: string }>
  >({});

  useEffect(() => {
    if (previewError) {
      toastError(STRINGS.voices.previewError, { description: previewError });
      clearError();
    }
  }, [previewError, toastError, clearError]);

  useEffect(() => {
    if (!open) {
      stopPreview();
      return;
    }
    setChapters(initialChapters);
    setSelectedIdx(0);
    setSearch("");
    setTextViewMode("source");
    setChapterProviders({});
  }, [open, initialChapters, stopPreview]);

  const activeChapter = chapters[selectedIdx] ?? chapters[0];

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

  const resolveChapterVoiceDisplay = (ch?: ChapterEntry): string => {
    if (!ch?.voice) return "Default voice";
    for (const p of providers) {
      const hit = p.voices.find((v) => v.id === ch.voice);
      if (hit) return hit.display_name || hit.id;
    }
    return ch.voice;
  };

  const activePreviewKey = activeChapter
    ? `chapter-preview:${activeChapter.id || selectedIdx}`
    : "";
  const isChapterPlaying = Boolean(activePreviewKey && playingKey === activePreviewKey);
  const isChapterLoading = Boolean(activePreviewKey && loadingKey === activePreviewKey);

  const footerNode = (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="text-xs text-[var(--c-ink-2)]">
        <span className="font-semibold text-[var(--c-ink)]">
          {enabledCount} of {chapters.length}
        </span>{" "}
        chapters included · ~{formatEstimatedDuration(totalEstimatedSec)} audio
      </div>
      <div className="flex items-center gap-2">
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
      </div>
    </div>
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
                className="h-8 pl-8 text-xs"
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
                    <input
                      type="checkbox"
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
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-xs font-medium text-[var(--c-ink)]">
                        {ch.title || `Chapter ${idx + 1}`}
                      </div>
                      <div className="mt-0.5 flex items-center gap-2 text-[11px] text-[var(--c-ink-3)]">
                        <span>{words.toLocaleString()} words</span>
                        <span>~{dur}</span>
                        {ch.voice && (
                          <span className="truncate font-medium text-[var(--c-accent)]">
                            {resolveChapterVoiceDisplay(ch)}
                          </span>
                        )}
                      </div>
                    </div>
                    <div
                      className="flex items-center gap-0.5"
                      onClick={(e) => e.stopPropagation()}
                    >
                      <button
                        type="button"
                        disabled={idx === 0}
                        onClick={() => {
                          setChapters((prev) => reorderChapters(prev, idx, idx - 1));
                          if (selectedIdx === idx) setSelectedIdx(idx - 1);
                          else if (selectedIdx === idx - 1) setSelectedIdx(idx);
                        }}
                        title="Move chapter up"
                        aria-label={`Move ${ch.title} up`}
                        className="flex h-6 w-6 items-center justify-center rounded text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] disabled:opacity-30 cursor-pointer"
                      >
                        <ArrowUp className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        disabled={idx === chapters.length - 1}
                        onClick={() => {
                          setChapters((prev) => reorderChapters(prev, idx, idx + 1));
                          if (selectedIdx === idx) setSelectedIdx(idx + 1);
                          else if (selectedIdx === idx + 1) setSelectedIdx(idx);
                        }}
                        title="Move chapter down"
                        aria-label={`Move ${ch.title} down`}
                        className="flex h-6 w-6 items-center justify-center rounded text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] disabled:opacity-30 cursor-pointer"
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

        {/* Right Pane: Selected Chapter Metadata, Preview & Text Editor */}
        <div className="lg:col-span-7 flex flex-col gap-3">
          {activeChapter ? (
            <>
              <div className="flex flex-wrap items-center gap-2">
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
                  className="h-8 flex-1 min-w-44 text-xs font-medium"
                />
                <button
                  type="button"
                  onClick={() => {
                    const sample = activeChapter.text.trim().slice(0, 260) || activeChapter.title;
                    const chProviderInfo =
                      chapterProviders[activeChapter.id] ?? {
                        providerId: defaultProviderId,
                      };
                    void togglePreview(activePreviewKey, {
                      text: sample,
                      voice: activeChapter.voice || defaultVoiceId,
                      language: "en-US",
                      speed,
                      tts_provider: chProviderInfo.providerId,
                      tts_model: chProviderInfo.modelId,
                    });
                  }}
                  title={isChapterPlaying ? "Stop chapter preview" : "Hear sample of this chapter"}
                  aria-label={isChapterPlaying ? "Stop chapter preview" : "Preview chapter audio"}
                  className={cn(
                    "inline-flex h-8 items-center gap-1.5 rounded-xl border px-2.5 text-xs font-medium transition-colors cursor-pointer",
                    isChapterPlaying
                      ? "border-[var(--c-accent)] bg-[var(--c-accent)] text-white"
                      : "border-[var(--c-border)] text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]"
                  )}
                >
                  {isChapterLoading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : isChapterPlaying ? (
                    <Square className="h-3 w-3 fill-current" />
                  ) : (
                    <Play className="h-3 w-3 fill-current" />
                  )}
                  <span>{isChapterPlaying ? "Stop" : "Sample"}</span>
                </button>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => setVoiceTargetIdx(selectedIdx)}
                  title="Choose a different voice for this chapter"
                >
                  <Mic2 className="h-3.5 w-3.5 text-[var(--c-accent)]" />
                  <span className="max-w-28 truncate">
                    {resolveChapterVoiceDisplay(activeChapter)}
                  </span>
                </Button>
                {activeChapter.voice && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() =>
                      setChapters((prev) =>
                        prev.map((item, i) =>
                          i === selectedIdx ? { ...item, voice: null } : item
                        )
                      )
                    }
                    title="Reset chapter voice to book default"
                    aria-label="Reset chapter voice to book default"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                  </Button>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--c-border)] pb-2">
                <div className="flex items-center gap-4">
                  <button
                    type="button"
                    onClick={() => setTextViewMode("source")}
                    className={cn(
                      "pb-1 text-xs font-medium transition-colors cursor-pointer",
                      textViewMode === "source"
                        ? "text-[var(--c-ink)] underline underline-offset-8 decoration-2 decoration-[var(--c-accent)]"
                        : "text-[var(--c-ink-3)] hover:text-[var(--c-ink-2)]"
                    )}
                  >
                    {STRINGS.studio.sourceTextMode}
                  </button>
                  <button
                    type="button"
                    onClick={() => setTextViewMode("processed")}
                    className={cn(
                      "inline-flex items-center gap-1 pb-1 text-xs font-medium transition-colors cursor-pointer",
                      textViewMode === "processed"
                        ? "text-[var(--c-ink)] underline underline-offset-8 decoration-2 decoration-[var(--c-accent)]"
                        : "text-[var(--c-ink-3)] hover:text-[var(--c-ink-2)]"
                    )}
                  >
                    <Sparkles className="h-3 w-3 text-[var(--c-accent)]" />
                    {STRINGS.studio.processedPreviewMode}
                  </button>
                </div>

                <div className="flex items-center gap-2 text-[11px] text-[var(--c-ink-3)]">
                  <span>{countWords(activeChapter.text).toLocaleString()} words</span>
                  <span>
                    ~
                    {formatEstimatedDuration(
                      estimateDurationSeconds(activeChapter.text.length, speed)
                    )}
                  </span>
                </div>
              </div>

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
                  placeholder="Chapter text..."
                  className="min-h-[340px] flex-1 font-sans text-[13px] leading-relaxed"
                />
              ) : (
                <div className="min-h-[340px] max-h-[380px] overflow-y-auto rounded-xl border border-[var(--c-border)] p-3.5 text-[13px] leading-relaxed whitespace-pre-wrap text-[var(--c-ink)]">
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

      <VoicePickerModal
        open={voiceTargetIdx !== null}
        onClose={() => setVoiceTargetIdx(null)}
        providers={providers}
        selectedProviderId={
          voiceTargetIdx !== null && chapters[voiceTargetIdx]
            ? chapterProviders[chapters[voiceTargetIdx].id]?.providerId || defaultProviderId
            : defaultProviderId
        }
        selectedVoiceId={
          voiceTargetIdx !== null
            ? chapters[voiceTargetIdx]?.voice || defaultVoiceId
            : defaultVoiceId
        }
        favoriteVoices={favoriteVoices}
        title="Chapter Narrator Voice"
        onSelect={({ providerId, modelId, voiceId }) => {
          if (voiceTargetIdx === null) return;
          const targetChapter = chapters[voiceTargetIdx];
          if (targetChapter) {
            setChapterProviders((prev) => ({
              ...prev,
              [targetChapter.id]: { providerId, modelId },
            }));
          }
          setChapters((prev) =>
            prev.map((item, i) =>
              i === voiceTargetIdx ? { ...item, voice: voiceId } : item
            )
          );
        }}
      />
    </Modal>
  );
}
