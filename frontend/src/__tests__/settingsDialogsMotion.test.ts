import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";
import type { SettingSchemaItem } from "../api/types.ts";
import {
  formatSettingValue,
  isModifiedFromDefault,
  isSettingVisible,
  parseTextSettingValue,
  settingValuesEqual,
  validateSettingValue,
} from "../lib/settingsCore.ts";
import { MOTION } from "../lib/motion.ts";
import {
  invalidateActivity,
  invalidateLibrary,
  invalidateModels,
  invalidateProviders,
  invalidateVoices,
} from "../lib/queryInvalidation.ts";

function readSrc(relativePath: string): string {
  return readFileSync(new URL(relativePath, import.meta.url), "utf8");
}

function sourceFiles(dir: URL): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = new URL(`${entry.name}${entry.isDirectory() ? "/" : ""}`, dir);
    if (entry.isDirectory()) out.push(...sourceFiles(full));
    else if (/\.(ts|tsx)$/.test(entry.name)) out.push(full.pathname);
  }
  return out;
}

function makeItem(overrides: Partial<SettingSchemaItem>): SettingSchemaItem {
  return {
    key: "speed",
    type: "float",
    default: 1.0,
    min_value: 0.5,
    max_value: 3.0,
    valid_values: null,
    scope: "all",
    category: "voice",
    widget: "slider",
    description: "Speech speed",
    label: "Speed",
    ...overrides,
  };
}

test("settingsCore evaluates shared visible_when dependency rules", () => {
  const merge = makeItem({
    key: "merge_chapters_at_end",
    type: "bool",
    default: true,
    valid_values: null,
    widget: "toggle",
    visible_when: { key: "save_chapters_separately", equals: true },
  });
  assert.equal(isSettingVisible(merge, { save_chapters_separately: true }), true);
  assert.equal(isSettingVisible(merge, { save_chapters_separately: false }), false);
  assert.equal(isSettingVisible(merge, {}), false);

  const format = makeItem({
    key: "subtitle_format",
    type: "str",
    default: "ass_centered_narrow",
    valid_values: ["srt", "ass_centered_narrow"],
    visible_when: { key: "subtitle_mode", not_equals: "Disabled" },
  });
  assert.equal(isSettingVisible(format, { subtitle_mode: "Disabled" }), false);
  assert.equal(isSettingVisible(format, { subtitle_mode: "Sentence + Comma" }), true);

  const plain = makeItem({});
  assert.equal(isSettingVisible(plain, {}), true, "settings without a rule always show");
});

test("settingsCore validates values against the schema (type, range, allowed values)", () => {
  const speed = makeItem({});
  assert.equal(validateSettingValue(speed, 1.25), null);
  assert.match(validateSettingValue(speed, 9) ?? "", /at most 3/);
  assert.match(validateSettingValue(speed, 0.1) ?? "", /at least 0\.5/);
  assert.match(validateSettingValue(speed, "fast") ?? "", /must be a number/);

  const port = makeItem({ key: "web_port", type: "int", default: 8808, min_value: 1024, max_value: 65535, widget: "number" });
  assert.equal(validateSettingValue(port, 8808), null);
  assert.match(validateSettingValue(port, 88.5) ?? "", /whole number/);
  assert.match(validateSettingValue(port, 80) ?? "", /at least 1024/);

  const theme = makeItem({
    key: "theme",
    type: "str",
    default: "system",
    min_value: null,
    max_value: null,
    valid_values: ["system", "dark", "light"],
    widget: "select",
    label: "Theme",
  });
  assert.equal(validateSettingValue(theme, "dark"), null);
  assert.match(validateSettingValue(theme, "neon") ?? "", /must be one of/);

  const toggle = makeItem({ key: "use_gpu", type: "bool", default: true, min_value: null, max_value: null, widget: "toggle" });
  assert.equal(validateSettingValue(toggle, false), null);
  assert.match(validateSettingValue(toggle, "yes") ?? "", /on or off/);

  const list = makeItem({ key: "favorite_voices", type: "list", default: [], min_value: null, max_value: null, widget: "list" });
  assert.equal(validateSettingValue(list, ["a", "b"]), null);
  assert.match(validateSettingValue(list, "a") ?? "", /must be a list/);
});

