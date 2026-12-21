import React, { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link, type LinkProps } from "react-router-dom";
import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import { AlertTriangle, CheckCircle2, Info, Loader2, RotateCcw, Search, X } from "lucide-react";
import { Dropdown, type DropdownOption } from "./Dropdown";
import { clampToStep } from "../../lib/sliderMath";
import { useOverlayLayer } from "../../lib/overlayStack";
import {
  ANCHORED_VIEWPORT_MARGIN,
  placeAnchoredPanel,
  useAnchoredPanelPosition,
  useAnchoredPanelPresence,
  useOutsideClick,
  type AnchoredLayout,
} from "./anchoredPanel";

/**
 * Shared UI primitives (the design system core).
 *
 * Every control in the app is built from the components in this file (plus
 * `Dropdown` and `Modal`) so one change here updates every screen at once:
 * - All buttons, inputs and dropdown triggers share `--control-height` and
 *   the `rounded-md` control radius from the `@theme` scale in
 *   `styles/globals.css`.
 * - Focus is subtle and neutral (`--c-focus-*`), never the orange accent:
 *   inputs and dropdown triggers get only a thin neutral border, while
 *   buttons and segmented options keep a soft neutral ring.
 * - Sliders use `<Slider>`: no outline, shared styling, mouse-wheel support.
 * - Toggles use the slightly enlarged `<Switch>` with a hover state.
 * - Choice groups use `<SegmentedControl>` (or tile `<RadioCardGroup>`
 *   for compact visual choices), tab rows use `<UnderlineTabs>`, and tag rows
 *   use `<ToggleChip>` -
 *   never hand-roll segmented, tab or chip button groups in pages.
 *
 * To style a new element, compose these primitives or add a documented
 * variant here. Do not hardcode heights, radii or focus colors in pages.
 * See `docs/design-system.md`.
 */
export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export type CardProps = React.HTMLAttributes<HTMLDivElement>;

/**
 * Surface container at the `lg` scale level with the shared border token.
 * Declares the `corner-outer-lg` context (and any `corner-gap-*` a caller
 * adds) so children flush with its corners can use `rounded-concentric`
 * and stay concentric when the card padding changes.
 */
export function Card({ className, children, ...props }: CardProps) {
  return (
    <div
      className={cn(
        "corner-outer-lg rounded-lg border border-[var(--c-border)] bg-[var(--c-surface)]",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  );
}

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger" | "accent";
export type ButtonSize = "sm" | "md" | "lg";

const BUTTON_VARIANTS: Record<ButtonVariant, string> = {
  primary:
    "bg-[var(--c-primary)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary-hover)] active:opacity-90 border border-transparent",
  accent:
    "bg-[var(--c-accent)] text-white hover:bg-[var(--c-accent-hover)] active:opacity-90 border border-transparent",
  secondary:
    "bg-[var(--c-surface)] text-[var(--c-ink)] border border-[var(--c-border-strong)] hover:bg-[var(--c-hover)] active:opacity-75",
  ghost:
    "bg-transparent text-[var(--c-ink-2)] hover:text-[var(--c-ink)] hover:bg-[var(--c-hover)] active:opacity-75 border border-transparent",
  danger:
    "bg-[var(--c-danger)] text-white hover:opacity-90 active:opacity-85 border border-transparent",
};

const BUTTON_SIZES: Record<ButtonSize, string> = {
  sm: "px-3 text-xs gap-1.5",
  md: "px-3.5 text-[13px] gap-2",
  lg: "px-5 text-sm gap-2 font-medium",
};

export interface ButtonStyleOptions {
  variant?: ButtonVariant;
  size?: ButtonSize;
  className?: string;
}

/** Shared button class recipe for native buttons, links and custom triggers. */
export function buttonClassName({
  variant = "secondary",
  size = "md",
  className,
}: ButtonStyleOptions = {}) {
  return cn(
    "inline-flex h-[var(--control-height)] items-center justify-center rounded-md font-medium transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed whitespace-nowrap ds-focus",
    BUTTON_VARIANTS[variant],
    BUTTON_SIZES[size],
    className,
  );
}

/**
 * The one button design. Every size renders at `--control-height` so
 * buttons next to inputs/dropdowns always align; `size` only changes
 * horizontal padding and font size.
 */
export function Button({
  variant = "secondary",
  size = "md",
  className,
  children,
  type = "button",
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant;
  size?: ButtonSize;
}) {
  return (
    <button
      type={type}
      className={buttonClassName({ variant, size, className })}
      {...props}
    >
      {children}
    </button>
  );
}

export interface ButtonLinkProps extends Omit<LinkProps, "className"> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  className?: string;
}

/**
 * Router link styled as the shared Button. Use this instead of wrapping a
 * `<Button>` inside `<Link>` so links keep link semantics and there is never
 * an interactive control nested inside another one.
 */
export function ButtonLink({
  variant = "secondary",
  size = "md",
  className,
  children,
  ...props
}: ButtonLinkProps) {
  return (
    <Link className={buttonClassName({ variant, size, className })} {...props}>
      {children}
    </Link>
  );
}

/** Square icon-only button sharing the control height and focus treatment. */
export function IconButton({
  className,
  children,
  type = "button",
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type={type}
      className={cn(
        "inline-flex h-[var(--control-height-icon)] w-[var(--control-height-icon)] shrink-0 cursor-pointer items-center justify-center rounded-md text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] active:opacity-75 hover:text-[var(--c-ink)] ds-focus disabled:cursor-not-allowed disabled:opacity-45",
        className
      )}
      {...props}
    >
      {children}
    </button>
  );
}

/**
 * Shared icon-only "Restore to default" button, shown directly next to a
 * setting's title while the value differs from its default. It carries
 * both a tooltip (`title`) and an accessible label.
 *
 * Layout stability and motion: always render this component and drive
 * visibility with `visible` instead of conditionally mounting it. The
 * button stays mounted in its exact 24x24 box at all times; hiding it
 * only fades/scales it out (and removes it from interaction and the
 * accessibility tree), so the title row - and therefore the whole
 * setting container - never changes height or wraps differently, and
 * entrance/exit are smooth CSS transitions that reverse cleanly even
 * when toggled quickly. Conditionally mounting it made rows like the
 * speed field jump by a line whenever a value became customised.
 */
export function RestoreDefaultButton({
  title,
  onRestore,
  className,
  visible = true,
}: {
  /** Setting title used for the tooltip and accessible label. */
  title: string;
  onRestore: () => void;
  className?: string;
  /** False fades/scales the button out in place (space stays reserved). */
  visible?: boolean;
}) {
  const label = `Restore ${title} to default`;
  return (
    <button
      type="button"
      onClick={visible ? onRestore : undefined}
      title={visible ? label : undefined}
      aria-label={label}
      aria-hidden={!visible}
      tabIndex={visible ? undefined : -1}
      inert={!visible}
      className={cn(
        "inline-flex h-6 w-6 shrink-0 cursor-pointer items-center justify-center rounded-xs text-[var(--c-accent)] transition-all duration-[var(--duration-normal)] ease-[var(--ease-out)] hover:bg-[var(--c-accent-soft)] ds-focus motion-reduce:transition-none",
        visible
          ? "rotate-0 scale-100 opacity-100"
          : "pointer-events-none -rotate-45 scale-50 opacity-0",
        className,
      )}
    >
      <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
    </button>
  );
}

export function Badge({
  tone = "neutral",
  className,
  children,
}: {
  tone?: "neutral" | "accent" | "success" | "warning" | "danger";
  className?: string;
  children: React.ReactNode;
}) {
  const tones = {
    neutral:
      "bg-[var(--c-surface)] text-[var(--c-ink-2)] border-[var(--c-border)]",
    accent:
      "bg-[var(--c-accent-soft)] text-[var(--c-accent)] border-transparent",
    success:
      "bg-[var(--c-success-soft)] text-[var(--c-success)] border-transparent",
    warning:
      "bg-[var(--c-warning-soft)] text-[var(--c-warning)] border-transparent",
    danger:
      "bg-[var(--c-danger-soft)] text-[var(--c-danger)] border-transparent",
  };
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] font-medium",
        tones[tone],
        className
      )}
    >
      {children}
    </span>
  );
}

