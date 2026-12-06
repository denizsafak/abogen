import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { ReaderChapter, ReaderLiveChunk } from "../api/types";
import { voicePreviewController } from "./voicePreviewPlayer";

export type SleepTimerState =
  | { mode: "off" }
  | { mode: "minutes"; minutes: number; endsAt: number }
  | { mode: "chapter_end" };

export interface ActiveBookTrack {
  id: string;
  jobId?: string;
  title: string;
  author?: string;
  coverUrl?: string | null;
  audioUrl?: string | null;
  isLive?: boolean;
  chapters?: ReaderChapter[];
}

interface BookPlayerContextValue {
  activeBook: ActiveBookTrack | null;
  chapters: ReaderChapter[];
  currentChapterIndex: number;
  playing: boolean;
  waitingForChunk: boolean;
  isLive: boolean;
  usingFullAudio: boolean;
  currentTime: number;
  duration: number;
  playbackRate: number;
  volume: number;
  muted: boolean;
  sleepTimer: SleepTimerState;
  sleepRemainingSec: number | null;
  loadBook: (book: ActiveBookTrack, options?: { autoPlay?: boolean; startTime?: number }) => void;
  play: () => Promise<void>;
  pause: () => void;
  togglePlay: () => void;
  seek: (seconds: number, autoPlay?: boolean) => void;
  skipBy: (deltaSeconds: number) => void;
  nextChapter: () => void;
  prevChapter: () => void;
  setPlaybackRate: (rate: number) => void;
  setVolume: (vol: number) => void;
  toggleMute: () => void;
  setSleepTimerMinutes: (minutes: number | null) => void;
  setSleepAtChapterEnd: () => void;
  closePlayer: () => void;
}

const BookPlayerContext = createContext<BookPlayerContextValue | null>(null);

/**
 * Persistent global audiobook player context powering both the Spotify-like
 * bottom BookPlayerBar and the full Book Player / Reader view.
 * Strictly isolated from inline voice previews.
 */
