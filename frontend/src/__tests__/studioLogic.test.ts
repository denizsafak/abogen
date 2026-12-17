import assert from "node:assert/strict";
import test from "node:test";
import type { ChapterEntry, ProviderDescriptor } from "../api/types.ts";
import {
  bulkToggleChapters,
  countWords,
  estimateDurationSeconds,
  formatEstimatedDuration,
  isOptionCustomized,
  moveChaptersBlock,
  rangeIndices,
  remapIndicesAfterReorder,
  reorderChapters,
} from "../components/studio/chapterUtils.ts";
import {
  deriveAccentLabel,
  extractAvailableLanguages,
  formatProviderName,
  groupAndFilterVoices,
  makeVoiceKey,
} from "../components/voices/voiceUtils.ts";
import { STRINGS, t } from "../i18n/strings.ts";
import {
  integrationDefaultText,
  isIntegrationFieldModified,
  restoreIntegrationField,
} from "../lib/settingsIntegration.ts";

const SAMPLE_PROVIDERS: ProviderDescriptor[] = [
  {
    id: "kokoro",
    name: "Kokoro (Local)",
    version: "1.0",
    description: "Local neural TTS",
    author: "Abogen",
    source: "builtin",
    kind: "local",
    capabilities: ["voice_list"],
    parameters: [],
    default_model: "kokoro-82m",
    default_voice: "af_heart",
    voices: [
      {
        id: "af_heart",
        display_name: "Heart",
        language: "en-US",
        language_label: "American English",
        gender: "Female",
      },
      {
        id: "bm_daniel",
        display_name: "Daniel",
        language: "en-GB",
        language_label: "British English",
        gender: "Male",
      },
      {
        id: "ff_siwis",
        display_name: "Siwis",
        language: "fr",
        language_label: "French",
        gender: "Female",
      },
    ],
  },
  {
    id: "openai",
    name: "OpenAI",
    version: "1.0",
    description: "OpenAI TTS API",
    author: "API",
    source: "api",
    kind: "openai-compatible",
    capabilities: ["voice_list"],
    parameters: [],
    default_model: "gpt-4o-mini-tts",
    default_voice: "nova",
    voices: [
      {
        id: "nova",
        display_name: "Nova",
        language: "en-US",
        language_label: "API",
        gender: "Neutral",
      },
    ],
  },
];

test("voiceUtils groups voices under providers and filters by search, language, gender, favorites, and custom profiles", () => {
  assert.equal(formatProviderName(SAMPLE_PROVIDERS[0]), "Kokoro");
  assert.equal(
    deriveAccentLabel({ id: "nova", display_name: "Nova", language: "en-US", language_label: "API", gender: "Neutral" }),
    "American"
  );

  const favs = new Set([makeVoiceKey("kokoro", "af_heart")]);
  const profiles = {
    "Warm Duo": { provider: "kokoro", language: "a", voices: [["af_heart", 0.6], ["bm_daniel", 0.4]] as [string, number][] },
  };

  const defaultGroups = groupAndFilterVoices(SAMPLE_PROVIDERS, {}, favs, profiles);
  assert.equal(defaultGroups.length, 2);
  assert.deepEqual(
    defaultGroups.map((group) => group.displayName),
    ["Kokoro", "OpenAI"],
    "model/provider groups are alphabetically ordered",
  );
  assert.deepEqual(
    defaultGroups[0].voices.map((v) => v.id),
    ["profile:Warm Duo", "af_heart", "bm_daniel", "ff_siwis"],
    "custom mixes stay first and voices keep language + gender categories with alphabetical order inside each category",
  );
  assert.equal(defaultGroups[0].voices[0].isProfile, true);

  const favOnly = groupAndFilterVoices(SAMPLE_PROVIDERS, { favoritesOnly: true }, favs, profiles);
  assert.equal(favOnly.length, 1);
  assert.equal(favOnly[0].voices[0].id, "af_heart");

  const searchBritish = groupAndFilterVoices(SAMPLE_PROVIDERS, { search: "british" }, favs, profiles);
  assert.equal(searchBritish.length, 1);
  assert.equal(searchBritish[0].voices[0].id, "bm_daniel");

  const frenchOnly = groupAndFilterVoices(SAMPLE_PROVIDERS, { language: "fr" }, favs, profiles);
  assert.equal(frenchOnly.length, 1);
  assert.deepEqual(
    frenchOnly[0].voices.map((v) => v.id),
    ["profile:Warm Duo", "ff_siwis"]
  );

  const langs = extractAvailableLanguages(SAMPLE_PROVIDERS, {
    en: "English",
    fr: "French",
  });
  assert.ok(langs.some((l) => l.code === "en" && l.label === "English"));
  assert.ok(langs.some((l) => l.code === "fr"));
  assert.equal(langs.filter((l) => l.code.startsWith("en")).length, 1, "equivalent English codes collapse to one filter option");
});

