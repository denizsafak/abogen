import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "../../api/client";
import { useToast } from "../../lib/toast";
import { FolderPicker } from "../FolderPicker";
import {
  Alert,
  Button,
  Checkbox,
  Dropdown,
  Input,
  Modal,
  ModalFooter,
  SegmentedControl,
} from "../ui";

const CAPABILITY_LABELS: Record<string, string> = {
  voice_cloning: "Voice cloning",
  voice_design: "Voice design",
  preset_voices: "Preset voices",
  voice_blend: "Voice mixing",
};

export interface CustomWeightsModalProps {
  open: boolean;
  onClose: () => void;
  engines: {
    id: string;
    label: string;
    capabilities?: string[];
    defaultCapabilities?: string[];
  }[];
  initialEngineId?: string;
  onAdded?: (info: { modelId: string; engineId: string; installAfter: boolean }) => void;
}

/**
 * Dialog to register custom model weights for any existing local TTS engine:
 * either a Hugging Face repository (quantizations / community fine-tunes) or a
 * local weights file / directory on disk.
 */
export function CustomWeightsModal({
  open,
  onClose,
  engines,
  initialEngineId,
  onAdded,
}: CustomWeightsModalProps) {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();

  const [engineId, setEngineId] = useState(initialEngineId || engines[0]?.id || "qwen3_tts");
  const [source, setSource] = useState<"huggingface" | "local">("huggingface");
  const [name, setName] = useState("");
  const [repoId, setRepoId] = useState("");
  const [filename, setFilename] = useState("");
  const [revision, setRevision] = useState("");
  const [localPath, setLocalPath] = useState("");
  const [notes, setNotes] = useState("");
  const [capabilities, setCapabilities] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) {
      setFormError(null);
      return;
    }
    setEngineId(initialEngineId || engines[0]?.id || "qwen3_tts");
    setSource("huggingface");
    setName("");
    setRepoId("");
    setFilename("");
    setRevision("");
    setLocalPath("");
    setNotes("");
    setFormError(null);
  }, [open, initialEngineId, engines]);

  const selectedEngine = engines.find((item) => item.id === engineId);
  const engineCapabilities = (selectedEngine?.capabilities ?? []).slice().sort(
    (a, b) =>
      Object.keys(CAPABILITY_LABELS).indexOf(a) -
      Object.keys(CAPABILITY_LABELS).indexOf(b),
  );
  const defaultCapabilities =
    selectedEngine?.defaultCapabilities?.length
      ? selectedEngine.defaultCapabilities
      : engineCapabilities;

  useEffect(() => {
    setCapabilities(defaultCapabilities);
  }, [engineId, open, defaultCapabilities.join("|")]);

  const toggleCapability = (capability: string) => {
    setCapabilities((current) =>
      current.includes(capability)
        ? current.filter((item) => item !== capability)
        : [...current, capability],
    );
  };

  const submit = async (installAfter: boolean) => {
    setFormError(null);
    if (!engineId.trim()) {
      setFormError("Select a compatible TTS engine first.");
      return;
    }
    if (!name.trim()) {
      setFormError("Enter a display name for these weights.");
      return;
    }
    if (source === "huggingface" && !repoId.trim()) {
      setFormError("Enter a Hugging Face repository in owner/repo format.");
      return;
    }
    if (source === "local" && !localPath.trim()) {
      setFormError("Select or enter a local weights file or folder path.");
      return;
    }

    setSaving(true);
    try {
      const res = await api.addCustomModel({
        engine_id: engineId,
        name: name.trim(),
        source,
        repo_id: repoId.trim(),
        filename: filename.trim(),
        revision: revision.trim(),
        local_path: localPath.trim(),
        quality_notes: notes.trim(),
        install_now: false,
        capabilities,
      });
      await queryClient.invalidateQueries({ queryKey: ["models-catalog"] });
      await queryClient.invalidateQueries({ queryKey: ["providers"] });
      success(`Added custom weights "${res.model.name}".`);
      onAdded?.({
        modelId: res.model.id,
        engineId: res.model.engine_id,
        installAfter: installAfter && source === "huggingface",
      });
      onClose();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to register custom weights";
      setFormError(msg);
      toastError(msg);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Add Custom Model Weights"
      subtitle="Attach an alternative Hugging Face checkpoint or local weights folder to an existing engine."
      maxWidth="max-w-lg"
      footer={
        <ModalFooter>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          {source === "huggingface" ? (
            <>
              <Button variant="secondary" disabled={saving} onClick={() => void submit(false)}>
                Save Only
              </Button>
              <Button variant="primary" disabled={saving} onClick={() => void submit(true)}>
                {saving ? "Saving..." : "Add & Install"}
              </Button>
            </>
          ) : (
            <Button variant="primary" disabled={saving} onClick={() => void submit(false)}>
              {saving ? "Saving..." : "Register Local Weights"}
            </Button>
          )}
        </ModalFooter>
      }
    >
      <div className="space-y-4">
        <Alert tone="info" title="Safe custom weights loading">
          Prefer .safetensors, .onnx, or .gguf weights from trusted sources. Arbitrary
          remote Python code execution stays disabled.
        </Alert>

        <div className="space-y-1.5">
          <span className="block text-xs font-medium text-[var(--c-ink)]">Target Engine</span>
          <Dropdown
            value={engineId}
            onValueChange={setEngineId}
            ariaLabel="Target TTS engine"
            options={engines.map((e) => ({ value: e.id, label: e.label }))}
          />
        </div>

        <div className="space-y-1.5">
          <span className="block text-xs font-medium text-[var(--c-ink)]">Source</span>
          <SegmentedControl
            size="sm"
            ariaLabel="Custom weights source"
            value={source}
            onChange={(next) => setSource(next === "local" ? "local" : "huggingface")}
            options={[
              { value: "huggingface", label: "Hugging Face Repo" },
              { value: "local", label: "Local Folder / File" },
            ]}
          />
        </div>

        {engineCapabilities.length > 1 && (
          <div className="space-y-2">
            <span className="block text-xs font-medium text-[var(--c-ink)]">
              Capabilities of these weights
            </span>
            <div className="flex flex-wrap gap-x-4 gap-y-2">
              {engineCapabilities.map((capability) => (
                <label
                  key={capability}
                  className="flex cursor-pointer items-center gap-2 text-xs text-[var(--c-ink-2)]"
                >
                  <Checkbox
                    checked={capabilities.includes(capability)}
                    onChange={() => toggleCapability(capability)}
                  />
                  {CAPABILITY_LABELS[capability] ?? capability.replace(/_/g, " ")}
                </label>
              ))}
            </div>
            <p className="text-[11px] leading-relaxed text-[var(--c-ink-3)]">
              Choose what these weights can do. Cloning and voice design need
              weights trained for that task; preset voices cannot clone.
            </p>
          </div>
        )}

        <div className="space-y-1.5">
          <label htmlFor="custom-weight-name" className="block text-xs font-medium text-[var(--c-ink)]">
            Display name
          </label>
          <Input
            id="custom-weight-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. Qwen3-TTS 1.7B Custom Fine-Tune"
          />
        </div>

        {source === "huggingface" ? (
          <>
            <div className="space-y-1.5">
              <label htmlFor="custom-weight-repo" className="block text-xs font-medium text-[var(--c-ink)]">
                Hugging Face repository (owner/repo)
              </label>
              <Input
                id="custom-weight-repo"
                value={repoId}
                onChange={(e) => setRepoId(e.target.value)}
                placeholder="e.g. Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
              />
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label htmlFor="custom-weight-file" className="block text-xs font-medium text-[var(--c-ink)]">
                  Specific file (optional)
                </label>
                <Input
                  id="custom-weight-file"
                  value={filename}
                  onChange={(e) => setFilename(e.target.value)}
                  placeholder="e.g. model-q4_k_m.gguf"
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor="custom-weight-rev" className="block text-xs font-medium text-[var(--c-ink)]">
                  Revision / commit (optional)
                </label>
                <Input
                  id="custom-weight-rev"
                  value={revision}
                  onChange={(e) => setRevision(e.target.value)}
                  placeholder="main"
                />
              </div>
            </div>
          </>
        ) : (
          <div className="space-y-2">
            <span className="block text-xs font-medium text-[var(--c-ink)]">
              Local checkpoint folder or weight file
            </span>
            <FolderPicker
              value={localPath}
              onChange={setLocalPath}
              placeholder="Browse folder or paste path below..."
              modalTitle="Choose Local Model Directory"
            />
            <Input
              aria-label="Local weights file or directory path"
              value={localPath}
              onChange={(e) => setLocalPath(e.target.value)}
              placeholder="/path/to/checkpoint-dir or /path/to/model.gguf"
            />
          </div>
        )}

        <div className="space-y-1.5">
          <label htmlFor="custom-weight-notes" className="block text-xs font-medium text-[var(--c-ink)]">
            Notes (optional)
          </label>
          <Input
            id="custom-weight-notes"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Quantization, language focus, or VRAM note"
          />
        </div>

        {formError && <Alert tone="danger">{formError}</Alert>}
      </div>
    </Modal>
  );
}
