import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import test from "node:test";
import { clampToStep, sliderValueForWheelDelta } from "../lib/sliderMath.ts";
import {
  formatBytes,
  formatClockTime,
  formatDuration,
  formatFileSize,
  formatRelativeTime,
  formatShortDate,
  modelMemoryBytes,
  usageRatio,
} from "../lib/format.ts";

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

test("slider wheel math moves one step, respects bounds and snaps cleanly", () => {
  assert.equal(sliderValueForWheelDelta(1.0, -100, 0.5, 2.0, 0.05), 1.05);
  assert.equal(sliderValueForWheelDelta(1.0, 100, 0.5, 2.0, 0.05), 0.95);
  assert.equal(sliderValueForWheelDelta(2.0, -100, 0.5, 2.0, 0.05), 2.0);
  assert.equal(sliderValueForWheelDelta(0.5, 100, 0.5, 2.0, 0.05), 0.5);
  assert.equal(sliderValueForWheelDelta(8, -1, 2, 15, 1), 9);
  assert.equal(sliderValueForWheelDelta(1, 0, 0, 10, 1), 1);
  // No binary floating noise from repeated decimal steps.
  assert.equal(clampToStep(0.30000000000000004, 0, 1, 0.05), 0.3);
});

test("design tokens define one control height, radii, spacing and neutral focus", () => {
  const css = readSrc("../styles/globals.css");
  for (const token of [
    "--control-height:",
    "--radius-md:",
    "--radius-lg:",
    "--border-width:",
    "--outline-width:",
    "--outline-offset:",
    "--space-4:",
    "--duration-fast:",
    "--c-focus-border:",
  ]) {
    assert.ok(css.includes(token), `globals.css must define ${token}`);
  }
  assert.ok(!css.includes("--radius-control"), "the legacy control radius alias must be gone - controls use rounded-md");
  // Flat design: no shadow tokens or box-shadow effects anywhere.
  assert.ok(!css.includes("--shadow-"), "globals.css must not define shadow tokens");
  assert.ok(!css.includes("box-shadow"), "globals.css must not use box-shadow");
  // Range inputs have no outline anywhere in the shared slider CSS.
  assert.match(css, /input\[type="range"\][^{]*\{[^}]*outline: none/);
  // Sliders show a filled portion: WebKit paints it from --slider-fill
  // (set by the shared Slider from its value), Firefox from range-progress.
  assert.ok(css.includes("--slider-fill"), "webkit slider track must paint the filled portion from --slider-fill");
  assert.ok(css.includes("::-moz-range-progress"), "firefox slider must paint the filled portion via range-progress");
});

test("corners come from one native system: theme scale, squircle enhancement, concentric utility", () => {
  const css = readSrc("../styles/globals.css");
  // Radius scale is declared once in @theme so rounded-* utilities are theme-based.
  assert.match(css, /@theme\s*\{[^}]*--radius-md:\s*16px/);
  assert.match(css, /@theme\s*\{[^}]*--radius-2xl:\s*32px/);
  // Continuous corners are native corner-shape inside a single @supports
  // block, with squircle-tuned tokens and a round exception for pills.
  assert.ok(css.includes("@supports (corner-shape: squircle)"), "globals.css must gate squircle corners behind @supports");
  assert.ok(css.includes("corner-shape: squircle"), "supporting engines must get squircle corners");
  assert.match(css, /\.rounded-full,\s*\.rounded-2xs\s*\{[^}]*corner-shape:\s*round/);
  // Concentric nesting is one shared calc pattern over outer/gap tokens.
  assert.match(css, /@utility\s+rounded-concentric\s*\{[^}]*calc\(var\(--corner-outer-radius[^}]*var\(--corner-gap[^}]*var\(--border-width\)/);
  assert.ok(css.includes("@utility corner-outer-lg"), "parents must be able to declare their outer radius level");
  assert.ok(css.includes("@utility corner-gap-15"), "parents must be able to declare their padding gap");
  // The old JavaScript clip-path system must not come back in any source file.
  const srcRoot = new URL("../", import.meta.url);
  const files = sourceFiles(srcRoot).filter((file) => !file.endsWith("sliderAndDesignTokens.test.ts"));
  for (const file of files) {
    const text = readFileSync(file, "utf8");
    assert.ok(!text.includes("lib/squircle"), `${file} must not import the removed clip-path corner system`);
    assert.ok(!text.includes("CORNER_RADIUS"), `${file} must not use the removed duplicated radius table`);
    assert.ok(!text.includes("clipPath"), `${file} must not clip corners with clip-path`);
    assert.ok(!/rounded-\[/.test(text), `${file} must use theme rounded-* classes, not arbitrary radius values`);
  }
});

test("shared display formatters match the canonical readouts", () => {
  assert.equal(formatBytes(0), "0 MB");
  assert.equal(formatBytes(512 * 1024 ** 2), "512 MB");
  assert.equal(formatBytes(1.5 * 1024 ** 3), "1.5 GB");
  assert.equal(formatBytes(12 * 1024 ** 3), "12 GB");

  assert.equal(formatFileSize(0), "0 KB");
  assert.equal(formatFileSize(1536), "1.5 KB");
  assert.equal(formatFileSize(2.5 * 1024 * 1024), "2.5 MB");

  assert.equal(formatDuration(null), "--");
  assert.equal(formatDuration(45), "45s");
  assert.equal(formatDuration(190), "3m 10s");
  assert.equal(formatDuration(7500), "2h 5m");

  assert.equal(formatClockTime(-2), "0:00");
  assert.equal(formatClockTime(65), "1:05");
  assert.equal(formatClockTime(3665), "1:01:05");

  const now = Date.UTC(2026, 11, 15, 12, 0, 0);
  assert.equal(formatRelativeTime(now - 30_000, now), "just now");
  assert.equal(formatRelativeTime(now - 5 * 60_000, now), "5m ago");
  assert.equal(formatRelativeTime(now - 2 * 3600_000, now), "2h ago");
  assert.equal(formatRelativeTime(now - 3 * 86400_000, now), "3d ago");

  assert.equal(formatShortDate(0), "");
  assert.ok(formatShortDate(Math.floor(now / 1000)).length > 0);

  assert.equal(modelMemoryBytes({ measured_bytes: 100 }), 100);
  assert.equal(
    modelMemoryBytes({ memory_bytes: 300, measured_bytes: 200, estimated_bytes: 100 }),
    300,
  );
  assert.equal(usageRatio(1, 4), 0.25);
  assert.equal(usageRatio(5, 4), 1);
  assert.equal(usageRatio(0, 0), 0);
});

test("no page uses a raw range input or the orange input focus", () => {
  const srcRoot = new URL("../", import.meta.url);
  const files = sourceFiles(srcRoot).filter(
    (file) => !file.endsWith("primitives.tsx") && !file.endsWith("sliderAndDesignTokens.test.ts"),
  );
  for (const file of files) {
    const text = readFileSync(file, "utf8");
    assert.ok(!text.includes('type="range"'), `${file} must use the shared <Slider>`);
    assert.ok(
      !text.includes("focus:border-[var(--c-accent)]"),
      `${file} must not use the accent colour for input focus`,
    );
    assert.ok(!text.includes("<select"), `${file} must use the shared Dropdown/Select`);
    assert.ok(
      !text.includes('role="radiogroup"'),
      `${file} must use the shared <SegmentedControl> for choice groups`,
    );
    assert.ok(
      !text.includes('role="tablist"'),
      `${file} must use the shared <UnderlineTabs> for tab rows`,
    );
  }
  // Flat design everywhere (including primitives): no shadow utilities,
  // shadow props, ring utilities, or box-shadow - hover/focus states use
  // background, border, or the thin .ds-focus outline instead.
  const allFiles = sourceFiles(srcRoot).filter(
    (file) => !file.endsWith("sliderAndDesignTokens.test.ts"),
  );
  for (const file of allFiles) {
    const text = readFileSync(file, "utf8");
    assert.ok(!/shadow-(sm|md|lg|xl|2xl|xs)\b/.test(text), `${file} must not use shadow utilities`);
    assert.ok(!text.includes('shadow="'), `${file} must not use shadow props`);
    assert.ok(!text.includes("box-shadow"), `${file} must not use box-shadow`);
    assert.ok(!text.includes("drop-shadow"), `${file} must not use drop-shadow`);
    assert.ok(!/\bring-\d/.test(text), `${file} must not use ring utilities`);
  }
  const primitives = readSrc("../components/ui/primitives.tsx");
  assert.ok(primitives.includes("ds-focus"), "controls must use the thin .ds-focus outline");
  assert.ok(!primitives.includes("focus:border-[var(--c-accent)]"));
});
