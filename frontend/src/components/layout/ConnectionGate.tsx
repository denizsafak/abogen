import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useAbogenEvents, type ModelDownloadNotice } from "../../api/sse";
import {
  isNonHttpOrigin,
  probeBackend,
  retryDelayMs,
  type ProbeOutcome,
} from "../../lib/connection";
import { useDialog } from "../ui/Dialog";
import {
  ConnectionLostScreen,
  LandingScreen,
  UnauthorizedScreen,
} from "./ConnectionScreens";

/**
 * Connection gate around the whole app (the HORUS web UI pattern):
 * the app shell + routes only render after the backend has answered a
 * full probe (health + authorized capabilities). Before that a landing
 * screen shows progress; if the backend never answers, or an
 * established connection stays down past a short grace period, a
 * full-screen error replaces the shell instead of a bare data-less UI;
 * a backend that answers 401 gets its own sign-in screen with a token
 * escape hatch.
 *
 * Probing continues in every state with bounded exponential backoff
 * while down (1s doubling to a 10s cap, shared with the screens'
 * "next check in Xs" countdown), 5s health-only while ready, plus an
 * immediate full probe when the SSE link drops - so recovery is
 * automatic and the gate swaps back to the app on its own. On entering
 * the ready state all queries are invalidated, because providers
 * mounted outside the gate may have cached failures while the backend
 * was unreachable.
 */

type GatePhase = "connecting" | "ready" | "unauthorized" | "lost";

export interface ConnectionState {
  connected: boolean;
  modelNotice: ModelDownloadNotice | null;
}

const READY_MIN_MS = 700;
const INITIAL_GRACE_MS = 2500;
const LOST_GRACE_MS = 25000;
const LOST_MIN_FAILURES = 3;
const READY_POLL_MS = 5000;

