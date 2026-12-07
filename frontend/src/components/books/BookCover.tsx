import { useEffect, useState } from "react";
import { Squircle, useConcentricRadius } from "../../lib/squircle";
import { cn } from "../ui";

const COVER_PALETTES = [
  "from-stone-700 via-stone-800 to-neutral-900 text-stone-100",
  "from-amber-800 via-stone-800 to-stone-950 text-amber-50",
  "from-slate-700 via-slate-800 to-zinc-950 text-slate-100",
  "from-emerald-800 via-teal-900 to-zinc-950 text-emerald-50",
  "from-rose-900 via-stone-900 to-neutral-950 text-rose-50",
  "from-indigo-900 via-slate-900 to-zinc-950 text-indigo-50",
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
}

const SIZE_CLASSES: Record<NonNullable<BookCoverProps["size"]>, string> = {
  xs: "h-10 w-8 text-[10px]",
  sm: "h-12 w-9 text-xs",
  md: "h-28 w-20 text-base",
  lg: "h-40 w-28 text-xl",
};

const BASE_COVER_RADIUS: Record<NonNullable<BookCoverProps["size"]>, number> = {
  xs: 6,
  sm: 8,
  md: 11,
  lg: 14,
};

/**
 * Renders extracted EPUB/custom cover art with a clean deterministic
 * typographic fallback when no cover image is available.
 */
export function BookCover({
  title,
  author,
  coverUrl,
  size = "md",
  className,
}: BookCoverProps) {
  const [imgFailed, setImgFailed] = useState(false);

  useEffect(() => {
    setImgFailed(false);
  }, [coverUrl]);

  const showImage = Boolean(coverUrl) && !imgFailed;
  const palette = COVER_PALETTES[hashTitle(title || "Book") % COVER_PALETTES.length];
  const initials = getInitials(title || "Book");
  // Concentrically nest inside parent Squircle cards when present
  const radius = useConcentricRadius(size === "sm" ? 14 : 16, BASE_COVER_RADIUS[size]);

  if (showImage && coverUrl) {
    return (
      <Squircle
        radius={radius}
        borderWidth={1}
        borderColor="var(--c-border-strong)"
        className={cn(
          "relative shrink-0 bg-[var(--c-elevated)] shadow-sm",
          SIZE_CLASSES[size],
          className
        )}
      >
        <img
          src={coverUrl}
          alt={title}
          onError={() => setImgFailed(true)}
          className="h-full w-full object-cover"
          loading="lazy"
        />
      </Squircle>
    );
  }

  return (
    <Squircle
      radius={radius}
      borderWidth={1}
      borderColor="rgba(255, 255, 255, 0.1)"
      className={cn(
        "relative flex shrink-0 flex-col justify-between bg-gradient-to-br p-2 shadow-sm select-none",
        palette,
        SIZE_CLASSES[size],
        className
      )}
      aria-label={title}
    >
      {/* Subtle spine accent */}
      <div className="pointer-events-none absolute inset-y-0 left-0 w-1 bg-white/15" />
      <div className="pl-1 font-semibold tracking-tight leading-none opacity-90">
        {initials}
      </div>
      {(size === "md" || size === "lg") && (
        <div className="pl-1 space-y-0.5">
          <div className="line-clamp-2 text-[10px] font-medium leading-tight opacity-90">
            {title}
          </div>
          {author && (
            <div className="truncate text-[9px] opacity-65">{author}</div>
          )}
        </div>
      )}
    </Squircle>
  );
}
