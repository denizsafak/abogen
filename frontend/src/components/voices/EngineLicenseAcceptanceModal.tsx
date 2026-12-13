import { ExternalLink } from "lucide-react";
import type { EngineLicenseInfo } from "../../lib/engineLicenses";
import { Button, Modal, ModalFooter } from "../ui";

export interface EngineLicenseAcceptanceModalProps {
  info: EngineLicenseInfo | null;
  open: boolean;
  /** True when reviewing already-accepted terms from Settings. */
  accepted?: boolean;
  onAccept?: () => void;
  onClose: () => void;
}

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
  if (!info) return null;
  return (
    <Modal
      open={open}
      onClose={onClose}
      title={`${info.engineName} license terms`}
      subtitle={info.licenseName}
      maxWidth="max-w-lg"
      footer={
        <ModalFooter>
          {accepted ? (
            <Button variant="secondary" onClick={onClose}>
              Close
            </Button>
          ) : (
            <>
              <Button variant="ghost" onClick={onClose}>
                Decline
              </Button>
              <Button variant="primary" onClick={onAccept}>
                Accept and use {info.engineName}
              </Button>
            </>
          )}
        </ModalFooter>
      }
    >
      <div className="space-y-4 text-sm leading-relaxed text-[var(--c-ink-2)]">
        <p>{info.summary}</p>
        {info.restrictions.length > 0 && (
          <div>
            <p className="mb-1.5 text-xs font-semibold text-[var(--c-ink)]">
              Use-based restrictions include:
            </p>
            <ul className="list-disc space-y-1 pl-5 text-xs leading-relaxed">
              {info.restrictions.map((restriction) => (
                <li key={restriction}>{restriction}</li>
              ))}
            </ul>
          </div>
        )}
        <p className="text-xs">
          <a
            href={info.licenseUrl}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 font-medium text-[var(--c-accent)] hover:underline ds-focus"
          >
            Read the official license text
            <ExternalLink className="h-3.5 w-3.5" />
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
