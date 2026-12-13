import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { test } from "node:test";

const readSrc = (path: string) => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");

function sliceBetween(source: string, startMarker: string, endMarker: string): string {
  const start = source.indexOf(startMarker);
  assert.notEqual(start, -1, `found ${startMarker}`);
  const end = source.indexOf(endMarker, start + startMarker.length);
  assert.notEqual(end, -1, `found ${endMarker} after ${startMarker}`);
  return source.slice(start, end);
}

test("ModelVoiceClonerModal is model-fixed and has no engine picker", () => {
  const path = "components/voices/ModelVoiceClonerModal.tsx";
  assert.ok(existsSync(new URL(`../${path}`, import.meta.url)), "the modal file exists");
  const source = readSrc(path);

  // The caller fixes the provider/model, so the component never renders an
  // engine dropdown or a variant picker.
  assert.equal(source.includes("<Dropdown"), false, "no engine dropdown is rendered");
  assert.equal(source.includes("Voice cloning engine"), false, "no engine picker label");
  assert.equal(source.includes("Voice cloning model"), false, "no variant picker label");

  // The fixed model is a quiet title, never a selector.
  assert.ok(source.includes("Clone a voice for ${engineName}"), "create title names the engine");
  assert.ok(
    source.includes("Replace sample for ${initialVoice.name}"),
    "replace title names the saved voice",
  );
  assert.ok(source.includes("const engineId = provider?.id ?? catalogEntry?.id ?? \"\""));
});

test("ModelVoiceClonerModal derives requirements from the variant manifest", () => {
  const source = readSrc("components/voices/ModelVoiceClonerModal.tsx");

  assert.ok(source.includes("readCloneVariantMeta(activeVariant)"), "reads the variant manifest");
  assert.ok(
    source.includes("const requiresTranscript = Boolean(variantMeta.requiresTranscript)"),
    "transcript requirement comes from the manifest",
  );
  assert.ok(
    source.includes("variantMeta.recommendedSeconds"),
    "recommended clip range comes from the manifest",
  );
  assert.ok(
    source.includes("variantMeta.watermarkNote"),
    "watermark note comes from the manifest",
  );

  // The transcript explanation and its field exist only inside the manifest
  // requirement branch, so models that do not need text hide both.
  const transcriptBranch = sliceBetween(source, "{requiresTranscript && (", ")}");
  assert.ok(
    transcriptBranch.includes(
      "This model needs the exact words spoken in your sample so it can align the voice.",
    ),
    "one plain sentence explains the transcript requirement",
  );
  assert.equal(
    source.split("This model needs the exact words spoken in your sample").length - 1,
    1,
    "the explanation is rendered once",
  );
  assert.ok(
    transcriptBranch.includes('id="model-cloner-transcript"'),
    "the transcript field lives in the requirement branch",
  );
  assert.equal(
    source.includes('id="model-cloner-transcript"'),
    true,
    "the transcript field is declared once",
  );

  // Languages come from the manifest and the selector only appears when there
  // is more than one supported language.
  assert.ok(source.includes("catalogEntry?.languages"), "manifest languages are used");
  assert.ok(
    source.includes("const showLanguageSelect = languageOptions.length > 1"),
    "the language selector is conditional",
  );
  assert.ok(
    source.includes("{showLanguageSelect && ("),
    "the language selector is hidden for single-language models",
  );
});

test("ModelVoiceClonerModal walks four calm steps with Back and Next", () => {
  const source = readSrc("components/voices/ModelVoiceClonerModal.tsx");

  assert.ok(
    source.includes(
      'export const CLONE_STEPS = ["Add sample", "Check & trim", "Name & preview", "Save"] as const;',
    ),
    "the four step labels are declared once",
  );
  for (const marker of [
    "{step === 0 && stepOne}",
    "{step === 1 && stepTwo}",
    "{step === 2 && stepThree}",
    "{step === 3 && stepFour}",
  ]) {
    assert.ok(source.includes(marker), `only one step renders at a time: ${marker}`);
  }
  assert.ok(source.includes(">Back<") || source.includes("Back\n"), "Back navigation exists");
  assert.ok(source.includes("Next"), "Next navigation exists");
  assert.ok(source.includes("setStep((current) => current + 1)"), "Next advances one step");
  assert.ok(source.includes("setStep((current) => Math.max(0, current - 1))"), "Back goes back");
  assert.ok(source.includes("Step {step + 1} of {CLONE_STEPS.length}"), "the step is announced");
});

