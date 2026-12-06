import { useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Copy,
  Download,
  Loader2,
  Play,
  Plus,
  Search,
  Square,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { api } from "../../api/client";
import type { VoiceCatalogItem } from "../../api/types";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { Button, Input, Modal, cn } from "../ui";
import { LanguageSelect } from "./LanguageSelect";
import { buildKokoroFormula, type KokoroProfileEntry } from "./voiceUtils";

const KOKORO_LANGUAGES = [
  { code: "a", label: "American English" },
  { code: "b", label: "British English" },
  { code: "e", label: "Spanish" },
  { code: "f", label: "French" },
  { code: "h", label: "Hindi" },
  { code: "i", label: "Italian" },
  { code: "j", label: "Japanese" },
  { code: "p", label: "Portuguese (BR)" },
  { code: "z", label: "Mandarin Chinese" },
];

const ISO_TO_KOKORO_LETTER: Record<string, string> = {
  "en-us": "a",
  "en-gb": "b",
  es: "e",
  fr: "f",
  hi: "h",
  it: "i",
  ja: "j",
  "pt-br": "p",
  zh: "z",
};

function normalizeKokoroLangCode(raw?: string): string {
  const cleaned = (raw || "a").trim().toLowerCase();
  if (KOKORO_LANGUAGES.some((l) => l.code === cleaned)) return cleaned;
  return ISO_TO_KOKORO_LETTER[cleaned] ?? "a";
}

export interface KokoroVoiceMixerModalProps {
  open: boolean;
  onClose: () => void;
  kokoroVoices: VoiceCatalogItem[];
  profiles: Record<string, KokoroProfileEntry>;
  initialProfileName?: string | null;
  sampleText?: string;
  onUseProfile?: (profileName: string) => void;
}

/**
 * Kokoro Voice Mixer modeled after legacy PyQt's VoiceFormulaDialog:
 * left saved-profiles list with dirty tracking and right weighted voice mixer
 * with live normalized percentage chips and inline auditioning.
 */
export function KokoroVoiceMixerModal({
  open,
  onClose,
  kokoroVoices,
  profiles,
  initialProfileName,
  sampleText = "Hello! This is a preview of my custom Kokoro voice mix.",
  onUseProfile,
}: KokoroVoiceMixerModalProps) {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const { playingKey, loadingKey, togglePreview } = useVoicePreview();
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const kokoroProfiles = useMemo(() => {
    const entries: Record<string, KokoroProfileEntry> = {};
    for (const [name, entry] of Object.entries(profiles)) {
      if ((entry.provider || "kokoro").toLowerCase() === "kokoro") {
        entries[name] = entry;
      }
    }
    return entries;
  }, [profiles]);

  const profileNames = useMemo(() => Object.keys(kokoroProfiles).sort(), [kokoroProfiles]);

  const [selectedName, setSelectedName] = useState<string | null>(null);
  const [draftName, setDraftName] = useState("");
  const [language, setLanguage] = useState("a");
  const [weights, setWeights] = useState<Record<string, number>>({});
  const [voiceFilter, setVoiceFilter] = useState("");
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);

  const loadFromProfile = (name: string | null) => {
    if (!name || !kokoroProfiles[name]) {
      setSelectedName(null);
      setDraftName("");
      setLanguage("a");
      setWeights({ af_heart: 0.6, af_bella: 0.4 });
      setDirty(false);
      return;
    }
    const entry = kokoroProfiles[name];
    const nextWeights: Record<string, number> = {};
    for (const [vid, w] of entry.voices ?? []) {
      if (vid && Number(w) > 0) nextWeights[vid] = Number(w);
    }
    setSelectedName(name);
    setDraftName(name);
    setLanguage(normalizeKokoroLangCode(entry.language));
    setWeights(nextWeights);
    setDirty(false);
  };

  useEffect(() => {
    if (!open) return;
    if (initialProfileName && kokoroProfiles[initialProfileName]) {
      loadFromProfile(initialProfileName);
    } else if (profileNames.length > 0 && !selectedName) {
      loadFromProfile(profileNames[0]);
    } else if (profileNames.length === 0) {
      loadFromProfile(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialProfileName]);

  const activePairs = useMemo<[string, number][]>(
    () =>
      Object.entries(weights)
        .filter(([, w]) => w > 0)
        .sort((a, b) => b[1] - a[1]),
    [weights]
  );

  const totalWeight = useMemo(
    () => activePairs.reduce((acc, [, w]) => acc + w, 0),
    [activePairs]
  );

  const formula = useMemo(() => buildKokoroFormula(activePairs), [activePairs]);

  const voiceMap = useMemo(() => {
    const map = new Map<string, VoiceCatalogItem>();
    for (const v of kokoroVoices) map.set(v.id, v);
    return map;
  }, [kokoroVoices]);

  const filteredVoices = useMemo(() => {
    const q = voiceFilter.trim().toLowerCase();
    const list = q
      ? kokoroVoices.filter((v) =>
          [v.display_name, v.id, v.language_label, v.gender]
            .join(" ")
            .toLowerCase()
            .includes(q)
        )
      : kokoroVoices;
    return [...list].sort((a, b) => {
      const aActive = (weights[a.id] ?? 0) > 0 ? 0 : 1;
      const bActive = (weights[b.id] ?? 0) > 0 ? 0 : 1;
      if (aActive !== bActive) return aActive - bActive;
      return (a.display_name || a.id).localeCompare(b.display_name || b.id);
    });
  }, [kokoroVoices, voiceFilter, weights]);

  const setVoiceWeight = (voiceId: string, nextWeight: number) => {
    setWeights((prev) => {
      const copy = { ...prev };
      if (nextWeight <= 0) {
        delete copy[voiceId];
      } else {
        copy[voiceId] = Math.min(1, Math.max(0.01, Math.round(nextWeight * 100) / 100));
      }
      return copy;
    });
    setDirty(true);
  };

  const handleSave = async (): Promise<string | null> => {
    const name = draftName.trim();
    if (!name) {
      toastError("Profile name is required");
      return null;
    }
    if (!/^[\w\- ]+$/.test(name)) {
      toastError("Profile name can only contain letters, numbers, spaces, hyphens, and underscores");
      return null;
    }
    if (activePairs.length === 0) {
      toastError("Enable at least one voice with a weight above zero");
      return null;
    }
    setSaving(true);
    try {
      await api.saveVoiceProfile({
        name,
        original_name: selectedName && selectedName !== name ? selectedName : undefined,
        provider: "kokoro",
        language,
        voices: activePairs,
      });
      await queryClient.invalidateQueries({ queryKey: ["voice-profiles"] });
      setSelectedName(name);
      setDirty(false);
      success(`Saved Kokoro profile "${name}".`);
      return name;
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to save profile");
      return null;
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (name: string) => {
    try {
      await api.deleteVoiceProfile(name);
      await queryClient.invalidateQueries({ queryKey: ["voice-profiles"] });
      success(`Deleted profile "${name}".`);
      if (selectedName === name) {
        const remaining = profileNames.filter((n) => n !== name);
        loadFromProfile(remaining[0] ?? null);
      }
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to delete profile");
    }
  };

  const handleDuplicate = async (name: string) => {
    const copyName = `${name}_copy`;
    try {
      await api.duplicateVoiceProfile(name, copyName);
      await queryClient.invalidateQueries({ queryKey: ["voice-profiles"] });
      success(`Duplicated "${name}" as "${copyName}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to duplicate profile");
    }
  };

  const handleImportFile = async (file: File) => {
    try {
      const text = await file.text();
      const parsed = JSON.parse(text) as Record<string, unknown>;
      const res = await api.importVoiceProfiles(parsed, false);
      await queryClient.invalidateQueries({ queryKey: ["voice-profiles"] });
      success(`Imported ${res.imported} voice profile(s).`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Invalid profile JSON file");
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Kokoro Voice Mixer"
      subtitle="Combine multiple Kokoro voices with proportional weights to craft custom narrator profiles."
      maxWidth="max-w-5xl"
    >
      <div className="grid grid-cols-1 gap-5 md:grid-cols-12">
        {/* Left: Saved Profiles */}
        <div className="md:col-span-4 flex flex-col border-b border-[var(--c-border)] pb-4 md:border-b-0 md:border-r md:pb-0 md:pr-4 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
              Profiles
            </span>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                setSelectedName(null);
                setDraftName(`Mix ${profileNames.length + 1}`);
                setLanguage("a");
                setWeights({ af_heart: 0.5, af_bella: 0.5 });
                setDirty(true);
              }}
              className="h-7 px-2 text-xs"
            >
              <Plus className="h-3.5 w-3.5" />
              New
            </Button>
          </div>

          <div className="max-h-72 overflow-y-auto divide-y divide-[var(--c-border)]/50">
            {profileNames.length === 0 ? (
              <div className="py-6 text-center text-xs text-[var(--c-ink-3)]">
                No saved Kokoro profiles yet.
              </div>
            ) : (
              profileNames.map((name) => {
                const active = selectedName === name;
                const entry = kokoroProfiles[name];
                const count = entry?.voices?.length ?? 0;
                return (
                  <div
                    key={name}
                    className={cn(
                      "group flex items-center justify-between gap-2 rounded-lg px-2.5 py-2 transition-colors",
                      active ? "bg-[var(--c-accent-soft)]/70" : "hover:bg-[var(--c-hover)]"
                    )}
                  >
                    <button
                      type="button"
                      onClick={() => loadFromProfile(name)}
                      className="min-w-0 flex-1 text-left cursor-pointer"
                    >
                      <div className="truncate text-xs font-medium text-[var(--c-ink)]">
                        {active && dirty ? `* ${name}` : name}
                      </div>
                      <div className="text-[11px] text-[var(--c-ink-3)]">
                        {count} {count === 1 ? "voice" : "voices"}
                      </div>
                    </button>
                    <div className="flex shrink-0 items-center gap-0.5 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity">
                      <button
                        type="button"
                        onClick={() => void handleDuplicate(name)}
                        title="Duplicate profile"
                        className="rounded p-1 text-[var(--c-ink-3)] hover:bg-[var(--c-elevated)] hover:text-[var(--c-ink)] cursor-pointer"
                      >
                        <Copy className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDelete(name)}
                        title="Delete profile"
                        className="rounded p-1 text-[var(--c-ink-3)] hover:bg-red-500/10 hover:text-red-500 cursor-pointer"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                );
              })
            )}
          </div>

          <div className="flex items-center gap-1.5 pt-1">
            <input
              ref={fileInputRef}
              type="file"
              accept=".json"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void handleImportFile(file);
                e.target.value = "";
              }}
            />
            <Button
              size="sm"
              variant="ghost"
              onClick={() => fileInputRef.current?.click()}
              className="flex-1 text-xs"
            >
              <Upload className="h-3.5 w-3.5" />
              Import
            </Button>
            <a
              href="/api/voices/profiles/export"
              download="voice_profiles.json"
              className="flex-1"
            >
              <Button size="sm" variant="ghost" className="w-full text-xs">
                <Download className="h-3.5 w-3.5" />
                Export
              </Button>
            </a>
          </div>
        </div>

        {/* Right: Mixer Workspace */}
        <div className="md:col-span-8 space-y-4">
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-12">
            <div className="sm:col-span-6 space-y-1">
              <label className="text-[11px] font-medium text-[var(--c-ink-2)]">
                Profile Name
              </label>
              <Input
                value={draftName}
                onChange={(e) => {
                  setDraftName(e.target.value);
                  setDirty(true);
                }}
                placeholder="e.g. Warm Storyteller"
                className="h-9 text-xs"
              />
            </div>

            <div className="sm:col-span-4 space-y-1">
              <label className="text-[11px] font-medium text-[var(--c-ink-2)]">
                Language
              </label>
              <LanguageSelect
                value={language}
                onChange={(val) => {
                  setLanguage(val);
                  setDirty(true);
                }}
                options={KOKORO_LANGUAGES}
                ariaLabel="Profile language"
              />
            </div>

            <div className="sm:col-span-2 flex items-end">
              <Button
                size="sm"
                variant="secondary"
                disabled={!formula}
                onClick={() =>
                  void togglePreview("kokoro-mixer-preview", {
                    text: sampleText,
                    voice: formula,
                    language,
                    tts_provider: "kokoro",
                  })
                }
                className="h-9 w-full text-xs"
              >
                {loadingKey === "kokoro-mixer-preview" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : playingKey === "kokoro-mixer-preview" ? (
                  <Square className="h-3 w-3 fill-current text-[var(--c-accent)]" />
                ) : (
                  <Play className="h-3.5 w-3.5 fill-current text-[var(--c-accent)]" />
                )}
                {playingKey === "kokoro-mixer-preview" ? "Stop" : "Preview"}
              </Button>
            </div>
          </div>

          {/* Active Mix Normalized Percentage Chips */}
          <div className="min-h-9 flex flex-wrap items-center gap-1.5 border-y border-[var(--c-border)] py-2">
            {activePairs.length === 0 ? (
              <span className="text-xs text-[var(--c-ink-3)]">
                Select one or more voices below to build a mix.
              </span>
            ) : (
              activePairs.map(([vid, w]) => {
                const pct = totalWeight > 0 ? ((w / totalWeight) * 100).toFixed(1) : "0.0";
                const label = voiceMap.get(vid)?.display_name || vid;
                return (
                  <span
                    key={vid}
                    className="inline-flex items-center gap-1.5 rounded-full bg-[var(--c-accent-soft)] px-2.5 py-1 text-[11.5px] font-medium text-[var(--c-accent)]"
                  >
                    <span>
                      {label}: {pct}%
                    </span>
                    <button
                      type="button"
                      onClick={() => setVoiceWeight(vid, 0)}
                      aria-label={`Remove ${label}`}
                      className="rounded-full p-0.5 hover:bg-[var(--c-accent)]/20 cursor-pointer"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </span>
                );
              })
            )}
            {activePairs.length > 0 && (
              <button
                type="button"
                onClick={() => {
                  setWeights({});
                  setDirty(true);
                }}
                className="ml-auto text-[11px] text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer"
              >
                Clear all
              </button>
            )}
          </div>

          {/* Voice Sliders */}
          <div className="space-y-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--c-ink-3)]" />
              <Input
                value={voiceFilter}
                onChange={(e) => setVoiceFilter(e.target.value)}
                placeholder="Filter Kokoro voices..."
                className="h-8 pl-8 text-xs"
              />
            </div>

            <div className="max-h-60 overflow-y-auto divide-y divide-[var(--c-border)]/50">
              {filteredVoices.map((v) => {
                const w = weights[v.id] ?? 0;
                const enabled = w > 0;
                return (
                  <div
                    key={v.id}
                    className="flex items-center gap-3 py-2 px-1 text-xs"
                  >
                    <input
                      type="checkbox"
                      checked={enabled}
                      onChange={(e) => setVoiceWeight(v.id, e.target.checked ? 0.5 : 0)}
                      aria-label={`Include ${v.display_name || v.id}`}
                      className="h-3.5 w-3.5 accent-[var(--c-accent)]"
                    />
                    <div className="min-w-0 w-36 sm:w-44">
                      <div className="truncate font-medium text-[var(--c-ink)]">
                        {v.display_name || v.id}
                      </div>
                      <div className="truncate text-[10.5px] text-[var(--c-ink-3)]">
                        {v.language_label} · {v.id}
                      </div>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.01}
                      value={w}
                      onChange={(e) => setVoiceWeight(v.id, Number(e.target.value))}
                      className="flex-1 accent-[var(--c-accent)]"
                    />
                    <span className="w-10 text-right font-mono text-[11px] text-[var(--c-ink-2)]">
                      {w.toFixed(2)}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-end gap-2 border-t border-[var(--c-border)] pt-3">
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button
              variant="secondary"
              disabled={saving}
              onClick={() => void handleSave()}
            >
              {saving ? "Saving..." : "Save Profile"}
            </Button>
            {onUseProfile && (
              <Button
                variant="primary"
                disabled={saving}
                onClick={async () => {
                  const savedName = dirty || !selectedName ? await handleSave() : selectedName;
                  if (savedName) {
                    onUseProfile(savedName);
                    onClose();
                  }
                }}
              >
                Save &amp; Use Mix
              </Button>
            )}
          </div>
        </div>
      </div>
    </Modal>
  );
}
