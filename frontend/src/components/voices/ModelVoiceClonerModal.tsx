import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  ArrowLeft,
  ArrowRight,
  AudioLines,
  Check,
  FileAudio,
  Loader2,
  Mic,
  Play,
  Scissors,
  Square,
  Upload,
  Volume2,
  X,
} from "lucide-react";
import {
  api,
  type ClonedVoiceAnalysis,
  type ClonedVoiceRecord,
  type EngineCatalogEntry,
  type ProviderDescriptor,
} from "../../api/client";
import {
  Alert,
  Button,
  Input,
  Modal,
  ModalFooter,
  Textarea,
  cn,
  useDialog,
} from "../ui";
import { formatFileSize } from "../../lib/format";
import { invalidateVoices } from "../../lib/queryInvalidation";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { presentVoicePreviewFailure } from "../../lib/voicePreviewErrors";
import { useModelSetup } from "../models/ModelSetupProvider";
import { LanguageSelect } from "./LanguageSelect";
import { AudioWaveform, MicrophoneLevelMeter, clipLengthAdvice } from "./ReferenceAudio";
import { confirmCpuFallback, extractGpuFallback } from "./gpuFallback";
import { formatProviderName, readCloneVariantMeta } from "./voiceUtils";
import {
  normalizeLanguageCode,
  providerLanguageOptions,
  resolveProviderLanguage,
} from "../../lib/languageSystem";

const DEFAULT_SAMPLE_TEXT =
  "Chapter One. A gentle breeze moved across the harbor as dawn broke.";

/** Engines known to accept a per-voice direction prompt. */
const CLONE_DIRECTION_ENGINES = new Set([
  "breeze_tts_2",
  "cosyvoice",
  "index_tts",
  "voxcpm",
  "omnivoice",
  "irodori_tts",
  "irodori_tts_v5",
  "m5_tts",
  "ming3_tts",
  "moss_tts_v15",
  "moss_ttsd",
]);

/** Hard storage bounds enforced by the backend for every reference clip. */
const CLONE_MIN_SECONDS = 3;
const CLONE_MAX_SECONDS = 30;

/** Shared 44px mobile touch target, back to the control height on desktop. */
const TOUCH_TARGET = "min-h-11 sm:min-h-0";

export const CLONE_STEPS = ["Add sample", "Check & trim", "Name & preview", "Save"] as const;

/** Plain-language microphone failure copy for permission and device errors. */
export function microphoneErrorMessage(err: unknown): string {
  const name =
    err && typeof err === "object" && "name" in err
      ? String((err as { name?: unknown }).name || "")
      : "";
  if (
    name === "NotAllowedError" ||
    name === "PermissionDeniedError" ||
    name === "SecurityError"
  ) {
    return "Microphone access was denied. Allow microphone access in your browser settings, or choose an audio file instead.";
  }
  if (name === "NotFoundError" || name === "DevicesNotFoundError") {
    return "No microphone was found. Connect a microphone and try again, or choose an audio file instead.";
  }
  if (name === "NotReadableError" || name === "TrackStartError") {
    return "The microphone is busy or unavailable. Close other apps using it, or choose an audio file instead.";
  }
  if (err instanceof Error && err.message) {
    return `Could not access the microphone: ${err.message}. Choose an audio file instead.`;
  }
  return "Could not access the microphone. Choose an audio file instead.";
}

/**
 * Derive a clean voice name automatically when the user leaves the name blank.
 */
export function resolveAutoCloneName(
  rawName: string,
  audioFile: File | null,
  engineName: string,
  existingNames: Iterable<string> = [],
): string {
  const explicit = rawName.trim();
  if (explicit) return explicit;

  const used = new Set(
    Array.from(existingNames, (item) => item.trim().toLowerCase()).filter(Boolean),
  );
  const rawBase = (audioFile?.name || "").replace(/\.[^.]+$/, "").trim();
  const isGenericFile =
    !rawBase || /^(mic-reference|reference-processed)$/i.test(rawBase);
  const cleanedStem = isGenericFile
    ? ""
    : rawBase
        .replace(/[_-]+/g, " ")
        .replace(/\s+/g, " ")
        .trim()
        .slice(0, 48);
  const base = cleanedStem || `${(engineName || "Cloned").trim()} voice`;
  if (!used.has(base.toLowerCase())) return base;

  let index = 2;
  while (used.has(`${base} ${index}`.toLowerCase())) {
    index += 1;
  }
  return `${base} ${index}`;
}

export interface ModelVoiceClonerModalProps {
  open: boolean;
  onClose: () => void;
  /** The fixed model/engine this clone belongs to. */
  provider: ProviderDescriptor | null;
  /** Catalog entry for the fixed engine, when available. */
  catalogEntry?: EngineCatalogEntry;
  /** Existing clone to replace the sample of, instead of creating a new one. */
  initialVoice?: ClonedVoiceRecord | null;
  onSaved?: (voice: ClonedVoiceRecord) => void;
  onUseVoice?: (voiceId: string, displayName: string) => void;
}

function base64ToFile(base64: string, filename: string): File {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return new File([bytes], filename, { type: "audio/wav" });
}

/**
 * Model-specific voice cloner.
 *
 * The engine and weights variant are normally fixed by the caller. When the
 * caller also passes the installed cloning engines, a new voice can be bound
 * to any of them; replacing an existing sample always keeps its engine. Every
 * requirement (recommended length, transcript, watermark) comes from the
 * selected engine variant manifest, and saved clone management stays on the
 * voice rows.
 */
