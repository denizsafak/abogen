import {
  Blend,
  Fingerprint,
  Mic,
  Sparkles,
  WandSparkles,
  type LucideIcon,
} from "lucide-react";
import { cn } from "../ui";

/**
 * One visual language for engine capabilities. The label stays neutral body
 * text; only the glyph carries the capability hue, so key features are easy
 * to scan without turning every row into a row of colored pills.
 */
export interface CapabilityVisual {
  key: string;
  label: string;
  description: string;
  icon: LucideIcon;
  color: string;
}

const CAPABILITIES: Record<string, Omit<CapabilityVisual, "key">> = {
  voice_cloning: {
    label: "Voice cloning",
    description: "Clone a voice from a short reference recording.",
    icon: Fingerprint,
    color: "--c-cap-clone",
  },
  voice_design: {
    label: "Voice design",
    description: "Create a new voice from a written description.",
    icon: WandSparkles,
    color: "--c-cap-design",
  },
  preset_voices: {
    label: "Preset voices",
    description: "Use the speakers that ship with the model.",
    icon: Mic,
    color: "--c-cap-preset",
  },
  voice_blend: {
    label: "Voice mixing",
    description: "Mix the built-in voices into a custom voice.",
    icon: Blend,
    color: "--c-cap-blend",
  },
};

/**
 * The one capability display order: Voice cloning, Voice design, Preset
 * voices, then Voice mixing. Mirrors `CAPABILITY_ORDER` in the backend
 * manifest so every model lists the same features in the same order.
 */
export const CAPABILITY_ORDER = [
  "voice_cloning",
  "voice_design",
  "preset_voices",
  "voice_blend",
] as const;

export function orderedCapabilityPairs(
  capabilities?: string[] | null,
  labels?: string[] | null,
): [string, string | undefined][] {
  const pairs = (capabilities ?? [])
    .map((capability, index) => [capability, labels?.[index]] as [string, string | undefined])
    .filter(([capability]) => Boolean(capability));
  const rank = (capability: string) => {
    const index = CAPABILITY_ORDER.indexOf(capability as (typeof CAPABILITY_ORDER)[number]);
    return index === -1 ? CAPABILITY_ORDER.length : index;
  };
  return pairs.sort(
    (a, b) => rank(a[0]) - rank(b[0]) || a[0].localeCompare(b[0]),
  );
}

const FALLBACK: Omit<CapabilityVisual, "key"> = {
  label: "Feature",
  description: "",
  icon: Sparkles,
  color: "--c-ink-3",
};

export function capabilityVisual(capability: string, label?: string): CapabilityVisual {
  const base = CAPABILITIES[capability] ?? FALLBACK;
  return {
    key: capability,
    ...base,
    label: label || base.label,
  };
}

export function CapabilityList({
  capabilities,
  labels,
  className,
}: {
  capabilities?: string[] | null;
  labels?: string[] | null;
  className?: string;
}) {
  const pairs = orderedCapabilityPairs(capabilities, labels);
  if (pairs.length === 0) return null;
  return (
    <span
      className={cn(
        "flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[var(--c-ink-3)]",
        className,
      )}
    >
      {pairs.map(([capability, label]) => {
        const visual = capabilityVisual(capability, label);
        const Icon = visual.icon;
        return (
          <span
            key={capability}
            className="inline-flex items-center gap-1"
            title={visual.description || visual.label}
          >
            <Icon
              className="h-3.5 w-3.5 shrink-0"
              style={{ color: `var(${visual.color})` }}
              strokeWidth={2}
              aria-hidden="true"
            />
            <span>{visual.label}</span>
          </span>
        );
      })}
    </span>
  );
}
