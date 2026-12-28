import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const readSrc = (path: string) =>
  readFileSync(new URL(`../${path}`, import.meta.url), "utf8");

test("route and inner-tab scroll positions use sessionStorage and manual history restoration", () => {
  const memory = readSrc("lib/scrollMemory.ts");
  const manager = readSrc("components/layout/ScrollManager.tsx");

  assert.ok(memory.includes("sessionStorage"), "scroll offsets live in sessionStorage");
  assert.ok(
    !memory.includes("localStorage"),
    "scroll offsets are scoped to the browser session/tab, not persisted forever",
  );
  assert.ok(
    memory.includes('"abogen.scrollPositions.v1"'),
    "scroll offsets use a namespaced storage key",
  );
  assert.ok(
    memory.includes("window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(map))"),
    "only numeric offsets are serialized",
  );
  assert.ok(
    memory.includes('addEventListener("scroll", handleScroll, { passive: true })'),
    "the scroll listener is passive",
  );
  assert.ok(
    memory.includes("window.performance.now()") &&
      memory.includes("RESTORE_WINDOW_MS"),
    "async page content retries restore for a short bounded window",
  );
  assert.ok(
    memory.includes("pagehide") && memory.includes("visibilitychange"),
    "the final offset is flushed when the tab is hidden or closed",
  );
  assert.ok(
    manager.includes('window.history.scrollRestoration = "manual"'),
    "native window scroll restoration is disabled so the custom scroller owns it",
  );
  assert.ok(
    manager.includes("location.pathname") && manager.includes("location.search"),
    "route changes activate the matching restored scroll key",
  );
});

test("every tabbed workspace remembers scroll position per inner tab", () => {
  const pages = [
    ["pages/VoicesPage.tsx", "useScrollMemoryKey(`voices:${tab}`)"],
    ["pages/ModelsPage.tsx", "useScrollMemoryKey(`models:${tab}`)"],
    ["pages/LibraryPage.tsx", "useScrollMemoryKey(`library:${statusFilter}`)"],
    ["pages/ActivityPage.tsx", "useScrollMemoryKey(`activity:${filter}`)"],
    ["pages/NewAudiobookPage.tsx", "useScrollMemoryKey(`new-book:${intakeTab}`)"],
  ];
  for (const [file, wiring] of pages) {
    const source = readSrc(file);
    assert.ok(source.includes(wiring), `${file} remembers each inner tab's scroll`);
  }
});

test("voice notices open the model setup pop-up instead of redirecting to Models", () => {
  const app = readSrc("App.tsx");
  assert.ok(app.includes("<ModelSetupProvider>"), "the global setup pop-up host wraps the app");

  const host = readSrc("components/models/ModelSetupProvider.tsx");
  assert.ok(host.includes("useModelSetup"), "surfaces can open the setup pop-up");
  assert.ok(
    host.includes("<LazyEngineDialog") || host.includes("<EngineDialog"),
    "the shared model setup dialog is reused (lazy-loaded)",
  );
  assert.ok(
    host.includes('queryKey: ["models-catalog"]') &&
      host.includes('queryKey: ["providers"]'),
    "installs refresh the same queries as the Models page",
  );
  assert.ok(
    host.includes("<LazyEngineLicenseAcceptanceModal") ||
      host.includes("<EngineLicenseAcceptanceModal"),
    "gated models keep the shared license gate inside the pop-up",
  );

  const catalog = readSrc("components/voices/VoiceCatalog.tsx");
  assert.ok(
    catalog.includes("providerVoiceNotice(group.provider)"),
    "the catalog derives notices from one shared capability helper",
  );
  assert.ok(
    catalog.includes("openEngineSetup(pid") &&
      catalog.includes("missingPresetVariantId"),
    "missing preset installs open the setup pop-up for the right engine",
  );
  assert.ok(
    catalog.includes("onDesignVoice") && catalog.includes("onCloneVoice"),
    "both design and clone actions are wired for models that support them",
  );

  const voices = readSrc("pages/VoicesPage.tsx");
  assert.ok(
    voices.includes("providerDeclaresCapability") &&
      voices.includes("cloningEngineSetUp"),
    "the clone tab notice reflects whether a cloning engine is actually ready",
  );
  assert.ok(
    voices.includes("openEngineSetup(cloningProvider.id)"),
    "the clone tab setup action opens the model pop-up",
  );

  const panel = readSrc("components/studio/BookSettingsPanel.tsx");
  assert.ok(
    panel.includes("useModelSetup") &&
      panel.includes("presentVoicePreviewFailure") &&
      panel.includes("openEngineSetup"),
    "preview failures open the missing model setup in place through the shared presenter",
  );
});
