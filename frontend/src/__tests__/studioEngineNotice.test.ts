import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

function readSrc(rel: string): string {
  return readFileSync(new URL(rel, import.meta.url), "utf8");
}

test("first-run engine notice sends users to the Models page", () => {
  const page = readSrc("../pages/NewAudiobookPage.tsx");
  assert.ok(page.includes("Install a voice to get started"));
  assert.ok(page.includes('onClick={() => navigate("/models")}'));
  assert.ok(!page.includes("openEngineSetup"));
  assert.ok(page.includes("Browse voices & models"));
});
