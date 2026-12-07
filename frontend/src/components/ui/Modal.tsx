import React, { useEffect } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";
import { usePresence } from "../../hooks/usePresence";
import { useScrollbarPadding } from "../../hooks/useScrollbarPadding";
import { CORNER_RADIUS, Squircle } from "../../lib/squircle";
import { cn } from "./primitives";

/**
 * Unified modal container with continuous corners, consistent header/body/footer
 * padding, Escape handling, and scrollbar-gutter compensation.
 */
export function Modal({
  open,
  onClose,
  title,
  subtitle,
  maxWidth = "max-w-2xl",
  bodyClassName,
  footer,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  maxWidth?: string;
  bodyClassName?: string;
  footer?: React.ReactNode;
  children: React.ReactNode;
}) {
  const { mounted, visible } = usePresence(open, 200);
  const { ref: bodyRef, update } = useScrollbarPadding<HTMLDivElement>(20);

  useEffect(() => {
    if (mounted) update();
  }, [open, mounted, children, update]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!mounted || typeof document === "undefined") return null;

  return createPortal(
    <div
      className={cn(
        "fixed inset-0 z-[80] flex items-center justify-center bg-black/55 p-3 backdrop-blur-[2px] transition-opacity duration-200 ease-out sm:p-5",
        visible ? "opacity-100 pointer-events-auto" : "opacity-0 pointer-events-none"
      )}
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <Squircle
        radius={CORNER_RADIUS.xl}
        borderWidth={1}
        borderColor="var(--c-border-strong)"
        shadow="2xl"
        wrapperClassName={cn(
          "w-full transition-all duration-200 ease-out",
          visible ? "translate-y-0 scale-100 opacity-100" : "translate-y-2.5 scale-[0.97] opacity-0",
          maxWidth
        )}
        className="flex max-h-[90vh] w-full flex-col bg-[var(--c-surface)]"
      >
        <div className="flex shrink-0 items-start justify-between gap-3 border-b border-[var(--c-border)] px-5 py-4">
          <div className="min-w-0">
            <h3 className="text-[15px] font-semibold text-[var(--c-ink)]">{title}</h3>
            {subtitle && (
              <p className="mt-0.5 text-xs text-[var(--c-ink-2)]">{subtitle}</p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close modal"
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-[var(--c-ink-3)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] cursor-pointer"
          >
            <X size={16} />
          </button>
        </div>
        <div
          ref={bodyRef}
          className={cn("min-h-0 flex-1 overflow-x-hidden overflow-y-auto p-5", bodyClassName)}
        >
          {children}
        </div>
        {footer && (
          <div className="flex shrink-0 items-center justify-between gap-3 border-t border-[var(--c-border)] px-5 py-3.5">
            {footer}
          </div>
        )}
      </Squircle>
    </div>,
    document.body
  );
}
