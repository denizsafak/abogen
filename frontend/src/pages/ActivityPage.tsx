import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  ArrowLeftRight,
  ArrowUpRight,
  AudioLines,
  CloudDownload,
  Copy,
  Cpu,
  Headphones,
  Library,
  Loader2,
  Mic,
  Pause,
  Play,
  RefreshCw,
  Sparkles,
  Trash2,
  Wrench,
  X,
  type LucideIcon,
} from "lucide-react";
import { api, type ActivityItem } from "../api/client";
import {
  Alert,
  Button,
  Card,
  CopyButton,
  EmptyState,
  IconButton,
  LoadingState,
  Modal,
  ModalFooter,
  PageHeader,
  ProgressBar,
  SkeletonRows,
  UnderlineTabs,
  cn,
  useDialog,
} from "../components/ui";
import { copyToClipboard } from "../lib/clipboard";
import { errorMessage } from "../lib/errors";
import { formatBytes, formatDuration, formatRelativeTime } from "../lib/format";
import { MOTION, prefersReducedMotion } from "../lib/motion";
import { invalidateActivity } from "../lib/queryInvalidation";
import { useScrollMemoryKey } from "../lib/scrollMemory";
import { useToast } from "../lib/toast";

/**
 * The one Activity page (left navigation, `/activity`).
 *
 * It renders the backend activity registry, which every long-running task
 * reports to: audiobook conversions, model and variant downloads, runtime
 * installs and repairs, voice cloning, design and preview, imports and scans.
 * The page keeps no progress state of its own; React Query holds the last
 * snapshot and the SSE `activity.changed` event invalidates it.
 *
 * Activity history is metadata only (title, state, progress, sizes, route and
 * log path). Book text and audio never enter this list, and the page never
 * renders them.
 */

type KindFilter = "all" | "books" | "models" | "voices" | "system";
type ActivityActionKey = "dismiss" | "cancel" | "pause" | "resume" | "retry";

const KIND_GROUPS: Record<Exclude<KindFilter, "all">, string[]> = {
  books: ["audiobook", "library_scan"],
  models: ["model_download", "runtime_install", "runtime_repair", "huggingface"],
  voices: ["voice_clone", "voice_design", "voice_preview"],
  system: ["import_export", "system"],
};

const KIND_LABELS: Record<string, string> = {
  audiobook: "Audiobook",
  model_download: "Model download",
  runtime_install: "Runtime install",
  runtime_repair: "Runtime repair",
  huggingface: "Hugging Face",
  voice_clone: "Voice cloning",
  voice_design: "Voice design",
  voice_preview: "Voice preview",
  import_export: "Import or export",
  library_scan: "Library scan",
  system: "System",
};

const FILTER_EMPTY_COPY: Record<
  Exclude<KindFilter, "all">,
  { title: string; description: string }
> = {
  books: {
    title: "No book activity",
    description:
      "Audiobook conversions and library scans appear here. Show all activity to see the rest of the list.",
  },
  models: {
    title: "No model or runtime activity",
    description:
      "Model downloads, runtime installs and repairs appear here. Show all activity to see the rest of the list.",
  },
  voices: {
    title: "No voice activity",
    description:
      "Voice cloning, designs and previews appear here. Show all activity to see the rest of the list.",
  },
  system: {
    title: "No system activity",
    description:
      "Imports, exports and system tasks appear here. Show all activity to see the rest of the list.",
  },
};

const STATE_LABELS: Record<ActivityItem["state"], string> = {
  queued: "Queued",
  running: "Running",
  paused: "Paused",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
  needs_attention: "Needs attention",
};

