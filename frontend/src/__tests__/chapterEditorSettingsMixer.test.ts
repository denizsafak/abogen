import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";
import type { SettingSchemaItem } from "../api/types.ts";
import { getSettingOptions } from "../lib/settingsCore.ts";

function readSrc(relativePath: string): string {
  return readFileSync(new URL(relativePath, import.meta.url), "utf8");
}

function sourceFiles(dir: URL): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = new URL(`${entry.name}${entry.isDirectory() ? "/" : ""}`, dir);
    if (entry.isDirectory()) out.push(...sourceFiles(full));
    else if (/\.(ts|tsx)$/.test(entry.name)) out.push(full.pathname);
  }
  return out;
}

test("chapter editor selects/toggles chapters and never references a TTS engine", () => {
  const modal = readSrc("../components/studio/ChapterEditorModal.tsx");

  // No audio preview path at all: opening or using the pop-up can never
  // call the preview endpoint or load a TTS pipeline.
  for (const forbidden of [
    "useVoicePreview",
    "togglePreview",
    "previewVoice",
    "VoicePickerModal",
    "defaultVoiceId",
    "chapterProviders",
    "resolveChapterVoiceDisplay",
  ]) {
    assert.ok(!modal.includes(forbidden), `ChapterEditorModal must not reference ${forbidden}`);
  }
  assert.ok(!modal.includes(">Sample<"), "the Sample button must be gone");
  assert.ok(!modal.includes("Default voice"), "per-chapter voice choice must be gone");

  // Chapter selection and enable toggling stay wired to row and checkbox.
  assert.match(modal, /onClick=\{\(\) => setSelectedIdx\(idx\)\}/, "rows select a chapter");
  assert.match(modal, /enabled: e\.target\.checked/, "checkbox toggles chapter inclusion");
  assert.match(modal, /bulkToggleChapters\(c, "all"\)/, "Select all still works");
  assert.match(modal, /bulkToggleChapters\(c, "invert"\)/, "Invert still works");

  // Spoken Preview shows cleaned text only (the processed-text endpoint).
  assert.ok(modal.includes("processedPreviewMode"), "Spoken Preview tab stays");
  assert.ok(modal.includes("previewProcessedChapters"), "spoken preview fetches cleaned text");

  // The preview box mirrors the editor geometry (same padding, font,
  // min-height and flex fill) so the two views line up text-for-text.
  assert.equal(
    modal.split("min-h-[340px] flex-1").length - 1,
    2,
    "editor and preview share the same height/fill geometry"
  );
  assert.ok(!modal.includes("p-3.5"), "preview must not use the old mismatched padding");
  assert.ok(modal.includes("p-3 font-sans text-[13px]"), "preview matches editor padding and font");

  // The New page must not pass voice/provider props into the pop-up.
  const page = readSrc("../pages/NewAudiobookPage.tsx");
  const modalStart = page.indexOf("<ChapterEditorModal");
  const modalCall = page.slice(modalStart, page.indexOf("/>", modalStart));
  assert.ok(!modalCall.includes("defaultVoiceId"), "New page passes no voice into the chapter pop-up");
  assert.ok(!modalCall.includes("providers="), "New page passes no providers into the chapter pop-up");
});

test("no collapsible Advanced options pattern remains anywhere in the frontend", () => {
  const srcRoot = new URL("../", import.meta.url);
  for (const file of sourceFiles(srcRoot)) {
    if (file.endsWith("chapterEditorSettingsMixer.test.ts")) continue;
    const text = readFileSync(file, "utf8");
    assert.ok(!text.includes("Advanced options"), `${file} must not render an Advanced options disclosure`);
    assert.ok(!/advancedOpen/.test(text), `${file} must not keep collapsed-advanced state`);
    assert.ok(!/setAdvancedSections/.test(text), `${file} must not keep collapsed-advanced state`);
    assert.ok(!/absAdvanced/.test(text), `${file} must not keep the Audiobookshelf advanced disclosure`);
  }
});

test("book settings render through the shared SettingsField with no duplicated option lists", () => {
  const panel = readSrc("../components/studio/BookSettingsPanel.tsx");
  assert.ok(!panel.includes("Defaults from Settings"), "the label is removed");
  for (const duplicated of ["OUTPUT_FORMATS", "SUBTITLE_MODES", "SUBTITLE_FORMATS"]) {
    assert.ok(!panel.includes(duplicated), `BookSettingsPanel must not redefine ${duplicated}`);
  }
  assert.ok(panel.includes("SettingsField"), "panel renders schema fields through SettingsField");
  assert.ok(panel.includes("onValueChange"), "panel binds fields as per-book overrides");
  assert.ok(panel.includes("restoreValue"), "panel restores overrides to the global value");
  for (const key of [
    "output_format",
    "subtitle_mode",
    "subtitle_format",
    "save_mode",
    "speed",
    "silence_between_chapters",
    "replace_single_newlines",
    "use_spacy_segmentation",
    "word_substitutions_enabled",
    "generate_epub3",
    "use_gpu",
  ]) {
    assert.ok(panel.includes(`"${key}"`), `panel must render schema field ${key}`);
  }

  // Group titles come from the one shared heading component.
  const field = readSrc("../components/settings/SettingsField.tsx");
  assert.ok(field.includes("export function SettingsGroupHeading"), "shared group heading exists");
  const settingsPage = readSrc("../pages/SettingsPage.tsx");
  assert.ok(settingsPage.includes("SettingsGroupHeading"), "Settings groups use the shared heading");
  assert.ok(panel.includes("SettingsGroupHeading"), "book panel groups use the shared heading");
  assert.ok(field.includes("getSettingOptions"), "SettingsField derives options from the schema");
  assert.ok(field.includes("item.min_value"), "slider ranges come from the schema");
  assert.ok(field.includes("item.max_value"), "slider ranges come from the schema");
});

