import type { ProviderDescriptor } from "../api/types";

/**
 * One shared language system for the whole frontend.
 *
 * Models publish their own language codes, which are not always identical:
 * Kokoro uses regional codes such as ``en-US`` and ``pt-BR`` while most
 * other engines use ``en`` and ``pt``. This module normalizes codes, builds
 * one provider-scoped option list and resolves the equivalent supported
 * language whenever the narrator provider changes. Unsupported languages
 * fall back to the provider's English option (or its first language), so a
 * stale language can never remain selected.
 */

export interface LanguageOption {
  code: string;
  label: string;
}

interface RawLanguageEntry {
  code?: string;
  label?: string;
}

/** ISO 639-2/legacy aliases mapped to the canonical base language code. */
const LANGUAGE_BASE_ALIASES: Record<string, string> = {
  eng: "en",
  spa: "es",
  fra: "fr",
  fre: "fr",
  deu: "de",
  ger: "de",
  ita: "it",
  jpn: "ja",
  kor: "ko",
  por: "pt",
  rus: "ru",
  ara: "ar",
  hin: "hi",
  tur: "tr",
  zho: "zh",
  chi: "zh",
  cmn: "zh",
  nld: "nl",
  dut: "nl",
  pol: "pl",
  swe: "sv",
  ukr: "uk",
  vie: "vi",
  ind: "id",
  in: "id",
  ces: "cs",
  cze: "cs",
  dan: "da",
  fin: "fi",
  ell: "el",
  gre: "el",
  hun: "hu",
  nor: "no",
  nb: "no",
  nn: "no",
  ron: "ro",
  rum: "ro",
  slk: "sk",
  slo: "sk",
  slv: "sl",
  bul: "bg",
  hrv: "hr",
  est: "et",
  lav: "lv",
  lit: "lt",
  heb: "he",
  iw: "he",
  msa: "ms",
  may: "ms",
  swa: "sw",
  tha: "th",
  fas: "fa",
  per: "fa",
  urd: "ur",
  ben: "bn",
  tam: "ta",
  mya: "my",
  bur: "my",
  khm: "km",
  lao: "lo",
  tgl: "tl",
  fil: "tl",
  ji: "yi",
};

const LANGUAGE_CODE_PATTERN = /^[a-z]{2,3}(?:-[a-z0-9]{2,8})*$/;

/**
 * Normalize one language code (trim, underscores, casing and aliases).
 * Returns an empty string for descriptive non-code values.
 */
export function normalizeLanguageCode(raw?: string | null): string {
  const text = String(raw ?? "").trim().replace(/_/g, "-");
  if (!text) return "";
  const lower = text.toLowerCase();
  if (lower === "auto" || lower === "na" || lower === "multilingual") return "na";
  if (!LANGUAGE_CODE_PATTERN.test(lower)) return "";
  const [first, ...rest] = lower.split("-");
  const base = LANGUAGE_BASE_ALIASES[first ?? ""] ?? first ?? "";
  if (!base) return "";
  if (rest.length === 0) return base;
  const regionParts = rest.map((part) =>
    part.length === 2 ? part.toUpperCase() : part,
  );
  return `${base}-${regionParts.join("-")}`;
}

/**
 * Canonical base language key used for cross-model equivalence matching
 * (``en-US``, ``en-GB`` and ``en`` all share the key ``en``).
 */
export function languageBaseKey(code?: string | null): string {
  const normalized = normalizeLanguageCode(code);
  if (!normalized || normalized === "na") return normalized;
  return normalized.split("-")[0] ?? normalized;
}

/** Friendly fallback label for a language code, e.g. "English (en-US)". */
export function formatLanguageOption(code: string): string {
  const normalized = normalizeLanguageCode(code) || code.trim();
  try {
    const names = new Intl.DisplayNames(["en"], { type: "language" });
    const display = names.of(normalized);
    if (display && display !== normalized) {
      return `${display} (${normalized})`;
    }
  } catch {
    // Fallback below
  }
  return normalized;
}

function fallbackLabelFor(
  rawCode: string,
  normalizedCode: string,
  fallbackLabels: Record<string, string>,
): string {
  const candidates = [
    rawCode.trim(),
    rawCode.trim().toLowerCase(),
    normalizedCode,
    normalizedCode.toLowerCase(),
    languageBaseKey(normalizedCode),
  ];
  for (const key of candidates) {
    if (key && fallbackLabels[key]) return fallbackLabels[key];
  }
  return "";
}

function labelsAsEntries(fallbackLabels: Record<string, string>): RawLanguageEntry[] {
  return Object.entries(fallbackLabels).map(([code, label]) => ({ code, label }));
}

