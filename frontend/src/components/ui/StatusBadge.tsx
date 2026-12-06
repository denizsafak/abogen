import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Loader2,
  PauseCircle,
  XCircle,
} from "lucide-react";
import { STRINGS } from "../../i18n/strings";
import { cn } from "./primitives";

export type BookStatus =
  | "pending"
  | "running"
  | "paused"
  | "completed"
  | "ready"
  | "failed"
  | "cancelled"
  | string;

/**
 * Accessible status badge displaying color, icon, and human-readable text.
 */
export function StatusBadge({
  status,
  className,
}: {
  status: BookStatus;
  className?: string;
}) {
  const normalized = (status || "pending").toLowerCase();

  if (normalized === "completed" || normalized === "ready") {
    return (
      <span
        className={cn(
          "inline-flex items-center gap-1.5 rounded-full bg-emerald-500/12 px-2.5 py-0.5 text-[11px] font-medium text-emerald-600 dark:text-emerald-400",
          className
        )}
      >
        <CheckCircle2 className="h-3 w-3 shrink-0" />
        <span>{STRINGS.status.ready}</span>
      </span>
    );
  }

  if (normalized === "running") {
    return (
      <span
        className={cn(
          "inline-flex items-center gap-1.5 rounded-full bg-[var(--c-accent-soft)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--c-accent)]",
          className
        )}
      >
        <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
        <span>{STRINGS.status.running}</span>
      </span>
    );
  }

  if (normalized === "paused") {
    return (
      <span
        className={cn(
          "inline-flex items-center gap-1.5 rounded-full bg-amber-500/12 px-2.5 py-0.5 text-[11px] font-medium text-amber-600 dark:text-amber-400",
          className
        )}
      >
        <PauseCircle className="h-3 w-3 shrink-0" />
        <span>{STRINGS.status.paused}</span>
      </span>
    );
  }

  if (normalized === "failed") {
    return (
      <span
        className={cn(
          "inline-flex items-center gap-1.5 rounded-full bg-red-500/12 px-2.5 py-0.5 text-[11px] font-medium text-red-600 dark:text-red-400",
          className
        )}
      >
        <AlertCircle className="h-3 w-3 shrink-0" />
        <span>{STRINGS.status.failed}</span>
      </span>
    );
  }

  if (normalized === "cancelled") {
    return (
      <span
        className={cn(
          "inline-flex items-center gap-1.5 rounded-full bg-[var(--c-elevated)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--c-ink-3)]",
          className
        )}
      >
        <XCircle className="h-3 w-3 shrink-0" />
        <span>{STRINGS.status.cancelled}</span>
      </span>
    );
  }

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full bg-[var(--c-elevated)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--c-ink-2)]",
        className
      )}
    >
      <Clock className="h-3 w-3 shrink-0" />
      <span>{STRINGS.status.pending}</span>
    </span>
  );
}
