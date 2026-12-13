import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";

export interface VoicePreviewParams {
  text: string;
  voice: string;
  language?: string;
  speed?: number;
  tts_provider?: string;
  tts_model?: string;
  supertonic_total_steps?: number;
  instruct?: string;
  /** Reproducible generation seed, when the engine supports one. */
  seed?: number | null;
  /** Explicitly allow the engine to retry on the CPU after a GPU failure. */
  allow_cpu_fallback?: boolean;
  /** Stable id used to match live `preview.stage` events to this request. */
  preview_id?: string;
  /** Installed weights variant that owns the selected voice. */
  variant_id?: string;
}

/** Live pipeline stage streamed by the backend while a preview is prepared. */
export type VoicePreviewStage =
  | "loading_engine"
  | "loading_weights"
  | "generating"
  | "playing"
  | null;

/** The `action` object the API returns with a structured engine failure. */
export interface VoicePreviewErrorAction {
  type?: string;
  engine_id?: string;
  variant_ids?: string[];
  estimated_cpu_seconds?: number | null;
}

/**
 * A structured engine failure (409/422/503) the UI can act on instead of
 * printing a raw message: a missing variant (install it), a required CPU
 * fallback (confirm the slower retry), or a plain engine problem (toast).
 */
export interface VoicePreviewStructuredError {
  status: number;
  code: string;
  message: string;
  action: VoicePreviewErrorAction | null;
  estimatedCpuSeconds: number | null;
  variantIds: string[];
  engineId: string;
  /** The key and params needed to retry the same preview. */
  key: string;
  params: VoicePreviewParams;
}

export interface VoicePreviewSnapshot {
  playingKey: string | null;
  loadingKey: string | null;
  /** Unstructured failure message (transport, playback, unknown errors). */
  error: string | null;
  stage: VoicePreviewStage;
  structuredError: VoicePreviewStructuredError | null;
}

type Listener = (snap: VoicePreviewSnapshot) => void;
type BeforePlayHook = () => void;

const STAGES: ReadonlySet<string> = new Set([
  "loading_engine",
  "loading_weights",
  "generating",
  "playing",
]);

