import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Copy, Download, Mic, Pencil, Plus, Trash2, Upload } from "lucide-react";
import {
  api,
  type ClonedVoiceRecord,
  type DesignedVoiceRecord,
  type ProviderDescriptor,
} from "../api/client";
import { ApiProviderModal } from "../components/models/ApiProviderModal";
import {
  ActionMenu,
  Badge,
  Button,
  Input,
  PageHeader,
  Textarea,
  UnderlineTabs,
  useDialog,
} from "../components/ui";
import { ListSection, ListSectionRow } from "../components/ui/primitives";
import { KokoroVoiceMixerModal } from "../components/voices/KokoroVoiceMixerModal";
import { LanguageSelect } from "../components/voices/LanguageSelect";
import { ModelVoiceClonerModal } from "../components/voices/ModelVoiceClonerModal";
import { ModelVoiceDesignerModal } from "../components/voices/ModelVoiceDesignerModal";
import { NoPresetVoicesNotice } from "../components/voices/NoPresetVoicesNotice";
import { ProviderSettingsModal } from "../components/voices/ProviderSettingsModal";
import { EngineLicenseAcceptanceModal } from "../components/voices/EngineLicenseAcceptanceModal";
import { VoiceCatalog } from "../components/voices/VoiceCatalog";
import {
  makeVoiceKey,
  providerSupportsCapability,
  type EnrichedVoiceItem,
  type KokoroProfileEntry,
} from "../components/voices/voiceUtils";
import { STRINGS } from "../i18n/strings";
import {
  acceptedLicenseKeys,
  requiresLicenseAcceptance,
  type EngineLicenseInfo,
} from "../lib/engineLicenses";
import { useSettings } from "../lib/settings";
import { useToast } from "../lib/toast";

type VoicesTab = "catalog" | "cast" | "clones";

const DEFAULT_PREVIEW_TEXT =
  "Hello! This is a preview of my audiobook narrator voice.";

const PREVIEW_SAMPLES = [
  "The library was quiet, save for the turning of pages.",
  "Chapter one: a cold wind crossed the harbor before dawn.",
  "She spoke softly, as if the room might be listening.",
];

/**
 * Voices workspace powered by the unified flat VoiceCatalog component,
 * Kokoro Voice Mixer modal, provider gear settings, and speaker cast presets.
 */
