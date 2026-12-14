import { useEffect, useState } from "react";
import { QueryClient } from "@tanstack/react-query";
import type { JobDTO, JobEventDTO, ReaderCue, ReaderLiveChunk, ReaderManifest } from "./types";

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
        const currentChapter = typeof env.data.current_chapter === "string" ? env.data.current_chapter : undefined;
        const progress = pct >= 100 ? 1 : Math.min(pct / 100, 0.999);

        const patchJob = (job: JobDTO): JobDTO =>
          job.id === env.job_id
            ? {
                ...job,
                state: {
                  ...job.state,
                  progress,
                  etr_str: etr,
                  current_chapter: currentChapter ?? job.state.current_chapter,
                },
              }
            : job;

        queryClient.setQueryData<{ jobs: JobDTO[] }>(["jobs"], (prev) =>
          prev ? { jobs: prev.jobs.map(patchJob) } : prev
        );
        queryClient.setQueryData<JobDTO>(["job", env.job_id], (prev) =>
          prev ? patchJob(prev) : prev
        );
        queryClient.setQueryData<ReaderManifest>(["reader-manifest", env.job_id], (prev) =>
          prev ? { ...prev, progress } : prev
        );
      } catch {
        // ignore parse error
      }
    };

    const handleStatus = (raw: MessageEvent) => {
      try {
        const env = JSON.parse(raw.data) as SseEnvelope;
        queryClient.invalidateQueries({ queryKey: ["jobs"] });
        queryClient.invalidateQueries({ queryKey: ["library-books"] });
        queryClient.invalidateQueries({ queryKey: ["book-folders"] });
        queryClient.invalidateQueries({ queryKey: ["progress"] });
        if (env.job_id) {
          queryClient.invalidateQueries({ queryKey: ["job", env.job_id] });
          queryClient.invalidateQueries({ queryKey: ["job-chapters", env.job_id] });
          queryClient.invalidateQueries({ queryKey: ["job-events", env.job_id] });
          queryClient.invalidateQueries({ queryKey: ["reader-manifest", env.job_id] });
        }
      } catch {
        // ignore
      }
    };

    const handleLibraryChanged = () => {
      queryClient.invalidateQueries({ queryKey: ["library-books"] });
      queryClient.invalidateQueries({ queryKey: ["book-folders"] });
      queryClient.invalidateQueries({ queryKey: ["progress"] });
    };

    const handleEphemeralSentence = (raw: MessageEvent) => {
      try {
        const env = JSON.parse(raw.data) as SseEnvelope;
        window.dispatchEvent(
          new CustomEvent("abogen:ephemeral-sentence", { detail: env.data })
        );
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
        queryClient.invalidateQueries({ queryKey: ["library-books"] });
        if (env.job_id) {
          queryClient.invalidateQueries({ queryKey: ["job", env.job_id] });
          queryClient.invalidateQueries({ queryKey: ["job-chapters", env.job_id] });
          queryClient.invalidateQueries({ queryKey: ["jobs"] });
          queryClient.invalidateQueries({ queryKey: ["reader-manifest", env.job_id] });
        }
      } catch {
        // ignore
      }
    };

    const handleLiveChunk = (raw: MessageEvent) => {
      try {
        const env = JSON.parse(raw.data) as SseEnvelope;
        if (!env.job_id) return;
        const jobId = env.job_id;
        const chunkIndex = Number(env.data.chunk_index ?? 0);
        const chapterIndex = Number(env.data.chapter_index ?? 0);
        const chapterTitle = String(env.data.chapter_title ?? `Chapter ${chapterIndex + 1}`);
        const start = Number(env.data.start ?? 0);
        const end = Number(env.data.end ?? 0);
        const duration = Number(env.data.duration ?? Math.max(0, end - start));
        const incomingCues = Array.isArray(env.data.cues) ? (env.data.cues as ReaderCue[]) : [];

        const nextChunk: ReaderLiveChunk = {
          index: chunkIndex,
          chapter_index: chapterIndex,
          start,
          end,
          duration,
          filename: `chunk_${String(chunkIndex).padStart(6, "0")}.wav`,
          url: `/api/jobs/${encodeURIComponent(jobId)}/reader/chunks/${chunkIndex}`,
        };

        queryClient.setQueryData<ReaderManifest>(["reader-manifest", jobId], (prev) => {
          if (!prev) return prev;
          const existingChunks = prev.live_chunks ?? [];
          const hasChunk = existingChunks.some((c) => c.index === chunkIndex);
          const live_chunks = hasChunk ? existingChunks : [...existingChunks, nextChunk];

          const existingCueIds = new Set((prev.cues ?? []).map((c) => c.id));
          const mergedCues = [...(prev.cues ?? [])];
          for (const cue of incomingCues) {
            if (!existingCueIds.has(cue.id)) {
              existingCueIds.add(cue.id);
              mergedCues.push(cue);
            }
          }

          const chapters = [...(prev.chapters ?? [])].map((ch) =>
            ch.index < chapterIndex
              ? { ...ch, ready: true, status: "ready" }
              : ch
          );
          const chIdx = chapters.findIndex((c) => c.index === chapterIndex);
          if (chIdx === -1) {
            chapters.push({
              index: chapterIndex,
              title: chapterTitle,
              start,
              end,
              ready: false,
              status: "generating",
            });
          } else {
            chapters[chIdx] = {
              ...chapters[chIdx],
              start: chapters[chIdx].start > 0 ? Math.min(chapters[chIdx].start, start) : start,
              end: Math.max(chapters[chIdx].end, end),
              ready: false,
              status: "generating",
            };
          }

          return {
            ...prev,
            live_chunks,
            cues: mergedCues,
            chapters,
          };
        });
        queryClient.invalidateQueries({ queryKey: ["job-chapters", jobId] });
      } catch {
        // ignore parse error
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
        if (
          notice.status === "completed" ||
          notice.status === "cancelled" ||
          notice.status === "downloaded" ||
          notice.status === "warning" ||
          notice.status === "failed"
        ) {
          queryClient.invalidateQueries({ queryKey: ["models-status"] });
          queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
          queryClient.invalidateQueries({ queryKey: ["providers"] });
        }
      } catch {
        // ignore
      }
    };

    const lastStateByActivityId = new Map<string, string>();
    let activityTimer: number | undefined;
    let heavyCatalogTimer: number | undefined;

    const flushActivityQueries = () => {
      if (activityTimer !== undefined) {
        window.clearTimeout(activityTimer);
        activityTimer = undefined;
      }
      queryClient.invalidateQueries({ queryKey: ["activity"] });
      queryClient.invalidateQueries({ queryKey: ["activity-summary"] });
    };

    const scheduleActivityQueries = () => {
      if (activityTimer !== undefined) return;
      activityTimer = window.setTimeout(() => {
        activityTimer = undefined;
        queryClient.invalidateQueries({ queryKey: ["activity"] });
        queryClient.invalidateQueries({ queryKey: ["activity-summary"] });
      }, 500);
    };

    const scheduleHeavyCatalogQueries = () => {
      if (heavyCatalogTimer !== undefined) {
        window.clearTimeout(heavyCatalogTimer);
      }
      heavyCatalogTimer = window.setTimeout(() => {
        heavyCatalogTimer = undefined;
        queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
        queryClient.invalidateQueries({ queryKey: ["models-status"] });
        queryClient.invalidateQueries({ queryKey: ["models-memory"] });
        queryClient.invalidateQueries({ queryKey: ["providers"] });
      }, 300);
    };

    const handleActivityChanged = (raw: MessageEvent) => {
      let activityId = "";
      let nextState = "";
      try {
        const env = JSON.parse(raw.data) as SseEnvelope;
        activityId = typeof env.data?.activity_id === "string" ? env.data.activity_id : "";
        nextState = typeof env.data?.state === "string" ? env.data.state : "";
      } catch {
        // Fallback to refreshing both activity and catalog on unparseable payloads.
      }
      const prevState = activityId ? lastStateByActivityId.get(activityId) : undefined;
      if (activityId && nextState) {
        lastStateByActivityId.set(activityId, nextState);
      }
      const isProgressTick =
        nextState === "running" && prevState === "running";
      if (isProgressTick) {
        // Pure download/install progress ticks must never fan out 6 concurrent
        // heavy GETs that saturate the browser's HTTP/1.1 connection pool.
        scheduleActivityQueries();
        return;
      }
      flushActivityQueries();
      scheduleHeavyCatalogQueries();
    };

    const handlePreviewStage = (raw: MessageEvent) => {
      try {
        const env = JSON.parse(raw.data) as SseEnvelope;
        window.dispatchEvent(
          new CustomEvent("abogen:preview-stage", { detail: env.data })
        );
      } catch {
        // ignore
      }
    };

    es.addEventListener("job.progress", handleProgress);
    es.addEventListener("job.status", handleStatus);
    es.addEventListener("job.log", handleLog);
    es.addEventListener("job.artifact", handleArtifact);
    es.addEventListener("job.live_chunk", handleLiveChunk);
    es.addEventListener("model.progress", handleModelProgress);
    es.addEventListener("library.changed", handleLibraryChanged);
    es.addEventListener("ephemeral.sentence_state", handleEphemeralSentence);
    es.addEventListener("activity.changed", handleActivityChanged);
    es.addEventListener("preview.stage", handlePreviewStage);

    return () => {
      if (activityTimer !== undefined) window.clearTimeout(activityTimer);
      if (heavyCatalogTimer !== undefined) window.clearTimeout(heavyCatalogTimer);
      es.close();
      setConnected(false);
    };
  }, [queryClient]);

  return { connected, modelNotice };
}
