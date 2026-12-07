import React from "react";
import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import { CORNER_RADIUS, Squircle } from "../../lib/squircle";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  radius?: number;
  borderColor?: string;
  borderWidth?: number;
}

export function Card({
  className,
  children,
  radius = CORNER_RADIUS.lg,
  borderColor = "var(--c-border)",
  borderWidth = 1,
  ...props
}: CardProps) {
  return (
    <Squircle
      radius={radius}
      borderWidth={borderWidth}
      borderColor={borderColor}
      className={cn("bg-[var(--c-surface)]", className)}
      {...props}
    >
      {children}
    </Squircle>
  );
}

type ButtonVariant = "primary" | "secondary" | "ghost" | "danger" | "accent";
type ButtonSize = "sm" | "md" | "lg";

export function Button({
  variant = "secondary",
  size = "md",
  className,
  children,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant;
  size?: ButtonSize;
}) {
  const variants: Record<ButtonVariant, string> = {
    primary:
      "bg-[var(--c-primary)] text-[var(--c-primary-ink)] hover:bg-[var(--c-primary-hover)] border border-transparent shadow-sm",
    accent:
      "bg-[var(--c-accent)] text-white hover:bg-[var(--c-accent-hover)] border border-transparent shadow-sm",
    secondary:
      "bg-transparent text-[var(--c-ink)] border border-[var(--c-border-strong)] hover:bg-[var(--c-hover)]",
    ghost:
      "bg-transparent text-[var(--c-ink-2)] hover:text-[var(--c-ink)] hover:bg-[var(--c-hover)] border border-transparent",
    danger:
      "bg-red-600 text-white hover:bg-red-700 border border-transparent",
  };
  const sizes: Record<ButtonSize, string> = {
    sm: "h-8 px-3 text-xs gap-1.5 rounded-xl",
    md: "h-9 px-3.5 text-[13px] gap-2 rounded-xl",
    lg: "h-10 px-5 text-sm gap-2 rounded-full font-medium",
  };
  return (
    <button
      className={cn(
        "inline-flex items-center justify-center font-medium transition-colors cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed whitespace-nowrap",
        variants[variant],
        sizes[size],
        className
      )}
      {...props}
    >
      {children}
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
      "bg-[var(--c-elevated)] text-[var(--c-ink-2)] border-[var(--c-border)]",
    accent:
      "bg-[var(--c-accent-soft)] text-[var(--c-accent)] border-transparent",
    success:
      "bg-emerald-500/12 text-emerald-600 dark:text-emerald-400 border-transparent",
    warning:
      "bg-amber-500/12 text-amber-600 dark:text-amber-400 border-transparent",
    danger:
      "bg-red-500/12 text-red-600 dark:text-red-400 border-transparent",
  };
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium",
        tones[tone],
        className
      )}
    >
      {children}
    </span>
  );
}

export function Input({
  className,
  ...props
}: React.InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      className={cn(
        "h-9 w-full rounded-xl border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/60 px-3 text-[13.5px] text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)] focus:border-[var(--c-accent)] focus:bg-[var(--c-surface)] focus:outline-none transition-colors",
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
        "w-full rounded-xl border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/60 p-3 text-[13.5px] text-[var(--c-ink)] placeholder:text-[var(--c-ink-3)] focus:border-[var(--c-accent)] focus:bg-[var(--c-surface)] focus:outline-none transition-colors",
        className
      )}
      {...props}
    />
  );
}

export function Select({
  className,
  children,
  ...props
}: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select
      className={cn(
        "h-9 w-full rounded-xl border border-[var(--c-border-strong)] bg-[var(--c-elevated)]/60 px-2.5 text-[13.5px] text-[var(--c-ink)] focus:border-[var(--c-accent)] focus:outline-none transition-colors",
        className
      )}
      {...props}
    >
      {children}
    </select>
  );
}

export function Switch({
  checked,
  onChange,
  disabled,
  label,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  label?: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        "relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full border transition-colors disabled:opacity-50",
        checked
          ? "border-transparent bg-[var(--c-accent)]"
          : "border-[var(--c-border-strong)] bg-[var(--c-elevated)]"
      )}
    >
      <span
        className={cn(
          "pointer-events-none inline-block h-3.5 w-3.5 transform rounded-full shadow transition-transform",
          checked ? "translate-x-4.5 bg-white" : "translate-x-0.5 bg-[var(--c-ink-3)]"
        )}
      />
    </button>
  );
}

export function ProgressBar({
  value,
  className,
  accent = false,
}: {
  value: number;
  className?: string;
  accent?: boolean;
}) {
  const pct = Math.max(0, Math.min(100, value * 100));
  return (
    <div
      className={cn(
        "h-1.5 w-full overflow-hidden rounded-full bg-[var(--c-elevated)]",
        className
      )}
    >
      <div
        className={cn(
          "h-full rounded-full transition-all duration-300",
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
    running: "bg-emerald-500 animate-pulse",
    paused: "bg-amber-500",
    completed: "bg-emerald-500",
    failed: "bg-red-500",
    cancelled: "bg-[var(--c-ink-3)]",
  };
  return (
    <span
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
      <div className="mb-3 rounded-2xl border border-[var(--c-border)] p-3.5 text-[var(--c-ink-2)]">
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