test("getSettingOptions is the single derivation for option lists on every page", () => {
  const base: SettingSchemaItem = {
    key: "output_format",
    type: "str",
    default: "wav",
    min_value: null,
    max_value: null,
    valid_values: ["wav", "mp3"],
    scope: "all",
    category: "output",
    widget: "select",
    description: "Audio output format",
    label: "Output voice format",
    option_labels: { wav: "WAV (Lossless)", mp3: "MP3" },
  };
  assert.deepEqual(getSettingOptions(base), [
    { value: "wav", label: "WAV (Lossless)" },
    { value: "mp3", label: "MP3" },
  ]);

  const labelsOnly: SettingSchemaItem = {
    ...base,
    key: "subtitle_mode",
    valid_values: null,
    option_labels: { Sentence: "Sentence", Disabled: "Disabled" },
  };
  assert.deepEqual(
    getSettingOptions(labelsOnly).map((o) => o.value),
    ["Sentence", "Disabled"],
    "option_labels keys act as the allowed values"
  );

  const freeText: SettingSchemaItem = { ...base, valid_values: null, option_labels: null };
  assert.deepEqual(getSettingOptions(freeText), [], "free-text settings have no option list");
});

test("drop box shimmer classes are restored and honour reduced motion", () => {
  const page = readSrc("../pages/NewAudiobookPage.tsx");
  assert.ok(page.includes("abogen-shimmer-layer"), "drop box carries the shimmer layer class");
  assert.ok(page.includes("abogen-shimmer-sweep"), "drop box renders the shimmer sweep element");

  const css = readSrc("../styles/globals.css");
  assert.ok(css.includes("@keyframes abogen-shimmer"), "shimmer keyframes still exist");
  // Slow diagonal sweep: long cycle, band axis and travel both run from
  // the top-left toward the bottom-right.
  assert.ok(css.includes("abogen-shimmer 13s"), "shimmer cycle is slow");
  assert.ok(css.includes("135deg"), "shimmer band axis is diagonal");
  assert.ok(css.includes("translate3d(-52%, -130%, 0)"), "shimmer starts at the top-left");
  assert.ok(css.includes("translate3d(52%, 130%, 0)"), "shimmer ends at the bottom-right");
  const reduced = css.slice(css.indexOf("@media (prefers-reduced-motion: reduce)"));
  assert.ok(reduced.includes(".abogen-shimmer-sweep"), "reduced motion covers the shimmer");
  assert.match(reduced, /\.abogen-shimmer-sweep\s*\{[^}]*display: none/, "reduced motion hides the sweep");
});

