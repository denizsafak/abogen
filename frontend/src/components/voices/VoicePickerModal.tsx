import type { ProviderDescriptor } from "../../api/types";
import { STRINGS } from "../../i18n/strings";
import { Modal } from "../ui";
import { ProviderVoiceAccordion } from "./ProviderVoiceAccordion";
import type { EnrichedVoiceItem } from "./voiceUtils";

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
  onBlendProvider?: (providerId: string) => void;
  onConfigureProvider?: (provider: ProviderDescriptor) => void;
  onAddApiProvider?: () => void;
}

/**
 * Modal voice & provider selector wrapping ProviderVoiceAccordion.
 * Selecting a voice binds both provider and voice atomically.
 */
export function VoicePickerModal({
  open,
  onClose,
  providers,
  selectedProviderId,
  selectedVoiceId,
  favoriteVoices = [],
  disabledVoices = [],
  title = STRINGS.voices.selectVoiceTitle,
  subtitle = STRINGS.voices.selectVoiceSubtitle,
  onSelect,
  onToggleFavorite,
  onBlendProvider,
  onConfigureProvider,
  onAddApiProvider,
}: VoicePickerModalProps) {
  const handleSelect = (voice: EnrichedVoiceItem) => {
    onSelect({
      providerId: voice.providerId,
      modelId: voice.modelId,
      voiceId: voice.id,
      displayName: voice.display_name || voice.id,
    });
    onClose();
  };

  return (
    <Modal open={open} onClose={onClose} title={title} subtitle={subtitle} maxWidth="max-w-3xl">
      <ProviderVoiceAccordion
        providers={providers}
        selectedProviderId={selectedProviderId}
        selectedVoiceId={selectedVoiceId}
        favoriteVoices={favoriteVoices}
        disabledVoices={disabledVoices}
        mode="picker"
        onSelectVoice={handleSelect}
        onToggleFavorite={onToggleFavorite}
        onBlendProvider={onBlendProvider}
        onConfigureProvider={onConfigureProvider}
        onAddApiProvider={onAddApiProvider}
      />
    </Modal>
  );
}