test("voiceUtils lists only the chosen model's voices for multi-model API providers", () => {
  const groq: ProviderDescriptor = {
    id: "groq",
    name: "Groq",
    version: "1.0",
    description: "Orpheus",
    author: "API",
    source: "api",
    kind: "openai-compatible",
    capabilities: ["voice_list"],
    parameters: [],
    default_model: "canopylabs/orpheus-v1-english",
    default_voice: "troy",
    models: [
      { id: "canopylabs/orpheus-v1-english", name: "Orpheus English" },
      { id: "canopylabs/orpheus-arabic-saudi", name: "Orpheus Arabic" },
    ],
    voices: [
      { id: "troy", display_name: "Troy", language: "en", language_label: "English", gender: "Neutral", models: ["canopylabs/orpheus-v1-english"] },
      { id: "fahad", display_name: "Fahad", language: "ar", language_label: "Arabic", gender: "Neutral", models: ["canopylabs/orpheus-arabic-saudi"] },
      { id: "shared", display_name: "Shared", language: "en", language_label: "English", gender: "Neutral" },
    ],
  };

  const english = groupAndFilterVoices([groq], {}, new Set());
  assert.deepEqual(english[0].voices.map((v) => v.id), ["shared", "troy"]);
  assert.equal(english[0].voices[0].modelId, "canopylabs/orpheus-v1-english");

  const arabic = groupAndFilterVoices(
    [groq],
    { modelByProvider: { groq: "canopylabs/orpheus-arabic-saudi" } },
    new Set(),
  );
  assert.deepEqual(arabic[0].voices.map((v) => v.id), ["fahad", "shared"]);
  assert.equal(arabic[0].voices[0].modelId, "canopylabs/orpheus-arabic-saudi");
});

test("voiceUtils sorts provider groups alphabetically and voices alphabetically inside each language category", () => {
  const reversed = [...SAMPLE_PROVIDERS].reverse();
  const groups = groupAndFilterVoices(reversed, {}, new Set());
  assert.deepEqual(
    groups.map((group) => group.displayName),
    ["Kokoro", "OpenAI"],
  );
  assert.deepEqual(
    groups[0].voices.map((voice) => voice.id),
    ["af_heart", "bm_daniel", "ff_siwis"],
    "each language + gender category keeps its place",
  );
});

test("voiceUtils keeps language + gender category order and sorts voices alphabetically inside each category", () => {
  const provider: ProviderDescriptor = {
    id: "multi",
    name: "Multi",
    version: "1.0",
    description: "Multi language voices",
    author: "Test",
    source: "builtin",
    kind: "local",
    capabilities: ["voice_list"],
    parameters: [],
    default_model: "multi",
    default_voice: "zoe",
    voices: [
      { id: "zoe", display_name: "Zoe", language: "en-US", language_label: "American English", gender: "Female" },
      { id: "anna", display_name: "Anna", language: "en-US", language_label: "American English", gender: "Female" },
      { id: "luc", display_name: "Luc", language: "fr", language_label: "French", gender: "Male" },
      { id: "amy", display_name: "Amy", language: "en-GB", language_label: "British English", gender: "Female" },
      { id: "bea", display_name: "Bea", language: "fr", language_label: "French", gender: "Female" },
    ],
  };
  const groups = groupAndFilterVoices([provider], {}, new Set());
  assert.deepEqual(
    groups[0].voices.map((voice) => voice.id),
    ["anna", "zoe", "luc", "amy", "bea"],
    "language + gender categories keep first-seen order and voices sort alphabetically inside each category",
  );
});

test("chapterUtils handles word count, duration estimation, reordering, bulk toggling, and custom diffing", () => {
  assert.equal(countWords("  Hello   world  from  abogen "), 4);
  assert.equal(estimateDurationSeconds(1500, 1.0), 100);
  assert.equal(estimateDurationSeconds(1500, 2.0), 50);
  assert.equal(formatEstimatedDuration(3720), "1h 2m");
  assert.equal(formatEstimatedDuration(45), "45s");
  assert.equal(formatEstimatedDuration(125), "2m");
  assert.equal(formatEstimatedDuration(3900), "1h 5m");

  const chapters: ChapterEntry[] = [
    { id: "c1", index: 0, order: 0, title: "One", text: "alpha", characters: 5, enabled: true },
    { id: "c2", index: 1, order: 1, title: "Two", text: "beta", characters: 4, enabled: false },
  ];

  const reordered = reorderChapters(chapters, 0, 1);
  assert.deepEqual(
    reordered.map((c) => c.id),
    ["c2", "c1"]
  );
  assert.deepEqual(
    reordered.map((c) => c.order),
    [0, 1]
  );

  const allOn = bulkToggleChapters(chapters, "all");
  assert.ok(allOn.every((c) => c.enabled));

  const inverted = bulkToggleChapters(chapters, "invert");
  assert.deepEqual(
    inverted.map((c) => c.enabled),
    [false, true]
  );

  assert.equal(isOptionCustomized(1.25, 1.0), true);
  assert.equal(isOptionCustomized(1.0, 1.0), false);
});

