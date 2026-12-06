import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import { ReaderView } from "../components/reader/ReaderView";
import { VoicePickerModal } from "../components/voices/VoicePickerModal";
import { useBookPlayer } from "../lib/bookPlayer";
import { useToast } from "../lib/toast";

/**
 * Synchronized Book Player & Reader page supporting both active/completed
 * conversion jobs (/books/:jobId/reader) and scanned library audiobooks
 * (/library/reader?path=...).
 */
export function ReaderPage() {
  const { jobId } = useParams<{ jobId?: string }>();
  const [searchParams] = useSearchParams();
  const filePath = searchParams.get("path") || undefined;

  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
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
  const loadedTrackKeyRef = useRef<string | null>(null);

  const { data: jobManifest, isLoading: jobManifestLoading } = useQuery({
    queryKey: ["reader-manifest", jobId],
    queryFn: () => api.getReaderManifest(jobId!),
    enabled: Boolean(jobId),
    refetchInterval: (query) => (query.state.data?.is_live ? 3000 : false),
  });

  const { data: folderManifest, isLoading: folderManifestLoading } = useQuery({
    queryKey: ["folder-reader-manifest", filePath],
    queryFn: () => api.getFolderReaderManifest(filePath!),
    enabled: !jobId && Boolean(filePath),
  });

  const { data: chaptersData } = useQuery({
    queryKey: ["job-chapters", jobId],
    queryFn: () => api.getJobChapters(jobId!),
    enabled: Boolean(jobId),
    refetchInterval: () => (jobManifest?.is_live ? 3000 : false),
  });

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });

  const manifest = jobId ? jobManifest : folderManifest;
  const isLoading = jobId ? jobManifestLoading : folderManifestLoading;

  // Load this book into the persistent global BookPlayer only once per book route
  useEffect(() => {
    if (!manifest) return;
    const trackId = jobId
      ? `job:${jobId}`
      : manifest.book_id || (filePath ? `fs:${filePath}` : "");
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
          bookId: manifest.book_id || trackId,
          jobId: jobId || undefined,
          audioPath: filePath || undefined,
          readable: true,
          title: manifest.title,
          author: manifest.author,
          coverUrl:
            manifest.cover_url ||
            (jobId ? `/api/jobs/${encodeURIComponent(jobId)}/cover` : null),
          audioUrl: manifest.audio_url,
          isLive: manifest.is_live,
          chapters: manifest.chapters,
        },
        { autoPlay: false },
      );
    }
  }, [
    manifest,
    jobId,
    filePath,
    activeBook?.id,
    activeBook?.jobId,
    activeBook?.audioPath,
    loadBook,
  ]);

  if (isLoading || !manifest) {
    return (
      <div className="flex flex-1 items-center justify-center py-16 text-sm text-[var(--c-ink-3)]">
        Loading book reader...
      </div>
    );
  }

  const providers = providersData?.providers ?? [];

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
        manifest={manifest}
        jobChapters={jobId ? (chaptersData?.chapters ?? []) : []}
        providers={providers}
        canEditChapters={Boolean(jobId)}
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
