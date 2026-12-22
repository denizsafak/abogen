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

test("ModelVoiceClonerModal always uses the engine the user opened it from", () => {
  const path = "components/voices/ModelVoiceClonerModal.tsx";
  assert.ok(existsSync(new URL(`../${path}`, import.meta.url)), "the modal file exists");
  const source = readSrc(path);

  // The engine is fixed by the caller; there is no picker in any mode.
  assert.equal(
    source.includes("availableProviders"),
    false,
    "the modal no longer accepts a provider list",
  );
  assert.equal(source.includes("showEnginePicker"), false, "no engine picker state exists");
  assert.equal(source.includes("providerChoices"), false, "no choice list is derived");
  assert.equal(source.includes("Voice cloning engine"), false, "no engine picker label exists");
  assert.equal(source.includes("Voice cloning model"), false, "no variant picker label exists");
  assert.equal(source.includes("<Dropdown"), false, "no dropdown is rendered");

  // The fixed model is a quiet title, never a selector.
  assert.ok(source.includes("Clone a voice for ${engineName}"), "create title names the engine");
  assert.ok(
    source.includes("Replace sample for ${initialVoice.name}"),
    "replace title names the saved voice",
  );
  assert.ok(
    source.includes('const engineId = provider?.id ?? catalogEntry?.id ?? ""'),
    "the fixed provider supplies the engine id",
  );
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
  // The transcript is auto-detected with Whisper, so the field explains the
  // automatic detection instead of demanding typed text.
  const transcriptBranch = sliceBetween(
    source,
    "const transcriptField = requiresTranscript ? (",
    "const languageField =",
  );
  assert.ok(
    transcriptBranch.includes("Transcript (auto-detected with Whisper)"),
    "the transcript label names the automatic detection",
  );
  assert.ok(
    transcriptBranch.includes(
      "Detected automatically from your clip with Whisper. You can edit it if needed,",
    ),
    "the helper says the words are detected and stay editable",
  );
  assert.ok(
    transcriptBranch.includes('"Detect speech"'),
    "the field offers a Detect speech action",
  );
  assert.equal(
    source.split("Detected automatically from your clip with Whisper").length - 1,
    1,
    "the helper is rendered once",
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
  assert.ok(
    source.includes("catalogEntry?.languages"),
    "manifest languages are used",
  );
  assert.ok(
    source.includes("const showLanguageSelect = languageOptions.length > 1"),
    "the language selector is conditional",
  );
  assert.ok(
    source.includes("const languageField = showLanguageSelect ? ("),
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

  // The stepper lives at the top of the body, not in the footer.
  assert.ok(source.includes('aria-label="Clone steps"'), "the stepper is labelled");
  const footerStart = source.indexOf("footer={");
  const footerEnd = source.indexOf("</ModalFooter>", footerStart);
  assert.ok(footerStart !== -1 && footerEnd > footerStart, "the footer exists");
  assert.equal(
    source.slice(footerStart, footerEnd).includes("stepIndicator"),
    false,
    "the footer only holds action buttons",
  );
  assert.ok(
    source.indexOf("!initialVoice &&") < source.indexOf("{step === 0 && stepOne}"),
    "the stepper renders at the top of the create body",
  );
  assert.equal(source.includes("Step {step + 1} of"), false, "the old step counter is gone");
});

test("ModelVoiceClonerModal edits a saved clone on one single page", () => {
  const source = readSrc("components/voices/ModelVoiceClonerModal.tsx");

  assert.ok(source.includes("const editView = ("), "edit mode is one single-page view");
  assert.ok(
    source.includes("{initialVoice ? (\n          editView"),
    "the body renders the single page for an existing clone",
  );
  assert.ok(source.includes('"Save changes"'), "edit mode offers Save changes");
  assert.ok(source.includes('"Replace sample"'), "attaching a clip offers Replace sample");
  assert.ok(
    source.includes("Optional. Add a clip only when you want to replace the saved sample."),
    "replacing the reference audio is optional",
  );
  assert.ok(
    source.includes("needsConsent ? consentBlock :"),
    "permission is asked only when a new clip is attached",
  );
  assert.ok(
    source.includes("await api.updateClonedVoice(initialVoice.id"),
    "metadata-only edits keep the saved sample",
  );
});

test("ModelVoiceClonerModal shows consent, disclosure, storage and delete guidance", () => {
  const source = readSrc("components/voices/ModelVoiceClonerModal.tsx");

  assert.ok(
    source.includes("I confirm I have permission to use this voice"),
    "the one-line consent is present",
  );
  assert.ok(source.includes("What counts as permission?"), "the permission heading is present");
  assert.ok(source.includes("Do not clone"), "the explanation covers permission");
  assert.equal(source.includes("<details"), false, "the explanation is always visible");
  assert.equal(source.includes("<summary"), false, "no disclosure toggle wraps the explanation");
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
  assert.ok(
    cloner.includes('aria-label="Remove audio file"'),
    "file-loaded box has a minimal remove control",
  );
  assert.ok(cloner.includes('<X className="h-4 w-4"'), "the remove control uses a small X icon");
  assert.ok(
    cloner.includes("bg-transparent border-0 p-1"),
    "the X control has no background, border or outline",
  );
  assert.equal(
    cloner.includes('aria-label="Cancel"'),
    false,
    "the loaded-file box no longer offers a Cancel button",
  );
  assert.ok(cloner.includes("<FileAudio"), "file-loaded box displays an audio file icon");
  assert.ok(cloner.includes("draftClone:"), "draft preview passes unsaved clip via preview controller");
  assert.ok(player.includes("api.previewDraftClonedVoice"), "preview controller hits draft preview endpoint");
  assert.ok(waveform.includes("playbackTime?: number"), "waveform accepts live playbackTime");
  assert.ok(waveform.includes("barTime <= playTime"), "waveform bars fill as audio plays");
});

test("VoicesPage and VoicePickerModal share one installed-variant filter", () => {
  const voicesPage = readSrc("pages/VoicesPage.tsx");
  const picker = readSrc("components/voices/VoicePickerModal.tsx");
  const utils = readSrc("components/voices/voiceUtils.ts");
  const hook = readSrc("components/voices/useVoiceCatalogData.ts");

  assert.equal(
    voicesPage.includes("every((voice) => isPlaceholderVoice(voice))"),
    false,
    "no placeholder-only exception shows uninstalled models in Voices tab",
  );
  assert.ok(
    utils.includes("export function selectCatalogProviders"),
    "the provider-visibility rule lives in one shared helper",
  );
  assert.ok(
    utils.includes("variant.installed && variant.runtime_family_blocked !== true"),
    "all models with variants follow the same installed runtime-support check",
  );
  assert.ok(
    hook.includes("selectCatalogProviders"),
    "the shared catalog hook filters providers through the one helper",
  );
  assert.ok(
    voicesPage.includes("useVoiceCatalogData") && picker.includes("useVoiceCatalogData"),
    "both the Voices page and the picker use the shared catalog data hook",
  );
  assert.ok(
    !picker.includes("providers: ProviderDescriptor[]") &&
      !picker.includes("favoriteVoices?: string[]"),
    "the picker no longer accepts its own provider or favorite list from callers",
  );
});

test("ModelVoiceClonerModal exposes an optional Voice direction and forwards it", () => {
  const cloner = readSrc("components/voices/ModelVoiceClonerModal.tsx");
  const client = readSrc("api/client.ts");
  const player = readSrc("lib/voicePreviewPlayer.ts");
  const catalog = readSrc("components/voices/VoiceCatalog.tsx");

  // Capability comes from the variant manifest, with the engine fallback set.
  assert.ok(cloner.includes("supportsCloneDirection"), "the modal derives direction support");
  assert.ok(
    cloner.includes(
      'const CLONE_DIRECTION_ENGINES = new Set([\n  "breeze_tts_2",\n  "cosyvoice",\n  "index_tts",\n  "voxcpm",\n  "omnivoice",\n  "irodori_tts",\n  "irodori_tts_v5",\n  "m5_tts",\n  "ming3_tts",\n  "moss_tts_v15",\n  "moss_ttsd",\n]);',
    ),
    "the direction-capable engines are the fallback",
  );
  assert.ok(
    cloner.includes("supports_clone_direction === true"),
    "the manifest flag wins over the fallback",
  );

  // The field is optional, labelled, and seeded from the saved clone.
  assert.ok(
    cloner.includes('setInstruct(initialVoice?.instruct ?? "")'),
    "opening edit mode loads the saved direction",
  );
  assert.ok(cloner.includes('htmlFor="cloner-instruct"'), "the direction field has a label");
  assert.ok(cloner.includes('id="cloner-instruct"'), "the direction field is addressable");
  assert.ok(cloner.includes("rows={2}"), "the direction field stays compact");
  assert.ok(
    cloner.includes(
      "Optional delivery or emotion style, e.g. warm calm audiobook narrator, gentle pace",
    ),
    "the placeholder explains the optional direction",
  );

  // The field appears in the create wizard and the single-page edit view.
  const stepThree = sliceBetween(cloner, "const stepThree = (", "const stepFour = (");
  const editView = sliceBetween(cloner, "const editView = (", "return (\n    <Modal");
  assert.ok(stepThree.includes("{instructField}"), "create step two shows Voice direction");
  assert.ok(editView.includes("{instructField}"), "the edit page shows Voice direction");

  // Preview and every save path carry the trimmed direction.
  const preview = sliceBetween(cloner, "const handlePreview = () => {", "const canGoNext =");
  assert.ok(preview.includes("draftClone:"), "draft preview keeps its unsaved clip");
  assert.equal(
    preview.split("instruct: instruct.trim() || undefined").length - 1,
    2,
    "draft preview and saved-clone preview both forward the direction",
  );
  const save = sliceBetween(cloner, "const handleSave = async", "const title =");
  assert.ok(save.includes("api.createClonedVoice(audioForm, {"), "create receives the direction");
  assert.equal(
    save.split("instruct: instruct.trim() || undefined").length - 1,
    3,
    "create and both edit paths forward the direction",
  );
  assert.ok(
    save.includes('instruct.trim() !== (saved.instruct || "").trim()'),
    "the edit dirty check includes the direction",
  );

  // The API client and preview controller put it in the right request body.
  assert.ok(
    client.includes('form.append("instruct", params.instruct.trim())'),
    "the create request appends the direction",
  );
  assert.ok(client.includes("instruct?: string;"), "the clone payloads accept a direction");
  assert.ok(
    player.includes('form.append("instruct", params.draftClone.instruct.trim())'),
    "the draft preview request appends the direction",
  );

  // Clone rows show a saved direction as a muted subtitle.
  assert.ok(
    catalog.includes('v.id.startsWith("clone:") && v.instruct?.trim()'),
    "clone rows surface the saved direction",
  );
});

test("ModelVoiceClonerModal never blocks preview or save on an empty transcript", () => {
  const source = readSrc("components/voices/ModelVoiceClonerModal.tsx");

  const preview = sliceBetween(source, "const canPreview =", "const handlePreview");
  assert.equal(
    preview.includes("transcript"),
    false,
    "preview only needs a clip; the backend detects blank transcripts",
  );

  const canGoNext = sliceBetween(source, "const canGoNext =", "const needsConsent");
  assert.equal(
    canGoNext.includes("transcript"),
    false,
    "the name step does not require a typed transcript",
  );
  assert.ok(
    canGoNext.includes("const canGoNext ="),
    "step navigation still exists",
  );

  const save = sliceBetween(source, "const handleSave = async", "const title =");
  assert.equal(
    save.includes("Add the exact words spoken in the sample before saving."),
    false,
    "saving no longer demands a typed transcript",
  );
  assert.equal(
    save.includes("!transcript.trim()"),
    false,
    "no save guard inspects the transcript",
  );
});

test("ModelVoiceClonerModal detects speech with Whisper and fills the transcript", () => {
  const cloner = readSrc("components/voices/ModelVoiceClonerModal.tsx");
  const client = readSrc("api/client.ts");

  // The client exposes the local transcription endpoint with abort support.
  assert.ok(
    client.includes(
      'transcribeClonedVoiceAudio: (form: FormData, signal?: AbortSignal)',
    ),
    "the API client declares a transcript helper with a signal",
  );
  assert.ok(
    client.includes('"/api/voices/clones/transcribe"'),
    "the helper posts to the transcribe endpoint",
  );
  assert.ok(
    client.includes("text: string;"),
    "the helper returns the detected text",
  );
  assert.ok(
    client.includes("language_probability?: number;"),
    "the helper returns the detection confidence",
  );

  // The pop-up owns the transcription state and cancels it when it closes.
  assert.ok(
    cloner.includes("const [transcribing, setTranscribing] = useState(false)"),
    "transcribing state exists",
  );
  assert.ok(
    cloner.includes(
      "const [transcribeError, setTranscribeError] = useState<string | null>(null)",
    ),
    "transcription errors have their own state",
  );
  assert.ok(cloner.includes("new AbortController()"), "a request controller is created");
  assert.ok(
    cloner.includes("transcribeAbortRef.current?.abort()"),
    "closing the pop-up cancels an in-flight transcription",
  );
  assert.ok(
    cloner.includes('form.append("trim_start", String(trimStart))'),
    "the trim start is forwarded",
  );
  assert.ok(
    cloner.includes('form.append("trim_end", String(trimEnd))'),
    "the trim end is forwarded for a cut clip",
  );
  assert.ok(
    cloner.includes('if (language) form.append("language", language)'),
    "the chosen language is forwarded when set",
  );

  // The action label flips to a spinner text while it runs.
  assert.ok(cloner.includes('"Detect speech"'), "the manual action is labelled");
  assert.ok(
    cloner.includes('"Detecting speech..."'),
    "the running state is labelled",
  );
  assert.ok(
    cloner.includes("setTranscript(detected)"),
    "detected words fill the transcript",
  );

  // Entering the name step auto-detects once per clip and trim window.
  const autoEffect = sliceBetween(
    cloner,
    "// Entering the name step of a transcript engine detects the words once.",
    "const toggleSelectionPreview =",
  );
  assert.ok(
    autoEffect.includes("if (!open || initialVoice || step !== 2) return;"),
    "auto-detection runs once the user reaches the name step",
  );
  assert.ok(
    autoEffect.includes("if (transcript.trim() || transcribing) return;"),
    "a typed transcript or a running detection is left alone",
  );
  assert.ok(
    autoEffect.includes("if (autoTranscribedKeyRef.current === transcribeKey) return;"),
    "the same clip and trim are not detected twice",
  );
  assert.ok(
    autoEffect.includes("void handleAutoTranscribe();"),
    "entering the step starts the detection",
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
