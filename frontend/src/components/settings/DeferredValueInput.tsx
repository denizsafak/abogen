import { useEffect, useId, useRef, useState } from "react";
import { Button, Input, RestoreDefaultButton, Textarea } from "../ui";

/**
 * Deferred text entry for settings: typing edits a local draft only.
 * When the draft differs from the saved value, Save/Cancel buttons appear;
 * Save validates and persists (and the shared store notifies), Cancel
 * restores the saved value. Nothing is notified or persisted per key
 * press. Enter saves a single-line field; Ctrl/Cmd+Enter saves a
 * multiline one.
 */
export function DeferredValueInput({
  label,
  savedValue,
  defaultValue,
  onRestoreDefault,
  onSave,
  validate,
  multiline = false,
  secret = false,
  inputType,
  placeholder,
  ariaLabel,
  rows = 3,
  className,
}: {
  /** Optional visible label rendered above the field. */
  label?: string;
  savedValue: string;
  /** When set (with onRestoreDefault), show restore-to-default next to the label while the saved value differs. */
  defaultValue?: string;
  onRestoreDefault?: () => void;
  /** Persist the draft. Return an error string, or resolve false, to keep it. */
  onSave: (text: string) => Promise<boolean | string | void> | boolean | string | void;
  /** Return a validation error for the draft, or null when acceptable. */
  validate?: (text: string) => string | null;
  multiline?: boolean;
  secret?: boolean;
  inputType?: string;
  placeholder?: string;
  ariaLabel?: string;
  rows?: number;
  className?: string;
}) {
  const [draft, setDraft] = useState(savedValue);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const lastSavedRef = useRef(savedValue);
  const errorId = useId();

  // Adopt external saved-value changes (another page changed the setting)
  // when the user is not mid-edit with different text. `lastSavedRef`
  // tracks what we last saw from the store so our own typing is never
  // clobbered by an unchanged prop.
  useEffect(() => {
    if (savedValue !== lastSavedRef.current) {
      lastSavedRef.current = savedValue;
      setDraft(savedValue);
      setError(null);
    }
  }, [savedValue]);

  const dirty = draft !== savedValue;
  const liveError = dirty && validate ? validate(draft) : null;

  const handleSave = async () => {
    const problem = validate?.(draft) ?? null;
    if (problem) {
      setError(problem);
      return;
    }
    setSaving(true);
    try {
      const result = await onSave(draft);
      if (typeof result === "string") {
        setError(result);
        return;
      }
      if (result === false) {
        setError("The value was not saved.");
        return;
      }
      lastSavedRef.current = draft;
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The value was not saved.");
    } finally {
      setSaving(false);
    }
  };

  const handleCancel = () => {
    setDraft(savedValue);
    lastSavedRef.current = savedValue;
    setError(null);
  };

  const handleChange = (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => {
    setDraft(e.target.value);
    if (error) setError(null);
  };
  const accessibleName = ariaLabel ?? label;
  const shownError = error ?? liveError;
  const describedBy = shownError ? errorId : undefined;

  const restoreConfigured =
    onRestoreDefault !== undefined && defaultValue !== undefined;

  return (
    <div className="space-y-1.5">
      {label && (
        <span className="flex items-center gap-1.5 text-xs font-medium text-[var(--c-ink-2)]">
          {label}
          {restoreConfigured && (
            <RestoreDefaultButton
              title={ariaLabel ?? label}
              visible={savedValue !== defaultValue}
              onRestore={() => {
                handleCancel();
                onRestoreDefault();
              }}
            />
          )}
        </span>
      )}
      {multiline ? (
        <Textarea
          value={draft}
          onChange={handleChange}
          placeholder={placeholder}
          aria-label={accessibleName}
          aria-invalid={shownError ? true : undefined}
          aria-describedby={describedBy}
          aria-busy={saving || undefined}
          className={className}
          rows={rows}
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
              e.preventDefault();
              void handleSave();
            }
          }}
        />
      ) : (
        <Input
          value={draft}
          onChange={handleChange}
          placeholder={placeholder}
          aria-label={accessibleName}
          aria-invalid={shownError ? true : undefined}
          aria-describedby={describedBy}
          aria-busy={saving || undefined}
          className={className}
          type={inputType ?? (secret ? "password" : "text")}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              void handleSave();
            }
          }}
        />
      )}
      {(dirty || error) && (
        <div className="flex flex-wrap items-center gap-2">
          {shownError ? (
            <span
              id={errorId}
              role="alert"
              className="min-w-0 flex-1 text-xs text-[var(--c-danger)]"
            >
              {shownError}
            </span>
          ) : null}
          <span className="ml-auto flex items-center gap-1.5">
            <Button
              size="sm"
              variant="ghost"
              disabled={saving}
              className="min-h-11 sm:min-h-0"
              onClick={handleCancel}
            >
              Cancel
            </Button>
            <Button
              size="sm"
              variant="accent"
              disabled={saving}
              className="min-h-11 sm:min-h-0"
              onClick={() => void handleSave()}
            >
              {saving ? "Saving..." : "Save"}
            </Button>
          </span>
        </div>
      )}
    </div>
  );
}
