/**
 * One case-insensitive alphabetical comparator shared by Voices and Models
 * lists. Numeric-aware so names such as "Kokoro 82M" and "Qwen3-TTS" sort
 * naturally while staying deterministic across browsers.
 */
const ALPHABETICAL_COLLATOR = new Intl.Collator("en", {
  sensitivity: "base",
  numeric: true,
});

export function compareAlphabetical(a: unknown, b: unknown): number {
  return ALPHABETICAL_COLLATOR.compare(
    String(a ?? "").trim(),
    String(b ?? "").trim(),
  );
}
