import { useEffect, useState } from "react";
import { Alert, Button, Modal, ModalFooter, Textarea } from "../ui";

export interface PresetVoiceDirectionModalProps {
  open: boolean;
  voiceName: string;
  engineName: string;
  initialValue: string;
  onClose: () => void;
  onSave: (value: string) => void | Promise<void>;
}

const TOUCH_TARGET = "min-h-11 sm:min-h-0";

/**
 * Per-voice delivery direction for a built-in preset speaker.
 *
 * A single model-wide direction would leak into every cloned and designed
 * voice, so direction lives with each voice: clones and designs store it in
 * their own records and preset voices store it in the shared
 * `voice_directions` setting.
 */
export function PresetVoiceDirectionModal({
  open,
  voiceName,
  engineName,
  initialValue,
  onClose,
  onSave,
}: PresetVoiceDirectionModalProps) {
  const [draft, setDraft] = useState(initialValue);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [meta, setMeta] = useState({ voiceName, engineName, initialValue });

  useEffect(() => {
    if (open) {
      setDraft(initialValue);
      setSaving(false);
      setError(null);
      setMeta({ voiceName, engineName, initialValue });
    }
  }, [open, initialValue, voiceName, engineName]);

  // Keep the closing panel's heading and actions stable while the parent
  // clears the selected voice and initial value on close.
  const shownVoiceName = voiceName || meta.voiceName;
  const shownEngineName = engineName || meta.engineName;
  const shownInitialValue = open ? initialValue : initialValue || meta.initialValue;

  const persist = async (value: string) => {
    if (saving) return;
    setSaving(true);
    setError(null);
    try {
      await onSave(value);
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Could not save this voice direction. Try again.",
      );
    } finally {
      setSaving(false);
    }
  };

  const handleClose = () => {
    if (!saving) onClose();
  };

  return (
    <Modal
      open={open}
      onClose={handleClose}
      title="Voice direction"
      subtitle={`${shownVoiceName} - ${shownEngineName}`}
      maxWidth="max-w-lg"
      footer={
        <ModalFooter
          start={
            shownInitialValue.trim() ? (
              <Button
                variant="ghost"
                size="sm"
                className={TOUCH_TARGET}
                disabled={saving}
                onClick={() => void persist("")}
              >
                Clear direction
              </Button>
            ) : undefined
          }
        >
          <Button
            variant="ghost"
            className={TOUCH_TARGET}
            onClick={handleClose}
            disabled={saving}
          >
            Cancel
          </Button>
          <Button
            variant="primary"
            className={TOUCH_TARGET}
            disabled={saving}
            onClick={() => void persist(draft.trim())}
          >
            {saving ? "Saving..." : "Save direction"}
          </Button>
        </ModalFooter>
      }
    >
      <div className="space-y-4" aria-busy={saving || undefined}>
        {error && <Alert tone="danger">{error}</Alert>}
        <div className="space-y-1.5">
          <label
            htmlFor="preset-voice-direction"
            className="block text-xs font-medium text-[var(--c-ink)]"
          >
            Delivery direction (optional)
          </label>
          <p className="text-[11px] leading-relaxed text-[var(--c-ink-3)]">
            Describe how this voice should sound. The direction applies only to
            this preset voice and is added to every line it reads.
          </p>
          <Textarea
            id="preset-voice-direction"
            rows={3}
            maxLength={500}
            value={draft}
            disabled={saving}
            data-autofocus
            aria-invalid={Boolean(error) || undefined}
            aria-describedby={
              error ? "preset-voice-direction-error" : undefined
            }
            onChange={(event) => {
              setDraft(event.target.value);
              if (error) setError(null);
            }}
            placeholder="e.g. warm calm audiobook narrator, gentle pace"
          />
          {error && (
            <span id="preset-voice-direction-error" className="sr-only">
              {error}
            </span>
          )}
          <div className="flex items-center justify-between text-[10.5px] text-[var(--c-ink-3)]">
            <span>Leave blank to use the voice without a direction.</span>
            <span className="tabular-nums">{draft.length}/500</span>
          </div>
        </div>
      </div>
    </Modal>
  );
}
