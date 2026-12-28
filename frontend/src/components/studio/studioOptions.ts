/**
 * Single shared studio option types, defaults, settings-seeding logic, and
 * per-book override counting for the Create Audiobook studio.
 */

export interface StudioOptionsState {
  tts_provider: string;
  tts_model: string;
  voice: string;
  language: string;
  speed: number;
  output_format: string;
  silence_between_chapters: number;
  generate_epub3: boolean;
  save_chapters_separately: boolean;
  merge_chapters_at_end: boolean;
  separate_chapters_format: string;
  subtitle_mode: string;
  subtitle_format: string;
  replace_single_newlines: boolean;
  use_spacy_segmentation: boolean;
  word_substitutions_enabled: boolean;
  save_mode: string;
  output_folder: string;
}

export const GLOBAL_STUDIO_OPTION_KEYS: ReadonlySet<keyof StudioOptionsState> = new Set([
  "tts_provider",
  "tts_model",
  "voice",
  "language",
  "speed",
]);

export const PER_BOOK_OVERRIDE_KEYS: ReadonlyArray<keyof StudioOptionsState> = [
  "output_format",
  "silence_between_chapters",
  "generate_epub3",
  "save_chapters_separately",
  "merge_chapters_at_end",
  "separate_chapters_format",
  "subtitle_mode",
  "subtitle_format",
  "replace_single_newlines",
  "use_spacy_segmentation",
  "word_substitutions_enabled",
  "save_mode",
  "output_folder",
];

export const DEFAULT_STUDIO_OPTIONS: StudioOptionsState = {
  tts_provider: "kokoro",
  tts_model: "kokoro-82m",
  voice: "af_heart",
  language: "en-US",
  speed: 1.0,
  output_format: "m4b",
  silence_between_chapters: 2.0,
  generate_epub3: false,
  save_chapters_separately: false,
  merge_chapters_at_end: true,
  separate_chapters_format: "wav",
  subtitle_mode: "Sentence + Comma",
  subtitle_format: "ass_centered_narrow",
  replace_single_newlines: true,
  use_spacy_segmentation: true,
  word_substitutions_enabled: false,
  save_mode: "save_next_to_input",
  output_folder: "",
};

/**
 * Seed per-book options from the shared settings store. Fallbacks come
 * from the schema registry defaults (via `schemaByKey`) so this page can
 * never disagree with Settings about a default.
 */
