import type { ReactElement } from "react";
import { Globe, Sparkles } from "lucide-react";
import { lookupCountryForCode } from "../../lib/languageSystem";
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

const LEGACY_KOKORO_PREFIX_COUNTRY: Record<string, string> = {
  a: "us",
  b: "gb",
  e: "es",
  f: "fr",
  h: "in",
  i: "it",
  j: "jp",
  p: "br",
  z: "cn",
};

function getCountryKey(code?: string, label?: string): string {
  const c = (code || "").trim().toLowerCase().replace(/_/g, "-");
  const l = (label || "").trim().toLowerCase();
  if (
    c === "na" ||
    c === "auto" ||
    l.includes("multilingual") ||
    l.includes("agnostic") ||
    /\d+\+?\s*languages?/.test(l)
  ) {
    return "na";
  }
  if (c && LEGACY_KOKORO_PREFIX_COUNTRY[c]) {
    return LEGACY_KOKORO_PREFIX_COUNTRY[c]!;
  }
  // Delegate to the single canonical country-flag map in languageSystem.ts.
  if (c) {
    const mapped = lookupCountryForCode(c);
    if (mapped && mapped !== "na") return mapped;
  }
  if (l.includes("american") || l === "english") return "us";
  if (l.includes("british")) return "gb";
  if (l.includes("brazil")) return "br";
  if (l.includes("portuguese")) return "pt";
  if (l.includes("traditional chinese")) return "tw";
  if (l.includes("cantonese")) return "hk";
  if (l.includes("chinese") || l.includes("mandarin")) return "cn";
  if (l.includes("japanese")) return "jp";
  if (l.includes("hindi") || l.includes("punjabi") || l.includes("tamil")) return "in";
  if (l.includes("korean")) return "kr";
  if (l.includes("mexico")) return "mx";
  if (l.includes("spanish") || l.includes("catalan")) return "es";
  if (l.includes("french")) return "fr";
  if (l.includes("italian")) return "it";
  if (l.includes("german")) return "de";
  if (l.includes("russian")) return "ru";
  if (l.includes("turkish")) return "tr";
  if (l.includes("arabic")) return "sa";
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
    case "ae":
      return (
        <FlagFrame label="United Arab Emirates" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#15803d" />
            <rect y="4" width="18" height="4" fill="#f8fafc" />
            <rect y="8" width="18" height="4" fill="#18181b" />
            <rect width="4.5" height="12" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "hk":
      return (
        <FlagFrame label="Hong Kong" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#dc2626" />
            <circle cx="9" cy="6" r="2.6" fill="none" stroke="#f8fafc" strokeWidth="1.2" />
            <circle cx="9" cy="6" r="0.9" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    case "tw":
      return (
        <FlagFrame label="Taiwan" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#dc2626" />
            <rect width="9" height="6" fill="#1e3a8a" />
            <circle cx="4.5" cy="3" r="1.6" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    case "mx":
      return (
        <FlagFrame label="Mexico" {...flagProps}>
          <>
            <rect width="6" height="12" fill="#15803d" />
            <rect x="6" width="6" height="12" fill="#f8fafc" />
            <rect x="12" width="6" height="12" fill="#dc2626" />
            <circle cx="9" cy="6" r="1.4" fill="#92400e" />
          </>
        </FlagFrame>
      );
    case "fi":
      return (
        <FlagFrame label="Finland" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#f8fafc" />
            <rect x="5" width="2.4" height="12" fill="#1d4ed8" />
            <rect y="4.8" width="18" height="2.4" fill="#1d4ed8" />
          </>
        </FlagFrame>
      );
    case "dk":
      return (
        <FlagFrame label="Denmark" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#dc2626" />
            <rect x="5" width="2.2" height="12" fill="#f8fafc" />
            <rect y="4.9" width="18" height="2.2" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    case "no":
      return (
        <FlagFrame label="Norway" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#dc2626" />
            <rect x="4.5" width="3.2" height="12" fill="#f8fafc" />
            <rect y="4.4" width="18" height="3.2" fill="#f8fafc" />
            <rect x="5.3" width="1.6" height="12" fill="#1e3a8a" />
            <rect y="5.2" width="18" height="1.6" fill="#1e3a8a" />
          </>
        </FlagFrame>
      );
    case "gr":
      return (
        <FlagFrame label="Greece" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#1d4ed8" />
            <rect y="2" width="18" height="1.5" fill="#f8fafc" />
            <rect y="5.2" width="18" height="1.5" fill="#f8fafc" />
            <rect y="8.5" width="18" height="1.5" fill="#f8fafc" />
            <rect width="7" height="6.8" fill="#1d4ed8" />
            <rect x="2.7" width="1.6" height="6.8" fill="#f8fafc" />
            <rect y="2.6" width="7" height="1.6" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    case "il":
      return (
        <FlagFrame label="Israel" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#f8fafc" />
            <rect y="1.5" width="18" height="1.8" fill="#1d4ed8" />
            <rect y="8.7" width="18" height="1.8" fill="#1d4ed8" />
            <polygon points="9,4 11,7.5 7,7.5" fill="none" stroke="#1d4ed8" strokeWidth="0.9" />
          </>
        </FlagFrame>
      );
    case "ro":
      return (
        <FlagFrame label="Romania" {...flagProps}>
          <>
            <rect width="6" height="12" fill="#1e3a8a" />
            <rect x="6" width="6" height="12" fill="#facc15" />
            <rect x="12" width="6" height="12" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "hu":
      return (
        <FlagFrame label="Hungary" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#dc2626" />
            <rect y="4" width="18" height="4" fill="#f8fafc" />
            <rect y="8" width="18" height="4" fill="#15803d" />
          </>
        </FlagFrame>
      );
    case "bg":
      return (
        <FlagFrame label="Bulgaria" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#f8fafc" />
            <rect y="4" width="18" height="4" fill="#15803d" />
            <rect y="8" width="18" height="4" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "cz":
      return (
        <FlagFrame label="Czechia" {...flagProps}>
          <>
            <rect width="18" height="6" fill="#f8fafc" />
            <rect y="6" width="18" height="6" fill="#dc2626" />
            <polygon points="0,0 8.5,6 0,12" fill="#1e3a8a" />
          </>
        </FlagFrame>
      );
    case "sk":
      return (
        <FlagFrame label="Slovakia" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#f8fafc" />
            <rect y="4" width="18" height="4" fill="#1d4ed8" />
            <rect y="8" width="18" height="4" fill="#dc2626" />
            <rect x="3" y="3.2" width="3.2" height="4.8" rx="1" fill="#dc2626" stroke="#f8fafc" strokeWidth="0.6" />
          </>
        </FlagFrame>
      );
    case "hr":
      return (
        <FlagFrame label="Croatia" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#dc2626" />
            <rect y="4" width="18" height="4" fill="#f8fafc" />
            <rect y="8" width="18" height="4" fill="#1e3a8a" />
            <rect x="7.4" y="3.6" width="3.2" height="4" fill="#dc2626" stroke="#f8fafc" strokeWidth="0.5" />
          </>
        </FlagFrame>
      );
    case "rs":
      return (
        <FlagFrame label="Serbia" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#dc2626" />
            <rect y="4" width="18" height="4" fill="#1e3a8a" />
            <rect y="8" width="18" height="4" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    case "si":
      return (
        <FlagFrame label="Slovenia" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#f8fafc" />
            <rect y="4" width="18" height="4" fill="#1d4ed8" />
            <rect y="8" width="18" height="4" fill="#dc2626" />
            <rect x="2.6" y="2.8" width="2.8" height="3.2" fill="#1d4ed8" stroke="#f8fafc" strokeWidth="0.4" />
          </>
        </FlagFrame>
      );
    case "ee":
      return (
        <FlagFrame label="Estonia" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#2563eb" />
            <rect y="4" width="18" height="4" fill="#18181b" />
            <rect y="8" width="18" height="4" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    case "lt":
      return (
        <FlagFrame label="Lithuania" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#facc15" />
            <rect y="4" width="18" height="4" fill="#15803d" />
            <rect y="8" width="18" height="4" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "lv":
      return (
        <FlagFrame label="Latvia" {...flagProps}>
          <>
            <rect width="18" height="4.8" fill="#991b1b" />
            <rect y="4.8" width="18" height="2.4" fill="#f8fafc" />
            <rect y="7.2" width="18" height="4.8" fill="#991b1b" />
          </>
        </FlagFrame>
      );
    case "by":
      return (
        <FlagFrame label="Belarus" {...flagProps}>
          <>
            <rect width="18" height="8" fill="#dc2626" />
            <rect y="8" width="18" height="4" fill="#15803d" />
            <rect width="3" height="12" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    case "ge":
      return (
        <FlagFrame label="Georgia" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#f8fafc" />
            <rect x="7.8" width="2.4" height="12" fill="#dc2626" />
            <rect y="4.8" width="18" height="2.4" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "mk":
      return (
        <FlagFrame label="North Macedonia" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#dc2626" />
            <circle cx="9" cy="6" r="2.2" fill="#facc15" />
            <path d="M0 0L18 12M18 0L0 12" stroke="#facc15" strokeWidth="1.2" />
          </>
        </FlagFrame>
      );
    case "ir":
      return (
        <FlagFrame label="Iran" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#15803d" />
            <rect y="4" width="18" height="4" fill="#f8fafc" />
            <rect y="8" width="18" height="4" fill="#dc2626" />
            <circle cx="9" cy="6" r="1.2" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "pk":
      return (
        <FlagFrame label="Pakistan" {...flagProps}>
          <>
            <rect width="5" height="12" fill="#f8fafc" />
            <rect x="5" width="13" height="12" fill="#15803d" />
            <circle cx="11.5" cy="6" r="2.5" fill="#f8fafc" />
            <circle cx="12.4" cy="5.7" r="2" fill="#15803d" />
          </>
        </FlagFrame>
      );
    case "bd":
      return (
        <FlagFrame label="Bangladesh" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#15803d" />
            <circle cx="8" cy="6" r="3.1" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "np":
      return (
        <FlagFrame label="Nepal" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#f8fafc" />
            <polygon points="2,1 12,5.5 6.5,5.5 13,11 2,11" fill="#dc2626" stroke="#1e3a8a" strokeWidth="0.9" />
          </>
        </FlagFrame>
      );
    case "th":
      return (
        <FlagFrame label="Thailand" {...flagProps}>
          <>
            <rect width="18" height="2" fill="#dc2626" />
            <rect y="2" width="18" height="2" fill="#f8fafc" />
            <rect y="4" width="18" height="4" fill="#1e3a8a" />
            <rect y="8" width="18" height="2" fill="#f8fafc" />
            <rect y="10" width="18" height="2" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "id":
      return (
        <FlagFrame label="Indonesia" {...flagProps}>
          <>
            <rect width="18" height="6" fill="#dc2626" />
            <rect y="6" width="18" height="6" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    case "my":
      return (
        <FlagFrame label="Malaysia" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#dc2626" />
            <rect y="2" width="18" height="1.6" fill="#f8fafc" />
            <rect y="5.2" width="18" height="1.6" fill="#f8fafc" />
            <rect y="8.4" width="18" height="1.6" fill="#f8fafc" />
            <rect width="8.5" height="6.8" fill="#1e3a8a" />
            <circle cx="4.2" cy="3.4" r="1.6" fill="#facc15" />
          </>
        </FlagFrame>
      );
    case "mm":
      return (
        <FlagFrame label="Myanmar" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#facc15" />
            <rect y="4" width="18" height="4" fill="#16a34a" />
            <rect y="8" width="18" height="4" fill="#dc2626" />
            <circle cx="9" cy="6" r="2" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    case "kh":
      return (
        <FlagFrame label="Cambodia" {...flagProps}>
          <>
            <rect width="18" height="3" fill="#1e3a8a" />
            <rect y="3" width="18" height="6" fill="#dc2626" />
            <rect y="9" width="18" height="3" fill="#1e3a8a" />
            <rect x="6.5" y="4.8" width="5" height="2.4" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    case "la":
      return (
        <FlagFrame label="Laos" {...flagProps}>
          <>
            <rect width="18" height="3" fill="#dc2626" />
            <rect y="3" width="18" height="6" fill="#1e3a8a" />
            <rect y="9" width="18" height="3" fill="#dc2626" />
            <circle cx="9" cy="6" r="2.1" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    case "ph":
      return (
        <FlagFrame label="Philippines" {...flagProps}>
          <>
            <rect width="18" height="6" fill="#1d4ed8" />
            <rect y="6" width="18" height="6" fill="#dc2626" />
            <polygon points="0,0 7.5,6 0,12" fill="#f8fafc" />
            <circle cx="2.5" cy="6" r="1.1" fill="#facc15" />
          </>
        </FlagFrame>
      );
    case "ke":
      return (
        <FlagFrame label="Kenya" {...flagProps}>
          <>
            <rect width="18" height="3.5" fill="#18181b" />
            <rect y="3.5" width="18" height="0.9" fill="#f8fafc" />
            <rect y="4.4" width="18" height="3.2" fill="#b91c1c" />
            <rect y="7.6" width="18" height="0.9" fill="#f8fafc" />
            <rect y="8.5" width="18" height="3.5" fill="#15803d" />
          </>
        </FlagFrame>
      );
    case "za":
      return (
        <FlagFrame label="South Africa" {...flagProps}>
          <>
            <rect width="18" height="6" fill="#dc2626" />
            <rect y="6" width="18" height="6" fill="#1d4ed8" />
            <polygon points="0,0 8,6 0,12" fill="#18181b" />
            <path d="M0 0L8 6L0 12M8 6H18" fill="none" stroke="#15803d" strokeWidth="2.4" />
          </>
        </FlagFrame>
      );
    case "eg":
      return (
        <FlagFrame label="Egypt" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#dc2626" />
            <rect y="4" width="18" height="4" fill="#f8fafc" />
            <rect y="8" width="18" height="4" fill="#18181b" />
            <circle cx="9" cy="6" r="1.2" fill="#ca8a04" />
          </>
        </FlagFrame>
      );
    case "ma":
      return (
        <FlagFrame label="Morocco" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#b91c1c" />
            <circle cx="9" cy="6" r="2.2" fill="none" stroke="#15803d" strokeWidth="1.1" />
          </>
        </FlagFrame>
      );
    case "tn":
      return (
        <FlagFrame label="Tunisia" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#dc2626" />
            <circle cx="9" cy="6" r="2.8" fill="#f8fafc" />
            <circle cx="9.4" cy="6" r="1.6" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "dz":
      return (
        <FlagFrame label="Algeria" {...flagProps}>
          <>
            <rect width="9" height="12" fill="#15803d" />
            <rect x="9" width="9" height="12" fill="#f8fafc" />
            <circle cx="9.2" cy="6" r="2" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "ng":
      return (
        <FlagFrame label="Nigeria" {...flagProps}>
          <>
            <rect width="6" height="12" fill="#15803d" />
            <rect x="6" width="6" height="12" fill="#f8fafc" />
            <rect x="12" width="6" height="12" fill="#15803d" />
          </>
        </FlagFrame>
      );
    case "et":
      return (
        <FlagFrame label="Ethiopia" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#15803d" />
            <rect y="4" width="18" height="4" fill="#facc15" />
            <rect y="8" width="18" height="4" fill="#dc2626" />
            <circle cx="9" cy="6" r="2" fill="#1d4ed8" />
          </>
        </FlagFrame>
      );
    case "al":
      return (
        <FlagFrame label="Albania" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#dc2626" />
            <rect x="7" y="4" width="4" height="4" rx="1" fill="#18181b" />
          </>
        </FlagFrame>
      );
    case "am":
      return (
        <FlagFrame label="Armenia" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#dc2626" />
            <rect y="4" width="18" height="4" fill="#1d4ed8" />
            <rect y="8" width="18" height="4" fill="#ea580c" />
          </>
        </FlagFrame>
      );
    case "az":
      return (
        <FlagFrame label="Azerbaijan" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#0284c7" />
            <rect y="4" width="18" height="4" fill="#dc2626" />
            <rect y="8" width="18" height="4" fill="#15803d" />
            <circle cx="9" cy="6" r="1.2" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    case "ba":
      return (
        <FlagFrame label="Bosnia and Herzegovina" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#1e3a8a" />
            <polygon points="4,0 14,0 14,12" fill="#facc15" />
          </>
        </FlagFrame>
      );
    case "is":
      return (
        <FlagFrame label="Iceland" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#1d4ed8" />
            <rect x="5" width="3.2" height="12" fill="#f8fafc" />
            <rect y="4.4" width="18" height="3.2" fill="#f8fafc" />
            <rect x="5.9" width="1.4" height="12" fill="#dc2626" />
            <rect y="5.3" width="18" height="1.4" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "ie":
      return (
        <FlagFrame label="Ireland" {...flagProps}>
          <>
            <rect width="6" height="12" fill="#15803d" />
            <rect x="6" width="6" height="12" fill="#f8fafc" />
            <rect x="12" width="6" height="12" fill="#ea580c" />
          </>
        </FlagFrame>
      );
    case "kz":
      return (
        <FlagFrame label="Kazakhstan" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#0ea5e9" />
            <circle cx="9" cy="6" r="2.2" fill="#facc15" />
          </>
        </FlagFrame>
      );
    case "kg":
      return (
        <FlagFrame label="Kyrgyzstan" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#dc2626" />
            <circle cx="9" cy="6" r="2.4" fill="#facc15" />
          </>
        </FlagFrame>
      );
    case "mn":
      return (
        <FlagFrame label="Mongolia" {...flagProps}>
          <>
            <rect width="6" height="12" fill="#dc2626" />
            <rect x="6" width="6" height="12" fill="#1d4ed8" />
            <rect x="12" width="6" height="12" fill="#dc2626" />
            <circle cx="3" cy="6" r="1.2" fill="#facc15" />
          </>
        </FlagFrame>
      );
    case "af":
      return (
        <FlagFrame label="Afghanistan" {...flagProps}>
          <>
            <rect width="6" height="12" fill="#18181b" />
            <rect x="6" width="6" height="12" fill="#dc2626" />
            <rect x="12" width="6" height="12" fill="#15803d" />
          </>
        </FlagFrame>
      );
    case "lk":
      return (
        <FlagFrame label="Sri Lanka" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#facc15" />
            <rect x="1" y="1" width="3" height="10" fill="#15803d" />
            <rect x="4" y="1" width="3" height="10" fill="#ea580c" />
            <rect x="8" y="1" width="9" height="10" fill="#991b1b" />
          </>
        </FlagFrame>
      );
    case "so":
      return (
        <FlagFrame label="Somalia" {...flagProps}>
          <>
            <rect width="18" height="12" fill="#38bdf8" />
            <circle cx="9" cy="6" r="2" fill="#f8fafc" />
          </>
        </FlagFrame>
      );
    case "uz":
      return (
        <FlagFrame label="Uzbekistan" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#0284c7" />
            <rect y="4" width="18" height="4" fill="#f8fafc" />
            <rect y="8" width="18" height="4" fill="#15803d" />
          </>
        </FlagFrame>
      );
    case "mt":
      return (
        <FlagFrame label="Malta" {...flagProps}>
          <>
            <rect width="9" height="12" fill="#f8fafc" />
            <rect x="9" width="9" height="12" fill="#dc2626" />
          </>
        </FlagFrame>
      );
    case "lu":
      return (
        <FlagFrame label="Luxembourg" {...flagProps}>
          <>
            <rect width="18" height="4" fill="#dc2626" />
            <rect y="4" width="18" height="4" fill="#f8fafc" />
            <rect y="8" width="18" height="4" fill="#38bdf8" />
          </>
        </FlagFrame>
      );
    default: {
      const isoBadge = (code || "").trim().split(/[-_]/)[0]?.toUpperCase() ?? "";
      if (/^[A-Z]{2,3}$/.test(isoBadge) && isoBadge !== "ALL" && isoBadge !== "NA") {
        return (
          <span
            className={cn(
              "inline-flex h-3.5 w-[22px] shrink-0 items-center justify-center rounded-2xs border border-[var(--c-border-strong)] bg-[var(--c-canvas)] font-mono text-[8px] font-semibold leading-none tracking-tight text-[var(--c-ink-2)]",
              className,
            )}
            role={decorative ? undefined : "img"}
            aria-label={decorative ? undefined : label || isoBadge}
            aria-hidden={decorative ? true : undefined}
          >
            {isoBadge}
          </span>
        );
      }
      return (
        <Globe
          className={cn(
            "h-3.5 w-3.5 shrink-0 text-[var(--c-ink-3)]",
            className,
          )}
          aria-hidden={decorative ? true : undefined}
          aria-label={decorative ? undefined : label || code || "Language"}
        />
      );
    }
  }
}
