/**
 * Shared helpers for turning thrown values into plain display messages.
 */

/**
 * Plain message for a thrown error, falling back when no usable error text
 * exists. Returns the original error message unchanged so callers keep their
 * exact copy.
 */
export function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message.trim()
    ? error.message
    : fallback;
}

/**
 * Like `errorMessage`, but also accepts a non-empty thrown string. Used by
 * surfaces whose query errors can be plain strings.
 */
export function errorMessageOrString(error: unknown, fallback: string): string {
  if (typeof error === "string" && error.trim()) return error;
  return errorMessage(error, fallback);
}
