import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  ArrowRight,
  BookOpen,
  Headphones,
  Library,
  Loader2,
  Pause,
  Play,
  PlusCircle,
  Radio,
} from "lucide-react";
import { api } from "../api/client";
import { BookCover } from "../components/books/BookCover";
import { GettingStartedCard } from "../components/home/GettingStartedCard";
import {
  GenderIcon,
  LanguageFlagIcon,
} from "../components/voices/VoiceIcons";
import {
  Button,
  ButtonLink,
  Card,
  PageHeader,
  ProgressBar,
  cn,
} from "../components/ui";
import { useLiveReaderLauncher } from "../hooks/useLiveReaderLauncher";
import { STRINGS } from "../i18n/strings";
import { useBookPlayerCore } from "../lib/bookPlayer";
import { resolveBookTheme } from "../lib/bookTheme";
import { formatDuration } from "../lib/format";
import { useSettings } from "../lib/settings";
import { useToast } from "../lib/toast";
import { useVoicePreview } from "../lib/voicePreviewPlayer";
import {
  pickLatestProgress,
  readerRouteForActiveBook,
  resolveProgressRatio,
  sortLibraryBooks,
} from "../lib/workflowUtils";

/**
 * Calm, informative Home hub: pick up active reading/listening/conversions,
 * jump straight into Reader, Create, or Library, revisit recent books, and
 * see your active narrator and library/queue stats at a glance.
 * Keeps creation dropzones and voice picker modals in their dedicated tabs.
 */
