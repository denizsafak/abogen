import { useMemo } from "react";
import { Settings } from "lucide-react";
import { useSettings } from "../../lib/settings";
import { SettingsField } from "../settings/SettingsField";
import { Button, IconButton, Modal, ModalFooter } from "../ui";
import { useVoiceCatalogData } from "./useVoiceCatalogData";
import { providerLanguageOptions } from "./voiceUtils";

export function GlobalNarratorSettingsButton({
  onClick,
  compact = false,
  className,
}: {
  onClick: () => void;
  /** Icon-only trigger for compact header rows such as the mixer title bar. */
  compact?: boolean;
  className?: string;
}) {
  if (compact) {
    return (
      <IconButton
        onClick={onClick}
        title="Global narrator settings"
        aria-label="Global narrator settings"
        className={
          className ?? "min-h-11 min-w-11 rounded-sm sm:min-h-0 sm:min-w-0"
        }
      >
        <Settings className="h-4 w-4" aria-hidden="true" />
      </IconButton>
    );
  }
  return (
    <Button
      size="sm"
      variant="secondary"
      onClick={onClick}
      title="Global narrator settings"
      aria-label="Global narrator settings"
      className={className ?? "min-h-11 sm:min-h-0"}
    >
      <Settings className="h-3.5 w-3.5" aria-hidden="true" />
      Global narrator settings
    </Button>
  );
}

/**
 * Shared language and speech-speed dialog used by the Kokoro Voice Mixer,
 * the Voices page header, and the voice picker popup.
 */
export function GlobalNarratorSettingsModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { schemaByKey, values } = useSettings();
  const { allProviders } = useVoiceCatalogData({ enabled: open });
  const providerId = String(values.tts_provider || "kokoro");
  const currentLanguage = String(values.language || "en-US");
  const languageOptions = useMemo(() => {
    const provider = allProviders.find((item) => item.id === providerId);
    return providerLanguageOptions(
      provider,
      currentLanguage,
      schemaByKey.get("language")?.option_labels ?? {},
    );
  }, [allProviders, providerId, currentLanguage, schemaByKey]);
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Global narrator settings"
      subtitle="Shared language and speech speed used across Abogen, the Voices catalog, and previews."
      maxWidth="max-w-lg"
      footer={
        <ModalFooter>
          <Button
            variant="secondary"
            className="min-h-11 sm:min-h-0"
            onClick={onClose}
          >
            Close
          </Button>
        </ModalFooter>
      }
    >
      <div>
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
    </Modal>
  );
}
