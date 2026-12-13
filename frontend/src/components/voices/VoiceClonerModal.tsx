import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Loader2,
  Mic,
  Play,
  Plus,
  Settings,
  Square,
  Trash2,
  Upload,
} from "lucide-react";
import { api, type ClonedVoiceRecord, type ProviderDescriptor } from "../../api/client";
import { SettingsField } from "../settings/SettingsField";
import {
  Alert,
  Badge,
  Button,
  Checkbox,
  IconButton,
  Input,
  ListRow,
  Modal,
  ModalFooter,
  Textarea,
  useDialog,
} from "../ui";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { useVoicePreview } from "../../lib/voicePreviewPlayer";
import { formatProviderName } from "./voiceUtils";

export interface VoiceClonerModalProps {
  open: boolean;
  onClose: () => void;
  provider?: ProviderDescriptor | null;
  onUseVoice?: (voiceId: string, displayName: string) => void;
}

const DEFAULT_SAMPLE_TEXT =
  "Hello! This is a preview of my cloned audiobook narrator voice.";

/**
 * Two-pane Voice Cloner studio modal matching Kokoro Voice Mixer's layout.
 * Left pane lists locally stored cloned voices (with quick preview and delete)
 * plus a + New Clone trigger; right pane creates new reference clips (upload or
 * microphone recording with trim bounds and consent confirmation) or edits and
 * previews an existing clone using the app's global Language and Speech Speed.
 */
