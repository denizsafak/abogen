import { useRef, useState } from "react";
import {
  BookOpen,
  Clock,
  Headphones,
  ImagePlus,
  Layers,
  ListPlus,
  Mic2,
  SlidersHorizontal,
  Trash2,
  Users,
} from "lucide-react";
import { api, type DraftDTO } from "../../api/client";
import { STRINGS, t } from "../../i18n/strings";
import { BookCover } from "../books/BookCover";
import { Badge, Button, Card, Input } from "../ui";
import { estimateDurationSeconds, formatEstimatedDuration } from "./chapterUtils";

export interface StagedBookCardProps {
  draft: DraftDTO;
  activeVoiceLabel: string;
  speed: number;
  submitting: "live" | "queue" | null;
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
 * Well-structured staged book workspace card showing cover, metadata,
 * chapter selection summary, estimated duration, active voice pill,
 * and clear primary/secondary generation actions.
 */
export function StagedBookCard({
  draft,
  activeVoiceLabel,
  speed,
  submitting,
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
    draft.metadata_tags?.title || draft.original_filename.replace(/\.[^.]+$/, "") || "Untitled Book"
  );
  const author = String(draft.metadata_tags?.artist || draft.metadata_tags?.album_artist || "");
  const enabledChapters = draft.chapters.filter((c) => c.enabled);
  const selectedChars = enabledChapters.reduce(
    (acc, c) => acc + (c.characters || c.text?.length || 0),
    0
  );
  const effectiveChars = selectedChars > 0 ? selectedChars : draft.total_characters;
  const estDuration = formatEstimatedDuration(estimateDurationSeconds(effectiveChars, speed));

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
    <Card className="p-5 space-y-5">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
        {/* Interactive Cover Art */}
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

        {/* Metadata & Summaries */}
        <div className="min-w-0 flex-1 space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="accent">{STRINGS.studio.stagedReady}</Badge>
                <Badge>{draft.source_type.toUpperCase()}</Badge>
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
                    className="text-xs text-[var(--c-ink-2)] cursor-pointer"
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

          <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--c-ink-2)]">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--c-border)] bg-[var(--c-elevated)]/60 px-3 py-1">
              <BookOpen className="h-3.5 w-3.5 text-[var(--c-ink-3)]" />
              {draft.is_subtitle || draft.is_timestamp_text
                ? `${draft.subtitle_count} timed cues`
                : t(STRINGS.studio.chaptersSelected, {
                    selected: enabledChapters.length,
                    total: draft.chapters.length,
                  })}
            </span>

            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--c-border)] bg-[var(--c-elevated)]/60 px-3 py-1">
              <Clock className="h-3.5 w-3.5 text-[var(--c-ink-3)]" />
              {t(STRINGS.studio.estimatedDuration, { duration: estDuration })}
            </span>

            <button
              type="button"
              onClick={onOpenVoicePicker}
              className="inline-flex items-center gap-1.5 rounded-full border border-[var(--c-accent)]/35 bg-[var(--c-accent-soft)] px-3 py-1 font-medium text-[var(--c-accent)] hover:brightness-105 cursor-pointer"
            >
              <Mic2 className="h-3.5 w-3.5" />
              <span>{activeVoiceLabel}</span>
            </button>
          </div>
        </div>
      </div>

      {/* Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 border-t border-[var(--c-border)] pt-4">
        <div className="flex flex-wrap items-center gap-2">
          {!draft.is_subtitle && !draft.is_timestamp_text && (
            <Button size="sm" variant="secondary" onClick={onOpenChapters}>
              <Layers className="h-3.5 w-3.5" />
              {STRINGS.studio.chaptersAndText}
            </Button>
          )}
          <Button size="sm" variant="secondary" onClick={onOpenSpeakersAndDetails}>
            <Users className="h-3.5 w-3.5" />
            {STRINGS.studio.bookDetails}
          </Button>
        </div>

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
    </Card>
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
  const [title, setTitle] = useState(initialTitle);
  const [author, setAuthor] = useState(initialAuthor);

  return (
    <div className="space-y-2 pt-1">
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <Input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Book title"
          className="h-8 text-xs"
        />
        <Input
          value={author}
          onChange={(e) => setAuthor(e.target.value)}
          placeholder="Author name"
          className="h-8 text-xs"
        />
      </div>
      <div className="flex gap-1.5">
        <Button size="sm" variant="primary" onClick={() => onSave(title, author)}>
          Save
        </Button>
        <Button size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}