function collectProviderEntries(
  provider: ProviderDescriptor | null | undefined,
  fallbackLabels: Record<string, string>,
): RawLanguageEntry[] {
  if (!provider) return labelsAsEntries(fallbackLabels);

  const supported = (provider.supported_languages ?? []).filter((item) =>
    Boolean(item && typeof item.code === "string" && item.code.trim()),
  );
  const concreteSupported = supported.filter(
    (item) => normalizeLanguageCode(item.code) !== "na",
  );
  if (concreteSupported.length > 0) return concreteSupported;
  if (supported.length > 0) {
    const fallbackEntries = labelsAsEntries(fallbackLabels);
    if (fallbackEntries.length > 0) return fallbackEntries;
    return supported;
  }

  const voiceEntries: RawLanguageEntry[] = [];
  for (const voice of provider.voices ?? []) {
    if (Array.isArray(voice.languages) && voice.languages.length > 0) {
      for (const code of voice.languages) {
        if (typeof code === "string" && code.trim()) voiceEntries.push({ code });
      }
    } else if (voice.language) {
      voiceEntries.push({ code: voice.language, label: voice.language_label });
    }
  }
  const concreteVoices = voiceEntries.filter(
    (entry) => normalizeLanguageCode(entry.code) !== "na",
  );
  if (concreteVoices.length > 0) return concreteVoices;
  const fallbackEntries = labelsAsEntries(fallbackLabels);
  if (fallbackEntries.length > 0) return fallbackEntries;
  if (voiceEntries.length > 0) return voiceEntries;
  return fallbackEntries;
}

function buildLanguageOptions(
  entries: RawLanguageEntry[],
  fallbackLabels: Record<string, string>,
): LanguageOption[] {
  const seen = new Set<string>();
  const options: LanguageOption[] = [];
  for (const entry of entries) {
    const rawCode = String(entry.code ?? "").trim();
    const normalized = normalizeLanguageCode(rawCode);
    if (!rawCode || !normalized) continue;
    const dedupeKey = normalized.toLowerCase();
    if (seen.has(dedupeKey)) continue;
    seen.add(dedupeKey);
    const providedLabel = String(entry.label ?? "").trim();
    const hasUsefulLabel =
      Boolean(providedLabel) &&
      providedLabel.toLowerCase() !== rawCode.toLowerCase() &&
      providedLabel.toLowerCase() !== normalized.toLowerCase();
    options.push({
      code: normalized,
      label:
        (hasUsefulLabel ? providedLabel : "") ||
        fallbackLabelFor(rawCode, normalized, fallbackLabels) ||
        formatLanguageOption(normalized),
    });
  }
  return options;
}

/**
 * The one provider-scoped language list shared by every language field,
 * voice studio and language filter. Only languages the provider declares
 * are included; an unsupported current value is never injected into it.
 */
export function providerLanguageOptions(
  provider: ProviderDescriptor | null | undefined,
  _currentLanguage = "",
  fallbackLabels: Record<string, string> = {},
): LanguageOption[] {
  void _currentLanguage;
  return buildLanguageOptions(
    collectProviderEntries(provider, fallbackLabels),
    fallbackLabels,
  );
}

/**
 * Resolve a desired language against one option list: exact code first,
 * then the equivalent base language, then the preferred default (English
 * when available, otherwise the first supported option).
 */
export function resolveLanguageOptionCode(
  options: LanguageOption[],
  currentLanguage: string,
): string {
  const rawCurrent = String(currentLanguage ?? "").trim();
  const wanted = normalizeLanguageCode(rawCurrent) || rawCurrent.toLowerCase();
  if (options.length === 0) return wanted;
  if (wanted) {
    const exact = options.find((option) => {
      const normalized = normalizeLanguageCode(option.code);
      return (
        normalized.toLowerCase() === wanted.toLowerCase() ||
        option.code.trim().toLowerCase() === rawCurrent.toLowerCase()
      );
    });
    if (exact) return exact.code;

    const base = languageBaseKey(wanted);
    if (base && base !== "na") {
      const sameBase = options.filter(
        (option) => languageBaseKey(option.code) === base,
      );
      if (sameBase.length > 0) {
        const generic = sameBase.find(
          (option) => !normalizeLanguageCode(option.code).includes("-"),
        );
        if (generic) return generic.code;
        return sameBase[0]!.code;
      }
    }
  }
  const english = options.find(
    (option) => languageBaseKey(option.code) === "en",
  );
  return (english ?? options[0]!).code;
}

/**
 * Resolve the stored language to the exact code the given provider accepts.
 * Equivalent languages are mapped (``en-US`` -> ``en`` and `en` -> `en-US`
 * for Kokoro) while unsupported languages fall back to the provider default.
 */
export function resolveProviderLanguage(
  provider: ProviderDescriptor | null | undefined,
  currentLanguage: string,
  fallbackLabels: Record<string, string> = {},
): string {
  const rawCurrent = String(currentLanguage ?? "").trim();
  const normalizedCurrent = normalizeLanguageCode(rawCurrent) || rawCurrent;
  if (!provider) return normalizedCurrent || "en-US";
  const options = providerLanguageOptions(provider, rawCurrent, fallbackLabels);
  if (options.length === 0) return normalizedCurrent || "en-US";
  return resolveLanguageOptionCode(options, rawCurrent) || normalizedCurrent || options[0]!.code;
}