/** Shared text input: control height, shared radius, neutral focus outline. */
export function Input({
  className,
  label,
  "aria-label": ariaLabel,
  ...props
}: React.InputHTMLAttributes<HTMLInputElement> & { label?: string }) {
  return (
    <input
      aria-label={ariaLabel ?? label}
      className={cn(
        "h-[var(--control-height)] w-full rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-3 text-[13.5px] text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)] transition-colors hover:border-[var(--c-field-border-active)] focus:border-[var(--c-field-border-active)] focus:outline-none disabled:cursor-not-allowed disabled:opacity-55",
        className
      )}
      {...props}
    />
  );
}

export function Textarea({
  className,
  ...props
}: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return (
    <textarea
      className={cn(
        "w-full rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] p-3 text-[13.5px] text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)] transition-colors hover:border-[var(--c-field-border-active)] focus:border-[var(--c-field-border-active)] focus:outline-none disabled:cursor-not-allowed disabled:opacity-55",
        className
      )}
      {...props}
    />
  );
}

export interface SearchInputProps
  extends Omit<React.InputHTMLAttributes<HTMLInputElement>, "value" | "onChange" | "type"> {
  value: string;
  onChange: (value: string) => void;
  /** Accessible label for the clear button (default "Clear search"). */
  clearLabel?: string;
}

/**
 * Shared search field: taller shared Input with a leading search icon
 * and a clear button while text is present. Used by the Library and
 * Settings search boxes so both stay identical by construction.
 */
export function SearchInput({
  value,
  onChange,
  className,
  clearLabel = "Clear search",
  ...props
}: SearchInputProps) {
  return (
    <div className={cn("relative", className)}>
      <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--c-ink-3)]" />
      <Input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="h-11 pl-10 pr-10 text-sm"
        {...props}
      />
      {value && (
        <button
          type="button"
          onClick={() => onChange("")}
          aria-label={clearLabel}
          className="absolute right-3 top-1/2 -translate-y-1/2 text-[var(--c-ink-3)] hover:text-[var(--c-ink)] cursor-pointer ds-focus"
        >
          <X className="h-4 w-4" />
        </button>
      )}
    </div>
  );
}

/** Option label text for type-to-search and screen readers. */
function optionText(node: React.ReactNode, fallback: string): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) {
    const joined = node.map((child) => optionText(child, "")).join("");
    return joined || fallback;
  }
  return fallback;
}

/**
 * Backwards-compatible dropdown with the classic `<select>` API
 * (value + onChange + <option> children), rendered through the shared
 * {@link Dropdown} so every legacy call site gets the same look,
 * keyboard support and portal behaviour. Prefer `<Dropdown>` directly
 * for new code that can pass an options array.
 */
export function Select({
  className,
  children,
  value,
  onChange,
  disabled,
  id,
  name,
  title,
  "aria-label": ariaLabel,
  "aria-labelledby": ariaLabelledBy,
  "aria-describedby": ariaDescribedBy,
  ...props
}: React.SelectHTMLAttributes<HTMLSelectElement>) {
  const options = React.useMemo<DropdownOption[]>(() => {
    const out: DropdownOption[] = [];
    const collect = (node: React.ReactNode) => {
      React.Children.forEach(node, (child) => {
        if (!React.isValidElement(child)) return;
        const childProps = child.props as {
          value?: string | number;
          disabled?: boolean;
          children?: React.ReactNode;
          label?: string;
        };
        if (child.type === "option") {
          const labelNode = childProps.children ?? childProps.label;
          const fallback = childProps.value !== undefined ? String(childProps.value) : "";
          out.push({
            value: childProps.value !== undefined ? String(childProps.value) : optionText(labelNode, fallback),
            label: labelNode ?? fallback,
            disabled: childProps.disabled,
          });
        } else if (child.type === "optgroup") {
          collect(childProps.children);
        }
      });
    };
    collect(children);
    return out;
  }, [children]);

  void props;
  return (
    <Dropdown
      id={id}
      value={value !== undefined ? String(value) : ""}
      disabled={disabled}
      ariaLabel={ariaLabel}
      ariaLabelledBy={ariaLabelledBy}
      ariaDescribedBy={ariaDescribedBy}
      title={title}
      className={className}
      options={options}
      onValueChange={(next) => {
        const event = {
          target: { value: next, name },
          currentTarget: { value: next, name },
        } as unknown as React.ChangeEvent<HTMLSelectElement>;
        onChange?.(event);
      }}
    />
  );
}

