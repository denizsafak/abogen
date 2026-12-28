import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import type {
  FolderBookItem,
  ProviderDescriptor,
  SettingSchemaItem,
  SettingsSectionDef,
} from "../api/types.ts";
import {
  buildCommandGroups,
  flattenCommandGroups,
} from "../lib/commandSearch.ts";
import {
  buildSectionResetPatch,
  countModifiedBySection,
  getModifiedSettings,
  isSettingVisible,
} from "../lib/settingsCore.ts";
import {
  DEFAULT_STUDIO_OPTIONS,
  countBookOverrides,
  optionsFromSettings,
} from "../components/studio/studioOptions.ts";

const readSrc = (rel: string) =>
  readFileSync(new URL(`../${rel}`, import.meta.url), "utf8");

function makeSetting(overrides: Partial<SettingSchemaItem>): SettingSchemaItem {
  return {
    key: "speed",
    type: "float",
    default: 1.0,
    min_value: 0.5,
    max_value: 3.0,
    valid_values: null,
    scope: "all",
    category: "voice",
    widget: "slider",
    description: "Speech speed",
    label: "Speech Speed",
    ...overrides,
  };
}

test("settingsCore handles empty-string not_equals visibility, modified counts, and section resets", () => {
  const llmModel = makeSetting({
    key: "llm_model",
    type: "str",
    default: "",
    min_value: null,
    max_value: null,
    category: "llm",
    widget: "text",
    label: "AI Cleanup Model",
    visible_when: { key: "llm_base_url", not_equals: "" },
  });
  assert.equal(isSettingVisible(llmModel, {}), false);
  assert.equal(isSettingVisible(llmModel, { llm_base_url: "" }), false);
  assert.equal(isSettingVisible(llmModel, { llm_base_url: "   " }), false);
  assert.equal(isSettingVisible(llmModel, { llm_base_url: null }), false);
  assert.equal(isSettingVisible(llmModel, { llm_base_url: "http://localhost:11434/v1" }), true);

  const speed = makeSetting({});
  const format = makeSetting({
    key: "output_format",
    type: "str",
    default: "m4b",
    min_value: null,
    max_value: null,
    category: "output",
    widget: "select",
    label: "Output voice format",
  });
  const voice = makeSetting({
    key: "voice",
    type: "str",
    default: "af_heart",
    min_value: null,
    max_value: null,
    category: "voice",
    widget: "voice",
    label: "Narrator Voice",
  });
  const provider = makeSetting({
    key: "tts_provider",
    type: "str",
    default: "kokoro",
    min_value: null,
    max_value: null,
    category: "voice",
    widget: "voice",
    hidden_in_settings: true,
    label: "Voice Engine",
  });
  const model = makeSetting({
    key: "tts_model",
    type: "str",
    default: "",
    min_value: null,
    max_value: null,
    category: "voice",
    widget: "voice",
    hidden_in_settings: true,
    label: "Voice Model",
  });
  const items = [speed, format, voice, provider, model, llmModel];
  const sections: SettingsSectionDef[] = [
    { id: "general", label: "General & Output", description: "", categories: ["output"] },
    { id: "audio", label: "Audio", description: "", categories: ["voice", "llm"] },
  ];
  const values = {
    speed: 1.25,
    output_format: "m4b",
    voice: "nova",
    tts_provider: "openai",
    tts_model: "gpt-4o-mini-tts",
    llm_base_url: "",
    llm_model: "stale-model",
  };

  // Hidden llm_model is excluded because its parent llm_base_url is empty.
  const modified = getModifiedSettings(items, values);
  assert.deepEqual(
    modified.map((item) => item.key),
    ["speed", "voice"],
  );

  assert.deepEqual(countModifiedBySection(sections, items, values), {
    general: 0,
    audio: 2,
  });

  const byKey = new Map(items.map((item) => [item.key, item]));
  const patch = buildSectionResetPatch([speed, voice, llmModel], values, byKey);
  assert.deepEqual(patch, {
    speed: 1.0,
    voice: "af_heart",
    tts_provider: "kokoro",
    tts_model: "",
  });
});

