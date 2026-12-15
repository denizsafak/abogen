import { useEffect, useState } from "react";
import { ExternalLink } from "lucide-react";
import type { EngineLicenseInfo } from "../../lib/engineLicenses";
import { Alert, Button, Modal, ModalFooter } from "../ui";

export interface EngineLicenseAcceptanceModalProps {
  info: EngineLicenseInfo | null;
  open: boolean;
  /** True when reviewing already-accepted terms from Settings. */
  accepted?: boolean;
  onAccept?: () => void | Promise<void>;
  onClose: () => void;
}

const TOUCH_TARGET = "min-h-11 sm:min-h-0";

/**
 * First-use license acceptance for a voice engine, shown before the
 * engine's voices can be selected. Acceptance is stored once in the
 * shared `accepted_engine_licenses` setting by the caller; reopening
 * from Settings shows the same terms for review. Abogen does not make
 * the legal decision for the user: it presents the official terms and
 * lets them accept or decline.
 */
export function EngineLicenseAcceptanceModal({
  info,
  open,
  accepted = false,
  onAccept,
  onClose,
}: EngineLicenseAcceptanceModalProps) {
  const [lastInfo, setLastInfo] = useState<EngineLicenseInfo | null>(info);
  const [accepting, setAccepting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (info) setLastInfo(info);
  }, [info]);

  useEffect(() => {
    if (!open) {
      setAccepting(false);
      setError(null);
    }
  }, [open]);

  // Keep rendering the last terms through the shared Modal's closing phase
  // while the caller clears `info` and `open` in the same update.
  const shownInfo = info ?? lastInfo;
  if (!shownInfo) return null;

  const handleAccept = async () => {
    if (accepting) return;
    setAccepting(true);
    setError(null);
    try {
      await onAccept?.();
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Could not record your acceptance. Try again.",
      );
    } finally {
      setAccepting(false);
    }
  };

  const handleClose = () => {
    if (!accepting) onClose();
  };

  return (
    <Modal
      open={open && info !== null}
      onClose={handleClose}
      title={`${shownInfo.engineName} license terms`}
      subtitle={shownInfo.licenseName}
      maxWidth="max-w-lg"
      footer={
        <ModalFooter>
          {accepted ? (
            <Button
              variant="secondary"
              className={TOUCH_TARGET}
              disabled={accepting}
              onClick={handleClose}
            >
              Close
            </Button>
          ) : (
            <>
              <Button
                variant="ghost"
                className={TOUCH_TARGET}
                disabled={accepting}
                data-autofocus
                onClick={handleClose}
              >
                Decline
              </Button>
              <Button
                variant="primary"
                className={TOUCH_TARGET}
                disabled={accepting}
                onClick={() => void handleAccept()}
              >
                {accepting ? "Accepting..." : `Accept and use ${shownInfo.engineName}`}
              </Button>
            </>
          )}
        </ModalFooter>
      }
    >
      <div className="space-y-4 text-sm leading-relaxed text-[var(--c-ink-2)]" aria-busy={accepting || undefined}>
        {error && <Alert tone="danger">{error}</Alert>}
        <p>{shownInfo.summary}</p>
        {shownInfo.restrictions.length > 0 && (
          <div>
            <p className="mb-1.5 text-xs font-semibold text-[var(--c-ink)]">
              Use-based restrictions include:
            </p>
            <ul className="list-disc space-y-1 pl-5 text-xs leading-relaxed">
              {shownInfo.restrictions.map((restriction) => (
                <li key={restriction}>{restriction}</li>
              ))}
            </ul>
          </div>
        )}
        <p className="text-xs">
          <a
            href={shownInfo.licenseUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 font-medium text-[var(--c-accent)] hover:underline ds-focus"
          >
            Read the official license text
            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
          </a>
        </p>
        {accepted && (
          <p className="text-xs text-[var(--c-ink-3)]">
            You accepted these terms on first use. They stay recorded in
            Settings &gt; System &amp; Performance &gt; Licenses.
          </p>
        )}
      </div>
    </Modal>
  );
}