export function VoiceClonerModal({
  open,
  onClose,
  provider = null,
  onUseVoice,
}: VoiceClonerModalProps) {
  const queryClient = useQueryClient();
  const { confirm } = useDialog();
  const { success, error: toastError } = useToast();
  const { values: settingValues, schemaByKey } = useSettings();
  const { playingKey, loadingKey, togglePreview, stopPreview } = useVoicePreview();

  const [mode, setMode] = useState<"create" | "edit">("create");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);

  // Create-mode form state
  const [newName, setNewName] = useState("");
  const [newTranscript, setNewTranscript] = useState("");
  const [trimStart, setTrimStart] = useState("0");
  const [trimEnd, setTrimEnd] = useState("");
  const [consentConfirmed, setConsentConfirmed] = useState(false);
  const [audioFile, setAudioFile] = useState<File | null>(null);
  const [localClipUrl, setLocalClipUrl] = useState<string | null>(null);
  const [recording, setRecording] = useState(false);
  const [recordingSeconds, setRecordingSeconds] = useState(0);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  // Edit-mode form state
  const [editName, setEditName] = useState("");
  const [editTranscript, setEditTranscript] = useState("");
  const [sampleText, setSampleText] = useState(DEFAULT_SAMPLE_TEXT);
  const [savingEdit, setSavingEdit] = useState(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);

  const { data: clonesData } = useQuery({
    queryKey: ["cloned-voices"],
    queryFn: api.getClonedVoices,
    enabled: open,
  });

  const clones = useMemo(() => clonesData?.voices ?? [], [clonesData?.voices]);
  const selectedClone = useMemo(
    () => clones.find((c) => c.id === selectedId) ?? null,
    [clones, selectedId],
  );

  const previewProviderId = provider?.id || "omnivoice";
  const providerTitle = provider ? formatProviderName(provider) : "Voice Cloner";
  const appLanguage = String(settingValues.language || "en-US");
  const appSpeed = typeof settingValues.speed === "number" ? settingValues.speed : 1.0;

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
    setRecording(false);
  };

  useEffect(() => {
    if (!recording) {
      setRecordingSeconds(0);
      return;
    }
    const timer = window.setInterval(() => {
      setRecordingSeconds((s) => s + 1);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [recording]);

  useEffect(() => {
    if (!open) {
      stopRecordingStream();
      stopPreview();
      setFormError(null);
      setSettingsOpen(false);
      return;
    }
    return () => stopRecordingStream();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // Seed selection if opening and clones exist
  useEffect(() => {
    if (!open) return;
    if (mode === "edit" && selectedClone) {
      setEditName(selectedClone.name);
      setEditTranscript(selectedClone.transcript || "");
    }
  }, [open, mode, selectedClone]);

  const selectClone = (clone: ClonedVoiceRecord) => {
    setMode("edit");
    setSelectedId(clone.id);
    setEditName(clone.name);
    setEditTranscript(clone.transcript || "");
    setFormError(null);
  };

  const enterCreateMode = () => {
    setMode("create");
    setSelectedId(null);
    setFormError(null);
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
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      chunksRef.current = [];
      const recorder = new MediaRecorder(stream);
      recorderRef.current = recorder;
      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) {
          chunksRef.current.push(ev.data);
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

  const resetCreateForm = () => {
    setNewName("");
    setNewTranscript("");
    setTrimStart("0");
    setTrimEnd("");
    setConsentConfirmed(false);
    setAudioFile(null);
    setFormError(null);
  };

  const handleCreateSubmit = async () => {
    setFormError(null);
    if (!newName.trim()) {
      setFormError("Enter a name for the cloned voice.");
      return;
    }
    if (!audioFile) {
      setFormError("Upload or record 3 to 30 seconds of clean speech first.");
      return;
    }
    if (!consentConfirmed) {
      setFormError("Confirm that you have permission to clone this voice before saving.");
      return;
    }

    const startVal = Number.parseFloat(trimStart || "0");
    const endVal = trimEnd.trim() ? Number.parseFloat(trimEnd) : null;
    if (Number.isNaN(startVal) || startVal < 0) {
      setFormError("Trim start must be a non-negative number of seconds.");
      return;
    }
    if (endVal !== null && (Number.isNaN(endVal) || endVal <= startVal)) {
      setFormError("Trim end must be greater than trim start.");
      return;
    }

    setSubmitting(true);
    try {
      const form = new FormData();
      form.append("file", audioFile);
      form.append("name", newName.trim());
      form.append("transcript", newTranscript.trim());
      form.append("trim_start", String(startVal));
      if (endVal !== null) {
        form.append("trim_end", String(endVal));
      }
      form.append("consent_confirmed", "true");

      const res = await api.createClonedVoice(form);
      await queryClient.invalidateQueries({ queryKey: ["cloned-voices"] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      if (res.voice.noise_warning) {
        success(`Saved "${res.voice.name}" (${res.voice.noise_warning})`);
      } else {
        success(`Saved local cloned voice "${res.voice.name}".`);
      }
      resetCreateForm();
      setSelectedId(res.voice.id);
      setEditName(res.voice.name);
      setEditTranscript(res.voice.transcript || "");
      setMode("edit");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to save cloned voice";
      setFormError(msg);
      toastError(msg);
    } finally {
      setSubmitting(false);
    }
  };

  const handleSaveEdit = async (): Promise<ClonedVoiceRecord | null> => {
    if (!selectedClone) return null;
    if (!editName.trim()) {
      setFormError("Voice name cannot be empty.");
      return null;
    }
    setSavingEdit(true);
    setFormError(null);
    try {
      const res = await api.updateClonedVoice(selectedClone.id, {
        name: editName.trim(),
        transcript: editTranscript.trim(),
      });
      await queryClient.invalidateQueries({ queryKey: ["cloned-voices"] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      success(`Updated "${res.voice.name}".`);
      return res.voice;
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to update cloned voice";
      setFormError(msg);
      toastError(msg);
      return null;
    } finally {
      setSavingEdit(false);
    }
  };

  const handleDeleteClone = async (clone: ClonedVoiceRecord) => {
    const ok = await confirm({
      title: `Delete cloned voice "${clone.name}"?`,
      description: "This removes the reference audio clip and metadata from disk.",
      confirmLabel: "Delete",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.deleteClonedVoice(clone.id);
      await queryClient.invalidateQueries({ queryKey: ["cloned-voices"] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      if (selectedId === clone.id) {
        enterCreateMode();
      }
      success(`Deleted "${clone.name}".`);
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to delete cloned voice");
    }
  };

  const headerActions =
    mode === "edit" && selectedClone ? (
      <Button
        size="sm"
        variant="secondary"
        onClick={() =>
          void togglePreview(`cloner-preview:${selectedClone.id}`, {
            text: sampleText.trim() || DEFAULT_SAMPLE_TEXT,
            voice: `clone:${selectedClone.id}`,
            language: appLanguage,
            speed: appSpeed,
            tts_provider: previewProviderId,
          })
        }
        className="h-9 text-xs"
      >
        {loadingKey === `cloner-preview:${selectedClone.id}` ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
        ) : playingKey === `cloner-preview:${selectedClone.id}` ? (
          <Square className="h-3 w-3 fill-current text-[var(--c-accent)]" />
        ) : (
          <Play className="h-3.5 w-3.5 fill-current text-[var(--c-accent)]" />
        )}
        {playingKey === `cloner-preview:${selectedClone.id}` ? "Stop" : "Preview Voice"}
      </Button>
    ) : undefined;

  const headerCloseActions = (
    <IconButton
      onClick={() => setSettingsOpen(true)}
      title="Cloner settings"
      aria-label="Cloner settings"
      className="rounded-sm"
    >
      <Settings className="h-4 w-4" aria-hidden="true" />
    </IconButton>
  );

  const footerContent = (
    <ModalFooter
      start={
        <span className="text-xs text-[var(--c-ink-3)]">
          {mode === "edit" && selectedClone
            ? `Editing "${selectedClone.name}" (clone:${selectedClone.id})`
            : "Creating new local reference clone"}
        </span>
      }
    >
      <Button variant="ghost" onClick={onClose}>
        Close
      </Button>
      {mode === "create" ? (
        <Button
          variant="primary"
          disabled={submitting}
          onClick={() => void handleCreateSubmit()}
        >
          {submitting ? "Creating..." : "Create Cloned Voice"}
        </Button>
      ) : (
        selectedClone && (
          <>
            <Button
              variant="secondary"
              disabled={savingEdit}
              onClick={() => void handleSaveEdit()}
            >
              {savingEdit ? "Saving..." : "Save Changes"}
            </Button>
            {onUseVoice && (
              <Button
                variant="primary"
                disabled={savingEdit}
                onClick={async () => {
                  const updated = await handleSaveEdit();
                  const target = updated ?? selectedClone;
                  onUseVoice(`clone:${target.id}`, target.name);
                  onClose();
                }}
              >
                Use Voice
              </Button>
            )}
          </>
        )
      )}
    </ModalFooter>
  );

  return (
    <>
      <Modal
        open={open}
        onClose={onClose}
        title={provider ? `${providerTitle} Voice Cloner` : "Voice Cloner"}
        subtitle="Manage local 3-30s reference voices for zero-shot cloning engines."
        maxWidth="max-w-4xl"
        headerActions={headerActions}
        closeActions={headerCloseActions}
        footer={footerContent}
        bodyLayout="fill"
        height="h-[90dvh] md:h-[min(40rem,90dvh)]"
      >
        <div className="h-full min-h-0 overflow-y-auto md:grid md:grid-cols-12 md:grid-rows-[minmax(0,1fr)] md:overflow-visible">
          {/* Left pane: Saved Clones */}
          <div className="flex flex-col border-[var(--c-border)] max-md:border-b md:col-span-4 md:min-h-0 md:border-r">
            <div className="flex shrink-0 items-center justify-between border-b border-[var(--c-border)] px-4 py-3">
              <span className="text-[11px] uppercase tracking-wider text-[var(--c-ink-3)]">
                Saved Clones ({clones.length})
              </span>
              <Button
                size="sm"
                variant={mode === "create" ? "primary" : "secondary"}
                onClick={enterCreateMode}
              >
                <Plus className="h-3.5 w-3.5" />
                New Clone
              </Button>
            </div>

            <div className="flex-1 overflow-y-auto p-2 space-y-1">
              {clones.length === 0 ? (
                <div className="px-3 py-8 text-center text-xs text-[var(--c-ink-3)]">
                  No cloned voices yet. Upload or record a clip on the right.
                </div>
              ) : (
                clones.map((clone) => {
                  const isActive = mode === "edit" && selectedId === clone.id;
                  const pKey = `cloner-row:${clone.id}`;
                  const isPlaying = playingKey === pKey;
                  const isLoading = loadingKey === pKey;
                  return (
                    <ListRow
                      key={clone.id}
                      active={isActive}
                      onClick={() => selectClone(clone)}
                      className="justify-between gap-2"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-xs font-medium text-[var(--c-ink)]">
                          {clone.name}
                        </div>
                        <div className="flex items-center gap-2 text-[11px] text-[var(--c-ink-3)] tabular-nums">
                          <span>{clone.duration_seconds.toFixed(1)}s</span>
                          <span className="truncate font-mono">clone:{clone.id}</span>
                        </div>
                      </div>
                      <div
                        className="flex shrink-0 items-center gap-1"
                        onClick={(e) => e.stopPropagation()}
                      >
                        <IconButton
                          className="h-7 w-7 rounded-sm"
                          title={isPlaying ? "Stop preview" : `Preview ${clone.name}`}
                          aria-label={isPlaying ? `Stop ${clone.name}` : `Preview ${clone.name}`}
                          onClick={() =>
                            void togglePreview(pKey, {
                              text: sampleText.trim() || DEFAULT_SAMPLE_TEXT,
                              voice: `clone:${clone.id}`,
                              language: appLanguage,
                              speed: appSpeed,
                              tts_provider: previewProviderId,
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
                          title={`Delete ${clone.name}`}
                          aria-label={`Delete ${clone.name}`}
                          onClick={() => void handleDeleteClone(clone)}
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

          {/* Right pane: Create or Edit Reference Clone */}
          <div className="flex flex-col md:col-span-8 md:min-h-0">
            <div className="flex shrink-0 items-center justify-between border-b border-[var(--c-border)] px-4 py-3">
              <span className="text-[11px] uppercase tracking-wider text-[var(--c-ink-3)]">
                {mode === "create"
                  ? "New Reference Voice"
                  : selectedClone
                    ? `Edit Clone - ${selectedClone.name}`
                    : "Edit Clone"}
              </span>
              <Badge className="font-mono">{previewProviderId}</Badge>
            </div>

            <div className="flex-1 overflow-y-auto p-5 space-y-4">
              {mode === "create" ? (
                <>
                  <Alert tone="info" title="Local-only storage & engine watermarking">
                    Reference audio stays on this device in your Abogen folder and is never
                    uploaded unless you choose an external provider. Engines such as
                    Chatterbox embed an audible-transparent PerTh neural watermark.
                  </Alert>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="cloner-new-name"
                      className="block text-xs font-medium text-[var(--c-ink)]"
                    >
                      Voice name
                    </label>
                    <Input
                      id="cloner-new-name"
                      value={newName}
                      onChange={(e) => setNewName(e.target.value)}
                      placeholder="e.g. Narrator Warm Studio"
                    />
                  </div>

                  <div className="space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-xs font-medium text-[var(--c-ink)]">
                        Reference audio (3 to 30s)
                      </span>
                      {audioFile && (
                        <Badge className="tabular-nums">
                          {audioFile.name} ({Math.max(1, Math.round(audioFile.size / 1024))} KB)
                        </Badge>
                      )}
                      {recording && (
                        <Badge tone="danger" className="tabular-nums">
                          Recording {recordingSeconds}s
                        </Badge>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        ref={fileInputRef}
                        type="file"
                        accept=".wav,.mp3,.flac,.ogg,.m4a,audio/*"
                        className="hidden"
                        onChange={(e) => {
                          const picked = e.target.files?.[0] ?? null;
                          if (picked) {
                            setAudioFile(picked);
                            setFormError(null);
                          }
                        }}
                      />
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        onClick={() => fileInputRef.current?.click()}
                      >
                        <Upload className="h-3.5 w-3.5" />
                        Upload Audio
                      </Button>
                      {recording ? (
                        <Button
                          type="button"
                          size="sm"
                          variant="danger"
                          onClick={stopRecordingStream}
                        >
                          <Square className="h-3.5 w-3.5" />
                          Stop Recording
                        </Button>
                      ) : (
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          onClick={() => void startRecording()}
                        >
                          <Mic className="h-3.5 w-3.5" />
                          Record Microphone
                        </Button>
                      )}
                    </div>

                    {localClipUrl && (
                      <audio
                        controls
                        src={localClipUrl}
                        className="h-9 w-full"
                        aria-label="Reference audio clip preview"
                      />
                    )}
                  </div>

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
                        step="0.5"
                        value={trimStart}
                        onChange={(e) => setTrimStart(e.target.value)}
                      />
                    </div>
                    <div className="space-y-1">
                      <label
                        htmlFor="cloner-trim-end"
                        className="block text-xs font-medium text-[var(--c-ink)]"
                      >
                        Trim end (sec, optional)
                      </label>
                      <Input
                        id="cloner-trim-end"
                        type="number"
                        min="0"
                        step="0.5"
                        value={trimEnd}
                        onChange={(e) => setTrimEnd(e.target.value)}
                        placeholder="Auto (max 30s)"
                      />
                    </div>
                  </div>

                  <div className="space-y-1.5">
                    <label
                      htmlFor="cloner-new-transcript"
                      className="block text-xs font-medium text-[var(--c-ink)]"
                    >
                      Reference transcript (optional, improves Qwen3-TTS, VoxCPM &amp; IndexTTS)
                    </label>
                    <Textarea
                      id="cloner-new-transcript"
                      rows={2}
                      value={newTranscript}
                      onChange={(e) => setNewTranscript(e.target.value)}
                      placeholder="Exact words spoken in the reference clip..."
                    />
                  </div>

                  <label className="flex items-start gap-2.5 text-xs text-[var(--c-ink-2)] cursor-pointer">
                    <Checkbox
                      checked={consentConfirmed}
                      onChange={(e) => setConsentConfirmed(e.target.checked)}
                      className="mt-0.5"
                    />
                    <span>
                      I confirm I have the legal right and consent to clone and use this voice
                      for audiobook narration.
                    </span>
                  </label>
                </>
              ) : selectedClone ? (
                <>
                  <div className="space-y-1.5">
                    <label
                      htmlFor="cloner-edit-name"
                      className="block text-xs font-medium text-[var(--c-ink)]"
                    >
                      Voice name
                    </label>
                    <Input
                      id="cloner-edit-name"
                      value={editName}
                      onChange={(e) => setEditName(e.target.value)}
                    />
                  </div>

                  <div className="flex flex-wrap items-center gap-3 text-xs text-[var(--c-ink-3)] tabular-nums">
                    <span>Duration: {selectedClone.duration_seconds.toFixed(1)}s</span>
                    <span>Sample rate: {selectedClone.sample_rate} Hz</span>
                    {Boolean(selectedClone.transcript?.trim()) && (
                      <Badge tone="success">Has transcript</Badge>
                    )}
                  </div>

                  {selectedClone.noise_warning && (
                    <Alert tone="warning">{selectedClone.noise_warning}</Alert>
                  )}

                  <div className="space-y-1.5">
                    <label
                      htmlFor="cloner-edit-transcript"
                      className="block text-xs font-medium text-[var(--c-ink)]"
                    >
                      Reference transcript
                    </label>
                    <Textarea
                      id="cloner-edit-transcript"
                      rows={3}
                      value={editTranscript}
                      onChange={(e) => setEditTranscript(e.target.value)}
                      placeholder="Exact spoken transcript of this reference clip..."
                    />
                  </div>

                  <div className="space-y-1.5 border-t border-[var(--c-border)] pt-4">
                    <label
                      htmlFor="cloner-sample-text"
                      className="block text-xs font-medium text-[var(--c-ink)]"
                    >
                      Test synthesis phrase (uses global Language &amp; Speech Speed)
                    </label>
                    <Textarea
                      id="cloner-sample-text"
                      rows={2}
                      value={sampleText}
                      onChange={(e) => setSampleText(e.target.value)}
                    />
                  </div>
                </>
              ) : null}

              {formError && <Alert tone="danger">{formError}</Alert>}
            </div>
          </div>
        </div>
      </Modal>

      <Modal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        title="Voice Cloner Settings"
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
