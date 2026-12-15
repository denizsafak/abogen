import { STRINGS } from "../i18n/strings";
import type { DialogOptions } from "../components/ui";
import type { GpuFallbackPromptInfo } from "../components/voices/gpuFallback";
import type { ToastInput } from "./toast";
import type { VoicePreviewStructuredError } from "./voicePreviewPlayer";
import {
  needsPreviewEngineSetup,
  previewErrorReason,
} from "./previewErrorPayload";

/** Shared toast writer shape used by the preview failure presenter. */
export type PreviewToastError = (
  title: string,
  options?: Omit<ToastInput, "title" | "tone">,
) => unknown;

/** Plain-language title for one structured preview failure. */
export function previewFailureTitle(failure: VoicePreviewStructuredError): string {
  if (failure.action?.type === "repair_runtime") {
    return "This model needs a quick repair";
  }
  switch (failure.code) {
    case "variant_not_installed":
    case "model_not_installed":
      return "This voice needs a model that is not installed";
    case "gpu_fallback_required":
      return "This preview needs the CPU";
    case "out_of_memory":
      return "Not enough memory for this voice";
    case "gpu_busy":
      return "The GPU is busy with another job";
    case "kernel_missing":
      return "This engine is missing a required component";
    case "invalid_input":
      return "This voice request was rejected";
    default:
      return STRINGS.voices.previewError;
  }
}

/**
 * The real engine text (`gpu_error`) is far more useful than the generic
 * summary when a GPU attempt fails, so always prefer it when present.
 */
export function previewFailureDescription(failure: VoicePreviewStructuredError): string {
  return previewErrorReason(failure.gpuError, failure.message);
}

export interface VoicePreviewFailureContext {
  toastError: PreviewToastError;
  openEngineSetup: (engineId: string) => void;
  openModels: () => void;
  confirm: (options: DialogOptions) => Promise<boolean>;
  retryWithCpuFallback: () => Promise<void>;
  extractGpuFallback: (err: unknown) => GpuFallbackPromptInfo | null;
  confirmCpuFallback: (
    confirm: (options: DialogOptions) => Promise<boolean>,
    info: GpuFallbackPromptInfo,
  ) => Promise<boolean>;
  /** Title used for unstructured failures (defaults to the shared voice copy). */
  plainTitle?: string;
}

/**
 * One failure presenter shared by every inline voice preview surface:
 * structured engine failures get their install/repair action or the shared
 * CPU fallback confirmation, while unstructured transport failures keep a
 * plain description toast. Callers claim the error ticket with
 * `consumeError(errorId)` before calling this so each failure is shown once.
 */
export async function presentVoicePreviewFailure(
  previewError: string | null,
  structuredError: VoicePreviewStructuredError | null,
  context: VoicePreviewFailureContext,
): Promise<void> {
  if (!structuredError) {
    if (!previewError) return;
    context.toastError(context.plainTitle ?? STRINGS.voices.previewError, {
      description: previewError,
    });
    return;
  }

  const failure = structuredError;
  if (needsPreviewEngineSetup(failure)) {
    const engineId = failure.action?.engine_id || failure.engineId;
    context.toastError(previewFailureTitle(failure), {
      description: previewFailureDescription(failure),
      action: {
        label: engineId ? "Open model setup" : "Open Models",
        onClick: () =>
          engineId ? context.openEngineSetup(engineId) : context.openModels(),
      },
    });
    return;
  }

  if (failure.code === "gpu_fallback_required") {
    const fallback = context.extractGpuFallback(failure);
    if (!fallback) return;
    const ok = await context.confirmCpuFallback(context.confirm, fallback);
    if (ok) await context.retryWithCpuFallback();
    return;
  }

  context.toastError(previewFailureTitle(failure), {
    description: previewFailureDescription(failure),
  });
}
