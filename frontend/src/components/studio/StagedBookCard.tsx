import { useRef, useState } from "react";
import {
  ChevronRight,
  Clock,
  Headphones,
  ImagePlus,
  Layers,
  ListPlus,
  Loader2,
  Mic2,
  Pencil,
  Radio,
  SlidersHorizontal,
  Trash2,
  Users,
} from "lucide-react";
import { api, type DraftDTO } from "../../api/client";
import { STRINGS, t } from "../../i18n/strings";
import { BookCover } from "../books/BookCover";
import { Alert, Badge, Button, Input } from "../ui";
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
  const [coverBusy, setCoverBusy] = useState(false);
  const [coverError, setCoverError] = useState<string | null>(null);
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

  const handleCoverFile = async (file: File | undefined) => {
    if (!file || coverBusy) return;
    setCoverBusy(true);
    setCoverError(null);
    try {
      const updated = await api.uploadDraftCover(draft.id, file);
      setCoverStamp((c) => c + 1);
      onDraftUpdated(updated);
    } catch (err) {
      setCoverError(
        err instanceof Error ? err.message : "Could not upload the cover image.",
      );
    } finally {
      setCoverBusy(false);
    }
  };

  return (
    <section className="space-y-5">
      {/* Header Summary */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
        <div className="relative group shrink-0 self-start">
          <BookCover title={title} author={author} coverUrl={coverUrl} size="lg" />
          <button
            type="button"
            disabled={coverBusy}
            onClick={() => {
              setCoverError(null);
              coverInputRef.current?.click();
            }}
            title="Upload custom cover image"
            aria-label={
              coverBusy ? "Uploading cover image" : "Upload custom cover image"
            }
            aria-busy={coverBusy || undefined}
            className="absolute inset-0 flex min-h-11 min-w-11 items-center justify-center rounded-lg bg-[var(--c-ink)]/45 text-[var(--c-surface)] opacity-100 transition-all cursor-pointer ds-focus disabled:cursor-not-allowed disabled:opacity-60 md:bg-transparent md:opacity-0 md:group-hover:bg-[var(--c-ink)]/55 md:group-hover:opacity-100 md:group-focus-within:bg-[var(--c-ink)]/55 md:group-focus-within:opacity-100 motion-reduce:transition-none"
          >
            {coverBusy ? (
              <Loader2 className="h-5 w-5 animate-spin motion-reduce:animate-none" />
            ) : (
              <ImagePlus className="h-5 w-5" />
            )}
          </button>
          <input
            ref={coverInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp"
            className="hidden"
            disabled={coverBusy}
            onChange={async (e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              await handleCoverFile(file);
            }}
          />
        </div>

        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="accent">{STRINGS.studio.stagedReady}</Badge>
                <Badge>{draft.source_type.toUpperCase()}</Badge>
                <span className="inline-flex items-center gap-1 text-xs tabular-nums text-[var(--c-ink-3)]">
                  <Clock className="h-3 w-3" aria-hidden="true" />
                  {t(STRINGS.studio.estimatedDuration, { duration: estDuration })}
                </span>
              </div>

              {editingMeta ? (
                <MetaInlineEditor
                  initialTitle={title}
                  initialAuthor={author}
                  onSave={handleMetaUpdate}
                  onCancel={() => setEditingMeta(false)}
                />
              ) : (
                <div className="flex items-start gap-1">
                  <div className="min-w-0">
                    <h2 className="text-lg font-semibold tracking-tight text-[var(--c-ink)]">
                      {title}
                    </h2>
                    <p className="text-xs text-[var(--c-ink-2)]">
                      {author || "No author added yet."}
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="min-h-11 min-w-11 shrink-0 px-2 sm:min-h-0 sm:min-w-0"
                    aria-label="Edit title and author"
                    title="Edit title and author"
                    onClick={() => setEditingMeta(true)}
                  >
                    <Pencil className="h-3.5 w-3.5" />
                  </Button>
                </div>
              )}
            </div>

            <div className="flex items-center gap-1">
              {onOpenSettingsDrawer && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={onOpenSettingsDrawer}
                  className="min-h-11 min-w-11 lg:hidden"
                  title={STRINGS.studio.settingsDrawer}
                  aria-label={STRINGS.studio.settingsDrawer}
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
                className="min-h-11 sm:min-h-0"
              >
                <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                <span className="hidden sm:inline">{STRINGS.studio.removeBook}</span>
              </Button>
            </div>
          </div>
          {coverError && (
            <Alert tone="danger" title="Could not upload cover">
              {coverError}
            </Alert>
          )}
        </div>
      </div>

      {/* Row-by-Row Book Options */}
      <div className="divide-y divide-[var(--c-border)] border-y border-[var(--c-border)]">
        {!draft.is_subtitle && !draft.is_timestamp_text && (
          <button
            type="button"
            onClick={onOpenChapters}
            className="flex min-h-11 w-full items-center justify-between gap-4 rounded-md px-1 py-3 text-left transition-colors hover:bg-[var(--c-hover)] ds-focus cursor-pointer"
          >
            <div className="flex items-center gap-3 min-w-0">
              <Layers className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
              <div className="min-w-0">
                <div className="text-[13.5px] font-medium text-[var(--c-ink)]">
                  {STRINGS.studio.chaptersAndText}
                </div>
                <div className="text-xs tabular-nums text-[var(--c-ink-3)]">
                  {t(STRINGS.studio.chaptersSelected, {
                    selected: enabledChapters.length,
                    total: draft.chapters.length,
                  })}
                </div>
              </div>
            </div>
            <span className="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-[var(--c-ink-2)]">
              Review
              <ChevronRight className="h-4 w-4" aria-hidden="true" />
            </span>
          </button>
        )}

        <button
          type="button"
          onClick={onOpenVoicePicker}
          className="flex min-h-11 w-full items-center justify-between gap-4 rounded-md px-1 py-3 text-left transition-colors hover:bg-[var(--c-hover)] ds-focus cursor-pointer"
        >
          <div className="flex items-center gap-3 min-w-0">
            <Mic2 className="h-4 w-4 shrink-0 text-[var(--c-accent)]" aria-hidden="true" />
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
            <ChevronRight className="h-4 w-4" aria-hidden="true" />
          </span>
        </button>

        <button
          type="button"
          onClick={onOpenSpeakersAndDetails}
          className="flex min-h-11 w-full items-center justify-between gap-4 rounded-md px-1 py-3 text-left transition-colors hover:bg-[var(--c-hover)] ds-focus cursor-pointer"
        >
          <div className="flex items-center gap-3 min-w-0">
            <Users className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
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
            <ChevronRight className="h-4 w-4" aria-hidden="true" />
          </span>
        </button>
      </div>

      {/* Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <Button
          size="md"
          variant="secondary"
          disabled={submitting !== null || draft.is_subtitle || draft.is_timestamp_text}
          aria-busy={submitting === "listen" || undefined}
          className="min-h-11 sm:min-h-0"
          onClick={onListenOnly}
          title="Open in Reader immediately without saving any audio, text, or history"
        >
          <Radio className="h-4 w-4 text-[var(--c-accent)]" aria-hidden="true" />
          {submitting === "listen" ? "Opening..." : "Listen Only"}
        </Button>

        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="md"
            variant="secondary"
            disabled={submitting !== null}
            aria-busy={submitting === "queue" || undefined}
            className="min-h-11 sm:min-h-0"
            onClick={onAddToQueue}
          >
            <ListPlus className="h-4 w-4" aria-hidden="true" />
            {submitting === "queue" ? "Queueing..." : STRINGS.studio.addToQueue}
          </Button>
          <Button
            size="md"
            variant="accent"
            disabled={submitting !== null}
            aria-busy={submitting === "live" || undefined}
            className="min-h-11 sm:min-h-0"
            onClick={onStartLive}
          >
            <Headphones className="h-4 w-4" aria-hidden="true" />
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
  onSave: (title: string, author: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [tVal, setTVal] = useState(initialTitle);
  const [aVal, setAVal] = useState(initialAuthor);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (saving) return;
    setSaving(true);
    setError(null);
    try {
      await onSave(tVal.trim() || initialTitle, aVal.trim());
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not update book details.",
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <form className="w-full space-y-2 pt-1" onSubmit={(e) => void handleSubmit(e)}>
      <div className="space-y-1">
        <label
          htmlFor="staged-book-title"
          className="block text-[11px] font-medium text-[var(--c-ink-2)]"
        >
          Title
        </label>
        <Input
          id="staged-book-title"
          value={tVal}
          onChange={(e) => setTVal(e.target.value)}
          placeholder="Book title"
          aria-label="Book title"
          className="text-sm font-semibold"
          autoFocus
        />
      </div>
      <div className="space-y-1">
        <label
          htmlFor="staged-book-author"
          className="block text-[11px] font-medium text-[var(--c-ink-2)]"
        >
          Author
        </label>
        <Input
          id="staged-book-author"
          value={aVal}
          onChange={(e) => setAVal(e.target.value)}
          placeholder="Author"
          aria-label="Author"
          className="text-xs"
        />
      </div>
      {error && (
        <Alert tone="danger" title="Could not update book details">
          {error}
        </Alert>
      )}
      <div className="flex flex-wrap gap-1.5">
        <Button
          type="submit"
          size="sm"
          variant="primary"
          disabled={saving}
          aria-busy={saving || undefined}
          className="min-h-11 sm:min-h-0"
        >
          {saving ? "Saving..." : "Save"}
        </Button>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={saving}
          className="min-h-11 sm:min-h-0"
          onClick={onCancel}
        >
          Cancel
        </Button>
      </div>
    </form>
  );
}
