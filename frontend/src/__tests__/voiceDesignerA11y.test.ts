import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { insertSampleTag, parseSampleTags } from "../lib/sampleTags.ts";

const readSrc = (path: string) => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");

const modalPath = "components/voices/ModelVoiceDesignerModal.tsx";
const tagPath = "components/voices/TagPromptInput.tsx";

test("ModelVoiceDesignerModal fixes the provider and renders no engine picker", () => {
  const source = readSrc(modalPath);

  assert.ok(
    source.includes("provider: ProviderDescriptor | null"),
    "the modal accepts one fixed provider descriptor",
  );
  assert.ok(
    source.includes("Design a voice for ${provider.name}"),
    "the title names the fixed engine",
  );
  assert.ok(
    source.includes('Edit "${initialVoice.name}" for ${provider.name}'),
    "the edit title names the saved voice and fixed engine",
  );
  assert.ok(
    source.includes("subtitle={`Voices saved here work only with ${provider.name}.`}"),
    "the subtitle states that voices stay with this model",
  );

  assert.equal(source.includes("Voice design engine"), false, "no engine picker label exists");
  assert.equal(source.includes("handleEngineChange"), false, "no engine change handler exists");
  assert.equal(source.includes("designEngines"), false, "no engine list is derived");
  assert.equal(source.includes("<Dropdown"), false, "no dropdown is rendered for engines");
  assert.equal(source.includes('ariaLabel="Voice design engine"'), false, "no engine dropdown name");
});

test("OmniVoice uses choices_only while free-text specs keep free_text", () => {
  const source = readSrc(modalPath);

  assert.ok(
    source.includes('engineSpec?.mode === "attributes_only"'),
    "the schema mode selects choices-only behavior",
  );
  assert.ok(source.includes("const choicesOnly"), "the choices-only flag is derived from the spec");
  assert.ok(
    source.includes('mode={choicesOnly ? "choices_only" : "free_text"}'),
    "only the attribute-only spec disables free typing",
  );
  assert.ok(
    source.includes("exclusiveGroups={exclusiveGroups}"),
    "mutually exclusive groups come from the spec",
  );
  assert.ok(
    source.includes("engineSpec?.mutually_exclusive_groups"),
    "the schema flag drives exclusive groups",
  );
  assert.ok(source.includes("attribute_groups"), "attributes come from the schema");
  assert.ok(source.includes('ariaLabel="Attribute language"'), "the EN/ZH control is labelled");
  assert.ok(
    source.includes('aria-labelledby="designer-language-label"'),
    "the visible language label names the control group",
  );
  assert.ok(source.includes('id="designer-language-label"'), "the language label has an id");
  assert.ok(source.includes('{ value: "en", label: "EN" }'), "the EN toggle exists");
  assert.ok(source.includes('{ value: "zh", label: "ZH" }'), "the ZH toggle exists");
  assert.ok(source.includes("presets"), "free-text specs can offer presets");
  assert.ok(
    source.includes("<PresetButtons"),
    "presets render as the shared compact preset buttons",
  );
  assert.ok(
    source.includes("rows={4}"),
    "free-text specs use a clean four-line description textarea",
  );
  assert.ok(
    source.includes('id="designer-prompt"') && source.includes("<TagPromptInput"),
    "choices-only specs keep the shared tag prompt input",
  );
});

