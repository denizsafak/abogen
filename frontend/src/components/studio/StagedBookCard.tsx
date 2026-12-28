import { useRef, useState } from "react";
import {
  ChevronRight,
  FolderOpen,
  FolderPlus,
  Headphones,
  ImagePlus,
  Layers,
  ListPlus,
  Loader2,
  Mic2,
  Pencil,
  SlidersHorizontal,
  Trash2,
  Users,
} from "lucide-react";
import { api, type BookFolderInfo, type DraftDTO } from "../../api/client";
import { STRINGS } from "../../i18n/strings";
import { resolveBookTheme } from "../../lib/bookTheme";
import { BookCover } from "../books/BookCover";
import { FolderPicker } from "../FolderPicker";
import {
  Alert,
  Button,
  Card,
  Input,
  Select,
} from "../ui";
import { GenderIcon, LanguageFlagIcon } from "../voices/VoiceIcons";
import { estimateDurationSeconds, formatEstimatedDuration } from "./chapterUtils";

export interface SaveLocationOption {
  value: string;
  label: string;
}

export interface StagedBookCardProps {
  draft: DraftDTO;
  activeVoiceLabel: string;
  voiceId?: string;
  voiceLanguage?: string;
  voiceLanguageLabel?: string;
  speed: number;
  submitting: "live" | "queue" | null;
  saveLocationValue: string;
  saveLocationOptions: SaveLocationOption[];
  onSaveLocationChange: (value: string) => void;
  libraryFolder: BookFolderInfo | null;
  outputFolder: string;
  onOutputFolderChange: (path: string) => void;
  speakerSummary?: string;
  onCreateDefaultFolder: () => Promise<void>;
  creatingFolder?: boolean;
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
 * Clean, single-purpose Book View for the Create studio.
 * Organizes cover/metadata, row-by-row preparation steps (Chapters, Voice,
 * Characters & Pronunciations), a single Save location dropdown (with
 * Library as one option alongside all standard save modes), and a focused
 * 2-action footer inside one flat themed card.
 */
export function StagedBookCard({
  draft,
  activeVoiceLabel,
  voiceId = "",
  voiceLanguage = "en-US",
  voiceLanguageLabel,
  speed,
  submitting,
  saveLocationValue,
  saveLocationOptions,
  onSaveLocationChange,
  libraryFolder,
  outputFolder,
  onOutputFolderChange,
  speakerSummary = "Single narrator",
  onCreateDefaultFolder,
  creatingFolder = false,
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

  const isSubtitle = draft.is_subtitle || draft.is_timestamp_text;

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

  const cleanVoiceLabel = activeVoiceLabel.replace(/^(?:profile|speaker):/, "");
  const isProfileVoice =
    voiceId.startsWith("profile:") || voiceId.startsWith("speaker:");
  const speedText = `${speed.toFixed(2).replace(/\.?0+$/, "")}x`;
  const bookTheme = resolveBookTheme({
    title,
    author,
    extension: draft.source_type,
  });
  const metaParts = [
    draft.source_type.toUpperCase(),
    `Est. ${estDuration}`,
    !isSubtitle ? `${enabledChapters.length} of ${draft.chapters.length} chapters` : "",
  ].filter(Boolean);

  const outputFolderName = outputFolder
    ? outputFolder.split(/[\\/]/).filter(Boolean).pop() || outputFolder
    : "";
  const selectedSaveOption = saveLocationOptions.find(
    (opt) => opt.value === saveLocationValue,
  );

  const destinationSummary = (() => {
    if (saveLocationValue === "library") {
      return libraryFolder
        ? `Saves to ${libraryFolder.name} (Library)`
        : "No library folder linked yet";
    }
    if (saveLocationValue === "choose_output_folder") {
      return outputFolderName
        ? `Saves to ${outputFolderName}`
        : "Choose an output folder";
    }
    if (saveLocationValue === "save_next_to_input") return "Saves next to book file";
    if (saveLocationValue === "save_to_desktop") return "Saves to Desktop";
    return selectedSaveOption?.label || "Uses configured save location";
  })();

  return (
    <Card data-book-theme={bookTheme.id} className="overflow-hidden">
      {/* Band 1: Book Identity Header */}
      <div className="p-5">
        <div className="flex items-start gap-5">
          <div className="relative group shrink-0 self-start">
            <BookCover
              title={title}
              author={author}
              coverUrl={coverUrl}
              extension={draft.source_type}
              themeId={bookTheme.id}
              size="lg"
            />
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
              className="absolute inset-0 flex min-h-11 min-w-11 items-center justify-center rounded-md bg-[var(--c-ink)]/45 text-[var(--c-surface)] opacity-100 transition-all cursor-pointer ds-focus disabled:cursor-not-allowed disabled:opacity-60 md:bg-transparent md:opacity-0 md:group-hover:bg-[var(--c-ink)]/55 md:group-hover:opacity-100 md:group-focus-within:bg-[var(--c-ink)]/55 md:group-focus-within:opacity-100 motion-reduce:transition-none"
            >
              {coverBusy ? (
                <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" />
              ) : (
                <ImagePlus className="h-4 w-4" />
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
              <div className="min-w-0 flex-1 space-y-1">
                {editingMeta ? (
                  <MetaInlineEditor
                    initialTitle={title}
                    initialAuthor={author}
                    onSave={handleMetaUpdate}
                    onCancel={() => setEditingMeta(false)}
                  />
                ) : (
                  <>
                    <div className="flex items-center gap-1">
                      <h2 className="truncate text-lg font-semibold tracking-tight text-[var(--c-ink)]">
                        {title}
                      </h2>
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
                    <p className="truncate text-[13px] text-[var(--c-ink-2)]">
                      {author || "No author"}
                    </p>
                    <p className="text-xs tabular-nums text-[var(--c-ink-3)]">
                      {metaParts.join(" · ")}
                    </p>
                  </>
                )}
              </div>

              <div className="flex shrink-0 items-center gap-1">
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
      </div>

      {/* Band 2: Row-by-Row Setup List */}
      <div className="divide-y divide-[var(--c-border)] border-t border-[var(--c-border)]">
        {!isSubtitle && (
          <button
            type="button"
            onClick={onOpenChapters}
            className="flex min-h-12 w-full cursor-pointer items-center justify-between gap-4 px-5 py-3.5 text-left transition-colors hover:bg-[var(--c-hover)] ds-focus"
          >
            <span className="flex min-w-0 items-center gap-3">
              <Layers className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
              <span className="text-[13.5px] font-medium text-[var(--c-ink)]">
                Chapters
              </span>
            </span>
            <span className="flex shrink-0 items-center gap-2">
              <span className="tabular-nums text-xs text-[var(--c-ink-2)]">
                {enabledChapters.length} / {draft.chapters.length} selected
              </span>
              <ChevronRight className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
            </span>
          </button>
        )}

        <button
          type="button"
          onClick={onOpenVoicePicker}
          className="flex min-h-12 w-full cursor-pointer items-center justify-between gap-4 px-5 py-3.5 text-left transition-colors hover:bg-[var(--c-hover)] ds-focus"
        >
          <span className="flex min-w-0 items-center gap-3">
            <Mic2 className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
            <span className="text-[13.5px] font-medium text-[var(--c-ink)]">
              Voice
            </span>
          </span>
          <span className="flex min-w-0 items-center gap-2">
            {isProfileVoice ? (
              <GenderIcon gender="Mixed" className="h-3.5 w-3.5" decorative />
            ) : (
              <LanguageFlagIcon
                code={voiceLanguage}
                label={voiceLanguageLabel}
                decorative
              />
            )}
            <span className="truncate text-xs text-[var(--c-ink-2)]">
              {cleanVoiceLabel} · {speedText}
            </span>
            <ChevronRight className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
          </span>
        </button>

        <button
          type="button"
          onClick={onOpenSpeakersAndDetails}
          className="flex min-h-12 w-full cursor-pointer items-center justify-between gap-4 px-5 py-3.5 text-left transition-colors hover:bg-[var(--c-hover)] ds-focus"
        >
          <span className="flex min-w-0 items-center gap-3">
            <Users className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
            <span className="text-[13.5px] font-medium text-[var(--c-ink)]">
              {STRINGS.studio.bookDetails}
            </span>
          </span>
          <span className="flex min-w-0 items-center gap-2">
            <span className="truncate text-xs text-[var(--c-ink-3)]">
              {speakerSummary}
            </span>
            <ChevronRight className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
          </span>
        </button>
      </div>

      {/* Band 3: Single Save Location Dropdown */}
      <div className="space-y-2.5 border-t border-[var(--c-border)] px-5 py-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <label
            htmlFor="staged-save-location"
            className="flex items-center gap-3 text-[13.5px] font-medium text-[var(--c-ink)]"
          >
            <FolderOpen className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
            Save location
          </label>
          <Select
            id="staged-save-location"
            value={saveLocationValue}
            onChange={(e) => onSaveLocationChange(e.target.value)}
            aria-label="Save location"
            className="w-full sm:w-64"
          >
            {saveLocationOptions.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </Select>
        </div>

        {saveLocationValue === "library" ? (
          libraryFolder ? (
            <p
              className="truncate font-mono text-[11px] text-[var(--c-ink-3)] sm:pl-7"
              title={libraryFolder.path}
            >
              {libraryFolder.path}
            </p>
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-3 sm:pl-7">
              <p className="text-xs text-[var(--c-ink-3)]">
                No library folder linked yet.
              </p>
              <Button
                size="sm"
                variant="secondary"
                disabled={creatingFolder}
                aria-busy={creatingFolder || undefined}
                onClick={() => void onCreateDefaultFolder()}
                className="min-h-11 sm:min-h-0"
              >
                {creatingFolder ? (
                  <Loader2
                    className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                    aria-hidden="true"
                  />
                ) : (
                  <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {STRINGS.library.createDefaultLibrary}
              </Button>
            </div>
          )
        ) : saveLocationValue === "choose_output_folder" ? (
          <div className="sm:pl-7">
            <FolderPicker
              value={outputFolder}
              onChange={onOutputFolderChange}
              placeholder="Choose output folder..."
              buttonLabel="Browse"
              allowClear
              modalTitle="Choose output folder"
            />
          </div>
        ) : (
          <p className="text-xs text-[var(--c-ink-3)] sm:pl-7">
            {saveLocationValue === "save_next_to_input"
              ? "Saves beside the original book file."
              : saveLocationValue === "save_to_desktop"
                ? "Saves directly to your Desktop."
                : "Uses your configured save location."}
          </p>
        )}
      </div>

      {/* Band 4: Action Footer */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--c-border)] bg-[var(--c-canvas)]/45 px-5 py-3.5">
        <p className="min-w-0 truncate text-xs text-[var(--c-ink-3)]" title={destinationSummary}>
          {destinationSummary}
        </p>
        <div className="flex flex-wrap items-center justify-end gap-2.5">
          <Button
            size="md"
            variant="secondary"
            disabled={submitting !== null}
            aria-busy={submitting === "queue" || undefined}
            className="min-h-11 sm:min-h-0"
            onClick={onAddToQueue}
          >
            {submitting === "queue" ? (
              <Loader2
                className="h-4 w-4 animate-spin motion-reduce:animate-none"
                aria-hidden="true"
              />
            ) : (
              <ListPlus className="h-4 w-4" aria-hidden="true" />
            )}
            {submitting === "queue" ? "Queueing..." : STRINGS.studio.addToQueue}
          </Button>
          <Button
            size="md"
            variant="primary"
            disabled={submitting !== null}
            aria-busy={submitting === "live" || undefined}
            className="min-h-11 sm:min-h-0"
            onClick={onStartLive}
          >
            {submitting === "live" ? (
              <Loader2
                className="h-4 w-4 animate-spin motion-reduce:animate-none"
                aria-hidden="true"
              />
            ) : (
              <Headphones className="h-4 w-4" aria-hidden="true" />
            )}
            {submitting === "live" ? "Starting..." : "Create & Open Reader"}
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
