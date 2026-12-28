export type BookThemeId =
  | "terracotta"
  | "forest"
  | "ocean"
  | "ochre"
  | "plum"
  | "teal"
  | "sienna"
  | "indigo"
  | "olive"
  | "slate";

export type BookCoverPattern =
  | "aurora"
  | "halo"
  | "dusk"
  | "bloom"
  | "mist"
  | "prism";

export interface BookThemeResult {
  id: BookThemeId;
  pattern: BookCoverPattern;
  variant: number;
}

const ALL_THEMES: readonly BookThemeId[] = [
  "terracotta",
  "forest",
  "ocean",
  "ochre",
  "plum",
  "teal",
  "sienna",
  "indigo",
  "olive",
  "slate",
];

const PATTERNS: readonly BookCoverPattern[] = [
  "aurora",
  "halo",
  "dusk",
  "bloom",
  "mist",
  "prism",
];

const SUBJECT_FAMILIES: ReadonlyArray<{
  pattern: RegExp;
  themes: readonly BookThemeId[];
}> = [
  {
    pattern:
      /\b(database|databases|sql|algorithm|algorithms|software|system|systems|code|coding|python|javascript|typescript|network|networks|computer|engineering|math|calculus|se\s?\d+|cs\s?\d+)\b/i,
    themes: ["ocean", "indigo", "teal", "slate"],
  },
  {
    pattern:
      /\b(biology|nature|earth|forest|plant|plants|health|medicine|anatomy|ecology|science|physics|chem|chemistry)\b/i,
    themes: ["forest", "teal", "olive"],
  },
  {
    pattern:
      /\b(novel|story|stories|tale|tales|poem|poetry|loneliness|mind|brain|psychology|love|life|memoir|biography|heart|soul)\b/i,
    themes: ["plum", "terracotta", "sienna"],
  },
  {
    pattern:
      /\b(history|empire|war|philosophy|business|economy|economics|finance|money|design|art|exam|quiz|practice|final|midterm|study|notes|lecture|guide)\b/i,
    themes: ["ochre", "terracotta", "sienna", "slate"],
  },
];

function fnv1a32(input: string): number {
  let hash = 0x811c9dc5;
  for (let i = 0; i < input.length; i += 1) {
    hash ^= input.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return hash >>> 0;
}

/**
 * Determine a stable, deterministic editorial bookcloth theme, minimal
 * multi-stop gradient style, and subtle composition variant for a book.
 */
export function resolveBookTheme(input: {
  title?: string | null;
  author?: string | null;
  extension?: string | null;
  kind?: string | null;
}): BookThemeResult {
  const title = (input.title || "").trim().toLowerCase();
  const author = (input.author || "").trim().toLowerCase();
  const ext = (input.extension || "").trim().toLowerCase().replace(/^\./, "");
  const seed = `${title}|${author}|${ext}`;
  const hash = fnv1a32(seed || "book");
  const haystack = `${title} ${author}`;

  let family: readonly BookThemeId[] = ALL_THEMES;
  for (const entry of SUBJECT_FAMILIES) {
    if (entry.pattern.test(haystack)) {
      family = entry.themes;
      break;
    }
  }

  const id = family[hash % family.length] ?? "slate";
  const pattern = PATTERNS[(hash >>> 4) % PATTERNS.length] ?? "aurora";
  const variant = (hash >>> 8) % 4;
  return { id, pattern, variant };
}
