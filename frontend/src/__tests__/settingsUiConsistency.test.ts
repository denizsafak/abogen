import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import type { ProviderDescriptor } from "../api/types.ts";
import {
  providerLanguageOptions,
  selectCatalogProviders,
} from "../components/voices/voiceUtils.ts";
import {
  languageBaseKey,
  normalizeLanguageCode,
  resolveProviderLanguage,
} from "../lib/languageSystem.ts";

const readSrc = (path: string) =>
  readFileSync(new URL(`../${path}`, import.meta.url), "utf8");

test("providerLanguageOptions scopes the list and maps equivalent or unsupported languages", () => {
  const provider = {
    id: "qwen3_tts",
    name: "Qwen3-TTS",
    version: "1.0",
    description: "",
    author: "",
    source: "builtin",
    capabilities: [],
    parameters: [],
    voices: [],
    default_voice: "Vivian",
    supported_languages: [
      { code: "en", label: "English" },
      { code: "ja", label: "Japanese" },
      { code: "zh", label: "Chinese" },
    ],
  } as ProviderDescriptor;

  const options = providerLanguageOptions(provider, "en", { fr: "French" });
  assert.deepEqual(options, [
    { code: "en", label: "English" },
    { code: "ja", label: "Japanese" },
    { code: "zh", label: "Chinese" },
  ]);

  const withUnsupported = providerLanguageOptions(provider, "fr", { fr: "French" });
  assert.deepEqual(withUnsupported.map((option) => option.code), ["en", "ja", "zh"]);
  assert.equal(
    withUnsupported.some((option) => option.code === "fr"),
    false,
    "an unsupported current language is never injected into the provider list",
  );

  assert.equal(resolveProviderLanguage(provider, "en-US"), "en", "English maps to English");
  assert.equal(resolveProviderLanguage(provider, "zh-CN"), "zh", "regional Chinese maps to zh");
  assert.equal(resolveProviderLanguage(provider, "ja"), "ja", "supported languages stay selected");
  assert.equal(
    resolveProviderLanguage(provider, "fr"),
    "en",
    "unsupported languages fall back to the provider's English option",
  );

  const kokoro = {
    ...provider,
    id: "kokoro",
    name: "Kokoro",
    supported_languages: [
      { code: "en-US", label: "American English" },
      { code: "en-GB", label: "British English" },
      { code: "pt-BR", label: "Brazilian Portuguese" },
    ],
  } as ProviderDescriptor;
  assert.equal(resolveProviderLanguage(kokoro, "en"), "en-US", "English maps to American English");
  assert.equal(resolveProviderLanguage(kokoro, "en-GB"), "en-GB", "exact regional codes stay");
  assert.equal(resolveProviderLanguage(kokoro, "pt"), "pt-BR", "Portuguese maps to Brazilian Portuguese");
  assert.equal(resolveProviderLanguage(kokoro, "tr"), "en-US", "Turkish falls back when unsupported");
  assert.equal(normalizeLanguageCode("pt_br"), "pt-BR");
  assert.equal(languageBaseKey("en-GB"), "en");

  const fallback = providerLanguageOptions(undefined, "en-US", {
    "en-US": "American English",
    es: "Spanish",
  });
  assert.deepEqual(fallback, [
    { code: "en-US", label: "American English" },
    { code: "es", label: "Spanish" },
  ]);

  const languageAgnostic = {
    ...provider,
    id: "openai",
    source: "api",
    supported_languages: [{ code: "na", label: "Multilingual" }],
  } as ProviderDescriptor;
  const agnosticOptions = providerLanguageOptions(languageAgnostic, "tr", {
    en: "English",
    tr: "Turkish",
  });
  assert.ok(agnosticOptions.some((option) => option.code === "tr"), "multilingual providers accept concrete languages");
});

