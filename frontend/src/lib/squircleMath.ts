/**
 * Pure Apple-style continuous rounded corner (kCACornerCurveContinuous) geometry
 * and concentric nesting math.
 *
 * Uses Apple's 3-cubic Bezier corner run-up starting at `1.528665 * r` from each
 * corner vertex so curvature eases smoothly from 0 on straight edges instead of
 * jumping abruptly to `1/r`. Falls back to circular arcs when neighboring corners
 * exceed the available edge run-up budget (e.g., pills or small circular badges).
 */

export const CONTINUOUS_RUNUP = 1.528665;
export const SQUIRCLE_EXTENSION_RATIO = CONTINUOUS_RUNUP;

export const CORNER_RADIUS = {
  xs: 6,
  sm: 8,
  md: 12,
  lg: 16,
  xl: 18,
  "2xl": 20,
} as const;

export type CornerRadii =
  | number
  | {
      topLeft?: number;
      topRight?: number;
      bottomRight?: number;
      bottomLeft?: number;
    };

export interface NormalizedCornerRadii {
  topLeft: number;
  topRight: number;
  bottomRight: number;
  bottomLeft: number;
}

const fmt = (n: number) => n.toFixed(2);

export function resolveCornerRadii(
  radii: CornerRadii,
  width: number,
  height: number,
  inset = 0,
): NormalizedCornerRadii {
  const maxHalf = Math.max(0, Math.min(width, height) / 2);
  const raw =
    typeof radii === "number"
      ? { topLeft: radii, topRight: radii, bottomRight: radii, bottomLeft: radii }
      : {
          topLeft: radii.topLeft ?? 0,
          topRight: radii.topRight ?? 0,
          bottomRight: radii.bottomRight ?? 0,
          bottomLeft: radii.bottomLeft ?? 0,
        };

  const clampSingle = (r: number) =>
    r <= 0 ? 0 : Math.max(0, Math.min(maxHalf, r - inset));

  let tl = clampSingle(raw.topLeft);
  let tr = clampSingle(raw.topRight);
  let br = clampSingle(raw.bottomRight);
  let bl = clampSingle(raw.bottomLeft);

  // Scale down proportionally if adjacent circular radii exceed their shared edge.
  let scale = 1;
  if (tl + tr > width && tl + tr > 0) scale = Math.min(scale, width / (tl + tr));
  if (tr + br > height && tr + br > 0) scale = Math.min(scale, height / (tr + br));
  if (br + bl > width && br + bl > 0) scale = Math.min(scale, width / (br + bl));
  if (bl + tl > height && bl + tl > 0) scale = Math.min(scale, height / (bl + tl));

  if (scale < 1) {
    tl *= scale;
    tr *= scale;
    br *= scale;
    bl *= scale;
  }

  return { topLeft: tl, topRight: tr, bottomRight: br, bottomLeft: bl };
}

interface Vec2 {
  x: number;
  y: number;
}

function cornerPoint(v: Vec2, d1: Vec2, d2: Vec2, r: number, a: number, b: number): string {
  const x = v.x + a * r * d1.x + b * r * d2.x;
  const y = v.y + a * r * d1.y + b * r * d2.y;
  return `${fmt(x)} ${fmt(y)}`;
}

function buildCornerSegments(
  v: Vec2,
  d1: Vec2,
  d2: Vec2,
  r: number,
  adjR1: number,
  adjR2: number,
  edgeLen1: number,
  edgeLen2: number,
): { start: Vec2; commands: string[] } {
  if (r <= 0.5) {
    return {
      start: v,
      commands: [],
    };
  }

  const canContinuous =
    CONTINUOUS_RUNUP * (r + adjR1) <= edgeLen1 + 1e-6 &&
    CONTINUOUS_RUNUP * (r + adjR2) <= edgeLen2 + 1e-6;

  if (canContinuous) {
    const start: Vec2 = {
      x: v.x + CONTINUOUS_RUNUP * r * d1.x,
      y: v.y + CONTINUOUS_RUNUP * r * d1.y,
    };
    const commands = [
      `C ${cornerPoint(v, d1, d2, r, 1.08849, 0)} ${cornerPoint(v, d1, d2, r, 0.868407, 0)} ${cornerPoint(v, d1, d2, r, 0.631494, 0.074911)}`,
      `C ${cornerPoint(v, d1, d2, r, 0.372824, 0.16906)} ${cornerPoint(v, d1, d2, r, 0.16906, 0.372824)} ${cornerPoint(v, d1, d2, r, 0.074911, 0.631494)}`,
      `C ${cornerPoint(v, d1, d2, r, 0, 0.868407)} ${cornerPoint(v, d1, d2, r, 0, 1.08849)} ${cornerPoint(v, d1, d2, r, 0, CONTINUOUS_RUNUP)}`,
    ];
    return { start, commands };
  }

  // Standard circular arc fallback for pills / tight containers so corners never overlap.
  const start: Vec2 = {
    x: v.x + r * d1.x,
    y: v.y + r * d1.y,
  };
  const end = cornerPoint(v, d1, d2, r, 0, 1);
  return {
    start,
    commands: [`A ${fmt(r)} ${fmt(r)} 0 0 1 ${end}`],
  };
}

