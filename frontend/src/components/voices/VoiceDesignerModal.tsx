import { useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Play, Plus, Settings, Sparkles, Square, Trash2 } from "lucide-react";
import { api, type DesignedVoiceRecord, type ProviderDescriptor } from "../../api/client";
import { SettingsField } from "../settings/SettingsField";
import {
  Alert,
  Badge,
  Button,
  IconButton,
  Input,
  ListRow,
  Modal,
  ModalFooter,
  SegmentedControl,
  Textarea,
  ToggleChip,
  useDialog,
} from "../ui";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { formatProviderName } from "./voiceUtils";

export interface VoiceDesignerModalProps {
  open: boolean;
  onClose: () => void;
  provider: ProviderDescriptor | null;
  onUseVoice?: (voiceId: string, displayName: string) => void;
}

const DEFAULT_SAMPLE_TEXT =
  "Chapter One. A gentle breeze moved across the harbor as dawn broke.";

const OMNIVOICE_GROUP_LABELS: Record<string, string> = {
  gender: "Gender",
  age: "Age",
  pitch: "Pitch",
  accent: "Accent",
  style: "Delivery Style",
  dialect: "Dialect",
};

/**
 * Two-pane Voice Designer studio modal matching Kokoro Voice Mixer's layout.
 * - For OmniVoice: exposes validated English / Chinese attribute pills per
 *   group so users cannot submit unsupported instruct tokens.
 * - For Qwen3-TTS / VoxCPM: exposes audiobook style presets and a freeform
 *   voice-design description prompt.
 * Supports saving designed voices (`design:<id>`), live preview via temporary
 * `instruct`, delete confirmation, and a shared Language/Speed gear popup.
 */
