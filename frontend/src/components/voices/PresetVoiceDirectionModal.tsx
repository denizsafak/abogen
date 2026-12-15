import { useEffect, useState } from "react";
import { Button, Modal, ModalFooter, Textarea } from "../ui";

export interface PresetVoiceDirectionModalProps {
  open: boolean;
  voiceName: string;
  engineName: string;
  initialValue: string;
  onClose: () => void;
  onSave: (value: string) => void | Promise<void>;
}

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

  useEffect(() => {
    if (open) setDraft(initialValue);
  }, [open, initialValue]);

  const persist = async (value: string) => {
    setSaving(true);
    try {
      await onSave(value);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Voice direction"
      subtitle={`${voiceName} - ${engineName}`}
      maxWidth="max-w-lg"
      footer={
        <ModalFooter
          start={
            initialValue.trim() ? (
              <Button
                variant="ghost"
                size="sm"
                disabled={saving}
                onClick={() => void persist("")}
              >
                Clear direction
              </Button>
            ) : undefined
          }
        >
          <Button variant="ghost" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button variant="primary" disabled={saving} onClick={() => void persist(draft.trim())}>
            {saving ? "Saving..." : "Save direction"}
          </Button>
        </ModalFooter>
      }
    >
      <div className="space-y-4">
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
            onChange={(event) => setDraft(event.target.value)}
            placeholder="e.g. warm calm audiobook narrator, gentle pace"
          />
          <div className="flex items-center justify-between text-[10.5px] text-[var(--c-ink-3)]">
            <span>Leave blank to use the voice without a direction.</span>
            <span className="tabular-nums">{draft.length}/500</span>
          </div>
        </div>
      </div>
    </Modal>
  );
}
