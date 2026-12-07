import { useEffect, useRef, useState } from "react";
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
  Mic2,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Send,
  Square,
} from "lucide-react";
import { api } from "../api/client";
import { BookCover } from "../components/books/BookCover";
import {
  Badge,
  Button,
  ProgressBar,
  StatusBadge,
  cn,
} from "../components/ui";
import { VoicePickerModal } from "../components/voices/VoicePickerModal";
import { STRINGS } from "../i18n/strings";
import { useBookPlayer } from "../lib/bookPlayer";
import { CORNER_RADIUS, Squircle } from "../lib/squircle";
import { useToast } from "../lib/toast";

function formatDuration(seconds?: number | null): string {
  if (!seconds || seconds <= 0) return "--";
  const s = Math.round(seconds);
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  if (hrs > 0) return `${hrs}h ${mins}m`;
  if (mins > 0) return `${mins}m ${secs}s`;
  return `${secs}s`;
}

function formatClockTime(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${mins}:${String(secs).padStart(2, "0")}`;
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
    useBookPlayer();
  const { success, error: toastError } = useToast();

  const [exportOpen, setExportOpen] = useState(false);
  const [voiceTargetChapter, setVoiceTargetChapter] = useState<number | null>(
    null,
  );
  const [busyChapter, setBusyChapter] = useState<number | null>(null);
  const exportRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!exportOpen) return;
    const onDown = (e: MouseEvent) => {
      if (!exportRef.current?.contains(e.target as Node)) setExportOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [exportOpen]);

  const { data: job, isLoading } = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => api.getJob(jobId!),
    enabled: Boolean(jobId),
  });

  const { data: chaptersData } = useQuery({
    queryKey: ["job-chapters", jobId],
    queryFn: () => api.getJobChapters(jobId!),
    enabled: Boolean(jobId),
  });

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });

  const { data: caps } = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.getCapabilities,
    staleTime: 60_000,
  });

  if (isLoading || !job) {
    return (
      <div className="mx-auto max-w-4xl py-16 text-center text-sm text-[var(--c-ink-3)]">
        Loading audiobook...
      </div>
    );
  }

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ["job", job.id] });
    await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    await queryClient.invalidateQueries({ queryKey: ["job-chapters", job.id] });
  };

  const st = job.state.status;
  const isActive = st === "pending" || st === "running" || st === "paused";
  const meta = job.book_meta;
  const title = meta?.title || job.original_filename || "Untitled Book";
  const author = meta?.author || "";
  const chapters = chaptersData?.chapters ?? [];
  const providers = providersData?.providers ?? [];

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

  const handleRegenerateChapter = async (
    chapterIndex: number,
    overrides: { voice?: string; tts_provider?: string; tts_model?: string } = {},
  ) => {
    setBusyChapter(chapterIndex);
    try {
      const nextJob = await api.regenerateJobChapter(job.id, chapterIndex, overrides);
      await queryClient.invalidateQueries({ queryKey: ["jobs"] });
      success(`Queued updated version of "${title}".`);
      navigate(`/books/${encodeURIComponent(nextJob.id)}`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to regenerate chapter");
    } finally {
      setBusyChapter(null);
    }
  };

  return (
    <div className="mx-auto max-w-4xl space-y-6 animate-fade-up">
      {/* Top Breadcrumb */}
      <div className="flex items-center justify-between gap-2">
        <Link
          to="/library"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to {STRINGS.nav.library}
        </Link>
      </div>

      {/* Book Summary Header */}
      <section className="space-y-5">
        <div className="flex flex-col gap-5 sm:flex-row sm:items-start">
          <BookCover
            title={title}
            author={author}
            coverUrl={`/api/jobs/${encodeURIComponent(job.id)}/cover`}
            size="lg"
          />

          <div className="min-w-0 flex-1 space-y-3.5">
            <div className="flex flex-wrap items-center gap-2">
              {(isActive || st === "failed" || st === "cancelled") && (
                <StatusBadge status={st} />
              )}
              <Badge>{String(job.request.output_format ?? "m4b").toUpperCase()}</Badge>
              {meta?.voice_label && <Badge>{meta.voice_label}</Badge>}
            </div>

            <div>
              <h1 className="text-2xl font-semibold tracking-tight text-[var(--c-ink)]">
                {title}
              </h1>
              {author && (
                <p className="mt-0.5 text-sm text-[var(--c-ink-2)]">{author}</p>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-[var(--c-ink-3)]">
              <span className="inline-flex items-center gap-1.5">
                <Clock className="h-3.5 w-3.5" />
                {formatDuration(meta?.duration_seconds)}
              </span>
              <span>{chapters.length || meta?.chapter_count || 1} chapters</span>
              <span>
                {new Date(job.created_at * 1000).toLocaleDateString(undefined, {
                  year: "numeric",
                  month: "short",
                  day: "numeric",
                })}
              </span>
            </div>

            {/* Unified Primary Actions */}
            <div className="flex flex-wrap items-center gap-2 pt-1">
              {(job.result.audio_path || st === "running" || st === "paused") && (
                <Button
                  variant={isPlayingThis ? "primary" : "accent"}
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
                      <Pause className="h-4 w-4" />
                      Pause
                    </>
                  ) : isActive ? (
                    <>
                      <Headphones className="h-4 w-4" />
                      {STRINGS.library.listenLive}
                    </>
                  ) : hasResume ? (
                    <>
                      <Play className="h-4 w-4 fill-current" />
                      {STRINGS.library.resume}
                    </>
                  ) : (
                    <>
                      <Play className="h-4 w-4 fill-current" />
                      {STRINGS.library.playBook}
                    </>
                  )}
                </Button>
              )}

              {(st === "completed" || st === "running" || st === "paused") && (
                <Link to={`/books/${encodeURIComponent(job.id)}/reader`}>
                  <Button variant="primary">
                    <BookOpen className="h-4 w-4" />
                    {STRINGS.library.readBook}
                  </Button>
                </Link>
              )}

              {hasResume && job.result.audio_path && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => startPlayback(0)}
                  title="Restart from beginning"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  Start over
                </Button>
              )}

              {/* Export Dropdown */}
              {st === "completed" && (
                <div className="relative" ref={exportRef}>
                  <Button
                    variant="secondary"
                    onClick={() => setExportOpen((o) => !o)}
                  >
                    <Download className="h-4 w-4" />
                    Export
                    <ChevronDown className="h-3.5 w-3.5" />
                  </Button>
                  {exportOpen && (
                    <Squircle
                      radius={CORNER_RADIUS.md}
                      borderWidth={1}
                      borderColor="var(--c-border-strong)"
                      shadow="2xl"
                      wrapperClassName="animate-popover-in absolute left-0 top-11 z-30 w-56"
                      className="w-full bg-[var(--c-surface)] p-1.5 space-y-0.5 text-xs"
                    >
                      {job.result.audio_path && (
                        <a
                          href={`/api/jobs/${encodeURIComponent(job.id)}/artifacts/audio`}
                          download
                          className="flex items-center gap-2 rounded-lg px-3 py-2 text-[var(--c-ink)] hover:bg-[var(--c-hover)]"
                          onClick={() => setExportOpen(false)}
                        >
                          <Download className="h-3.5 w-3.5 text-[var(--c-ink-2)]" />
                          Download Audio
                        </a>
                      )}
                      {job.result.subtitle_paths.length > 0 && (
                        <a
                          href={`/api/jobs/${encodeURIComponent(job.id)}/artifacts/subtitle`}
                          download
                          className="flex items-center gap-2 rounded-lg px-3 py-2 text-[var(--c-ink)] hover:bg-[var(--c-hover)]"
                          onClick={() => setExportOpen(false)}
                        >
                          <Download className="h-3.5 w-3.5 text-[var(--c-ink-2)]" />
                          Download Subtitles
                        </a>
                      )}
                      {(job.result.epub_path || job.result.artifacts.epub3) && (
                        <a
                          href={`/api/jobs/${encodeURIComponent(job.id)}/artifacts/epub3`}
                          download
                          className="flex items-center gap-2 rounded-lg px-3 py-2 text-[var(--c-ink)] hover:bg-[var(--c-hover)]"
                          onClick={() => setExportOpen(false)}
                        >
                          <Download className="h-3.5 w-3.5 text-[var(--c-ink-2)]" />
                          Download Synced EPUB 3
                        </a>
                      )}
                      {caps?.local_machine && job.result.audio_path && (
                        <button
                          type="button"
                          onClick={async () => {
                            setExportOpen(false);
                            await api.openPath(job.result.audio_path!);
                          }}
                          className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-[var(--c-ink)] hover:bg-[var(--c-hover)] cursor-pointer"
                        >
                          <FolderOpen className="h-3.5 w-3.5 text-[var(--c-ink-2)]" />
                          Reveal in Folder
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={async () => {
                          setExportOpen(false);
                          try {
                            await api.sendToAudiobookshelf(job.id);
                            success("Uploaded to Audiobookshelf.");
                          } catch (err) {
                            toastError(
                              err instanceof Error
                                ? err.message
                                : "Audiobookshelf upload failed",
                            );
                          }
                        }}
                        className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-[var(--c-ink)] hover:bg-[var(--c-hover)] cursor-pointer"
                      >
                        <Send className="h-3.5 w-3.5 text-[var(--c-ink-2)]" />
                        Send to Audiobookshelf
                      </button>
                    </Squircle>
                  )}
                </div>
              )}

              {(st === "running" || st === "pending") && (
                <Button
                  size="sm"
                  onClick={async () => {
                    await api.pauseJob(job.id);
                    await refresh();
                  }}
                >
                  <Pause className="h-3.5 w-3.5" />
                  {STRINGS.library.pause}
                </Button>
              )}
              {st === "paused" && (
                <Button
                  size="sm"
                  variant="primary"
                  onClick={async () => {
                    await api.resumeJob(job.id);
                    await refresh();
                  }}
                >
                  <Play className="h-3.5 w-3.5" />
                  {STRINGS.library.resume}
                </Button>
              )}
              {isActive && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={async () => {
                    await api.cancelJob(job.id);
                    await refresh();
                  }}
                >
                  <Square className="h-3.5 w-3.5" />
                  {STRINGS.library.cancel}
                </Button>
              )}
              {!isActive && st !== "completed" && (
                <Button
                  size="sm"
                  onClick={async () => {
                    const retried = await api.retryJob(job.id);
                    navigate(`/books/${encodeURIComponent(retried.id)}`);
                  }}
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  {STRINGS.library.retry}
                </Button>
              )}
            </div>
          </div>
        </div>

        {/* Listening Resume Progress */}
        {hasResume && saved && (
          <div className="space-y-1.5 border-t border-[var(--c-border)] pt-4">
            <div className="flex items-center justify-between text-xs text-[var(--c-ink-2)]">
              <span>
                {saved.chapter_title ? `${saved.chapter_title} · ` : ""}
                {formatClockTime(saved.position_seconds)}
                {totalDur > 0 ? ` / ${formatClockTime(totalDur)}` : ""}
              </span>
              <span className="font-mono text-[var(--c-ink-3)]">
                {Math.round(listenRatio * 100)}% listened
              </span>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--c-border-strong)]/60">
              <div
                className="h-full rounded-full bg-[var(--c-accent)] transition-all"
                style={{ width: `${Math.round(listenRatio * 100)}%` }}
              />
            </div>
          </div>
        )}

        {/* Active Conversion Progress */}
        {isActive && (
          <div className="space-y-1.5 border-t border-[var(--c-border)] pt-4">
            <ProgressBar value={job.state.progress} accent />
            <div className="flex items-center justify-between text-xs text-[var(--c-ink-2)]">
              <span>
                {(job.state.progress * 100).toFixed(1)}%
                {job.state.current_chapter ? ` · ${job.state.current_chapter}` : ""}
              </span>
              <span>{job.state.etr_str ? `ETR ${job.state.etr_str}` : ""}</span>
            </div>
          </div>
        )}

        {job.state.error && (
          <div className="rounded-xl bg-red-500/10 px-3 py-2 text-xs text-red-500">
            {job.state.error}
          </div>
        )}
      </section>

      {/* Chapters Section */}
      <section className="border-t border-[var(--c-border)] pt-6 space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-[var(--c-ink)]">
            Chapters ({chapters.length})
          </h2>
        </div>

        <div className="divide-y divide-[var(--c-border)]">
          {chapters.map((ch) => {
            const isSavedChapter =
              hasResume && saved && saved.chapter_index === ch.index;
            return (
              <div
                key={ch.index}
                className={cn(
                  "group flex flex-wrap items-center justify-between gap-3 py-2.5 text-xs rounded-lg px-2 -mx-2 transition-colors",
                  isSavedChapter
                    ? "bg-[var(--c-accent-soft)]/30"
                    : "hover:bg-[var(--c-hover)]/45",
                )}
              >
                <div className="flex min-w-0 flex-1 items-center gap-3">
                  <button
                    type="button"
                    disabled={ch.status !== "ready"}
                    onClick={() => startPlayback(ch.start)}
                    aria-label={`Play ${ch.title}`}
                    className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[var(--c-elevated)] text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-accent-soft)] hover:text-[var(--c-accent)] disabled:opacity-35 cursor-pointer"
                  >
                    <Play className="h-3 w-3 ml-0.5 fill-current" />
                  </button>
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
                    <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-[var(--c-ink-3)]">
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
                    onClick={() => setVoiceTargetChapter(ch.index)}
                    title="Override voice for this chapter"
                    className="opacity-70 group-hover:opacity-100"
                  >
                    <Mic2 className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">Voice</span>
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busyChapter !== null}
                    onClick={() => void handleRegenerateChapter(ch.index)}
                    title="Re-record this chapter with updated settings"
                    className="opacity-70 group-hover:opacity-100"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">Rebuild</span>
                  </Button>
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <VoicePickerModal
        open={voiceTargetChapter !== null}
        onClose={() => setVoiceTargetChapter(null)}
        providers={providers}
        selectedProviderId={String(job.request.tts_provider || "kokoro")}
        selectedVoiceId={
          voiceTargetChapter !== null
            ? chapters.find((c) => c.index === voiceTargetChapter)?.voice ||
              String(job.request.voice || "af_heart")
            : undefined
        }
        favoriteVoices={providersData?.favorite_voices ?? []}
        title="Override Chapter Voice"
        onSelect={({ providerId, modelId, voiceId }) => {
          if (voiceTargetChapter === null) return;
          void handleRegenerateChapter(voiceTargetChapter, {
            voice: voiceId,
            tts_provider: providerId,
            tts_model: modelId,
          });
        }}
      />
    </div>
  );
}
