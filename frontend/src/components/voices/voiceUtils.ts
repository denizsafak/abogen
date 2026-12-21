import type { ProviderDescriptor, VoiceCatalogItem } from "../../api/types";
import { compareAlphabetical } from "../../lib/alphabetic.ts";
import { providerSupportsVoiceMixer } from "../../lib/modelConfigSchema.ts";
import {
  formatLanguageOption,
  languageBaseKey,
  normalizeLanguageCode,
  providerLanguageOptions,
} from "../../lib/languageSystem.ts";

export { formatLanguageOption, providerLanguageOptions };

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
  /** Installed weights variant that can speak this voice (local engines). */
  variantId?: string;
  /** Owning model id reported by the provider for this voice. */
  voiceModelId?: string;
  accentLabel: string;
  isFavorite: boolean;
  isProfile?: boolean;
  profileName?: string;
  formula?: string;
  voiceCount?: number;
}

/** Clone guidance carried by an installable weights variant. */
export interface CloneVariantMeta {
  /** Recommended reference clip length in seconds, when known. */
  recommendedSeconds: [number, number] | null;
  /** True when the engine needs the exact transcript of the reference clip. */
  requiresTranscript: boolean;
  /** Plain note when generated audio carries a watermark. */
  watermarkNote: string;
}

const DEFAULT_CLONE_RANGE: [number, number] = [6, 15];

/**
 * Read the clone guidance out of a variant entry. The Models catalog carries
 * these fields on every variant; provider descriptors do not, so both shapes
 * are accepted and missing values fall back to the general guidance.
 */
export function readCloneVariantMeta(variant: unknown): CloneVariantMeta {
  const record =
    variant && typeof variant === "object"
      ? (variant as Record<string, unknown>)
      : {};
  const rawRange = record.recommended_clone_seconds;
  let recommendedSeconds: [number, number] | null = DEFAULT_CLONE_RANGE;
  if (
    Array.isArray(rawRange) &&
    rawRange.length === 2 &&
    typeof rawRange[0] === "number" &&
    typeof rawRange[1] === "number" &&
    rawRange[1] > rawRange[0]
  ) {
    recommendedSeconds = [rawRange[0], rawRange[1]];
  } else if (rawRange === null) {
    recommendedSeconds = null;
  }
  return {
    recommendedSeconds,
    requiresTranscript: Boolean(record.clone_requires_transcript),
    watermarkNote:
      typeof record.watermark_note === "string" ? record.watermark_note : "",
  };
}

