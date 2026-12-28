import { useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  BookOpen,
  ChevronDown,
  Clock,
  Download,
  FolderOpen,
  Headphones,
  Loader2,
  Mic2,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Send,
  SlidersHorizontal,
  Square,
} from "lucide-react";
import { api } from "../api/client";
import { BookCover } from "../components/books/BookCover";
import {
  Alert,
  Badge,
  Button,
  ButtonLink,
  IconButton,
  LoadingState,
  Popover,
  ProgressBar,
  StatusBadge,
  buttonClassName,
  cn,
  useDialog,
} from "../components/ui";
import { VoicePickerModal } from "../components/voices/VoicePickerModal";
import { STRINGS } from "../i18n/strings";
import { useBookPlayerCore } from "../lib/bookPlayer";
import { errorMessage } from "../lib/errors";
import { formatClockTime, formatDuration, formatShortDate } from "../lib/format";
import { invalidateActivity } from "../lib/queryInvalidation";
import { useSettings } from "../lib/settings";
import { useToast } from "../lib/toast";

const EXPORT_ITEM_CLASS =
  "flex w-full items-center gap-2 rounded-concentric px-2.5 py-2 text-left text-[13px] text-[var(--c-ink)] transition-colors hover:bg-[var(--c-hover)] ds-focus cursor-pointer";

function errorStatus(error: unknown): number | undefined {
  if (!error || typeof error !== "object" || !("status" in error)) return undefined;
  const status = (error as { status?: unknown }).status;
  return typeof status === "number" ? status : undefined;
}

/**
 * Redesigned editorial Book Detail page synchronized with backend playback progress
 * so Resume, Pause, Read & Listen, and chapter playback match the Library view.
 */