export function VoicesPage() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { success, error: toastError } = useToast();
  const { confirm, prompt } = useDialog();

  const [tab, setTab] = useState<VoicesTab>("catalog");
  const [sampleText, setSampleText] = useState(DEFAULT_PREVIEW_TEXT);

  const [apiModalOpen, setApiModalOpen] = useState(false);
  const [editingProvider, setEditingProvider] = useState<ProviderDescriptor | null>(null);
  const [settingsProvider, setSettingsProvider] = useState<ProviderDescriptor | null>(null);
  const [mixerOpen, setMixerOpen] = useState(false);
  const [cloneModalOpen, setCloneModalOpen] = useState(false);
  const [clonerProvider, setClonerProvider] = useState<ProviderDescriptor | null>(null);
  const [clonerInitial, setClonerInitial] = useState<ClonedVoiceRecord | null>(null);
  const [designerProvider, setDesignerProvider] = useState<ProviderDescriptor | null>(null);
  const [designerInitial, setDesignerInitial] = useState<DesignedVoiceRecord | null>(null);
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

  const { data: clonesData } = useQuery({
    queryKey: ["cloned-voices"],
    queryFn: api.getClonedVoices,
  });

  const providers = providersData?.providers ?? [];

  // Local engines appear in Voices once at least one variant is installed.
  // API providers and engines without catalog variants stay visible here.
  const visibleProviders = providers.filter((provider) => {
    if (provider.source === "api" || provider.kind === "openai-compatible") {
      return true;
    }
    const variants = provider.variants ?? [];
    if (variants.length === 0) return true;
    return variants.some((variant) => variant.installed);
  });
  const visibleProviderIds = new Set(visibleProviders.map((provider) => provider.id));
  const localEnginesAwaitingInstall = providers.filter(
    (provider) =>
      provider.source !== "api" &&
      provider.kind !== "openai-compatible" &&
      (provider.variants ?? []).length > 0 &&
      !visibleProviderIds.has(provider.id),
  );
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

  // All cloning-capable engines, ready ones first: a new reference voice needs
  // a model that can run now, and the modal stays fixed to that model.
  const readyCloningProviders = providers.filter((provider) =>
    providerSupportsCapability(provider, "voice_cloning"),
  );
  const declaredCloningProviders = providers.filter(
    (provider) =>
      (provider.capabilities ?? []).includes("voice_cloning") ||
      (provider.all_capabilities ?? []).includes("voice_cloning"),
  );
  const cloningProviders = [
    ...readyCloningProviders,
    ...declaredCloningProviders.filter(
      (provider) =>
        !readyCloningProviders.some((ready) => ready.id === provider.id),
    ),
  ];
  // Start on the active narrator when it can clone; otherwise use the first
  // ready cloning engine before any engine that is only declared capable.
  const cloningProvider =
    cloningProviders.find((provider) => provider.id === defaultProviderId) ??
    readyCloningProviders[0] ??
    cloningProviders[0] ??
    null;

  const openCloner = (
    provider: ProviderDescriptor | null,
    initialVoice: ClonedVoiceRecord | null = null,
  ) => {
    if (!provider) {
      navigate("/models");
      return;
    }
    setClonerProvider(provider);
    setClonerInitial(initialVoice);
    setCloneModalOpen(true);
  };

  const closeCloner = () => {
    setCloneModalOpen(false);
    setClonerInitial(null);
  };

  const openDesigner = (
    provider: ProviderDescriptor | null,
    initialVoice: DesignedVoiceRecord | null = null,
  ) => {
    if (!provider) return;
    setDesignerProvider(provider);
    setDesignerInitial(initialVoice);
  };

  const closeDesigner = () => {
    setDesignerProvider(null);
    setDesignerInitial(null);
  };

  const refreshClones = async () => {
    await queryClient.invalidateQueries({ queryKey: ["cloned-voices"] });
    await queryClient.invalidateQueries({ queryKey: ["providers"] });
  };

  const handleRenameClone = async (clone: ClonedVoiceRecord) => {
    const next = await prompt({
      title: `Rename "${clone.name}"`,
      description: "The reference clip and transcript stay exactly as they are.",
      inputLabel: "Voice name",
      confirmLabel: "Rename",
    });
    const clean = (next ?? "").trim();
    if (!clean || clean === clone.name) return;
    try {
      const res = await api.updateClonedVoice(clone.id, { name: clean });
      await refreshClones();
      success(`Renamed to "${res.voice.name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to rename cloned voice");
    }
  };

  const handleReplaceCloneSample = (clone: ClonedVoiceRecord) => {
    const provider =
      providers.find((item) => item.id === clone.engine_id) ?? cloningProvider;
    openCloner(provider, clone);
  };

  const handleDuplicateClone = async (clone: ClonedVoiceRecord) => {
    try {
      const res = await api.duplicateClonedVoice(clone.id);
      await refreshClones();
      success(`Duplicated "${clone.name}" as "${res.voice.name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to duplicate cloned voice");
    }
  };

  const handleExportClone = (clone: ClonedVoiceRecord) => {
    const link = document.createElement("a");
    link.href = api.clonedVoiceAudioUrl(clone.id);
    link.download = `${clone.id}.wav`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  };

  const handleDeleteClone = async (clone: ClonedVoiceRecord) => {
    const ok = await confirm({
      title: `Delete cloned voice "${clone.name}"?`,
      description:
        "This removes the reference audio clip from local disk. Existing audiobooks are untouched.",
      confirmLabel: "Delete voice",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.deleteClonedVoice(clone.id);
      await refreshClones();
      success(`Removed cloned voice "${clone.name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to delete cloned voice");
    }
  };

  return (
    <div className="mx-auto max-w-4xl space-y-5 animate-fade-up">
      {/* Header + Add API Provider + Sample Sentence */}
      <PageHeader
        title={STRINGS.voices.title}
        subtitle={STRINGS.voices.subtitle}
      />

      {/* Preview sentence editor: shared Textarea, character count, samples. */}
      <div className="space-y-2">
        <div className="flex items-baseline justify-between gap-2">
          <label
            htmlFor="voices-preview-text"
            className="text-[11px] font-medium uppercase tracking-wider text-[var(--c-ink-3)]"
          >
            Preview sentence
          </label>
          <span className="text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
            {sampleText.length}/500
          </span>
        </div>
        <Textarea
          id="voices-preview-text"
          value={sampleText}
          onChange={(e) => setSampleText(e.target.value.slice(0, 500))}
          rows={3}
          maxLength={500}
          placeholder={STRINGS.voices.samplePlaceholder}
          aria-label="Preview sample sentence"
        />
        <div className="flex flex-wrap items-center gap-1.5">
          {PREVIEW_SAMPLES.map((sentence) => (
            <Button
              key={sentence}
              size="sm"
              variant="ghost"
              onClick={() => setSampleText(sentence)}
              className="h-7 text-[11px]"
            >
              {sentence.length > 34 ? `${sentence.slice(0, 34)}...` : sentence}
            </Button>
          ))}
          <Button
            size="sm"
            variant="ghost"
            className="h-7 text-[11px]"
            onClick={() => setSampleText(DEFAULT_PREVIEW_TEXT)}
          >
            Reset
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
          { value: "clones", label: `Cloned Voices (${clonesData?.voices.length ?? 0})` },
        ]}
      />

      {tab === "catalog" && (
        <VoiceCatalog
          providers={visibleProviders}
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
          onOpenVoiceCloner={(prov, initialVoice) => openCloner(prov, initialVoice ?? null)}
          onOpenVoiceDesigner={(prov, initialVoice) => openDesigner(prov, initialVoice ?? null)}
          onDeleteProfile={(name) => void handleDeleteProfile(name)}
          onConfigureProvider={handleConfigureProvider}
        />
      )}

      {tab === "catalog" && localEnginesAwaitingInstall.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--c-border)] px-4 py-3">
          <p className="min-w-0 text-[11.5px] leading-relaxed text-[var(--c-ink-2)]">
            {localEnginesAwaitingInstall.length}{" "}
            {localEnginesAwaitingInstall.length === 1
              ? "local engine is"
              : "local engines are"}{" "}
            not installed. Install a model to see its voices here.
          </p>
          <Button
            size="sm"
            variant="secondary"
            onClick={() => navigate("/models")}
          >
            Manage models
          </Button>
        </div>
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

          <ListSection>
            {(speakerConfigsData?.configs ?? []).map((cfg) => (
              <ListSectionRow key={cfg.name}>
                <div className="min-w-0 space-y-0.5">
                  <div className="text-sm font-medium text-[var(--c-ink)]">{cfg.name}</div>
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
              </ListSectionRow>
            ))}
            {(speakerConfigsData?.configs ?? []).length === 0 && (
              <div className="py-10 text-center text-xs text-[var(--c-ink-3)]">
                No cast presets saved yet.
              </div>
            )}
          </ListSection>
        </div>
      )}

      {tab === "clones" && (
        <ListSection
          description={
            <>
              Local reference voices are stored on this device
              {clonesData?.storage_dir ? ` (${clonesData.storage_dir})` : ""}. They are
              available in cloning-capable engines such as Pocket TTS, Chatterbox,
              Qwen3-TTS, and VoxCPM.
            </>
          }
          action={
            <Button
              size="sm"
              variant="secondary"
              onClick={() => openCloner(cloningProvider)}
            >
              <Mic className="h-3.5 w-3.5" />
              New reference voice
            </Button>
          }
        >
          {(clonesData?.voices ?? []).map((clone) => {
            const engineName = clone.engine_id
              ? providers.find((provider) => provider.id === clone.engine_id)?.name ??
                clone.engine_id
              : null;
            return (
              <ListSectionRow key={clone.id}>
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-[var(--c-ink)]">{clone.name}</span>
                    <Badge className="tabular-nums">{clone.duration_seconds.toFixed(1)}s</Badge>
                    <Badge className="tabular-nums">{clone.sample_rate} Hz</Badge>
                    {engineName && <Badge>Engine: {engineName}</Badge>}
                    {clone.noise_warning ? (
                      <Badge tone="warning">Noisy / quiet warning</Badge>
                    ) : (
                      <Badge tone="success">Clean clip</Badge>
                    )}
                  </div>
                  {clone.transcript && (
                    <p className="text-xs text-[var(--c-ink-2)] line-clamp-2">
                      Transcript: {clone.transcript}
                    </p>
                  )}
                  {clone.noise_warning && (
                    <p className="text-[11px] text-[var(--c-ink-3)]">{clone.noise_warning}</p>
                  )}
                  <div className="text-[11px] font-mono text-[var(--c-ink-3)]">
                    Voice ID: clone:{clone.id}
                  </div>
                </div>
                <ActionMenu
                  ariaLabel={`Actions for "${clone.name}"`}
                  triggerClassName="h-7 w-7 rounded-sm"
                  items={[
                    {
                      id: "rename",
                      label: "Rename",
                      icon: <Pencil className="h-3.5 w-3.5" />,
                      onSelect: () => void handleRenameClone(clone),
                    },
                    {
                      id: "replace",
                      label: "Replace sample",
                      icon: <Upload className="h-3.5 w-3.5" />,
                      onSelect: () => handleReplaceCloneSample(clone),
                    },
                    {
                      id: "duplicate",
                      label: "Duplicate",
                      icon: <Copy className="h-3.5 w-3.5" />,
                      onSelect: () => void handleDuplicateClone(clone),
                    },
                    {
                      id: "export",
                      label: "Export WAV",
                      icon: <Download className="h-3.5 w-3.5" />,
                      onSelect: () => handleExportClone(clone),
                    },
                    {
                      id: "delete",
                      label: "Delete",
                      icon: <Trash2 className="h-3.5 w-3.5" />,
                      destructive: true,
                      onSelect: () => void handleDeleteClone(clone),
                    },
                  ]}
                />
              </ListSectionRow>
            );
          })}
          {(clonesData?.voices ?? []).length === 0 && (
            <div className="space-y-1 px-4 py-8 sm:px-5">
              <p className="text-xs text-[var(--c-ink-3)]">
                No local reference voices saved yet.
              </p>
              <NoPresetVoicesNotice
                engineName={cloningProvider?.name}
                isSetUp={cloningProvider !== null}
                onSetUp={() => navigate("/models")}
                onCloneVoice={() => openCloner(cloningProvider)}
              />
            </div>
          )}
        </ListSection>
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

      <ModelVoiceClonerModal
        open={cloneModalOpen}
        provider={clonerProvider}
        initialVoice={clonerInitial}
        onClose={closeCloner}
        onSaved={() => {
          void queryClient.invalidateQueries({ queryKey: ["cloned-voices"] });
          void queryClient.invalidateQueries({ queryKey: ["providers"] });
        }}
        onUseVoice={(voiceId, displayName) => {
          const prov = clonerProvider ?? cloningProvider;
          if (!prov) return;
          void handleUseAsCurrent({
            id: voiceId,
            key: makeVoiceKey(prov.id, voiceId),
            display_name: displayName,
            gender: "neutral",
            language: "en-US",
            language_label: "English (US)",
            providerId: prov.id,
            providerName: prov.name,
            providerKind: prov.kind === "openai-compatible" ? "openai-compatible" : "local",
            modelId: prov.default_model || "",
            accentLabel: "",
            isFavorite: false,
          });
        }}
      />

      <ModelVoiceDesignerModal
        open={designerProvider !== null}
        provider={designerProvider}
        initialVoice={designerInitial}
        onClose={closeDesigner}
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
          void handleUseAsCurrent({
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
        editingProvider={editingProvider}
        onSaved={() => {
          void queryClient.invalidateQueries({ queryKey: ["providers"] });
          success("API provider updated.");
        }}
      />
    </div>
  );
}
