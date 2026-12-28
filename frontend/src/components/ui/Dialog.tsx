import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { MODAL_EXIT_MS } from "../../lib/motion";
import { Button, Input } from "./primitives";
import { Modal, ModalFooter } from "./Modal";

/**
 * Shared in-app dialog system (confirmations, alerts and prompts).
 *
 * Replaces every operating-system `confirm`/`alert`/`prompt` dialog. The
 * promise API is the normal way to use it:
 *
 * ```ts
 * const { confirm, alert, prompt } = useDialog();
 * if (await confirm({ title: "Reset all settings?", destructive: true })) { ... }
 * const name = await prompt({ title: "Plugin name", inputLabel: "Name" });
 * ```
 *
 * Dialogs are built on the shared `Modal` (focus trap, Escape, focus
 * return, entrance/exit animations) and the shared `ModalFooter` layout
 * (actions right-aligned). The destructive action uses the `danger`
 * button style and - like the safe option in prompts - never receives the
 * initial focus: Cancel is focused instead, so pressing Enter cannot
 * accidentally destroy anything.
 */

export interface DialogAction {
  label: string;
  variant?: "primary" | "accent" | "secondary" | "ghost" | "danger";
  /** Runs on confirm; returning a rejected promise keeps the dialog open. */
  onConfirm?: (value: string) => Promise<void> | void;
}

export interface DialogOptions {
  title: string;
  description?: React.ReactNode;
  /** Label of the confirming action (default: "Confirm"). */
  confirmLabel?: string;
  /** Label of the cancelling action (default: "Cancel"). Omit for alerts. */
  cancelLabel?: string;
  /** Destructive style for the confirming action. */
  destructive?: boolean;
  /**
   * Optional text input (prompts). When set, the dialog shows a labelled
   * field and `confirm`/`prompt` resolve with its value.
   */
  inputLabel?: string;
  inputPlaceholder?: string;
  inputInitialValue?: string;
  /** Return an error string to block confirming, or null to allow it. */
  validateInput?: (value: string) => string | null;
  /**
   * Async work to run when confirmed. The dialog stays open (busy) while
   * it runs; on success it closes, on failure it stays open and shows the
   * error. When omitted, `confirm` simply resolves true/false.
   */
  onConfirm?: (value: string) => Promise<void> | void;
  onCancel?: () => void;
}

export interface DialogProps {
  open: boolean;
  title: string;
  description?: React.ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  destructive?: boolean;
  busy?: boolean;
  error?: string | null;
  inputLabel?: string;
  inputPlaceholder?: string;
  inputValue?: string;
  onInputChange?: (value: string) => void;
  onConfirm: () => void;
  onClose: () => void;
}

/**
 * Controlled dialog surface. The promise API (`DialogProvider`) renders
 * this internally; it is exported for call sites that already drive their
 * own open state.
 */
export function Dialog({
  open,
  title,
  description,
  confirmLabel = "Confirm",
  cancelLabel,
  destructive = false,
  busy = false,
  error = null,
  inputLabel,
  inputPlaceholder,
  inputValue,
  onInputChange,
  onConfirm,
  onClose,
}: DialogProps) {
  return (
    <Modal
      open={open}
      onClose={busy ? () => {} : onClose}
      title={title}
      subtitle={undefined}
      maxWidth="max-w-md"
      footer={
        <ModalFooter>
          {cancelLabel !== undefined && (
            <Button
              variant="secondary"
              disabled={busy}
              onClick={onClose}
              data-autofocus={destructive ? true : undefined}
            >
              {cancelLabel}
            </Button>
          )}
          <Button
            variant={destructive ? "danger" : "primary"}
            disabled={busy}
            onClick={onConfirm}
            data-autofocus={!destructive || cancelLabel === undefined ? true : undefined}
          >
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />}
            {busy ? "Working..." : confirmLabel}
          </Button>
        </ModalFooter>
      }
    >
      <div className="space-y-4">
        {description && (
          <div className="text-sm leading-relaxed text-[var(--c-ink-2)]">{description}</div>
        )}
        {inputLabel && (
          <label className="block space-y-1.5">
            <span className="text-xs font-medium text-[var(--c-ink-2)]">{inputLabel}</span>
            <Input
              value={inputValue ?? ""}
              onChange={(e) => onInputChange?.(e.target.value)}
              placeholder={inputPlaceholder}
              data-autofocus={true}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !busy) {
                  e.preventDefault();
                  onConfirm();
                }
              }}
            />
          </label>
        )}
        {error && (
          <p role="alert" className="text-xs leading-relaxed text-[var(--c-danger)]">
            {error}
          </p>
        )}
      </div>
    </Modal>
  );
}

type Resolver = (value: boolean | string | null) => void;

interface ActiveRequest {
  options: DialogOptions;
  kind: "confirm" | "alert" | "prompt";
  resolve: (value: boolean | string | null) => void;
}