/** Plain "5-15s recommended" label for a clone variant's clip length. */
export function formatCloneLengthAdvice(meta: CloneVariantMeta): string {
  if (!meta.recommendedSeconds) return "10-20s recommended";
  const [min, max] = meta.recommendedSeconds;
  return `${Math.round(min)}-${Math.round(max)}s recommended`;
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

/**
 * True when a provider descriptor describes a user-configured API
 * provider rather than a built-in local engine.
 */
export function isApiProvider(provider?: ProviderDescriptor | null): boolean {
  return Boolean(provider && (provider.source === "api" || provider.kind === "openai-compatible"));
}

/**
 * Capability is a property of the installed weights. For local engines a
 * capability is offered when any installed variant is ready to run it,
 * because the backend resolves the matching sibling variant per job (for
 * example Qwen3 preset narration plus a ready cloning checkpoint). API
 * providers keep their advertised capabilities.
 */
export function providerSupportsCapability(
  provider: ProviderDescriptor | null | undefined,
  capability: string,
): boolean {
  if (!provider) return false;
  if (isApiProvider(provider) || !provider.variants?.length) {
    return Boolean(provider.capabilities?.includes(capability));
  }
  return provider.variants.some(
    (variant) =>
      Boolean(variant.ready ?? variant.installed) &&
      Boolean(variant.capabilities?.includes(capability)),
  );
}

/**
 * True when a provider ever declares a capability, whether or not its
 * weights are installed yet. Used for empty-state notices that must explain
 * the model and offer setup before any variant is ready.
 */
export function providerDeclaresCapability(
  provider: ProviderDescriptor | null | undefined,
  capability: string,
): boolean {
  if (!provider) return false;
  if (
    provider.capabilities?.includes(capability) ||
    provider.all_capabilities?.includes(capability)
  ) {
    return true;
  }
  return (provider.variants ?? []).some((variant) =>
    Boolean(variant.capabilities?.includes(capability)),
  );
}

/**
 * True when a local engine accepts a per-voice delivery direction prompt.
 * The backend flag is authoritative; variant/manifest data is the fallback.
 */
export function providerSupportsVoiceDirection(
  provider?: ProviderDescriptor | null,
): boolean {
  if (!provider || isApiProvider(provider)) return false;
  if (provider.supports_voice_direction) return true;
  if (provider.model_schema_summary?.direction_key) return true;
  if (provider.model_schema_summary?.capabilities?.supports_voice_direction) {
    return true;
  }
  if (provider.direction_key) return true;
  return (provider.variants ?? []).some(
    (variant) => variant.supports_clone_direction === true,
  );
}

export { providerSupportsVoiceMixer };

/**
 * The one provider-visibility rule for the Voices catalog: local engines
 * appear once at least one installed variant is supported by the installed
 * runtime, while API providers and engines without catalog variants stay
 * visible. Both the Voices page and every "Choose a Voice" popup use this
 * shared list.
 */
export function selectCatalogProviders(
  providers: ProviderDescriptor[],
): ProviderDescriptor[] {
  return providers.filter((provider) => {
    if (provider.source === "api" || provider.kind === "openai-compatible") {
      return true;
    }
    const variants = provider.variants ?? [];
    if (variants.length === 0) return true;
    return variants.some(
      (variant) => variant.installed && variant.runtime_family_blocked !== true,
    );
  });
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
 * Build the shared catalog payload for a voice created or selected by id
 * (for example a clone or designed voice returned by a studio). Keeping this
 * in one place prevents callers from drifting on provider, model or key
 * fields when selecting the newly created voice.
 */
export function buildVoicePayload(
  provider: ProviderDescriptor,
  voiceId: string,
  displayName: string,
): EnrichedVoiceItem {
  return {
    id: voiceId,
    key: makeVoiceKey(provider.id, voiceId),
    display_name: displayName || voiceId,
    gender: "neutral",
    language: "en-US",
    language_label: "English (US)",
    providerId: provider.id,
    providerName: formatProviderName(provider),
    providerKind: isApiProvider(provider) ? "openai-compatible" : "local",
    modelId: provider.default_model || "",
    accentLabel: "",
    isFavorite: false,
  };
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

/** Kokoro voice-id prefix -> canonical language code (audio.cpp). */
export const KOKORO_VOICE_LANGUAGE: Record<string, string> = {
  af: "en-us",
  am: "en-us",
  bf: "en-gb",
  bm: "en-gb",
  ef: "es",
  em: "es",
  ff: "fr",
  hf: "hi",
  hm: "hi",
  if: "it",
  im: "it",
  jf: "ja",
  jm: "ja",
  pf: "pt-br",
  pm: "pt-br",
  zf: "zh",
  zm: "zh",
};

export function kokoroVoiceLanguageCode(voiceId: string): string {
  return KOKORO_VOICE_LANGUAGE[String(voiceId || "").trim().toLowerCase().slice(0, 2)] || "";
}

export function normalizeKokoroLanguage(language: string): string {
  const raw = String(language || "").trim().toLowerCase().replace(/_/g, "-");
  if (!raw) return "en-us";
  if (raw === "en" || raw === "en-us") return "en-us";
  if (raw === "en-gb") return "en-gb";
  if (raw === "pt" || raw === "pt-br") return "pt-br";
  return raw.split("-")[0];
}

/**
 * Return a human-readable warning when an explicit language does not match
 * the first voice of a Kokoro mix. audio.cpp uses the first voice to choose
 * the phonemizer language.
 */
export function kokoroMixLanguageWarning(
  entries: [string, number][],
  language: string,
): string | null {
  const valid = entries.filter(([id, w]) => Boolean(id) && Number.isFinite(w) && w > 0);
  if (valid.length === 0) return null;
  const firstVoice = valid[0][0];
  const actual = kokoroVoiceLanguageCode(firstVoice);
  const expected = normalizeKokoroLanguage(language);
  if (!actual || actual === expected) return null;
  const matching = valid.find(([id]) => kokoroVoiceLanguageCode(id) === expected);
  return matching
    ? `The first voice ${firstVoice} (${actual}) sets the language. Move a ${expected} voice such as ${matching[0]} first or change the narrator language.`
    : `The first voice ${firstVoice} (${actual}) does not match ${expected}. Put a matching voice first or change the language.`;
}

/**
 * Build the native audio.cpp Kokoro blend expression from `[voiceId, weight]`
 * entries: ``voiceA(w1)+voiceB(w2)`` with weights normalized by their sum.
 */
export function buildKokoroFormula(entries: [string, number][]): string {
  const valid = entries.filter(([id, w]) => Boolean(id) && Number.isFinite(w) && w > 0);
  if (valid.length === 0) return "";
  const total = valid.reduce((acc, [, w]) => acc + w, 0);
  if (total <= 0) return "";
  const formatWeight = (value: number) =>
    value.toFixed(6).replace(/0+$/, "").replace(/\.$/, "") || "0";
  return valid
    .map(([id, w]) => `${id}(${formatWeight(w / total)})`)
    .join("+");
}

/**
 * Check whether a voice matches a selected language filter (exact ISO or base prefix).
 */
export function voiceMatchesLanguage(voice: VoiceCatalogItem, langFilter: string): boolean {
  const rawTarget = langFilter.trim();
  if (!rawTarget || rawTarget.toLowerCase() === "all") return true;
  const target = normalizeLanguageCode(rawTarget).toLowerCase();
  const targetBase = languageBaseKey(rawTarget).toLowerCase();

  const candidates =
    Array.isArray(voice.languages) && voice.languages.length > 0
      ? voice.languages
      : [voice.language || "en-US"];

  return candidates.some((c) => {
    const norm = normalizeLanguageCode(c).toLowerCase();
    if (!norm) return false;
    if (norm === target) return true;
    if (target.includes("-")) {
      return norm === targetBase;
    }
    return norm.split("-")[0] === targetBase;
  });
}

/**
 * Build enriched custom Kokoro voice profile items from stored profiles.
 * Custom mixes ignore any stored language in the web UI and inherit the
 * provider's supported language set for filtering.
 */
export function buildKokoroProfileItems(
  profiles: Record<string, KokoroProfileEntry>,
  favoriteKeys: ReadonlySet<string>,
  displayName: string,
  modelId: string,
  supportedLanguageCodes: string[] = []
): EnrichedVoiceItem[] {
  return Object.entries(profiles)
    .filter(([, entry]) => (entry.provider || "kokoro").toLowerCase() === "kokoro")
    .map(([name, entry]) => {
      const pairs = Array.isArray(entry.voices) ? entry.voices : [];
      const formula = buildKokoroFormula(pairs);
      const voiceId = `profile:${name}`;
      const key = makeVoiceKey("kokoro", voiceId);
      const summary = pairs
        .slice(0, 3)
        .map(([v]) => v)
        .join(" + ");
      return {
        id: voiceId,
        display_name: name,
        language: "",
        language_label: "",
        ...(supportedLanguageCodes.length > 0 ? { languages: supportedLanguageCodes } : {}),
        gender: "Mixed",
        tags: ["custom", "profile", "kokoro", summary],
        key,
        providerId: "kokoro",
        providerName: displayName,
        providerKind: "local",
        modelId,
        accentLabel: `${pairs.length} ${pairs.length === 1 ? "voice" : "voices"}`,
        isFavorite: favoriteKeys.has(key),
        isProfile: true,
        profileName: name,
        formula,
        voiceCount: pairs.length,
      };
    });
}

/**
 * Engines that clone from a reference recording advertise this placeholder
 * voice entry. It is a notice, never a selectable voice, and must never count
 * toward a model's voice total.
 */
export const PLACEHOLDER_VOICE_NAME = "Reference Voice Required";

/**
 * True when a catalog voice entry is the "Reference Voice Required"
 * placeholder rather than a real preset voice.
 */
export function isPlaceholderVoice(
  voice: Pick<VoiceCatalogItem, "id" | "display_name"> | null | undefined
): boolean {
  if (!voice) return false;
  const name = (voice.display_name || voice.id || "").trim();
  return name.toLowerCase() === PLACEHOLDER_VOICE_NAME.toLowerCase();
}

export type VoiceNoticeKind = "none" | "missing_preset" | "no_preset";

export interface ProviderVoiceNotice {
  kind: VoiceNoticeKind;
  /** True when at least one installed weights variant is ready to run. */
  isSetUp: boolean;
  /** True when the model can design a voice right now. */
  canDesign: boolean;
  /** True when the model can clone a voice right now. */
  canClone: boolean;
  /** The missing preset-voices variant, when built-in rows are unavailable. */
  missingPresetVariantId: string;
  missingPresetName: string;
  hasPresetRows: boolean;
  hasCloneRows: boolean;
  hasDesignRows: boolean;
  /** True when built-in preset rows must be hidden until that variant exists. */
  hidePresetRows: boolean;
}

function variantIsReady(variant: {
  ready?: boolean;
  installed?: boolean;
}): boolean {
  return Boolean(variant.ready ?? variant.installed);
}

/**
 * One source of truth for the empty-state notice shown under a provider in
 * the Voices catalog. It accounts for preset, cloning and design capabilities
 * from the weights actually installed, so models such as VoxCPM and Breeze
 * offer both design and clone, Qwen3 explains its separate preset checkpoint,
 * and clone-only engines keep the clone/setup copy.
 */
export function providerVoiceNotice(
  provider: ProviderDescriptor,
): ProviderVoiceNotice {
  const isApi = isApiProvider(provider);
  const variants = provider.variants ?? [];
  const isSetUp =
    isApi || variants.length === 0 || variants.some(variantIsReady);
  const canDesign = providerSupportsCapability(provider, "voice_design");
  const canClone = providerSupportsCapability(provider, "voice_cloning");
  const declaresDesign = providerDeclaresCapability(provider, "voice_design");
  const declaresClone = providerDeclaresCapability(provider, "voice_cloning");

  const presetVariants = !isApi
    ? variants.filter((variant) =>
        (variant.capabilities ?? []).includes("preset_voices"),
      )
    : [];
  const missingPreset =
    presetVariants.length > 0 && !presetVariants.some(variantIsReady)
      ? presetVariants[0]
      : null;

  const voiceIds = (provider.voices ?? [])
    .filter((voice) => !isPlaceholderVoice(voice))
    .map((voice) => voice.id);
  const hasCloneRows = voiceIds.some((id) => id.startsWith("clone:"));
  const hasDesignRows = voiceIds.some((id) => id.startsWith("design:"));
  const hasPresetRows =
    !missingPreset &&
    voiceIds.some((id) => !id.startsWith("clone:") && !id.startsWith("design:"));

  let kind: VoiceNoticeKind = "none";
  if (missingPreset) {
    kind = "missing_preset";
  } else if (
    (declaresDesign || declaresClone) &&
    !hasPresetRows &&
    !hasCloneRows &&
    !hasDesignRows
  ) {
    kind = "no_preset";
  }

  return {
    kind,
    isSetUp,
    canDesign,
    canClone,
    missingPresetVariantId: missingPreset?.id ?? "",
    missingPresetName: missingPreset?.name || "the preset voices model",
    hasPresetRows,
    hasCloneRows,
    hasDesignRows,
    hidePresetRows: missingPreset !== null,
  };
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

    // Placeholder entries ("Reference Voice Required") describe an engine
    // that needs a clone, so they are dropped before anything is counted:
    // a model with no real voices reports totalVoices === 0.
    const rawVoices = (provider.voices ?? []).filter(
      (voice) => !isPlaceholderVoice(voice)
    );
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
        variantId: v.variant_id || undefined,
        voiceModelId: v.model_id || undefined,
        accentLabel: deriveAccentLabel(v),
        isFavorite: favoriteKeys.has(key),
      };
    });

    const kokoroSupportedCodes =
      provider.id === "kokoro"
        ? Array.from(
            new Set([
              ...(provider.supported_languages ?? []).map((l) => l.code).filter(Boolean),
              ...rawVoices.map((v) => v.language).filter(Boolean),
            ])
          )
        : [];
    const profileItems =
      provider.id === "kokoro"
        ? buildKokoroProfileItems(
            kokoroProfiles,
            favoriteKeys,
            displayName,
            modelId,
            kokoroSupportedCodes
          )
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

    // Voices keep the existing language-category order and are further split
    // by gender (for example American English female, American English male,
    // British English female, British English male), sorting alphabetically
    // inside each language + gender category. Custom mixes keep their stored
    // order above the model voices.
    const profileVoices = matched.filter((voice) => voice.isProfile);
    const modelVoices = matched.filter((voice) => !voice.isProfile);
    const voiceLanguageCategory = (voice: EnrichedVoiceItem) => {
      const rawLabel = (voice.language_label || "").trim();
      const labelLower = rawLabel.toLowerCase();
      if (labelLower.startsWith("cloned")) return "cloned voice";
      if (labelLower.includes("designed voice")) return "designed voice";
      if (rawLabel && labelLower !== "api" && labelLower !== "built-in") {
        return labelLower;
      }
      const rawLanguage =
        voice.language ||
        (Array.isArray(voice.languages) && voice.languages.length > 0
          ? voice.languages[0]
          : "") ||
        "";
      return (
        normalizeLanguageCode(rawLanguage) ||
        normalizeLanguageCode(rawLabel) ||
        "__other__"
      );
    };
    const voiceGenderCategory = (voice: EnrichedVoiceItem) =>
      String(voice.gender || "Neutral").trim().toLowerCase() || "neutral";
    const voiceCategoryKey = (voice: EnrichedVoiceItem) =>
      `${voiceLanguageCategory(voice)}::${voiceGenderCategory(voice)}`;
    const categoryOrder = new Map<string, number>();
    for (const voice of modelVoices) {
      const category = voiceCategoryKey(voice);
      if (!categoryOrder.has(category)) {
        categoryOrder.set(category, categoryOrder.size);
      }
    }
    modelVoices.sort(
      (a, b) =>
        (categoryOrder.get(voiceCategoryKey(a)) ?? 0) -
          (categoryOrder.get(voiceCategoryKey(b)) ?? 0) ||
        compareAlphabetical(a.display_name || a.id, b.display_name || b.id) ||
        compareAlphabetical(a.id, b.id),
    );
    const orderedVoices = [...profileVoices, ...modelVoices];

    if (
      orderedVoices.length > 0 ||
      (!q && !favoritesOnly && langFilter === "all" && genderFilter === "all")
    ) {
      groups.push({
        provider,
        displayName,
        kind: isApi ? "openai-compatible" : "local",
        voices: orderedVoices,
        totalVoices: combinedItems.length,
      });
    }
  }

  groups.sort(
    (a, b) =>
      compareAlphabetical(a.displayName, b.displayName) ||
      compareAlphabetical(a.provider.id, b.provider.id),
  );
  return groups;
}

