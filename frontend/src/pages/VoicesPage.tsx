import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { api, type ProviderDescriptor } from "../api/client";
import { ApiProviderModal } from "../components/models/ApiProviderModal";
import { Button, Input, UnderlineTabs, useDialog } from "../components/ui";
import { KokoroVoiceMixerModal } from "../components/voices/KokoroVoiceMixerModal";
import { LanguageSelect } from "../components/voices/LanguageSelect";
import { ProviderSettingsModal } from "../components/voices/ProviderSettingsModal";
import { EngineLicenseAcceptanceModal } from "../components/voices/EngineLicenseAcceptanceModal";
import { VoiceCatalog } from "../components/voices/VoiceCatalog";
import type { EnrichedVoiceItem, KokoroProfileEntry } from "../components/voices/voiceUtils";
import { STRINGS } from "../i18n/strings";
import {
  acceptedLicenseKeys,
  requiresLicenseAcceptance,
  type EngineLicenseInfo,
} from "../lib/engineLicenses";
import { useSettings } from "../lib/settings";
import { useToast } from "../lib/toast";

type VoicesTab = "catalog" | "cast";

/**
 * Voices workspace powered by the unified flat VoiceCatalog component,
 * Kokoro Voice Mixer modal, provider gear settings, and speaker cast presets.
 */
