import React, { useEffect, useRef, useState } from "react";
import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import { Check, ChevronDown, Cpu, Sparkles } from "lucide-react";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function Card({
  className,
  children,
  ...props
}: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "rounded-2xl border border-[var(--border)] bg-[var(--surface)]",
        className
      )}
      {...props}
    >
      {children}
    </div>
  );
}

type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";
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
      "bg-[var(--accent)] text-[var(--accent-ink)] hover:bg-[var(--accent-hover)] border border-transparent",
    secondary:
      "bg-[var(--surface)] text-[var(--text)] border border-[var(--border)] hover:bg-[var(--surface-elevated)]",
    ghost:
      "bg-transparent text-[var(--text-muted)] hover:text-[var(--text)] hover:bg-[var(--surface-elevated)] border border-transparent",
    danger:
      "bg-red-600 text-white hover:bg-red-700 border border-transparent",
  };
  const sizes: Record<ButtonSize, string> = {
    sm: "h-8 px-3 text-xs gap-1.5 rounded-full",
    md: "h-9 px-3.5 text-sm gap-2 rounded-xl",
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
    neutral: "bg-[var(--surface-elevated)] text-[var(--text-muted)] border-[var(--border)]",
    accent: "bg-[var(--accent-soft)] text-[var(--text)] border-transparent",
    success: "bg-emerald-500/12 text-emerald-600 dark:text-emerald-400 border-transparent",
    warning: "bg-amber-500/12 text-amber-600 dark:text-amber-400 border-transparent",
    danger: "bg-red-500/12 text-red-600 dark:text-red-400 border-transparent",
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
        "h-9 w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 text-sm text-[var(--text)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-strong)] focus:outline-none",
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
        "w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] p-3 text-sm text-[var(--text)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-strong)] focus:outline-none",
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
        "h-9 w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-2.5 text-sm text-[var(--text)] focus:border-[var(--border-strong)] focus:outline-none",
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
          ? "border-transparent bg-[var(--accent)]"
          : "border-[var(--border-strong)] bg-[var(--surface-elevated)]"
      )}
    >
      <span
        className={cn(
          "pointer-events-none inline-block h-3.5 w-3.5 transform rounded-full shadow transition-transform",
          checked ? "translate-x-4.5 bg-[var(--accent-ink)]" : "translate-x-0.5 bg-[var(--text-muted)]"
        )}
      />
    </button>
  );
}

export function ProgressBar({ value, className }: { value: number; className?: string }) {
  const pct = Math.max(0, Math.min(100, value * 100));
  return (
    <div
      className={cn(
        "h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-elevated)]",
        className
      )}
    >
      <div
        className="h-full rounded-full bg-[var(--accent)] transition-all duration-200"
        style={{ width: `${pct}%` }}
      />
    </div>
  );
}

export function StatusDot({ status }: { status: string }) {
  const colors: Record<string, string> = {
    pending: "bg-[var(--text-muted)]",
    running: "bg-emerald-500 animate-pulse",
    paused: "bg-amber-500",
    completed: "bg-emerald-500",
    failed: "bg-red-500",
    cancelled: "bg-[var(--text-muted)]",
  };
  return <span className={cn("inline-block h-2 w-2 shrink-0 rounded-full", colors[status] ?? "bg-[var(--text-muted)]")} />;
}

export function Modal({
  open,
  onClose,
  title,
  maxWidth = "max-w-2xl",
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  maxWidth?: string;
  children: React.ReactNode;
}) {
  if (!open) return null;
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-[2px] p-4"
      onClick={onClose}
    >
      <div
        className={cn(
          "w-full rounded-2xl border border-[var(--border)] bg-[var(--surface)] shadow-2xl overflow-hidden",
          maxWidth
        )}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-[var(--border)] px-5 py-3.5">
          <h3 className="text-sm font-semibold">{title}</h3>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg px-2 py-1 text-xs text-[var(--text-muted)] hover:bg-[var(--surface-elevated)] cursor-pointer"
          >
            Esc
          </button>
        </div>
        <div className="p-5">{children}</div>
      </div>
    </div>
  );
}

export function EmptyState({
  icon,
  title,
  description,
  action,
}: {
  icon: React.ReactNode;
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <Card className="flex flex-col items-center justify-center p-12 text-center">
      <div className="mb-3 rounded-2xl bg-[var(--surface-elevated)] p-3.5 text-[var(--text-muted)]">
        {icon}
      </div>
      <h3 className="text-base font-semibold">{title}</h3>
      <p className="mt-1 max-w-md text-sm text-[var(--text-muted)]">{description}</p>
      {action ? <div className="mt-5">{action}</div> : null}
    </Card>
  );
}

export interface ModelPickerItem {
  id: string;
  name: string;
  description?: string;
  version?: string;
  source?: string;
  voiceCount?: number;
}

export function ModelPicker({
  providers,
  value,
  onChange,
  onManageModels,
  compact = false,
}: {
  providers: ModelPickerItem[];
  value: string;
  onChange: (providerId: string) => void;
  onManageModels?: () => void;
  compact?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const current = providers.find((p) => p.id === value) ?? providers[0];

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [open]);

  return (
    <div ref={rootRef} className="relative inline-block">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className={cn(
          "inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--surface-elevated)] hover:bg-[var(--surface-hover)] transition-colors cursor-pointer",
          compact ? "h-8 px-3 text-xs font-medium" : "h-9 px-3.5 text-sm font-medium"
        )}
      >
        <Sparkles className="h-3.5 w-3.5 text-[var(--text-muted)]" />
        <span>{current?.name ?? value}</span>
        <ChevronDown className="h-3.5 w-3.5 text-[var(--text-muted)]" />
      </button>

      {open && (
        <div className="absolute left-0 top-full z-40 mt-1.5 w-72 rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-1.5 shadow-xl">
          <div className="px-2.5 py-1.5 text-[11px] font-medium text-[var(--text-muted)]">
            AI Voice Model
          </div>
          <div className="space-y-0.5">
            {providers.map((item) => {
              const selected = item.id === (current?.id ?? value);
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => {
                    onChange(item.id);
                    setOpen(false);
                  }}
                  className={cn(
                    "flex w-full items-start justify-between gap-2 rounded-xl px-2.5 py-2 text-left transition-colors cursor-pointer",
                    selected ? "bg-[var(--surface-elevated)]" : "hover:bg-[var(--surface-elevated)]/70"
                  )}
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5 text-sm font-medium">
                      <span>{item.name}</span>
                      {item.source === "user" && <Badge>Custom</Badge>}
                    </div>
                    {item.description && (
                      <div className="line-clamp-2 text-xs text-[var(--text-muted)]">
                        {item.description}
                      </div>
                    )}
                    {typeof item.voiceCount === "number" && (
                      <div className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                        {item.voiceCount} voices · v{item.version ?? "1.0"}
                      </div>
                    )}
                  </div>
                  {selected && <Check className="mt-0.5 h-4 w-4 shrink-0 text-[var(--text)]" />}
                </button>
              );
            })}
          </div>
          {onManageModels && (
            <div className="mt-1 border-t border-[var(--border)] pt-1">
              <button
                type="button"
                onClick={() => {
                  setOpen(false);
                  onManageModels();
                }}
                className="flex w-full items-center gap-2 rounded-xl px-2.5 py-2 text-xs font-medium text-[var(--text-muted)] hover:bg-[var(--surface-elevated)] hover:text-[var(--text)] cursor-pointer"
              >
                <Cpu className="h-3.5 w-3.5" />
                Manage AI Models &amp; Add Plugin...
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
