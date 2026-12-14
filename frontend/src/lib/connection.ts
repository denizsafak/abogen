/**
 * Backend reachability probing for the connection gate.
 *
 * The gate must distinguish three situations that look identical to a
 * plain `fetch` failure in the pages:
 * - ok: the Abogen backend answered and this browser may use its API.
 * - unauthorized: a backend answered, but the session cookie is missing
 *   or stale (HTTP 401). The app would otherwise load its shell and fail
 *   every data call (the classic "raw UI in a fresh browser" symptom).
 * - unreachable: nothing Abogen-shaped answered - connection refused,
 *   a static file server returning 404 for /api/*, or the UI opened from
 *   a local file where relative API URLs cannot resolve.
 *
 * `/api/health` is exempt from auth and proves a server is there;
 * `/api/capabilities` proves this browser is allowed to use it. A
 * health-only probe is enough for cheap periodic rechecks while the
 * app is running.
 */

export type ProbeOutcome =
  | { kind: "ok" }
  | { kind: "unauthorized"; message: string }
  | { kind: "unreachable"; message: string; timedOut?: boolean };

export interface ProbeOptions {
  /** Full check (health + authorized capabilities) vs health only. */
  full?: boolean;
  /** Per-request timeout in ms (default 3000). */
  timeoutMs?: number;
  /** Injectable fetch for tests; defaults to the global fetch. */
  fetchFn?: typeof fetch;
  /** Called once the backend answered the health check. */
  onBackendAnswered?: () => void;
}

async function fetchWithTimeout(
  fetchFn: typeof fetch,
  path: string,
  timeoutMs: number,
): Promise<Response> {
  const controller = new AbortController();
  const timer = globalThis.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetchFn(path, {
      credentials: "same-origin",
      cache: "no-store",
      headers: { "X-Abogen-Client": "1" },
      signal: controller.signal,
    });
  } finally {
    globalThis.clearTimeout(timer);
  }
}

function outcomeForStatus(status: number): ProbeOutcome {
  if (status === 401) {
    return {
      kind: "unauthorized",
      message: "The backend answered but this browser is not signed in (HTTP 401).",
    };
  }
  if (status === 404) {
    return {
      kind: "unreachable",
      message: "No Abogen backend answered at this address (HTTP 404).",
    };
  }
  return {
    kind: "unreachable",
    message: `The backend returned an unexpected response (HTTP ${status}).`,
  };
}

function describeError(error: unknown): string {
  if (error instanceof Error && error.name === "AbortError") {
    return "The backend did not answer in time.";
  }
  if (error instanceof Error && error.message) return error.message;
  return "Network error.";
}

async function probeOne(
  fetchFn: typeof fetch,
  path: string,
  timeoutMs: number,
): Promise<ProbeOutcome> {
  let response: Response;
  try {
    response = await fetchWithTimeout(fetchFn, path, timeoutMs);
  } catch (error) {
    const timedOut = error instanceof Error && error.name === "AbortError";
    return { kind: "unreachable", message: describeError(error), timedOut };
  }
  if (!response.ok) return outcomeForStatus(response.status);
  return { kind: "ok" };
}

/**
 * Probe the backend. With `full`, verifies both reachability and API
 * authorization; without it, only reachability (health).
 */
export async function probeBackend(options: ProbeOptions = {}): Promise<ProbeOutcome> {
  const fetchFn = options.fetchFn ?? fetch;
  const timeoutMs = options.timeoutMs ?? 12000;

  const health = await probeOne(fetchFn, "/api/health", timeoutMs);
  if (health.kind !== "ok") return health;
  options.onBackendAnswered?.();
  if (!options.full) return { kind: "ok" };
  return probeOne(fetchFn, "/api/capabilities", timeoutMs);
}

/**
 * Delay before the next probe after `attempt` consecutive failures:
 * exponential backoff from 1s doubling to a 10s cap. Bounded by design -
 * before this, the gate rechecked every second forever and the screens
 * showed an ever-growing elapsed counter ("Checking again (80s)"),
 * which reads as broken even though retries were happening.
 */
export function retryDelayMs(attempt: number, baseMs = 1000, capMs = 10000): number {
  const exponent = Math.min(Math.max(attempt, 0), 20);
  return Math.min(capMs, baseMs * 2 ** exponent);
}

/** True when the page itself was not served over http(s) (for example file://). */
export function isNonHttpOrigin(locationLike: Location): boolean {
  return locationLike.protocol !== "http:" && locationLike.protocol !== "https:";
}