/**
 * Compute an SVG path for a rectangle with Apple continuous rounded corners
 * (`kCACornerCurveContinuous`), supporting both uniform and per-corner radii.
 */
export function getContinuousRectPath(
  width: number,
  height: number,
  radii: CornerRadii,
  inset = 0,
): string {
  const w = Math.max(0, width - inset * 2);
  const h = Math.max(0, height - inset * 2);
  if (w <= 0 || h <= 0) return "";

  const ox = inset;
  const oy = inset;
  const { topLeft: tl, topRight: tr, bottomRight: br, bottomLeft: bl } =
    resolveCornerRadii(radii, w, h, inset);

  if (tl <= 0.5 && tr <= 0.5 && br <= 0.5 && bl <= 0.5) {
    return `M ${fmt(ox)} ${fmt(oy)} H ${fmt(ox + w)} V ${fmt(oy + h)} H ${fmt(ox)} Z`;
  }

  const trSeg = buildCornerSegments(
    { x: ox + w, y: oy },
    { x: -1, y: 0 },
    { x: 0, y: 1 },
    tr,
    tl,
    br,
    w,
    h,
  );
  const brSeg = buildCornerSegments(
    { x: ox + w, y: oy + h },
    { x: 0, y: -1 },
    { x: -1, y: 0 },
    br,
    tr,
    bl,
    h,
    w,
  );
  const blSeg = buildCornerSegments(
    { x: ox, y: oy + h },
    { x: 1, y: 0 },
    { x: 0, y: -1 },
    bl,
    br,
    tl,
    w,
    h,
  );
  const tlSeg = buildCornerSegments(
    { x: ox, y: oy },
    { x: 0, y: 1 },
    { x: 1, y: 0 },
    tl,
    bl,
    tr,
    h,
    w,
  );

  // Start after top-left corner along top edge, trace clockwise.
  const tlExitOffset =
    tl <= 0.5
      ? 0
      : CONTINUOUS_RUNUP * (tl + bl) <= h + 1e-6 &&
          CONTINUOUS_RUNUP * (tl + tr) <= w + 1e-6
        ? CONTINUOUS_RUNUP * tl
        : tl;

  return [
    `M ${fmt(ox + tlExitOffset)} ${fmt(oy)}`,
    `L ${fmt(trSeg.start.x)} ${fmt(trSeg.start.y)}`,
    ...trSeg.commands,
    `L ${fmt(brSeg.start.x)} ${fmt(brSeg.start.y)}`,
    ...brSeg.commands,
    `L ${fmt(blSeg.start.x)} ${fmt(blSeg.start.y)}`,
    ...blSeg.commands,
    `L ${fmt(tlSeg.start.x)} ${fmt(tlSeg.start.y)}`,
    ...tlSeg.commands,
    "Z",
  ].join(" ");
}

/**
 * Backwards-compatible helper delegating to Apple `kCACornerCurveContinuous`.
 */
export function getSquirclePath(
  width: number,
  height: number,
  radius: number,
  _smoothing = 0.6,
  inset = 0,
): string {
  return getContinuousRectPath(width, height, radius, inset);
}

/**
 * Superellipse (Lame curve) path generator: |x/a|^n + |y/b|^n = 1.
 */
export function getSuperellipsePath(
  width: number,
  height: number,
  exponent = 4.5,
  steps = 64,
): string {
  const a = width / 2;
  const b = height / 2;
  if (a <= 0 || b <= 0) return "";
  const pts: string[] = [];
  for (let i = 0; i < steps; i += 1) {
    const theta = (i / steps) * Math.PI * 2;
    const cos = Math.cos(theta);
    const sin = Math.sin(theta);
    const x = a + Math.sign(cos) * a * Math.pow(Math.abs(cos), 2 / exponent);
    const y = b + Math.sign(sin) * b * Math.pow(Math.abs(sin), 2 / exponent);
    pts.push(`${i === 0 ? "M" : "L"} ${x.toFixed(2)} ${y.toFixed(2)}`);
  }
  return `${pts.join(" ")} Z`;
}

/**
 * Concentric radius math: r_inner = max(0, r_outer - (padding + borderWidth)).
 */
export function computeConcentricRadius(
  outerRadius: number,
  paddingPx = 0,
  borderWidthPx = 0,
): number {
  return Math.max(0, outerRadius - Math.max(0, paddingPx) - Math.max(0, borderWidthPx));
}
