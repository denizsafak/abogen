import React, { useRef, useState } from "react";
import { Loader2, Upload } from "lucide-react";
import { Button, cn } from "./primitives";

export interface BookDropzoneProps {
  title: string;
  subtitle: string;
  accept: string;
  multiple?: boolean;
  busy?: boolean;
  busyTitle?: string;
  shimmer?: boolean;
  primaryLabel?: string;
  busyLabel?: string;
  onFiles: (files: File[]) => void;
  secondaryAction?: React.ReactNode;
  compact?: boolean;
  headingId?: string;
  ariaLabel?: string;
  icon?: React.ReactNode;
  className?: string;
}

/**
 * Single shared drag-and-drop file intake used across Create, Reader, and
 * Add to Library. Keeps flat 0dp styling, child-safe drag leave handling,
 * optional shimmer sweep, and accessible keyboard/touch controls in one place.
 */
export function BookDropzone({
  title,
  subtitle,
  accept,
  multiple = false,
  busy = false,
  busyTitle,
  shimmer = false,
  primaryLabel = "Choose File",
  busyLabel = "Loading...",
  onFiles,
  secondaryAction,
  compact = false,
  headingId,
  ariaLabel,
  icon,
  className,
}: BookDropzoneProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [dragOver, setDragOver] = useState(false);

  const handleFileList = (list: FileList | null) => {
    if (!list || list.length === 0 || busy) return;
    const files = Array.from(list);
    onFiles(multiple ? files : files.slice(0, 1));
  };

  return (
    <div
      role="group"
      aria-labelledby={headingId}
      aria-label={!headingId ? ariaLabel || title : undefined}
      aria-busy={busy || undefined}
      onDragOver={(e) => {
        e.preventDefault();
        if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
        setDragOver(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node)) {
          setDragOver(false);
        }
      }}
      onDrop={(e) => {
        e.preventDefault();
        setDragOver(false);
        handleFileList(e.dataTransfer.files);
      }}
      className={cn(
        "group flex flex-col items-center justify-center rounded-lg border border-dashed bg-[var(--c-surface)] text-center transition-colors duration-[var(--duration-normal)] motion-reduce:transition-none",
        shimmer && "abogen-shimmer-layer",
        compact ? "px-5 py-8" : "px-6 py-12",
        dragOver
          ? "border-[var(--c-accent)] bg-[var(--c-accent-soft)]/40"
          : "border-[var(--c-border-strong)] hover:border-[var(--c-ink-3)] hover:bg-[var(--c-hover)]",
        className,
      )}
    >
      {shimmer && <span className="abogen-shimmer-sweep" aria-hidden="true" />}
      <input
        ref={inputRef}
        type="file"
        accept={accept}
        multiple={multiple}
        className="hidden"
        disabled={busy}
        onChange={(e) => {
          handleFileList(e.target.files);
          e.target.value = "";
        }}
      />
      <div
        className={cn(
          "flex items-center justify-center rounded-md border border-[var(--c-border)] bg-[var(--c-accent-soft)] text-[var(--c-accent)]",
          compact ? "mb-3 h-10 w-10" : "mb-4 h-12 w-12",
          dragOver && "bg-[var(--c-accent)] text-[var(--c-accent-ink)]",
        )}
      >
        {busy ? (
          <Loader2
            className="h-5 w-5 animate-spin motion-reduce:animate-none"
            aria-hidden="true"
          />
        ) : (
          icon ?? <Upload className="h-5 w-5" aria-hidden="true" />
        )}
      </div>
      <h2
        id={headingId}
        className={cn(
          "font-semibold text-[var(--c-ink)]",
          compact ? "text-sm" : "text-[15px]",
        )}
      >
        {busy ? busyTitle || busyLabel : title}
      </h2>
      <p
        className={cn(
          "mt-1.5 max-w-md leading-relaxed text-[var(--c-ink-2)]",
          compact ? "text-xs" : "text-[13px]",
        )}
      >
        {subtitle}
      </p>
      <div className="mt-5 flex flex-wrap items-center justify-center gap-2.5">
        <Button
          variant="accent"
          size={compact ? "sm" : "md"}
          disabled={busy}
          className="min-h-11 sm:min-h-0"
          onClick={() => inputRef.current?.click()}
        >
          {busy ? busyLabel : primaryLabel}
        </Button>
        {secondaryAction}
      </div>
    </div>
  );
}
