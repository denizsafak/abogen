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

test("TagPromptInput supports choices-only mode, exclusive groups, an anchored picker, and Surprise me", () => {
  const source = readSrc("components/voices/TagPromptInput.tsx");

  assert.ok(
    source.includes('export type TagPromptMode = "free_text" | "choices_only";'),
    "both prompt modes are declared",
  );
  assert.ok(source.includes("mode = \"free_text\""), "free text stays the default mode");

  // choices_only renders no textarea: the Textarea lives only in the free_text branch.
  const freeTextBranch = sliceBetween(
    source,
    'mode === "free_text" ? (',
    ") : tokens.length === 0 ? (",
  );
  assert.ok(freeTextBranch.includes("<Textarea"), "free text keeps the editable textarea");
  assert.equal(
    source.match(/<Textarea\b/g)?.length,
    1,
    "the only textarea is the free-text one",
  );

  // Exclusive groups swap the previous pick inside the same category.
  assert.ok(source.includes("exclusiveGroups = false"), "exclusiveGroups defaults to off");
  assert.ok(source.includes("exclusiveGroups && group"), "exclusive mode inspects the token group");
  assert.ok(
    source.includes("tokens.filter((item) => knownTokens.get(item) !== group)"),
    "exclusive groups replace the previous token in the same category",
  );

  // The attribute picker is a top-right, inside-box anchored popover.
  assert.ok(
    source.includes('attributesLabel = "Add attribute"'),
    "the Add attribute label is the default",
  );
  assert.ok(
    source.includes('className="flex items-start justify-between gap-2"'),
    "the action row sits at the top right of the focal box",
  );
  assert.ok(
    source.includes('className="absolute right-0 top-full z-40 mt-1'),
    "the attribute list anchors below the top-right trigger",
  );
  assert.ok(source.includes('role="dialog"'), "the picker is an accessible dialog");
  const focalBox = source.indexOf(
    'className="rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] p-3',
  );
  const popover = source.indexOf("absolute right-0 top-full");
  const freeTextStart = source.indexOf('mode === "free_text" ? (');
  assert.ok(focalBox !== -1, "the focal box is defined");
  assert.ok(
    popover > focalBox && popover < freeTextStart,
    "the popover is nested inside the focal box above the text area",
  );

  // Surprise me fills the prompt from the curated attributes.
  assert.ok(source.includes('surpriseLabel = "Surprise me"'), "Surprise me label exists");
  assert.ok(source.includes("onSurpriseMe"), "the optional surprise callback is wired");
  assert.ok(source.includes("{surpriseLabel}"), "the button renders the surprise label");
});

test("VoiceDesignerModal shows take cards, lock and save, take history, and duplicate and edit", () => {
  const source = readSrc("components/voices/VoiceDesignerModal.tsx");

  // Take cards are selectable role=button cards with a seed badge.
  assert.ok(source.includes('role="button"'), "take cards are keyboard selectable");
  assert.ok(source.includes("aria-pressed={active}"), "the selected take is announced");
  assert.ok(source.includes("Take {index + 1}"), "each card is labelled Take N");
  assert.ok(source.includes("seed {take.seed}"), "each card shows its seed");
  assert.ok(source.includes("sm:grid-cols-3"), "takes render as a small card grid");

  assert.ok(source.includes('"Lock & Save"'), "the primary action locks and saves");
  assert.ok(source.includes("Takes history"), "saved take history is shown");
  assert.ok(source.includes("Duplicate and edit"), "history offers duplicate and edit");
  assert.ok(source.includes("Duplicate & edit"), "the row action offers duplicate and edit");
  assert.ok(source.includes("duplicateDesignedVoice"), "duplicate calls the designed voice API");
  assert.ok(source.includes("discardIfNeeded"), "the designer protects unsaved work");

  assert.ok(
    !/Kokoro/i.test(source),
    "the designer never reuses the Kokoro mixer shell",
  );
});

