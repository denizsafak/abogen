import type { ProviderDescriptor, VoiceCatalogItem } from "../../api/types";

export interface KokoroProfileEntry {
  provider?: string;
  language?: string;
  voices?: [string, number][];
}

export interface EnrichedVoiceItem extends VoiceCatalogItem {
  key: string;
  providerId: string;
  providerName: string;
  providerKind: "local" | "openai-compatible";
  modelId: string;
  accentLabel: string;
  isFavorite: boolean;
  isProfile?: boolean;
  profileName?: string;
  formula?: string;
  voiceCount?: number;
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
  /** Chosen model per provider ID (multi-model API providers). */
  modelByProvider?: Record<string, string>;
}

const KOKORO_CODE_TO_ISO: Record<string, { code: string; label: string }> = {
  a: { code: "en-US", label: "American English" },
  b: { code: "en-GB", label: "British English" },
  e: { code: "es", label: "Spanish" },
  f: { code: "fr", label: "French" },
  h: { code: "hi", label: "Hindi" },
  i: { code: "it", label: "Italian" },
  j: { code: "ja", label: "Japanese" },
  p: { code: "pt-BR", label: "Brazilian Portuguese" },
  z: { code: "zh", label: "Mandarin Chinese" },
};

/**
 * True when a provider descriptor describes a user-configured API
 * provider rather than a built-in local engine.
 */
export function isApiProvider(provider?: ProviderDescriptor | null): boolean {
  return Boolean(provider && (provider.source === "api" || provider.kind === "openai-compatible"));
}

/**
 * Normalize provider display labels into calm human-readable names.
 */
export function formatProviderName(provider: ProviderDescriptor): string {
  const raw = (provider.name || provider.id).trim();
  return raw.replace(/\s*\(Local\)\s*/gi, "").trim();
}

/**
 * Build a stable composite key for storing favorite voices.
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
 * Resolve a stored profile language (legacy Kokoro letter or ISO code) to ISO + label.
 */
export function resolveProfileLanguageInfo(rawLang?: string): { code: string; label: string } {
  const cleaned = (rawLang || "en-US").trim();
  const mapped = KOKORO_CODE_TO_ISO[cleaned.toLowerCase()];
  if (mapped) return mapped;
  return { code: cleaned || "en-US", label: cleaned || "American English" };
}

/**
 * Build a Kokoro weighted formula string from `[voiceId, weight]` entries.
 */
export function buildKokoroFormula(entries: [string, number][]): string {
  const valid = entries.filter(([id, w]) => Boolean(id) && Number.isFinite(w) && w > 0);
  if (valid.length === 0) return "";
  const total = valid.reduce((acc, [, w]) => acc + w, 0);
  if (total <= 0) return "";
  return valid.map(([id, w]) => `${id}*${(w / total).toFixed(4)}`).join(" + ");
}

/**
 * Check whether a voice matches a selected language filter (exact ISO or base prefix).
 */
export function voiceMatchesLanguage(voice: VoiceCatalogItem, langFilter: string): boolean {
  const target = langFilter.trim().toLowerCase();
  if (!target || target === "all") return true;

  const candidates =
    Array.isArray(voice.languages) && voice.languages.length > 0
      ? voice.languages
      : [voice.language || "en-US"];

  return candidates.some((c) => {
    const norm = c.trim().toLowerCase();
    if (norm === target) return true;
    const normBase = norm.split("-")[0];
    const targetBase = target.split("-")[0];
    if (target.includes("-")) {
      return norm === target || norm === targetBase;
    }
    return normBase === targetBase;
  });
}

/**
 * Build enriched custom Kokoro voice profile items from stored profiles.
 */
export function buildKokoroProfileItems(
  profiles: Record<string, KokoroProfileEntry>,
  favoriteKeys: ReadonlySet<string>,
  displayName: string,
  modelId: string
): EnrichedVoiceItem[] {
  return Object.entries(profiles)
    .filter(([, entry]) => (entry.provider || "kokoro").toLowerCase() === "kokoro")
    .map(([name, entry]) => {
      const pairs = Array.isArray(entry.voices) ? entry.voices : [];
      const formula = buildKokoroFormula(pairs);
      const langInfo = resolveProfileLanguageInfo(entry.language);
      const voiceId = `profile:${name}`;
      const key = makeVoiceKey("kokoro", voiceId);
      const summary = pairs
        .slice(0, 3)
        .map(([v]) => v)
        .join(" + ");
      return {
        id: voiceId,
        display_name: name,
        language: langInfo.code,
        language_label: langInfo.label,
        gender: "Mixed",
        tags: ["custom", "profile", "kokoro", summary],
        key,
        providerId: "kokoro",
        providerName: displayName,
        providerKind: "local",
        modelId,
        accentLabel: `${langInfo.label} · ${pairs.length} ${pairs.length === 1 ? "voice" : "voices"}`,
        isFavorite: favoriteKeys.has(key),
        isProfile: true,
        profileName: name,
        formula,
        voiceCount: pairs.length,
      };
    });
}

/**
 * Group and filter voices cleanly under their providers, placing Kokoro custom
 * voice profiles at the top of Kokoro's list.
 */
