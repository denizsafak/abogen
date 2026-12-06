import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Download, Mic2, Play, Plus, Trash2, Upload } from "lucide-react";
import { api } from "../api/client";
import { Badge, Button, Card, Input, Select, cn } from "../components/ui";
import { useAudioDock } from "../lib/audio";

type VoicesTab = "catalog" | "mixer" | "speakers";

export function VoicesPage() {
  const queryClient = useQueryClient();
  const { playWavBlob } = useAudioDock();
  const [tab, setTab] = useState<VoicesTab>("catalog");
  const [providerFilter, setProviderFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [sampleText, setSampleText] = useState(
    "Hello! This is a preview of my synthesized audiobook voice."
  );
  const [previewBusy, setPreviewBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Voice Profile Builder state
  const [mixerProvider, setMixerProvider] = useState("kokoro");
  const [profileName, setProfileName] = useState("");
  const [mixEntries, setMixEntries] = useState<{ voice: string; weight: number }[]>([
    { voice: "af_heart", weight: 0.6 },
    { voice: "af_bella", weight: 0.4 },
  ]);
  const [supertonicVoice, setSupertonicVoice] = useState("M1");
  const [supertonicSteps, setSupertonicSteps] = useState(5);
  const [supertonicSpeed, setSupertonicSpeed] = useState(1.0);

  // Speaker config state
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
  const allVoices = providers.flatMap((p) =>
    p.voices.map((v) => ({
      ...v,
      providerId: p.id,
      providerName: p.name,
      defaultModel: p.default_model || "",
    }))
  );
  const filteredVoices = allVoices.filter((v) => {
    if (providerFilter !== "all" && v.providerId !== providerFilter) return false;
    const hay = `${v.id} ${v.display_name} ${v.language_label} ${v.providerName}`.toLowerCase();
    return hay.includes(search.trim().toLowerCase());
  });

  const playPreview = async (
    voiceSpec: string,
    label: string,
    providerId = "kokoro",
    lang = "en-US",
    steps = 5,
    speed = 1.0,
    model = ""
  ) => {
    setError(null);
    setPreviewBusy(label);
    try {
      const blob = await api.previewVoice({
        text: sampleText,
        voice: voiceSpec,
        language: lang,
        speed,
        tts_provider: providerId,
        tts_model: model,
        supertonic_total_steps: steps,
      });
      playWavBlob(blob, label, `${providerId} · ${voiceSpec}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Preview failed");
    } finally {
      setPreviewBusy(null);
    }
  };

  const buildFormulaString = () =>
    mixEntries.map((m) => `${m.voice}*${m.weight.toFixed(2)}`).join("+");

  const kokoroVoices = providers.find((p) => p.id === "kokoro")?.voices ?? [];
  const supertonicVoices = providers.find((p) => p.id === "supertonic")?.voices ?? [];

  return (
    <div className="mx-auto max-w-6xl space-y-5 animate-fade-up">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Voices &amp; Profiles</h1>
          <p className="text-sm text-[var(--c-ink-2)]">
            Audition voices across all local engines and connected APIs, blend formulas, and save cast presets.
          </p>
        </div>
        <Input
          value={sampleText}
          onChange={(e) => setSampleText(e.target.value)}
          placeholder="Sample preview sentence..."
          className="max-w-md"
        />
      </div>

      {error && (
        <div className="rounded-2xl border border-red-500/30 bg-red-500/10 px-4 py-2.5 text-xs text-red-500">
          {error}
        </div>
      )}

      <div className="flex flex-wrap gap-1.5">
        {(
          [
            ["catalog", "Voice Catalog"],
            ["mixer", "Profiles & Formula Mixer"],
            ["speakers", "Speaker Cast Presets"],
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
                : "bg-[var(--c-elevated)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
            )}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "catalog" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap gap-1.5">
              <button
                type="button"
                onClick={() => setProviderFilter("all")}
                className={cn(
                  "rounded-full border px-3 py-1 text-xs font-medium cursor-pointer",
                  providerFilter === "all"
                    ? "border-transparent bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                    : "border-[var(--c-border)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                )}
              >
                All Providers ({allVoices.length})
              </button>
              {providers.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => setProviderFilter(p.id)}
                  className={cn(
                    "rounded-full border px-3 py-1 text-xs font-medium cursor-pointer",
                    providerFilter === p.id
                      ? "border-transparent bg-[var(--c-primary)] text-[var(--c-primary-ink)]"
                      : "border-[var(--c-border)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                  )}
                >
                  {p.name} ({p.voices.length})
                </button>
              ))}
            </div>
            <Input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search voices or languages..."
              className="max-w-xs"
            />
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {filteredVoices.map((v) => (
              <Card key={`${v.providerId}:${v.id}`} className="flex items-center justify-between p-3.5">
                <div className="min-w-0 pr-2">
                  <div className="flex items-center gap-1.5">
                    <span className="truncate text-sm font-medium">{v.display_name}</span>
                    <Badge>{v.providerName}</Badge>
                  </div>
                  <div className="text-xs text-[var(--c-ink-2)]">
                    {v.language_label} · {v.gender} · <span className="font-mono">{v.id}</span>
                  </div>
                </div>
                <Button
                  size="sm"
                  disabled={previewBusy !== null}
                  onClick={() =>
                    void playPreview(
                      v.id,
                      `${v.providerId}:${v.id}`,
                      v.providerId,
                      v.language || "en-US",
                      5,
                      1.0,
                      v.defaultModel
                    )
                  }
                >
                  <Play className="h-3.5 w-3.5" />
                  {previewBusy === `${v.providerId}:${v.id}` ? "..." : "Listen"}
                </Button>
              </Card>
            ))}
          </div>
        </div>
      )}

      {tab === "mixer" && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card className="p-4 space-y-4">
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
                    disabled={previewBusy !== null}
                    onClick={() => void playPreview(buildFormulaString(), "Formula Mix", "kokoro")}
                  >
                    <Mic2 className="h-3.5 w-3.5" />
                    Listen to Blend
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
                  disabled={previewBusy !== null}
                  onClick={() =>
                    void playPreview(
                      supertonicVoice,
                      "SuperTonic Profile",
                      "supertonic",
                      "en-US",
                      supertonicSteps,
                      supertonicSpeed
                    )
                  }
                >
                  <Mic2 className="h-3.5 w-3.5" />
                  Listen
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
                }}
              >
                Save Profile
              </Button>
            </div>
          </Card>

          <Card className="p-4 space-y-3">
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
                Object.entries(profilesData?.profiles ?? {}).map(([name, p]) => (
                  <div key={name} className="flex items-center justify-between p-2.5 text-sm">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="truncate font-medium">{name}</span>
                      <Badge>{String(p.provider ?? "kokoro")}</Badge>
                    </div>
                    <div className="flex gap-1">
                      <Button
                        size="sm"
                        onClick={() =>
                          void playPreview(
                            `profile:${name}`,
                            name,
                            String(p.provider ?? "kokoro")
                          )
                        }
                      >
                        <Play className="h-3.5 w-3.5" />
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
                ))
              )}
            </div>
          </Card>
        </div>
      )}

      {tab === "speakers" && (
        <Card className="p-4 space-y-4">
          <div className="flex flex-wrap gap-2">
            <Input
              value={cfgName}
              onChange={(e) => setCfgName(e.target.value)}
              placeholder="Cast preset name..."
              className="max-w-xs"
            />
            <Input
              value={cfgLang}
              onChange={(e) => setCfgLang(e.target.value)}
              placeholder="Language (e.g. en-US)"
              className="w-36"
            />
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
                No speaker presets saved yet.
              </div>
            ) : (
              Object.entries(speakerConfigsData?.configs ?? {}).map(([name, cfg]) => (
                <div key={name} className="flex items-center justify-between p-3 text-sm">
                  <div>
                    <div className="font-medium">{name}</div>
                    <div className="text-xs text-[var(--c-ink-2)]">
                      Language: {String(cfg.language ?? "en-US")} ·{" "}
                      {Object.keys((cfg.speakers as Record<string, unknown>) ?? {}).length} speakers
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
    </div>
  );
}