export function BookDetailPage() {
  const { jobId } = useParams<{ jobId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { activeBook, playing, togglePlay, loadBook, getBookProgress } =
    useBookPlayerCore();
  const { success, error: toastError } = useToast();
  const { confirm } = useDialog();
  const { values: settingValues } = useSettings();

  const [exportOpen, setExportOpen] = useState(false);
  const [voiceTargetChapter, setVoiceTargetChapter] = useState<number | null>(
    null,
  );
  const [busyChapter, setBusyChapter] = useState<number | null>(null);
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const actionLockRef = useRef(false);
  const chapterBusyRef = useRef(false);

  const retryUnlessNotFound = (failureCount: number, error: unknown) =>
    errorStatus(error) === 404 ? false : failureCount < 1;

  const {
    data: job,
    isLoading: jobLoading,
    isError: jobError,
    error: jobQueryError,
    isFetching: jobFetching,
    refetch: refetchJob,
  } = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => api.getJob(jobId!),
    enabled: Boolean(jobId),
    retry: retryUnlessNotFound,
  });

  const {
    data: chaptersData,
    isLoading: chaptersLoading,
    isError: chaptersError,
    error: chaptersQueryError,
    isFetching: chaptersFetching,
    refetch: refetchChapters,
  } = useQuery({
    queryKey: ["job-chapters", jobId],
    queryFn: () => api.getJobChapters(jobId!),
    enabled: Boolean(jobId),
    retry: retryUnlessNotFound,
  });

  const { data: caps } = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.getCapabilities,
    staleTime: 60_000,
  });

  const backLink = (
    <Link
      to="/library"
      className="inline-flex min-h-11 items-center gap-1.5 rounded-md px-1.5 text-xs font-medium text-[var(--c-ink-2)] ds-focus hover:text-[var(--c-ink)] sm:min-h-0"
    >
      <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
      Back to {STRINGS.nav.library}
    </Link>
  );

  if (!jobId) {
    return (
      <div className="mx-auto max-w-4xl space-y-6">
        <div className="flex items-center justify-between gap-2">{backLink}</div>
        <Alert tone="danger" title="Audiobook not found">
          <p>No audiobook was selected. Return to the Library and choose a book.</p>
        </Alert>
      </div>
    );
  }

  if (jobLoading && !job) {
    return (
      <div className="mx-auto max-w-4xl py-16">
        <LoadingState label="Loading audiobook..." className="py-16" />
      </div>
    );
  }

  if (jobError || !job) {
    const status = errorStatus(jobQueryError);
    const notFound = status === 404;
    const errorTitle = notFound ? "Audiobook not found" : "Could not load audiobook";
    const errorText = notFound
      ? "This audiobook could not be found. It may have been removed or never existed."
      : errorMessage(jobQueryError, "This audiobook could not be loaded.");
    return (
      <div className="mx-auto max-w-4xl space-y-6">
        <div className="flex items-center justify-between gap-2">{backLink}</div>
        <Alert
          tone="danger"
          title={errorTitle}
          action={
            <div className="flex flex-wrap items-center gap-2">
              <Button
                size="sm"
                variant="secondary"
                disabled={jobFetching}
                onClick={() => void refetchJob()}
              >
                {jobFetching && (
                  <Loader2
                    className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                    aria-hidden="true"
                  />
                )}
                Try again
              </Button>
              <ButtonLink to="/library" size="sm" variant="secondary">
                Back to {STRINGS.nav.library}
              </ButtonLink>
            </div>
          }
        >
          <p>{errorText}</p>
        </Alert>
      </div>
    );
  }

  const refresh = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["job", job.id] }),
      queryClient.invalidateQueries({ queryKey: ["job-chapters", job.id] }),
      invalidateActivity(queryClient),
    ]);
  };

  const st = job.state.status;
  const isActive = st === "pending" || st === "running" || st === "paused";
  const meta = job.book_meta;
  const title = meta?.title || job.original_filename || "Untitled Book";
  const author = meta?.author || "";
  const chapters = chaptersData?.chapters ?? [];
  const chapterCount = chapters.length || meta?.chapter_count || 0;

  const absIntegration = ((settingValues.integrations as
    | Record<string, Record<string, unknown>>
    | undefined)?.audiobookshelf ?? {}) as Record<string, unknown>;
  const absConfigured = Boolean(
    String(absIntegration.base_url ?? "").trim() &&
      (Boolean(absIntegration.api_token_set) ||
        String(absIntegration.api_token ?? "").trim()) &&
      String(absIntegration.library_id ?? "").trim(),
  );
  const audiobookshelfReady = Boolean(absIntegration.enabled) && absConfigured;

  const bookId = `job:${job.id}`;
  const saved = getBookProgress(bookId, {
    jobId: job.id,
    audioPath: job.result.audio_path,
  });
  const totalDur =
    saved?.duration_seconds && saved.duration_seconds > 0
      ? saved.duration_seconds
      : meta?.duration_seconds ?? 0;
  const hasResume =
    !isActive &&
    Boolean(saved) &&
    (saved?.position_seconds ?? 0) > 2 &&
    !saved?.completed &&
    (totalDur <= 0 || (saved?.position_seconds ?? 0) < totalDur - 5);
  const listenRatio =
    hasResume && saved && totalDur > 0
      ? Math.min(0.99, Math.max(0.01, saved.position_seconds / totalDur))
      : 0;
  const isPlayingThis =
    playing &&
    (activeBook?.jobId === job.id ||
      activeBook?.id === bookId ||
      (Boolean(job.result.audio_path) &&
        activeBook?.audioPath === job.result.audio_path));

  const startPlayback = (explicitStartTime?: number) => {
    loadBook(
      {
        id: bookId,
        bookId,
        jobId: job.id,
        audioPath: job.result.audio_path ?? undefined,
        readable: st === "completed" || st === "running" || st === "paused",
        title,
        author,
        coverUrl: `/api/jobs/${encodeURIComponent(job.id)}/cover`,
        audioUrl: job.result.audio_path
          ? `/api/jobs/${encodeURIComponent(job.id)}/artifacts/audio`
          : null,
        isLive: isActive,
      },
      {
        autoPlay: true,
        ...(typeof explicitStartTime === "number"
          ? { startTime: explicitStartTime }
          : {}),
      },
    );
  };

  const runAction = async (
    action: string,
    run: () => Promise<void>,
    failureMessage: string,
    successMessage?: string,
  ) => {
    if (actionLockRef.current) return;
    actionLockRef.current = true;
    setActionBusy(action);
    try {
      await run();
      if (successMessage) success(successMessage);
    } catch (err) {
      toastError(err instanceof Error ? err.message : failureMessage);
    } finally {
      actionLockRef.current = false;
      setActionBusy(null);
    }
  };

  const handlePause = () =>
    runAction(
      "pause",
      async () => {
        await api.pauseJob(job.id);
        await refresh();
      },
      "Could not pause this conversion.",
      "Conversion paused.",
    );

  const handleResume = () =>
    runAction(
      "resume",
      async () => {
        await api.resumeJob(job.id);
        await refresh();
      },
      "Could not resume this conversion.",
      "Conversion resumed.",
    );

  const handleCancel = async () => {
    if (actionLockRef.current) return;
    const confirmed = await confirm({
      title: "Cancel this conversion?",
      description:
        "Generation will stop immediately. Unfinished chapter audio will not be saved.",
      confirmLabel: "Cancel conversion",
      cancelLabel: "Keep converting",
      destructive: true,
    });
    if (!confirmed) return;
    await runAction(
      "cancel",
      async () => {
        await api.cancelJob(job.id);
        await refresh();
      },
      "Could not cancel this conversion.",
      "Conversion cancelled.",
    );
  };

  const handleRetry = () =>
    runAction(
      "retry",
      async () => {
        const retried = await api.retryJob(job.id);
        await invalidateActivity(queryClient);
        navigate(`/books/${encodeURIComponent(retried.id)}`);
      },
      "Could not retry this conversion.",
    );

  const handleReveal = () => {
    const audioPath = job.result.audio_path;
    setExportOpen(false);
    if (!audioPath) return;
    void runAction(
      "reveal",
      async () => {
        await api.openPath(audioPath);
      },
      "Could not open the file location.",
    );
  };

  const handleSendToAudiobookshelf = () => {
    setExportOpen(false);
    void runAction(
      "audiobookshelf",
      async () => {
        await api.sendToAudiobookshelf(job.id);
      },
      "Audiobookshelf upload failed.",
      "Uploaded to Audiobookshelf.",
    );
  };

  const handleRegenerateChapter = async (
    chapterIndex: number,
    overrides: { voice?: string; tts_provider?: string; tts_model?: string } = {},
  ) => {
    if (chapterBusyRef.current) return;
    chapterBusyRef.current = true;
    setBusyChapter(chapterIndex);
    try {
      const nextJob = await api.regenerateJobChapter(job.id, chapterIndex, overrides);
      await Promise.all([
        invalidateActivity(queryClient),
        queryClient.invalidateQueries({ queryKey: ["job-chapters", job.id] }),
      ]);
      success(`Queued updated version of "${title}".`);
      navigate(`/books/${encodeURIComponent(nextJob.id)}`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to regenerate chapter");
    } finally {
      chapterBusyRef.current = false;
      setBusyChapter(null);
    }
  };

  const handleRebuildChapter = async (chapterIndex: number) => {
    if (chapterBusyRef.current) return;
    const chapter = chapters.find((c) => c.index === chapterIndex);
    const chapterLabel = chapter?.title || `Chapter ${chapterIndex + 1}`;
    const confirmed = await confirm({
      title: `Rebuild "${chapterLabel}"?`,
      description:
        "This chapter will be re-recorded with the current voice and settings, replacing its existing audio.",
      confirmLabel: "Rebuild Chapter",
      destructive: true,
    });
    if (!confirmed) return;
    await handleRegenerateChapter(chapterIndex);
  };

  const handleVoiceOverride = async (selection: {
    providerId: string;
    modelId: string;
    voiceId: string;
    displayName: string;
  }) => {
    if (voiceTargetChapter === null) return;
    const chapterIndex = voiceTargetChapter;
    setVoiceTargetChapter(null);
    if (chapterBusyRef.current) return;
    const chapter = chapters.find((c) => c.index === chapterIndex);
    const chapterLabel = chapter?.title || `Chapter ${chapterIndex + 1}`;
    const confirmed = await confirm({
      title: `Rebuild "${chapterLabel}" with a new voice?`,
      description: `The chapter will be re-recorded with ${
        selection.displayName || selection.voiceId
      }, replacing its existing audio.`,
      confirmLabel: "Rebuild Chapter",
      destructive: true,
    });
    if (!confirmed) return;
    await handleRegenerateChapter(chapterIndex, {
      voice: selection.voiceId,
      tts_provider: selection.providerId,
      tts_model: selection.modelId,
    });
  };

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      {/* Top Breadcrumb */}
      <div className="flex items-center justify-between gap-2">{backLink}</div>

      {/* Book Summary Header */}
      <section className="space-y-5">
        <div className="flex flex-col gap-5 sm:flex-row sm:items-start">
          <BookCover
            title={title}
            author={author}
            coverUrl={`/api/jobs/${encodeURIComponent(job.id)}/cover`}
            size="lg"
            decorative
          />

          <div className="min-w-0 flex-1 space-y-3.5">
            <div className="flex flex-wrap items-center gap-2">
              {(isActive || st === "failed" || st === "cancelled") && (
                <StatusBadge status={st} />
              )}
              <Badge>{String(job.request.output_format ?? "m4b").toUpperCase()}</Badge>
              {meta?.voice_label && (
                <Badge>{meta.voice_label.replace(/^(?:profile|speaker):/, "")}</Badge>
              )}
            </div>

            <div>
              <h1 className="text-2xl font-semibold tracking-tight text-[var(--c-ink)]">
                {title}
              </h1>
              {author && (
                <p className="mt-0.5 text-sm text-[var(--c-ink-2)]">{author}</p>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs tabular-nums text-[var(--c-ink-3)]">
              <span className="inline-flex items-center gap-1.5">
                <Clock className="h-3.5 w-3.5" aria-hidden="true" />
                {formatDuration(meta?.duration_seconds)}
              </span>
              <span>{chapterCount || 1} chapters</span>
              <span>{formatShortDate(job.created_at)}</span>
            </div>

            {/* Unified Primary Actions */}
            <div className="flex flex-wrap items-center gap-2 pt-1">
              {(job.result.audio_path || st === "running" || st === "paused") && (
                <Button
                  variant="primary"
                  className={cn(
                    isPlayingThis &&
                      "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-local-hover)]",
                  )}
                  onClick={() => {
                    if (isPlayingThis) {
                      togglePlay();
                    } else {
                      startPlayback();
                    }
                  }}
                >
                  {isPlayingThis ? (
                    <>
                      <Pause className="h-4 w-4" aria-hidden="true" />
                      Pause
                    </>
                  ) : isActive ? (
                    <>
                      <Headphones className="h-4 w-4" aria-hidden="true" />
                      {STRINGS.library.listenLive}
                    </>
                  ) : hasResume ? (
                    <>
                      <Play className="h-4 w-4 fill-current" aria-hidden="true" />
                      {STRINGS.library.resume}
                    </>
                  ) : (
                    <>
                      <Play className="h-4 w-4 fill-current" aria-hidden="true" />
                      {STRINGS.library.playBook}
                    </>
                  )}
                </Button>
              )}

              {(st === "completed" || st === "running" || st === "paused") && (
                <ButtonLink
                  to={`/books/${encodeURIComponent(job.id)}/reader`}
                  variant="secondary"
                >
                  <BookOpen className="h-4 w-4" aria-hidden="true" />
                  {STRINGS.library.readBook}
                </ButtonLink>
              )}

              {hasResume && job.result.audio_path && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => startPlayback(0)}
                  title="Restart from beginning"
                >
                  <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  Start over
                </Button>
              )}

              {/* Export menu */}
              {st === "completed" && (
                <Popover
                  ariaLabel="Export options"
                  align="start"
                  open={exportOpen}
                  onOpenChange={setExportOpen}
                  panelClassName="corner-outer-lg corner-gap-15 w-64 space-y-0.5 p-1.5"
                  trigger={(triggerProps) => (
                    <button
                      {...triggerProps}
                      type="button"
                      className={buttonClassName({
                        variant: "secondary",
                        className: "min-h-11 sm:min-h-0",
                      })}
                    >
                      <Download className="h-4 w-4" aria-hidden="true" />
                      Export
                      <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                    </button>
                  )}
                >
                  {job.result.audio_path && (
                    <a
                      href={`/api/jobs/${encodeURIComponent(job.id)}/artifacts/audio`}
                      download
                      className={EXPORT_ITEM_CLASS}
                      onClick={() => setExportOpen(false)}
                    >
                      <Download
                        className="h-3.5 w-3.5 text-[var(--c-ink-2)]"
                        aria-hidden="true"
                      />
                      Download Audio
                    </a>
                  )}
                  {job.result.subtitle_paths.length > 0 && (
                    <a
                      href={`/api/jobs/${encodeURIComponent(job.id)}/artifacts/subtitle`}
                      download
                      className={EXPORT_ITEM_CLASS}
                      onClick={() => setExportOpen(false)}
                    >
                      <Download
                        className="h-3.5 w-3.5 text-[var(--c-ink-2)]"
                        aria-hidden="true"
                      />
                      Download Subtitles
                    </a>
                  )}
                  {job.result.artifacts?.words && (
                    <a
                      href={`/api/jobs/${encodeURIComponent(job.id)}/artifacts/words`}
                      download
                      className={EXPORT_ITEM_CLASS}
                      onClick={() => setExportOpen(false)}
                    >
                      <Download
                        className="h-3.5 w-3.5 text-[var(--c-ink-2)]"
                        aria-hidden="true"
                      />
                      Download word timing data (JSON)
                    </a>
                  )}
                  {(job.result.epub_path || job.result.artifacts.epub3) && (
                    <a
                      href={`/api/jobs/${encodeURIComponent(job.id)}/artifacts/epub3`}
                      download
                      className={EXPORT_ITEM_CLASS}
                      onClick={() => setExportOpen(false)}
                    >
                      <Download
                        className="h-3.5 w-3.5 text-[var(--c-ink-2)]"
                        aria-hidden="true"
                      />
                      Download interactive E-Book (EPUB 3)
                    </a>
                  )}
                  {caps?.local_machine && job.result.audio_path && (
                    <button
                      type="button"
                      onClick={handleReveal}
                      disabled={actionBusy !== null}
                      className={cn(
                        EXPORT_ITEM_CLASS,
                        "disabled:cursor-not-allowed disabled:opacity-45",
                      )}
                    >
                      {actionBusy === "reveal" ? (
                        <Loader2
                          className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none text-[var(--c-ink-2)]"
                          aria-hidden="true"
                        />
                      ) : (
                        <FolderOpen
                          className="h-3.5 w-3.5 text-[var(--c-ink-2)]"
                          aria-hidden="true"
                        />
                      )}
                      Reveal in Folder
                    </button>
                  )}
                  {audiobookshelfReady ? (
                    <button
                      type="button"
                      onClick={handleSendToAudiobookshelf}
                      disabled={actionBusy !== null}
                      className={cn(
                        EXPORT_ITEM_CLASS,
                        "disabled:cursor-not-allowed disabled:opacity-45",
                      )}
                    >
                      {actionBusy === "audiobookshelf" ? (
                        <Loader2
                          className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none text-[var(--c-ink-2)]"
                          aria-hidden="true"
                        />
                      ) : (
                        <Send
                          className="h-3.5 w-3.5 text-[var(--c-ink-2)]"
                          aria-hidden="true"
                        />
                      )}
                      Send to Audiobookshelf
                    </button>
                  ) : (
                    <ButtonLink
                      to="/settings/folders"
                      variant="ghost"
                      size="sm"
                      className="w-full justify-start rounded-concentric px-2.5"
                      onClick={() => setExportOpen(false)}
                    >
                      <SlidersHorizontal
                        className="h-3.5 w-3.5"
                        aria-hidden="true"
                      />
                      Configure Audiobookshelf
                    </ButtonLink>
                  )}
                </Popover>
              )}

              {(st === "running" || st === "pending") && (
                <Button
                  size="sm"
                  disabled={actionBusy !== null}
                  onClick={() => void handlePause()}
                >
                  {actionBusy === "pause" ? (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                  ) : (
                    <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {STRINGS.library.pause}
                </Button>
              )}
              {st === "paused" && (
                <Button
                  size="sm"
                  variant="primary"
                  disabled={actionBusy !== null}
                  onClick={() => void handleResume()}
                >
                  {actionBusy === "resume" ? (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                  ) : (
                    <Play className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {STRINGS.library.resume}
                </Button>
              )}
              {isActive && (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={actionBusy !== null}
                  onClick={() => void handleCancel()}
                >
                  {actionBusy === "cancel" ? (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                  ) : (
                    <Square className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {STRINGS.library.cancel}
                </Button>
              )}
              {!isActive && st !== "completed" && (
                <Button
                  size="sm"
                  disabled={actionBusy !== null}
                  onClick={() => void handleRetry()}
                >
                  {actionBusy === "retry" ? (
                    <Loader2
                      className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                  ) : (
                    <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  {STRINGS.library.retry}
                </Button>
              )}
            </div>
          </div>
        </div>

        {/* Listening Resume Progress */}
        {hasResume && saved && (
          <div className="space-y-1.5 border-t border-[var(--c-border)] pt-4">
            <div className="flex items-center justify-between text-xs tabular-nums text-[var(--c-ink-2)]">
              <span>
                {saved.chapter_title ? `${saved.chapter_title} · ` : ""}
                {formatClockTime(saved.position_seconds)}
                {totalDur > 0 ? ` / ${formatClockTime(totalDur)}` : ""}
              </span>
              <span className="font-mono text-[var(--c-ink-3)]">
                {Math.round(listenRatio * 100)}% listened
              </span>
            </div>
            <ProgressBar
              value={listenRatio}
              accent
              label="Listening progress"
              valueText={`${Math.round(listenRatio * 100)}% listened`}
            />
          </div>
        )}

        {/* Active Conversion Progress */}
        {isActive && (
          <div className="space-y-1.5 border-t border-[var(--c-border)] pt-4">
            <ProgressBar
              value={job.state.progress}
              accent
              label="Conversion progress"
              valueText={`${(job.state.progress * 100).toFixed(1)}%`}
            />
            <div className="flex items-center justify-between text-xs tabular-nums text-[var(--c-ink-2)]">
              <span>
                {(job.state.progress * 100).toFixed(1)}%
                {job.state.current_chapter ? ` · ${job.state.current_chapter}` : ""}
              </span>
              <span>{job.state.etr_str ? `${job.state.etr_str} left` : ""}</span>
            </div>
          </div>
        )}

        {job.state.error && (
          <Alert tone="danger" title="Generation error">
            <p className="whitespace-pre-wrap break-words">{job.state.error}</p>
          </Alert>
        )}
      </section>

      {/* Chapters Section */}
      <section className="border-t border-[var(--c-border)] pt-6 space-y-3">
        <div className="flex items-center justify-between gap-3">
          <h2 className="text-sm font-semibold text-[var(--c-ink)]">
            Chapters ({chapterCount})
          </h2>
          {chaptersFetching && !chaptersLoading && (
            <span className="inline-flex items-center gap-1.5 text-[11px] text-[var(--c-ink-3)]">
              <Loader2
                className="h-3 w-3 animate-spin motion-reduce:animate-none"
                aria-hidden="true"
              />
              Refreshing
            </span>
          )}
        </div>

        {chaptersLoading ? (
          <LoadingState label="Loading chapters..." className="py-6" />
        ) : chaptersError ? (
          <Alert
            tone="danger"
            title="Could not load chapters"
            action={
              <Button
                size="sm"
                variant="secondary"
                disabled={chaptersFetching}
                onClick={() => void refetchChapters()}
              >
                {chaptersFetching && (
                  <Loader2
                    className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                    aria-hidden="true"
                  />
                )}
                Retry
              </Button>
            }
          >
            <p>
              {errorMessage(
                chaptersQueryError,
                "Chapter details could not be loaded.",
              )}
            </p>
          </Alert>
        ) : chapters.length === 0 ? (
          <div className="rounded-md border border-[var(--c-border)] px-4 py-6 text-center text-xs text-[var(--c-ink-3)]">
            No chapters found for this audiobook.
          </div>
        ) : (
          <div className="divide-y divide-[var(--c-border)]">
            {chapters.map((ch) => {
              const isSavedChapter =
                hasResume && saved && saved.chapter_index === ch.index;
              const rebuilding = busyChapter === ch.index;
              return (
                <div
                  key={ch.index}
                  className={cn(
                    "group flex flex-wrap items-center justify-between gap-3 py-2.5 text-xs rounded-sm px-2 -mx-2 transition-colors",
                    isSavedChapter
                      ? "bg-[var(--c-accent-soft)]/30"
                      : "hover:bg-[var(--c-hover)]/45",
                  )}
                >
                  <div className="flex min-w-0 flex-1 items-center gap-3">
                    <IconButton
                      disabled={ch.status !== "ready"}
                      onClick={() => startPlayback(ch.start)}
                      aria-label={`Play ${ch.title}`}
                      title={`Play ${ch.title}`}
                      className="min-h-11 min-w-11 rounded-full bg-[var(--c-surface)] text-[var(--c-ink-2)] hover:bg-[var(--c-accent-soft)] hover:text-[var(--c-accent)] sm:h-7 sm:w-7 sm:min-h-0 sm:min-w-0"
                    >
                      <Play className="h-3 w-3 ml-0.5 fill-current" aria-hidden="true" />
                    </IconButton>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span
                          className={cn(
                            "truncate text-[13px] font-medium",
                            isSavedChapter
                              ? "text-[var(--c-accent)]"
                              : "text-[var(--c-ink)]",
                          )}
                        >
                          {ch.title}
                        </span>
                      </div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] tabular-nums text-[var(--c-ink-3)]">
                        <span>{formatDuration(ch.duration)}</span>
                        {ch.voice && <span>· {ch.voice}</span>}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5">
                    {ch.status !== "ready" && <StatusBadge status={ch.status} />}
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={busyChapter !== null}
                      onClick={() => setVoiceTargetChapter(ch.index)}
                      title="Override voice for this chapter"
                      aria-label={`Override voice for ${ch.title}`}
                      className="min-h-11 opacity-70 group-hover:opacity-100 sm:min-h-0"
                    >
                      <Mic2 className="h-3.5 w-3.5" aria-hidden="true" />
                      <span className="hidden sm:inline">Voice</span>
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={busyChapter !== null}
                      aria-busy={rebuilding}
                      onClick={() => void handleRebuildChapter(ch.index)}
                      title="Re-record this chapter with updated settings"
                      aria-label={`Rebuild ${ch.title}`}
                      className="min-h-11 opacity-70 group-hover:opacity-100 sm:min-h-0"
                    >
                      {rebuilding ? (
                        <Loader2
                          className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                          aria-hidden="true"
                        />
                      ) : (
                        <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                      )}
                      <span className="hidden sm:inline">
                        {rebuilding ? "Rebuilding..." : "Rebuild"}
                      </span>
                    </Button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      <VoicePickerModal
        open={voiceTargetChapter !== null}
        onClose={() => setVoiceTargetChapter(null)}
        selectedProviderId={String(job.request.tts_provider || "kokoro")}
        selectedVoiceId={
          voiceTargetChapter !== null
            ? chapters.find((c) => c.index === voiceTargetChapter)?.voice ||
              String(job.request.voice || "af_heart")
            : undefined
        }
        title="Override Chapter Voice"
        onSelect={(selection) => {
          void handleVoiceOverride(selection);
        }}
      />
    </div>
  );
}