test("selectCatalogProviders hides uninstalled local engines and keeps API providers", () => {
  const make = (overrides: Partial<ProviderDescriptor>): ProviderDescriptor =>
    ({
      id: "p",
      name: "Provider",
      version: "1.0",
      description: "",
      author: "",
      source: "builtin",
      capabilities: [],
      parameters: [],
      voices: [],
      default_voice: "v",
      ...overrides,
    }) as ProviderDescriptor;

  const providers = [
    make({
      id: "not-installed",
      variants: [
        {
          id: "v1",
          name: "v1",
          capabilities: [],
          installed: false,
          ready: false,
          state: "not_installed",
          size_label: "",
          is_default: true,
        },
      ],
    }),
    make({
      id: "installed",
      variants: [
        {
          id: "v2",
          name: "v2",
          capabilities: [],
          installed: true,
          ready: true,
          state: "installed",
          size_label: "",
          is_default: true,
        },
      ],
    }),
    make({
      id: "unsupported-runtime",
      variants: [
        {
          id: "v3",
          name: "v3",
          capabilities: [],
          installed: true,
          ready: false,
          compatible: false,
          runtime_family_blocked: true,
          state: "installed",
          size_label: "",
          is_default: true,
        },
      ],
    }),
    make({ id: "api", source: "api", kind: "openai-compatible" }),
    make({ id: "no-variants", variants: [] }),
  ];

  assert.deepEqual(
    selectCatalogProviders(providers).map((provider) => provider.id),
    ["installed", "api", "no-variants"],
  );
});

test("theme chooser is a compact inline control next to Appearance Theme without Mode labels", () => {
  const registry = readFileSync(
    new URL("../../../abogen/domain/settings_core.py", import.meta.url),
    "utf8",
  );
  assert.ok(!registry.includes("Light Mode"), "registry has no Light Mode label");
  assert.ok(!registry.includes("Dark Mode"), "registry has no Dark Mode label");
  assert.ok(!registry.includes("Match System"), "registry has no Match System label");
  assert.ok(registry.includes('"system": "System"'));
  assert.ok(registry.includes('"light": "Light"'));
  assert.ok(registry.includes('"dark": "Dark"'));

  const field = readSrc("components/settings/SettingsField.tsx");
  const themeIndex = field.indexOf('if (item.key === "theme")');
  assert.ok(themeIndex >= 0, "theme control exists");
  const themeBranch = field.slice(themeIndex, themeIndex + 900);
  assert.ok(themeBranch.includes("<SegmentedControl"), "theme uses the shared segmented control");
  assert.ok(themeBranch.includes("Monitor") && themeBranch.includes("Moon") && themeBranch.includes("Sun"), "theme keeps its minimal icons");
  assert.equal(field.includes("RadioCardGroup"), false, "theme is no longer a row of theme tiles");
  assert.equal(field.includes("isTheme"), false, "theme no longer gets its own full-row layout");
  assert.ok(
    field.includes('isToggle\n          ? "flex-row items-center justify-between"\n          : "flex-col sm:flex-row sm:items-start sm:justify-between"'),
    "every non-toggle setting including theme puts its control next to the title",
  );
});

test("Settings Reader section scrolls because only real reader routes lock the shell", () => {
  const shell = readSrc("components/layout/AppShell.tsx");
  assert.equal(
    shell.includes('location.pathname.includes("/reader")'),
    false,
    "the reader route check no longer captures /settings/reader",
  );
  assert.ok(
    shell.includes('location.pathname === "/library/reader"') &&
      shell.includes("location.pathname.startsWith(\"/listen/\")") &&
      shell.includes("/^\\/books\\/[^/]+\\/reader\\/?$/"),
    "only actual reader routes use the non-scrolling shell",
  );
});

test("sub-settings render flat like every other row", () => {
  const field = readSrc("components/settings/SettingsField.tsx");
  assert.equal(field.includes("isChildSetting"), false, "no special child row flag remains");
  assert.equal(
    field.includes("ml-4 border-l"),
    false,
    "child settings no longer get the indented left rail",
  );
});

