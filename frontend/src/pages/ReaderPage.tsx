import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle } from "lucide-react";
import { api } from "../api/client";
import type { JobChapterDTO, ReaderManifest } from "../api/types";
import { ReaderLaunchpad } from "../components/reader/ReaderLaunchpad";
import { ReaderView } from "../components/reader/ReaderView";
import { Alert, Button, EmptyState, LoadingState } from "../components/ui";
import { VoicePickerModal } from "../components/voices/VoicePickerModal";
import { useBookPlayerCore, useBookPlayerProgress } from "../lib/bookPlayer";
import { errorMessageOrString } from "../lib/errors";
import { resolveProviderLanguage } from "../lib/languageSystem";
import { useSettings } from "../lib/settings";
import { useToast } from "../lib/toast";

export interface ReaderPageProps {
  mode?: "auto" | "listen-only";
}

const EMPTY_JOB_CHAPTERS: JobChapterDTO[] = [];
const NOOP_INDEX = (_idx: number) => {};
const ASYNC_NOOP_PRONUNCIATION = async () => {};

/**
 * Unified Book Player & Reader route handler supporting:
 * - Active/completed jobs (/books/:jobId/reader)
 * - Scanned library audiobooks (/library/reader?path=...)
 * - Zero-storage Listen Only live TTS sessions (/listen/:sessionId)
 */
