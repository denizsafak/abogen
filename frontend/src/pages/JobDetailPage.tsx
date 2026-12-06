import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  BookOpen,
  Download,
  FolderOpen,
  Headphones,
  Pause,
  Play,
  RotateCcw,
  Send,
  Square,
  Volume2,
} from "lucide-react";
import { api } from "../api/client";
import { Badge, Button, Card, Input, ProgressBar, StatusDot } from "../components/ui";
import { useAudioDock } from "../lib/audio";

export function JobDetailPage() {
  const { jobId } = useParams<{ jobId: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { playTrack } = useAudioDock();
  const [logSearch, setLogSearch] = useState("");
  const [notice, setNotice] = useState<string | null>(null);

  const { data: job, isLoading } = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => api.getJob(jobId!),
    enabled: Boolean(jobId),
  });

  const { data: eventsData } = useQuery({
    queryKey: ["job-events", jobId],
    queryFn: () => api.getJobEvents(jobId!),
    enabled: Boolean(jobId),
  });

  const { data: caps } = useQuery({
    queryKey: ["capabilities"],
    queryFn: api.getCapabilities,
    staleTime: 60_000,
  });

  if (isLoading || !job) {
    return (
      <div className="mx-auto max-w-5xl py-16 text-center text-sm text-[var(--c-ink-2)]">
        Loading conversion job...
      </div>
    );
  }

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ["job", job.id] });
    await queryClient.invalidateQueries({ queryKey: ["jobs"] });
  };

  const logs = (eventsData?.events ?? [])
    .filter((ev) => ev.type === "job.log")
    .filter((ev) => {
      if (!logSearch.trim()) return true;
      return String(ev.data.message ?? "")
        .toLowerCase()
        .includes(logSearch.trim().toLowerCase());
    });

  const st = job.state.status;
  const isActive = st === "pending" || st === "running" || st === "paused";

  return (
    <div className="mx-auto max-w-5xl space-y-5 animate-fade-up">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <Link to="/queue">
            <Button size="sm" variant="ghost">
              <ArrowLeft className="h-4 w-4" />
            </Button>
          </Link>
          <StatusDot status={st} />
          <h1 className="truncate text-xl font-semibold tracking-tight">
            {job.original_filename || "Conversion Job"}
          </h1>
          <Badge>{st}</Badge>
          <Badge>{String(job.request.tts_provider ?? "kokoro")}</Badge>
        </div>

        <div className="flex flex-wrap gap-2">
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
                const retried = await api.retryJob(job.id);
                navigate(`/jobs/${encodeURIComponent(retried.id)}`);
              }}
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Retry
            </Button>
          )}
        </div>
      </div>

      {notice && (
        <div className="rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] px-4 py-2.5 text-xs">
          {notice}
        </div>
      )}

      <Card className="p-4 space-y-3">
        <ProgressBar value={job.state.progress} accent={isActive} />
        <div className="flex flex-wrap justify-between gap-2 text-xs text-[var(--c-ink-2)]">
          <span>Progress: {(job.state.progress * 100).toFixed(1)}%</span>
          <span>{job.state.etr_str ? `ETR: ${job.state.etr_str}` : "Ready"}</span>
        </div>
        {job.state.error && (
          <div className="rounded-xl bg-red-500/10 px-3 py-2 text-xs text-red-500">
            {job.state.error}
          </div>
        )}
      </Card>

      {st === "completed" && (
        <Card className="p-4 space-y-3">
          <h2 className="text-sm font-semibold">Output &amp; Reader</h2>
          <div className="flex flex-wrap gap-2">
            <Link to={`/jobs/${encodeURIComponent(job.id)}/reader`}>
              <Button size="sm" variant="accent">
                <BookOpen className="h-3.5 w-3.5" />
                Open Book Reader
              </Button>
            </Link>
            {job.result.audio_path && (
              <>
                <Button
                  size="sm"
                  variant="primary"
                  onClick={() =>
                    playTrack({
                      title: job.original_filename || "Audiobook",
                      src: `/api/jobs/${encodeURIComponent(job.id)}/artifacts/audio`,
                    })
                  }
                >
                  <Volume2 className="h-3.5 w-3.5" />
                  Play Audio
                </Button>
                <a
                  href={`/api/jobs/${encodeURIComponent(job.id)}/artifacts/audio`}
                  download
                >
                  <Button size="sm" variant="secondary">
                    <Download className="h-3.5 w-3.5" />
                    Download Audio
                  </Button>
                </a>
              </>
            )}
            {job.result.subtitle_paths.length > 0 && (
              <a
                href={`/api/jobs/${encodeURIComponent(job.id)}/artifacts/subtitle`}
                download
              >
                <Button size="sm" variant="secondary">
                  <Download className="h-3.5 w-3.5" />
                  Subtitles
                </Button>
              </a>
            )}
            {(job.result.epub_path || job.result.artifacts.epub3) && (
              <a
                href={`/api/jobs/${encodeURIComponent(job.id)}/artifacts/epub3`}
                download
              >
                <Button size="sm" variant="secondary">
                  <Download className="h-3.5 w-3.5" />
                  EPUB 3
                </Button>
              </a>
            )}
            {caps?.local_machine && job.result.audio_path && (
              <Button
                size="sm"
                variant="secondary"
                onClick={async () => {
                  try {
                    await api.openPath(job.result.audio_path!);
                  } catch (err) {
                    setNotice(err instanceof Error ? err.message : "Failed to reveal file");
                  }
                }}
              >
                <FolderOpen className="h-3.5 w-3.5" />
                Reveal Folder
              </Button>
            )}
            <Button
              size="sm"
              variant="secondary"
              onClick={async () => {
                try {
                  await api.sendToAudiobookshelf(job.id);
                  setNotice("Uploaded to Audiobookshelf.");
                } catch (err) {
                  setNotice(err instanceof Error ? err.message : "Audiobookshelf upload failed");
                }
              }}
            >
              <Send className="h-3.5 w-3.5" />
              Send to Audiobookshelf
            </Button>
          </div>
        </Card>
      )}

      <Card className="p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold">Activity Log ({logs.length})</h2>
          <Input
            value={logSearch}
            onChange={(e) => setLogSearch(e.target.value)}
            placeholder="Filter logs..."
            className="h-8 max-w-xs text-xs"
          />
        </div>
        <div className="max-h-96 overflow-y-auto rounded-xl border border-[var(--c-border)] bg-[var(--c-canvas)] p-3 font-mono text-xs space-y-1">
          {logs.length === 0 ? (
            <div className="text-[var(--c-ink-3)]">Waiting for log output...</div>
          ) : (
            logs.map((entry) => {
              const level = String(entry.data.level ?? "info");
              const color =
                level === "error"
                  ? "text-red-500"
                  : level === "warning"
                  ? "text-amber-500"
                  : level === "success"
                  ? "text-emerald-500"
                  : "text-[var(--c-ink)]";
              return (
                <div key={entry.seq} className={color}>
                  <span className="mr-2 text-[var(--c-ink-3)]">
                    [{new Date(entry.timestamp * 1000).toLocaleTimeString()}]
                  </span>
                  {String(entry.data.message ?? "")}
                </div>
              );
            })
          )}
        </div>
      </Card>
    </div>
  );
}
