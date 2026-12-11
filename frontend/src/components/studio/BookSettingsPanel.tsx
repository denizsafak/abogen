import { useEffect, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronRight, Loader2, Play, Square } from "lucide-react";
import { api } from "../../api/client";
import type { ProviderDescriptor } from "../../api/types";
import { STRINGS } from "../../i18n/strings";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { SettingsField, SettingsGroupHeading } from "../settings/SettingsField";
import { RestoreDefaultButton, Select, cn } from "../ui";
import { LanguageSelect } from "../voices/LanguageSelect";
import {
  ApiVoiceBadge,
  GenderIcon,
  LanguageFlagIcon,
  formatLanguageBadgeLabel,
} from "../voices/VoiceIcons";
import {
  buildKokoroFormula,
  formatProviderName,
  isApiProvider,
  resolveProfileLanguageInfo,
  type KokoroProfileEntry,
} from "../voices/voiceUtils";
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
 * Per-book audiobook settings on the New page.
 *
 * Every schema-backed setting renders through the shared `SettingsField`
 * in controlled override mode: the same control, title, help text,
 * option list and range as the Settings page (all sourced from the one
 * backend registry), bound to this book's local override value instead
 * of the global store. The restore button returns a field to the
 * current global value. Only the narrator voice, its model, and the
 * provider-derived language list are custom controls, because their
 * options come from the chosen TTS provider rather than the registry.
 * All groups are always visible - nothing collapses.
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
  const { schemaByKey } = useSettings();
  const {
    playingKey,
    loadingKey,
    error: previewError,
    togglePreview,
    stopPreview,
    clearError,
  } = useVoicePreview();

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
  // Custom-mix profiles carry the same fields as in the voice catalog:
  // the formula recipe and the profile's language/count summary.
  const { data: profilesData } = useQuery({
    queryKey: ["voice-profiles"],
    queryFn: api.getVoiceProfiles,
    enabled: isProfileVoice,
    staleTime: 30_000,
  });
  const profileEntry = isProfileVoice
    ? ((profilesData?.profiles ?? {}) as Record<string, KokoroProfileEntry>)[
        voiceLabel
      ]
    : undefined;
  const profileFormula = profileEntry?.voices
    ? buildKokoroFormula(profileEntry.voices)
    : "";
  const profileLangInfo = profileEntry
    ? resolveProfileLanguageInfo(profileEntry.language)
    : null;
  const activeVoiceLangCode = profileLangInfo
    ? profileLangInfo.code
    : activeVoice?.language || options.language || "en-US";
  const activeVoiceLangLabel = profileLangInfo
    ? `${profileLangInfo.label} · ${profileEntry?.voices?.length ?? 0} voices`
    : isProfileVoice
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

  /**
   * One schema-backed field bound to this book's override. `schemaKey`
   * is the registry key (options/range/help come from it); `bookKey` is
   * the local options field, which matches except for `output_folder`
   * (registry: `default_output_folder`). Returns null until the schema
   * has loaded, exactly like the Settings page.
   */
  // Parent values for the shared `visible_when` dependency rules, keyed
  // by registry key (per-book values, since this panel edits overrides).
  // Child settings such as "Create a merged version at the end" show and
  // hide through the same mechanism as the Settings page - no page-local
  // conditional rendering.
  const dependencyValues: Record<string, unknown> = {
    save_mode: options.save_mode,
    subtitle_mode: options.subtitle_mode,
    save_chapters_separately: options.save_chapters_separately,
    word_substitutions_enabled: options.word_substitutions_enabled,
    default_output_folder: options.output_folder,
  };

  const overrideField = (schemaKey: string, bookKey: keyof StudioOptionsState) => {
    const item = schemaByKey.get(schemaKey);
    if (!item) return null;
    return (
      <SettingsField
        key={schemaKey}
        item={item}
        value={options[bookKey]}
        restoreValue={defaults[bookKey]}
        valuesByKey={dependencyValues}
        onValueChange={(next) =>
          onChange(bookKey, next as StudioOptionsState[typeof bookKey])
        }
      />
    );
  };

  return (
    <section className="space-y-6 border-t border-[var(--c-border)] pt-6">
      <div>
        <h2 className="text-sm font-semibold text-[var(--c-ink)]">
          Audiobook Creation Settings
        </h2>
        <p className="max-w-xl text-xs leading-relaxed text-[var(--c-ink-3)]">
          Per-book overrides: changes here apply only to this book. The restore
          button next to a title returns that field to your saved default.
        </p>
      </div>

      {/* Narrator voice (provider-driven options, custom card) */}
      <div className="space-y-1.5">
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
            {/* Same fields as a voice catalog row: name, then Custom Mix
                (profiles) or the mono voice id. */}
            <div className="flex items-center gap-2">
              <span className="truncate text-[13.5px] font-medium text-[var(--c-ink)]">
                {voiceLabel}
              </span>
              {isProfileVoice ? (
                <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap text-[11px] font-medium text-amber-400">
                  <GenderIcon gender="Mixed" className="h-3 w-3" />
                  Custom Mix
                </span>
              ) : (
                <span className="truncate font-mono text-[11px] text-[var(--c-ink-3)]">
                  {activeVoice?.id || options.voice}
                </span>
              )}
            </div>
            <div className="mt-0.5 flex items-center gap-1.5 truncate text-xs text-[var(--c-ink-3)]">
              <span>{providerLabel}</span>
              <span aria-hidden="true">·</span>
              <LanguageFlagIcon
                code={activeVoiceLangCode}
                label={activeVoiceLangLabel}
              />
              <span className="truncate">{activeVoiceLangLabel}</span>
              {!isProfileVoice && activeVoice?.gender && (
                <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap">
                  <GenderIcon gender={activeVoice.gender} className="h-3 w-3" />
                  <span>{activeVoice.gender}</span>
                </span>
              )}
              {isApiProvider(activeProvider) && <ApiVoiceBadge />}
              {isProfileVoice && profileFormula && (
                <span className="min-w-0 truncate font-mono text-[10.5px] opacity-80">
                  {profileFormula}
                </span>
              )}
            </div>
          </div>
          <span className="inline-flex shrink-0 items-center gap-0.5 pr-1.5 text-xs font-medium text-[var(--c-ink-3)] transition-colors group-hover:text-[var(--c-accent)]">
            Change
            <ChevronRight className="h-3.5 w-3.5" />
          </span>
        </div>
      </div>

      {/* Voice & speed: language/model are provider-driven; speed and
          Supertonic steps come from the shared schema fields. */}
      <div>
        <SettingsGroupHeading>Voice &amp; Speed</SettingsGroupHeading>
        <div>
          <div className="space-y-1.5 border-b border-[var(--c-border)] py-4 first:pt-0">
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
            <div className="space-y-1.5 border-b border-[var(--c-border)] py-4">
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

          {overrideField("speed", "speed")}
          {options.tts_provider === "supertonic" &&
            overrideField("supertonic_total_steps", "supertonic_total_steps")}
        </div>
      </div>

      {/* Output files */}
      <div>
        <SettingsGroupHeading>Output Files</SettingsGroupHeading>
        <div>
          {overrideField("output_format", "output_format")}
          {overrideField("save_mode", "save_mode")}
          {overrideField("default_output_folder", "output_folder")}
          {overrideField("save_chapters_separately", "save_chapters_separately")}
          {overrideField("merge_chapters_at_end", "merge_chapters_at_end")}
          {overrideField("separate_chapters_format", "separate_chapters_format")}
          {overrideField("generate_epub3", "generate_epub3")}
        </div>
      </div>

      {/* Subtitles & text */}
      <div>
        <SettingsGroupHeading>Subtitles &amp; Text</SettingsGroupHeading>
        <div>
          {overrideField("subtitle_mode", "subtitle_mode")}
          {overrideField("subtitle_format", "subtitle_format")}
          {overrideField("replace_single_newlines", "replace_single_newlines")}
          {overrideField("use_spacy_segmentation", "use_spacy_segmentation")}
          {overrideField("word_substitutions_enabled", "word_substitutions_enabled")}
        </div>
      </div>

      {/* Chapters & pauses. GPU acceleration is one global setting
          (Settings > System & Performance), so it is not overridable
          per book here. */}
      <div>
        <SettingsGroupHeading>Chapters &amp; Pauses</SettingsGroupHeading>
        <div>
          {overrideField("silence_between_chapters", "silence_between_chapters")}
        </div>
      </div>
    </section>
  );
}
