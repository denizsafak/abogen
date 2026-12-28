import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import test from "node:test";

/**
 * The toast state machine lives in `lib/toast.tsx` (the provider and the
 * surface need JSX in the same module). Node cannot import a `.tsx` file
 * directly, so the pure, JSX-free store region is extracted, type-stripped
 * and imported as a data URL. That keeps these tests exercising the real
 * shipped transitions instead of a copy.
 */
const source = readFileSync(new URL("../lib/toast.tsx", import.meta.url), "utf8");
const REGION_BEGIN = "/* #region toast-state-machine */";
const REGION_END = "/* #endregion toast-state-machine */";

async function loadStoreModule(): Promise<Record<string, unknown>> {
  const start = source.indexOf(REGION_BEGIN);
  const end = source.indexOf(REGION_END, start + REGION_BEGIN.length);
  assert.ok(start >= 0 && end > start, "toast.tsx must keep the state machine region markers");
  const region = source.slice(start + REGION_BEGIN.length, end);
  const js = stripTypeScriptTypes(region, { mode: "transform" });
  const encoded = Buffer.from(js, "utf8").toString("base64");
  return import(`data:text/javascript;base64,${encoded}`);
}

const storeModule = loadStoreModule();
const { createToastStore, MAX_VISIBLE_TOASTS } = (await storeModule) as {
  createToastStore: (options?: Record<string, unknown>) => any;
  MAX_VISIBLE_TOASTS: number;
};

function createClock() {
  let current = 0;
  let sequence = 0;
  const timers = new Map<number, { at: number; fn: () => void }>();
  return {
    now: () => current,
    setTimeout: (fn: () => void, ms: number) => {
      sequence += 1;
      timers.set(sequence, { at: current + ms, fn });
      return sequence;
    },
    clearTimeout: (handle: unknown) => {
      timers.delete(handle as number);
    },
    advance(ms: number) {
      const target = current + ms;
      for (;;) {
        let nextId: number | null = null;
        let nextAt = Infinity;
        for (const [id, timer] of timers) {
          if (timer.at <= target && (timer.at < nextAt || (timer.at === nextAt && id < nextId!))) {
            nextAt = timer.at;
            nextId = id;
          }
        }
        if (nextId === null) break;
        const due = timers.get(nextId)!;
        timers.delete(nextId);
        current = due.at;
        due.fn();
      }
      current = target;
    },
  };
}

function setup(options: Record<string, unknown> = {}) {
  const clock = createClock();
  const store = createToastStore({
    now: clock.now,
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clearTimeout,
    ...options,
  });
  const phases = () =>
    Object.fromEntries(
      store.getState().active.map((item: { id: string; phase: string }) => [item.id, item.phase]),
    );
  return { clock, store, phases };
}

test("state machine: entering -> visible -> exiting -> removed", () => {
  const { clock, store, phases } = setup();
  const id = store.toast({ title: "Saved", tone: "success" });

  assert.equal(MAX_VISIBLE_TOASTS, 4);
  assert.equal(phases()[id], "entering");
  assert.equal(store.getState().active.length, 1);

  store.markEntered(id);
  assert.equal(phases()[id], "visible");

  clock.advance(3999);
  assert.equal(phases()[id], "visible", "auto-dismiss must wait for the full duration");
  clock.advance(1);
  assert.equal(phases()[id], "exiting", "auto-dismiss starts the exit phase");
  assert.equal(store.getState().active.length, 1, "exiting toasts stay mounted");

  clock.advance(280);
  assert.equal(store.getState().active.length, 0, "fallback timeout removes the toast");
});

test("state machine: enter fallback promotes to visible without animationend", () => {
  const { clock, store, phases } = setup();
  const id = store.toast({ title: "Heads up" });
  assert.equal(phases()[id], "entering");
  clock.advance(280);
  assert.equal(phases()[id], "visible", "a missed animationend cannot wedge the toast");
});

test("state machine: dismiss during entering goes straight to exiting", () => {
  const { clock, store, phases } = setup();
  const id = store.toast({ title: "Working" });
  store.dismiss(id);
  assert.equal(phases()[id], "exiting");
  store.markEntered(id);
  assert.equal(phases()[id], "exiting", "a late animationend must not revive a dismissed toast");
  clock.advance(280);
  assert.equal(store.getState().active.length, 0);
});

test("state machine: pause and resume keep the remaining time", () => {
  const { clock, store, phases } = setup();
  const id = store.toast({ title: "Read me", durationMs: 4000 });
  store.markEntered(id);

  clock.advance(1000);
  store.pause(id);
  assert.equal(phases()[id], "paused");
  clock.advance(60_000);
  assert.equal(phases()[id], "paused", "paused toasts never auto-dismiss");

  store.resume(id);
  clock.advance(2999);
  assert.equal(phases()[id], "visible");
  clock.advance(1);
  assert.equal(phases()[id], "exiting");
});

