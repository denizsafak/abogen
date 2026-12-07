import { useRef, useState } from "react";
import {
  ChevronRight,
  Clock,
  Headphones,
  ImagePlus,
  Layers,
  ListPlus,
  Mic2,
  Radio,
  SlidersHorizontal,
  Trash2,
  Users,
} from "lucide-react";
import { api, type DraftDTO } from "../../api/client";
import { STRINGS, t } from "../../i18n/strings";
import { BookCover } from "../books/BookCover";
import { Badge, Button, Input } from "../ui";
import { estimateDurationSeconds, formatEstimatedDuration } from "./chapterUtils";

export interface StagedBookCardProps {
  draft: DraftDTO;
  activeVoiceLabel: string;
  speed: number;
  submitting: "listen" | "live" | "queue" | null;
  onListenOnly: () => void;
  onStartLive: () => void;
  onAddToQueue: () => void;
  onOpenChapters: () => void;
  onOpenVoicePicker: () => void;
  onOpenSpeakersAndDetails: () => void;
  onOpenSettingsDrawer?: () => void;
  onRemove: () => void;
  onDraftUpdated: (draft: DraftDTO) => void;
}

/**
 * Minimal, row-oriented Book View displayed after a book is added.
 * Keeps every configuration option on its own scannable row alongside
 * Listen Only (zero storage), Start & Listen Live (in-memory stream + save),
 * and Add to Queue actions.
 */
