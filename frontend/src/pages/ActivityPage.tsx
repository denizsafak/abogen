import {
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
  AlertTriangle,
  ArrowLeftRight,
  ArrowUpRight,
  AudioLines,
  CloudDownload,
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
  Button,
  Card,
  CopyButton,
  EmptyState,
  IconButton,
  Modal,
  ModalFooter,
  PageHeader,
  ProgressBar,
  UnderlineTabs,
  cn,
  useDialog,
} from "../components/ui";
import { MOTION, prefersReducedMotion } from "../lib/motion";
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
  neutral: "bg-[var(--c-elevated)] text-[var(--c-ink-3)]",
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

function formatBytes(bytes: number): string {
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = Math.max(0, bytes);
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const digits = unit === 0 || value >= 100 ? 0 : 1;
  return `${value.toFixed(digits)} ${units[unit]}`;
}

/** Remaining time in plain words, for example `1m 20s left`. */
function formatEta(seconds: number): string {
  const total = Math.max(0, Math.round(seconds));
  if (total < 60) return `${total}s left`;
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  if (minutes < 60) return rest > 0 ? `${minutes}m ${rest}s left` : `${minutes}m left`;
  const hours = Math.floor(minutes / 60);
  const restMinutes = minutes % 60;
  return restMinutes > 0 ? `${hours}h ${restMinutes}m left` : `${hours}h left`;
}

