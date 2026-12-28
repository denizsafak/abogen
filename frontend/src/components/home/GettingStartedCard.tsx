import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Circle, FolderPlus, Loader2, X } from "lucide-react";
import { api } from "../../api/client";
import { useModelSetup } from "../models/ModelSetupProvider";
import { Button, ButtonLink, Card, IconButton } from "../ui";
import { invalidateLibrary } from "../../lib/queryInvalidation";
import { useToast } from "../../lib/toast";

export interface GettingStartedCardProps {
  hasReadyLocalEngine: boolean;
  hasLibraryFolder: boolean;
}

/**
 * Calm, session-dismissible onboarding checklist shown on Home only while
 * a new setup is missing a local voice engine or a linked Library folder.
 * Automatically hides once both prerequisites are ready.
 */
export function GettingStartedCard({
  hasReadyLocalEngine,
  hasLibraryFolder,
}: GettingStartedCardProps) {
  const queryClient = useQueryClient();
  const { openEngineSetup } = useModelSetup();
  const { success, error: toastError } = useToast();
  const [dismissed, setDismissed] = useState(false);
  const [creatingFolder, setCreatingFolder] = useState(false);

  if (dismissed || (hasReadyLocalEngine && hasLibraryFolder)) {
    return null;
  }

  const completedCount = (hasReadyLocalEngine ? 1 : 0) + (hasLibraryFolder ? 1 : 0);

  const handleCreateDefaultFolder = async () => {
    if (creatingFolder) return;
    setCreatingFolder(true);
    try {
      await api.createDefaultLibraryFolder();
      await invalidateLibrary(queryClient);
      success("Created and linked your default Library folder.");
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Could not create Library folder.");
    } finally {
      setCreatingFolder(false);
    }
  };

  return (
    <Card className="overflow-hidden" role="region" aria-labelledby="getting-started-heading">
      <div className="flex items-start justify-between gap-3 border-b border-[var(--c-border)] px-4 py-3">
        <div className="min-w-0 space-y-0.5">
          <h2
            id="getting-started-heading"
            className="text-[13.5px] font-semibold text-[var(--c-ink)]"
          >
            Getting started
          </h2>
          <p className="text-xs tabular-nums text-[var(--c-ink-2)]">
            {completedCount} of 2 setup steps complete
          </p>
        </div>
        <IconButton
          onClick={() => setDismissed(true)}
          aria-label="Dismiss getting started checklist"
          title="Dismiss for now"
          className="h-8 w-8"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </IconButton>
      </div>

      <ol className="divide-y divide-[var(--c-border)]">
        <li className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex min-w-0 items-start gap-2.5">
            {hasReadyLocalEngine ? (
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[var(--c-success)]" aria-hidden="true" />
            ) : (
              <Circle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
            )}
            <div className="min-w-0">
              <div className="text-[13px] font-medium text-[var(--c-ink)]">
                Install your first voice
              </div>
              <p className="text-xs text-[var(--c-ink-2)]">
                {hasReadyLocalEngine
                  ? "A voice is ready on this computer."
                  : "Download Kokoro (~180 MB), a fast voice with 54 narrators that works on any computer."}
              </p>
            </div>
          </div>
          {!hasReadyLocalEngine && (
            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                size="sm"
                variant="primary"
                onClick={() => openEngineSetup("kokoro")}
                className="min-h-11 sm:min-h-0"
              >
                Install Kokoro
              </Button>
              <ButtonLink to="/models" size="sm" variant="ghost" className="min-h-11 sm:min-h-0">
                Browse Models
              </ButtonLink>
            </div>
          )}
        </li>

        <li className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex min-w-0 items-start gap-2.5">
            {hasLibraryFolder ? (
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[var(--c-success)]" aria-hidden="true" />
            ) : (
              <Circle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
            )}
            <div className="min-w-0">
              <div className="text-[13px] font-medium text-[var(--c-ink)]">
                Link a Library folder
              </div>
              <p className="text-xs text-[var(--c-ink-2)]">
                {hasLibraryFolder
                  ? "Your Library folder is linked and ready for books."
                  : "Keep your books and finished audiobooks organized in one folder."}
              </p>
            </div>
          </div>
          {!hasLibraryFolder && (
            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                size="sm"
                variant="secondary"
                disabled={creatingFolder}
                aria-busy={creatingFolder || undefined}
                onClick={() => void handleCreateDefaultFolder()}
                className="min-h-11 sm:min-h-0"
              >
                {creatingFolder ? (
                  <Loader2
                    className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
                    aria-hidden="true"
                  />
                ) : (
                  <FolderPlus className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                Create Library Folder
              </Button>
              <ButtonLink to="/library" size="sm" variant="ghost" className="min-h-11 sm:min-h-0">
                Manage in Library
              </ButtonLink>
            </div>
          )}
        </li>

        <li className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex min-w-0 items-start gap-2.5">
            <Circle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />
            <div className="min-w-0">
              <div className="text-[13px] font-medium text-[var(--c-ink)]">
                Listen or create your first audiobook
              </div>
              <p className="text-xs text-[var(--c-ink-2)]">
                Stream a book immediately in Reader, or build a saved audiobook in Create.
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <ButtonLink to="/reader" size="sm" variant="ghost" className="min-h-11 sm:min-h-0">
              Open Reader
            </ButtonLink>
            <ButtonLink to="/new" size="sm" variant="ghost" className="min-h-11 sm:min-h-0">
              Create Audiobook
            </ButtonLink>
          </div>
        </li>
      </ol>
    </Card>
  );
}
