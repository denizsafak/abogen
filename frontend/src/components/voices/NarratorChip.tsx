import { lazy, Suspense, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ChevronsUpDown } from "lucide-react";
import { api } from "../../api/client";
import { resolveProviderLanguage } from "../../lib/languageSystem";
import { useSettings } from "../../lib/settings";
import { Button, cn } from "../ui";
import { GenderIcon, LanguageFlagIcon } from "./VoiceIcons";
import { formatLanguageOption, formatProviderName } from "./voiceUtils";

const LazyVoicePickerModal = lazy(() =>
  import("./VoicePickerModal").then((m) => ({ default: m.VoicePickerModal })),
);

export interface NarratorChipProps {
  className?: string;
  compact?: boolean;
  variant?: "pill" | "sidebar";
}

/**
 * Single shared narrator voice selector showing the active voice's flag (or
 * mix icon), name, provider, and speech speed. Opens the unified
 * VoicePickerModal and writes through useSettings().
 */
export function NarratorChip({
  className,
  compact = false,
  variant = "pill",
}: NarratorChipProps) {
  const { values: settingValues, setValues: setSettings, schemaByKey } = useSettings();
  const [pickerOpen, setPickerOpen] = useState(false);

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });

  const providers = providersData?.providers ?? [];
  const providerId = String(settingValues.tts_provider || "kokoro");
  const voiceId = String(settingValues.voice || "af_heart");
  const speed = Number(settingValues.speed ?? 1.0);
  const activeProvider = providers.find((p) => p.id === providerId);
  const activeVoice = activeProvider?.voices.find((v) => v.id === voiceId);
  const isProfileVoice =
    voiceId.startsWith("profile:") || voiceId.startsWith("speaker:");
  const voiceLabel = (activeVoice?.display_name || voiceId).replace(
    /^(?:profile|speaker):/,
    "",
  );
  const providerLabel = activeProvider
    ? formatProviderName(activeProvider)
    : providerId;
  const voiceLangCode =
    activeVoice?.language || String(settingValues.language || "en-US");
  const voiceLangLabel =
    activeVoice?.language_label || formatLanguageOption(voiceLangCode);
  const speedText = `${speed.toFixed(2).replace(/\.?0+$/, "")}x`;

  const voiceVisual = isProfileVoice ? (
    <GenderIcon gender="Mixed" className="h-3.5 w-3.5" decorative />
  ) : (
    <LanguageFlagIcon code={voiceLangCode} label={voiceLangLabel} decorative />
  );

  return (
    <>
      {compact ? (
        <button
          type="button"
          onClick={() => setPickerOpen(true)}
          title={`Narrator: ${voiceLabel} (${providerLabel} · ${speedText})`}
          aria-label={`Change narrator voice, currently ${voiceLabel} (${speedText})`}
          className={cn(
            "mx-auto flex h-9 w-9 cursor-pointer items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-canvas)] transition-colors hover:border-[var(--c-border-strong)] hover:bg-[var(--c-hover)] ds-focus",
            className,
          )}
        >
          {voiceVisual}
        </button>
      ) : variant === "sidebar" ? (
        <button
          type="button"
          onClick={() => setPickerOpen(true)}
          aria-label={`Change narrator voice, currently ${voiceLabel}`}
          title={`Narrator: ${voiceLabel} (${providerLabel} · ${speedText})`}
          className={cn(
            "group flex w-full cursor-pointer items-center gap-2.5 rounded-md border border-[var(--c-border)] bg-[var(--c-canvas)]/75 px-2.5 py-2 text-left transition-colors hover:border-[var(--c-border-strong)] hover:bg-[var(--c-hover)] ds-focus",
            className,
          )}
        >
          <span
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-sm border border-[var(--c-border)] bg-[var(--c-surface)]"
            aria-hidden="true"
          >
            {voiceVisual}
          </span>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[12.5px] font-semibold leading-tight text-[var(--c-ink)]">
              {voiceLabel}
            </span>
            <span className="mt-0.5 block truncate text-[11px] leading-tight text-[var(--c-ink-3)]">
              {providerLabel}
              <span aria-hidden="true"> · </span>
              <span className="tabular-nums">{speedText}</span>
            </span>
          </span>
          <ChevronsUpDown
            className="h-3.5 w-3.5 shrink-0 text-[var(--c-ink-3)] transition-colors group-hover:text-[var(--c-ink)]"
            aria-hidden="true"
          />
        </button>
      ) : (
        <Button
          size="sm"
          variant="secondary"
          onClick={() => setPickerOpen(true)}
          aria-label={`Change narrator voice, currently ${voiceLabel}`}
          title={`Narrator: ${voiceLabel} (${providerLabel} · ${speedText})`}
          className={cn("justify-between gap-2", className)}
        >
          <span className="flex min-w-0 items-center gap-2">
            {voiceVisual}
            <span className="truncate">{voiceLabel}</span>
          </span>
          <span className="shrink-0 tabular-nums text-[11px] text-[var(--c-ink-3)]">
            {speedText}
          </span>
        </Button>
      )}

      {pickerOpen && (
        <Suspense fallback={null}>
          <LazyVoicePickerModal
            open={pickerOpen}
            onClose={() => setPickerOpen(false)}
            selectedProviderId={providerId}
            selectedVoiceId={voiceId}
            title="Choose Narrator Voice"
            onSelect={({ providerId: nextProv, modelId: nextModel, voiceId: nextVoice }) => {
              const prov = providers.find((p) => p.id === nextProv);
              const nextLang = resolveProviderLanguage(
                prov,
                String(settingValues.language || "en-US"),
                schemaByKey.get("language")?.option_labels ?? {},
              );
              void setSettings(
                {
                  tts_provider: nextProv,
                  tts_model: nextModel,
                  voice: nextVoice,
                  language: nextLang,
                },
                { notifyTitle: "Narrator Voice updated" },
              );
            }}
          />
        </Suspense>
      )}
    </>
  );
}