test("The Voices page and Voice Designer share compact presets and the language dropdown", () => {
  const page = readSrc("pages/VoicesPage.tsx");
  const source = readSrc(modalPath);
  const presets = readSrc("components/ui/PresetButtons.tsx");
  const sampleLines = readSrc("lib/sampleLines.ts");

  assert.ok(presets.includes("export function PresetButtons"), "one shared preset row exists");
  assert.ok(presets.includes('variant="ghost"'), "presets use the compact ghost button");
  assert.ok(presets.includes("h-7 text-[11px]"), "presets match the preview sentence style");
  assert.ok(
    presets.includes("aria-pressed={preset.active}"),
    "the active preset is announced",
  );
  assert.ok(presets.includes("maxLabelLength"), "labels can be truncated");
  assert.ok(page.includes("<PresetButtons"), "the Voices page uses the shared preset row");
  assert.ok(source.includes("<PresetButtons"), "the designer uses the shared preset row");
  assert.ok(
    source.indexOf('placeholder="Describe the voice') < source.indexOf("<PresetButtons"),
    "designer presets sit under the voice description textarea",
  );
  assert.ok(
    source.includes("ariaLabel: `Use preset ${preset.label}`"),
    "each designer preset is named",
  );
  assert.ok(
    source.includes('ariaLabel="Sample line presets"') &&
      source.includes("ariaLabel: `Use sample line ${preset.label}`"),
    "Sample line presets use the same shared preset row",
  );
  assert.ok(
    source.includes("SAMPLE_LINE_PRESETS") &&
      page.includes("SAMPLE_LINE_PRESETS") &&
      sampleLines.includes("export const SAMPLE_LINE_PRESETS"),
    "Voices and Voice Designer share one sample-line preset list",
  );
  assert.ok(
    source.includes("engineSpec?.sample_presets") &&
      source.includes("parseSampleTags(engineSpec?.tag_hint)"),
    "the designer consumes model-specific sample presets and inline tag hints",
  );
  assert.ok(source.includes("<LanguageSelect"), "the designer uses the flag language dropdown");
  assert.ok(source.includes('id="designer-language"'), "the language trigger keeps its id");
});

test("The generation queue keeps Generate, shows each job's parameters, and cancels per item", () => {
  const source = readSrc(modalPath);

  assert.ok(source.includes("interface DesignQueueItem"), "queued jobs use one typed queue item");
  for (const field of [
    "prompt: string",
    "language: string",
    "requestedSeed: number | null",
    "sampleText: string",
    "take: DesignedTakeItem | null",
  ]) {
    assert.ok(source.includes(field), `a queue item keeps ${field}`);
  }
  assert.ok(source.includes('status: "queued" as const'), "Generate snapshots a queued job");
  assert.ok(source.includes('status: "generating" as const'), "a job moves to generating");
  assert.ok(source.includes('status: "canceled" as const'), "a job can be canceled on its own");
  assert.ok(source.includes('status: "failed" as const'), "a failed job stays visible");
  assert.ok(source.includes("count: 1"), "each job asks for exactly one preview");
  assert.ok(source.includes("Play preview"), "a ready job has a labelled play action");
  assert.ok(source.includes("Pause preview"), "the play action becomes pause while playing");
  assert.ok(source.includes("duration_seconds.toFixed(1)"), "a ready job shows its duration");
  assert.ok(source.includes("Seed"), "a ready job shows its seed");
  assert.ok(source.includes("Queued"), "a waiting job shows its status");
  assert.ok(source.includes("Generating..."), "a running job shows its status");
  assert.ok(source.includes("item.elapsedSec"), "a running job counts elapsed seconds");
  assert.ok(source.includes('role="progressbar"'), "a running job has a progress indicator");
  assert.ok(
    source.includes("cancelQueueItem(item.id)"),
    "every queued and generating job has its own Cancel button",
  );
  assert.ok(
    source.indexOf("Generate") < source.indexOf("Generation queue"),
    "the queue renders under the Generate button",
  );

  assert.equal(source.includes('role="listbox"'), false, "no take listbox remains");
  assert.equal(source.includes('role="option"'), false, "no take options remain");
  assert.equal(source.includes("selectedTakeId"), false, "no single take selection remains");
  assert.equal(
    source.includes("generating ? ("),
    false,
    "Generate never turns into a single global Cancel",
  );

  const queueStart = source.indexOf("queue.map((item)");
  const queueEnd = source.indexOf("supportsAnchor && (selectedTake", queueStart);
  assert.ok(queueStart > 0 && queueEnd > queueStart, "the queue markup is found");
  const queueMarkup = source.slice(queueStart, queueEnd);
  assert.equal(
    (queueMarkup.match(/Seed\{" "\}/g) ?? []).length,
    1,
    "each queue row shows its seed exactly once",
  );
  assert.ok(queueMarkup.includes("<ListRow"), "ready preview rows use the shared list row");
  assert.ok(
    queueMarkup.includes("handlePickQueueItem(item.id)"),
    "picking a ready row selects it for save",
  );
  assert.ok(
    queueMarkup.includes("aria-pressed={isSelected}"),
    "the selected ready row exposes its pressed state",
  );
  assert.ok(
    queueMarkup.includes("{!isReady && (") &&
      queueMarkup.includes("DESIGN_QUEUE_STATUS_LABELS[item.status]"),
    "ready rows do not repeat a Ready label above the prompt",
  );
  assert.equal(queueMarkup.includes("Use for save"), false, "the separate use-for-save button is gone");
  assert.equal(
    queueMarkup.includes("Selected for save"),
    false,
    "the separate selected-for-save button is gone",
  );
});