/**
 * Enlarged toggle switch (44x24px track). Hover changes the background
 * color only - no glow or shadow ring. Keyboard focus uses the shared
 * thin `.ds-focus` outline.
 */
type SwitchProps = Omit<
  React.ButtonHTMLAttributes<HTMLButtonElement>,
  "onChange" | "onClick" | "type" | "role" | "aria-checked" | "disabled" | "children"
> & {
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  label?: string;
};

export function Switch({
  checked,
  onChange,
  disabled,
  label,
  className,
  "aria-label": ariaLabel,
  ...props
}: SwitchProps) {
  return (
    <button
      {...props}
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={ariaLabel ?? label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        "relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full border transition-colors duration-[var(--duration-normal)] ease-[var(--ease-out)] ds-focus disabled:cursor-not-allowed disabled:opacity-50",
        checked
          ? "border-transparent bg-[var(--c-accent)] hover:bg-[var(--c-accent-hover)]"
          : "border-[var(--c-border-strong)] bg-[var(--c-surface)] hover:border-[var(--c-ink-3)] hover:bg-[var(--c-hover)]",
        className,
      )}
    >
      <span
        className={cn(
          "pointer-events-none inline-block h-5 w-5 transform rounded-full transition-transform duration-[var(--duration-normal)] ease-[var(--ease-out)]",
          checked ? "translate-x-[22px] bg-white" : "translate-x-[1px] bg-[var(--c-ink-3)]"
        )}
      />
    </button>
  );
}

export interface SegmentedOption {
  value: string;
  /** Optional text label; omit for icon-only segments (icon + ariaLabel required). */
  label?: React.ReactNode;
  icon?: React.ReactNode;
  ariaLabel?: string;
  title?: string;
  disabled?: boolean;
}

const SEGMENTED_GRID_COLS: Record<number, string> = {
  2: "grid-cols-2",
  3: "grid-cols-3",
  4: "grid-cols-4",
};

/**
 * The one segmented control: a bordered canvas track with a surface-filled
 * active segment.
 * Use it for every mutually exclusive choice group - theme pickers,
 * reader appearance groups, filter groups, view toggles and presets -
 * instead of hand-rolling button rows. Supports arrow-key navigation
 * (radio-group pattern) and an optional grid layout for many options.
 */
