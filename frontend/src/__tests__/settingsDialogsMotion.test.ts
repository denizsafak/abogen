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

  const folder = makeItem({ key: "default_output_folder", type: "str", default: "", min_value: null, max_value: null, widget: "folder" });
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
    "animate-drawer-in",
    "animate-drawer-out",
    "animate-dropdown-out",
  ]) {
    assert.ok(css.includes(`.${animationClass}`), `globals.css must define .${animationClass}`);
  }
  const reducedMotion = css.slice(css.indexOf("@media (prefers-reduced-motion: reduce)"));
  assert.ok(reducedMotion.includes(".animate-modal-in"), "reduced motion must cover modal entrances");
  assert.ok(reducedMotion.includes(".animate-drawer-in"), "reduced motion must cover drawer entrances");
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

test("presence hook drives keyframe entrances and exits without rAF tricks", () => {
  const presence = readSrc("../hooks/usePresence.ts");
  assert.ok(presence.includes('"closing"'), "presence must model the closing phase");
  assert.ok(!/requestAnimationFrame\(/.test(presence), "presence must not depend on double-rAF");
  assert.ok(presence.includes("prefersReducedMotion"), "presence must respect reduced motion");
});