export function BookPlayerProvider({ children }: { children: React.ReactNode }) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const preloadRef = useRef<HTMLAudioElement | null>(null);
  const pendingOffsetRef = useRef<number | null>(null);
  const wantsPlayRef = useRef(false);
  const prevChapterIdxRef = useRef(0);

  const [activeBook, setActiveBook] = useState<ActiveBookTrack | null>(null);
  const [activeChunkIdx, setActiveChunkIdx] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [waitingForChunk, setWaitingForChunk] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [fullDuration, setFullDuration] = useState(0);
  const [playbackRate, setPlaybackRate] = useState(1.0);
  const [volume, setVolume] = useState(1.0);
  const [muted, setMuted] = useState(false);
  const [sleepTimer, setSleepTimer] = useState<SleepTimerState>({ mode: "off" });
  const [sleepRemainingSec, setSleepRemainingSec] = useState<number | null>(null);

  const jobId = activeBook?.jobId;
  const { data: manifest } = useQuery({
    queryKey: ["reader-manifest", jobId],
    queryFn: () => api.getReaderManifest(jobId!),
    enabled: Boolean(jobId),
    refetchInterval: (query) => (query.state.data?.is_live ? 4000 : false),
  });

  const isLive = Boolean(manifest?.is_live ?? activeBook?.isLive);
  const resolvedAudioUrl = manifest?.audio_url ?? activeBook?.audioUrl ?? null;
  const liveChunks: ReaderLiveChunk[] = useMemo(
    () => manifest?.live_chunks ?? [],
    [manifest?.live_chunks]
  );
  const chapters: ReaderChapter[] = useMemo(
    () => manifest?.chapters ?? manifest?.metadata?.chapters ?? activeBook?.chapters ?? [],
    [manifest?.chapters, manifest?.metadata?.chapters, activeBook?.chapters]
  );

  const usingFullAudio = Boolean(resolvedAudioUrl);

  const duration = useMemo(() => {
    if (usingFullAudio && fullDuration > 0) return fullDuration;
    if (liveChunks.length > 0) return liveChunks[liveChunks.length - 1].end;
    if (chapters.length > 0) {
      const lastEnd = chapters[chapters.length - 1]?.end;
      if (typeof lastEnd === "number" && lastEnd > 0) return lastEnd;
    }
    return fullDuration;
  }, [usingFullAudio, fullDuration, liveChunks, chapters]);

  const activeSrc = useMemo(() => {
    if (!activeBook) return null;
    if (resolvedAudioUrl) return resolvedAudioUrl;
    return liveChunks[activeChunkIdx]?.url ?? null;
  }, [activeBook, resolvedAudioUrl, liveChunks, activeChunkIdx]);

  const currentChapterIndex = useMemo(() => {
    if (chapters.length === 0) return 0;
    const hit = chapters.findIndex(
      (ch) => currentTime >= ch.start && currentTime < (ch.end > ch.start ? ch.end : Number.POSITIVE_INFINITY)
    );
    if (hit !== -1) return hit;
    let passed = 0;
    for (let i = 0; i < chapters.length; i += 1) {
      if (chapters[i].start <= currentTime) passed = i;
    }
    return passed;
  }, [chapters, currentTime]);

  const pause = useCallback(() => {
    wantsPlayRef.current = false;
    setWaitingForChunk(false);
    setPlaying(false);
    audioRef.current?.pause();
  }, []);

  // Ensure inline voice previews pause an actively playing audiobook without closing it
  useEffect(() => {
    voicePreviewController.setBeforePlayHook(() => {
      if (audioRef.current && !audioRef.current.paused) {
        pause();
      }
    });
    return () => voicePreviewController.setBeforePlayHook(null);
  }, [pause]);

  // Preload next live chunk
  useEffect(() => {
    if (usingFullAudio || !activeBook) return;
    const nextChunk = liveChunks[activeChunkIdx + 1];
    if (!nextChunk) return;
    const pre = new Audio();
    pre.preload = "auto";
    pre.src = nextChunk.url;
    preloadRef.current = pre;
    return () => {
      pre.src = "";
    };
  }, [usingFullAudio, activeBook, liveChunks, activeChunkIdx]);

  // Auto-advance live chunk when waiting at frontier
  useEffect(() => {
    if (usingFullAudio || !waitingForChunk) return;
    if (activeChunkIdx + 1 < liveChunks.length) {
      setWaitingForChunk(false);
      wantsPlayRef.current = true;
      pendingOffsetRef.current = 0;
      setActiveChunkIdx((idx) => idx + 1);
    }
  }, [usingFullAudio, waitingForChunk, activeChunkIdx, liveChunks.length]);

  // Sync element playbackRate, volume, and muted state
  useEffect(() => {
    const el = audioRef.current;
    if (!el) return;
    el.playbackRate = playbackRate;
    el.volume = muted ? 0 : volume;
  }, [playbackRate, volume, muted, activeSrc]);

  // Smooth RAF progress updates while playing
  useEffect(() => {
    if (!playing || waitingForChunk) return;
    let raf = 0;
    const tick = () => {
      const el = audioRef.current;
      if (el && !el.paused) {
        if (usingFullAudio) {
          setCurrentTime(el.currentTime || 0);
        } else {
          const chunk = liveChunks[activeChunkIdx];
          setCurrentTime((chunk?.start ?? 0) + (el.currentTime || 0));
        }
      }
      raf = window.requestAnimationFrame(tick);
    };
    raf = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(raf);
  }, [playing, waitingForChunk, usingFullAudio, liveChunks, activeChunkIdx]);

  // Sleep timer: countdown + end-of-chapter handling
  useEffect(() => {
    if (sleepTimer.mode === "off") {
      setSleepRemainingSec(null);
      return;
    }
    if (sleepTimer.mode === "chapter_end") {
      setSleepRemainingSec(null);
      return;
    }
    const tick = () => {
      const rem = Math.max(0, Math.ceil((sleepTimer.endsAt - Date.now()) / 1000));
      setSleepRemainingSec(rem);
      if (rem <= 0) {
        pause();
        setSleepTimer({ mode: "off" });
      }
    };
    tick();
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [sleepTimer, pause]);

  useEffect(() => {
    if (
      sleepTimer.mode === "chapter_end" &&
      playing &&
      currentChapterIndex > prevChapterIdxRef.current
    ) {
      pause();
      setSleepTimer({ mode: "off" });
    }
    prevChapterIdxRef.current = currentChapterIndex;
  }, [currentChapterIndex, playing, sleepTimer.mode, pause]);

  const play = useCallback(async () => {
    voicePreviewController.stop();
    wantsPlayRef.current = true;
    setWaitingForChunk(false);
    const el = audioRef.current;
    if (!el || !activeSrc) {
      if (isLive) {
        setWaitingForChunk(true);
        setPlaying(true);
      }
      return;
    }
    try {
      await el.play();
      setPlaying(true);
    } catch {
      setPlaying(false);
      wantsPlayRef.current = false;
    }
  }, [activeSrc, isLive]);

  const togglePlay = useCallback(() => {
    if (playing) pause();
    else void play();
  }, [playing, pause, play]);

  const seek = useCallback(
    (targetSeconds: number, autoPlay = true) => {
      const clamped = Math.max(0, targetSeconds);
      if (usingFullAudio) {
        const el = audioRef.current;
        if (el) {
          el.currentTime = Math.min(clamped, el.duration || clamped);
          setCurrentTime(el.currentTime);
          if (autoPlay) {
            voicePreviewController.stop();
            wantsPlayRef.current = true;
            void el.play().then(() => setPlaying(true)).catch(() => {});
          }
        } else {
          pendingOffsetRef.current = clamped;
          setCurrentTime(clamped);
          if (autoPlay) wantsPlayRef.current = true;
        }
        return;
      }

      if (liveChunks.length === 0) return;
      let targetIdx = liveChunks.findIndex((c) => clamped >= c.start && clamped <= c.end);
      if (targetIdx === -1) {
        targetIdx = clamped > liveChunks[liveChunks.length - 1].end ? liveChunks.length - 1 : 0;
      }
      const chunk = liveChunks[targetIdx];
      const offset = Math.max(0, Math.min(clamped - chunk.start, chunk.duration));
      setWaitingForChunk(false);
      setCurrentTime(chunk.start + offset);

      if (targetIdx === activeChunkIdx && audioRef.current) {
        audioRef.current.currentTime = offset;
        if (autoPlay) {
          voicePreviewController.stop();
          wantsPlayRef.current = true;
          void audioRef.current.play().then(() => setPlaying(true)).catch(() => {});
        }
      } else {
        wantsPlayRef.current = autoPlay || playing;
        pendingOffsetRef.current = offset;
        setActiveChunkIdx(targetIdx);
        if (autoPlay) setPlaying(true);
      }
    },
    [usingFullAudio, liveChunks, activeChunkIdx, playing]
  );

  const skipBy = useCallback(
    (deltaSeconds: number) => {
      seek(currentTime + deltaSeconds, playing);
    },
    [seek, currentTime, playing]
  );

  const nextChapter = useCallback(() => {
    if (chapters.length === 0) return;
    const nextIdx = Math.min(chapters.length - 1, currentChapterIndex + 1);
    seek(chapters[nextIdx]?.start ?? 0, true);
  }, [chapters, currentChapterIndex, seek]);

  const prevChapter = useCallback(() => {
    if (chapters.length === 0) {
      seek(0, playing);
      return;
    }
    const cur = chapters[currentChapterIndex];
    if (cur && currentTime - cur.start > 3) {
      seek(cur.start, playing);
      return;
    }
    const prevIdx = Math.max(0, currentChapterIndex - 1);
    seek(chapters[prevIdx]?.start ?? 0, playing);
  }, [chapters, currentChapterIndex, currentTime, playing, seek]);

  const loadBook = useCallback(
    (book: ActiveBookTrack, options?: { autoPlay?: boolean; startTime?: number }) => {
      const autoPlay = options?.autoPlay ?? true;
      const startTime = options?.startTime;

      if (activeBook?.id === book.id) {
        setActiveBook((prev) => (prev ? { ...prev, ...book } : book));
        if (typeof startTime === "number") {
          seek(startTime, autoPlay);
        } else if (autoPlay && !playing) {
          void play();
        }
        return;
      }

      if (autoPlay) {
        voicePreviewController.stop();
      }
      pendingOffsetRef.current = typeof startTime === "number" ? startTime : 0;
      wantsPlayRef.current = autoPlay;
      setActiveChunkIdx(0);
      setCurrentTime(typeof startTime === "number" ? startTime : 0);
      setFullDuration(0);
      setWaitingForChunk(false);
      setPlaying(autoPlay);
      setActiveBook(book);
    },
    [activeBook?.id, play, playing, seek]
  );

  const closePlayer = useCallback(() => {
    pause();
    setActiveBook(null);
    setCurrentTime(0);
    setFullDuration(0);
    setActiveChunkIdx(0);
    setSleepTimer({ mode: "off" });
  }, [pause]);

  const toggleMute = useCallback(() => setMuted((m) => !m), []);

  const setSleepTimerMinutes = useCallback((minutes: number | null) => {
    if (!minutes || minutes <= 0) {
      setSleepTimer({ mode: "off" });
    } else {
      setSleepTimer({
        mode: "minutes",
        minutes,
        endsAt: Date.now() + minutes * 60_000,
      });
    }
  }, []);

  const setSleepAtChapterEnd = useCallback(() => {
    prevChapterIdxRef.current = currentChapterIndex;
    setSleepTimer({ mode: "chapter_end" });
  }, [currentChapterIndex]);

  // Global keyboard shortcuts when an audiobook is loaded and user is not typing
  useEffect(() => {
    if (!activeBook) return;
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) ||
          target.isContentEditable)
      ) {
        return;
      }
      if (e.code === "Space") {
        e.preventDefault();
        togglePlay();
      } else if (e.code === "ArrowLeft") {
        e.preventDefault();
        skipBy(-15);
      } else if (e.code === "ArrowRight") {
        e.preventDefault();
        skipBy(15);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [activeBook, togglePlay, skipBy]);

  const handleLoadedMetadata = () => {
    const el = audioRef.current;
    if (!el) return;
    el.playbackRate = playbackRate;
    el.volume = muted ? 0 : volume;
    if (usingFullAudio) {
      setFullDuration(Number.isFinite(el.duration) ? el.duration : 0);
    }
    if (pendingOffsetRef.current !== null) {
      const offset = pendingOffsetRef.current;
      pendingOffsetRef.current = null;
      el.currentTime = Math.max(0, Math.min(offset, el.duration || offset));
    }
    if (wantsPlayRef.current) {
      void el.play().then(() => setPlaying(true)).catch(() => {
        setPlaying(false);
        wantsPlayRef.current = false;
      });
    }
  };

  const handleTimeUpdate = () => {
    const el = audioRef.current;
    if (!el) return;
    if (usingFullAudio) {
      setCurrentTime(el.currentTime || 0);
    } else {
      const chunk = liveChunks[activeChunkIdx];
      setCurrentTime((chunk?.start ?? 0) + (el.currentTime || 0));
    }
  };

  const handleEnded = () => {
    if (usingFullAudio) {
      setPlaying(false);
      wantsPlayRef.current = false;
      if (sleepTimer.mode === "chapter_end") {
        setSleepTimer({ mode: "off" });
      }
      return;
    }
    if (activeChunkIdx + 1 < liveChunks.length) {
      wantsPlayRef.current = true;
      pendingOffsetRef.current = 0;
      setActiveChunkIdx((idx) => idx + 1);
    } else if (isLive) {
      setWaitingForChunk(true);
      wantsPlayRef.current = true;
    } else {
      setPlaying(false);
      wantsPlayRef.current = false;
    }
  };

  const resolvedBook = useMemo<ActiveBookTrack | null>(() => {
    if (!activeBook) return null;
    return {
      ...activeBook,
      title: manifest?.title || activeBook.title,
      coverUrl:
        activeBook.coverUrl ??
        (activeBook.jobId ? `/api/jobs/${encodeURIComponent(activeBook.jobId)}/cover` : null),
    };
  }, [activeBook, manifest?.title]);

  return (
    <BookPlayerContext.Provider
      value={{
        activeBook: resolvedBook,
        chapters,
        currentChapterIndex,
        playing,
        waitingForChunk,
        isLive,
        usingFullAudio,
        currentTime,
        duration,
        playbackRate,
        volume,
        muted,
        sleepTimer,
        sleepRemainingSec,
        loadBook,
        play,
        pause,
        togglePlay,
        seek,
        skipBy,
        nextChapter,
        prevChapter,
        setPlaybackRate,
        setVolume,
        toggleMute,
        setSleepTimerMinutes,
        setSleepAtChapterEnd,
        closePlayer,
      }}
    >
      {children}
      {activeSrc && (
        <audio
          ref={audioRef}
          src={activeSrc}
          preload="auto"
          className="hidden"
          onLoadedMetadata={handleLoadedMetadata}
          onTimeUpdate={handleTimeUpdate}
          onEnded={handleEnded}
          onPlay={() => setPlaying(true)}
          onPause={() => {
            if (!waitingForChunk && !wantsPlayRef.current) setPlaying(false);
          }}
        />
      )}
    </BookPlayerContext.Provider>
  );
}

/**
 * Access the global audiobook player state and transport controls.
 */
export function useBookPlayer(): BookPlayerContextValue {
  const ctx = useContext(BookPlayerContext);
  if (!ctx) throw new Error("useBookPlayer must be used inside BookPlayerProvider");
  return ctx;
}