export function HomePage() {
  const navigate = useNavigate();
  const { error: toastError } = useToast();
  const { values: settingValues, schemaByKey } = useSettings();
  const { launchPath: openPathLive, busyKey: openingLivePath } = useLiveReaderLauncher();
  const { activeBook, playing, togglePlay, loadBook, getBookProgress } =
    useBookPlayerCore();
  const { playingKey, loadingKey, togglePreview, stopPreview } = useVoicePreview();
  const [stagingPath, setStagingPath] = useState<string | null>(null);

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });

  const { data: foldersData } = useQuery({
    queryKey: ["book-folders"],
    queryFn: api.listBookFolders,
    staleTime: 30_000,
  });

  const { data: libraryBooksData } = useQuery({
    queryKey: ["library-books", "all"],
    queryFn: () => api.listLibraryBooks(),
    staleTime: 30_000,
  });

  const { data: jobsData } = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api.listJobs(),
    staleTime: 10_000,
  });

  const providers = providersData?.providers ?? [];
  const localProviders = providers.filter(
    (p) => p.source !== "api" && p.kind !== "openai-compatible",
  );
  const hasReadyLocalEngine = localProviders.some((p) =>
    (p.variants ?? []).some((v) => v.ready),
  );
  const folders = useMemo(() => foldersData?.folders ?? [], [foldersData]);
  const setupReadyToEvaluate = providersData !== undefined && foldersData !== undefined;
  const showGettingStarted =
    setupReadyToEvaluate &&
    ((localProviders.length > 0 && !hasReadyLocalEngine) || folders.length === 0);
  const folderBooks = useMemo(() => libraryBooksData?.books ?? [], [libraryBooksData]);
  const activeJobs = useMemo(
    () =>
      (jobsData?.jobs ?? []).filter(
        (j) =>
          ["pending", "running", "paused"].includes(j.state.status) &&
          !j.state.cancel_requested,
      ),
    [jobsData],
  );

  const audiobookCount = folderBooks.filter((b) => b.kind === "audiobook").length;
  const sourceCount = folderBooks.filter((b) => b.kind === "source").length;
  const finishedCount = folderBooks.filter((b) => b.finished).length;

  const recentBooks = useMemo(
    () => sortLibraryBooks(folderBooks, "recent").slice(0, 6),
    [folderBooks],
  );

  const providerId = String(settingValues.tts_provider || "kokoro");
  const voiceId = String(settingValues.voice || "af_heart");
  const languageCode = String(settingValues.language || "en-US");
  const speed = Number(settingValues.speed ?? 1.0);
  const activeProvider = providers.find((p) => p.id === providerId);
  const activeVoice = activeProvider?.voices.find((v) => v.id === voiceId);
  const isProfileVoice =
    voiceId.startsWith("profile:") || voiceId.startsWith("speaker:");
  const voiceLabel = (activeVoice?.display_name || voiceId).replace(
    /^(?:profile|speaker):/,
    "",
  );
  const voiceLangCode = activeVoice?.language || languageCode;
  const providerLabel = activeProvider?.name || providerId;
  const languageLabel =
    schemaByKey.get("language")?.option_labels?.[languageCode] || languageCode;
  const narratorPreviewKey = `${providerId}:${voiceId}`;
  const narratorPreviewLoading = loadingKey === narratorPreviewKey;
  const narratorPreviewPlaying = playingKey === narratorPreviewKey;

  const handleToggleNarratorPreview = async () => {
    if (narratorPreviewPlaying || narratorPreviewLoading) {
      stopPreview();
      return;
    }
    try {
      await togglePreview(narratorPreviewKey, {
        text: "Hello, this is a sample of your narrator voice.",
        voice: voiceId,
        language: languageCode,
        speed,
        tts_provider: providerId,
        tts_model: String(settingValues.tts_model || ""),
      });
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not preview voice.");
    }
  };

  const handleStageBook = async (path: string) => {
    if (stagingPath) return;
    setStagingPath(path);
    try {
      const draft = await api.createPathDraft(path);
      navigate(`/new/${encodeURIComponent(draft.id)}`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not open book in Create.");
    } finally {
      setStagingPath(null);
    }
  };

  const continueItems = useMemo(() => {
    const items: Array<{
      id: string;
      title: string;
      author?: string;
      coverUrl?: string | null;
      extension?: string | null;
      kind?: string | null;
      progressRatio: number;
      subtitle: string;
      readerUrl?: string;
      isAudio: boolean;
      isPlayingThis?: boolean;
      lastPlayedAt: number;
      onPlay: () => void;
    }> = [];

    for (const fb of folderBooks) {
      if (fb.finished) continue;
      const isAudio = fb.kind === "audiobook";
      const bookId = fb.book_id || `fs:${fb.path}`;
      const saved = pickLatestProgress(
        fb.progress,
        getBookProgress(bookId, { jobId: fb.job_id, audioPath: fb.path }),
        fb.duration_seconds ?? 0,
      );
      const ratio = resolveProgressRatio(saved, fb.duration_seconds ?? 0);
      if (ratio === undefined || !saved) continue;
      const pct = Math.round(ratio * 100);
      const dur = saved.duration_seconds || fb.duration_seconds || 0;
      const isPlayingThis =
        isAudio &&
        playing &&
        (activeBook?.id === bookId || activeBook?.audioPath === fb.path);
      const readerUrl = isAudio
        ? fb.subtitle_path || fb.has_subtitles
          ? `/library/reader?path=${encodeURIComponent(fb.path)}`
          : fb.job_id
            ? `/books/${encodeURIComponent(fb.job_id)}`
            : "/library"
        : undefined;
      const leftLabel =
        isAudio && dur > saved.position_seconds
          ? ` · ${formatDuration(dur - saved.position_seconds)} left`
          : "";
      items.push({
        id: bookId,
        title: fb.title || fb.name,
        author: fb.author,
        coverUrl: fb.cover_url ?? null,
        extension: fb.extension,
        kind: fb.kind,
        progressRatio: ratio,
        subtitle: `${pct}%${saved.chapter_title ? ` · ${saved.chapter_title}` : ""}${leftLabel}`,
        readerUrl,
        isAudio,
        isPlayingThis,
        lastPlayedAt: saved.last_played_at,
        onPlay: () => {
          if (!isAudio) {
            void openPathLive(fb.path);
            return;
          }
          if (isPlayingThis) {
            togglePlay();
          } else {
            loadBook({
              id: bookId,
              bookId,
              jobId: fb.job_id ?? undefined,
              audioPath: fb.path,
              readable: Boolean(fb.subtitle_path || fb.has_subtitles),
              title: fb.title || fb.name,
              author: fb.author,
              coverUrl: fb.cover_url ?? null,
              audioUrl: `/api/library/folders/audio?path=${encodeURIComponent(fb.path)}`,
            });
          }
        },
      });
    }
    return items
      .sort((a, b) => b.lastPlayedAt - a.lastPlayedAt)
      .slice(0, 3);
  }, [
    folderBooks,
    getBookProgress,
    playing,
    activeBook?.id,
    activeBook?.audioPath,
    togglePlay,
    loadBook,
    openPathLive,
  ]);

  const activeReaderUrl = readerRouteForActiveBook(activeBook);

  return (
    <div className="mx-auto max-w-4xl space-y-9">
      <PageHeader
        title={STRINGS.home.title}
        subtitle="Pick up where you left off, or choose how you want to use Abogen."
      />

      {showGettingStarted && (
        <GettingStartedCard
          hasReadyLocalEngine={hasReadyLocalEngine || localProviders.length === 0}
          hasLibraryFolder={folders.length > 0}
        />
      )}

      {(activeReaderUrl || activeJobs.length > 0 || continueItems.length > 0) && (
        <section className="space-y-3" aria-labelledby="home-continue-heading">
          <h2
            id="home-continue-heading"
            className="text-xs font-semibold text-[var(--c-ink-3)]"
          >
            {STRINGS.home.continueTitle}
          </h2>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
            {activeBook && activeReaderUrl && (
              <Card className="flex items-center gap-3 p-3.5">
                <BookCover
                  title={activeBook.title}
                  author={activeBook.author}
                  coverUrl={activeBook.coverUrl}
                  size="sm"
                  decorative
                />
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="truncate text-[13.5px] font-medium text-[var(--c-ink)]">
                    {activeBook.title}
                  </div>
                  <div className="truncate text-[11.5px] text-[var(--c-ink-3)]">
                    {playing ? "Playing now" : "Paused"}
                  </div>
                  <ButtonLink
                    to={activeReaderUrl}
                    size="sm"
                    variant="accent"
                    className="min-h-11 sm:min-h-0"
                  >
                    <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
                    {STRINGS.home.returnToReader}
                  </ButtonLink>
                </div>
              </Card>
            )}

            {activeJobs.slice(0, 2).map((job) => {
              const pct = Math.round(job.state.progress * 100);
              const title = job.book_meta?.title || job.original_filename || "Conversion";
              return (
                <Card key={job.id} className="space-y-2.5 p-3.5">
                  <div className="min-w-0">
                    <div className="truncate text-[13.5px] font-medium text-[var(--c-ink)]">
                      {title}
                    </div>
                    <div className="truncate text-[11.5px] tabular-nums text-[var(--c-ink-3)]">
                      {job.state.status === "pending"
                        ? "Queued"
                        : `${pct}%${job.state.etr_str ? ` - ${job.state.etr_str} left` : ""}`}
                    </div>
                  </div>
                  <ProgressBar
                    value={job.state.progress}
                    accent
                    label={`Conversion progress for ${title}`}
                    valueText={`${pct}%`}
                  />
                  <div className="flex flex-wrap items-center gap-1.5">
                    {(job.state.status === "running" || job.state.status === "paused") && (
                      <ButtonLink
                        to={`/books/${encodeURIComponent(job.id)}/reader`}
                        size="sm"
                        variant="secondary"
                        className="min-h-11 sm:min-h-0"
                      >
                        <Headphones className="h-3.5 w-3.5" aria-hidden="true" />
                        Listen Live
                      </ButtonLink>
                    )}
                    <ButtonLink
                      to={`/books/${encodeURIComponent(job.id)}`}
                      size="sm"
                      variant="ghost"
                      className="min-h-11 sm:min-h-0"
                    >
                      Details
                    </ButtonLink>
                  </div>
                </Card>
              );
            })}

            {continueItems.map((item) => (
              <Card key={item.id} className="flex items-center gap-3 p-3.5">
                <BookCover
                  title={item.title}
                  author={item.author}
                  coverUrl={item.coverUrl}
                  extension={item.extension}
                  kind={item.kind}
                  size="list"
                  decorative
                />
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="truncate text-[13.5px] font-medium text-[var(--c-ink)]">
                    {item.title}
                  </div>
                  <div className="truncate text-[11.5px] tabular-nums text-[var(--c-ink-3)]">
                    {item.subtitle}
                  </div>
                  <ProgressBar
                    value={item.progressRatio}
                    accent
                    label={`Reading progress for ${item.title}`}
                    valueText={`${Math.round(item.progressRatio * 100)}%`}
                    className="h-1"
                  />
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={item.onPlay}
                      className={cn(
                        "min-h-11 sm:min-h-0",
                        item.isPlayingThis &&
                          "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-local-hover)]",
                      )}
                    >
                      {item.isPlayingThis ? (
                        <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : (
                        <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
                      )}
                      {item.isPlayingThis ? "Pause" : "Resume"}
                    </Button>
                    {item.readerUrl && (
                      <ButtonLink
                        to={item.readerUrl}
                        size="sm"
                        variant="ghost"
                        className="min-h-11 sm:min-h-0"
                      >
                        Read
                      </ButtonLink>
                    )}
                  </div>
                </div>
              </Card>
            ))}
          </div>
        </section>
      )}

      <section className="space-y-3" aria-labelledby="home-purposes-heading">
        <h2
          id="home-purposes-heading"
          className="text-xs font-semibold text-[var(--c-ink-3)]"
        >
          {STRINGS.home.whatToDo}
        </h2>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <Card className="flex flex-col justify-between gap-5 p-6 transition-colors hover:border-[var(--c-border-strong)]">
            <div className="space-y-3">
              <div className="inline-flex h-10 w-10 items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-hover)] text-[var(--c-ink)]">
                <Radio className="h-5 w-5" aria-hidden="true" />
              </div>
              <div className="space-y-1.5">
                <h3 className="text-[16px] font-semibold tracking-tight text-[var(--c-ink)]">
                  Listen Now
                </h3>
                <p className="text-[13px] leading-relaxed text-[var(--c-ink-2)]">
                  Drop a book or paste text to hear it read aloud right away. Nothing is saved to disk.
                </p>
              </div>
            </div>
            <div>
              <ButtonLink to="/reader" variant="accent" size="md" className="min-h-11 sm:min-h-0">
                <BookOpen className="h-4 w-4" aria-hidden="true" />
                Open Reader
              </ButtonLink>
            </div>
          </Card>

          <Card className="flex flex-col justify-between gap-5 p-6 transition-colors hover:border-[var(--c-border-strong)]">
            <div className="space-y-3">
              <div className="inline-flex h-10 w-10 items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-hover)] text-[var(--c-ink)]">
                <PlusCircle className="h-5 w-5" aria-hidden="true" />
              </div>
              <div className="space-y-1.5">
                <h3 className="text-[16px] font-semibold tracking-tight text-[var(--c-ink)]">
                  Create an Audiobook
                </h3>
                <p className="text-[13px] leading-relaxed text-[var(--c-ink-2)]">
                  Turn a book into an audio file you can save, keep in your Library, and listen to anywhere.
                </p>
              </div>
            </div>
            <div>
              <ButtonLink to="/new" variant="primary" size="md" className="min-h-11 sm:min-h-0">
                Create Audiobook
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </ButtonLink>
            </div>
          </Card>
        </div>
      </section>

      <section className="space-y-3" aria-labelledby="home-recent-heading">
        <div className="flex items-center justify-between gap-2">
          <h2
            id="home-recent-heading"
            className="text-xs font-semibold text-[var(--c-ink-3)]"
          >
            Recent in Library
          </h2>
          <ButtonLink
            to="/library"
            size="sm"
            variant="ghost"
            className="min-h-11 sm:min-h-0"
          >
            View all
            <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
          </ButtonLink>
        </div>

        {recentBooks.length === 0 ? (
          <Card className="flex flex-wrap items-center justify-between gap-4 p-4">
            <div className="min-w-0 space-y-1">
              <div className="text-[13.5px] font-medium text-[var(--c-ink)]">
                Your bookshelf is empty
              </div>
              <p className="text-xs text-[var(--c-ink-2)]">
                Add books or link a folder in Library, start a live session in Reader, or create an audiobook.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <ButtonLink to="/library" size="sm" variant="secondary" className="min-h-11 sm:min-h-0">
                <Library className="h-3.5 w-3.5" aria-hidden="true" />
                Add Books
              </ButtonLink>
              <ButtonLink to="/reader" size="sm" variant="ghost" className="min-h-11 sm:min-h-0">
                Open Reader
              </ButtonLink>
            </div>
          </Card>
        ) : (
          <div className="divide-y divide-[var(--c-border)]">
            {recentBooks.map((fb) => {
              const bookId = fb.book_id || `fs:${fb.path}`;
              const isAudiobook = fb.kind === "audiobook";
              const readable = Boolean(fb.subtitle_path || fb.has_subtitles);
              const isPlayingThis =
                isAudiobook &&
                playing &&
                (activeBook?.id === bookId || activeBook?.audioPath === fb.path);
              const isOpeningLive = openingLivePath === `path:${fb.path}` || openingLivePath === fb.path;
              const isStaging = stagingPath === fb.path;
              const readerUrl = readable
                ? `/library/reader?path=${encodeURIComponent(fb.path)}`
                : fb.job_id
                  ? `/books/${encodeURIComponent(fb.job_id)}`
                  : "/library";
              const bookTheme = resolveBookTheme({
                title: fb.title || fb.name,
                author: fb.author,
                extension: fb.extension,
                kind: fb.kind,
              });

              return (
                <div
                  key={bookId}
                  data-book-theme={bookTheme.id}
                  className="flex flex-wrap items-center justify-between gap-4 rounded-md px-2 py-3 transition-colors hover:bg-[var(--c-hover)]"
                >
                  <div className="flex min-w-0 flex-1 items-center gap-4">
                    <BookCover
                      title={fb.title || fb.name}
                      author={fb.author}
                      coverUrl={fb.cover_url ?? null}
                      extension={fb.extension}
                      kind={fb.kind}
                      themeId={bookTheme.id}
                      size="list"
                      decorative
                    />
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[14px] font-semibold text-[var(--c-ink)]">
                        {fb.title || fb.name}
                      </div>
                      <div className="flex items-center gap-1.5 text-xs text-[var(--c-ink-3)]">
                        <span>{isAudiobook ? "Audiobook" : "Book"}</span>
                        {fb.author && (
                          <>
                            <span aria-hidden="true">·</span>
                            <span className="truncate">{fb.author}</span>
                          </>
                        )}
                      </div>
                    </div>
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                    {isAudiobook ? (
                      <>
                        <Button
                          size="sm"
                          variant={isPlayingThis ? "primary" : "ghost"}
                          className={cn(
                            "min-h-11 sm:min-h-0",
                            isPlayingThis
                              ? "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-local-hover)]"
                              : "border-transparent bg-[var(--c-hover)] text-[var(--c-ink)] hover:bg-[var(--c-border-strong)]/40",
                          )}
                          onClick={() => {
                            if (isPlayingThis) {
                              togglePlay();
                            } else {
                              loadBook({
                                id: bookId,
                                bookId,
                                jobId: fb.job_id ?? undefined,
                                audioPath: fb.path,
                                readable,
                                title: fb.title || fb.name,
                                author: fb.author,
                                coverUrl: fb.cover_url ?? null,
                                audioUrl: `/api/library/folders/audio?path=${encodeURIComponent(fb.path)}`,
                              });
                            }
                          }}
                        >
                          {isPlayingThis ? (
                            <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                          ) : (
                            <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
                          )}
                          {isPlayingThis ? "Pause" : "Play"}
                        </Button>
                        {readable && (
                          <ButtonLink
                            to={readerUrl}
                            size="sm"
                            variant="ghost"
                            className="min-h-11 sm:min-h-0"
                          >
                            Read
                          </ButtonLink>
                        )}
                      </>
                    ) : (
                      <>
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={isOpeningLive}
                          className="min-h-11 border-transparent bg-[var(--c-hover)] text-[var(--c-ink)] hover:bg-[var(--c-border-strong)]/40 sm:min-h-0"
                          onClick={() => void openPathLive(fb.path)}
                        >
                          {isOpeningLive ? (
                            <Loader2
                              className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                              aria-hidden="true"
                            />
                          ) : (
                            <Radio className="h-3.5 w-3.5" aria-hidden="true" />
                          )}
                          {isOpeningLive ? "Opening..." : STRINGS.library.readLive}
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          disabled={isStaging}
                          className="min-h-11 sm:min-h-0"
                          onClick={() => void handleStageBook(fb.path)}
                        >
                          {isStaging ? (
                            <Loader2
                              className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                              aria-hidden="true"
                            />
                          ) : (
                            <PlusCircle className="h-3.5 w-3.5" aria-hidden="true" />
                          )}
                          {isStaging ? "Opening..." : STRINGS.library.convertBook}
                        </Button>
                      </>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      <section className="space-y-3" aria-labelledby="home-glance-heading">
        <h2
          id="home-glance-heading"
          className="text-xs font-semibold text-[var(--c-ink-3)]"
        >
          At a Glance
        </h2>
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          <Card className="flex flex-col justify-between gap-4 p-5">
            <div className="space-y-3">
              <div className="flex items-center gap-2.5">
                <div className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-canvas)]">
                  {isProfileVoice ? (
                    <GenderIcon gender="Mixed" className="h-4 w-4" decorative />
                  ) : (
                    <LanguageFlagIcon code={voiceLangCode} label={languageLabel} decorative />
                  )}
                </div>
                <div>
                  <h3 className="text-[13.5px] font-semibold text-[var(--c-ink)]">
                    Current Narrator
                  </h3>
                  <p className="text-[11.5px] text-[var(--c-ink-3)]">
                    Used by default in Reader and Create
                  </p>
                </div>
              </div>

              <dl className="grid grid-cols-2 gap-x-4 gap-y-2.5 text-xs">
                <div>
                  <dt className="text-[var(--c-ink-3)]">Voice</dt>
                  <dd className="truncate font-medium text-[var(--c-ink)]">{voiceLabel}</dd>
                </div>
                <div>
                  <dt className="text-[var(--c-ink-3)]">Engine</dt>
                  <dd className="truncate font-medium text-[var(--c-ink)]">{providerLabel}</dd>
                </div>
                <div>
                  <dt className="text-[var(--c-ink-3)]">Language</dt>
                  <dd className="truncate font-medium text-[var(--c-ink)]">{languageLabel}</dd>
                </div>
                <div>
                  <dt className="text-[var(--c-ink-3)]">Speed</dt>
                  <dd className="font-medium tabular-nums text-[var(--c-ink)]">
                    {speed.toFixed(2).replace(/\.?0+$/, "")}x
                  </dd>
                </div>
              </dl>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button
                size="sm"
                variant="primary"
                aria-busy={narratorPreviewLoading || undefined}
                onClick={() => void handleToggleNarratorPreview()}
                className={cn(
                  "min-h-11 sm:min-h-0",
                  narratorPreviewPlaying &&
                    "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-local-hover)]",
                  narratorPreviewLoading &&
                    "cursor-wait bg-[var(--c-local)] text-[var(--c-primary-ink)] opacity-60",
                )}
              >
                {narratorPreviewLoading ? (
                  <Loader2
                    className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                    aria-hidden="true"
                  />
                ) : narratorPreviewPlaying ? (
                  <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
                )}
                {narratorPreviewPlaying ? "Stop" : "Preview"}
              </Button>
              <ButtonLink to="/voices" variant="secondary" size="sm" className="min-h-11 sm:min-h-0">
                Change in Voices
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </ButtonLink>
              {localProviders.length > 0 && !hasReadyLocalEngine && (
                <ButtonLink to="/models" variant="ghost" size="sm" className="min-h-11 sm:min-h-0">
                  Models
                </ButtonLink>
              )}
            </div>
          </Card>

          <Card className="flex flex-col justify-between gap-4 p-5">
            <div className="space-y-3">
              <div className="flex items-center gap-2.5">
                <div className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink)]">
                  <Activity className="h-4 w-4" aria-hidden="true" />
                </div>
                <div>
                  <h3 className="text-[13.5px] font-semibold text-[var(--c-ink)]">
                    Library & Queue
                  </h3>
                  <p className="text-[11.5px] text-[var(--c-ink-3)]">
                    {folders.length === 0
                      ? "Link a folder in Library to track your books"
                      : `${folders.length} ${folders.length === 1 ? "folder" : "folders"} linked`}
                  </p>
                </div>
              </div>

              <div className="grid grid-cols-4 divide-x divide-[var(--c-border)] border-t border-[var(--c-border)] pt-3.5 text-center">
                <div className="px-2">
                  <div className="text-lg font-semibold tabular-nums text-[var(--c-ink)]">
                    {audiobookCount}
                  </div>
                  <div className="text-[11px] text-[var(--c-ink-3)]">Audio</div>
                </div>
                <div className="px-2">
                  <div className="text-lg font-semibold tabular-nums text-[var(--c-ink)]">
                    {sourceCount}
                  </div>
                  <div className="text-[11px] text-[var(--c-ink-3)]">Books</div>
                </div>
                <div className="px-2">
                  <div className="text-lg font-semibold tabular-nums text-[var(--c-ink)]">
                    {finishedCount}
                  </div>
                  <div className="text-[11px] text-[var(--c-ink-3)]">Finished</div>
                </div>
                <div className="px-2">
                  <div className="text-lg font-semibold tabular-nums text-[var(--c-ink)]">
                    {activeJobs.length}
                  </div>
                  <div className="text-[11px] text-[var(--c-ink-3)]">Queue</div>
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <ButtonLink to="/library" variant="secondary" size="sm" className="min-h-11 sm:min-h-0">
                Library
              </ButtonLink>
              <ButtonLink to="/activity" variant="ghost" size="sm" className="min-h-11 sm:min-h-0">
                Activity
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </ButtonLink>
            </div>
          </Card>
        </div>
      </section>

      <p className="text-center text-[11.5px] text-[var(--c-ink-3)]">
        Press <kbd className="rounded border border-[var(--c-border)] bg-[var(--c-surface)] px-1.5 py-0.5 font-sans text-[10.5px] font-medium text-[var(--c-ink-2)]">Ctrl/Cmd + K</kbd> anytime to jump to any page or book.
      </p>
    </div>
  );
}
