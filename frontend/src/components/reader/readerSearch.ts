export interface SearchableChapterGroup {
  chapterIndex: number;
  cues: { text: string }[];
}

export interface SearchMatchTarget {
  chapterIndex: number;
  cueIndex: number;
}

export interface FormattedWordToken {
  text: string;
  start: number;
  end: number;
  spaceBefore: boolean;
}

const ATTACHING_PUNCT_RE = /^[.,!?;:%)\]\}”’»›…]+$/;
const CONTRACTION_RE = /^['’](?:s|t|re|ve|ll|d|m)|^n['’]t$/i;
const OPENING_PUNCT_CHARS = new Set(["(", "[", "{", "“", "‘", "«", "‹", "$", "€", "£", "¥"]);
const CURRENCY_LEADING_CHARS = new Set(["$", "€", "£", "¥"]);

/**
 * Compute natural inter-word spacing for word-level karaoke tokens so
 * trailing punctuation, contractions, currency signs, and ASCII/curly quotes
 * never float with awkward extra spaces.
 */
export function formatWordSpacing(
  words: { text: string; start: number; end: number }[],
): FormattedWordToken[] {
  const out: FormattedWordToken[] = [];
  let inAsciiDoubleQuote = false;
  let inAsciiSingleQuote = false;

  for (let i = 0; i < words.length; i += 1) {
    const raw = words[i];
    const trimmed = raw.text.trim();
    if (!trimmed) continue;

    const prevText = out.length > 0 ? out[out.length - 1].text : "";
    const prevLast = prevText.length > 0 ? prevText[prevText.length - 1] : "";
    const prevWasOpeningAsciiDouble = prevLast === '"' && inAsciiDoubleQuote;
    const prevWasOpeningAsciiSingle = prevLast === "'" && inAsciiSingleQuote;
    const prevEndsOpening =
      OPENING_PUNCT_CHARS.has(prevLast) ||
      prevWasOpeningAsciiDouble ||
      prevWasOpeningAsciiSingle;

    let isClosingQuote = false;
    if (trimmed === '"') {
      if (inAsciiDoubleQuote) {
        isClosingQuote = true;
        inAsciiDoubleQuote = false;
      } else {
        inAsciiDoubleQuote = true;
      }
    } else if (trimmed === "'") {
      if (inAsciiSingleQuote) {
        isClosingQuote = true;
        inAsciiSingleQuote = false;
      } else {
        inAsciiSingleQuote = true;
      }
    }

    const isCurrencySuffix =
      CURRENCY_LEADING_CHARS.has(trimmed) && /^\d/.test(prevText);
    const isAttaching =
      ATTACHING_PUNCT_RE.test(trimmed) ||
      CONTRACTION_RE.test(trimmed) ||
      isClosingQuote ||
      isCurrencySuffix;

    const spaceBefore = out.length > 0 && !prevEndsOpening && !isAttaching;
    out.push({
      text: trimmed,
      start: raw.start,
      end: raw.end,
      spaceBefore,
    });
  }
  return out;
}

/**
 * Compute per-word search match mask supporting multi-word phrases even when
 * a cue is split into individual word tokens.
 */
export function wordSearchMatchMask(
  formattedWords: FormattedWordToken[],
  rawQuery: string,
): boolean[] {
  const mask = formattedWords.map(() => false);
  const needle = rawQuery.trim().toLowerCase();
  if (!needle || formattedWords.length === 0) return mask;

  const ranges: { start: number; end: number }[] = [];
  let joined = "";
  for (let i = 0; i < formattedWords.length; i += 1) {
    const w = formattedWords[i];
    if (w.spaceBefore && joined.length > 0) joined += " ";
    const s = joined.length;
    joined += w.text;
    ranges.push({ start: s, end: joined.length });
  }

  const lower = joined.toLowerCase();
  let cursor = 0;
  while (cursor < lower.length) {
    const idx = lower.indexOf(needle, cursor);
    if (idx === -1) break;
    const matchEnd = idx + needle.length;
    for (let i = 0; i < ranges.length; i += 1) {
      if (ranges[i].end > idx && ranges[i].start < matchEnd) {
        mask[i] = true;
      }
    }
    cursor = idx + Math.max(1, needle.length);
  }
  return mask;
}

/**
 * Group a chapter's sentence cues into natural reading paragraphs using pause
 * gaps and sentence cadence so chapters read cleanly like formatted book prose.
 */
export function groupCuesIntoParagraphs<
  T extends { start: number; end: number; text: string },
>(cues: T[]): T[][] {
  if (cues.length === 0) return [];
  const paragraphs: T[][] = [];
  let current: T[] = [];

  for (let i = 0; i < cues.length; i += 1) {
    const cue = cues[i];
    if (current.length > 0) {
      const prev = current[current.length - 1];
      const gap = cue.start - prev.end;
      const endsWithParagraphPunct = /[.!?…”»"]$/.test(prev.text.trim());
      const startsWithDialogue = /^[“"‘'—\-]/.test(cue.text.trim());

      if (
        gap >= 0.72 ||
        (startsWithDialogue && endsWithParagraphPunct) ||
        (current.length >= 4 && endsWithParagraphPunct)
      ) {
        paragraphs.push(current);
        current = [];
      }
    }
    current.push(cue);
  }
  if (current.length > 0) {
    paragraphs.push(current);
  }
  return paragraphs;
}

/**
 * Finds all cue coordinates matching a normalized query string across chapters.
 * Returns an empty list whenever the query is blank so clearing or closing search
 * immediately removes all highlights.
 */
export function findChapterCueMatches(
  chapters: SearchableChapterGroup[],
  rawQuery: string,
): SearchMatchTarget[] {
  const query = rawQuery.trim().toLowerCase();
  if (!query) return [];
  const hits: SearchMatchTarget[] = [];
  chapters.forEach((chapter, chapterIndex) => {
    chapter.cues.forEach((cue, cueIndex) => {
      if (cue.text.toLowerCase().includes(query)) {
        hits.push({ chapterIndex, cueIndex });
      }
    });
  });
  return hits;
}

/**
 * Splits cue text into plain and highlighted segments for non-shifting search rendering.
 * Never alters font weight or character metrics.
 */
export function splitTextHighlightSegments(
  text: string,
  rawQuery: string,
): { text: string; matched: boolean }[] {
  const query = rawQuery.trim();
  if (!query) return [{ text, matched: false }];

  const lower = text.toLowerCase();
  const needle = query.toLowerCase();
  const segments: { text: string; matched: boolean }[] = [];
  let cursor = 0;

  while (cursor < text.length) {
    const idx = lower.indexOf(needle, cursor);
    if (idx === -1) {
      segments.push({ text: text.slice(cursor), matched: false });
      break;
    }
    if (idx > cursor) {
      segments.push({ text: text.slice(cursor, idx), matched: false });
    }
    segments.push({
      text: text.slice(idx, idx + query.length),
      matched: true,
    });
    cursor = idx + query.length;
  }

  return segments;
}