/** Short relative timestamp (`just now`, `2m ago`, `1h ago`). */
function formatRelative(timestampMs: number, nowMs = Date.now()): string {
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
  onDismiss,
  onCancel,
  onPause,
  onResume,
  onRetry,
  onOpen,
  onDetails,
}: {
  item: ActivityItem;
  onDismiss: () => void;
  onCancel: () => void;
  onPause: () => void;
  onResume: () => void;
  onRetry: () => void;
  onOpen: () => void;
  onDetails: () => void;
}) {
  const { icon: KindIcon, chip } = kindVisual(item.kind);
  const attention = item.state === "failed" || item.state === "needs_attention";
  const retryable = !item.active && item.actions.includes("retry");
  const canPause = item.kind === "audiobook" && item.state === "running";
  const canResume = item.kind === "audiobook" && item.state === "paused";

  const stampSeconds = item.active
    ? item.started_at || item.updated_at
    : item.finished_at ?? item.updated_at;
  const stampMs = stampSeconds > 0 ? stampSeconds * 1000 : Date.now();
  const fullTimestamp = new Date(stampMs).toLocaleString();

  const percent =
    item.progress === null ? null : Math.round(Math.max(0, Math.min(1, item.progress)) * 100);
  const speed =
    item.speed_bps !== null && item.speed_bps > 0
      ? `${formatBytes(item.speed_bps)}/s`
      : null;
  const eta =
    item.eta_seconds !== null && item.eta_seconds > 0
      ? formatEta(item.eta_seconds)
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
    <Card className="relative p-4">
      <IconButton
        type="button"
        aria-label={`Dismiss ${item.title}`}
        title="Dismiss"
        onClick={onDismiss}
        className="absolute right-2 top-2 h-7 w-7 text-[var(--c-ink-3)]"
      >
        <X className="h-3.5 w-3.5" />
      </IconButton>

      <div className="flex items-start gap-3">
        <span
          aria-hidden="true"
          className={cn(
            "flex h-9 w-9 shrink-0 items-center justify-center rounded-md",
            chip,
          )}
        >
          <KindIcon className="h-4 w-4" />
        </span>

        <div className="min-w-0 flex-1 pr-7">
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
              {formatRelative(stampMs)}
            </time>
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
            <div className="mt-2 rounded-md border border-[var(--c-border)] bg-[var(--c-danger-soft)] px-3 py-2">
              <div className="flex items-center gap-1.5 text-[11px] font-medium text-[var(--c-danger)]">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                {item.state === "needs_attention" ? "Needs your input" : "Could not finish"}
              </div>
              <p className="mt-1 whitespace-pre-wrap break-words text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
                {failureCause(item)}
              </p>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {retryable && (
                  <Button size="sm" variant="secondary" onClick={onRetry}>
                    <RefreshCw className="h-3.5 w-3.5" />
                    Retry
                  </Button>
                )}
                {item.route && (
                  <Button size="sm" variant="ghost" onClick={onOpen}>
                    <ArrowUpRight className="h-3.5 w-3.5" />
                    {openLabel}
                  </Button>
                )}
                <Button size="sm" variant="ghost" onClick={onDetails}>
                  Details
                </Button>
              </div>
            </div>
          )}

          <div className="mt-2.5 flex flex-wrap items-center gap-1">
            {item.active && item.state !== "paused" && (
              <Button
                size="sm"
                variant="ghost"
                onClick={onCancel}
                className="text-[var(--c-danger)] hover:text-[var(--c-danger)]"
              >
                <X className="h-3.5 w-3.5" />
                Cancel
              </Button>
            )}
            {canPause && (
              <Button size="sm" variant="ghost" onClick={onPause}>
                <Pause className="h-3.5 w-3.5" />
                Pause
              </Button>
            )}
            {canResume && (
              <Button size="sm" variant="ghost" onClick={onResume}>
                <Play className="h-3.5 w-3.5" />
                Resume
              </Button>
            )}
            {retryable && !attention && (
              <Button size="sm" variant="ghost" onClick={onRetry}>
                <RefreshCw className="h-3.5 w-3.5" />
                Retry
              </Button>
            )}
            {item.route && !attention && (
              <Button size="sm" variant="ghost" onClick={onOpen}>
                <ArrowUpRight className="h-3.5 w-3.5" />
                Open
              </Button>
            )}
            {(item.error || item.log_path) && !attention && (
              <Button size="sm" variant="ghost" onClick={onDetails}>
                Details
              </Button>
            )}
            <CopyButton
              text={copyText(item)}
              label={`Copy ${item.title} message`}
              title="Copy message"
            />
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
  const [detailsId, setDetailsId] = useState<string | null>(null);
  const [exiting, setExiting] = useState<Record<string, number>>({});
  const rowRefs = useRef(new Map<string, HTMLDivElement>());
  const dismissing = useRef(new Set<string>());

  const { data } = useQuery({
    queryKey: ["activity", "page"],
    queryFn: () => api.getActivity({ limit: 150 }),
    staleTime: 2_000,
  });

  const { data: logData, isFetching: logFetching } = useQuery({
    queryKey: ["activity", "log", detailsId],
    queryFn: () => api.getActivityLog(detailsId as string),
    enabled: Boolean(detailsId),
  });

  const items = useMemo(() => data?.items ?? [], [data]);
  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ["activity"] });
    await queryClient.invalidateQueries({ queryKey: ["activity-summary"] });
    await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    await queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
  };

  const filtered = useMemo(() => {
    if (filter === "all") return items;
    const kinds = KIND_GROUPS[filter];
    return items.filter((item) => kinds.includes(item.kind));
  }, [items, filter]);

  const running = filtered.filter((item) => item.state === "running");
  const queued = filtered.filter((item) => item.state === "queued");
  const paused = filtered.filter((item) => item.state === "paused");
  const attention = filtered.filter(
    (item) => item.state === "failed" || item.state === "needs_attention",
  );
  const history = filtered
    .filter((item) => item.state === "completed" || item.state === "cancelled")
    .slice(0, 40);

  const detailsItem = items.find((item) => item.id === detailsId) ?? null;
  const finishedCount = items.filter(
    (item) => item.state === "completed" || item.state === "cancelled",
  ).length;

  const counts = {
    all: items.length,
    books: items.filter((item) => KIND_GROUPS.books.includes(item.kind)).length,
    models: items.filter((item) => KIND_GROUPS.models.includes(item.kind)).length,
    voices: items.filter((item) => KIND_GROUPS.voices.includes(item.kind)).length,
    system: items.filter((item) => KIND_GROUPS.system.includes(item.kind)).length,
  };

  const act = async (
    action: () => Promise<unknown>,
    successMessage?: string,
    failureMessage = "The activity action failed.",
  ) => {
    try {
      await action();
      if (successMessage) success(successMessage);
      await refresh();
    } catch (err) {
      toastError(err instanceof Error ? err.message : failureMessage);
    }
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
      await refresh();
    } catch (err) {
      toastError(
        err instanceof Error ? err.message : "Could not dismiss this task.",
      );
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
    if (dismissing.current.has(item.id)) return;
    dismissing.current.add(item.id);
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
          err instanceof Error ? err.message : "Could not cancel this task.",
        );
        return;
      }
      await dismissWithExit(item);
    } finally {
      dismissing.current.delete(item.id);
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
          onDismiss={() => void handleDismiss(item)}
          onCancel={() =>
            void act(() => api.cancelActivity(item.id), `Cancelled "${item.title}".`)
          }
          onPause={() =>
            void act(() => api.pauseActivity(item.id), `Paused "${item.title}".`)
          }
          onResume={() =>
            void act(() => api.resumeActivity(item.id), `Resumed "${item.title}".`)
          }
          onRetry={() =>
            void act(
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

  return (
    <div className="mx-auto max-w-4xl space-y-5 animate-fade-up">
      <PageHeader
        title="Activity"
        subtitle="Book generation, model setup, voice work and background tasks in one place."
        actions={
          <Button
            size="sm"
            variant="secondary"
            disabled={finishedCount === 0}
            onClick={() =>
              void act(async () => {
                await api.clearActivity();
                await api.clearFinishedJobs();
              }, "Cleared finished activity.")
            }
          >
            <Trash2 className="h-3.5 w-3.5" />
            Clear finished
          </Button>
        }
      />

      <UnderlineTabs
        ariaLabel="Activity kinds"
        value={filter}
        onChange={(value) => setFilter(value as KindFilter)}
        options={[
          { value: "all", label: `All (${counts.all})` },
          { value: "books", label: `Books (${counts.books})` },
          { value: "models", label: `Models (${counts.models})` },
          { value: "voices", label: `Voices (${counts.voices})` },
          { value: "system", label: `System (${counts.system})` },
        ]}
      />

      {filtered.length === 0 ? (
        <EmptyState
          icon={<Activity className="h-5 w-5" />}
          title={hasAny ? "No activity in this view" : "Nothing here yet"}
          description={
            hasAny
              ? "Switch to another kind filter to see the rest of the activity list."
              : "Audiobook conversions, model downloads, runtime setup and voice previews appear here while they run and after they finish."
          }
          framed
        />
      ) : (
        <div className="space-y-6">
          <ActivityGroup
            title="Running"
            count={running.length + queued.length + paused.length}
          >
            {[...running, ...queued, ...paused].map(renderCard)}
          </ActivityGroup>
          <ActivityGroup title="Needs attention" count={attention.length}>
            {attention.map(renderCard)}
          </ActivityGroup>
          <ActivityGroup title="Earlier" count={history.length}>
            {history.map(renderCard)}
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
              <CopyButton
                text={detailsItem.log_path}
                label="Copy log path"
                title="Copy log path"
              />
            )}
            <Button variant="ghost" size="sm" onClick={() => setDetailsId(null)}>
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
                <div className="font-mono text-[11px] break-all text-[var(--c-ink-3)]">
                  {detailsItem.log_path}
                </div>
                {logFetching ? (
                  <div className="flex items-center gap-1.5 text-[11px] text-[var(--c-ink-3)]">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    Reading log...
                  </div>
                ) : logData?.log ? (
                  <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-md bg-[var(--c-elevated)]/60 p-3 font-mono text-[10.5px] leading-relaxed text-[var(--c-ink-2)]">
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
