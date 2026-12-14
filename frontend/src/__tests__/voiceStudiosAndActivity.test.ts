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
    ") : (",
  );
  assert.ok(freeTextBranch.includes("<Textarea"), "free text keeps the editable textarea");
  assert.equal(
    source.match(/<Textarea\b/g)?.length,
    1,
    "the only textarea is the free-text one",
  );

  // Choices-only shows every attribute group inline instead of hiding them
  // behind the Add attribute popover.
  assert.ok(source.includes("inlineAttributeGroups"), "choices-only renders groups inline");
  assert.ok(
    source.includes('{mode === "free_text" && ('),
    "the Add attribute popover stays for free text only",
  );
  const inlineGroups = sliceBetween(
    source,
    "const inlineAttributeGroups = (",
    "return (\n    <div ref={rootRef}",
  );
  assert.ok(inlineGroups.includes("Object.entries(groups)"), "every group is listed");
  assert.ok(inlineGroups.includes("groupLabels?.[group] || group"), "groups carry labels");
  assert.ok(inlineGroups.includes("aria-pressed={active}"), "chips expose their pressed state");
  assert.ok(inlineGroups.includes("addToken(token)"), "clicking a chip adds or toggles it");
  assert.ok(source.includes("attributeChipClass"), "active chips share one highlight style");
  assert.equal(
    source.includes("Pick attributes from Add attribute"),
    false,
    "choices-only no longer points at a hidden Add attribute button",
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

test("ModelVoiceDesignerModal queues generations, saves the chosen preview, and cancels per item", () => {
  const source = readSrc("components/voices/ModelVoiceDesignerModal.tsx");

  assert.ok(source.includes("DesignQueueItem"), "generated previews live in a typed queue");
  assert.ok(source.includes("Play preview"), "a ready preview can be played");
  assert.ok(source.includes("{take.seed}"), "a ready preview shows its seed");
  assert.ok(source.includes("handleSave"), "the voice is saved through one handler");
  assert.ok(source.includes("handleSave(true)"), "Save also selects and uses the saved voice");
  assert.equal(source.includes('"Save & use"'), false, "Save & use is removed in favor of Save");
  assert.ok(source.includes("duplicateDesignedVoice") === false, "duplication lives on the catalog rows");

  // Bigger, two-column studio: the queue shares the panel with setup.
  assert.ok(source.includes('maxWidth="max-w-5xl"'), "the studio is a wide modal");
  assert.ok(
    source.includes('height="h-[90dvh] md:h-[min(46rem,90dvh)]"'),
    "the studio is tall enough for the queue",
  );
  assert.ok(
    source.includes("md:grid-cols-2"),
    "setup and the queue sit in two columns",
  );
  assert.equal(source.includes("DESIGN_STEPS"), false, "the step wizard is removed");

  // Generate enqueues and stays Generate; every job cancels itself.
  assert.ok(source.includes("handleEnqueuePreview"), "Generate adds a job to the queue");
  assert.equal(source.includes("generating ? ("), false, "Generate never flips to Cancel");
  assert.ok(source.includes("cancelQueueItem"), "each queue item owns a cancel handler");
  assert.ok(source.includes("cancelAllQueueItems"), "closing cancels every queued job");

  // Cancel and closing abort the request and stop the backend worker.
  assert.ok(source.includes("abortControllerRef.current?.abort()"), "close aborts the request");
  assert.ok(source.includes("api.cancelDesignedTakes"), "the worker cancel endpoint is called");
  assert.ok(
    source.includes("controller.signal.aborted || isAbortError(err)"),
    "aborts do not surface a failure toast",
  );

  assert.ok(
    !/Kokoro/i.test(source),
    "the designer never reuses the Kokoro mixer shell",
  );
});

test("Installed engines show Manage instead of Finish setup", () => {
  const models = readSrc("pages/ModelsPage.tsx");

  assert.equal(models.includes("Finish setup"), false, "the Finish setup label is gone");
  assert.ok(models.includes('? "Manage"'), "engines with installed variants show Manage");
  assert.ok(models.includes(': "Set up"'), "engines with no installed variant still show Set up");
});

test("AppShell shows loaded models and GPU memory with a direct unload action", () => {
  const shell = readSrc("components/layout/AppShell.tsx");

  assert.ok(
    shell.includes('queryKey: ["models-memory"]'),
    "the sidebar shares the Models page memory query key",
  );
  assert.ok(shell.includes("staleTime: 5_000"), "memory reads stay fresh briefly");
  assert.ok(shell.includes("refetchInterval: 10_000"), "memory refreshes on a calm interval");
  assert.ok(shell.includes("loaded_models"), "loaded models come from memory status");
  assert.ok(shell.includes("GPU memory"), "the panel names GPU memory");
  assert.ok(shell.includes("handleSidebarUnload"), "the panel has a direct unload handler");
  assert.ok(shell.includes("force: true"), "sidebar unload forces the model off");
  assert.ok(
    shell.includes('api.unloadModel({'),
    "the sidebar calls the shared unload endpoint",
  );
  assert.ok(
    shell.includes("toastSuccess(\"Model unloaded.\")"),
    "a real unload toasts success",
  );
  assert.ok(
    shell.includes("loadedCount > 0"),
    "the panel only renders when something is loaded",
  );
});

test("ModelVoiceClonerModal keeps the audio guides and VoiceCatalog owns clone row actions", () => {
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

  const cloner = readSrc("components/voices/ModelVoiceClonerModal.tsx");
  assert.ok(cloner.includes("AudioWaveform"), "the cloner renders the trim waveform");
  assert.ok(cloner.includes("MicrophoneLevelMeter"), "the cloner renders the input meter");
  assert.ok(cloner.includes("clipLengthAdvice"), "the cloner shows plain length advice");
  assert.ok(cloner.includes("<AudioWaveform"), "the waveform is mounted in the workspace");
  assert.ok(cloner.includes("<MicrophoneLevelMeter"), "the meter is mounted while recording");

  // Quality analysis and one-click fixes.
  assert.ok(cloner.includes("analysis.issues"), "quality issues come from the analysis");
  assert.ok(cloner.includes("noise_warning"), "noise advice is shown");
  assert.ok(cloner.includes('handleProcessAudio("trim")'), "one-click trim silence");
  assert.ok(cloner.includes('handleProcessAudio("normalize")'), "one-click normalize loudness");
  assert.ok(cloner.includes('trim_silence'), "the backend receives trim silence");
  assert.ok(cloner.includes('form.append("normalize"'), "the backend receives normalize");
  assert.ok(cloner.includes("Trim silence"), "the trim fix has a visible label");
  assert.ok(cloner.includes("Normalize volume"), "the normalize fix has a visible label");

  // Consent, watermark, and local storage notices.
  assert.ok(
    cloner.includes("I confirm I have permission to use this voice"),
    "the consent checkbox copy is present",
  );
  assert.ok(cloner.includes("consentConfirmed"), "consent is enforced before saving");
  assert.ok(cloner.includes("watermarkNote"), "engine watermark notes are shown");
  assert.ok(cloner.includes("Saved on this device"), "the local storage path notice is present");
  assert.ok(cloner.includes("storageDir"), "the notice names the storage folder");

  assert.ok(cloner.includes("supportsCloneDirection"), "direction support is derived");
  assert.ok(cloner.includes('id="cloner-instruct"'), "the optional Voice direction field exists");
  assert.ok(
    cloner.includes(
      "Optional delivery or emotion style, e.g. warm calm audiobook narrator, gentle pace",
    ),
    "the Voice direction placeholder explains the option",
  );
  assert.ok(cloner.includes("instruct: instruct.trim() || undefined"), "preview and save forward the direction");

  // Rename, replace sample, duplicate, export, and delete live on the
  // catalog's clone rows, where the voice is actually used.
  const catalog = readSrc("components/voices/VoiceCatalog.tsx");
  assert.ok(
    catalog.includes('v.id.startsWith("clone:") && v.instruct?.trim()'),
    "clone rows show a saved direction as a muted subtitle",
  );
  for (const label of ["Rename", "Replace sample", "Duplicate", "Export WAV", "Delete"]) {
    assert.ok(catalog.includes(`label: "${label}"`), `row action ${label} exists`);
  }
  for (const handler of [
    "handleRenameClone",
    "handleReplaceCloneSample",
    "handleDuplicateClone",
    "handleExportClone",
    "handleDeleteClone",
  ]) {
    assert.ok(catalog.includes(handler), `row action handler ${handler} exists`);
  }
});

test("ActivityPage renders notification cards, a top-right copy and dismiss, grouped lists, kind filters, and Clear", () => {
  const source = readSrc("pages/ActivityPage.tsx");

  assert.ok(source.includes("function ActivityCard("), "cards are a dedicated component");
  assert.ok(
    source.includes('className="absolute right-2 top-2 flex items-center gap-0.5"'),
    "copy and dismiss share the top-right cluster",
  );
  assert.ok(
    source.includes('className="h-7 w-7 text-[var(--c-ink-3)]"'),
    "the dismiss button uses the compact top-right sizing",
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

  // Grouped sections: all finished states share the Earlier group.
  assert.ok(source.includes('title="Running"'), "Running group exists");
  assert.ok(!source.includes('title="Needs attention"'), "no Needs attention group");
  assert.ok(source.includes('title="Earlier"'), "Earlier group exists");
  assert.ok(source.includes("item.state === \"failed\""), "failed items join the Earlier group");
  assert.ok(source.includes("item.state === \"needs_attention\""), "needs-attention items join the Earlier group");
  assert.ok(source.includes("failureCause(item)"), "failure cause is rendered plainly");
  assert.ok(!source.includes("Could not finish"), "no colored failure banner remains");
  assert.ok(!source.includes("Needs your input"), "no attention banner remains");

  // Kind filters and bulk clear.
  assert.ok(source.includes('ariaLabel="Activity kinds"'), "kind filter tabs are labelled");
  for (const label of ["Books", "Models", "Voices", "System"]) {
    assert.ok(source.includes(`label: \`${label} (`), `${label} filter exists`);
  }
  assert.ok(source.includes("Cleared activity."), "Clear shows the activity toast");
  assert.ok(source.includes("api.clearActivity()"), "Clear clears the registry");
});

test("ModelsPage keeps storage, GPU, and Hugging Face status in popovers with a calm two-row toolbar", () => {
  const source = readSrc("pages/ModelsPage.tsx");

  assert.ok(
    source.includes('ariaLabel="Storage and GPU memory"'),
    "the storage popover is labelled for assistive tech",
  );
  assert.ok(source.includes("ModelFoldersControl"), "the storage popover renders the shared ModelFoldersControl");
  assert.ok(source.includes("GPU memory"), "GPU memory is reported");
  assert.ok(source.includes("gpu_used_by_abogen_bytes"), "used GPU memory is shown");
  assert.ok(source.includes("gpu_holders"), "active GPU holders are displayed");
  assert.ok(source.includes("loaded_models"), "loaded models can be unloaded from the popover");
  assert.ok(source.includes("force: true"), "unload forces the model out of memory");
  assert.ok(
    source.includes('queryClient.invalidateQueries({ queryKey: ["models-memory"] })'),
    "unloading invalidates the shared memory query immediately",
  );
  assert.ok(
    source.includes('"No loaded model was found to unload."'),
    "an empty unload does not claim success",
  );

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

  // Two-row toolbar: Row 1 has wrapped full-label tabs and contextual Add provider;
  // Row 2 has Search plus a single Filters popover holding status and capability.
  assert.equal(
    source.match(/<UnderlineTabs\b/g)?.length,
    1,
    "the page has a single tab strip",
  );
  assert.ok(
    source.includes('className="flex-wrap"') && !source.includes("overflow-x-auto"),
    "tabs wrap cleanly with no horizontal scroll strip",
  );
  assert.ok(
    !source.includes("Add weights"),
    "global Add weights button is removed from the Models toolbar",
  );
  assert.ok(
    source.indexOf('{tab === "cloud" && (') < source.indexOf("Add provider"),
    "Add provider only appears on the API Providers tab",
  );
  assert.ok(
    !source.includes('role="group"'),
    "the inline install-state button group is gone from the toolbar",
  );
  const filtersPopover = sliceBetween(source, 'ariaLabel="Model filters"', "</Popover>");
  assert.ok(
    filtersPopover.includes('ariaLabel="Filter engines by install state"'),
    "the Filters popover holds the install-state dropdown",
  );
  assert.ok(
    filtersPopover.includes("options={INSTALL_FILTERS}") &&
      filtersPopover.includes("options={CAPABILITY_FILTERS}"),
    "the Filters popover holds both status and capability dropdowns",
  );
  assert.equal(
    source.match(/Filter engines by install state/g)?.length,
    1,
    "install-state filtering lives only inside the Filters popover",
  );
  assert.ok(
    source.includes("{apiProviders.length}/{totalApiProviderCount}"),
    "the API providers tab counts configured providers against every listed provider",
  );
  assert.ok(
    !source.includes("One row per engine."),
    "the local tab no longer carries a helper description row",
  );
  assert.ok(
    source.includes('ariaLabel="Model filters"'),
    "single Filters popover is present",
  );
  assert.ok(
    source.includes("EngineAboutModal"),
    "About icon opens the shared EngineAboutModal",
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

  const engineDialog = readSrc("components/models/EngineDialog.tsx");
  assert.equal(
    engineDialog.includes("Add weights"),
    false,
    "custom weights are removed from EngineDialog",
  );
  assert.ok(
    engineDialog.includes("DeviceChip"),
    "EngineDialog names the hardware route with the shared chip",
  );
  const foldersCategory = readSrc("pages/settings/FoldersCategory.tsx");
  assert.ok(
    foldersCategory.includes("ModelFoldersControl"),
    "Settings > Library & Integrations shares ModelFoldersControl",
  );
});

test("EngineDialog uses a simple variant list without radio wizard steps or checkbox multi-select", () => {
  const source = readSrc("components/models/EngineDialog.tsx");

  assert.ok(!source.includes("RadioCardGroup"), "old radio wizard group is removed");
  assert.ok(
    !source.includes('Section title="Setup steps"'),
    "old guided setup step checklist is removed",
  );
  assert.ok(!source.includes("SetupStepRow"), "old SetupStepRow is removed");
  assert.ok(!source.includes("Checkbox"), "no checkbox multi-select remains");
  assert.ok(
    source.includes("onLicenseRequired"),
    "license acceptance is delegated to a separate modal after Install",
  );
});
