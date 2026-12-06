import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { api, type ProviderDescriptor } from "../api/client";
import { ApiProviderModal } from "../components/models/ApiProviderModal";
import { Button, Input, cn } from "../components/ui";
import { KokoroVoiceMixerModal } from "../components/voices/KokoroVoiceMixerModal";
import { LanguageSelect } from "../components/voices/LanguageSelect";
import { ProviderSettingsModal } from "../components/voices/ProviderSettingsModal";
import { VoiceCatalog } from "../components/voices/VoiceCatalog";
import type { EnrichedVoiceItem, KokoroProfileEntry } from "../components/voices/voiceUtils";
import { STRINGS } from "../i18n/strings";
import { useToast } from "../lib/toast";

type VoicesTab = "catalog" | "cast";

const CAST_LANGUAGES = [
  { code: "en-US", label: "English (US)" },
  { code: "en-GB", label: "English (UK)" },
  { code: "es", label: "Spanish" },
  { code: "fr", label: "French" },
  { code: "de", label: "German" },
  { code: "it", label: "Italian" },
  { code: "pt-BR", label: "Portuguese (BR)" },
  { code: "ja", label: "Japanese" },
  { code: "zh", label: "Chinese" },
];

/**
 * Voices workspace powered by the unified flat VoiceCatalog component,
 * Kokoro Voice Mixer modal, provider gear settings, and speaker cast presets.
 */
export function VoicesPage() {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();

  const [tab, setTab] = useState<VoicesTab>("catalog");
  const [sampleText, setSampleText] = useState(
    "Hello! This is a preview of my audiobook narrator voice."
  );

  const [apiModalOpen, setApiModalOpen] = useState(false);
  const [editingProvider, setEditingProvider] = useState<ProviderDescriptor | null>(null);
  const [settingsProvider, setSettingsProvider] = useState<ProviderDescriptor | null>(null);
  const [mixerOpen, setMixerOpen] = useState(false);
  const [mixerProfileName, setMixerProfileName] = useState<string | null>(null);

  // Cast preset state
  const [cfgName, setCfgName] = useState("");
  const [cfgLang, setCfgLang] = useState("en-US");

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
  });

  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: api.getSettings,
    staleTime: 30_000,
  });

  const { data: profilesData } = useQuery({
    queryKey: ["voice-profiles"],
    queryFn: api.getVoiceProfiles,
  });

  const { data: speakerConfigsData } = useQuery({
    queryKey: ["speaker-configs"],
    queryFn: api.getSpeakerConfigs,
  });

  const providers = providersData?.providers ?? [];
  const defaultProviderId = providersData?.default_provider || "kokoro";
  const defaultVoiceId = providersData?.default_voice || "af_heart";
  const favoriteVoices = providersData?.favorite_voices ?? [];
  const presets = providersData?.presets ?? [];
  const profiles = (profilesData?.profiles ?? {}) as Record<string, KokoroProfileEntry>;
  const kokoroVoices = providers.find((p) => p.id === "kokoro")?.voices ?? [];

  const supertonicSteps =
    typeof settingsData?.settings?.supertonic_total_steps === "number"
      ? settingsData.settings.supertonic_total_steps
      : 8;
  const supertonicSpeed =
    typeof settingsData?.settings?.supertonic_speed === "number"
      ? settingsData.settings.supertonic_speed
      : 1.05;

  const handleUseAsCurrent = async (voice: EnrichedVoiceItem) => {
    try {
      await api.setDefaultProvider(voice.providerId, voice.id, voice.modelId || undefined);
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      await queryClient.invalidateQueries({ queryKey: ["settings"] });
      success(`Active narrator set to ${voice.display_name || voice.id} (${voice.providerName}).`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to update default voice");
    }
  };

  const handleToggleFavorite = async (voiceKey: string) => {
    const next = favoriteVoices.includes(voiceKey)
      ? favoriteVoices.filter((k) => k !== voiceKey)
      : [...favoriteVoices, voiceKey];
    await api.patchSettings({ favorite_voices: next });
    await queryClient.invalidateQueries({ queryKey: ["providers"] });
  };

  const handleDeleteProfile = async (profileName: string) => {
    try {
      await api.deleteVoiceProfile(profileName);
      await queryClient.invalidateQueries({ queryKey: ["voice-profiles"] });
      success(`Deleted voice profile "${profileName}".`);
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
      <div className="flex items-center gap-5 border-b border-[var(--c-border)]">
        {(
          [
            ["catalog", STRINGS.voices.tabCatalog],
            ["cast", STRINGS.voices.tabCast],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => setTab(id)}
            className={cn(
              "relative pb-2.5 text-[13px] font-medium transition-colors cursor-pointer",
              tab === id
                ? "text-[var(--c-ink)]"
                : "text-[var(--c-ink-3)] hover:text-[var(--c-ink-2)]"
            )}
          >
            {label}
            {tab === id && (
              <span className="absolute inset-x-0 bottom-0 h-0.5 rounded-full bg-[var(--c-accent)]" />
            )}
          </button>
        ))}
      </div>

      {tab === "catalog" && (
        <VoiceCatalog
          providers={providers}
          profiles={profiles}
          selectedProviderId={defaultProviderId}
          selectedVoiceId={defaultVoiceId}
          favoriteVoices={favoriteVoices}
          sampleText={sampleText}
          supertonicSteps={supertonicSteps}
          supertonicSpeed={supertonicSpeed}
          mode="page"
          onSelectVoice={(v) => void handleUseAsCurrent(v)}
          onToggleFavorite={(k) => void handleToggleFavorite(k)}
          onOpenVoiceMixer={(name) => {
            setMixerProfileName(name ?? null);
            setMixerOpen(true);
          }}
          onDeleteProfile={(name) => void handleDeleteProfile(name)}
          onConfigureProvider={handleConfigureProvider}
          onAddApiProvider={() => {
            setEditingProvider(null);
            setApiModalOpen(true);
          }}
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
              options={CAST_LANGUAGES}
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
            {Object.entries(speakerConfigsData?.configs ?? {}).map(([name, cfg]) => (
              <div key={name} className="flex items-center justify-between gap-3 py-3 text-sm">
                <div>
                  <div className="font-medium text-[var(--c-ink)]">{name}</div>
                  <div className="text-xs text-[var(--c-ink-3)]">
                    Language: {String((cfg as Record<string, unknown>).language ?? "en-US")}
                  </div>
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={async () => {
                    await api.deleteSpeakerConfig(name);
                    await queryClient.invalidateQueries({ queryKey: ["speaker-configs"] });
                    success(`Removed cast preset "${name}".`);
                  }}
                >
                  <Trash2 className="h-3.5 w-3.5 text-red-500" />
                </Button>
              </div>
            ))}
            {Object.keys(speakerConfigsData?.configs ?? {}).length === 0 && (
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
          await api.setDefaultProvider("kokoro", `profile:${profileName}`, "kokoro-82m");
          await queryClient.invalidateQueries({ queryKey: ["providers"] });
          await queryClient.invalidateQueries({ queryKey: ["settings"] });
          success(`Active narrator set to ${profileName} (Kokoro).`);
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
        editingProvider={editingProvider}
        onSaved={() => {
          void queryClient.invalidateQueries({ queryKey: ["providers"] });
          success("API provider updated.");
        }}
      />
    </div>
  );
}