/** Soft tinted chip tones for the type icon. */
const CHIP_TONES = {
  accent: "bg-[var(--c-accent-soft)] text-[var(--c-accent)]",
  api: "bg-[var(--c-api-soft)] text-[var(--c-api)]",
  local: "bg-[var(--c-local-soft)] text-[var(--c-local)]",
  clone: "bg-[var(--c-cap-clone-soft)] text-[var(--c-cap-clone)]",
  design: "bg-[var(--c-cap-design-soft)] text-[var(--c-cap-design)]",
  blend: "bg-[var(--c-cap-blend-soft)] text-[var(--c-cap-blend)]",
  warning: "bg-[var(--c-warning-soft)] text-[var(--c-warning)]",
  success: "bg-[var(--c-success-soft)] text-[var(--c-success)]",
  danger: "bg-[var(--c-danger-soft)] text-[var(--c-danger)]",
  neutral: "bg-[var(--c-surface)] text-[var(--c-ink-3)]",
} as const;

/**
 * Icon and soft chip tone for one activity kind. Remote downloads stay
 * API blue; local engine, runtime and voice work uses the local token.
 */
function kindVisual(kind: string): { icon: LucideIcon; chip: string } {
  switch (kind) {
    case "audiobook":
      return { icon: Headphones, chip: CHIP_TONES.accent };
    case "model_download":
    case "huggingface":
      return { icon: CloudDownload, chip: CHIP_TONES.api };
    case "runtime_install":
    case "runtime_repair":
      return { icon: Wrench, chip: CHIP_TONES.local };
    case "voice_clone":
      return { icon: Mic, chip: CHIP_TONES.local };
    case "voice_design":
      return { icon: Sparkles, chip: CHIP_TONES.local };
    case "voice_preview":
      return { icon: AudioLines, chip: CHIP_TONES.local };
    case "library_scan":
      return { icon: Library, chip: CHIP_TONES.blend };
    case "import_export":
      return { icon: ArrowLeftRight, chip: CHIP_TONES.blend };
    default:
      return { icon: Cpu, chip: CHIP_TONES.neutral };
  }
}

function kindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? "System";
}

function stateLabel(state: ActivityItem["state"]): string {
  return STATE_LABELS[state] ?? state.replace("_", " ");
}

function stateDotClass(state: ActivityItem["state"]): string {
  if (state === "running") return "bg-[var(--c-accent)] animate-pulse";
  if (state === "completed") return "bg-[var(--c-success)]";
  if (state === "failed") return "bg-[var(--c-danger)]";
  if (state === "needs_attention" || state === "paused") return "bg-[var(--c-warning)]";
  return "bg-[var(--c-ink-3)]";
}

/** Plain-words cause for a failed or needs-attention item. */
function failureCause(item: ActivityItem): string {
  const error = item.error.trim();
  if (error) return error;
  const subtitle = item.subtitle.trim();
  if (subtitle) return subtitle;
  if (item.state === "needs_attention") {
    return "This task needs a decision or missing file before it can continue.";
  }
  return "The task stopped before it finished. No error text was recorded.";
}

function isHistoryItem(item: ActivityItem): boolean {
  return (
    item.state === "completed" ||
    item.state === "cancelled" ||
    item.state === "failed" ||
    item.state === "needs_attention"
  );
}

/** Shared clock for relative timestamps so cards never show stale ages. */
function useNow(intervalMs = 30_000): number {
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), intervalMs);
    return () => window.clearInterval(timer);
  }, [intervalMs]);
  return nowMs;
}

function copyText(item: ActivityItem): string {
  return [
    item.title,
    stateLabel(item.state),
    item.subtitle,
    item.error && item.error !== item.subtitle ? item.error : "",
    item.result_summary && item.result_summary !== item.subtitle
      ? item.result_summary
      : "",
    item.log_path ? `Log: ${item.log_path}` : "",
  ]
    .filter(Boolean)
    .join("\n");
}

function ActivityGroup({
  title,
  count,
  children,
}: {
  title: string;
  count: number;
  children: ReactNode;
}) {
  if (count === 0) return null;
  return (
    <section className="space-y-2">
      <div className="flex items-baseline gap-2">
        <h2 className="text-[10.5px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
          {title}
        </h2>
        <span className="text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
          {count}
        </span>
      </div>
      <div className="flex flex-col gap-2.5">{children}</div>
    </section>
  );
}

