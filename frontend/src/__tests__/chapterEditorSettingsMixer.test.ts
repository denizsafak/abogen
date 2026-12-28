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

  // Chapter selection stays wired to the shared list row and checkbox.
  assert.ok(modal.includes("<ListRow"), "chapter rows use the shared ListRow (same colors as Saved Mixes and Voices)");
  assert.ok(modal.includes("handleRowClick"), "rows select chapters with file-manager semantics");
  assert.match(modal, /enabled: e\.target\.checked/, "checkbox toggles chapter inclusion");
  assert.match(modal, /bulkToggleChapters\(c, "all"\)/, "Select all still works");
  assert.match(modal, /bulkToggleChapters\(c, "invert"\)/, "Invert still works");

  // Selection vs checked state is explained on the listbox (no tall hint
  // paragraph), and the bulk bar only appears for multi-selections.
  assert.ok(modal.includes("Checked means included"), "checked vs selected is explained");
  assert.ok(modal.includes("aria-multiselectable"), "listbox advertises multi-selection");
  assert.ok(modal.includes("selectedCount > 1"), "bulk bar shows only for multi-selections");
  assert.ok(!modal.includes("Highlighted means selected\n            for bulk actions"), "no tall hint paragraph");

  // Shift range, Ctrl/Cmd toggle, keyboard selection and reordering.
  assert.ok(modal.includes("rangeIndices"), "Shift range selection uses the shared helper");
  assert.ok(modal.includes("event.ctrlKey || event.metaKey"), "Ctrl/Cmd click and Ctrl/Cmd+A supported");
  assert.ok(modal.includes("ArrowDown") || modal.includes("ArrowUp"), "arrow-key navigation supported");
  assert.ok(modal.includes("moveChaptersBlock"), "block reorder shared with drag and keyboard");

  // Drag starts only from the grip handle; the rest of the row scrolls/taps.
  assert.ok(modal.includes("data-chapter-grip"), "only the grip handle starts a drag");
  assert.ok(modal.includes("touch-none"), "grip captures touch drags without scrolling");
  assert.ok(modal.includes("setPointerCapture"), "drag uses pointer capture");
  assert.ok(modal.includes('aria-live="polite"'), "reorders are announced to screen readers");

  // Double click / double tap toggles the checked state on the row body.
  assert.ok(modal.includes("handleRowDoubleClick"), "plain double click toggles checked state");
  assert.ok(modal.includes("onDoubleClick"), "native double click wired on the row");

  // Mobile: the list flows with the modal body (no inner scroll box),
  // exactly like the Kokoro Voice Mixer saved-mixes list.
  assert.ok(modal.includes("lg:overflow-y-auto"), "inner list scroll is desktop-only");
  assert.ok(!modal.includes("max-h-[430px] divide-y"), "no fixed-height inner scroll on mobile");
  assert.ok(modal.includes("h-[46vh] max-h-[46vh]"), "both boxes share the same height/max-height, taller on mobile");
  assert.ok(!modal.includes("w-[3px]"), "no accent rail on chapter rows");

  // Spoken Preview shows cleaned text only (the processed-text endpoint).
  assert.ok(modal.includes("processedPreviewMode"), "Spoken Preview tab stays");
  assert.ok(modal.includes("previewProcessedChapters"), "spoken preview fetches cleaned text");

  // The preview box mirrors the editor geometry through one shared class
  // (padding, font, height and flex fill), and both boxes stay mounted -
  // switching tabs toggles visibility instead of remounting (no flicker).
  assert.ok(modal.includes("editorBoxClass"), "editor and preview share one geometry class");
  assert.equal(
    modal.split("editorBoxClass").length - 1 >= 3,
    true,
    "both boxes use the shared geometry"
  );
  assert.ok(modal.includes('"hidden"') || modal.includes("hidden"), "inactive box hides without unmounting");
  assert.ok(!modal.includes("Preparing cleaned spoken text"), "no loading-placeholder flash on tab switch");
  assert.ok(modal.includes("processedCacheRef"), "cleaned text is cached per chapter");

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
    "save_chapters_separately",
    "merge_chapters_at_end",
    "separate_chapters_format",
  ]) {
    assert.ok(panel.includes(`"${key}"`), `panel must render schema field ${key}`);
  }

  // Group titles come from the one shared heading component.
  const field = readSrc("../components/settings/SettingsField.tsx");
  assert.ok(field.includes("export function SettingsGroupHeading"), "shared group heading exists");
  const settingsPage = readSrc("../pages/SettingsPage.tsx");
  assert.ok(settingsPage.includes("SettingsGroupHeading"), "Settings groups use the shared heading");
  assert.ok(panel.includes("SettingsGroupHeading"), "book panel groups use the shared heading");
  // GPU acceleration is one global setting: no per-book or per-provider copy.
  assert.ok(!panel.includes('"use_gpu"'), "GPU is not a per-book override");
  const providerModal = readSrc("../components/models/DynamicModelConfigModal.tsx");
  assert.ok(!providerModal.includes("Use GPU Acceleration"), "GPU switch removed from model configuration");
  // Parent/child visibility comes from the shared visible_when rule, not
  // hand-rolled conditionals in the panel.
  assert.ok(!panel.includes('options.subtitle_mode !== "Disabled"'), "subtitle format visibility is rule-driven");
  assert.ok(!panel.includes('options.save_mode === "choose_output_folder"'), "output folder visibility is rule-driven");
  assert.ok(panel.includes("valuesByKey"), "panel passes parent values to the shared rule");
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
  const dropzone = readSrc("../components/ui/BookDropzone.tsx");
  assert.ok(dropzone.includes("abogen-shimmer-layer"), "BookDropzone carries the shimmer layer class");
  assert.ok(dropzone.includes("abogen-shimmer-sweep"), "BookDropzone renders the shimmer sweep element");

  const page = readSrc("../pages/NewAudiobookPage.tsx");
  assert.ok(page.includes("<BookDropzone"), "NewAudiobookPage uses the shared BookDropzone");
  assert.ok(page.includes("shimmer"), "NewAudiobookPage enables shimmer on BookDropzone");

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

