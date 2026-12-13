import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { ArrowLeft, ArrowRight, Check, Clock, Loader2, Play, Plus, Square, Wand2 } from "lucide-react";
import {
  api,
  type DesignedTakeItem,
  type DesignedVoiceRecord,
  type EngineDesignSpec,
  type EngineDesignVariantSpec,
  type ProviderDescriptor,
} from "../../api/client";
import {
  Alert,
  Button,
  IconButton,
  Input,
  LoadingState,
  Modal,
  ModalFooter,
  SegmentedControl,
  Textarea,
  ToggleChip,
  cn,
  useDialog,
} from "../ui";
import { TagPromptInput } from "./TagPromptInput";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";

const DEFAULT_SAMPLE_TEXT =
  "Chapter One. A gentle breeze moved across the harbor as dawn broke.";

export const DESIGN_STEPS = ["Describe", "Audition", "Save"] as const;

const TOUCH_TARGET = "min-h-[44px] sm:min-h-0";

const OMNIVOICE_GROUP_LABELS: Record<string, string> = {
  gender: "Gender",
  age: "Age",
  pitch: "Pitch",
  accent: "Accent",
  style: "Delivery Style",
  dialect: "Dialect",
};

interface FieldErrors {
  name?: string;
  prompt?: string;
  seed?: string;
  general?: string;
}

interface DraftBaseline {
  name: string;
  instruct: string;
  seed: string;
}