export function ModelVoiceClonerModal({
  open,
  onClose,
  provider: providerProp,
  catalogEntry,
  initialVoice: initialVoiceProp = null,
  onSaved,
  onUseVoice,
}: ModelVoiceClonerModalProps) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { openEngineSetup } = useModelSetup();
  const { success, error: toastError } = useToast();
  const { confirm } = useDialog();
  const { values: settingValues } = useSettings();
  const {
    playingKey,
    loadingKey,
    error: previewError,
    structuredError,
    errorId,
    togglePreview,
    stopPreview,
    consumeError,
    retryWithCpuFallback,
  } = useVoicePreview();
  // Keep the last open provider/clone snapshot so the shared Modal can play
  // its exit animation after the caller clears its selection state.
  const [exitSnapshot, setExitSnapshot] = useState<{
    provider: ProviderDescriptor | null;
    initialVoice: ClonedVoiceRecord | null;
  }>({ provider: providerProp, initialVoice: initialVoiceProp });
  useEffect(() => {
    if (open) {
      setExitSnapshot({ provider: providerProp, initialVoice: initialVoiceProp });
    }
  }, [open, providerProp, initialVoiceProp]);
  const provider = open
    ? providerProp
    : providerProp ?? exitSnapshot.provider;
  const initialVoice = open
    ? initialVoiceProp
    : initialVoiceProp ?? exitSnapshot.initialVoice;

  const [step, setStep] = useState(0);
  const [name, setName] = useState("");
  const [transcript, setTranscript] = useState("");
  const [instruct, setInstruct] = useState("");
  const [consentConfirmed, setConsentConfirmed] = useState(false);
  const [language, setLanguage] = useState("");
  const [sampleText, setSampleText] = useState(DEFAULT_SAMPLE_TEXT);

  const [audioFile, setAudioFile] = useState<File | null>(null);
  const [clipUrl, setClipUrl] = useState<string | null>(null);
  const [recording, setRecording] = useState(false);
  const [recordingSeconds, setRecordingSeconds] = useState(0);
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [duration, setDuration] = useState(0);
  const [trimStart, setTrimStart] = useState(0);
  const [trimEnd, setTrimEnd] = useState(0);
  const [analysis, setAnalysis] = useState<ClonedVoiceAnalysis | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  const [transcribing, setTranscribing] = useState(false);
  const [transcribeError, setTranscribeError] = useState<string | null>(null);
  const [processing, setProcessing] = useState<null | "trim" | "normalize">(null);
  const [playingSelection, setPlayingSelection] = useState(false);
  const [selectionPlaybackTime, setSelectionPlaybackTime] = useState(0);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const selectionAudioRef = useRef<HTMLAudioElement | null>(null);
  const playbackRafRef = useRef<number | null>(null);
  const transcribeAbortRef = useRef<AbortController | null>(null);
  const autoTranscribedKeyRef = useRef<string | null>(null);

  const appLanguage = String(settingValues.language || "en-US");
  const appSpeed = typeof settingValues.speed === "number" ? settingValues.speed : 1.0;

  // The engine is always the engine the caller opened this pop-up from.
  const engineId = provider?.id ?? catalogEntry?.id ?? "";
  const engineName = provider
    ? formatProviderName(provider)
    : catalogEntry?.name || "this model";

  // The fixed engine's active weights variant supplies every cloning requirement.
  const variants = useMemo(
    () =>
      (catalogEntry?.variants ?? provider?.variants ?? []) as Array<{
        id: string;
        name?: string;
        ready?: boolean;
        capabilities?: string[];
        supports_clone_direction?: boolean;
      }>,
    [catalogEntry, provider],
  );
  const cloneVariants = useMemo(
    () =>
      variants.filter(
        (variant) =>
          Array.isArray(variant.capabilities) &&
          variant.capabilities.includes("voice_cloning"),
      ),
    [variants],
  );
  const candidateVariants = cloneVariants.length > 0 ? cloneVariants : variants;
  const activeVariantId =
    provider?.active_variant || catalogEntry?.active_variant || "";
  const activeVariant =
    candidateVariants.find((variant) => variant.id === activeVariantId) ??
    candidateVariants.find((variant) => variant.ready) ??
    candidateVariants[0] ??
    null;
  const variantId = activeVariant?.id ?? "";
  const variantMeta = useMemo(() => readCloneVariantMeta(activeVariant), [activeVariant]);
  const requiresTranscript = Boolean(variantMeta.requiresTranscript);
  // A direction prompt is offered when the manifest says so, with a small
  // engine-name fallback for manifests that predate the capability flag.
  const supportsCloneDirection = useMemo(() => {
    // The active weights decide first: a sibling variant may support a
    // direction while these weights do not (for example caption-free
    // checkpoints in a family that also ships caption-conditioned ones).
    if (activeVariant && typeof activeVariant.supports_clone_direction === "boolean") {
      return activeVariant.supports_clone_direction;
    }
    if (variants.some((variant) => variant.supports_clone_direction === true)) {
      return true;
    }
    return CLONE_DIRECTION_ENGINES.has(engineId);
  }, [activeVariant, variants, engineId]);

  const languageSource = useMemo<ProviderDescriptor | null>(() => {
    const entryLanguages = catalogEntry?.languages;
    if (!provider && !entryLanguages?.length) return null;
    const supported = entryLanguages?.length
      ? entryLanguages
          .map((code) => {
            const normalized = normalizeLanguageCode(code);
            const label =
              provider?.supported_languages?.find(
                (item) => normalizeLanguageCode(item.code) === normalized,
              )?.label ?? "";
            return { code: normalized, label };
          })
          .filter((item) => Boolean(item.code))
      : provider?.supported_languages ?? [];
    if (provider) return { ...provider, supported_languages: supported };
    return {
      id: catalogEntry?.id ?? "",
      name: catalogEntry?.name ?? "",
      version: "",
      description: "",
      author: "",
      source: "builtin",
      capabilities: [],
      parameters: [],
      voices: [],
      default_voice: "",
      supported_languages: supported,
    } as ProviderDescriptor;
  }, [catalogEntry?.id, catalogEntry?.name, catalogEntry?.languages, provider]);
  const languageOptions = useMemo(
    () => providerLanguageOptions(languageSource, appLanguage),
    [languageSource, appLanguage],
  );
  const showLanguageSelect = languageOptions.length > 1;
  const defaultLanguage = resolveProviderLanguage(languageSource, appLanguage);

  const { data: clonesData } = useQuery({
    queryKey: ["cloned-voices"],
    queryFn: api.getClonedVoices,
    enabled: open,
  });
  const storageDir = clonesData?.storage_dir ?? "";

  const stopRecordingStream = () => {
    if (recorderRef.current && recorderRef.current.state !== "inactive") {
      try {
        recorderRef.current.stop();
      } catch {
        // ignore stop errors when closing
      }
    }
    recorderRef.current = null;
    if (streamRef.current) {
      for (const track of streamRef.current.getTracks()) {
        track.stop();
      }
      streamRef.current = null;
    }
    setStream(null);
    setRecording(false);
  };

  const stopSelectionPreview = () => {
    if (playbackRafRef.current !== null) {
      window.cancelAnimationFrame(playbackRafRef.current);
      playbackRafRef.current = null;
    }
    const audio = selectionAudioRef.current;
    if (audio) {
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
      selectionAudioRef.current = null;
    }
    setPlayingSelection(false);
    setSelectionPlaybackTime(trimStart > 0 ? trimStart : 0);
  };

  // Start a clean draft every time the pop-up opens for a model.
  const defaultLanguageRef = useRef(defaultLanguage);
  defaultLanguageRef.current = defaultLanguage;
  useEffect(() => {
    if (!open) return;
    setStep(0);
    setName(initialVoice?.name ?? "");
    setTranscript(initialVoice?.transcript ?? "");
    setInstruct(initialVoice?.instruct ?? "");
    setConsentConfirmed(false);
    setLanguage(defaultLanguageRef.current);
    setSampleText(DEFAULT_SAMPLE_TEXT);
    setAudioFile(null);
    setAnalysis(null);
    setAnalysisError(null);
    setDuration(initialVoice?.duration_seconds ?? 0);
    setTrimStart(0);
    setTrimEnd(0);
    setFormError(null);
    setTranscribeError(null);
    setTranscribing(false);
    autoTranscribedKeyRef.current = null;
    transcribeAbortRef.current?.abort();
    transcribeAbortRef.current = null;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialVoice?.id, provider?.id]);

  useEffect(() => {
    if (!open) {
      stopRecordingStream();
      stopSelectionPreview();
      stopPreview();
      setFormError(null);
      transcribeAbortRef.current?.abort();
      transcribeAbortRef.current = null;
      autoTranscribedKeyRef.current = null;
      setTranscribing(false);
      setTranscribeError(null);
      return;
    }
    return () => {
      stopRecordingStream();
      stopSelectionPreview();
      transcribeAbortRef.current?.abort();
      transcribeAbortRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    if (!audioFile) {
      setClipUrl(null);
      return;
    }
    const url = URL.createObjectURL(audioFile);
    setClipUrl(url);
    return () => {
      URL.revokeObjectURL(url);
    };
  }, [audioFile]);

  useEffect(() => {
    if (!recording) {
      setRecordingSeconds(0);
      return;
    }
    const timer = window.setInterval(() => {
      setRecordingSeconds((seconds) => seconds + 1);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [recording]);

  // Analyze every candidate clip so step 2 opens with plain-English feedback.
  useEffect(() => {
    if (!audioFile) {
      setAnalysis(null);
      setAnalysisError(null);
      setAnalyzing(false);
      return;
    }
    let cancelled = false;
    setAnalyzing(true);
    setAnalysisError(null);
    const form = new FormData();
    form.append("file", audioFile);
    void api
      .analyzeClonedVoiceAudio(form)
      .then((result) => {
        if (cancelled) return;
        setAnalysis(result);
        setDuration(result.duration_seconds);
        setTrimStart(0);
        setTrimEnd(0);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setAnalysis(null);
        setAnalysisError(
          err instanceof Error ? err.message : "Could not analyze this clip.",
        );
      })
      .finally(() => {
        if (!cancelled) setAnalyzing(false);
      });
    return () => {
      cancelled = true;
    };
  }, [audioFile]);

  // Claim each preview error atomically with consumeError(errorId) so the
  // underlying VoiceCatalog does not also open a second CPU prompt or toast.
  useEffect(() => {
    if (!open) return;
    if (!previewError && !structuredError) return;
    if (!consumeError(errorId)) return;
    void presentVoicePreviewFailure(previewError, structuredError, {
      toastError,
      openEngineSetup,
      openModels: () => navigate("/models"),
      confirm,
      retryWithCpuFallback,
      extractGpuFallback,
      confirmCpuFallback,
    });
  }, [
    open,
    previewError,
    structuredError,
    errorId,
    consumeError,
    toastError,
    navigate,
    openEngineSetup,
    retryWithCpuFallback,
    confirm,
  ]);

  const startRecording = async () => {
    setFormError(null);
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === "undefined"
    ) {
      setFormError(
        "Microphone recording is unavailable in this browser. Choose an audio file instead.",
      );
      return;
    }
    try {
      const mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = mediaStream;
      setStream(mediaStream);
      chunksRef.current = [];
      const recorder = new MediaRecorder(mediaStream);
      recorderRef.current = recorder;
      recorder.ondataavailable = (event) => {
        if (event.data && event.data.size > 0) {
          chunksRef.current.push(event.data);
        }
      };
      recorder.onstop = () => {
        const mime = recorder.mimeType || "audio/webm";
        const ext = mime.includes("ogg") ? "ogg" : mime.includes("wav") ? "wav" : "webm";
        const blob = new Blob(chunksRef.current, { type: mime });
        setAudioFile(new File([blob], `mic-reference.${ext}`, { type: mime }));
        if (streamRef.current) {
          for (const track of streamRef.current.getTracks()) {
            track.stop();
          }
          streamRef.current = null;
        }
        setStream(null);
        setRecording(false);
      };
      recorder.start();
      setRecording(true);
    } catch (err) {
      setFormError(microphoneErrorMessage(err));
      stopRecordingStream();
    }
  };

  const clearAudio = () => {
    stopSelectionPreview();
    setAudioFile(null);
    setAnalysis(null);
    setAnalysisError(null);
    setDuration(0);
    setTrimStart(0);
    setTrimEnd(0);
  };

  const effectiveDuration =
    trimEnd > trimStart ? Math.max(0, trimEnd - trimStart) : duration;
  const lengthAdvice = clipLengthAdvice(
    effectiveDuration,
    variantMeta.recommendedSeconds ?? undefined,
  );
  const canTrimSilence = Boolean(
    analysis &&
      (analysis.silence_leading_sec > 0.15 || analysis.silence_trailing_sec > 0.15),
  );

  /** Identify a clip and its trim window so auto-detection runs once per cut. */
  const transcribeKey = audioFile
    ? `${audioFile.name}:${audioFile.size}:${audioFile.lastModified}:${trimStart}:${
        trimEnd > trimStart ? trimEnd : ""
      }`
    : "";

  /**
   * Detect the words spoken in the reference clip locally with Whisper.
   * Failures stay quiet: the field remains editable and the backend can still
   * detect the transcript when the user previews or saves.
   */
  const handleAutoTranscribe = async () => {
    if (!audioFile) return;
    transcribeAbortRef.current?.abort();
    const controller = new AbortController();
    transcribeAbortRef.current = controller;
    autoTranscribedKeyRef.current = transcribeKey;
    setTranscribing(true);
    setTranscribeError(null);
    try {
      const form = new FormData();
      form.append("file", audioFile);
      form.append("trim_start", String(trimStart));
      if (trimEnd > trimStart) form.append("trim_end", String(trimEnd));
      if (language) form.append("language", language);
      const result = await api.transcribeClonedVoiceAudio(form, controller.signal);
      if (controller.signal.aborted) return;
      const detected = (result.text || "").trim();
      if (!detected) {
        setTranscribeError(
          "No speech was detected in this clip. You can still type the words, or leave it blank to detect again on preview.",
        );
        return;
      }
      setTranscript(detected);
      if (result.language) {
        setLanguage((current) => current || result.language || "");
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      setTranscribeError(
        err instanceof Error ? err.message : "Could not detect speech in this clip.",
      );
    } finally {
      if (transcribeAbortRef.current === controller) {
        transcribeAbortRef.current = null;
        setTranscribing(false);
      }
    }
  };

  // Entering the name step of a transcript engine detects the words once.
  useEffect(() => {
    if (!open || initialVoice || step !== 2) return;
    if (!requiresTranscript || !audioFile) return;
    if (transcript.trim() || transcribing) return;
    if (autoTranscribedKeyRef.current === transcribeKey) return;
    autoTranscribedKeyRef.current = transcribeKey;
    void handleAutoTranscribe();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    open,
    initialVoice,
    step,
    requiresTranscript,
    audioFile,
    transcript,
    transcribing,
    transcribeKey,
  ]);

  const toggleSelectionPreview = () => {
    if (playingSelection) {
      stopSelectionPreview();
      return;
    }
    if (!clipUrl) return;
    stopSelectionPreview();
    const audio = new Audio(clipUrl);
    selectionAudioRef.current = audio;
    const start = trimStart > 0 ? trimStart : 0;
    const end = trimEnd > trimStart ? trimEnd : 0;
    audio.currentTime = start;
    setSelectionPlaybackTime(start);

    const tick = () => {
      if (selectionAudioRef.current !== audio) return;
      const now = audio.currentTime;
      if (end > 0 && now >= end) {
        stopSelectionPreview();
        return;
      }
      setSelectionPlaybackTime(now);
      playbackRafRef.current = window.requestAnimationFrame(tick);
    };

    audio.ontimeupdate = () => {
      if (end > 0 && audio.currentTime >= end) stopSelectionPreview();
    };
    audio.onended = () => stopSelectionPreview();
    audio.onerror = () => stopSelectionPreview();
    void audio.play().then(
      () => {
        setPlayingSelection(true);
        playbackRafRef.current = window.requestAnimationFrame(tick);
      },
      () => stopSelectionPreview(),
    );
  };

  const handleProcessAudio = async (action: "trim" | "normalize") => {
    if (!audioFile) {
      setFormError("Add a sample before cleaning it up.");
      return;
    }
    setProcessing(action);
    setFormError(null);
    try {
      const form = new FormData();
      form.append("file", audioFile);
      form.append("trim_start", String(trimStart));
      if (trimEnd > trimStart) form.append("trim_end", String(trimEnd));
      form.append("trim_silence", action === "trim" ? "true" : "false");
      form.append("normalize", action === "normalize" ? "true" : "false");
      const result = await api.processClonedVoiceAudio(form);
      setAudioFile(base64ToFile(result.audio_base64, "reference-processed.wav"));
      setAnalysis(result.analysis);
      setDuration(result.analysis.duration_seconds);
      setTrimStart(0);
      setTrimEnd(0);
      success(action === "trim" ? "Trimmed the silence." : "Normalized the volume.");
    } catch (err) {
      const message = err instanceof Error ? err.message : "Could not process the clip.";
      setFormError(message);
      toastError("Could not process the clip", { description: message });
    } finally {
      setProcessing(null);
    }
  };

  const resolvedName = useMemo(() => {
    if (initialVoice && !audioFile) {
      return name.trim() || initialVoice.name;
    }
    return resolveAutoCloneName(
      name,
      audioFile,
      engineName,
      (clonesData?.voices ?? []).map((voice) => voice.name),
    );
  }, [name, audioFile, engineName, clonesData?.voices, initialVoice]);
  const isAutoNamed = !name.trim();

  const previewKey = `model-cloner:${initialVoice?.id ?? "draft"}`;
  // The transcript is never required up front: Whisper fills it in when blank.
  const canPreview = Boolean(initialVoice || audioFile);
  const handlePreview = () => {
    if (!canPreview) return;
    if (audioFile) {
      void togglePreview(previewKey, {
        text: sampleText.trim() || DEFAULT_SAMPLE_TEXT,
        voice: initialVoice ? `clone:${initialVoice.id}` : "clone:__draft__",
        language: language || undefined,
        speed: appSpeed,
        tts_provider: engineId || undefined,
        variant_id: variantId || undefined,
        draftClone: {
          file: audioFile,
          transcript: transcript.trim(),
          trimStart,
          trimEnd: trimEnd > trimStart ? trimEnd : undefined,
          instruct: instruct.trim() || undefined,
        },
      });
      return;
    }
    if (!initialVoice) return;
    void togglePreview(previewKey, {
      text: sampleText.trim() || DEFAULT_SAMPLE_TEXT,
      voice: `clone:${initialVoice.id}`,
      language: language || undefined,
      speed: appSpeed,
      tts_provider: engineId || undefined,
      variant_id: variantId || undefined,
      instruct: instruct.trim() || undefined,
    });
  };

  const canGoNext =
    step === 0
      ? Boolean(audioFile)
      : step === 1
        ? Boolean(analysis) &&
          !analyzing &&
          effectiveDuration >= CLONE_MIN_SECONDS &&
          effectiveDuration <= CLONE_MAX_SECONDS
        : true;

  const needsConsent = !initialVoice || Boolean(audioFile);

  const handleSave = async (useAfter: boolean) => {
    setFormError(null);
    if (!audioFile && !initialVoice) {
      setFormError("Add a sample recording or audio file first.");
      return;
    }
    if (needsConsent && !consentConfirmed) {
      setFormError("Confirm that you have permission to use this voice before saving.");
      return;
    }
    if (audioFile && effectiveDuration < CLONE_MIN_SECONDS) {
      setFormError(
        `The sample is ${effectiveDuration.toFixed(1)}s. Cloning needs at least ${CLONE_MIN_SECONDS} seconds.`,
      );
      return;
    }
    if (audioFile && effectiveDuration > CLONE_MAX_SECONDS) {
      setFormError(
        `The sample is ${effectiveDuration.toFixed(1)}s. Trim it to ${CLONE_MAX_SECONDS} seconds or less.`,
      );
      return;
    }

    setSaving(true);
    try {
      const finalName = audioFile
        ? resolvedName
        : name.trim() || initialVoice?.name || resolvedName;

      let saved: ClonedVoiceRecord | null = null;
      if (!initialVoice) {
        const audioForm = new FormData();
        audioForm.append("file", audioFile!);
        audioForm.append("trim_start", String(trimStart));
        if (trimEnd > trimStart) audioForm.append("trim_end", String(trimEnd));
        audioForm.append("name", finalName);
        audioForm.append("transcript", transcript.trim());
        audioForm.append("consent_confirmed", "true");
        audioForm.append("engine_id", engineId);
        audioForm.append("variant_id", variantId);
        const result = await api.createClonedVoice(audioForm, {
          instruct: instruct.trim() || undefined,
        });
        saved = result.voice;
        success(`Saved cloned voice "${result.voice.name}".`);
      } else if (!audioFile) {
        // Editing metadata only: keep the saved sample and update the rest.
        const updated = await api.updateClonedVoice(initialVoice.id, {
          name: finalName,
          transcript: transcript.trim(),
          engine_id: engineId,
          variant_id: variantId,
          instruct: instruct.trim() || undefined,
        });
        saved = updated.voice;
        success(`Saved changes to "${saved.name}".`);
      } else {
        const audioForm = new FormData();
        audioForm.append("file", audioFile);
        audioForm.append("trim_start", String(trimStart));
        if (trimEnd > trimStart) audioForm.append("trim_end", String(trimEnd));
        const replaced = await api.replaceClonedVoiceAudio(initialVoice.id, audioForm);
        saved = replaced.voice;
        if (
          finalName !== saved.name ||
          transcript.trim() !== (saved.transcript || "") ||
          instruct.trim() !== (saved.instruct || "").trim() ||
          engineId !== (saved.engine_id || "") ||
          variantId !== (saved.variant_id || "")
        ) {
          const updated = await api.updateClonedVoice(saved.id, {
            name: finalName,
            transcript: transcript.trim(),
            engine_id: engineId,
            variant_id: variantId,
            instruct: instruct.trim() || undefined,
          });
          saved = updated.voice;
        }
        success(`Replaced the sample for "${saved.name}".`);
      }

      await invalidateVoices(queryClient);

      onSaved?.(saved);
      if (useAfter && onUseVoice) {
        onUseVoice(`clone:${saved.id}`, saved.name);
      }
      onClose();
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to save the cloned voice.";
      setFormError(message);
      toastError("Failed to save the cloned voice", { description: message });
    } finally {
      setSaving(false);
    }
  };

  const title = initialVoice
    ? `Replace sample for ${initialVoice.name}`
    : `Clone a voice for ${engineName}`;

  const stepIndicator = (
    <nav aria-label="Clone steps" className="w-full">
      <ol className="flex items-center gap-2">
        {CLONE_STEPS.map((label, index) => {
          const state = index < step ? "done" : index === step ? "current" : "todo";
          const reachable = index < step;
          return (
            <li key={label} className="flex min-w-0 flex-1 items-center gap-2">
              <button
                type="button"
                aria-current={state === "current" ? "step" : undefined}
                aria-disabled={index > step}
                tabIndex={reachable || state === "current" ? 0 : -1}
                onClick={() => {
                  if (reachable) setStep(index);
                }}
                className={cn(
                  "flex min-h-[44px] min-w-[44px] items-center gap-2 rounded-md px-1 text-left transition-colors ds-focus motion-reduce:transition-none sm:min-h-0 sm:min-w-0",
                  reachable ? "cursor-pointer" : "cursor-default",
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
              {index < CLONE_STEPS.length - 1 && (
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

  const sampleDropzone = (
    <div
      onDragOver={(event) => event.preventDefault()}
      onDrop={(event) => {
        event.preventDefault();
        const dropped = event.dataTransfer.files?.[0];
        if (dropped) {
          setAudioFile(dropped);
          setFormError(null);
        }
      }}
      className={cn(
        "relative flex flex-col items-center justify-center rounded-lg border border-dashed px-4 text-center transition-colors motion-reduce:transition-none",
        audioFile && !recording
          ? "gap-3 border-[var(--c-local)]/55 bg-[var(--c-local-soft)]/35 py-7"
          : "gap-3 border-[var(--c-border)] bg-[var(--c-surface)] py-8",
      )}
    >
      <input
        ref={fileInputRef}
        type="file"
        accept=".wav,.mp3,.flac,.ogg,.m4a,audio/*"
        className="hidden"
        onChange={(event) => {
          const picked = event.target.files?.[0] ?? null;
          if (picked) {
            setAudioFile(picked);
            setFormError(null);
          }
          event.target.value = "";
        }}
      />

      {audioFile && !recording ? (
        <>
          <button
            type="button"
            onClick={clearAudio}
            aria-label="Remove audio file"
            title="Remove audio file"
            className="absolute right-3 top-3 inline-flex min-h-11 min-w-11 cursor-pointer items-center justify-center rounded-md bg-transparent border-0 p-1 text-[var(--c-ink-3)] transition-colors hover:text-[var(--c-ink)] ds-focus motion-reduce:transition-none sm:min-h-0 sm:min-w-0"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>

          <span
            aria-hidden="true"
            className="flex h-10 w-10 items-center justify-center rounded-lg bg-[var(--c-local-soft)]"
            style={{ color: "var(--c-local)" }}
          >
            <FileAudio className="h-5 w-5" />
          </span>

          <div className="max-w-full space-y-0.5 px-6">
            <p className="truncate text-sm font-semibold text-[var(--c-ink)]">
              {audioFile.name}
            </p>
            <p className="text-[11.5px] tabular-nums text-[var(--c-ink-3)]">
              File size: {formatFileSize(audioFile.size)}
              {duration > 0 ? ` · ${duration.toFixed(1)}s` : ""}
            </p>
          </div>

          <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
            <Button
              size="sm"
              variant="secondary"
              className={TOUCH_TARGET}
              onClick={() => fileInputRef.current?.click()}
            >
              <Upload className="h-3.5 w-3.5" aria-hidden="true" />
              Choose another file
            </Button>
            <Button
              size="sm"
              variant="ghost"
              className={TOUCH_TARGET}
              onClick={() => void startRecording()}
            >
              <Mic className="h-3.5 w-3.5" aria-hidden="true" />
              Record instead
            </Button>
          </div>
        </>
      ) : (
        <>
          <Mic className="h-5 w-5 text-[var(--c-ink-3)]" aria-hidden="true" />
          <p className="text-xs text-[var(--c-ink-2)]">
            Drop an audio file here, choose one, or record in your browser.
          </p>
          <div className="flex w-full flex-col items-stretch justify-center gap-2 sm:w-auto sm:flex-row sm:items-center">
            <Button
              variant="secondary"
              className={TOUCH_TARGET}
              onClick={() => fileInputRef.current?.click()}
            >
              <Upload className="h-3.5 w-3.5" aria-hidden="true" />
              Choose audio file
            </Button>
            {recording ? (
              <Button variant="danger" className={TOUCH_TARGET} onClick={stopRecordingStream}>
                <Square className="h-3.5 w-3.5" aria-hidden="true" />
                Stop recording ({recordingSeconds}s)
              </Button>
            ) : (
              <Button
                variant="secondary"
                className={TOUCH_TARGET}
                onClick={() => void startRecording()}
              >
                <Mic className="h-3.5 w-3.5" aria-hidden="true" />
                Record in browser
              </Button>
            )}
          </div>
          {recording && (
            <div className="w-full max-w-sm space-y-1.5">
              <MicrophoneLevelMeter
                stream={stream}
                active={recording}
                label="Microphone input level"
              />
              <p className="text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                Recording {recordingSeconds}s
              </p>
            </div>
          )}
        </>
      )}
    </div>
  );

  const stepOne = (
    <section className="space-y-3">
      <div>
        <h4 className="text-sm font-semibold text-[var(--c-ink)]">Add a sample</h4>
        <p className="mt-1 text-[11.5px] text-[var(--c-ink-3)]">
          One clean recording of the voice is all this model needs. Aim for{" "}
          {variantMeta.recommendedSeconds
            ? `${Math.round(variantMeta.recommendedSeconds[0])} to ${Math.round(variantMeta.recommendedSeconds[1])} seconds`
            : "10 to 20 seconds"}
          .
        </p>
      </div>
      {sampleDropzone}
    </section>
  );

  const trimAndAnalysis = (
    <>
      <AudioWaveform
        file={audioFile!}
        startSeconds={trimStart}
        endSeconds={trimEnd > 0 ? trimEnd : undefined}
        playbackTime={playingSelection ? selectionPlaybackTime : undefined}
        playing={playingSelection}
        onDuration={setDuration}
        onTrimChange={(start, end) => {
          setTrimStart(start);
          setTrimEnd(end);
        }}
      />

      {analyzing ? (
        <p className="inline-flex items-center gap-2 text-[11.5px] text-[var(--c-ink-3)]">
          <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
          Checking the sample...
        </p>
      ) : analysisError ? (
        <Alert tone="warning">{analysisError}</Alert>
      ) : analysis ? (
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <p
              className={cn(
                "text-[12px] font-medium",
                lengthAdvice.tone === "danger"
                  ? "text-[var(--c-danger)]"
                  : lengthAdvice.tone === "warning"
                    ? "text-[var(--c-warning)]"
                    : "text-[var(--c-success)]",
              )}
            >
              {lengthAdvice.message}
            </p>
            <span className="text-[11px] tabular-nums text-[var(--c-ink-3)]">
              {analysis.sample_rate} Hz · Level {analysis.rms_db.toFixed(1)} dB · Peak{" "}
              {analysis.peak_db.toFixed(1)} dB
            </span>
          </div>
          {analysis.noise_warning && (
            <p className="text-[11px] text-[var(--c-warning)]">{analysis.noise_warning}</p>
          )}
          {(analysis.silence_leading_sec > 0.15 ||
            analysis.silence_trailing_sec > 0.15) && (
            <p className="text-[11px] text-[var(--c-ink-3)]">
              Silence: {analysis.silence_leading_sec.toFixed(1)}s at the start,{" "}
              {analysis.silence_trailing_sec.toFixed(1)}s at the end.
            </p>
          )}
          {analysis.issues.length > 0 && (
            <ul className="space-y-1 pt-0.5">
              {analysis.issues.map((issue) => (
                <li
                  key={issue}
                  className="rounded-md border border-[var(--c-border)] px-2.5 py-1.5 text-[11px] text-[var(--c-ink-2)]"
                >
                  {issue}
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-2 border-t border-[var(--c-border)] pt-3">
        <Button
          size="sm"
          variant="secondary"
          className={TOUCH_TARGET}
          disabled={processing !== null || !canTrimSilence}
          onClick={() => void handleProcessAudio("trim")}
        >
          {processing === "trim" ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
          ) : (
            <Scissors className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          Trim silence
        </Button>
        <Button
          size="sm"
          variant="secondary"
          className={TOUCH_TARGET}
          disabled={processing !== null}
          onClick={() => void handleProcessAudio("normalize")}
        >
          {processing === "normalize" ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
          ) : (
            <Volume2 className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          Normalize volume
        </Button>
      </div>
    </>
  );

  const stepTwo = (
    <section className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h4 className="text-sm font-semibold text-[var(--c-ink)]">Check and trim</h4>
          <p className="mt-1 text-[11.5px] text-[var(--c-ink-3)]">
            Drag the handles to isolate clean speech. Sound bars fill as the clip plays.
          </p>
        </div>
        {audioFile && (
          <Button
            size="sm"
            variant={playingSelection ? "accent" : "secondary"}
            className={TOUCH_TARGET}
            onClick={toggleSelectionPreview}
          >
            {playingSelection ? (
              <Square className="h-3.5 w-3.5" aria-hidden="true" />
            ) : (
              <Play className="h-3.5 w-3.5" aria-hidden="true" />
            )}
            {playingSelection ? "Stop selection" : "Play selection"}
          </Button>
        )}
      </div>
      {!audioFile ? (
        <p className="text-[11.5px] text-[var(--c-ink-3)]">Add a sample to check it here.</p>
      ) : (
        <div className="space-y-4">{trimAndAnalysis}</div>
      )}
    </section>
  );

  const nameField = (
    <div className="space-y-1.5">
      <label
        htmlFor="model-cloner-name"
        className="block text-xs font-medium text-[var(--c-ink)]"
      >
        Voice name (optional)
      </label>
      <Input
        id="model-cloner-name"
        value={name}
        onChange={(event) => setName(event.target.value)}
        placeholder={`Leave blank for "${resolvedName}"`}
      />
    </div>
  );

  const transcriptField = requiresTranscript ? (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label
          htmlFor="model-cloner-transcript"
          className="block text-xs font-medium text-[var(--c-ink)]"
        >
          Transcript (auto-detected with Whisper)
        </label>
        <Button
          size="sm"
          variant="ghost"
          className={TOUCH_TARGET}
          disabled={transcribing || !audioFile}
          onClick={() => void handleAutoTranscribe()}
        >
          {transcribing ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
          ) : (
            <AudioLines className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          {transcribing ? "Detecting speech..." : "Detect speech"}
        </Button>
      </div>
      <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
        Detected automatically from your clip with Whisper. You can edit it if needed,
        or leave it blank to detect on preview.
      </p>
      <Textarea
        id="model-cloner-transcript"
        rows={2}
        value={transcript}
        onChange={(event) => {
          setTranscript(event.target.value);
          setTranscribeError(null);
        }}
        placeholder="Leave blank to detect the words automatically..."
      />
      {transcribeError && <Alert tone="warning">{transcribeError}</Alert>}
    </div>
  ) : null;

  const instructField = supportsCloneDirection ? (
    <div className="space-y-1.5">
      <label
        htmlFor="cloner-instruct"
        className="block text-xs font-medium text-[var(--c-ink)]"
      >
        Voice direction (optional)
      </label>
      <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
        Describe how this voice should sound. The engine applies the direction to every
        line it reads.
      </p>
      <Textarea
        id="cloner-instruct"
        rows={2}
        value={instruct}
        onChange={(event) => setInstruct(event.target.value)}
        placeholder="Optional delivery or emotion style, e.g. warm calm audiobook narrator, gentle pace"
      />
    </div>
  ) : null;

  const languageField = showLanguageSelect ? (
    <div className="space-y-1.5">
      <span className="block text-xs font-medium text-[var(--c-ink)]">Preview language</span>
      <LanguageSelect
        value={language}
        onChange={setLanguage}
        options={languageOptions}
        ariaLabel="Preview language"
      />
    </div>
  ) : null;

  const previewBlock = (
    <div className="space-y-2 border-t border-[var(--c-border)] pt-3">
      <label
        htmlFor="model-cloner-sample-text"
        className="block text-xs font-medium text-[var(--c-ink)]"
      >
        Preview text
      </label>
      <Textarea
        id="model-cloner-sample-text"
        rows={2}
        value={sampleText}
        onChange={(event) => setSampleText(event.target.value)}
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[10.5px] text-[var(--c-ink-3)]">
          Uses the shared Language and Speech Speed settings.
        </p>
        <Button
          size="sm"
          variant={
            loadingKey === previewKey || playingKey === previewKey
              ? "accent"
              : "secondary"
          }
          className={cn(
            TOUCH_TARGET,
            loadingKey === previewKey && "cursor-wait opacity-60",
          )}
          disabled={!canPreview}
          aria-busy={loadingKey === previewKey || undefined}
          onClick={handlePreview}
        >
          {loadingKey === previewKey ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
          ) : playingKey === previewKey ? (
            <Square className="h-3.5 w-3.5" aria-hidden="true" />
          ) : (
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          {playingKey === previewKey ? "Stop preview" : "Preview voice"}
        </Button>
      </div>
    </div>
  );

  const consentBlock = (
    <div className="space-y-3">
      <label
        htmlFor="model-cloner-consent"
        className="flex min-h-11 cursor-pointer items-center gap-3 rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)] px-3.5 py-2.5 transition-colors motion-reduce:transition-none hover:border-[var(--c-border-strong)] has-[:checked]:border-[var(--c-accent)]"
      >
        <input
          id="model-cloner-consent"
          type="checkbox"
          checked={consentConfirmed}
          onChange={(event) => setConsentConfirmed(event.target.checked)}
          className="peer sr-only"
        />
        <span
          aria-hidden="true"
          className={cn(
            "flex h-5 w-5 shrink-0 items-center justify-center rounded-md border transition-colors motion-reduce:transition-none peer-focus-visible:outline-none peer-focus-visible:border-[var(--c-focus-border)]",
            consentConfirmed
              ? "border-[var(--c-accent)] bg-[var(--c-accent)] text-[var(--c-primary-ink)]"
              : "border-[var(--c-border-strong)] bg-[var(--c-surface)] text-transparent",
          )}
        >
          <Check className="h-3.5 w-3.5" strokeWidth={2.5} aria-hidden="true" />
        </span>
        <span className="text-xs font-medium text-[var(--c-ink)]">
          I confirm I have permission to use this voice
        </span>
      </label>

      <div className="space-y-1 text-[11px] leading-relaxed text-[var(--c-ink-3)]">
        <p className="font-medium text-[var(--c-ink-2)]">What counts as permission?</p>
        <p>
          Use your own voice, or a voice you have written permission to use. Do not clone
          someone else's voice without their consent.
        </p>
      </div>

      <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
        {storageDir
          ? `Saved on this device in ${storageDir}.`
          : "Saved on this device."}{" "}
        To delete it, use Delete on its voice row; that removes the reference clip from
        disk.
      </p>

      {formError && <Alert tone="danger">{formError}</Alert>}
    </div>
  );

  const stepThree = (
    <section className="space-y-4">
      <div>
        <h4 className="text-sm font-semibold text-[var(--c-ink)]">Name and preview</h4>
        <p className="mt-1 text-[11.5px] text-[var(--c-ink-3)]">
          Optional name, or leave it blank to name automatically.
        </p>
      </div>
      {nameField}
      {transcriptField}
      {instructField}
      {languageField}
      {previewBlock}
    </section>
  );

  const stepFour = (
    <section className="space-y-4">
      <div>
        <h4 className="text-sm font-semibold text-[var(--c-ink)]">Save</h4>
        <p className="mt-1 text-[11.5px] text-[var(--c-ink-3)]">
          One last check before saving this voice locally.
        </p>
      </div>

      <dl className="divide-y divide-[var(--c-border)] rounded-lg border border-[var(--c-border)] px-3.5 text-xs">
        <div className="flex items-baseline justify-between gap-3 py-2">
          <dt className="text-[var(--c-ink-3)]">Voice name</dt>
          <dd className="truncate font-medium text-[var(--c-ink)]">
            {resolvedName}
            {isAutoNamed && (
              <span className="ml-1.5 text-[11px] font-normal text-[var(--c-ink-3)]">
                (auto)
              </span>
            )}
          </dd>
        </div>
        <div className="flex items-baseline justify-between gap-3 py-2">
          <dt className="text-[var(--c-ink-3)]">Model</dt>
          <dd className="truncate text-[var(--c-ink-2)]">{engineName}</dd>
        </div>
        {supportsCloneDirection && instruct.trim() && (
          <div className="flex items-baseline justify-between gap-3 py-2">
            <dt className="shrink-0 text-[var(--c-ink-3)]">Voice direction</dt>
            <dd className="min-w-0 truncate text-right text-[var(--c-ink-2)]" title={instruct}>
              {instruct.trim()}
            </dd>
          </div>
        )}
        <div className="flex items-baseline justify-between gap-3 py-2">
          <dt className="text-[var(--c-ink-3)]">
            {initialVoice ? "New sample" : "Sample"}
          </dt>
          <dd className="truncate tabular-nums text-[var(--c-ink-2)]">
            {audioFile?.name || "Recorded sample"} ({effectiveDuration.toFixed(1)}s)
          </dd>
        </div>
      </dl>

      {consentBlock}
    </section>
  );

  // Editing an existing clone is one calm page: name, an optional replacement
  // clip with its trim/analysis tools, transcript and preview, then consent
  // only when a new clip was attached.
  const editView = (
    <section className="space-y-5">
      <div>
        <h4 className="text-sm font-semibold text-[var(--c-ink)]">Replace sample</h4>
        <p className="mt-1 text-[11.5px] text-[var(--c-ink-3)]">
          Update the name or transcript, or add a new clip to replace the saved sample.
        </p>
      </div>

      {nameField}

      <div className="space-y-1.5">
        <span className="block text-xs font-medium text-[var(--c-ink)]">Reference audio</span>
        <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
          Optional. Add a clip only when you want to replace the saved sample.
        </p>
        {sampleDropzone}
      </div>

      {audioFile && <div className="space-y-4">{trimAndAnalysis}</div>}

      {transcriptField}
      {instructField}
      {languageField}
      {previewBlock}
      {needsConsent ? consentBlock : formError && <Alert tone="danger">{formError}</Alert>}
    </section>
  );

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      subtitle="The model is fixed. Your sample, a quick check, and a name are all it needs."
      maxWidth="max-w-xl"
      footer={
        initialVoice ? (
          <ModalFooter>
            <Button
              variant="ghost"
              className={TOUCH_TARGET}
              disabled={saving}
              onClick={onClose}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              className={TOUCH_TARGET}
              disabled={saving}
              onClick={() => void handleSave(false)}
            >
              {saving ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
              ) : (
                <Check className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {saving ? "Saving..." : audioFile ? "Replace sample" : "Save changes"}
            </Button>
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
              <Button variant="ghost" className={TOUCH_TARGET} onClick={onClose}>
                Cancel
              </Button>
            )}
            {step < CLONE_STEPS.length - 1 ? (
              <Button
                variant="primary"
                className={TOUCH_TARGET}
                disabled={!canGoNext}
                onClick={() => setStep((current) => current + 1)}
              >
                Next
                <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Button>
            ) : (
              <Button
                variant="primary"
                className={TOUCH_TARGET}
                disabled={saving}
                onClick={() => void handleSave(true)}
              >
                {saving ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                ) : (
                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {saving ? "Saving..." : "Save"}
              </Button>
            )}
          </ModalFooter>
        )
      }
    >
      <div className="space-y-4">
        {!initialVoice && (
          <div className="border-b border-[var(--c-border)] pb-3">{stepIndicator}</div>
        )}
        {variantMeta.watermarkNote && (
          <p className="text-[11px] text-[var(--c-ink-3)]">{variantMeta.watermarkNote}</p>
        )}
        {initialVoice ? (
          editView
        ) : (
          <>
            {step === 0 && stepOne}
            {step === 1 && stepTwo}
            {step === 2 && stepThree}
            {step === 3 && stepFour}
          </>
        )}
      </div>
    </Modal>
  );
}