test("Backup & Import is one flat single-column list with no tinted containers", () => {
  const backup = readSrc("pages/settings/BackupCategory.tsx");
  assert.equal(backup.includes("grid-cols-2"), false, "backup actions are not two columns");
  assert.equal(backup.includes("Card"), false, "backup actions are not wrapped in another card");
  assert.ok(backup.includes("border-b border-[var(--c-border)]"));
  assert.equal(backup.includes('tone="info"'), false, "the static secrets note has no background alert");
});

test("licenses list is gone from Settings while Models keeps the acceptance gate", () => {
  const system = readSrc("pages/settings/SystemCategory.tsx");
  const settings = readSrc("pages/SettingsPage.tsx");
  assert.equal(system.includes("Licenses"), false, "SystemCategory has no licenses section");
  assert.equal(
    settings.includes("EngineLicenseAcceptanceModal"),
    false,
    "Settings no longer hosts a license review modal",
  );

  const models = readSrc("pages/ModelsPage.tsx");
  assert.ok(models.includes("onLicenseRequired"), "Models opens the license dialog for gated variants");
  assert.ok(models.includes("EngineLicenseAcceptanceModal"), "Models wires the shared acceptance modal");
  assert.ok(models.includes("requires_license_acceptance"), "Models checks the variant acceptance flag");
  const dialog = readSrc("components/models/EngineDialog.tsx");
  assert.ok(
    dialog.includes("variant.requires_license_acceptance"),
    "EngineDialog blocks gated installs until terms are accepted",
  );
});

test("one unified surface token replaces the near-duplicate neutral backgrounds", () => {
  const css = readSrc("styles/globals.css");
  for (const removed of [
    "--c-elevated",
    "--c-active",
    "--c-sidebar",
    "--c-surface-hover",
  ]) {
    assert.equal(css.includes(removed), false, `globals.css drops duplicate token ${removed}`);
  }
  assert.ok(css.includes("--c-surface:"), "the single item surface token exists");
  assert.ok(css.includes("--c-hover:"), "the single interactive overlay token exists");

  const primitives = readSrc("components/ui/primitives.tsx");
  assert.ok(
    primitives.includes(
      'bg-[var(--c-surface)] px-3 text-[13.5px] text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)]',
    ),
    "Input backgrounds match the container surface",
  );
  assert.ok(
    primitives.includes(
      'bg-[var(--c-surface)] p-3 text-[13.5px] text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)]',
    ),
    "Textarea backgrounds match the container surface",
  );
  assert.ok(
    primitives.includes(
      'rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-3 text-[13.5px]',
    ),
    "Input resting borders match container hairlines",
  );
  assert.ok(
    primitives.includes(
      'rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] p-3 text-[13.5px]',
    ),
    "Textarea resting borders match container hairlines",
  );
  const folderPicker = readSrc("components/FolderPicker.tsx");
  assert.ok(
    folderPicker.includes(
      'rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-3',
    ),
    "Folder path boxes match the shared container border",
  );
  const dropdown = readSrc("components/ui/Dropdown.tsx");
  assert.ok(dropdown.includes("bg-[var(--c-surface)] px-3"), "dropdown triggers use the surface token");
  assert.ok(
    dropdown.includes('isSelected\n                        ? "bg-[var(--c-surface)]'),
    "selected options keep the unified surface background",
  );
});


test("anchored popovers include the vertical border in their max height", () => {
  const primitives = readSrc("components/ui/primitives.tsx");
  const measureStart = primitives.indexOf("function measurePopover(");
  assert.ok(measureStart >= 0, "popover measurement exists");
  const measure = primitives.slice(measureStart, measureStart + 900);
  assert.ok(measure.includes("getComputedStyle(panel)"), "measures the rendered border");
  assert.ok(measure.includes("borderTopWidth") && measure.includes("borderBottomWidth"), "includes both vertical borders");
  assert.ok(measure.includes("panel.scrollHeight + borderHeight"), "max height covers the full border box");
});

