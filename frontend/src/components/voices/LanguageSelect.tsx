import { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, Globe } from "lucide-react";
import { useScrollbarPadding } from "../../hooks/useScrollbarPadding";
import { CORNER_RADIUS, Squircle } from "../../lib/squircle";
import { cn } from "../ui";
import { LanguageFlagIcon } from "./VoiceIcons";

export interface LanguageSelectOption {
  code: string;
  label: string;
}

export interface LanguageSelectProps {
  value: string;
  onChange: (value: string) => void;
  options: LanguageSelectOption[];
  ariaLabel?: string;
  className?: string;
  menuClassName?: string;
}

function OptionIcon({ code, label }: { code: string; label: string }) {
  if (code.toLowerCase() === "all") {
    return <Globe className="h-3.5 w-3.5 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />;
  }
  return <LanguageFlagIcon code={code} label={label} />;
}

/**
 * Custom accessible language dropdown displaying colored country flag icons
 * (or multilingual globe) alongside each language option.
 */
export function LanguageSelect({
  value,
  onChange,
  options,
  ariaLabel = "Select language",
  className,
  menuClassName,
}: LanguageSelectProps) {
  const [open, setOpen] = useState(false);
  const { ref: menuRef } = useScrollbarPadding<HTMLDivElement>(8);
  const rootRef = useRef<HTMLDivElement | null>(null);

  const selected = useMemo(
    () =>
      options.find((opt) => opt.code === value) ?? {
        code: value,
        label: value,
      },
    [options, value],
  );

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={rootRef} className={cn("relative", className)}>
      <button
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={ariaLabel}
        onClick={() => setOpen((o) => !o)}
        className={cn(
          "flex h-9 w-full items-center justify-between gap-2 rounded-xl border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-3 text-left text-[13px] text-[var(--c-ink)] transition-colors hover:border-[var(--c-ink-3)]/50 focus:border-[var(--c-accent)] focus:outline-none cursor-pointer",
        )}
      >
        <span className="flex min-w-0 items-center gap-2">
          <OptionIcon code={selected.code} label={selected.label} />
          <span className="truncate">{selected.label}</span>
        </span>
        <ChevronDown
          className={cn(
            "h-3.5 w-3.5 shrink-0 text-[var(--c-ink-3)] transition-transform duration-150",
            open && "rotate-180",
          )}
        />
      </button>

      {open && (
        <Squircle
          radius={CORNER_RADIUS.md}
          borderWidth={1}
          borderColor="var(--c-border-strong)"
          shadow="2xl"
          wrapperClassName="animate-popover-in absolute left-0 top-full z-[90] mt-1.5 w-full min-w-[210px]"
          role="listbox"
          aria-label={ariaLabel}
          innerRef={menuRef}
          className={cn(
            "max-h-68 w-full overflow-x-hidden overflow-y-auto bg-[var(--c-surface)] p-2",
            menuClassName,
          )}
        >
          {options.map((opt) => {
            const active = opt.code === value;
            return (
              <button
                key={opt.code}
                type="button"
                role="option"
                aria-selected={active}
                onClick={() => {
                  onChange(opt.code);
                  setOpen(false);
                }}
                className={cn(
                  "flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors cursor-pointer",
                  active
                    ? "bg-[var(--c-accent-soft)] text-[var(--c-accent)] font-medium"
                    : "text-[var(--c-ink)] hover:bg-[var(--c-hover)]",
                )}
              >
                <span className="flex min-w-0 items-center gap-2">
                  <OptionIcon code={opt.code} label={opt.label} />
                  <span className="truncate">{opt.label}</span>
                </span>
                {active && <Check className="h-3.5 w-3.5 shrink-0" />}
              </button>
            );
          })}
        </Squircle>
      )}
    </div>
  );
}