export function ReaderPage({ mode = "auto" }: ReaderPageProps) {
  const { jobId, sessionId } = useParams<{
    jobId?: string;
    sessionId?: string;
  }>();
  const [searchParams] = useSearchParams();
  const filePath = searchParams.get("path") || undefined;
  const isListenOnly = mode === "listen-only" || Boolean(sessionId);

  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const {
    setValues: setSettingValues,
    values: settingValues,
    schemaByKey,
  } = useSettings();
  const {
    activeBook,
    playing,
    waitingForChunk,
    duration,
    playbackRate,
    listenSession,
    setPlaybackRate,
    loadBook,
    loadListenOnlySession,
    selectListenOnlySentence,
    selectListenOnlyChapter,
    updateListenOnlyVoice,
    togglePlay,
    seek,
    skipBy,
  } = useBookPlayerCore();
  const { currentTime, listenCursor, listenSentenceTime } = useBookPlayerProgress();

  const [voiceChapterIdx, setVoiceChapterIdx] = useState<number | null>(null);
  const [listenVoiceModalOpen, setListenVoiceModalOpen] = useState(false);
  const [cancellingLiveJob, setCancellingLiveJob] = useState(false);
  const loadedTrackKeyRef = useRef<string | null>(null);

  const handleListenSeek = useCallback(
    (idx: number) => seek(Math.round(idx), true),
    [seek],
  );
  const handleStandardSeek = useCallback(
    (sec: number) => seek(sec, true),
    [seek],
  );
  const handleOpenListenVoice = useCallback(
    () => setListenVoiceModalOpen(true),
    [],
  );
  const handleOpenChapterVoicePicker = useCallback(
    (idx: number) => setVoiceChapterIdx(idx),
    [],
  );

  const {
    data: jobManifest,
    isLoading: jobManifestLoading,
    isFetching: jobManifestFetching,
    isError: jobManifestError,
    error: jobManifestErrorValue,
    refetch: refetchJobManifest,
  } = useQuery({
    queryKey: ["reader-manifest", jobId],
    queryFn: () => api.getReaderManifest(jobId!),
    enabled: !isListenOnly && Boolean(jobId),
    // Once the player owns this book it already polls the same manifest
    // query key, so the reader does not schedule a second poll loop.
      refetchInterval: (query) => {
        if (activeBook?.jobId === jobId) return false;
        const status = query.state.data?.status;
        if (status === "cancelled" || status === "failed" || status === "completed") {
          return false;
        }
        return query.state.data?.is_live ? 3000 : false;
      },
  });

  const {
    data: folderManifest,
    isLoading: folderManifestLoading,
    isFetching: folderManifestFetching,
    isError: folderManifestError,
    error: folderManifestErrorValue,
    refetch: refetchFolderManifest,
  } = useQuery({
    queryKey: ["folder-reader-manifest", filePath],
    queryFn: () => api.getFolderReaderManifest(filePath!),
    enabled: !isListenOnly && !jobId && Boolean(filePath),
  });

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });

  // ── Standard / Live-Job Mode Loader ─────────────────────────────────────────
  useEffect(() => {
    if (isListenOnly) return;
    if (!activeBook) {
      loadedTrackKeyRef.current = null;
    }
  }, [isListenOnly, activeBook]);

  const standardManifest = jobId ? jobManifest : folderManifest;

  // The reader manifest already carries the merged job chapter list, so the
  // reader uses it directly instead of polling a second chapters query.
  const jobChapters = useMemo<JobChapterDTO[]>(() => {
    if (!jobId || !jobManifest) return [];
    return (jobManifest.chapters ?? []).map((chapter, index) => {
      const start = Number(chapter.start ?? 0);
      const end = Number(chapter.end ?? 0);
      return {
        index: chapter.index ?? index,
        title: chapter.title,
        status: chapter.status ?? (chapter.ready ? "ready" : "pending"),
        start,
        end,
        duration: Number(chapter.duration ?? Math.max(0, end - start)),
        voice: chapter.voice ?? "",
        characters: chapter.characters ?? 0,
      };
    });
  }, [jobId, jobManifest]);

  useEffect(() => {
    if (isListenOnly || !standardManifest) return;
    const trackId = jobId
      ? `job:${jobId}`
      : standardManifest.book_id || (filePath ? `fs:${filePath}` : "");
    if (!trackId) return;
    if (loadedTrackKeyRef.current === trackId) return;
    loadedTrackKeyRef.current = trackId;

    const alreadyLoaded = jobId
      ? activeBook?.jobId === jobId
      : activeBook?.id === trackId || activeBook?.audioPath === filePath;

    if (!alreadyLoaded) {
      loadBook(
        {
          id: trackId,
          bookId: standardManifest.book_id || trackId,
          jobId: jobId || undefined,
          audioPath: filePath || undefined,
          readable: true,
          title: standardManifest.title,
          author: standardManifest.author,
          coverUrl:
            standardManifest.cover_url ||
            (jobId ? `/api/jobs/${encodeURIComponent(jobId)}/cover` : null),
          audioUrl: standardManifest.audio_url,
          isLive: standardManifest.is_live,
          chapters: standardManifest.chapters,
        },
        { autoPlay: Boolean(standardManifest.is_live) },
      );
    }
  }, [
    isListenOnly,
    standardManifest,
    jobId,
    filePath,
    activeBook?.id,
    activeBook?.jobId,
    activeBook?.audioPath,
    loadBook,
  ]);

  // ── Zero-Storage Listen-Only Session Loader (playback handled by BookPlayerProvider) ──
  const [listenLoading, setListenLoading] = useState(false);
  const [listenError, setListenError] = useState<string | null>(null);
  const closingListenIdRef = useRef<string | null>(null);

  useEffect(() => {
    if (!isListenOnly || !sessionId) return;
    if (closingListenIdRef.current === sessionId) return;
    if (listenSession?.session_id === sessionId) {
      setListenLoading(false);
      setListenError(null);
      return;
    }
    let active = true;
    setListenLoading(true);
    setListenError(null);

    api
      .getListenOnlySession(sessionId)
      .then((sess) => {
        if (!active || closingListenIdRef.current === sessionId) return;
        loadListenOnlySession(sess);
      })
      .catch((err) => {
        if (active && closingListenIdRef.current !== sessionId) {
          setListenError(
            err instanceof Error ? err.message : "Listen-only session not found",
          );
        }
      })
      .finally(() => {
        if (active) setListenLoading(false);
      });

    return () => {
      active = false;
    };
  }, [isListenOnly, sessionId, listenSession?.session_id, loadListenOnlySession]);

  // Navigate back to Reader launchpad when user exits Listen Only via the player bar X button
  useEffect(() => {
    if (!isListenOnly || !sessionId) return;
    const onClosed = (evt: Event) => {
      const detail = (evt as CustomEvent).detail as { session_id?: string } | undefined;
      if (!detail?.session_id || detail.session_id === sessionId) {
        closingListenIdRef.current = sessionId;
        navigate("/reader");
      }
    };
    window.addEventListener("abogen:listen-closed", onClosed);
    return () => window.removeEventListener("abogen:listen-closed", onClosed);
  }, [isListenOnly, sessionId, navigate]);

  // Build synthetic ReaderManifest when in Listen Only mode
  const listenOnlyManifest = useMemo<ReaderManifest | null>(() => {
    if (!listenSession) return null;
    const cues = listenSession.sentences.map((s) => ({
      id: s.id,
      chapter_index: s.chapter_index,
      paragraph_index: s.paragraph_index,
      start: 0,
      end: typeof s.duration === "number" && s.duration > 0 ? s.duration : 0,
      text: s.text,
      words: s.words ?? null,
      status: s.status,
    }));
    const chapters = listenSession.chapters.map((ch) => ({
      index: ch.index,
      chapter_index: ch.index,
      title: ch.title,
      start: 0,
      end: 0,
      ready: true,
      status: "ready",
    }));
    return {
      job_id: "",
      title: listenSession.title,
      author: listenSession.author,
      status: playing ? "running" : "paused",
      progress:
        listenSession.sentences.length > 0
          ? listenCursor / listenSession.sentences.length
          : 0,
      is_live: true,
      audio_url: null,
      epub_url: null,
      subtitle_urls: [],
      chapters,
      live_chunks: [],
      cues,
    };
  }, [listenSession, playing, listenCursor]);

  const providers = providersData?.providers ?? [];

  // Pronunciation dictionaries use two-letter language codes; derive the
  // rule language from the shared language setting instead of hardcoding en.
  const pronunciationLanguage = useMemo(() => {
    const raw = settingValues.language;
    const primary =
      typeof raw === "string" && raw.trim()
        ? raw.trim().split(/[-_]/)[0].toLowerCase()
        : "";
    return primary || "en";
  }, [settingValues.language]);

  const handleSavePronunciation = useCallback(
    async (
      word: string,
      pronunciation: string,
      regenerateChapterIndex?: number,
    ) => {
      try {
        await api.savePronunciation({
          language: pronunciationLanguage,
          token: word,
          pronunciation,
        });
        success(`Saved pronunciation rule for "${word}".`);
        await queryClient.invalidateQueries({ queryKey: ["pronunciations"] });
        if (regenerateChapterIndex !== undefined && jobId) {
          const nextJob = await api.regenerateJobChapter(
            jobId,
            regenerateChapterIndex,
            {},
          );
          await queryClient.invalidateQueries({ queryKey: ["jobs"] });
          await queryClient.invalidateQueries({ queryKey: ["job-chapters", jobId] });
          navigate(`/books/${encodeURIComponent(nextJob.id)}/reader`);
        }
      } catch (err) {
        const message = errorMessageOrString(
          err,
          "Failed to save the pronunciation rule.",
        );
        toastError(message);
        throw err instanceof Error ? err : new Error(message);
      }
    },
    [jobId, navigate, pronunciationLanguage, queryClient, success, toastError],
  );

  const handleRegenerateChapter = useCallback(
    async (idx: number) => {
      if (!jobId) return;
      try {
        const nextJob = await api.regenerateJobChapter(jobId, idx, {});
        await queryClient.invalidateQueries({ queryKey: ["jobs"] });
        navigate(`/books/${encodeURIComponent(nextJob.id)}/reader`);
      } catch (err) {
        toastError(
          err instanceof Error ? err.message : "Failed to regenerate chapter",
        );
      }
    },
    [jobId, navigate, queryClient, toastError],
  );

  const handleCancelLiveJob = useCallback(async () => {
    if (!jobId || cancellingLiveJob) return;
    setCancellingLiveJob(true);
    try {
      await api.cancelJob(jobId);
      queryClient.setQueryData<ReaderManifest>(
        ["reader-manifest", jobId],
        (prev) =>
          prev ? { ...prev, status: "cancelled", is_live: false } : prev,
      );
      window.dispatchEvent(
        new CustomEvent("abogen:job-status", {
          detail: { job_id: jobId, status: "cancelled" },
        }),
      );
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({ queryKey: ["activity"] });
      success("Conversion cancelled.");
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : "Could not cancel conversion.",
      );
    } finally {
      setCancellingLiveJob(false);
    }
  }, [jobId, cancellingLiveJob, queryClient, success, toastError]);

  if (isListenOnly) {
    if (listenLoading || (!listenOnlyManifest && !listenError)) {
      return (
        <LoadingState
          label="Starting Listen Only reader..."
          className="flex-1 py-16"
        />
      );
    }
    if (listenError || !listenOnlyManifest || !listenSession) {
      return (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 px-6 py-16 text-center">
          <Alert
            tone="danger"
            title="Listen-only session unavailable"
            className="w-full max-w-lg text-left"
          >
            {listenError || "This listen-only session is no longer available."}
          </Alert>
          <div className="flex flex-wrap justify-center gap-2">
            <Button variant="primary" onClick={() => navigate("/reader")}>
              Back to Reader
            </Button>
            <Button variant="secondary" onClick={() => navigate("/library")}>
              Back to Library
            </Button>
          </div>
        </div>
      );
    }

    const activeProvider = providers.find((p) => p.id === listenSession.tts_provider);
    const activeVoiceMeta = activeProvider?.voices.find(
      (v) => v.id === listenSession.voice,
    );
    const activeListenLanguage =
      listenSession.language || String(settingValues.language || "en-US");
    const listenVoiceLabel =
      activeVoiceMeta?.display_name || listenSession.voice;
    const listenVoiceIsApi =
      activeProvider?.source === "api" ||
      activeProvider?.kind === "openai-compatible";

    return (
      <>
        <ReaderView
          manifest={listenOnlyManifest}
          jobChapters={EMPTY_JOB_CHAPTERS}
          providers={providers}
          canEditChapters={false}
          isListenOnly
          listenOnlyActiveCueId={listenCursor}
          listenOnlyVoiceLabel={listenVoiceLabel}
          listenOnlyVoiceIsApi={listenVoiceIsApi}
          playing={playing}
          waitingForChunk={waitingForChunk}
          currentTime={listenSentenceTime}
          duration={duration}
          playbackRate={playbackRate}
          initialReaderSettings={settingValues}
          onChangePlaybackRate={setPlaybackRate}
          onChangeListenOnlyVoice={handleOpenListenVoice}
          onTogglePlay={togglePlay}
          onSeek={handleListenSeek}
          onSelectCue={selectListenOnlySentence}
          onSelectChapter={selectListenOnlyChapter}
          onSkipBy={skipBy}
          onOpenChapterVoicePicker={NOOP_INDEX}
          onRegenerateChapter={NOOP_INDEX}
          onSavePronunciation={ASYNC_NOOP_PRONUNCIATION}
        />

        <VoicePickerModal
          open={listenVoiceModalOpen}
          onClose={() => setListenVoiceModalOpen(false)}
          selectedProviderId={listenSession.tts_provider}
          selectedVoiceId={listenSession.voice}
          title="Switch Narrator Voice"
          onSelect={({ providerId, modelId, voiceId }) => {
            if (!sessionId) return;
            const nextProvider = providers.find((p) => p.id === providerId);
            const nextLanguage = resolveProviderLanguage(
              nextProvider,
              activeListenLanguage,
              schemaByKey.get("language")?.option_labels ?? {},
            );
            // The listen-only switch writes the one global narrator
            // selection too, so New/Voices/Settings show the same voice.
            void setSettingValues(
              {
                tts_provider: providerId,
                tts_model: modelId,
                voice: voiceId,
                language: nextLanguage,
              },
              { notifyTitle: "Narrator Voice updated" },
            );
            void updateListenOnlyVoice({
              tts_provider: providerId,
              tts_model: modelId,
              voice: voiceId,
              language: nextLanguage,
            }).catch((err) =>
              toastError(
                err instanceof Error ? err.message : "Failed to switch voice",
              ),
            );
          }}
        />
      </>
    );
  }

  // ── Standard & Live Job Reader Rendering ────────────────────────────────────
  const hasReaderTarget = Boolean(jobId || filePath);
  const standardLoading = jobId ? jobManifestLoading : folderManifestLoading;
  const standardFetching = jobId ? jobManifestFetching : folderManifestFetching;
  const standardError = jobId ? jobManifestError : folderManifestError;
  const standardErrorValue = jobId
    ? jobManifestErrorValue
    : folderManifestErrorValue;
  const refetchStandard = jobId ? refetchJobManifest : refetchFolderManifest;

  if (!hasReaderTarget) {
    return <ReaderLaunchpad />;
  }

  if (standardLoading || (standardFetching && !standardManifest)) {
    return (
      <LoadingState
        label="Loading book reader..."
        className="flex-1 py-16"
      />
    );
  }

  if (!standardManifest) {
    const message = errorMessageOrString(
      standardErrorValue,
      jobId
        ? "This job could not be found or was removed."
        : "This audiobook file could not be found.",
    );
    return (
      <div className="flex flex-1 flex-col items-center justify-center px-6 py-16">
        <EmptyState
          icon={<AlertTriangle className="h-5 w-5" aria-hidden="true" />}
          title="Could not open the reader"
          description={
            standardError
              ? "The book manifest could not be loaded. Check that the book still exists, then try again."
              : "The book manifest is not available for this book."
          }
          action={
            <div className="flex flex-wrap justify-center gap-2">
              <Button
                variant="secondary"
                onClick={() => void refetchStandard()}
              >
                Try again
              </Button>
              <Button variant="primary" onClick={() => navigate("/library")}>
                Back to Library
              </Button>
              <Button variant="secondary" onClick={() => navigate("/new")}>
                New Audiobook
              </Button>
            </div>
          }
        />
        {standardError && (
          <Alert
            tone="danger"
            title="Reader manifest unavailable"
            className="mt-4 w-full max-w-lg"
          >
            {message}
          </Alert>
        )}
      </div>
    );
  }

  return (
    <>
      <ReaderView
        manifest={standardManifest}
        jobChapters={jobChapters}
        providers={providers}
        canEditChapters={Boolean(jobId)}
        playing={playing}
        waitingForChunk={waitingForChunk}
        currentTime={currentTime}
        duration={duration}
        playbackRate={playbackRate}
        initialReaderSettings={settingValues}
        onChangePlaybackRate={setPlaybackRate}
        onTogglePlay={togglePlay}
        onSeek={handleStandardSeek}
        onSkipBy={skipBy}
        onOpenChapterVoicePicker={handleOpenChapterVoicePicker}
        onCancelLiveJob={
          jobId && standardManifest.is_live ? handleCancelLiveJob : undefined
        }
        cancellingLiveJob={cancellingLiveJob}
        onRegenerateChapter={handleRegenerateChapter}
        onSavePronunciation={handleSavePronunciation}
      />

      <VoicePickerModal
        open={voiceChapterIdx !== null}
        onClose={() => setVoiceChapterIdx(null)}
        title="Override Chapter Voice"
        onSelect={async ({ providerId, modelId, voiceId }) => {
          if (voiceChapterIdx === null || !jobId) return;
          try {
            const nextJob = await api.regenerateJobChapter(
              jobId,
              voiceChapterIdx,
              {
                voice: voiceId,
                tts_provider: providerId,
                tts_model: modelId,
              },
            );
            await queryClient.invalidateQueries({ queryKey: ["jobs"] });
            await queryClient.invalidateQueries({
              queryKey: ["job-chapters", jobId],
            });
            navigate(`/books/${encodeURIComponent(nextJob.id)}/reader`);
          } catch (err) {
            toastError(
              errorMessageOrString(
                err,
                "Failed to override the chapter voice.",
              ),
            );
          }
        }}
      />
    </>
  );
}
