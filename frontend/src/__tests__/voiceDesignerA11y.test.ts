import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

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
  assert.ok(source.includes("<ToggleChip"), "presets render as optional suggestion chips");
  assert.ok(
    source.includes("rows={4}"),
    "free-text specs use a clean four-line description textarea",
  );
  assert.ok(
    source.includes('id="designer-prompt"') && source.includes("<TagPromptInput"),
    "choices-only specs keep the shared tag prompt input",
  );
});

test("Generated takes render as one simple list with take number, play, duration, seed, and use", () => {
  const source = readSrc(modalPath);

  assert.ok(source.includes('role="listbox"'), "takes are an accessible listbox");
  assert.ok(source.includes('role="option"'), "each take is a listbox option");
  assert.ok(source.includes("aria-selected={selected}"), "the selected take is announced");
  assert.ok(
    source.includes('aria-current={selected ? "true" : undefined}'),
    "the current take is marked",
  );
  assert.ok(source.includes("Take {index + 1}"), "each row is labelled Take N");
  assert.ok(source.includes("seed {take.seed}"), "each row shows its seed");
  assert.ok(source.includes("duration_seconds.toFixed(1)"), "each row shows its duration");
  assert.ok(source.includes("Play take"), "each row has a labelled play action");
  assert.ok(source.includes("Stop take"), "the play action becomes stop while playing");
  assert.ok(
    source.includes("onClick={() => selectTake(take)}"),
    "clicking a take row selects it as the active take",
  );
  assert.ok(source.includes("selected &&"), "the selected state carries visible text");
  assert.ok(source.includes("Selected"), "selection is not conveyed by color alone");

  assert.equal(source.includes("sm:grid-cols-3"), false, "takes are not a three-column card grid");
  assert.equal(source.includes("grid-cols-3"), false, "no three-column take grid remains");
  assert.equal(source.includes("role=\"button\""), false, "take rows are not generic button cards");
  assert.equal(source.includes("bg-gradient"), false, "no decorative gradients are used");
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
    source.includes('aria-labelledby="designer-takes-label"'),
    "the takes section is named by its heading",
  );
  assert.ok(
    source.includes('id="designer-takes-label"'),
    "the takes heading exists for the labelled section",
  );
  assert.ok(
    source.includes('htmlFor="designer-language"'),
    "the language dropdown has a visible label",
  );

  assert.ok(source.includes('aria-live="polite"'), "status updates use a polite live region");
  assert.ok(source.includes('aria-atomic="true"'), "the live region announces as one unit");
  assert.ok(source.includes('role="status"'), "the live region exposes status semantics");
  for (const message of [
    "Generating takes...",
    "takes ready",
    "Take generation failed: ",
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
    source.includes('errors.seed ? "designer-seed-error" : "designer-seed-help"'),
    "the seed field points at its error or help text",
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

test("ModelVoiceDesignerModal supports seeds, reference anchors, and anchor upgrades", () => {
  const source = readSrc(modalPath);

  assert.ok(source.includes("seedInput"), "the seed is editable");
  assert.ok(source.includes('id="designer-seed"'), "the seed field has an id");
  assert.ok(
    source.includes("seeds: parsedSeed !== null ? [parsedSeed] : undefined"),
    "a typed seed is passed to take generation",
  );
  assert.ok(source.includes("seed: parsedSeed"), "the saved voice keeps the chosen seed");
  assert.ok(source.includes("seed {take.seed}"), "each take displays its seed");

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

  assert.ok(tag.includes("--c-focus-border"), "the tag input uses the neutral focus border");
  assert.ok(source.includes("min-h-[44px] min-w-0"), "take rows meet the mobile target size");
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
    source.includes('maxWidth="max-w-3xl"'),
    "the designer is a wide two-column studio",
  );
  assert.ok(
    source.includes("grid grid-cols-1 gap-5 md:grid-cols-2"),
    "the studio lays setup and preview side by side on desktop",
  );
  assert.ok(source.includes('variant="accent"'), "the primary CTA uses the accent button");
  assert.ok(source.includes("Save voice"), "the footer offers Save voice");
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