test("The Preview column owns the desktop scroll instead of the queue list", () => {
  const source = readSrc(modalPath);

  assert.ok(
    source.includes("md:h-full md:min-h-0 md:overflow-y-auto md:overscroll-contain"),
    "the Preview column is the scroll container on desktop",
  );
  assert.ok(
    source.includes("const rightColumn = (\n    <div className=\"flex flex-col gap-3\">"),
    "the Preview column flows inside its scroll container instead of pinning its header",
  );
  assert.equal(
    source.includes("min-h-0 flex-1 space-y-2 overflow-y-auto"),
    false,
    "the generation queue no longer scrolls independently inside the Preview column",
  );
  assert.ok(
    source.includes('<ul className="space-y-2 pr-0.5">'),
    "the queue list flows with the Preview column",
  );
});

test("Every field has a visible label, tied validation, and a polite live region", () => {
  const source = readSrc(modalPath);

  assert.ok(
    source.includes('htmlFor="designer-prompt"'),
    "the free-text prompt has a visible label",
  );
  assert.ok(
    source.includes('htmlFor="designer-sample-text"'),
    "preview text has a visible label",
  );
  assert.ok(source.includes('htmlFor="designer-seed"'), "the seed field has a visible label");
  assert.ok(
    source.includes('htmlFor="designer-voice-name"'),
    "the voice name field has a visible label",
  );
  assert.ok(
    source.includes('aria-labelledby="designer-preview-label"'),
    "the preview section is named by its heading",
  );
  assert.ok(
    source.includes('id="designer-preview-label"'),
    "the preview heading exists for the labelled section",
  );
  assert.ok(
    source.includes('htmlFor="designer-language"'),
    "the language dropdown has a visible label",
  );

  assert.ok(source.includes('aria-live="polite"'), "status updates use a polite live region");
  assert.ok(source.includes('aria-atomic="true"'), "the live region announces as one unit");
  assert.ok(source.includes('role="status"'), "the live region exposes status semantics");
  assert.ok(
    source.includes('className="sr-only"'),
    "the live region is screen-reader only, not a second visible status line",
  );
  for (const message of [
    "Generating preview...",
    "Preview ready",
    "Preview failed",
    "Voice saved",
  ]) {
    assert.ok(source.includes(message), `the live region announces "${message}"`);
  }

  assert.ok(
    source.includes('aria-invalid={Boolean(errors.name) || undefined}'),
    "the name field marks its invalid state",
  );
  assert.ok(
    source.includes('aria-describedby={errors.name ? "designer-name-error" : undefined}'),
    "the name field points at its error message",
  );
  assert.ok(source.includes('id="designer-name-error"'), "the name error element exists");
  assert.ok(
    source.includes('aria-invalid={Boolean(errors.seed) || undefined}'),
    "the seed field marks its invalid state",
  );
  assert.ok(
    source.includes('aria-describedby={errors.seed ? "designer-seed-error" : undefined}'),
    "the seed field points at its error message only",
  );
  assert.equal(
    source.includes("designer-seed-help"),
    false,
    "the old take-seed helper text is gone",
  );
  assert.ok(source.includes('id="designer-seed-error"'), "the seed error element exists");
  assert.ok(
    source.includes('describedBy={errors.prompt ? "designer-prompt-error" : undefined}'),
    "the prompt input points at its error message",
  );
  assert.ok(source.includes('id="designer-prompt-error"'), "the prompt error element exists");
});

