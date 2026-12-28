import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const readSrc = (path: string) => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");

test("every settings category has a route and dedicated custom modules load lazily", () => {
  const app = readSrc("App.tsx");
  assert.ok(app.includes('path="/settings/:section"'), "settings routes are addressable by category");

  const page = readSrc("pages/SettingsPage.tsx");
  const lazyModules: Record<string, string> = {
    folders: "FoldersCategory",
    pronunciations: "PronunciationsCategory",
    system: "SystemCategory",
  };
  const registry = readFileSync(
    new URL("../../../abogen/domain/settings_core.py", import.meta.url),
    "utf8",
  );
  const sectionIds = [...registry.matchAll(/\{"id": "([a-z_]+)", "label"/g)].map(
    (match) => match[1],
  );
  assert.ok(sectionIds.length >= 6, "registry sections were found");
  for (const [section, component] of Object.entries(lazyModules)) {
    assert.ok(
      page.includes(`./settings/${component}`),
      `${section} is lazy loaded from its own module`,
    );
    const module = readSrc(`pages/settings/${component}.tsx`);
    assert.ok(module.includes(`export function ${component}`), `${component} exports the category`);
    assert.ok(page.includes(`activeSection === "${section}"`), `${section} renders its module`);
  }
  assert.ok(
    page.includes("./settings/BackupCategory") && page.includes('activeSection === "system"'),
    "BackupCategory renders inside the System & Backup section",
  );
  assert.ok(
    page.includes("<LlmSetupGuide") && page.includes('activeSection === "folders"'),
    "AI Text Cleanup setup lives together with its fields inside Library & Integrations",
  );
  assert.ok(page.includes("<Suspense"), "category modules render behind Suspense");
});

test("model voice cloner and designer are model-fixed studio surfaces", () => {
  const cloner = readSrc("components/voices/ModelVoiceClonerModal.tsx");
  assert.ok(cloner.includes("CLONE_STEPS"), "the cloner walks its named steps");
  assert.ok(cloner.includes("AudioWaveform"), "cloner shows the reference waveform");
  assert.ok(cloner.includes("clipLengthAdvice"), "cloner gives plain length advice");
  assert.ok(cloner.includes("readCloneVariantMeta"), "requirements come from the variant manifest");
  assert.ok(cloner.includes("initialVoice"), "a saved clone can replace its sample");
  assert.equal(cloner.includes("showEnginePicker"), false, "there is no engine picker at all");
  assert.ok(
    cloner.includes('const engineId = provider?.id ?? catalogEntry?.id ?? ""'),
    "the engine always comes from the caller",
  );
  assert.ok(cloner.includes("const editView = ("), "a saved clone is edited on one page");
  assert.ok(
    cloner.indexOf("{stepIndicator}") < cloner.indexOf("{step === 0 && stepOne}"),
    "the create stepper sits at the top of the body",
  );
  assert.ok(
    cloner.includes('maxWidth="max-w-xl"'),
    "cloner is a focused model-fixed pop-up",
  );
  assert.ok(cloner.includes("<ModalFooter"), "the cloner uses the shared edge-to-edge footer");
  assert.ok(cloner.includes("onTrimChange"), "cloner trims on the waveform handles");
  assert.ok(cloner.includes("analysis.issues"), "cloner lists quality issues with fixes");
  assert.ok(
    cloner.includes("I confirm I have permission to use this voice"),
    "cloner asks for consent before saving",
  );
  assert.ok(cloner.includes("Saved on this device"), "cloner explains local storage");
  assert.ok(cloner.includes("watermarkNote"), "cloner surfaces the engine watermark note");

  const designer = readSrc("components/voices/ModelVoiceDesignerModal.tsx");
  assert.ok(designer.includes("provider: ProviderDescriptor | null"), "designer fixes one model");
  assert.ok(
    designer.includes('bodyLayout="fill"'),
    "designer is a standalone guided workspace, not the Kokoro mixer fill shell",
  );
  assert.ok(designer.includes("handleSave(true)"), "the chosen voice is saved and used");
  assert.ok(designer.includes("TagPromptInput"), "the designer uses the shared editable tag prompt");
  assert.ok(designer.includes("generateDesignedTakes"), "designer generates takes");
  assert.equal(designer.includes("<Dropdown"), false, "the designer has no engine picker");
  assert.ok(
    !designer.includes("Validated OmniVoice Attribute Set"),
    "the old read-only attribute grid is gone",
  );

  const notice = readSrc("components/voices/NoPresetVoicesNotice.tsx");
  assert.ok(
    notice.includes("This model has no built in voices"),
    "the shared empty-model notice exists",
  );

  const tags = readSrc("components/voices/TagPromptInput.tsx");
  assert.ok(tags.includes("Unknown attribute"), "unknown tokens are flagged softly");
  assert.ok(tags.includes('endsWith("/")'), "typing / opens the attribute list");
});

test("capabilities keep their order and hardware chips name the runtime", () => {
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

  const chip = readSrc("components/models/DeviceChip.tsx");
  for (const label of ["CUDA", "AMD ROCm", "Intel XPU", "Apple MPS", "CPU"]) {
    assert.ok(chip.includes(`"${label}"`), `DeviceChip formats ${label}`);
  }
  assert.equal(chip.includes("<svg"), false, "no trademarked brand SVG logos");
  assert.ok(chip.includes("lucide-react"), "uses MIT-licensed Lucide icons");
  assert.ok(chip.includes("title={routing.reason || label}"), "hovering explains the hardware route");
  assert.ok(
    chip.includes("inline-flex shrink-0 items-center gap-1 text-[11px] text-[var(--c-ink-3)]"),
    "matches CapabilityList plain inline style without container or background",
  );
  assert.ok(chip.includes('status === "cpu_fallback"'), "fallback routes get a warning icon tint");
  assert.ok(chip.includes('status === "unavailable"'), "unavailable routes get a danger icon tint");
});
