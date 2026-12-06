import { useState } from "react";
import { FolderOpen, X } from "lucide-react";
import { getPlatformBridge } from "../lib/bridge";
import { FileBrowserModal } from "./FileBrowserModal";
import { Button, cn } from "./ui";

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
 * Unified folder picker that uses the native OS folder dialog in desktop mode
 * and falls back to the in-app server directory browser in web mode.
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
  const bridge = getPlatformBridge();
  const [browserOpen, setBrowserOpen] = useState(false);

  const folderName = value ? value.split(/[\\/]/).filter(Boolean).pop() || value : "";

  const handlePick = async () => {
    if (bridge.pickFolder) {
      const picked = await bridge.pickFolder();
      if (picked) {
        onChange(picked);
        return;
      }
    }
    setBrowserOpen(true);
  };

  return (
    <div className={cn("flex items-center gap-2", className)}>
      <button
        type="button"
        onClick={() => void handlePick()}
        title={value || placeholder}
        className="flex min-w-0 flex-1 items-center gap-2 rounded-xl border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/60 px-3 py-2 text-left text-xs transition-colors hover:bg-[var(--c-elevated)] cursor-pointer"
      >
        <FolderOpen className="h-3.5 w-3.5 shrink-0 text-[var(--c-accent)]" />
        <span className={cn("truncate", value ? "text-[var(--c-ink)] font-medium" : "text-[var(--c-ink-3)]")}>
          {value ? folderName : placeholder}
        </span>
        {value && (
          <span className="hidden sm:inline truncate font-mono text-[10.5px] text-[var(--c-ink-3)]">
            {value}
          </span>
        )}
      </button>

      <Button size="sm" variant="secondary" onClick={() => void handlePick()}>
        {buttonLabel}
      </Button>

      {allowClear && value && (
        <Button
          size="sm"
          variant="ghost"
          onClick={() => onChange("")}
          aria-label="Clear folder"
          title="Clear folder"
        >
          <X className="h-3.5 w-3.5" />
        </Button>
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
