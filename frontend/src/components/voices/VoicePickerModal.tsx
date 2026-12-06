import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import type { ApiProviderPreset, ProviderDescriptor } from "../../api/types";
import { STRINGS } from "../../i18n/strings";
import { ApiProviderModal } from "../models/ApiProviderModal";
import { Modal } from "../ui";
import { KokoroVoiceMixerModal } from "./KokoroVoiceMixerModal";
import { ProviderSettingsModal } from "./ProviderSettingsModal";
import { VoiceCatalog } from "./VoiceCatalog";
import type { EnrichedVoiceItem, KokoroProfileEntry } from "./voiceUtils";

export interface VoicePickerModalProps {
  open: boolean;
  onClose: () => void;
  providers: ProviderDescriptor[];
  selectedProviderId?: string;
  selectedVoiceId?: string;
  favoriteVoices?: string[];
  disabledVoices?: string[];
  title?: string;
  subtitle?: string;
  onSelect: (selection: {
    providerId: string;
    modelId: string;
    voiceId: string;
    displayName: string;
  }) => void;
  onToggleFavorite?: (voiceKey: string) => void;
  onAddApiProvider?: () => void;
}

/**
 * Modal voice & provider selector powered by the shared VoiceCatalog component.
 * Selecting a voice binds both provider and voice atomically.
 */
export function VoicePickerModal({
  open,
  onClose,
  providers,
  selectedProviderId,
  selectedVoiceId,
  favoriteVoices = [],
  title = STRINGS.voices.selectVoiceTitle,
  subtitle = STRINGS.voices.selectVoiceSubtitle,
  onSelect,
  onToggleFavorite,
  onAddApiProvider,
}: VoicePickerModalProps) {
  const queryClient = useQueryClient();
  const [mixerOpen, setMixerOpen] = useState(false);
  const [mixerProfileName, setMixerProfileName] = useState<string | null>(null);
  const [settingsProvider, setSettingsProvider] = useState<ProviderDescriptor | null>(null);
  const [apiModalProvider, setApiModalProvider] = useState<ProviderDescriptor | null>(null);
  const [apiModalOpen, setApiModalOpen] = useState(false);

  const { data: profilesData } = useQuery({
    queryKey: ["voice-profiles"],
    queryFn: api.getVoiceProfiles,
    enabled: open,
    staleTime: 30_000,
  });

  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: api.getSettings,
    enabled: open,
    staleTime: 30_000,
  });

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    enabled: open,
    staleTime: 60_000,
  });

  const profiles = (profilesData?.profiles ?? {}) as Record<string, KokoroProfileEntry>;
  const kokoroVoices = providers.find((p) => p.id === "kokoro")?.voices ?? [];
  const presets: ApiProviderPreset[] = providersData?.presets ?? [];

  const supertonicSteps =
    typeof settingsData?.settings?.supertonic_total_steps === "number"
      ? settingsData.settings.supertonic_total_steps
      : 8;
  const supertonicSpeed =
    typeof settingsData?.settings?.supertonic_speed === "number"
      ? settingsData.settings.supertonic_speed
      : 1.05;

  const handleSelect = (voice: EnrichedVoiceItem) => {
    onSelect({
      providerId: voice.providerId,
      modelId: voice.modelId,
      voiceId: voice.id,
      displayName: voice.display_name || voice.id,
    });
    onClose();
  };

  const handleConfigureProvider = (provider: ProviderDescriptor) => {
    if (provider.source === "api" || provider.kind === "openai-compatible") {
      setApiModalProvider(provider);
      setApiModalOpen(true);
    } else {
      setSettingsProvider(provider);
    }
  };

  return (
    <>
      <Modal open={open} onClose={onClose} title={title} subtitle={subtitle} maxWidth="max-w-3xl">
        <VoiceCatalog
          providers={providers}
          profiles={profiles}
          selectedProviderId={selectedProviderId}
          selectedVoiceId={selectedVoiceId}
          favoriteVoices={favoriteVoices}
          supertonicSteps={supertonicSteps}
          supertonicSpeed={supertonicSpeed}
          mode="picker"
          onSelectVoice={handleSelect}
          onToggleFavorite={onToggleFavorite}
          onOpenVoiceMixer={(name) => {
            setMixerProfileName(name ?? null);
            setMixerOpen(true);
          }}
          onConfigureProvider={handleConfigureProvider}
          onAddApiProvider={onAddApiProvider}
        />
      </Modal>

      <KokoroVoiceMixerModal
        open={mixerOpen}
        onClose={() => setMixerOpen(false)}
        kokoroVoices={kokoroVoices}
        profiles={profiles}
        initialProfileName={mixerProfileName}
        onUseProfile={(profileName) => {
          onSelect({
            providerId: "kokoro",
            modelId: "kokoro-82m",
            voiceId: `profile:${profileName}`,
            displayName: profileName,
          });
          onClose();
        }}
      />

      <ProviderSettingsModal
        open={settingsProvider !== null}
        provider={settingsProvider}
        onClose={() => setSettingsProvider(null)}
        onOpenVoiceMixer={() => {
          setMixerProfileName(null);
          setMixerOpen(true);
        }}
      />

      <ApiProviderModal
        open={apiModalOpen}
        onClose={() => setApiModalOpen(false)}
        presets={presets}
        editingProvider={apiModalProvider}
        onSaved={() => {
          void queryClient.invalidateQueries({ queryKey: ["providers"] });
        }}
      />
    </>
  );
}