test("commandSearch groups pages, recent books, settings, and ready voices", () => {
  const actions = [
    { id: "home", label: "Home", keywords: ["overview"] },
    { id: "settings", label: "Settings", shortcut: "Ctrl+,", keywords: ["config"] },
  ];
  const books: FolderBookItem[] = [
    {
      name: "dune.m4b",
      path: "/lib/dune.m4b",
      folder: "/lib",
      kind: "audiobook",
      extension: ".m4b",
      size_bytes: 1000,
      modified_at: 200,
      title: "Dune",
      author: "Frank Herbert",
      has_subtitles: true,
    } as FolderBookItem,
    {
      name: "odyssey.epub",
      path: "/lib/odyssey.epub",
      folder: "/lib",
      kind: "source",
      extension: ".epub",
      size_bytes: 500,
      modified_at: 100,
      title: "The Odyssey",
      author: "Homer",
      has_subtitles: false,
    } as FolderBookItem,
  ];
  const settings: SettingSchemaItem[] = [
    makeSetting({
      key: "silence_between_chapters",
      category: "chapters",
      label: "Silence between chapters",
      keywords: ["pause", "gap"],
    }),
  ];
  const sections: SettingsSectionDef[] = [
    { id: "general", label: "General & Output", description: "", categories: ["chapters"] },
  ];
  const providers: ProviderDescriptor[] = [
    {
      id: "kokoro",
      name: "Kokoro",
      version: "1.0",
      description: "",
      author: "",
      source: "builtin",
      capabilities: [],
      parameters: [],
      default_voice: "af_heart",
      variants: [
        {
          id: "v1",
          name: "Kokoro Q8",
          capabilities: [],
          installed: true,
          ready: true,
          state: "installed",
          size_label: "180 MB",
          is_default: true,
        },
      ],
      voices: [
        { id: "af_heart", display_name: "Heart", language: "en-US", language_label: "American English" },
      ],
    } as ProviderDescriptor,
    {
      id: "uninstalled",
      name: "Uninstalled",
      version: "1.0",
      description: "",
      author: "",
      source: "builtin",
      capabilities: [],
      parameters: [],
      default_voice: "ghost",
      variants: [
        {
          id: "v2",
          name: "Not Ready",
          capabilities: [],
          installed: false,
          ready: false,
          state: "not_installed",
          size_label: "1 GB",
          is_default: true,
        },
      ],
      voices: [{ id: "ghost", display_name: "Ghost" }],
    } as ProviderDescriptor,
  ];

  // Empty query returns pages + recent books only.
  const emptyGroups = buildCommandGroups({
    query: "",
    actions,
    books,
    settings,
    sections,
    providers,
  });
  assert.deepEqual(
    emptyGroups.map((g) => g.id),
    ["pages", "books"],
  );
  assert.equal(emptyGroups[1].items[0].label, "Dune");

  // Search matches books, settings (by keyword), and only ready voices.
  assert.equal(
    buildCommandGroups({ query: "herbert", actions, books, settings, sections, providers })
      .find((g) => g.id === "books")?.items[0]?.label,
    "Dune",
  );
  const pauseGroups = buildCommandGroups({ query: "pause", actions, books, settings, sections, providers });
  assert.equal(
    pauseGroups.find((g) => g.id === "settings")?.items[0]?.payload?.setting?.sectionId,
    "general",
  );
  const heartGroups = buildCommandGroups({ query: "heart", actions, books, settings, sections, providers });
  assert.equal(flattenCommandGroups(heartGroups).some((i) => i.payload?.voice?.voiceId === "af_heart"), true);
  const ghostGroups = buildCommandGroups({ query: "ghost", actions, books, settings, sections, providers });
  assert.equal(flattenCommandGroups(ghostGroups).length, 0);

  // CommandPalette implements IME-safe Enter handling.
  const paletteSrc = readSrc("components/layout/CommandPalette.tsx");
  assert.ok(paletteSrc.includes("event.nativeEvent.isComposing"));
  assert.ok(paletteSrc.includes("event.keyCode === 229"));
});

test("studioOptions seeds from settings and counts only active per-book overrides", () => {
  const defaults = optionsFromSettings({ output_format: "m4b", speed: 1.0 });
  assert.equal(countBookOverrides(defaults, defaults), 0);

  // Global keys (voice, language, speed) never count as per-book overrides.
  assert.equal(
    countBookOverrides({ ...defaults, speed: 1.4, voice: "am_adam" }, defaults),
    0,
  );

  // Changing output_format counts as 1; hidden child settings do not count.
  assert.equal(
    countBookOverrides(
      {
        ...DEFAULT_STUDIO_OPTIONS,
        output_format: "mp3",
        merge_chapters_at_end: false, // hidden because save_chapters_separately is false
        output_folder: "/tmp/out", // hidden because save_mode is save_next_to_input
      },
      DEFAULT_STUDIO_OPTIONS,
    ),
    1,
  );

  // Turning save_chapters_separately on counts both itself and changed children.
  assert.equal(
    countBookOverrides(
      {
        ...DEFAULT_STUDIO_OPTIONS,
        save_chapters_separately: true,
        separate_chapters_format: "flac",
      },
      DEFAULT_STUDIO_OPTIONS,
    ),
    2,
  );
});

test("new modules obey flat design, em-dash, and writing style policies", () => {
  const newFiles = [
    "lib/commandSearch.ts",
    "hooks/useSidebarResize.ts",
    "components/home/GettingStartedCard.tsx",
    "components/studio/studioOptions.ts",
    "components/studio/CalibreCatalogTab.tsx",
    "components/studio/BookSpeakersModal.tsx",
    "components/models/AudioCppRuntimeBanners.tsx",
    "components/models/ModelsHeaderPopovers.tsx",
    "pages/settings/SettingsSearchResults.tsx",
    "pages/settings/BackupCategory.tsx",
    "pages/SettingsPage.tsx",
    "components/layout/CommandPalette.tsx",
  ];
  for (const file of newFiles) {
    const src = readSrc(file);
    assert.ok(!src.includes("\u2014"), `${file} must not contain em dashes`);
    assert.ok(!/\bshadow-(?:sm|md|lg|xl|2xl|xs)\b/.test(src), `${file} must not use shadow utilities`);
    assert.ok(!/\bring-\d/.test(src), `${file} must not use ring utilities`);
    for (const forbidden of ["opencode", "chatgpt", "gemini"]) {
      assert.ok(
        !src.toLowerCase().includes(forbidden),
        `${file} must not mention ${forbidden}`,
      );
    }
  }
});