test("TagPromptInput keeps keyboard navigation, Escape layering, tag removal, and labels", () => {
  const tag = readSrc(tagPath);

  assert.ok(tag.includes("handlePanelKeyDown"), "the popover has a keyboard handler");
  assert.ok(
    tag.includes('event.key === "ArrowDown" || event.key === "ArrowUp"'),
    "arrow keys move between attributes",
  );
  assert.ok(tag.includes('event.key === "Enter"'), "Enter adds the focused attribute");
  assert.ok(tag.includes('event.key === "Home" || event.key === "End"'), "Home and End jump");
  assert.ok(tag.includes('event.key === "Escape"'), "Escape closes the picker");
  assert.ok(tag.includes("event.stopPropagation()"), "Escape is kept away from the hosting modal");
  assert.ok(tag.includes("focusTrigger()"), "focus returns to the picker trigger");
  assert.ok(tag.includes("focusableInPanel"), "the picker traps Tab inside itself");
  assert.ok(tag.includes('event.key === "Tab"'), "Tab wrapping is handled");
  assert.ok(tag.includes("aria-label={`Remove ${token}`}"), "tag removal is labelled per tag");
  assert.ok(
    tag.includes('event.key === "Backspace" && event.currentTarget.value.length === 0'),
    "Backspace removes a tag when the prompt is empty",
  );
  assert.ok(tag.includes("removeLastToken()"), "the Backspace path removes the last tag");
  assert.ok(
    tag.includes('aria-labelledby={mode === "choices_only" ? labelId : undefined}'),
    "choices-only mode is named by a visible heading",
  );
  assert.ok(tag.includes("aria-invalid={invalid || undefined}"), "the prompt exposes invalid state");
  assert.ok(tag.includes("aria-describedby={resolvedDescribedBy}"), "the prompt exposes its message");
});

test("Voice Designer renders emotion tags as insertion chips and clears stale sample selections", () => {
  const source = readSrc(modalPath);
  const presets = readSrc("components/ui/PresetButtons.tsx");

  assert.ok(source.includes("const sampleTagPresets = useMemo"), "tag chips come from the schema hint");
  assert.ok(source.includes('ariaLabel="Emotion tags"'), "emotion tags share the preset chip row");
  assert.ok(source.includes("icon: <Plus"), "each emotion tag shows a plus icon");
  assert.ok(source.includes("keepFocus: true"), "tag clicks keep the sample input caret active");
  assert.ok(source.includes("insertSampleTagAtCursor(preset.tag)"), "tag clicks insert the tag token");
  assert.ok(
    source.includes("document.activeElement === input"),
    "the caret position is used only when the sample input is active",
  );
  assert.ok(
    source.includes("setSelectionRange(result.caret, result.caret)"),
    "the caret moves after the inserted tag",
  );
  assert.equal(
    source.includes("{engineSpec?.tag_hint && ("),
    false,
    "the raw emotion-tag hint paragraph is no longer rendered",
  );
  assert.ok(presets.includes("onMouseDown"), "preset chips can preserve input focus");
  assert.ok(presets.includes("event.preventDefault()"), "keepFocus prevents the blur on mousedown");

  assert.ok(source.includes("selectedSamplePresetId"), "one sample preset is tracked as selected");
  assert.ok(
    source.includes("handleSampleTextChange(preset.text, preset.id)"),
    "choosing a sample preset records its id",
  );
  assert.ok(
    source.includes("selectedSamplePresetId === preset.id"),
    "the active sample preset follows the recorded selection",
  );
  const promptHandlerStart = source.indexOf("const handlePromptChange =");
  const promptHandlerEnd = source.indexOf("const handlePickPromptPreset", promptHandlerStart);
  assert.ok(
    source.slice(promptHandlerStart, promptHandlerEnd).includes("setSelectedSamplePresetId(null)"),
    "changing the voice description clears the selected sample preset",
  );
  const nameStart = source.indexOf('id="designer-voice-name"');
  const nameEnd = source.indexOf("placeholder=", nameStart);
  assert.ok(
    source.slice(nameStart, nameEnd).includes("setSelectedSamplePresetId(null)"),
    "changing the voice name clears the selected sample preset",
  );
});

test("sample tag hints parse into insertion tokens and reuse the caret", () => {
  assert.deepEqual(
    parseSampleTags("Emotion tags: <angry>, <laugh>, <sigh>").map((item) => item.tag),
    ["<angry>", "<laugh>", "<sigh>"],
  );
  const irodori = parseSampleTags("Emoji tags include: 👂 whisper, 😮‍💨 sigh");
  assert.deepEqual(irodori.map((item) => item.tag), ["👂", "😮‍💨"]);
  assert.equal(irodori[0].label, "👂 whisper");
  const irodoriV5 = parseSampleTags(
    "Annotation tags include: [笑い], [ため息], [咳], [泣き], <whisper>, <slow>",
  );
  assert.deepEqual(
    irodoriV5.map((item) => item.tag),
    ["[笑い]", "[ため息]", "[咳]", "[泣き]", "<whisper>", "<slow>"],
  );
  const breeze = parseSampleTags(
    "Inline tags from the Breeze examples: (sigh), (clears throat), [叹气]",
  );
  assert.deepEqual(breeze.map((item) => item.tag), ["(sigh)", "(clears throat)", "[叹气]"]);
  assert.deepEqual(insertSampleTag("Hello", "<laugh>"), {
    text: "Hello <laugh>",
    caret: "Hello <laugh>".length,
  });
  assert.deepEqual(insertSampleTag("Hello world", "<laugh>", { start: 5, end: 5 }), {
    text: "Hello<laugh> world",
    caret: 12,
  });
  assert.deepEqual(insertSampleTag("Hello world", "<laugh>", { start: 0, end: 5 }), {
    text: "<laugh> world",
    caret: 7,
  });
});