test("voice mixer uses the shared list row and dialogs, with removed sections gone", () => {
  const mixer = readSrc("../components/voices/KokoroVoiceMixerModal.tsx");
  assert.ok(!mixer.includes("Export only"), "the Export only button is gone");
  assert.ok(!mixer.includes("SEGMENT_OPACITIES"), "the blend bar is gone");
  assert.ok(!mixer.includes("Mix Name"), "no persistent Mix Name field (naming happens in dialogs)");
  assert.ok(mixer.includes("ListRow"), "saved mixes use the shared list-row container");
  assert.ok(mixer.includes("useDialog"), "important actions use the shared dialog system");
  assert.ok(mixer.includes("GenderIcon"), "voice rows show gender icons");
  assert.ok(mixer.includes("LanguageFlagIcon"), "voice rows show language flags");
  assert.ok(mixer.includes("togglePreview"), "audio preview stays an explicit user action");

  // Voice rows keep a stable alphabetical order (activating a voice
  // never moves its row), Equalize is gone, language/preview actions
  // live in the modal header, and a dirty row shows Save alone.
  assert.ok(!mixer.includes("Equalize"), "Equalize button and logic are removed");
  assert.ok(!mixer.includes("aActive"), "voices are no longer sorted active-first");
  assert.ok(!mixer.includes("localeCompare"), "voices keep catalog (desktop) order, grouped by language");
  assert.ok(!mixer.includes("Object.keys(kokoroProfiles).sort()"), "saved mixes are not alphabetically sorted");
  assert.ok(mixer.includes("displayNames"), "mixes render in creation (added) order");
  assert.ok(mixer.includes("setOrderedNames"), "mixer tracks creation order explicitly");
  const voiceUtils = readSrc("../components/voices/voiceUtils.ts");
  assert.ok(!voiceUtils.includes("compareMixNames"), "catalog mixes keep stored (added) order, no name sorting");
  assert.ok(mixer.includes("Reset"), "the weights action is labelled Reset");
  assert.ok(!mixer.includes("handleClear"), "the old Clear action is renamed to Reset");
  assert.ok(mixer.includes('aria-label="Clear voice search"'), "voice search has a clear (X) button");
  assert.ok(mixer.includes("data-voice-id"), "voice rows are addressable for scroll navigation");
  assert.ok(mixer.includes("enabled voice"), "pills are labelled for assistive tech");
  assert.ok(!mixer.includes("enabled above"), "pills carry no visible text");
  assert.ok(!mixer.includes("enabled below"), "pills carry no visible text");
  assert.ok(mixer.includes("scrollToEnabled"), "pills scroll the list to the nearest enabled voice");
  assert.ok(mixer.includes("left-1/2"), "pills are centred in the voice list");
  assert.ok(mixer.includes('hasToast ? "bottom-24" : "bottom-2"'), "below pill lifts clear of toast notifications");
  assert.ok(
    mixer.split('variant="primary"').length - 1 >= 2,
    "row Save buttons share the primary style with Save & Use Mix"
  );
  assert.ok(mixer.includes("clientHeight - rowHeight"), "pill jumps centre the enabled voice in the viewport");
  assert.ok(mixer.includes("pendingVoiceCenter"), "opening a mix centres its first enabled voice");
  assert.ok(mixer.includes("centerRowInList"), "voice centring is shared by pills and open-scroll");
  assert.ok(mixer.includes("data-mix-name"), "mix rows are addressable for scroll-to-new");
  assert.ok(mixer.includes("scrollIntoView"), "creating a mix scrolls it into view");
  assert.ok(mixer.includes("max-h-[50vh]"), "voice list is taller on mobile (viewport-relative height)");
  assert.ok(mixer.includes("mixLangLabel"), "mix rows keep the flag icon (labelled by language)");
  assert.ok(!mixer.includes("{mixLangLabel} ·"), "mixer rows do not render the language name text");
  const voiceUtilsSrc = readSrc("../components/voices/voiceUtils.ts");
  assert.ok(!voiceUtilsSrc.includes("Custom Mix ("), "catalog custom mixes use flag + voice count, not Custom Mix (n voices)");
  assert.ok(voiceUtilsSrc.includes("${langInfo.label} ·"), "catalog custom mixes display the language name");
  assert.ok(!mixer.includes("max-h-80"), "saved mixes list does not scroll internally on mobile");
  assert.ok(!mixer.includes('"Save Mix"'), "the footer Save Mix button is removed (rows save themselves)");
  assert.ok(mixer.includes("Unsaved changes in:"), "unsaved mixes warn persistently in the footer");
  assert.ok(mixer.includes("Discard unsaved mixes?"), "closing with unsaved mixes asks first");
  assert.ok(mixer.includes("saveMix(key, { silent: true, alsoSaving: toSave })"), "Save & Use saves every unsaved mix in one batch");
  assert.ok(mixer.includes("Save (${saveAndUseCount})"), "Save & Use label shows how many mixes it will save");
  assert.ok(mixer.includes("headerActions={headerActions}"), "language and preview sit in the modal header");
  assert.ok(!mixer.includes("Adjust each voice's slider"), "the name/description block is removed");
  assert.ok(mixer.includes("{!dirty && ("), "icon actions hide while the row shows Save");
  assert.ok(mixer.includes("[@media(hover:none)]:static!"), "row actions stay in flow on touch devices");
  assert.ok(mixer.includes("md:absolute"), "row actions overlay on wide screens (no layout animation)");
  assert.ok(mixer.includes("md:group-hover:opacity-100"), "hover fades row actions in over the title space");
  assert.ok(!mixer.includes("transition-[max-width,opacity]"), "no max-width animation (it caused flicker/lag)");
  assert.ok(mixer.includes("md:group-hover:pr-[7.5rem]"), "hover reserves the icon zone so text never runs under the buttons");

  const modal = readSrc("../components/ui/Modal.tsx");
  assert.ok(modal.includes("headerActions"), "shared Modal supports header actions");

  const catalog = readSrc("../components/voices/VoiceCatalog.tsx");
  assert.ok(catalog.includes("<ListRow"), "Voices catalog rows use the same shared ListRow");
  const primitives = readSrc("../components/ui/primitives.tsx");
  assert.ok(primitives.includes("export function ListRow"), "ListRow is defined once in primitives");
});