test("api providers render in ModelsPage; the modal configures one provider", () => {
  const modelsPage = readSrc("../pages/ModelsPage.tsx");
  assert.ok(modelsPage.includes("providerListItems"), "ModelsPage builds provider list rows from presets + configured providers");
  assert.ok(!modelsPage.includes("Not configured"), "unconfigured rows show no status badge");
  assert.ok(!modelsPage.includes("<Badge>Configured</Badge>"), "configured is plain icon color, not a badge container");
  assert.ok(
    modelsPage.includes('configured ? "text-[var(--c-api)]" : "text-[var(--c-ink-3)]"'),
    "configured API providers show the blue API icon from the shared --c-api token (no Configured text)",
  );
  assert.ok(!modelsPage.includes("text-emerald-500"), "API providers are never marked with green styling");
  assert.ok(!modelsPage.includes("Set Default"), "no Set Default action in the API providers list");
  assert.ok(modelsPage.includes("min-w-0 flex-1"), "description section extends to full width");
  assert.ok(!modelsPage.includes("api_key_masked"), "no API key preview in the providers list");
  assert.ok(modelsPage.includes("Configure"), "unconfigured rows offer Configure");
  assert.ok(
    modelsPage.includes("<ListSection") && modelsPage.includes("<ListSectionRow"),
    "local engines, API providers and spaCy languages share the one ListSection list system",
  );
  assert.ok(!modelsPage.includes("<Card"), "no per-tab card wrapper duplicates the list surface");
  assert.ok(
    modelsPage.includes("API Providers (${apiProviders.length})"),
    "heading count counts configured providers only",
  );
  assert.ok(modelsPage.includes("configurePreset={configurePreset}"), "row Configure opens the shared modal prefilled");
  assert.ok(modelsPage.includes("isRowActive"), "Cancel button only renders on the active downloading/installing row");
  assert.ok(modelsPage.includes("engineGroups"), "ModelsPage groups curated & custom variants under one row per engine");
  assert.equal(
    modelsPage.includes("setActiveEngineModel"),
    false,
    "ModelsPage no longer requires selecting weights with Use",
  );
  assert.ok(
    modelsPage.includes("handleSetCapabilityPreference"),
    "ModelsPage keeps capability preferences for variants sharing a capability",
  );
  assert.ok(
    modelsPage.includes("Local models ("),
    "the local list carries a count header like API Providers",
  );
  assert.ok(
    modelsPage.includes("spaCy languages (${spacyInstalledCount}/${spacyTotalCount})"),
    "the spaCy list carries its own count header under Local",
  );
  assert.equal(
    modelsPage.includes('value: "spacy"'),
    false,
    "spaCy is no longer a separate Models tab",
  );
  assert.equal(
    modelsPage.includes("CustomWeightsModal"),
    false,
    "the custom weights modal is removed from ModelsPage",
  );
  assert.equal(modelsPage.includes("Add weights"), false, "the Add weights action is gone");
  assert.ok(
    modelsPage.includes("<DeviceChip routing={engine.routing} />"),
    "local engine rows show the shared hardware DeviceChip",
  );

  // One accent creation CTA per toolbar, matching Library's New button.
  const addProviderIndex = modelsPage.indexOf("Add provider");
  const addProviderButton = modelsPage.slice(
    modelsPage.lastIndexOf("<Button", addProviderIndex),
    addProviderIndex,
  );
  assert.ok(
    addProviderButton.includes('variant="accent"'),
    "Add provider matches the Library New button theme",
  );

  const voicesPage = readSrc("../pages/VoicesPage.tsx");
  assert.equal(
    voicesPage.includes("local engines are not installed"),
    false,
    "the uninstalled-engines banner is removed from Voices",
  );
  for (const [label, message, expectedVariant] of [
    ["Manage Voice Models", "Voices exposes Manage Voice Models beside its tabs", 'variant="secondary"'],
    ["Save Cast Preset", "the cast preset action stays available", 'variant="accent"'],
  ]) {
    const index = voicesPage.indexOf(label);
    const button = voicesPage.slice(voicesPage.lastIndexOf("<Button", index), index);
    assert.ok(index > -1, message);
    assert.ok(button.includes(expectedVariant), `${label} uses ${expectedVariant}`);
  }
  const manageProvidersIndex = voicesPage.indexOf("Manage Voice Models");
  const manageProvidersButton = voicesPage.slice(
    voicesPage.lastIndexOf("<Button", manageProvidersIndex),
    voicesPage.indexOf("</Button>", manageProvidersIndex),
  );
  assert.ok(
    manageProvidersButton.includes('navigate("/models")'),
    "Manage providers opens the Models workspace",
  );
  assert.ok(
    voicesPage.indexOf("<PageHeader") < manageProvidersIndex &&
      manageProvidersIndex < voicesPage.indexOf("<UnderlineTabs"),
    "Manage providers sits in the Voices PageHeader actions",
  );

  const settings = readSrc("../pages/SettingsPage.tsx");
  assert.ok(!settings.includes("Offline Model & Voice Cache"), "Settings no longer renders Kokoro cache section");
  assert.ok(!settings.includes('activeSection === "providers"'), "Settings no longer renders moved providers section");

  const shell = readSrc("../components/layout/AppShell.tsx");
  assert.ok(shell.includes('to: "/models"'), "left sidebar includes top-level Models nav item");

  const modal = readSrc("../components/models/ApiProviderModal.tsx");
  assert.ok(!modal.includes("Quick Templates"), "preset chips are gone from the pop-up");
  assert.ok(!modal.includes("ToggleChip"), "no template chip row remains");
  assert.ok(modal.includes("configurePreset"), "modal accepts a preset from the Settings list");
  assert.ok(modal.includes("common_errors"), "preset guidance (common errors) renders in the form");
  assert.ok(modal.includes("key_help"), "per-provider key guidance renders in the form");
  assert.ok(modal.includes('type={showApiKey ? "text" : "password"}'), "API key is masked by default");
  assert.ok(modal.includes("`Saved: ${editingProvider.api_key_masked}`"), "saved-key text lives in the field placeholder");
  assert.ok(!modal.includes("<Badge>Saved:"), "no Saved badge next to the API key label");
  assert.ok(!modal.includes("setApiKey(preset.env_hint"), "preset env refs are never prefilled into the key field");
  assert.ok(modal.includes("in .env"), "placeholder points at the .env option without displaying a reference value");
  assert.ok(!modal.includes("sk-... or {env:"), "no env reference shown as the default field value");
  assert.ok(modal.includes("adapter: adapterId"), "save sends the preset adapter");
  assert.ok(modal.includes("max_chars: maxChars"), "save sends the preset chunk limit");
  assert.ok(!modal.includes("Visual Setup"), "no Visual/JSON segmented toggle remains");
  assert.ok(!modal.includes("JSON Config"), "no JSON config tab remains");
  assert.ok(!modal.includes("initialTab"), "no tab plumbing remains in the modal");
  // Models/voices come from the provider API (Test & Fetch), not hand-typed lists.
  assert.ok(!modal.includes("Available Models (comma-separated)"), "no hand-typed models list in the main form");
  assert.ok(!modal.includes("Available Voices (comma-separated)"), "no hand-typed voices list in the main form");
  assert.ok(modal.includes("knownModels"), "the default model is picked from the known/fetched catalogue");
  assert.ok(modal.includes("<Dropdown"), "the default model is a dropdown over the catalogue");
  assert.ok(!modal.includes('ariaLabel="Default Voice"'), "no Default Voice picker in provider settings (voices are chosen in Voices)");
  assert.ok(!modal.includes(">Default Voice</span>"), "no Default Voice field in provider settings");
  assert.ok(modal.includes("fetchedCatalogue"), "fetched catalogue state drives the summary line");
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
  assert.ok(!mixer.includes("af_bella"), "brand-new mixes do not preselect af_bella");
  assert.ok(!mixer.includes("af_heart"), "brand-new mixes do not preselect af_heart");
  assert.ok(!mixer.includes("DEFAULT_WEIGHTS"), "no starter weights for brand-new mixes");
  assert.ok(!mixer.includes("No voices selected yet"), "no empty-selection hint above the voice list");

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
  assert.ok(mixer.includes("usePresence"), "scroll pills enter/exit through the shared presence lifecycle");
  assert.ok(mixer.includes("abovePill.mounted") && mixer.includes("belowPill.mounted"), "pills stay mounted through their exit animation");
  assert.ok(mixer.includes("animate-nav-pill-above-in") && mixer.includes("animate-nav-pill-above-out"), "the above pill animates in from and out toward the top edge");
  assert.ok(mixer.includes("animate-nav-pill-below-in") && mixer.includes("animate-nav-pill-below-out"), "the below pill animates in from and out toward the bottom edge");
  const globalsCss = readSrc("../styles/globals.css");
  for (const animationClass of ["animate-nav-pill-above-in", "animate-nav-pill-above-out", "animate-nav-pill-below-in", "animate-nav-pill-below-out"]) {
    assert.ok(globalsCss.includes(`.${animationClass}`), `globals.css defines ${animationClass}`);
  }
  assert.ok(
    globalsCss.slice(globalsCss.indexOf("@media (prefers-reduced-motion: reduce)")).includes(".animate-nav-pill-below-in"),
    "reduced motion disables the nav pill animations"
  );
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
  assert.ok(mixer.includes("max-h-[50vh]"), "voice list keeps its bounded mobile scroll region");
  assert.ok(mixer.includes("h-full min-h-0 overflow-y-auto md:grid"), "mobile is document flow in one scrolling page; desktop is the grid shell");
  assert.ok(mixer.includes("md:grid md:grid-cols-12 md:grid-rows-[minmax(0,1fr)]"), "the grid shell exists only at desktop width");
  assert.ok(mixer.includes("md:overflow-visible"), "desktop panes scroll internally instead of the page");
  assert.ok(mixer.includes('bodyLayout="fill"'), "the mixer body never scrolls; panes own their scroll regions");
  assert.ok(mixer.includes('height="h-[90dvh] md:h-[min(40rem,90dvh)]"'), "the fill panel is taller on mobile (90dvh, no 40rem ceiling) and capped on desktop");
  assert.ok(!mixer.includes("90vh"), "no vh units remain in the mixer height (dvh tracks mobile browser chrome)");
  assert.ok(!mixer.includes("mixLangLabel"), "mix rows do not show mix language label");
  assert.ok(!mixer.includes("KOKORO_LANGUAGES"), "mixer removes mix language selector");
  assert.ok(!mixer.includes("LanguageSelect"), "mixer header removes language picker");
  const globalNarrator = readSrc("../components/voices/GlobalNarratorSettingsModal.tsx");
  assert.ok(
    mixer.includes("GlobalNarratorSettingsButton"),
    "mixer uses the shared Global narrator settings trigger next to close X",
  );
  assert.ok(
    mixer.includes("GlobalNarratorSettingsModal"),
    "mixer opens the shared Global narrator settings modal",
  );
  assert.equal(mixer.includes("Mixer settings"), false, "the old Mixer settings label is gone");
  assert.equal(mixer.includes("Mixer Settings"), false, "the old Mixer Settings title is gone");
  assert.ok(
    globalNarrator.includes('aria-label="Global narrator settings"'),
    "the shared trigger is labelled Global narrator settings",
  );
  assert.ok(
    globalNarrator.includes('title="Global narrator settings"'),
    "the shared modal is titled Global narrator settings",
  );
  assert.ok(
    globalNarrator.includes('schemaByKey.get("language")'),
    "Global narrator settings renders the shared Language field",
  );
  assert.ok(
    globalNarrator.includes('schemaByKey.get("speed")'),
    "Global narrator settings renders the shared Speech Speed field",
  );
  const voicesSurface = readSrc("../pages/VoicesPage.tsx");
  const picker = readSrc("../components/voices/VoicePickerModal.tsx");
  assert.ok(
    voicesSurface.includes("GlobalNarratorSettingsButton") &&
      voicesSurface.includes("GlobalNarratorSettingsModal"),
    "the Voices page exposes the shared Global narrator settings button and modal",
  );
  assert.ok(
    picker.includes("GlobalNarratorSettingsButton") &&
      picker.includes("GlobalNarratorSettingsModal"),
    "the voice picker popup exposes the shared Global narrator settings button and modal",
  );
  assert.ok(mixer.includes("language: appLanguage"), "mixer preview uses current app language");
  assert.ok(mixer.includes("speed: appSpeed"), "mixer preview uses current app speed");
  const voiceUtilsSrc = readSrc("../components/voices/voiceUtils.ts");
  assert.ok(!voiceUtilsSrc.includes("Custom Mix ("), "catalog custom mixes use voice count, not Custom Mix (n voices)");
  assert.ok(!voiceUtilsSrc.includes("${langInfo.label} ·"), "catalog custom mixes do not display stored mix language");
  assert.ok(!voiceUtilsSrc.includes("resolveProfileLanguageInfo"), "voiceUtils does not read mix stored language");
  const bookPanelSrc = readSrc("../components/studio/BookSettingsPanel.tsx");
  assert.ok(!bookPanelSrc.includes("resolveProfileLanguageInfo"), "BookSettingsPanel does not read mix stored language");
  assert.ok(bookPanelSrc.includes('schemaByKey.get("language")'), "BookSettingsPanel renders Language via shared SettingsField");
  assert.ok(bookPanelSrc.includes('schemaByKey.get("speed")'), "BookSettingsPanel renders Speech Speed via shared SettingsField");
  assert.ok(!mixer.includes("max-h-80"), "saved mixes list has no arbitrary height cap");
  assert.ok(mixer.includes("px-2 py-2 md:min-h-0 md:flex-1 md:overflow-y-auto"), "mixes list scrolls internally only on desktop; on mobile it flows at natural height");
  assert.ok(!mixer.includes("grid-rows-[minmax(0,2fr)_minmax(0,3fr)]"), "mobile panes no longer split the body height into scroll regions");
  assert.ok(!mixer.includes('"Save Mix"'), "the footer Save Mix button is removed (rows save themselves)");
  assert.ok(mixer.includes("Unsaved changes in:"), "unsaved mixes warn persistently in the footer");
  assert.ok(mixer.includes("Discard unsaved mixes?"), "closing with unsaved mixes asks first");
  assert.ok(mixer.includes("saveMix(key, { silent: true, alsoSaving: toSave })"), "Save & Use saves every unsaved mix in one batch");
  assert.ok(mixer.includes("Save (${saveAndUseCount})"), "Save & Use label shows how many mixes it will save");
  assert.ok(mixer.includes("headerActions={headerActions}"), "preview sits in the modal header");
  assert.ok(!mixer.includes("Adjust each voice's slider"), "the name/description block is removed");
  assert.ok(mixer.includes("{!dirty && ("), "the dots menu hides while the row shows Save");
  assert.ok(mixer.includes("[@media(hover:none)]:static!"), "row actions stay in flow on touch devices");
  assert.ok(mixer.includes("md:absolute"), "row actions overlay on wide screens (no layout animation)");
  assert.ok(mixer.includes("md:group-hover:opacity-100"), "hover fades row actions in over the title space");
  assert.ok(!mixer.includes("transition-[max-width,opacity]"), "no max-width animation (it caused flicker/lag)");
  assert.ok(mixer.includes("<ActionMenu"), "row actions live in the shared three-dot ActionMenu");
  assert.ok(mixer.includes('ariaLabel={`Actions for "${name}"`}'), "each mix menu is labelled for its mix");
  assert.ok(mixer.includes("mixMenuItems"), "each row builds its Export/Rename/Duplicate/Delete menu items");
  assert.ok(!mixer.includes("pr-[7.5rem]"), "the old four-icon hover reserve is gone");
  assert.ok(!mixer.includes("pr-[5.5rem]"), "the old three-icon hover reserve is gone");
  assert.ok(!mixer.includes("hoverActionCount"), "the reserve no longer counts icon buttons");
  assert.ok(mixer.includes("md:group-hover:pr-[2.75rem]"), "hover reserves only the dots button so text never runs under it");
  assert.ok(mixer.includes("md:right-2.5"), "the dots button keeps the row's right padding, equal to its left padding");
  assert.ok(mixer.includes("hoverReserveClass"), "the hover reserve is computed per row from its right-side actions");
  assert.ok(mixer.includes("openMixMenu"), "only one mix menu is open at a time and its row keeps the dots visible");
  assert.ok(mixer.includes("const selectMixForEditing"), "plain open-this-mix transitions sync editor, selection, and anchor");
  assert.ok(
    mixer.split("selectMixForEditing(").length - 1 >= 10,
    "opening, creating, saving, importing, and delete fallbacks all select the edited mix (active fill included)"
  );
  assert.ok(
    mixer.includes("prev.map((n) => (n === key ? name : n))"),
    "renaming carries selection membership over to the new name"
  );
  assert.ok(mixer.includes('ariaLabel="Import and export actions"'), "Import/Export All moved into the header actions menu");
  assert.ok(
    mixer.indexOf('ariaLabel="Import and export actions"') > mixer.indexOf("const headerActions"),
    "the import/export menu sits in the modal header beside the close button"
  );
  assert.ok(mixer.includes("closeActions={headerCloseActions}"), "the import/export menu is a Modal close action, beside the X at every width");
  assert.ok(
    mixer.indexOf('ariaLabel="Import and export actions"') < mixer.indexOf("closeActions={headerCloseActions}"),
    "the menu is built after the header actions and passed as close actions, not inside the wrapping header row"
  );
  assert.ok(
    !mixer.includes('className="shrink-0 border-t border-[var(--c-border)] px-4 py-3"'),
    "the Import/Export All section at the panel foot is removed"
  );
  assert.ok(mixer.includes("handleDiscardDraft"), "dirty rows can discard their edits from the row");
  assert.ok(mixer.includes("Discard changes to"), "the discard action is labelled for saved-mix edits");
  assert.ok(mixer.includes("Cancel"), "the discard action is a plain text Cancel button");
  assert.ok(
    mixer.indexOf("Discard changes to") < mixer.indexOf('savingKey === name ? "Saving..."'),
    "the Cancel button sits to the left of the row Save button",
  );
  assert.ok(mixer.includes("Custom Mixes ({savedNames.length})"), "the mixes panel is headed Custom Mixes");
  assert.ok(!mixer.includes("Saved Mixes ({"), "the old Saved Mixes heading is gone");
  assert.ok(!mixer.includes("font-semibold uppercase tracking-wider"), "the mixes heading uses normal font weight");
  assert.ok(!mixer.includes("-left-4 -right-7"), "no overshoot separator line crosses the divider or the panel edge");
  assert.ok(
    mixer.split("border-b border-[var(--c-border)] px-4 py-3").length - 1 >= 2,
    "both column headers share the px-4/py-3 + border-b rhythm so their lines align across the divider"
  );
  assert.ok(mixer.includes("flex flex-col md:col-span-8 md:min-h-0"), "the mixer workspace sections own their padding and borders");
  assert.ok(!mixer.includes("pl-5 pr-5"), "the old wide workspace padding is gone");
  assert.ok(mixer.includes("overflow-y-auto px-2 py-2"), "voice list rows are inset symmetrically, like the mixes list");
  assert.ok(!mixer.includes("pr-0!"), "no important-padding fight with the Modal scrollbar hook remains");
  assert.ok(!mixer.includes("--abogen-scrollbar-width"), "no negative-margin scrollbar extension remains");
  assert.ok(!mixer.includes("[scrollbar-gutter:auto]!"), "no scrollbar-gutter override remains on the mixer body");
  const scrollbarHook = readSrc("../hooks/useScrollbarPadding.ts");
  assert.ok(!scrollbarHook.includes("--abogen-scrollbar-width"), "the scrollbar hook publishes no layout variables");
  assert.ok(scrollbarHook.includes("enabled = true"), "the scrollbar hook can be disabled for non-scrolling containers");

  const modal = readSrc("../components/ui/Modal.tsx");
  assert.ok(modal.includes("headerActions"), "shared Modal supports header actions");
  assert.ok(modal.includes("closeActions"), "shared Modal supports controls pinned beside the close button");
  assert.ok(
    modal.indexOf("{closeActions}") < modal.indexOf('aria-label="Close modal"'),
    "close actions render immediately left of the X, on the title row at every width"
  );
  assert.ok(modal.includes('bodyLayout?: "scroll" | "fill"'), "Modal offers an explicit fill body layout for workspace pop-ups");
  assert.ok(modal.includes('bodyLayout === "fill" ? "overflow-hidden"'), "fill bodies never scroll and never inset content for a scrollbar");
  assert.ok(modal.includes('useScrollbarPadding<HTMLDivElement>(20, bodyLayout === "scroll")'), "scrollbar compensation only runs for scrolling bodies");
  assert.ok(modal.includes("height?: string"), "fill panels take a definite height like maxWidth takes a width");
  assert.ok(modal.includes("max-h-[90dvh]"), "panels cap at 90% of the dynamic viewport height");
  assert.ok(!modal.includes("90vh"), "no vh units remain in the panel cap (dvh tracks mobile browser chrome)");

  const dropdown = readSrc("../components/ui/Dropdown.tsx");
  assert.ok(dropdown.includes("export function ActionMenu"), "the three-dot menu is the shared ActionMenu in Dropdown.tsx");
  assert.ok(dropdown.includes("MoreVertical"), "the action menu trigger is the three-dot icon");
  assert.ok(dropdown.includes("MoreHorizontal"), "the action menu also offers horizontal dots for headers");
  assert.ok(dropdown.includes("highlightIndex = -1"), "action menus open with no item pre-highlighted");
  assert.ok(!dropdown.includes("setHighlighted(highlightIndex ?? firstEnabled())"), "no pre-hover highlight on the first action menu item");
  assert.ok(
    mixer.split('orientation="horizontal"').length - 1 >= 2,
    "both the header import/export menu and the custom-mix row menus use horizontal dots"
  );
  assert.ok(mixer.includes('"h-9 text-xs"'), "Preview Mix uses compact header button sizing");
  assert.ok(dropdown.includes('role="menu"'), "the action menu exposes menu semantics");
  assert.ok(dropdown.includes("destructive"), "destructive menu items (Delete/Discard) carry the danger tone");

  const catalog = readSrc("../components/voices/VoiceCatalog.tsx");
  assert.ok(catalog.includes("<ListRow"), "Voices catalog rows use the same shared ListRow");
  assert.ok(
    catalog.includes("text-[var(--c-api)]"),
    "API provider icons in Voices use the same blue API token as configured providers",
  );
  assert.ok(catalog.includes("modelChoices"), "multi-model providers get a Models chooser in Voices");
  assert.ok(catalog.includes("<Dropdown"), "model choice uses the shared Dropdown component");
  assert.ok(!catalog.includes("createPortal"), "no hand-rolled portal menu in the catalog");
  assert.ok(modal.includes("ModalFooter"), "provider modal actions live in the fixed shared footer");

  // Deleting a custom mix from Voices uses the same confirmation dialog
  // (identical copy) as the Kokoro Voice Mixer pop-up.
  const voicesPage = readSrc("../pages/VoicesPage.tsx");
  assert.ok(voicesPage.includes("useDialog"), "Voices page uses the shared dialog system for mix deletion");
  assert.ok(voicesPage.includes('`Delete mix "${profileName}"?`'), "Voices delete dialog matches the mixer title");
  assert.ok(voicesPage.includes("The saved mix will be permanently deleted. This cannot be undone."), "Voices delete dialog matches the mixer description");
  assert.ok(
    voicesPage.indexOf("await confirm(") < voicesPage.indexOf("api.deleteVoiceProfile(profileName)"),
    "confirmation happens before any deletion",
  );
  const primitives = readSrc("../components/ui/primitives.tsx");
  assert.ok(primitives.includes("export function ListRow"), "ListRow is defined once in primitives");
});

