import { useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  Copy,
  Download,
  Loader2,
  Play,
  Plus,
  Search,
  SlidersHorizontal,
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

const SEGMENT_OPACITIES = ["bg-[var(--c-accent)]", "bg-[var(--c-accent)]/75", "bg-[var(--c-accent)]/55", "bg-[var(--c-accent)]/35"];

function normalizeKokoroLangCode(raw?: string): string {
  const cleaned = (raw || "a").trim().toLowerCase();
  if (KOKORO_LANGUAGES.some((l) => l.code === cleaned)) return cleaned;
  return ISO_TO_KOKORO_LETTER[cleaned] ?? "a";
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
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
 * Minimal, modern Kokoro Voice Mixer with visual proportional blend bar,
 * reliable JSON import/export with conflict resolution, and live auditioning.
 */
export function KokoroVoiceMixerModal({
  open,
  onClose,
  kokoroVoices,
  profiles,
  initialProfileName,
  sampleText = "Hello! This is a sample of my custom narrator voice mix.",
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
  const [exporting, setExporting] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);
  const [pendingImport, setPendingImport] = useState<{
    parsed: Record<string, unknown>;
    conflicts: string[];
  } | null>(null);

  const applyProfileEntry = (name: string | null, sourceMap: Record<string, KokoroProfileEntry>) => {
    if (!name || !sourceMap[name]) {
      setSelectedName(null);
      setDraftName("");
      setLanguage("a");
      setWeights({ af_heart: 0.6, af_bella: 0.4 });
      setDirty(false);
      return;
    }
    const entry = sourceMap[name];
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
    if (!open) {
      setImportError(null);
      setPendingImport(null);
      return;
    }
    if (initialProfileName && kokoroProfiles[initialProfileName]) {
      applyProfileEntry(initialProfileName, kokoroProfiles);
    } else if (profileNames.length > 0 && !selectedName) {
      applyProfileEntry(profileNames[0], kokoroProfiles);
    } else if (profileNames.length === 0) {
      applyProfileEntry(null, kokoroProfiles);
    }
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

  const handleEqualize = () => {
    if (activePairs.length === 0) return;
    const share = Math.round((1 / activePairs.length) * 100) / 100;
    const next: Record<string, number> = {};
    for (const [vid] of activePairs) {
      next[vid] = Math.max(0.05, share);
    }
    setWeights(next);
    setDirty(true);
  };

  const handleSave = async (): Promise<string | null> => {
    const name = draftName.trim();
    if (!name) {
      toastError("Enter a name for this voice mix.");
      return null;
    }
    if (!/^[\w\- ]+$/.test(name)) {
      toastError("Mix names can use letters, numbers, spaces, hyphens, and underscores.");
      return null;
    }
    if (activePairs.length === 0) {
      toastError("Select at least one voice with a weight above zero.");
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
      success(`Saved voice mix "${name}".`);
      return name;
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not save voice mix.");
      return null;
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (name: string) => {
    try {
      await api.deleteVoiceProfile(name);
      await queryClient.invalidateQueries({ queryKey: ["voice-profiles"] });
      success(`Deleted mix "${name}".`);
      if (selectedName === name) {
        const remaining = profileNames.filter((n) => n !== name);
        applyProfileEntry(remaining[0] ?? null, kokoroProfiles);
      }
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not delete mix.");
    }
  };

  const handleDuplicate = async (name: string) => {
    const copyName = `${name}_copy`;
    try {
      await api.duplicateVoiceProfile(name, copyName);
      await queryClient.invalidateQueries({ queryKey: ["voice-profiles"] });
      success(`Duplicated "${name}" as "${copyName}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not duplicate mix.");
    }
  };

  const runImport = async (parsed: Record<string, unknown>, replaceExisting: boolean) => {
    setImportError(null);
    const res = await api.importVoiceProfiles(parsed, replaceExisting);
    await queryClient.invalidateQueries({ queryKey: ["voice-profiles"] });

    if (res.conflicts && res.conflicts.length > 0 && !replaceExisting) {
      setPendingImport({ parsed, conflicts: res.conflicts });
      if (res.imported.length > 0) {
        const firstNew = res.imported[0];
        const nextMap = res.profiles as Record<string, KokoroProfileEntry>;
        if (nextMap[firstNew]) applyProfileEntry(firstNew, nextMap);
        success(`Imported ${res.imported.length} new mix(es). Confirm overwrite for ${res.conflicts.length} existing mix(es).`);
      }
      return;
    }

    setPendingImport(null);
    if (!res.imported || res.imported.length === 0) {
      const msg = res.errors?.[0] || "No voice mixes were imported.";
      setImportError(msg);
      toastError(msg);
      return;
    }

    const nextMap = res.profiles as Record<string, KokoroProfileEntry>;
    const firstImported = res.imported.find((n) => (nextMap[n]?.provider || "kokoro") === "kokoro") ?? res.imported[0];
    if (firstImported && nextMap[firstImported]) {
      applyProfileEntry(firstImported, nextMap);
    }
    success(`Imported ${res.imported.length} voice ${res.imported.length === 1 ? "mix" : "mixes"}: ${res.imported.join(", ")}.`);
  };

  const handleImportFile = async (file: File) => {
    setImportError(null);
    setPendingImport(null);
    let parsed: unknown;
    try {
      const text = await file.text();
      parsed = JSON.parse(text);
    } catch {
      const msg = "That file is not valid JSON. Choose a .json file exported from Abogen.";
      setImportError(msg);
      toastError(msg);
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      const msg = "Invalid voice mix file format. Expected a JSON object of voice mixes.";
      setImportError(msg);
      toastError(msg);
      return;
    }
    try {
      await runImport(parsed as Record<string, unknown>, false);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Could not import voice mixes.";
      setImportError(msg);
      toastError(msg);
    }
  };

  const handleExport = async (onlySelected = false) => {
    if (profileNames.length === 0 && !dirty) {
      toastError("Save at least one voice mix before exporting.");
      return;
    }
    if (dirty && onlySelected) {
      const saved = await handleSave();
      if (!saved) return;
    }
    setExporting(true);
    try {
      const targetNames = onlySelected && selectedName ? [selectedName] : undefined;
      const blob = await api.exportVoiceProfilesBlob(targetNames);
      const filename =
        onlySelected && selectedName
          ? `${selectedName.replace(/[^\w\-]+/g, "_")}.json`
          : "abogen-voice-mixes.json";
      triggerBlobDownload(blob, filename);
      success(
        targetNames
          ? `Exported "${selectedName}".`
          : `Exported ${profileNames.length} voice ${profileNames.length === 1 ? "mix" : "mixes"}.`
      );
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to export voice mixes.");
    } finally {
      setExporting(false);
    }
  };

  const footerContent = (
    <>
      <div className="text-xs text-[var(--c-ink-3)]">
        {dirty ? "Unsaved edits" : selectedName ? `Editing "${selectedName}"` : "New unsaved mix"}
      </div>
      <div className="flex items-center gap-2">
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button variant="secondary" disabled={saving} onClick={() => void handleSave()}>
          {saving ? "Saving..." : "Save Mix"}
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
    </>
  );

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Kokoro Voice Mixer"
      subtitle="Blend multiple Kokoro voices with custom proportions to create your own narrator."
      maxWidth="max-w-4xl"
      footer={footerContent}
    >
      <div className="grid grid-cols-1 gap-6 md:grid-cols-12">
        {/* Left: Saved Mixes + Import/Export */}
        <div className="md:col-span-4 flex flex-col justify-between gap-4 border-b border-[var(--c-border)] pb-4 md:border-b-0 md:border-r md:pb-0 md:pr-5">
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                Saved Mixes ({profileNames.length})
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
                  No saved mixes yet. Craft one on the right and click Save Mix.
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
                        active ? "bg-[var(--c-accent-soft)]" : "hover:bg-[var(--c-hover)]"
                      )}
                    >
                      <button
                        type="button"
                        onClick={() => applyProfileEntry(name, kokoroProfiles)}
                        className="min-w-0 flex-1 text-left cursor-pointer"
                      >
                        <div className="truncate text-xs font-medium text-[var(--c-ink)]">
                          {active && dirty ? `• ${name}` : name}
                        </div>
                        <div className="text-[11px] text-[var(--c-ink-3)]">
                          {count} {count === 1 ? "voice" : "voices"}
                        </div>
                      </button>
                      <div className="flex shrink-0 items-center gap-0.5 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity">
                        <button
                          type="button"
                          onClick={() => void handleDuplicate(name)}
                          title="Duplicate mix"
                          aria-label={`Duplicate ${name}`}
                          className="rounded p-1 text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
                        >
                          <Copy className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          onClick={() => void handleDelete(name)}
                          title="Delete mix"
                          aria-label={`Delete ${name}`}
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
          </div>

          <div className="space-y-2 border-t border-[var(--c-border)] pt-3">
            <input
              ref={fileInputRef}
              type="file"
              accept=".json,application/json"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void handleImportFile(file);
                e.target.value = "";
              }}
            />
            <div className="flex items-center gap-2">
              <Button
                size="sm"
                variant="secondary"
                onClick={() => fileInputRef.current?.click()}
                className="flex-1 text-xs"
              >
                <Upload className="h-3.5 w-3.5" />
                Import
              </Button>
              <Button
                size="sm"
                variant="secondary"
                disabled={exporting || profileNames.length === 0}
                onClick={() => void handleExport(false)}
                className="flex-1 text-xs"
              >
                <Download className="h-3.5 w-3.5" />
                {exporting ? "Exporting..." : "Export All"}
              </Button>
            </div>
            {selectedName && (
              <button
                type="button"
                disabled={exporting}
                onClick={() => void handleExport(true)}
                className="w-full text-center text-[11px] text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer"
              >
                Export only "{selectedName}"
              </button>
            )}
          </div>
        </div>

        {/* Right: Mixer Workspace */}
        <div className="md:col-span-8 space-y-4">
          {importError && (
            <div className="flex items-start justify-between gap-2 rounded-xl border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-500">
              <div className="flex items-start gap-2">
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span>{importError}</span>
              </div>
              <button
                type="button"
                onClick={() => setImportError(null)}
                className="shrink-0 opacity-70 hover:opacity-100 cursor-pointer"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          )}

          {pendingImport && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-500/35 bg-amber-500/10 px-3 py-2.5 text-xs">
              <div className="min-w-0 flex-1 text-[var(--c-ink)]">
                <span className="font-medium">Existing mix names found:</span>{" "}
                {pendingImport.conflicts.join(", ")}. Replace them with the imported versions?
              </div>
              <div className="flex items-center gap-1.5">
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setPendingImport(null)}
                >
                  Keep Existing
                </Button>
                <Button
                  size="sm"
                  variant="accent"
                  onClick={() => void runImport(pendingImport.parsed, true)}
                >
                  Overwrite
                </Button>
              </div>
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-12">
            <div className="sm:col-span-5 space-y-1">
              <label className="text-[11px] font-medium text-[var(--c-ink-2)]">
                Mix Name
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
                Spoken Language
              </label>
              <LanguageSelect
                value={language}
                onChange={(val) => {
                  setLanguage(val);
                  setDirty(true);
                }}
                options={KOKORO_LANGUAGES}
                ariaLabel="Mix language"
              />
            </div>

            <div className="sm:col-span-3 flex items-end">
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
                {playingKey === "kokoro-mixer-preview" ? "Stop" : "Preview Mix"}
              </Button>
            </div>
          </div>

          {/* Visual Blend Ratio Bar + Chips */}
          <div className="space-y-2 border-y border-[var(--c-border)] py-3">
            {activePairs.length > 0 && (
              <div className="flex h-1.5 w-full overflow-hidden rounded-full bg-[var(--c-elevated)] gap-0.5">
                {activePairs.map(([vid, w], i) => (
                  <div
                    key={vid}
                    className={cn(
                      "h-full transition-all duration-150",
                      SEGMENT_OPACITIES[i % SEGMENT_OPACITIES.length]
                    )}
                    style={{ width: `${totalWeight > 0 ? (w / totalWeight) * 100 : 0}%` }}
                  />
                ))}
              </div>
            )}

            <div className="flex flex-wrap items-center gap-1.5">
              {activePairs.length === 0 ? (
                <span className="text-xs text-[var(--c-ink-3)]">
                  Pick voices below and adjust sliders to set each voice's share.
                </span>
              ) : (
                activePairs.map(([vid, w]) => {
                  const pct = totalWeight > 0 ? Math.round((w / totalWeight) * 100) : 0;
                  const label = voiceMap.get(vid)?.display_name || vid;
                  return (
                    <span
                      key={vid}
                      className="inline-flex items-center gap-1.5 rounded-full bg-[var(--c-accent-soft)] px-2.5 py-0.5 text-[11.5px] font-medium text-[var(--c-accent)]"
                    >
                      <span>
                        {label} · {pct}%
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
                <div className="ml-auto flex items-center gap-3">
                  {activePairs.length > 1 && (
                    <button
                      type="button"
                      onClick={handleEqualize}
                      className="inline-flex items-center gap-1 text-[11px] text-[var(--c-ink-2)] hover:text-[var(--c-ink)] cursor-pointer"
                    >
                      <SlidersHorizontal className="h-3 w-3" />
                      Equalize
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      setWeights({});
                      setDirty(true);
                    }}
                    className="text-[11px] text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer"
                  >
                    Clear
                  </button>
                </div>
              )}
            </div>
          </div>

          {/* Voice Search + Sliders */}
          <div className="space-y-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--c-ink-3)]" />
              <Input
                value={voiceFilter}
                onChange={(e) => setVoiceFilter(e.target.value)}
                placeholder="Search Kokoro voices by name or accent..."
                className="h-8 pl-8 text-xs"
              />
            </div>

            <div className="max-h-56 overflow-y-auto divide-y divide-[var(--c-border)]/50 pr-1">
              {filteredVoices.map((v) => {
                const w = weights[v.id] ?? 0;
                const enabled = w > 0;
                const share = enabled && totalWeight > 0 ? Math.round((w / totalWeight) * 100) : 0;
                return (
                  <div
                    key={v.id}
                    className="flex items-center gap-3 py-2 text-xs"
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
                        {v.language_label}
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
                    <span className="w-12 text-right font-mono text-[11px] tabular-nums text-[var(--c-ink-2)]">
                      {enabled ? `${share}%` : "0%"}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </Modal>
  );
}
