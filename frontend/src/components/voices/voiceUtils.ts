import type { ProviderDescriptor, VoiceCatalogItem } from "../../api/types";

export interface EnrichedVoiceItem extends VoiceCatalogItem {
  key: string;
  providerId: string;
  providerName: string;
  providerKind: "local" | "openai-compatible";
  modelId: string;
  accentLabel: string;
  isFavorite: boolean;
  isDisabled: boolean;
}

export interface VoiceProviderGroup {
  provider: ProviderDescriptor;
  displayName: string;
  kind: "local" | "openai-compatible";
  voices: EnrichedVoiceItem[];
  totalVoices: number;
}

export interface VoiceFilterOptions {
  search?: string;
  language?: string;
  gender?: string;
  favoritesOnly?: boolean;
  showDisabled?: boolean;
}

/**
 * Normalize provider display labels into calm human-readable names.
 */
export function formatProviderName(provider: ProviderDescriptor): string {
  const raw = (provider.name || provider.id).trim();
  return raw.replace(/\s*\(Local\)\s*/gi, "").trim();
}

/**
 * Build a stable composite key for storing favorites/disabled voices.
 */
export function makeVoiceKey(providerId: string, voiceId: string): string {
  return `${providerId}:${voiceId}`;
}

/**
 * Derive a concise accent/region label from language metadata.
 */
export function deriveAccentLabel(voice: VoiceCatalogItem): string {
  const label = (voice.language_label || "").trim();
  const code = (voice.language || "").trim();
  if (label && label !== "Built-in" && label !== "API") return label;
  if (code.includes("-")) {
    const region = code.split("-")[1]?.toUpperCase();
    if (region === "US") return "American";
    if (region === "GB") return "British";
    if (region === "BR") return "Brazilian";
    return region || code;
  }
  return label || "Standard";
}

/**
 * Group and filter voices cleanly under their providers.
 */
export function groupAndFilterVoices(
  providers: ProviderDescriptor[],
  filters: VoiceFilterOptions,
  favoriteKeys: ReadonlySet<string>,
  disabledKeys: ReadonlySet<string>
): VoiceProviderGroup[] {
  const q = (filters.search || "").trim().toLowerCase();
  const langFilter = (filters.language || "all").toLowerCase();
  const genderFilter = (filters.gender || "all").toLowerCase();
  const favoritesOnly = Boolean(filters.favoritesOnly);
  const showDisabled = Boolean(filters.showDisabled);

  const groups: VoiceProviderGroup[] = [];

  for (const provider of providers) {
    if (provider.enabled === false) continue;
    const isApi = provider.source === "api" || provider.kind === "openai-compatible";
    const displayName = formatProviderName(provider);
    const modelId = provider.default_model || provider.models?.[0]?.id || "";

    const rawVoices = provider.voices ?? [];
    const matched: EnrichedVoiceItem[] = [];

    for (const v of rawVoices) {
      const key = makeVoiceKey(provider.id, v.id);
      const isFavorite = favoriteKeys.has(key);
      const isDisabled = disabledKeys.has(key);
      if (!showDisabled && isDisabled) continue;
      if (favoritesOnly && !isFavorite) continue;

      const accentLabel = deriveAccentLabel(v);
      const voiceLang = (v.language || "en").toLowerCase();
      const voiceGender = (v.gender || "Neutral").toLowerCase();

      if (langFilter !== "all" && !voiceLang.startsWith(langFilter)) continue;
      if (genderFilter !== "all" && voiceGender !== genderFilter) continue;

      if (q) {
        const haystack = [
          v.display_name,
          v.id,
          v.language,
          v.language_label,
          v.gender,
          accentLabel,
          displayName,
          provider.id,
          ...(v.tags ?? []),
        ]
          .join(" ")
          .toLowerCase();
        if (!haystack.includes(q)) continue;
      }

      matched.push({
        ...v,
        key,
        providerId: provider.id,
        providerName: displayName,
        providerKind: isApi ? "openai-compatible" : "local",
        modelId,
        accentLabel,
        isFavorite,
        isDisabled,
      });
    }

    if (q && matched.length === 0 && displayName.toLowerCase().includes(q)) {
      for (const v of rawVoices) {
        const key = makeVoiceKey(provider.id, v.id);
        const isFavorite = favoriteKeys.has(key);
        const isDisabled = disabledKeys.has(key);
        if (!showDisabled && isDisabled) continue;
        if (favoritesOnly && !isFavorite) continue;
        matched.push({
          ...v,
          key,
          providerId: provider.id,
          providerName: displayName,
          providerKind: isApi ? "openai-compatible" : "local",
          modelId,
          accentLabel: deriveAccentLabel(v),
          isFavorite,
          isDisabled,
        });
      }
    }

    if (matched.length > 0 || (!q && !favoritesOnly && langFilter === "all" && genderFilter === "all")) {
      groups.push({
        provider,
        displayName,
        kind: isApi ? "openai-compatible" : "local",
        voices: matched,
        totalVoices: rawVoices.length,
      });
    }
  }

  return groups;
}

/**
 * Collect distinct language options across all available providers.
 */
export function extractAvailableLanguages(
  providers: ProviderDescriptor[]
): { code: string; label: string }[] {
  const seen = new Map<string, string>();
  for (const p of providers) {
    for (const v of p.voices ?? []) {
      const code = (v.language || "").split("-")[0]?.toLowerCase();
      if (!code || seen.has(code)) continue;
      seen.set(code, v.language_label || code.toUpperCase());
    }
  }
  return Array.from(seen.entries())
    .map(([code, label]) => ({ code, label }))
    .sort((a, b) => a.label.localeCompare(b.label));
}
