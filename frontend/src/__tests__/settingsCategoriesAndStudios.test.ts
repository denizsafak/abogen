import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const readSrc = (path: string) => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");

test("every settings category has a route and its own lazy module", () => {
  const app = readSrc("App.tsx");
  assert.ok(app.includes('path="/settings/:section"'), "settings routes are addressable by category");

  const page = readSrc("pages/SettingsPage.tsx");
  const mapping: Record<string, string> = {
    general: "GeneralCategory",
    audio: "AudioCategory",
    reader: "ReaderCategory",
    folders: "FoldersCategory",
    pronunciations: "PronunciationsCategory",
    backup: "BackupCategory",
    system: "SystemCategory",
  };
  // The backend registry is the source of section ids.
  const registry = readFileSync(
    new URL("../../../abogen/domain/settings_core.py", import.meta.url),
    "utf8",
  );
  const sectionIds = [...registry.matchAll(/\{"id": "([a-z_]+)", "label"/g)].map(
    (match) => match[1],
  );
  assert.ok(sectionIds.length >= 7, "registry sections were found");
  for (const section of sectionIds) {
    assert.ok(mapping[section], `registry section ${section} has a frontend module`);
  }
  for (const [section, component] of Object.entries(mapping)) {
    assert.ok(
      page.includes(`./settings/${component}`),
      `${section} is lazy loaded from its own module`,
    );
    const module = readSrc(`pages/settings/${component}.tsx`);
    assert.ok(module.includes(`export function ${component}`), `${component} exports the category`);
    assert.ok(page.includes(`activeSection === "${section}"`), `${section} renders its module`);
  }
  assert.ok(page.includes("<Suspense"), "category modules render behind Suspense");
});

test("voice cloner and designer share the studio shell with unsaved guards", () => {
  const cloner = readSrc("components/voices/VoiceClonerModal.tsx");
  assert.ok(cloner.includes("discardIfNeeded"), "cloner protects unsaved work");
  assert.ok(cloner.includes("AudioWaveform"), "cloner shows the reference waveform");
  assert.ok(cloner.includes("clipLengthAdvice"), "cloner gives plain length advice");
  assert.ok(cloner.includes("duplicateClonedVoice"), "cloner offers duplicate");
  assert.ok(cloner.includes("clonedVoiceAudioUrl"), "cloner offers audio export");
  assert.ok(
    cloner.includes('height="h-[90dvh] md:h-[min(44rem,90dvh)]"'),
    "cloner is a standalone guided workspace, not the Kokoro mixer fill shell",
  );
  assert.ok(cloner.includes("3. Check the quality"), "cloner walks the audio job in guided steps");
  assert.ok(cloner.includes("onTrimChange"), "cloner trims on the waveform handles");
  assert.ok(cloner.includes("qualityIssues"), "cloner lists quality issues with fixes");
  assert.ok(
    cloner.includes("I confirm I have the right and permission to use this voice."),
    "cloner asks for consent before saving",
  );
  assert.ok(cloner.includes("Reference clips stay on this device"), "cloner explains local storage");
  assert.ok(cloner.includes("watermarkNote"), "cloner surfaces the engine watermark note");
  assert.ok(cloner.includes("previewText"), "cloner previews the page's preview sentence");

  const designer = readSrc("components/voices/VoiceDesignerModal.tsx");
  assert.ok(designer.includes("discardIfNeeded"), "designer protects unsaved work");
  assert.ok(
    designer.includes('height="h-[90dvh] md:h-[min(42rem,90dvh)]"'),
    "designer is a standalone guided workspace, not the Kokoro mixer fill shell",
  );
  assert.ok(designer.includes("Lock & Save"), "the chosen take is locked and saved");
  assert.ok(designer.includes("TagPromptInput"), "OmniVoice uses the shared editable tag prompt");
  assert.ok(designer.includes("duplicateDesignedVoice"), "designer offers duplicate");
  assert.ok(designer.includes("previewText"), "designer previews the page's preview sentence");
  assert.ok(
    !designer.includes("Validated OmniVoice Attribute Set"),
    "the old read-only attribute grid is gone",
  );

  const tags = readSrc("components/voices/TagPromptInput.tsx");
  assert.ok(tags.includes("Unknown attribute"), "unknown tokens are flagged softly");
  assert.ok(tags.includes('endsWith("/")'), "typing / opens the attribute list");
});

test("capabilities always list voice cloning, voice design, then preset voices", () => {
  const list = readSrc("components/models/CapabilityList.tsx");
  const order = ["voice_cloning", "voice_design", "preset_voices"];
  let cursor = -1;
  for (const capability of order) {
    const index = list.indexOf(`"${capability}"`);
    assert.ok(index > cursor, `${capability} appears in canonical order`);
    cursor = index;
  }
  assert.ok(
    list.includes("export function orderedCapabilityPairs"),
    "one shared helper orders label pairs",
  );

  const dialog = readSrc("components/models/EngineDialog.tsx");
  assert.ok(
    dialog.includes("orderedCapabilityPairs("),
    "engine details use the shared canonical pair order",
  );

  const custom = readSrc("components/models/CustomWeightsModal.tsx");
  const preset = custom.indexOf('preset_voices: "Preset voices"');
  const cloning = custom.indexOf('voice_cloning: "Voice cloning"');
  const design = custom.indexOf('voice_design: "Voice design"');
  assert.ok(cloning < design && design < preset, "custom weight labels follow the same order");
});