/** Map the prompt's attribute tokens back to their schema groups. */
function attributesFromPrompt(
  prompt: string,
  groups: Record<string, string[]>,
  separator: string,
): Record<string, string> {
  const tokens = prompt
    .split(separator.trim() || ",")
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

function readNumber(record: Record<string, unknown>, key: string): number | null {
  const value = record[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export interface ModelVoiceDesignerModalProps {
  open: boolean;
  onClose: () => void;
  /** The one engine this designer belongs to. There is no engine picker. */
  provider: ProviderDescriptor | null;
  /** Load an existing designed voice into the editor. */
  initialVoice?: DesignedVoiceRecord | null;
  onSaved?: (voice: DesignedVoiceRecord) => void;
  onUseVoice?: (voiceId: string, displayName: string) => void;
}

/**
 * Model-specific Voice Designer.
 *
 * The engine is fixed by the caller, so this surface only asks for what that
 * engine needs: a closed attribute set for OmniVoice or free prose with
 * suggestions for Qwen3 and Breeze. It follows three calm steps (describe,
 * audition, name and save), keeps takes in one plain list, and exposes seeds
 * plus the reference anchor upgrade path for reproducible voices.
 *
 * Accessibility is built in: visible labels, a focus-trapped picker, keyboard
 * take navigation, tied validation messages, a polite live region, 44px
 * mobile targets, and reduced-motion friendly transitions.
 */
export function ModelVoiceDesignerModal({
  open,
  onClose,
  provider,
  initialVoice = null,
  onSaved,
  onUseVoice,
}: ModelVoiceDesignerModalProps) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();
  const { values: settingValues } = useSettings();

  const [step, setStep] = useState(0);
  const [name, setName] = useState(initialVoice?.name ?? "");
  const [promptText, setPromptText] = useState(initialVoice?.instruct ?? "");
  const [omniLang, setOmniLang] = useState<"en" | "zh">(
    initialVoice?.language_mode === "zh" ? "zh" : "en",
  );
  const [sampleText, setSampleText] = useState(DEFAULT_SAMPLE_TEXT);
  const [seedInput, setSeedInput] = useState(
    initialVoice?.seed != null ? String(initialVoice.seed) : "",
  );
  const [takes, setTakes] = useState<DesignedTakeItem[]>([]);
  const [selectedTakeId, setSelectedTakeId] = useState<string | null>(null);
  const [playingTakeId, setPlayingTakeId] = useState<string | null>(null);
  const [variantId, setVariantId] = useState("");
  const [savedVoiceId, setSavedVoiceId] = useState<string | undefined>(
    initialVoice?.id ?? undefined,
  );
  const [generating, setGenerating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [statusMessage, setStatusMessage] = useState("");
  const [errors, setErrors] = useState<FieldErrors>({});
  const [anchorUpgrade, setAnchorUpgrade] = useState<{
    engine_id: string;
    variant_id: string;
    variant_name: string;
  } | null>(null);
  const [baseline, setBaseline] = useState<DraftBaseline>({
    name: initialVoice?.name ?? "",
    instruct: initialVoice?.instruct ?? "",
    seed: initialVoice?.seed != null ? String(initialVoice.seed) : "",
  });

  const takeAudioRef = useRef<HTMLAudioElement | null>(null);
  const takeRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const appLanguage = String(settingValues.language || "en-US");
  const appSpeed = typeof settingValues.speed === "number" ? settingValues.speed : 1.0;

  const { data: schemaData } = useQuery({
    queryKey: ["designed-voices-schema"],
    queryFn: api.getDesignSchema,
    enabled: open && Boolean(provider),
    staleTime: 300_000,
  });

  const engineSpec: EngineDesignSpec | null =
    provider && schemaData?.engines ? schemaData.engines[provider.id] ?? null : null;

  const designVariants = useMemo(() => {
    if (!provider) return [];
    const specById = new Map((engineSpec?.variants ?? []).map((variant) => [variant.id, variant]));
    const fromProvider = (provider.variants ?? [])
      .filter(
        (variant) =>
          variant.installed &&
          variant.ready &&
          (variant.capabilities ?? []).includes("voice_design"),
      )
      .filter((variant) => specById.size === 0 || specById.has(variant.id))
      .map((variant) => ({ id: variant.id, name: variant.name || variant.id }));
    if (fromProvider.length > 0) return fromProvider;
    return (engineSpec?.variants ?? [])
      .filter((variant) => variant.installed && variant.ready)
      .map((variant) => ({ id: variant.id, name: variant.name || variant.id }));
  }, [provider, engineSpec]);

  useEffect(() => {
    setVariantId((prev) =>
      prev && designVariants.some((variant) => variant.id === prev)
        ? prev
        : designVariants[0]?.id ?? "",
    );
  }, [designVariants]);

  useEffect(() => {
    if (!open || !initialVoice?.variant_id) return;
    if (designVariants.some((variant) => variant.id === initialVoice.variant_id)) {
      setVariantId(initialVoice.variant_id);
    }
  }, [open, initialVoice?.variant_id, designVariants]);

  useEffect(() => {
    if (!open) {
      stopTakeAudio();
      return;
    }
    const nextName = initialVoice?.name ?? "";
    const nextInstruct = initialVoice?.instruct ?? "";
    const nextSeed = initialVoice?.seed != null ? String(initialVoice.seed) : "";
    setStep(0);
    setName(nextName);
    setPromptText(nextInstruct);
    setSeedInput(nextSeed);
    setOmniLang(initialVoice?.language_mode === "zh" ? "zh" : "en");
    setSampleText(DEFAULT_SAMPLE_TEXT);
    setTakes([]);
    setSelectedTakeId(null);
    setPlayingTakeId(null);
    setGenerating(false);
    setSaving(false);
    setStatusMessage("");
    setErrors({});
    setAnchorUpgrade(null);
    setSavedVoiceId(initialVoice?.id ?? undefined);
    setBaseline({ name: nextName, instruct: nextInstruct, seed: nextSeed });
    // Reload only when the designer opens for an engine; a parent refreshing
    // `initialVoice` after a save must not clear the saved status or anchor
    // upgrade notice.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, provider?.id]);

  useEffect(() => {
    return () => {
      stopTakeAudio();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const choicesOnly = engineSpec?.mode === "attributes_only";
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

  const activeVariant =
    engineSpec?.variants?.find((variant) => variant.id === variantId) ?? null;
  const anchorVariantId =
    activeVariant?.anchor_variant_id || engineSpec?.anchor_variant_id || "";
  const anchorVariantName =
    variantString(activeVariant, "anchor_variant_name") ||
    engineSpec?.variants?.find((variant) => variant.id === anchorVariantId)?.name ||
    "";
  const anchorVariantInstalled = Boolean(
    anchorVariantId &&
      ((provider?.variants ?? []).some(
        (variant) => variant.id === anchorVariantId && variant.installed,
      ) ||
        (engineSpec?.variants ?? []).some(
          (variant) => variant.id === anchorVariantId && variant.installed,
        )),
  );
  const supportsAnchor = Boolean(
    activeVariant?.supports_reference_anchor ?? engineSpec?.supports_reference_anchor,
  );

  const builtInstruct = promptText.trim();
  const selectedTake = takes.find((take) => take.take_id === selectedTakeId) ?? null;
  const selectedTakeIndex = selectedTake
    ? takes.findIndex((take) => take.take_id === selectedTake.take_id)
    : -1;
  const parsedSeed = /^\d+$/.test(seedInput.trim()) ? Number(seedInput.trim()) : null;
  const noInstalledDesignModel =
    Boolean(schemaData && engineSpec) && designVariants.length === 0;
  const saveIsPrimary = step === DESIGN_STEPS.length - 1 || Boolean(initialVoice);
  const dirty =
    takes.length > 0 ||
    name !== baseline.name ||
    promptText !== baseline.instruct ||
    seedInput !== baseline.seed;

  const isEditing = Boolean(initialVoice);

  const canReachStep = (targetStep: number): boolean => {
    if (noInstalledDesignModel || !engineSpec) return false;
    if (isEditing) return targetStep >= 0 && targetStep < DESIGN_STEPS.length;
    if (targetStep === 0) return true;
    if (!builtInstruct) return false;
    if (targetStep === 1) return true;
    return targetStep === 2 && (takes.length > 0 || Boolean(savedVoiceId));
  };

  const goToStep = (targetStep: number) => {
    if (targetStep === step || !canReachStep(targetStep)) return;
    if (targetStep === 1 && seedInput.trim() && parsedSeed === null) {
      setErrors((prev) => ({
        ...prev,
        seed: "Use a whole number of 0 or higher, or leave the seed empty.",
      }));
      return;
    }
    setErrors((prev) => ({ ...prev, general: undefined }));
    setStep(targetStep);
  };

  const consistencyExplanation =
    supportsAnchor && anchorVariantInstalled
      ? `Saves a reference clip with ${anchorVariantName || "the anchor model"} so this voice sounds identical every time.`
      : supportsAnchor
        ? `Saves a fixed seed now. Install ${anchorVariantName || "the anchor model"} for a reference clip.`
        : "Saves a fixed seed so this voice sounds identical every time.";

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

  const selectTake = (take: DesignedTakeItem) => {
    setSelectedTakeId(take.take_id);
    setSeedInput(String(take.seed));
    setErrors((prev) => ({ ...prev, seed: undefined }));
  };

  const handleTakeKeyDown = (
    event: React.KeyboardEvent<HTMLButtonElement>,
    index: number,
  ) => {
    if (takes.length === 0) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const delta = event.key === "ArrowDown" ? 1 : -1;
      const next = (index + delta + takes.length) % takes.length;
      selectTake(takes[next]);
      takeRefs.current[next]?.focus();
      return;
    }
    if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      const next = event.key === "Home" ? 0 : takes.length - 1;
      selectTake(takes[next]);
      takeRefs.current[next]?.focus();
      return;
    }
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      selectTake(takes[index]);
      toggleTakeAudio(takes[index]);
    }
  };

  const handleLanguageChange = (next: string) => {
    setOmniLang(next === "zh" ? "zh" : "en");
    setPromptText("");
    setTakes([]);
    setSelectedTakeId(null);
    stopTakeAudio();
    setStatusMessage("");
    setErrors((prev) => ({ ...prev, prompt: undefined }));
  };

  const handlePromptChange = (next: string) => {
    setPromptText(next);
    setErrors((prev) => ({ ...prev, prompt: undefined }));
    setStatusMessage("");
    if (takes.length > 0) {
      setTakes([]);
      setSelectedTakeId(null);
      stopTakeAudio();
    }
  };

  const handleSampleTextChange = (next: string) => {
    setSampleText(next);
    setStatusMessage("");
    if (takes.length > 0) {
      setTakes([]);
      setSelectedTakeId(null);
      stopTakeAudio();
    }
  };

  const surpriseMe = () => {
    const picks: string[] = [];
    for (const [, options] of Object.entries(attributeGroups)) {
      if (!options.length) continue;
      picks.push(options[Math.floor(Math.random() * options.length)]);
    }
    if (picks.length === 0) return;
    handlePromptChange(picks.join(separator));
    if (!name.trim()) setName("Designed voice");
  };

  const handleGenerateTakes = async (count: number) => {
    const problems: FieldErrors = {};
    if (!builtInstruct) {
      problems.prompt = choicesOnly
        ? "Add at least one attribute before generating takes."
        : "Describe the voice before generating takes.";
    }
    if (seedInput.trim() && parsedSeed === null) {
      problems.seed = "Use a whole number of 0 or higher, or leave the seed empty.";
    }
    if (!engineSpec) {
      problems.general = "This model does not support voice design.";
    } else if (!variantId) {
      problems.general = `Install the voice design weights for ${provider?.name ?? "this model"} first.`;
    }
    if (Object.keys(problems).length > 0) {
      setErrors(problems);
      setStatusMessage("");
      return;
    }

    setErrors({});
    setGenerating(true);
    setStatusMessage("Generating takes...");
    try {
      const res = await api.generateDesignedTakes({
        text: sampleText.trim() || DEFAULT_SAMPLE_TEXT,
        instruct: builtInstruct,
        engine_id: provider!.id,
        variant_id: variantId || undefined,
        language: appLanguage,
        speed: appSpeed,
        count,
        seeds: parsedSeed !== null ? [parsedSeed] : undefined,
      });
      const next = count === 1 ? [...takes, ...res.takes] : res.takes;
      setTakes(next);
      const first = res.takes[0]?.take_id ?? null;
      setSelectedTakeId(first);
      if (res.takes[0]) setSeedInput(String(res.takes[0].seed));
      setStatusMessage(
        next.length === 1 ? "1 take ready" : `${next.length} takes ready`,
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "Could not generate takes";
      setErrors({ general: message });
      setStatusMessage(`Take generation failed: ${message}`);
      toastError("Could not generate takes", { description: message });
    } finally {
      setGenerating(false);
    }
  };

  const handleSave = async (useAfter: boolean) => {
    const problems: FieldErrors = {};
    if (!name.trim()) problems.name = "Enter a name for this voice.";
    if (!builtInstruct) {
      problems.prompt = choicesOnly
        ? "Add at least one attribute before saving."
        : "Describe the voice before saving.";
    }
    if (seedInput.trim() && parsedSeed === null) {
      problems.seed = "Use a whole number of 0 or higher, or leave the seed empty.";
    }
    if (!engineSpec) {
      problems.general = "This model does not support voice design.";
    } else if (!variantId) {
      problems.general = `Install the voice design weights for ${provider?.name ?? "this model"} first.`;
    }
    if (Object.keys(problems).length > 0) {
      setErrors(problems);
      // The single-page edit view has no steps to jump to, so it only shows
      // the inline error and moves focus to the field that needs attention.
      if (!isEditing) {
        if (problems.name) setStep(2);
        else if (problems.prompt || problems.seed) setStep(0);
      }
      if (typeof document !== "undefined") {
        const targetId = problems.name
          ? "designer-voice-name"
          : problems.seed
            ? "designer-seed"
            : "designer-prompt";
        window.requestAnimationFrame(() => {
          document.getElementById(targetId)?.focus();
        });
      }
      return;
    }

    setErrors({});
    setSaving(true);
    setStatusMessage("Saving voice...");
    try {
      const res = await api.lockDesignedVoice({
        name: name.trim(),
        instruct: builtInstruct,
        engine_id: provider!.id,
        seed: parsedSeed,
        language_mode: choicesOnly ? attributeLangKey : "en",
        attributes: choicesOnly
          ? attributesFromPrompt(promptText, attributeGroups, separator)
          : undefined,
        voice_id: savedVoiceId,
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
      await queryClient.invalidateQueries({ queryKey: ["designed-voices", provider!.id] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      setSavedVoiceId(res.voice.id);
      setName(res.voice.name);
      setPromptText(res.voice.instruct);
      setBaseline({
        name: res.voice.name,
        instruct: res.voice.instruct,
        seed: parsedSeed !== null ? String(parsedSeed) : "",
      });
      setTakes([]);
      setSelectedTakeId(null);
      stopTakeAudio();
      setAnchorUpgrade(res.anchor_upgrade_available ?? null);
      setStatusMessage("Voice saved");
      success(`Saved "${res.voice.name}".`);
      onSaved?.(res.voice);
      if (useAfter && onUseVoice) {
        onUseVoice(`design:${res.voice.id}`, res.voice.name);
        onClose();
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to save the voice";
      setErrors({ general: message });
      setStatusMessage("Voice save failed");
      toastError("Could not save the voice", { description: message });
    } finally {
      setSaving(false);
    }
  };

  const requestClose = async () => {
    if (!dirty) {
      stopTakeAudio();
      onClose();
      return;
    }
    const ok = await confirm({
      title: "Discard this voice draft?",
      description: "The current description and takes will be lost.",
      confirmLabel: "Discard",
      destructive: true,
    });
    if (!ok) return;
    stopTakeAudio();
    onClose();
  };

  if (!provider) return null;

  const stepIndicator = (
    <nav aria-label="Design steps" className="w-full">
      <ol className="flex items-center gap-2">
        {DESIGN_STEPS.map((label, index) => {
          const state = index < step ? "done" : index === step ? "current" : "todo";
          const clickable = canReachStep(index);
          return (
            <li key={label} className="flex min-w-0 flex-1 items-center gap-2">
              <button
                type="button"
                disabled={!clickable}
                aria-current={state === "current" ? "step" : undefined}
                onClick={() => goToStep(index)}
                className={cn(
                  "flex min-h-[44px] min-w-[44px] items-center gap-2 rounded-md px-1 text-left transition-colors ds-focus motion-reduce:transition-none sm:min-h-0 sm:min-w-0",
                  clickable ? "cursor-pointer" : "cursor-default opacity-60",
                )}
              >
                <span
                  className={cn(
                    "flex h-6 w-6 shrink-0 items-center justify-center rounded-full border text-[11px] font-medium tabular-nums",
                    state === "current" &&
                      "border-[var(--c-accent)] bg-[var(--c-accent-soft)] text-[var(--c-accent)]",
                    state === "done" &&
                      "border-[var(--c-accent)] bg-[var(--c-accent-soft)] text-[var(--c-accent)]",
                    state === "todo" &&
                      "border-[var(--c-border)] text-[var(--c-ink-3)]",
                  )}
                >
                  {state === "done" ? (
                    <Check className="h-3 w-3" aria-hidden="true" />
                  ) : (
                    index + 1
                  )}
                </span>
                <span
                  className={cn(
                    "truncate text-[11px]",
                    state === "current"
                      ? "font-medium text-[var(--c-ink)]"
                      : "text-[var(--c-ink-3)]",
                  )}
                >
                  {label}
                </span>
              </button>
              {index < DESIGN_STEPS.length - 1 && (
                <span
                  aria-hidden="true"
                  className={cn(
                    "h-px min-w-3 flex-1",
                    index < step ? "bg-[var(--c-accent)]/45" : "bg-[var(--c-border)]",
                  )}
                />
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );

  const stepDescribe = (
    <section aria-labelledby="designer-prompt-label" className="space-y-4">
      <div className="space-y-1">
        {choicesOnly ? (
          <h4
            id="designer-prompt-label"
            className="text-sm font-semibold text-[var(--c-ink)]"
          >
            Voice attributes
          </h4>
        ) : (
          <label
            id="designer-prompt-label"
            htmlFor="designer-prompt"
            className="block text-sm font-semibold text-[var(--c-ink)]"
          >
            Voice description
          </label>
        )}
        <p className="text-xs leading-relaxed text-[var(--c-ink-2)]">
          {choicesOnly
            ? "Pick one value from each attribute group. Free typing is off for this model."
            : "Write the timbre, age, warmth and delivery you want."}
        </p>
      </div>

      {choicesOnly && attributeLanguages.length > 1 && (
        <div
          role="group"
          aria-labelledby="designer-language-label"
          className="flex flex-wrap items-center gap-3 py-1"
        >
          <span
            id="designer-language-label"
            className="text-xs font-medium text-[var(--c-ink)]"
          >
            Attribute language
          </span>
          <SegmentedControl
            size="sm"
            ariaLabel="Attribute language"
            value={omniLang}
            onChange={handleLanguageChange}
            options={[
              { value: "en", label: "EN" },
              { value: "zh", label: "ZH" },
            ]}
            className="max-w-[11rem]"
          />
        </div>
      )}

      {!choicesOnly && presets.length > 0 && (
        <div
          className="flex flex-wrap gap-1.5"
          role="group"
          aria-label="Suggested descriptions"
        >
          {presets.map((preset) => (
            <ToggleChip
              key={preset.id}
              active={promptText.trim() === preset.prompt}
              ariaLabel={`Use preset ${preset.label}`}
              className="min-h-[44px] sm:min-h-0 motion-reduce:transition-none"
              onClick={() => {
                handlePromptChange(preset.prompt);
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
        labelId="designer-prompt-label"
        describedBy={errors.prompt ? "designer-prompt-error" : undefined}
        invalid={Boolean(errors.prompt)}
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
      {errors.prompt && (
        <p id="designer-prompt-error" className="text-xs text-[var(--c-danger)]">
          {errors.prompt}
        </p>
      )}

      <div className="space-y-1.5 border-t border-[var(--c-border)] pt-4">
        <label
          htmlFor="designer-seed"
          className="block text-xs font-medium text-[var(--c-ink)]"
        >
          Seed (optional)
        </label>
        <Input
          id="designer-seed"
          inputMode="numeric"
          pattern="[0-9]*"
          value={seedInput}
          onChange={(event) => {
            setSeedInput(event.target.value);
            setErrors((prev) => ({ ...prev, seed: undefined }));
          }}
          aria-invalid={Boolean(errors.seed) || undefined}
          aria-describedby={errors.seed ? "designer-seed-error" : "designer-seed-help"}
          placeholder="Random"
        />
        {errors.seed ? (
          <p id="designer-seed-error" className="text-xs text-[var(--c-danger)]">
            {errors.seed}
          </p>
        ) : (
          <p id="designer-seed-help" className="text-[10.5px] text-[var(--c-ink-3)]">
            Reuse a take seed to reproduce it exactly.
          </p>
        )}
      </div>
    </section>
  );

  const stepAudition = (
    <section aria-labelledby="designer-takes-label" className="space-y-4">
      <div className="space-y-1">
        <h4
          id="designer-takes-label"
          className="text-sm font-semibold text-[var(--c-ink)]"
        >
          Audition takes
        </h4>
        <p className="text-xs leading-relaxed text-[var(--c-ink-2)]">
          Listen to a few versions, then pick the one you want to keep.
        </p>
      </div>

      <div className="space-y-1.5">
        <label
          htmlFor="designer-sample-text"
          className="block text-xs font-medium text-[var(--c-ink)]"
        >
          Preview text
        </label>
        <Textarea
          id="designer-sample-text"
          rows={2}
          value={sampleText}
          onChange={(event) => handleSampleTextChange(event.target.value)}
          placeholder="The sentence the takes will read aloud..."
        />
        <p className="text-[10.5px] text-[var(--c-ink-3)]">
          Uses the shared Language and Speech Speed settings.
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant={takes.length === 0 ? "primary" : "secondary"}
          disabled={generating || !builtInstruct}
          onClick={() => void handleGenerateTakes(3)}
          className={TOUCH_TARGET}
        >
          {generating ? (
            <Loader2
              className="h-4 w-4 animate-spin motion-reduce:animate-none"
              aria-hidden="true"
            />
          ) : (
            <Wand2 className="h-4 w-4" aria-hidden="true" />
          )}
          {generating ? "Generating..." : "Generate takes"}
        </Button>
        <Button
          variant="secondary"
          disabled={generating || !builtInstruct}
          onClick={() => void handleGenerateTakes(1)}
          className={TOUCH_TARGET}
        >
          <Plus className="h-4 w-4" aria-hidden="true" />
          New take
        </Button>
        <span className="text-[11px] text-[var(--c-ink-3)]">
          Drafts may vary until saved.
        </span>
      </div>

      <p
        role="status"
        aria-live="polite"
        aria-atomic="true"
        className="min-h-[1.25rem] text-xs text-[var(--c-ink-2)]"
      >
        {statusMessage}
      </p>

      {takes.length === 0 ? (
        <p className="text-xs text-[var(--c-ink-3)]">
          {isEditing
            ? "Keep your existing voice parameters, or generate new takes to re-audition."
            : "No takes yet. Generate a few to compare them here."}
        </p>
      ) : (
        <div
          role="listbox"
          aria-label="Audition takes"
          aria-orientation="vertical"
          className="divide-y divide-[var(--c-border)] border-y border-[var(--c-border)]"
        >
          {takes.map((take, index) => {
            const selected = selectedTakeId === take.take_id;
            const playing = playingTakeId === take.take_id;
            return (
              <div
                key={take.take_id}
                role="presentation"
                className="flex items-center gap-2 py-1"
              >
                <button
                  type="button"
                  role="option"
                  aria-selected={selected}
                  aria-current={selected ? "true" : undefined}
                  tabIndex={
                    selected || (selectedTakeId === null && index === 0) ? 0 : -1
                  }
                  ref={(node) => {
                    takeRefs.current[index] = node;
                  }}
                  onClick={() => selectTake(take)}
                  onKeyDown={(event) => handleTakeKeyDown(event, index)}
                  className={cn(
                    "flex min-h-[44px] min-w-0 flex-1 cursor-pointer items-center gap-3 rounded-md px-2 py-2 text-left transition-colors ds-focus motion-reduce:transition-none",
                    selected
                      ? "bg-[var(--c-active)] text-[var(--c-ink)]"
                      : "text-[var(--c-ink-2)] hover:bg-[var(--c-hover)]",
                  )}
                >
                  <span
                    aria-hidden="true"
                    className={cn(
                      "inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full border text-[11px] font-semibold",
                      selected
                        ? "border-[var(--c-ink-2)] text-[var(--c-ink)]"
                        : "border-[var(--c-border-strong)] text-[var(--c-ink-3)]",
                    )}
                  >
                    {selected ? <Check className="h-3 w-3" /> : index + 1}
                  </span>
                  <span className="min-w-0 space-y-0.5">
                    <span className="block text-[13px] font-medium text-[var(--c-ink)]">
                      Take {index + 1}
                    </span>
                    <span className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--c-ink-3)]">
                      <span className="inline-flex items-center gap-1 tabular-nums">
                        <Clock className="h-3 w-3" aria-hidden="true" />
                        {take.duration_seconds.toFixed(1)}s
                      </span>
                      <span className="font-mono">seed {take.seed}</span>
                      {selected && (
                        <span className="font-medium text-[var(--c-ink-2)]">
                          Selected
                        </span>
                      )}
                    </span>
                  </span>
                </button>
                <IconButton
                  title={playing ? `Stop take ${index + 1}` : `Play take ${index + 1}`}
                  aria-label={
                    playing ? `Stop take ${index + 1}` : `Play take ${index + 1}`
                  }
                  onClick={() => toggleTakeAudio(take)}
                  className="min-h-[44px] min-w-[44px] shrink-0 transition-colors sm:min-h-0 sm:min-w-0 motion-reduce:transition-none"
                >
                  {playing ? (
                    <Square className="h-3 w-3 fill-current" aria-hidden="true" />
                  ) : (
                    <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
                  )}
                </IconButton>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={`Use take ${index + 1}`}
                  onClick={() => selectTake(take)}
                  className="min-h-[44px] shrink-0 sm:min-h-0"
                >
                  Use
                </Button>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );

  const stepSave = (
    <section aria-labelledby="designer-save-label" className="space-y-4">
      <div className="space-y-1">
        <h4
          id="designer-save-label"
          className="text-sm font-semibold text-[var(--c-ink)]"
        >
          Name and save
        </h4>
        <p className="text-xs leading-relaxed text-[var(--c-ink-2)]">
          {consistencyExplanation}
        </p>
      </div>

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
          onChange={(event) => {
            setName(event.target.value);
            setErrors((prev) => ({ ...prev, name: undefined }));
          }}
          aria-invalid={Boolean(errors.name) || undefined}
          aria-describedby={errors.name ? "designer-name-error" : undefined}
          placeholder="e.g. Warm Documentary Narrator"
        />
        {errors.name && (
          <p id="designer-name-error" className="text-xs text-[var(--c-danger)]">
            {errors.name}
          </p>
        )}
      </div>

      <dl className="divide-y divide-[var(--c-border)] rounded-lg border border-[var(--c-border)] px-3.5 text-xs">
        <div className="flex items-baseline justify-between gap-3 py-2">
          <dt className="text-[var(--c-ink-3)]">Model</dt>
          <dd className="truncate text-[var(--c-ink-2)]">{provider.name}</dd>
        </div>
        <div className="flex items-baseline justify-between gap-3 py-2">
          <dt className="shrink-0 text-[var(--c-ink-3)]">Voice prompt</dt>
          <dd className="truncate text-[var(--c-ink-2)]">{builtInstruct || "None"}</dd>
        </div>
        <div className="flex items-baseline justify-between gap-3 py-2">
          <dt className="text-[var(--c-ink-3)]">Take / seed</dt>
          <dd className="truncate font-mono text-[11px] text-[var(--c-ink-2)]">
            {selectedTake
              ? `Take ${selectedTakeIndex + 1} · seed ${selectedTake.seed}`
              : parsedSeed !== null
                ? `seed ${parsedSeed}`
                : "Automatic"}
          </dd>
        </div>
      </dl>

      {anchorUpgrade?.variant_name && (
        <div className="space-y-1.5 border-l-2 border-[var(--c-warning)] pl-3">
          <p className="text-xs font-medium text-[var(--c-ink)]">
            Reference clip upgrade available
          </p>
          <p className="text-[11px] leading-relaxed text-[var(--c-ink-2)]">
            Install {anchorUpgrade.variant_name} to save a reference clip for this voice.
          </p>
          <Button
            size="sm"
            variant="secondary"
            className={TOUCH_TARGET}
            onClick={() => {
              onClose();
              navigate("/models");
            }}
          >
            Install model
          </Button>
        </div>
      )}

      {(initialVoice?.takes_history ?? []).length > 0 && (
        <div className="space-y-1">
          <p className="text-[11px] font-medium uppercase tracking-wider text-[var(--c-ink-3)]">
            Saved takes
          </p>
          <ul className="space-y-1">
            {(initialVoice?.takes_history ?? []).map((take, index) => {
              const seed = readNumber(take, "seed");
              const duration = readNumber(take, "duration_seconds");
              return (
                <li
                  key={`${index}-${seed ?? "take"}`}
                  className="flex items-center justify-between gap-2 text-[11px] text-[var(--c-ink-2)]"
                >
                  <span>Take {index + 1}</span>
                  <span className="font-mono text-[10.5px] text-[var(--c-ink-3)]">
                    {seed !== null ? `seed ${seed}` : ""}
                    {seed !== null && duration !== null ? " - " : ""}
                    {duration !== null ? `${duration.toFixed(1)}s` : ""}
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </section>
  );

  // Editing a saved voice is one calm page: name, prompt (or attributes),
  // seed, then a compact audition row. There are no steps to walk.
  const editView = (
    <div className="space-y-5">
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
          onChange={(event) => {
            setName(event.target.value);
            setErrors((prev) => ({ ...prev, name: undefined }));
          }}
          aria-invalid={Boolean(errors.name) || undefined}
          aria-describedby={errors.name ? "designer-name-error" : undefined}
          placeholder="e.g. Warm Documentary Narrator"
        />
        {errors.name && (
          <p id="designer-name-error" className="text-xs text-[var(--c-danger)]">
            {errors.name}
          </p>
        )}
      </div>

      {stepDescribe}

      <div className="border-t border-[var(--c-border)] pt-4">{stepAudition}</div>

      {errors.general && <Alert tone="danger">{errors.general}</Alert>}
    </div>
  );

  const canGoNext =
    step === 0
      ? Boolean(builtInstruct)
      : step === 1
        ? isEditing || takes.length > 0
        : false;

  return (
    <Modal
      open={open}
      onClose={() => void requestClose()}
      title={
        initialVoice
          ? `Edit "${initialVoice.name}" for ${provider.name}`
          : `Design a voice for ${provider.name}`
      }
      subtitle={`Voices saved here work only with ${provider.name}.`}
      maxWidth="max-w-2xl"
      bodyLayout="fill"
      height="h-[90dvh] md:h-[min(36rem,90dvh)]"
      footer={
        isEditing ? (
          <ModalFooter>
            <Button
              variant="ghost"
              className={TOUCH_TARGET}
              disabled={saving}
              onClick={() => void requestClose()}
            >
              Close
            </Button>
            <Button
              variant="primary"
              disabled={saving || !engineSpec}
              className={TOUCH_TARGET}
              onClick={() => void handleSave(false)}
            >
              {saving && (
                <Loader2
                  className="h-4 w-4 animate-spin motion-reduce:animate-none"
                  aria-hidden="true"
                />
              )}
              {saving ? "Saving..." : "Save changes"}
            </Button>
            {onUseVoice && (
              <Button
                variant="secondary"
                disabled={saving || !engineSpec}
                className={TOUCH_TARGET}
                onClick={() => void handleSave(true)}
              >
                Save & use
              </Button>
            )}
          </ModalFooter>
        ) : (
          <ModalFooter>
            {step > 0 ? (
              <Button
                variant="ghost"
                className={TOUCH_TARGET}
                disabled={saving}
                onClick={() => setStep((current) => Math.max(0, current - 1))}
              >
                <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                Back
              </Button>
            ) : (
              <Button
                variant="ghost"
                className={TOUCH_TARGET}
                onClick={() => void requestClose()}
              >
                Close
              </Button>
            )}
            {step < DESIGN_STEPS.length - 1 ? (
              <Button
                variant="primary"
                className={TOUCH_TARGET}
                disabled={!canGoNext}
                onClick={() => goToStep(step + 1)}
              >
                Next
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
            ) : (
              <>
                {onUseVoice && (
                  <Button
                    variant="secondary"
                    disabled={saving || !engineSpec}
                    className={TOUCH_TARGET}
                    onClick={() => void handleSave(false)}
                  >
                    Save only
                  </Button>
                )}
                <Button
                  variant={saveIsPrimary ? "primary" : "secondary"}
                  disabled={saving || !engineSpec}
                  className={TOUCH_TARGET}
                  onClick={() => void handleSave(true)}
                >
                  {saving && (
                    <Loader2
                      className="h-4 w-4 animate-spin motion-reduce:animate-none"
                      aria-hidden="true"
                    />
                  )}
                  {saving ? "Saving..." : onUseVoice ? "Save & use" : "Save voice"}
                </Button>
              </>
            )}
          </ModalFooter>
        )
      }
    >
      <div className="h-full min-h-0 overflow-y-auto">
        <div className="mx-auto w-full max-w-xl space-y-5 px-5 py-5">
          {!isEditing && !noInstalledDesignModel && engineSpec && (
            <div className="border-b border-[var(--c-border)] pb-4">{stepIndicator}</div>
          )}
          {noInstalledDesignModel ? (
            <div className="space-y-3 py-8 text-center">
              <h4 className="text-sm font-semibold text-[var(--c-ink)]">
                Install a voice design model
              </h4>
              <p className="mx-auto max-w-sm text-xs leading-relaxed text-[var(--c-ink-2)]">
                {provider.name} needs its voice design weights installed before it can
                create a voice.
              </p>
              <Button
                variant="primary"
                className={TOUCH_TARGET}
                onClick={() => navigate("/models")}
              >
                Install model
              </Button>
            </div>
          ) : !schemaData ? (
            <LoadingState label="Loading voice design..." />
          ) : !engineSpec ? (
            <Alert tone="warning" title="Voice design is not available">
              This model does not publish a voice design schema. Choose a design-capable
              model instead.
            </Alert>
          ) : isEditing ? (
            editView
          ) : (
            <>
              {step === 0 && stepDescribe}
              {step === 1 && stepAudition}
              {step === 2 && stepSave}
              {errors.general && <Alert tone="danger">{errors.general}</Alert>}
            </>
          )}
        </div>
      </div>
    </Modal>
  );
}
