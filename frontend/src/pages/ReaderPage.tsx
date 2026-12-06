import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import { ReaderView } from "../components/reader/ReaderView";
import { VoicePickerModal } from "../components/voices/VoicePickerModal";
import { useBookPlayer } from "../lib/bookPlayer";

/**
 * Synchronized Book Player & Reader page wired to the global BookPlayerProvider
 * so playback persists cleanly across navigation via the Spotify-like bottom bar.
 */
export function ReaderPage() {
  const { jobId } = useParams<{ jobId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const {
    activeBook,
    playing,
    waitingForChunk,
    currentTime,
    duration,
    loadBook,
    togglePlay,
    seek,
    skipBy,
  } = useBookPlayer();

  const [voiceChapterIdx, setVoiceChapterIdx] = useState<number | null>(null);

  const { data: manifest, isLoading } = useQuery({
    queryKey: ["reader-manifest", jobId],
    queryFn: () => api.getReaderManifest(jobId!),
    enabled: Boolean(jobId),
    refetchInterval: (query) => (query.state.data?.is_live ? 4000 : false),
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

  // Load this book into the persistent global BookPlayer when entering Reader
  useEffect(() => {
    if (!manifest || !jobId) return;
    if (activeBook?.jobId !== jobId) {
      loadBook(
        {
          id: `job:${jobId}`,
          jobId,
          title: manifest.title,
          coverUrl: `/api/jobs/${encodeURIComponent(jobId)}/cover`,
          audioUrl: manifest.audio_url,
          isLive: manifest.is_live,
          chapters: manifest.chapters,
        },
        { autoPlay: false }
      );
    }
  }, [manifest, jobId, activeBook?.jobId, loadBook]);

  if (isLoading || !manifest) {
    return (
      <div className="mx-auto max-w-5xl py-16 text-center text-sm text-[var(--c-ink-2)]">
        Loading book reader...
      </div>
    );
  }

  const providers = providersData?.providers ?? [];

  const handleSavePronunciation = async (
    word: string,
    pronunciation: string,
    regenerateChapterIndex?: number
  ) => {
    await api.savePronunciation({
      language: "en",
      token: word,
      pronunciation,
    });
    if (regenerateChapterIndex !== undefined && jobId) {
      const nextJob = await api.regenerateJobChapter(jobId, regenerateChapterIndex, {});
      await queryClient.invalidateQueries({ queryKey: ["jobs"] });
      navigate(`/books/${encodeURIComponent(nextJob.id)}/reader`);
    }
  };

  return (
    <>
      <ReaderView
        manifest={manifest}
        jobChapters={chaptersData?.chapters ?? []}
        providers={providers}
        playing={playing}
        waitingForChunk={waitingForChunk}
        currentTime={currentTime}
        duration={duration}
        onTogglePlay={togglePlay}
        onSeek={(sec) => seek(sec, true)}
        onSkipBy={skipBy}
        onOpenChapterVoicePicker={(idx) => setVoiceChapterIdx(idx)}
        onRegenerateChapter={async (idx) => {
          if (!jobId) return;
          const nextJob = await api.regenerateJobChapter(jobId, idx, {});
          await queryClient.invalidateQueries({ queryKey: ["jobs"] });
          navigate(`/books/${encodeURIComponent(nextJob.id)}/reader`);
        }}
        onSavePronunciation={handleSavePronunciation}
      />

      <VoicePickerModal
        open={voiceChapterIdx !== null}
        onClose={() => setVoiceChapterIdx(null)}
        providers={providers}
        favoriteVoices={providersData?.favorite_voices ?? []}
        disabledVoices={providersData?.disabled_voices ?? []}
        title="Override Chapter Voice"
        onSelect={async ({ providerId, modelId, voiceId }) => {
          if (voiceChapterIdx === null || !jobId) return;
          const nextJob = await api.regenerateJobChapter(jobId, voiceChapterIdx, {
            voice: voiceId,
            tts_provider: providerId,
            tts_model: modelId,
          });
          await queryClient.invalidateQueries({ queryKey: ["jobs"] });
          navigate(`/books/${encodeURIComponent(nextJob.id)}/reader`);
        }}
      />
    </>
  );
}
