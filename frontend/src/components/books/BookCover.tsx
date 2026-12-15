import { useEffect, useState } from "react";
import { cn } from "../ui";

const COVER_PALETTES = [
  "from-stone-700 via-stone-800 to-neutral-900 text-stone-100",
  "from-[var(--c-accent)] via-stone-800 to-stone-950 text-stone-100",
  "from-slate-700 via-slate-800 to-zinc-950 text-slate-100",
  "from-[var(--c-local)] via-slate-900 to-zinc-950 text-stone-100",
  "from-[var(--c-danger)] via-stone-900 to-neutral-950 text-stone-100",
  "from-[var(--c-api)] via-slate-900 to-zinc-950 text-stone-100",
];

function hashTitle(value: string): number {
  let h = 0;
  for (let i = 0; i < value.length; i += 1) {
    h = (h * 31 + value.charCodeAt(i)) >>> 0;
  }
  return h;
}

function getInitials(title: string): string {
  const words = title
    .replace(/\.[^.]+$/, "")
    .trim()
    .split(/[\s_-]+/)
    .filter(Boolean);
  if (words.length === 0) return "AB";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return `${words[0][0] ?? ""}${words[1][0] ?? ""}`.toUpperCase();
}

export interface BookCoverProps {
  title: string;
  author?: string;
  coverUrl?: string | null;
  size?: "xs" | "sm" | "md" | "lg";
  className?: string;
  /**
   * True when the cover sits next to a visible title (or inside a link that
   * already has its own accessible name). The image and the typographic
   * fallback are then hidden from assistive technology so the book is not
   * announced twice.
   */
  decorative?: boolean;
}

const SIZE_CLASSES: Record<NonNullable<BookCoverProps["size"]>, string> = {
  xs: "h-10 w-8 text-[10px]",
  sm: "h-12 w-9 text-xs",
  md: "h-28 w-20 text-base",
  lg: "h-40 w-28 text-xl",
};

/**
 * Cover radius per size, from the shared scale's own levels. Covers sit
 * inset by a full card padding (16px) or more, comparable to the parent
 * radius, so they take their size level instead of a concentric radius
 * (see the nesting rules in docs/design-system.md).
 */
const SIZE_RADIUS_CLASSES: Record<NonNullable<BookCoverProps["size"]>, string> = {
  xs: "rounded-xs",
  sm: "rounded-xs",
  md: "rounded-md",
  lg: "rounded-lg",
};

/**
 * Renders extracted EPUB/custom cover art with a clean deterministic
 * typographic fallback when no cover image is available. Image covers
 * clip through `overflow-hidden` so artwork never pokes past the corners.
 */
export function BookCover({
  title,
  author,
  coverUrl,
  size = "md",
  className,
  decorative = false,
}: BookCoverProps) {
  const [imgFailed, setImgFailed] = useState(false);

  useEffect(() => {
    setImgFailed(false);
  }, [coverUrl]);

  const showImage = Boolean(coverUrl) && !imgFailed;
  const palette = COVER_PALETTES[hashTitle(title || "Book") % COVER_PALETTES.length];
  const initials = getInitials(title || "Book");

  if (showImage && coverUrl) {
    return (
      <div
        className={cn(
          "relative shrink-0 overflow-hidden border border-[var(--c-border-strong)] bg-[var(--c-elevated)]",
          SIZE_RADIUS_CLASSES[size],
          SIZE_CLASSES[size],
          className
        )}
      >
        {decorative ? (
          <img
            src={coverUrl}
            alt=""
            aria-hidden="true"
            onError={() => setImgFailed(true)}
            className="h-full w-full object-cover"
            loading="lazy"
          />
        ) : (
          <img
            src={coverUrl}
            alt={title}
            onError={() => setImgFailed(true)}
            className="h-full w-full object-cover"
            loading="lazy"
          />
        )}
      </div>
    );
  }

  return (
    <div
      className={cn(
        "relative flex shrink-0 flex-col justify-between overflow-hidden border border-[var(--c-border-strong)] bg-gradient-to-br p-2 select-none",
        SIZE_RADIUS_CLASSES[size],
        palette,
        SIZE_CLASSES[size],
        className
      )}
      role={decorative ? undefined : "img"}
      aria-label={decorative ? undefined : title}
      aria-hidden={decorative ? "true" : undefined}
    >
      {/* Subtle spine accent */}
      <div className="pointer-events-none absolute inset-y-0 left-0 w-1 bg-white/15" aria-hidden="true" />
      <div className="pl-1 font-semibold tracking-tight leading-none opacity-90" aria-hidden="true">
        {initials}
      </div>
      {(size === "md" || size === "lg") && (
        <div className="pl-1 space-y-0.5" aria-hidden="true">
          <div className="line-clamp-2 text-[10px] font-medium leading-tight opacity-90">
            {title}
          </div>
          {author && (
            <div className="truncate text-[9px] opacity-65">{author}</div>
          )}
        </div>
      )}
    </div>
  );
}
