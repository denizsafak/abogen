import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import type { PlaybackProgressItem, ReaderChapter, ReaderLiveChunk } from "../api/types";
import { voicePreviewController } from "./voicePreviewPlayer";

export type SleepTimerState =
  | { mode: "off" }
  | { mode: "minutes"; minutes: number; endsAt: number }
  | { mode: "chapter_end" };

export interface ActiveBookTrack {
  id: string;
  bookId?: string;
  jobId?: string;
  audioPath?: string;
  readable?: boolean;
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
  progressMap: Record<string, PlaybackProgressItem>;
  getBookProgress: (
    bookId: string,
    hints?: { jobId?: string | null; audioPath?: string | null }
  ) => PlaybackProgressItem | undefined;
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
 * Persistent global audiobook player context powering both the bottom
 * BookPlayerBar and the full Book Player / Reader view, backed by backend
 * playback_progress.json persistence for resume-where-you-left-off.
 */
export function BookPlayerProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const preloadRef = useRef<HTMLAudioElement | null>(null);
  const pendingOffsetRef = useRef<number | null>(null);
  const wantsPlayRef = useRef(false);
  const prevChapterIdxRef = useRef(0);
  const prevUsingFullAudioRef = useRef(false);
  const lastSavedAtRef = useRef(0);
  const currentTimeRef = useRef(0);
  const manualSeekedRef = useRef(false);
  const resumeAppliedBookRef = useRef<string | null>(null);
  const lastRafEmitRef = useRef(0);

