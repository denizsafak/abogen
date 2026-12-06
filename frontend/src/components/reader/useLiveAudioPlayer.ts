import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReaderLiveChunk } from "../../api/types";

interface UseLiveAudioPlayerOptions {
  audioUrl: string | null;
  liveChunks: ReaderLiveChunk[];
  isLive: boolean;
}

/**
 * Seamless dual-mode audio player for the Reader:
 * - Uses full `audioUrl` when the conversion is finished.
 * - Streams `liveChunks[]` gaplessly while a book is still generating,
 *   automatically continuing as new chunks arrive over SSE.
 */
export function useLiveAudioPlayer({
  audioUrl,
  liveChunks,
  isLive,
}: UseLiveAudioPlayerOptions) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const preloadRef = useRef<HTMLAudioElement | null>(null);
  const pendingOffsetRef = useRef<number | null>(null);
  const wantsPlayRef = useRef(false);

  const [activeChunkIdx, setActiveChunkIdx] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [waitingForChunk, setWaitingForChunk] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [fullDuration, setFullDuration] = useState(0);
  const [playbackRate, setPlaybackRate] = useState(1.0);
  const [volume, setVolume] = useState(1.0);

  const usingFullAudio = Boolean(audioUrl);

  const loadedDuration = useMemo(() => {
    if (usingFullAudio && fullDuration > 0) return fullDuration;
    if (liveChunks.length > 0) return liveChunks[liveChunks.length - 1].end;
    return fullDuration;
  }, [usingFullAudio, fullDuration, liveChunks]);

  const activeSrc = useMemo(() => {
    if (audioUrl) return audioUrl;
    return liveChunks[activeChunkIdx]?.url ?? null;
  }, [audioUrl, liveChunks, activeChunkIdx]);

  // Preload next live chunk for smooth transitions
  useEffect(() => {
    if (usingFullAudio) return;
    const nextChunk = liveChunks[activeChunkIdx + 1];
    if (!nextChunk) return;
    const pre = new Audio();
    pre.preload = "auto";
    pre.src = nextChunk.url;
    preloadRef.current = pre;
    return () => {
      pre.src = "";
    };
  }, [usingFullAudio, liveChunks, activeChunkIdx]);

  // Auto-advance when a new chunk arrives while waiting at the live frontier
  useEffect(() => {
    if (usingFullAudio || !waitingForChunk) return;
    if (activeChunkIdx + 1 < liveChunks.length) {
      setWaitingForChunk(false);
      wantsPlayRef.current = true;
      pendingOffsetRef.current = 0;
      setActiveChunkIdx((idx) => idx + 1);
    }
  }, [usingFullAudio, waitingForChunk, activeChunkIdx, liveChunks.length]);

  // Apply rate & volume whenever audio element or settings change
  useEffect(() => {
    const el = audioRef.current;
    if (!el) return;
    el.playbackRate = playbackRate;
    el.volume = volume;
  }, [playbackRate, volume, activeSrc]);

  // Smooth RAF timer while playing for crisp word/sentence highlight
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

  const handleLoadedMetadata = useCallback(() => {
    const el = audioRef.current;
    if (!el) return;
    el.playbackRate = playbackRate;
    el.volume = volume;
    if (usingFullAudio) {
      setFullDuration(Number.isFinite(el.duration) ? el.duration : 0);
    }
    if (pendingOffsetRef.current !== null) {
      const offset = pendingOffsetRef.current;
      pendingOffsetRef.current = null;
      el.currentTime = Math.max(0, Math.min(offset, el.duration || offset));
    }
    if (wantsPlayRef.current) {
      void el.play().catch(() => {
        setPlaying(false);
        wantsPlayRef.current = false;
      });
    }
  }, [playbackRate, volume, usingFullAudio]);

  const handleTimeUpdate = useCallback(() => {
    const el = audioRef.current;
    if (!el) return;
    if (usingFullAudio) {
      setCurrentTime(el.currentTime || 0);
    } else {
      const chunk = liveChunks[activeChunkIdx];
      setCurrentTime((chunk?.start ?? 0) + (el.currentTime || 0));
    }
  }, [usingFullAudio, liveChunks, activeChunkIdx]);

  const handleEnded = useCallback(() => {
    if (usingFullAudio) {
      setPlaying(false);
      wantsPlayRef.current = false;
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
  }, [usingFullAudio, activeChunkIdx, liveChunks.length, isLive]);

  const play = useCallback(async () => {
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

  const pause = useCallback(() => {
    wantsPlayRef.current = false;
    setWaitingForChunk(false);
    setPlaying(false);
    audioRef.current?.pause();
  }, []);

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
            wantsPlayRef.current = true;
            void el.play().then(() => setPlaying(true)).catch(() => {});
          }
        }
        return;
      }

      if (liveChunks.length === 0) return;
      let targetIdx = liveChunks.findIndex(
        (c) => clamped >= c.start && clamped <= c.end
      );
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

  return {
    audioRef,
    activeSrc,
    usingFullAudio,
    playing,
    waitingForChunk,
    currentTime,
    loadedDuration,
    playbackRate,
    setPlaybackRate,
    volume,
    setVolume,
    play,
    pause,
    togglePlay,
    seek,
    skipBy,
    audioHandlers: {
      onLoadedMetadata: handleLoadedMetadata,
      onTimeUpdate: handleTimeUpdate,
      onEnded: handleEnded,
      onPlay: () => setPlaying(true),
      onPause: () => {
        if (!waitingForChunk && !wantsPlayRef.current) setPlaying(false);
      },
    },
  };
}
