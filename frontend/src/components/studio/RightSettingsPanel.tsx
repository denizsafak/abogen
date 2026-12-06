import { ChevronRight, Loader2, Mic2, Play, RotateCcw, Square } from "lucide-react";
import type { ProviderDescriptor } from "../../api/types";
import { STRINGS } from "../../i18n/strings";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { FolderPicker } from "../FolderPicker";
import { Select, Switch, cn } from "../ui";
import { formatProviderName } from "../voices/voiceUtils";
import { isOptionCustomized } from "./chapterUtils";

export interface StudioOptionsState {
  tts_provider: string;
  tts_model: string;
  voice: string;
  language: string;
  speed: number;
  supertonic_total_steps: number;
  output_format: string;
  silence_between_chapters: number;
  use_gpu: boolean;
  generate_epub3: boolean;
  subtitle_mode: string;
  subtitle_format: string;
  replace_single_newlines: boolean;
  use_spacy_segmentation: boolean;
  word_substitutions_enabled: boolean;
  save_mode: string;
  output_folder: string;
}

const LANGUAGES = [
  { code: "en-US", label: "English (US)" },
  { code: "en-GB", label: "English (UK)" },
  { code: "es", label: "Spanish" },
  { code: "fr", label: "French" },
  { code: "de", label: "German" },
  { code: "it", label: "Italian" },
  { code: "pt-BR", label: "Portuguese (BR)" },
  { code: "ja", label: "Japanese" },
  { code: "zh", label: "Chinese" },
  { code: "hi", label: "Hindi" },
];

const OUTPUT_FORMATS = [
  { value: "m4b", label: "M4B (Audiobook with Chapters)" },
  { value: "mp3", label: "MP3 (Universal Audio)" },
  { value: "wav", label: "WAV (Lossless)" },
  { value: "flac", label: "FLAC (Compressed Lossless)" },
  { value: "opus", label: "OPUS (Compact)" },
];

const SUBTITLE_MODES = [
  { value: "Sentence", label: "Sentence Sync (Recommended)" },
  { value: "Sentence + Comma", label: "Phrase Sync" },
  { value: "Sentence + Highlighting", label: "Word-by-Word Karaoke" },
  { value: "Line", label: "Line by Line" },
  { value: "Disabled", label: "Off (Audio only)" },
];

export interface RightSettingsPanelProps {
  options: StudioOptionsState;
  defaults: StudioOptionsState;
  providers: ProviderDescriptor[];
  onChange: <K extends keyof StudioOptionsState>(key: K, value: StudioOptionsState[K]) => void;
  onResetField: <K extends keyof StudioOptionsState>(key: K) => void;
  onOpenVoicePicker: () => void;
}

function FieldHeader({
  label,
  customized,
  onReset,
}: {
  label: string;
  customized: boolean;
  onReset: () => void;
}) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-xs font-medium text-[var(--c-ink-2)]">{label}</span>
      {customized && (
        <button
          type="button"
          onClick={onReset}
          className="inline-flex items-center gap-1 rounded-full bg-[var(--c-accent-soft)] px-2 py-0.5 text-[10px] font-medium text-[var(--c-accent)] hover:brightness-110 cursor-pointer"
          title="Reset to saved default"
        >
          <RotateCcw className="h-2.5 w-2.5" />
          {STRINGS.studio.customBadge}
        </button>
      )}
    </div>
  );
}

/**
 * Persistent right-hand Studio settings panel organized into four clear groups
 * with zero hidden advanced toggles and instant custom-override indicators.
 */