interface DialogContextValue {
  confirm: (options: DialogOptions) => Promise<boolean>;
  alert: (options: Omit<DialogOptions, "cancelLabel">) => Promise<void>;
  prompt: (options: DialogOptions & { inputLabel: string }) => Promise<string | null>;
}

const DialogContext = createContext<DialogContextValue | null>(null);

/**
 * Hosts the shared dialog. Mount once near the app root (inside the toast
 * and theme providers). Requests are queued one at a time: a second
 * request waits until the first dialog closes.
 */
export function DialogProvider({ children }: { children: React.ReactNode }) {
  const [active, setActive] = useState<ActiveRequest | null>(null);
  const [isOpen, setIsOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [inputValue, setInputValue] = useState("");
  const queueRef = useRef<Array<ActiveRequest>>([]);
  const activeRef = useRef<ActiveRequest | null>(null);
  const closeTimerRef = useRef<number | null>(null);

  const showNext = useCallback(() => {
    const next = queueRef.current.shift();
    activeRef.current = next ?? null;
    setActive(next ?? null);
    if (!next) return;
    setInputValue(next.options.inputInitialValue ?? "");
    setError(null);
    setBusy(false);
    setIsOpen(true);
  }, []);

  const enqueue = useCallback(
    (kind: ActiveRequest["kind"], options: DialogOptions) =>
      new Promise<boolean | string | null>((resolve) => {
        const request: ActiveRequest = {
          kind,
          options,
          resolve: resolve as unknown as Resolver,
        };
        queueRef.current.push(request);
        if (activeRef.current === null) showNext();
      }),
    [showNext],
  );

  useEffect(() => {
    return () => {
      if (closeTimerRef.current !== null) {
        window.clearTimeout(closeTimerRef.current);
        closeTimerRef.current = null;
      }
    };
  }, []);

  const finish = useCallback(
    (value: boolean | string | null) => {
      const current = activeRef.current;
      if (!current) return;
      activeRef.current = null;
      if (closeTimerRef.current !== null) window.clearTimeout(closeTimerRef.current);
      setIsOpen(false);
      current.resolve(value);
      // Keep the dialog mounted for the Modal exit animation, then clear
      // it and show the next queued request.
      closeTimerRef.current = window.setTimeout(() => {
        closeTimerRef.current = null;
        setActive(null);
        showNext();
      }, MODAL_EXIT_MS + 20);
    },
    [showNext],
  );

  const handleCancel = useCallback(() => {
    const current = activeRef.current;
    if (busy || !current) return;
    current.options.onCancel?.();
    finish(current.kind === "prompt" ? null : false);
  }, [busy, finish]);

  const handleConfirm = useCallback(async () => {
    if (busy || !active) return;
    const { options, kind } = active;
    if (options.inputLabel) {
      const validationError = options.validateInput?.(inputValue) ?? null;
      if (validationError) {
        setError(validationError);
        return;
      }
    }
    setError(null);
    if (options.onConfirm) {
      setBusy(true);
      try {
        await options.onConfirm(inputValue);
      } catch (err) {
        setBusy(false);
        setError(err instanceof Error ? err.message : "Something went wrong. Please try again.");
        return;
      }
      setBusy(false);
    }
    finish(kind === "alert" ? true : kind === "prompt" ? inputValue : true);
  }, [active, busy, finish, inputValue]);

  const api = useRef<DialogContextValue | null>(null);
  if (api.current === null) {
    api.current = {
      confirm: async (options) => (await enqueue("confirm", options)) === true,
      alert: async (options) => {
        await enqueue("alert", { ...options, cancelLabel: undefined });
      },
      prompt: async (options) =>
        (await enqueue("prompt", options)) as string | null,
    };
  }

  return (
    <DialogContext.Provider value={api.current}>
      {children}
      {active && (
        <Dialog
          open={isOpen}
          title={active.options.title}
          description={active.options.description}
          confirmLabel={
            active.options.confirmLabel ??
            (active.kind === "alert" ? "OK" : active.kind === "prompt" ? "Save" : "Confirm")
          }
          cancelLabel={active.kind === "alert" ? undefined : active.options.cancelLabel ?? "Cancel"}
          destructive={active.options.destructive}
          busy={busy}
          error={error}
          inputLabel={active.options.inputLabel}
          inputPlaceholder={active.options.inputPlaceholder}
          inputValue={inputValue}
          onInputChange={(value) => {
            setInputValue(value);
            if (error) setError(null);
          }}
          onConfirm={() => void handleConfirm()}
          onClose={handleCancel}
        />
      )}
    </DialogContext.Provider>
  );
}

/** Access the shared dialog system (confirm / alert / prompt). */
export function useDialog(): DialogContextValue {
  const ctx = useContext(DialogContext);
  if (!ctx) throw new Error("useDialog must be used inside DialogProvider");
  return ctx;
}
