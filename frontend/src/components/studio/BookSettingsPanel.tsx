import { useEffect, useMemo, useState } from "react";
import { ChevronRight, Loader2, Play, Square } from "lucide-react";
import type { ProviderDescriptor } from "../../api/types";
import { STRINGS } from "../../i18n/strings";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { FolderPicker } from "../FolderPicker";
import { Input, RestoreDefaultButton, Select, Slider, Switch, cn } from "../ui";
import { LanguageSelect } from "../voices/LanguageSelect";
import {
  GenderIcon,
  LanguageFlagIcon,
  formatLanguageBadgeLabel,
} from "../voices/VoiceIcons";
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

const KNOWN_LANGUAGE_LABELS: Record<string, string> = {
  na: "Auto (Language-Agnostic)",
  "en-US": "English (US)",
  "en-GB": "English (UK)",
  en: "English",
  es: "Spanish",
  fr: "French",
  de: "German",
  it: "Italian",
  "pt-BR": "Portuguese (BR)",
  pt: "Portuguese",
  ja: "Japanese",
  zh: "Chinese",
  hi: "Hindi",
  ko: "Korean",
  ar: "Arabic",
  nl: "Dutch",
  pl: "Polish",
  ru: "Russian",
  sv: "Swedish",
  tr: "Turkish",
  uk: "Ukrainian",
  vi: "Vietnamese",
  id: "Indonesian",
  ms: "Malay",
  th: "Thai",
  cs: "Czech",
  da: "Danish",
  fi: "Finnish",
  el: "Greek",
  he: "Hebrew",
  hu: "Hungarian",
  nb: "Norwegian Bokmal",
  no: "Norwegian",
  ro: "Romanian",
  sk: "Slovak",
  bg: "Bulgarian",
  ca: "Catalan",
  hr: "Croatian",
  lt: "Lithuanian",
  lv: "Latvian",
  sl: "Slovenian",
  sr: "Serbian",
  bn: "Bengali",
  ta: "Tamil",
};

const DEFAULT_LANGUAGE_CODES = [
  "en-US",
  "en-GB",
  "es",
  "fr",
  "de",
  "it",
  "pt-BR",
  "ja",
  "zh",
  "hi",
];

const OUTPUT_FORMATS = [
  { value: "m4b", label: "M4B (Audiobook with Chapters)" },
  { value: "mp3", label: "MP3 (Universal Audio)" },
  { value: "wav", label: "WAV (Lossless)" },
  { value: "flac", label: "FLAC (Compressed Lossless)" },
  { value: "opus", label: "OPUS (Compact)" },
];

const SUBTITLE_MODES = [
  { value: "Sentence", label: "Sentence" },
  { value: "Sentence + Comma", label: "Sentence + Comma" },
  { value: "Sentence + Highlighting", label: "Sentence + Highlighting" },
  { value: "Line", label: "Line" },
  { value: "1 word", label: "1 word" },
  { value: "2 words", label: "2 words" },
  { value: "3 words", label: "3 words" },
  { value: "4 words", label: "4 words" },
  { value: "5 words", label: "5 words" },
  { value: "6 words", label: "6 words" },
  { value: "7 words", label: "7 words" },
  { value: "8 words", label: "8 words" },
  { value: "9 words", label: "9 words" },
  { value: "10 words", label: "10 words" },
  { value: "Disabled", label: "Disabled" },
];

const SUBTITLE_FORMATS = [
  { value: "srt", label: "SRT (SubRip)" },
  { value: "vtt", label: "VTT (WebVTT)" },
  { value: "ass_wide", label: "ASS (Standard Wide)" },
  { value: "ass_narrow", label: "ASS (Compact Narrow)" },
  { value: "ass_centered_wide", label: "ASS (Centered Wide)" },
  { value: "ass_centered_narrow", label: "ASS (Centered Narrow)" },
];

function formatLanguageOption(code: string): string {
  if (KNOWN_LANGUAGE_LABELS[code]) return KNOWN_LANGUAGE_LABELS[code];
  try {
    const names = new Intl.DisplayNames(["en"], { type: "language" });
    const display = names.of(code);
    if (display && display !== code) {
      return `${display} (${code})`;
    }
  } catch {
    // Fallback below
  }
  return code;
}