/**
 * Collect one language option per canonical base language across all available
 * providers. Regional variants (en-US/en-GB) and short codes (en) collapse to
 * the same filter choice so equivalent languages never appear twice.
 */
export function extractAvailableLanguages(
  providers: ProviderDescriptor[],
  fallbackLabels: Record<string, string> = {},
): { code: string; label: string }[] {
  const entries = new Map<string, { label: string; generic: boolean }>();
  for (const provider of providers) {
    if (provider.enabled === false) continue;
    for (const option of providerLanguageOptions(
      provider,
      "",
      fallbackLabels,
    )) {
      const normalized = normalizeLanguageCode(option.code);
      const base = languageBaseKey(option.code);
      if (!normalized || !base || base === "na") continue;
      const generic = !normalized.includes("-");
      const canonicalLabel =
        fallbackLabels[base] || fallbackLabels[normalized] || "";
      const label = canonicalLabel || option.label || formatLanguageOption(base);
      const existing = entries.get(base);
      if (!existing) {
        entries.set(base, { label, generic });
      } else if (!fallbackLabels[base] && !existing.generic && generic) {
        entries.set(base, { label, generic });
      }
    }
    const voiceSupportsMultilingual = (provider.voices ?? []).some((voice) => {
      if (normalizeLanguageCode(voice.language) === "na") return true;
      return (
        Array.isArray(voice.languages) &&
        voice.languages.some((code) => normalizeLanguageCode(code) === "na")
      );
    });
    const declaredMultilingual = (provider.supported_languages ?? []).some(
      (item) => normalizeLanguageCode(item.code) === "na",
    );
    if ((voiceSupportsMultilingual || declaredMultilingual) && !entries.has("na")) {
      entries.set("na", {
        label: fallbackLabels.na || "Multilingual",
        generic: true,
      });
    }
  }
  return Array.from(entries.entries())
    .map(([code, entry]) => ({ code, label: entry.label }))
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
