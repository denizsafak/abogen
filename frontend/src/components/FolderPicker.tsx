import { useState } from "react";
import { FolderOpen, X } from "lucide-react";
import { FileBrowserModal } from "./FileBrowserModal";
import { Button, IconButton, cn } from "./ui";

export interface FolderPickerProps {
  value: string;
  onChange: (path: string) => void;
  placeholder?: string;
  buttonLabel?: string;
  allowClear?: boolean;
  className?: string;
  modalTitle?: string;
}

/**
 * Folder picker that opens the in-app server directory browser.
 * The path display is read-only and the adjacent button is the single
 * trigger, so the control has one clear accessible action. The trigger
 * shares the control height/radius and neutral focus ring with the
 * adjacent button and inputs.
 */
export function FolderPicker({
  value,
  onChange,
  placeholder = "No folder selected",
  buttonLabel = "Choose Folder",
  allowClear = false,
  className,
  modalTitle,
}: FolderPickerProps) {
  const [browserOpen, setBrowserOpen] = useState(false);

  const folderName = value ? value.split(/[\\/]/).filter(Boolean).pop() || value : "";

  const handlePick = () => setBrowserOpen(true);

  return (
    <div className={cn("flex items-center gap-2", className)}>
      <div
        title={value || placeholder}
        className="flex h-[var(--control-height)] min-w-0 flex-1 items-center gap-2 rounded-md border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/60 px-3 text-left text-[13px] transition-colors"
      >
        <FolderOpen className="h-3.5 w-3.5 shrink-0 text-[var(--c-accent)]" aria-hidden="true" />
        <span className={cn("truncate", value ? "font-medium text-[var(--c-ink)]" : "text-[var(--c-ink-3)]")}>
          {value ? folderName : placeholder}
        </span>
        {value && (
          <span className="hidden truncate font-mono text-[11px] text-[var(--c-ink-3)] sm:inline">
            {value}
          </span>
        )}
      </div>

      <Button
        variant="secondary"
        onClick={handlePick}
        aria-haspopup="dialog"
        aria-expanded={browserOpen}
        className="min-h-11 shrink-0 sm:min-h-0"
      >
        {buttonLabel}
      </Button>

      {allowClear && value && (
        <IconButton
          onClick={() => onChange("")}
          aria-label="Clear folder"
          title="Clear folder"
          className="min-h-11 min-w-11 sm:min-h-0 sm:min-w-0"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
        </IconButton>
      )}

      <FileBrowserModal
        open={browserOpen}
        mode="folder"
        title={modalTitle}
        onClose={() => setBrowserOpen(false)}
        onSelect={(path) => onChange(path)}
      />
    </div>
  );
}