test("VoiceCloner and ReferenceAudio provide trim handles, meter, quality fixes, notices, and full row actions", () => {
  const reference = readSrc("components/voices/ReferenceAudio.tsx");

  // Draggable waveform trim with pointer and keyboard handles.
  assert.ok(reference.includes('role="slider"'), "trim handles are sliders");
  assert.ok(reference.includes('aria-label="Trim start"'), "start handle is labelled");
  assert.ok(reference.includes('aria-label="Trim end"'), "end handle is labelled");
  assert.ok(reference.includes("onPointerDown"), "handles respond to pointer input");
  assert.ok(reference.includes("setPointerCapture"), "pointer capture keeps dragging smooth");
  assert.ok(reference.includes("onKeyDown"), "handles respond to the keyboard");
  assert.ok(reference.includes("ArrowLeft"), "arrow keys nudge the trim range");
  assert.ok(reference.includes("export function AudioWaveform"), "the waveform is shared");
  assert.ok(reference.includes("export function MicrophoneLevelMeter"), "the meter is shared");
  assert.ok(reference.includes('role="meter"'), "the microphone meter is accessible");
  assert.ok(reference.includes("export function clipLengthAdvice"), "length advice is shared");

  const cloner = readSrc("components/voices/VoiceClonerModal.tsx");
  assert.ok(cloner.includes("AudioWaveform"), "the cloner renders the trim waveform");
  assert.ok(cloner.includes("MicrophoneLevelMeter"), "the cloner renders the input meter");
  assert.ok(cloner.includes("clipLengthAdvice"), "the cloner shows plain length advice");
  assert.ok(cloner.includes("<AudioWaveform"), "the waveform is mounted in the workspace");
  assert.ok(cloner.includes("<MicrophoneLevelMeter"), "the meter is mounted while recording");

  // Quality analysis and one-click fixes.
  assert.ok(cloner.includes("qualityIssues"), "quality issues are listed");
  assert.ok(cloner.includes("analysis?.issues"), "quality issues come from the analysis");
  assert.ok(cloner.includes("noise_warning"), "noise advice is shown");
  assert.ok(cloner.includes('handleProcessAudio("trim")'), "one-click trim silence");
  assert.ok(cloner.includes('handleProcessAudio("normalize")'), "one-click normalize loudness");
  assert.ok(cloner.includes('trim_silence'), "the backend receives trim silence");
  assert.ok(cloner.includes('form.append("normalize"'), "the backend receives normalize");
  assert.ok(cloner.includes("Trim silence"), "the trim fix has a visible label");
  assert.ok(cloner.includes("Normalize loudness"), "the normalize fix has a visible label");

  // Consent, watermark, and local storage notices.
  assert.ok(
    cloner.includes("I confirm I have the right and permission to use this voice."),
    "the consent checkbox copy is present",
  );
  assert.ok(cloner.includes("consentConfirmed"), "consent is enforced before saving");
  assert.ok(cloner.includes("watermarkNote"), "engine watermark notes are shown");
  assert.ok(
    cloner.includes("Reference clips stay on this device"),
    "the local storage path notice is present",
  );
  assert.ok(cloner.includes("storageDir"), "the notice names the storage folder");

  // Rename, replace sample, duplicate, export, and delete.
  for (const label of ["Rename", "Replace sample", "Duplicate", "Export WAV", "Delete"]) {
    assert.ok(cloner.includes(`label: "${label}"`), `row action ${label} exists`);
  }
  for (const handler of [
    "handleRenameClone",
    "startReplacingSample",
    "handleDuplicateClone",
    "handleExportClone",
    "handleDeleteClone",
  ]) {
    assert.ok(cloner.includes(handler), `row action handler ${handler} exists`);
  }
});

test("ActivityPage renders notification cards, a top-right dismiss, grouped lists, kind filters, and Clear finished", () => {
  const source = readSrc("pages/ActivityPage.tsx");

  assert.ok(source.includes("function ActivityCard("), "cards are a dedicated component");
  assert.ok(
    source.includes('className="absolute right-2 top-2 h-7 w-7 text-[var(--c-ink-3)]"'),
    "the dismiss button is pinned to the top right",
  );
  assert.ok(source.includes('aria-label={`Dismiss ${item.title}`}'), "dismiss is labelled per card");
  assert.ok(source.includes("<X className=\"h-3.5 w-3.5\" />"), "dismiss uses an X icon");

  // Active cards confirm before cancelling and dismissing.
  assert.ok(source.includes("Cancel and dismiss task?"), "active dismiss asks first");
  assert.ok(
    source.includes("This task is still running. Cancelling it will stop the operation"),
    "the confirmation explains the cancellation",
  );
  assert.ok(source.includes("destructive: true"), "the confirmation is destructive");
  assert.ok(source.includes("api.cancelActivity(item.id)"), "confirming cancels the task");
  assert.ok(source.includes("if (!item.active) {"), "finished cards skip the confirmation");
  assert.ok(source.includes("dismissWithExit"), "cards animate out before removal");

  // Grouped sections.
  assert.ok(source.includes('title="Running"'), "Running group exists");
  assert.ok(source.includes('title="Needs attention"'), "Needs attention group exists");
  assert.ok(source.includes('title="Earlier"'), "Earlier group exists");
  assert.ok(source.includes("Needs your input"), "attention cards explain the state");

  // Kind filters and bulk clear.
  assert.ok(source.includes('ariaLabel="Activity kinds"'), "kind filter tabs are labelled");
  for (const label of ["Books", "Models", "Voices", "System"]) {
    assert.ok(source.includes(`label: \`${label} (`), `${label} filter exists`);
  }
  assert.ok(source.includes("Clear finished"), "Clear finished action exists");
  assert.ok(source.includes("api.clearActivity()"), "Clear finished clears the registry");
});

