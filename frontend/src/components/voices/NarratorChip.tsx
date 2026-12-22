import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Mic2 } from "lucide-react";
import { api } from "../../api/client";
import { resolveProviderLanguage } from "../../lib/languageSystem";
import { useSettings } from "../../lib/settings";
import { Button } from "../ui";
import { VoicePickerModal } from "./VoicePickerModal";

export interface NarratorChipProps {
  className?: string;
}

/**
 * Single shared narrator voice chip showing the global voice and speech speed,
 * opening the unified VoicePickerModal and writing through useSettings().
 */
export function NarratorChip({ className }: NarratorChipProps) {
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
  const voiceLabel = activeVoice?.display_name || voiceId;

  return (
    <>
      <Button
        size="sm"
        variant="secondary"
        onClick={() => setPickerOpen(true)}
        aria-label={`Change narrator voice, currently ${voiceLabel}`}
        className={className}
      >
        <Mic2 className="h-3.5 w-3.5 text-[var(--c-accent)]" aria-hidden="true" />
        <span className="max-w-40 truncate">{voiceLabel}</span>
        <span className="tabular-nums text-[var(--c-ink-3)]">
          {speed.toFixed(2).replace(/\.?0+$/, "")}x
        </span>
      </Button>

      <VoicePickerModal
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
    </>
  );
}