test("chapterUtils moves selection blocks and remaps indices after reorder", () => {
  const mk = (id: string, n: number): ChapterEntry => ({
    id,
    index: n,
    order: n,
    title: `Chapter ${id}`,
    text: `text-${id}`,
    characters: 6,
    enabled: n % 2 === 0,
  });
  const chapters = ["a", "b", "c", "d", "e"].map(mk);

  assert.deepEqual(rangeIndices(3, 1), [1, 2, 3]);

  // Move block [b,c] (original indices 1,2) before original index 4 (e).
  const moved = moveChaptersBlock(chapters, [1, 2], 4);
  assert.deepEqual(moved.map((c) => c.id), ["a", "d", "b", "c", "e"]);
  assert.deepEqual(moved.map((c) => c.order), [0, 1, 2, 3, 4]);
  // Edited text and checked state ride along untouched.
  assert.equal(moved[2].text, "text-b");
  assert.equal(moved[2].enabled, chapters[1].enabled);

  // Move to the very end and back to the start.
  assert.deepEqual(
    moveChaptersBlock(chapters, [0], chapters.length).map((c) => c.id),
    ["b", "c", "d", "e", "a"],
  );
  assert.deepEqual(
    moveChaptersBlock(chapters, [4], 0).map((c) => c.id),
    ["e", "a", "b", "c", "d"],
  );

  // No-op moves return the same array.
  assert.equal(moveChaptersBlock(chapters, [1, 2], 1), chapters);
  assert.equal(moveChaptersBlock(chapters, [], 2), chapters);

  // Selection/focus remap follows chapters by id.
  assert.deepEqual(remapIndicesAfterReorder(chapters, moved, [1, 2, 4]), [2, 3, 4]);
  assert.deepEqual(remapIndicesAfterReorder(chapters, moved, [0]), [0]);
});

test("shared integration restore helper restores defaults and clears secrets", async () => {
  const defaults = {
    audiobookshelf: {
      enabled: false,
      base_url: "",
      api_token: "",
      timeout: 30,
    },
  };
  assert.equal(integrationDefaultText(defaults, "audiobookshelf", "timeout"), "30");
  assert.equal(integrationDefaultText(undefined, "audiobookshelf", "timeout", "15"), "15");
  assert.equal(isIntegrationFieldModified(undefined, false), false);
  assert.equal(isIntegrationFieldModified(true, false), true);
  assert.equal(isIntegrationFieldModified(30, 30), false);
  assert.equal(isIntegrationFieldModified(20, 30), true);

  const calls: Array<{ integration: string; field: string; value: unknown; options?: Record<string, unknown> }> = [];
  const setIntegrationValue = async (
    integration: string,
    field: string,
    value: unknown,
    options?: Record<string, unknown>,
  ) => {
    calls.push({ integration, field, value, options });
    return true;
  };
  await restoreIntegrationField({
    setIntegrationValue,
    defaults,
    name: "audiobookshelf",
    field: "api_token",
    label: "Audiobookshelf API token",
  });
  await restoreIntegrationField({
    setIntegrationValue,
    defaults,
    name: "audiobookshelf",
    field: "timeout",
    label: "Audiobookshelf timeout",
  });
  assert.equal(calls[0].value, "");
  assert.equal((calls[0].options as Record<string, unknown>).notifyTitle, "Audiobookshelf API token restored to default");
  assert.deepEqual(
    (calls[0].options as Record<string, unknown>).entryExtra,
    { clear_api_token: true },
  );
  assert.equal(calls[1].value, 30);
  assert.equal("entryExtra" in (calls[1].options ?? {}), false);
});

test("i18n strings interpolation and style policy guard", () => {
  const formatted = t(STRINGS.studio.chaptersSelected, { selected: 14, total: 18 });
  assert.equal(formatted, "14 of 18 chapters selected");

  const allText = JSON.stringify(STRINGS);
  assert.equal(allText.includes("\u2014"), false, "Must never contain em dashes");
});
