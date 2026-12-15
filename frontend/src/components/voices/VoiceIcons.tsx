import type { ReactElement } from "react";
import { Globe, Sparkles } from "lucide-react";
import { cn } from "../ui";

const LANGUAGE_BADGE_LABELS: Record<string, string> = {
  na: "Multilingual",
  auto: "Multilingual",
};

/**
 * Normalize raw language code labels for concise UI display
 * (e.g. mapping Supertonic's "na" to "Multilingual").
 */
export function formatLanguageBadgeLabel(code?: string, fallback?: string): string {
  const raw = (code || "").trim().toLowerCase();
  if (raw && LANGUAGE_BADGE_LABELS[raw]) return LANGUAGE_BADGE_LABELS[raw];
  return (fallback || code || "").trim();
}

/**
 * Blue "API" marker shown next to voices that belong to an API
 * provider (as opposed to a built-in local engine). It uses the
 * semantic `--c-api` token so every cloud/API surface shares one hue.
 */
export function ApiVoiceBadge({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        "shrink-0 whitespace-nowrap text-[11px] font-medium text-[var(--c-api)]",
        className,
      )}
    >
      API
    </span>
  );
}

/**
 * Crisp colored gender icon (Venus / Mars / Blend / Neutral).
 */
export function GenderIcon({
  gender,
  className,
  decorative = false,
}: {
  gender?: string | null;
  className?: string;
  /** Hide the icon from assistive tech when adjacent text names it. */
  decorative?: boolean;
}) {
  const norm = (gender || "").trim().toLowerCase();
  const a11y = (label: string) =>
    decorative
      ? { "aria-hidden": true as const }
      : { role: "img" as const, "aria-label": label };
  if (norm === "female" || norm === "f") {
    return (
      <svg
        viewBox="0 0 16 16"
        className={cn(
          "h-3.5 w-3.5 shrink-0 text-[var(--c-cap-design)]",
          className,
        )}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
        {...a11y("Female")}
      >
        <circle cx="8" cy="6" r="3.6" />
        <path d="M8 9.6v4.6M5.8 12.2h4.4" />
      </svg>
    );
  }
  if (norm === "male" || norm === "m") {
    return (
      <svg
        viewBox="0 0 16 16"
        className={cn(
          "h-3.5 w-3.5 shrink-0 text-[var(--c-api)]",
          className,
        )}
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
        {...a11y("Male")}
      >
        <circle cx="6.6" cy="9.4" r="3.6" />
        <path d="M9.3 6.7L13.5 2.5M10 2.5h3.5V6" />
      </svg>
    );
  }
  if (norm === "mixed") {
    return (
      <Sparkles
        className={cn(
          "h-3.5 w-3.5 shrink-0 text-[var(--c-warning)]",
          className,
        )}
        {...a11y("Mixed")}
      />
    );
  }
  return (
    <svg
      viewBox="0 0 16 16"
      className={cn(
        "h-3.5 w-3.5 shrink-0 text-[var(--c-ink-3)]",
        className,
      )}
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      {...a11y("Neutral")}
    >
      <circle cx="8" cy="8" r="4" />
    </svg>
  );
}

/**
 * Amber "Custom Mix" marker next to profile (blended) voices, shared
 * by the voices catalog rows and the narrator panel. Like the other
 * icon+text labels (Voice Mixer / Settings buttons, gender filters),
 * the text collapses to the sparkle icon only on mobile
 * (`hidden sm:inline`); the full label stays available to assistive
 * tech via `aria-label` and to sighted users via `title`.
 */
export function CustomMixLabel() {
  return (
    <span
      role="img"
      aria-label="Custom Mix"
      title="Custom Mix"
      className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap text-[11px] font-medium text-[var(--c-warning)]"
    >
      <GenderIcon gender="Mixed" className="h-3 w-3" decorative />
      <span className="hidden sm:inline">Custom Mix</span>
    </span>
  );
}