export interface BookSettingsPanelProps {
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
  // Per-book override of a global default: while this book's value
  // differs from the saved global default, the shared icon-only
  // restore-to-default button sits directly next to the title (the same
  // component the Settings page uses) and resets just this book's field.
  return (
    <div className="flex items-center gap-1.5">
      <span className="text-xs font-medium text-[var(--c-ink-2)]">{label}</span>
      {/* Always mounted (invisible spacer at default) so field/header
          heights stay constant when a value becomes customised. */}
      <RestoreDefaultButton title={label} visible={customized} onRestore={onReset} />
    </div>
  );
}

/**
 * Clean single-column audiobook settings panel placed directly underneath
 * the staged book / text workspace on the New Audiobook page.
 */
export function BookSettingsPanel({
  options,
  defaults,
  providers,
  onChange,
  onResetField,
  onOpenVoicePicker,
}: BookSettingsPanelProps) {
  const { error: toastError } = useToast();
  const {
    playingKey,
    loadingKey,
    error: previewError,
    togglePreview,
    stopPreview,
    clearError,
  } = useVoicePreview();
  const [advancedOpen, setAdvancedOpen] = useState(false);

  useEffect(() => {
    if (previewError) {
      toastError(STRINGS.voices.previewError, { description: previewError });
      clearError();
    }
  }, [previewError, toastError, clearError]);

  const activeProvider = providers.find((p) => p.id === options.tts_provider);
  const activeVoice = activeProvider?.voices?.find(
    (v) => v.id === options.voice || v.display_name === options.voice,
  );
  const isProfileVoice =
    options.voice.startsWith("profile:") || options.voice.startsWith("speaker:");
  const voiceLabel = isProfileVoice
    ? options.voice.replace(/^(?:profile|speaker):/, "")
    : activeVoice?.display_name || options.voice || "af_heart";
  const providerLabel = activeProvider
    ? formatProviderName(activeProvider)
    : options.tts_provider;
  const activeVoiceLangCode = activeVoice?.language || options.language || "en-US";
  const activeVoiceLangLabel = isProfileVoice
    ? "Custom Mix"
    : formatLanguageBadgeLabel(
        activeVoiceLangCode,
        activeVoice?.language_label || formatLanguageOption(activeVoiceLangCode),
      );

  const languageOptions = useMemo(() => {
    const seen = new Set<string>();
    const list: { code: string; label: string }[] = [];

    if (
      activeProvider?.supported_languages &&
      activeProvider.supported_languages.length > 0
    ) {
      for (const item of activeProvider.supported_languages) {
        if (!item?.code || seen.has(item.code)) continue;
        seen.add(item.code);
        list.push({
          code: item.code,
          label: item.label || formatLanguageOption(item.code),
        });
      }
    } else {
      const rawCodes =
        activeProvider?.voices?.flatMap((v) => v.languages ?? []) ??
        DEFAULT_LANGUAGE_CODES;
      for (const code of rawCodes) {
        if (!code || seen.has(code)) continue;
        seen.add(code);
        list.push({ code, label: formatLanguageOption(code) });
      }
    }

    if (options.language && !seen.has(options.language)) {
      list.unshift({
        code: options.language,
        label: formatLanguageOption(options.language),
      });
    }
    return list;
  }, [activeProvider, options.language]);

  const previewKey = `${options.tts_provider}:${options.voice}`;
  const isPreviewLoading = loadingKey === previewKey;
  const isPreviewPlaying = playingKey === previewKey;

  const handleTogglePreview = async () => {
    if (isPreviewPlaying || isPreviewLoading) {
      stopPreview();
      return;
    }
    await togglePreview(previewKey, {
      text: "Hello, this is a sample of my narrator voice.",
      voice: options.voice,
      language: options.language,
      speed: options.speed,
      tts_provider: options.tts_provider,
      tts_model: options.tts_model,
      supertonic_total_steps: options.supertonic_total_steps,
    });
  };

  return (
    <section className="space-y-6 border-t border-[var(--c-border)] pt-6">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-[var(--c-ink)]">
            Audiobook Creation Settings
          </h2>
          <p className="text-xs text-[var(--c-ink-3)]">
            Customize how this book is narrated and saved.
          </p>
        </div>
        <span className="text-xs text-[var(--c-ink-3)]">
          Defaults from Settings
        </span>
      </div>

      {/* Primary settings grid: cohesive controls on unified surface */}
      <div className="grid grid-cols-1 gap-x-6 gap-y-5 sm:grid-cols-2">
        {/* Narrator Voice */}
        <div className="space-y-1.5 sm:col-span-2">
          <FieldHeader
            label="Narrator Voice"
            customized={
              isOptionCustomized(options.voice, defaults.voice) ||
              isOptionCustomized(options.tts_provider, defaults.tts_provider)
            }
            onReset={() => {
              onResetField("tts_provider");
              onResetField("tts_model");
              onResetField("voice");
            }}
          />
          {/* Voice panel: the whole container opens the voice picker; the
              circular preview button inside it stops propagation so
              playing a sample never opens the picker. */}
          <div
            role="button"
            tabIndex={0}
            aria-label={`Change narrator voice, current voice ${voiceLabel}`}
            title="Change narrator voice"
            onClick={onOpenVoicePicker}
            onKeyDown={(e) => {
              if (e.target !== e.currentTarget) return;
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onOpenVoicePicker();
              }
            }}
            className="group flex cursor-pointer items-center gap-3 rounded-lg border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/55 px-3 py-2.5 transition-colors hover:border-[var(--c-ink-3)] ds-focus"
          >
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                void handleTogglePreview();
              }}
              aria-label={isPreviewPlaying ? "Stop sample" : "Play sample"}
              title={isPreviewPlaying ? "Stop sample" : "Preview voice"}
              className={cn(
                "flex h-8 w-8 shrink-0 items-center justify-center rounded-full transition-colors cursor-pointer ds-focus",
                isPreviewPlaying
                  ? "bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                  : "bg-[var(--c-primary)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary-hover)]",
              )}
            >
              {isPreviewLoading ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : isPreviewPlaying ? (
                <Square className="h-3 w-3 fill-current" />
              ) : (
                <Play className="h-3.5 w-3.5 ml-0.5 fill-current" />
              )}
            </button>

            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <span className="truncate text-[13.5px] font-medium text-[var(--c-ink)]">
                  {voiceLabel}
                </span>
                {isProfileVoice ? (
                  <GenderIcon gender="Mixed" className="h-3.5 w-3.5" />
                ) : activeVoice?.gender ? (
                  <GenderIcon gender={activeVoice.gender} className="h-3.5 w-3.5" />
                ) : null}
              </div>
              <div className="mt-0.5 flex items-center gap-1.5 truncate text-xs text-[var(--c-ink-3)]">
                <span>{providerLabel}</span>
                <span aria-hidden="true">·</span>
                <LanguageFlagIcon
                  code={activeVoiceLangCode}
                  label={activeVoiceLangLabel}
                />
                <span className="truncate">{activeVoiceLangLabel}</span>
              </div>
            </div>
            <span className="inline-flex shrink-0 items-center gap-0.5 pr-1.5 text-xs font-medium text-[var(--c-ink-3)] transition-colors group-hover:text-[var(--c-accent)]">
              Change
              <ChevronRight className="h-3.5 w-3.5" />
            </span>
          </div>
        </div>

        {/* Language */}
        <div className="space-y-1.5">
          <FieldHeader
            label="Language"
            customized={isOptionCustomized(options.language, defaults.language)}
            onReset={() => onResetField("language")}
          />
          <LanguageSelect
            value={options.language}
            onChange={(val) => onChange("language", val)}
            options={languageOptions}
            ariaLabel="Language"
          />
        </div>

        {(activeProvider?.models?.length ?? 0) > 1 && (
          <div className="space-y-1.5">
            <FieldHeader
              label="Voice Model"
              customized={isOptionCustomized(options.tts_model, defaults.tts_model)}
              onReset={() => onResetField("tts_model")}
            />
            <Select
              value={options.tts_model}
              onChange={(e) => onChange("tts_model", e.target.value)}
            >
              {(activeProvider?.models ?? []).map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name || m.id}
                </option>
              ))}
            </Select>
          </div>
        )}

        {options.tts_provider === "supertonic" && (
          <div className="space-y-1.5">
            <div className="flex items-center justify-between gap-2">
              <FieldHeader
                label="Supertonic Quality Steps"
                customized={isOptionCustomized(
                  options.supertonic_total_steps,
                  defaults.supertonic_total_steps,
                )}
                onReset={() => onResetField("supertonic_total_steps")}
              />
              <span className="font-mono text-xs tabular-nums text-[var(--c-ink)]">
                {options.supertonic_total_steps}
              </span>
            </div>
            <Slider
              min={2}
              max={15}
              step={1}
              value={options.supertonic_total_steps}
              onChange={(e) =>
                onChange("supertonic_total_steps", parseInt(e.target.value, 10))
              }
              aria-label="Supertonic Quality Steps"
              className="w-full"
            />
          </div>
        )}

        {/* Speed */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <FieldHeader
              label="Speed"
              customized={isOptionCustomized(options.speed, defaults.speed)}
              onReset={() => onResetField("speed")}
            />
            <span className="font-mono text-xs tabular-nums text-[var(--c-ink)]">
              {options.speed.toFixed(2)}x
            </span>
          </div>
          <div className="pt-1.5">
            <Slider
              min={0.5}
              max={2.0}
              step={0.05}
              value={options.speed}
              onChange={(e) => onChange("speed", Number(e.target.value))}
              className="w-full"
            />
            <div className="mt-1 flex justify-between text-[10px] text-[var(--c-ink-3)]">
              <span>0.5x</span>
              <span>1.0x</span>
              <span>1.5x</span>
              <span>2.0x</span>
            </div>
          </div>
        </div>

        {/* Output voice format */}
        <div className="space-y-1.5">
          <FieldHeader
            label="Output voice format"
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

        {/* Generate subtitles */}
        <div className="space-y-1.5">
          <FieldHeader
            label="Generate subtitles"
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

        {/* Output subtitle format (shown when subtitles enabled) */}
        {options.subtitle_mode !== "Disabled" && (
          <div className="space-y-1.5">
            <FieldHeader
              label="Output subtitle format"
              customized={isOptionCustomized(options.subtitle_format, defaults.subtitle_format)}
              onReset={() => onResetField("subtitle_format")}
            />
            <Select
              value={options.subtitle_format}
              onChange={(e) => onChange("subtitle_format", e.target.value)}
            >
              {SUBTITLE_FORMATS.map((fmt) => (
                <option key={fmt.value} value={fmt.value}>
                  {fmt.label}
                </option>
              ))}
            </Select>
          </div>
        )}

        {/* Save location */}
        <div className="space-y-1.5">
          <FieldHeader
            label="Save location"
            customized={
              isOptionCustomized(options.save_mode, defaults.save_mode) ||
              isOptionCustomized(options.output_folder, defaults.output_folder)
            }
            onReset={() => {
              onResetField("save_mode");
              onResetField("output_folder");
            }}
          />
          <Select
            value={options.save_mode}
            onChange={(e) => onChange("save_mode", e.target.value)}
          >
            <option value="save_next_to_input">Save next to input file</option>
            <option value="save_to_desktop">Save to Desktop</option>
            <option value="choose_output_folder">Choose output folder</option>
            <option value="default_output">Use default save location</option>
          </Select>
          {options.save_mode === "choose_output_folder" && (
            <div className="pt-1">
              <FolderPicker
                value={options.output_folder}
                onChange={(val) => onChange("output_folder", val)}
                placeholder="Select output folder..."
                modalTitle="Choose Output Folder"
              />
            </div>
          )}
        </div>
      </div>

      {/* Collapsible Advanced Options */}
      <div className="border-t border-[var(--c-border)] pt-4">
        <button
          type="button"
          onClick={() => setAdvancedOpen((v) => !v)}
          className="flex w-full items-center justify-between py-1 text-left text-xs font-medium text-[var(--c-ink-2)] hover:text-[var(--c-ink)] cursor-pointer"
        >
          <span>Advanced options</span>
          <ChevronRight
            className={cn(
              "h-4 w-4 transition-transform",
              advancedOpen && "rotate-90",
            )}
          />
        </button>

        {advancedOpen && (
          <div className="mt-4 space-y-5">
            <div className="space-y-3">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                Chapters &amp; Pauses
              </div>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <FieldHeader
                    label="Silence between chapters (sec)"
                    customized={isOptionCustomized(
                      options.silence_between_chapters,
                      defaults.silence_between_chapters,
                    )}
                    onReset={() => onResetField("silence_between_chapters")}
                  />
                  <Input
                    type="number"
                    min={0}
                    max={10}
                    step={0.5}
                    value={options.silence_between_chapters}
                    onChange={(e) =>
                      onChange(
                        "silence_between_chapters",
                        Math.max(0, Math.min(10, Number(e.target.value) || 0)),
                      )
                    }
                  />
                </div>
              </div>
            </div>

            <div className="space-y-1 border-t border-[var(--c-border)] pt-3">
              <div className="pb-1 text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                Text &amp; Subtitles
              </div>
              <div className="divide-y divide-[var(--c-border)]">
                <div className="flex items-center justify-between gap-4 py-2.5">
                  <div>
                    <div className="text-xs font-medium text-[var(--c-ink)]">
                      Replace single line breaks with spaces
                    </div>
                    <div className="text-[11px] text-[var(--c-ink-3)]">
                      Prevents awkward pauses in PDFs or books with hard line wraps.
                    </div>
                  </div>
                  <Switch
                    checked={options.replace_single_newlines}
                    onChange={(v) => onChange("replace_single_newlines", v)}
                    aria-label="Replace single line breaks with spaces"
                  />
                </div>

                <div className="flex items-center justify-between gap-4 py-2.5">
                  <div>
                    <div className="text-xs font-medium text-[var(--c-ink)]">
                      Smart Sentence Detection (spaCy)
                    </div>
                    <div className="text-[11px] text-[var(--c-ink-3)]">
                      Uses spaCy natural language sentence boundaries for smoother subtitles and pacing.
                    </div>
                  </div>
                  <Switch
                    checked={options.use_spacy_segmentation}
                    onChange={(v) => onChange("use_spacy_segmentation", v)}
                    aria-label="Smart Sentence Detection (spaCy)"
                  />
                </div>

                <div className="flex items-center justify-between gap-4 py-2.5">
                  <div>
                    <div className="text-xs font-medium text-[var(--c-ink)]">
                      Apply pronunciation replacements
                    </div>
                    <div className="text-[11px] text-[var(--c-ink-3)]">
                      Use your saved custom word substitutions when reading this book.
                    </div>
                  </div>
                  <Switch
                    checked={options.word_substitutions_enabled}
                    onChange={(v) => onChange("word_substitutions_enabled", v)}
                    aria-label="Apply pronunciation replacements"
                  />
                </div>
              </div>
            </div>

            <div className="space-y-1 border-t border-[var(--c-border)] pt-3">
              <div className="pb-1 text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                Output &amp; Performance
              </div>
              <div className="divide-y divide-[var(--c-border)]">
                <div className="flex items-center justify-between gap-4 py-2.5">
                  <div>
                    <div className="text-xs font-medium text-[var(--c-ink)]">
                      Also create synchronized EPUB 3
                    </div>
                    <div className="text-[11px] text-[var(--c-ink-3)]">
                      Exports a read-along EPUB alongside your audiobook files.
                    </div>
                  </div>
                  <Switch
                    checked={options.generate_epub3}
                    onChange={(v) => onChange("generate_epub3", v)}
                    aria-label="Also create synchronized EPUB 3"
                  />
                </div>

                <div className="flex items-center justify-between gap-4 py-2.5">
                  <div>
                    <div className="text-xs font-medium text-[var(--c-ink)]">
                      Use GPU acceleration
                    </div>
                    <div className="text-[11px] text-[var(--c-ink-3)]">
                      Speeds up speech synthesis when a compatible GPU is available.
                    </div>
                  </div>
                  <Switch
                    checked={options.use_gpu}
                    onChange={(v) => onChange("use_gpu", v)}
                    aria-label="Use GPU acceleration"
                  />
                </div>
              </div>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
