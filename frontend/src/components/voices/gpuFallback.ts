import { ApiError } from "../../api/client";
import type { VoicePreviewStructuredError } from "../../lib/voicePreviewPlayer";
import type { DialogOptions } from "../ui";

/**
 * Everything one GPU fallback confirmation needs, whatever surface produced
 * it: the inline preview player (`VoicePreviewStructuredError`) or a direct
 * API call such as the voice designer takes endpoint (`ApiError` whose
 * `detail` carries `code: "gpu_fallback_required"`).
 */
export interface GpuFallbackPromptInfo {
  message: string;
  gpuError: string | null;
  estimatedCpuSeconds: number | null;
}

type ConfirmFn = (options: DialogOptions) => Promise<boolean>;

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function readEstimatedSeconds(
  detail: Record<string, unknown>,
  action: Record<string, unknown> | null,
): number | null {
  if (typeof detail.estimated_cpu_seconds === "number") {
    return detail.estimated_cpu_seconds;
  }
  if (typeof action?.estimated_cpu_seconds === "number") {
    return action.estimated_cpu_seconds;
  }
  return null;
}

function readGpuError(detail: Record<string, unknown>): string | null {
  return typeof detail.gpu_error === "string" && detail.gpu_error.trim()
    ? detail.gpu_error.trim()
    : null;
}

/**
 * Recognize a structured GPU failure.
 *
 * The shared HTTP helper promotes a structured `error` payload to
 * `ApiError.detail` (exactly like the blob helper already did), so both
 * shapes land here: the designer takes endpoint throws an `ApiError`, and
 * the inline preview player hands over its parsed structured error.
 */
export function extractGpuFallback(err: unknown): GpuFallbackPromptInfo | null {
  if (err instanceof ApiError) {
    const detail = asRecord(err.detail);
    if (!detail || detail.code !== "gpu_fallback_required") return null;
    const action = asRecord(detail.action);
    const message =
      typeof detail.message === "string" && detail.message.trim()
        ? detail.message
        : err.message;
    return {
      message,
      gpuError: readGpuError(detail),
      estimatedCpuSeconds: readEstimatedSeconds(detail, action),
    };
  }

  const structured = err as Partial<VoicePreviewStructuredError> | null;
  if (!structured || typeof structured !== "object") return null;
  if (structured.code !== "gpu_fallback_required") return null;
  const message =
    typeof structured.message === "string" && structured.message.trim()
      ? structured.message
      : "This preview needs the CPU.";
  return {
    message,
    gpuError:
      typeof structured.gpuError === "string" && structured.gpuError.trim()
        ? structured.gpuError.trim()
        : null,
    estimatedCpuSeconds:
      typeof structured.estimatedCpuSeconds === "number"
        ? structured.estimatedCpuSeconds
        : null,
  };
}

/** The one CPU fallback confirmation used by every preview surface. */
export function confirmCpuFallback(
  confirm: ConfirmFn,
  info: GpuFallbackPromptInfo,
): Promise<boolean> {
  // The real engine text is more useful than the generic summary.
  const reason = info.gpuError || info.message;
  const seconds = info.estimatedCpuSeconds;
  const estimate =
    typeof seconds === "number" && seconds > 0
      ? `Switching to CPU will take about ${Math.max(1, Math.round(seconds))}s.`
      : "Switching to CPU may be slower.";
  const description = `${reason ? `This GPU attempt failed: ${reason} ` : ""}${estimate} Run on CPU?`;
  return confirm({
    title: "Run this preview on the CPU?",
    description,
    confirmLabel: "Run on CPU",
    cancelLabel: "Not now",
  });
}
