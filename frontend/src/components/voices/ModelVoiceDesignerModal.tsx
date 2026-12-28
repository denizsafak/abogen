import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Anchor, Check, Cpu, Loader2, Play, Plus, Square, Wand2 } from "lucide-react";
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
  Input,
  ListRow,
  LoadingState,
  Modal,
  ModalFooter,
  PresetButtons,
  SegmentedControl,
  Textarea,
  cn,
  useDialog,
} from "../ui";
import { useModelSetup } from "../models/ModelSetupProvider";
import { LanguageSelect } from "./LanguageSelect";
import { TagPromptInput } from "./TagPromptInput";
import { confirmCpuFallback, extractGpuFallback } from "./gpuFallback";
import { invalidateVoices } from "../../lib/queryInvalidation";
import { providerLanguageOptions, resolveProviderLanguage } from "../../lib/languageSystem";
import { DEFAULT_SAMPLE_LINE, SAMPLE_LINE_PRESETS } from "../../lib/sampleLines";
import { insertSampleTag, parseSampleTags } from "../../lib/sampleTags";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";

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

type DesignQueueStatus = "queued" | "generating" | "ready" | "canceled" | "failed";

/**
 * One generation request. The parameters are snapshotted when the user
 * presses Generate, so editing the form afterwards never mutates a job that
 * is already waiting in the queue.
 */
interface DesignQueueItem {
  id: string;
  prompt: string;
  language: string;
  requestedSeed: number | null;
  sampleText: string;
  variantId: string;
  status: DesignQueueStatus;
  take: DesignedTakeItem | null;
  error?: string;
  /** This job may retry on the CPU if the GPU attempt fails. */
  allowCpuFallback?: boolean;
  /** A GPU failure is shown on the card with a one-click CPU retry. */
  canRetryOnCpu?: boolean;
  startedAt?: number;
  elapsedSec?: number;
}

const DESIGN_QUEUE_STATUS_LABELS: Record<DesignQueueStatus, string> = {
  queued: "Queued",
  generating: "Generating...",
  ready: "Ready",
  canceled: "Canceled",
  failed: "Failed",
};

