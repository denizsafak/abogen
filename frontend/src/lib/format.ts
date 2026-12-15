/**
 * Canonical display formatters shared by pages and components.
 *
 * These match the formats already used across the app so callers can migrate
 * off one-off copies without changing visible output.
 */

/**
 * Compact byte label used for model storage and GPU memory readouts
 * (for example `512 MB`, `1.4 GB`, `12 GB`).
 */
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 MB";
  if (bytes >= 1024 ** 3) {
    const value = bytes / 1024 ** 3;
    return `${value.toFixed(value >= 10 ? 0 : 1)} GB`;
  }
  return `${Math.max(1, Math.round(bytes / 1024 ** 2))} MB`;
}

/**
 * File size label for uploaded reference clips (KB below one megabyte,
 * otherwise MB with one decimal).
 */
export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 KB";
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/**
 * Human duration label matching the book detail readout:
 * `--` when unset, `45s`, `3m 10s`, or `2h 5m`.
 */
export function formatDuration(seconds?: number | null): string {
  if (!seconds || seconds <= 0) return "--";
  const s = Math.round(seconds);
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  if (hrs > 0) return `${hrs}h ${mins}m`;
  if (mins > 0) return `${mins}m ${secs}s`;
  return `${secs}s`;
}

/** Clock label matching the player and book detail readouts (`m:ss` or `h:mm:ss`). */
export function formatClockTime(seconds: number): string {
  const safeSeconds = Number.isFinite(seconds) ? seconds : 0;
  const s = Math.max(0, Math.floor(safeSeconds));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  if (hrs > 0) {
    return `${hrs}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

/** Short relative timestamp (`just now`, `2m ago`, `1h ago`, `3d ago`). */
export function formatRelativeTime(timestampMs: number, nowMs = Date.now()): string {
  const seconds = Math.max(0, Math.round((nowMs - timestampMs) / 1000));
  if (seconds < 45) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${Math.max(1, minutes)}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}d ago`;
  return new Date(timestampMs).toLocaleDateString();
}

/**
 * Short month/day date for Unix timestamps in seconds (for example `Dec 15`).
 * Empty input returns an empty string.
 */
export function formatShortDate(ts?: number | null): string {
  if (!ts) return "";
  const date = new Date(ts * 1000);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export interface ModelMemoryFields {
  memory_bytes?: number;
  measured_bytes?: number;
  estimated_bytes?: number;
}

/** Fall back through reported, measured and estimated model memory. */
export function modelMemoryBytes(model: ModelMemoryFields): number {
  return model.memory_bytes || model.measured_bytes || model.estimated_bytes || 0;
}

/** Clamp a usage ratio to [0, 1] so progress bars never overflow. */
export function usageRatio(used: number, total: number): number {
  if (!Number.isFinite(used) || !Number.isFinite(total) || total <= 0) return 0;
  return Math.max(0, Math.min(1, used / total));
}
