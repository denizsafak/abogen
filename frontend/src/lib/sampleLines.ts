/** Shared preview sample lines for the Voices page and Voice Designer. */
export interface SampleLinePreset {
  id: string;
  label: string;
  text: string;
}

export const DEFAULT_SAMPLE_LINE =
  "Hello! This is a preview of my audiobook narrator voice.";

export const SAMPLE_LINE_PRESETS: SampleLinePreset[] = [
  {
    id: "library",
    label: "The library was quiet, save for the turning of pages.",
    text: "The library was quiet, save for the turning of pages.",
  },
  {
    id: "harbor",
    label: "Chapter one: a cold wind crossed the harbor before dawn.",
    text: "Chapter one: a cold wind crossed the harbor before dawn.",
  },
  {
    id: "soft",
    label: "She spoke softly, as if the room might be listening.",
    text: "She spoke softly, as if the room might be listening.",
  },
];
