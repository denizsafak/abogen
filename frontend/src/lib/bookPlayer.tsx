import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, keepaliveFetch } from "../api/client";
import type {
  EphemeralSessionManifest,
  PlaybackProgressItem,
  ReaderChapter,
  ReaderLiveChunk,
} from "../api/types";
import { useToast } from "./toast";
import { voicePreviewController } from "./voicePreviewPlayer";

/**
 * Unload-safe requests (listen-only session close, progress flush) use the
 * shared keepaliveFetch wrapper from api/client.ts. That helper enforces
 * X-Abogen-Client: 1, credentials: "same-origin", and keepalive: true so
 * cookie-authenticated mutations finish while the page is navigating away.
 */
function closeListenOnlySessionBestEffort(sessionId: string): void {
  keepaliveFetch(`/api/listen-only/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
}

export type SleepTimerState =
  | { mode: "off" }
  | { mode: "minutes"; minutes: number; endsAt: number }
  | { mode: "chapter_end" };

export interface ActiveBookTrack {
  id: string;
  bookId?: string;
  jobId?: string;
  audioPath?: string;
  listenSessionId?: string;
  readable?: boolean;
  title: string;
  author?: string;
  coverUrl?: string | null;
  audioUrl?: string | null;
  isLive?: boolean;
  chapters?: ReaderChapter[];
}

interface BookPlayerCoreValue {
  activeBook: ActiveBookTrack | null;
  chapters: ReaderChapter[];
  currentChapterIndex: number;
  playing: boolean;
  waitingForChunk: boolean;
  isLive: boolean;
  usingFullAudio: boolean;
  duration: number;
  playbackRate: number;
  sleepTimer: SleepTimerState;
  progressMap: Record<string, PlaybackProgressItem>;
  listenSession: EphemeralSessionManifest | null;
  getBookProgress: (
    bookId: string,
    hints?: { jobId?: string | null; audioPath?: string | null }
  ) => PlaybackProgressItem | undefined;
  loadBook: (book: ActiveBookTrack, options?: { autoPlay?: boolean; startTime?: number }) => void;
  loadListenOnlySession: (session: EphemeralSessionManifest) => void;
  selectListenOnlySentence: (sentenceId: number) => void;
  selectListenOnlyChapter: (chapterIndex: number) => void;
  updateListenOnlyVoice: (cfg: {
    tts_provider: string;
    tts_model: string;
    voice: string;
    language?: string;
  }) => Promise<EphemeralSessionManifest | null>;
  play: () => Promise<void>;
  pause: () => Promise<void>;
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

interface BookPlayerProgressFields {
  currentTime: number;
  listenCursor: number;
  listenSentenceTime: number;
  sleepRemainingSec: number | null;
}

interface BookPlayerVolumeFields {
  volume: number;
  muted: boolean;
  setVolume: (vol: number) => void;
  toggleMute: () => void;
}

interface BookPlayerContextValue
  extends BookPlayerCoreValue,
    BookPlayerProgressFields,
    Omit<BookPlayerVolumeFields, "setVolume" | "toggleMute"> {}

interface PlayerClockState {
  currentTime: number;
  listenSentenceTime: number;
}

interface PlayerVolumeState {
  volume: number;
  muted: boolean;
}

interface PlayerVolumeStore {
  getSnapshot: () => PlayerVolumeState;
  subscribe: (listener: () => void) => () => void;
  setVolume: (vol: number) => void;
  toggleMute: () => void;
}

/**
 * Narrow external store for volume/mute updates so dragging the volume slider
 * never re-renders BookPlayerProvider, ReaderPage, ReaderView, or unrelated UI.
 */
function createPlayerVolumeStore(): PlayerVolumeStore {
  let state: PlayerVolumeState = { volume: 1.0, muted: false };
  const listeners = new Set<() => void>();
  const emit = () => {
    for (const listener of listeners) listener();
  };
  return {
    getSnapshot: () => state,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    setVolume: (vol) => {
      const next = Math.max(0, Math.min(1, Number.isFinite(vol) ? vol : 1));
      const nextMuted = next === 0 ? state.muted : false;
      if (state.volume === next && state.muted === nextMuted) return;
      state = { volume: next, muted: nextMuted };
      emit();
    },
    toggleMute: () => {
      state = { ...state, muted: !state.muted };
      emit();
    },
  };
}

interface PlayerClockStore {
  getSnapshot: () => PlayerClockState;
  subscribe: (listener: () => void) => () => void;
  setCurrentTime: (value: number) => void;
  setListenSentenceTime: (value: number) => void;
}

/**
 * Narrow external clock store for high-frequency playback position updates.
 * The provider writes here from RAF/timeupdate handlers without re-rendering
 * stable consumer pages; only progress subscribers re-render each tick.
 */
function createPlayerClockStore(): PlayerClockStore {
  let state: PlayerClockState = { currentTime: 0, listenSentenceTime: 0 };
  const listeners = new Set<() => void>();
  const emit = () => {
    for (const listener of listeners) listener();
  };
  return {
    getSnapshot: () => state,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    setCurrentTime: (value) => {
      if (!Number.isFinite(value) || state.currentTime === value) return;
      state = { ...state, currentTime: value };
      emit();
    },
    setListenSentenceTime: (value) => {
      if (!Number.isFinite(value) || state.listenSentenceTime === value) return;
      state = { ...state, listenSentenceTime: value };
      emit();
    },
  };
}

function resolveChapterIndex(params: {
  isListenOnly: boolean;
  listenSession: EphemeralSessionManifest | null;
  activeListenSentence: EphemeralSessionManifest["sentences"][number] | null;
  chapters: ReaderChapter[];
  time: number;
}): number {
  const { isListenOnly, listenSession, activeListenSentence, chapters, time } = params;
  if (isListenOnly && listenSession) {
    return activeListenSentence?.chapter_index ?? 0;
  }
  if (chapters.length === 0) return 0;
  const hit = chapters.findIndex(
    (ch) =>
      time >= (ch.start ?? 0) &&
      time < ((ch.end ?? 0) > (ch.start ?? 0) ? (ch.end ?? 0) : Number.POSITIVE_INFINITY)
  );
  if (hit !== -1) return hit;
  let passed = 0;
  for (let i = 0; i < chapters.length; i += 1) {
    if ((chapters[i].start ?? 0) <= time) passed = i;
  }
  return passed;
}

interface BookPlayerProgressContextValue {
  clockStore: PlayerClockStore;
  isListenOnly: boolean;
  listenCursor: number;
  sleepRemainingSec: number | null;
}

const BookPlayerCoreContext = createContext<BookPlayerCoreValue | null>(null);
const BookPlayerProgressContext = createContext<BookPlayerProgressContextValue | null>(null);
const BookPlayerVolumeContext = createContext<PlayerVolumeStore | null>(null);

/**
 * Persistent global audiobook player context powering both the bottom
 * BookPlayerBar and the full Book Player / Reader view, backed by backend
 * playback_progress.json persistence for resume-where-you-left-off.
 */
export function BookPlayerProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();
  const { error: toastError } = useToast();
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
  const rafActiveRef = useRef(false);
  const scrubSaveTimerRef = useRef<number | null>(null);
  const [clockStore] = useState(createPlayerClockStore);
  const [volumeStore] = useState(createPlayerVolumeStore);
  const applyVolumeToElements = useCallback(() => {
    const { volume: v, muted: m } = volumeStore.getSnapshot();
    const effective = m ? 0 : v;
    if (audioRef.current) audioRef.current.volume = effective;
    if (listenAudioRef.current) listenAudioRef.current.volume = effective;
  }, [volumeStore]);
  const setPlaybackTime = useCallback(
    (value: number) => {
      const next = Number.isFinite(value) ? value : 0;
      currentTimeRef.current = next;
      clockStore.setCurrentTime(next);
    },
    [clockStore],
  );

  const [activeBook, setActiveBook] = useState<ActiveBookTrack | null>(null);
  const [activeChunkIdx, setActiveChunkIdx] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [waitingForChunk, setWaitingForChunk] = useState(false);
  const waitingForChunkRef = useRef(false);
  waitingForChunkRef.current = waitingForChunk;
  const [fullDuration, setFullDuration] = useState(0);
  const [playbackRate, setPlaybackRate] = useState(1.0);
  const [sleepTimer, setSleepTimer] = useState<SleepTimerState>({ mode: "off" });
  const [sleepRemainingSec, setSleepRemainingSec] = useState<number | null>(null);
  const [currentChapterIndex, setCurrentChapterIndex] = useState(0);
  const currentChapterIndexRef = useRef(0);

  // Ephemeral Zero-Storage Listen Only playback state
  const [listenSession, setListenSession] = useState<EphemeralSessionManifest | null>(null);
  const [listenCursor, setListenCursor] = useState(0);
  const listenCursorRef = useRef(0);
  const [listenPaused, setListenPaused] = useState(false);
  const listenPausedRef = useRef(false);
  const listenAudioRef = useRef<HTMLAudioElement | null>(null);
  const listenBlobUrlRef = useRef<string | null>(null);
  const listenBlobCacheRef = useRef<Map<number, string>>(new Map());
  const listenPrefetchingRef = useRef<Set<number>>(new Set());
  const listenFetchAbortRef = useRef<AbortController | null>(null);
  const loadedSentenceIdRef = useRef<number | null>(null);
  const listenErrorKeyRef = useRef<string | null>(null);
  const listenSessionRef = useRef<EphemeralSessionManifest | null>(null);
  listenSessionRef.current = listenSession;
  listenCursorRef.current = listenCursor;
  listenPausedRef.current = listenPaused;

  const clearListenBlobCache = useCallback(() => {
    for (const url of listenBlobCacheRef.current.values()) {
      URL.revokeObjectURL(url);
    }
    listenBlobCacheRef.current.clear();
    listenPrefetchingRef.current.clear();
  }, []);

  const cleanupListenAudio = useCallback(
    (clearCache = false) => {
      listenFetchAbortRef.current?.abort();
      listenFetchAbortRef.current = null;
      const el = listenAudioRef.current;
      if (el) {
        try {
          el.pause();
          el.removeAttribute("src");
          el.load();
        } catch {
          // ignore
        }
      }
      if (clearCache) {
        clearListenBlobCache();
        listenBlobUrlRef.current = null;
      } else if (
        listenBlobUrlRef.current &&
        ![...listenBlobCacheRef.current.values()].includes(listenBlobUrlRef.current)
      ) {
        URL.revokeObjectURL(listenBlobUrlRef.current);
        listenBlobUrlRef.current = null;
      } else {
        listenBlobUrlRef.current = null;
      }
      loadedSentenceIdRef.current = null;
      clockStore.setListenSentenceTime(0);
    },
    [clockStore, clearListenBlobCache],
  );

  useEffect(() => {
    return () => {
      clearListenBlobCache();
    };
  }, [clearListenBlobCache]);

  const { data: progressData } = useQuery({
    queryKey: ["playback-progress"],
    queryFn: api.getProgress,
    staleTime: 30_000,
  });

  const progressMap = useMemo(() => progressData?.items ?? {}, [progressData?.items]);
  const progressLookup = useMemo(() => {
    const byJobId = new Map<string, { item: PlaybackProgressItem; order: number }>();
    const byAudioPath = new Map<string, { item: PlaybackProgressItem; order: number }>();
    let order = 0;
    for (const item of Object.values(progressMap)) {
      if (item.job_id && !byJobId.has(item.job_id)) {
        byJobId.set(item.job_id, { item, order });
      }
      if (item.audio_path && !byAudioPath.has(item.audio_path)) {
        byAudioPath.set(item.audio_path, { item, order });
      }
      order += 1;
    }
    return { byJobId, byAudioPath };
  }, [progressMap]);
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
        const jobMatch = hints.jobId ? progressLookup.byJobId.get(hints.jobId) : undefined;
        const pathMatch = hints.audioPath
          ? progressLookup.byAudioPath.get(hints.audioPath)
          : undefined;
        if (jobMatch && pathMatch) {
          return (jobMatch.order <= pathMatch.order ? jobMatch : pathMatch).item;
        }
        return jobMatch?.item ?? pathMatch?.item;
      }
      return undefined;
    },
    [progressMap, progressLookup]
  );

  const jobId = activeBook?.jobId;
  const { data: manifest } = useQuery({
    queryKey: ["reader-manifest", jobId],
    queryFn: () => api.getReaderManifest(jobId!),
    enabled: Boolean(jobId),
    refetchInterval: (query) => (query.state.data?.is_live ? 4000 : false),
  });

  const isListenOnly = Boolean(
    listenSession && activeBook?.listenSessionId === listenSession.session_id
  );
  const activeListenSentence = useMemo(() => {
    if (!isListenOnly || !listenSession) return null;
    return listenSession.sentences[listenCursor] ?? null;
  }, [isListenOnly, listenSession, listenCursor]);
  const listenWaiting = Boolean(
    isListenOnly &&
      !listenPaused &&
      activeListenSentence &&
      (activeListenSentence.status === "pending" ||
        activeListenSentence.status === "generating")
  );

  const isLive = isListenOnly || Boolean(manifest?.is_live ?? activeBook?.isLive);

  // Stop spinning and pause immediately if the active job is cancelled or fails.
  useEffect(() => {
    if (!jobId) return;
    const stopForTerminalStatus = (status: string | undefined) => {
      if (status !== "cancelled" && status !== "failed") return;
      wantsPlayRef.current = false;
      setWaitingForChunk(false);
      setPlaying(false);
      audioRef.current?.pause();
      setActiveBook((prev) =>
        prev && prev.jobId === jobId && prev.isLive ? { ...prev, isLive: false } : prev,
      );
    };
    stopForTerminalStatus(manifest?.status);
    const onJobStatus = (evt: Event) => {
      const detail = (evt as CustomEvent).detail as
        | { job_id?: string; status?: string }
        | undefined;
      if (detail?.job_id === jobId) stopForTerminalStatus(detail.status);
    };
    window.addEventListener("abogen:job-status", onJobStatus);
    return () => window.removeEventListener("abogen:job-status", onJobStatus);
  }, [jobId, manifest?.status]);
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
    const time = clockStore.getSnapshot().currentTime;
    if (!prevUsingFullAudioRef.current && usingFullAudio && time > 0.5) {
      pendingOffsetRef.current = time;
    }
    prevUsingFullAudioRef.current = usingFullAudio;
  }, [usingFullAudio, clockStore]);

  const duration = useMemo(() => {
    if (isListenOnly && listenSession) {
      return Math.max(1, listenSession.sentences.length);
    }
    if (usingFullAudio && fullDuration > 0) return fullDuration;
    if (liveChunks.length > 0) return liveChunks[liveChunks.length - 1].end;
    if (chapters.length > 0) {
      const lastEnd = chapters[chapters.length - 1]?.end;
      if (typeof lastEnd === "number" && lastEnd > 0) return lastEnd;
    }
    return fullDuration;
  }, [isListenOnly, listenSession, usingFullAudio, fullDuration, liveChunks, chapters]);

  const activeSrc = useMemo(() => {
    if (!activeBook || isListenOnly) return null;
    if (resolvedAudioUrl) return resolvedAudioUrl;
    return liveChunks[activeChunkIdx]?.url ?? null;
  }, [activeBook, isListenOnly, resolvedAudioUrl, liveChunks, activeChunkIdx]);

  const computeChapterIndex = useCallback(
    (time: number) =>
      resolveChapterIndex({
        isListenOnly,
        listenSession,
        activeListenSentence,
        chapters,
        time,
      }),
    [isListenOnly, listenSession, activeListenSentence, chapters],
  );

  // Only cross the React state boundary when the chapter actually changes.
  useEffect(() => {
    const sync = () => {
      const next = computeChapterIndex(clockStore.getSnapshot().currentTime);
      if (next === currentChapterIndexRef.current) return;
      currentChapterIndexRef.current = next;
      setCurrentChapterIndex(next);
    };
    sync();
    return clockStore.subscribe(sync);
  }, [clockStore, computeChapterIndex]);

  // Ephemeral SSE listener & tab-close cleanup while Listen Only session is active
  useEffect(() => {
    const sid = listenSession?.session_id;
    if (!sid || !isListenOnly) return;

    const onSentenceEvent = (evt: Event) => {
      const detail = (evt as CustomEvent).detail as
        | {
            session_id?: string;
            sentence_id?: number;
            status?: "pending" | "generating" | "ready" | "error";
            duration?: number | null;
            words?: { text: string; start: number; end: number }[] | null;
            error?: string | null;
          }
        | undefined;
      if (!detail || detail.session_id !== sid) return;
      setListenSession((prev) => {
        if (!prev || prev.session_id !== sid) return prev;
        return {
          ...prev,
          sentences: prev.sentences.map((s) =>
            s.id === detail.sentence_id
              ? {
                  ...s,
                  status: detail.status ?? s.status,
                  duration: detail.duration !== undefined ? detail.duration : s.duration,
                  words: detail.words !== undefined ? detail.words : s.words,
                  error: detail.error !== undefined ? detail.error : s.error,
                }
              : s
          ),
        };
      });
    };

    const onSessionEvent = (evt: Event) => {
      const detail = (evt as CustomEvent).detail as
        | {
            session_id?: string;
            paused?: boolean;
            cursor_index?: number;
            reason?: string;
            tts_provider?: string;
            tts_model?: string;
            voice?: string;
            language?: string;
            speed?: number;
          }
        | undefined;
      if (!detail || detail.session_id !== sid) return;
      if (detail.reason === "settings_updated") {
        listenFetchAbortRef.current?.abort();
        listenFetchAbortRef.current = null;
        if (listenAudioRef.current) {
          listenAudioRef.current.pause();
          listenAudioRef.current.removeAttribute("src");
          listenAudioRef.current.load();
        }
        clearListenBlobCache();
        listenBlobUrlRef.current = null;
        loadedSentenceIdRef.current = null;
        listenErrorKeyRef.current = null;
        clockStore.setListenSentenceTime(0);
        setListenSession((prev) => {
          if (!prev || prev.session_id !== sid) return prev;
          return {
            ...prev,
            paused: detail.paused !== undefined ? Boolean(detail.paused) : prev.paused,
            tts_provider: detail.tts_provider || prev.tts_provider,
            tts_model:
              detail.tts_model !== undefined ? detail.tts_model : prev.tts_model,
            voice: detail.voice || prev.voice,
            language: detail.language || prev.language,
            speed:
              typeof detail.speed === "number" && Number.isFinite(detail.speed)
                ? detail.speed
                : prev.speed,
            sentences: prev.sentences.map((s) => ({
              ...s,
              status: "pending",
              duration: null,
              words: null,
              error: null,
            })),
          };
        });
        if (typeof detail.speed === "number" && Number.isFinite(detail.speed)) {
          setPlaybackRate(detail.speed);
        }
        if (detail.paused) {
          listenPausedRef.current = true;
          setListenPaused(true);
          setPlaying(false);
        }
        return;
      }
      if (detail.paused) {
        listenFetchAbortRef.current?.abort();
        listenFetchAbortRef.current = null;
        listenAudioRef.current?.pause();
        listenPausedRef.current = true;
        setListenPaused(true);
        setPlaying(false);
        setListenSession((prev) =>
          prev && prev.session_id === sid ? { ...prev, paused: true } : prev
        );
      }
    };

    let closed = false;
    const closeSession = () => {
      if (closed) return;
      closed = true;
      closeListenOnlySessionBestEffort(sid);
    };
    const onPageHide = () => closeSession();

    window.addEventListener("abogen:ephemeral-sentence", onSentenceEvent);
    window.addEventListener("abogen:ephemeral-session", onSessionEvent);
    window.addEventListener("pagehide", onPageHide);
    return () => {
      window.removeEventListener("abogen:ephemeral-sentence", onSentenceEvent);
      window.removeEventListener("abogen:ephemeral-session", onSessionEvent);
      window.removeEventListener("pagehide", onPageHide);
      // Route change/unmount: explicitly close the server-side RAM session.
      // A hidden tab keeps playing, so visibilitychange must not close it.
      closeSession();
    };
  }, [listenSession?.session_id, isListenOnly]);

  // Surface cursor sentence synthesis errors immediately and stop spinning.
  useEffect(() => {
    if (!isListenOnly || listenPaused || !activeListenSentence) return;
    if (activeListenSentence.status !== "error") {
      listenErrorKeyRef.current = null;
      return;
    }
    const errText =
      activeListenSentence.error || "Could not generate audio for this sentence.";
    const errKey = `${listenSession?.session_id ?? ""}:${activeListenSentence.id}:${errText}`;
    listenFetchAbortRef.current?.abort();
    listenFetchAbortRef.current = null;
    listenAudioRef.current?.pause();
    listenPausedRef.current = true;
    setListenPaused(true);
    setPlaying(false);
    if (listenErrorKeyRef.current !== errKey) {
      listenErrorKeyRef.current = errKey;
      toastError(errText);
    }
  }, [isListenOnly, listenPaused, activeListenSentence, listenSession?.session_id, toastError]);

  // Safety reconciliation poll while waiting for a Listen-Only sentence, so
  // a dropped SSE event or expired server session can never hang the Play button.
  useEffect(() => {
    const sid = listenSession?.session_id;
    if (!isListenOnly || !sid || !listenWaiting) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      api
        .getListenOnlySession(sid)
        .then((next) => {
          if (cancelled || listenSessionRef.current?.session_id !== sid) return;
          setListenSession(next);
          if (next.paused) {
            listenFetchAbortRef.current?.abort();
            listenFetchAbortRef.current = null;
            listenAudioRef.current?.pause();
            listenPausedRef.current = true;
            setListenPaused(true);
            setPlaying(false);
          }
        })
        .catch((err) => {
          if (cancelled) return;
          if (err instanceof ApiError && err.status === 404) {
            cleanupListenAudio();
            listenPausedRef.current = true;
            setListenPaused(true);
            setPlaying(false);
            setListenSession(null);
            toastError("Listen-only session expired.");
          }
        });
    }, 2500);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [isListenOnly, listenSession?.session_id, listenWaiting, cleanupListenAudio, toastError]);

  // Prefetch upcoming ready Listen-Only sentences and evict old Blob URLs
  // so sentence transitions stay gapless without leaking memory.
  useEffect(() => {
    const sid = listenSession?.session_id;
    if (!isListenOnly || !sid || !listenSession) return;
    const keepStart = Math.max(0, listenCursor - 1);
    const keepEnd = listenCursor + 3;
    for (const [id, url] of listenBlobCacheRef.current.entries()) {
      if (id < keepStart || id > keepEnd) {
        if (listenBlobUrlRef.current !== url) {
          URL.revokeObjectURL(url);
        }
        listenBlobCacheRef.current.delete(id);
      }
    }
    if (listenPaused) return;
    const targets = [listenCursor + 1, listenCursor + 2];
    for (const targetId of targets) {
      const sent = listenSession.sentences[targetId];
      if (!sent || sent.status !== "ready") continue;
      if (
        listenBlobCacheRef.current.has(targetId) ||
        listenPrefetchingRef.current.has(targetId)
      ) {
        continue;
      }
      listenPrefetchingRef.current.add(targetId);
      api
        .fetchListenOnlySentenceAudio(sid, targetId)
        .then((blob) => {
          if (listenSessionRef.current?.session_id !== sid) return;
          if (targetId < listenCursorRef.current - 1 || targetId > listenCursorRef.current + 3) {
            return;
          }
          const url = URL.createObjectURL(blob);
          const prevUrl = listenBlobCacheRef.current.get(targetId);
          if (prevUrl && prevUrl !== url && listenBlobUrlRef.current !== prevUrl) {
            URL.revokeObjectURL(prevUrl);
          }
          listenBlobCacheRef.current.set(targetId, url);
        })
        .catch(() => {
          // ignore prefetch miss; playback path will fetch or re-synthesize
        })
        .finally(() => {
          listenPrefetchingRef.current.delete(targetId);
        });
    }
  }, [isListenOnly, listenSession, listenCursor, listenPaused]);

  // Auto-play active Listen Only sentence when ready
  useEffect(() => {
    const sid = listenSession?.session_id;
    if (!isListenOnly || !sid || !activeListenSentence) return;
    if (listenPaused) {
      listenAudioRef.current?.pause();
      return;
    }
    if (activeListenSentence.status !== "ready") {
      return;
    }
    if (loadedSentenceIdRef.current === activeListenSentence.id && listenAudioRef.current) {
      const el = listenAudioRef.current;
      const blobUrl = listenBlobUrlRef.current;
      // Do not call play() while the sentence audio fetch is still in flight;
      // an empty src rejects play() with NotSupportedError and pauses playback.
      if (!blobUrl || el.getAttribute("src") !== blobUrl) {
        return;
      }
      if (el.paused) {
        const { volume: v, muted: m } = volumeStore.getSnapshot();
        el.playbackRate = playbackRate;
        el.volume = m ? 0 : v;
        void el.play().catch((err: unknown) => {
          const name = err && typeof err === "object" ? (err as { name?: string }).name : "";
          if (name === "AbortError") return;
          listenPausedRef.current = true;
          setListenPaused(true);
          setPlaying(false);
        });
      }
      return;
    }

    const cachedUrl = listenBlobCacheRef.current.get(activeListenSentence.id);
    if (cachedUrl && listenAudioRef.current) {
      listenFetchAbortRef.current?.abort();
      listenFetchAbortRef.current = null;
      loadedSentenceIdRef.current = activeListenSentence.id;
      listenBlobUrlRef.current = cachedUrl;
      clockStore.setListenSentenceTime(0);
      const el = listenAudioRef.current;
      if (el.getAttribute("src") !== cachedUrl) {
        el.src = cachedUrl;
      }
      const { volume: v, muted: m } = volumeStore.getSnapshot();
      el.playbackRate = playbackRate;
      el.volume = m ? 0 : v;
      void el.play().catch((err: unknown) => {
        const name = err && typeof err === "object" ? (err as { name?: string }).name : "";
        if (name === "AbortError") return;
        listenPausedRef.current = true;
        setListenPaused(true);
        setPlaying(false);
      });
      return;
    }

    cleanupListenAudio();
    loadedSentenceIdRef.current = activeListenSentence.id;
    const ctrl = new AbortController();
    listenFetchAbortRef.current = ctrl;

    api
      .fetchListenOnlySentenceAudio(sid, activeListenSentence.id)
      .then((blob) => {
        if (ctrl.signal.aborted || listenPausedRef.current || !listenAudioRef.current) return;
        const url = URL.createObjectURL(blob);
        const prevUrl = listenBlobCacheRef.current.get(activeListenSentence.id);
        if (prevUrl && prevUrl !== url && listenBlobUrlRef.current !== prevUrl) {
          URL.revokeObjectURL(prevUrl);
        }
        listenBlobCacheRef.current.set(activeListenSentence.id, url);
        listenBlobUrlRef.current = url;
        const { volume: v, muted: m } = volumeStore.getSnapshot();
        const el = listenAudioRef.current;
        el.src = url;
        el.playbackRate = playbackRate;
        el.volume = m ? 0 : v;
        void el.play().catch((err: unknown) => {
          const name = err && typeof err === "object" ? (err as { name?: string }).name : "";
          if (ctrl.signal.aborted || name === "AbortError") return;
          listenPausedRef.current = true;
          setListenPaused(true);
          setPlaying(false);
        });
      })
      .catch(() => {
        if (ctrl.signal.aborted || listenPausedRef.current) return;
        // Reset loaded ref so a re-synthesized sentence after eviction can replay.
        if (loadedSentenceIdRef.current === activeListenSentence.id) {
          loadedSentenceIdRef.current = null;
        }
        void api
          .updateListenOnlyCursor(sid, {
            sentence_id: activeListenSentence.id,
            paused: false,
          })
          .then((next) => {
            if (!ctrl.signal.aborted && !listenPausedRef.current) {
              setListenSession(next);
            }
          })
          .catch(() => {
            if (!ctrl.signal.aborted) {
              listenPausedRef.current = true;
              setListenPaused(true);
              setPlaying(false);
            }
          });
      });
  }, [
    isListenOnly,
    listenSession?.session_id,
    activeListenSentence,
    listenPaused,
    playbackRate,
    volumeStore,
    cleanupListenAudio,
    clockStore,
  ]);

  const buildProgressPayload = useCallback(
    (posSeconds: number, completed = false): (Partial<PlaybackProgressItem> & { book_id: string }) | null => {
      if (!activeBook) return null;
      const key = activeBook.bookId || activeBook.id;
      if (!key) return null;
      const chapterIndex = currentChapterIndexRef.current;
      const ch = chapters[chapterIndex];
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
        chapter_index: chapterIndex,
        chapter_title: ch?.title || "",
        percent: pct,
        completed,
      };
    },
    [activeBook, chapters, duration, manifest?.title]
  );

  const buildListenProgressPayload = useCallback(
    (cursorIdx: number, completed = false): (Partial<PlaybackProgressItem> & { book_id: string }) | null => {
      const sess = listenSessionRef.current;
      if (!sess || (!sess.book_id && !sess.source_path)) return null;
      const total = sess.sentences.length;
      if (total <= 0) return null;
      const clamped = Math.max(0, Math.min(Math.round(cursorIdx), total - 1));
      const sent = sess.sentences[clamped];
      const ch = sent
        ? sess.chapters.find((c) => c.index === sent.chapter_index)
        : undefined;
      const pos = Math.min(total, clamped + 1);
      const pct = Math.min(100, Math.max(0, (pos / total) * 100));
      const isDone = completed || (total > 1 && clamped >= total - 1);
      return {
        book_id: sess.book_id || `fs:${sess.source_path}`,
        title: sess.title,
        audio_path: sess.source_path ?? null,
        job_id: null,
        position_seconds: pos,
        duration_seconds: total,
        chapter_index: sent?.chapter_index ?? 0,
        chapter_title: ch?.title || "",
        cue_index: clamped,
        percent: Math.round(pct * 100) / 100,
        completed: isDone,
      };
    },
    [],
  );

  const persistProgress = useCallback(
    (force = false, explicitPos?: number, completed = false) => {
      if (!activeBook) return;
      const now = Date.now();
      if (!force && now - lastSavedAtRef.current < 3000) return;

      const isEphemeralBook = Boolean(activeBook.listenSessionId);
      const payload = isEphemeralBook
        ? buildListenProgressPayload(explicitPos ?? listenCursorRef.current, completed)
        : buildProgressPayload(explicitPos ?? currentTimeRef.current, completed);
      if (!payload) return;
      if (
        !isEphemeralBook &&
        !force &&
        payload.position_seconds !== undefined &&
        payload.position_seconds <= 0.2
      ) {
        return;
      }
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
        cue_index: payload.cue_index ?? null,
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
    [activeBook, buildListenProgressPayload, buildProgressPayload, queryClient]
  );

  // Persist reading progress when advancing through a Library-backed Live Read session.
  useEffect(() => {
    if (!isListenOnly || !listenSession) return;
    if (!listenSession.book_id && !listenSession.source_path) return;
    if (listenCursor === 0 && listenPaused) return;
    persistProgress(false, listenCursor);
  }, [isListenOnly, listenSession, listenCursor, listenPaused, persistProgress]);

  // Flush progress on pagehide / tab hide with keepalive + CSRF header.
  useEffect(() => {
    if (!activeBook) return;
    if (activeBook.listenSessionId && !activeBook.bookId && !activeBook.audioPath) return;
    const flushProgress = () => {
      const payload = activeBook.listenSessionId
        ? buildListenProgressPayload(listenCursorRef.current, false)
        : buildProgressPayload(currentTimeRef.current, false);
      if (!payload) return;
      if (!activeBook.listenSessionId && (payload.position_seconds ?? 0) <= 0.2) return;
      keepaliveFetch("/api/progress", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") flushProgress();
    };
    window.addEventListener("pagehide", flushProgress);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.removeEventListener("pagehide", flushProgress);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [activeBook, buildListenProgressPayload, buildProgressPayload]);

  const pause = useCallback(async () => {
    if (isListenOnly && listenSession) {
      const sid = listenSession.session_id;
      listenFetchAbortRef.current?.abort();
      listenFetchAbortRef.current = null;
      listenPausedRef.current = true;
      setListenPaused(true);
      listenAudioRef.current?.pause();
      setPlaying(false);
      persistProgress(true, listenCursorRef.current);
      try {
        const next = await Promise.race([
          api.pauseListenOnlySession(sid, true),
          new Promise<null>((resolve) => window.setTimeout(() => resolve(null), 1500)),
        ]);
        if (next && listenSessionRef.current?.session_id === sid) {
          setListenSession(next);
        }
      } catch {
        // Best effort: local state is already paused.
      }
      return;
    }
    wantsPlayRef.current = false;
    setWaitingForChunk(false);
    setPlaying(false);
    audioRef.current?.pause();
    persistProgress(true);
  }, [isListenOnly, listenSession, persistProgress]);

  // Ensure inline voice previews pause any playing OR generating audiobook
  // BEFORE the backend preview request starts, so only one model loads at a time.
  useEffect(() => {
    voicePreviewController.setBeforePlayHook(async () => {
      const listenActive = Boolean(
        isListenOnly && listenSessionRef.current && !listenPausedRef.current
      );
      const bookActive = Boolean(
        (audioRef.current && !audioRef.current.paused) ||
          wantsPlayRef.current ||
          waitingForChunkRef.current
      );
      if (listenActive || bookActive) {
        await pause();
      }
    });
    return () => voicePreviewController.setBeforePlayHook(null);
  }, [isListenOnly, pause]);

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

  // Resume live playback once missing or newly arriving chunk loads
  useEffect(() => {
    if (usingFullAudio) {
      if (waitingForChunk) {
        setWaitingForChunk(false);
        const el = audioRef.current;
        if (el && wantsPlayRef.current) {
          void el.play().then(() => setPlaying(true)).catch(() => {});
        }
      }
      return;
    }
    if (!waitingForChunk) return;
    if (liveChunks.length > 0 && activeChunkIdx === 0 && wantsPlayRef.current && audioRef.current) {
      setWaitingForChunk(false);
      void audioRef.current.play().then(() => setPlaying(true)).catch(() => {});
      return;
    }
    if (activeChunkIdx + 1 < liveChunks.length) {
      setWaitingForChunk(false);
      wantsPlayRef.current = true;
      pendingOffsetRef.current = 0;
      setActiveChunkIdx((idx) => idx + 1);
      return;
    }
    if (!isLive) {
      setWaitingForChunk(false);
      wantsPlayRef.current = false;
      setPlaying(false);
    }
  }, [usingFullAudio, waitingForChunk, activeChunkIdx, liveChunks.length, isLive]);

  // Sync element playbackRate and current volume/muted when element sources change
  useEffect(() => {
    const { volume: v, muted: m } = volumeStore.getSnapshot();
    const effective = m ? 0 : v;
    const el = audioRef.current;
    if (el) {
      el.playbackRate = playbackRate;
      el.volume = effective;
    }
    const listenEl = listenAudioRef.current;
    if (listenEl) {
      listenEl.playbackRate = playbackRate;
      listenEl.volume = effective;
    }
  }, [playbackRate, volumeStore, activeSrc, listenSession?.session_id]);

  // Throttled RAF progress updates while playing so navigation clicks stay responsive
  useEffect(() => {
    if (!playing || waitingForChunk) return;
    rafActiveRef.current = true;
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
          setPlaybackTime(nextTime);
        }
      }
      raf = window.requestAnimationFrame(tick);
    };
    raf = window.requestAnimationFrame(tick);
    return () => {
      rafActiveRef.current = false;
      window.cancelAnimationFrame(raf);
    };
  }, [
    playing,
    waitingForChunk,
    usingFullAudio,
    liveChunks,
    activeChunkIdx,
    setPlaybackTime,
  ]);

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

  const selectListenOnlySentence = useCallback(
    (sentenceId: number) => {
      const sess = listenSessionRef.current;
      if (!sess) return;
      const clamped = Math.max(
        0,
        Math.min(Math.round(sentenceId), Math.max(0, sess.sentences.length - 1))
      );
      cleanupListenAudio();
      setListenCursor(clamped);
      setPlaybackTime(clamped);
      setListenPaused(false);
      setPlaying(true);
      persistProgress(true, clamped);
      void api
        .updateListenOnlyCursor(sess.session_id, {
          sentence_id: clamped,
          paused: false,
        })
        .then((next) => setListenSession(next))
        .catch(() => {});
    },
    [cleanupListenAudio, setPlaybackTime, persistProgress]
  );

  const selectListenOnlyChapter = useCallback(
    (chapterIndex: number) => {
      const sess = listenSessionRef.current;
      if (!sess) return;
      const hit = sess.sentences.find((s) => s.chapter_index === chapterIndex);
      const targetId = hit ? hit.id : 0;
      cleanupListenAudio();
      setListenCursor(targetId);
      setPlaybackTime(targetId);
      setListenPaused(false);
      setPlaying(true);
      persistProgress(true, targetId);
      void api
        .updateListenOnlyCursor(sess.session_id, {
          chapter_index: chapterIndex,
          sentence_id: targetId,
          paused: false,
        })
        .then((next) => setListenSession(next))
        .catch(() => {});
    },
    [cleanupListenAudio, setPlaybackTime, persistProgress]
  );

  const updateListenOnlyVoice = useCallback(
    async (cfg: {
      tts_provider: string;
      tts_model: string;
      voice: string;
      language?: string;
    }) => {
      const sess = listenSessionRef.current;
      if (!sess) return null;
      cleanupListenAudio(true);
      const next = await api.updateListenOnlyConfig(sess.session_id, cfg);
      setListenSession(next);
      return next;
    },
    [cleanupListenAudio]
  );

  const loadListenOnlySession = useCallback(
    (session: EphemeralSessionManifest) => {
      if (listenSessionRef.current && listenSessionRef.current.session_id !== session.session_id) {
        cleanupListenAudio(true);
        void api.closeListenOnlySession(listenSessionRef.current.session_id).catch(() => {});
      }
      audioRef.current?.pause();
      wantsPlayRef.current = false;
      setWaitingForChunk(false);
      setFullDuration(0);
      setActiveChunkIdx(0);
      if (!session.paused) {
        voicePreviewController.stop();
      }
      const cursor = session.cursor_index || 0;
      setListenSession(session);
      setListenCursor(cursor);
      setListenPaused(Boolean(session.paused));
      clockStore.setListenSentenceTime(0);
      setPlaybackTime(cursor);
      setPlaybackRate(session.speed || 1.0);
      setPlaying(!session.paused);
      setActiveBook({
        id: `listen:${session.session_id}`,
        bookId: session.book_id || undefined,
        audioPath: session.source_path || undefined,
        listenSessionId: session.session_id,
        title: session.title,
        author: session.author,
        isLive: true,
        readable: true,
        chapters: session.chapters.map((ch) => ({
          index: ch.index,
          chapter_index: ch.index,
          title: ch.title,
          start: 0,
          end: 0,
          ready: true,
          status: "ready",
        })),
      });
    },
    [cleanupListenAudio, clockStore, setPlaybackTime]
  );

  const play = useCallback(async () => {
    voicePreviewController.stop();
    if (isListenOnly && listenSession) {
      listenPausedRef.current = false;
      listenErrorKeyRef.current = null;
      setListenPaused(false);
      setPlaying(true);
      const cursor = listenCursorRef.current;
      // Optimistically clear an errored cursor sentence back to pending while
      // the server resets and restarts synthesis.
      setListenSession((prev) =>
        prev && prev.session_id === listenSession.session_id
          ? {
              ...prev,
              paused: false,
              sentences: prev.sentences.map((s) =>
                s.id === cursor && s.status === "error"
                  ? { ...s, status: "pending", error: null }
                  : s
              ),
            }
          : prev
      );
      void api
        .pauseListenOnlySession(listenSession.session_id, false)
        .then((next) => {
          if (listenSessionRef.current?.session_id === listenSession.session_id) {
            setListenSession(next);
          }
        })
        .catch(() => {
          listenPausedRef.current = true;
          setListenPaused(true);
          setPlaying(false);
        });
      if (
        listenAudioRef.current &&
        loadedSentenceIdRef.current === cursor &&
        listenBlobUrlRef.current &&
        listenAudioRef.current.getAttribute("src") === listenBlobUrlRef.current
      ) {
        void listenAudioRef.current.play().catch(() => {});
      }
      return;
    }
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
  }, [isListenOnly, listenSession, activeSrc, isLive]);

  const togglePlay = useCallback(() => {
    if (isListenOnly) {
      if (listenPaused) void play();
      else void pause();
      return;
    }
    if (playing || waitingForChunk) void pause();
    else void play();
  }, [isListenOnly, listenPaused, playing, waitingForChunk, pause, play]);

  const seek = useCallback(
    (targetSeconds: number, autoPlay = true) => {
      if (isListenOnly && listenSession) {
        const clamped = Math.max(
          0,
          Math.min(Math.round(targetSeconds), Math.max(0, listenSession.sentences.length - 1))
        );
        cleanupListenAudio();
        setListenCursor(clamped);
        setPlaybackTime(clamped);
        const nextPaused = !autoPlay;
        setListenPaused(nextPaused);
        setPlaying(autoPlay);
        void api
          .updateListenOnlyCursor(listenSession.session_id, {
            sentence_id: clamped,
            paused: nextPaused,
          })
          .then((next) => setListenSession(next))
          .catch(() => {});
        return;
      }
      manualSeekedRef.current = true;
      const clamped = Math.max(0, targetSeconds);
      const scheduleScrubSave = (pos: number) => {
        if (scrubSaveTimerRef.current !== null) {
          window.clearTimeout(scrubSaveTimerRef.current);
        }
        scrubSaveTimerRef.current = window.setTimeout(() => {
          scrubSaveTimerRef.current = null;
          persistProgress(true, pos);
        }, 450);
      };

      if (usingFullAudio) {
        const el = audioRef.current;
        if (el) {
          el.currentTime = Math.min(clamped, el.duration || clamped);
          setPlaybackTime(el.currentTime);
          scheduleScrubSave(el.currentTime);
          if (autoPlay) {
            voicePreviewController.stop();
            wantsPlayRef.current = true;
            void el.play().then(() => setPlaying(true)).catch(() => {});
          }
        } else {
          pendingOffsetRef.current = clamped;
          setPlaybackTime(clamped);
          scheduleScrubSave(clamped);
          if (autoPlay) wantsPlayRef.current = true;
        }
        return;
      }

      if (liveChunks.length === 0) return;
      let targetIdx = liveChunks.findIndex((c) => clamped >= c.start && clamped <= c.end);
      if (targetIdx === -1) {
        // Snap into nearest chunk rather than jumping back to chunk 0 when seeking in a gap.
        let bestIdx = 0;
        let bestDist = Number.POSITIVE_INFINITY;
        for (let i = 0; i < liveChunks.length; i += 1) {
          const c = liveChunks[i];
          const d = clamped < c.start ? c.start - clamped : clamped - c.end;
          if (d < bestDist) {
            bestDist = d;
            bestIdx = i;
          }
        }
        targetIdx = bestIdx;
      }
      const chunk = liveChunks[targetIdx];
      const offset = Math.max(0, Math.min(clamped - chunk.start, chunk.duration));
      setWaitingForChunk(false);
      const nextPos = chunk.start + offset;
      setPlaybackTime(nextPos);
      scheduleScrubSave(nextPos);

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
    [
      isListenOnly,
      listenSession,
      cleanupListenAudio,
      usingFullAudio,
      liveChunks,
      activeChunkIdx,
      playing,
      persistProgress,
      setPlaybackTime,
    ]
  );

  const skipBy = useCallback(
    (deltaSeconds: number) => {
      if (isListenOnly) {
        selectListenOnlySentence(listenCursorRef.current + (deltaSeconds >= 0 ? 1 : -1));
        return;
      }
      seek(currentTimeRef.current + deltaSeconds, playing);
    },
    [isListenOnly, selectListenOnlySentence, seek, playing]
  );

  const nextChapter = useCallback(() => {
    const chapterIndex = currentChapterIndexRef.current;
    if (isListenOnly && listenSession) {
      const nextIdx = Math.min(listenSession.chapters.length - 1, chapterIndex + 1);
      selectListenOnlyChapter(nextIdx);
      return;
    }
    if (chapters.length === 0) return;
    const nextIdx = Math.min(chapters.length - 1, chapterIndex + 1);
    seek(chapters[nextIdx]?.start ?? 0, true);
  }, [isListenOnly, listenSession, selectListenOnlyChapter, chapters, seek]);

  const prevChapter = useCallback(() => {
    const chapterIndex = currentChapterIndexRef.current;
    if (isListenOnly && listenSession) {
      const prevIdx = Math.max(0, chapterIndex - 1);
      selectListenOnlyChapter(prevIdx);
      return;
    }
    if (chapters.length === 0) {
      seek(0, playing);
      return;
    }
    const cur = chapters[chapterIndex];
    if (cur && currentTimeRef.current - (cur.start ?? 0) > 3) {
      seek(cur.start ?? 0, playing);
      return;
    }
    const prevIdx = Math.max(0, chapterIndex - 1);
    seek(chapters[prevIdx]?.start ?? 0, playing);
  }, [isListenOnly, listenSession, selectListenOnlyChapter, chapters, playing, seek]);

  const loadBook = useCallback(
    (book: ActiveBookTrack, options?: { autoPlay?: boolean; startTime?: number }) => {
      if (listenSessionRef.current) {
        const oldSid = listenSessionRef.current.session_id;
        cleanupListenAudio();
        setListenSession(null);
        setListenPaused(false);
        setListenCursor(0);
        void api.closeListenOnlySession(oldSid).catch(() => {});
      }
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
          setPlaybackTime(startTime);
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
      setPlaybackTime(resolvedStart);
      setFullDuration(0);
      setWaitingForChunk(false);
      setPlaying(autoPlay);
      prevUsingFullAudioRef.current = Boolean(book.audioUrl);
      setActiveBook(book);
    },
    [
      activeBook,
      getBookProgress,
      persistProgress,
      play,
      playing,
      seek,
      cleanupListenAudio,
      setPlaybackTime,
    ]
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
      setPlaybackTime(target);
      if (usingFullAudio && audioRef.current) {
        audioRef.current.currentTime = Math.min(target, audioRef.current.duration || target);
      }
    }
  }, [activeBook, getBookProgress, usingFullAudio, setPlaybackTime]);

  const closePlayer = useCallback(() => {
    if (listenSessionRef.current) {
      persistProgress(true, listenCursorRef.current);
      const sid = listenSessionRef.current.session_id;
      cleanupListenAudio(true);
      setListenSession(null);
      setListenPaused(false);
      setListenCursor(0);
      setPlaying(false);
      setActiveBook(null);
      setPlaybackTime(0);
      setFullDuration(0);
      setActiveChunkIdx(0);
      setSleepTimer({ mode: "off" });
      void api.closeListenOnlySession(sid).catch(() => {});
      window.dispatchEvent(new CustomEvent("abogen:listen-closed", { detail: { session_id: sid } }));
      return;
    }
    persistProgress(true);
    pause();
    setActiveBook(null);
    setPlaybackTime(0);
    setFullDuration(0);
    setActiveChunkIdx(0);
    setSleepTimer({ mode: "off" });
  }, [pause, persistProgress, cleanupListenAudio, setPlaybackTime]);

  const setVolume = useCallback(
    (vol: number) => {
      volumeStore.setVolume(vol);
      applyVolumeToElements();
    },
    [volumeStore, applyVolumeToElements],
  );

  const toggleMute = useCallback(() => {
    volumeStore.toggleMute();
    applyVolumeToElements();
  }, [volumeStore, applyVolumeToElements]);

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
    prevChapterIdxRef.current = currentChapterIndexRef.current;
    setSleepTimer({ mode: "chapter_end" });
  }, []);

  useEffect(() => {
    return () => {
      if (scrubSaveTimerRef.current !== null) {
        window.clearTimeout(scrubSaveTimerRef.current);
      }
    };
  }, []);

  // Global keyboard shortcuts when an audiobook is loaded and user is not typing
  useEffect(() => {
    if (!activeBook) return;
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (["INPUT", "TEXTAREA", "SELECT", "BUTTON", "SUMMARY"].includes(target.tagName) ||
          target.isContentEditable ||
          Boolean(
            target.closest(
              "button, a, input, textarea, select, summary, [role='button'], [role='slider'], [contenteditable]"
            )
          ))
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
    const { volume: v, muted: m } = volumeStore.getSnapshot();
    el.playbackRate = playbackRate;
    el.volume = m ? 0 : v;
    if (usingFullAudio) {
      setFullDuration(Number.isFinite(el.duration) ? el.duration : 0);
    }
    if (pendingOffsetRef.current !== null) {
      const offset = pendingOffsetRef.current;
      pendingOffsetRef.current = null;
      el.currentTime = Math.max(0, Math.min(offset, el.duration || offset));
    }
    if (wantsPlayRef.current) {
      setWaitingForChunk(false);
      void el.play().then(() => setPlaying(true)).catch(() => {
        setPlaying(false);
        setWaitingForChunk(false);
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
    // RAF already drives the visible clock while playing; native timeupdate
    // only fills in when no RAF loop is active and handles progress saves.
    if (!rafActiveRef.current) setPlaybackTime(nextTime);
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

  const handleListenSentenceEnded = useCallback(() => {
    const sess = listenSessionRef.current;
    if (!sess) return;
    const nextIdx = listenCursorRef.current + 1;
    if (nextIdx >= sess.sentences.length) {
      setListenPaused(true);
      setPlaying(false);
      cleanupListenAudio(true);
      void api.pauseListenOnlySession(sess.session_id, true).catch(() => {});
      return;
    }
    const cachedNextUrl = listenBlobCacheRef.current.get(nextIdx);
    const el = listenAudioRef.current;
    if (cachedNextUrl && el && !listenPausedRef.current) {
      // Seamless handoff: swap src directly without removeAttribute/load reset pop.
      listenFetchAbortRef.current?.abort();
      listenFetchAbortRef.current = null;
      loadedSentenceIdRef.current = nextIdx;
      listenBlobUrlRef.current = cachedNextUrl;
      clockStore.setListenSentenceTime(0);
      const { volume: v, muted: m } = volumeStore.getSnapshot();
      el.src = cachedNextUrl;
      el.playbackRate = playbackRate;
      el.volume = m ? 0 : v;
      void el.play().catch((err: unknown) => {
        const name = err && typeof err === "object" ? (err as { name?: string }).name : "";
        if (name === "AbortError") return;
        listenPausedRef.current = true;
        setListenPaused(true);
        setPlaying(false);
      });
    } else {
      cleanupListenAudio();
    }
    setListenCursor(nextIdx);
    setPlaybackTime(nextIdx);
    void api
      .updateListenOnlyCursor(sess.session_id, {
        sentence_id: nextIdx,
        paused: false,
      })
      .then((next) => setListenSession(next))
      .catch(() => {});
  }, [cleanupListenAudio, setPlaybackTime, clockStore, playbackRate, volumeStore]);

  const coreValue = useMemo<BookPlayerCoreValue>(
    () => ({
      activeBook: resolvedBook,
      chapters,
      currentChapterIndex,
      playing: isListenOnly ? !listenPaused : playing,
      waitingForChunk: isListenOnly ? listenWaiting : waitingForChunk,
      isLive,
      usingFullAudio,
      duration,
      playbackRate,
      sleepTimer,
      progressMap,
      listenSession: isListenOnly ? listenSession : null,
      getBookProgress,
      loadBook,
      loadListenOnlySession,
      selectListenOnlySentence,
      selectListenOnlyChapter,
      updateListenOnlyVoice,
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
      isListenOnly,
      listenPaused,
      listenWaiting,
      playing,
      waitingForChunk,
      isLive,
      usingFullAudio,
      listenSession,
      duration,
      playbackRate,
      sleepTimer,
      progressMap,
      getBookProgress,
      loadBook,
      loadListenOnlySession,
      selectListenOnlySentence,
      selectListenOnlyChapter,
      updateListenOnlyVoice,
      play,
      pause,
      togglePlay,
      seek,
      skipBy,
      nextChapter,
      prevChapter,
      setVolume,
      toggleMute,
      setSleepTimerMinutes,
      setSleepAtChapterEnd,
      closePlayer,
    ]
  );

  const progressContextValue = useMemo<BookPlayerProgressContextValue>(
    () => ({
      clockStore,
      isListenOnly,
      listenCursor,
      sleepRemainingSec,
    }),
    [clockStore, isListenOnly, listenCursor, sleepRemainingSec]
  );

  return (
    <BookPlayerCoreContext.Provider value={coreValue}>
      <BookPlayerVolumeContext.Provider value={volumeStore}>
        <BookPlayerProgressContext.Provider value={progressContextValue}>
          {children}
        {isListenOnly && (
          <audio
            ref={listenAudioRef}
            className="hidden"
            onTimeUpdate={(e) =>
              clockStore.setListenSentenceTime(e.currentTarget.currentTime || 0)
            }
            onEnded={handleListenSentenceEnded}
            onError={(e) => {
              // Clearing src via removeAttribute("src") + load() emits a spurious
              // error event; ignore empty or stale src errors so advancing between
              // sentences never pauses playback.
              const src = e.currentTarget.getAttribute("src");
              if (!src || src !== listenBlobUrlRef.current) return;
              loadedSentenceIdRef.current = null;
              listenPausedRef.current = true;
              setListenPaused(true);
              setPlaying(false);
              toastError("Could not play this spoken sentence.");
            }}
          />
        )}
        {activeSrc && (
          <audio
            ref={audioRef}
            src={activeSrc}
            preload="auto"
            className="hidden"
            onLoadedMetadata={handleLoadedMetadata}
            onCanPlay={() => {
              if (!wantsPlayRef.current) setWaitingForChunk(false);
            }}
            onPlaying={() => {
              setWaitingForChunk(false);
              setPlaying(true);
            }}
            onError={(e) => {
              if (!e.currentTarget.getAttribute("src")) return;
              wantsPlayRef.current = false;
              setWaitingForChunk(false);
              setPlaying(false);
              toastError("Could not play this audio file.");
            }}
            onTimeUpdate={handleTimeUpdate}
            onEnded={handleEnded}
            onPlay={() => setPlaying(true)}
            onPause={() => {
              if (!waitingForChunk && !wantsPlayRef.current) setPlaying(false);
            }}
          />
        )}
      </BookPlayerProgressContext.Provider>
      </BookPlayerVolumeContext.Provider>
    </BookPlayerCoreContext.Provider>
  );
}

/**
 * Stable player state and transport actions. Consumers that only need to
 * start/stop or inspect playback do not re-render on progress ticks.
 */
export function useBookPlayerCore(): BookPlayerCoreValue {
  const ctx = useContext(BookPlayerCoreContext);
  if (!ctx) throw new Error("useBookPlayer must be used inside BookPlayerProvider");
  return ctx;
}

/**
 * Narrow progress subscription for the player bar and reader. Only consumers
 * of the playback clock or listen-only cursor re-render every tick.
 */
export function useBookPlayerProgress(): BookPlayerProgressFields {
  const ctx = useContext(BookPlayerProgressContext);
  if (!ctx) throw new Error("useBookPlayer must be used inside BookPlayerProvider");
  const clock = useSyncExternalStore(
    ctx.clockStore.subscribe,
    ctx.clockStore.getSnapshot,
    ctx.clockStore.getSnapshot
  );
  const { isListenOnly, listenCursor, sleepRemainingSec } = ctx;
  return useMemo(
    () => ({
      currentTime: isListenOnly ? listenCursor : clock.currentTime,
      listenCursor,
      listenSentenceTime: clock.listenSentenceTime,
      sleepRemainingSec,
    }),
    [isListenOnly, listenCursor, sleepRemainingSec, clock.currentTime, clock.listenSentenceTime]
  );
}

/**
 * Narrow volume/mute subscription backed by an external store. Dragging the
 * volume slider re-renders only this control.
 */
export function useBookPlayerVolume(): BookPlayerVolumeFields {
  const core = useBookPlayerCore();
  const store = useContext(BookPlayerVolumeContext);
  if (!store) throw new Error("useBookPlayerVolume must be used inside BookPlayerProvider");
  const snap = useSyncExternalStore(
    store.subscribe,
    store.getSnapshot,
    store.getSnapshot
  );
  return useMemo(
    () => ({
      volume: snap.volume,
      muted: snap.muted,
      setVolume: core.setVolume,
      toggleMute: core.toggleMute,
    }),
    [snap.volume, snap.muted, core.setVolume, core.toggleMute]
  );
}

/**
 * Access the global audiobook player state, transport controls, and reading progress.
 */
export function useBookPlayer(): BookPlayerContextValue {
  const core = useBookPlayerCore();
  const progress = useBookPlayerProgress();
  const vol = useBookPlayerVolume();
  return useMemo<BookPlayerContextValue>(
    () => ({ ...core, ...progress, volume: vol.volume, muted: vol.muted }),
    [core, progress, vol.volume, vol.muted]
  );
}
