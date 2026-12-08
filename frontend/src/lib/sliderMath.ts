/**
 * Pure slider value math shared by the `<Slider>` component and its tests.
 * Kept free of React/DOM imports so it can run under `node --test`.
 */

/** Clamp `value` into [min, max] and snap it to the nearest step from min. */
export function clampToStep(value: number, min: number, max: number, step: number): number {
  const clamped = Math.max(min, Math.min(max, value));
  if (!Number.isFinite(step) || step <= 0) return clamped;
  const snapped = min + Math.round((clamped - min) / step) * step;
  // Round away binary float noise (for example 0.30000000000000004).
  const decimals = Math.min(10, Math.max(0, (String(step).split(".")[1] ?? "").length));
  return Number(Math.max(min, Math.min(max, snapped)).toFixed(decimals));
}

/**
 * Next slider value for a single wheel step: scrolling up increases the
 * value, scrolling down decreases it, always respecting min/max/step.
 */
export function sliderValueForWheelDelta(
  current: number,
  deltaY: number,
  min: number,
  max: number,
  step: number,
): number {
  if (deltaY === 0) return clampToStep(current, min, max, step);
  const direction = deltaY < 0 ? 1 : -1;
  return clampToStep(current + direction * step, min, max, step);
}