test("external API privacy notice lives only in Models > API Providers", () => {
  // The single grey notice in Models > API Providers
  // is the one place users are told that cloud providers receive book
  // text; notices must not be repeated across other surfaces.
  const modelsPage = readSrc("../pages/ModelsPage.tsx");
  assert.ok(
    modelsPage.includes("Cloud API providers receive your book"),
    "API Providers tab carries the grey privacy text",
  );
  assert.ok(!modelsPage.includes("<PrivacyNotice"), "no notice callouts in ModelsPage");

  const settings = readSrc("../pages/SettingsPage.tsx");
  assert.ok(!settings.includes("<PrivacyNotice"), "no notice callouts in Settings");

  const providerModal = readSrc("../components/models/ApiProviderModal.tsx");
  assert.ok(!providerModal.includes("PrivacyNotice"), "provider modal carries no notice");

  const studio = readSrc("../pages/NewAudiobookPage.tsx");
  assert.ok(!studio.includes("PrivacyNotice"), "studio intake carries no notice");
});

test("VoiceCatalog reveals the selected model, remembers expansion, and wires Cloner & Designer studios", () => {
  const catalog = readSrc("../components/voices/VoiceCatalog.tsx");
  assert.ok(
    catalog.includes("loadVoicesCatalogViewState") &&
      catalog.includes("saveVoicesCatalogViewState"),
    "the Voices page restores and persists the user's expanded models",
  );
  assert.ok(
    !catalog.includes("const [expandedMap, setExpandedMap] = useState<Record<string, boolean>>({})"),
    "providers no longer reset to all collapsed on every mount",
  );
  assert.ok(
    catalog.includes("const isExpanded = isFiltering ? true : Boolean(expandedMap[pid]);"),
    "providers expand on click or when filtering",
  );
  assert.ok(catalog.includes("onOpenVoiceCloner"), "provider header wires Voice Cloner studio");
  assert.ok(catalog.includes("onOpenVoiceDesigner"), "provider header wires Voice Designer studio");

  const cloner = readSrc("../components/voices/ModelVoiceClonerModal.tsx");
  assert.ok(cloner.includes("CLONE_STEPS"), "the model-fixed cloner walks four named steps");
  for (const step of ["Add sample", "Check & trim", "Name & preview", "Save"]) {
    assert.ok(cloner.includes(`"${step}"`), `the cloner keeps the step: ${step}`);
  }
  assert.ok(cloner.includes("AudioWaveform") && cloner.includes("onTrimChange"), "the cloner trims on the reference waveform handles");
  assert.ok(cloner.includes("clipLengthAdvice"), "the cloner gives plain length advice");
  assert.ok(
    cloner.includes("analysis.issues") && cloner.includes("Trim silence") && cloner.includes("Normalize volume"),
    "the quality check reports issues and offers fixes",
  );
  assert.ok(cloner.includes("watermarkNote"), "the cloner surfaces the engine watermark note");
  assert.ok(
    cloner.includes("I confirm I have permission to use this voice"),
    "the cloner asks for consent before saving",
  );
  assert.ok(cloner.includes("Saved on this device"), "the cloner states where clips are stored");
  assert.equal(cloner.includes("showEnginePicker"), false, "the engine has no picker");
  assert.ok(
    cloner.includes('const engineId = provider?.id ?? catalogEntry?.id ?? ""'),
    "the engine always comes from the caller",
  );

  const designer = readSrc("../components/voices/ModelVoiceDesignerModal.tsx");
  assert.ok(
    designer.includes('bodyLayout="fill"'),
    "the designer is a guided workspace, not the mixer shell",
  );
  assert.ok(
    designer.includes("md:border-r"),
    "the setup column is separated by a hairline",
  );
  assert.ok(
    designer.includes("md:grid-cols-2"),
    "the designer studio is a two-column layout",
  );
  assert.ok(designer.includes("Voice description"), "the designer starts from the voice description");
  assert.ok(designer.includes("<TagPromptInput"), "the designer uses the shared tag prompt input");
  assert.ok(
    designer.includes("Generate") && designer.includes("handleEnqueuePreview"),
    "the designer enqueues a preview",
  );
  assert.ok(designer.includes("handleSave(true)"), "the chosen voice is saved and used");
  assert.equal(designer.includes("<Dropdown"), false, "the model is fixed by the caller");
});