export function SegmentedControl({
  value,
  onChange,
  options,
  ariaLabel,
  size = "md",
  layout = "row",
  columns = 3,
  className,
  buttonClassName,
}: {
  value: string;
  onChange: (next: string) => void;
  options: SegmentedOption[];
  ariaLabel?: string;
  size?: "sm" | "md";
  layout?: "row" | "grid";
  columns?: 2 | 3 | 4;
  className?: string;
  buttonClassName?: string;
}) {
  const buttonRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const selectedIndex = options.findIndex((opt) => opt.value === value);
  const focusableIndex = selectedIndex >= 0 ? selectedIndex : options.findIndex((opt) => !opt.disabled);

  const stepIndex = (from: number, delta: 1 | -1) => {
    if (options.length === 0) return -1;
    let next = from;
    for (let count = 0; count < options.length; count += 1) {
      next = (next + delta + options.length) % options.length;
      if (!options[next].disabled) return next;
    }
    return from;
  };

  const selectIndex = (index: number, focus = false) => {
    const opt = options[index];
    if (!opt || opt.disabled) return;
    onChange(opt.value);
    if (focus) buttonRefs.current[index]?.focus();
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    const current = Number(event.currentTarget.dataset.segmentIndex ?? selectedIndex);
    if (event.key === "ArrowRight" || event.key === "ArrowDown") {
      event.preventDefault();
      selectIndex(stepIndex(current, 1), true);
    } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
      event.preventDefault();
      selectIndex(stepIndex(current, -1), true);
    } else if (event.key === "Home") {
      event.preventDefault();
      selectIndex(options.findIndex((opt) => !opt.disabled), true);
    } else if (event.key === "End") {
      event.preventDefault();
      let last = -1;
      options.forEach((opt, i) => {
        if (!opt.disabled) last = i;
      });
      selectIndex(last, true);
    }
  };

  return (
    <div
      role="radiogroup"
      aria-label={ariaLabel}
      className={cn(
        "corner-outer-md rounded-md border border-[var(--c-border)] bg-[var(--c-canvas)]",
        layout === "grid"
          ? cn("grid w-full", SEGMENTED_GRID_COLS[columns] ?? "grid-cols-3")
          : "flex w-full",
        size === "sm" ? "corner-gap-05 gap-0.5 p-0.5" : "corner-gap-1 gap-1 p-1",
        className,
      )}
    >
      {options.map((opt, index) => {
        const active = opt.value === value;
        return (
          <button
            key={opt.value}
            ref={(node) => {
              buttonRefs.current[index] = node;
            }}
            type="button"
            role="radio"
            aria-checked={active}
            aria-label={opt.ariaLabel}
            title={opt.title}
            disabled={opt.disabled}
            data-segment-index={index}
            tabIndex={index === focusableIndex ? 0 : -1}
            onClick={() => selectIndex(index)}
            onKeyDown={onKeyDown}
            className={cn(
              "flex items-center justify-center gap-1.5 rounded-concentric border border-transparent px-2 font-medium transition cursor-pointer ds-focus disabled:cursor-not-allowed disabled:opacity-45",
              size === "sm" ? "py-1 text-[11px]" : "py-1.5 text-xs",
              !layout || layout === "row" ? "flex-1" : undefined,
              active
                ? "bg-[var(--c-surface)] text-[var(--c-ink)] border-[var(--c-border-strong)]"
                : "text-[var(--c-ink-3)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
              buttonClassName,
            )}
          >
            {opt.icon}
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}

export interface RadioCardProps {
  checked: boolean;
  /** Called when the card is clicked. The group supplies its select handler. */
  onSelect?: () => void;
  title: React.ReactNode;
  description?: React.ReactNode;
  icon?: React.ReactNode;
  /** Small trailing slot for a badge or state label. */
  badge?: React.ReactNode;
  disabled?: boolean;
  size?: "sm" | "md";
  /** "tile" centers the icon and label for compact visual choices. */
  layout?: "row" | "tile";
  className?: string;
  id?: string;
  tabIndex?: number;
  onKeyDown?: React.KeyboardEventHandler<HTMLButtonElement>;
  "aria-label"?: string;
  "data-radio-index"?: number;
}

/**
 * One flat selectable card for a single-choice group: `rounded-md`,
 * hairline `--c-border`, `--c-surface` fill, and a radio indicator dot.
 * The selected card keeps the shared `--c-surface` fill with an accent border.
 *
 * Use it directly for a one-off card, or inside {@link RadioCardGroup} to
 * get the radio-group keyboard pattern (arrow keys move and select).
 */
export function RadioCard({
  checked,
  onSelect,
  title,
  description,
  icon,
  badge,
  disabled = false,
  size = "md",
  layout = "row",
  className,
  id,
  tabIndex,
  onKeyDown,
  "aria-label": ariaLabel,
  "data-radio-index": radioIndex,
}: RadioCardProps) {
  if (layout === "tile") {
    return (
      <button
        type="button"
        role="radio"
        aria-checked={checked}
        aria-label={ariaLabel}
        aria-disabled={disabled || undefined}
        disabled={disabled}
        id={id}
        tabIndex={tabIndex}
        onClick={onSelect}
        onKeyDown={onKeyDown}
        data-radio-index={radioIndex}
        className={cn(
          "ds-focus flex w-full cursor-pointer flex-col items-center justify-center gap-2 rounded-md border px-3 py-3 text-center transition-colors disabled:cursor-not-allowed disabled:opacity-50",
          checked
            ? "border-[var(--c-accent)] bg-[var(--c-surface)] text-[var(--c-ink)]"
            : "border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink-2)] hover:border-[var(--c-border-strong)] hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)]",
          className,
        )}
      >
        {icon && (
          <span
            aria-hidden="true"
            className={cn(
              "shrink-0",
              checked ? "text-[var(--c-accent)]" : "text-[var(--c-ink-3)]",
            )}
          >
            {icon}
          </span>
        )}
        <span className="flex min-w-0 items-center gap-1.5 text-[13px] font-medium">
          {title}
          {badge && <span className="shrink-0">{badge}</span>}
        </span>
        {description && (
          <span className="block text-[11.5px] leading-relaxed text-[var(--c-ink-3)]">
            {description}
          </span>
        )}
      </button>
    );
  }

  return (
    <button
      type="button"
      role="radio"
      aria-checked={checked}
      aria-label={ariaLabel}
      aria-disabled={disabled || undefined}
      disabled={disabled}
      id={id}
      tabIndex={tabIndex}
      onClick={onSelect}
      onKeyDown={onKeyDown}
      data-radio-index={radioIndex}
      className={cn(
        "ds-focus flex w-full cursor-pointer items-start gap-3 rounded-md border text-left transition-colors disabled:cursor-not-allowed disabled:opacity-50",
        size === "sm" ? "p-2.5" : "p-3",
        checked
          ? "border-[var(--c-accent)] bg-[var(--c-surface)]"
          : "border-[var(--c-border)] bg-[var(--c-surface)] hover:border-[var(--c-border-strong)] hover:bg-[var(--c-hover)]",
        className,
      )}
    >
      <span
        aria-hidden="true"
        className={cn(
          "mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full border transition-colors",
          checked ? "border-[var(--c-accent)]" : "border-[var(--c-border-strong)]",
        )}
      >
        {checked && <span className="h-2 w-2 rounded-full bg-[var(--c-accent)]" />}
      </span>
      {icon && <span className="mt-0.5 shrink-0 text-[var(--c-ink-2)]">{icon}</span>}
      <span className="min-w-0 flex-1 space-y-0.5">
        <span className="flex flex-wrap items-center gap-2">
          <span className="text-[13px] font-medium text-[var(--c-ink)]">{title}</span>
          {badge && <span className="shrink-0">{badge}</span>}
        </span>
        {description && (
          <span className="block text-[11.5px] leading-relaxed text-[var(--c-ink-3)]">
            {description}
          </span>
        )}
      </span>
    </button>
  );
}

/** One option for {@link RadioCardGroup}; `title` and `value` are required. */
export interface RadioCardOption {
  value: string;
  title: React.ReactNode;
  description?: React.ReactNode;
  icon?: React.ReactNode;
  badge?: React.ReactNode;
  disabled?: boolean;
}

const RADIO_CARD_COLUMNS: Record<number, string> = {
  1: "grid-cols-1",
  2: "grid-cols-1 sm:grid-cols-2",
  3: "grid-cols-1 sm:grid-cols-3",
};

/**
 * The one single-choice card group: flat {@link RadioCard} options in a
 * responsive grid with the radio-group keyboard pattern. Arrow keys move
 * selection between enabled cards, Home/End jump to the ends, and only the
 * selected (or first enabled) card is in the Tab order.
 */
export function RadioCardGroup({
  value,
  onChange,
  options,
  ariaLabel,
  columns = 1,
  size = "md",
  layout = "row",
  className,
  cardClassName,
}: {
  value: string;
  onChange: (next: string) => void;
  options: RadioCardOption[];
  ariaLabel?: string;
  columns?: 1 | 2 | 3;
  size?: "sm" | "md";
  layout?: "row" | "tile";
  className?: string;
  cardClassName?: string;
}) {
  const selectedIndex = options.findIndex((opt) => opt.value === value);
  const selectedIsEnabled = selectedIndex >= 0 && !options[selectedIndex].disabled;
  const focusableIndex = selectedIsEnabled
    ? selectedIndex
    : options.findIndex((opt) => !opt.disabled);

  const stepIndex = (from: number, delta: 1 | -1) => {
    if (options.length === 0) return -1;
    let next = from;
    for (let count = 0; count < options.length; count += 1) {
      next = (next + delta + options.length) % options.length;
      if (!options[next].disabled) return next;
    }
    return from;
  };

  const selectIndex = (index: number) => {
    const opt = options[index];
    if (!opt || opt.disabled) return;
    onChange(opt.value);
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    const current = Number(event.currentTarget.dataset.radioIndex ?? selectedIndex);
    let next = -1;
    if (event.key === "ArrowRight" || event.key === "ArrowDown") {
      next = stepIndex(current, 1);
    } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
      next = stepIndex(current, -1);
    } else if (event.key === "Home") {
      next = options.findIndex((opt) => !opt.disabled);
    } else if (event.key === "End") {
      options.forEach((opt, index) => {
        if (!opt.disabled) next = index;
      });
    }
    if (next < 0) return;
    event.preventDefault();
    const group = event.currentTarget.parentElement;
    selectIndex(next);
    group?.querySelectorAll<HTMLButtonElement>('[role="radio"]')[next]?.focus();
  };

  return (
    <div
      role="radiogroup"
      aria-label={ariaLabel}
      className={cn("grid gap-2", RADIO_CARD_COLUMNS[columns] ?? RADIO_CARD_COLUMNS[1], className)}
    >
      {options.map((opt, index) => (
        <RadioCard
          key={opt.value}
          checked={opt.value === value}
          onSelect={() => selectIndex(index)}
          title={opt.title}
          description={opt.description}
          icon={opt.icon}
          badge={opt.badge}
          disabled={opt.disabled}
          size={size}
          layout={layout}
          tabIndex={index === focusableIndex ? 0 : -1}
          onKeyDown={onKeyDown}
          data-radio-index={index}
          className={cardClassName}
        />
      ))}
    </div>
  );
}

export interface UnderlineTabOption {
  value: string;
  label: React.ReactNode;
  icon?: React.ReactNode;
}

/**
 * The one underline tab row: text tabs with an accent bar on the active
 * tab, used for page/filter/view switchers. Arrow keys move between tabs.
 */
export function UnderlineTabs({
  value,
  onChange,
  options,
  ariaLabel,
  bordered = true,
  className,
  buttonClassName,
}: {
  value: string;
  onChange: (next: string) => void;
  options: UnderlineTabOption[];
  ariaLabel?: string;
  bordered?: boolean;
  className?: string;
  buttonClassName?: string;
}) {
  const buttonRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const selectedIndex = options.findIndex((opt) => opt.value === value);

  const onKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    const current = Number(event.currentTarget.dataset.tabIndex ?? selectedIndex);
    let next = -1;
    if (event.key === "ArrowRight") next = (current + 1) % options.length;
    else if (event.key === "ArrowLeft") next = (current - 1 + options.length) % options.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = options.length - 1;
    if (next >= 0 && options[next]) {
      event.preventDefault();
      onChange(options[next].value);
      buttonRefs.current[next]?.focus();
    }
  };

  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={cn(
        "flex items-center gap-5",
        bordered && "border-b border-[var(--c-border)]",
        className,
      )}
    >
      {options.map((opt, index) => {
        const active = opt.value === value;
        return (
          <button
            key={opt.value}
            ref={(node) => {
              buttonRefs.current[index] = node;
            }}
            type="button"
            role="tab"
            aria-selected={active}
            data-tab-index={index}
            tabIndex={active ? 0 : -1}
            onClick={() => onChange(opt.value)}
            onKeyDown={onKeyDown}
            className={cn(
              "relative inline-flex items-center gap-1.5 pb-2.5 text-[13px] font-medium transition-colors cursor-pointer ds-focus",
              active ? "text-[var(--c-ink)]" : "text-[var(--c-ink-3)] hover:text-[var(--c-ink-2)]",
              buttonClassName,
            )}
          >
            {opt.icon}
            {opt.label}
            {active && (
              <span className="absolute inset-x-0 bottom-0 h-0.5 rounded-full bg-[var(--c-accent)]" aria-hidden="true" />
            )}
          </button>
        );
      })}
    </div>
  );
}

/**
 * The one pill toggle chip for multi/single-select tag rows (language
 * chips, quick templates, root shortcuts, favorite filter). Distinct
 * from `Badge`, which is a passive label.
 */
export function ToggleChip({
  active,
  onClick,
  icon,
  tone = "accent",
  className,
  title,
  ariaLabel,
  disabled,
  children,
}: {
  active: boolean;
  onClick: () => void;
  icon?: React.ReactNode;
  tone?: "accent" | "amber";
  className?: string;
  title?: string;
  ariaLabel?: string;
  disabled?: boolean;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      aria-label={ariaLabel}
      title={title}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors cursor-pointer ds-focus disabled:cursor-not-allowed disabled:opacity-45",
        active
          ? tone === "amber"
            ? "border-[var(--c-warning)] bg-[var(--c-surface)] text-[var(--c-warning)]"
            : "border-[var(--c-accent)] bg-[var(--c-surface)] text-[var(--c-accent)]"
          : "border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink-2)] hover:border-[var(--c-border-strong)] hover:text-[var(--c-ink)]",
        className,
      )}
    >
      {icon}
      {children}
    </button>
  );
}

