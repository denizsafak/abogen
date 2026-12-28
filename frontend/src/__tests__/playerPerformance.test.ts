import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const readSrc = (path: string) =>
  readFileSync(new URL(`../${path}`, import.meta.url), "utf8");

function sliceBetween(source: string, startMarker: string, endMarker: string): string {
  const start = source.indexOf(startMarker);
  assert.notEqual(start, -1, `found ${startMarker}`);
  const end = source.indexOf(endMarker, start + startMarker.length);
  assert.notEqual(end, -1, `found ${endMarker} after ${startMarker}`);
  return source.slice(start, end);
}

const { apiFetch, apiBlob, keepaliveApiFetch, ApiError } = await import("../api/http.ts");

const STRUCTURED = {
  code: "gpu_fallback_required",
  message: "The GPU could not run this preview.",
  gpu_error: "CUDA error: initialization failed",
  estimated_cpu_seconds: 42,
};

test("apiFetch and apiBlob share CSRF headers and structured error promotion", async () => {
  const original = globalThis.fetch;
  const calls: Array<{ path: string; init: RequestInit }> = [];
  globalThis.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ path: String(input), init: init ?? {} });
    return new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  try {
    const result = await apiFetch<{ ok: boolean }>("/api/example", {
      method: "POST",
      headers: { "X-Custom": "kept" },
      body: JSON.stringify({ value: 1 }),
    });
    assert.equal(result.ok, true);
    const headers = new Headers(calls[0].init.headers);
    assert.equal(headers.get("X-Abogen-Client"), "1");
    assert.equal(headers.get("Content-Type"), "application/json");
    assert.equal(headers.get("X-Custom"), "kept");
    assert.equal(calls[0].init.credentials, "same-origin");

    const form = new FormData();
    form.append("field", "value");
    await apiFetch("/api/upload", { method: "POST", body: form });
    const formHeaders = new Headers(calls[1].init.headers);
    assert.equal(formHeaders.get("X-Abogen-Client"), "1");
    assert.equal(formHeaders.has("Content-Type"), false, "multipart upload keeps its boundary");

    globalThis.fetch = async () =>
      new Response(JSON.stringify({ detail: "legacy", error: STRUCTURED }), {
        status: 409,
        headers: { "Content-Type": "application/json" },
      });
    await assert.rejects(
      () => apiBlob("/api/voices/preview", { method: "POST" }),
      (err: unknown) => {
        assert.ok(err instanceof ApiError, "blob helper throws ApiError too");
        assert.equal(err.status, 409);
        assert.equal(err.message, STRUCTURED.message, "structured message wins for blobs");
        assert.deepEqual(err.detail, STRUCTURED, "structured detail survives for blobs");
        return true;
      },
    );
  } finally {
    globalThis.fetch = original;
  }
});

test("keepalive wrapper keeps the CSRF header, same-origin credentials and keepalive", async () => {
  const original = globalThis.fetch;
  const calls: Array<{ path: string; init: RequestInit }> = [];
  globalThis.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ path: String(input), init: init ?? {} });
    return new Response(null, { status: 204 });
  };
  try {
    keepaliveApiFetch("/api/progress", {
      method: "POST",
      body: JSON.stringify({ book_id: "book" }),
    });
    keepaliveApiFetch("/api/listen-only/sessions/session-1", { method: "DELETE" });
    assert.equal(calls.length, 2);
    const postHeaders = new Headers(calls[0].init.headers);
    assert.equal(postHeaders.get("X-Abogen-Client"), "1");
    assert.equal(postHeaders.get("Content-Type"), "application/json");
    assert.equal(calls[0].init.credentials, "same-origin");
    assert.equal(calls[0].init.keepalive, true);
    assert.equal(calls[0].init.method, "POST");

    const deleteHeaders = new Headers(calls[1].init.headers);
    assert.equal(deleteHeaders.get("X-Abogen-Client"), "1");
    assert.equal(deleteHeaders.has("Content-Type"), false, "DELETE has no JSON body header");
    assert.equal(calls[1].init.credentials, "same-origin");
    assert.equal(calls[1].init.keepalive, true);
    assert.equal(calls[1].init.method, "DELETE");
  } finally {
    globalThis.fetch = original;
  }
});