test("API voices carry the blue API badge in picker and selected-voice labels", () => {
  const catalog = readSrc("../components/voices/VoiceCatalog.tsx");
  assert.ok(catalog.includes("ApiVoiceBadge"), "catalog renders the shared API badge");
  assert.ok(
    !catalog.includes('v.providerKind === "openai-compatible" &&'),
    "no per-voice badge on rows under provider groups (the group header already marks API)",
  );

  const panel = readSrc("../components/studio/BookSettingsPanel.tsx");
  assert.ok(panel.includes("isApiProvider(activeProvider)"), "studio narrator label detects API provider");
  assert.ok(panel.includes("<ApiVoiceBadge />"), "studio narrator label shows the badge");
  assert.ok(
    panel.indexOf("<GenderIcon gender={activeVoice.gender}") < panel.indexOf("<ApiVoiceBadge />"),
    "studio badge sits after the gender icon",
  );

  const reader = readSrc("../components/reader/ReaderView.tsx");
  assert.ok(reader.includes("listenOnlyVoiceIsApi"), "reader accepts the API flag for its voice label");
  assert.ok(reader.includes("<ApiVoiceBadge />"), "reader voice label shows the badge");

  const icons = readSrc("../components/voices/VoiceIcons.tsx");
  assert.ok(icons.includes("export function ApiVoiceBadge"), "shared badge component exists");
  assert.ok(
    icons.includes("text-[11px] font-medium text-[var(--c-api)]"),
    "the shared API badge uses the blue --c-api token",
  );
  assert.ok(!catalog.includes("text-emerald-500"), "no green API badge styling remains in the catalog");
});