export function optionsFromSettings(
  settings?: Record<string, unknown>,
  schemaByKey?: Map<string, { default: unknown }>,
): StudioOptionsState {
  if (!settings) return DEFAULT_STUDIO_OPTIONS;
  const schemaDefault = (key: string): unknown => schemaByKey?.get(key)?.default;
  const pick = <T,>(value: T | undefined, schemaKey: string, fallback: T): T =>
    value !== undefined ? value : ((schemaDefault(schemaKey) ?? fallback) as T);
  return {
    tts_provider:
      typeof settings.tts_provider === "string" && settings.tts_provider
        ? settings.tts_provider
        : DEFAULT_STUDIO_OPTIONS.tts_provider,
    tts_model:
      typeof settings.tts_model === "string"
        ? settings.tts_model
        : DEFAULT_STUDIO_OPTIONS.tts_model,
    voice:
      typeof settings.voice === "string" && settings.voice
        ? settings.voice
        : DEFAULT_STUDIO_OPTIONS.voice,
    language:
      typeof settings.language === "string" && settings.language
        ? settings.language
        : pick(undefined, "language", DEFAULT_STUDIO_OPTIONS.language),
    speed: pick(
      typeof settings.speed === "number" ? settings.speed : undefined,
      "speed",
      DEFAULT_STUDIO_OPTIONS.speed,
    ),
    output_format:
      typeof settings.output_format === "string" && settings.output_format
        ? settings.output_format
        : pick(undefined, "output_format", DEFAULT_STUDIO_OPTIONS.output_format),
    silence_between_chapters: pick(
      typeof settings.silence_between_chapters === "number"
        ? settings.silence_between_chapters
        : undefined,
      "silence_between_chapters",
      DEFAULT_STUDIO_OPTIONS.silence_between_chapters,
    ),
    generate_epub3: pick(
      typeof settings.generate_epub3 === "boolean" ? settings.generate_epub3 : undefined,
      "generate_epub3",
      DEFAULT_STUDIO_OPTIONS.generate_epub3,
    ),
    save_chapters_separately: pick(
      typeof settings.save_chapters_separately === "boolean"
        ? settings.save_chapters_separately
        : undefined,
      "save_chapters_separately",
      DEFAULT_STUDIO_OPTIONS.save_chapters_separately,
    ),
    merge_chapters_at_end: pick(
      typeof settings.merge_chapters_at_end === "boolean"
        ? settings.merge_chapters_at_end
        : undefined,
      "merge_chapters_at_end",
      DEFAULT_STUDIO_OPTIONS.merge_chapters_at_end,
    ),
    separate_chapters_format: pick(
      typeof settings.separate_chapters_format === "string" && settings.separate_chapters_format
        ? settings.separate_chapters_format
        : undefined,
      "separate_chapters_format",
      DEFAULT_STUDIO_OPTIONS.separate_chapters_format,
    ),
    subtitle_mode:
      typeof settings.subtitle_mode === "string" && settings.subtitle_mode
        ? settings.subtitle_mode
        : pick(undefined, "subtitle_mode", DEFAULT_STUDIO_OPTIONS.subtitle_mode),
    subtitle_format:
      typeof settings.subtitle_format === "string" && settings.subtitle_format
        ? settings.subtitle_format
        : pick(undefined, "subtitle_format", DEFAULT_STUDIO_OPTIONS.subtitle_format),
    replace_single_newlines: pick(
      typeof settings.replace_single_newlines === "boolean"
        ? settings.replace_single_newlines
        : undefined,
      "replace_single_newlines",
      DEFAULT_STUDIO_OPTIONS.replace_single_newlines,
    ),
    use_spacy_segmentation: pick(
      typeof settings.use_spacy_segmentation === "boolean"
        ? settings.use_spacy_segmentation
        : undefined,
      "use_spacy_segmentation",
      DEFAULT_STUDIO_OPTIONS.use_spacy_segmentation,
    ),
    word_substitutions_enabled: pick(
      typeof settings.word_substitutions_enabled === "boolean"
        ? settings.word_substitutions_enabled
        : undefined,
      "word_substitutions_enabled",
      DEFAULT_STUDIO_OPTIONS.word_substitutions_enabled,
    ),
    save_mode:
      typeof settings.save_mode === "string" && settings.save_mode
        ? settings.save_mode
        : pick(undefined, "save_mode", DEFAULT_STUDIO_OPTIONS.save_mode),
    output_folder:
      typeof settings.output_folder === "string"
        ? settings.output_folder
        : pick(undefined, "output_folder", DEFAULT_STUDIO_OPTIONS.output_folder),
  };
}

/**
 * Count how many per-book override fields currently differ from the user's
 * global saved defaults. Excludes narrator voice, language, and speed because
 * those edit the global settings directly.
 */
export function countBookOverrides(
  options: StudioOptionsState,
  defaults: StudioOptionsState,
  opts?: { hideSaveLocation?: boolean },
): number {
  let count = 0;
  for (const key of PER_BOOK_OVERRIDE_KEYS) {
    if (opts?.hideSaveLocation && (key === "save_mode" || key === "output_folder")) {
      continue;
    }
    if (key === "merge_chapters_at_end" || key === "separate_chapters_format") {
      if (!options.save_chapters_separately) continue;
    }
    if (key === "subtitle_format" && options.subtitle_mode === "Disabled") {
      continue;
    }
    if (key === "output_folder" && options.save_mode !== "choose_output_folder") {
      continue;
    }
    if (!Object.is(options[key], defaults[key])) {
      count += 1;
    }
  }
  return count;
}
