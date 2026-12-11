/**
 * Engine and provider license terms, defined once for the first-use
 * acceptance dialog and the Settings licenses list.
 *
 * Research notes, official sources and dates live in
 * `docs/licensing-and-terms.md`. When a license changes, bump the
 * `acceptanceKey`: users then see the dialog again before first use.
 * Engines whose terms need no acceptance (permissive licenses with no
 * use restrictions) carry `requiresAcceptance: false` and are listed
 * for attribution/review only.
 */

export interface EngineLicenseInfo {
  /** Provider id as used by the voice catalog. */
  engineId: string;
  engineName: string;
  licenseName: string;
  licenseUrl: string;
  /** Versioned key stored in the `accepted_engine_licenses` setting. */
  acceptanceKey: string;
  requiresAcceptance: boolean;
  /** Short plain-language summary shown in the dialog. */
  summary: string;
  /** Use-based restrictions the user must honour, if any. */
  restrictions: string[];
}

export const ENGINE_LICENSES: EngineLicenseInfo[] = [
  {
    engineId: "supertonic",
    engineName: "Supertonic 3",
    licenseName: "BigScience OpenRAIL-M License (model) / MIT (sample code)",
    licenseUrl:
      "https://huggingface.co/supertone-oss-archive/supertonic-3/raw/main/LICENSE",
    acceptanceKey: "supertonic:openrail-m-2022-08-18",
    requiresAcceptance: true,
    summary:
      "Supertonic's sample code is MIT licensed. The model weights are under the OpenRAIL-M license: commercial use is allowed royalty-free, and generated audio is yours to use, but the license comes with use-based restrictions you must accept before using this engine.",
    restrictions: [
      "Do not use the model for unlawful purposes, to harm minors, or to generate verifiably false information intended to harm others.",
      "Do not use it to defame or harass people, or to impersonate anyone without their consent.",
      "Content placed in public contexts without an intelligible disclaimer that it is machine generated is restricted.",
      "Do not use it for fully automated decisions with legal effect on individuals, discrimination, medical advice, or justice/law-enforcement profiling.",
    ],
  },
  {
    engineId: "kokoro",
    engineName: "Kokoro-82M",
    licenseName: "Apache License 2.0 (weights and code)",
    licenseUrl: "https://huggingface.co/hexgrad/Kokoro-82M",
    acceptanceKey: "kokoro:apache-2.0",
    requiresAcceptance: false,
    summary:
      "Kokoro's weights and code are Apache-2.0: commercial use, modification and redistribution are allowed with attribution and retention of the license notice. No acceptance step is required.",
    restrictions: [],
  },
];

/** Official terms for the preset API providers Abogen can connect to.
 *  The user contracts with each provider directly using their own key;
 *  these links are shown so the terms are reviewable in-app. */
export const API_PROVIDER_TERMS: { name: string; terms: string; url: string }[] = [
  { name: "OpenAI-compatible endpoints", terms: "Provider terms (varies by endpoint)", url: "https://openai.com/policies/terms-of-use" },
  { name: "ElevenLabs", terms: "ElevenLabs Terms of Service", url: "https://elevenlabs.io/terms-of-use" },
  { name: "Microsoft Azure Speech", terms: "Microsoft Services Agreement / Azure terms", url: "https://www.microsoft.com/en-us/servicesagreement" },
  { name: "Google Cloud Text-to-Speech", terms: "Google Cloud Terms of Service", url: "https://cloud.google.com/terms" },
  { name: "Google AI Studio (Gemini)", terms: "Gemini API Additional Terms of Service", url: "https://ai.google.dev/gemini-api/terms" },
  { name: "Cartesia", terms: "Cartesia Terms of Service", url: "https://www.cartesia.ai/legal/terms" },
  { name: "Deepgram", terms: "Deepgram Terms of Service", url: "https://deepgram.com/terms" },
];

export function licenseInfoForEngine(providerId: string): EngineLicenseInfo | undefined {
  return ENGINE_LICENSES.find((info) => info.engineId === providerId);
}

/** Accepted acceptance keys from the shared settings store value. */
export function acceptedLicenseKeys(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

/** True when selecting this engine must stop for first-use acceptance. */
export function requiresLicenseAcceptance(
  providerId: string,
  acceptedValue: unknown,
): EngineLicenseInfo | null {
  const info = licenseInfoForEngine(providerId);
  if (!info || !info.requiresAcceptance) return null;
  return acceptedLicenseKeys(acceptedValue).includes(info.acceptanceKey) ? null : info;
}
