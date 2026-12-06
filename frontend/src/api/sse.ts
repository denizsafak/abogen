import { useEffect, useState } from "react";
import { QueryClient } from "@tanstack/react-query";
import type { JobDTO, JobEventDTO } from "./client";

export interface ModelDownloadNotice {
  category: string;
  status: string;
  message: string;
  progress: number | null;
}

interface SseEnvelope {
  seq: number;
  type: string;
  timestamp: number;
  job_id: string | null;
  data: Record<string, unknown>;
}

export function useAbogenEvents(queryClient: QueryClient) {
  const [connected, setConnected] = useState(false);
  const [modelNotice, setModelNotice] = useState<ModelDownloadNotice | null>(null);

  useEffect(() => {
    const es = new EventSource("/api/events");

    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);

    const handleProgress = (raw: MessageEvent) => {
      try {
        const env = JSON.parse(raw.data) as SseEnvelope;
        if (!env.job_id) return;
        const pct = Number(env.data.percent ?? 0);
        const etr = String(env.data.etr ?? "");
        const patchJob = (job: JobDTO): JobDTO =>
          job.id === env.job_id
            ? {
                ...job,
                state: {
                  ...job.state,
                  progress: pct >= 100 ? 1 : Math.min(pct / 100, 0.999),
                  etr_str: etr,
                },
              }
            : job;

        queryClient.setQueryData<{ jobs: JobDTO[] }>(["jobs"], (prev) =>
          prev ? { jobs: prev.jobs.map(patchJob) } : prev
        );
        queryClient.setQueryData<JobDTO>(["job", env.job_id], (prev) =>
          prev ? patchJob(prev) : prev
        );
      } catch {
        // ignore parse error
      }
    };

    const handleStatus = (raw: MessageEvent) => {
      try {
        const env = JSON.parse(raw.data) as SseEnvelope;
        queryClient.invalidateQueries({ queryKey: ["jobs"] });
        if (env.job_id) {
          queryClient.invalidateQueries({ queryKey: ["job", env.job_id] });
          queryClient.invalidateQueries({ queryKey: ["job-events", env.job_id] });
        }
      } catch {
        // ignore
      }
    };

    const handleLog = (raw: MessageEvent) => {
      try {
        const env = JSON.parse(raw.data) as SseEnvelope;
        if (!env.job_id) return;
        const nextEvent: JobEventDTO = {
          seq: env.seq,
          job_id: env.job_id,
          type: env.type,
          timestamp: env.timestamp,
          data: env.data,
        };
        queryClient.setQueryData<{ events: JobEventDTO[] }>(
          ["job-events", env.job_id],
          (prev) => {
            if (!prev) return prev;
            if (prev.events.some((e) => e.seq === nextEvent.seq)) return prev;
            return { events: [...prev.events, nextEvent] };
          }
        );
      } catch {
        // ignore
      }
    };

    const handleArtifact = (raw: MessageEvent) => {
      try {
        const env = JSON.parse(raw.data) as SseEnvelope;
        if (env.job_id) {
          queryClient.invalidateQueries({ queryKey: ["job", env.job_id] });
          queryClient.invalidateQueries({ queryKey: ["jobs"] });
        }
      } catch {
        // ignore
      }
    };

    const handleModelProgress = (raw: MessageEvent) => {
      try {
        const env = JSON.parse(raw.data) as SseEnvelope;
        const notice: ModelDownloadNotice = {
          category: String(env.data.category ?? "all"),
          status: String(env.data.status ?? ""),
          message: String(env.data.message ?? ""),
          progress: typeof env.data.progress === "number" ? env.data.progress : null,
        };
        setModelNotice(notice);
        if (notice.status === "completed" || notice.status === "cancelled" || notice.status === "downloaded") {
          queryClient.invalidateQueries({ queryKey: ["models-status"] });
        }
      } catch {
        // ignore
      }
    };

    es.addEventListener("job.progress", handleProgress);
    es.addEventListener("job.status", handleStatus);
    es.addEventListener("job.log", handleLog);
    es.addEventListener("job.artifact", handleArtifact);
    es.addEventListener("model.progress", handleModelProgress);

    return () => {
      es.close();
      setConnected(false);
    };
  }, [queryClient]);

  return { connected, modelNotice };
}
