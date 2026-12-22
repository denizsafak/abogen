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

export interface TimedCueRange {
  start: number;
  end: number;
}

export interface TimedChapterRange {
  start?: number;
  end?: number;
}

const DISPLAY_NOISE_GLYPHS_RE =
  /[\uE000-\uF8FF\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200d\ufeff]/g;
const DISPLAY_BULLET_DOT_RE = /(?:^|\s)[•●▪◦■‣⁃]+\.?(?=\s|$)/g;
const DISPLAY_SPEAKABLE_RE = /[\p{L}\p{N}]/u;

/**
 * Strip invisible Private Use Area glyphs, orphan bullet symbols, and repeated
 * spaces from cue text so existing and new audiobooks read cleanly.
 */
export function sanitizeReaderText(raw: string): string {
  if (!raw) return "";
  let cleaned = raw
    .replace(DISPLAY_NOISE_GLYPHS_RE, "")
    .replace(DISPLAY_BULLET_DOT_RE, " ")
    .replace(/\s+/g, " ")
    .trim();
  cleaned = cleaned.replace(/^\.(?=\s|$)/, "").trim();
  cleaned = cleaned.replace(/([:;,\-–—])\s+\.(?=\s|$)/g, "$1");
  return cleaned;
}

export function isReadableCueText(raw: string): boolean {
  const cleaned = sanitizeReaderText(raw);
  return cleaned.length > 0 && DISPLAY_SPEAKABLE_RE.test(cleaned);
}

/**
 * Format a playback rate once for every player surface so speed readouts
 * never drift between the reader and the bottom player bar.
 */
export function formatPlaybackRate(rate: number): string {
  const safeRate = Number.isFinite(rate) && rate > 0 ? rate : 1;
  return `${Number(safeRate.toFixed(2))}x`;
}

/**
 * Binary-search the active cue for the current playback time. Cues are
 * ordered by start time in reader manifests. The edge behavior mirrors the
 * previous linear scan: before the first cue returns index 0, a gap holds the
 * last started cue, and overlapping cues resolve to the earliest containing
 * cue.
 */
export function findActiveCueIndex<T extends TimedCueRange>(
  cues: T[],
  currentTime: number,
): number {
  if (cues.length === 0) return -1;
  let low = 0;
  let high = cues.length - 1;
  let lastAtOrBefore = -1;
  while (low <= high) {
    const mid = (low + high) >> 1;
    if (cues[mid].start <= currentTime) {
      lastAtOrBefore = mid;
      low = mid + 1;
    } else {
      high = mid - 1;
    }
  }
  if (lastAtOrBefore === -1) return 0;

  let hit = lastAtOrBefore;
  while (
    hit > 0 &&
    cues[hit - 1].start <= currentTime &&
    cues[hit - 1].end >= currentTime
  ) {
    hit -= 1;
  }
  if (currentTime >= cues[hit].start && currentTime <= cues[hit].end) {
    return hit;
  }
  return lastAtOrBefore;
}

/**
 * Binary-search the active chapter index for the current playback time.
 * Chapters are ordered by start time. Before the first chapter starts the
 * result is 0, matching the previous fallback that initialized lastPassed=0.
 */
export function findActiveChapterIndex<T extends TimedChapterRange>(
  chapters: T[],
  currentTime: number,
): number {
  if (chapters.length === 0) return 0;
  const startOf = (chapter: T) => chapter.start ?? 0;
  const effectiveEndOf = (chapter: T) => {
    const start = startOf(chapter);
    const end = chapter.end ?? 0;
    return end > start ? end : Number.POSITIVE_INFINITY;
  };

  let low = 0;
  let high = chapters.length - 1;
  let lastAtOrBefore = -1;
  while (low <= high) {
    const mid = (low + high) >> 1;
    if (startOf(chapters[mid]) <= currentTime) {
      lastAtOrBefore = mid;
      low = mid + 1;
    } else {
      high = mid - 1;
    }
  }
  if (lastAtOrBefore === -1) return 0;

  let hit = lastAtOrBefore;
  while (hit > 0) {
    const prev = chapters[hit - 1];
    if (startOf(prev) <= currentTime && currentTime < effectiveEndOf(prev)) {
      hit -= 1;
    } else {
      break;
    }
  }
  const candidate = chapters[hit];
  if (
    startOf(candidate) <= currentTime &&
    currentTime < effectiveEndOf(candidate)
  ) {
    return hit;
  }
  return lastAtOrBefore;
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
 * Split original cue text into word tokens with smooth timing paced across the
 * cue. Used when reliable written-word timings are unavailable (for example
 * chunk-level aligner fallback) and to recover from non-word token text.
 */
export function paceCueWords(
  text: string,
  start: number,
  end: number,
): FormattedWordToken[] {
  const matches: { text: string; index: number }[] = [];
  const re = /\S+/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(text)) !== null) {
    matches.push({ text: match[0], index: match.index });
  }
  if (matches.length === 0) return [];
  const weights = matches.map((item) => Math.max(1, item.text.length));
  const totalWeight = weights.reduce((sum, weight) => sum + weight, 0);
  const duration = Math.max(0, Number.isFinite(end - start) ? end - start : 0);
  const out: FormattedWordToken[] = [];
  let cursor = 0;
  for (let i = 0; i < matches.length; i += 1) {
    const weight = weights[i];
    const next = cursor + weight;
    const tokenStart = duration > 0 ? start + duration * (cursor / totalWeight) : start;
    const tokenEnd = duration > 0 ? start + duration * (next / totalWeight) : end;
    out.push({
      text: matches[i].text,
      start: tokenStart,
      end: Math.max(tokenStart, tokenEnd),
      spaceBefore: i > 0,
    });
    cursor = next;
  }
  return out;
}

/**
 * True when word tokens reproduce the cue text (ignoring whitespace). Returns
 * false for mismatched token payloads so broken timing data cannot replace
 * the visible prose.
 */
export function wordsMatchCueText(
  words: { text: string }[],
  cueText: string,
): boolean {
  const joined = words
    .map((word) => String(word.text || ""))
    .join("")
    .replace(/\s+/g, "");
  const expected = String(cueText || "").replace(/\s+/g, "");
  return joined.length > 0 && joined === expected;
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
  T extends { start: number; end: number; text: string; paragraph_index?: number },
>(cues: T[]): T[][] {
  if (cues.length === 0) return [];
  const paragraphs: T[][] = [];
  let current: T[] = [];

  for (let i = 0; i < cues.length; i += 1) {
    const cue = cues[i];
    if (current.length > 0) {
      const prev = current[current.length - 1];
      if (cue.paragraph_index !== undefined && prev.paragraph_index !== undefined) {
        if (cue.paragraph_index !== prev.paragraph_index) {
          paragraphs.push(current);
          current = [];
        }
      } else {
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
