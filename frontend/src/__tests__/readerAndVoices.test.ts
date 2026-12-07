import assert from "node:assert/strict";
import test from "node:test";
import type { ProviderDescriptor } from "../api/types.ts";
import {
  findChapterCueMatches,
  formatWordSpacing,
  groupCuesIntoParagraphs,
  splitTextHighlightSegments,
  wordSearchMatchMask,
  type SearchableChapterGroup,
} from "../components/reader/readerSearch.ts";
import {
  buildKokoroFormula,
  extractAvailableLanguages,
  groupAndFilterVoices,
  isVoiceSelected,
  voiceMatchesLanguage,
} from "../components/voices/voiceUtils.ts";
import {
  computeConcentricRadius,
  CONTINUOUS_RUNUP,
  CORNER_RADIUS,
  getContinuousRectPath,
  getSquirclePath,
  getSuperellipsePath,
} from "../lib/squircleMath.ts";

test("readerSearch locates matches and completely clears highlights when query resets", () => {
  const chapters: SearchableChapterGroup[] = [
    {
      chapterIndex: 0,
      cues: [
        { text: "Call me Ishmael." },
        { text: "Some years ago never mind how long precisely." },
      ],
    },
    {
      chapterIndex: 1,
      cues: [{ text: "The white whale swam through dark water." }],
    },
  ];

  const hits = findChapterCueMatches(chapters, "Ishmael");
  assert.deepEqual(hits, [{ chapterIndex: 0, cueIndex: 0 }]);

  // Clearing the search query immediately removes all matches
  assert.deepEqual(findChapterCueMatches(chapters, ""), []);
  assert.deepEqual(findChapterCueMatches(chapters, "   "), []);

  const segs = splitTextHighlightSegments("The white whale", "white");
  assert.deepEqual(segs, [
    { text: "The ", matched: false },
    { text: "white", matched: true },
    { text: " whale", matched: false },
  ]);

  // Blank query yields single unhighlighted segment (prevents stale highlight bug)
  assert.deepEqual(splitTextHighlightSegments("The white whale", ""), [
    { text: "The white whale", matched: false },
  ]);
});

test("voiceUtils prioritizes Kokoro custom mixes, builds normalized formulas, and matches Supertonic 3 languages", () => {
  assert.equal(
    buildKokoroFormula([
      ["af_heart", 3],
      ["af_bella", 1],
    ]),
    "af_heart*0.7500 + af_bella*0.2500"
  );
  assert.equal(buildKokoroFormula([]), "");

  const providers: ProviderDescriptor[] = [
    {
      id: "kokoro",
      name: "Kokoro",
      version: "1.0",
      description: "Local",
      author: "Abogen",
      source: "builtin",
      kind: "local",
      capabilities: [],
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
      ],
    },
    {
      id: "supertonic",
      name: "SuperTonic",
      version: "3.0.0",
      description: "Supertonic 3",
      author: "Supertone",
      source: "builtin",
      kind: "local",
      capabilities: [],
      parameters: [],
      default_model: "supertonic-3",
      default_voice: "M1",
      supported_languages: [
        { code: "na", label: "Auto (Language-Agnostic)" },
        { code: "en-US", label: "English (US)" },
        { code: "ko", label: "Korean" },
        { code: "vi", label: "Vietnamese" },
      ],
      voices: [
        {
          id: "M1",
          display_name: "M1",
          language: "na",
          language_label: "Multilingual",
          languages: ["na", "en-US", "ko", "vi"],
          gender: "Male",
        },
      ],
    },
  ];

  const groups = groupAndFilterVoices(
    providers,
    { language: "vi" },
    new Set(),
    { "Night Story": { provider: "kokoro", language: "a", voices: [["af_heart", 1]] } }
  );
  assert.equal(groups.length, 1);
  assert.equal(groups[0].provider.id, "supertonic");
  assert.equal(groups[0].voices[0].id, "M1");

  assert.equal(voiceMatchesLanguage(providers[1].voices[0], "na"), true);
  const allLangs = extractAvailableLanguages(providers);
  assert.ok(allLangs.some((l) => l.code === "na"));
  assert.ok(allLangs.some((l) => l.code === "vi"));
});

