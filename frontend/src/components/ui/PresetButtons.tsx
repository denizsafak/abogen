import type { ReactNode } from "react";
import { Button, cn } from "./primitives";

/** One compact text preset rendered by {@link PresetButtons}. */
export interface PresetButtonItem {
  id: string;
  label: string;
  onClick: () => void;
  /** True for the preset that matches the current value (highlighted). */
  active?: boolean;
  /** Optional leading icon for insertion actions. */
  icon?: ReactNode;
  /** Keep focus in the target input when clicking this preset. */
  keepFocus?: boolean;
  /** Tooltip text; defaults to the full label when it is truncated. */
  title?: string;
  /** Accessible name when the visible label is not enough on its own. */
  ariaLabel?: string;
}

export interface PresetButtonsProps {
  presets: PresetButtonItem[];
  /** Accessible name for the wrapping button group. */
  ariaLabel: string;
  /** Truncate labels longer than this, with an ellipsis and a full title. */
  maxLabelLength?: number;
  /** Optional control after the presets, such as a Reset button. */
  trailingAction?: ReactNode;
  className?: string;
}

/**
 * The one compact preset row: small ghost buttons that fill a sample line
 * or a voice description. Used by the Voices preview sentence and the
 * model Voice Designer so both offer suggestions with the same look.
 */
export function PresetButtons({
  presets,
  ariaLabel,
  maxLabelLength,
  trailingAction,
  className,
}: PresetButtonsProps) {
  return (
    <div
      role="group"
      aria-label={ariaLabel}
      className={cn("flex flex-wrap items-center gap-1.5", className)}
    >
      {presets.map((preset) => {
        const truncated =
          typeof maxLabelLength === "number" && preset.label.length > maxLabelLength;
        const visible = truncated
          ? `${preset.label.slice(0, maxLabelLength)}...`
          : preset.label;
        return (
          <Button
            key={preset.id}
            size="sm"
            variant="ghost"
            title={preset.title ?? (truncated ? preset.label : undefined)}
            aria-label={preset.ariaLabel}
            aria-pressed={preset.active}
            onMouseDown={
              preset.keepFocus
                ? (event) => event.preventDefault()
                : undefined
            }
            onClick={preset.onClick}
            className={cn(
              "h-7 text-[11px]",
              preset.active && "bg-[var(--c-hover)] text-[var(--c-ink)]",
            )}
          >
            {preset.icon}
            {visible}
          </Button>
        );
      })}
      {trailingAction}
    </div>
  );
}