test("Settings applies the surface container to the category rail, not the sections", () => {
  const settings = readSrc("pages/SettingsPage.tsx");
  const navIndex = settings.indexOf('aria-label="Settings categories"');
  assert.ok(navIndex >= 0, "category navigation exists");
  const navCard = settings.lastIndexOf("<Card", navIndex);
  assert.ok(navCard >= 0, "category navigation is wrapped in a Card");
  assert.ok(
    navCard < navIndex && settings.indexOf("</Card>", navIndex) > navIndex,
    "the Card wraps the category list",
  );
  const bodyIndex = settings.indexOf("Active Section Body");
  assert.ok(bodyIndex > navIndex, "active section body follows the rail");
  const body = settings.slice(bodyIndex);
  assert.equal(body.includes("<Card"), false, "settings sections render flat without a container Card");
  assert.equal((settings.match(/<Card\b/g) ?? []).length, 1, "the settings page uses one surface container for categories");
});

test("VoiceCatalog reveals selected voices once and remembers page expansion across tabs", () => {
  const catalog = readSrc("components/voices/VoiceCatalog.tsx");
  const state = readSrc("lib/voicesCatalogState.ts");
  assert.ok(state.includes("sessionStorage") && !state.includes("localStorage"), "Voices view state is session-scoped");
  assert.ok(catalog.includes("loadVoicesCatalogViewState") && catalog.includes("saveVoicesCatalogViewState"), "catalog restores and persists expanded models");
  assert.ok(catalog.includes('if (isPicker)'), "picker can reveal the selection independently");
  assert.ok(catalog.includes("pageInitializedRef"), "page only reveals the selection on the first visit");
  assert.ok(catalog.includes('data-voice-selected={isSelected ? "true" : undefined}'), "selected row is marked for scrolling");
  assert.ok(catalog.includes('scrollIntoView({ block: "center", inline: "nearest" })'), "revealed selected voice scrolls into view");
});


test("preview and playback controls stay monochrome idle and use accent orange while playing/loading", () => {
  const catalog = readSrc("components/voices/VoiceCatalog.tsx");
  assert.ok(
    catalog.includes('bg-[var(--c-primary)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary-hover)]'),
    "voice catalog preview button is black/white when idle",
  );
  assert.ok(catalog.includes('bg-[var(--c-accent)] text-white hover:bg-[var(--c-accent-hover)]'), "voice catalog preview button turns orange while playing");
  assert.ok(catalog.includes("cursor-wait bg-[var(--c-accent)] text-white opacity-60"), "voice catalog loading is dimmed orange");

  const panel = readSrc("components/studio/BookSettingsPanel.tsx");
  assert.ok(panel.includes('bg-[var(--c-accent)] text-white hover:bg-[var(--c-accent-hover)]'), "selected narrator preview uses the orange theme");
  assert.ok(panel.includes("cursor-wait bg-[var(--c-accent)] text-white opacity-60"), "narrator preview loading is dimmed orange");

  const reader = readSrc("components/reader/ReaderView.tsx");
  assert.ok(reader.includes('bg-[var(--c-primary)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary-hover)]'), "reader play stays black/white when idle");
  assert.ok(reader.includes('bg-[var(--c-accent)] text-white hover:bg-[var(--c-accent-hover)]'), "reader play turns orange while playing");
  assert.ok(reader.includes("cursor-wait bg-[var(--c-accent)] text-white opacity-60"), "reader loading is dimmed orange");

  const player = readSrc("components/player/BookPlayerBar.tsx");
  assert.ok(player.includes('bg-[var(--c-primary)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary-hover)]'), "player play stays black/white when idle");
  assert.ok(player.includes('bg-[var(--c-accent)] text-white hover:bg-[var(--c-accent-hover)]'), "player play turns orange while playing");
  assert.ok(player.includes("bg-[var(--c-accent)] text-white opacity-75 hover:opacity-90"), "player buffering is dimmed orange and clickable to pause");

  const mixer = readSrc("components/voices/KokoroVoiceMixerModal.tsx");
  assert.ok(mixer.includes('mixerPreviewLoading || mixerPreviewPlaying ? "accent" : "secondary"'), "mixer preview stays neutral when idle");
  assert.ok(mixer.includes("mixerPreviewLoading && \"cursor-wait opacity-60\""), "mixer preview loading is dimmed");
  const cloner = readSrc("components/voices/ModelVoiceClonerModal.tsx");
  assert.ok(
    cloner.includes('loadingKey === previewKey || playingKey === previewKey\n              ? "accent"\n              : "secondary"'),
    "cloner preview stays neutral when idle",
  );
  const designer = readSrc("components/voices/ModelVoiceDesignerModal.tsx");
  assert.ok(
    designer.includes('bg-[var(--c-primary)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary-hover)]'),
    "designer take play stays neutral when idle",
  );
  assert.ok(
    designer.includes('bg-[var(--c-accent)] text-white hover:bg-[var(--c-accent-hover)]'),
    "designer take play turns orange while playing",
  );
  assert.ok(
    designer.includes("cursor-wait bg-[var(--c-accent)] text-white opacity-60"),
    "designer take loading is dimmed orange",
  );
  const pronunciations = readSrc("pages/settings/PronunciationsCategory.tsx");
  assert.ok(
    pronunciations.includes('loadingKey === "settings:norm" || playingKey === "settings:norm"\n                  ? "accent"\n                  : "secondary"'),
    "pronunciation listen stays neutral when idle",
  );
});

