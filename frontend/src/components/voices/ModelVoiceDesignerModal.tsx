import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Anchor, Loader2, Pause, Play, Square, Wand2 } from "lucide-react";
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
  PresetButtons,
  SegmentedControl,
  Textarea,
  cn,
  useDialog,
} from "../ui";
import { LanguageSelect } from "./LanguageSelect";
import { TagPromptInput } from "./TagPromptInput";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";

const DEFAULT_SAMPLE_TEXT =
  "Chapter One. A gentle breeze moved across the harbor as dawn broke.";

const TOUCH_TARGET = "min-h-[44px] sm:min-h-0";
const SAVE_AND_USE_LABEL = "Save & use";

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

function isAbortError(err: unknown): boolean {
  return (
    (err instanceof DOMException && err.name === "AbortError") ||
    (err instanceof Error && err.name === "AbortError")
  );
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
 * engine needs: a closed attribute set for OmniVoice, or free prose with
 * presets for Qwen3, VoxCPM 2 and Breeze. It is a calm two-column studio
 * (setup on the left, the generated preview on the right) instead of a
 * scrolling wizard, and the footer always holds Close and Save.
 *
 * Accessibility is built in: visible labels, a focus-trapped picker, tied
 * validation messages, a polite live region, 44px mobile targets, and
 * reduced-motion friendly transitions. Generating the preview can be
 * cancelled from the studio or by closing it, which aborts the HTTP
 * request and asks the backend to stop its worker.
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

  const appLanguage = String(settingValues.language || "en-US");
  const appSpeed = typeof settingValues.speed === "number" ? settingValues.speed : 1.0;

  const [name, setName] = useState(initialVoice?.name ?? "");
  const [promptText, setPromptText] = useState(initialVoice?.instruct ?? "");
  const [omniLang, setOmniLang] = useState<"en" | "zh">(
    initialVoice?.language_mode === "zh" ? "zh" : "en",
  );
  const [language, setLanguage] = useState(appLanguage);
  const [sampleText, setSampleText] = useState(DEFAULT_SAMPLE_TEXT);
  const [seedInput, setSeedInput] = useState(
    initialVoice?.seed != null ? String(initialVoice.seed) : "",
  );
  const [previewTake, setPreviewTake] = useState<DesignedTakeItem | null>(null);
  const [playingPreview, setPlayingPreview] = useState(false);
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
  const abortControllerRef = useRef<AbortController | null>(null);

  const { data: schemaData } = useQuery({
    queryKey: ["designed-voices-schema"],
    queryFn: api.getDesignSchema,
    enabled: open && Boolean(provider),
    staleTime: 300_000,
  });

  const engineSpec: EngineDesignSpec | null =
    provider && schemaData?.engines ? schemaData.engines[provider.id] ?? null : null;

  const languageOptions = useMemo(() => {
    const supported = (provider?.supported_languages ?? [])
      .filter((item) => Boolean(item.code))
      .map((item) => ({ value: item.code, label: item.label || item.code }));
    return supported.length > 0
      ? supported
      : [{ value: "en-US", label: "English (US)" }];
  }, [provider]);

  const languageSelectOptions = useMemo(
    () => languageOptions.map((option) => ({ code: option.value, label: option.label })),
    [languageOptions],
  );

  const defaultLanguage =
    languageOptions.find((option) => option.value === appLanguage)?.value ??
    languageOptions[0]?.value ??
    appLanguage;

  useEffect(() => {
    setLanguage((prev) =>
      languageOptions.some((option) => option.value === prev) ? prev : defaultLanguage,
    );
  }, [languageOptions, defaultLanguage]);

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
    setName(nextName);
    setPromptText(nextInstruct);
    setSeedInput(nextSeed);
    setOmniLang(initialVoice?.language_mode === "zh" ? "zh" : "en");
    setLanguage(defaultLanguage);
    setSampleText(DEFAULT_SAMPLE_TEXT);
    setPreviewTake(null);
    setPlayingPreview(false);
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
      abortControllerRef.current?.abort();
      abortControllerRef.current = null;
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
  const parsedSeed = /^\d+$/.test(seedInput.trim()) ? Number(seedInput.trim()) : null;
  const noInstalledDesignModel =
    Boolean(schemaData && engineSpec) && designVariants.length === 0;
  const dirty =
    previewTake !== null ||
    name !== baseline.name ||
    promptText !== baseline.instruct ||
    seedInput !== baseline.seed;

  const isEditing = Boolean(initialVoice);
  const canSave = Boolean(name.trim() && builtInstruct && engineSpec && variantId);
  const canGenerate = Boolean(builtInstruct && engineSpec && variantId);

  const stopTakeAudio = () => {
    const audio = takeAudioRef.current;
    if (audio) {
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
      takeAudioRef.current = null;
    }
    setPlayingPreview(false);
  };

  /** Abort the in-flight preview request and stop the backend worker. */
  const cancelActiveGeneration = (notifyServer: boolean) => {
    const controller = abortControllerRef.current;
    if (!controller) return;
    abortControllerRef.current = null;
    controller.abort();
    setGenerating(false);
    setStatusMessage("Preview generation cancelled");
    if (notifyServer) {
      void api.cancelDesignedTakes(provider?.id ?? "").catch(() => undefined);
    }
  };

  const togglePreviewAudio = (take: DesignedTakeItem) => {
    if (playingPreview) {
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
        toastError("Could not play this preview", {
          description: "The preview may have expired. Generate a new one.",
        });
      }
    };
    void audio.play().then(
      () => setPlayingPreview(true),
      () => undefined,
    );
  };

  const handleLanguageChange = (next: string) => {
    setOmniLang(next === "zh" ? "zh" : "en");
    setPromptText("");
    setPreviewTake(null);
    stopTakeAudio();
    setStatusMessage("");
    setErrors((prev) => ({ ...prev, prompt: undefined }));
  };

  const handlePromptChange = (next: string) => {
    setPromptText(next);
    setErrors((prev) => ({ ...prev, prompt: undefined }));
    setStatusMessage("");
    if (previewTake) {
      setPreviewTake(null);
      stopTakeAudio();
    }
  };

  const handleSampleTextChange = (next: string) => {
    setSampleText(next);
    setStatusMessage("");
    if (previewTake) {
      setPreviewTake(null);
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

  const handleGeneratePreview = async () => {
    const problems: FieldErrors = {};
    if (!builtInstruct) {
      problems.prompt = choicesOnly
        ? "Add at least one attribute before generating a preview."
        : "Describe the voice before generating a preview.";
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
    setStatusMessage("Generating preview...");
    const controller = new AbortController();
    abortControllerRef.current = controller;
    try {
      const res = await api.generateDesignedTakes(
        {
          text: sampleText.trim() || DEFAULT_SAMPLE_TEXT,
          instruct: builtInstruct,
          engine_id: provider!.id,
          variant_id: variantId || undefined,
          language: language || appLanguage,
          speed: appSpeed,
          count: 1,
          seeds: parsedSeed !== null ? [parsedSeed] : undefined,
        },
        { signal: controller.signal },
      );
      if (controller.signal.aborted) return;
      const take = res.takes[0] ?? null;
      setPreviewTake(take);
      if (take) {
        setSeedInput(String(take.seed));
        setErrors((prev) => ({ ...prev, seed: undefined }));
      }
      setStatusMessage(take ? "Preview ready" : "No preview returned");
    } catch (err) {
      // Closing the studio or pressing Cancel is not a failure; stay quiet.
      if (controller.signal.aborted || isAbortError(err)) return;
      const message = err instanceof Error ? err.message : "Could not generate the preview";
      setErrors({ general: message });
      setStatusMessage(`Preview generation failed: ${message}`);
      toastError("Could not generate the preview", { description: message });
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
        setGenerating(false);
      }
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
        language: language || appLanguage,
        speed: appSpeed,
        takes_history: previewTake
          ? [
              {
                take_id: previewTake.take_id,
                seed: previewTake.seed,
                duration_seconds: previewTake.duration_seconds,
                variant_id: previewTake.variant_id,
                index: 1,
                created_at: new Date().toISOString(),
              },
            ]
          : undefined,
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
      setPreviewTake(null);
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
    // Closing while a preview is generating must stop the worker right away.
    if (abortControllerRef.current) cancelActiveGeneration(true);
    if (!dirty) {
      stopTakeAudio();
      onClose();
      return;
    }
    const ok = await confirm({
      title: "Discard this voice draft?",
      description: "The current description and preview will be lost.",
      confirmLabel: "Discard",
      destructive: true,
    });
    if (!ok) return;
    stopTakeAudio();
    onClose();
  };

  if (!provider) return null;

  const leftColumn = (
    <div className="space-y-4">
      <div className="space-y-1.5">
        <label
          htmlFor="designer-voice-name"
          className="block text-xs font-medium text-[var(--c-ink)]"
        >
          Name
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

      <div className="grid grid-cols-2 gap-3">
        <div className="min-w-0 space-y-1.5">
          <label
            htmlFor="designer-language"
            className="block text-xs font-medium text-[var(--c-ink)]"
          >
            Language
          </label>
          <LanguageSelect
            id="designer-language"
            value={language}
            onChange={setLanguage}
            options={languageSelectOptions}
            ariaLabel="Voice language"
            className="w-full"
          />
        </div>
        <div className="min-w-0 space-y-1.5">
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
            aria-describedby={errors.seed ? "designer-seed-error" : undefined}
            placeholder="Random"
          />
          {errors.seed && (
            <p id="designer-seed-error" className="text-xs text-[var(--c-danger)]">
              {errors.seed}
            </p>
          )}
        </div>
      </div>

      <section aria-labelledby="designer-prompt-label" className="space-y-2">
        {choicesOnly ? (
          <h4
            id="designer-prompt-label"
            className="text-xs font-medium text-[var(--c-ink)]"
          >
            Voice description
          </h4>
        ) : (
          <label
            id="designer-prompt-label"
            htmlFor="designer-prompt"
            className="block text-xs font-medium text-[var(--c-ink)]"
          >
            Voice description
          </label>
        )}

        {choicesOnly && attributeLanguages.length > 1 && (
          <div
            role="group"
            aria-labelledby="designer-language-label"
            className="flex flex-wrap items-center gap-2"
          >
            <span
              id="designer-language-label"
              className="text-[10.5px] font-medium text-[var(--c-ink-3)]"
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
              className="max-w-[9rem]"
            />
          </div>
        )}

        {choicesOnly ? (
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
          />
        ) : (
          <>
            <Textarea
              id="designer-prompt"
              rows={4}
              value={promptText}
              onChange={(event) => handlePromptChange(event.target.value)}
              aria-labelledby="designer-prompt-label"
              aria-invalid={Boolean(errors.prompt) || undefined}
              aria-describedby={errors.prompt ? "designer-prompt-error" : undefined}
              placeholder="Describe the voice, for example: warm mid-range narrator, slow and steady, gentle humor."
              className="resize-none"
            />
            {presets.length > 0 && (
              <PresetButtons
                ariaLabel="Suggested descriptions"
                presets={presets.map((preset) => ({
                  id: preset.id,
                  label: preset.label,
                  active: promptText.trim() === preset.prompt,
                  ariaLabel: `Use preset ${preset.label}`,
                  onClick: () => {
                    handlePromptChange(preset.prompt);
                    if (!name.trim()) setName(preset.label);
                  },
                }))}
              />
            )}
          </>
        )}
        {errors.prompt && (
          <p id="designer-prompt-error" className="text-xs text-[var(--c-danger)]">
            {errors.prompt}
          </p>
        )}
      </section>
    </div>
  );

  const rightColumn = (
    <div className="space-y-3">
      <section aria-labelledby="designer-preview-label" className="space-y-2">
        <div className="flex items-baseline justify-between gap-2">
          <h4
            id="designer-preview-label"
            className="text-xs font-medium text-[var(--c-ink)]"
          >
            Preview
          </h4>
          <span className="truncate text-[10px] text-[var(--c-ink-3)]">
            Drafts may vary until saved.
          </span>
        </div>

        <div className="space-y-1.5">
          <label
            htmlFor="designer-sample-text"
            className="block text-xs font-medium text-[var(--c-ink)]"
          >
            Sample line
          </label>
          <Textarea
            id="designer-sample-text"
            rows={2}
            value={sampleText}
            onChange={(event) => handleSampleTextChange(event.target.value)}
            placeholder="The sentence the preview will read aloud..."
            className="resize-none"
          />
        </div>

        {generating ? (
          <Button
            variant="secondary"
            onClick={() => cancelActiveGeneration(true)}
            className={cn("w-full", TOUCH_TARGET)}
          >
            <Square className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
            Cancel
          </Button>
        ) : (
          <Button
            variant="accent"
            disabled={!canGenerate}
            onClick={() => void handleGeneratePreview()}
            className={cn("w-full", TOUCH_TARGET)}
          >
            <Wand2 className="h-4 w-4" aria-hidden="true" />
            Generate
          </Button>
        )}

        <p
          role="status"
          aria-live="polite"
          aria-atomic="true"
          className="min-h-[1.25rem] text-xs text-[var(--c-ink-2)]"
        >
          {statusMessage}
        </p>

        {errors.general && (
          <p className="text-xs leading-relaxed text-[var(--c-danger)]">
            {errors.general}
          </p>
        )}

        {previewTake ? (
          <div className="flex items-center gap-2 rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/40 px-2.5 py-2">
            <IconButton
              title={playingPreview ? "Pause preview" : "Play preview"}
              aria-label={playingPreview ? "Pause preview" : "Play preview"}
              onClick={() => togglePreviewAudio(previewTake)}
              className="min-h-[44px] min-w-[44px] shrink-0 rounded-full border border-[var(--c-border)] ds-focus sm:min-h-0 sm:min-w-0 motion-reduce:transition-none"
            >
              {playingPreview ? (
                <Pause className="h-3 w-3 fill-current" aria-hidden="true" />
              ) : (
                <Play className="h-3.5 w-3.5 fill-current" aria-hidden="true" />
              )}
            </IconButton>
            <span className="min-w-0 flex-1">
              <span className="flex items-baseline justify-between gap-2">
                <span className="truncate text-[12.5px] font-medium text-[var(--c-ink)]">
                  Generated preview
                </span>
                <span className="shrink-0 text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                  {previewTake.duration_seconds.toFixed(1)}s
                </span>
              </span>
              <span className="mt-0.5 block text-[10.5px] text-[var(--c-ink-3)]">
                Seed{" "}
                <span className="font-mono text-[var(--c-ink-2)]">{previewTake.seed}</span>
              </span>
            </span>
          </div>
        ) : (
          <p className="rounded-md border border-dashed border-[var(--c-border)] px-3 py-4 text-center text-[11px] leading-relaxed text-[var(--c-ink-3)]">
            {isEditing
              ? "Keep your existing voice parameters, or generate a new preview to re-audition."
              : "No preview yet. Generate one to hear this voice."}
          </p>
        )}

        {supportsAnchor && (previewTake || isEditing) && (
          <div className="flex items-center justify-between gap-2 border-t border-[var(--c-border)] pt-2 text-[10.5px]">
            <span className="inline-flex min-w-0 items-center gap-1.5 text-[var(--c-ink-2)]">
              <Anchor className="h-3 w-3 shrink-0" aria-hidden="true" />
              {anchorVariantInstalled
                ? "Reference clip on save"
                : "Fixed seed on save"}
            </span>
            <span className="truncate text-[var(--c-ink-3)]">
              {anchorVariantName || "Same voice every time"}
            </span>
          </div>
        )}

        {anchorUpgrade?.variant_name && (
          <div className="space-y-1.5 border-l-2 border-[var(--c-warning)] pl-2.5">
            <p className="text-[11px] font-medium text-[var(--c-ink)]">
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

      </section>
    </div>
  );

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
      maxWidth="max-w-3xl"
      bodyLayout="fill"
      height="h-[90dvh] md:h-[min(34rem,90dvh)]"
      footer={
        <ModalFooter>
          <Button
            variant="ghost"
            className={TOUCH_TARGET}
            disabled={saving}
            onClick={() => void requestClose()}
          >
            Close
          </Button>
          {onUseVoice && (
            <Button
              variant="secondary"
              disabled={saving || !canSave}
              className={TOUCH_TARGET}
              onClick={() => void handleSave(true)}
            >
              {SAVE_AND_USE_LABEL}
            </Button>
          )}
          <Button
            variant="accent"
            disabled={saving || !canSave}
            className={TOUCH_TARGET}
            onClick={() => void handleSave(false)}
          >
            {saving && (
              <Loader2
                className="h-4 w-4 animate-spin motion-reduce:animate-none"
                aria-hidden="true"
              />
            )}
            {saving ? "Saving..." : isEditing ? "Save changes" : "Save voice"}
          </Button>
        </ModalFooter>
      }
    >
      <div className="h-full min-h-0 overflow-y-auto p-5">
        {noInstalledDesignModel ? (
          <div className="flex h-full flex-col items-center justify-center gap-3 py-8 text-center">
            <h4 className="text-sm font-semibold text-[var(--c-ink)]">
              Install a voice design model
            </h4>
            <p className="mx-auto max-w-sm text-xs leading-relaxed text-[var(--c-ink-2)]">
              {provider.name} needs its voice design weights installed before it can
              create a voice.
            </p>
            <Button variant="accent" className={TOUCH_TARGET} onClick={() => navigate("/models")}>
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
        ) : (
          <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
            <div className="min-w-0 border-b border-[var(--c-border)] pb-5 md:border-b-0 md:border-r md:pb-0 md:pr-5">
              {leftColumn}
            </div>
            <div className="min-w-0">{rightColumn}</div>
          </div>
        )}
      </div>
    </Modal>
  );
}
