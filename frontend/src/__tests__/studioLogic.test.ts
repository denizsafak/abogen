import assert from "node:assert/strict";
import test from "node:test";
import type { ChapterEntry, ProviderDescriptor } from "../api/types.ts";
import {
  bulkToggleChapters,
  countWords,
  estimateDurationSeconds,
  formatEstimatedDuration,
  isOptionCustomized,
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
    defaultGroups[0].voices.map((v) => v.id),
    ["profile:Warm Duo", "af_heart", "bm_daniel", "ff_siwis"]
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
  assert.equal(frenchOnly[0].voices[0].id, "ff_siwis");

  const langs = extractAvailableLanguages(SAMPLE_PROVIDERS);
  assert.ok(langs.some((l) => l.code.startsWith("en")));
  assert.ok(langs.some((l) => l.code === "fr"));
});

test("chapterUtils handles word count, duration estimation, reordering, bulk toggling, and custom diffing", () => {
  assert.equal(countWords("  Hello   world  from  abogen "), 4);
  assert.equal(estimateDurationSeconds(1500, 1.0), 100);
  assert.equal(estimateDurationSeconds(1500, 2.0), 50);
  assert.equal(formatEstimatedDuration(3720), "1h 2m");
  assert.equal(formatEstimatedDuration(45), "45s");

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

test("i18n strings interpolation and style policy guard", () => {
  const formatted = t(STRINGS.studio.chaptersSelected, { selected: 14, total: 18 });
  assert.equal(formatted, "14 of 18 chapters selected");

  const allText = JSON.stringify(STRINGS);
  assert.equal(allText.includes("\u2014"), false, "Must never contain em dashes");
});