test("readerSearch formatWordSpacing and groupCuesIntoParagraphs produce clean prose typography", () => {
  const tokens = formatWordSpacing([
    { text: "“", start: 0.0, end: 0.05 },
    { text: "Hello", start: 0.05, end: 0.3 },
    { text: ",", start: 0.3, end: 0.32 },
    { text: "world", start: 0.35, end: 0.6 },
    { text: "don", start: 0.6, end: 0.7 },
    { text: "'t", start: 0.7, end: 0.8 },
    { text: "!”", start: 0.8, end: 0.85 },
  ]);

  const rendered = tokens.map((t) => `${t.spaceBefore ? " " : ""}${t.text}`).join("");
  assert.equal(rendered, "“Hello, world don't!”");

  const paras = groupCuesIntoParagraphs([
    { start: 0.0, end: 1.0, text: "First sentence." },
    { start: 1.1, end: 2.0, text: "Second sentence." },
    { start: 3.1, end: 4.0, text: "After a long pause." },
  ]);
  assert.equal(paras.length, 2);
  assert.equal(paras[0].length, 2);
  assert.equal(paras[1].length, 1);
});

test("isVoiceSelected matches custom Kokoro mixes across profile:, speaker:, bare name, and formula", () => {
  const mixVoice = {
    providerId: "kokoro",
    id: "profile:Night Story",
    profileName: "Night Story",
    formula: "af_heart*0.7500 + af_bella*0.2500",
  };

  assert.equal(isVoiceSelected(mixVoice, "kokoro", "profile:Night Story"), true);
  assert.equal(isVoiceSelected(mixVoice, "kokoro", "speaker:Night Story"), true);
  assert.equal(isVoiceSelected(mixVoice, "kokoro", "Night Story"), true);
  assert.equal(isVoiceSelected(mixVoice, "kokoro", "af_heart*0.7500 + af_bella*0.2500"), true);
  assert.equal(isVoiceSelected(mixVoice, "supertonic", "speaker:Night Story"), false);
  assert.equal(isVoiceSelected(mixVoice, "kokoro", "af_heart"), false);
});

test("squircleMath computes exact continuous curves, per-corner radii, pill clamping, and concentric nesting", () => {
  // Unclamped: edge run-up starts at 1.528665 * r and emits 3 cubic Beziers per corner (12 total)
  const path = getContinuousRectPath(200, 100, 20);
  const expectedLead = (20 * CONTINUOUS_RUNUP).toFixed(2);
  assert.ok(path.startsWith(`M ${expectedLead} 0.00`), `Unexpected start: ${path}`);
  assert.ok(path.endsWith(" Z"));
  assert.equal(path.match(/\bC /g)?.length, 12);
  assert.equal(getSquirclePath(200, 100, 20), path);

  // Per-corner radii: 2 continuous corners = 6 cubic Beziers
  const perCorner = getContinuousRectPath(200, 100, {
    topLeft: 20,
    topRight: 0,
    bottomRight: 10,
    bottomLeft: 0,
  });
  assert.ok(perCorner.startsWith(`M ${expectedLead} 0.00`));
  assert.equal(perCorner.match(/\bC /g)?.length, 6);

  // Small / pill container: radius=40 on 40x20 clamps r to min(w,h)/2 = 10 and falls back to circular arcs
  const smallPath = getContinuousRectPath(40, 20, 40);
  assert.ok(smallPath.startsWith("M 10.00 0.00"), `Expected clamped arc start 10.00, got: ${smallPath}`);
  assert.equal(smallPath.match(/\bA 10\.00 10\.00/g)?.length, 4);

  // Shared corner radius tokens & concentric nesting math
  assert.equal(CORNER_RADIUS.lg, 16);
  assert.equal(computeConcentricRadius(CORNER_RADIUS.lg, 4, 1), 11);
  assert.equal(computeConcentricRadius(10, 12, 1), 0);

  // Superellipse path returns closed polygon
  const se = getSuperellipsePath(100, 100, 4.5, 32);
  assert.ok(se.startsWith("M "));
  assert.ok(se.endsWith(" Z"));
});

test("readerSearch handles multi-word phrase matches and ASCII quote/currency spacing", () => {
  const words = formatWordSpacing([
    { text: '"', start: 0, end: 0.1 },
    { text: "Twenty", start: 0.1, end: 0.4 },
    { text: "dollars", start: 0.4, end: 0.8 },
    { text: '"', start: 0.8, end: 0.9 },
    { text: ",", start: 0.9, end: 1.0 },
    { text: "$", start: 1.0, end: 1.1 },
    { text: "20", start: 1.1, end: 1.4 },
    { text: ".", start: 1.4, end: 1.5 },
  ]);

  const reconstructed = words
    .map((w, idx) => (idx > 0 && w.spaceBefore ? ` ${w.text}` : w.text))
    .join("");
  assert.equal(reconstructed, '"Twenty dollars", $20.');

  const mask = wordSearchMatchMask(words, "twenty dollars");
  assert.deepEqual(mask, [false, true, true, false, false, false, false, false]);
});
