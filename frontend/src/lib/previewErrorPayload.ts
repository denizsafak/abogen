/**
 * Shared parsing helpers for structured preview error payloads.
 *
 * The HTTP layer promotes a structured `error` object to `ApiError.detail`;
 * both the inline voice preview player and the GPU fallback matcher need to
 * read the same snake_case fields from it.
 */

/** Action block carried by a structured preview failure payload. */
export interface PreviewErrorActionPayload {
  type?: string;
  engine_id?: string;
  variant_ids?: string[];
  estimated_cpu_seconds?: number | null;
}

/** Parsed snake_case structured error payload shared by preview consumers. */
export interface PreviewErrorPayload {
  /** Trimmed non-empty error code. */
  code: string;
  /** Structured message when non-blank, otherwise the caller's fallback. */
  message: string;
  action: PreviewErrorActionPayload | null;
  actionVariantIds: string[];
  detailVariantIds: string[];
  estimatedCpuSeconds: number | null;
  engineId: string;
  /** Trimmed `gpu_error` engine text, when present. */
  gpuError: string | null;
}

/** Narrow an unknown value to a plain key/value record. */
export function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

/** Return a non-blank string unchanged, or null. */
export function nonEmptyString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

/** Return a trimmed non-blank string, or null. */
export function trimmedString(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed ? trimmed : null;
}

/** Read only the string entries from a payload list. */
export function readStringList(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : [];
}

/** Prefer detail.estimated_cpu_seconds, then action.estimated_cpu_seconds. */
export function readEstimatedCpuSeconds(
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

/** Read the trimmed engine failure text from a snake_case payload. */
export function readGpuError(detail: Record<string, unknown>): string | null {
  return trimmedString(detail.gpu_error);
}

function readActionPayload(
  action: Record<string, unknown>,
  variantIds: string[],
): PreviewErrorActionPayload {
  return {
    type: typeof action.type === "string" ? action.type : undefined,
    engine_id: typeof action.engine_id === "string" ? action.engine_id : undefined,
    variant_ids: variantIds,
    estimated_cpu_seconds:
      typeof action.estimated_cpu_seconds === "number"
        ? action.estimated_cpu_seconds
        : null,
  };
}

/**
 * Parse a structured preview error record. Returns null when the record has
 * no usable code. Shared by the inline preview player and GPU fallback.
 */
export function parsePreviewErrorRecord(
  record: Record<string, unknown>,
  fallbackMessage: string,
): PreviewErrorPayload | null {
  const code = trimmedString(record.code);
  if (!code) return null;
  const actionRecord = asRecord(record.action);
  const actionVariantIds = readStringList(actionRecord?.variant_ids);
  return {
    code,
    message: nonEmptyString(record.message) ?? fallbackMessage,
    action: actionRecord
      ? readActionPayload(actionRecord, actionVariantIds)
      : null,
    actionVariantIds,
    detailVariantIds: readStringList(record.variant_ids),
    estimatedCpuSeconds: readEstimatedCpuSeconds(record, actionRecord),
    engineId: typeof record.engine_id === "string" ? record.engine_id : "",
    gpuError: readGpuError(record),
  };
}

/** Narrow and parse unknown structured preview error detail. */
export function parsePreviewErrorDetail(
  detail: unknown,
  fallbackMessage: string,
): PreviewErrorPayload | null {
  const record = asRecord(detail);
  return record ? parsePreviewErrorRecord(record, fallbackMessage) : null;
}

/**
 * Prefer the real engine `gpu_error` text over the generic failure summary.
 * The engine text is far more useful when a GPU attempt fails.
 */
export function previewErrorReason(
  gpuError: string | null | undefined,
  message: string,
): string {
  return trimmedString(gpuError) ?? message;
}

export interface PreviewFailureShape {
  code: string;
  action?: { type?: string; engine_id?: string } | null;
}

/** Whether a structured failure should send the user to model setup. */
export function needsPreviewEngineSetup(failure: PreviewFailureShape): boolean {
  return (
    failure.action?.type === "repair_runtime" ||
    failure.code === "variant_not_installed" ||
    failure.code === "model_not_installed"
  );
}

/** Statuses that can carry an actionable structured preview failure. */
export function isPreviewFailureStatus(status: number): boolean {
  return status === 409 || status === 422 || status === 503;
}