test("ModelVoiceClonerModal shows consent, disclosure, storage and delete guidance", () => {
  const source = readSrc("components/voices/ModelVoiceClonerModal.tsx");

  assert.ok(
    source.includes("I confirm I have permission to use this voice"),
    "the one-line consent is present",
  );
  assert.ok(source.includes("What counts as permission?"), "the disclosure is expandable");
  assert.ok(source.includes("Do not clone"), "the disclosure explains permission");
  assert.ok(source.includes("Saved on this device"), "the storage location is shown");
  assert.ok(source.includes("use Delete on its voice row"), "the delete path is explained");
  assert.ok(
    source.includes("removes the reference clip from"),
    "the storage note says what deletion removes",
  );

  // Saving is bound to the fixed engine and variant only.
  assert.ok(source.includes('audioForm.append("engine_id", engineId)'));
  assert.ok(source.includes('audioForm.append("variant_id", variantId)'));
  assert.ok(source.includes("engine_id: engineId"), "replace mode re-binds the fixed engine");
  assert.ok(source.includes("variant_id: variantId"), "replace mode re-binds the fixed variant");

  // Saved voice management stays on the rows, not inside this pop-up.
  assert.equal(source.includes("<ActionMenu"), false, "no row management menu inside the modal");
  assert.equal(source.includes("deleteClonedVoice"), false, "no delete action inside the modal");
  assert.equal(source.includes("duplicateClonedVoice"), false, "no duplicate inside the modal");
});

test("ModelVoiceClonerModal uses the shared Modal and edge-to-edge ModalFooter", () => {
  const source = readSrc("components/voices/ModelVoiceClonerModal.tsx");
  const modalSource = readSrc("components/ui/Modal.tsx");

  const footerStart = source.indexOf("footer={");
  const sharedFooter = source.indexOf("<ModalFooter", footerStart);
  assert.ok(footerStart !== -1, "the Modal footer prop is set");
  assert.ok(
    sharedFooter > footerStart && sharedFooter - footerStart < 80,
    "the footer is the shared ModalFooter",
  );
  assert.ok(source.includes("<Modal"), "the shared Modal is used");
  // The shared Modal owns the edge-to-edge footer surface and divider; the
  // pop-up does not inset or re-border it.
  assert.ok(
    modalSource.includes('className="shrink-0 border-t border-[var(--c-border)] px-5 py-3.5"'),
    "the shared footer divider spans the whole panel",
  );

  // Mobile touch targets and the flat shared primitives are preserved.
  assert.ok(source.includes('const TOUCH_TARGET = "min-h-11 sm:min-h-0"'));
  assert.ok(source.includes("className={TOUCH_TARGET}"), "actions use the 44px mobile target");
  assert.ok(source.includes("border-dashed"), "the drop area uses a flat dashed border");
});

test("ModelVoiceClonerModal supports file-loaded cancel card, live waveform, optional name, and draft preview", () => {
  const cloner = readSrc("components/voices/ModelVoiceClonerModal.tsx");
  const waveform = readSrc("components/voices/ReferenceAudio.tsx");
  const player = readSrc("lib/voicePreviewPlayer.ts");

  assert.ok(cloner.includes("resolveAutoCloneName"), "exports automatic voice naming helper");
  assert.ok(cloner.includes("Voice name (optional)"), "voice name label is marked optional");
  assert.ok(cloner.includes('aria-label="Cancel"'), "file-loaded box has a Cancel button");
  assert.ok(cloner.includes("<FileAudio"), "file-loaded box displays an audio file icon");
  assert.ok(cloner.includes("draftClone:"), "draft preview passes unsaved clip via preview controller");
  assert.ok(player.includes("api.previewDraftClonedVoice"), "preview controller hits draft preview endpoint");
  assert.ok(waveform.includes("playbackTime?: number"), "waveform accepts live playbackTime");
  assert.ok(waveform.includes("barTime <= playTime"), "waveform bars fill as audio plays");
});

test("VoicesPage uses one uniform installed-variant filter for all local models", () => {
  const voicesPage = readSrc("pages/VoicesPage.tsx");
  assert.equal(
    voicesPage.includes("every((voice) => isPlaceholderVoice(voice))"),
    false,
    "no placeholder-only exception shows uninstalled models in Voices tab",
  );
  assert.ok(
    voicesPage.includes("return variants.some((variant) => variant.installed);"),
    "all models with variants follow the same installed check",
  );
});

test("new clone files contain no em dashes", () => {
  for (const path of [
    "components/voices/ModelVoiceClonerModal.tsx",
    "__tests__/voiceCloner.test.ts",
  ]) {
    assert.equal(readSrc(path).includes("\u2014"), false, `${path} has no em dash`);
  }
});