test("text boxes use one subdued border for both hover and active focus", () => {
  const css = readSrc("styles/globals.css");
  assert.ok(css.includes("--c-field-border-active:"), "one shared field outline token is defined");
  assert.ok(css.includes("rgba(15, 15, 15, 0.24)"), "light field outline is subdued");
  assert.ok(css.includes("rgba(255, 255, 255, 0.28)"), "dark field outline is subdued");
  const primitives = readSrc("components/ui/primitives.tsx");
  for (const [name, snippet] of [
    ["Input", "hover:border-[var(--c-field-border-active)] focus:border-[var(--c-field-border-active)]"],
    ["Textarea", "hover:border-[var(--c-field-border-active)] focus:border-[var(--c-field-border-active)]"],
  ] as const) {
    assert.ok(primitives.includes(snippet), `${name} shares one muted hover/active outline`);
  }
  assert.equal(primitives.includes("hover:border-[var(--c-ink-3)] focus:border-[var(--c-focus-border)]"), false);
  const dropdown = readSrc("components/ui/Dropdown.tsx");
  assert.ok(
    dropdown.includes("hover:border-[var(--c-field-border-active)] focus-visible:border-[var(--c-field-border-active)]"),
    "select triggers use the same muted hover/focus outline",
  );
});

test("settings store and language surfaces share one provider-language resolver", () => {
  const settings = readSrc("lib/settings.tsx");
  assert.ok(settings.includes("resolveProviderLanguage"), "the settings store resolves provider languages");
  assert.ok(settings.includes("withResolvedProviderLanguage"), "provider/language writes are mapped in one place");
  assert.ok(
    settings.includes("applyPatch({ language: resolvedProviderLanguage }, { notify: false })"),
    "stale stored languages are normalized against the active provider",
  );
  const languageSelect = readSrc("components/voices/LanguageSelect.tsx");
  assert.ok(languageSelect.includes("resolveLanguageOptionCode"), "LanguageSelect never displays an unsupported code");
  const reader = readSrc("pages/ReaderPage.tsx");
  assert.ok(reader.includes("resolveProviderLanguage"), "Listen Only switches map the session language too");
  assert.ok(reader.includes("language: nextLanguage"), "Listen Only persists the mapped language");
  const newPage = readSrc("pages/NewAudiobookPage.tsx");
  assert.ok(newPage.includes("resolveProviderLanguage"), "New page voice changes map the language");
  const cloner = readSrc("components/voices/ModelVoiceClonerModal.tsx");
  const designer = readSrc("components/voices/ModelVoiceDesignerModal.tsx");
  assert.ok(cloner.includes("providerLanguageOptions") && cloner.includes("resolveProviderLanguage"));
  assert.ok(designer.includes("providerLanguageOptions") && designer.includes("resolveProviderLanguage"));
});


