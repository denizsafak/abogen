import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Copy,
  Download,
  Loader2,
  Mic2,
  Play,
  Plus,
  Square,
  Trash2,
  Upload,
} from "lucide-react";
import { api, type ProviderDescriptor } from "../api/client";
import { ApiProviderModal } from "../components/models/ApiProviderModal";
import { Badge, Button, Card, Input, Select, cn } from "../components/ui";
import { ProviderVoiceAccordion } from "../components/voices/ProviderVoiceAccordion";
import type { EnrichedVoiceItem } from "../components/voices/voiceUtils";
import { STRINGS } from "../i18n/strings";
import { useVoicePreview } from "../lib/voicePreviewPlayer";

type VoicesTab = "catalog" | "blender" | "cast";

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
 * Voices workspace sharing the collapsible Provider -> Voices layout with inline
 * previews (isolated from the Book Player), "Use as current voice", enable/disable
 * toggles, favorites, Voice Blender, and Cast Presets.
 */
export function VoicesPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { playingKey, loadingKey, togglePreview } = useVoicePreview();

  const [tab, setTab] = useState<VoicesTab>("catalog");
  const [sampleText, setSampleText] = useState(
    "Hello! This is a preview of my audiobook narrator voice."
  );
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [apiModalOpen, setApiModalOpen] = useState(false);
  const [editingProvider, setEditingProvider] = useState<ProviderDescriptor | null>(null);

  // Voice Blender state
  const [mixerProvider, setMixerProvider] = useState("kokoro");
  const [profileName, setProfileName] = useState("");
  const [mixEntries, setMixEntries] = useState<{ voice: string; weight: number }[]>([
    { voice: "af_heart", weight: 0.6 },
    { voice: "af_bella", weight: 0.4 },
  ]);
  const [supertonicVoice, setSupertonicVoice] = useState("M1");
  const [supertonicSteps, setSupertonicSteps] = useState(5);
  const [supertonicSpeed, setSupertonicSpeed] = useState(1.0);

  // Cast preset state
  const [cfgName, setCfgName] = useState("");
  const [cfgLang, setCfgLang] = useState("en-US");

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    staleTime: 60_000,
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
  const disabledVoices = providersData?.disabled_voices ?? [];
  const presets = providersData?.presets ?? [];

  const kokoroVoices = providers.find((p) => p.id === "kokoro")?.voices ?? [];
  const supertonicVoices = providers.find((p) => p.id === "supertonic")?.voices ?? [];

  const buildFormulaString = () =>
    mixEntries.map((m) => `${m.voice}*${m.weight.toFixed(2)}`).join("+");

  const handleUseAsCurrent = async (voice: EnrichedVoiceItem) => {
    setError(null);
    try {
      await api.setDefaultProvider(voice.providerId, voice.id, voice.modelId || undefined);
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      await queryClient.invalidateQueries({ queryKey: ["settings"] });
      setNotice(`Active narrator set to ${voice.display_name || voice.id} (${voice.providerName}).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update default voice");
    }
  };

  const handleToggleFavorite = async (voiceKey: string) => {
    const next = favoriteVoices.includes(voiceKey)
      ? favoriteVoices.filter((k) => k !== voiceKey)
      : [...favoriteVoices, voiceKey];
    await api.patchSettings({ favorite_voices: next });
    await queryClient.invalidateQueries({ queryKey: ["providers"] });
  };

  const handleToggleEnabled = async (voiceKey: string, nextEnabled: boolean) => {
    const next = nextEnabled
      ? disabledVoices.filter((k) => k !== voiceKey)
      : disabledVoices.includes(voiceKey)
        ? disabledVoices
        : [...disabledVoices, voiceKey];
    await api.patchSettings({ disabled_voices: next });
    await queryClient.invalidateQueries({ queryKey: ["providers"] });
  };

  const handleConfigureProvider = (provider: ProviderDescriptor) => {
    if (provider.source === "api") {
      setEditingProvider(provider);
      setApiModalOpen(true);
    } else {
      navigate("/settings?section=providers");
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-5 animate-fade-up">
      {/* Header + Sample Sentence */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--c-ink)]">
            {STRINGS.voices.title}
          </h1>
          <p className="text-sm text-[var(--c-ink-2)]">{STRINGS.voices.subtitle}</p>
        </div>

        <Input
          value={sampleText}
          onChange={(e) => setSampleText(e.target.value)}
          placeholder={STRINGS.voices.samplePlaceholder}
          aria-label="Preview sample sentence"
          className="max-w-md"
        />
      </div>

      {/* Sibling Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="inline-flex rounded-full border border-[var(--c-border)] bg-[var(--c-elevated)]/65 p-0.5">
          {(
            [
              ["catalog", STRINGS.voices.tabCatalog],
              ["blender", STRINGS.voices.tabBlender],
              ["cast", STRINGS.voices.tabCast],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => setTab(id)}
              className={cn(
                "rounded-full px-3.5 py-1.5 text-xs font-medium transition-colors cursor-pointer",
                tab === id
                  ? "bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                  : "text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
              )}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {notice && (
        <div className="rounded-2xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-2.5 text-xs text-emerald-600 dark:text-emerald-400">
          {notice}
        </div>
      )}
      {error && (
        <div className="rounded-2xl border border-red-500/30 bg-red-500/10 px-4 py-2.5 text-xs text-red-500">
          {error}
        </div>
      )}

      {tab === "catalog" && (
        <ProviderVoiceAccordion
          providers={providers}
          selectedProviderId={defaultProviderId}
          selectedVoiceId={defaultVoiceId}
          favoriteVoices={favoriteVoices}
          disabledVoices={disabledVoices}
          sampleText={sampleText}
          mode="catalog"
          onSelectVoice={(v) => void handleUseAsCurrent(v)}
          onToggleFavorite={(k) => void handleToggleFavorite(k)}
          onToggleEnabled={(k, next) => void handleToggleEnabled(k, next)}
          onBlendProvider={() => setTab("blender")}
          onConfigureProvider={handleConfigureProvider}
          onAddApiProvider={() => {
            setEditingProvider(null);
            setApiModalOpen(true);
          }}
        />
      )}

      {tab === "blender" && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card className="p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">Voice Profile Builder</h2>
              <Select
                value={mixerProvider}
                onChange={(e) => setMixerProvider(e.target.value)}
                className="h-8 w-40 text-xs"
              >
                <option value="kokoro">Kokoro Blend</option>
                <option value="supertonic">SuperTonic Profile</option>
              </Select>
            </div>

            {mixerProvider === "kokoro" ? (
              <>
                <div className="flex items-center justify-between text-xs text-[var(--c-ink-2)]">
                  <span>Blend Formula</span>
                  <Badge>{buildFormulaString() || "Empty"}</Badge>
                </div>

                <div className="space-y-2.5">
                  {mixEntries.map((entry, idx) => (
                    <div key={idx} className="flex items-center gap-2">
                      <Select
                        value={entry.voice}
                        onChange={(e) =>
                          setMixEntries((prev) =>
                            prev.map((m, i) => (i === idx ? { ...m, voice: e.target.value } : m))
                          )
                        }
                        className="flex-1"
                      >
                        {kokoroVoices.map((v) => (
                          <option key={v.id} value={v.id}>
                            {v.display_name} ({v.id})
                          </option>
                        ))}
                      </Select>
                      <input
                        type="range"
                        min={0.05}
                        max={1}
                        step={0.05}
                        value={entry.weight}
                        onChange={(e) =>
                          setMixEntries((prev) =>
                            prev.map((m, i) =>
                              i === idx ? { ...m, weight: Number(e.target.value) } : m
                            )
                          )
                        }
                        className="w-28 accent-[var(--c-accent)]"
                      />
                      <span className="w-10 text-right font-mono text-xs">
                        {entry.weight.toFixed(2)}
                      </span>
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={mixEntries.length <= 1}
                        onClick={() =>
                          setMixEntries((prev) => prev.filter((_, i) => i !== idx))
                        }
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  ))}
                </div>

                <div className="flex flex-wrap gap-2">
                  <Button
                    size="sm"
                    onClick={() =>
                      setMixEntries((prev) => [...prev, { voice: "af_heart", weight: 0.5 }])
                    }
                  >
                    <Plus className="h-3.5 w-3.5" />
                    Add Voice Layer
                  </Button>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() =>
                      void togglePreview("blender:kokoro", {
                        text: sampleText,
                        voice: buildFormulaString(),
                        language: "en-US",
                        tts_provider: "kokoro",
                      })
                    }
                  >
                    {loadingKey === "blender:kokoro" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : playingKey === "blender:kokoro" ? (
                      <Square className="h-3.5 w-3.5 fill-current" />
                    ) : (
                      <Mic2 className="h-3.5 w-3.5" />
                    )}
                    {playingKey === "blender:kokoro" ? "Stop Preview" : "Listen to Blend"}
                  </Button>
                </div>
              </>
            ) : (
              <div className="space-y-3">
                <label className="block space-y-1">
                  <span className="text-xs font-medium text-[var(--c-ink-2)]">
                    SuperTonic Speaker
                  </span>
                  <Select
                    value={supertonicVoice}
                    onChange={(e) => setSupertonicVoice(e.target.value)}
                  >
                    {(supertonicVoices.length > 0
                      ? supertonicVoices
                      : [{ id: "M1", display_name: "Male 1" }]
                    ).map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.display_name || v.id} ({v.id})
                      </option>
                    ))}
                  </Select>
                </label>
                <label className="block space-y-1">
                  <div className="flex justify-between text-xs text-[var(--c-ink-2)]">
                    <span>Quality Steps</span>
                    <span className="font-mono">{supertonicSteps}</span>
                  </div>
                  <input
                    type="range"
                    min={2}
                    max={15}
                    step={1}
                    value={supertonicSteps}
                    onChange={(e) => setSupertonicSteps(Number(e.target.value))}
                    className="w-full accent-[var(--c-accent)]"
                  />
                </label>
                <label className="block space-y-1">
                  <div className="flex justify-between text-xs text-[var(--c-ink-2)]">
                    <span>Speed</span>
                    <span className="font-mono">{supertonicSpeed.toFixed(2)}x</span>
                  </div>
                  <input
                    type="range"
                    min={0.7}
                    max={2.0}
                    step={0.05}
                    value={supertonicSpeed}
                    onChange={(e) => setSupertonicSpeed(Number(e.target.value))}
                    className="w-full accent-[var(--c-accent)]"
                  />
                </label>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() =>
                    void togglePreview("blender:supertonic", {
                      text: sampleText,
                      voice: supertonicVoice,
                      language: "en-US",
                      speed: supertonicSpeed,
                      tts_provider: "supertonic",
                      supertonic_total_steps: supertonicSteps,
                    })
                  }
                >
                  {loadingKey === "blender:supertonic" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : playingKey === "blender:supertonic" ? (
                    <Square className="h-3.5 w-3.5 fill-current" />
                  ) : (
                    <Mic2 className="h-3.5 w-3.5" />
                  )}
                  {playingKey === "blender:supertonic" ? "Stop" : "Listen"}
                </Button>
              </div>
            )}

            <div className="flex gap-2 border-t border-[var(--c-border)] pt-3">
              <Input
                value={profileName}
                onChange={(e) => setProfileName(e.target.value)}
                placeholder="Profile name..."
              />
              <Button
                variant="primary"
                disabled={!profileName.trim()}
                onClick={async () => {
                  if (mixerProvider === "supertonic") {
                    await api.saveVoiceProfile({
                      name: profileName.trim(),
                      provider: "supertonic",
                      language: "en-US",
                      voice: supertonicVoice,
                      total_steps: supertonicSteps,
                      speed: supertonicSpeed,
                    });
                  } else {
                    await api.saveVoiceProfile({
                      name: profileName.trim(),
                      provider: "kokoro",
                      language: "a",
                      voices: mixEntries.map((m) => [m.voice, m.weight]),
                    });
                  }
                  setProfileName("");
                  await queryClient.invalidateQueries({ queryKey: ["voice-profiles"] });
                  setNotice("Voice profile saved.");
                }}
              >
                Save Profile
              </Button>
            </div>
          </Card>

          <Card className="p-5 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">Saved Profiles</h2>
              <div className="flex gap-1.5">
                <a href="/api/voices/profiles/export" download>
                  <Button size="sm">
                    <Download className="h-3.5 w-3.5" />
                    Export
                  </Button>
                </a>
                <label className="inline-flex">
                  <input
                    type="file"
                    accept=".json"
                    className="hidden"
                    onChange={async (e) => {
                      const file = e.target.files?.[0];
                      if (!file) return;
                      const data = JSON.parse(await file.text()) as Record<string, unknown>;
                      await api.importVoiceProfiles(data, false);
                      await queryClient.invalidateQueries({ queryKey: ["voice-profiles"] });
                    }}
                  />
                  <span className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 text-xs font-medium hover:bg-[var(--c-elevated)]">
                    <Upload className="h-3.5 w-3.5" />
                    Import
                  </span>
                </label>
              </div>
            </div>

            <div className="divide-y divide-[var(--c-border)] rounded-xl border border-[var(--c-border)]">
              {Object.entries(profilesData?.profiles ?? {}).length === 0 ? (
                <div className="p-6 text-center text-xs text-[var(--c-ink-3)]">
                  No saved voice profiles yet.
                </div>
              ) : (
                Object.entries(profilesData?.profiles ?? {}).map(([name, p]) => {
                  const previewKey = `profile:${name}`;
                  const isPlaying = playingKey === previewKey;
                  const isLoading = loadingKey === previewKey;
                  return (
                    <div key={name} className="flex items-center justify-between p-2.5 text-sm">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="truncate font-medium">{name}</span>
                        <Badge>{String(p.provider ?? "kokoro")}</Badge>
                      </div>
                      <div className="flex gap-1">
                        <Button
                          size="sm"
                          onClick={() =>
                            void togglePreview(previewKey, {
                              text: sampleText,
                              voice: `profile:${name}`,
                              tts_provider: String(p.provider ?? "kokoro"),
                            })
                          }
                        >
                          {isLoading ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : isPlaying ? (
                            <Square className="h-3.5 w-3.5 fill-current" />
                          ) : (
                            <Play className="h-3.5 w-3.5" />
                          )}
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={async () => {
                            await api.duplicateVoiceProfile(name, `${name} Copy`);
                            await queryClient.invalidateQueries({ queryKey: ["voice-profiles"] });
                          }}
                        >
                          <Copy className="h-3.5 w-3.5" />
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={async () => {
                            await api.deleteVoiceProfile(name);
                            await queryClient.invalidateQueries({ queryKey: ["voice-profiles"] });
                          }}
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </Card>
        </div>
      )}

      {tab === "cast" && (
        <Card className="p-5 space-y-4">
          <div className="flex flex-wrap gap-2">
            <Input
              value={cfgName}
              onChange={(e) => setCfgName(e.target.value)}
              placeholder="Cast preset name..."
              className="max-w-xs"
            />
            <Select
              value={cfgLang}
              onChange={(e) => setCfgLang(e.target.value)}
              className="w-44"
            >
              {CAST_LANGUAGES.map((lang) => (
                <option key={lang.code} value={lang.code}>
                  {lang.label}
                </option>
              ))}
            </Select>
            <Button
              variant="primary"
              disabled={!cfgName.trim()}
              onClick={async () => {
                await api.saveSpeakerConfig(cfgName.trim(), {
                  name: cfgName.trim(),
                  language: cfgLang,
                  speakers: {},
                  version: 1,
                });
                setCfgName("");
                await queryClient.invalidateQueries({ queryKey: ["speaker-configs"] });
              }}
            >
              Create Preset
            </Button>
          </div>
          <div className="divide-y divide-[var(--c-border)] rounded-xl border border-[var(--c-border)]">
            {Object.entries(speakerConfigsData?.configs ?? {}).length === 0 ? (
              <div className="p-6 text-center text-xs text-[var(--c-ink-3)]">
                No cast presets saved yet.
              </div>
            ) : (
              Object.entries(speakerConfigsData?.configs ?? {}).map(([name, cfg]) => (
                <div key={name} className="flex items-center justify-between p-3 text-sm">
                  <div>
                    <div className="font-medium">{name}</div>
                    <div className="text-xs text-[var(--c-ink-2)]">
                      Language: {String(cfg.language ?? "en-US")} ·{" "}
                      {Object.keys((cfg.speakers as Record<string, unknown>) ?? {}).length} characters
                    </div>
                  </div>
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={async () => {
                      await api.deleteSpeakerConfig(name);
                      await queryClient.invalidateQueries({ queryKey: ["speaker-configs"] });
                    }}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              ))
            )}
          </div>
        </Card>
      )}

      <ApiProviderModal
        open={apiModalOpen}
        onClose={() => setApiModalOpen(false)}
        presets={presets}
        editingProvider={editingProvider}
        onSaved={() => {
          setNotice("Provider updated.");
        }}
      />
    </div>
  );
}
