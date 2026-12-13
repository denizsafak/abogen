import { useEffect, useState } from "react";
import { api } from "../api/client";

export interface VoicePreviewParams {
  text: string;
  voice: string;
  language?: string;
  speed?: number;
  tts_provider?: string;
  tts_model?: string;
  supertonic_total_steps?: number;
  instruct?: string;
}

export interface VoicePreviewSnapshot {
  playingKey: string | null;
  loadingKey: string | null;
  error: string | null;
}

type Listener = (snap: VoicePreviewSnapshot) => void;
type BeforePlayHook = () => void;

class InlineVoicePreviewController {
  private audio: HTMLAudioElement | null = null;
  private currentUrl: string | null = null;
  private abortController: AbortController | null = null;
  private beforePlayHook: BeforePlayHook | null = null;
  private listeners = new Set<Listener>();
  private state: VoicePreviewSnapshot = {
    playingKey: null,
    loadingKey: null,
    error: null,
  };

  /**
   * Register an optional callback invoked right before inline preview audio starts,
   * allowing the Book Player to pause cleanly without closing or mutating its bar.
   */
  setBeforePlayHook(hook: BeforePlayHook | null): void {
    this.beforePlayHook = hook;
  }

  getSnapshot(): VoicePreviewSnapshot {
    return this.state;
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  private emit(next: VoicePreviewSnapshot): void {
    this.state = next;
    for (const fn of this.listeners) {
      fn(next);
    }
  }

  stop(): void {
    if (this.abortController) {
      this.abortController.abort();
      this.abortController = null;
    }
    if (this.audio) {
      this.audio.pause();
      this.audio.removeAttribute("src");
      this.audio.load();
      this.audio = null;
    }
    if (this.currentUrl && this.currentUrl.startsWith("blob:")) {
      URL.revokeObjectURL(this.currentUrl);
      this.currentUrl = null;
    }
    if (this.state.playingKey || this.state.loadingKey) {
      this.emit({ playingKey: null, loadingKey: null, error: null });
    }
  }

  clearError(): void {
    if (this.state.error !== null) {
      this.emit({ ...this.state, error: null });
    }
  }

  async toggle(key: string, params: VoicePreviewParams): Promise<void> {
    if (this.state.playingKey === key || this.state.loadingKey === key) {
      this.stop();
      return;
    }

    this.stop();
    const controller = new AbortController();
    this.abortController = controller;
    this.emit({ playingKey: null, loadingKey: key, error: null });

    try {
      const blob = await api.previewVoice(params);
      if (controller.signal.aborted || this.abortController !== controller) {
        return;
      }

      if (this.beforePlayHook) {
        this.beforePlayHook();
      }

      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      this.currentUrl = url;
      this.audio = audio;

      audio.onended = () => {
        if (this.audio === audio) {
          this.stop();
        }
      };
      audio.onerror = () => {
        if (this.audio === audio) {
          this.stop();
          this.emit({
            playingKey: null,
            loadingKey: null,
            error: "Unable to play preview audio.",
          });
        }
      };

      await audio.play();
      if (this.audio === audio) {
        this.emit({ playingKey: key, loadingKey: null, error: null });
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      this.stop();
      this.emit({
        playingKey: null,
        loadingKey: null,
        error: err instanceof Error ? err.message : "Voice preview failed",
      });
    }
  }
}

/**
 * Isolated singleton controller for inline voice sample playback.
 * Never interacts with or opens the bottom Book Player bar.
 */
export const voicePreviewController = new InlineVoicePreviewController();

/**
 * React hook subscribed to the isolated inline voice preview controller.
 */
export function useVoicePreview() {
  const [snap, setSnap] = useState<VoicePreviewSnapshot>(() =>
    voicePreviewController.getSnapshot()
  );

  useEffect(() => {
    return voicePreviewController.subscribe(setSnap);
  }, []);

  return {
    ...snap,
    togglePreview: (key: string, params: VoicePreviewParams) =>
      voicePreviewController.toggle(key, params),
    stopPreview: () => voicePreviewController.stop(),
    clearError: () => voicePreviewController.clearError(),
  };
}
