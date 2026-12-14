import { useCallback, useEffect, useState } from "react";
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
  /** Unsaved reference clip for draft voice clone preview. */
  draftClone?: {
    file: File;
    transcript?: string;
    trimStart?: number;
    trimEnd?: number;
    /** Optional delivery direction saved with the draft clone. */
    instruct?: string;
  };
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
  /** Raw GPU failure text the engine reported, when it carried one. */
  gpuError?: string | null;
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
  /**
   * Ticket for the current error. It increments with every new failure so
   * one failed preview can be consumed exactly once, no matter how many
   * components, Effects or StrictMode mounts are listening.
   */
  errorId: number;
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
  const gpuError =
    typeof detail.gpu_error === "string" && detail.gpu_error.trim()
      ? detail.gpu_error.trim()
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
    gpuError,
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
    errorId: 0,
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
        errorId: this.state.errorId,
      });
    }
  }

  /**
   * Emit a new failure. The error ticket (`errorId`) always moves forward so
   * consumers holding an older snapshot cannot claim the new failure.
   */
  private emitError(
    error: string | null,
    structuredError: VoicePreviewStructuredError | null,
  ): void {
    this.emit({
      playingKey: null,
      loadingKey: null,
      error,
      stage: null,
      structuredError,
      errorId: this.state.errorId + 1,
    });
  }

  clearError(): void {
    if (this.state.error !== null || this.state.structuredError !== null) {
      this.emit({ ...this.state, error: null, structuredError: null });
    }
  }

  /**
   * Atomically claim and clear the current error for one consumer.
   *
   * The state is cleared synchronously before this returns, so a second
   * Effect, a StrictMode double mount or another subscribed panel gets
   * `false` for the very same error. Passing the `errorId` the caller saw
   * also rejects stale snapshots, which keeps one failed preview down to a
   * single toast across the whole app.
   */
  consumeError(expectedId?: number): boolean {
    const snapshot = this.state;
    if (snapshot.error === null && snapshot.structuredError === null) return false;
    if (expectedId !== undefined && expectedId !== snapshot.errorId) return false;
    this.emit({ ...snapshot, error: null, structuredError: null });
    return true;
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
      errorId: this.state.errorId,
    });

    try {
      let blob: Blob;
      if (params.draftClone) {
        const form = new FormData();
        form.append("file", params.draftClone.file);
        form.append("text", params.text);
        if (params.tts_provider) form.append("tts_provider", params.tts_provider);
        if (params.variant_id) form.append("variant_id", params.variant_id);
        if (params.language) form.append("language", params.language);
        if (params.speed !== undefined) form.append("speed", String(params.speed));
        if (params.draftClone.transcript) {
          form.append("transcript", params.draftClone.transcript);
        }
        if (params.draftClone.trimStart !== undefined && params.draftClone.trimStart > 0) {
          form.append("trim_start", String(params.draftClone.trimStart));
        }
        if (params.draftClone.trimEnd !== undefined && params.draftClone.trimEnd > 0) {
          form.append("trim_end", String(params.draftClone.trimEnd));
        }
        if (params.draftClone.instruct?.trim()) {
          form.append("instruct", params.draftClone.instruct.trim());
        }
        if (params.allow_cpu_fallback) {
          form.append("allow_cpu_fallback", "true");
        }
        blob = await api.previewDraftClonedVoice(form, controller.signal);
      } else {
        blob = await api.previewVoice(
          { ...params, preview_id: previewId },
          controller.signal,
        );
      }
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
          this.emitError("Unable to play preview audio.", null);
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
          errorId: this.state.errorId,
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
        this.emitError(structured.message, structured);
        return;
      }
      this.emitError(
        err instanceof Error ? err.message : "Voice preview failed",
        null,
      );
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

  // Stable identity: error Effects depend on it, and a new function on every
  // render would re-run them (harmless after the first claim, but noisy).
  const consumeError = useCallback(
    (expectedId?: number) => voicePreviewController.consumeError(expectedId),
    [],
  );

  return {
    ...snap,
    togglePreview: (key: string, params: VoicePreviewParams) =>
      voicePreviewController.toggle(key, params),
    stopPreview: () => voicePreviewController.stop(),
    /** Claim the current error once; duplicates and stale ids get false. */
    consumeError,
    /** Clear without claiming (kept for callers that only need a reset). */
    clearError: () => voicePreviewController.clearError(),
    retryWithCpuFallback: () => voicePreviewController.retryWithCpuFallback(),
  };
}