export function groupAndFilterVoices(
  providers: ProviderDescriptor[],
  filters: VoiceFilterOptions,
  favoriteKeys: ReadonlySet<string>,
  kokoroProfiles: Record<string, KokoroProfileEntry> = {}
): VoiceProviderGroup[] {
  const q = (filters.search || "").trim().toLowerCase();
  const langFilter = (filters.language || "all").toLowerCase();
  const genderFilter = (filters.gender || "all").toLowerCase();
  const favoritesOnly = Boolean(filters.favoritesOnly);

  const groups: VoiceProviderGroup[] = [];

  for (const provider of providers) {
    if (provider.enabled === false) continue;
    const isApi = provider.source === "api" || provider.kind === "openai-compatible";
    const displayName = formatProviderName(provider);
    const modelId = provider.default_model || provider.models?.[0]?.id || "";

    const rawVoices = provider.voices ?? [];
    // Multi-model API providers list only the voices of the chosen model
    // (picked via the group's Models button, defaulting to the provider's
    // default model). Voices without model metadata always show.
    const providerModels = provider.models ?? [];
    const chosenModelId = filters.modelByProvider?.[provider.id];
    const effectiveModelId =
      chosenModelId && providerModels.some((m) => m.id === chosenModelId)
        ? chosenModelId
        : modelId;
    const visibleVoices =
      isApi && providerModels.length > 1
        ? rawVoices.filter(
            (v) => !v.models?.length || v.models.includes(effectiveModelId),
          )
        : rawVoices;
    const baseItems: EnrichedVoiceItem[] = visibleVoices.map((v) => {
      const key = makeVoiceKey(provider.id, v.id);
      return {
        ...v,
        key,
        providerId: provider.id,
        providerName: displayName,
        providerKind: isApi ? "openai-compatible" : "local",
        modelId: effectiveModelId,
        accentLabel: deriveAccentLabel(v),
        isFavorite: favoriteKeys.has(key),
      };
    });

    const profileItems =
      provider.id === "kokoro"
        ? buildKokoroProfileItems(kokoroProfiles, favoriteKeys, displayName, modelId)
        : [];

    const combinedItems = [...profileItems, ...baseItems];
    const matched: EnrichedVoiceItem[] = [];

    for (const item of combinedItems) {
      if (favoritesOnly && !item.isFavorite) continue;
      if (!voiceMatchesLanguage(item, langFilter)) continue;

      const voiceGender = (item.gender || "Neutral").toLowerCase();
      if (genderFilter !== "all" && voiceGender !== genderFilter) continue;

      if (q) {
        const haystack = [
          item.display_name,
          item.id,
          item.language,
          item.language_label,
          ...(item.languages ?? []),
          item.gender,
          item.accentLabel,
          item.modelId,
          displayName,
          provider.id,
          item.formula ?? "",
          ...(item.tags ?? []),
        ]
          .join(" ")
          .toLowerCase();
        if (!haystack.includes(q)) continue;
      }

      matched.push(item);
    }

    if (q && matched.length === 0 && displayName.toLowerCase().includes(q)) {
      for (const item of combinedItems) {
        if (favoritesOnly && !item.isFavorite) continue;
        matched.push(item);
      }
    }

    if (
      matched.length > 0 ||
      (!q && !favoritesOnly && langFilter === "all" && genderFilter === "all")
    ) {
      groups.push({
        provider,
        displayName,
        kind: isApi ? "openai-compatible" : "local",
        voices: matched,
        totalVoices: combinedItems.length,
      });
    }
  }

  return groups;
}

/**
 * Collect distinct language options across all available providers and voices.
 */
export function extractAvailableLanguages(
  providers: ProviderDescriptor[]
): { code: string; label: string }[] {
  const seen = new Map<string, string>();
  for (const p of providers) {
    if (p.enabled === false) continue;
    for (const lang of p.supported_languages ?? []) {
      const code = lang.code.trim();
      if (code && !seen.has(code)) {
        seen.set(code, lang.label || code);
      }
    }
    for (const v of p.voices ?? []) {
      if (Array.isArray(v.languages) && v.languages.length > 0) {
        for (const c of v.languages) {
          const code = c.trim();
          if (code && !seen.has(code)) {
            seen.set(code, code);
          }
        }
      } else {
        const code = (v.language || "").trim();
        if (code && !seen.has(code)) {
          seen.set(code, v.language_label || code);
        }
      }
    }
  }
  return Array.from(seen.entries())
    .map(([code, label]) => ({ code, label }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

/**
 * Determine whether a catalog voice entry matches the currently selected
 * provider and voice specification (handling `profile:` / `speaker:` aliases
 * and raw Kokoro mix formulas).
 */
export function isVoiceSelected(
  voice: Pick<EnrichedVoiceItem, "providerId" | "id" | "profileName" | "formula">,
  selectedProviderId?: string,
  selectedVoiceId?: string
): boolean {
  if (!selectedVoiceId) return false;
  if (
    selectedProviderId &&
    selectedProviderId.toLowerCase() !== voice.providerId.toLowerCase()
  ) {
    return false;
  }

  const target = selectedVoiceId.trim();
  if (!target) return false;
  if (target === voice.id) return true;

  if (voice.profileName) {
    const profileName = voice.profileName.trim();
    if (
      target === profileName ||
      target === `profile:${profileName}` ||
      target === `speaker:${profileName}`
    ) {
      return true;
    }
  }

  if (voice.formula && target === voice.formula.trim()) {
    return true;
  }

  return false;
}
