import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { type ClonedVoiceRecord, type DesignedVoiceRecord } from "../../api/client";
import type { ProviderDescriptor } from "../../api/types";
import { STRINGS } from "../../i18n/strings";
import {
  acceptedLicenseKeys,
  requiresLicenseAcceptance,
  type EngineLicenseInfo,
} from "../../lib/engineLicenses";
import { invalidateProviders, invalidateVoices } from "../../lib/queryInvalidation";
import { useSettings } from "../../lib/settings";
import { ApiProviderModal } from "../models/ApiProviderModal";
import { Modal } from "../ui";
import {
  GlobalNarratorSettingsButton,
  GlobalNarratorSettingsModal,
} from "./GlobalNarratorSettingsModal";
import { KokoroVoiceMixerModal } from "./KokoroVoiceMixerModal";
import { ProviderSettingsModal } from "./ProviderSettingsModal";
import { EngineLicenseAcceptanceModal } from "./EngineLicenseAcceptanceModal";
import { VoiceCatalog } from "./VoiceCatalog";
import { ModelVoiceClonerModal } from "./ModelVoiceClonerModal";
import { ModelVoiceDesignerModal } from "./ModelVoiceDesignerModal";
import { useVoiceCatalogData } from "./useVoiceCatalogData";
import { buildVoicePayload, type EnrichedVoiceItem } from "./voiceUtils";

export interface VoicePickerModalProps {
  open: boolean;
  onClose: () => void;
  selectedProviderId?: string;
  selectedVoiceId?: string;
  title?: string;
  subtitle?: string;
  onSelect: (selection: {
    providerId: string;
    modelId: string;
    voiceId: string;
    displayName: string;
  }) => void;
}

/**
 * Modal voice & provider selector powered by the shared VoiceCatalog component
 * and the same shared catalog data hook as the Voices page. Selecting a voice
 * binds both provider and voice atomically.
 */
export function VoicePickerModal({
  open,
  onClose,
  selectedProviderId,
  selectedVoiceId,
  title = STRINGS.voices.selectVoiceTitle,
  subtitle = STRINGS.voices.selectVoiceSubtitle,
  onSelect,
}: VoicePickerModalProps) {
  const queryClient = useQueryClient();
  const [mixerOpen, setMixerOpen] = useState(false);
  const [mixerProfileName, setMixerProfileName] = useState<string | null>(null);
  const [clonerProvider, setClonerProvider] = useState<ProviderDescriptor | null>(null);
  const [clonerInitial, setClonerInitial] = useState<ClonedVoiceRecord | null>(null);
  const [designerProvider, setDesignerProvider] = useState<ProviderDescriptor | null>(null);
  const [designerInitial, setDesignerInitial] = useState<DesignedVoiceRecord | null>(null);
  const [settingsProvider, setSettingsProvider] = useState<ProviderDescriptor | null>(null);
  const [narratorSettingsOpen, setNarratorSettingsOpen] = useState(false);
  const [apiModalProvider, setApiModalProvider] = useState<ProviderDescriptor | null>(null);
  const [apiModalOpen, setApiModalOpen] = useState(false);
  const [pendingLicense, setPendingLicense] = useState<EngineLicenseInfo | null>(null);
  const [pendingSelection, setPendingSelection] = useState<{
    providerId: string;
    modelId: string;
    voiceId: string;
    displayName: string;
  } | null>(null);

  const { values: settingValues, setValue: setSetting } = useSettings();
  const {
    providers,
    profiles,
    favoriteVoices,
    presets,
    kokoroVoices,
    providersLoading,
    providersError,
    profilesLoading,
    profilesError,
    refetchAll,
    toggleFavorite,
  } = useVoiceCatalogData({ enabled: open });

  useEffect(() => {
    if (open) return;
    setMixerOpen(false);
    setMixerProfileName(null);
    setClonerProvider(null);
    setClonerInitial(null);
    setDesignerProvider(null);
    setDesignerInitial(null);
    setSettingsProvider(null);
    setNarratorSettingsOpen(false);
    setApiModalOpen(false);
    setApiModalProvider(null);
    setPendingLicense(null);
    setPendingSelection(null);
  }, [open]);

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
      <Modal
        open={open}
        onClose={onClose}
        title={title}
        subtitle={subtitle}
        maxWidth="max-w-3xl"
        headerActions={
          <>
            {/* Global narrator settings */}
            <GlobalNarratorSettingsButton
              onClick={() => setNarratorSettingsOpen(true)}
            />
          </>
        }
      >
        <VoiceCatalog
          providers={providers}
          loading={providersLoading}
          error={providersError}
          onRetry={() => refetchAll()}
          profiles={profiles}
          profilesLoading={profilesLoading}
          profilesError={profilesError}
          onRetryProfiles={() => refetchAll()}
          selectedProviderId={selectedProviderId}
          selectedVoiceId={selectedVoiceId}
          favoriteVoices={favoriteVoices}
          supertonicSteps={supertonicSteps}
          speechSpeed={speechSpeed}
          mode="picker"
          onSelectVoice={handleSelect}
          onToggleFavorite={(key) => {
            void toggleFavorite(key);
          }}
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
        open={open && pendingLicense !== null}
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
        open={open && mixerOpen}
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
        open={open && settingsProvider !== null}
        provider={settingsProvider}
        onClose={() => setSettingsProvider(null)}
      />

      <GlobalNarratorSettingsModal
        open={open && narratorSettingsOpen}
        onClose={() => setNarratorSettingsOpen(false)}
      />

      <ModelVoiceClonerModal
        open={open && clonerProvider !== null}
        provider={clonerProvider}
        initialVoice={clonerInitial}
        onClose={() => {
          setClonerProvider(null);
          setClonerInitial(null);
        }}
        onSaved={() => {
          void invalidateVoices(queryClient);
        }}
        onUseVoice={(voiceId, displayName) => {
          if (!clonerProvider) return;
          handleSelect(buildVoicePayload(clonerProvider, voiceId, displayName));
        }}
      />

      <ModelVoiceDesignerModal
        open={open && designerProvider !== null}
        provider={designerProvider}
        initialVoice={designerInitial}
        onClose={() => {
          setDesignerProvider(null);
          setDesignerInitial(null);
        }}
        onSaved={() => {
          void invalidateVoices(queryClient);
        }}
        onUseVoice={(voiceId, displayName) => {
          if (!designerProvider) return;
          handleSelect(buildVoicePayload(designerProvider, voiceId, displayName));
        }}
      />

      <ApiProviderModal
        open={open && apiModalOpen}
        onClose={() => setApiModalOpen(false)}
        presets={presets}
        editingProvider={apiModalProvider}
        onSaved={() => {
          void invalidateProviders(queryClient);
        }}
      />
    </>
  );
}