function normalizeStage(value: unknown): VoicePreviewStage {
  if (typeof value !== "string") return null;
  const stage = value.trim().toLowerCase();
  if (STAGES.has(stage)) return stage as Exclude<VoicePreviewStage, null>;
  // Any other non-empty stage means the engine is working, not idle.
  return stage ? "generating" : null;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function readStructuredError(
  error: unknown,
  key: string,
  params: VoicePreviewParams,
): VoicePreviewStructuredError | null {
  if (!(error instanceof ApiError)) return null;
  if (error.status !== 409 && error.status !== 422 && error.status !== 503) return null;
  const detail = asRecord(error.detail);
  if (!detail) return null;
  const code = typeof detail.code === "string" ? detail.code.trim() : "";
  if (!code) return null;

  const action = asRecord(detail.action);
  const actionVariants = Array.isArray(action?.variant_ids)
    ? action.variant_ids.filter((item): item is string => typeof item === "string")
    : [];
  const detailVariants = Array.isArray(detail.variant_ids)
    ? detail.variant_ids.filter((item): item is string => typeof item === "string")
    : [];
  const estimated =
    typeof detail.estimated_cpu_seconds === "number"
      ? detail.estimated_cpu_seconds
      : typeof action?.estimated_cpu_seconds === "number"
        ? action.estimated_cpu_seconds
        : null;

  return {
    status: error.status,
    code,
    message:
      typeof detail.message === "string" && detail.message.trim()
        ? detail.message
        : error.message,
    action: action
      ? {
          type: typeof action.type === "string" ? action.type : undefined,
          engine_id: typeof action.engine_id === "string" ? action.engine_id : undefined,
          variant_ids: actionVariants,
          estimated_cpu_seconds:
            typeof action.estimated_cpu_seconds === "number"
              ? action.estimated_cpu_seconds
              : null,
        }
      : null,
    estimatedCpuSeconds: estimated,
    variantIds: actionVariants.length > 0 ? actionVariants : detailVariants,
    engineId: typeof detail.engine_id === "string" ? detail.engine_id : "",
    key,
    params,
  };
}

class InlineVoicePreviewController {
  private audio: HTMLAudioElement | null = null;
  private currentUrl: string | null = null;
  private abortController: AbortController | null = null;
  private beforePlayHook: BeforePlayHook | null = null;
  private listeners = new Set<Listener>();
  private activePreviewId: string | null = null;
  private previewCounter = 0;
  private stageListenerBound = false;
  private lastFailure: VoicePreviewStructuredError | null = null;
  private state: VoicePreviewSnapshot = {
    playingKey: null,
    loadingKey: null,
    error: null,
    stage: null,
    structuredError: null,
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

  /**
   * Match live stage events from the SSE bridge to the request currently in
   * flight. Events for any other (aborted or finished) preview are ignored.
   */
  private handleStageEvent = (event: Event): void => {
    const detail = asRecord((event as CustomEvent<unknown>).detail);
    if (!detail) return;
    const previewId = typeof detail.preview_id === "string" ? detail.preview_id : "";
    if (!previewId || previewId !== this.activePreviewId) return;
    if (this.state.loadingKey === null && this.state.playingKey === null) return;
    const stage = normalizeStage(detail.stage);
    if (!stage || stage === this.state.stage) return;
    this.emit({ ...this.state, stage });
  };

  private bindStageListener(): void {
    if (this.stageListenerBound || typeof window === "undefined") return;
    this.stageListenerBound = true;
    window.addEventListener("abogen:preview-stage", this.handleStageEvent);
  }

  stop(): void {
    if (this.abortController) {
      this.abortController.abort();
      this.abortController = null;
    }
    this.activePreviewId = null;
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
    if (
      this.state.playingKey ||
      this.state.loadingKey ||
      this.state.error ||
      this.state.stage ||
      this.state.structuredError
    ) {
      this.emit({
        playingKey: null,
        loadingKey: null,
        error: null,
        stage: null,
        structuredError: null,
      });
    }
  }

  clearError(): void {
    if (this.state.error !== null || this.state.structuredError !== null) {
      this.emit({ ...this.state, error: null, structuredError: null });
    }
  }

  /**
   * Retry the preview that asked for a CPU fallback, this time explicitly
   * allowing the slower CPU path. No-op when nothing is waiting for a retry.
   */
  async retryWithCpuFallback(): Promise<void> {
    const failure = this.lastFailure;
    if (!failure) return;
    const params: VoicePreviewParams = {
      ...failure.params,
      allow_cpu_fallback: true,
    };
    const key = failure.key;
    this.lastFailure = null;
    this.stop();
    await this.toggle(key, params);
  }

  async toggle(key: string, params: VoicePreviewParams): Promise<void> {
    if (this.state.playingKey === key || this.state.loadingKey === key) {
      this.stop();
      return;
    }

    this.stop();
    const controller = new AbortController();
    this.abortController = controller;
    this.lastFailure = null;
    // One id per toggle: starting a new preview aborts the previous request
    // immediately, and late stage events for the old id no longer match.
    this.previewCounter += 1;
    const previewId =
      params.preview_id?.trim() ||
      `voice-preview-${this.previewCounter}-${Date.now().toString(36)}`;
    this.activePreviewId = previewId;
    this.bindStageListener();
    this.emit({
      playingKey: null,
      loadingKey: key,
      error: null,
      stage: "loading_engine",
      structuredError: null,
    });

    try {
      const blob = await api.previewVoice(
        { ...params, preview_id: previewId },
        controller.signal,
      );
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
            stage: null,
            structuredError: null,
          });
        }
      };

      await audio.play();
      if (this.audio === audio) {
        this.emit({
          playingKey: key,
          loadingKey: null,
          error: null,
          stage: "playing",
          structuredError: null,
        });
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      const structured = readStructuredError(err, key, params);
      this.abortController = null;
      this.activePreviewId = null;
      this.lastFailure = structured;
      this.stop();
      if (structured) {
        this.emit({
          playingKey: null,
          loadingKey: null,
          error: structured.message,
          stage: null,
          structuredError: structured,
        });
        return;
      }
      this.emit({
        playingKey: null,
        loadingKey: null,
        error: err instanceof Error ? err.message : "Voice preview failed",
        stage: null,
        structuredError: null,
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
    retryWithCpuFallback: () => voicePreviewController.retryWithCpuFallback(),
  };
}
