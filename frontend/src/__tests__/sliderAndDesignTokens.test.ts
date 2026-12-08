import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import test from "node:test";
import { clampToStep, sliderValueForWheelDelta } from "../lib/sliderMath.ts";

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
    "--radius-control:",
    "--space-4:",
    "--duration-fast:",
    "--c-focus-border:",
  ]) {
    assert.ok(css.includes(token), `globals.css must define ${token}`);
  }
  // Flat design: no shadow tokens or box-shadow effects anywhere.
  assert.ok(!css.includes("--shadow-"), "globals.css must not define shadow tokens");
  assert.ok(!css.includes("box-shadow"), "globals.css must not use box-shadow");
  // Range inputs have no outline anywhere in the shared slider CSS.
  assert.match(css, /input\[type="range"\][^{]*\{[^}]*outline: none/);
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