test("settingsCore parses deferred text input and rejects invalid text", () => {
  const port = makeItem({ key: "web_port", type: "int", default: 8808, min_value: 1024, max_value: 65535, widget: "number" });
  assert.deepEqual(parseTextSettingValue(port, "9000"), { ok: true, value: 9000 });
  assert.equal(parseTextSettingValue(port, "abc").ok, false);
  assert.equal(parseTextSettingValue(port, "12.5").ok, false);
  assert.equal(parseTextSettingValue(port, "80").ok, false);

  const speed = makeItem({});
  assert.deepEqual(parseTextSettingValue(speed, "1.25"), { ok: true, value: 1.25 });
  assert.equal(parseTextSettingValue(speed, "").ok, false);

  const folder = makeItem({ key: "output_folder", type: "str", default: "", min_value: null, max_value: null, widget: "folder" });
  assert.deepEqual(parseTextSettingValue(folder, "/books/out"), { ok: true, value: "/books/out" });
});

test("settingsCore equality, default comparison and formatting", () => {
  assert.equal(settingValuesEqual([1, 2], [1, 2]), true);
  assert.equal(settingValuesEqual([1, 2], [2, 1]), false);
  assert.equal(settingValuesEqual({ a: 1 }, { a: 1 }), true);
  assert.equal(settingValuesEqual("a", "a"), true);

  const speed = makeItem({});
  assert.equal(isModifiedFromDefault(speed, 1.0), false);
  assert.equal(isModifiedFromDefault(speed, 1.25), true);
  assert.equal(isModifiedFromDefault(speed, undefined), false);

  const toggle = makeItem({ key: "use_gpu", type: "bool", default: true, min_value: null, max_value: null, widget: "toggle" });
  assert.equal(formatSettingValue(toggle, true), "On");
  assert.equal(formatSettingValue(toggle, false), "Off");

  const theme = makeItem({
    key: "theme",
    type: "str",
    default: "system",
    min_value: null,
    max_value: null,
    valid_values: ["system", "dark", "light"],
    option_labels: { dark: "Dark" },
    widget: "select",
  });
  assert.equal(formatSettingValue(theme, "dark"), "Dark");
  assert.equal(formatSettingValue(speed, ""), "None");
});

test("motion tokens stay in sync between CSS and the JS mirror", () => {
  const css = readSrc("../styles/globals.css");
  for (const [token, ms] of [
    ["--duration-fast", MOTION.fast],
    ["--duration-normal", MOTION.normal],
    ["--duration-slow", MOTION.slow],
  ] as const) {
    assert.ok(
      css.includes(`${token}: ${ms}ms`),
      `globals.css must define ${token}: ${ms}ms to match lib/motion.ts`,
    );
  }
  assert.ok(css.includes("--ease-in-out:"), "shared easing tokens must include ease-in-out");
  for (const animationClass of [
    "animate-modal-in",
    "animate-modal-out",
    "animate-backdrop-in",
    "animate-backdrop-out",
    "animate-drawer-left-in",
    "animate-drawer-left-out",
    "animate-dropdown-out",
  ]) {
    assert.ok(css.includes(`.${animationClass}`), `globals.css must define .${animationClass}`);
  }
  const reducedMotion = css.slice(css.indexOf("@media (prefers-reduced-motion: reduce)"));
  assert.ok(reducedMotion.includes(".animate-modal-in"), "reduced motion must cover modal entrances");
  assert.ok(reducedMotion.includes(".animate-drawer-left-in"), "reduced motion must cover drawer entrances");
});