export function VoicesPage() {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const { confirm } = useDialog();

  const [tab, setTab] = useState<VoicesTab>("catalog");
  const [sampleText, setSampleText] = useState(
    "Hello! This is a preview of my audiobook narrator voice."
  );

  const [apiModalOpen, setApiModalOpen] = useState(false);
  const [editingProvider, setEditingProvider] = useState<ProviderDescriptor | null>(null);
  const [settingsProvider, setSettingsProvider] = useState<ProviderDescriptor | null>(null);
  const [mixerOpen, setMixerOpen] = useState(false);
  const [mixerProfileName, setMixerProfileName] = useState<string | null>(null);
  const [pendingLicense, setPendingLicense] = useState<EngineLicenseInfo | null>(null);
  const [pendingVoice, setPendingVoice] = useState<EnrichedVoiceItem | null>(null);

  // Cast preset state
  const [cfgName, setCfgName] = useState("");
  const [cfgLang, setCfgLang] = useState("en-US");

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });

  const {
    values: settingValues,
    setValue: setSetting,
    setValues: setSettings,
    schemaByKey,
  } = useSettings();

  const { data: profilesData } = useQuery({
    queryKey: ["voice-profiles"],
    // Profile order is object key order; structural sharing would reuse
    // the old object for reorder-only changes and hide the new order.
    structuralSharing: false,
    queryFn: api.getVoiceProfiles,
  });

  const { data: speakerConfigsData } = useQuery({
    queryKey: ["speaker-configs"],
    queryFn: api.getSpeakerConfigs,
  });

  const providers = providersData?.providers ?? [];
  // The selected narrator lives in exactly one place: the settings store.
  const defaultProviderId = String(settingValues.tts_provider || "kokoro");
  const defaultVoiceId = String(settingValues.voice || "af_heart");
  const castLanguageOptions = Object.entries(
    schemaByKey.get("language")?.option_labels ?? {},
  ).map(([code, label]) => ({ code, label }));
  const favoriteVoices = providersData?.favorite_voices ?? [];
  const presets = providersData?.presets ?? [];
  const profiles = (profilesData?.profiles ?? {}) as Record<string, KokoroProfileEntry>;
  const kokoroVoices = providers.find((p) => p.id === "kokoro")?.voices ?? [];

  const supertonicSteps =
    typeof settingValues.supertonic_total_steps === "number"
      ? settingValues.supertonic_total_steps
      : 8;
  const speechSpeed =
    typeof settingValues.speed === "number" ? settingValues.speed : 1.0;

  const handleUseAsCurrent = async (voice: EnrichedVoiceItem) => {
    const info = requiresLicenseAcceptance(
      voice.providerId,
      settingValues.accepted_engine_licenses,
    );
    if (info) {
      setPendingLicense(info);
      setPendingVoice(voice);
      return;
    }
    await applyUseAsCurrent(voice);
  };

  const applyUseAsCurrent = async (voice: EnrichedVoiceItem) => {
    // One write to the one stored selection; every page updates at once.
    const ok = await setSettings(
      {
        tts_provider: voice.providerId,
        tts_model: voice.modelId || "",
        voice: voice.id,
      },
      { notify: false },
    );
    if (ok) {
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      success(`Active narrator set to ${voice.display_name || voice.id} (${voice.providerName}).`);
    } else {
      toastError("Failed to update narrator voice");
    }
  };

  const handleToggleFavorite = async (voiceKey: string) => {
    const next = favoriteVoices.includes(voiceKey)
      ? favoriteVoices.filter((k) => k !== voiceKey)
      : [...favoriteVoices, voiceKey];
    // Silent store write: the star toggle itself is the feedback.
    await setSetting("favorite_voices", next, { notify: false });
    await queryClient.invalidateQueries({ queryKey: ["providers"] });
  };

  const handleDeleteProfile = async (profileName: string) => {
    // Same confirmation as the Kokoro Voice Mixer pop-up: deleting a
    // saved custom mix from Voices asks first, with identical copy.
    const ok = await confirm({
      title: `Delete mix "${profileName}"?`,
      description: "The saved mix will be permanently deleted. This cannot be undone.",
      confirmLabel: "Delete mix",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.deleteVoiceProfile(profileName);
      await queryClient.invalidateQueries({ queryKey: ["voice-profiles"] });
      success(`Deleted mix "${profileName}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to delete voice profile");
    }
  };

  const handleConfigureProvider = (provider: ProviderDescriptor) => {
    if (provider.source === "api" || provider.kind === "openai-compatible") {
      setEditingProvider(provider);
      setApiModalOpen(true);
    } else {
      setSettingsProvider(provider);
    }
  };

  return (
    <div className="mx-auto max-w-4xl space-y-5 animate-fade-up">
      {/* Header + Add API Provider + Sample Sentence */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--c-ink)]">
            {STRINGS.voices.title}
          </h1>
          <p className="text-sm text-[var(--c-ink-2)]">{STRINGS.voices.subtitle}</p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Input
            value={sampleText}
            onChange={(e) => setSampleText(e.target.value)}
            placeholder={STRINGS.voices.samplePlaceholder}
            aria-label="Preview sample sentence"
            className="h-9 w-64 max-w-full"
          />
          <Button
            size="sm"
            variant="secondary"
            onClick={() => {
              setEditingProvider(null);
              setApiModalOpen(true);
            }}
          >
            <Plus className="h-3.5 w-3.5" />
            {STRINGS.voices.addApiProvider}
          </Button>
        </div>
      </div>

      {/* Subtle Underline Tabs */}
      <UnderlineTabs
        ariaLabel="Voices"
        value={tab}
        onChange={(v) => setTab(v as VoicesTab)}
        options={[
          { value: "catalog", label: STRINGS.voices.tabCatalog },
          { value: "cast", label: STRINGS.voices.tabCast },
        ]}
      />

      {tab === "catalog" && (
        <VoiceCatalog
          providers={providers}
          profiles={profiles}
          selectedProviderId={providersData ? defaultProviderId : undefined}
          selectedVoiceId={providersData ? defaultVoiceId : undefined}
          favoriteVoices={favoriteVoices}
          sampleText={sampleText}
          supertonicSteps={supertonicSteps}
          speechSpeed={speechSpeed}
          mode="page"
          onSelectVoice={(v) => void handleUseAsCurrent(v)}
          onToggleFavorite={(k) => void handleToggleFavorite(k)}
          onOpenVoiceMixer={(name) => {
            setMixerProfileName(name ?? null);
            setMixerOpen(true);
          }}
          onDeleteProfile={(name) => void handleDeleteProfile(name)}
          onConfigureProvider={handleConfigureProvider}
        />
      )}

      {tab === "cast" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <Input
              value={cfgName}
              onChange={(e) => setCfgName(e.target.value)}
              placeholder="New cast preset name (e.g. Mystery Novel Cast)"
              className="flex-1 min-w-52"
            />
            <LanguageSelect
              value={cfgLang}
              onChange={(val) => setCfgLang(val)}
              options={castLanguageOptions}
              ariaLabel="Cast preset language"
              className="w-48"
            />
            <Button
              variant="primary"
              disabled={!cfgName.trim()}
              onClick={async () => {
                await api.saveSpeakerConfig(cfgName.trim(), {
                  language: cfgLang,
                  speakers: {
                    narrator: { provider: defaultProviderId, voice: defaultVoiceId },
                  },
                });
                setCfgName("");
                await queryClient.invalidateQueries({ queryKey: ["speaker-configs"] });
                success("Cast preset saved.");
              }}
            >
              <Plus className="h-4 w-4" />
              Save Cast Preset
            </Button>
          </div>

          <div className="divide-y divide-[var(--c-border)] border-y border-[var(--c-border)]">
            {(speakerConfigsData?.configs ?? []).map((cfg) => (
              <div key={cfg.name} className="flex items-center justify-between gap-3 py-3 text-sm">
                <div>
                  <div className="font-medium text-[var(--c-ink)]">{cfg.name}</div>
                  <div className="text-xs text-[var(--c-ink-3)]">
                    Language: {String(cfg.language || "en-US")}
                  </div>
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={async () => {
                    await api.deleteSpeakerConfig(cfg.name);
                    await queryClient.invalidateQueries({ queryKey: ["speaker-configs"] });
                    success(`Removed cast preset "${cfg.name}".`);
                  }}
                >
                  <Trash2 className="h-3.5 w-3.5 text-red-500" />
                </Button>
              </div>
            ))}
            {(speakerConfigsData?.configs ?? []).length === 0 && (
              <div className="py-8 text-center text-xs text-[var(--c-ink-3)]">
                No cast presets saved yet.
              </div>
            )}
          </div>
        </div>
      )}

      <KokoroVoiceMixerModal
        open={mixerOpen}
        onClose={() => setMixerOpen(false)}
        kokoroVoices={kokoroVoices}
        profiles={profiles}
        initialProfileName={mixerProfileName}
        sampleText={sampleText}
        onUseProfile={async (profileName) => {
          const ok = await setSettings(
            { tts_provider: "kokoro", tts_model: "kokoro-82m", voice: `profile:${profileName}` },
            { notify: false },
          );
          if (ok) {
            await queryClient.invalidateQueries({ queryKey: ["providers"] });
            success(`Active narrator set to ${profileName} (Kokoro).`);
          }
        }}
      />

      <EngineLicenseAcceptanceModal
        info={pendingLicense}
        open={pendingLicense !== null}
        onClose={() => {
          setPendingLicense(null);
          setPendingVoice(null);
        }}
        onAccept={() => {
          if (!pendingLicense || !pendingVoice) return;
          const next = [
            ...acceptedLicenseKeys(settingValues.accepted_engine_licenses),
            pendingLicense.acceptanceKey,
          ];
          void setSetting("accepted_engine_licenses", next, { notify: false });
          const voice = pendingVoice;
          setPendingLicense(null);
          setPendingVoice(null);
          void applyUseAsCurrent(voice);
        }}
      />

      <ProviderSettingsModal
        open={settingsProvider !== null}
        provider={settingsProvider}
        onClose={() => setSettingsProvider(null)}
      />

      <ApiProviderModal
        open={apiModalOpen}
        onClose={() => setApiModalOpen(false)}
        presets={presets}
        editingProvider={editingProvider}
        onSaved={() => {
          void queryClient.invalidateQueries({ queryKey: ["providers"] });
          success("API provider updated.");
        }}
      />
    </div>
  );
}