test("selected voice preview buttons use a green background checkmark with a one-shot outline and smoothly reveal Play on hover", () => {
  const catalog = readSrc("components/voices/VoiceCatalog.tsx");
  assert.ok(catalog.includes("group/play"), "the preview button is a named hover group");
  assert.ok(
    catalog.includes("isSelected") &&
      catalog.includes("bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary)] hover:text-[var(--c-primary-ink)]"),
    "the selected voice preview button uses the shared local green idle and returns to the default theme on hover",
  );
  assert.ok(
    !catalog.includes("bg-[var(--c-accent)] text-white hover:bg-[var(--c-primary)] hover:text-[var(--c-primary-ink)]"),
    "the selected voice checkmark no longer uses the accent orange fill",
  );
  assert.ok(
    catalog.includes("group-hover/play:-rotate-45 group-hover/play:scale-50 group-hover/play:opacity-0"),
    "the selected voice checkmark rotates, scales and fades out on hover",
  );
  assert.ok(
    catalog.includes("group-hover/play:rotate-0 group-hover/play:scale-100 group-hover/play:opacity-100"),
    "the Play icon smoothly rotates, scales and fades in on hover",
  );
  assert.ok(
    catalog.includes("transition-[opacity,transform] duration-[var(--duration-normal)]"),
    "icon swaps animate smoothly with the shared motion tokens",
  );
  assert.ok(
    catalog.includes("transition-[background-color,color,opacity] duration-[var(--duration-normal)]"),
    "button color and loading opacity changes transition smoothly",
  );
  assert.ok(
    catalog.includes("voice-selected-outline pointer-events-none absolute -inset-0.5 rounded-full border border-[var(--c-local)]"),
    "the green selected voice button renders a flat local-green outline ring",
  );
  assert.ok(
    catalog.includes("handlePickVoice") &&
      catalog.includes("selectedOutline.key === voiceKey") &&
      catalog.includes("selectedOutline.nonce"),
    "the outline pulse is triggered once by picking a voice row",
  );
  assert.ok(
    catalog.includes('onClick={() => handlePickVoice(v, voiceKey)}'),
    "selecting a voice row bumps the one-shot outline pulse",
  );
  const css = readSrc("styles/globals.css");
  assert.ok(css.includes("@keyframes voice-selected-outline"), "the selected voice outline keyframes live in the shared stylesheet");
  assert.ok(
    css.includes("animation: voice-selected-outline 1s var(--ease-out) both;"),
    "the selected voice outline plays once with the shared easing",
  );
  assert.ok(
    !css.includes("voice-selected-outline 2.4s var(--ease-out) infinite"),
    "the selected voice outline no longer loops forever",
  );
  const reducedMotion = css.slice(css.indexOf("@media (prefers-reduced-motion: reduce)"));
  assert.ok(
    reducedMotion.includes(".voice-selected-outline"),
    "the selected voice outline stops animating under reduced motion",
  );
  const panel = readSrc("components/studio/BookSettingsPanel.tsx");
  assert.ok(panel.includes("hover:bg-[var(--c-primary)] hover:text-[var(--c-primary-ink)]"));
  assert.ok(panel.includes("group-hover/play:-rotate-45 group-hover/play:scale-50 group-hover/play:opacity-0"));
  assert.ok(panel.includes("group-hover/play:rotate-0 group-hover/play:scale-100 group-hover/play:opacity-100"));
  const designer = readSrc("components/voices/ModelVoiceDesignerModal.tsx");
  assert.ok(
    designer.includes("bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary)] hover:text-[var(--c-primary-ink)]"),
    "the selected designer preview button uses the same shared local green",
  );
  assert.ok(
    designer.includes("voice-selected-outline pointer-events-none absolute -inset-0.5 rounded-full border border-[var(--c-local)]"),
    "the selected designer preview button renders the same flat local-green outline ring",
  );
  assert.ok(
    designer.includes("handlePickQueueItem") &&
      designer.includes("selectedOutline.key === item.id") &&
      designer.includes("selectedOutline.nonce"),
    "the designer outline pulse is triggered once by picking a ready preview row",
  );
  assert.ok(
    designer.includes("group-hover/play:-rotate-45 group-hover/play:scale-50 group-hover/play:opacity-0") &&
      designer.includes("group-hover/play:rotate-0 group-hover/play:scale-100 group-hover/play:opacity-100"),
    "the designer selected checkmark smoothly reveals Play on hover",
  );
});


