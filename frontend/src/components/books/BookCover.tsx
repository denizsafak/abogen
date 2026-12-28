import { useEffect, useState } from "react";
import {
  resolveBookTheme,
  type BookCoverPattern,
  type BookThemeId,
} from "../../lib/bookTheme";
import { cn } from "../ui";

function getCoverFormatLabel(
  extension?: string | null,
  kind?: string | null,
): string {
  const cleanExt = (extension || "").trim().replace(/^\./, "").toUpperCase();
  if (cleanExt) return cleanExt;
  const cleanKind = (kind || "").trim().toLowerCase();
  if (cleanKind === "audiobook" || cleanKind === "folder_audiobook") return "AUDIO";
  return "";
}

function buildGradientBackground(
  pattern: BookCoverPattern,
  variant: number,
): string {
  const x = variant % 2 === 0 ? "18%" : "82%";
  const invX = variant % 2 === 0 ? "86%" : "14%";
  const y = variant >= 2 ? "22%" : "30%";
  const invY = variant >= 2 ? "84%" : "76%";

  switch (pattern) {
    case "aurora":
      return `radial-gradient(circle at ${x} ${y}, var(--bt-grad-b) 0%, transparent 62%), radial-gradient(circle at ${invX} ${invY}, var(--bt-grad-a) 0%, transparent 58%), linear-gradient(155deg, var(--bt-grad-c) 0%, var(--bt-grad-a) 100%)`;
    case "halo":
      return `radial-gradient(ellipse 92% 68% at 50% ${y}, var(--bt-grad-a) 0%, var(--bt-grad-b) 44%, var(--bt-grad-c) 100%)`;
    case "dusk":
      return `radial-gradient(circle at ${invX} 16%, var(--bt-grad-a) 0%, transparent 54%), linear-gradient(180deg, var(--bt-grad-b) 0%, var(--bt-grad-c) 92%)`;
    case "bloom":
      return `radial-gradient(circle at ${x} ${invY}, var(--bt-grad-b) 0%, transparent 60%), radial-gradient(circle at ${invX} 24%, var(--bt-grad-b) 0%, transparent 52%), linear-gradient(145deg, var(--bt-grad-a) 0%, var(--bt-grad-c) 100%)`;
    case "mist":
      return `radial-gradient(ellipse 110% 75% at ${x} 85%, var(--bt-grad-a) 0%, transparent 64%), linear-gradient(165deg, var(--bt-grad-c) 0%, var(--bt-grad-b) 55%, var(--bt-grad-a) 100%)`;
    case "prism":
      return `linear-gradient(130deg, var(--bt-grad-a) 0%, var(--bt-grad-b) 52%, var(--bt-grad-c) 100%)`;
  }
}

function CoverMinimalAccent({
  pattern,
  variant,
}: {
  pattern: BookCoverPattern;
  variant: number;
}) {
  const flipX = variant % 2 === 1;
  const transform = flipX ? "translate(200 0) scale(-1 1)" : undefined;

  return (
    <svg
      viewBox="0 0 200 300"
      preserveAspectRatio="xMidYMid slice"
      className="pointer-events-none absolute inset-0 h-full w-full"
      aria-hidden="true"
    >
      <g transform={transform}>
        {pattern === "halo" && (
          <circle
            cx="100"
            cy="118"
            r="64"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.25"
            opacity="0.22"
          />
        )}
        {pattern === "aurora" && (
          <path
            d="M-20 220 C 50 155, 130 245, 220 135"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
            opacity="0.2"
          />
        )}
        {pattern === "dusk" && (
          <line
            x1="28"
            y1="205"
            x2="172"
            y2="205"
            stroke="currentColor"
            strokeWidth="1.25"
            opacity="0.22"
          />
        )}
        {pattern === "bloom" && (
          <circle cx="148" cy="198" r="78" fill="currentColor" opacity="0.07" />
        )}
        {pattern === "mist" && (
          <path
            d="M-10 138 Q 100 96, 210 148 L210 300 L-10 300 Z"
            fill="currentColor"
            opacity="0.06"
          />
        )}
        {pattern === "prism" && (
          <polygon
            points="0,248 200,118 200,300 0,300"
            fill="currentColor"
            opacity="0.08"
          />
        )}
      </g>
    </svg>
  );
}

export interface BookCoverProps {
  title: string;
  author?: string;
  coverUrl?: string | null;
  extension?: string | null;
  kind?: string | null;
  themeId?: BookThemeId;
  size?: "xs" | "sm" | "list" | "md" | "lg" | "fill";
  className?: string;
  /**
   * True when the cover sits next to a visible title (or inside a link that
   * already has its own accessible name). The artwork is then hidden from
   * assistive technology so the book is not announced twice.
   */
  decorative?: boolean;
}

const SIZE_CLASSES: Record<NonNullable<BookCoverProps["size"]>, string> = {
  xs: "h-10 w-8",
  sm: "h-14 w-10",
  list: "h-16 w-11",
  md: "h-32 w-22",
  lg: "h-40 w-28",
  fill: "w-full aspect-[2/3]",
};

const SIZE_RADIUS_CLASSES: Record<NonNullable<BookCoverProps["size"]>, string> = {
  xs: "rounded-xs",
  sm: "rounded-xs",
  list: "rounded-sm",
  md: "rounded-md",
  lg: "rounded-md",
  fill: "rounded-md",
};

/**
 * Renders extracted EPUB/custom cover art or a modern, minimal multi-stop
 * gradient cover when no artwork is available (no left spine borders and no
 * duplicate book title text).
 */
export function BookCover({
  title,
  author,
  coverUrl,
  extension,
  kind,
  themeId,
  size = "md",
  className,
  decorative = false,
}: BookCoverProps) {
  const [imgFailed, setImgFailed] = useState(false);

  useEffect(() => {
    setImgFailed(false);
  }, [coverUrl]);

  const showImage = Boolean(coverUrl) && !imgFailed;
  const resolved = resolveBookTheme({ title, author, extension, kind });
  const activeThemeId = themeId ?? resolved.id;
  const isLarge = size === "md" || size === "lg" || size === "fill";
  const isFill = size === "fill";
  const formatLabel = isLarge ? getCoverFormatLabel(extension, kind) : "";

  if (showImage && coverUrl) {
    return (
      <div
        className={cn(
          "relative shrink-0 overflow-hidden bg-[var(--c-surface)]",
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
      data-book-theme={activeThemeId}
      style={{
        background: buildGradientBackground(resolved.pattern, resolved.variant),
      }}
      className={cn(
        "relative flex shrink-0 items-start overflow-hidden text-[var(--bt-cover-ink)] select-none",
        isFill ? "p-3.5" : isLarge ? "p-2.5" : "p-0",
        SIZE_RADIUS_CLASSES[size],
        SIZE_CLASSES[size],
        className
      )}
      role={decorative ? undefined : "img"}
      aria-label={decorative ? undefined : title}
      aria-hidden={decorative ? "true" : undefined}
    >
      <CoverMinimalAccent pattern={resolved.pattern} variant={resolved.variant} />

      {formatLabel && (
        <span
          className={cn(
            "relative font-semibold uppercase tracking-widest leading-none text-[var(--bt-cover-ink)] opacity-75",
            isFill ? "text-[10px]" : "text-[8.5px]",
          )}
          aria-hidden="true"
        >
          {formatLabel}
        </span>
      )}
    </div>
  );
}
