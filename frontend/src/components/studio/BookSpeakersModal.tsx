import { Sparkles } from "lucide-react";
import type { ProviderDescriptor } from "../../api/types";
import { Alert, Button, Modal, ModalFooter, Select, Switch, Textarea, cn } from "../ui";

export interface BookSpeakersModalProps {
  open: boolean;
  onClose: () => void;
  speakerMode: string;
  onSpeakerModeChange: (mode: string) => void;
  speakers: Record<string, Record<string, unknown>>;
  onSpeakersChange: React.Dispatch<React.SetStateAction<Record<string, Record<string, unknown>>>>;
  providers: ProviderDescriptor[];
  manualOverridesText: string;
  onManualOverridesTextChange: (text: string) => void;
  analyzingBusy: string | null;
  detailsError: string | null;
  onDetectSpeakers: () => void;
}

/**
 * Multi-Speaker Dialogue mode, character voice assignment, and book-specific
 * pronunciation rules modal for a staged audiobook draft.
 */
export function BookSpeakersModal({
  open,
  onClose,
  speakerMode,
  onSpeakerModeChange,
  speakers,
  onSpeakersChange,
  providers,
  manualOverridesText,
  onManualOverridesTextChange,
  analyzingBusy,
  detailsError,
  onDetectSpeakers,
}: BookSpeakersModalProps) {
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Speakers & Book Pronunciations"
      subtitle="Optionally assign distinct character voices or book-specific pronunciation rules."
      maxWidth="max-w-2xl"
      footer={
        <ModalFooter>
          <Button variant="primary" onClick={onClose}>
            Done
          </Button>
        </ModalFooter>
      }
    >
      <div className="space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-3">
            <span className="text-sm font-medium text-[var(--c-ink)]">
              Multi-Speaker Dialogue Mode
            </span>
            <Switch
              checked={speakerMode === "multi"}
              onChange={(v) => onSpeakerModeChange(v ? "multi" : "single")}
              label="Multi-speaker dialogue mode"
            />
          </div>
          <Button
            size="sm"
            variant="secondary"
            disabled={analyzingBusy !== null}
            aria-busy={analyzingBusy === "speakers" || undefined}
            className="min-h-11 sm:min-h-0"
            onClick={onDetectSpeakers}
          >
            <Sparkles
              className={cn(
                "h-3.5 w-3.5",
                analyzingBusy === "speakers" &&
                  "animate-spin motion-reduce:animate-none",
              )}
              aria-hidden="true"
            />
            {analyzingBusy === "speakers" ? "Detecting..." : "Detect Speakers"}
          </Button>
        </div>

        {detailsError && (
          <Alert tone="danger" title="Could not detect speakers">
            {detailsError}
          </Alert>
        )}

        {Object.keys(speakers).length > 0 && (
          <div className="overflow-hidden divide-y divide-[var(--c-border)] rounded-md border border-[var(--c-border)]">
            {Object.entries(speakers).map(([sid, info]) => (
              <div
                key={sid}
                className="flex flex-wrap items-center justify-between gap-3 p-2.5 text-xs"
              >
                <div>
                  <div className="font-medium text-[var(--c-ink)]">
                    {String(info.label ?? sid)}
                  </div>
                  <div className="tabular-nums text-[var(--c-ink-3)]">
                    {String(info.count ?? 0)} lines
                  </div>
                </div>
                <Select
                  value={String(info.voice ?? "")}
                  onChange={(e) =>
                    onSpeakersChange((prev) => ({
                      ...prev,
                      [sid]: { ...info, voice: e.target.value },
                    }))
                  }
                  aria-label={`Voice for ${String(info.label ?? sid)}`}
                  className="w-52"
                >
                  <option value="">Narrator voice (selected)</option>
                  {providers.flatMap((p) =>
                    p.voices.map((v) => (
                      <option key={`${p.id}:${v.id}`} value={v.id}>
                        {p.name} - {v.display_name || v.id}
                      </option>
                    )),
                  )}
                </Select>
              </div>
            ))}
          </div>
        )}

        <div className="space-y-1.5">
          <label
            htmlFor="book-pronunciations"
            className="block text-xs font-medium text-[var(--c-ink-2)]"
          >
            Book-Specific Pronunciations (one per line: word=pronunciation)
          </label>
          <Textarea
            id="book-pronunciations"
            rows={4}
            value={manualOverridesText}
            onChange={(e) => onManualOverridesTextChange(e.target.value)}
            placeholder="Acheron=Ack-uh-ron"
            aria-label="Book-specific pronunciations"
          />
        </div>
      </div>
    </Modal>
  );
}