function getCountryKey(code?: string, label?: string): string {
  const c = (code || "").trim().toLowerCase();
  const l = (label || "").trim().toLowerCase();
  if (c === "na" || c === "auto" || l.includes("multilingual") || l.includes("agnostic")) {
    return "na";
  }
  if (c === "en-us" || c === "en" || c === "a" || l.includes("american")) return "us";
  if (c === "en-gb" || c === "b" || l.includes("british")) return "gb";
  if (c === "pt-br" || c === "p" || l.includes("brazil")) return "br";
  if (c === "pt") return "pt";
  if (c === "zh" || c === "zh-cn" || c === "z" || l.includes("chinese") || l.includes("mandarin")) return "cn";
  if (c === "ja" || c === "j" || l.includes("japanese")) return "jp";
  if (c === "hi" || c === "h" || l.includes("hindi")) return "in";
  if (c === "ko" || l.includes("korean")) return "kr";
  if (c === "es" || c === "e" || l.includes("spanish")) return "es";
  if (c === "fr" || c === "f" || l.includes("french")) return "fr";
  if (c === "it" || c === "i" || l.includes("italian")) return "it";
  if (c === "de" || l.includes("german")) return "de";
  if (c === "ru" || l.includes("russian")) return "ru";
  if (c === "uk" || l.includes("ukrain")) return "ua";
  if (c === "pl" || l.includes("polish")) return "pl";
  if (c === "nl" || l.includes("dutch")) return "nl";
  if (c === "tr" || l.includes("turkish")) return "tr";
  if (c === "ar" || l.includes("arabic")) return "sa";
  if (c === "vi" || l.includes("vietnam")) return "vn";
  if (c === "sv" || l.includes("swedish")) return "se";
  if (c === "da" || l.includes("danish")) return "dk";
  if (c === "fi" || l.includes("finnish")) return "fi";
  if (c === "nb" || c === "no" || l.includes("norwegian")) return "no";
  if (c === "el" || l.includes("greek")) return "gr";
  if (c === "he" || l.includes("hebrew")) return "il";
  if (c === "ro" || l.includes("romanian")) return "ro";
  if (c === "hu" || l.includes("hungarian")) return "hu";
  if (c === "cs" || l.includes("czech")) return "cz";
  if (c === "sk" || l.includes("slovak")) return "sk";
  if (c === "id" || l.includes("indonesian")) return "id";
  if (c === "ms" || l.includes("malay")) return "my";
  if (c === "th" || l.includes("thai")) return "th";
  if (c === "bg" || l.includes("bulgarian")) return "bg";
  if (c === "hr" || l.includes("croatian")) return "hr";
  if (c === "et" || l.includes("estonian")) return "ee";
  if (c === "lt" || l.includes("lithuanian")) return "lt";
  if (c === "lv" || l.includes("latvian")) return "lv";
  if (c === "sl" || l.includes("slovenian")) return "si";
  const parts = c.split("-");
  if (parts.length > 1) return parts[1];
  return c;
}

function FlagFrame({
  children,
  className,
  label,
  decorative = false,
}: {
  children: ReactElement;
  className?: string;
  label: string;
  decorative?: boolean;
}) {
  return (
    <svg
      viewBox="0 0 18 12"
      className={cn(
        "h-3 w-[18px] shrink-0 rounded-2xs border border-[var(--c-border-strong)] overflow-hidden",
        className
      )}
      role={decorative ? undefined : "img"}
      aria-label={decorative ? undefined : label}
      aria-hidden={decorative ? true : undefined}
    >
      {children}
    </svg>
  );
}

/**
 * Crisp colored inline SVG country flag (or multilingual globe) for a language code.
 */