  const [activeBook, setActiveBook] = useState<ActiveBookTrack | null>(null);
  const [activeChunkIdx, setActiveChunkIdx] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [waitingForChunk, setWaitingForChunk] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);

  useEffect(() => {
    currentTimeRef.current = currentTime;
  }, [currentTime]);
  const [fullDuration, setFullDuration] = useState(0);
  const [playbackRate, setPlaybackRate] = useState(1.0);
  const [volume, setVolume] = useState(1.0);
  const [muted, setMuted] = useState(false);
  const [sleepTimer, setSleepTimer] = useState<SleepTimerState>({ mode: "off" });
  const [sleepRemainingSec, setSleepRemainingSec] = useState<number | null>(null);

  const { data: progressData } = useQuery({
    queryKey: ["playback-progress"],
    queryFn: api.getProgress,
    staleTime: 30_000,
  });

  const progressMap = useMemo(() => progressData?.items ?? {}, [progressData?.items]);
  const getBookProgress = useCallback(
    (bookId: string, hints?: { jobId?: string | null; audioPath?: string | null }) => {
      if (bookId && progressMap[bookId]) return progressMap[bookId];
      if (hints?.jobId && progressMap[`job:${hints.jobId}`]) {
        return progressMap[`job:${hints.jobId}`];
      }
      if (hints?.audioPath && progressMap[`fs:${hints.audioPath}`]) {
        return progressMap[`fs:${hints.audioPath}`];
      }
      if (hints?.jobId || hints?.audioPath) {
        return Object.values(progressMap).find(
          (item) =>
            (hints.jobId && item.job_id === hints.jobId) ||
            (hints.audioPath && item.audio_path === hints.audioPath)
        );
      }
      return undefined;
    },
    [progressMap]
  );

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

  // Preserve playback position across live-chunks -> completed audio file transition
  useEffect(() => {
    if (!prevUsingFullAudioRef.current && usingFullAudio && currentTime > 0.5) {
      pendingOffsetRef.current = currentTime;
    }
    prevUsingFullAudioRef.current = usingFullAudio;
  }, [usingFullAudio, currentTime]);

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
      (ch) =>
        currentTime >= (ch.start ?? 0) &&
        currentTime < ((ch.end ?? 0) > (ch.start ?? 0) ? (ch.end ?? 0) : Number.POSITIVE_INFINITY)
    );
    if (hit !== -1) return hit;
    let passed = 0;
    for (let i = 0; i < chapters.length; i += 1) {
      if ((chapters[i].start ?? 0) <= currentTime) passed = i;
    }
    return passed;
  }, [chapters, currentTime]);

  const buildProgressPayload = useCallback(
    (posSeconds: number, completed = false): (Partial<PlaybackProgressItem> & { book_id: string }) | null => {
      if (!activeBook) return null;
      const key = activeBook.bookId || activeBook.id;
      if (!key) return null;
      const ch = chapters[currentChapterIndex];
      const dur = duration > 0 ? duration : 0;
      const clampedPos = Math.max(0, posSeconds);
      const pct = dur > 0 ? Math.min(100, (clampedPos / dur) * 100) : 0;
      return {
        book_id: key,
        title: manifest?.title || activeBook.title,
        audio_path: activeBook.audioPath ?? null,
        job_id: activeBook.jobId ?? null,
        position_seconds: clampedPos,
        duration_seconds: dur,
        chapter_index: currentChapterIndex,
        chapter_title: ch?.title || "",
        percent: pct,
        completed,
      };
    },
    [activeBook, chapters, currentChapterIndex, duration, manifest?.title]
  );

  const persistProgress = useCallback(
    (force = false, explicitPos?: number, completed = false) => {
      if (!activeBook) return;
      const now = Date.now();
      if (!force && now - lastSavedAtRef.current < 5000) return;
      const payload = buildProgressPayload(
        explicitPos ?? currentTimeRef.current,
        completed
      );
      if (!payload) return;
      if (!force && payload.position_seconds !== undefined && payload.position_seconds <= 0.2) return;
      lastSavedAtRef.current = now;

      const optimistic: PlaybackProgressItem = {
        book_id: payload.book_id,
        title: payload.title ?? "",
        audio_path: payload.audio_path ?? null,
        job_id: payload.job_id ?? null,
        position_seconds: payload.position_seconds ?? 0,
        duration_seconds: payload.duration_seconds ?? 0,
        chapter_index: payload.chapter_index ?? 0,
        chapter_title: payload.chapter_title ?? "",
        percent: payload.percent ?? 0,
        completed: Boolean(payload.completed),
        last_played_at: now / 1000,
      };

      queryClient.setQueryData<{ items: Record<string, PlaybackProgressItem>; recent: PlaybackProgressItem[] }>(
        ["playback-progress"],
        (prev) => {
          const items = { ...(prev?.items ?? {}), [optimistic.book_id]: optimistic };
          const recent = Object.values(items).sort((a, b) => b.last_played_at - a.last_played_at);
          return { items, recent };
        }
      );

      void api.saveProgress(payload).catch(() => {
        // ignore transient network errors during background progress saves
      });
    },
    [activeBook, buildProgressPayload, queryClient]
  );

  // Flush progress on pagehide / tab hide using sendBeacon
  useEffect(() => {
    if (!activeBook) return;
    const flushBeacon = () => {
      const payload = buildProgressPayload(currentTimeRef.current, false);
      if (!payload || (payload.position_seconds ?? 0) <= 0.2) return;
      try {
        if (typeof navigator !== "undefined" && navigator.sendBeacon) {
          navigator.sendBeacon(
            "/api/progress",
            new Blob([JSON.stringify(payload)], { type: "application/json" })
          );
        }
      } catch {
        // ignore beacon errors
      }
    };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") flushBeacon();
    };
    window.addEventListener("pagehide", flushBeacon);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("pagehide", flushBeacon);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [activeBook, buildProgressPayload]);

  const pause = useCallback(() => {
    wantsPlayRef.current = false;
    setWaitingForChunk(false);
    setPlaying(false);
    audioRef.current?.pause();
    persistProgress(true);
  }, [persistProgress]);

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

  // Throttled RAF progress updates while playing so navigation clicks stay responsive
  useEffect(() => {
    if (!playing || waitingForChunk) return;
    let raf = 0;
    const tick = (now: number) => {
      const el = audioRef.current;
      if (el && !el.paused) {
        let nextTime = 0;
        if (usingFullAudio) {
          nextTime = el.currentTime || 0;
        } else {
          const chunk = liveChunks[activeChunkIdx];
          nextTime = (chunk?.start ?? 0) + (el.currentTime || 0);
        }
        if (
          now - lastRafEmitRef.current >= 75 ||
          Math.abs(nextTime - currentTimeRef.current) >= 0.1
        ) {
          lastRafEmitRef.current = now;
          currentTimeRef.current = nextTime;
          setCurrentTime(nextTime);
        }
      }
      raf = window.requestAnimationFrame(tick);
    };
    raf = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(raf);
  }, [playing, waitingForChunk, usingFullAudio, liveChunks, activeChunkIdx]);

  // Save on chapter transition
  useEffect(() => {
    if (currentChapterIndex !== prevChapterIdxRef.current) {
      if (sleepTimer.mode === "chapter_end" && playing && currentChapterIndex > prevChapterIdxRef.current) {
        pause();
        setSleepTimer({ mode: "off" });
      } else if (activeBook) {
        persistProgress(true);
      }
      prevChapterIdxRef.current = currentChapterIndex;
    }
  }, [currentChapterIndex, playing, sleepTimer.mode, pause, activeBook, persistProgress]);

  // Sleep timer countdown
  useEffect(() => {
    if (sleepTimer.mode !== "minutes") {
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
      manualSeekedRef.current = true;
      const clamped = Math.max(0, targetSeconds);
      if (usingFullAudio) {
        const el = audioRef.current;
        if (el) {
          el.currentTime = Math.min(clamped, el.duration || clamped);
          currentTimeRef.current = el.currentTime;
          setCurrentTime(el.currentTime);
          persistProgress(true, el.currentTime);
          if (autoPlay) {
            voicePreviewController.stop();
            wantsPlayRef.current = true;
            void el.play().then(() => setPlaying(true)).catch(() => {});
          }
        } else {
          pendingOffsetRef.current = clamped;
          currentTimeRef.current = clamped;
          setCurrentTime(clamped);
          persistProgress(true, clamped);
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
      const nextPos = chunk.start + offset;
      currentTimeRef.current = nextPos;
      setCurrentTime(nextPos);
      persistProgress(true, nextPos);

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
    [usingFullAudio, liveChunks, activeChunkIdx, playing, persistProgress]
  );

  const skipBy = useCallback(
    (deltaSeconds: number) => {
      seek(currentTimeRef.current + deltaSeconds, playing);
    },
    [seek, playing]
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
    if (cur && currentTimeRef.current - (cur.start ?? 0) > 3) {
      seek(cur.start ?? 0, playing);
      return;
    }
    const prevIdx = Math.max(0, currentChapterIndex - 1);
    seek(chapters[prevIdx]?.start ?? 0, playing);
  }, [chapters, currentChapterIndex, playing, seek]);

  const loadBook = useCallback(
    (book: ActiveBookTrack, options?: { autoPlay?: boolean; startTime?: number }) => {
      const autoPlay = options?.autoPlay ?? true;
      let startTime = options?.startTime;

      if (startTime === undefined) {
        const key = book.bookId || book.id;
        const saved = getBookProgress(key, {
          jobId: book.jobId,
          audioPath: book.audioPath,
        });
        if (
          saved &&
          saved.position_seconds > 2 &&
          !saved.completed &&
          (saved.duration_seconds <= 0 || saved.position_seconds < saved.duration_seconds - 5)
        ) {
          startTime = saved.position_seconds;
        }
      }

      if (activeBook?.id === book.id) {
        setActiveBook((prev) => (prev ? { ...prev, ...book } : book));
        if (typeof options?.startTime === "number") {
          seek(options.startTime, autoPlay);
        } else if (typeof startTime === "number" && currentTimeRef.current <= 0.5 && !manualSeekedRef.current) {
          pendingOffsetRef.current = startTime;
          currentTimeRef.current = startTime;
          setCurrentTime(startTime);
          if (audioRef.current) {
            audioRef.current.currentTime = Math.min(
              startTime,
              audioRef.current.duration || startTime
            );
          }
          if (autoPlay && !playing) void play();
        } else if (autoPlay && !playing) {
          void play();
        }
        return;
      }

      if (activeBook) {
        persistProgress(true);
      }
      if (autoPlay) {
        voicePreviewController.stop();
      }
      manualSeekedRef.current = typeof options?.startTime === "number";
      resumeAppliedBookRef.current =
        typeof startTime === "number" ? book.id : null;
      const resolvedStart = typeof startTime === "number" ? Math.max(0, startTime) : 0;
      pendingOffsetRef.current = resolvedStart;
      wantsPlayRef.current = autoPlay;
      setActiveChunkIdx(0);
      currentTimeRef.current = resolvedStart;
      setCurrentTime(resolvedStart);
      setFullDuration(0);
      setWaitingForChunk(false);
      setPlaying(autoPlay);
      prevUsingFullAudioRef.current = Boolean(book.audioUrl);
      setActiveBook(book);
    },
    [activeBook, getBookProgress, persistProgress, play, playing, seek]
  );

  // Deferred resume hydration if book loaded before /api/progress resolved
  useEffect(() => {
    if (!activeBook || resumeAppliedBookRef.current === activeBook.id || manualSeekedRef.current) {
      return;
    }
    const key = activeBook.bookId || activeBook.id;
    const saved = getBookProgress(key, {
      jobId: activeBook.jobId,
      audioPath: activeBook.audioPath,
    });
    if (!saved) return;
    resumeAppliedBookRef.current = activeBook.id;
    if (
      currentTimeRef.current <= 1.5 &&
      saved.position_seconds > 2 &&
      !saved.completed &&
      (saved.duration_seconds <= 0 || saved.position_seconds < saved.duration_seconds - 5)
    ) {
      const target = saved.position_seconds;
      pendingOffsetRef.current = target;
      currentTimeRef.current = target;
      setCurrentTime(target);
      if (usingFullAudio && audioRef.current) {
        audioRef.current.currentTime = Math.min(target, audioRef.current.duration || target);
      }
    }
  }, [activeBook, getBookProgress, usingFullAudio]);

  const closePlayer = useCallback(() => {
    persistProgress(true);
    pause();
    setActiveBook(null);
    setCurrentTime(0);
    setFullDuration(0);
    setActiveChunkIdx(0);
    setSleepTimer({ mode: "off" });
  }, [pause, persistProgress]);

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
    let nextTime = 0;
    if (usingFullAudio) {
      nextTime = el.currentTime || 0;
    } else {
      const chunk = liveChunks[activeChunkIdx];
      nextTime = (chunk?.start ?? 0) + (el.currentTime || 0);
    }
    setCurrentTime(nextTime);
    persistProgress(false, nextTime);
  };

  const handleEnded = () => {
    if (usingFullAudio) {
      setPlaying(false);
      wantsPlayRef.current = false;
      persistProgress(true, duration, true);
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
      persistProgress(true, duration, true);
    }
  };

  const resolvedBook = useMemo<ActiveBookTrack | null>(() => {
    if (!activeBook) return null;
    return {
      ...activeBook,
      title: manifest?.title || activeBook.title,
      readable: activeBook.readable ?? Boolean(activeBook.jobId),
      coverUrl:
        activeBook.coverUrl ??
        manifest?.cover_url ??
        (activeBook.jobId ? `/api/jobs/${encodeURIComponent(activeBook.jobId)}/cover` : null),
    };
  }, [activeBook, manifest?.title, manifest?.cover_url]);

  const contextValue = useMemo<BookPlayerContextValue>(
    () => ({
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
      progressMap,
      getBookProgress,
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
    }),
    [
      resolvedBook,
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
      progressMap,
      getBookProgress,
      loadBook,
      play,
      pause,
      togglePlay,
      seek,
      skipBy,
      nextChapter,
      prevChapter,
      toggleMute,
      setSleepTimerMinutes,
      setSleepAtChapterEnd,
      closePlayer,
    ]
  );

  return (
    <BookPlayerContext.Provider value={contextValue}>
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
 * Access the global audiobook player state, transport controls, and reading progress.
 */
export function useBookPlayer(): BookPlayerContextValue {
  const ctx = useContext(BookPlayerContext);
  if (!ctx) throw new Error("useBookPlayer must be used inside BookPlayerProvider");
  return ctx;
}