export function VoiceDesignerModal({
  open,
  onClose,
  provider,
  onUseVoice,
}: VoiceDesignerModalProps) {
  const queryClient = useQueryClient();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();
  const { values: settingValues, schemaByKey } = useSettings();
  const { playingKey, loadingKey, togglePreview, stopPreview } = useVoicePreview();

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [omniLang, setOmniLang] = useState<"en" | "zh">("en");
  const [omniGroups, setOmniGroups] = useState<Record<string, string>>({
    gender: "female",
    pitch: "moderate pitch",
  });
  const [promptText, setPromptText] = useState("");
  const [sampleText, setSampleText] = useState(DEFAULT_SAMPLE_TEXT);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);

  const providerId = provider?.id || "omnivoice";
  const isOmnivoice = providerId === "omnivoice";
  const appLanguage = String(settingValues.language || "en-US");
  const appSpeed = typeof settingValues.speed === "number" ? settingValues.speed : 1.0;

  const { data: schemaData } = useQuery({
    queryKey: ["designed-voices-schema"],
    queryFn: api.getDesignSchema,
    enabled: open,
    staleTime: 300_000,
  });

  const { data: designedData } = useQuery({
    queryKey: ["designed-voices", providerId],
    queryFn: () => api.getDesignedVoices(providerId),
    enabled: open && Boolean(providerId),
  });

  const designs = useMemo(() => designedData?.voices ?? [], [designedData?.voices]);

  const builtInstruct = useMemo(() => {
    if (!isOmnivoice) {
      return promptText.trim();
    }
    const groupOrder =
      omniLang === "zh"
        ? ["gender", "age", "pitch", "dialect", "style"]
        : ["gender", "age", "pitch", "accent", "style"];
    const tokens = groupOrder
      .map((g) => omniGroups[g])
      .filter((tok): tok is string => Boolean(tok && tok.trim()));
    return omniLang === "zh" ? tokens.join("\uff0c") : tokens.join(", ");
  }, [isOmnivoice, omniGroups, omniLang, promptText]);

  const loadNewDesign = () => {
    setSelectedId(null);
    setName("");
    setFormError(null);
    if (isOmnivoice) {
      setOmniLang("en");
      setOmniGroups({ gender: "female", pitch: "moderate pitch" });
    } else {
      setPromptText("");
    }
  };

  const loadExistingDesign = (rec: DesignedVoiceRecord) => {
    setSelectedId(rec.id);
    setName(rec.name);
    setFormError(null);
    if (isOmnivoice) {
      const hasZh = rec.instruct.includes("\uff0c") || Object.keys(rec.attributes || {}).some((k) => k === "dialect");
      const lang: "en" | "zh" = hasZh ? "zh" : "en";
      setOmniLang(lang);
      if (rec.attributes && Object.keys(rec.attributes).length > 0) {
        setOmniGroups({ ...rec.attributes });
      } else {
        const schemaGroups = (lang === "zh" ? schemaData?.omnivoice.zh : schemaData?.omnivoice.en) ?? {};
        const sep = lang === "zh" ? "\uff0c" : ",";
        const tokens = rec.instruct.split(sep).map((s) => s.trim()).filter(Boolean);
        const mapped: Record<string, string> = {};
        for (const [gKey, options] of Object.entries(schemaGroups)) {
          const match = options.find((opt) => tokens.includes(opt));
          if (match) mapped[gKey] = match;
        }
        setOmniGroups(mapped);
      }
    } else {
      setPromptText(rec.instruct);
    }
  };

  useEffect(() => {
    if (!open) {
      stopPreview();
      setSettingsOpen(false);
      setFormError(null);
      return;
    }
    loadNewDesign();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, providerId]);

  if (!provider) return null;

  const activeOmniSchema =
    (omniLang === "zh" ? schemaData?.omnivoice.zh : schemaData?.omnivoice.en) ?? {};

  const toggleOmniPill = (groupKey: string, token: string) => {
    setOmniGroups((prev) => {
      const next = { ...prev };
      if (next[groupKey] === token) {
        delete next[groupKey];
      } else {
        next[groupKey] = token;
      }
      return next;
    });
  };

  const handleSave = async (): Promise<DesignedVoiceRecord | null> => {
    setFormError(null);
    if (!name.trim()) {
      setFormError("Enter a name for the designed voice.");
      return null;
    }
    if (!builtInstruct.trim()) {
      setFormError(
        isOmnivoice
          ? "Select at least one voice attribute pill before saving."
          : "Enter or pick a style prompt before saving.",
      );
      return null;
    }

    setSaving(true);
    try {
      const res = await api.saveDesignedVoice({
        voice_id: selectedId || undefined,
        provider_id: provider.id,
        name: name.trim(),
        instruct: builtInstruct,
        language_mode: isOmnivoice ? omniLang : "en",
        attributes: isOmnivoice ? omniGroups : undefined,
      });
      await queryClient.invalidateQueries({ queryKey: ["designed-voices", provider.id] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      setSelectedId(res.voice.id);
      success(`Saved designed voice "${res.voice.name}".`);
      return res.voice;
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to save designed voice";
      setFormError(msg);
      toastError(msg);
      return null;
    } finally {
      setSaving(false);
    }
  };

  const handleDeleteDesign = async (rec: DesignedVoiceRecord) => {
    const ok = await confirm({
      title: `Delete designed voice "${rec.name}"?`,
      description: "This removes the saved voice design preset from Abogen.",
      confirmLabel: "Delete",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.deleteDesignedVoice(rec.id);
      await queryClient.invalidateQueries({ queryKey: ["designed-voices", provider.id] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      if (selectedId === rec.id) {
        loadNewDesign();
      }
      success(`Deleted "${rec.name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to delete designed voice");
    }
  };

  const previewKey = `designer-preview:${provider.id}:${selectedId || "draft"}`;

  const headerActions = (
    <Button
      size="sm"
      variant="secondary"
      disabled={!builtInstruct.trim()}
      onClick={() =>
        void togglePreview(previewKey, {
          text: sampleText.trim() || DEFAULT_SAMPLE_TEXT,
          voice: selectedId ? `design:${selectedId}` : provider.default_voice || "default",
          instruct: builtInstruct,
          language: appLanguage,
          speed: appSpeed,
          tts_provider: provider.id,
        })
      }
      className="h-9 text-xs"
    >
      {loadingKey === previewKey ? (
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
      ) : playingKey === previewKey ? (
        <Square className="h-3 w-3 fill-current text-[var(--c-accent)]" />
      ) : (
        <Play className="h-3.5 w-3.5 fill-current text-[var(--c-accent)]" />
      )}
      {playingKey === previewKey ? "Stop" : "Preview Design"}
    </Button>
  );

  const headerCloseActions = (
    <IconButton
      onClick={() => setSettingsOpen(true)}
      title="Voice Designer settings"
      aria-label="Voice Designer settings"
      className="rounded-sm"
    >
      <Settings className="h-4 w-4" aria-hidden="true" />
    </IconButton>
  );

  const footerContent = (
    <ModalFooter
      start={
        <span className="text-xs text-[var(--c-ink-3)]">
          {selectedId ? `Editing design:${selectedId}` : "Creating new designed voice"}
        </span>
      }
    >
      <Button variant="ghost" onClick={onClose}>
        Cancel
      </Button>
      <Button
        variant="secondary"
        disabled={saving || !builtInstruct.trim()}
        onClick={() => void handleSave()}
      >
        {saving ? "Saving..." : "Save Design"}
      </Button>
      {onUseVoice && (
        <Button
          variant="primary"
          disabled={saving || !builtInstruct.trim()}
          onClick={async () => {
            const saved = await handleSave();
            if (saved) {
              onUseVoice(`design:${saved.id}`, saved.name);
              onClose();
            }
          }}
        >
          Save &amp; Use Voice
        </Button>
      )}
    </ModalFooter>
  );

  return (
    <>
      <Modal
        open={open}
        onClose={onClose}
        title={`${formatProviderName(provider)} Voice Designer`}
        subtitle="Create and preview custom narrator voices using validated engine attributes."
        maxWidth="max-w-4xl"
        headerActions={headerActions}
        closeActions={headerCloseActions}
        footer={footerContent}
        bodyLayout="fill"
        height="h-[90dvh] md:h-[min(40rem,90dvh)]"
      >
        <div className="h-full min-h-0 overflow-y-auto md:grid md:grid-cols-12 md:grid-rows-[minmax(0,1fr)] md:overflow-visible">
          {/* Left pane: Saved Designs */}
          <div className="flex flex-col border-[var(--c-border)] max-md:border-b md:col-span-4 md:min-h-0 md:border-r">
            <div className="flex shrink-0 items-center justify-between border-b border-[var(--c-border)] px-4 py-3">
              <span className="text-[11px] uppercase tracking-wider text-[var(--c-ink-3)]">
                Saved Designs ({designs.length})
              </span>
              <Button
                size="sm"
                variant={selectedId === null ? "primary" : "secondary"}
                onClick={loadNewDesign}
              >
                <Plus className="h-3.5 w-3.5" />
                New Design
              </Button>
            </div>

            <div className="flex-1 overflow-y-auto p-2 space-y-1">
              {designs.length === 0 ? (
                <div className="px-3 py-8 text-center text-xs text-[var(--c-ink-3)]">
                  No custom designed voices for {formatProviderName(provider)} yet.
                </div>
              ) : (
                designs.map((rec) => {
                  const isActive = selectedId === rec.id;
                  const pKey = `designer-row:${rec.id}`;
                  const isPlaying = playingKey === pKey;
                  const isLoading = loadingKey === pKey;
                  return (
                    <ListRow
                      key={rec.id}
                      active={isActive}
                      onClick={() => loadExistingDesign(rec)}
                      className="justify-between gap-2"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-xs font-medium text-[var(--c-ink)]">
                          {rec.name}
                        </div>
                        <div className="truncate text-[11px] text-[var(--c-ink-3)]">
                          {rec.instruct}
                        </div>
                      </div>
                      <div
                        className="flex shrink-0 items-center gap-1"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <IconButton
                          className="h-7 w-7 rounded-sm"
                          title={isPlaying ? "Stop preview" : `Preview ${rec.name}`}
                          aria-label={isPlaying ? `Stop ${rec.name}` : `Preview ${rec.name}`}
                          onClick={() =>
                            void togglePreview(pKey, {
                              text: sampleText.trim() || DEFAULT_SAMPLE_TEXT,
                              voice: `design:${rec.id}`,
                              language: appLanguage,
                              speed: appSpeed,
                              tts_provider: provider.id,
                            })
                          }
                        >
                          {isLoading ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : isPlaying ? (
                            <Square className="h-3 w-3 fill-current text-[var(--c-accent)]" />
                          ) : (
                            <Play className="h-3.5 w-3.5 fill-current text-[var(--c-accent)]" />
                          )}
                        </IconButton>
                        <IconButton
                          className="h-7 w-7 rounded-sm"
                          title={`Delete ${rec.name}`}
                          aria-label={`Delete ${rec.name}`}
                          onClick={() => void handleDeleteDesign(rec)}
                        >
                          <Trash2 className="h-3.5 w-3.5 text-[var(--c-danger)]" />
                        </IconButton>
                      </div>
                    </ListRow>
                  );
                })
              )}
            </div>
          </div>

          {/* Right pane: Design Builder */}
          <div className="flex flex-col md:col-span-8 md:min-h-0">
            <div className="flex shrink-0 items-center justify-between border-b border-[var(--c-border)] px-4 py-3">
              <span className="text-[11px] uppercase tracking-wider text-[var(--c-ink-3)]">
                Voice Builder
              </span>
              <Badge tone="accent">
                <Sparkles className="h-3 w-3" /> {formatProviderName(provider)}
              </Badge>
            </div>

            <div className="flex-1 overflow-y-auto p-5 space-y-4">
              <div className="space-y-1.5">
                <label
                  htmlFor="designer-voice-name"
                  className="block text-xs font-medium text-[var(--c-ink)]"
                >
                  Voice name
                </label>
                <Input
                  id="designer-voice-name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g. Warm Documentary Narrator"
                />
              </div>

              {isOmnivoice ? (
                <div className="space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-xs font-medium text-[var(--c-ink)]">
                      Validated OmniVoice Attribute Set
                    </span>
                    <SegmentedControl
                      size="sm"
                      ariaLabel="OmniVoice attribute language"
                      value={omniLang}
                      onChange={(next) => {
                        const lang = next === "zh" ? "zh" : "en";
                        setOmniLang(lang);
                        setOmniGroups(
                          lang === "zh"
                            ? { gender: "\u5973", pitch: "\u4e2d\u97f3\u8c03" }
                            : { gender: "female", pitch: "moderate pitch" },
                        );
                      }}
                      options={[
                        { value: "en", label: "English Attributes" },
                        { value: "zh", label: "Chinese Attributes" },
                      ]}
                    />
                  </div>

                  {Object.entries(activeOmniSchema).map(([groupKey, tokens]) => (
                    <div key={groupKey} className="space-y-1.5">
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                        {OMNIVOICE_GROUP_LABELS[groupKey] || groupKey}
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {tokens.map((tok) => (
                          <ToggleChip
                            key={tok}
                            active={omniGroups[groupKey] === tok}
                            onClick={() => toggleOmniPill(groupKey, tok)}
                          >
                            {tok}
                          </ToggleChip>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="space-y-3">
                  {(schemaData?.presets ?? []).length > 0 && (
                    <div className="space-y-1.5">
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                        Audiobook Style Presets
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {(schemaData?.presets ?? []).map((preset) => (
                          <ToggleChip
                            key={preset.id}
                            active={promptText.trim() === preset.prompt}
                            onClick={() => {
                              setPromptText(preset.prompt);
                              if (!name.trim()) setName(preset.label);
                            }}
                          >
                            {preset.label}
                          </ToggleChip>
                        ))}
                      </div>
                    </div>
                  )}

                  <div className="space-y-1.5">
                    <label
                      htmlFor="designer-style-prompt"
                      className="block text-xs font-medium text-[var(--c-ink)]"
                    >
                      Voice description / style instruct
                    </label>
                    <Textarea
                      id="designer-style-prompt"
                      rows={3}
                      value={promptText}
                      onChange={(e) => setPromptText(e.target.value)}
                      placeholder="Describe timbre, pacing, age, warmth, and delivery style..."
                    />
                  </div>
                </div>
              )}

              <div className="rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/50 px-3 py-2 space-y-1">
                <div className="text-[11px] font-medium text-[var(--c-ink-3)]">
                  Formatted engine instruct
                </div>
                <div className="font-mono text-xs text-[var(--c-ink)] break-words">
                  {builtInstruct || "(none selected)"}
                </div>
              </div>

              <div className="space-y-1.5 border-t border-[var(--c-border)] pt-3">
                <label
                  htmlFor="designer-sample-text"
                  className="block text-xs font-medium text-[var(--c-ink)]"
                >
                  Preview text (uses global Language &amp; Speech Speed)
                </label>
                <Textarea
                  id="designer-sample-text"
                  rows={2}
                  value={sampleText}
                  onChange={(e) => setSampleText(e.target.value)}
                />
              </div>

              {formError && <Alert tone="danger">{formError}</Alert>}
            </div>
          </div>
        </div>
      </Modal>

      <Modal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        title="Voice Designer Settings"
        subtitle="Shared language and speech speed used across Abogen and voice previews."
        maxWidth="max-w-lg"
        footer={
          <ModalFooter>
            <Button variant="secondary" onClick={() => setSettingsOpen(false)}>
              Close
            </Button>
          </ModalFooter>
        }
      >
        <div>
          {schemaByKey.get("language") && (
            <SettingsField item={schemaByKey.get("language")!} />
          )}
          {schemaByKey.get("speed") && (
            <SettingsField item={schemaByKey.get("speed")!} />
          )}
        </div>
      </Modal>
    </>
  );
}