test("state machine: visibility pause holds every active toast and restores them", () => {
  const { clock, store, phases } = setup();
  const first = store.toast({ title: "One", durationMs: 4000 });
  const second = store.toast({ title: "Two", durationMs: 4000 });
  store.markEntered(first);
  store.markEntered(second);

  store.pauseAll();
  assert.equal(phases()[first], "paused");
  assert.equal(phases()[second], "paused");
  clock.advance(60_000);
  assert.equal(store.getState().active.length, 2, "hidden documents must pause all timers");

  store.resumeAll();
  assert.equal(phases()[first], "visible");
  assert.equal(phases()[second], "visible");
  clock.advance(3999);
  assert.equal(store.getState().active.length, 2);
  clock.advance(1);
  assert.equal(phases()[first], "exiting");
});

test("state machine: resumeAll does not wake a hover-paused toast", () => {
  const { clock, store, phases } = setup();
  const id = store.toast({ title: "Hovered" });
  store.markEntered(id);
  store.pause(id);
  assert.equal(phases()[id], "paused");

  store.pauseAll();
  store.resumeAll();
  assert.equal(phases()[id], "paused", "hover pause stays owned by the pointer");
  clock.advance(60_000);
  assert.equal(phases()[id], "paused");

  store.resume(id);
  assert.equal(phases()[id], "visible");
});

test("state machine: toasts created while hidden settle paused and stay put", () => {
  const { clock, store, phases } = setup();
  store.pauseAll();
  const id = store.toast({ title: "Created in background" });
  clock.advance(280);
  assert.equal(phases()[id], "paused", "the enter fallback settles into paused");
  clock.advance(60_000);
  assert.equal(store.getState().active.length, 1);

  store.resumeAll();
  assert.equal(phases()[id], "visible");
});

test("dedupe: same dedupeKey updates in place and resets the timer", () => {
  const { clock, store, phases } = setup();
  const first = store.toast({ title: "Volume", description: "40%", dedupeKey: "volume" });
  store.markEntered(first);
  clock.advance(1000);

  const second = store.toast({
    title: "Volume",
    description: "60%",
    dedupeKey: "volume",
    progress: 0.6,
  });
  assert.equal(second, first, "the updated toast keeps its id");
  const record = store.getState().active[0];
  assert.equal(record.phase, "visible", "an update must not replay the enter animation");
  assert.equal(record.description, "60%");
  assert.equal(record.progress, 0.6);

  clock.advance(3999);
  assert.equal(phases()[first], "visible", "updating resets the auto-dismiss clock");
  clock.advance(1);
  assert.equal(phases()[first], "exiting");
});

test("dedupe: identical tone + title + description matches without a key", () => {
  const { store } = setup();
  const first = store.toast({ title: "Downloading", description: "book.mp3", progress: 0.1 });
  store.markEntered(first);

  const progress = store.toast({
    title: "Downloading",
    description: "book.mp3",
    progress: 0.55,
  });
  assert.equal(progress, first, "progress updates reuse the existing toast");
  assert.equal(store.getState().active.length, 1);
  assert.equal(store.getState().active[0].progress, 0.55);
  assert.equal(store.getState().active[0].phase, "visible");

  const different = store.toast({ title: "Downloading", description: "other.mp3" });
  assert.notEqual(different, first, "different content stacks a new toast");
  assert.equal(store.getState().active.length, 2);
});

test("dedupe: re-adding while exiting revives the same id without duplicates", () => {
  const { clock, store, phases } = setup();
  const id = store.toast({ title: "Sync", dedupeKey: "sync" });
  store.markEntered(id);
  store.dismiss(id);
  assert.equal(phases()[id], "exiting");

  const revived = store.toast({ title: "Sync again", dedupeKey: "sync" });
  assert.equal(revived, id);
  assert.equal(store.getState().active.length, 1, "no duplicate key or ghost toast");
  assert.equal(phases()[id], "visible");

  clock.advance(280);
  assert.equal(store.getState().active.length, 1, "the stale exit fallback must be cancelled");
});

test("queue: caps mounted toasts at 4 and promotes FIFO on unmount", () => {
  const { store, phases } = setup();
  const ids = ["A", "B", "C", "D", "E"].map((title) => store.toast({ title }));
  assert.equal(MAX_VISIBLE_TOASTS, 4);
  assert.deepEqual(
    store.getState().active.map((item: { title: string }) => item.title),
    ["A", "B", "C", "D"],
  );
  assert.deepEqual(
    store.getState().queue.map((item: { title: string }) => item.title),
    ["E"],
  );

  store.dismiss(ids[0]);
  assert.equal(store.getState().queue.length, 1, "exiting still occupies a slot");
  assert.equal(phases()[ids[0]], "exiting");

  store.markExited(ids[0]);
  assert.deepEqual(
    store.getState().active.map((item: { title: string }) => item.title),
    ["B", "C", "D", "E"],
  );
  assert.equal(store.getState().queue.length, 0);
  assert.equal(phases()[ids[4]], "entering", "the promoted toast enters normally");
});

