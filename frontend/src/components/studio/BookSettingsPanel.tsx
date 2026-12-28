import { useEffect, useMemo } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, ChevronRight, Loader2, Play, Square } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { api } from "../../api/client";
import type { ProviderDescriptor } from "../../api/types";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { presentVoicePreviewFailure } from "../../lib/voicePreviewErrors";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { useModelSetup } from "../models/ModelSetupProvider";
import { SettingsField, SettingsGroupHeading } from "../settings/SettingsField";
import { Badge, Card, RestoreDefaultButton, cn, useDialog } from "../ui";
import {
  ApiVoiceBadge,
  CustomMixLabel,
  GenderIcon,
  LanguageFlagIcon,
  formatLanguageBadgeLabel,
} from "../voices/VoiceIcons";
import { confirmCpuFallback, extractGpuFallback } from "../voices/gpuFallback";
import {
  buildKokoroFormula,
  formatLanguageOption,
  formatProviderName,
  isApiProvider,
  providerLanguageOptions,
  type KokoroProfileEntry,
} from "../voices/voiceUtils";
import { isOptionCustomized } from "./chapterUtils";
import { countBookOverrides, type StudioOptionsState } from "./studioOptions";

export type { StudioOptionsState };

export interface BookSettingsPanelProps {
  options: StudioOptionsState;
  defaults: StudioOptionsState;
  providers: ProviderDescriptor[];
  onChange: <K extends keyof StudioOptionsState>(key: K, value: StudioOptionsState[K]) => void;
  onResetField: <K extends keyof StudioOptionsState>(key: K) => void;
  onResetAllOverrides?: () => void;
  onOpenVoicePicker: () => void;
  /** "voice-only" hides output/subtitle/chapter controls while reading live. */
  mode?: "full" | "voice-only";
  /** When true, Save Location is controlled by the staged Library destination picker. */
  hideSaveLocation?: boolean;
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
  // Per-book override of a shared setting: while this book's value differs
  // from your saved global value, the shared icon-only restore button sits
  // next to the title (the same component the Settings page uses) and resets
  // just this book's field.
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
  onResetAllOverrides,
  onOpenVoicePicker,
  mode = "full",
  hideSaveLocation = false,
}: BookSettingsPanelProps) {
  const { error: toastError } = useToast();
  const { confirm } = useDialog();
  const navigate = useNavigate();
  const { openEngineSetup } = useModelSetup();
  const { schemaByKey, categories } = useSettings();
  const categoryTitle = (key: string, fallback: string) => categories[key] ?? fallback;
  const settingLabel = (key: string, fallback: string) =>
    schemaByKey.get(key)?.label ?? fallback;
  const {
    playingKey,
    loadingKey,
    error: previewError,
    structuredError,
    errorId,
    togglePreview,
    stopPreview,
    consumeError,
    retryWithCpuFallback,
  } = useVoicePreview();

  // One failed preview produces at most ONE toast across the app: the first
  // consumer to claim the ticket wins, and the controller clears the error
  // synchronously, so a StrictMode remount or a second mounted panel gets
  // false for the same errorId instead of repeating the toast. The shared
  // presenter maps structured failures to install/repair actions or the one
  // CPU fallback confirmation.
  useEffect(() => {
    if (!previewError && !structuredError) return;
    if (!consumeError(errorId)) return;
    void presentVoicePreviewFailure(previewError, structuredError, {
      toastError,
      openEngineSetup,
      openModels: () => navigate("/models"),
      confirm,
      retryWithCpuFallback,
      extractGpuFallback,
      confirmCpuFallback,
    });
  }, [
    previewError,
    structuredError,
    errorId,
    consumeError,
    toastError,
    navigate,
    openEngineSetup,
    confirm,
    retryWithCpuFallback,
  ]);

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
    // Profile order is object key order; structural sharing would reuse
    // the old object for reorder-only changes and hide the new order.
    structuralSharing: false,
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
  const profileVoiceCount = profileEntry?.voices?.length ?? 0;
  const activeVoiceLangCode = activeVoice?.language || options.language || "en-US";
  const activeVoiceLangLabel = isProfileVoice
    ? profileEntry
      ? `${profileVoiceCount} ${profileVoiceCount === 1 ? "voice" : "voices"}`
      : "Custom Mix"
    : formatLanguageBadgeLabel(
        activeVoiceLangCode,
        activeVoice?.language_label || formatLanguageOption(activeVoiceLangCode),
      );

  const languageOptions = useMemo(
    () =>
      providerLanguageOptions(
        activeProvider,
        options.language,
        schemaByKey.get("language")?.option_labels ?? {},
      ),
    [activeProvider, options.language, schemaByKey],
  );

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
    });
  };

  /**
   * One schema-backed field bound to this book's override. `schemaKey`
   * is the registry key (options/range/help come from it); `bookKey` is
   * the local options field with the same registry key.   * with the same registry key. Returns null until the schema has
   * loaded, exactly like the Settings page.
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
    output_folder: options.output_folder,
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

  const overrideCount =
    mode === "full" ? countBookOverrides(options, defaults, { hideSaveLocation }) : 0;

  return (
    <section className="space-y-6 border-t border-[var(--c-border)] pt-7">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-[var(--c-ink)]">
            {mode === "full" ? "Audiobook Settings" : "Narrator Voice"}
          </h2>
          <p className="mt-0.5 max-w-xl text-xs leading-relaxed text-[var(--c-ink-3)]">
            {mode === "full"
              ? "Voice, language, and speed update everywhere. Choices below apply to this audiobook."
              : "Pick the voice, language, and speed for your audiobooks."}
          </p>
        </div>
        {mode === "full" && overrideCount > 0 && (
          <div className="flex items-center gap-2">
            <Badge tone="accent" className="tabular-nums">
              {overrideCount} custom
            </Badge>
            {onResetAllOverrides && (
              <button
                type="button"
                onClick={onResetAllOverrides}
                className="cursor-pointer rounded-md px-2 py-1 text-xs font-medium text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus"
              >
                Reset
              </button>
            )}
          </div>
        )}
      </div>

      {/* Group 1: Narrator & Speech */}
      <div>
        <SettingsGroupHeading>{categoryTitle("voice", "Narrator & Speech")}</SettingsGroupHeading>
        <Card className="px-5 py-4 space-y-4">
          {/* Narrator voice (provider-driven options, custom card) */}
          <div className="space-y-1.5">
            <FieldHeader
              label={settingLabel("voice", "Voice")}
              customized={
                isOptionCustomized(options.voice, defaults.voice) ||
                isOptionCustomized(options.tts_provider, defaults.tts_provider) ||
                isOptionCustomized(options.tts_model, defaults.tts_model)
              }
              onReset={() => {
                onResetField("tts_provider");
                onResetField("tts_model");
                onResetField("voice");
              }}
            />
            {/* Voice panel: the preview button and the voice-picker button are
                siblings, never nested interactive controls. */}
            <div className="group flex items-center gap-2.5 rounded-lg border border-[var(--c-border)] bg-[var(--c-canvas)]/50 px-3 py-2.5 transition-colors hover:border-[var(--c-border-strong)]">
          <button
            type="button"
            onClick={() => void handleTogglePreview()}
            aria-label={
              isPreviewLoading
                ? "Loading voice sample"
                : isPreviewPlaying
                  ? "Stop sample"
                  : "Play sample"
            }
            aria-busy={isPreviewLoading || undefined}
            title={isPreviewPlaying ? "Stop sample" : "Preview voice"}
            className={cn(
              "group/play flex h-11 w-11 shrink-0 items-center justify-center rounded-full cursor-pointer ds-focus transition-[background-color,color,opacity] duration-[var(--duration-normal)] ease-[var(--ease-out)] motion-reduce:transition-none sm:h-9 sm:w-9",
              isPreviewLoading
                ? "cursor-wait bg-[var(--c-local)] text-[var(--c-primary-ink)] opacity-60"
                : isPreviewPlaying
                  ? "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-local-hover)]"
                  : "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary)] hover:text-[var(--c-primary-ink)]",
            )}
          >
            <span
              className="relative flex h-4 w-4 shrink-0 items-center justify-center"
              aria-hidden="true"
            >
              <Loader2
                className={cn(
                  "absolute h-3.5 w-3.5 animate-spin transition-[opacity,transform] duration-[var(--duration-fast)] ease-[var(--ease-out)] motion-reduce:animate-none motion-reduce:transition-none",
                  isPreviewLoading ? "scale-100 opacity-100" : "scale-75 opacity-0",
                )}
              />
              <Square
                className={cn(
                  "absolute h-3 w-3 fill-current transition-[opacity,transform] duration-[var(--duration-fast)] ease-[var(--ease-out)] motion-reduce:transition-none",
                  isPreviewPlaying && !isPreviewLoading
                    ? "scale-100 opacity-100"
                    : "scale-75 opacity-0",
                )}
              />
              <Check
                className={cn(
                  "absolute h-4 w-4 stroke-[2.5] transition-[opacity,transform] duration-[var(--duration-normal)] ease-[var(--ease-out)] motion-reduce:transition-none",
                  !isPreviewLoading && !isPreviewPlaying
                    ? "scale-100 rotate-0 opacity-100 group-hover/play:-rotate-45 group-hover/play:scale-50 group-hover/play:opacity-0"
                    : "scale-50 opacity-0",
                )}
              />
              <Play
                className={cn(
                  "absolute ml-0.5 h-3.5 w-3.5 fill-current transition-[opacity,transform] duration-[var(--duration-normal)] ease-[var(--ease-out)] motion-reduce:transition-none",
                  !isPreviewLoading && !isPreviewPlaying
                    ? "-rotate-45 scale-50 opacity-0 group-hover/play:rotate-0 group-hover/play:scale-100 group-hover/play:opacity-100"
                    : "scale-50 opacity-0",
                )}
              />
            </span>
          </button>

          <button
            type="button"
            onClick={onOpenVoicePicker}
            aria-label={`Change narrator voice, current voice ${voiceLabel}`}
            title="Change narrator voice"
            className="flex min-h-11 min-w-0 flex-1 cursor-pointer items-center gap-3 rounded-md text-left ds-focus"
          >
            <div className="min-w-0 flex-1">
              {/* Same fields as a voice catalog row: name, then Custom Mix
                  (profiles) or the mono voice id. */}
              <div className="flex items-center gap-2">
                <span className="truncate text-[13.5px] font-medium text-[var(--c-ink)]">
                  {voiceLabel}
                </span>
                {isProfileVoice ? (
                  <CustomMixLabel />
                ) : (
                  <span className="truncate font-mono text-[11px] text-[var(--c-ink-3)]">
                    {activeVoice?.id || options.voice}
                  </span>
                )}
              </div>
              <div className="mt-0.5 flex items-center gap-1.5 truncate text-xs text-[var(--c-ink-3)]">
                <span>{providerLabel}</span>
                <span aria-hidden="true">·</span>
                {!isProfileVoice && (
                  <LanguageFlagIcon
                    code={activeVoiceLangCode}
                    label={activeVoiceLangLabel}
                  />
                )}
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
            <span className="inline-flex shrink-0 items-center gap-0.5 pr-1.5 text-xs font-medium text-[var(--c-ink-3)] transition-colors group-hover:text-[var(--c-accent)] group-focus-within:text-[var(--c-accent)]">
              Change
              <ChevronRight className="h-3.5 w-3.5" />
            </span>
          </button>
        </div>
      </div>

      {/* Voice & speed inside the Narrator & Speech card */}
          <div className="border-t border-[var(--c-border)] pt-4">
            {schemaByKey.get("language") && (
              <SettingsField
                item={schemaByKey.get("language")!}
                languageOptions={languageOptions}
              />
            )}

            {schemaByKey.get("speed") && (
              <SettingsField item={schemaByKey.get("speed")!} />
            )}
          </div>
        </Card>
      </div>

      {/* Always-visible per-book output, chapter, subtitle and text settings */}
      {mode === "full" && (
        <>
          <div>
            <SettingsGroupHeading>{categoryTitle("output", "Output & Chapters")}</SettingsGroupHeading>
            <Card className="px-5 py-4">
              {overrideField("output_format", "output_format")}
              {!hideSaveLocation && overrideField("save_mode", "save_mode")}
              {!hideSaveLocation && overrideField("output_folder", "output_folder")}
              {overrideField("save_chapters_separately", "save_chapters_separately")}
              {overrideField("merge_chapters_at_end", "merge_chapters_at_end")}
              {overrideField("separate_chapters_format", "separate_chapters_format")}
              {overrideField("generate_epub3", "generate_epub3")}
              {overrideField("silence_between_chapters", "silence_between_chapters")}
            </Card>
          </div>

          <div>
            <SettingsGroupHeading>{categoryTitle("subtitles", "Subtitles & Text")}</SettingsGroupHeading>
            <Card className="px-5 py-4">
              {overrideField("subtitle_mode", "subtitle_mode")}
              {overrideField("subtitle_format", "subtitle_format")}
              {overrideField("replace_single_newlines", "replace_single_newlines")}
              {overrideField("use_spacy_segmentation", "use_spacy_segmentation")}
              {overrideField("word_substitutions_enabled", "word_substitutions_enabled")}
            </Card>
          </div>
        </>
      )}
    </section>
  );
}