test("book player uses centralized keepalive requests and keeps unload cleanup intact", () => {
  const player = readSrc("lib/bookPlayer.tsx");
  const client = readSrc("api/client.ts");

  assert.ok(client.includes("export function keepaliveFetch"), "client exposes the shared keepalive helper");
  assert.ok(client.includes("keepaliveApiFetch(path, init)"), "client delegates header logic to http.ts");
  assert.ok(player.includes('keepaliveFetch("/api/progress"'), "progress flush uses the shared helper");
  assert.ok(player.includes("closeListenOnlySessionBestEffort"), "listen-only close remains explicit");
  assert.equal(/\bfetch\s*\(/.test(player), false, "book player has no raw fetch bypass");
  assert.equal(player.includes("sendBeacon"), false, "no sendBeacon fallback remains");

  const listenBlock = sliceBetween(
    player,
    "// Ephemeral SSE listener & tab-close cleanup",
    "// Auto-play active Listen Only sentence when ready",
  );
  assert.ok(listenBlock.includes('window.addEventListener("pagehide"'), "listen-only close runs on pagehide");
  assert.equal(listenBlock.includes("addEventListener(\"visibilitychange\""), false, "tab hide never closes listen-only");
  assert.ok(listenBlock.includes("closeSession();"), "unmount closes the server-side RAM session");

  const progressBlock = sliceBetween(
    player,
    "// Flush progress on pagehide / tab hide",
    "const pause = useCallback",
  );
  assert.ok(progressBlock.includes('window.addEventListener("pagehide"'), "progress flushes on pagehide");
  assert.ok(
    progressBlock.includes('document.addEventListener("visibilitychange"'),
    "progress flushes when the tab is hidden",
  );
  assert.ok(progressBlock.includes('keepaliveFetch("/api/progress"'), "progress uses keepalive fetch");
});

test("book player separates core state from the external playback clock", () => {
  const player = readSrc("lib/bookPlayer.tsx");

  assert.ok(player.includes("useSyncExternalStore"), "progress subscription uses an external clock store");
  assert.ok(player.includes("createPlayerClockStore"), "clock store is narrow and reusable");
  assert.ok(player.includes("createPlayerVolumeStore"), "volume store is isolated from core state");
  assert.ok(player.includes("export function useBookPlayerCore"), "stable core hook is exported");
  assert.ok(player.includes("export function useBookPlayerProgress"), "progress hook is exported");
  assert.ok(player.includes("export function useBookPlayerVolume"), "volume hook is exported");
  assert.ok(player.includes("export function useBookPlayer"), "public combined hook is preserved");
  assert.equal(player.includes("const [currentTime, setCurrentTime] = useState(0)"), false, "clock no longer lives in provider state");
  assert.equal(player.includes("const [volume, setVolume] = useState(1.0)"), false, "volume no longer lives in provider state");
  assert.ok(player.includes("if (!rafActiveRef.current) setPlaybackTime(nextTime)"), "native timeupdate no longer duplicates RAF updates");

  const coreBlock = sliceBetween(
    player,
    "const coreValue = useMemo<BookPlayerCoreValue>",
    "const progressContextValue = useMemo<BookPlayerProgressContextValue>",
  );
  for (const field of ["currentTime:", "listenSentenceTime", "sleepRemainingSec", "listenCursor,"]) {
    assert.equal(coreBlock.includes(field), false, `core context excludes high-frequency field ${field}`);
  }
  assert.ok(player.includes("progressLookup"), "progress lookup is pre-indexed");
  assert.ok(player.includes("byJobId") && player.includes("byAudioPath"), "job and audio path indices are built once");
  assert.equal(player.includes("Object.values(progressMap).find"), false, "no per-book linear progress scan");
});

test("stable pages use the core hook while player and reader subscribe to progress", () => {
  const library = readSrc("pages/LibraryPage.tsx");
  const detail = readSrc("pages/BookDetailPage.tsx");
  const bar = readSrc("components/player/BookPlayerBar.tsx");
  const reader = readSrc("pages/ReaderPage.tsx");
  const card = readSrc("components/books/BookCard.tsx");

  assert.ok(library.includes("useBookPlayerCore"), "LibraryPage uses the stable core hook");
  assert.equal(library.includes("useBookPlayer("), false, "LibraryPage no longer subscribes to the combined player context");
  assert.ok(detail.includes("useBookPlayerCore"), "BookDetailPage uses the stable core hook");
  assert.equal(detail.includes("useBookPlayer("), false, "BookDetailPage no longer subscribes to the combined player context");
  assert.ok(bar.includes("useBookPlayerCore") && bar.includes("useBookPlayerProgress"), "BookPlayerBar subscribes narrowly");
  assert.ok(reader.includes("useBookPlayerCore") && reader.includes("useBookPlayerProgress"), "ReaderPage subscribes narrowly");
  assert.ok(card.includes("React.memo"), "BookCard remains memoized");
  assert.ok(library.includes("sameBookCardData"), "LibraryPage reuses unchanged card models");
  assert.ok(library.includes("cardCacheRef"), "LibraryPage caches per-book card identities");
  assert.ok(library.includes("latestLibraryRef"), "cached callbacks read the latest player actions");
});

test("SSE events coalesce invalidations and keep event contracts", () => {
  const sse = readSrc("api/sse.ts");

  for (const eventName of [
    "job.progress",
    "job.status",
    "job.log",
    "job.artifact",
    "job.live_chunk",
    "library.changed",
    "ephemeral.sentence_state",
    "activity.changed",
    "preview.stage",
  ]) {
    assert.ok(sse.includes(`es.addEventListener("${eventName}"`), `preserves ${eventName} event contract`);
  }
  assert.ok(sse.includes("INVALIDATION_DELAY_MS = 300"), "burst invalidation delay is defined");
  assert.ok(sse.includes("INVALIDATION_MAX_WAIT_MS = 1000"), "continuous events still flush within a bounded wait");
  assert.ok(sse.includes("ACTIVITY_PROGRESS_REFRESH_MS = 1500"), "activity progress ticks refresh on a calm cadence");
  assert.ok(sse.includes("scheduleActivityProgressRefresh"), "progress ticks use the throttled schedule");
  assert.ok(sse.includes("scheduleLibraryRefresh"), "library/job completion events share one debounced refresh");
  assert.ok(sse.includes("scheduleJobKey"), "per-job queries are coalesced by key");
  assert.ok(sse.includes("invalidateLibrary(queryClient)"), "library refresh uses the shared invalidation helper");
  assert.ok(sse.includes("invalidateModels(queryClient)"), "model refresh uses the shared invalidation helper");
  assert.ok(sse.includes("invalidateProviders(queryClient)"), "provider refresh uses the shared invalidation helper");

  const statusBlock = sliceBetween(sse, "const handleStatus =", "const handleLibraryChanged =");
  assert.ok(statusBlock.includes("scheduleLibraryRefresh()"), "job.status schedules coalesced library refresh");
  assert.equal(statusBlock.includes("queryClient.invalidateQueries"), false, "job.status does not burst direct invalidations");

  const progressBlock = sliceBetween(sse, "const handleProgress =", "const handleStatus =");
  assert.ok(progressBlock.includes("setQueryData"), "job.progress patches cached jobs directly");
  assert.equal(progressBlock.includes("invalidateQueries"), false, "job.progress does not trigger refetches");

  const cleanup = sliceBetween(sse, "return () => {", "es.close();");
  assert.ok(cleanup.includes("invalidationTimer"), "coalescing timer is cleared on unmount");
  assert.ok(cleanup.includes("activityProgressTimer"), "activity throttle timer is cleared on unmount");

  const reader = readSrc("pages/ReaderPage.tsx");
  assert.ok(reader.includes("if (activeBook?.jobId === jobId) return false;"), "reader does not duplicate the player manifest poll");
  assert.equal(reader.includes("api.getJobChapters"), false, "reader uses manifest chapters without a second chapters poll loop");
  assert.ok(sse.includes('es.addEventListener("ephemeral.session_state"'), "subscribes to ephemeral.session_state");
  assert.ok(sse.includes('es.addEventListener("memory.changed"'), "subscribes to memory.changed");
});

test("preview controller and book player coordinate single-model pause and never stick loading", () => {
  const preview = readSrc("lib/voicePreviewPlayer.ts");
  const player = readSrc("lib/bookPlayer.tsx");
  const bar = readSrc("components/player/BookPlayerBar.tsx");

  assert.ok(
    preview.includes("runBeforePlayHook"),
    "preview controller awaits beforePlayHook with timeout",
  );
  const hookCall = preview.indexOf("await this.runBeforePlayHook()");
  const apiCall = preview.indexOf("api.previewVoice(");
  assert.ok(hookCall > 0 && hookCall < apiCall, "beforePlayHook runs before the preview API call");

  assert.ok(
    player.includes("abogen:ephemeral-session"),
    "book player reacts to server-side listen-only pause/preemption events",
  );
  assert.ok(
    player.includes('activeListenSentence.status === "pending"') &&
      player.includes('activeListenSentence.status === "generating"'),
    "listenWaiting never stays true for errored sentences",
  );
  assert.ok(
    player.includes("if (playing || waitingForChunk) void pause();"),
    "clicking a spinning play button cancels waiting state",
  );
  assert.ok(
    bar.includes("Pause loading"),
    "player bar labels the loading state as cancellable",
  );
  assert.ok(
    player.includes("if (!src || src !== listenBlobUrlRef.current) return;"),
    "listen-only audio onError ignores empty/stale src errors from cleanupListenAudio",
  );
  assert.ok(
    player.includes('if (!blobUrl || el.getAttribute("src") !== blobUrl)'),
    "listen-only auto-play never calls play() while sentence audio fetch is still in flight",
  );
});
