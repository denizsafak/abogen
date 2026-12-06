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
  const [search, setSearch] = useState("");
  const [sampleText, setSampleText] = useState(
    "Hello! This is a preview of my synthesized audiobook voice."
  );
  const [previewBusy, setPreviewBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Voice Formula Mixer state
  const [profileName, setProfileName] = useState("");
  const [mixEntries, setMixEntries] = useState<{ voice: string; weight: number }[]>([
    { voice: "af_heart", weight: 0.6 },
    { voice: "af_bella", weight: 0.4 },
  ]);

  // Speaker config state
  const [cfgName, setCfgName] = useState("");
  const [cfgLang, setCfgLang] = useState("a");

  const { data: catalog } = useQuery({
    queryKey: ["voice-catalog"],
    queryFn: api.getVoiceCatalog,
    staleTime: 120_000,
  });

  const { data: profilesData } = useQuery({
    queryKey: ["voice-profiles"],
    queryFn: api.getVoiceProfiles,
  });

  const { data: speakerConfigsData } = useQuery({
    queryKey: ["speaker-configs"],
    queryFn: api.getSpeakerConfigs,
  });

  const kokoroVoices = (catalog?.kokoro ?? []).filter((v) =>
    `${v.id} ${v.display_name} ${v.language_label}`
      .toLowerCase()
      .includes(search.trim().toLowerCase())
  );

  const playPreview = async (voiceSpec: string, label: string, lang = "en-US") => {
    setError(null);
    setPreviewBusy(label);
    try {
      const blob = await api.previewVoice({
        text: sampleText,
        voice: voiceSpec,
        language: lang,
        speed: 1.0,
      });
      playWavBlob(blob, label, voiceSpec);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Preview failed");
    } finally {
      setPreviewBusy(null);
    }
  };

  const buildFormulaString = () =>
    mixEntries.map((m) => `${m.voice}*${m.weight.toFixed(2)}`).join("+");

  return (
    <div className="mx-auto max-w-6xl space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Voices &amp; Formula Mixer</h1>
          <p className="text-sm text-[var(--text-muted)]">
            Preview catalog voices, blend custom Kokoro voice formulas, and manage speaker presets.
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
        <div className="rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-2.5 text-sm text-red-500">
          {error}
        </div>
      )}

      <div className="flex flex-wrap gap-1 border-b border-[var(--border)] pb-2">
        {(
          [
            ["catalog", "Voice Catalog"],
            ["mixer", "Voice Mixer & Profiles"],
            ["speakers", "Speaker Presets"],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => setTab(id)}
            className={cn(
              "rounded-lg px-3 py-1.5 text-sm font-medium cursor-pointer",
              tab === id
                ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                : "text-[var(--text-muted)] hover:bg-[var(--surface-elevated)]"
            )}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "catalog" && (
        <div className="space-y-3">
          <Input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter by voice name or language..."
            className="max-w-sm"
          />
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {kokoroVoices.map((v) => (
              <Card key={v.id} className="flex items-center justify-between p-3">
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium">{v.display_name}</div>
                  <div className="text-xs text-[var(--text-muted)]">
                    {v.language_label} · {v.gender} · <span className="font-mono">{v.id}</span>
                  </div>
                </div>
                <Button
                  size="sm"
                  disabled={previewBusy !== null}
                  onClick={() => void playPreview(v.id, v.display_name)}
                >
                  <Play className="h-3.5 w-3.5" />
                  {previewBusy === v.display_name ? "..." : "Preview"}
                </Button>
              </Card>
            ))}
          </div>
        </div>
      )}

      {tab === "mixer" && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card className="p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">Voice Formula Builder</h2>
              <Badge tone="accent">{buildFormulaString() || "Empty"}</Badge>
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
                    {(catalog?.kokoro ?? []).map((v) => (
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
                    className="w-28 accent-[var(--accent)]"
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
                Add Layer
              </Button>
              <Button
                size="sm"
                variant="secondary"
                disabled={previewBusy !== null}
                onClick={() => void playPreview(buildFormulaString(), "Formula Mix")}
              >
                <Mic2 className="h-3.5 w-3.5" />
                Preview Blend
              </Button>
            </div>

            <div className="flex gap-2 border-t border-[var(--border)] pt-3">
              <Input
                value={profileName}
                onChange={(e) => setProfileName(e.target.value)}
                placeholder="New profile name..."
              />
              <Button
                variant="primary"
                disabled={!profileName.trim()}
                onClick={async () => {
                  await api.saveVoiceProfile({
                    name: profileName.trim(),
                    provider: "kokoro",
                    language: "a",
                    voices: mixEntries.map((m) => [m.voice, m.weight]),
                  });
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
              <h2 className="text-sm font-semibold">Saved Voice Profiles</h2>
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
                  <span className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 text-xs font-medium hover:bg-[var(--surface-elevated)]">
                    <Upload className="h-3.5 w-3.5" />
                    Import
                  </span>
                </label>
              </div>
            </div>

            <div className="divide-y divide-[var(--border)] rounded-lg border border-[var(--border)]">
              {Object.entries(profilesData?.profiles ?? {}).length === 0 ? (
                <div className="p-6 text-center text-xs text-[var(--text-muted)]">
                  No saved voice profiles yet.
                </div>
              ) : (
                Object.entries(profilesData?.profiles ?? {}).map(([name]) => (
                  <div key={name} className="flex items-center justify-between p-2.5 text-sm">
                    <span className="font-medium">{name}</span>
                    <div className="flex gap-1">
                      <Button
                        size="sm"
                        onClick={() => void playPreview(`profile:${name}`, name)}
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
              placeholder="Preset name..."
              className="max-w-xs"
            />
            <Input
              value={cfgLang}
              onChange={(e) => setCfgLang(e.target.value)}
              placeholder="Language code (e.g. a)"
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
          <div className="divide-y divide-[var(--border)] rounded-lg border border-[var(--border)]">
            {Object.entries(speakerConfigsData?.configs ?? {}).length === 0 ? (
              <div className="p-6 text-center text-xs text-[var(--text-muted)]">
                No speaker presets saved yet.
              </div>
            ) : (
              Object.entries(speakerConfigsData?.configs ?? {}).map(([name, cfg]) => (
                <div key={name} className="flex items-center justify-between p-3 text-sm">
                  <div>
                    <div className="font-medium">{name}</div>
                    <div className="text-xs text-[var(--text-muted)]">
                      Language: {String(cfg.language ?? "a")}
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