export function ConnectionGate({
  children,
}: {
  children: (state: ConnectionState) => React.ReactNode;
}) {
  const queryClient = useQueryClient();
  const { prompt } = useDialog();
  const { connected, modelNotice } = useAbogenEvents(queryClient);

  const [phase, setPhase] = useState<GatePhase>("connecting");
  const [detail, setDetail] = useState<string | null>(null);
  const [backendAnswered, setBackendAnswered] = useState(false);
  const [hasConnected, setHasConnected] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [retryAttempt, setRetryAttempt] = useState(0);
  const [nextRetryInSeconds, setNextRetryInSeconds] = useState(0);

  const phaseRef = useRef<GatePhase>(phase);
  phaseRef.current = phase;
  const connectedRef = useRef(connected);
  connectedRef.current = connected;
  const startedAtRef = useRef(Date.now());
  const hasConnectedRef = useRef(false);
  const firstFailureAtRef = useRef<number | null>(null);
  const needsFullProbeRef = useRef(true);
  const inFlightRef = useRef<Promise<ProbeOutcome> | null>(null);
  const attemptRef = useRef(0);
  const nextRetryAtRef = useRef(0);

  const fileOrigin = useMemo(
    () => typeof window !== "undefined" && isNonHttpOrigin(window.location),
    [],
  );

  const probeNow = useCallback(
    (full: boolean, manual = false): Promise<ProbeOutcome> => {
      if (inFlightRef.current) return inFlightRef.current;
      if (manual) setRetrying(true);
      const promise = probeBackend({
        full,
        onBackendAnswered: () => setBackendAnswered(true),
      }).finally(() => {
        inFlightRef.current = null;
        if (manual) setRetrying(false);
      });
      inFlightRef.current = promise;
      return promise;
    },
    [],
  );

  const applyOutcome = useCallback(
    async (outcome: ProbeOutcome) => {
      if (outcome.kind === "ok") {
        firstFailureAtRef.current = null;
        needsFullProbeRef.current = false;
        attemptRef.current = 0;
        setRetryAttempt(0);
        nextRetryAtRef.current = 0;
        setNextRetryInSeconds(0);
        setDetail(null);
        if (!hasConnectedRef.current) {
          // Keep the landing screen up briefly so it reads as a staged
          // startup rather than a flash, even on instant local connects.
          const wait = Math.max(0, READY_MIN_MS - (Date.now() - startedAtRef.current));
          if (wait > 0) {
            await new Promise((resolve) => globalThis.setTimeout(resolve, wait));
          }
          hasConnectedRef.current = true;
          setHasConnected(true);
        }
        const previous = phaseRef.current;
        setPhase("ready");
        if (previous !== "ready") {
          void queryClient.invalidateQueries();
        }
        return;
      }

      if (outcome.kind === "unauthorized") {
        firstFailureAtRef.current = null;
        setDetail(outcome.message);
        setPhase("unauthorized");
        return;
      }

      // Unreachable: start (or continue) the down clock. The app stays
      // mounted during the grace period so a momentary blip or heavy model
      // install never flashes the error screen up. If the SSE stream is still
      // open and the probe only timed out, the backend is alive and busy.
      if (hasConnectedRef.current && outcome.timedOut && connectedRef.current) {
        firstFailureAtRef.current = null;
        return;
      }
      setDetail(outcome.message);
      if (firstFailureAtRef.current === null) {
        firstFailureAtRef.current = Date.now();
      }
      const downFor = Date.now() - firstFailureAtRef.current;
      const grace = hasConnectedRef.current ? LOST_GRACE_MS : INITIAL_GRACE_MS;
      const enoughFailures =
        !hasConnectedRef.current || attemptRef.current + 1 >= LOST_MIN_FAILURES;
      if (downFor >= grace && enoughFailures) {
        setPhase("lost");
      }
    },
    [queryClient],
  );

  // Probe loop: full checks while connecting/down, cheap health checks
  // while ready (escalating to full after any failure).
  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;

    const schedule = (ms: number) => {
      if (cancelled) return;
      timer = window.setTimeout(() => {
        void tick();
      }, ms);
    };

    const tick = async () => {
      if (cancelled) return;
      const full =
        !hasConnectedRef.current ||
        phaseRef.current !== "ready" ||
        needsFullProbeRef.current;
      const outcome = await probeNow(full);
      if (cancelled) return;
      await applyOutcome(outcome);
      if (cancelled) return;
      if (outcome.kind === "ok") {
        schedule(READY_POLL_MS);
      } else {
        // Bounded exponential backoff: 1s, 2s, 4s, 8s, then 10s cap.
        // The screens show only this bounded countdown, never a
        // forever-growing elapsed time.
        needsFullProbeRef.current = true;
        const delay = retryDelayMs(attemptRef.current);
        attemptRef.current += 1;
        setRetryAttempt(attemptRef.current);
        nextRetryAtRef.current = Date.now() + delay;
        schedule(delay);
      }
    };

    void tick();
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [applyOutcome, probeNow]);

  // Bounded "next check in Xs" countdown for the error screens. Only
  // ticks while a non-ready screen is up; resets every attempt.
  useEffect(() => {
    if (phase === "ready") return;
    const update = () =>
      setNextRetryInSeconds(
        Math.max(0, Math.ceil((nextRetryAtRef.current - Date.now()) / 1000)),
      );
    update();
    const id = window.setInterval(update, 250);
    return () => window.clearInterval(id);
  }, [phase]);

  // A dropped SSE link after a healthy start gets an immediate full
  // probe: if the backend is really gone (or auth expired) the gate
  // takes over; if REST still answers, the app stays up untouched.
  const previousConnectedRef = useRef(connected);
  useEffect(() => {
    const wasConnected = previousConnectedRef.current;
    previousConnectedRef.current = connected;
    if (hasConnectedRef.current && wasConnected && !connected) {
      void probeNow(true).then(applyOutcome);
    }
  }, [connected, probeNow, applyOutcome]);

  const handleRetry = useCallback(() => {
    void probeNow(true, true).then(applyOutcome);
  }, [probeNow, applyOutcome]);

  const handleUseDifferentToken = useCallback(async () => {
    const token = await prompt({
      title: "Use a different token",
      description:
        "Paste the launch token from Abogen's startup link. You will be redirected to sign in and returned to this page.",
      confirmLabel: "Sign in",
      inputLabel: "Launch token",
      inputPlaceholder: "Paste token...",
      validateInput: (value) =>
        value.trim() ? null : "Enter the launch token.",
    });
    if (token?.trim()) {
      const next = `${window.location.pathname}${window.location.search}${window.location.hash}`;
      window.location.href = `/?t=${encodeURIComponent(token.trim())}&next=${encodeURIComponent(next)}`;
    }
  }, [prompt]);

  if (phase === "ready") {
    return <>{children({ connected, modelNotice })}</>;
  }
  if (phase === "unauthorized") {
    return (
      <UnauthorizedScreen
        detail={detail}
        retrying={retrying}
        attempt={retryAttempt}
        nextRetryInSeconds={nextRetryInSeconds}
        onRetry={handleRetry}
        onUseDifferentToken={() => void handleUseDifferentToken()}
      />
    );
  }
  if (phase === "lost") {
    return (
      <ConnectionLostScreen
        neverConnected={!hasConnected}
        detail={detail}
        fileOrigin={fileOrigin}
        retrying={retrying}
        attempt={retryAttempt}
        nextRetryInSeconds={nextRetryInSeconds}
        onRetry={handleRetry}
      />
    );
  }
  return (
    <LandingScreen
      phase={backendAnswered ? 1 : 0}
      fileOrigin={fileOrigin}
      attempt={retryAttempt}
    />
  );
}
