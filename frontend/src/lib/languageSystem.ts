import type { LanguageItem, ProviderDescriptor } from "../api/types";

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
  nativeName?: string;
}

interface RawLanguageEntry {
  code?: string;
  label?: string;
  native_name?: string;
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
const MULTILINGUAL_COUNT_PATTERN = /^\d+\+?\s*languages?$/i;

/** Full English language names mapped to canonical ISO codes. */
const LANGUAGE_NAME_ALIASES: Record<string, string> = {
  english: "en",
  "american english": "en-US",
  "british english": "en-GB",
  spanish: "es",
  french: "fr",
  german: "de",
  italian: "it",
  japanese: "ja",
  korean: "ko",
  portuguese: "pt",
  "brazilian portuguese": "pt-BR",
  russian: "ru",
  arabic: "ar",
  hindi: "hi",
  turkish: "tr",
  chinese: "zh",
  mandarin: "zh",
  "mandarin chinese": "zh",
  cantonese: "yue",
  dutch: "nl",
  polish: "pl",
  swedish: "sv",
  ukrainian: "uk",
  vietnamese: "vi",
  indonesian: "id",
  czech: "cs",
  danish: "da",
  finnish: "fi",
  greek: "el",
  hungarian: "hu",
  norwegian: "no",
  "norwegian bokmal": "nb",
  romanian: "ro",
  slovak: "sk",
  slovenian: "sl",
  bulgarian: "bg",
  croatian: "hr",
  serbian: "sr",
  estonian: "et",
  latvian: "lv",
  lithuanian: "lt",
  hebrew: "he",
  malay: "ms",
  swahili: "sw",
  thai: "th",
  persian: "fa",
  farsi: "fa",
  urdu: "ur",
  bengali: "bn",
  tamil: "ta",
  burmese: "my",
  khmer: "km",
  lao: "lo",
  tagalog: "tl",
  filipino: "tl",
  catalan: "ca",
  belarusian: "be",
  georgian: "ka",
  macedonian: "mk",
  nepali: "ne",
  punjabi: "pa",
};

/** Canonical human-readable labels mirroring backend ``LANGUAGE_LABELS``. */
export const LANGUAGE_LABELS: Record<string, string> = {
  na: "Multilingual",
  en: "English",
  "en-US": "American English",
  "en-GB": "British English",
  ar: "Arabic",
  arb: "Standard Arabic",
  "ar-AE": "Arabic (UAE)",
  "ar-SA": "Arabic (Saudi Arabia)",
  "ar-MSA": "Modern Standard Arabic",
  es: "Spanish",
  "es-ES": "Spanish (Spain)",
  "es-MX": "Spanish (Mexico)",
  fr: "French",
  "fr-FR": "French",
  de: "German",
  it: "Italian",
  ja: "Japanese",
  zh: "Chinese",
  "zh-CN": "Mandarin Chinese",
  "zh-TW": "Traditional Chinese",
  "zh-HK": "Cantonese",
  "zh-Sichuan": "Sichuanese Chinese",
  pt: "Portuguese",
  "pt-PT": "Portuguese",
  "pt-BR": "Brazilian Portuguese",
  hi: "Hindi",
  ko: "Korean",
  nl: "Dutch",
  pl: "Polish",
  ru: "Russian",
  sv: "Swedish",
  tr: "Turkish",
  uk: "Ukrainian",
  vi: "Vietnamese",
  id: "Indonesian",
  ms: "Malay",
  th: "Thai",
  cs: "Czech",
  da: "Danish",
  fi: "Finnish",
  el: "Greek",
  hu: "Hungarian",
  nb: "Norwegian Bokmal",
  no: "Norwegian",
  ro: "Romanian",
  sk: "Slovak",
  bg: "Bulgarian",
  ca: "Catalan",
  hr: "Croatian",
  lt: "Lithuanian",
  lv: "Latvian",
  sl: "Slovenian",
  sr: "Serbian",
  bn: "Bengali",
  ta: "Tamil",
  ur: "Urdu",
  fa: "Persian",
  he: "Hebrew",
  et: "Estonian",
  my: "Burmese",
  km: "Khmer",
  lo: "Lao",
  tl: "Tagalog",
  fil: "Filipino",
  sw: "Swahili",
  yue: "Cantonese",
  be: "Belarusian",
  ka: "Georgian",
  mk: "Macedonian",
  ne: "Nepali",
  pa: "Punjabi",
};

const ZH_DIALECT_LABELS: Record<string, string> = {
  anhui: "Anhui Chinese",
  fujian: "Fujian Chinese",
  gansu: "Gansu Chinese",
  guizhou: "Guizhou Chinese",
  hebei: "Hebei Chinese",
  henan: "Henan Chinese",
  hubei: "Hubei Chinese",
  hunan: "Hunan Chinese",
  jiangxi: "Jiangxi Chinese",
  liaoning: "Liaoning Chinese",
  minnan: "Minnan Chinese",
  ningxia: "Ningxia Chinese",
  shaanxi: "Shaanxi Chinese",
  shandong: "Shandong Chinese",
  shanghai: "Shanghainese Chinese",
  shanxi: "Shanxi Chinese",
  sichuan: "Sichuanese Chinese",
  tianjin: "Tianjin Chinese",
  wenzhou: "Wenzhou Chinese",
  wu: "Wu Chinese",
  yunnan: "Yunnan Chinese",
};

export const LANGUAGE_DEFAULT_COUNTRY: Record<string, string> = {
  na: "na",
  auto: "na",
  en: "us",
  "en-US": "us",
  "en-GB": "gb",
  es: "es",
  "es-ES": "es",
  "es-MX": "mx",
  fr: "fr",
  "fr-FR": "fr",
  de: "de",
  it: "it",
  pt: "pt",
  "pt-PT": "pt",
  "pt-BR": "br",
  zh: "cn",
  "zh-CN": "cn",
  "zh-TW": "tw",
  "zh-HK": "hk",
  "zh-Sichuan": "cn",
  yue: "hk",
  ja: "jp",
  ko: "kr",
  hi: "in",
  pa: "in",
  ta: "in",
  bn: "bd",
  ur: "pk",
  ne: "np",
  be: "by",
  ka: "ge",
  mk: "mk",
  sr: "rs",
  hr: "hr",
  sl: "si",
  sk: "sk",
  cs: "cz",
  et: "ee",
  lt: "lt",
  lv: "lv",
  bg: "bg",
  ro: "ro",
  hu: "hu",
  el: "gr",
  he: "il",
  fa: "ir",
  ar: "sa",
  "ar-SA": "sa",
  "ar-AE": "ae",
  "ar-MSA": "sa",
  tr: "tr",
  uk: "ua",
  ru: "ru",
  pl: "pl",
  nl: "nl",
  sv: "se",
  da: "dk",
  fi: "fi",
  no: "no",
  nb: "no",
  id: "id",
  ms: "my",
  th: "th",
  vi: "vn",
  my: "mm",
  km: "kh",
  lo: "la",
  tl: "ph",
  fil: "ph",
  sw: "ke",
  ca: "es",
  arb: "sa",
  arz: "eg",
  ary: "ma",
  aeb: "tn",
  arq: "dz",
  aao: "dz",
  af: "za",
  zu: "za",
  xh: "za",
  sq: "al",
  am: "et",
  hy: "am",
  az: "az",
  bs: "ba",
  is: "is",
  ga: "ie",
  kk: "kz",
  ky: "kg",
  mn: "mn",
  ps: "af",
  si: "lk",
  so: "so",
  uz: "uz",
  mt: "mt",
  lb: "lu",
  yo: "ng",
  ig: "ng",
  ha: "ng",
  cmn: "cn",
};

/** Single canonical popularity ordering shared by ModelsPage, LanguageSelect, and LanguageBadgeList. */
const POPULAR_LANGUAGE_RANK = new Map<string, number>([
  ["all", -1],
  ["na", 0],
  ["en", 1],
  ["en-us", 1],
  ["en-gb", 2],
  ["zh", 3],
  ["es", 4],
  ["fr", 5],
  ["de", 6],
  ["it", 7],
  ["pt", 8],
  ["pt-br", 8],
  ["ja", 9],
  ["ko", 10],
  ["ar", 11],
  ["arb", 11],
  ["hi", 12],
  ["ru", 13],
  ["tr", 14],
  ["nl", 15],
  ["pl", 16],
  ["uk", 17],
  ["vi", 18],
  ["id", 19],
  ["th", 20],
  ["sv", 21],
  ["da", 22],
  ["fi", 23],
  ["no", 24],
  ["cs", 25],
  ["el", 26],
  ["he", 27],
  ["hu", 28],
  ["ro", 29],
  ["yue", 30],
  ["fil", 31],
  ["tl", 31],
]);

/** Compare two language items putting major world languages first, then alphabetical. */
export function compareLanguagesByPopularity(
  a: { code: string; label: string },
  b: { code: string; label: string },
): number {
  const codeA = a.code.toLowerCase();
  const codeB = b.code.toLowerCase();
  const rankA = POPULAR_LANGUAGE_RANK.get(codeA) ?? POPULAR_LANGUAGE_RANK.get(languageBaseKey(codeA)) ?? 1000;
  const rankB = POPULAR_LANGUAGE_RANK.get(codeB) ?? POPULAR_LANGUAGE_RANK.get(languageBaseKey(codeB)) ?? 1000;
  if (rankA !== rankB) return rankA - rankB;
  return a.label.localeCompare(b.label, undefined, { sensitivity: "base" });
}

/**
 * Normalize one language code or English language name.
 * Returns an empty string for unrecognized non-code values.
 */
export function normalizeLanguageCode(raw?: string | null): string {
  const original = String(raw ?? "").trim();
  if (!original) return "";
  const lowerRaw = original.toLowerCase();
  if (
    lowerRaw === "auto" ||
    lowerRaw === "na" ||
    lowerRaw === "multilingual" ||
    MULTILINGUAL_COUNT_PATTERN.test(lowerRaw)
  ) {
    return "na";
  }
  const alias = LANGUAGE_NAME_ALIASES[lowerRaw];
  if (alias) return alias;
  const text = original.replace(/_/g, "-");
  const lower = text.toLowerCase();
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
    // Preserve OmniVoice exact IDs (e.g. ``fil`` / ``arb``) when declared directly.
    const chosenCode =
      rawCode.toLowerCase() === "fil" || rawCode.toLowerCase() === "arb"
        ? rawCode.toLowerCase()
        : normalized;
    const dedupeKey = chosenCode.toLowerCase();
    if (seen.has(dedupeKey)) continue;
    seen.add(dedupeKey);
    const providedLabel = String(entry.label ?? "").trim();
    const hasUsefulLabel =
      Boolean(providedLabel) &&
      providedLabel.toLowerCase() !== rawCode.toLowerCase() &&
      providedLabel.toLowerCase() !== chosenCode.toLowerCase();
    options.push({
      code: chosenCode,
      label:
        (hasUsefulLabel ? providedLabel : "") ||
        fallbackLabelFor(rawCode, chosenCode, fallbackLabels) ||
        formatLanguageOption(chosenCode),
      ...(entry.native_name ? { nativeName: entry.native_name } : {}),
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

const EQUIVALENT_BASE_GROUPS: Record<string, string> = {
  arb: "ar",
  ar: "ar",
  fil: "tl",
  tl: "tl",
  nb: "no",
  nn: "no",
  no: "no",
};

/** Canonical equivalence key so ``ar``/``arb``, ``tl``/``fil``, ``no``/``nb`` match across engines. */
export function languageEquivalenceKey(code: string | null | undefined): string {
  const raw = String(code ?? "").trim().toLowerCase();
  if (!raw) return "";
  if (raw === "arb" || raw === "fil") return EQUIVALENT_BASE_GROUPS[raw] ?? raw;
  const base = languageBaseKey(raw) || raw;
  return EQUIVALENT_BASE_GROUPS[base] ?? base;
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
  const rawLower = rawCurrent.toLowerCase();
  const wanted =
    rawLower === "fil" || rawLower === "arb"
      ? rawLower
      : normalizeLanguageCode(rawCurrent) || rawLower;
  if (options.length === 0) return wanted;
  if (wanted) {
    const exact = options.find((option) => {
      const normalized = normalizeLanguageCode(option.code);
      return (
        option.code.trim().toLowerCase() === rawLower ||
        option.code.trim().toLowerCase() === wanted.toLowerCase() ||
        normalized.toLowerCase() === wanted.toLowerCase()
      );
    });
    if (exact) return exact.code;

    const base = languageBaseKey(wanted);
    if (base && base !== "na") {
      const equivBase = EQUIVALENT_BASE_GROUPS[base] ?? base;
      const sameBase = options.filter((option) => {
        const optBase = languageBaseKey(option.code);
        return (EQUIVALENT_BASE_GROUPS[optBase] ?? optBase) === equivBase;
      });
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

export interface LanguageDisplayItem {
  code: string;
  label: string;
  country: string;
  multilingual: boolean;
  dialectsCount?: number;
  nativeName?: string;
}

/** Single canonical country-flag key resolver shared with VoiceIcons. */
export function lookupCountryForCode(code: string): string {
  if (!code || code === "na") return "na";
  if (LANGUAGE_DEFAULT_COUNTRY[code]) return LANGUAGE_DEFAULT_COUNTRY[code]!;
  const lower = code.toLowerCase();
  for (const [k, v] of Object.entries(LANGUAGE_DEFAULT_COUNTRY)) {
    if (k.toLowerCase() === lower) return v;
  }
  const base = code.split("-")[0] ?? "";
  if (LANGUAGE_DEFAULT_COUNTRY[base]) return LANGUAGE_DEFAULT_COUNTRY[base]!;
  const parts = code.split("-");
  if (parts.length > 1 && parts[1] && parts[1].length === 2) {
    return parts[1].toLowerCase();
  }
  return "na";
}

function lookupDisplayLabel(code: string, raw: string): string {
  if (LANGUAGE_LABELS[code]) return LANGUAGE_LABELS[code]!;
  const lower = code.toLowerCase();
  for (const [k, v] of Object.entries(LANGUAGE_LABELS)) {
    if (k.toLowerCase() === lower) return v;
  }
  if (lower.startsWith("zh-")) {
    const sub = lower.split("-", 2)[1] ?? "";
    if (ZH_DIALECT_LABELS[sub]) return ZH_DIALECT_LABELS[sub]!;
  }
  try {
    const names = new Intl.DisplayNames(["en"], { type: "language" });
    const display = names.of(code);
    if (display && display.toLowerCase() !== lower) {
      return display;
    }
  } catch {
    // Fallback below
  }
  const base = code.split("-")[0] ?? "";
  if (LANGUAGE_LABELS[base]) {
    if (code.includes("-")) {
      return `${LANGUAGE_LABELS[base]} (${code.split("-").slice(1).join("-")})`;
    }
    return LANGUAGE_LABELS[base]!;
  }
  return raw.length > 3 ? raw : code.toUpperCase();
}

/**
 * Resolve any raw language value (ISO code, regional tag, English name,
 * dialect tag, or descriptive string like "600+ languages") into a full
 * human-readable label and flag country key.
 */
export function resolveLanguageDisplay(
  raw?: string | null,
): LanguageDisplayItem | null {
  const text = String(raw ?? "").trim();
  if (!text) return null;
  const lower = text.toLowerCase();
  if (MULTILINGUAL_COUNT_PATTERN.test(lower)) {
    return {
      code: "na",
      label: text,
      country: "na",
      multilingual: true,
    };
  }
  if (lower === "auto" || lower === "na" || lower === "multilingual") {
    return {
      code: "na",
      label: "Multilingual",
      country: "na",
      multilingual: true,
    };
  }
  if (lower === "zh dialects") {
    return {
      code: "zh",
      label: "Chinese (dialects)",
      country: "cn",
      multilingual: false,
    };
  }
  const normalized = normalizeLanguageCode(text);
  if (!normalized) {
    return {
      code: lower,
      label: text,
      country: "na",
      multilingual: lower.includes("language"),
    };
  }
  return {
    code: normalized,
    label: lookupDisplayLabel(normalized, text),
    country: lookupCountryForCode(normalized),
    multilingual: normalized === "na",
  };
}

/**
 * Resolve a model's language list using backend-provided ``language_items``
 * when available, falling back cleanly to client-side normalization so full
 * language names and flags always render without raw 2-letter codes.
 */
export function resolveModelLanguages(
  rawLanguages?: string[] | null,
  languageItems?: LanguageItem[] | null,
): LanguageDisplayItem[] {
  if (Array.isArray(languageItems) && languageItems.length > 0) {
    return languageItems
      .filter((item) => Boolean(item && item.label))
      .map((item) => ({
        code: item.code || "na",
        label: item.label,
        country: item.country || lookupCountryForCode(item.code || "na"),
        multilingual: Boolean(item.multilingual || item.code === "na"),
        dialectsCount: item.dialects_count,
        nativeName: item.native_name,
      }));
  }
  const list = (rawLanguages ?? []).map((s) => String(s ?? "").trim()).filter(Boolean);
  const hasBaseZh = list.some((raw) => {
    const l = raw.toLowerCase().replace(/_/g, "-");
    return l === "zh" || l === "chinese" || l === "mandarin" || l === "zh-cn";
  });
  const items: LanguageDisplayItem[] = [];
  const seen = new Set<string>();
  let dialectsCount = 0;
  for (const raw of list) {
    const item = resolveLanguageDisplay(raw);
    if (!item) continue;
    const codeLower = item.code.toLowerCase();
    if (hasBaseZh && codeLower.startsWith("zh-")) {
      const sub = codeLower.split("-", 2)[1] ?? "";
      if (ZH_DIALECT_LABELS[sub] || (sub !== "cn" && sub !== "tw" && sub !== "hk")) {
        dialectsCount += 1;
        continue;
      }
    }
    const dedupeKey = codeLower === "na" ? `na:${item.label.toLowerCase()}` : codeLower;
    if (seen.has(dedupeKey)) continue;
    seen.add(dedupeKey);
    items.push(item);
  }
  if (dialectsCount > 0) {
    const zh = items.find((item) => item.code.toLowerCase() === "zh" || item.code.toLowerCase() === "zh-cn");
    if (zh) zh.dialectsCount = dialectsCount;
  }
  return items;
}

/**
 * Minimal multi-script search aliases for languages where users commonly type
 * alternative native script forms beyond the single backend ``native_name``.
 * Primary native names for all 646 languages come from backend
 * ``omnivoice_languages.tsv`` (``native_name``) with ``Intl.DisplayNames`` fallback.
 */
const MULTI_SCRIPT_SEARCH_ALIASES: Record<string, string> = {
  zh: "中文 普通话 简体中文 繁體中文 汉语",
  yue: "粵語 廣東話 粤语 广东话",
  arb: "العربية الفصحى العربية",
  ar: "العربية",
  ja: "日本語 にほんご",
  ko: "한국어 조선말",
  fil: "Filipino Tagalog",
  tl: "Tagalog Filipino",
  es: "Español Castellano",
  tr: "Türkçe",
  de: "Deutsch",
  fr: "Français",
  kab: "Taqbaylit",
};

const _nativeNameCache = new Map<string, string>();
const _searchTextCache = new Map<string, string>();

/**
 * Normalize text for case- and diacritic-insensitive matching across Latin and
 * non-Latin scripts (e.g. ``"Türkçe"`` -> ``"turkce"``, ``"Español"`` -> ``"espanol"``).
 */
export function foldSearchText(value: string): string {
  return String(value ?? "")
    .replace(/İ/g, "i")
    .replace(/I\u0307/g, "i")
    .replace(/ı/g, "i")
    .replace(/ß/g, "ss")
    .replace(/ł/g, "l")
    .replace(/Ł/g, "l")
    .replace(/ø/g, "o")
    .replace(/Ø/g, "o")
    .replace(/æ/g, "ae")
    .replace(/Æ/g, "ae")
    .replace(/œ/g, "oe")
    .replace(/Œ/g, "oe")
    .replace(/đ/g, "d")
    .replace(/Đ/g, "d")
    .replace(/ð/g, "d")
    .replace(/Ð/g, "d")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase();
}

/**
 * Return the native endonym(s) for a language code, preferring the backend-supplied
 * ``nativeName`` (from the 646-language catalog) and falling back to
 * ``Intl.DisplayNames([code], { type: "language" })``.
 */
export function nativeLanguageName(code: string, backendNativeName?: string): string {
  const raw = String(code ?? "").trim();
  const explicit = String(backendNativeName ?? "").trim();
  if (!raw) return explicit;
  const lower = raw.toLowerCase();
  const base = lower.split(/[-_]/)[0] ?? lower;
  const alias = MULTI_SCRIPT_SEARCH_ALIASES[lower] || MULTI_SCRIPT_SEARCH_ALIASES[base] || "";

  let cached = _nativeNameCache.get(lower);
  if (cached === undefined) {
    const parts: string[] = [];
    if (alias) parts.push(alias);
    if (typeof Intl !== "undefined" && typeof Intl.DisplayNames === "function") {
      for (const candidate of lower === base ? [lower] : [lower, base]) {
        try {
          const display = new Intl.DisplayNames([candidate], { type: "language" });
          const endonym = display.of(candidate);
          if (endonym && endonym.toLowerCase() !== candidate) {
            parts.push(endonym);
            break;
          }
        } catch {
          // Ignore unsupported BCP-47/ISO 639-3 locales.
        }
      }
    }
    cached = parts.join(" ").trim();
    _nativeNameCache.set(lower, cached);
  }
  if (explicit && !cached.toLowerCase().includes(explicit.toLowerCase())) {
    return cached ? `${explicit} ${cached}` : explicit;
  }
  return cached || explicit;
}

/**
 * Build a cached searchable string combining the English label, native endonym,
 * language code, and diacritic-folded forms so searching ``"Türkçe"``,
 * ``"turkce"``, ``"Turkish"``, ``"Аԥсшәа"``, or ``"tr"`` all match.
 */
export function languageSearchText(code: string, label: string, nativeName?: string): string {
  const key = `${code.toLowerCase()}|${label.toLowerCase()}|${(nativeName ?? "").toLowerCase()}`;
  const cached = _searchTextCache.get(key);
  if (cached !== undefined) return cached;
  const native = nativeLanguageName(code, nativeName);
  const raw = `${label} ${native} ${code}`.trim();
  const folded = foldSearchText(raw);
  const combined = folded !== raw.toLowerCase() ? `${raw} ${folded}` : raw;
  _searchTextCache.set(key, combined);
  return combined;
}

/** Match a user search query against a language's code, English name, and endonym. */
export function matchesLanguageQuery(
  query: string,
  code: string,
  label: string,
  nativeName?: string,
): boolean {
  const q = foldSearchText(query.trim());
  if (!q) return true;
  return foldSearchText(languageSearchText(code, label, nativeName)).includes(q);
}