test("selected list items keep their active background with a slight border", () => {
  const primitives = readSrc("components/ui/primitives.tsx");
  const start = primitives.indexOf("export function ListRow(");
  assert.ok(start >= 0, "ListRow exists");
  const row = primitives.slice(start, start + 1400);
  assert.ok(
    row.includes("border border-transparent"),
    "rows reserve the border width so selecting never shifts layout",
  );
  assert.ok(
    row.includes("border-[var(--c-border)] bg-[var(--c-hover)]"),
    "the selected row background gets a slight border",
  );
});


test("Models lists and model groups are alphabetical while voices keep language categories sorted inside", () => {
  const models = readSrc("pages/ModelsPage.tsx");
  assert.ok(models.includes("compareAlphabetical"), "Models uses the shared alphabetical comparator");
  assert.ok(
    models.includes("return items.sort(") &&
      models.includes("compareAlphabetical(titleOf(a), titleOf(b))"),
    "API provider rows are sorted alphabetically by visible name",
  );
  assert.ok(
    models.includes("compareAlphabetical(engineLabel(a), engineLabel(b))"),
    "local engine rows are sorted alphabetically by visible name",
  );
  assert.ok(
    models.includes("compareAlphabetical(a.label || a.id, b.label || b.id)"),
    "spaCy language rows are sorted alphabetically",
  );
  const voicesPage = readSrc("pages/VoicesPage.tsx");
  assert.ok(
    voicesPage.includes("(speakerConfigsData?.configs ?? []).map((cfg) => ("),
    "cast presets keep their previous order",
  );
  assert.ok(
    voicesPage.includes("(clonesData?.voices ?? []).map((clone) => {"),
    "cloned voices keep their previous order",
  );
  assert.equal(voicesPage.includes("compareAlphabetical"), false, "Voices page voice lists no longer sort alphabetically");
  const catalog = readSrc("components/voices/VoiceCatalog.tsx");
  assert.ok(catalog.includes("compareAlphabetical(a.displayName, b.displayName)"), "provider groups in the voice catalog are alphabetical");
  const utils = readSrc("components/voices/voiceUtils.ts");
  assert.ok(utils.includes("compareAlphabetical(a.displayName, b.displayName)"), "shared catalog grouping sorts model groups alphabetically");
  assert.ok(
    utils.includes("categoryOrder.get(voiceCategoryKey(a))") &&
      utils.includes("compareAlphabetical(a.display_name || a.id, b.display_name || b.id)"),
    "voices keep their language + gender category order and sort alphabetically inside each category",
  );
  assert.ok(
    utils.includes("voiceLanguageCategory") && utils.includes("voiceGenderCategory"),
    "voice categories include both the language variant and gender",
  );
});

test("language fields share the provider-scoped helper across Settings and Global narrator settings", () => {
  const settings = readSrc("pages/SettingsPage.tsx");
  const modal = readSrc("components/voices/GlobalNarratorSettingsModal.tsx");
  const book = readSrc("components/studio/BookSettingsPanel.tsx");
  for (const [name, source] of [
    ["SettingsPage", settings],
    ["GlobalNarratorSettingsModal", modal],
    ["BookSettingsPanel", book],
  ] as const) {
    assert.ok(
      source.includes("providerLanguageOptions"),
      `${name} uses the shared provider language helper`,
    );
  }
  assert.ok(settings.includes("languageOptions={languageOptions}"));
  assert.ok(modal.includes("languageOptions={languageOptions}"));
});
