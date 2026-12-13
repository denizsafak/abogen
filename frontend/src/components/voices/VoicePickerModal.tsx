import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type ClonedVoiceRecord, type DesignedVoiceRecord } from "../../api/client";
import type { ApiProviderPreset, ProviderDescriptor } from "../../api/types";
import { STRINGS } from "../../i18n/strings";
import {
  acceptedLicenseKeys,
  requiresLicenseAcceptance,
  type EngineLicenseInfo,
} from "../../lib/engineLicenses";
import { useSettings } from "../../lib/settings";
import { ApiProviderModal } from "../models/ApiProviderModal";
import { Modal } from "../ui";
import { KokoroVoiceMixerModal } from "./KokoroVoiceMixerModal";
import { ProviderSettingsModal } from "./ProviderSettingsModal";
import { EngineLicenseAcceptanceModal } from "./EngineLicenseAcceptanceModal";
import { VoiceCatalog } from "./VoiceCatalog";
import { ModelVoiceClonerModal } from "./ModelVoiceClonerModal";
import { ModelVoiceDesignerModal } from "./ModelVoiceDesignerModal";
import {
  makeVoiceKey,
  type EnrichedVoiceItem,
  type KokoroProfileEntry,
} from "./voiceUtils";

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
}: VoicePickerModalProps) {
  const queryClient = useQueryClient();
  const [mixerOpen, setMixerOpen] = useState(false);
  const [mixerProfileName, setMixerProfileName] = useState<string | null>(null);
  const [clonerProvider, setClonerProvider] = useState<ProviderDescriptor | null>(null);
  const [clonerInitial, setClonerInitial] = useState<ClonedVoiceRecord | null>(null);
  const [designerProvider, setDesignerProvider] = useState<ProviderDescriptor | null>(null);
  const [designerInitial, setDesignerInitial] = useState<DesignedVoiceRecord | null>(null);
  const [settingsProvider, setSettingsProvider] = useState<ProviderDescriptor | null>(null);
  const [apiModalProvider, setApiModalProvider] = useState<ProviderDescriptor | null>(null);
  const [apiModalOpen, setApiModalOpen] = useState(false);
  const [pendingLicense, setPendingLicense] = useState<EngineLicenseInfo | null>(null);
  const [pendingSelection, setPendingSelection] = useState<{
    providerId: string;
    modelId: string;
    voiceId: string;
    displayName: string;
  } | null>(null);

  const { data: profilesData } = useQuery({
    queryKey: ["voice-profiles"],
    // Profile order is object key order; structural sharing would reuse
    // the old object for reorder-only changes and hide the new order.
    structuralSharing: false,
    queryFn: api.getVoiceProfiles,
    enabled: open,
    staleTime: 30_000,
  });

  const { values: settingValues, setValue: setSetting } = useSettings();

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
    typeof settingValues.supertonic_total_steps === "number"
      ? settingValues.supertonic_total_steps
      : 8;
  const speechSpeed =
    typeof settingValues.speed === "number" ? settingValues.speed : 1.0;

  const finishSelect = (selection: {
    providerId: string;
    modelId: string;
    voiceId: string;
    displayName: string;
  }) => {
    onSelect(selection);
    onClose();
  };

  const handleSelect = (voice: EnrichedVoiceItem) => {
    const selection = {
      providerId: voice.providerId,
      modelId: voice.modelId,
      voiceId: voice.id,
      displayName: voice.display_name || voice.id,
    };
    // First use of an engine with use-based license restrictions stops
    // for acceptance; the choice is stored once in the shared settings.
    const info = requiresLicenseAcceptance(
      voice.providerId,
      settingValues.accepted_engine_licenses,
    );
    if (info) {
      setPendingLicense(info);
      setPendingSelection(selection);
      return;
    }
    finishSelect(selection);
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
          speechSpeed={speechSpeed}
          mode="picker"
          onSelectVoice={handleSelect}
          onToggleFavorite={onToggleFavorite}
          onOpenVoiceMixer={(name) => {
            setMixerProfileName(name ?? null);
            setMixerOpen(true);
          }}
          onOpenVoiceCloner={(prov, initialVoice) => {
            setClonerProvider(prov);
            setClonerInitial(initialVoice ?? null);
          }}
          onOpenVoiceDesigner={(prov, initialVoice) => {
            setDesignerProvider(prov);
            setDesignerInitial(initialVoice ?? null);
          }}
          onConfigureProvider={handleConfigureProvider}
        />
      </Modal>

      <EngineLicenseAcceptanceModal
        info={pendingLicense}
        open={pendingLicense !== null}
        onClose={() => {
          setPendingLicense(null);
          setPendingSelection(null);
        }}
        onAccept={() => {
          if (!pendingLicense || !pendingSelection) return;
          const next = [
            ...acceptedLicenseKeys(settingValues.accepted_engine_licenses),
            pendingLicense.acceptanceKey,
          ];
          void setSetting("accepted_engine_licenses", next, { notify: false });
          const selection = pendingSelection;
          setPendingLicense(null);
          setPendingSelection(null);
          finishSelect(selection);
        }}
      />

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
      />

      <ModelVoiceClonerModal
        open={clonerProvider !== null}
        provider={clonerProvider}
        initialVoice={clonerInitial}
        onClose={() => {
          setClonerProvider(null);
          setClonerInitial(null);
        }}
        onSaved={() => {
          void queryClient.invalidateQueries({ queryKey: ["cloned-voices"] });
          void queryClient.invalidateQueries({ queryKey: ["providers"] });
        }}
        onUseVoice={(voiceId, displayName) => {
          if (!clonerProvider) return;
          handleSelect({
            id: voiceId,
            key: makeVoiceKey(clonerProvider.id, voiceId),
            display_name: displayName,
            gender: "neutral",
            language: "en-US",
            language_label: "English (US)",
            providerId: clonerProvider.id,
            providerName: clonerProvider.name,
            providerKind:
              clonerProvider.kind === "openai-compatible" ? "openai-compatible" : "local",
            modelId: clonerProvider.default_model || "",
            accentLabel: "",
            isFavorite: false,
          });
        }}
      />

      <ModelVoiceDesignerModal
        open={designerProvider !== null}
        provider={designerProvider}
        initialVoice={designerInitial}
        onClose={() => {
          setDesignerProvider(null);
          setDesignerInitial(null);
        }}
        onSaved={() => {
          if (designerProvider) {
            void queryClient.invalidateQueries({
              queryKey: ["designed-voices", designerProvider.id],
            });
          }
          void queryClient.invalidateQueries({ queryKey: ["providers"] });
        }}
        onUseVoice={(voiceId, displayName) => {
          if (!designerProvider) return;
          handleSelect({
            id: voiceId,
            key: makeVoiceKey(designerProvider.id, voiceId),
            display_name: displayName,
            gender: "neutral",
            language: "en-US",
            language_label: "English (US)",
            providerId: designerProvider.id,
            providerName: designerProvider.name,
            providerKind:
              designerProvider.kind === "openai-compatible" ? "openai-compatible" : "local",
            modelId: designerProvider.default_model || "",
            accentLabel: "",
            isFavorite: false,
          });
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