test("ModelVoiceDesignerModal supports seeds, reference anchors, and anchor upgrades", () => {
  const source = readSrc(modalPath);

  assert.ok(source.includes("seedInput"), "the seed is editable");
  assert.ok(source.includes('id="designer-seed"'), "the seed field has an id");
  assert.ok(
    source.includes("seeds: item.requestedSeed !== null ? [item.requestedSeed] : undefined"),
    "a typed seed is passed to take generation",
  );
  assert.ok(source.includes("seed: saveSeed"), "the saved voice keeps the chosen seed");
  assert.ok(
    source.includes("take ? take.seed : item.requestedSeed"),
    "a queue item displays its seed once in the shared metadata line",
  );

  assert.ok(source.includes("anchor_upgrade_available"), "the lock response is inspected");
  assert.ok(source.includes("setAnchorUpgrade"), "the anchor upgrade notice is stored");
  assert.ok(
    source.includes("Reference clip upgrade available"),
    "the anchor upgrade notice has a plain heading",
  );
  assert.ok(
    source.includes("Install {anchorUpgrade.variant_name}"),
    "the notice names the missing anchor model",
  );
  assert.ok(
    source.includes("openEngineSetup(anchorUpgrade.engine_id || provider.id"),
    "the anchor install action opens the model setup pop-up in place",
  );
  assert.ok(
    source.includes("openEngineSetup(provider.id)"),
    "the missing design model action opens the model setup pop-up",
  );
  assert.equal(
    source.includes('navigate("/models")'),
    false,
    "the designer never redirects away to the Models page",
  );
  assert.ok(
    source.includes("generate_anchor: true"),
    "locking asks the backend to create a reference anchor",
  );
  assert.ok(source.includes("attributesFromPrompt"), "attributes are mapped for locking");
  assert.ok(source.includes("initialVoice"), "an existing voice can be loaded");
});