let designQueueCounter = 0;
function nextDesignQueueId(): string {
  designQueueCounter += 1;
  return `design-${Date.now()}-${designQueueCounter}`;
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
 * (setup on the left, the generation queue on the right) instead of a
 * scrolling wizard, and the footer always holds Close and Save.
 *
 * Generate never turns into Cancel: every press snapshots the current
 * parameters and adds a job to a sequential queue, so the user can keep
 * tweaking the description, seed, language and sample line while earlier
 * previews render. Each queued or generating job carries its own Cancel
 * button, and the latest ready preview is offered to Save.
 *
 * Accessibility is built in: visible labels, a focus-trapped picker, tied
 * validation messages, a polite live region, 44px mobile targets, and
 * reduced-motion friendly transitions. Closing the studio cancels every
 * waiting and active job, aborts the HTTP request, and asks the backend to
 * stop its worker.
 */
export function ModelVoiceDesignerModal({
  open,
  onClose,
  provider: providerProp,
  initialVoice: initialVoiceProp = null,
  onSaved,
  onUseVoice,
}: ModelVoiceDesignerModalProps) {
  const queryClient = useQueryClient();
  const { openEngineSetup } = useModelSetup();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();
  const { values: settingValues } = useSettings();

  // Keep the last open provider/voice snapshot so the shared Modal can play
  // its exit animation after the caller clears its selection state.
  const [exitSnapshot, setExitSnapshot] = useState<{
    provider: ProviderDescriptor | null;
    initialVoice: DesignedVoiceRecord | null;
  }>({ provider: providerProp, initialVoice: initialVoiceProp });
  useEffect(() => {
    if (open) {
      setExitSnapshot({ provider: providerProp, initialVoice: initialVoiceProp });
    }
  }, [open, providerProp, initialVoiceProp]);
  const provider = open ? providerProp : providerProp ?? exitSnapshot.provider;
  const initialVoice = open
    ? initialVoiceProp
    : initialVoiceProp ?? exitSnapshot.initialVoice;

  const appLanguage = String(settingValues.language || "en-US");
  const appSpeed = typeof settingValues.speed === "number" ? settingValues.speed : 1.0;

  const [name, setName] = useState(initialVoice?.name ?? "");
  const [promptText, setPromptText] = useState(initialVoice?.instruct ?? "");
  const [omniLang, setOmniLang] = useState<"en" | "zh">(
    initialVoice?.language_mode === "zh" ? "zh" : "en",
  );
  const [language, setLanguage] = useState(appLanguage);
  const [sampleText, setSampleText] = useState(DEFAULT_SAMPLE_LINE);
  const [selectedSamplePresetId, setSelectedSamplePresetId] = useState<string | null>(null);
  const [seedInput, setSeedInput] = useState(
    initialVoice?.seed != null ? String(initialVoice.seed) : "",
  );
  const [queue, setQueue] = useState<DesignQueueItem[]>([]);
  // Bumped whenever the active job settles so the runner effect re-checks
  // the queue even if React committed the queue update before the `finally`
  // block cleared the active marker.
  const [runnerTick, setRunnerTick] = useState(0);
  const [selectedQueueId, setSelectedQueueId] = useState<string | null>(null);
  const [playingTakeId, setPlayingTakeId] = useState<string | null>(null);
  const [loadingTakeId, setLoadingTakeId] = useState<string | null>(null);
  // One-shot outline pulse on the selected preview button: bumped only when
  // the user picks a ready queue row, never on the automatic newest-ready
  // selection or on mount. Mirrors the Voices catalog selection system.
  const [selectedOutline, setSelectedOutline] = useState<{
    key: string;
    nonce: number;
  } | null>(null);
  const [variantId, setVariantId] = useState("");
  const [savedVoiceId, setSavedVoiceId] = useState<string | undefined>(
    initialVoice?.id ?? undefined,
  );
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
  const sampleTextRef = useRef<HTMLTextAreaElement | null>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const queueRef = useRef<DesignQueueItem[]>([]);
  const activeQueueIdRef = useRef<string | null>(null);
  // Hold the runner in a ref so queue effects always call the latest closure
  // without re-subscribing on every render.
  const runQueueItemRef = useRef<(item: DesignQueueItem) => void>(() => undefined);

  useEffect(() => {
    queueRef.current = queue;
  }, [queue]);

  const { data: schemaData } = useQuery({
    queryKey: ["designed-voices-schema"],
    queryFn: api.getDesignSchema,
    enabled: open && Boolean(provider),
    staleTime: 300_000,
  });

  const engineSpec: EngineDesignSpec | null =
    provider && schemaData?.engines ? schemaData.engines[provider.id] ?? null : null;

  const languageSelectOptions = useMemo(() => {
    const supported = providerLanguageOptions(provider, appLanguage);
    return supported.length > 0
      ? supported
      : [{ code: "en-US", label: "English (US)" }];
  }, [provider, appLanguage]);

  const languageOptions = useMemo(
    () => languageSelectOptions.map((option) => ({ value: option.code, label: option.label })),
    [languageSelectOptions],
  );

  const resolvedDefaultLanguage = resolveProviderLanguage(provider, appLanguage);
  const defaultLanguage = languageOptions.some(
    (option) => option.value === resolvedDefaultLanguage,
  )
    ? resolvedDefaultLanguage
    : languageOptions[0]?.value ?? resolvedDefaultLanguage;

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
      // The studio is closed: stop playback and make sure no worker keeps
      // rendering a job the user can no longer see.
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
        abortControllerRef.current = null;
        activeQueueIdRef.current = null;
        void api.cancelDesignedTakes(provider?.id ?? "").catch(() => undefined);
      }
      stopTakeAudio();
      return;
    }
    const nextName = initialVoice?.name ?? "";
    const nextInstruct = initialVoice?.instruct ?? "";
    const nextSeed = initialVoice?.seed != null ? String(initialVoice.seed) : "";
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
      activeQueueIdRef.current = null;
      void api.cancelDesignedTakes(provider?.id ?? "").catch(() => undefined);
    }
    setName(nextName);
    setPromptText(nextInstruct);
    setSeedInput(nextSeed);
    setOmniLang(initialVoice?.language_mode === "zh" ? "zh" : "en");
    setLanguage(defaultLanguage);
    setSampleText(DEFAULT_SAMPLE_LINE);
    setSelectedSamplePresetId(null);
    setQueue([]);
    setSelectedQueueId(null);
    setSelectedOutline(null);
    stopTakeAudio();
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
      activeQueueIdRef.current = null;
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
  const samplePresets =
    engineSpec?.sample_presets && engineSpec.sample_presets.length > 0
      ? engineSpec.sample_presets
      : SAMPLE_LINE_PRESETS;
  const sampleTagPresets = useMemo(
    () => parseSampleTags(engineSpec?.tag_hint),
    [engineSpec?.tag_hint],
  );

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

  /** The ready preview that Save will persist and activate. */
  const selectedQueueItem =
    queue.find((item) => item.id === selectedQueueId && item.status === "ready" && item.take) ??
    null;
  const selectedTake = selectedQueueItem?.take ?? null;
  const savePrompt = selectedQueueItem ? selectedQueueItem.prompt : builtInstruct;
  const saveSeed = selectedTake ? selectedTake.seed : parsedSeed;
  const saveLanguage = selectedQueueItem
    ? selectedQueueItem.language
    : language || appLanguage;

  const activeQueueCount = queue.filter(
    (item) => item.status === "queued" || item.status === "generating",
  ).length;
  const dirty =
    queue.length > 0 ||
    name !== baseline.name ||
    promptText !== baseline.instruct ||
    seedInput !== baseline.seed;

  const isEditing = Boolean(initialVoice);
  const resolvedName =
    name.trim() ||
    savePrompt
      .split(/[,.\n]+/)[0]
      .trim()
      .split(/\s+/)
      .slice(0, 4)
      .join(" ")
      .slice(0, 48) ||
    `${provider?.name ?? "Designed"} voice`;
  const canSave = Boolean(savePrompt && engineSpec && variantId);
  const canGenerate = Boolean(builtInstruct && engineSpec && variantId);

  const stopTakeAudio = () => {
    const audio = takeAudioRef.current;
    if (audio) {
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
      takeAudioRef.current = null;
    }
    setPlayingTakeId(null);
    setLoadingTakeId(null);
  };

  const toggleTakeAudio = (take: DesignedTakeItem) => {
    if (playingTakeId === take.take_id || loadingTakeId === take.take_id) {
      stopTakeAudio();
      return;
    }
    stopTakeAudio();
    const audio = new Audio(api.designedTakeAudioUrl(take.take_id));
    takeAudioRef.current = audio;
    setLoadingTakeId(take.take_id);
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
      () => {
        if (takeAudioRef.current !== audio) return;
        setLoadingTakeId(null);
        setPlayingTakeId(take.take_id);
      },
      () => undefined,
    );
  };

  // One-shot outline pulse clears after the selection animation window so a
  // later re-render cannot replay it.
  useEffect(() => {
    if (!selectedOutline) return;
    const pending = selectedOutline;
    const timer = window.setTimeout(() => {
      setSelectedOutline((current) => (current === pending ? null : current));
    }, 1200);
    return () => window.clearTimeout(timer);
  }, [selectedOutline]);

  /** Select a ready preview for Save and pulse its green check button once. */
  const handlePickQueueItem = (id: string) => {
    setSelectedQueueId(id);
    setSelectedOutline((current) => ({
      key: id,
      nonce: (current?.nonce ?? 0) + 1,
    }));
  };

  /** Abort the in-flight preview request and stop the backend worker. */
  const cancelActiveGeneration = (notifyServer: boolean) => {
    const controller = abortControllerRef.current;
    activeQueueIdRef.current = null;
    if (!controller) return;
    abortControllerRef.current = null;
    controller.abort();
    setStatusMessage("Preview generation cancelled");
    if (notifyServer) {
      void api.cancelDesignedTakes(provider?.id ?? "").catch(() => undefined);
    }
  };

  /** Cancel one job without disturbing any other queued or active job. */
  const cancelQueueItem = (id: string) => {
    const target = queueRef.current.find((item) => item.id === id);
    if (!target) return;
    if (target.status === "queued") {
      setQueue((prev) =>
        prev.map((item) =>
          item.id === id && item.status === "queued"
            ? { ...item, status: "canceled" as const }
            : item,
        ),
      );
      setStatusMessage("Queued preview canceled");
      return;
    }
    if (target.status !== "generating") return;
    cancelActiveGeneration(true);
    setQueue((prev) =>
      prev.map((item) => {
        if (item.id !== id || item.status !== "generating") return item;
        return {
          ...item,
          status: "canceled" as const,
          elapsedSec: Math.max(
            0,
            Math.round((Date.now() - (item.startedAt ?? Date.now())) / 1000),
          ),
        };
      }),
    );
  };

  /** Cancel every waiting and active job, for closing the studio. */
  const cancelAllQueueItems = () => {
    const hasLiveJobs = queueRef.current.some(
      (item) => item.status === "queued" || item.status === "generating",
    );
    if (!hasLiveJobs) return;
    cancelActiveGeneration(true);
    setQueue((prev) =>
      prev.map((item) => {
        if (item.status !== "queued" && item.status !== "generating") return item;
        return { ...item, status: "canceled" as const };
      }),
    );
  };

  /** Put a failed job back in the queue, this time allowing the CPU. */
  const retryQueueItemOnCpu = (id: string) => {
    setQueue((prev) =>
      prev.map((entry) =>
        entry.id === id && entry.status === "failed"
          ? {
              ...entry,
              status: "queued" as const,
              allowCpuFallback: true,
              canRetryOnCpu: false,
              error: undefined,
            }
          : entry,
      ),
    );
    setStatusMessage("Preview queued for the CPU");
  };

  const runQueueItem = async (item: DesignQueueItem) => {
    if (activeQueueIdRef.current) return;
    activeQueueIdRef.current = item.id;
    const controller = new AbortController();
    abortControllerRef.current = controller;
    setQueue((prev) =>
      prev.map((entry) =>
        entry.id === item.id && entry.status === "queued"
          ? {
              ...entry,
              status: "generating" as const,
              startedAt: Date.now(),
              elapsedSec: 0,
              error: undefined,
            }
          : entry,
      ),
    );
    setStatusMessage("Generating preview...");
    try {
      const res = await api.generateDesignedTakes(
        {
          text: item.sampleText.trim() || DEFAULT_SAMPLE_LINE,
          instruct: item.prompt,
          engine_id: provider!.id,
          variant_id: item.variantId || undefined,
          language: item.language || appLanguage,
          speed: appSpeed,
          count: 1,
          seeds: item.requestedSeed !== null ? [item.requestedSeed] : undefined,
          allow_cpu_fallback: item.allowCpuFallback || undefined,
        },
        { signal: controller.signal },
      );
      if (controller.signal.aborted) return;
      const take = res.takes[0] ?? null;
      setQueue((prev) =>
        prev.map((entry) => {
          if (entry.id !== item.id || entry.status !== "generating") return entry;
          const elapsedSec = Math.max(
            1,
            Math.round((Date.now() - (entry.startedAt ?? Date.now())) / 1000),
          );
          return take
            ? { ...entry, status: "ready" as const, take, elapsedSec }
            : {
                ...entry,
                status: "failed" as const,
                take: null,
                error: "No preview was returned.",
                elapsedSec,
              };
        }),
      );
      setErrors((prev) => ({ ...prev, seed: undefined }));
      setStatusMessage(take ? "Preview ready" : "No preview returned");
    } catch (err) {
      // Closing the studio or pressing Cancel is not a failure; stay quiet.
      if (controller.signal.aborted || isAbortError(err)) return;
      const message = err instanceof Error ? err.message : "Could not generate the preview";
      // A GPU failure the backend flagged as fallback-able asks the user once,
      // in the same dialog every other preview surface uses. Nothing here goes
      // to `errors.general`, the visible status line or a toast: the queue card
      // below is the single surface for this preview's outcome.
      const fallback = extractGpuFallback(err);
      if (fallback && !item.allowCpuFallback) {
        const errorText = fallback.gpuError || fallback.message;
        setStatusMessage("Preview failed");
        const ok = await confirmCpuFallback(confirm, fallback);
        if (controller.signal.aborted) return;
        if (ok) {
          // Requeue the same job on the CPU; the sequential runner picks it up
          // as soon as this handler settles.
          setQueue((prev) =>
            prev.map((entry) =>
              entry.id === item.id && entry.status === "generating"
                ? {
                    ...entry,
                    status: "queued" as const,
                    allowCpuFallback: true,
                    error: undefined,
                    canRetryOnCpu: false,
                  }
                : entry,
            ),
          );
          setStatusMessage("Retrying preview on the CPU");
          return;
        }
        setQueue((prev) =>
          prev.map((entry) =>
            entry.id === item.id && entry.status === "generating"
              ? {
                  ...entry,
                  status: "failed" as const,
                  error: errorText,
                  canRetryOnCpu: true,
                }
              : entry,
          ),
        );
        return;
      }
      setQueue((prev) =>
        prev.map((entry) =>
          entry.id === item.id && entry.status === "generating"
            ? {
                ...entry,
                status: "failed" as const,
                error: fallback ? fallback.gpuError || fallback.message : message,
                canRetryOnCpu: false,
              }
            : entry,
        ),
      );
      setStatusMessage("Preview failed");
    } finally {
      if (abortControllerRef.current === controller) abortControllerRef.current = null;
      if (activeQueueIdRef.current === item.id) activeQueueIdRef.current = null;
      setRunnerTick((tick) => tick + 1);
    }
  };
  runQueueItemRef.current = (item) => {
    void runQueueItem(item);
  };

  // Sequential runner: whenever the queue settles, start the oldest waiting
  // job if nothing is currently generating.
  useEffect(() => {
    if (!open) return;
    if (activeQueueIdRef.current) return;
    const next = [...queue].reverse().find((item) => item.status === "queued");
    if (!next) return;
    runQueueItemRef.current(next);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, queue, runnerTick]);

  // Lightweight elapsed timer for the generating card.
  const generatingQueueId =
    queue.find((item) => item.status === "generating")?.id ?? null;
  useEffect(() => {
    if (!generatingQueueId) return;
    const tick = () => {
      setQueue((prev) =>
        prev.map((entry) => {
          if (entry.id !== generatingQueueId || entry.status !== "generating") return entry;
          return {
            ...entry,
            elapsedSec: Math.max(
              0,
              Math.round((Date.now() - (entry.startedAt ?? Date.now())) / 1000),
            ),
          };
        }),
      );
    };
    const timer = window.setInterval(tick, 1000);
    return () => window.clearInterval(timer);
  }, [generatingQueueId]);

  // Keep a ready preview selected: the newest one wins until the user picks
  // another card for Save.
  useEffect(() => {
    const ready = queue.filter((item) => item.status === "ready" && item.take);
    if (ready.length === 0) {
      setSelectedQueueId((prev) => (prev === null ? prev : null));
      return;
    }
    setSelectedQueueId((prev) =>
      prev && ready.some((item) => item.id === prev) ? prev : ready[0].id,
    );
  }, [queue]);

  const handleLanguageChange = (next: string) => {
    setOmniLang(next === "zh" ? "zh" : "en");
    setPromptText("");
    setSelectedSamplePresetId(null);
    setStatusMessage("");
    setErrors((prev) => ({ ...prev, prompt: undefined }));
  };

  const handlePromptChange = (next: string) => {
    setPromptText(next);
    setSelectedSamplePresetId(null);
    setErrors((prev) => ({ ...prev, prompt: undefined }));
    setStatusMessage("");
  };

  const handlePickPromptPreset = (preset: { label: string; prompt: string }) => {
    if (choicesOnly) {
      // The curated OmniVoice presets use the English attribute vocabulary.
      setOmniLang("en");
    }
    handlePromptChange(preset.prompt);
    if (!name.trim()) setName(preset.label);
  };

  const handleSampleTextChange = (next: string, presetId: string | null = null) => {
    setSampleText(next);
    setSelectedSamplePresetId(presetId);
    setStatusMessage("");
  };

  const insertSampleTagAtCursor = (tag: string) => {
    const input = sampleTextRef.current;
    const active =
      typeof document !== "undefined" &&
      input !== null &&
      document.activeElement === input;
    const selection =
      active && input
        ? {
            start: input.selectionStart ?? sampleText.length,
            end: input.selectionEnd ?? input.selectionStart ?? sampleText.length,
          }
        : null;
    const result = insertSampleTag(sampleText, tag, selection);
    handleSampleTextChange(result.text);
    if (input) {
      window.requestAnimationFrame(() => {
        input.focus();
        input.setSelectionRange(result.caret, result.caret);
      });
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

  /** Snapshot the current parameters into a new queued job. */
  const handleEnqueuePreview = () => {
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

    const resolvedSeed =
      parsedSeed !== null
        ? parsedSeed
        : Math.floor(100000 + Math.random() * 899999999);
    setErrors({});
    setQueue((prev) => [
      {
        id: nextDesignQueueId(),
        prompt: builtInstruct,
        language: language || appLanguage,
        requestedSeed: resolvedSeed,
        sampleText: sampleText.trim() || DEFAULT_SAMPLE_LINE,
        variantId,
        status: "queued" as const,
        take: null,
      },
      ...prev,
    ]);
    setStatusMessage("Preview queued");
  };

  const handleSave = async (useAfter: boolean) => {
    const problems: FieldErrors = {};
    if (!savePrompt) {
      problems.prompt = choicesOnly
        ? "Add at least one attribute before saving."
        : "Describe the voice before saving.";
    }
    if (!selectedQueueItem && seedInput.trim() && parsedSeed === null) {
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
        name: resolvedName,
        instruct: savePrompt,
        engine_id: provider!.id,
        seed: saveSeed,
        language_mode: choicesOnly ? attributeLangKey : "en",
        attributes: choicesOnly
          ? attributesFromPrompt(savePrompt, attributeGroups, separator)
          : undefined,
        voice_id: savedVoiceId,
        variant_id: variantId || undefined,
        language: saveLanguage,
        speed: appSpeed,
        takes_history: selectedTake
          ? [
              {
                take_id: selectedTake.take_id,
                seed: selectedTake.seed,
                duration_seconds: selectedTake.duration_seconds,
                variant_id: selectedTake.variant_id,
                index: 1,
                created_at: new Date().toISOString(),
              },
            ]
          : undefined,
        generate_anchor: true,
      });
      await invalidateVoices(queryClient);
      setSavedVoiceId(res.voice.id);
      setName(res.voice.name);
      setPromptText(res.voice.instruct);
      setBaseline({
        name: res.voice.name,
        instruct: res.voice.instruct,
        seed: saveSeed !== null ? String(saveSeed) : "",
      });
      stopTakeAudio();
      setAnchorUpgrade(res.anchor_upgrade_available ?? null);
      setStatusMessage("Voice saved");
      success(`Saved "${res.voice.name}".`);
      onSaved?.(res.voice);
      if (useAfter && onUseVoice) {
        onUseVoice(`design:${res.voice.id}`, res.voice.name);
      }
      if (useAfter) {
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
    const hasLiveJobs = queueRef.current.some(
      (item) => item.status === "queued" || item.status === "generating",
    );
    if (!dirty && !hasLiveJobs) {
      stopTakeAudio();
      onClose();
      return;
    }
    const ok = await confirm({
      title: "Discard this voice draft?",
      description: hasLiveJobs
        ? "Active preview generations will be cancelled and the current draft will be lost."
        : "The current description and previews will be lost.",
      confirmLabel: "Discard",
      destructive: true,
    });
    if (!ok) return;
    // Cancel active/queued generations only after the user confirms Discard.
    cancelAllQueueItems();
    stopTakeAudio();
    onClose();
  };

  if (!provider) return null;

  const languageLabel = (code: string) =>
    languageOptions.find((option) => option.value === code)?.label ?? code;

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
          data-autofocus
          value={name}
          onChange={(event) => {
            setName(event.target.value);
            setSelectedSamplePresetId(null);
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
        )}
        {presets.length > 0 && (
          <PresetButtons
            ariaLabel="Suggested descriptions"
            presets={presets.map((preset) => ({
              id: preset.id,
              label: preset.label,
              active: promptText.trim() === preset.prompt.trim(),
              ariaLabel: `Use preset ${preset.label}`,
              onClick: () => handlePickPromptPreset(preset),
            }))}
          />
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
    <div className="flex flex-col gap-3">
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
            ref={sampleTextRef}
            rows={2}
            value={sampleText}
            onChange={(event) => handleSampleTextChange(event.target.value)}
            placeholder="The sentence the preview will read aloud..."
            className="resize-none"
          />
          {sampleTagPresets.length > 0 && (
            <PresetButtons
              ariaLabel="Emotion tags"
              presets={sampleTagPresets.map((preset) => ({
                id: preset.id,
                label: preset.label,
                icon: <Plus className="h-3 w-3" aria-hidden="true" />,
                keepFocus: true,
                title: `Insert ${preset.tag}`,
                ariaLabel: `Insert ${preset.label}`,
                onClick: () => insertSampleTagAtCursor(preset.tag),
              }))}
            />
          )}
          <PresetButtons
            ariaLabel="Sample line presets"
            maxLabelLength={34}
            presets={samplePresets.map((preset) => ({
              id: preset.id,
              label: preset.label,
              title: preset.text,
              active:
                selectedSamplePresetId === preset.id &&
                sampleText.trim() === preset.text.trim(),
              ariaLabel: `Use sample line ${preset.label}`,
              onClick: () => handleSampleTextChange(preset.text, preset.id),
            }))}
            trailingAction={
              <Button
                size="sm"
                variant="ghost"
                className="h-7 text-[11px]"
                onClick={() => handleSampleTextChange(DEFAULT_SAMPLE_LINE)}
              >
                Reset
              </Button>
            }
          />
        </div>

        {/* Generate stays Generate: every press adds a job instead of
            flipping the button into a single global Cancel. */}
        <Button
          variant="accent"
          disabled={!canGenerate}
          onClick={handleEnqueuePreview}
          className={cn("w-full", TOUCH_TARGET)}
        >
          <Wand2 className="h-4 w-4" aria-hidden="true" />
          Generate
        </Button>

        {/* The queue card below is the visible outcome surface, so this live
            region only announces changes to screen readers. */}
        <p
          role="status"
          aria-live="polite"
          aria-atomic="true"
          className="sr-only"
        >
          {statusMessage}
        </p>

        {errors.general && <Alert tone="danger">{errors.general}</Alert>}
      </section>

      <section
        aria-labelledby="designer-queue-label"
        className="flex flex-col gap-2"
      >
        <div className="flex items-baseline justify-between gap-2">
          <h4 id="designer-queue-label" className="text-xs font-medium text-[var(--c-ink)]">
            Generation queue
          </h4>
          <span className="truncate text-[10px] text-[var(--c-ink-3)]">
            {activeQueueCount > 0
              ? `${activeQueueCount} in progress`
              : selectedQueueItem
                ? "Preview selected for save"
                : "Change the details and generate again"}
          </span>
        </div>

        {queue.length === 0 ? (
          <div className="flex items-center justify-center rounded-md border border-dashed border-[var(--c-border)] px-4 py-6 text-center">
            <p className="max-w-xs text-[11px] leading-relaxed text-[var(--c-ink-3)]">
              {isEditing
                ? "Keep your existing voice parameters, or generate a new preview to re-audition."
                : "No preview yet. Generate one to hear this voice."}
            </p>
          </div>
        ) : (
          <ul className="space-y-2 pr-0.5">
            {queue.map((item) => {
              const take = item.take;
              const isGeneratingItem = item.status === "generating";
              const isReady = Boolean(take && item.status === "ready");
              const isSelected = Boolean(
                isReady && selectedQueueItem && selectedQueueItem.id === item.id,
              );
              const isPlaying = Boolean(take && playingTakeId === take.take_id);
              const isLoadingTake = Boolean(take && loadingTakeId === take.take_id);
              const details = (
                <>
                  {!isReady && (
                    <span className="inline-flex items-center gap-1 text-[10.5px] font-medium text-[var(--c-ink-2)]">
                      {isGeneratingItem && (
                        <Loader2
                          className="h-3 w-3 animate-spin motion-reduce:animate-none"
                          aria-hidden="true"
                        />
                      )}
                      {DESIGN_QUEUE_STATUS_LABELS[item.status]}
                      {isGeneratingItem ? ` ${item.elapsedSec ?? 0}s` : ""}
                    </span>
                  )}
                  <p
                    className={cn(
                      "line-clamp-2 text-[11px] leading-relaxed text-[var(--c-ink)]",
                      !isReady && "mt-1",
                    )}
                    title={item.prompt}
                  >
                    {item.prompt}
                  </p>
                  <p className="mt-0.5 truncate text-[10.5px] text-[var(--c-ink-3)]">
                    {languageLabel(item.language)} · Seed{" "}
                    {take ? take.seed : item.requestedSeed}
                    {isReady && take ? ` · ${take.duration_seconds.toFixed(1)}s` : ""}
                  </p>
                  {isGeneratingItem && (
                    <div
                      className="mt-1.5 h-1 w-full overflow-hidden rounded-full bg-[var(--c-hover)]"
                      role="progressbar"
                      aria-label="Preview generation in progress"
                    >
                      <div className="h-full w-1/2 animate-pulse rounded-full bg-[var(--c-accent)] motion-reduce:animate-none" />
                    </div>
                  )}
                  {item.status === "failed" && item.error && (
                    <div className="mt-1 space-y-1">
                      <p className="text-[10.5px] leading-relaxed text-[var(--c-danger)]">
                        {item.error}
                      </p>
                      {item.canRetryOnCpu && (
                        <Button
                          size="sm"
                          variant="secondary"
                          className={TOUCH_TARGET}
                          onClick={() => retryQueueItemOnCpu(item.id)}
                        >
                          <Cpu className="h-3 w-3" aria-hidden="true" />
                          Run on CPU
                        </Button>
                      )}
                    </div>
                  )}
                </>
              );
              return (
                <li key={item.id}>
                  {isReady && take ? (
                    <ListRow
                      active={isSelected}
                      data-design-selected={isSelected ? "true" : undefined}
                      onClick={() => handlePickQueueItem(item.id)}
                    >
                      <button
                        type="button"
                        onClick={(event) => {
                          event.stopPropagation();
                          toggleTakeAudio(take);
                        }}
                        aria-label={isPlaying ? "Pause preview" : "Play preview"}
                        aria-pressed={isPlaying}
                        aria-busy={isLoadingTake || undefined}
                        title={isPlaying ? "Pause preview" : "Play preview"}
                        className={cn(
                          "group/play relative flex h-7 w-7 min-h-[44px] min-w-[44px] shrink-0 items-center justify-center rounded-full border-0 p-0 cursor-pointer ds-focus transition-[background-color,color,opacity] duration-[var(--duration-normal)] ease-[var(--ease-out)] motion-reduce:transition-none sm:min-h-0 sm:min-w-0",
                          isLoadingTake
                            ? "cursor-wait bg-[var(--c-local)] text-[var(--c-primary-ink)] opacity-60"
                            : isPlaying
                              ? "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-local-hover)]"
                              : isSelected
                                ? "bg-[var(--c-local)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary)] hover:text-[var(--c-primary-ink)]"
                                : "bg-[var(--c-primary)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary-hover)]",
                        )}
                      >
                        {isSelected &&
                          selectedOutline &&
                          selectedOutline.key === item.id && (
                            <span
                              key={selectedOutline.nonce}
                              aria-hidden="true"
                              className={cn(
                                "voice-selected-outline pointer-events-none absolute -inset-0.5 rounded-full border border-[var(--c-local)]",
                                (isPlaying || isLoadingTake) && "opacity-0",
                              )}
                            />
                          )}
                        <span
                          className="relative flex h-3.5 w-3.5 shrink-0 items-center justify-center"
                          aria-hidden="true"
                        >
                          <Loader2
                            className={cn(
                              "absolute h-3 w-3 animate-spin transition-[opacity,transform] duration-[var(--duration-fast)] ease-[var(--ease-out)] motion-reduce:animate-none motion-reduce:transition-none",
                              isLoadingTake ? "scale-100 opacity-100" : "scale-75 opacity-0",
                            )}
                          />
                          <Square
                            className={cn(
                              "absolute h-2.5 w-2.5 fill-current transition-[opacity,transform] duration-[var(--duration-fast)] ease-[var(--ease-out)] motion-reduce:transition-none",
                              isPlaying && !isLoadingTake
                                ? "scale-100 opacity-100"
                                : "scale-75 opacity-0",
                            )}
                          />
                          <Check
                            className={cn(
                              "absolute h-3.5 w-3.5 stroke-[2.5] transition-[opacity,transform] duration-[var(--duration-normal)] ease-[var(--ease-out)] motion-reduce:transition-none",
                              isSelected && !isPlaying && !isLoadingTake
                                ? "scale-100 rotate-0 opacity-100 group-hover/play:-rotate-45 group-hover/play:scale-50 group-hover/play:opacity-0"
                                : "scale-50 opacity-0",
                            )}
                          />
                          <Play
                            className={cn(
                              "absolute ml-0.5 h-3 w-3 fill-current transition-[opacity,transform] duration-[var(--duration-normal)] ease-[var(--ease-out)] motion-reduce:transition-none",
                              !isLoadingTake && !isPlaying
                                ? isSelected
                                  ? "-rotate-45 scale-50 opacity-0 group-hover/play:rotate-0 group-hover/play:scale-100 group-hover/play:opacity-100"
                                  : "scale-100 opacity-100"
                                : "scale-50 opacity-0",
                            )}
                          />
                        </span>
                      </button>
                      <button
                        type="button"
                        aria-pressed={isSelected}
                        className="min-w-0 flex-1 cursor-pointer text-left ds-focus"
                      >
                        {details}
                      </button>
                    </ListRow>
                  ) : (
                    <div className="rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-2.5 py-2">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0 flex-1">{details}</div>
                        {(item.status === "queued" || isGeneratingItem) && (
                          <Button
                            size="sm"
                            variant="secondary"
                            className={TOUCH_TARGET}
                            aria-label={
                              item.status === "queued"
                                ? "Cancel queued preview"
                                : "Cancel generating preview"
                            }
                            onClick={() => cancelQueueItem(item.id)}
                          >
                            <Square className="h-3 w-3 fill-current" aria-hidden="true" />
                            Cancel
                          </Button>
                        )}
                      </div>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}

        {supportsAnchor && (selectedTake || isEditing) && (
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
              onClick={() =>
                openEngineSetup(anchorUpgrade.engine_id || provider.id, {
                  variantId: anchorUpgrade.variant_id,
                })
              }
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
      maxWidth="max-w-5xl"
      bodyLayout="fill"
      height="h-[90dvh] md:h-[min(46rem,90dvh)]"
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
          <Button
            variant="accent"
            disabled={saving || !canSave}
            className={TOUCH_TARGET}
            onClick={() => void handleSave(true)}
          >
            {saving && (
              <Loader2
                className="h-4 w-4 animate-spin motion-reduce:animate-none"
                aria-hidden="true"
              />
            )}
            {saving ? "Saving..." : isEditing ? "Save changes" : "Save"}
          </Button>
        </ModalFooter>
      }
    >
      <div className="h-full min-h-0 overflow-y-auto">
        {noInstalledDesignModel ? (
          <div className="flex h-full flex-col items-center justify-center gap-3 px-5 py-8 text-center">
            <h4 className="text-sm font-semibold text-[var(--c-ink)]">
              Install a voice design model
            </h4>
            <p className="mx-auto max-w-sm text-xs leading-relaxed text-[var(--c-ink-2)]">
              {provider.name} needs its voice design weights installed before it can
              create a voice.
            </p>
            <Button
              variant="accent"
              className={TOUCH_TARGET}
              onClick={() => openEngineSetup(provider.id)}
            >
              Install model
            </Button>
          </div>
        ) : !schemaData ? (
          <div className="p-5">
            <LoadingState label="Loading voice design..." />
          </div>
        ) : !engineSpec ? (
          <div className="p-5">
            <Alert tone="warning" title="Voice design is not available">
              This model does not publish a voice design schema. Choose a design-capable
              model instead.
            </Alert>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-5 md:grid-cols-2 md:h-full md:min-h-0 md:gap-0">
            <div className="min-w-0 border-b border-[var(--c-border)] px-5 pt-5 pb-5 md:h-full md:min-h-0 md:border-b-0 md:border-r md:border-[var(--c-border)] md:py-5 md:pl-5 md:pr-5">
              {leftColumn}
            </div>
            <div className="min-w-0 px-5 pb-5 md:h-full md:min-h-0 md:overflow-y-auto md:overscroll-contain md:py-5 md:pl-5 md:pr-5">
              {rightColumn}
            </div>
          </div>
        )}
      </div>
    </Modal>
  );
}
