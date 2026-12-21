/** One clickable inline tag offered under the Voice Designer sample line. */
export interface SampleTagPreset {
  id: string;
  /** Visible chip text, for example `<laugh>` or `👂 whisper`. */
  label: string;
  /** Exact token inserted into the sample line text. */
  tag: string;
}

export interface SampleTextSelection {
  start: number;
  end: number;
}

/**
 * Turn an engine's `tag_hint` sentence into compact insertion chips.
 *
 * Hints share one shape: an optional lead-in followed by comma-separated
 * tags. Bracket tags such as `<laugh>`, `(sigh)` and `[Breathing]` are
 * inserted exactly as written. Emoji tags may carry a short explanation
 * after the emoji (`👂 whisper`); the chip keeps the explanation while only
 * the emoji itself is inserted.
 */
export function parseSampleTags(hint?: string): SampleTagPreset[] {
  const raw = String(hint ?? "").trim();
  if (!raw) return [];
  const colon = raw.indexOf(":");
  const body = colon >= 0 ? raw.slice(colon + 1) : raw;
  const seen = new Set<string>();
  const presets: SampleTagPreset[] = [];
  for (const part of body.split(",")) {
    const label = part.trim();
    if (!label) continue;
    let tag = label;
    if (!/^[([<]/.test(label)) {
      const match = label.match(/^(\S+)\s+(.+)$/);
      if (match && !/^[A-Za-z]/.test(match[1])) {
        tag = match[1];
      }
    }
    if (!tag || seen.has(tag)) continue;
    seen.add(tag);
    presets.push({
      id: `tag-${presets.length}`,
      label,
      tag,
    });
  }
  return presets;
}

/**
 * Insert a tag at the active textarea selection, or append it at the end
 * when the textarea is not focused. Returns the next text and caret offset
 * so the caller can restore the cursor after React updates the value.
 */
export function insertSampleTag(
  text: string,
  tag: string,
  selection: SampleTextSelection | null = null,
): { text: string; caret: number } {
  const current = String(text ?? "");
  if (!tag) return { text: current, caret: current.length };
  if (selection) {
    const start = Math.max(0, Math.min(current.length, selection.start));
    const end = Math.max(start, Math.min(current.length, selection.end));
    const next = `${current.slice(0, start)}${tag}${current.slice(end)}`;
    return { text: next, caret: start + tag.length };
  }
  const spacer = current.length > 0 && !/\s$/.test(current) ? " " : "";
  const next = `${current}${spacer}${tag}`;
  return { text: next, caret: next.length };
}