test("studio options persist across page refresh; narrator panel mirrors catalog fields", () => {
  const session = readSrc("../lib/studioSession.ts");
  assert.ok(session.includes("abogen.studioOptions.v1"), "options persist under a versioned localStorage key");
  assert.ok(session.includes("loadPersistedOptions"), "persisted options load on startup");
  assert.ok(
    session.includes("options: sessionState.options") && session.includes("optionsBase: sessionState.optionsBase"),
    "only options (no book text) are written to storage",
  );

  const panel = readSrc("../components/studio/BookSettingsPanel.tsx");
  assert.ok(panel.includes("<CustomMixLabel />"), "narrator panel shows the shared Custom Mix label like the catalog");
  const catalogForLabel = readSrc("../components/voices/VoiceCatalog.tsx");
  assert.ok(catalogForLabel.includes("<CustomMixLabel />"), "catalog rows use the shared Custom Mix label");
  const voiceIcons = readSrc("../components/voices/VoiceIcons.tsx");
  assert.ok(voiceIcons.includes("export function CustomMixLabel"), "the Custom Mix label is defined once in VoiceIcons");
  assert.ok(voiceIcons.includes('<span className="hidden sm:inline">Custom Mix</span>'), "Custom Mix text collapses to icon only on mobile, like other icon+text labels");
  assert.ok(panel.includes("buildKokoroFormula"), "narrator panel shows the profile formula like the catalog");
  assert.ok(panel.includes("activeVoice?.id || options.voice"), "narrator panel shows the mono voice id");
  assert.ok(panel.includes("<GenderIcon gender={activeVoice.gender}"), "narrator panel shows gender like the catalog");
});