/**
 * Place an anchored panel with the shared Dropdown placement rules so every
 * pop-up behaves alike: aligned to the trigger's start or end edge, below it
 * when it fits, above it otherwise (or on the roomier side with internal
 * scrolling when neither fits), always inside the viewport.
 */
function measurePopover(
  trigger: HTMLElement,
  panel: HTMLElement,
  align: "start" | "end",
): AnchoredLayout {
  // The panel uses border-box sizing. `scrollHeight` covers the padding box,
  // so include the vertical borders (plus 1px rounding slack) in the max
  // height: without them a popover that fits naturally is clamped short and
  // gets a tiny scrollbar with its last row clipped.
  const computed = window.getComputedStyle(panel);
  const borderHeight =
    (Number.parseFloat(computed.borderTopWidth) || 0) +
    (Number.parseFloat(computed.borderBottomWidth) || 0);
  return placeAnchoredPanel({
    triggerRect: trigger.getBoundingClientRect(),
    viewportWidth: window.innerWidth,
    viewportHeight: window.innerHeight,
    width: panel.offsetWidth,
    contentHeight: panel.scrollHeight + borderHeight + 1,
    align,
  });
}

/** Props handed to the `Popover` trigger render prop; spread them onto a button. */
export interface PopoverTriggerRenderProps {
  ref: React.RefObject<HTMLButtonElement | null>;
  onClick: () => void;
  "aria-expanded": boolean;
  "aria-haspopup": "dialog";
  "aria-controls"?: string;
}