test("ModelsPage keeps storage, GPU, and Hugging Face status in popovers with a single-row toolbar", () => {
  const source = readSrc("pages/ModelsPage.tsx");

  assert.ok(
    source.includes('ariaLabel="Storage and GPU memory"'),
    "the storage popover is labelled for assistive tech",
  );
  assert.ok(source.includes("GPU memory"), "GPU memory is reported");
  assert.ok(source.includes("gpu_used_by_abogen_bytes"), "used GPU memory is shown");
  assert.ok(source.includes("loaded_models"), "loaded models can be unloaded from the popover");

  assert.ok(
    source.includes('ariaLabel="Hugging Face access"'),
    "the Hugging Face popover is labelled",
  );
  assert.ok(source.includes("hfStatusLabel"), "the status pill reflects the connection");
  assert.ok(
    source.includes('"Hugging Face: not connected"'),
    "the disconnected status is explicit",
  );

  // The Refresh control is icon-only.
  const refreshBlock = sliceBetween(source, 'title="Refresh"', "</IconButton>");
  assert.ok(refreshBlock.includes("<RefreshCw"), "the refresh icon is present");
  assert.ok(!/>\s*Refresh\s*</.test(refreshBlock), "no visible Refresh text label");

  // One tabs/toolbar row, with tab-specific add actions.
  assert.equal(
    source.match(/<UnderlineTabs\b/g)?.length,
    1,
    "the page has a single tab strip",
  );
  assert.ok(
    source.includes("lg:flex-row lg:items-end lg:justify-between"),
    "tabs and the toolbar share one row on desktop",
  );
  assert.ok(
    source.indexOf('{tab === "local" && (') < source.indexOf("Add weights"),
    "Add weights only appears on the Local tab",
  );
  assert.ok(
    source.indexOf('{tab === "cloud" && (') < source.indexOf("Add provider"),
    "Add provider only appears on the API Providers tab",
  );
  assert.ok(!source.includes("Add Voice Server"), "no permanent Add Voice Server button");
  assert.ok(
    !source.includes("STRINGS.providers.addApiProvider"),
    "the old global add-server label is not rendered",
  );
  assert.ok(
    !existsSync(new URL("../components/models/HfTokenModal.tsx", import.meta.url)),
    "the separate Hugging Face token modal no longer exists",
  );
});

test("EngineDialog uses radio cards and a guided step list without checkbox multi-select", () => {
  const source = readSrc("components/models/EngineDialog.tsx");

  assert.ok(source.includes("RadioCardGroup"), "radio cards are imported and rendered");
  assert.ok(
    source.includes('ariaLabel="Choose a model to set up"'),
    "the model choice is an accessible radio group",
  );
  assert.ok(
    source.includes('Section title="Setup steps"'),
    "the guided setup step list has its own section",
  );
  assert.ok(source.includes("SetupStepRow"), "steps render through one shared row");
  assert.ok(source.includes("computeSetupPlan"), "the guided plan is computed once");
  assert.ok(source.includes("plan.steps"), "the plan drives the step list");
  assert.ok(
    source.includes("guided flow") || source.includes("guided"),
    "the dialog documents its guided flow",
  );
  assert.ok(!source.includes("Checkbox"), "no checkbox multi-select remains");
  assert.ok(
    source.includes("single choice"),
    "the setup flow states that the model choice is single-select",
  );
});
