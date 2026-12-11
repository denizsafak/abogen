import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { ReaderManifest } from "../api/types";
import { ReaderView } from "../components/reader/ReaderView";
import { Button } from "../components/ui";
import { VoicePickerModal } from "../components/voices/VoicePickerModal";
import { useBookPlayer } from "../lib/bookPlayer";
import { useSettings } from "../lib/settings";
import { useToast } from "../lib/toast";

export interface ReaderPageProps {
  mode?: "auto" | "listen-only";
}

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
  const { setValues: setSettingValues } = useSettings();
  const {
    activeBook,
    playing,
    waitingForChunk,
    currentTime,
    duration,
    playbackRate,
    listenSession,
    listenCursor,
    listenSentenceTime,
    setPlaybackRate,
    loadBook,
    loadListenOnlySession,
    selectListenOnlySentence,
    selectListenOnlyChapter,
    updateListenOnlyVoice,
    togglePlay,
    seek,
    skipBy,
  } = useBookPlayer();

  const [voiceChapterIdx, setVoiceChapterIdx] = useState<number | null>(null);
  const [listenVoiceModalOpen, setListenVoiceModalOpen] = useState(false);
  const loadedTrackKeyRef = useRef<string | null>(null);

  // Settings query so Reader appearance/typography/layout preferences load cleanly
  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: api.getSettings,
    staleTime: 60_000,
  });

  const { data: jobManifest, isLoading: jobManifestLoading } = useQuery({
    queryKey: ["reader-manifest", jobId],
    queryFn: () => api.getReaderManifest(jobId!),
    enabled: !isListenOnly && Boolean(jobId),
    refetchInterval: (query) => (query.state.data?.is_live ? 3000 : false),
  });

  const { data: folderManifest, isLoading: folderManifestLoading } = useQuery({
    queryKey: ["folder-reader-manifest", filePath],
    queryFn: () => api.getFolderReaderManifest(filePath!),
    enabled: !isListenOnly && !jobId && Boolean(filePath),
  });

  const { data: chaptersData } = useQuery({
    queryKey: ["job-chapters", jobId],
    queryFn: () => api.getJobChapters(jobId!),
    enabled: !isListenOnly && Boolean(jobId),
    refetchInterval: () => (jobManifest?.is_live ? 3000 : false),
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

  // Navigate back to New when user exits Listen Only via the player bar X button
  useEffect(() => {
    if (!isListenOnly || !sessionId) return;
    const onClosed = (evt: Event) => {
      const detail = (evt as CustomEvent).detail as { session_id?: string } | undefined;
      if (!detail?.session_id || detail.session_id === sessionId) {
        closingListenIdRef.current = sessionId;
        navigate("/new");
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
      start: s.id,
      end: s.id + 1,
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

  if (isListenOnly) {
    if (listenLoading || (!listenOnlyManifest && !listenError)) {
      return (
        <div className="flex flex-1 items-center justify-center py-16 text-sm text-[var(--c-ink-3)]">
          Starting Listen Only reader...
        </div>
      );
    }
    if (listenError || !listenOnlyManifest || !listenSession) {
      return (
        <div className="flex flex-1 flex-col items-center justify-center gap-3 py-16 text-center">
          <p className="text-sm text-red-500">
            {listenError || "Listen-only session unavailable."}
          </p>
          <Button variant="secondary" onClick={() => navigate("/new")}>
            Back to New
          </Button>
        </div>
      );
    }

    const activeProvider = providers.find((p) => p.id === listenSession.tts_provider);
    const activeVoiceMeta = activeProvider?.voices.find(
      (v) => v.id === listenSession.voice,
    );
    const listenVoiceLabel =
      activeVoiceMeta?.display_name || listenSession.voice;
    const listenVoiceIsApi =
      activeProvider?.source === "api" ||
      activeProvider?.kind === "openai-compatible";

    return (
      <>
        <ReaderView
          manifest={listenOnlyManifest}
          jobChapters={[]}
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
          initialReaderSettings={settingsData?.settings}
          onChangePlaybackRate={setPlaybackRate}
          onChangeListenOnlyVoice={() => setListenVoiceModalOpen(true)}
          onTogglePlay={togglePlay}
          onSeek={(idx) => seek(Math.round(idx), true)}
          onSelectCue={selectListenOnlySentence}
          onSelectChapter={selectListenOnlyChapter}
          onSkipBy={skipBy}
          onOpenChapterVoicePicker={() => {}}
          onRegenerateChapter={() => {}}
          onSavePronunciation={async () => {}}
        />

        <VoicePickerModal
          open={listenVoiceModalOpen}
          onClose={() => setListenVoiceModalOpen(false)}
          providers={providers}
          selectedProviderId={listenSession.tts_provider}
          selectedVoiceId={listenSession.voice}
          favoriteVoices={providersData?.favorite_voices ?? []}
          title="Switch Narrator Voice"
          onSelect={({ providerId, modelId, voiceId }) => {
            if (!sessionId) return;
            // The listen-only switch writes the one global narrator
            // selection too, so New/Voices/Settings show the same voice.
            void setSettingValues(
              { tts_provider: providerId, tts_model: modelId, voice: voiceId },
              { notifyTitle: "Narrator Voice updated" },
            );
            void updateListenOnlyVoice({
              tts_provider: providerId,
              tts_model: modelId,
              voice: voiceId,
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
  const isLoading = jobId ? jobManifestLoading : folderManifestLoading;

  if (isLoading || !standardManifest) {
    return (
      <div className="flex flex-1 items-center justify-center py-16 text-sm text-[var(--c-ink-3)]">
        Loading book reader...
      </div>
    );
  }

  const handleSavePronunciation = async (
    word: string,
    pronunciation: string,
    regenerateChapterIndex?: number,
  ) => {
    await api.savePronunciation({
      language: "en",
      token: word,
      pronunciation,
    });
    success(`Saved pronunciation rule for "${word}".`);
    if (regenerateChapterIndex !== undefined && jobId) {
      const nextJob = await api.regenerateJobChapter(
        jobId,
        regenerateChapterIndex,
        {},
      );
      await queryClient.invalidateQueries({ queryKey: ["jobs"] });
      navigate(`/books/${encodeURIComponent(nextJob.id)}/reader`);
    }
  };

  return (
    <>
      <ReaderView
        manifest={standardManifest}
        jobChapters={jobId ? (chaptersData?.chapters ?? []) : []}
        providers={providers}
        canEditChapters={Boolean(jobId)}
        playing={playing}
        waitingForChunk={waitingForChunk}
        currentTime={currentTime}
        duration={duration}
        playbackRate={playbackRate}
        initialReaderSettings={settingsData?.settings}
        onChangePlaybackRate={setPlaybackRate}
        onTogglePlay={togglePlay}
        onSeek={(sec) => seek(sec, true)}
        onSkipBy={skipBy}
        onOpenChapterVoicePicker={(idx) => setVoiceChapterIdx(idx)}
        onRegenerateChapter={async (idx) => {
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
        }}
        onSavePronunciation={handleSavePronunciation}
      />

      <VoicePickerModal
        open={voiceChapterIdx !== null}
        onClose={() => setVoiceChapterIdx(null)}
        providers={providers}
        favoriteVoices={providersData?.favorite_voices ?? []}
        title="Override Chapter Voice"
        onSelect={async ({ providerId, modelId, voiceId }) => {
          if (voiceChapterIdx === null || !jobId) return;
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
          navigate(`/books/${encodeURIComponent(nextJob.id)}/reader`);
        }}
      />
    </>
  );
}
