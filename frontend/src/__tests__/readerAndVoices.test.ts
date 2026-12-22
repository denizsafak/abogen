import assert from "node:assert/strict";
import test from "node:test";
import type { ProviderDescriptor } from "../api/types.ts";
import {
  findActiveChapterIndex,
  findActiveCueIndex,
  findChapterCueMatches,
  formatPlaybackRate,
  formatWordSpacing,
  groupCuesIntoParagraphs,
  isReadableCueText,
  paceCueWords,
  sanitizeReaderText,
  splitTextHighlightSegments,
  wordSearchMatchMask,
  wordsMatchCueText,
  type SearchableChapterGroup,
} from "../components/reader/readerSearch.ts";
import {
  buildKokoroFormula,
  extractAvailableLanguages,
  groupAndFilterVoices,
  isVoiceSelected,
  voiceMatchesLanguage,
} from "../components/voices/voiceUtils.ts";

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
    "af_heart(0.75)+af_bella(0.25)"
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

  // Explicit paragraph_index overrides timing heuristics (e.g. Live Read cues with start=0).
  const indexed = groupCuesIntoParagraphs([
    { start: 0, end: 0, text: "1. Objective", paragraph_index: 0 },
    { start: 0, end: 0, text: "First sentence.", paragraph_index: 1 },
    { start: 0, end: 0, text: "Second sentence.", paragraph_index: 1 },
    { start: 0, end: 0, text: "• Bullet item.", paragraph_index: 2 },
  ]);
  assert.equal(indexed.length, 3);
  assert.deepEqual(indexed.map((p) => p.length), [1, 2, 1]);

  assert.equal(
    sanitizeReaderText("Your project must: \uf06c. Integrate both DIP   operations."),
    "Your project must: Integrate both DIP operations.",
  );
  assert.equal(sanitizeReaderText("• Demonstrate methodology."), "Demonstrate methodology.");
  assert.equal(isReadableCueText("•"), false);
  assert.equal(isReadableCueText("\uf06c."), false);
  assert.equal(isReadableCueText("Hello world."), true);
});

test("paceCueWords highlights written words when timed token text is missing or mismatched", () => {
  const paced = paceCueWords("Hello, world!", 2.0, 4.0);
  assert.deepEqual(paced.map((word) => word.text), ["Hello,", "world!"]);
  assert.equal(paced[0].spaceBefore, false);
  assert.equal(paced[1].spaceBefore, true);
  assert.equal(paced[0].start, 2.0);
  assert.equal(paced[paced.length - 1].end, 4.0);
  assert.ok(paced[0].end > paced[0].start);
  assert.ok(paced[1].start >= paced[0].end);

  // Phoneme-group tokens must not be treated as written words.
  const broken = formatWordSpacing([
    { text: "əl'ektuən", start: 0, end: 0.5 },
    { text: "iz", start: 0.5, end: 1.0 },
  ]);
  assert.equal(wordsMatchCueText(broken, "Electron is"), false);
  assert.equal(wordsMatchCueText(paced, "Hello, world!"), true);
  assert.equal(wordsMatchCueText(paced, "Hello world!"), false);
});

test("isVoiceSelected matches custom Kokoro mixes across profile:, speaker:, bare name, and formula", () => {
  const mixVoice = {
    providerId: "kokoro",
    id: "profile:Night Story",
    profileName: "Night Story",
    formula: "af_heart(0.75)+af_bella(0.25)",
  };

  assert.equal(isVoiceSelected(mixVoice, "kokoro", "profile:Night Story"), true);
  assert.equal(isVoiceSelected(mixVoice, "kokoro", "speaker:Night Story"), true);
  assert.equal(isVoiceSelected(mixVoice, "kokoro", "Night Story"), true);
  assert.equal(isVoiceSelected(mixVoice, "kokoro", "af_heart(0.75)+af_bella(0.25)"), true);
  assert.equal(isVoiceSelected(mixVoice, "supertonic", "speaker:Night Story"), false);
  assert.equal(isVoiceSelected(mixVoice, "kokoro", "af_heart"), false);
});

test("readerSearch binary active lookups keep edge behavior and share rate formatting", () => {
  const cues = [
    { start: 0, end: 1 },
    { start: 2, end: 3 },
    { start: 4, end: 5 },
  ];
  assert.equal(findActiveCueIndex([], 0), -1);
  assert.equal(findActiveCueIndex(cues, -1), 0);
  assert.equal(findActiveCueIndex(cues, 0), 0);
  assert.equal(findActiveCueIndex(cues, 1), 0);
  assert.equal(findActiveCueIndex(cues, 1.5), 0);
  assert.equal(findActiveCueIndex(cues, 2), 1);
  assert.equal(findActiveCueIndex(cues, 5), 2);
  assert.equal(findActiveCueIndex(cues, 99), 2);

  // Overlapping cues resolve to the earliest cue containing the time.
  const overlapping = [
    { start: 0, end: 5 },
    { start: 1, end: 6 },
  ];
  assert.equal(findActiveCueIndex(overlapping, 2), 0);
  assert.equal(findActiveCueIndex(overlapping, 5.5), 1);

  const chapters = [
    { start: 0, end: 10 },
    { start: 10, end: 20 },
    { start: 30, end: 40 },
  ];
  assert.equal(findActiveChapterIndex([], 5), 0);
  assert.equal(findActiveChapterIndex(chapters, 0), 0);
  assert.equal(findActiveChapterIndex(chapters, 10), 1);
  assert.equal(findActiveChapterIndex(chapters, 25), 1);
  assert.equal(findActiveChapterIndex(chapters, 30), 2);
  assert.equal(findActiveChapterIndex(chapters, 100), 2);
  assert.equal(findActiveChapterIndex([{ start: 5, end: 9 }], 0), 0);

  assert.equal(formatPlaybackRate(1), "1x");
  assert.equal(formatPlaybackRate(1.15), "1.15x");
  assert.equal(formatPlaybackRate(1.25), "1.25x");
  assert.equal(formatPlaybackRate(Number.NaN), "1x");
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

test("listen-only sentence-relative cue timing highlights single-word and multi-word cues", () => {
  // Synthetic listen-only cues use start: 0, end: duration so sentence-relative
  // playback time matches cue timestamps for any sentence id >= 1.
  const cue = { start: 0, end: 0.65, text: "Indeed." };
  const singleTimed = [{ text: "Indeed.", start: 0.05, end: 0.6 }];
  assert.equal(singleTimed.length >= 1, true);
  assert.equal(wordsMatchCueText(singleTimed, cue.text), true);

  const paced = paceCueWords("Dr. Smith said $12.50", cue.start, cue.end);
  assert.equal(paced.length, 4);
  assert.equal(paced[0].start >= 0, true);
  assert.equal(paced[paced.length - 1].end <= cue.end, true);
});