/**
 * The shared anchored popover: a flat panel (`rounded-lg`,
 * `--c-border-strong`, `--c-surface`, no shadow or blur) opened from any
 * trigger button. It renders in a portal, closes on outside click and
 * Escape without closing a hosting modal, keeps itself inside the
 * viewport, and uses the shared popover motion tokens.
 *
 * ```tsx
 * <Popover ariaLabel="Sort options" trigger={(triggerProps) => (
 *   <IconButton {...triggerProps}><SlidersHorizontal /></IconButton>
 * )}>
 *   ...content...
 * </Popover>
 * ```
 */
export function Popover({
  trigger,
  ariaLabel,
  children,
  open: openProp,
  onOpenChange,
  align = "end",
  disabled = false,
  className,
  panelClassName,
}: {
  trigger: (props: PopoverTriggerRenderProps) => React.ReactNode;
  ariaLabel: string;
  children: React.ReactNode;
  /** Controlled open state; omit for internal state. */
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  align?: "start" | "end";
  disabled?: boolean;
  className?: string;
  panelClassName?: string;
}) {
  const reactId = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const panelId = `popover-${reactId}`;

  const rootRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const panelRef = useRef<HTMLDivElement | null>(null);
  const [internalOpen, setInternalOpen] = useState(false);
  const open = openProp ?? internalOpen;
  const { mounted, closing } = useAnchoredPanelPresence(open);
  const setOpen = React.useCallback(
    (next: boolean) => {
      if (next && disabled) return;
      if (openProp === undefined) setInternalOpen(next);
      onOpenChange?.(next);
    },
    [disabled, openProp, onOpenChange],
  );
  const position = useAnchoredPanelPosition({
    open,
    triggerRef,
    panelRef,
    measure: (triggerEl, panelEl) =>
      panelEl ? measurePopover(triggerEl, panelEl, align) : null,
    deps: [align],
  });

  // Outside click closes the panel; clicks inside portaled child dropdowns or
  // menus stay inside so nested Dropdowns work cleanly inside Popovers.
  // Escape is handled by the shared overlay stack so only the topmost popover
  // closes and hosting modals stay open.
  useOutsideClick(
    open,
    [rootRef, panelRef],
    () => setOpen(false),
    "[data-anchored-portal='menu']",
  );

  useOverlayLayer(panelId, open, () => {
    setOpen(false);
    triggerRef.current?.focus();
  });

  useEffect(() => {
    if (open && mounted) panelRef.current?.focus({ preventScroll: true });
  }, [open, mounted]);

  return (
    <div ref={rootRef} className={cn("relative inline-flex shrink-0", className)}>
      {trigger({
        ref: triggerRef,
        onClick: () => setOpen(!open),
        "aria-expanded": open,
        "aria-haspopup": "dialog",
        "aria-controls": mounted ? panelId : undefined,
      })}
      {mounted &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={panelRef}
            id={panelId}
            role="dialog"
            data-scroll-lock-allow=""
            aria-label={ariaLabel}
            tabIndex={-1}
            className={cn(
              "corner-outer-lg fixed z-[120] min-w-56 overflow-y-auto overscroll-contain rounded-lg border border-[var(--c-border-strong)] bg-[var(--c-surface)] p-3 outline-none focus:outline-none",
              closing ? "animate-popover-out pointer-events-none" : "animate-popover-in",
              panelClassName,
            )}
            style={{
              left: position?.left ?? 0,
              top: position?.top ?? 0,
              maxWidth: `calc(100vw - ${ANCHORED_VIEWPORT_MARGIN * 2}px)`,
              maxHeight: position?.maxHeight,
              visibility: position ? "visible" : "hidden",
              transformOrigin: position?.placement === "above" ? "bottom center" : "top center",
            }}
          >
            {children}
          </div>,
          document.body,
        )}
    </div>
  );
}

/** Shared checkbox with the accent colour and a neutral focus ring. */
export function Checkbox({
  className,
  ...props
}: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      type="checkbox"
      className={cn(
        "h-4 w-4 shrink-0 rounded-xs cursor-pointer accent-[var(--c-accent)] ds-focus disabled:cursor-not-allowed disabled:opacity-50",
        className
      )}
      {...props}
    />
  );
}

export { clampToStep, sliderValueForWheelDelta } from "../../lib/sliderMath";

export interface SliderProps extends Omit<React.InputHTMLAttributes<HTMLInputElement>, "type"> {
  /** Wheel sensitivity in accumulated pixels per step (default 100, so a
   *  standard mouse-wheel notch moves exactly one step). */
  wheelStepPx?: number;
  /** Convenience accessible label when `aria-label` is not passed separately. */
  label?: string;
}

/**
 * The shared slider (Tasks B1/B2): no outline, shared track/thumb styling,
 * and mouse-wheel support that respects min/max/step without scrolling
 * the page. Wheel events are handled with a non-passive listener so the
 * page truly does not scroll, and small touchpad deltas accumulate.
 */
