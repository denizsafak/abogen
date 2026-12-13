import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  ChevronDown,
  Copy,
  Download,
  Loader2,
  Mic,
  Pencil,
  Play,
  Plus,
  Scissors,
  Settings,
  Square,
  Trash2,
  Upload,
  Volume2,
} from "lucide-react";
import {
  api,
  type ClonedVoiceAnalysis,
  type ClonedVoiceRecord,
  type ProviderDescriptor,
} from "../../api/client";
import { SettingsField } from "../settings/SettingsField";
import {
  ActionMenu,
  Alert,
  Badge,
  Button,
  Checkbox,
  Dropdown,
  EmptyState,
  IconButton,
  Input,
  ListRow,
  Modal,
  ModalFooter,
  SearchInput,
  Textarea,
  cn,
  useDialog,
} from "../ui";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import {
  formatCloneLengthAdvice,
  formatProviderName,
  readCloneVariantMeta,
  type CloneVariantMeta,
} from "./voiceUtils";
import { AudioWaveform, MicrophoneLevelMeter, clipLengthAdvice } from "./ReferenceAudio";

export interface VoiceClonerModalProps {
  open: boolean;
  onClose: () => void;
  provider?: ProviderDescriptor | null;
  /** Every provider descriptor, used as a fallback engine list. */
  providers?: ProviderDescriptor[];
  onUseVoice?: (voiceId: string, displayName: string) => void;
  /** The preview sentence chosen on the Voices page. */
  previewText?: string;
}

const DEFAULT_SAMPLE_TEXT =
  "Hello! This is a preview of my cloned audiobook narrator voice.";

interface CloneEngineOption {
  engineId: string;
  engineName: string;
  variants: { id: string; name: string; meta: CloneVariantMeta }[];
}

function base64ToFile(base64: string, filename: string): File {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return new File([bytes], filename, { type: "audio/wav" });
}