export function StagedBookCard({
  draft,
  activeVoiceLabel,
  speed,
  submitting,
  onListenOnly,
  onStartLive,
  onAddToQueue,
  onOpenChapters,
  onOpenVoicePicker,
  onOpenSpeakersAndDetails,
  onOpenSettingsDrawer,
  onRemove,
  onDraftUpdated,
}: StagedBookCardProps) {
  const coverInputRef = useRef<HTMLInputElement | null>(null);
  const [coverStamp, setCoverStamp] = useState(0);
  const [editingMeta, setEditingMeta] = useState(false);

  const title = String(
    draft.metadata_tags?.title ||
      draft.original_filename.replace(/\.[^.]+$/, "") ||
      "Untitled Book"
  );
  const author = String(
    draft.metadata_tags?.artist || draft.metadata_tags?.album_artist || ""
  );
  const enabledChapters = draft.chapters.filter((c) => c.enabled);
  const selectedChars = enabledChapters.reduce(
    (acc, c) => acc + (c.characters || c.text?.length || 0),
    0
  );
  const effectiveChars = selectedChars > 0 ? selectedChars : draft.total_characters;
  const estDuration = formatEstimatedDuration(
    estimateDurationSeconds(effectiveChars, speed)
  );

  const coverUrl = draft.cover_image_path
    ? `/api/drafts/${encodeURIComponent(draft.id)}/cover?v=${coverStamp}`
    : null;

  const handleMetaUpdate = async (nextTitle: string, nextAuthor: string) => {
    const updated = await api.updateDraft(draft.id, {
      metadata_tags: {
        ...draft.metadata_tags,
        title: nextTitle,
        artist: nextAuthor,
      },
    });
    onDraftUpdated(updated);
    setEditingMeta(false);
  };

  return (
    <section className="space-y-5">
      {/* Header Summary */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
        <div className="relative group shrink-0 self-start">
          <BookCover title={title} author={author} coverUrl={coverUrl} size="lg" />
          <button
            type="button"
            onClick={() => coverInputRef.current?.click()}
            title="Upload custom cover image"
            aria-label="Upload custom cover image"
            className="absolute inset-0 flex items-center justify-center rounded-2xl bg-black/0 text-white opacity-0 transition-all group-hover:bg-black/45 group-hover:opacity-100 cursor-pointer"
          >
            <ImagePlus className="h-5 w-5" />
          </button>
          <input
            ref={coverInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            className="hidden"
            onChange={async (e) => {
              const file = e.target.files?.[0];
              if (!file) return;
              const updated = await api.uploadDraftCover(draft.id, file);
              setCoverStamp((c) => c + 1);
              onDraftUpdated(updated);
              e.target.value = "";
            }}
          />
        </div>

        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="accent">{STRINGS.studio.stagedReady}</Badge>
                <Badge>{draft.source_type.toUpperCase()}</Badge>
                <span className="inline-flex items-center gap-1 text-xs text-[var(--c-ink-3)]">
                  <Clock className="h-3 w-3" />
                  {t(STRINGS.studio.estimatedDuration, { duration: estDuration })}
                </span>
              </div>

              {editingMeta ? (
                <MetaInlineEditor
                  initialTitle={title}
                  initialAuthor={author}
                  onSave={(nt, na) => void handleMetaUpdate(nt, na)}
                  onCancel={() => setEditingMeta(false)}
                />
              ) : (
                <>
                  <h2
                    onClick={() => setEditingMeta(true)}
                    title="Click to edit title or author"
                    className="text-lg font-semibold tracking-tight text-[var(--c-ink)] cursor-pointer hover:underline"
                  >
                    {title}
                  </h2>
                  <p
                    onClick={() => setEditingMeta(true)}
                    className="text-xs text-[var(--c-ink-2)] cursor-pointer hover:text-[var(--c-ink)]"
                  >
                    {author || "Click to add author"}
                  </p>
                </>
              )}
            </div>

            <div className="flex items-center gap-1">
              {onOpenSettingsDrawer && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={onOpenSettingsDrawer}
                  className="lg:hidden"
                  title={STRINGS.studio.settingsDrawer}
                >
                  <SlidersHorizontal className="h-3.5 w-3.5" />
                </Button>
              )}
              <Button
                size="sm"
                variant="ghost"
                onClick={onRemove}
                title={STRINGS.studio.removeBook}
                aria-label={STRINGS.studio.removeBook}
              >
                <Trash2 className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">{STRINGS.studio.replaceBook}</span>
              </Button>
            </div>
          </div>
        </div>
      </div>

      {/* Row-by-Row Book Options */}
      <div className="divide-y divide-[var(--c-border)] border-y border-[var(--c-border)]">
        {!draft.is_subtitle && !draft.is_timestamp_text && (
          <button
            type="button"
            onClick={onOpenChapters}
            className="flex w-full items-center justify-between gap-4 py-3 text-left transition-colors hover:bg-[var(--c-hover)] px-1 cursor-pointer"
          >
            <div className="flex items-center gap-3 min-w-0">
              <Layers className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" />
              <div className="min-w-0">
                <div className="text-[13.5px] font-medium text-[var(--c-ink)]">
                  {STRINGS.studio.chaptersAndText}
                </div>
                <div className="text-xs text-[var(--c-ink-3)]">
                  {t(STRINGS.studio.chaptersSelected, {
                    selected: enabledChapters.length,
                    total: draft.chapters.length,
                  })}
                </div>
              </div>
            </div>
            <span className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-[var(--c-ink-2)]">
              Review
              <ChevronRight className="h-4 w-4" />
            </span>
          </button>
        )}

        <button
          type="button"
          onClick={onOpenVoicePicker}
          className="flex w-full items-center justify-between gap-4 py-3 text-left transition-colors hover:bg-[var(--c-hover)] px-1 cursor-pointer"
        >
          <div className="flex items-center gap-3 min-w-0">
            <Mic2 className="h-4 w-4 shrink-0 text-[var(--c-accent)]" />
            <div className="min-w-0">
              <div className="text-[13.5px] font-medium text-[var(--c-ink)]">
                Narrator Voice
              </div>
              <div className="truncate text-xs text-[var(--c-ink-3)]">
                {activeVoiceLabel}
              </div>
            </div>
          </div>
          <span className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-[var(--c-accent)]">
            Change
            <ChevronRight className="h-4 w-4" />
          </span>
        </button>

        <button
          type="button"
          onClick={onOpenSpeakersAndDetails}
          className="flex w-full items-center justify-between gap-4 py-3 text-left transition-colors hover:bg-[var(--c-hover)] px-1 cursor-pointer"
        >
          <div className="flex items-center gap-3 min-w-0">
            <Users className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" />
            <div className="min-w-0">
              <div className="text-[13.5px] font-medium text-[var(--c-ink)]">
                {STRINGS.studio.bookDetails}
              </div>
              <div className="text-xs text-[var(--c-ink-3)]">
                Assign character voices or custom word pronunciations for this book.
              </div>
            </div>
          </div>
          <span className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-[var(--c-ink-2)]">
            Configure
            <ChevronRight className="h-4 w-4" />
          </span>
        </button>
      </div>

      {/* Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <Button
          size="md"
          variant="secondary"
          disabled={submitting !== null || draft.is_subtitle || draft.is_timestamp_text}
          onClick={onListenOnly}
          title="Open in Reader immediately without saving any audio, text, or history"
        >
          <Radio className="h-4 w-4 text-[var(--c-accent)]" />
          {submitting === "listen" ? "Opening..." : "Listen Only"}
        </Button>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="md"
            variant="secondary"
            disabled={submitting !== null}
            onClick={onAddToQueue}
          >
            <ListPlus className="h-4 w-4" />
            {submitting === "queue" ? "Queueing..." : STRINGS.studio.addToQueue}
          </Button>
          <Button
            size="md"
            variant="accent"
            disabled={submitting !== null}
            onClick={onStartLive}
          >
            <Headphones className="h-4 w-4" />
            {submitting === "live" ? "Starting..." : STRINGS.studio.startListenLive}
          </Button>
        </div>
      </div>
    </section>
  );
}

function MetaInlineEditor({
  initialTitle,
  initialAuthor,
  onSave,
  onCancel,
}: {
  initialTitle: string;
  initialAuthor: string;
  onSave: (title: string, author: string) => void;
  onCancel: () => void;
}) {
  const [tVal, setTVal] = useState(initialTitle);
  const [aVal, setAVal] = useState(initialAuthor);

  return (
    <div className="space-y-2 pt-1">
      <Input
        value={tVal}
        onChange={(e) => setTVal(e.target.value)}
        placeholder="Book title"
        className="h-8 text-sm font-semibold"
      />
      <Input
        value={aVal}
        onChange={(e) => setAVal(e.target.value)}
        placeholder="Author"
        className="h-8 text-xs"
      />
      <div className="flex gap-1.5">
        <Button
          size="sm"
          variant="primary"
          onClick={() => onSave(tVal.trim() || initialTitle, aVal.trim())}
        >
          Save
        </Button>
        <Button size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}