export function Slider({
  className,
  wheelStepPx = 100,
  label,
  min = 0,
  max = 100,
  step = 1,
  value,
  defaultValue,
  disabled,
  onChange,
  onInput,
  style: propsStyle,
  "aria-label": ariaLabel,
  ...props
}: SliderProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const accumulatorRef = useRef(0);
  const resetTimerRef = useRef<number | null>(null);

  const numericMin = Number(min);
  const numericMax = Number(max);
  const numericStep = Number(step) > 0 ? Number(step) : 1;
  // Uncontrolled sliders track their own value so the filled track
  // portion stays in sync while dragging.
  const [internalValue, setInternalValue] = useState(() =>
    Number(value ?? defaultValue ?? numericMin),
  );

  useEffect(() => {
    const el = inputRef.current;
    if (!el || disabled) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      // Normalise line-mode deltas (Firefox: a notch is ~3 lines) into pixels.
      const delta = event.deltaMode === 1 ? event.deltaY * 33 : event.deltaY;
      const acc = accumulatorRef.current + delta;
      const steps = Math.trunc(Math.abs(acc) / wheelStepPx);
      if (steps === 0) {
        accumulatorRef.current = acc;
        if (resetTimerRef.current) window.clearTimeout(resetTimerRef.current);
        resetTimerRef.current = window.setTimeout(() => {
          accumulatorRef.current = 0;
        }, 200);
        return;
      }
      accumulatorRef.current = acc - Math.sign(acc) * steps * wheelStepPx;
      const direction = acc < 0 ? 1 : -1;
      const current = Number(el.value);
      const next = clampToStep(current + direction * steps * numericStep, numericMin, numericMax, numericStep);
      if (next === current) return;
      el.value = String(next);
      if (value === undefined) setInternalValue(next);
      const synthetic = {
        target: el,
        currentTarget: el,
      } as unknown as React.ChangeEvent<HTMLInputElement>;
      onChange?.(synthetic);
      onInput?.(synthetic as never);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => {
      el.removeEventListener("wheel", onWheel);
      if (resetTimerRef.current) window.clearTimeout(resetTimerRef.current);
    };
  }, [disabled, numericMax, numericMin, numericStep, onChange, onInput, wheelStepPx]);

  const handleChange: React.ChangeEventHandler<HTMLInputElement> = (e) => {
    if (value === undefined) setInternalValue(Number(e.currentTarget.value));
    onChange?.(e);
  };
  const handleInput: React.FormEventHandler<HTMLInputElement> = (e) => {
    if (value === undefined) setInternalValue(Number(e.currentTarget.value));
    onInput?.(e as never);
  };
  const effectiveValue = value !== undefined ? Number(value) : internalValue;
  const fillPercent =
    numericMax > numericMin
      ? Math.min(
          100,
          Math.max(0, ((effectiveValue - numericMin) / (numericMax - numericMin)) * 100),
        )
      : 0;

  return (
    <input
      ref={inputRef}
      type="range"
      min={min}
      max={max}
      step={step}
      value={value}
      defaultValue={defaultValue}
      disabled={disabled}
      onChange={handleChange}
      onInput={handleInput}
      aria-label={ariaLabel ?? label}
      className={cn("ds-slider block w-full min-w-0", className)}
      style={
        { ...propsStyle, "--slider-fill": `${fillPercent}%` } as React.CSSProperties
      }
      {...props}
    />
  );
}

/**
 * The one list-item container, shared by the Voices catalog rows, the
 * Voice Mixer saved-mixes list, and mixer voice rows: identical item
 * padding, hover fill, and active fill everywhere. `dirty` (unsaved
 * edits) tints the row amber and `invalid` (a saved mix with no voices)
 * tints it red; dirty wins over active so unsaved state is always
 * visible, matching the desktop mixer's yellow/red row backgrounds.
 * A dirty row that is also active uses the stronger hover tint, so
 * selection reads through the amber instead of flattening it.
 */
export function ListRow({
  active = false,
  dirty = false,
  invalid = false,
  className,
  children,
  onClick,
  ...props
}: React.HTMLAttributes<HTMLDivElement> & {
  active?: boolean;
  dirty?: boolean;
  invalid?: boolean;
}) {
  return (
    <div
      onClick={onClick}
      className={cn(
        "flex items-center gap-3 rounded-md border border-transparent px-2.5 py-2 transition-colors",
        onClick && "cursor-pointer",
        active
          ? "border-[var(--c-border)] bg-[var(--c-hover)]"
          : onClick && "hover:bg-[var(--c-hover)]",
        dirty && "bg-[var(--c-warning-soft)] hover:bg-[var(--c-warning-soft)]",
        !dirty && invalid && "bg-[var(--c-danger-soft)] hover:bg-[var(--c-danger-soft)]",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  );
}

/**
 * Flush grouped list surface shared by the API provider, local engine and
 * spaCy language lists. One `Card` supplies the lg radius level and clipping;
 * rows inside stay flat with the shared hairline dividers, so no nested
 * bordered/rounded tables are needed.
 */
export function ListSection({
  title,
  description,
  action,
  children,
  className,
}: {
  title?: React.ReactNode;
  description?: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  const hasHeader = Boolean(title || description || action);
  return (
    <Card className={cn("overflow-hidden p-0", className)}>
      {hasHeader && (
        <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--c-border)] px-4 py-3 sm:px-5">
          <div className="min-w-0 space-y-1">
            {title && (
              <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--c-ink-3)]">
                {title}
              </h3>
            )}
            {description && (
              <p className="text-[11px] leading-relaxed text-[var(--c-ink-3)]">
                {description}
              </p>
            )}
          </div>
          {action && <div className="shrink-0">{action}</div>}
        </div>
      )}
      <div className="divide-y divide-[var(--c-border)]">{children}</div>
    </Card>
  );
}

/** One flat row inside a `ListSection`: identical padding and alignment everywhere. */
export function ListSectionRow({
  className,
  children,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "flex flex-wrap items-start justify-between gap-x-4 gap-y-2 px-4 py-3 sm:px-5",
        className,
      )}
      {...props}
    >
      {children}
    </div>
  );
}

export function ProgressBar({
  value,
  className,
  accent = false,
  label,
  valueText,
  min = 0,
  max = 100,
}: {
  /** Completion ratio from 0 to 1 used to paint the bar. */
  value: number;
  className?: string;
  accent?: boolean;
  /** Accessible name for the progress bar. */
  label?: string;
  /** Optional human-readable value text (for example `1.4 GB of 8 GB`). */
  valueText?: string;
  /** Accessible minimum (default 0). */
  min?: number;
  /** Accessible maximum (default 100). */
  max?: number;
}) {
  const safeValue = Number.isFinite(value) ? value : 0;
  const clamped = Math.max(0, Math.min(1, safeValue));
  const pct = clamped * 100;
  const span = max - min;
  const rawNow = min + clamped * span;
  const now = Number.isFinite(rawNow)
    ? span <= 1
      ? Number(rawNow.toFixed(2))
      : Math.round(rawNow)
    : min;
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-valuenow={now}
      aria-valuetext={valueText}
      className={cn(
        "h-1.5 w-full overflow-hidden rounded-full bg-[var(--c-hover)]",
        className
      )}
    >
      <div
        className={cn(
          "h-full rounded-full transition-all duration-[var(--duration-slow)] ease-[var(--ease-out)] motion-reduce:transition-none",
          accent ? "bg-[var(--c-accent)]" : "bg-[var(--c-primary)]"
        )}
        style={{ width: `${pct}%` }}
      />
    </div>
  );
}

