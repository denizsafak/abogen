import { useEffect, useRef, useState } from "react";
import { Slider } from "../ui";

/**
 * Slider whose value previews locally while adjusting and commits once
 * when the adjustment ends (pointer release, key release, blur). Mouse
 * wheel steps have no drag, so they commit immediately. This is the
 * shared behaviour for every persisted slider: intermediate positions
 * never hit the server and never notify - only the final value does.
 */
export function CommitSlider({
  min,
  max,
  step,
  value,
  onCommit,
  onPreview,
  ariaLabel,
  disabled,
  className,
}: {
  min: number;
  max: number;
  step: number;
  /** Persisted (saved) value. */
  value: number;
  onCommit: (value: number) => void;
  /** Reports the transient preview value (null once committed). */
  onPreview?: (value: number | null) => void;
  ariaLabel?: string;
  disabled?: boolean;
  className?: string;
}) {
  const [preview, setPreview] = useState<number | null>(null);
  const adjustingRef = useRef(false);
  const displayValue = preview ?? value;

  // Once the persisted value catches up with the preview, drop the
  // preview so external changes show through again.
  useEffect(() => {
    if (preview !== null && preview === value) {
      setPreview(null);
      onPreview?.(null);
    }
  }, [preview, value, onPreview]);

  const commitFromEventTarget = (target: HTMLInputElement) => {
    adjustingRef.current = false;
    const next = Number(target.value);
    setPreview(null);
    onPreview?.(null);
    if (next !== value) onCommit(next);
  };

  return (
    <Slider
      min={min}
      max={max}
      step={step}
      value={displayValue}
      disabled={disabled}
      aria-label={ariaLabel}
      className={className}
      onInput={(e) => {
        const next = Number(e.currentTarget.value);
        setPreview(next);
        onPreview?.(next);
      }}
      onChange={(e) => {
        // React maps onChange to the input event, so it fires on every
        // drag tick. While a pointer/keyboard adjustment is in progress
        // those ticks only preview; a wheel step (no adjustment active)
        // commits right away.
        if (!adjustingRef.current) commitFromEventTarget(e.currentTarget);
      }}
      onPointerDown={() => {
        adjustingRef.current = true;
      }}
      onPointerUp={(e) => commitFromEventTarget(e.currentTarget)}
      onKeyDown={() => {
        adjustingRef.current = true;
      }}
      onKeyUp={(e) => commitFromEventTarget(e.currentTarget)}
      onBlur={(e) => {
        if (adjustingRef.current) commitFromEventTarget(e.currentTarget);
      }}
    />
  );
}
