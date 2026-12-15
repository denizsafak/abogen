import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const repoRoot = path.resolve(import.meta.dirname, "..", "..", "..");
const designDocPath = path.join(repoRoot, "DESIGN.md");
const globalsCssPath = path.join(repoRoot, "frontend", "src", "styles", "globals.css");
const designSystemDocPath = path.join(repoRoot, "docs", "design-system.md");
const agentsDocPath = path.join(repoRoot, "AGENTS.md");
const reportDocPath = path.join(repoRoot, "docs", "new-engines-report.md");

test("every CSS custom property referenced in DESIGN.md exists in globals.css", () => {
  const designDoc = fs.readFileSync(designDocPath, "utf8");
  const globalsCss = fs.readFileSync(globalsCssPath, "utf8");

  const definedVars = new Set(
    Array.from(globalsCss.matchAll(/--([a-z0-9-]+)\s*:/gi), (m) => `--${m[1]}`)
  );

  // Extract explicit `--token-name` occurrences in DESIGN.md
  const referencedVars = new Set(
    Array.from(designDoc.matchAll(/`(--[a-z0-9-]+)`/gi), (m) => m[1])
  );
  assert.ok(referencedVars.size >= 25, "DESIGN.md should explicitly catalog core design tokens");

  const missing: string[] = [];
  for (const token of referencedVars) {
    if (!definedVars.has(token)) {
      missing.push(token);
    }
  }
  assert.deepEqual(
    missing,
    [],
    `DESIGN.md references tokens not defined in globals.css: ${missing.join(", ")}`
  );
});

test("DESIGN.md is linked from AGENTS.md and docs/design-system.md and obeys writing rules", () => {
  const designDoc = fs.readFileSync(designDocPath, "utf8");
  const agentsDoc = fs.readFileSync(agentsDocPath, "utf8");
  const systemDoc = fs.readFileSync(designSystemDocPath, "utf8");
  const reportDoc = fs.readFileSync(reportDocPath, "utf8");

  assert.match(agentsDoc, /DESIGN\.md/);
  assert.match(systemDoc, /DESIGN\.md/);

  for (const [label, content] of [
    ["DESIGN.md", designDoc],
    ["docs/design-system.md", systemDoc],
    ["docs/new-engines-report.md", reportDoc],
  ]) {
    assert.ok(!content.includes("\u2014"), `${label} must not contain U+2014 em dashes`);
    for (const forbidden of ["opencode", "chatgpt", "gemini"]) {
      assert.ok(
        !content.toLowerCase().includes(forbidden),
        `${label} must not mention forbidden term '${forbidden}'`
      );
    }
  }
});

test("design docs cover the shared primitives and helpers", () => {
  const designDoc = fs.readFileSync(designDocPath, "utf8");
  const systemDoc = fs.readFileSync(designSystemDocPath, "utf8");

  for (const marker of ["ButtonLink", "buttonClassName", "anchoredPanel.ts", "overlayStack", "ProgressBar"]) {
    assert.ok(designDoc.includes(marker), `DESIGN.md must document ${marker}`);
  }
  for (const marker of [
    "anchoredPanel.ts",
    "overlayStack.ts",
    "ProgressBar",
    'role="progressbar"',
    "lib/format.ts",
    "lib/queryInvalidation.ts",
    "lib/previewErrorPayload.ts",
    "lib/scrollMemory.ts",
    "useScrollMemoryKey",
    "ToastContainer",
  ]) {
    assert.ok(systemDoc.includes(marker), `docs/design-system.md must document ${marker}`);
  }
});