function ActivityCard({
  item,
  nowMs,
  busyAction,
  onDismiss,
  onCancel,
  onPause,
  onResume,
  onRetry,
  onOpen,
  onDetails,
}: {
  item: ActivityItem;
  nowMs: number;
  busyAction: ActivityActionKey | null;
  onDismiss: () => void;
  onCancel: () => void;
  onPause: () => void;
  onResume: () => void;
  onRetry: () => void;
  onOpen: () => void;
  onDetails: () => void;
}) {
  const { icon: KindIcon, chip } = kindVisual(item.kind);
  const chipTone = item.state === "failed" ? CHIP_TONES.danger : chip;
  const attention = item.state === "failed" || item.state === "needs_attention";
  const retryable = !item.active && item.actions.includes("retry");
  const canPause = item.kind === "audiobook" && item.state === "running";
  const canResume = item.kind === "audiobook" && item.state === "paused";
  const busy = busyAction !== null;

  const stampSeconds = item.active
    ? item.started_at || item.updated_at
    : item.finished_at ?? item.updated_at;
  const stampMs = stampSeconds > 0 ? stampSeconds * 1000 : nowMs;
  const fullTimestamp = new Date(stampMs).toLocaleString();

  const percent =
    item.progress === null ? null : Math.round(Math.max(0, Math.min(1, item.progress)) * 100);
  const speed =
    item.speed_bps !== null && item.speed_bps > 0
      ? `${formatBytes(item.speed_bps)}/s`
      : null;
  const eta =
    item.eta_seconds !== null && item.eta_seconds > 0
      ? `${formatDuration(item.eta_seconds)} left`
      : null;

  const openLabel =
    item.route === "/models"
      ? "Open Models"
      : item.route === "/voices"
        ? "Open Voices"
        : item.route === "/library"
          ? "Open Library"
          : "Open";

  return (
    <Card
      aria-busy={busy || undefined}
      className={cn(
        "relative p-4",
        item.state === "failed" &&
          "border-[color-mix(in_srgb,var(--c-danger)_24%,var(--c-border))] bg-[color-mix(in_srgb,var(--c-danger)_6%,var(--c-surface))]",
      )}
    >
      <div className="absolute right-2 top-2 flex items-center gap-0.5">
        <CopyButton
          text={copyText(item)}
          label={`Copy ${item.title} message`}
          title="Copy message"
          className="h-7 w-7 min-h-11 min-w-11 text-[var(--c-ink-3)] sm:min-h-0 sm:min-w-0"
        />
        <IconButton
          type="button"
          aria-label={`Dismiss ${item.title}`}
          title="Dismiss"
          disabled={busy}
          aria-busy={busyAction === "dismiss" || undefined}
          onClick={onDismiss}
          className="h-7 w-7 min-h-11 min-w-11 text-[var(--c-ink-3)] sm:min-h-0 sm:min-w-0"
        >
          {busyAction === "dismiss" ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
          ) : (
            <X className="h-3.5 w-3.5" />
          )}
        </IconButton>
      </div>

      <div className="flex items-start gap-3">
        <span
          aria-hidden="true"
          className={cn(
            "flex h-9 w-9 shrink-0 items-center justify-center rounded-md",
            chipTone,
          )}
        >
          <KindIcon className="h-4 w-4" />
        </span>

        <div className="min-w-0 flex-1">
          <div className="pr-24 sm:pr-14">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <h3
                className="min-w-0 truncate text-[13px] font-medium text-[var(--c-ink)]"
                title={item.title}
              >
                {item.title}
              </h3>
              <span className="inline-flex shrink-0 items-center gap-1.5 text-[11px] font-medium text-[var(--c-ink-2)]">
                <span
                  aria-hidden="true"
                  className={cn("h-1.5 w-1.5 rounded-full", stateDotClass(item.state))}
                />
                {stateLabel(item.state)}
              </span>
            </div>

            <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[var(--c-ink-3)]">
              <span>{kindLabel(item.kind)}</span>
              <span aria-hidden="true">·</span>
              <time
                dateTime={new Date(stampMs).toISOString()}
                title={fullTimestamp}
                className="tabular-nums"
              >
                {formatRelativeTime(stampMs, nowMs)}
              </time>
            </div>
          </div>

          {item.subtitle && item.subtitle !== item.error && (
            <p className="mt-1.5 break-words text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
              {item.subtitle}
            </p>
          )}

          {item.active && (
            <div className="mt-2 space-y-1.5">
              {percent !== null && (
                <ProgressBar
                  value={item.progress ?? 0}
                  accent
                  label={`${item.title} progress`}
                  className="h-1"
                />
              )}
              <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] tabular-nums text-[var(--c-ink-3)]">
                {percent !== null && (
                  <span className="font-medium text-[var(--c-ink-2)]">{percent}%</span>
                )}
                {speed && (
                  <>
                    <span aria-hidden="true">·</span>
                    <span>{speed}</span>
                  </>
                )}
                {eta && (
                  <>
                    <span aria-hidden="true">·</span>
                    <span>{eta}</span>
                  </>
                )}
                {item.state === "queued" && <span>Waiting to start</span>}
                {item.state === "paused" && <span>Paused, progress is kept</span>}
              </div>
            </div>
          )}

          {attention && (
            <p className="mt-1.5 whitespace-pre-wrap break-words text-[12px] text-[var(--c-ink-2)]">
              {failureCause(item)}
            </p>
          )}

          <div className="mt-2.5 flex flex-wrap items-center gap-1">
            {item.active && item.state !== "paused" && (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                aria-busy={busyAction === "cancel" || undefined}
                onClick={onCancel}
                className="min-h-11 text-[var(--c-danger)] hover:text-[var(--c-danger)] sm:min-h-0"
              >
                {busyAction === "cancel" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <X className="h-3.5 w-3.5" />
                )}
                Cancel
              </Button>
            )}
            {canPause && (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                aria-busy={busyAction === "pause" || undefined}
                onClick={onPause}
                className="min-h-11 sm:min-h-0"
              >
                {busyAction === "pause" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <Pause className="h-3.5 w-3.5" />
                )}
                Pause
              </Button>
            )}
            {canResume && (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                aria-busy={busyAction === "resume" || undefined}
                onClick={onResume}
                className="min-h-11 sm:min-h-0"
              >
                {busyAction === "resume" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <Play className="h-3.5 w-3.5" />
                )}
                Resume
              </Button>
            )}
            {retryable && (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                aria-busy={busyAction === "retry" || undefined}
                onClick={onRetry}
                className="min-h-11 sm:min-h-0"
              >
                {busyAction === "retry" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <RefreshCw className="h-3.5 w-3.5" />
                )}
                Retry
              </Button>
            )}
            {item.route && (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={onOpen}
                className="min-h-11 sm:min-h-0"
              >
                <ArrowUpRight className="h-3.5 w-3.5" />
                {openLabel}
              </Button>
            )}
            {(item.error || item.log_path) && (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={onDetails}
                className="min-h-11 sm:min-h-0"
              >
                Details
              </Button>
            )}
          </div>
        </div>
      </div>
    </Card>
  );
}

