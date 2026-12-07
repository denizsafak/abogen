import React, {
  createContext,
  useContext,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  computeConcentricRadius,
  CORNER_RADIUS,
  getContinuousRectPath,
  type CornerRadii,
} from "./squircleMath";

export {
  computeConcentricRadius,
  CONTINUOUS_RUNUP,
  CORNER_RADIUS,
  getContinuousRectPath,
  getSquirclePath,
  getSuperellipsePath,
  SQUIRCLE_EXTENSION_RATIO,
  type CornerRadii,
} from "./squircleMath";

export type SquircleShadow = "none" | "sm" | "md" | "lg" | "xl" | "2xl";

const DROP_SHADOW_MAP: Record<Exclude<SquircleShadow, "none">, string> = {
  sm: "drop-shadow(0 1px 2px rgba(0, 0, 0, 0.24))",
  md: "drop-shadow(0 4px 10px rgba(0, 0, 0, 0.28))",
  lg: "drop-shadow(0 10px 18px rgba(0, 0, 0, 0.34))",
  xl: "drop-shadow(0 16px 28px rgba(0, 0, 0, 0.42))",
  "2xl": "drop-shadow(0 24px 44px rgba(0, 0, 0, 0.54))",
};

export interface SquircleContextValue {
  radius: number;
  borderWidth: number;
}

const SquircleContext = createContext<SquircleContextValue | null>(null);

/**
 * Compute an inner continuous corner radius concentric to the nearest ancestor `<Squircle>`.
 */
export function useConcentricRadius(
  paddingPx = 0,
  fallbackRadius = 12,
): number {
  const parent = useContext(SquircleContext);
  if (!parent) return fallbackRadius;
  return computeConcentricRadius(parent.radius, paddingPx, parent.borderWidth);
}

export interface SquircleProps extends React.HTMLAttributes<HTMLDivElement> {
  /** Uniform outer corner radius in pixels. If omitted, derives concentrically from parent. */
  radius?: number;
  /** Optional uniform or per-corner radii; overrides `radius` when provided. */
  radii?: CornerRadii;
  /** Padding inside parent container used when deriving concentric radius. */
  concentricPadding?: number;
  /** Corner smoothing factor (retained for API compatibility; uses continuous curvature). */
  smoothing?: number;
  /** Border width drawn via inset SVG stroke overlay (default 1px). */
  borderWidth?: number;
  /** Border stroke color (CSS color or variable). */
  borderColor?: string;
  /** Non-clipped elevation drop-shadow applied on an outer wrapper. */
  shadow?: SquircleShadow;
  /** Extra classes applied to the outer non-clipped shadow wrapper when `shadow !== "none"`. */
  wrapperClassName?: string;
  /** Extra inline styles applied to the outer non-clipped shadow wrapper. */
  wrapperStyle?: React.CSSProperties;
  /** Semantic HTML tag rendered for the clipped container. */
  as?: "div" | "article" | "section" | "aside";
  /** Ref to the clipped inner container (useful for scroll padding compensation). */
  innerRef?: React.Ref<HTMLDivElement>;
}

function getNumericRadiusForContext(radii: CornerRadii): number {
  if (typeof radii === "number") return radii;
  return Math.max(
    radii.topLeft ?? 0,
    radii.topRight ?? 0,
    radii.bottomRight ?? 0,
    radii.bottomLeft ?? 0,
  );
}

function getFallbackCssBorderRadius(radii: CornerRadii): string {
  if (typeof radii === "number") return `${radii}px`;
  return `${radii.topLeft ?? 0}px ${radii.topRight ?? 0}px ${radii.bottomRight ?? 0}px ${radii.bottomLeft ?? 0}px`;
}

/**
 * Container rendering smooth continuous corners via CSS `clip-path`, with an
 * inset SVG stroke overlay for crisp borders, an optional non-clipped
 * `filter: drop-shadow(...)` outer wrapper, and concentric radius context for
 * nested children.
 */
