import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { probeBackend, retryDelayMs } from "../lib/connection.ts";

function readSrc(relativePath: string): string {
  return readFileSync(new URL(relativePath, import.meta.url), "utf8");
}

type FakeFetch = (path: string, init?: RequestInit) => Promise<Response>;

function fakeResponse(ok: boolean, status: number): Response {
  return { ok, status } as Response;
}

test("probeBackend: healthy authorized backend answers both checks", async () => {
  const calls: string[] = [];
  let backendAnswered = false;
  const fetchFn: FakeFetch = async (path) => {
    calls.push(path);
    return fakeResponse(true, 200);
  };
  const outcome = await probeBackend({
    full: true,
    fetchFn: fetchFn as typeof fetch,
    onBackendAnswered: () => {
      backendAnswered = true;
    },
  });
  assert.deepEqual(outcome, { kind: "ok" });
  assert.equal(backendAnswered, true);
  assert.deepEqual(calls, ["/api/health", "/api/capabilities"]);
});

test("probeBackend: 401 from capabilities is unauthorized, not unreachable", async () => {
  const fetchFn: FakeFetch = async (path) =>
    path === "/api/health" ? fakeResponse(true, 200) : fakeResponse(false, 401);
  const outcome = await probeBackend({ full: true, fetchFn: fetchFn as typeof fetch });
  assert.equal(outcome.kind, "unauthorized");
});

test("probeBackend: network failure and static-server 404 are unreachable", async () => {
  const throwing: FakeFetch = async () => {
    throw new TypeError("Failed to fetch");
  };
  const network = await probeBackend({
    full: true,
    fetchFn: throwing as typeof fetch,
  });
  assert.equal(network.kind, "unreachable");

  const notFound: FakeFetch = async () => fakeResponse(false, 404);
  const missing = await probeBackend({
    full: true,
    fetchFn: notFound as typeof fetch,
  });
  assert.equal(missing.kind, "unreachable");
  assert.match(missing.kind === "unreachable" ? missing.message : "", /404/);
});

test("probeBackend: health-only mode does not call capabilities", async () => {
  const calls: string[] = [];
  const fetchFn: FakeFetch = async (path) => {
    calls.push(path);
    return fakeResponse(true, 200);
  };
  const outcome = await probeBackend({ fetchFn: fetchFn as typeof fetch });
  assert.deepEqual(outcome, { kind: "ok" });
  assert.deepEqual(calls, ["/api/health"]);
});

test("probeBackend: AbortError reports timedOut=true", async () => {
  const fetchFn: FakeFetch = async () => {
    const err = new Error("Aborted");
    err.name = "AbortError";
    throw err;
  };
  const outcome = await probeBackend({ fetchFn: fetchFn as typeof fetch });
  assert.equal(outcome.kind, "unreachable");
  if (outcome.kind === "unreachable") {
    assert.equal(outcome.timedOut, true);
  }
});

test("retry backoff is exponential and bounded (no forever-counting)", () => {
  assert.deepEqual(
    [0, 1, 2, 3, 4, 5, 20].map((attempt) => retryDelayMs(attempt)),
    [1000, 2000, 4000, 8000, 10000, 10000, 10000],
  );
  const screens = readSrc("../components/layout/ConnectionScreens.tsx");
  assert.ok(screens.includes("next check in"), "screens show the bounded countdown");
  assert.ok(!screens.includes("(${elapsed}s)"), "screens must not show an ever-growing elapsed counter");
  assert.ok(!screens.includes("Still connecting ("), "landing hint must not count seconds forever");
});

test("connection gate replaces the shell until the backend answers", () => {
  const gate = readSrc("../components/layout/ConnectionGate.tsx");
  assert.ok(gate.includes("probeBackend"), "gate must probe the backend");
  assert.ok(gate.includes("children({ connected, modelNotice })"), "gate must only render the app when ready");
  assert.ok(gate.includes("invalidateQueries"), "gate must refresh cached failures on recovery");

  const screens = readSrc("../components/layout/ConnectionScreens.tsx");
  for (const marker of [
    "Cannot connect to Abogen",
    "Connection lost",
    "Sign-in required",
    "Try again now",
    "Use a different token",
    "ReconnectingNote",
  ]) {
    assert.ok(screens.includes(marker), `connection screens must include ${marker}`);
  }

  const app = readSrc("../App.tsx");
  assert.ok(app.includes("<ConnectionGate>"), "app must mount the connection gate around the router");
  assert.ok(app.includes("<ToastContainer />"), "toasts must render at the root (visible over gate screens)");
});

test("toasts are minimal with no colored outlines", () => {
  const container = readSrc("../components/ui/ToastContainer.tsx");
  assert.ok(!container.includes("rgba(239, 68, 68"), "error toast must not use a red outline");
  assert.ok(!container.includes("rgba(16, 185, 129"), "success toast must not use a green outline");
  assert.ok(
    container.includes("border-[var(--c-border)]"),
    "all toasts share the one neutral border",
  );
  assert.ok(container.includes("ToastGlyph"), "tone is carried by a small glyph chip");
  assert.ok(container.includes("onMouseEnter"), "hover pauses auto-dismiss");

  const css = readSrc("../styles/globals.css");
  assert.ok(css.includes("@keyframes toast-out"), "toast exit animation must exist");
  const reduced = css.slice(css.indexOf("@media (prefers-reduced-motion: reduce)"));
  assert.ok(reduced.includes(".animate-toast-out"), "reduced motion must cover toast exit");
  assert.ok(reduced.includes(".connection-ring"), "reduced motion must cover the landing ring");
});
