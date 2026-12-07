import { useEffect } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  ArrowDown,
  ArrowUp,
  Headphones,
  Pause,
  Play,
  RotateCcw,
  Square,
  Trash2,
  X,
} from "lucide-react";
import { api, type JobDTO } from "../../api/client";
import { usePresence } from "../../hooks/usePresence";
import { useScrollbarPadding } from "../../hooks/useScrollbarPadding";
import { STRINGS } from "../../i18n/strings";
import { CORNER_RADIUS, Squircle } from "../../lib/squircle";
import { BookCover } from "../books/BookCover";
import { Button, ProgressBar, StatusBadge, cn } from "../ui";

export interface ActivityDrawerProps {
  open: boolean;
  onClose: () => void;
}

/**
 * Slide-over queue & generation manager reachable from the global header Activity indicator.
 */
export function ActivityDrawer({ open, onClose }: ActivityDrawerProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const contentRef = useScrollbarPadding<HTMLDivElement>(16).ref;
  const { mounted, visible } = usePresence(open, 200);

  const { data: jobsData } = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api.listJobs(),
    staleTime: 8_000,
  });

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const refresh = () => queryClient.invalidateQueries({ queryKey: ["jobs"] });

  if (!mounted || typeof document === "undefined") return null;

  const jobs = jobsData?.jobs ?? [];
  const runningJobs = jobs.filter((j) => ["running", "paused"].includes(j.state.status));
  const pendingJobs = jobs
    .filter((j) => j.state.status === "pending")
    .sort((a, b) => (a.queue_position ?? 9999) - (b.queue_position ?? 9999));
  const failedJobs = jobs.filter((j) => j.state.status === "failed");

  const getTitle = (job: JobDTO) =>
    job.book_meta?.title || job.original_filename || "Untitled Book";

  const hasAny = runningJobs.length > 0 || pendingJobs.length > 0 || failedJobs.length > 0;

  return createPortal(
    <div
      className={cn(
        "fixed inset-0 z-[75] flex justify-end bg-black/45 backdrop-blur-[2px] transition-opacity duration-150",
        visible ? "opacity-100 pointer-events-auto" : "opacity-0 pointer-events-none"
      )}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      role="dialog"
      aria-modal="true"
      aria-label={STRINGS.activity.title}
    >
      <aside
        className={cn(
          "flex h-full w-full max-w-md flex-col border-l border-[var(--c-border-strong)] bg-[var(--c-surface)] shadow-2xl transition-transform duration-200",
          visible ? "translate-x-0" : "translate-x-full"
        )}
      >
        <div className="flex items-center justify-between border-b border-[var(--c-border)] px-5 py-4">
          <div>
            <h2 className="text-[15px] font-semibold text-[var(--c-ink)]">
              {STRINGS.activity.title}
            </h2>
            <p className="text-xs text-[var(--c-ink-2)]">{STRINGS.activity.subtitle}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close activity drawer"
            className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div
          ref={contentRef}
          className="flex-1 overflow-x-hidden overflow-y-auto p-4 space-y-5"
        >
          {!hasAny ? (
            <div className="flex flex-col items-center justify-center py-16 text-center space-y-2.5">
              <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-[var(--c-elevated)] text-[var(--c-ink-2)]">
                <Activity className="h-5 w-5" />
              </div>
              <div className="text-sm font-semibold text-[var(--c-ink)]">
                {STRINGS.activity.emptyTitle}
              </div>
              <p className="max-w-xs text-xs text-[var(--c-ink-2)]">
                {STRINGS.activity.emptyDescription}
              </p>
            </div>
          ) : (
            <>
              {runningJobs.length > 0 && (
                <div className="space-y-2.5">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                    {STRINGS.activity.activeSection}
                  </div>
                  {runningJobs.map((job) => {
                    const st = job.state.status;
                    return (
                      <Squircle
                        key={job.id}
                        radius={CORNER_RADIUS.lg}
                        borderWidth={1}
                        borderColor="var(--c-border-strong)"
                        className="bg-[var(--c-elevated)]/45 p-3.5 space-y-3"
                      >
                        <div className="flex items-start gap-3">
                          <BookCover
                            title={getTitle(job)}
                            author={job.book_meta?.author}
                            coverUrl={`/api/jobs/${encodeURIComponent(job.id)}/cover`}
                            size="sm"
                          />
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center justify-between gap-2">
                              <button
                                type="button"
                                onClick={() => {
                                  navigate(`/books/${encodeURIComponent(job.id)}`);
                                  onClose();
                                }}
                                className="truncate text-left text-[13px] font-semibold text-[var(--c-ink)] hover:underline cursor-pointer"
                              >
                                {getTitle(job)}
                              </button>
                              <StatusBadge status={st} />
                            </div>
                            <div className="mt-0.5 truncate text-[11.5px] text-[var(--c-ink-2)]">
                              {job.state.current_chapter || "Preparing chapters..."}
                            </div>
                          </div>
                        </div>

                        <div className="space-y-1">
                          <ProgressBar value={job.state.progress} accent />
                          <div className="flex items-center justify-between text-[11px] text-[var(--c-ink-2)]">
                            <span className="font-mono">
                              {Math.round(job.state.progress * 100)}%
                            </span>
                            <span>
                              {job.state.etr_str ? `ETR ${job.state.etr_str}` : ""}
                            </span>
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center gap-1.5">
                          <Button
                            size="sm"
                            variant="accent"
                            onClick={() => {
                              navigate(`/books/${encodeURIComponent(job.id)}/reader`);
                              onClose();
                            }}
                          >
                            <Headphones className="h-3.5 w-3.5" />
                            {STRINGS.library.listenLive}
                          </Button>
                          {st === "running" ? (
                            <Button
                              size="sm"
                              onClick={async () => {
                                await api.pauseJob(job.id);
                                await refresh();
                              }}
                            >
                              <Pause className="h-3.5 w-3.5" />
                              {STRINGS.library.pause}
                            </Button>
                          ) : (
                            <Button
                              size="sm"
                              variant="primary"
                              onClick={async () => {
                                await api.resumeJob(job.id);
                                await refresh();
                              }}
                            >
                              <Play className="h-3.5 w-3.5" />
                              {STRINGS.library.resume}
                            </Button>
                          )}
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={async () => {
                              await api.cancelJob(job.id);
                              await refresh();
                            }}
                          >
                            <Square className="h-3.5 w-3.5" />
                            {STRINGS.library.cancel}
                          </Button>
                        </div>
                      </Squircle>
                    );
                  })}
                </div>
              )}

              {pendingJobs.length > 0 && (
                <div className="space-y-2">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                    {STRINGS.activity.queuedSection} ({pendingJobs.length})
                  </div>
                  <Squircle
                    radius={CORNER_RADIUS.lg}
                    borderWidth={1}
                    borderColor="var(--c-border)"
                    className="divide-y divide-[var(--c-border)] bg-[var(--c-canvas)]/40"
                  >
                    {pendingJobs.map((job, idx) => (
                      <div key={job.id} className="flex items-center justify-between gap-2 p-3">
                        <div className="min-w-0 flex-1">
                          <div className="truncate text-[13px] font-medium text-[var(--c-ink)]">
                            {getTitle(job)}
                          </div>
                          <div className="text-[11px] text-[var(--c-ink-3)]">
                            #{idx + 1} in queue · {job.book_meta?.voice_label || "Default voice"}
                          </div>
                        </div>
                        <div className="flex items-center gap-1">
                          <button
                            type="button"
                            disabled={idx === 0}
                            onClick={async () => {
                              await api.reorderJob(job.id, "up");
                              await refresh();
                            }}
                            title="Move up"
                            aria-label="Move up in queue"
                            className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] disabled:opacity-30 cursor-pointer"
                          >
                            <ArrowUp className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            disabled={idx === pendingJobs.length - 1}
                            onClick={async () => {
                              await api.reorderJob(job.id, "down");
                              await refresh();
                            }}
                            title="Move down"
                            aria-label="Move down in queue"
                            className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--c-ink-2)] hover:bg-[var(--c-hover)] disabled:opacity-30 cursor-pointer"
                          >
                            <ArrowDown className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            onClick={async () => {
                              await api.cancelJob(job.id);
                              await refresh();
                            }}
                            title="Remove from queue"
                            aria-label="Remove from queue"
                            className="flex h-7 w-7 items-center justify-center rounded-lg text-[var(--c-ink-3)] hover:bg-red-500/10 hover:text-red-500 cursor-pointer"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    ))}
                  </Squircle>
                </div>
              )}

              {failedJobs.length > 0 && (
                <div className="space-y-2">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                    {STRINGS.activity.failedSection} ({failedJobs.length})
                  </div>
                  <div className="space-y-2">
                    {failedJobs.map((job) => (
                      <Squircle
                        key={job.id}
                        radius={CORNER_RADIUS.lg}
                        borderWidth={1}
                        borderColor="rgba(239, 68, 68, 0.25)"
                        className="bg-red-500/8 p-3 space-y-2"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate text-[13px] font-medium text-[var(--c-ink)]">
                            {getTitle(job)}
                          </span>
                          <StatusBadge status="failed" />
                        </div>
                        {job.state.error && (
                          <p className="text-xs text-red-500 leading-relaxed">
                            {job.state.error}
                          </p>
                        )}
                        <div className="flex items-center gap-1.5">
                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={async () => {
                              await api.retryJob(job.id);
                              await refresh();
                            }}
                          >
                            <RotateCcw className="h-3.5 w-3.5" />
                            {STRINGS.library.retry}
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={async () => {
                              await api.deleteJob(job.id);
                              await refresh();
                            }}
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                            Dismiss
                          </Button>
                        </div>
                      </Squircle>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </aside>
    </div>,
    document.body
  );
}
