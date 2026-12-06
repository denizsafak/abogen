import React, { createContext, useCallback, useContext, useEffect, useState } from "react";

export interface AudioTrack {
  title: string;
  subtitle?: string;
  src: string;
  isBlobUrl?: boolean;
}

interface AudioDockContextValue {
  track: AudioTrack | null;
  playTrack: (next: AudioTrack) => void;
  playWavBlob: (blob: Blob, title: string, subtitle?: string) => void;
  closeDock: () => void;
}

const AudioDockContext = createContext<AudioDockContextValue | null>(null);

export function AudioDockProvider({ children }: { children: React.ReactNode }) {
  const [track, setTrack] = useState<AudioTrack | null>(null);

  const revokeIfBlob = useCallback((current: AudioTrack | null) => {
    if (current?.isBlobUrl && current.src.startsWith("blob:")) {
      URL.revokeObjectURL(current.src);
    }
  }, []);

  const playTrack = useCallback(
    (next: AudioTrack) => {
      setTrack((prev) => {
        revokeIfBlob(prev);
        return next;
      });
    },
    [revokeIfBlob]
  );

  const playWavBlob = useCallback(
    (blob: Blob, title: string, subtitle?: string) => {
      const url = URL.createObjectURL(blob);
      playTrack({ title, subtitle, src: url, isBlobUrl: true });
    },
    [playTrack]
  );

  const closeDock = useCallback(() => {
    setTrack((prev) => {
      revokeIfBlob(prev);
      return null;
    });
  }, [revokeIfBlob]);

  useEffect(() => {
    return () => {
      if (track?.isBlobUrl && track.src.startsWith("blob:")) {
        URL.revokeObjectURL(track.src);
      }
    };
  }, [track]);

  return (
    <AudioDockContext.Provider value={{ track, playTrack, playWavBlob, closeDock }}>
      {children}
    </AudioDockContext.Provider>
  );
}

export function useAudioDock(): AudioDockContextValue {
  const ctx = useContext(AudioDockContext);
  if (!ctx) throw new Error("useAudioDock must be used inside AudioDockProvider");
  return ctx;
}