test("no operating-system dialogs remain; the shared dialog system replaces them", () => {
  const srcRoot = new URL("../", import.meta.url);
  for (const file of sourceFiles(srcRoot)) {
    if (file.endsWith("settingsDialogsMotion.test.ts")) continue;
    const text = readFileSync(file, "utf8");
    assert.ok(!/window\.(confirm|alert|prompt)\s*\(/.test(text), `${file} must use the shared Dialog`);
  }
  const dialog = readSrc("../components/ui/Dialog.tsx");
  for (const marker of ["DialogProvider", "useDialog", "destructive", "ModalFooter"]) {
    assert.ok(dialog.includes(marker), `Dialog.tsx must provide ${marker}`);
  }
  const modal = readSrc("../components/ui/Modal.tsx");
  for (const marker of ["ModalFooter", "modalStack", "data-autofocus", "animate-modal-in", "animate-modal-out"]) {
    assert.ok(modal.includes(marker), `Modal.tsx must provide ${marker}`);
  }
});

test("settings UI uses the shared store with instant apply and no page Save button", () => {
  const settingsPage = readSrc("../pages/SettingsPage.tsx");
  assert.ok(!settingsPage.includes("window.confirm"), "Settings must use the shared dialog");
  assert.ok(!settingsPage.includes("saveChanges"), "Settings must not render a Save button");
  assert.ok(!settingsPage.includes("setDraftValues"), "Settings must not keep a draft copy");
  assert.ok(settingsPage.includes("useSettings"), "Settings must read/write the shared store");
  assert.ok(settingsPage.includes("useDialog"), "Settings reset must use the shared dialog");

  const primitives = readSrc("../components/ui/primitives.tsx");
  assert.ok(primitives.includes("visible = true"), "restore button must support reserved-space visibility");
  assert.ok(primitives.includes("opacity-0"), "hidden restore state must fade out in place");
  assert.ok(primitives.includes("duration-[var(--duration-normal)]"), "restore icon motion must use shared tokens");
  assert.ok(primitives.includes("motion-reduce:transition-none"), "restore icon motion must respect reduced motion");

  const field = readSrc("../components/settings/SettingsField.tsx");
  assert.ok(field.includes("RestoreDefaultButton"), "modified settings show the shared restore button");
  assert.ok(field.includes("visible={modified}"), "settings fields must always mount the restore slot (stable height)");
  assert.ok(field.includes("DeferredValueInput"), "text settings use deferred Save/Cancel");
  assert.ok(field.includes("CommitSlider"), "slider settings commit on adjustment end");

  const panel = readSrc("../components/studio/BookSettingsPanel.tsx");
  assert.ok(panel.includes("RestoreDefaultButton"), "New page uses the shared restore button");
  assert.ok(panel.includes("visible={customized}"), "New page fields must reserve the restore slot (stable height)");
  assert.ok(!panel.includes("customBadge"), "New page must not hand-roll the Custom reset");

  const store = readSrc("../lib/settings.tsx");
  for (const marker of ["validateSettingValue", "dedupeKey", "rolled back"]) {
    assert.ok(store.includes(marker), `store handles ${marker}`);
  }
  assert.ok(store.includes("queryClient.setQueryData"), "store broadcasts through the shared cache");

  const toast = readSrc("../lib/toast.tsx");
  assert.ok(toast.includes("dedupeKey"), "toasts support in-place deduped updates");
});

test("shared invalidation helpers refresh every canonical query key group", async () => {
  const cases: Array<[typeof invalidateModels, string[]]> = [
    [invalidateModels, ["models-catalog", "models-status", "models-memory", "model-storage"]],
    [invalidateProviders, ["providers"]],
    [
      invalidateVoices,
      ["providers", "voice-profiles", "cloned-voices", "designed-voices", "speaker-configs"],
    ],
    [invalidateActivity, ["activity", "activity-summary", "jobs"]],
    [
      invalidateLibrary,
      ["library-books", "book-folders", "folder-books", "jobs", "progress"],
    ],
  ];
  for (const [invalidate, expected] of cases) {
    const calls: unknown[] = [];
    const client = {
      invalidateQueries: async (filters: { queryKey: unknown[] }) => {
        calls.push(filters.queryKey[0]);
      },
    };
    await invalidate(client as never);
    assert.deepEqual(calls, expected);
  }
});

test("shared foundation exposes accessible primitives, overlay layering and lazy routes", () => {
  const stack = readSrc("../lib/overlayStack.ts");
  for (const marker of ["useOverlayLayer", "isTopmostOverlay", "trapTabKey", "Escape"]) {
    assert.ok(stack.includes(marker), `overlayStack must provide ${marker}`);
  }

  const modal = readSrc("../components/ui/Modal.tsx");
  assert.ok(modal.includes("useOverlayLayer"), "Modal registers on the shared overlay stack");
  assert.ok(modal.includes("isTopmostOverlay"), "only the topmost modal traps Tab");
  assert.ok(!modal.includes("const modalStack: string[]"), "Modal uses the shared stack");
  for (const file of ["../components/ui/Dropdown.tsx", "../components/ui/primitives.tsx"]) {
    const source = readSrc(file);
    assert.ok(
      !source.includes('window.addEventListener("keydown"'),
      `${file} delegates Escape to the shared overlay stack`,
    );
  }

  const primitives = readSrc("../components/ui/primitives.tsx");
  for (const marker of [
    'role="progressbar"',
    "aria-valuemin",
    "aria-valuemax",
    "aria-valuenow",
    "aria-valuetext",
    "export function ButtonLink",
  ]) {
    assert.ok(primitives.includes(marker), `primitives must provide ${marker}`);
  }

  const shell = readSrc("../components/layout/AppShell.tsx");
  for (const marker of [
    'id="main-content"',
    "Skip to main content",
    'role="dialog"',
    'aria-modal="true"',
    "useScrollLock",
    "useOverlayLayer",
    "aria-current",
    "bg-[var(--c-success)]",
    "bg-[var(--c-warning)]",
  ]) {
    assert.ok(shell.includes(marker), `AppShell must provide ${marker}`);
  }
  assert.ok(!shell.includes("<h1"), "the global header must not duplicate the page h1");
  assert.ok(shell.includes('to: "/models"'), "the sidebar still includes Models");
  assert.ok(shell.includes('queryKey: ["models-memory"]'), "sidebar memory query stays shared");

  const palette = readSrc("../components/layout/CommandPalette.tsx");
  for (const marker of [
    'role="combobox"',
    'role="listbox"',
    "aria-activedescendant",
    "STRINGS.nav.models",
    "useDialog",
    "invalidateActivity",
  ]) {
    assert.ok(palette.includes(marker), `CommandPalette must provide ${marker}`);
  }

  const app = readSrc("../App.tsx");
  assert.ok(app.includes("lazy("), "route pages are lazy loaded");
  assert.ok(app.includes("<Suspense"), "lazy routes render behind Suspense");
  assert.ok(app.includes("<ModelSetupProvider>"), "ModelSetupProvider still wraps the routes");
  assert.ok(app.includes("<ConnectionGate>"), "ConnectionGate still wraps the app");

  const browser = readSrc("../components/FileBrowserModal.tsx");
  assert.ok(browser.includes('role="listbox"'), "directory list keeps listbox semantics");
  assert.ok(browser.includes('role="option"'), "directory entries are listbox options");
  assert.ok(!browser.includes('role="option"\n                    aria-selected={selected || focused}'));
  const picker = readSrc("../components/FolderPicker.tsx");
  assert.equal((picker.match(/<Button\b/g) ?? []).length, 1, "FolderPicker has one trigger button");
  assert.ok(!picker.includes("<button"), "FolderPicker has no duplicate raw trigger");
});

test("settings and studio surfaces expose loading, error, accessible and touch states", () => {
  const settings = readSrc("../pages/SettingsPage.tsx");
  const searchResults = readSrc("../pages/settings/SettingsSearchResults.tsx");
  for (const marker of [
    "LoadingState",
    "Could not load settings",
    "TOOL_SEARCH_ITEMS",
    "SettingsSearchResults",
    "EmptyState",
    'aria-current={active ? "page" : undefined}',
    "ds-focus",
  ]) {
    assert.ok(settings.includes(marker), `SettingsPage must provide ${marker}`);
  }
  assert.ok(searchResults.includes("ButtonLink"), "SettingsSearchResults must use ButtonLink for tool jumps");
  assert.ok(!settings.includes("custom:ai-cleanup-test"), "custom search tools jump to sections instead of duplicating controls");
  assert.ok(!settings.includes('sectionLabel: "Audio"'), "search labels derive from the registry sections");
  assert.ok(!settings.includes("border-amber-500"), "settings banners use semantic tokens");

  const backup = readSrc("../pages/settings/BackupCategory.tsx");
  assert.ok(backup.includes("<Alert"), "BackupCategory uses the shared Alert banner");
  assert.ok(backup.includes("Custom voice mixes"), "imported sections use human labels");
  assert.ok(backup.includes("migrated_from_version < CURRENT_BACKUP_VERSION"), "migration text only appears for older backups");

  const system = readSrc("../pages/settings/SystemCategory.tsx");
  assert.ok(system.includes("destructive: true"), "clear cache uses a destructive confirmation");
  assert.ok(!system.includes("Licenses &amp; terms"), "licenses section is removed from System settings");
  assert.ok(!system.includes("ENGINE_LICENSES"), "System settings no longer lists engine licenses");
  assert.ok(!system.includes("Downloaded models and voices are kept"), "clear cache copy matches the backend cache behavior");

  const folders = readSrc("../pages/settings/FoldersCategory.tsx");
  for (const marker of ["LoadingState", "restoreIntegrationField", "BookFoldersManager", "aria-labelledby"]) {
    assert.ok(folders.includes(marker), `FoldersCategory must provide ${marker}`);
  }
  assert.ok(!folders.includes("FolderPicker"), "FoldersCategory delegates folder picking to BookFoldersManager");
  assert.ok(!folders.includes("addBookFolder"), "FoldersCategory delegates adding folders to BookFoldersManager");
  assert.ok(!folders.includes("removeBookFolder"), "FoldersCategory delegates removing folders to BookFoldersManager");

  const bookFolders = readSrc("../components/books/BookFoldersManager.tsx");
  for (const marker of [
    "Could not load book folders",
    "Could not add folder",
    "Could not remove folder",
    "invalidateLibrary",
    "destructive: true",
    "FolderPicker",
    "No book folders selected yet.",
  ]) {
    assert.ok(bookFolders.includes(marker), `BookFoldersManager must provide ${marker}`);
  }

  const pronunciations = readSrc("../pages/settings/PronunciationsCategory.tsx");
  for (const marker of ["EmptyState", "CopyButton", "<Alert", "<ul", "<li", "option_labels", "aria-busy"]) {
    assert.ok(pronunciations.includes(marker), `PronunciationsCategory must provide ${marker}`);
  }
  assert.ok(!pronunciations.includes("PRONUNCIATION_LANGS"), "pronunciation language options come from the registry");

  const llm = readSrc("../components/settings/LlmSetupGuide.tsx");
  for (const marker of ["testing", "CopyButton", "aria-live=\"polite\"", "Cleaned output"]) {
    assert.ok(llm.includes(marker), `LlmSetupGuide must provide ${marker}`);
  }

  const deferred = readSrc("../components/settings/DeferredValueInput.tsx");
  assert.ok(deferred.includes("var(--c-danger)"), "deferred input errors use the danger token");

  const field = readSrc("../components/settings/SettingsField.tsx");
  assert.ok(field.includes("tabular-nums"), "numeric setting readouts use tabular numbers");
  assert.ok(field.includes("formatNumericValue"), "slider values and presets share one formatter");

  const studio = readSrc("../pages/NewAudiobookPage.tsx");
  const calibreTab = readSrc("../components/studio/CalibreCatalogTab.tsx");
  const speakersModal = readSrc("../components/studio/BookSpeakersModal.tsx");
  assert.ok(!studio.includes("role=\"button\""), "the upload dropzone no longer nests buttons inside role=button");
  for (const marker of [
    "prefersReducedMotion",
    "detectSpeakers",
    "CalibreCatalogTab",
    "BookSpeakersModal",
    "aria-label=\"Book or article title\"",
    "aria-label=\"Book text\"",
  ]) {
    assert.ok(studio.includes(marker), `NewAudiobookPage must provide ${marker}`);
  }
  for (const marker of ["EmptyState", "LoadingState", "ButtonLink", "aria-label=\"Search Calibre books or authors\""]) {
    assert.ok(calibreTab.includes(marker), `CalibreCatalogTab must provide ${marker}`);
  }
  for (const marker of ["label=\"Multi-speaker dialogue mode\"", "Could not detect speakers"]) {
    assert.ok(speakersModal.includes(marker), `BookSpeakersModal must provide ${marker}`);
  }

  const staged = readSrc("../components/studio/StagedBookCard.tsx");
  for (const marker of ["coverError", "Uploading cover image", "Edit title and author", "handleCoverFile", "ds-focus", "min-h-11"]) {
    assert.ok(staged.includes(marker), `StagedBookCard must provide ${marker}`);
  }

  const chapters = readSrc("../components/studio/ChapterEditorModal.tsx");
  assert.ok(chapters.includes('role="grid"'), "chapter list uses valid grid semantics");
  assert.ok(!chapters.includes('role="option"'), "chapter rows are not ARIA options");
  for (const marker of ["requestClose", "Discard chapter changes?", "saveError", "previewError", "min-h-11", "setPreviewError"]) {
    assert.ok(chapters.includes(marker), `ChapterEditorModal must provide ${marker}`);
  }

  const panel = readSrc("../components/studio/BookSettingsPanel.tsx");
  assert.ok(!panel.includes('role="button"'), "the voice card no longer nests the preview button inside role=button");
  assert.ok(
    !panel.includes('aria-label={settingLabel("tts_model", "Model")}'),
    "the New page has no duplicate Voice Model selector; models live on the Models page",
  );
  assert.ok(panel.includes("saved global value"), "restore-to-default semantics are clarified");
});

test("connection screens, setup modal exit and EngineAboutModal stay accessible and semantic", () => {
  const screens = readSrc("../components/layout/ConnectionScreens.tsx");
  assert.ok(
    screens.includes("bg-[var(--c-success-soft)]") &&
      screens.includes("text-[var(--c-success)]"),
    "connection progress checks use the semantic success tokens",
  );
  assert.ok(
    !/(?:bg|text|border)-(?:red|amber|emerald|green|yellow)-[0-9]/.test(screens),
    "connection screens keep no raw palette classes",
  );
  assert.ok(
    screens.includes('role="status"') && screens.includes('aria-live="polite"'),
    "ReconnectingNote announces its status through aria-live",
  );
  assert.ok(
    !screens.includes("paste its token below") &&
      !screens.includes("paste the token above"),
    "sign-in copy points to the Use a different token dialog instead of a stale position",
  );
  assert.ok(
    screens.includes("Enter sign-in code"),
    "sign-in copy names the sign-in code dialog action",
  );

  const host = readSrc("../components/models/ModelSetupProvider.tsx");
  assert.ok(
    host.includes("lastEngine") &&
      host.includes("if (dialogEngine) setLastEngine(dialogEngine)"),
    "ModelSetupProvider remembers the last engine for the closing animation",
  );
  assert.ok(
    host.includes("engine={resolvedEngine}") &&
      host.includes("open={open && dialogEngine !== null}"),
    "EngineDialog stays mounted and receives open=false while closing",
  );

  const about = readSrc("../components/models/EngineAboutModal.tsx");
  assert.ok(about.includes("ds-focus"), "EngineAboutModal links use the shared focus treatment");
  assert.ok(
    about.includes("text-[var(--c-ink-2)]") &&
      about.includes("hover:text-[var(--c-ink)]"),
    "EngineAboutModal links use semantic text tokens",
  );
});

test("presence hook drives keyframe entrances and exits without rAF tricks", () => {
  const presence = readSrc("../hooks/usePresence.ts");
  assert.ok(presence.includes('"closing"'), "presence must model the closing phase");
  assert.ok(!/requestAnimationFrame\(/.test(presence), "presence must not depend on double-rAF");
  assert.ok(presence.includes("prefersReducedMotion"), "presence must respect reduced motion");
});

test("anchored overlays share placement, reflow, outside-click and presence helpers", () => {
  const anchored = readSrc("../components/ui/anchoredPanel.ts");
  for (const marker of [
    "export function placeAnchoredPanel",
    "export function useAnchoredPanelPosition",
    "export function useOutsideClick",
    "export function useAnchoredPanelPresence",
    "ANCHORED_VIEWPORT_MARGIN",
    "ANCHORED_GAP",
    "requestAnimationFrame",
    "usePresence",
  ]) {
    assert.ok(anchored.includes(marker), `anchoredPanel.ts must provide ${marker}`);
  }
  assert.ok(!anchored.includes('addEventListener("keydown"'), "Escape stays in the shared overlay stack");

  const dropdown = readSrc("../components/ui/Dropdown.tsx");
  assert.ok(dropdown.includes("useAnchoredPanelPosition"), "Dropdown and ActionMenu share anchored positioning");
  assert.ok(dropdown.includes("useOutsideClick"), "menus share outside-click handling");
  assert.ok(dropdown.includes("useAnchoredPanelPresence"), "menus share presence handling");
  assert.ok(dropdown.includes("placeAnchoredPanel"), "menus share viewport placement");
  assert.ok(!dropdown.includes("useLayoutEffect"), "menus do not duplicate the rAF re-measure loop");

  const primitives = readSrc("../components/ui/primitives.tsx");
  assert.ok(primitives.includes("useAnchoredPanelPosition"), "Popover shares anchored positioning");
  assert.ok(primitives.includes("useOutsideClick"), "Popover shares outside-click handling");
  assert.ok(primitives.includes("useAnchoredPanelPresence"), "Popover shares presence handling");
  assert.ok(primitives.includes("placeAnchoredPanel"), "Popover shares viewport placement");
  assert.ok(!primitives.includes("POPOVER_VIEWPORT_MARGIN"), "no duplicate popover placement constants");
});
