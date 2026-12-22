import { useEffect, useState } from "react";
import { QueryClient } from "@tanstack/react-query";
import {
  invalidateLibrary,
  invalidateModels,
  invalidateProviders,
} from "../lib/queryInvalidation";
import type { JobDTO, JobEventDTO, ReaderCue, ReaderLiveChunk, ReaderManifest } from "./types";

interface SseEnvelope {
  seq: number;
  type: string;
  timestamp: number;
  job_id: string | null;
  data: Record<string, unknown>;
}

export function useAbogenEvents(queryClient: QueryClient) {
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    const es = new EventSource("/api/events");

    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);

    // Coalesce bursts of invalidations (job completion emits artifact, progress,
    // status and library.changed back to back) into one calm refresh per key.
    const INVALIDATION_DELAY_MS = 300;
    const INVALIDATION_MAX_WAIT_MS = 1000;
    const ACTIVITY_PROGRESS_REFRESH_MS = 1500;

    const pendingJobKeys = new Map<string, readonly unknown[]>();
    let pendingLibrary = false;
    let pendingActivityState = false;
    let pendingModels = false;
    let pendingProviders = false;
    let invalidationTimer: number | undefined;
    let invalidationFirstQueuedAt = 0;
    let activityProgressTimer: number | undefined;

    const flushInvalidations = () => {
      if (invalidationTimer !== undefined) {
        window.clearTimeout(invalidationTimer);
        invalidationTimer = undefined;
      }
      invalidationFirstQueuedAt = 0;
      const jobKeys = Array.from(pendingJobKeys.values());
      pendingJobKeys.clear();
      const refreshLibrary = pendingLibrary;
      const refreshActivity = pendingActivityState;
      const refreshModels = pendingModels;
      const refreshProviders = pendingProviders;
      pendingLibrary = false;
      pendingActivityState = false;
      pendingModels = false;
      pendingProviders = false;

      if (refreshLibrary) {
        void invalidateLibrary(queryClient);
        void queryClient.invalidateQueries({ queryKey: ["playback-progress"] });
      }
      if (refreshActivity) {
        void queryClient.invalidateQueries({ queryKey: ["activity"] });
        void queryClient.invalidateQueries({ queryKey: ["activity-summary"] });
      }
      if (refreshModels) void invalidateModels(queryClient);
      if (refreshProviders) void invalidateProviders(queryClient);
      for (const key of jobKeys) {
        void queryClient.invalidateQueries({ queryKey: [...key] });
      }
    };

    const scheduleFlush = (delay = INVALIDATION_DELAY_MS) => {
      const now = Date.now();
      if (invalidationFirstQueuedAt === 0) invalidationFirstQueuedAt = now;
      if (invalidationTimer !== undefined) window.clearTimeout(invalidationTimer);
      const remaining = Math.max(0, INVALIDATION_MAX_WAIT_MS - (now - invalidationFirstQueuedAt));
      invalidationTimer = window.setTimeout(flushInvalidations, Math.min(delay, remaining));
    };

    const scheduleJobKey = (key: readonly unknown[]) => {
      pendingJobKeys.set(JSON.stringify(key), key);
      scheduleFlush();
    };

    const scheduleLibraryRefresh = () => {
      pendingLibrary = true;
      scheduleFlush();
    };

    const scheduleActivityStateRefresh = () => {
      if (activityProgressTimer !== undefined) {
        window.clearTimeout(activityProgressTimer);
        activityProgressTimer = undefined;
      }
      pendingActivityState = true;
      scheduleFlush();
    };

    const scheduleHeavyCatalogRefresh = () => {
      pendingModels = true;
      pendingProviders = true;
      scheduleFlush();
    };

    const flushActivityProgress = () => {
      activityProgressTimer = undefined;
      void queryClient.invalidateQueries({ queryKey: ["activity"] });
      void queryClient.invalidateQueries({ queryKey: ["activity-summary"] });
    };

    const scheduleActivityProgressRefresh = () => {
      // Progress ticks are throttled to a calm 1.5s cadence instead of
      // refetching at the 2-4Hz event rate.
      if (activityProgressTimer !== undefined) return;
      activityProgressTimer = window.setTimeout(flushActivityProgress, ACTIVITY_PROGRESS_REFRESH_MS);
    };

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
        const nextStatus = typeof env.data?.status === "string" ? env.data.status : "";
        scheduleLibraryRefresh();
        if (env.job_id) {
          if (
            nextStatus === "cancelled" ||
            nextStatus === "failed" ||
            nextStatus === "completed"
          ) {
            queryClient.setQueryData<ReaderManifest>(
              ["reader-manifest", env.job_id],
              (prev) =>
                prev
                  ? {
                      ...prev,
                      status: nextStatus,
                      is_live: false,
                      ...(typeof env.data?.error === "string"
                        ? { error: env.data.error }
                        : {}),
                    }
                  : prev,
            );
            window.dispatchEvent(
              new CustomEvent("abogen:job-status", {
                detail: { job_id: env.job_id, status: nextStatus },
              }),
            );
          }
          scheduleJobKey(["job", env.job_id]);
          scheduleJobKey(["job-chapters", env.job_id]);
          scheduleJobKey(["job-events", env.job_id]);
          scheduleJobKey(["reader-manifest", env.job_id]);
        }
      } catch {
        // ignore
      }
    };

    const handleLibraryChanged = () => {
      scheduleLibraryRefresh();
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
        scheduleLibraryRefresh();
        if (env.job_id) {
          scheduleJobKey(["job", env.job_id]);
          scheduleJobKey(["job-chapters", env.job_id]);
          scheduleJobKey(["reader-manifest", env.job_id]);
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
        scheduleJobKey(["job-chapters", jobId]);
      } catch {
        // ignore parse error
      }
    };

    const lastStateByActivityId = new Map<string, string>();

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
        scheduleActivityProgressRefresh();
        return;
      }
      scheduleActivityStateRefresh();
      scheduleHeavyCatalogRefresh();
    };

    const handleEphemeralSession = (raw: MessageEvent) => {
      try {
        const env = JSON.parse(raw.data) as SseEnvelope;
        window.dispatchEvent(
          new CustomEvent("abogen:ephemeral-session", { detail: env.data })
        );
      } catch {
        // ignore
      }
    };

    let memoryRefreshTimer: number | undefined;
    const scheduleMemoryRefresh = () => {
      if (memoryRefreshTimer !== undefined) return;
      memoryRefreshTimer = window.setTimeout(() => {
        memoryRefreshTimer = undefined;
        void queryClient.invalidateQueries({ queryKey: ["models-memory"] });
      }, 150);
    };

    const handleMemoryChanged = () => {
      scheduleMemoryRefresh();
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
    es.addEventListener("library.changed", handleLibraryChanged);
    es.addEventListener("ephemeral.sentence_state", handleEphemeralSentence);
    es.addEventListener("ephemeral.session_state", handleEphemeralSession);
    es.addEventListener("memory.changed", handleMemoryChanged);
    es.addEventListener("activity.changed", handleActivityChanged);
    es.addEventListener("preview.stage", handlePreviewStage);

    return () => {
      if (invalidationTimer !== undefined) window.clearTimeout(invalidationTimer);
      if (activityProgressTimer !== undefined) window.clearTimeout(activityProgressTimer);
      if (memoryRefreshTimer !== undefined) window.clearTimeout(memoryRefreshTimer);
      es.close();
      setConnected(false);
    };
  }, [queryClient]);

  return { connected };
}
