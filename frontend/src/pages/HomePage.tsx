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
  Mic2,
  Pause,
  Play,
  PlusCircle,
  Radio,
} from "lucide-react";
import { api } from "../api/client";
import { BookCover } from "../components/books/BookCover";
import {
  Badge,
  Button,
  ButtonLink,
  Card,
  PageHeader,
  ProgressBar,
} from "../components/ui";
import { useLiveReaderLauncher } from "../hooks/useLiveReaderLauncher";
import { STRINGS } from "../i18n/strings";
import { useBookPlayerCore } from "../lib/bookPlayer";
import { formatDuration } from "../lib/format";
import { useSettings } from "../lib/settings";
import { useToast } from "../lib/toast";
import { readerRouteForActiveBook, sortLibraryBooks } from "../lib/workflowUtils";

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
  const showEngineNotice =
    providersData !== undefined && localProviders.length > 0 && !hasReadyLocalEngine;

  const folders = useMemo(() => foldersData?.folders ?? [], [foldersData]);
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
  const voiceLabel = activeVoice?.display_name || voiceId;
  const providerLabel = activeProvider?.name || providerId;
  const languageLabel =
    schemaByKey.get("language")?.option_labels?.[languageCode] || languageCode;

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
      subtitle: string;
      readerUrl: string;
      isPlayingThis?: boolean;
      onPlay: () => void;
    }> = [];

    for (const fb of folderBooks) {
      if (fb.kind !== "audiobook" || fb.finished) continue;
      const bookId = fb.book_id || `fs:${fb.path}`;
      const sidecar = fb.progress;
      const saved = sidecar
        ? {
            position_seconds: Number(sidecar.position_seconds ?? 0),
            duration_seconds: Number(sidecar.duration_seconds ?? fb.duration_seconds ?? 0),
            chapter_title: sidecar.chapter_title ? String(sidecar.chapter_title) : "",
            completed: Boolean(sidecar.completed),
          }
        : getBookProgress(bookId, { jobId: fb.job_id, audioPath: fb.path });
      if (!saved || saved.completed || saved.position_seconds <= 2) continue;
      const dur = saved.duration_seconds || fb.duration_seconds || 0;
      const pct = dur > 0 ? Math.min(99, Math.max(1, Math.round((saved.position_seconds / dur) * 100))) : 0;
      const isPlayingThis =
        playing &&
        (activeBook?.id === bookId || activeBook?.audioPath === fb.path);
      const readerUrl =
        fb.subtitle_path || fb.has_subtitles
          ? `/library/reader?path=${encodeURIComponent(fb.path)}`
          : fb.job_id
            ? `/books/${encodeURIComponent(fb.job_id)}`
            : "/library";
      items.push({
        id: bookId,
        title: fb.title || fb.name,
        author: fb.author,
        coverUrl: fb.cover_url ?? null,
        subtitle: `${saved.chapter_title ? `${saved.chapter_title} - ` : ""}${pct}%${dur > saved.position_seconds ? ` - ${formatDuration(dur - saved.position_seconds)} left` : ""}`,
        readerUrl,
        isPlayingThis,
        onPlay: () => {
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
    return items.slice(0, 3);
  }, [folderBooks, getBookProgress, playing, activeBook?.id, activeBook?.audioPath, togglePlay, loadBook]);

  const activeReaderUrl = readerRouteForActiveBook(activeBook);
  const librarySummary =
    folders.length === 0
      ? "No folders linked yet"
      : `${audiobookCount} ${audiobookCount === 1 ? "audiobook" : "audiobooks"}, ${sourceCount} ${sourceCount === 1 ? "book" : "books"}`;

  return (
    <div className="mx-auto max-w-4xl space-y-8 animate-fade-up">
      <PageHeader
        title={STRINGS.home.title}
        subtitle="Pick up where you left off, or choose how you want to use Abogen."
      />

      {showEngineNotice && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-4 py-3">
          <div className="min-w-0 space-y-0.5">
            <div className="text-[12.5px] font-medium text-[var(--c-ink)]">
              No voice engine is installed yet
            </div>
            <p className="text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
              Start with Kokoro 82M (about 180 MB for Q8_0). It runs on a CPU,
              includes 54 voices, and takes a minute to set up.
            </p>
          </div>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => navigate("/models")}
            className="min-h-11 sm:min-h-0"
          >
            Choose an engine
          </Button>
        </div>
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
                  size="sm"
                  decorative
                />
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="truncate text-[13.5px] font-medium text-[var(--c-ink)]">
                    {item.title}
                  </div>
                  <div className="truncate text-[11.5px] tabular-nums text-[var(--c-ink-3)]">
                    {item.subtitle}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Button
                      size="sm"
                      variant={item.isPlayingThis ? "primary" : "accent"}
                      onClick={item.onPlay}
                      className="min-h-11 sm:min-h-0"
                    >
                      {item.isPlayingThis ? (
                        <Pause className="h-3.5 w-3.5" aria-hidden="true" />
                      ) : (
                        <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
                      )}
                      {item.isPlayingThis ? "Pause" : "Resume"}
                    </Button>
                    <ButtonLink
                      to={item.readerUrl}
                      size="sm"
                      variant="ghost"
                      className="min-h-11 sm:min-h-0"
                    >
                      Read
                    </ButtonLink>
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
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <Card className="flex flex-col justify-between gap-5 p-5">
            <div className="space-y-3">
              <div className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-accent-soft)] text-[var(--c-accent)]">
                <Radio className="h-4 w-4" aria-hidden="true" />
              </div>
              <div className="space-y-1">
                <h3 className="text-[15px] font-semibold text-[var(--c-ink)]">
                  {STRINGS.nav.reader}
                </h3>
                <p className="text-xs leading-relaxed text-[var(--c-ink-2)]">
                  Read any file or pasted text aloud live in memory with zero files saved.
                </p>
              </div>
            </div>
            <div>
              <ButtonLink to="/reader" variant="accent" size="sm" className="min-h-11 sm:min-h-0">
                <BookOpen className="h-3.5 w-3.5" aria-hidden="true" />
                Open Reader
              </ButtonLink>
            </div>
          </Card>

          <Card className="flex flex-col justify-between gap-5 p-5">
            <div className="space-y-3">
              <div className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink)]">
                <PlusCircle className="h-4 w-4" aria-hidden="true" />
              </div>
              <div className="space-y-1">
                <h3 className="text-[15px] font-semibold text-[var(--c-ink)]">
                  {STRINGS.nav.newAudiobook}
                </h3>
                <p className="text-xs leading-relaxed text-[var(--c-ink-2)]">
                  Build saved audiobooks with chapter editing, character voices, and M4B or EPUB 3 export.
                </p>
              </div>
            </div>
            <div>
              <ButtonLink to="/new" variant="secondary" size="sm" className="min-h-11 sm:min-h-0">
                Create Audiobook
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </ButtonLink>
            </div>
          </Card>

          <Card className="flex flex-col justify-between gap-5 p-5">
            <div className="space-y-3">
              <div className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink)]">
                <Library className="h-4 w-4" aria-hidden="true" />
              </div>
              <div className="space-y-1">
                <h3 className="text-[15px] font-semibold text-[var(--c-ink)]">
                  {STRINGS.nav.library}
                </h3>
                <p className="text-xs leading-relaxed text-[var(--c-ink-2)]">
                  Browse, play, organize, and manage your saved books and audiobooks.
                </p>
                <p className="text-[11.5px] font-medium tabular-nums text-[var(--c-ink-3)]">
                  {librarySummary}
                </p>
              </div>
            </div>
            <div>
              <ButtonLink to="/library" variant="secondary" size="sm" className="min-h-11 sm:min-h-0">
                Open Library
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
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
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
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

              return (
                <Card key={bookId} className="flex items-start gap-3 p-3.5">
                  <BookCover
                    title={fb.title || fb.name}
                    author={fb.author}
                    coverUrl={fb.cover_url ?? null}
                    size="sm"
                    decorative
                  />
                  <div className="min-w-0 flex-1 space-y-2">
                    <div className="min-w-0 space-y-0.5">
                      <div className="truncate text-[13.5px] font-medium text-[var(--c-ink)]">
                        {fb.title || fb.name}
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge tone={isAudiobook ? "accent" : "neutral"}>
                          {isAudiobook ? "Audiobook" : "Book"}
                        </Badge>
                        {fb.author && (
                          <span className="truncate text-[11.5px] text-[var(--c-ink-3)]">
                            {fb.author}
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      {isAudiobook ? (
                        <>
                          <Button
                            size="sm"
                            variant={isPlayingThis ? "primary" : "secondary"}
                            className="min-h-11 sm:min-h-0"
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
                            variant="secondary"
                            disabled={isOpeningLive}
                            className="min-h-11 sm:min-h-0"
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
                </Card>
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
                <div className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-accent)]">
                  <Mic2 className="h-4 w-4" aria-hidden="true" />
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
              <ButtonLink to="/voices" variant="secondary" size="sm" className="min-h-11 sm:min-h-0">
                Change in Voices
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </ButtonLink>
              {showEngineNotice && (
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

              <div className="grid grid-cols-2 gap-2.5">
                <div className="rounded-md border border-[var(--c-border)] bg-[var(--c-canvas)] px-3 py-2">
                  <div className="text-[11px] text-[var(--c-ink-3)]">Audiobooks</div>
                  <div className="text-lg font-semibold tabular-nums text-[var(--c-ink)]">
                    {audiobookCount}
                  </div>
                </div>
                <div className="rounded-md border border-[var(--c-border)] bg-[var(--c-canvas)] px-3 py-2">
                  <div className="text-[11px] text-[var(--c-ink-3)]">Source Books</div>
                  <div className="text-lg font-semibold tabular-nums text-[var(--c-ink)]">
                    {sourceCount}
                  </div>
                </div>
                <div className="rounded-md border border-[var(--c-border)] bg-[var(--c-canvas)] px-3 py-2">
                  <div className="text-[11px] text-[var(--c-ink-3)]">Finished</div>
                  <div className="text-lg font-semibold tabular-nums text-[var(--c-ink)]">
                    {finishedCount}
                  </div>
                </div>
                <div className="rounded-md border border-[var(--c-border)] bg-[var(--c-canvas)] px-3 py-2">
                  <div className="text-[11px] text-[var(--c-ink-3)]">Active Queue</div>
                  <div className="text-lg font-semibold tabular-nums text-[var(--c-ink)]">
                    {activeJobs.length}
                  </div>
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
