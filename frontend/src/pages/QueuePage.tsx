import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BookOpen,
  Headphones,
  ListOrdered,
  Pause,
  Play,
  RotateCcw,
  Square,
  Trash2,
  Volume2,
} from "lucide-react";
import { api, type JobDTO } from "../api/client";
import { Badge, Button, Card, EmptyState, ProgressBar, StatusDot, cn } from "../components/ui";
import { useAudioDock } from "../lib/audio";

type FilterTab = "all" | "active" | "completed" | "failed";

export function QueuePage() {
  const queryClient = useQueryClient();
  const { playTrack } = useAudioDock();
  const [filter, setFilter] = useState<FilterTab>("all");

  const { data, isLoading } = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api.listJobs(),
  });

  const jobs = (data?.jobs ?? []).filter((job) => {
    if (filter === "active") return ["pending", "running", "paused"].includes(job.state.status);
    if (filter === "completed") return job.state.status === "completed";
    if (filter === "failed") return ["failed", "cancelled"].includes(job.state.status);
    return true;
  });

  const refresh = () => queryClient.invalidateQueries({ queryKey: ["jobs"] });

  const renderTone = (status: string) => {
    if (status === "completed") return "success";
    if (status === "running") return "accent";
    if (status === "paused") return "warning";
    if (status === "failed") return "danger";
    return "neutral";
  };

  return (
    <div className="mx-auto max-w-5xl space-y-5 animate-fade-up">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Library &amp; Queue</h1>
          <p className="text-sm text-[var(--c-ink-2)]">
            Listen live while books generate or revisit your finished audiobooks.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-full border border-[var(--c-border)] bg-[var(--c-elevated)]/70 p-0.5">
            {(["all", "active", "completed", "failed"] as const).map((tab) => (
              <button
                key={tab}
                type="button"
                onClick={() => setFilter(tab)}
                className={cn(
                  "rounded-full px-3 py-1 text-xs font-medium capitalize transition-colors cursor-pointer",
                  filter === tab
                    ? "bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                    : "text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                )}
              >
                {tab}
              </button>
            ))}
          </div>
          <Button
            size="sm"
            variant="secondary"
            onClick={async () => {
              await api.clearFinishedJobs();
              await refresh();
            }}
          >
            <Trash2 className="h-3.5 w-3.5" />
            Clear Finished
          </Button>
        </div>
      </div>

      {isLoading ? (
        <Card className="p-10 text-center text-sm text-[var(--c-ink-2)]">Loading library...</Card>
      ) : jobs.length === 0 ? (
        <EmptyState
          icon={<ListOrdered className="h-6 w-6" />}
          title="No books matching this view"
          description="Start a new audiobook from the home workspace to track progress and listen live here."
          action={
            <Link to="/">
              <Button variant="accent">New Audiobook</Button>
            </Link>
          }
        />
      ) : (
        <div className="space-y-2.5">
          {jobs.map((job: JobDTO) => {
            const st = job.state.status;
            const isActive = st === "pending" || st === "running" || st === "paused";
            return (
              <Card key={job.id} className="p-4 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0 flex items-center gap-2.5">
                    <StatusDot status={st} />
                    <Link
                      to={`/jobs/${encodeURIComponent(job.id)}`}
                      className="truncate text-sm font-semibold hover:underline"
                    >
                      {job.original_filename || "Untitled Book"}
                    </Link>
                    <Badge tone={renderTone(st)}>{st}</Badge>
                    <Badge>{String(job.request.tts_provider ?? "kokoro")}</Badge>
                    <Badge>{String(job.request.output_format ?? "wav").toUpperCase()}</Badge>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    {(st === "running" || st === "paused") && (
                      <Link to={`/jobs/${encodeURIComponent(job.id)}/reader`}>
                        <Button size="sm" variant="accent">
                          <Headphones className="h-3.5 w-3.5" />
                          Listen Live
                        </Button>
                      </Link>
                    )}
                    {(st === "running" || st === "pending") && (
                      <Button
                        size="sm"
                        onClick={async () => {
                          await api.pauseJob(job.id);
                          await refresh();
                        }}
                      >
                        <Pause className="h-3.5 w-3.5" />
                        Pause
                      </Button>
                    )}
                    {st === "paused" && (
                      <Button
                        size="sm"
                        variant="primary"
                        onClick={async () => {
                          await api.resumeJob(job.id);
                          await refresh();
                        }}
                      >
                        <Play className="h-3.5 w-3.5" />
                        Resume
                      </Button>
                    )}
                    {isActive && (
                      <Button
                        size="sm"
                        onClick={async () => {
                          await api.cancelJob(job.id);
                          await refresh();
                        }}
                      >
                        <Square className="h-3.5 w-3.5" />
                        Cancel
                      </Button>
                    )}
                    {!isActive && (
                      <Button
                        size="sm"
                        onClick={async () => {
                          await api.retryJob(job.id);
                          await refresh();
                        }}
                      >
                        <RotateCcw className="h-3.5 w-3.5" />
                        Retry
                      </Button>
                    )}
                    {job.result.audio_path && (
                      <Button
                        size="sm"
                        onClick={() =>
                          playTrack({
                            title: job.original_filename || "Audiobook",
                            src: `/api/jobs/${encodeURIComponent(job.id)}/artifacts/audio`,
                          })
                        }
                      >
                        <Volume2 className="h-3.5 w-3.5" />
                        Play
                      </Button>
                    )}
                    {st === "completed" && (
                      <Link to={`/jobs/${encodeURIComponent(job.id)}/reader`}>
                        <Button size="sm" variant="primary">
                          <BookOpen className="h-3.5 w-3.5" />
                          Read &amp; Listen
                        </Button>
                      </Link>
                    )}
                    {st !== "running" && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={async () => {
                          await api.deleteJob(job.id);
                          await refresh();
                        }}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    )}
                  </div>
                </div>

                {isActive && (
                  <div className="space-y-1">
                    <ProgressBar value={job.state.progress} accent />
                    <div className="flex justify-between text-xs text-[var(--c-ink-2)]">
                      <span>{(job.state.progress * 100).toFixed(0)}%</span>
                      <span>{job.state.etr_str ? `ETR ${job.state.etr_str}` : ""}</span>
                    </div>
                  </div>
                )}

                {job.state.error && (
                  <div className="rounded-xl bg-red-500/10 px-3 py-1.5 text-xs text-red-500">
                    {job.state.error}
                  </div>
                )}
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