export function RightSettingsPanel({
  options,
  defaults,
  providers,
  onChange,
  onResetField,
  onOpenVoicePicker,
}: RightSettingsPanelProps) {
  const { playingKey, loadingKey, togglePreview } = useVoicePreview();

  const providerMeta = providers.find((p) => p.id === options.tts_provider);
  const voiceMeta = providerMeta?.voices.find((v) => v.id === options.voice);
  const voiceLabel = voiceMeta?.display_name || options.voice;
  const providerLabel = providerMeta ? formatProviderName(providerMeta) : options.tts_provider;
  const previewKey = `studio:${options.tts_provider}:${options.voice}`;
  const isPlaying = playingKey === previewKey;
  const isLoading = loadingKey === previewKey;

  const voiceModified =
    isOptionCustomized(options.tts_provider, defaults.tts_provider) ||
    isOptionCustomized(options.voice, defaults.voice);

  return (
    <div className="space-y-4">
      {/* Group 1: Voice & Provider */}
      <section className="rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] p-4 space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
            Voice &amp; Provider
          </h3>
          {voiceModified && (
            <button
              type="button"
              onClick={() => {
                onResetField("tts_provider");
                onResetField("tts_model");
                onResetField("voice");
              }}
              className="inline-flex items-center gap-1 rounded-full bg-[var(--c-accent-soft)] px-2 py-0.5 text-[10px] font-medium text-[var(--c-accent)] cursor-pointer"
            >
              <RotateCcw className="h-2.5 w-2.5" />
              {STRINGS.studio.customBadge}
            </button>
          )}
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onOpenVoicePicker}
            className="flex min-w-0 flex-1 items-center justify-between gap-2 rounded-xl border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/65 px-3 py-2 text-left transition-colors hover:bg-[var(--c-elevated)] cursor-pointer"
          >
            <div className="flex min-w-0 items-center gap-2.5">
              <Mic2 className="h-4 w-4 shrink-0 text-[var(--c-accent)]" />
              <div className="min-w-0">
                <div className="truncate text-[13px] font-medium text-[var(--c-ink)]">
                  {voiceLabel}
                </div>
                <div className="truncate text-[11px] text-[var(--c-ink-3)]">
                  {providerLabel}
                </div>
              </div>
            </div>
            <ChevronRight className="h-4 w-4 shrink-0 text-[var(--c-ink-3)]" />
          </button>

          <button
            type="button"
            onClick={() =>
              void togglePreview(previewKey, {
                text: "Hello! This is how your audiobook narrator sounds.",
                voice: options.voice,
                language: options.language,
                speed: options.speed,
                tts_provider: options.tts_provider,
                tts_model: options.tts_model,
                supertonic_total_steps: options.supertonic_total_steps,
              })
            }
            aria-label="Preview active voice"
            title={isPlaying ? "Stop preview" : "Preview voice"}
            className={cn(
              "flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border transition-colors cursor-pointer",
              isPlaying
                ? "border-transparent bg-[var(--c-accent)] text-white"
                : "border-[var(--c-border-strong)] bg-[var(--c-elevated)]/65 text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
            )}
          >
            {isLoading ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : isPlaying ? (
              <Square className="h-3.5 w-3.5 fill-current" />
            ) : (
              <Play className="h-4 w-4 ml-0.5" />
            )}
          </button>
        </div>

        <div className="space-y-1.5">
          <FieldHeader
            label="Language"
            customized={isOptionCustomized(options.language, defaults.language)}
            onReset={() => onResetField("language")}
          />
          <Select
            value={options.language}
            onChange={(e) => onChange("language", e.target.value)}
          >
            {LANGUAGES.map((l) => (
              <option key={l.code} value={l.code}>
                {l.label}
              </option>
            ))}
          </Select>
        </div>

        {options.tts_provider === "supertonic" && (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-xs">
              <FieldHeader
                label="Quality Steps"
                customized={isOptionCustomized(
                  options.supertonic_total_steps,
                  defaults.supertonic_total_steps
                )}
                onReset={() => onResetField("supertonic_total_steps")}
              />
              <span className="font-mono text-[var(--c-ink)]">
                {options.supertonic_total_steps}
              </span>
            </div>
            <input
              type="range"
              min={2}
              max={15}
              step={1}
              value={options.supertonic_total_steps}
              onChange={(e) => onChange("supertonic_total_steps", Number(e.target.value))}
              className="w-full accent-[var(--c-accent)]"
            />
          </div>
        )}
      </section>

      {/* Group 2: Pacing & Audio */}
      <section className="rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] p-4 space-y-3.5">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
          Pacing &amp; Audio
        </h3>

        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-xs">
            <FieldHeader
              label="Speaking Pace"
              customized={isOptionCustomized(options.speed, defaults.speed)}
              onReset={() => onResetField("speed")}
            />
            <span className="font-mono text-[var(--c-ink)]">{options.speed.toFixed(2)}x</span>
          </div>
          <input
            type="range"
            min={0.5}
            max={2.5}
            step={0.05}
            value={options.speed}
            onChange={(e) => onChange("speed", Number(e.target.value))}
            className="w-full accent-[var(--c-accent)]"
          />
          <div className="flex gap-1">
            {[0.85, 1.0, 1.15, 1.25].map((preset) => (
              <button
                key={preset}
                type="button"
                onClick={() => onChange("speed", preset)}
                className={cn(
                  "flex-1 rounded-lg py-1 font-mono text-[10.5px] transition-colors cursor-pointer",
                  Math.abs(options.speed - preset) < 0.01
                    ? "bg-[var(--c-accent)] text-white"
                    : "bg-[var(--c-elevated)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                )}
              >
                {preset}x
              </button>
            ))}
          </div>
        </div>

        <div className="space-y-1.5">
          <FieldHeader
            label="Audio Format"
            customized={isOptionCustomized(options.output_format, defaults.output_format)}
            onReset={() => onResetField("output_format")}
          />
          <Select
            value={options.output_format}
            onChange={(e) => onChange("output_format", e.target.value)}
          >
            {OUTPUT_FORMATS.map((fmt) => (
              <option key={fmt.value} value={fmt.value}>
                {fmt.label}
              </option>
            ))}
          </Select>
        </div>

        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-xs">
            <FieldHeader
              label="Pause Between Chapters"
              customized={isOptionCustomized(
                options.silence_between_chapters,
                defaults.silence_between_chapters
              )}
              onReset={() => onResetField("silence_between_chapters")}
            />
            <span className="font-mono text-[var(--c-ink)]">
              {options.silence_between_chapters.toFixed(1)}s
            </span>
          </div>
          <input
            type="range"
            min={0}
            max={5}
            step={0.5}
            value={options.silence_between_chapters}
            onChange={(e) => onChange("silence_between_chapters", Number(e.target.value))}
            className="w-full accent-[var(--c-accent)]"
          />
        </div>

        <div className="flex items-center justify-between gap-2 pt-0.5">
          <span className="text-xs text-[var(--c-ink-2)]">GPU acceleration</span>
          <Switch
            checked={options.use_gpu}
            onChange={(v) => onChange("use_gpu", v)}
            label="GPU acceleration"
          />
        </div>

        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-[var(--c-ink-2)]">Export synced EPUB 3</span>
          <Switch
            checked={options.generate_epub3}
            onChange={(v) => onChange("generate_epub3", v)}
            label="Export synced EPUB 3"
          />
        </div>
      </section>

      {/* Group 3: Subtitles & Text Cleanup */}
      <section className="rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] p-4 space-y-3">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
          Subtitles &amp; Text Cleanup
        </h3>

        <div className="space-y-1.5">
          <FieldHeader
            label="Synced Reader Captions"
            customized={isOptionCustomized(options.subtitle_mode, defaults.subtitle_mode)}
            onReset={() => onResetField("subtitle_mode")}
          />
          <Select
            value={options.subtitle_mode}
            onChange={(e) => onChange("subtitle_mode", e.target.value)}
          >
            {SUBTITLE_MODES.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label}
              </option>
            ))}
          </Select>
        </div>

        {options.subtitle_mode !== "Disabled" && (
          <div className="space-y-1.5">
            <FieldHeader
              label="Subtitle File Format"
              customized={isOptionCustomized(options.subtitle_format, defaults.subtitle_format)}
              onReset={() => onResetField("subtitle_format")}
            />
            <Select
              value={options.subtitle_format}
              onChange={(e) => onChange("subtitle_format", e.target.value)}
            >
              <option value="srt">SRT (Standard)</option>
              <option value="vtt">WebVTT</option>
              <option value="ass">ASS (Karaoke)</option>
            </Select>
          </div>
        )}

        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-[var(--c-ink-2)]">Merge single line breaks</span>
          <Switch
            checked={options.replace_single_newlines}
            onChange={(v) => onChange("replace_single_newlines", v)}
            label="Merge single line breaks"
          />
        </div>

        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-[var(--c-ink-2)]">Smart sentence breaks</span>
          <Switch
            checked={options.use_spacy_segmentation}
            onChange={(v) => onChange("use_spacy_segmentation", v)}
            label="Smart sentence breaks"
          />
        </div>

        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-[var(--c-ink-2)]">Apply word substitutions</span>
          <Switch
            checked={options.word_substitutions_enabled}
            onChange={(v) => onChange("word_substitutions_enabled", v)}
            label="Apply word substitutions"
          />
        </div>
      </section>

      {/* Group 4: Output Folder */}
      <section className="rounded-2xl border border-[var(--c-border)] bg-[var(--c-surface)] p-4 space-y-3">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
          Output Folder
        </h3>

        <div className="space-y-1.5">
          <FieldHeader
            label="Where to Save"
            customized={isOptionCustomized(options.save_mode, defaults.save_mode)}
            onReset={() => onResetField("save_mode")}
          />
          <Select
            value={options.save_mode}
            onChange={(e) => onChange("save_mode", e.target.value)}
          >
            <option value="save_next_to_input">Same folder as book</option>
            <option value="save_to_desktop">Desktop folder</option>
            <option value="choose_output_folder">Custom folder...</option>
            <option value="default_output">Abogen default folder</option>
          </Select>
        </div>

        {options.save_mode === "choose_output_folder" && (
          <FolderPicker
            value={options.output_folder}
            onChange={(path) => onChange("output_folder", path)}
            placeholder="Pick output folder..."
          />
        )}
      </section>
    </div>
  );
}