test("ModelVoiceDesignerModal and TagPromptInput meet the touch, focus, motion, and footer rules", () => {
  const source = readSrc(modalPath);
  const tag = readSrc(tagPath);

  for (const [name, text] of [
    ["modal", source],
    ["tag input", tag],
  ] as const) {
    assert.ok(text.includes("min-h-[44px]"), `${name} has 44px mobile height targets`);
    assert.ok(text.includes("min-w-[44px]"), `${name} has 44px mobile width targets`);
    assert.ok(text.includes("sm:min-h-0"), `${name} restores compact desktop sizing`);
    assert.ok(
      text.includes("motion-reduce:transition-none"),
      `${name} respects prefers-reduced-motion`,
    );
    assert.ok(text.includes("ds-focus"), `${name} uses the shared neutral focus treatment`);
  }

  assert.ok(tag.includes("--c-field-border-active"), "the tag input uses the shared muted hover/focus border");
  assert.ok(
    source.includes("min-w-0 flex-1"),
    "the preview details share the row without overflowing",
  );
  assert.ok(
    source.includes("min-h-[44px] min-w-[44px] shrink-0"),
    "take play controls meet the mobile target size",
  );

  assert.ok(source.includes("footer={"), "the modal passes its footer through the footer prop");
  assert.ok(source.includes("<ModalFooter"), "the edge-to-edge footer uses ModalFooter");
  assert.ok(source.includes("<Modal"), "the modal is built on the shared Modal");
  assert.ok(source.includes('bodyLayout="fill"'), "the workspace fills the shared modal body");

  // A calm, non-scrolling two-column studio with a fixed footer.
  assert.ok(
    source.includes('maxWidth="max-w-5xl"'),
    "the designer is a wide two-column studio",
  );
  assert.ok(
    source.includes('height="h-[90dvh] md:h-[min(46rem,90dvh)]"'),
    "the designer is noticeably taller than before",
  );
  assert.ok(
    source.includes("grid grid-cols-1 gap-5 md:grid-cols-2"),
    "the studio lays setup and queue side by side on desktop",
  );
  assert.ok(
    source.includes("md:grid-cols-2 md:h-full md:min-h-0"),
    "the center divider spans the full studio height without extra padding",
  );
  assert.equal(
    source.includes("md:py-2"),
    false,
    "the divider has no top or bottom padding inside the studio grid",
  );
  assert.ok(
    source.includes("md:h-full md:min-h-0 md:border-b-0 md:border-r"),
    "the left column border spans its full height",
  );
  assert.equal(
    source.includes("overflow-y-auto p-5"),
    false,
    "the designer body no longer pads the centered divider",
  );
  assert.ok(source.includes('variant="accent"'), "the primary CTA uses the accent button");
  assert.ok(source.includes('"Save"'), "the footer offers Save");
  assert.equal(source.includes("Save & use"), false, "Save & use is consolidated into Save");
  assert.ok(source.includes('"Save changes"'), "edit mode offers Save changes");
  assert.equal(source.includes("Step {step + 1} of"), false, "there is no step counter");
  assert.equal(
    /isEditing && dirty/.test(source),
    false,
    "save is not gated behind dirty step logic",
  );

  // Closing or cancelling aborts the request and stops the backend worker.
  assert.ok(source.includes("abortControllerRef"), "the active request has an abort controller");
  assert.ok(source.includes("controller.abort()"), "cancel aborts the fetch request");
  assert.ok(
    source.includes("signal: controller.signal"),
    "the abort signal is forwarded to take generation",
  );
  assert.ok(
    source.includes("api.cancelDesignedTakes"),
    "the backend is asked to stop its worker",
  );
  assert.ok(
    source.includes("cancelActiveGeneration(true)"),
    "closing and Cancel both notify the backend",
  );
  assert.ok(
    source.includes("controller.signal.aborted || isAbortError(err)"),
    "user-initiated aborts never raise a spurious error",
  );
});

test("Designer preview failures stay on one surface and offer a CPU retry", () => {
  const source = readSrc(modalPath);
  // Only the queue runner matters here: saving the voice keeps its own banner.
  const runnerStart = source.indexOf("const runQueueItem = async");
  const runnerEnd = source.indexOf("runQueueItemRef.current = (item) =>");
  assert.ok(runnerStart > 0 && runnerEnd > runnerStart, "the queue runner is found");
  const runner = source.slice(runnerStart, runnerEnd);

  // A failed queue job is shown once, on its own card.
  assert.ok(
    runner.includes("error: fallback ? fallback.gpuError || fallback.message : message"),
    "the card carries the concise engine text",
  );
  assert.equal(
    runner.includes("setErrors({ general: message })"),
    false,
    "queue failures never leak into the form validation banner",
  );
  assert.equal(
    runner.includes('toastError("Could not generate the preview"'),
    false,
    "queue failures never raise a second toast",
  );
  assert.equal(
    runner.includes("Preview generation failed: "),
    false,
    "the full engine error is not dumped into the visible status line",
  );
  assert.ok(runner.includes('"Preview failed"'), "the live region announces a short failure");
  assert.ok(source.includes('className="sr-only"'), "the live region is screen-reader only");
  assert.ok(
    source.includes("errors.general &&"),
    "the form banner still exists for validation and save failures",
  );

  // The structured failure asks the shared CPU question, then retries in place.
  assert.ok(source.includes("extractGpuFallback(err)"), "the failure is recognized");
  assert.ok(source.includes("confirmCpuFallback(confirm, fallback)"), "the shared dialog is used");
  assert.ok(source.includes("allowCpuFallback: true"), "a confirmed retry allows the CPU");
  assert.ok(source.includes("canRetryOnCpu: true"), "a declined retry keeps a one-click option");
  assert.ok(
    source.includes("const retryQueueItemOnCpu = (id: string) =>"),
    "a failed card can still retry on the CPU later",
  );
  assert.ok(
    source.includes("allow_cpu_fallback: item.allowCpuFallback || undefined"),
    "the CPU permission is sent to the takes endpoint",
  );
  assert.ok(source.includes("Run on CPU"), "the failed card shows the CPU action");
});