export function Squircle({
  radius,
  radii,
  concentricPadding = 0,
  borderWidth = 1,
  borderColor = "var(--c-border)",
  shadow = "none",
  wrapperClassName,
  wrapperStyle,
  as: Tag = "div",
  className,
  style,
  children,
  innerRef,
  ...props
}: SquircleProps) {
  const parent = useContext(SquircleContext);
  const ref = useRef<HTMLDivElement | null>(null);
  const [size, setSize] = useState<{ w: number; h: number }>({ w: 0, h: 0 });

  const resolvedRadii: CornerRadii = useMemo(() => {
    if (radii !== undefined) return radii;
    if (radius !== undefined) return radius;
    if (parent) {
      return computeConcentricRadius(parent.radius, concentricPadding, parent.borderWidth);
    }
    return CORNER_RADIUS.lg;
  }, [radii, radius, parent, concentricPadding]);

  const numericRadius = useMemo(
    () => getNumericRadiusForContext(resolvedRadii),
    [resolvedRadii],
  );

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    let rafId = 0;

    // Measure untransformed CSS layout dimensions (`offsetWidth`/`offsetHeight` or
    // ResizeObserver `borderBoxSize`) so CSS scale() enter/exit animations never
    // freeze `clip-path` at a shrunken bounding rect.
    const measureFromLayout = () => {
      const w = Math.round(el.offsetWidth * 10) / 10;
      const h = Math.round(el.offsetHeight * 10) / 10;
      if (w > 0 && h > 0) {
        setSize((prev) => (prev.w === w && prev.h === h ? prev : { w, h }));
      }
    };

    measureFromLayout();
    if (typeof ResizeObserver === "undefined") return;

    const ro = new ResizeObserver((entries) => {
      if (rafId) cancelAnimationFrame(rafId);
      const entry = entries[0];
      rafId = requestAnimationFrame(() => {
        const box = entry?.borderBoxSize?.[0];
        const rawW = box ? box.inlineSize : el.offsetWidth;
        const rawH = box ? box.blockSize : el.offsetHeight;
        const w = Math.round(rawW * 10) / 10;
        const h = Math.round(rawH * 10) / 10;
        if (w > 0 && h > 0) {
          setSize((prev) => (prev.w === w && prev.h === h ? prev : { w, h }));
        }
      });
    });
    ro.observe(el);
    return () => {
      if (rafId) cancelAnimationFrame(rafId);
      ro.disconnect();
    };
  }, []);

  const clipPathStr = useMemo(() => {
    if (size.w <= 0 || size.h <= 0) return undefined;
    return getContinuousRectPath(size.w, size.h, resolvedRadii, 0);
  }, [size.w, size.h, resolvedRadii]);

  const strokePathStr = useMemo(() => {
    if (size.w <= 0 || size.h <= 0 || borderWidth <= 0) return "";
    return getContinuousRectPath(size.w, size.h, resolvedRadii, borderWidth / 2);
  }, [size.w, size.h, resolvedRadii, borderWidth]);

  const ctxValue = useMemo<SquircleContextValue>(
    () => ({ radius: numericRadius, borderWidth }),
    [numericRadius, borderWidth],
  );

  const hasExplicitPosition =
    Boolean(style?.position) || /\b(relative|absolute|fixed|sticky)\b/.test(className || "");
  const isScrollable = /\boverflow-(?:[xy]-)?(?:auto|scroll)\b/.test(className || "");
  const needsOuterWrapper = shadow !== "none" || isScrollable;
  const wrapperHasPosition =
    Boolean(wrapperStyle?.position) ||
    /\b(relative|absolute|fixed|sticky)\b/.test(wrapperClassName || "");

  const strokeOverlay =
    borderWidth > 0 && strokePathStr ? (
      <svg
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 z-10 h-full w-full overflow-visible"
      >
        <path
          d={strokePathStr}
          fill="none"
          stroke={borderColor}
          strokeWidth={borderWidth}
        />
      </svg>
    ) : null;

  const inner = (
    <Tag
      ref={(node: HTMLDivElement | null) => {
        ref.current = node;
        if (typeof innerRef === "function") innerRef(node);
        else if (innerRef) {
          (innerRef as React.MutableRefObject<HTMLDivElement | null>).current = node;
        }
      }}
      className={className}
      style={{
        ...style,
        ...(hasExplicitPosition ? {} : { position: "relative" }),
        clipPath: clipPathStr ? `path('${clipPathStr}')` : undefined,
        borderRadius: clipPathStr ? 0 : getFallbackCssBorderRadius(resolvedRadii),
      }}
      {...props}
    >
      {children}
      {!needsOuterWrapper && strokeOverlay}
    </Tag>
  );

  const wrapped = needsOuterWrapper ? (
    <div
      className={wrapperClassName}
      style={{
        ...(wrapperHasPosition ? {} : { position: "relative" }),
        ...(shadow !== "none" ? { filter: DROP_SHADOW_MAP[shadow] } : {}),
        ...wrapperStyle,
      }}
    >
      {inner}
      {strokeOverlay}
    </div>
  ) : (
    inner
  );

  return <SquircleContext.Provider value={ctxValue}>{wrapped}</SquircleContext.Provider>;
}
