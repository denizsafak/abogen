import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  ChevronDown,
  Clock,
  Copy,
  Download,
  Loader2,
  Pencil,
  Play,
  Plus,
  Settings,
  Sparkles,
  Square,
  Trash2,
  Wand2,
} from "lucide-react";
import {
  api,
  type DesignedTakeItem,
  type DesignedVoiceRecord,
  type EngineDesignVariantSpec,
  type ProviderDescriptor,
} from "../../api/client";
import { SettingsField } from "../settings/SettingsField";
import {
  ActionMenu,
  Alert,
  Button,
  Dropdown,
  EmptyState,
  IconButton,
  Input,
  ListRow,
  Modal,
  ModalFooter,
  SearchInput,
  SegmentedControl,
  Textarea,
  ToggleChip,
  cn,
  useDialog,
} from "../ui";
import { TagPromptInput } from "./TagPromptInput";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";

export interface VoiceDesignerModalProps {
  open: boolean;
  onClose: () => void;
  provider: ProviderDescriptor | null;
  /** Every provider descriptor, used to know which design weights are installed. */
  providers?: ProviderDescriptor[];
  onUseVoice?: (voiceId: string, displayName: string) => void;
  /** The preview sentence chosen on the Voices page. */
  previewText?: string;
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

/** Map the prompt's attribute tokens back to their schema groups. */
function attributesFromPrompt(
  prompt: string,
  groups: Record<string, string[]>,
  languageMode: "en" | "zh",
): Record<string, string> {
  const separator = languageMode === "zh" ? "\uff0c" : ",";
  const tokens = prompt
    .split(separator)
    .map((part) => part.trim())
    .filter(Boolean);
  const mapped: Record<string, string> = {};
  for (const [group, options] of Object.entries(groups)) {
    const match = options.find((option) => tokens.includes(option));
    if (match) mapped[group] = match;
  }
  return mapped;
}

/** Read a string field from a schema variant the shared types do not declare. */
function variantString(variant: EngineDesignVariantSpec | null, key: string): string {
  if (!variant) return "";
  const value = (variant as unknown as Record<string, unknown>)[key];
  return typeof value === "string" ? value : "";
}

/**
 * Voice Designer studio: a calm, text-centered guided workspace.
 *
 * Left (desktop) is the short "My voices" list; the main area asks for one
 * thing at a time: pick installed design weights, describe the voice (curated
 * attribute tags for OmniVoice, free prose for Qwen3/Breeze), generate a few
 * takes, then lock the one you like so it sounds identical every time.
 */
export function VoiceDesignerModal({
  open,
  onClose,
  provider,
  providers: providersProp,
  onUseVoice,
  previewText,
}: VoiceDesignerModalProps) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { confirm, prompt } = useDialog();
  const { success, error: toastError } = useToast();
  const { values: settingValues, schemaByKey } = useSettings();
  const { playingKey, loadingKey, togglePreview, stopPreview } = useVoicePreview();

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [promptText, setPromptText] = useState("");
  const [omniLang, setOmniLang] = useState<"en" | "zh">("en");
  const [sampleText, setSampleText] = useState(DEFAULT_SAMPLE_TEXT);
  const [engineId, setEngineId] = useState("");
  const [variantId, setVariantId] = useState("");
  const [takes, setTakes] = useState<DesignedTakeItem[]>([]);
  const [selectedTakeId, setSelectedTakeId] = useState<string | null>(null);
  const [playingTakeId, setPlayingTakeId] = useState<string | null>(null);
  const [generating, setGenerating] = useState(false);
  const [locking, setLocking] = useState(false);
  const [repairing, setRepairing] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [mobileListOpen, setMobileListOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [anchorUpgrade, setAnchorUpgrade] = useState<{
    engine_id: string;
    variant_id: string;
    variant_name: string;
  } | null>(null);
  const takeAudioRef = useRef<HTMLAudioElement | null>(null);

  const appLanguage = String(settingValues.language || "en-US");
  const appSpeed = typeof settingValues.speed === "number" ? settingValues.speed : 1.0;

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    enabled: open && !providersProp?.length,
    staleTime: 60_000,
  });
  const providers = providersProp?.length
    ? providersProp
    : providersData?.providers ?? [];

  const { data: schemaData } = useQuery({
    queryKey: ["designed-voices-schema"],
    queryFn: api.getDesignSchema,
    enabled: open,
    staleTime: 300_000,
  });

  const { data: designedData } = useQuery({
    queryKey: ["designed-voices", engineId],
    queryFn: () => api.getDesignedVoices(engineId),
    enabled: open && Boolean(engineId),
  });

  const designs = useMemo(() => designedData?.voices ?? [], [designedData?.voices]);

  // Installed, ready variants per engine: design weights must exist before a
  // studio can generate anything.
  const installedByEngine = useMemo(() => {
    const map = new Map<string, { id: string; name: string; capabilities: string[] }[]>();
    for (const engine of providers) {
      const variants = (engine.variants ?? []).filter(
        (variant) => variant.installed && variant.ready,
      );
      if (variants.length > 0) {
        map.set(
          engine.id,
          variants.map((variant) => ({
            id: variant.id,
            name: variant.name || variant.id,
            capabilities: variant.capabilities ?? [],
          })),
        );
      }
    }
    return map;
  }, [providers]);

  // Design-capable engines with installed weights, straight from the schema.
  const designEngines = useMemo(() => {
    const specs = schemaData?.engines ?? {};
    const out: {
      engineId: string;
      engineName: string;
      variants: { id: string; name: string }[];
    }[] = [];
    for (const [id, spec] of Object.entries(specs)) {
      const installed = (installedByEngine.get(id) ?? []).filter((variant) =>
        variant.capabilities.includes("voice_design"),
      );
      const schemaVariantIds = new Set((spec.variants ?? []).map((variant) => variant.id));
      const variants = installed
        .filter((variant) => schemaVariantIds.size === 0 || schemaVariantIds.has(variant.id))
        .map((variant) => ({ id: variant.id, name: variant.name }));
      if (variants.length === 0) continue;
      out.push({
        engineId: id,
        engineName: spec.engine_name || id,
        variants,
      });
    }
    return out;
  }, [schemaData, installedByEngine]);

  useEffect(() => {
    if (!open || !schemaData) return;
    const ids = designEngines.map((engine) => engine.engineId);
    setEngineId((prev) => {
      if (prev && ids.includes(prev)) return prev;
      if (provider && ids.includes(provider.id)) return provider.id;
      return ids[0] ?? prev;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, schemaData, designEngines, provider?.id]);

  useEffect(() => {
    const engine = designEngines.find((item) => item.engineId === engineId);
    if (!engine) return;
    setVariantId((prev) =>
      prev && engine.variants.some((variant) => variant.id === prev)
        ? prev
        : (engine.variants[0]?.id ?? ""),
    );
  }, [engineId, designEngines]);

  const engineSpec = engineId ? schemaData?.engines?.[engineId] ?? null : null;
  const designMode = engineSpec?.mode ?? "free_text";
  const choicesOnly = designMode === "attributes_only";
  const attributeLanguages = engineSpec
    ? Object.keys(engineSpec.attribute_groups ?? {}).filter(Boolean)
    : [];
  const attributeLangKey = attributeLanguages.includes(omniLang)
    ? omniLang
    : attributeLanguages[0] ?? "en";
  const attributeGroups =
    engineSpec?.attribute_groups?.[attributeLangKey] ??
    (choicesOnly ? schemaData?.omnivoice?.[omniLang] ?? {} : {});
  const groupLabels = engineSpec?.group_labels ?? OMNIVOICE_GROUP_LABELS;
  const separator =
    engineSpec?.separators?.[attributeLangKey] ??
    (omniLang === "zh" ? "\uff0c" : ", ");
  const exclusiveGroups = Boolean(engineSpec?.mutually_exclusive_groups);
  const presets = engineSpec?.presets ?? schemaData?.presets ?? [];

  const selectedDesign = designs.find((record) => record.id === selectedId) ?? null;
  const activeVariant =
    engineSpec?.variants?.find((variant) => variant.id === variantId) ?? null;
  const anchorVariantId =
    activeVariant?.anchor_variant_id || engineSpec?.anchor_variant_id || "";
  const anchorVariantName = variantString(activeVariant, "anchor_variant_name");
  const anchorVariantInstalled = Boolean(
    anchorVariantId &&
      (installedByEngine.get(engineId) ?? []).some(
        (variant) => variant.id === anchorVariantId,
      ),
  );
  const supportsAnchor = Boolean(activeVariant?.supports_reference_anchor);

  const builtInstruct = promptText.trim();
  const selectedTake = takes.find((take) => take.take_id === selectedTakeId) ?? null;

  const dirty = selectedId
    ? Boolean(
        selectedDesign &&
          (name !== selectedDesign.name || promptText !== selectedDesign.instruct),
      ) || takes.length > 0
    : Boolean(name.trim() || promptText.trim()) || takes.length > 0;

  const discardIfNeeded = async (reason: string): Promise<boolean> => {
    if (!dirty) return true;
    return confirm({
      title: "Discard unsaved changes?",
      description: `${reason} The current voice design will be lost.`,
      confirmLabel: "Discard",
      destructive: true,
    });
  };

  const stopTakeAudio = () => {
    const audio = takeAudioRef.current;
    if (audio) {
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
      takeAudioRef.current = null;
    }
    setPlayingTakeId(null);
  };

  const resetDraftState = () => {
    setSelectedId(null);
    setName("");
    setPromptText("");
    setTakes([]);
    setSelectedTakeId(null);
    setFormError(null);
    setAnchorUpgrade(null);
    stopTakeAudio();
  };

  const loadNewDesignNow = () => {
    resetDraftState();
    if (choicesOnly) setOmniLang("en");
  };

  const applyRecord = (record: DesignedVoiceRecord) => {
    setSelectedId(record.id);
    setName(record.name);
    setPromptText(record.instruct);
    setTakes([]);
    setSelectedTakeId(null);
    setFormError(null);
    setAnchorUpgrade(null);
    stopTakeAudio();
    if (record.language_mode === "zh") {
      setOmniLang("zh");
    } else if (record.language_mode === "en") {
      setOmniLang("en");
    }
  };

  const loadNewDesign = () => {
    if (dirty) {
      void discardIfNeeded("You are starting a new design.").then((ok) => {
        if (ok) loadNewDesignNow();
      });
      return;
    }
    loadNewDesignNow();
  };

  const selectDesign = (record: DesignedVoiceRecord) => {
    setMobileListOpen(false);
    if (selectedId === record.id) return;
    if (dirty) {
      void discardIfNeeded("You are switching to another saved design.").then((ok) => {
        if (ok) applyRecord(record);
      });
      return;
    }
    applyRecord(record);
  };

  const handleEngineChange = (nextEngineId: string) => {
    if (nextEngineId === engineId) return;
    const apply = () => {
      resetDraftState();
      setEngineId(nextEngineId);
      setVariantId("");
      setMobileListOpen(false);
    };
    if (dirty) {
      void discardIfNeeded("You are changing the design engine.").then((ok) => {
        if (ok) apply();
      });
      return;
    }
    apply();
  };

  useEffect(() => {
    if (!open) {
      stopTakeAudio();
      stopPreview();
      setSettingsOpen(false);
      setFormError(null);
      setMobileListOpen(false);
      return;
    }
    if (previewText?.trim()) setSampleText(previewText.trim());
    resetDraftState();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, previewText]);

  useEffect(() => {
    return () => {
      stopTakeAudio();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleClose = async () => {
    if (!(await discardIfNeeded("You are closing the Voice Designer."))) return;
    stopTakeAudio();
    stopPreview();
    onClose();
  };

  const surpriseMe = () => {
    const picks: string[] = [];
    for (const [, options] of Object.entries(attributeGroups)) {
      if (!options.length) continue;
      picks.push(options[Math.floor(Math.random() * options.length)]);
    }
    if (picks.length === 0) return;
    setPromptText(picks.join(separator));
    if (!name.trim()) setName("Designed voice");
  };

  // Editing the prompt or preview text makes earlier takes stale: they were
  // generated for the previous wording, so clear them instead of locking a
  // seed that produced different audio.
  const handlePromptChange = (next: string) => {
    setPromptText(next);
    if (takes.length > 0) {
      setTakes([]);
      setSelectedTakeId(null);
      stopTakeAudio();
    }
  };

  const handleSampleTextChange = (next: string) => {
    setSampleText(next);
    if (takes.length > 0) {
      setTakes([]);
      setSelectedTakeId(null);
      stopTakeAudio();
    }
  };

  const toggleTakeAudio = (take: DesignedTakeItem) => {
    if (playingTakeId === take.take_id) {
      stopTakeAudio();
      return;
    }
    stopTakeAudio();
    const audio = new Audio(api.designedTakeAudioUrl(take.take_id));
    takeAudioRef.current = audio;
    audio.onended = () => {
      if (takeAudioRef.current === audio) stopTakeAudio();
    };
    audio.onerror = () => {
      if (takeAudioRef.current === audio) {
        stopTakeAudio();
        toastError("Could not play this take", {
          description: "The take may have expired. Generate a new take.",
        });
      }
    };
    void audio.play().then(
      () => setPlayingTakeId(take.take_id),
      () => undefined,
    );
  };

  const handleGenerateTakes = async (count: number) => {
    setFormError(null);
    if (!builtInstruct) {
      setFormError(
        choicesOnly
          ? "Pick at least one attribute before generating takes."
          : "Describe the voice before generating takes.",
      );
      return;
    }
    if (!engineId || !variantId) {
      setFormError("Choose an installed design model first.");
      return;
    }
    setGenerating(true);
    try {
      const res = await api.generateDesignedTakes({
        text: sampleText.trim() || DEFAULT_SAMPLE_TEXT,
        instruct: builtInstruct,
        engine_id: engineId,
        variant_id: variantId || undefined,
        language: appLanguage,
        speed: appSpeed,
        count,
      });
      const next = count === 1 ? [...takes, ...res.takes] : res.takes;
      setTakes(next);
      setSelectedTakeId(res.takes[0]?.take_id ?? null);
      if (count === 1) success("New take generated.");
    } catch (err) {
      const message = err instanceof Error ? err.message : "Could not generate takes";
      setFormError(message);
      toastError("Could not generate takes", { description: message });
    } finally {
      setGenerating(false);
    }
  };

  const handleLock = async (useAfter: boolean): Promise<DesignedVoiceRecord | null> => {
    setFormError(null);
    if (!name.trim()) {
      setFormError("Give this voice a name before locking it.");
      return null;
    }
    if (!builtInstruct) {
      setFormError(
        choicesOnly
          ? "Pick at least one attribute before locking."
          : "Describe the voice before locking.",
      );
      return null;
    }
    if (!engineId) {
      setFormError("Choose an installed design model first.");
      return null;
    }
    setLocking(true);
    try {
      const res = await api.lockDesignedVoice({
        name: name.trim(),
        instruct: builtInstruct,
        engine_id: engineId,
        seed: selectedTake?.seed ?? null,
        language_mode: choicesOnly ? omniLang : "en",
        attributes: choicesOnly
          ? attributesFromPrompt(promptText, attributeGroups, omniLang)
          : undefined,
        voice_id: selectedId ?? undefined,
        variant_id: variantId || undefined,
        language: appLanguage,
        speed: appSpeed,
        takes_history: takes.map((take, index) => ({
          take_id: take.take_id,
          seed: take.seed,
          duration_seconds: take.duration_seconds,
          variant_id: take.variant_id,
          index: index + 1,
          created_at: new Date().toISOString(),
        })),
        generate_anchor: true,
      });
      await queryClient.invalidateQueries({ queryKey: ["designed-voices", engineId] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      setSelectedId(res.voice.id);
      setName(res.voice.name);
      setTakes([]);
      setSelectedTakeId(null);
      setAnchorUpgrade(res.anchor_upgrade_available ?? null);
      success(`Locked "${res.voice.name}".`);
      if (useAfter && onUseVoice) {
        onUseVoice(`design:${res.voice.id}`, res.voice.name);
        onClose();
      }
      return res.voice;
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to lock designed voice";
      setFormError(message);
      toastError("Failed to lock designed voice", { description: message });
      return null;
    } finally {
      setLocking(false);
    }
  };

  const handleDeleteDesign = async (record: DesignedVoiceRecord) => {
    const ok = await confirm({
      title: `Delete designed voice "${record.name}"?`,
      description: "This removes the saved voice design and its anchor from Abogen.",
      confirmLabel: "Delete",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.deleteDesignedVoice(record.id);
      await queryClient.invalidateQueries({ queryKey: ["designed-voices", engineId] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      if (selectedId === record.id) loadNewDesignNow();
      success(`Deleted "${record.name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to delete designed voice");
    }
  };

  const handleDuplicateDesign = async (record: DesignedVoiceRecord) => {
    try {
      const res = await api.duplicateDesignedVoice(record.id);
      await queryClient.invalidateQueries({ queryKey: ["designed-voices", engineId] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      success(`Duplicated "${record.name}" as "${res.voice.name}".`);
      applyRecord(res.voice);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to duplicate design");
    }
  };

  const handleRenameDesign = async (record: DesignedVoiceRecord) => {
    const next = await prompt({
      title: `Rename "${record.name}"`,
      description: "The voice prompt and any locked anchor stay exactly as they are.",
      inputLabel: "Voice name",
      confirmLabel: "Rename",
    });
    const clean = (next ?? "").trim();
    if (!clean || clean === record.name) return;
    try {
      const res = await api.saveDesignedVoice({
        provider_id: record.provider_id,
        name: clean,
        instruct: record.instruct,
        language_mode: record.language_mode,
        attributes: record.attributes,
        voice_id: record.id,
        seed: record.seed ?? null,
        locked: record.locked,
        variant_id: record.variant_id,
        takes_history: record.takes_history ?? [],
      });
      await queryClient.invalidateQueries({ queryKey: ["designed-voices", engineId] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      if (selectedId === record.id) setName(res.voice.name);
      success(`Renamed to "${res.voice.name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to rename designed voice");
    }
  };

  const handleExportDesign = (record: DesignedVoiceRecord) => {
    const payload = {
      name: record.name,
      provider_id: record.provider_id,
      instruct: record.instruct,
      language_mode: record.language_mode,
      attributes: record.attributes,
      seed: record.seed ?? null,
      variant_id: record.variant_id ?? "",
      created_at: record.created_at,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${record.id}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  };

  const handleRepair = async () => {
    if (!selectedDesign) return;
    setRepairing(true);
    try {
      const res = await api.repairDesignedVoice(selectedDesign.id);
      await queryClient.invalidateQueries({ queryKey: ["designed-voices", engineId] });
      if (res.changed) {
        setPromptText(res.voice.instruct);
        success("Repaired the saved attributes.");
      } else {
        success("This voice already has valid attributes.");
      }
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to repair designed voice");
    } finally {
      setRepairing(false);
    }
  };

  const filteredDesigns = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return designs;
    return designs.filter((record) =>
      [record.name, record.instruct, record.provider_id]
        .join(" ")
        .toLowerCase()
        .includes(q),
    );
  }, [designs, search]);

  const voiceList = (
    <div className="space-y-1">
      {filteredDesigns.length === 0 ? (
        <p className="px-2 py-6 text-center text-[11.5px] text-[var(--c-ink-3)]">
          {designs.length === 0
            ? "No saved voices for this model yet."
            : "No saved voices match your search."}
        </p>
      ) : (
        filteredDesigns.map((record) => {
          const isActive = selectedId === record.id;
          const previewKey = `designer-row:${record.id}`;
          const isPreviewPlaying = playingKey === previewKey;
          const isPreviewLoading = loadingKey === previewKey;
          return (
            <ListRow
              key={record.id}
              active={isActive}
              onClick={() => selectDesign(record)}
              className="group gap-2"
            >
              <div className="min-w-0 flex-1">
                <div className="flex min-w-0 items-center gap-1.5">
                  <span className="truncate text-xs font-medium text-[var(--c-ink)]">
                    {record.name}
                  </span>
                  {record.validation_status === "needs_repair" && (
                    <span className="shrink-0 rounded-full border border-[var(--c-warning)]/40 px-1.5 text-[10px] text-[var(--c-warning)]">
                      Repair
                    </span>
                  )}
                </div>
                <div className="mt-0.5 flex min-w-0 items-center gap-1.5 text-[10.5px] text-[var(--c-ink-3)]">
                  <span className="shrink-0">
                    {record.locked ? "Locked" : "Draft"}
                  </span>
                  <span aria-hidden="true">-</span>
                  <span className="shrink-0">
                    {record.has_anchor || record.consistency_method === "anchor"
                      ? "anchor"
                      : "seed"}
                  </span>
                </div>
              </div>
              <div
                className="flex shrink-0 items-center gap-1"
                onClick={(event) => event.stopPropagation()}
              >
                <IconButton
                  className="h-7 w-7 rounded-sm"
                  title={isPreviewPlaying ? "Stop preview" : `Preview ${record.name}`}
                  aria-label={
                    isPreviewPlaying ? `Stop ${record.name}` : `Preview ${record.name}`
                  }
                  onClick={() =>
                    void togglePreview(previewKey, {
                      text: sampleText.trim() || DEFAULT_SAMPLE_TEXT,
                      voice: `design:${record.id}`,
                      language: appLanguage,
                      speed: appSpeed,
                      tts_provider: record.provider_id,
                      variant_id: record.variant_id,
                    })
                  }
                >
                  {isPreviewLoading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : isPreviewPlaying ? (
                    <Square className="h-3 w-3 fill-current text-[var(--c-accent)]" />
                  ) : (
                    <Play className="h-3.5 w-3.5 fill-current text-[var(--c-accent)]" />
                  )}
                </IconButton>
                <ActionMenu
                  ariaLabel={`Actions for "${record.name}"`}
                  items={[
                    {
                      id: "rename",
                      label: "Rename",
                      icon: <Pencil className="h-3.5 w-3.5" />,
                      onSelect: () => void handleRenameDesign(record),
                    },
                    {
                      id: "duplicate",
                      label: "Duplicate & edit",
                      icon: <Copy className="h-3.5 w-3.5" />,
                      onSelect: () => void handleDuplicateDesign(record),
                    },
                    {
                      id: "export",
                      label: "Export",
                      icon: <Download className="h-3.5 w-3.5" />,
                      onSelect: () => handleExportDesign(record),
                    },
                    {
                      id: "delete",
                      label: "Delete",
                      icon: <Trash2 className="h-3.5 w-3.5" />,
                      destructive: true,
                      onSelect: () => void handleDeleteDesign(record),
                    },
                  ]}
                />
              </div>
            </ListRow>
          );
        })
      )}
    </div>
  );

  const consistencyExplanation = selectedDesign?.has_anchor ||
    selectedDesign?.consistency_method === "anchor"
    ? `Locks a reference clip with ${anchorVariantName || "the anchor model"} so this voice sounds identical every time.`
    : supportsAnchor && anchorVariantInstalled
      ? `Locks a reference clip with ${anchorVariantName || "the anchor model"} so this voice sounds identical every time.`
      : supportsAnchor
        ? `Locks with a fixed seed. Install ${
            anchorVariantName || "the anchor model"
          } for stronger consistency.`
        : "Locks with a fixed seed so this voice sounds identical every time.";

  if (!provider) return null;

  const noInstalledDesignModel = Boolean(schemaData) && designEngines.length === 0;

  const settingsCloseActions = (
    <IconButton
      onClick={() => setSettingsOpen(true)}
      title="Voice Designer settings"
      aria-label="Voice Designer settings"
      className="rounded-sm"
    >
      <Settings className="h-4 w-4" aria-hidden="true" />
    </IconButton>
  );

  return (
    <>
      <Modal
        open={open}
        onClose={() => void handleClose()}
        title="Voice Designer"
        subtitle="Describe a narrator voice, compare a few takes, then lock the one you like."
        maxWidth="max-w-4xl"
        closeActions={settingsCloseActions}
        footer={
          <ModalFooter
            start={
              <span className="text-xs text-[var(--c-ink-3)]">
                {selectedDesign
                  ? `Editing "${selectedDesign.name}"`
                  : "Creating a new designed voice"}
              </span>
            }
          >
            <Button variant="ghost" onClick={() => void handleClose()}>
              Close
            </Button>
          </ModalFooter>
        }
        bodyLayout="fill"
        height="h-[90dvh] md:h-[min(42rem,90dvh)]"
      >
        <div className="h-full min-h-0 overflow-y-auto md:grid md:grid-cols-12 md:grid-rows-[minmax(0,1fr)] md:overflow-visible">
          {/* Mobile: the saved list collapses above the workspace. */}
          <div className="border-b border-[var(--c-border)] md:hidden">
            <button
              type="button"
              onClick={() => setMobileListOpen((prev) => !prev)}
              aria-expanded={mobileListOpen}
              className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left cursor-pointer ds-focus"
            >
              <span className="flex min-w-0 items-baseline gap-2">
                <span className="shrink-0 text-[11px] uppercase tracking-wider text-[var(--c-ink-3)]">
                  My voices ({designs.length})
                </span>
                <span className="min-w-0 truncate text-xs text-[var(--c-ink-2)]">
                  {selectedDesign?.name ?? "New voice"}
                </span>
              </span>
              <ChevronDown
                className={cn(
                  "h-4 w-4 shrink-0 text-[var(--c-ink-3)] transition-transform",
                  mobileListOpen && "rotate-180",
                )}
              />
            </button>
            {mobileListOpen && (
              <div className="max-h-[45vh] space-y-2 overflow-y-auto border-t border-[var(--c-border)] px-2 py-2">
                <div className="flex items-center gap-2">
                  <SearchInput
                    value={search}
                    onChange={setSearch}
                    placeholder="Search my voices..."
                    aria-label="Search my voices"
                    className="min-w-0 flex-1"
                  />
                  <Button size="sm" variant="secondary" onClick={loadNewDesign}>
                    <Plus className="h-3.5 w-3.5" />
                    New voice
                  </Button>
                </div>
                {voiceList}
              </div>
            )}
          </div>

          {/* Desktop: compact "My voices" column. */}
          <div className="hidden flex-col border-[var(--c-border)] md:col-span-4 md:flex md:min-h-0 md:border-r">
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--c-border)] px-4 py-3">
              <span className="text-[11px] uppercase tracking-wider text-[var(--c-ink-3)]">
                My voices ({designs.length})
              </span>
              <Button size="sm" variant="secondary" onClick={loadNewDesign}>
                <Plus className="h-3.5 w-3.5" />
                New voice
              </Button>
            </div>
            <div className="shrink-0 px-2 pt-2">
              <SearchInput
                value={search}
                onChange={setSearch}
                placeholder="Search my voices..."
                aria-label="Search my voices"
              />
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-2 py-2">{voiceList}</div>
          </div>

          {/* Workspace: one calm column, text first. */}
          <div className="flex flex-col md:col-span-8 md:min-h-0">
            <div className="min-h-0 flex-1 px-4 py-4 md:overflow-y-auto">
              <div className="mx-auto w-full max-w-2xl space-y-5">
                {noInstalledDesignModel ? (
                  <EmptyState
                    framed
                    icon={<Sparkles className="h-5 w-5" />}
                    title="Install a voice design model"
                    description="Voice design needs design-capable weights installed on this device before it can generate narrator voices."
                    action={
                      <Button variant="primary" onClick={() => navigate("/models")}>
                        Install a voice design model
                      </Button>
                    }
                  />
                ) : !schemaData ? (
                  <p className="py-10 text-center text-xs text-[var(--c-ink-3)]">
                    Loading design models...
                  </p>
                ) : (
                  <>
                    {/* Engine & variant bar */}
                    <div className="flex flex-col gap-2 rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/40 px-3 py-2.5 sm:flex-row sm:items-center">
                      <span className="shrink-0 text-[11px] font-medium uppercase tracking-wider text-[var(--c-ink-3)]">
                        Engine
                      </span>
                      <Dropdown
                        value={engineId}
                        onValueChange={handleEngineChange}
                        ariaLabel="Voice design engine"
                        className="min-w-0 flex-1"
                        options={designEngines.map((engine) => ({
                          value: engine.engineId,
                          label: engine.engineName,
                        }))}
                      />
                      <Dropdown
                        value={variantId}
                        onValueChange={setVariantId}
                        ariaLabel="Voice design model"
                        className="min-w-0 flex-1"
                        options={
                          designEngines
                            .find((engine) => engine.engineId === engineId)
                            ?.variants.map((variant) => ({
                              value: variant.id,
                              label: variant.name,
                            })) ?? []
                        }
                      />
                    </div>

                    {/* Legacy repair banner */}
                    {selectedDesign?.validation_status === "needs_repair" && (
                      <Alert
                        tone="warning"
                        title="This saved voice uses attributes the engine no longer accepts"
                        action={
                          <Button
                            size="sm"
                            variant="secondary"
                            disabled={repairing}
                            onClick={() => void handleRepair()}
                          >
                            {repairing ? "Repairing..." : "Repair attributes"}
                          </Button>
                        }
                      >
                        {(selectedDesign.validation_issues ?? []).length > 0
                          ? selectedDesign.validation_issues!.join(" ")
                          : "Repair rewrites its attributes to the current valid set. The name stays the same."}
                      </Alert>
                    )}

                    {/* Focal prompt */}
                    <div className="space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <h3 className="text-sm font-semibold text-[var(--c-ink)]">
                            Describe the voice
                          </h3>
                          <p className="text-[11.5px] text-[var(--c-ink-3)]">
                            {choicesOnly
                              ? "Pick attributes from the list. Free typing is disabled for this engine."
                              : "Write the timbre, age, warmth and delivery you want."}
                          </p>
                        </div>
                        {choicesOnly && attributeLanguages.length > 1 && (
                          <SegmentedControl
                            size="sm"
                            ariaLabel="Attribute language"
                            value={omniLang}
                            onChange={(next) => {
                              const lang = next === "zh" ? "zh" : "en";
                              setOmniLang(lang);
                              setPromptText("");
                            }}
                            options={[
                              { value: "en", label: "EN" },
                              { value: "zh", label: "ZH" },
                            ]}
                          />
                        )}
                      </div>

                      {!choicesOnly && presets.length > 0 && (
                        <div className="flex flex-wrap gap-1.5">
                          {presets.map((preset) => (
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
                      )}

                      <TagPromptInput
                        id="designer-prompt"
                        value={promptText}
                        onChange={handlePromptChange}
                        groups={attributeGroups}
                        groupLabels={groupLabels}
                        separator={separator}
                        rows={4}
                        mode={choicesOnly ? "choices_only" : "free_text"}
                        exclusiveGroups={exclusiveGroups}
                        warnUnknown={false}
                        onSurpriseMe={choicesOnly ? surpriseMe : undefined}
                        surpriseLabel="Surprise me"
                        attributesLabel="Add attribute"
                        placeholder={
                          choicesOnly
                            ? undefined
                            : "Describe the voice, for example: warm mid-range narrator, slow and steady, gentle humor."
                        }
                      />
                    </div>

                    {/* Preview text */}
                    <div className="space-y-1.5">
                      <label
                        htmlFor="designer-sample-text"
                        className="block text-xs font-medium text-[var(--c-ink)]"
                      >
                        Preview text
                      </label>
                      <Textarea
                        id="designer-sample-text"
                        rows={3}
                        value={sampleText}
                        onChange={(event) => handleSampleTextChange(event.target.value)}
                        placeholder="The sentence the takes will read aloud..."
                      />
                      <p className="text-[10.5px] text-[var(--c-ink-3)]">
                        Uses the shared global Language and Speech Speed.
                      </p>
                    </div>

                    {/* Takes */}
                    <div className="space-y-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          variant="primary"
                          disabled={generating || !builtInstruct}
                          onClick={() => void handleGenerateTakes(3)}
                        >
                          {generating ? (
                            <Loader2 className="h-4 w-4 animate-spin" />
                          ) : (
                            <Wand2 className="h-4 w-4" />
                          )}
                          {generating ? "Generating..." : "Generate takes"}
                        </Button>
                        <Button
                          variant="secondary"
                          disabled={generating || !builtInstruct}
                          onClick={() => void handleGenerateTakes(1)}
                        >
                          <Plus className="h-4 w-4" />
                          New take
                        </Button>
                        <span className="text-[11px] text-[var(--c-ink-3)]">
                          Draft - may vary until locked
                        </span>
                      </div>

                      {takes.length > 0 && (
                        <div className="grid gap-2 sm:grid-cols-3">
                          {takes.map((take, index) => {
                            const active = selectedTakeId === take.take_id;
                            const playing = playingTakeId === take.take_id;
                            return (
                              <div
                                key={take.take_id}
                                role="button"
                                tabIndex={0}
                                aria-pressed={active}
                                onClick={() => setSelectedTakeId(take.take_id)}
                                onKeyDown={(event) => {
                                  if (event.key === "Enter" || event.key === " ") {
                                    event.preventDefault();
                                    setSelectedTakeId(take.take_id);
                                  }
                                }}
                                className={cn(
                                  "flex cursor-pointer flex-col gap-2 rounded-md border p-3 text-left transition-colors ds-focus",
                                  active
                                    ? "border-[var(--c-accent)] bg-[var(--c-accent-soft)]"
                                    : "border-[var(--c-border)] hover:border-[var(--c-border-strong)]",
                                )}
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <span className="text-xs font-medium text-[var(--c-ink)]">
                                    Take {index + 1}
                                  </span>
                                  <button
                                    type="button"
                                    onClick={(event) => {
                                      event.stopPropagation();
                                      toggleTakeAudio(take);
                                    }}
                                    aria-label={
                                      playing
                                        ? `Stop take ${index + 1}`
                                        : `Play take ${index + 1}`
                                    }
                                    title={playing ? "Stop take" : "Play take"}
                                    className="flex h-7 w-7 items-center justify-center rounded-full bg-[var(--c-primary)] text-[var(--c-primary-ink)] transition-colors hover:bg-[var(--c-primary-hover)] cursor-pointer ds-focus"
                                  >
                                    {playing ? (
                                      <Square className="h-2.5 w-2.5 fill-current" />
                                    ) : (
                                      <Play className="h-3 w-3 fill-current" />
                                    )}
                                  </button>
                                </div>
                                <div className="flex items-center justify-between gap-2 text-[10.5px] text-[var(--c-ink-3)]">
                                  <span className="inline-flex items-center gap-1 tabular-nums">
                                    <Clock className="h-3 w-3" />
                                    {take.duration_seconds.toFixed(1)}s
                                  </span>
                                  <span className="rounded-full border border-[var(--c-border)] px-1.5 font-mono">
                                    seed {take.seed}
                                  </span>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>

                    {/* Lock & save */}
                    <div className="space-y-2.5 rounded-lg border border-[var(--c-border)] bg-[var(--c-elevated)]/40 p-3.5">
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
                          onChange={(event) => setName(event.target.value)}
                          placeholder="e.g. Warm Documentary Narrator"
                        />
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          variant="secondary"
                          disabled={locking || !builtInstruct}
                          onClick={() => void handleLock(false)}
                        >
                          {locking ? "Locking..." : "Lock & Save"}
                        </Button>
                        {onUseVoice && (
                          <Button
                            variant="primary"
                            disabled={locking || !builtInstruct}
                            onClick={() => void handleLock(true)}
                          >
                            Save & Use
                          </Button>
                        )}
                      </div>
                      <p className="text-[11px] leading-relaxed text-[var(--c-ink-3)]">
                        {consistencyExplanation}
                      </p>
                      {anchorUpgrade?.variant_name && (
                        <button
                          type="button"
                          onClick={() => navigate("/models")}
                          className="text-[11px] font-medium text-[var(--c-accent)] hover:underline cursor-pointer ds-focus"
                        >
                          Install {anchorUpgrade.variant_name} to lock a reference clip
                        </button>
                      )}
                    </div>

                    {/* Saved voice history */}
                    {selectedDesign && (
                      <div className="space-y-2 border-t border-[var(--c-border)] pt-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-[11px] font-medium uppercase tracking-wider text-[var(--c-ink-3)]">
                            Takes history
                          </span>
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => void handleDuplicateDesign(selectedDesign)}
                          >
                            <Copy className="h-3.5 w-3.5" />
                            Duplicate and edit
                          </Button>
                        </div>
                        {(selectedDesign.takes_history ?? []).length === 0 ? (
                          <p className="text-[11px] text-[var(--c-ink-3)]">
                            No takes saved with this voice yet.
                          </p>
                        ) : (
                          <ul className="space-y-1">
                            {(selectedDesign.takes_history ?? []).map((take, index) => {
                              const seed =
                                typeof take.seed === "number" ? take.seed : null;
                              const duration =
                                typeof take.duration_seconds === "number"
                                  ? take.duration_seconds
                                  : null;
                              return (
                                <li
                                  key={`${index}-${seed ?? "take"}`}
                                  className="flex items-center justify-between gap-2 rounded-md border border-[var(--c-border)] px-2.5 py-1.5 text-[11px] text-[var(--c-ink-2)]"
                                >
                                  <span>Take {index + 1}</span>
                                  <span className="flex items-center gap-2 font-mono text-[10.5px] text-[var(--c-ink-3)]">
                                    {seed !== null && <span>seed {seed}</span>}
                                    {duration !== null && (
                                      <span>{duration.toFixed(1)}s</span>
                                    )}
                                  </span>
                                </li>
                              );
                            })}
                          </ul>
                        )}
                      </div>
                    )}

                    {formError && <Alert tone="danger">{formError}</Alert>}
                  </>
                )}
              </div>
            </div>
          </div>
        </div>
      </Modal>

      <Modal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        title="Voice Designer settings"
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
