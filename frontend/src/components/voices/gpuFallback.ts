import { ApiError } from "../../api/client";
import {
  asRecord,
  nonEmptyString,
  parsePreviewErrorRecord,
  previewErrorReason,
  trimmedString,
} from "../../lib/previewErrorPayload";
import type { DialogOptions } from "../ui";

/**
 * Everything one GPU fallback confirmation needs, whatever surface produced
 * it: the inline preview player structured error or a direct API call such as
 * the voice designer takes endpoint (`ApiError` whose `detail` carries
 * `code: "gpu_fallback_required"`).
 */
export interface GpuFallbackPromptInfo {
  message: string;
  gpuError: string | null;
  estimatedCpuSeconds: number | null;
}

type ConfirmFn = (options: DialogOptions) => Promise<boolean>;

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
    const payload = parsePreviewErrorRecord(detail, err.message);
    if (!payload) return null;
    return {
      message: payload.message,
      gpuError: payload.gpuError,
      estimatedCpuSeconds: payload.estimatedCpuSeconds,
    };
  }

  const structured = asRecord(err);
  if (!structured || structured.code !== "gpu_fallback_required") return null;
  return {
    message:
      nonEmptyString(structured.message) ?? "This preview needs the CPU.",
    gpuError: trimmedString(structured.gpuError),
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
  const reason = previewErrorReason(info.gpuError, info.message);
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