export function ActivityPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const { confirm } = useDialog();
  const [filter, setFilter] = useState<KindFilter>("all");
  useScrollMemoryKey(`activity:${filter}`);
  const [detailsId, setDetailsId] = useState<string | null>(null);
  const [exiting, setExiting] = useState<Record<string, number>>({});
  const [busyActions, setBusyActions] = useState<Record<string, ActivityActionKey>>({});
  const [clearing, setClearing] = useState(false);
  const [copyingLog, setCopyingLog] = useState(false);
  const rowRefs = useRef(new Map<string, HTMLDivElement>());
  const busyRef = useRef(new Set<string>());
  const nowMs = useNow();

  const {
    data,
    isLoading: activityLoading,
    isError: activityError,
    isFetching: activityFetching,
    error: activityErrorDetail,
    refetch: refetchActivity,
  } = useQuery({
    queryKey: ["activity", "page"],
    queryFn: () => api.getActivity({ limit: 150 }),
    staleTime: 2_000,
  });

  const {
    data: logData,
    isLoading: logLoading,
    isError: logError,
    isFetching: logFetching,
    error: logErrorDetail,
    refetch: refetchLog,
  } = useQuery({
    queryKey: ["activity", "log", detailsId],
    queryFn: () => api.getActivityLog(detailsId as string),
    enabled: Boolean(detailsId),
  });

  const items = useMemo(() => data?.items ?? [], [data]);

  const refresh = async () => {
    await Promise.all([
      invalidateActivity(queryClient),
      queryClient.invalidateQueries({ queryKey: ["models-catalog"] }),
    ]);
  };

  const refreshQuietly = async () => {
    try {
      await refresh();
    } catch {
      // The activity query exposes its own error state when a refresh fails.
    }
  };

  const filtered = useMemo(() => {
    if (filter === "all") return items;
    const kinds = KIND_GROUPS[filter];
    return items.filter((item) => kinds.includes(item.kind));
  }, [items, filter]);

  const grouped = useMemo(() => {
    const running = filtered.filter((item) => item.state === "running");
    const queued = filtered.filter((item) => item.state === "queued");
    const paused = filtered.filter((item) => item.state === "paused");
    const history = filtered
      .filter(isHistoryItem)
      .sort((a, b) => {
        const aStamp = a.finished_at ?? a.updated_at;
        const bStamp = b.finished_at ?? b.updated_at;
        return bStamp - aStamp;
      })
      .slice(0, 40);
    return {
      active: [...running, ...queued, ...paused],
      history,
    };
  }, [filtered]);

  const detailsItem = useMemo(
    () => items.find((item) => item.id === detailsId) ?? null,
    [items, detailsId],
  );

  const clearedCount = useMemo(
    () => items.filter(isHistoryItem).length,
    [items],
  );

  const counts = useMemo(
    () => ({
      all: items.length,
      books: items.filter((item) => KIND_GROUPS.books.includes(item.kind)).length,
      models: items.filter((item) => KIND_GROUPS.models.includes(item.kind)).length,
      voices: items.filter((item) => KIND_GROUPS.voices.includes(item.kind)).length,
      system: items.filter((item) => KIND_GROUPS.system.includes(item.kind)).length,
    }),
    [items],
  );

  const withItemBusy = async (
    item: ActivityItem,
    actionKey: ActivityActionKey,
    task: () => Promise<void>,
  ) => {
    if (busyRef.current.has(item.id)) return;
    busyRef.current.add(item.id);
    setBusyActions((prev) => ({ ...prev, [item.id]: actionKey }));
    try {
      await task();
    } finally {
      busyRef.current.delete(item.id);
      setBusyActions((prev) => {
        const next = { ...prev };
        delete next[item.id];
        return next;
      });
    }
  };

  const runItemAction = async (
    item: ActivityItem,
    actionKey: ActivityActionKey,
    action: () => Promise<unknown>,
    successMessage?: string,
    failureMessage = "The activity action failed.",
  ) => {
    await withItemBusy(item, actionKey, async () => {
      try {
        await action();
        if (successMessage) success(successMessage);
      } catch (err) {
        toastError(errorMessage(err, failureMessage));
      } finally {
        // Always reconcile with the registry, even when the action threw, so
        // the list cannot keep showing stale entries.
        await refreshQuietly();
      }
    });
  };

  const retryActivity = async () => {
    try {
      await refetchActivity();
    } catch (err) {
      toastError(errorMessage(err, "Could not refresh activity."));
    }
  };

  const retryLog = async () => {
    try {
      await refetchLog();
    } catch (err) {
      toastError(errorMessage(err, "Could not read the activity log."));
    }
  };

  const handleCancel = async (item: ActivityItem) => {
    await withItemBusy(item, "cancel", async () => {
      let shouldRefresh = false;
      try {
        if (item.state === "running") {
          const confirmed = await confirm({
            title: "Cancel this task?",
            description: `Cancel "${item.title}"? Current work will stop.`,
            confirmLabel: "Cancel task",
            cancelLabel: "Keep running",
            destructive: true,
          });
          if (!confirmed) return;
        }
        shouldRefresh = true;
        await api.cancelActivity(item.id);
        const jobId =
          item.kind === "audiobook" && item.metadata?.job_id
            ? String(item.metadata.job_id)
            : "";
        if (jobId) {
          queryClient.setQueryData(
            ["reader-manifest", jobId],
            (prev: Record<string, unknown> | undefined) =>
              prev ? { ...prev, status: "cancelled", is_live: false } : prev,
          );
          window.dispatchEvent(
            new CustomEvent("abogen:job-status", {
              detail: { job_id: jobId, status: "cancelled" },
            }),
          );
          void queryClient.invalidateQueries({ queryKey: ["jobs"] });
          void queryClient.invalidateQueries({ queryKey: ["job", jobId] });
          void queryClient.invalidateQueries({ queryKey: ["reader-manifest", jobId] });
        }
        success(`Cancelled "${item.title}".`);
      } catch (err) {
        toastError(errorMessage(err, "Could not cancel this task."));
      } finally {
        if (shouldRefresh) await refreshQuietly();
      }
    });
  };

  /**
   * Fade and collapse the card (measured height, reduced-motion aware), then
   * remove the item from the registry so the list cannot flicker back.
   */
  const dismissWithExit = async (item: ActivityItem) => {
    const node = rowRefs.current.get(item.id);
    const height = node ? Math.round(node.getBoundingClientRect().height) : 0;
    setExiting((prev) => ({ ...prev, [item.id]: height }));
    const delay = prefersReducedMotion() ? 0 : MOTION.normal;
    await new Promise<void>((resolve) => window.setTimeout(resolve, delay));
    try {
      await api.dismissActivity(item.id);
      await refreshQuietly();
    } finally {
      setExiting((prev) => {
        const next = { ...prev };
        delete next[item.id];
        return next;
      });
    }
  };

  /**
   * Dismiss one item. Finished items go at once; running, queued and paused
   * items ask first, then cancel the task and dismiss it.
   */
  const handleDismiss = async (item: ActivityItem) => {
    await withItemBusy(item, "dismiss", async () => {
      try {
        if (!item.active) {
          await dismissWithExit(item);
          return;
        }
        const confirmed = await confirm({
          title: "Cancel and dismiss task?",
          description:
            "This task is still running. Cancelling it will stop the operation and remove it from the list.",
          confirmLabel: "Cancel & dismiss",
          destructive: true,
        });
        if (!confirmed) return;
        try {
          await api.cancelActivity(item.id);
        } catch (err) {
          toastError(
            errorMessage(err, "Could not cancel this task."),
          );
          return;
        }
        await dismissWithExit(item);
      } catch (err) {
        toastError(errorMessage(err, "Could not dismiss this task."));
      }
    });
  };

  const handleClearHistory = async () => {
    if (clearing || clearedCount === 0) return;
    try {
      const confirmed = await confirm({
        title: "Clear history?",
        description:
          "Finished and failed activity items, including completed job records, are cleared from history. Running, queued and paused tasks stay.",
        confirmLabel: "Clear history",
        destructive: true,
      });
      if (!confirmed) return;
      setClearing(true);
      const [activityResult] = await Promise.allSettled([
        api.clearActivity(),
        api.clearFinishedJobs(),
      ]);
      await refreshQuietly();
      // A jobs-side error must never block clearing activity cards.
      if (activityResult.status === "rejected") {
        throw activityResult.reason;
      }
      success("Cleared activity.");
    } catch (err) {
      toastError(errorMessage(err, "Could not clear activity history."));
    } finally {
      setClearing(false);
    }
  };

  const handleCopyLogPath = async () => {
    const logPath = detailsItem?.log_path;
    if (!logPath || copyingLog) return;
    setCopyingLog(true);
    try {
      const copied = await copyToClipboard(logPath);
      if (copied) success("Log path copied.");
      else toastError("Could not copy the log path.");
    } catch (err) {
      toastError(errorMessage(err, "Could not copy the log path."));
    } finally {
      setCopyingLog(false);
    }
  };

  const renderCard = (item: ActivityItem) => {
    const exitHeight = exiting[item.id];
    const isExiting = exitHeight !== undefined;
    return (
      <div
        key={item.id}
        ref={(node) => {
          if (node) rowRefs.current.set(item.id, node);
          else rowRefs.current.delete(item.id);
        }}
        className={cn(
          isExiting
            ? "animate-activity-card-out pointer-events-none"
            : "animate-activity-card-in",
        )}
        style={
          isExiting
            ? ({ "--activity-card-height": `${exitHeight}px` } as CSSProperties)
            : undefined
        }
        aria-hidden={isExiting || undefined}
      >
        <ActivityCard
          item={item}
          nowMs={nowMs}
          busyAction={busyActions[item.id] ?? null}
          onDismiss={() => void handleDismiss(item)}
          onCancel={() => void handleCancel(item)}
          onPause={() =>
            void runItemAction(
              item,
              "pause",
              () => api.pauseActivity(item.id),
              `Paused "${item.title}".`,
              "Could not pause this task.",
            )
          }
          onResume={() =>
            void runItemAction(
              item,
              "resume",
              () => api.resumeActivity(item.id),
              `Resumed "${item.title}".`,
              "Could not resume this task.",
            )
          }
          onRetry={() =>
            void runItemAction(
              item,
              "retry",
              () => api.retryActivity(item.id),
              `Retrying "${item.title}".`,
              "This item cannot be retried.",
            )
          }
          onOpen={() => {
            if (item.route) navigate(item.route);
          }}
          onDetails={() => setDetailsId(item.id)}
        />
      </div>
    );
  };

  const hasAny = items.length > 0;
  const emptyCopy = hasAny
    ? filter === "all"
      ? {
          title: "No activity matches this view",
          description: "Show all activity to see the rest of the list.",
        }
      : FILTER_EMPTY_COPY[filter]
    : {
        title: "No activity yet",
        description:
          "Audiobook conversions, model downloads, runtime setup and voice previews appear here while they run and after they finish.",
      };

  return (
    <div className="mx-auto max-w-4xl space-y-5 animate-fade-up">
      <PageHeader
        title="Activity"
        subtitle="Book generation, model setup, voice work and background tasks in one place."
        actions={
          <Button
            size="sm"
            variant="secondary"
            disabled={clearing || clearedCount === 0}
            aria-busy={clearing || undefined}
            title="Clear finished and failed activity and completed job records"
            className="min-h-11 sm:min-h-0"
            onClick={() => void handleClearHistory()}
          >
            {clearing ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {clearing ? "Clearing..." : "Clear history"}
          </Button>
        }
      />

      <UnderlineTabs
        ariaLabel="Activity kinds"
        value={filter}
        onChange={(value) => setFilter(value as KindFilter)}
        options={[
          {
            value: "all",
            label: `All (${counts.all})`,
            icon: <Activity className="h-3.5 w-3.5" aria-hidden="true" />,
          },
          {
            value: "books",
            label: `Books (${counts.books})`,
            icon: <Headphones className="h-3.5 w-3.5" aria-hidden="true" />,
          },
          {
            value: "models",
            label: `Models (${counts.models})`,
            icon: <Cpu className="h-3.5 w-3.5" aria-hidden="true" />,
          },
          {
            value: "voices",
            label: `Voices (${counts.voices})`,
            icon: <Mic className="h-3.5 w-3.5" aria-hidden="true" />,
          },
          {
            value: "system",
            label: `System (${counts.system})`,
            icon: <Wrench className="h-3.5 w-3.5" aria-hidden="true" />,
          },
        ]}
      />

      {activityLoading ? (
        <Card>
          <SkeletonRows rows={5} label="Loading activity..." />
        </Card>
      ) : activityError ? (
        <Alert
          tone="danger"
          title="Could not load activity"
          action={
            <Button
              size="sm"
              variant="secondary"
              disabled={activityFetching}
              onClick={() => void retryActivity()}
              className="min-h-11 sm:min-h-0"
            >
              <RefreshCw
                className={cn("h-3.5 w-3.5", activityFetching && "animate-spin")}
                aria-hidden="true"
              />
              {activityFetching ? "Retrying..." : "Try again"}
            </Button>
          }
        >
          {errorMessage(
            activityErrorDetail,
            "The activity list could not be loaded. Check the server and try again.",
          )}
        </Alert>
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={<Activity className="h-5 w-5" />}
          title={emptyCopy.title}
          description={emptyCopy.description}
          action={
            hasAny && filter !== "all" ? (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => setFilter("all")}
                className="min-h-11 sm:min-h-0"
              >
                Show all activity
              </Button>
            ) : undefined
          }
          framed
        />
      ) : (
        <div className="space-y-6">
          <ActivityGroup title="Running" count={grouped.active.length}>
            {grouped.active.map(renderCard)}
          </ActivityGroup>
          <ActivityGroup title="Earlier" count={grouped.history.length}>
            {grouped.history.map(renderCard)}
          </ActivityGroup>
        </div>
      )}

      <Modal
        open={detailsItem !== null}
        onClose={() => setDetailsId(null)}
        title={detailsItem?.title || "Activity details"}
        subtitle={
          detailsItem
            ? `${kindLabel(detailsItem.kind)} · ${stateLabel(detailsItem.state)}`
            : undefined
        }
        maxWidth="max-w-lg"
        footer={
          <ModalFooter>
            {detailsItem?.log_path && (
              <Button
                variant="ghost"
                size="sm"
                disabled={copyingLog}
                aria-busy={copyingLog || undefined}
                title="Copy log path"
                onClick={() => void handleCopyLogPath()}
                className="min-h-11 sm:min-h-0"
              >
                {copyingLog ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                ) : (
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                Copy log path
              </Button>
            )}
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setDetailsId(null)}
              className="min-h-11 sm:min-h-0"
            >
              Close
            </Button>
          </ModalFooter>
        }
      >
        {detailsItem && (
          <div className="space-y-3 text-[12px] leading-relaxed">
            {detailsItem.subtitle && (
              <p className="text-[var(--c-ink-2)]">{detailsItem.subtitle}</p>
            )}
            {detailsItem.error && (
              <p className="whitespace-pre-wrap break-words rounded-md bg-[var(--c-danger-soft)] px-3 py-2 text-[var(--c-danger)]">
                {detailsItem.error}
              </p>
            )}
            {detailsItem.log_path && (
              <div className="space-y-1">
                <div className="text-[10.5px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                  Log
                </div>
                <div className="break-all font-mono text-[11px] text-[var(--c-ink-3)]">
                  {detailsItem.log_path}
                </div>
                {logLoading ? (
                  <LoadingState
                    label="Reading log..."
                    className="justify-start py-2.5 text-[11px]"
                  />
                ) : logError ? (
                  <Alert
                    tone="danger"
                    title="Could not read the log"
                    action={
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={logFetching}
                        onClick={() => void retryLog()}
                        className="min-h-11 sm:min-h-0"
                      >
                        {logFetching ? "Retrying..." : "Retry"}
                      </Button>
                    }
                  >
                    {errorMessage(
                      logErrorDetail,
                      "The log file could not be loaded. Try again.",
                    )}
                  </Alert>
                ) : logFetching ? (
                  <LoadingState
                    label="Refreshing log..."
                    className="justify-start py-2.5 text-[11px]"
                  />
                ) : logData?.log ? (
                  <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-md bg-[var(--c-surface)] p-3 font-mono text-[10.5px] leading-relaxed text-[var(--c-ink-2)]">
                    {logData.log}
                  </pre>
                ) : (
                  <p className="text-[11px] text-[var(--c-ink-3)]">
                    The log file is empty or was not found.
                  </p>
                )}
              </div>
            )}
            {!detailsItem.error && !detailsItem.log_path && (
              <p className="text-[var(--c-ink-3)]">No extra details were recorded.</p>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}