export function StatusDot({ status }: { status: string }) {
  const colors: Record<string, string> = {
    pending: "bg-[var(--c-ink-3)]",
    running: "bg-[var(--c-success)] animate-pulse",
    paused: "bg-[var(--c-warning)]",
    completed: "bg-[var(--c-success)]",
    failed: "bg-[var(--c-danger)]",
    cancelled: "bg-[var(--c-ink-3)]",
  };
  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-block h-2 w-2 shrink-0 rounded-full",
        colors[status] ?? "bg-[var(--c-ink-3)]"
      )}
    />
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
  framed = false,
}: {
  icon: React.ReactNode;
  title: string;
  description: string;
  action?: React.ReactNode;
  framed?: boolean;
}) {
  const content = (
    <div className={cn("flex flex-col items-center justify-center text-center", framed ? "p-12" : "px-6 py-14")}>
      <div className="mb-3 rounded-lg border border-[var(--c-border)] p-3.5 text-[var(--c-ink-2)]">
        {icon}
      </div>
      <h3 className="text-base font-semibold text-[var(--c-ink)]">{title}</h3>
      <p className="mt-1 max-w-md text-sm text-[var(--c-ink-2)]">{description}</p>
      {action ? <div className="mt-5">{action}</div> : null}
    </div>
  );
  if (framed) {
    return <Card>{content}</Card>;
  }
  return content;
}

/**
 * Shared inline alert banner using semantic surface tints and flat 1px
 * borders (never blurred shadows or harsh outlines).
 */
export function Alert({
  tone = "info",
  title,
  children,
  action,
  className,
}: {
  tone?: "info" | "success" | "warning" | "danger";
  title?: string;
  children: React.ReactNode;
  action?: React.ReactNode;
  className?: string;
}) {
  const toneStyles = {
    info: "border-[var(--c-border)] bg-[var(--c-surface)] text-[var(--c-ink-2)]",
    success: "border-[var(--c-border)] bg-[var(--c-success-soft)] text-[var(--c-ink)]",
    warning: "border-[var(--c-border)] bg-[var(--c-warning-soft)] text-[var(--c-ink)]",
    danger: "border-[var(--c-border)] bg-[var(--c-danger-soft)] text-[var(--c-danger)]",
  };
  const iconMap = {
    info: <Info className="h-4 w-4 shrink-0 text-[var(--c-ink-2)]" />,
    success: <CheckCircle2 className="h-4 w-4 shrink-0 text-[var(--c-success)]" />,
    warning: <AlertTriangle className="h-4 w-4 shrink-0 text-[var(--c-warning)]" />,
    danger: <AlertTriangle className="h-4 w-4 shrink-0 text-[var(--c-danger)]" />,
  };
  return (
    <div
      role={tone === "danger" ? "alert" : "status"}
      className={cn(
        "flex items-start gap-2.5 rounded-md border px-3.5 py-2.5 text-xs",
        toneStyles[tone],
        className
      )}
    >
      <div className="mt-0.5">{iconMap[tone]}</div>
      <div className="min-w-0 flex-1 space-y-0.5 leading-relaxed">
        {title && <div className="font-medium text-[var(--c-ink)]">{title}</div>}
        <div>{children}</div>
      </div>
      {action ? <div className="shrink-0">{action}</div> : null}
    </div>
  );
}

/** Flat skeleton block used while a page's first data request is pending. */
export function Skeleton({ className }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={cn(
        "animate-pulse rounded-md bg-[var(--c-hover)] motion-reduce:animate-none",
        className,
      )}
    />
  );
}

/**
 * List-shaped loading placeholder. It mirrors the flat ListSection rows
 * (leading icon, title, description, trailing action) so pages never flash
 * their empty state while the first request is still in flight.
 */
export function SkeletonRows({
  rows = 4,
  label = "Loading...",
  className,
}: {
  rows?: number;
  label?: string;
  className?: string;
}) {
  return (
    <div role="status" aria-live="polite" className={cn("space-y-1 px-4 py-3 sm:px-5", className)}>
      <span className="sr-only">{label}</span>
      {Array.from({ length: Math.max(1, rows) }, (_, index) => (
        <div key={index} className="flex items-start gap-3 py-2.5 first:pt-1 last:pb-1">
          <Skeleton className="mt-0.5 h-4 w-4 shrink-0 rounded-full" />
          <div className="min-w-0 flex-1 space-y-2">
            <Skeleton className="h-3.5 w-2/5 min-w-24" />
            <Skeleton className="h-3 w-4/5 max-w-md" />
            <div className="flex gap-2">
              <Skeleton className="h-3 w-16 rounded-full" />
              <Skeleton className="h-3 w-20 rounded-full" />
            </div>
          </div>
          <Skeleton className="h-8 w-20 shrink-0" />
        </div>
      ))}
    </div>
  );
}

/** Accessible loading indicator matching Abogen's calm minimal rhythm. */
export function LoadingState({
  label = "Loading...",
  className,
}: {
  label?: string;
  className?: string;
}) {
  return (
    <div
      role="status"
      aria-live="polite"
      className={cn("flex items-center justify-center gap-2 py-10 text-xs text-[var(--c-ink-3)]", className)}
    >
      <Loader2 className="h-4 w-4 animate-spin text-[var(--c-accent)]" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}

/**
 * Shared page title block giving every top-level screen consistent scale,
 * tracking, and responsive action alignment.
 */
export function PageHeader({
  title,
  subtitle,
  actions,
  className,
}: {
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-wrap items-center justify-between gap-3", className)}>
      <div className="min-w-0 space-y-0.5">
        <h1 className="text-[length:var(--font-title)] font-semibold tracking-[var(--tracking-tight)] text-[var(--c-ink)]">
          {title}
        </h1>
        {subtitle && (
          <p className="text-sm text-[var(--c-ink-2)]">{subtitle}</p>
        )}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
}