function parseSeconds(value: string, fallback: number): number {
  const parsed = Number.parseFloat(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

/**
 * Voice Cloner studio: an audio-centered guided workspace.
 *
 * The left list (desktop) keeps saved local reference voices; the main area
 * walks one job at a time: bring in a clip, trim it, check its quality, add
 * the transcript the chosen engine needs, then save the clone.
 */
export function VoiceClonerModal({
  open,
  onClose,
  provider = null,
  providers: providersProp,
  onUseVoice,
  previewText,
}: VoiceClonerModalProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { confirm, prompt } = useDialog();
  const { success, error: toastError } = useToast();
  const { values: settingValues, schemaByKey } = useSettings();
  const { playingKey, loadingKey, togglePreview, stopPreview } = useVoicePreview();

  const [mode, setMode] = useState<"create" | "edit">("create");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [mobileListOpen, setMobileListOpen] = useState(false);
  const [search, setSearch] = useState("");

  const [engineId, setEngineId] = useState("");
  const [variantId, setVariantId] = useState("");

  const [newName, setNewName] = useState("");
  const [transcript, setTranscript] = useState("");
  const [trimStart, setTrimStart] = useState("0");
  const [trimEnd, setTrimEnd] = useState("");
  const [consentConfirmed, setConsentConfirmed] = useState(false);
  const [audioFile, setAudioFile] = useState<File | null>(null);
  const [localClipUrl, setLocalClipUrl] = useState<string | null>(null);
  const [savedFile, setSavedFile] = useState<File | null>(null);
  const [savedFileUrl, setSavedFileUrl] = useState<string | null>(null);
  const [recording, setRecording] = useState(false);
  const [recordingSeconds, setRecordingSeconds] = useState(0);
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [clipDuration, setClipDuration] = useState(0);
  const [analysis, setAnalysis] = useState<ClonedVoiceAnalysis | null>(null);
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [processing, setProcessing] = useState<null | "trim" | "normalize">(null);
  const [playingSelection, setPlayingSelection] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [sampleText, setSampleText] = useState(DEFAULT_SAMPLE_TEXT);
  const [formError, setFormError] = useState<string | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const selectionAudioRef = useRef<HTMLAudioElement | null>(null);

  const { data: providersData } = useQuery({
    queryKey: ["providers"],
    queryFn: api.getProviders,
    enabled: open && !providersProp?.length,
    staleTime: 60_000,
  });
  const providers = providersProp?.length
    ? providersProp
    : providersData?.providers ?? [];

  const { data: modelsCatalog } = useQuery({
    queryKey: ["models-catalog"],
    queryFn: api.getModelsCatalog,
    enabled: open,
    staleTime: 60_000,
  });

  const { data: clonesData } = useQuery({
    queryKey: ["cloned-voices"],
    queryFn: api.getClonedVoices,
    enabled: open,
  });

  const clones = useMemo(() => clonesData?.voices ?? [], [clonesData?.voices]);
  const selectedClone = useMemo(
    () => clones.find((clone) => clone.id === selectedId) ?? null,
    [clones, selectedId],
  );

  const appLanguage = String(settingValues.language || "en-US");
  const appSpeed = typeof settingValues.speed === "number" ? settingValues.speed : 1.0;

  // Installed, ready cloning weights, with their own clip guidance.
  const cloneEngines = useMemo<CloneEngineOption[]>(() => {
    const out: CloneEngineOption[] = [];
    for (const engine of modelsCatalog?.engines ?? []) {
      const variants = (engine.variants ?? [])
        .filter(
          (variant) =>
            variant.installed &&
            variant.ready &&
            (variant.capabilities ?? []).includes("voice_cloning"),
        )
        .map((variant) => ({
          id: variant.id,
          name: variant.name || variant.id,
          meta: readCloneVariantMeta(variant),
        }));
      if (variants.length > 0) {
        out.push({
          engineId: engine.id,
          engineName: engine.name || engine.id,
          variants,
        });
      }
    }
    if (out.length > 0) return out;
    for (const engine of providers) {
      const variants = (engine.variants ?? [])
        .filter(
          (variant) =>
            variant.installed &&
            variant.ready &&
            (variant.capabilities ?? []).includes("voice_cloning"),
        )
        .map((variant) => ({
          id: variant.id,
          name: variant.name || variant.id,
          meta: readCloneVariantMeta(variant),
        }));
      if (variants.length > 0) {
        out.push({
          engineId: engine.id,
          engineName: engine.name || engine.id,
          variants,
        });
      }
    }
    return out;
  }, [modelsCatalog, providers]);

  useEffect(() => {
    if (!open) return;
    const ids = cloneEngines.map((engine) => engine.engineId);
    setEngineId((prev) => {
      if (prev && ids.includes(prev)) return prev;
      if (provider && ids.includes(provider.id)) return provider.id;
      return ids[0] ?? prev;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, cloneEngines, provider?.id]);

  useEffect(() => {
    const engine = cloneEngines.find((item) => item.engineId === engineId);
    if (!engine) return;
    setVariantId((prev) =>
      prev && engine.variants.some((variant) => variant.id === prev)
        ? prev
        : (engine.variants[0]?.id ?? ""),
    );
  }, [engineId, cloneEngines]);

  const activeVariant =
    cloneEngines
      .find((engine) => engine.engineId === engineId)
      ?.variants.find((variant) => variant.id === variantId) ?? null;
  const variantMeta = activeVariant?.meta ?? readCloneVariantMeta(null);
  const recommendedRange = variantMeta.recommendedSeconds ?? undefined;
  const savedVariantMeta =
    cloneEngines
      .find((engine) => engine.engineId === selectedClone?.engine_id)
      ?.variants.find((variant) => variant.id === selectedClone?.variant_id)?.meta ?? null;
  const requiresTranscript =
    variantMeta.requiresTranscript ||
    (mode === "edit" ? Boolean(savedVariantMeta?.requiresTranscript) : false);

  const activeFile = audioFile ?? (mode === "edit" ? savedFile : null);
  const activeClipUrl = audioFile
    ? localClipUrl
    : mode === "edit" && selectedClone
      ? api.clonedVoiceAudioUrl(selectedClone.id)
      : savedFileUrl;

  useEffect(() => {
    if (!audioFile) {
      setLocalClipUrl(null);
      return;
    }
    const url = URL.createObjectURL(audioFile);
    setLocalClipUrl(url);
    return () => {
      URL.revokeObjectURL(url);
    };
  }, [audioFile]);

  // Edit mode decodes the saved clip so the same trim and quality tools work
  // on it before the user replaces it.
  useEffect(() => {
    if (!open || mode !== "edit" || !selectedClone || audioFile) {
      setSavedFile(null);
      setSavedFileUrl(null);
      return;
    }
    let cancelled = false;
    let objectUrl: string | null = null;
    void fetch(api.clonedVoiceAudioUrl(selectedClone.id))
      .then((response) => response.blob())
      .then((blob) => {
        if (cancelled) return;
        const file = new File([blob], `${selectedClone.id}.wav`, {
          type: blob.type || "audio/wav",
        });
        setSavedFile(file);
        objectUrl = URL.createObjectURL(file);
        setSavedFileUrl(objectUrl);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [open, mode, selectedClone, audioFile]);

  useEffect(() => {
    const file = audioFile ?? (mode === "edit" ? savedFile : null);
    if (!file) {
      setAnalysis(null);
      setAnalysisError(null);
      setAnalyzing(false);
      return;
    }
    let cancelled = false;
    setAnalyzing(true);
    setAnalysisError(null);
    const form = new FormData();
    form.append("file", file);
    void api
      .analyzeClonedVoiceAudio(form)
      .then((result) => {
        if (cancelled) return;
        setAnalysis(result);
        setClipDuration(result.duration_seconds);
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
  }, [audioFile, mode, savedFile]);

  useEffect(() => {
    if (!open) {
      stopRecordingStream();
      stopSelectionPreview();
      stopPreview();
      setSettingsOpen(false);
      setMobileListOpen(false);
      setFormError(null);
      return;
    }
    if (previewText?.trim()) setSampleText(previewText.trim());
    return () => {
      stopRecordingStream();
      stopSelectionPreview();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, previewText]);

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

  const stopSelectionPreview = () => {
    const audio = selectionAudioRef.current;
    if (audio) {
      audio.pause();
      audio.removeAttribute("src");
      audio.load();
      selectionAudioRef.current = null;
    }
    setPlayingSelection(false);
  };

  const trimStartValue = Math.max(0, parseSeconds(trimStart, 0));
  const trimEndValue = trimEnd.trim()
    ? parseSeconds(trimEnd, clipDuration || 0)
    : clipDuration || 0;

  const toggleSelectionPreview = () => {
    if (playingSelection) {
      stopSelectionPreview();
      return;
    }
    if (!activeClipUrl) return;
    stopSelectionPreview();
    const audio = new Audio(activeClipUrl);
    selectionAudioRef.current = audio;
    const end = trimEndValue > trimStartValue ? trimEndValue : clipDuration;
    audio.currentTime = trimStartValue;
    audio.ontimeupdate = () => {
      if (end > 0 && audio.currentTime >= end) stopSelectionPreview();
    };
    audio.onended = () => stopSelectionPreview();
    audio.onerror = () => stopSelectionPreview();
    void audio.play().then(
      () => setPlayingSelection(true),
      () => stopSelectionPreview(),
    );
  };

  const resolveActiveFile = async (): Promise<File | null> => {
    if (audioFile) return audioFile;
    if (mode === "edit" && selectedClone) {
      try {
        const response = await fetch(api.clonedVoiceAudioUrl(selectedClone.id));
        const blob = await response.blob();
        return new File([blob], `${selectedClone.id}.wav`, {
          type: blob.type || "audio/wav",
        });
      } catch {
        return null;
      }
    }
    return null;
  };

  const handleProcessAudio = async (action: "trim" | "normalize") => {
    const file = await resolveActiveFile();
    if (!file) {
      setFormError("Add or open a reference clip first.");
      return;
    }
    setProcessing(action);
    setFormError(null);
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("trim_start", String(trimStartValue));
      form.append("trim_end", String(trimEndValue > 0 ? trimEndValue : 0));
      form.append("trim_silence", action === "trim" ? "true" : "false");
      form.append("normalize", action === "normalize" ? "true" : "false");
      const result = await api.processClonedVoiceAudio(form);
      setAudioFile(base64ToFile(result.audio_base64, "reference-processed.wav"));
      setAnalysis(result.analysis);
      setClipDuration(result.analysis.duration_seconds);
      setTrimStart("0");
      setTrimEnd("");
      success(
        action === "trim" ? "Trimmed the silence." : "Normalized the loudness.",
      );
    } catch (err) {
      const message = err instanceof Error ? err.message : "Could not process the clip";
      setFormError(message);
      toastError("Could not process the clip", { description: message });
    } finally {
      setProcessing(null);
    }
  };

  const startRecording = async () => {
    setFormError(null);
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === "undefined"
    ) {
      setFormError(
        "Microphone recording is unavailable in this browser. Upload an audio file instead.",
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
      setFormError(
        err instanceof Error
          ? `Could not access microphone: ${err.message}`
          : "Could not access microphone.",
      );
      stopRecordingStream();
    }
  };

  const clearAudio = () => {
    stopSelectionPreview();
    setAudioFile(null);
    setSavedFile(null);
    setAnalysis(null);
    setAnalysisError(null);
    setClipDuration(0);
    setTrimStart("0");
    setTrimEnd("");
  };

  const resetDraft = () => {
    stopSelectionPreview();
    setMode("create");
    setSelectedId(null);
    setNewName("");
    setTranscript("");
    setTrimStart("0");
    setTrimEnd("");
    setConsentConfirmed(false);
    setAudioFile(null);
    setSavedFile(null);
    setAnalysis(null);
    setAnalysisError(null);
    setClipDuration(0);
    setFormError(null);
  };

  const dirty =
    mode === "create"
      ? Boolean(
          newName.trim() ||
            transcript.trim() ||
            audioFile ||
            consentConfirmed ||
            trimEnd.trim(),
        )
      : Boolean(
          selectedClone &&
            (newName !== selectedClone.name ||
              transcript !== (selectedClone.transcript || "") ||
              Boolean(audioFile) ||
              trimEnd.trim()),
        );

  const discardIfNeeded = async (reason: string): Promise<boolean> => {
    if (!dirty) return true;
    return confirm({
      title: "Discard unsaved changes?",
      description: `${reason} The current reference voice edits will be lost.`,
      confirmLabel: "Discard",
      destructive: true,
    });
  };

  const handleClose = async () => {
    if (!(await discardIfNeeded("You are closing the Voice Cloner."))) return;
    stopRecordingStream();
    stopSelectionPreview();
    stopPreview();
    onClose();
  };

  const enterCreateMode = () => {
    setMobileListOpen(false);
    if (dirty) {
      void discardIfNeeded("You are starting a new reference voice.").then((ok) => {
        if (ok) resetDraft();
      });
      return;
    }
    resetDraft();
  };

  const applyClone = (clone: ClonedVoiceRecord) => {
    setMode("edit");
    setSelectedId(clone.id);
    if (clone.engine_id) setEngineId(clone.engine_id);
    if (clone.variant_id) setVariantId(clone.variant_id);
    setNewName(clone.name);
    setTranscript(clone.transcript || "");
    setAudioFile(null);
    setSavedFile(null);
    setAnalysis(null);
    setAnalysisError(null);
    setClipDuration(clone.duration_seconds);
    setTrimStart("0");
    setTrimEnd("");
    setFormError(null);
    stopSelectionPreview();
  };

  const selectClone = (clone: ClonedVoiceRecord) => {
    setMobileListOpen(false);
    if (selectedId === clone.id && mode === "edit") return;
    if (dirty) {
      void discardIfNeeded("You are switching to another saved voice.").then((ok) => {
        if (ok) applyClone(clone);
      });
      return;
    }
    applyClone(clone);
  };

  const startReplacingSample = (clone: ClonedVoiceRecord) => {
    const openPicker = () => {
      applyClone(clone);
      window.setTimeout(() => fileInputRef.current?.click(), 0);
    };
    if (dirty) {
      void discardIfNeeded("You are replacing this voice's sample.").then((ok) => {
        if (ok) openPicker();
      });
      return;
    }
    openPicker();
  };

  const buildAudioForm = (file: File): FormData => {
    const form = new FormData();
    form.append("file", file);
    form.append("trim_start", String(trimStartValue));
    if (trimEndValue > trimStartValue) {
      form.append("trim_end", String(trimEndValue));
    }
    return form;
  };

  const handleSave = async (useAfter: boolean): Promise<ClonedVoiceRecord | null> => {
    setFormError(null);
    if (!newName.trim()) {
      setFormError("Enter a name for the cloned voice.");
      return null;
    }
    const needsConsent = mode === "create" || Boolean(audioFile);
    if (needsConsent && !consentConfirmed) {
      setFormError(
        "Confirm that you have the right and permission to use this voice before saving.",
      );
      return null;
    }
    if (requiresTranscript && !transcript.trim()) {
      setFormError(
        "This engine needs the exact transcript of the reference clip. Add it before saving.",
      );
      return null;
    }
    if (mode === "create" && !audioFile) {
      setFormError("Upload or record a reference clip first.");
      return null;
    }
    if (trimEndValue > 0 && trimEndValue <= trimStartValue) {
      setFormError("Trim end must be greater than trim start.");
      return null;
    }

    setSubmitting(true);
    try {
      let saved: ClonedVoiceRecord | null = null;

      if (mode === "create" && audioFile) {
        const form = buildAudioForm(audioFile);
        form.append("name", newName.trim());
        form.append("transcript", transcript.trim());
        form.append("consent_confirmed", "true");
        form.append("engine_id", engineId);
        form.append("variant_id", variantId);
        const res = await api.createClonedVoice(form);
        saved = res.voice;
        success(
          res.voice.noise_warning
            ? `Saved "${res.voice.name}" (${res.voice.noise_warning})`
            : `Saved local cloned voice "${res.voice.name}".`,
        );
      } else if (selectedClone) {
        let current = selectedClone;
        if (audioFile) {
          const form = buildAudioForm(audioFile);
          const res = await api.replaceClonedVoiceAudio(current.id, form);
          current = res.voice;
        }
        if (
          newName.trim() !== current.name ||
          transcript.trim() !== (current.transcript || "")
        ) {
          const res = await api.updateClonedVoice(current.id, {
            name: newName.trim(),
            transcript: transcript.trim(),
          });
          current = res.voice;
        }
        saved = current;
        success(`Updated "${current.name}".`);
      }

      await queryClient.invalidateQueries({ queryKey: ["cloned-voices"] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });

      if (saved) {
        applyClone(saved);
        if (useAfter && onUseVoice) {
          onUseVoice(`clone:${saved.id}`, saved.name);
          onClose();
        }
        return saved;
      }
      return null;
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to save cloned voice";
      setFormError(message);
      toastError("Failed to save cloned voice", { description: message });
      return null;
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeleteClone = async (clone: ClonedVoiceRecord) => {
    const ok = await confirm({
      title: `Delete cloned voice "${clone.name}"?`,
      description:
        "This removes the reference audio clip and metadata from local disk. Existing audiobooks are untouched.",
      confirmLabel: "Delete",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.deleteClonedVoice(clone.id);
      await queryClient.invalidateQueries({ queryKey: ["cloned-voices"] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      if (selectedId === clone.id) resetDraft();
      success(`Deleted "${clone.name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to delete cloned voice");
    }
  };

  const handleDuplicateClone = async (clone: ClonedVoiceRecord) => {
    try {
      const res = await api.duplicateClonedVoice(clone.id);
      await queryClient.invalidateQueries({ queryKey: ["cloned-voices"] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      success(`Duplicated "${clone.name}" as "${res.voice.name}".`);
      applyClone(res.voice);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to duplicate cloned voice");
    }
  };

  const handleRenameClone = async (clone: ClonedVoiceRecord) => {
    const next = await prompt({
      title: `Rename "${clone.name}"`,
      description: "The reference clip and transcript stay exactly as they are.",
      inputLabel: "Voice name",
      confirmLabel: "Rename",
    });
    const clean = (next ?? "").trim();
    if (!clean || clean === clone.name) return;
    try {
      const res = await api.updateClonedVoice(clone.id, { name: clean });
      await queryClient.invalidateQueries({ queryKey: ["cloned-voices"] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      if (selectedId === clone.id) setNewName(res.voice.name);
      success(`Renamed to "${res.voice.name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to rename cloned voice");
    }
  };

  const handleExportClone = (clone: ClonedVoiceRecord) => {
    const link = document.createElement("a");
    link.href = api.clonedVoiceAudioUrl(clone.id);
    link.download = `${clone.id}.wav`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  };

  const filteredClones = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return clones;
    return clones.filter((clone) =>
      [clone.name, clone.transcript, clone.engine_id]
        .join(" ")
        .toLowerCase()
        .includes(q),
    );
  }, [clones, search]);

  const storageDir = clonesData?.storage_dir ?? "";
  const lengthAdvice = clipLengthAdvice(clipDuration, recommendedRange);
  const qualityIssues = analysis?.issues ?? [];
  const canTrimSilence = Boolean(
    analysis &&
      (analysis.silence_leading_sec > 0.15 || analysis.silence_trailing_sec > 0.15),
  );

  const voiceList = (
    <div className="space-y-1">
      {filteredClones.length === 0 ? (
        <p className="px-2 py-6 text-center text-[11.5px] text-[var(--c-ink-3)]">
          {clones.length === 0
            ? "No cloned voices yet."
            : "No cloned voices match your search."}
        </p>
      ) : (
        filteredClones.map((clone) => {
          const isActive = mode === "edit" && selectedId === clone.id;
          const previewKey = `cloner-row:${clone.id}`;
          const isPlaying = playingKey === previewKey;
          const isLoading = loadingKey === previewKey;
          return (
            <ListRow
              key={clone.id}
              active={isActive}
              onClick={() => selectClone(clone)}
              className="gap-2"
            >
              <div className="min-w-0 flex-1">
                <div className="truncate text-xs font-medium text-[var(--c-ink)]">
                  {clone.name}
                </div>
                <div className="mt-0.5 flex min-w-0 items-center gap-1.5 text-[10.5px] text-[var(--c-ink-3)]">
                  <span className="shrink-0 tabular-nums">
                    {clone.duration_seconds.toFixed(1)}s
                  </span>
                  {clone.transcript?.trim() && (
                    <>
                      <span aria-hidden="true">-</span>
                      <span className="shrink-0">transcript</span>
                    </>
                  )}
                </div>
              </div>
              <div
                className="flex shrink-0 items-center gap-1"
                onClick={(event) => event.stopPropagation()}
              >
                <IconButton
                  className="h-7 w-7 rounded-sm"
                  title={isPlaying ? "Stop preview" : `Preview ${clone.name}`}
                  aria-label={
                    isPlaying ? `Stop ${clone.name}` : `Preview ${clone.name}`
                  }
                  onClick={() =>
                    void togglePreview(previewKey, {
                      text: sampleText.trim() || DEFAULT_SAMPLE_TEXT,
                      voice: `clone:${clone.id}`,
                      language: appLanguage,
                      speed: appSpeed,
                      tts_provider: clone.engine_id || engineId || provider?.id,
                      variant_id: clone.variant_id || undefined,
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
                <ActionMenu
                  ariaLabel={`Actions for "${clone.name}"`}
                  items={[
                    {
                      id: "rename",
                      label: "Rename",
                      icon: <Pencil className="h-3.5 w-3.5" />,
                      onSelect: () => void handleRenameClone(clone),
                    },
                    {
                      id: "replace",
                      label: "Replace sample",
                      icon: <Upload className="h-3.5 w-3.5" />,
                      onSelect: () => startReplacingSample(clone),
                    },
                    {
                      id: "duplicate",
                      label: "Duplicate",
                      icon: <Copy className="h-3.5 w-3.5" />,
                      onSelect: () => void handleDuplicateClone(clone),
                    },
                    {
                      id: "export",
                      label: "Export WAV",
                      icon: <Download className="h-3.5 w-3.5" />,
                      onSelect: () => handleExportClone(clone),
                    },
                    {
                      id: "delete",
                      label: "Delete",
                      icon: <Trash2 className="h-3.5 w-3.5" />,
                      destructive: true,
                      onSelect: () => void handleDeleteClone(clone),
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

  const settingsCloseActions = (
    <IconButton
      onClick={() => setSettingsOpen(true)}
      title="Cloner settings"
      aria-label="Cloner settings"
      className="rounded-sm"
    >
      <Settings className="h-4 w-4" aria-hidden="true" />
    </IconButton>
  );

  const saveLabel =
    mode === "edit" && audioFile
      ? "Replace sample"
      : mode === "edit"
        ? "Save changes"
        : "Save Voice";

  return (
    <>
      <Modal
        open={open}
        onClose={() => void handleClose()}
        title={provider ? `${formatProviderName(provider)} Voice Cloner` : "Voice Cloner"}
        subtitle="Turn a short recording into a reusable local narrator voice."
        maxWidth="max-w-4xl"
        closeActions={settingsCloseActions}
        footer={
          <ModalFooter
            start={
              <span className="text-xs text-[var(--c-ink-3)]">
                {mode === "edit" && selectedClone
                  ? `Editing "${selectedClone.name}"`
                  : "Creating a new local reference clone"}
              </span>
            }
          >
            <Button variant="ghost" onClick={() => void handleClose()}>
              Close
            </Button>
            <Button
              variant="secondary"
              disabled={submitting}
              onClick={() => void handleSave(false)}
            >
              {submitting ? "Saving..." : saveLabel}
            </Button>
            {onUseVoice && (
              <Button
                variant="primary"
                disabled={submitting}
                onClick={() => void handleSave(true)}
              >
                Save & Use
              </Button>
            )}
          </ModalFooter>
        }
        bodyLayout="fill"
        height="h-[90dvh] md:h-[min(44rem,90dvh)]"
      >
        <div className="h-full min-h-0 overflow-y-auto md:grid md:grid-cols-12 md:grid-rows-[minmax(0,1fr)] md:overflow-visible">
          {/* Mobile: saved list collapses above the workspace. */}
          <div className="border-b border-[var(--c-border)] md:hidden">
            <button
              type="button"
              onClick={() => setMobileListOpen((prev) => !prev)}
              aria-expanded={mobileListOpen}
              className="flex w-full items-center justify-between gap-2 px-4 py-2.5 text-left cursor-pointer ds-focus"
            >
              <span className="flex min-w-0 items-baseline gap-2">
                <span className="shrink-0 text-[11px] uppercase tracking-wider text-[var(--c-ink-3)]">
                  My voices ({clones.length})
                </span>
                <span className="min-w-0 truncate text-xs text-[var(--c-ink-2)]">
                  {mode === "edit" && selectedClone ? selectedClone.name : "New clone"}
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
                  <Button size="sm" variant="secondary" onClick={enterCreateMode}>
                    <Plus className="h-3.5 w-3.5" />
                    New clone
                  </Button>
                </div>
                {voiceList}
              </div>
            )}
          </div>

          {/* Desktop: compact saved list. */}
          <div className="hidden flex-col border-[var(--c-border)] md:col-span-4 md:flex md:min-h-0 md:border-r">
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-[var(--c-border)] px-4 py-3">
              <span className="text-[11px] uppercase tracking-wider text-[var(--c-ink-3)]">
                My voices ({clones.length})
              </span>
              <Button size="sm" variant="secondary" onClick={enterCreateMode}>
                <Plus className="h-3.5 w-3.5" />
                New clone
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

          {/* Audio-centered workspace. */}
          <div className="flex flex-col md:col-span-8 md:min-h-0">
            <div className="min-h-0 flex-1 px-4 py-4 md:overflow-y-auto">
              <div className="mx-auto w-full max-w-2xl space-y-4">
                {cloneEngines.length === 0 ? (
                  <EmptyState
                    framed
                    icon={<Mic className="h-5 w-5" />}
                    title="Install a voice cloning model"
                    description="Voice cloning needs cloning-capable weights installed on this device before it can create a voice from your recording."
                    action={
                      <Button variant="primary" onClick={() => navigate("/models")}>
                        Install a voice cloning model
                      </Button>
                    }
                  />
                ) : (
                  <>
                    {/* Engine bar */}
                    <div className="space-y-1.5 rounded-md border border-[var(--c-border)] bg-[var(--c-elevated)]/40 px-3 py-2.5">
                      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                        <span className="shrink-0 text-[11px] font-medium uppercase tracking-wider text-[var(--c-ink-3)]">
                          Engine
                        </span>
                        <Dropdown
                          value={engineId}
                          onValueChange={(next) => {
                            setEngineId(next);
                            setVariantId("");
                          }}
                          ariaLabel="Voice cloning engine"
                          className="min-w-0 flex-1"
                          disabled={mode === "edit" && Boolean(selectedClone)}
                          options={cloneEngines.map((engine) => ({
                            value: engine.engineId,
                            label: engine.engineName,
                          }))}
                        />
                        <Dropdown
                          value={variantId}
                          onValueChange={setVariantId}
                          ariaLabel="Voice cloning model"
                          className="min-w-0 flex-1"
                          disabled={mode === "edit" && Boolean(selectedClone)}
                          options={
                            cloneEngines
                              .find((engine) => engine.engineId === engineId)
                              ?.variants.map((variant) => ({
                                value: variant.id,
                                label: variant.name,
                              })) ?? []
                          }
                        />
                      </div>
                      <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--c-ink-3)]">
                        <span>{formatCloneLengthAdvice(variantMeta)}</span>
                        {variantMeta.watermarkNote && (
                          <span className="inline-flex items-center gap-1">
                            <span aria-hidden="true">-</span>
                            {variantMeta.watermarkNote}
                          </span>
                        )}
                      </div>
                    </div>

                    {/* 1. Audio in */}
                    <section className="space-y-2">
                      <h3 className="text-sm font-semibold text-[var(--c-ink)]">
                        1. Add a reference clip
                      </h3>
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
                        className="flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-[var(--c-border)] bg-[var(--c-elevated)]/30 px-4 py-6 text-center"
                      >
                        <Mic className="h-5 w-5 text-[var(--c-ink-3)]" />
                        <p className="text-xs text-[var(--c-ink-2)]">
                          Drop an audio file here, upload one, or record from your microphone.
                        </p>
                        <div className="flex flex-wrap items-center justify-center gap-2">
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
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            onClick={() => fileInputRef.current?.click()}
                          >
                            <Upload className="h-3.5 w-3.5" />
                            Upload audio
                          </Button>
                          {recording ? (
                            <Button
                              type="button"
                              size="sm"
                              variant="danger"
                              onClick={stopRecordingStream}
                            >
                              <Square className="h-3.5 w-3.5" />
                              Stop recording ({recordingSeconds}s)
                            </Button>
                          ) : (
                            <Button
                              type="button"
                              size="sm"
                              variant="secondary"
                              onClick={() => void startRecording()}
                            >
                              <Mic className="h-3.5 w-3.5" />
                              Record microphone
                            </Button>
                          )}
                        </div>
                        {recording && (
                          <div className="w-full max-w-sm space-y-1.5">
                            <MicrophoneLevelMeter
                              stream={stream}
                              active={recording}
                              label="Recording input level"
                            />
                            <p className="text-[10.5px] tabular-nums text-[var(--c-ink-3)]">
                              Recording {recordingSeconds}s
                            </p>
                          </div>
                        )}
                        {activeFile && (
                          <div className="flex flex-wrap items-center justify-center gap-2 text-[11px] text-[var(--c-ink-3)]">
                            <Badge className="tabular-nums">
                              {activeFile.name} (
                              {Math.max(1, Math.round(activeFile.size / 1024))} KB)
                            </Badge>
                            <button
                              type="button"
                              onClick={clearAudio}
                              className="cursor-pointer text-[var(--c-ink-3)] underline-offset-2 hover:text-[var(--c-ink)] hover:underline ds-focus"
                            >
                              {mode === "edit" ? "Discard replacement" : "Remove clip"}
                            </button>
                          </div>
                        )}
                      </div>
                    </section>

                    {/* 2. Trim */}
                    {activeClipUrl && activeFile ? (
                      <section className="space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <h3 className="text-sm font-semibold text-[var(--c-ink)]">
                            2. Trim the clip
                          </h3>
                          <div className="flex items-center gap-2">
                            <Button
                              size="sm"
                              variant="secondary"
                              onClick={toggleSelectionPreview}
                            >
                              {playingSelection ? (
                                <Square className="h-3.5 w-3.5" />
                              ) : (
                                <Play className="h-3.5 w-3.5" />
                              )}
                              {playingSelection ? "Stop selection" : "Play selection"}
                            </Button>
                          </div>
                        </div>
                        <AudioWaveform
                          file={activeFile}
                          startSeconds={trimStartValue}
                          endSeconds={trimEndValue > 0 ? trimEndValue : undefined}
                          onDuration={setClipDuration}
                          onTrimChange={(start, end) => {
                            setTrimStart(start.toFixed(1));
                            setTrimEnd(end.toFixed(1));
                          }}
                        />
                        <div className="grid grid-cols-2 gap-3">
                          <div className="space-y-1">
                            <label
                              htmlFor="cloner-trim-start"
                              className="block text-xs font-medium text-[var(--c-ink)]"
                            >
                              Trim start (sec)
                            </label>
                            <Input
                              id="cloner-trim-start"
                              type="number"
                              min="0"
                              step="0.1"
                              value={trimStart}
                              onChange={(event) => setTrimStart(event.target.value)}
                            />
                          </div>
                          <div className="space-y-1">
                            <label
                              htmlFor="cloner-trim-end"
                              className="block text-xs font-medium text-[var(--c-ink)]"
                            >
                              Trim end (sec)
                            </label>
                            <Input
                              id="cloner-trim-end"
                              type="number"
                              min="0"
                              step="0.1"
                              value={trimEnd}
                              onChange={(event) => setTrimEnd(event.target.value)}
                              placeholder="End of clip"
                            />
                          </div>
                        </div>
                      </section>
                    ) : (
                      <section className="space-y-1.5">
                        <h3 className="text-sm font-semibold text-[var(--c-ink-3)]">
                          2. Trim the clip
                        </h3>
                        <p className="text-[11.5px] text-[var(--c-ink-3)]">
                          Add a reference clip above to trim the selection.
                        </p>
                      </section>
                    )}

                    {/* 3. Quality */}
                    <section className="space-y-2">
                      <h3 className="text-sm font-semibold text-[var(--c-ink)]">
                        3. Check the quality
                      </h3>
                      {!activeFile ? (
                        <p className="text-[11.5px] text-[var(--c-ink-3)]">
                          Add a clip to see length, level and noise advice.
                        </p>
                      ) : analyzing ? (
                        <p className="inline-flex items-center gap-2 text-[11.5px] text-[var(--c-ink-3)]">
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          Checking the clip...
                        </p>
                      ) : analysisError ? (
                        <Alert tone="warning">{analysisError}</Alert>
                      ) : analysis ? (
                        <div className="space-y-2">
                          <div
                            className={cn(
                              "flex flex-wrap items-center gap-2 text-[11.5px]",
                              lengthAdvice.tone === "danger"
                                ? "text-[var(--c-danger)]"
                                : lengthAdvice.tone === "warning"
                                  ? "text-[var(--c-warning)]"
                                  : "text-[var(--c-success)]",
                            )}
                          >
                            <span>{lengthAdvice.message}</span>
                          </div>
                          <div className="flex flex-wrap items-center gap-2 text-[11px] tabular-nums text-[var(--c-ink-3)]">
                            <span>{analysis.duration_seconds.toFixed(1)}s</span>
                            <span>{analysis.sample_rate} Hz</span>
                            <span>RMS {analysis.rms_db.toFixed(1)} dB</span>
                            <span>Peak {analysis.peak_db.toFixed(1)} dB</span>
                          </div>
                          {qualityIssues.length > 0 && (
                            <ul className="space-y-1">
                              {qualityIssues.map((issue) => (
                                <li
                                  key={issue}
                                  className="rounded-md border border-[var(--c-border)] px-2.5 py-1.5 text-[11px] text-[var(--c-ink-2)]"
                                >
                                  {issue}
                                </li>
                              ))}
                            </ul>
                          )}
                          {analysis.noise_warning && (
                            <p className="text-[11px] text-[var(--c-warning)]">
                              {analysis.noise_warning}
                            </p>
                          )}
                          <div className="flex flex-wrap items-center gap-2">
                            <Button
                              size="sm"
                              variant="secondary"
                              disabled={processing !== null || !canTrimSilence}
                              onClick={() => void handleProcessAudio("trim")}
                            >
                              {processing === "trim" ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <Scissors className="h-3.5 w-3.5" />
                              )}
                              Trim silence
                            </Button>
                            <Button
                              size="sm"
                              variant="secondary"
                              disabled={processing !== null}
                              onClick={() => void handleProcessAudio("normalize")}
                            >
                              {processing === "normalize" ? (
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                              ) : (
                                <Volume2 className="h-3.5 w-3.5" />
                              )}
                              Normalize loudness
                            </Button>
                          </div>
                        </div>
                      ) : null}
                    </section>

                    {/* 4. Transcript + name + consent */}
                    <section className="space-y-3">
                      <h3 className="text-sm font-semibold text-[var(--c-ink)]">
                        4. Name it and add the transcript
                      </h3>
                      <div className="space-y-1.5">
                        <label
                          htmlFor="cloner-voice-name"
                          className="block text-xs font-medium text-[var(--c-ink)]"
                        >
                          Voice name
                        </label>
                        <Input
                          id="cloner-voice-name"
                          value={newName}
                          onChange={(event) => setNewName(event.target.value)}
                          placeholder="e.g. Narrator Warm Studio"
                        />
                      </div>
                      <div className="space-y-1.5">
                        <label
                          htmlFor="cloner-transcript"
                          className="block text-xs font-medium text-[var(--c-ink)]"
                        >
                          Reference transcript
                          {requiresTranscript ? " (required for this engine)" : " (optional)"}
                        </label>
                        <Textarea
                          id="cloner-transcript"
                          rows={2}
                          value={transcript}
                          onChange={(event) => setTranscript(event.target.value)}
                          placeholder="The exact words spoken in the reference clip..."
                        />
                        <p
                          className={cn(
                            "text-[10.5px]",
                            requiresTranscript
                              ? "text-[var(--c-warning)]"
                              : "text-[var(--c-ink-3)]",
                          )}
                        >
                          {requiresTranscript
                            ? "This engine reads the reference text while cloning. Without it the clone sounds unstable."
                            : "Adding the exact words helps this engine keep the voice stable."}
                        </p>
                      </div>
                      <label className="flex items-start gap-2.5 text-xs text-[var(--c-ink-2)] cursor-pointer">
                        <Checkbox
                          checked={consentConfirmed}
                          onChange={(event) => setConsentConfirmed(event.target.checked)}
                          className="mt-0.5"
                        />
                        <span>
                          I confirm I have the right and permission to use this voice.
                        </span>
                      </label>
                      <p className="text-[10.5px] leading-relaxed text-[var(--c-ink-3)]">
                        Reference clips stay on this device
                        {storageDir ? ` in ${storageDir}` : ""}. Delete the voice here
                        to remove its clip from disk.
                      </p>
                    </section>

                    {/* Preview with the user's text */}
                    <section className="space-y-1.5 border-t border-[var(--c-border)] pt-3">
                      <label
                        htmlFor="cloner-sample-text"
                        className="block text-xs font-medium text-[var(--c-ink)]"
                      >
                        Preview text
                      </label>
                      <Textarea
                        id="cloner-sample-text"
                        rows={2}
                        value={sampleText}
                        onChange={(event) => setSampleText(event.target.value)}
                      />
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <p className="text-[10.5px] text-[var(--c-ink-3)]">
                          Uses the shared global Language and Speech Speed.
                        </p>
                        {mode === "edit" && selectedClone && (
                          <Button
                            size="sm"
                            variant="secondary"
                            onClick={() =>
                              void togglePreview(`cloner-preview:${selectedClone.id}`, {
                                text: sampleText.trim() || DEFAULT_SAMPLE_TEXT,
                                voice: `clone:${selectedClone.id}`,
                                language: appLanguage,
                                speed: appSpeed,
                                tts_provider:
                                  selectedClone.engine_id || engineId || provider?.id,
                                variant_id: selectedClone.variant_id || undefined,
                              })
                            }
                          >
                            {loadingKey === `cloner-preview:${selectedClone.id}` ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : playingKey === `cloner-preview:${selectedClone.id}` ? (
                              <Square className="h-3.5 w-3.5" />
                            ) : (
                              <Play className="h-3.5 w-3.5" />
                            )}
                            {playingKey === `cloner-preview:${selectedClone.id}`
                              ? "Stop preview"
                              : "Preview voice"}
                          </Button>
                        )}
                      </div>
                    </section>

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
        title="Cloner settings"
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