export function LanguageFlagIcon({
  code,
  label,
  className,
  decorative = false,
}: {
  code?: string;
  label?: string;
  className?: string;
  /** Hide the flag from assistive tech when adjacent text names the language. */
  decorative?: boolean;
}) {
  const key = getCountryKey(code, label);
  const flagProps = { decorative, className };

  if (key === "na") {
    return (
      <Globe
        className={cn(
          "h-3.5 w-3.5 shrink-0 text-[var(--c-ink-2)]",
          className,
        )}
        aria-hidden={decorative ? true : undefined}
        aria-label={decorative ? undefined : "Multilingual"}
      />
    );
  }

  switch (key) {
    case "us":
      return (
        <FlagFrame label="United States" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#b91c1c" />
            <rect y="2" width="18" height="1.5" fill="#f8fafc" />
            <rect y="5" width="18" height="1.5" fill="#f8fafc" />
            <rect y="8" width="18" height="1.5" fill="#f8fafc" />
            <rect y="10.8" width="18" height="1.2" fill="#f8fafc" />
            <rect width="8" height="6.5" fill="#1d4ed8" />
          </>
        </FlagFrame>
      );
    case "gb":
      return (
        <FlagFrame label="United Kingdom" decorative={decorative} className={className}>
          <>
            <rect width="18" height="12" fill="#1e3a8a" />
            <path d="M0 0L18 12M18 0L0 12" stroke="#f8fafc" strokeWidth="2" />
            <path d="M0 0L18 12M18 0L0 12" stroke="#dc2626" strokeWidth="1" />
            <path d="M9 0v12M0 6h18" stroke="#f8fafc" strokeWidth="3.2" />
            <path d="M9 0v12M0 6h18" stroke="#dc2626" strokeWidth="1.8" />
          </>
        </FlagFrame>
      );
    case "es":
      return (
        <FlagFrame label="Spain" decorative={decorative} className={className}>
          <>
            <rect width="18" height="12" fill="#dc2626" />
            <rect y="3" width="18" height="6" fill="#facc15" />
          </>
        </FlagFrame>
      );
    case "fr":
      return (
        <FlagFrame label="France" decorative={decorative} className={className}>
          <>
            <rect width="6" height="12" fill="#2563eb" />
            <rect x="6" width="6" height="12" fill="#f8fafc" />
            <rect x="12" width="6" height="12" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "it":
      return (
        <FlagFrame label="Italy" decorative={decorative} className={className}>
          <>
            <rect width="6" height="12" fill="#16a34a" />
            <rect x="6" width="6" height="12" fill="#f8fafc" />
            <rect x="12" width="6" height="12" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "de":
      return (
        <FlagFrame label="Germany" decorative={decorative} className={className}>
          <>
            <rect width="18" height="4" fill="#18181b" />
            <rect y="4" width="18" height="4" fill="#dc2626" />
            <rect y="8" width="18" height="4" fill="#facc15" />
          </>
        </FlagFrame>
      );
    case "br":
      return (
        <FlagFrame label="Brazil" decorative={decorative} className={className}>
          <>
            <rect width="18" height="12" fill="#16a34a" />
            <polygon points="9,1.8 15.5,6 9,10.2 2.5,6" fill="#facc15" />
            <circle cx="9" cy="6" r="2.2" fill="#1d4ed8" />
          </>
        </FlagFrame>
      );
    case "pt":
      return (
        <FlagFrame label="Portugal" decorative={decorative} className={className}>
          <>
            <rect width="7" height="12" fill="#15803d" />
            <rect x="7" width="11" height="12" fill="#dc2626" />
            <circle cx="7" cy="6" r="2.2" fill="#facc15" />
          </>
        </FlagFrame>
      );
    case "jp":
      return (
        <FlagFrame label="Japan" decorative={decorative} className={className}>
          <>
            <rect width="18" height="12" fill="#f8fafc" />
            <circle cx="9" cy="6" r="3" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "cn":
      return (
        <FlagFrame label="China" decorative={decorative} className={className}>
          <>
            <rect width="18" height="12" fill="#dc2626" />
            <circle cx="4.2" cy="3.8" r="1.5" fill="#facc15" />
          </>
        </FlagFrame>
      );
    case "in":
      return (
        <FlagFrame label="India" decorative={decorative} className={className}>
          <>
            <rect width="18" height="4" fill="#f97316" />
            <rect y="4" width="18" height="4" fill="#f8fafc" />
            <rect y="8" width="18" height="4" fill="#16a34a" />
            <circle cx="9" cy="6" r="1.4" fill="#1d4ed8" />
          </>
        </FlagFrame>
      );
    case "kr":
      return (
        <FlagFrame label="South Korea" decorative={decorative} className={className}>
          <>
            <rect width="18" height="12" fill="#f8fafc" />
            <path d="M9 3.5a2.5 2.5 0 0 1 0 5" fill="#dc2626" />
            <path d="M9 3.5a2.5 2.5 0 0 0 0 5" fill="#2563eb" />
          </>
        </FlagFrame>
      );
    case "ru":
      return (
        <FlagFrame label="Russia" decorative={decorative} className={className}>
          <>
            <rect width="18" height="4" fill="#f8fafc" />
            <rect y="4" width="18" height="4" fill="#2563eb" />
            <rect y="8" width="18" height="4" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "ua":
      return (
        <FlagFrame label="Ukraine" decorative={decorative} className={className}>
          <>
            <rect width="18" height="6" fill="#2563eb" />
            <rect y="6" width="18" height="6" fill="#facc15" />
          </>
        </FlagFrame>
      );
    case "pl":
      return (
        <FlagFrame label="Poland" decorative={decorative} className={className}>
          <>
            <rect width="18" height="6" fill="#f8fafc" />
            <rect y="6" width="18" height="6" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "nl":
      return (
        <FlagFrame label="Netherlands" decorative={decorative} className={className}>
          <>
            <rect width="18" height="4" fill="#dc2626" />
            <rect y="4" width="18" height="4" fill="#f8fafc" />
            <rect y="8" width="18" height="4" fill="#1d4ed8" />
          </>
        </FlagFrame>
      );
    case "tr":
      return (
        <FlagFrame label="Turkey" decorative={decorative} className={className}>
          <>
            <rect width="18" height="12" fill="#dc2626" />
            <circle cx="7.5" cy="6" r="2.8" fill="#f8fafc" />
            <circle cx="8.5" cy="6" r="2.2" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "se":
      return (
        <FlagFrame label="Sweden" decorative={decorative} className={className}>
          <>
            <rect width="18" height="12" fill="#2563eb" />
            <rect x="5" width="2.4" height="12" fill="#facc15" />
            <rect y="4.8" width="18" height="2.4" fill="#facc15" />
          </>
        </FlagFrame>
      );
    case "vn":
      return (
        <FlagFrame label="Vietnam" decorative={decorative} className={className}>
          <>
            <rect width="18" height="12" fill="#dc2626" />
            <circle cx="9" cy="6" r="2.1" fill="#facc15" />
          </>
        </FlagFrame>
      );
    case "sa":
      return (
        <FlagFrame label="Arabic" decorative={decorative} className={className}>
          <>
            <rect width="18" height="12" fill="#15803d" />
            <rect x="4" y="5.5" width="10" height="1.2" rx="0.5" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    default: {
      const palette: [string, string, string] =
        key === "fi"
          ? ["#f8fafc", "#2563eb", "#f8fafc"]
          : key === "dk" || key === "no" || key === "ch"
            ? ["#dc2626", "#f8fafc", "#dc2626"]
            : key === "gr" || key === "il"
              ? ["#2563eb", "#f8fafc", "#2563eb"]
              : key === "ro"
                ? ["#1d4ed8", "#facc15", "#dc2626"]
                : key === "hu" || key === "bg"
                  ? ["#15803d", "#f8fafc", "#dc2626"]
                  : key === "id"
                    ? ["#dc2626", "#dc2626", "#f8fafc"]
                    : ["#0ea5e9", "#6366f1", "#14b8a6"];
      return (
        <FlagFrame label={label || code || "Language"} decorative={decorative} className={className}>
          <>
            <rect width="18" height="4" fill={palette[0]} />
            <rect y="4" width="18" height="4" fill={palette[1]} />
            <rect y="8" width="18" height="4" fill={palette[2]} />
          </>
        </FlagFrame>
      );
    }
  }
}