test("queue: dedupe updates a queued toast in place", () => {
  const { store } = setup();
  ["A", "B", "C", "D"].forEach((title) => store.toast({ title }));
  store.toast({ title: "Queued", dedupeKey: "queued" });
  assert.equal(store.getState().queue.length, 1);

  const id = store.toast({ title: "Queued update", dedupeKey: "queued", progress: 0.4 });
  assert.equal(store.getState().queue.length, 1, "no duplicate queue entry");
  assert.equal(store.getState().queue[0].id, id);
  assert.equal(store.getState().queue[0].title, "Queued update");
  assert.equal(store.getState().queue[0].progress, 0.4);
});

test("dismissing a queued toast removes it without touching the visible stack", () => {
  const { store, phases } = setup();
  const ids = ["A", "B", "C", "D", "E"].map((title) => store.toast({ title }));
  store.dismiss(ids[4]);
  assert.equal(store.getState().queue.length, 0);
  assert.equal(store.getState().active.length, 4);
  assert.equal(phases()[ids[0]], "entering");
});

test("surface wiring: animation, FLIP and drag rules are in place", () => {
  const container = readFileSync(
    new URL("../components/ui/ToastContainer.tsx", import.meta.url),
    "utf8",
  );
  assert.ok(container.includes('item.phase === "entering"'), "enter animation is phase gated");
  assert.ok(container.includes('entering && "animate-toast-in"'), "enter class only while entering");
  assert.ok(container.includes("getBoundingClientRect"), "FLIP measures wrapper positions");
  assert.ok(container.includes("translate3d(0, ${deltaY}px, 0)"), "FLIP inverts the delta");
  assert.ok(container.includes("requestAnimationFrame"), "FLIP and dragging use rAF");
  assert.ok(container.includes("setPointerCapture"), "dragging captures the pointer");
  assert.ok(container.includes("touchAction: \"pan-y\""), "vertical page scroll stays available");
  assert.ok(container.includes("select-none"), "dragging never selects text");
  assert.ok(container.includes('role={item.tone === "error" ? "alert" : "status"}'), "live roles");
  assert.ok(container.includes("onKeyDown"), "focused toasts handle Escape");
  assert.ok(!container.includes("setDrag"), "pointermove never calls React setState");

  const css = readFileSync(new URL("../styles/globals.css", import.meta.url), "utf8");
  const enter = css.slice(css.indexOf("@keyframes toast-in"), css.indexOf("@keyframes toast-out"));
  const exit = css.slice(css.indexOf("@keyframes toast-out"), css.indexOf("@keyframes connection-ring"));
  for (const keyframes of [enter, exit]) {
    assert.ok(keyframes.includes("opacity"), "toast motion includes opacity");
    assert.ok(keyframes.includes("translate3d"), "toast motion stays on the compositor");
    assert.ok(!/(^|\s)(height|top|left|right|bottom|width):/m.test(keyframes), "no layout properties");
  }
  assert.ok(css.includes("will-change: transform, opacity"), "toast animations hint the compositor");
  const reduced = css.slice(css.indexOf("@media (prefers-reduced-motion: reduce)"));
  assert.ok(reduced.includes(".animate-toast-in"));
  assert.ok(reduced.includes(".animate-toast-out"));

  assert.ok(source.includes("visibilitychange"), "the provider listens for visibility changes");
  assert.ok(source.includes("document.hidden"), "hidden documents pause the stack");
  assert.ok(source.includes("MAX_VISIBLE_TOASTS = 4"), "the stack cap is explicit");
  assert.ok(source.includes('"entering" | "visible" | "paused" | "exiting" | "removed"'));
});

test("toast stack clears the player bar and mobile navigation with a safe-area offset", () => {
  const container = readFileSync(
    new URL("../components/ui/ToastContainer.tsx", import.meta.url),
    "utf8",
  );
  for (const marker of [
    'aria-label="Audiobook Player"',
    'aria-label="Mobile navigation"',
    "measureBottomBarInset",
    "useBottomBarInset",
    "ResizeObserver",
    "hasActiveBook",
    "useBookPlayerCore",
    "var(--space-4)",
    "env(safe-area-inset-bottom, 0px)",
    "calc(${bottomBarInset}px",
  ]) {
    assert.ok(container.includes(marker), `ToastContainer must provide ${marker}`);
  }
  assert.ok(!container.includes("bottom-20"), "no hardcoded legacy bottom offset over the player bar");
});
