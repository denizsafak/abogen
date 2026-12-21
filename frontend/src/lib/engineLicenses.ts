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
  {
    engineId: "pocket_tts",
    engineName: "Pocket TTS",
    licenseName: "MIT (code) / CC-BY-4.0 (weights) + Kyutai Acceptable Use Policy",
    licenseUrl: "https://huggingface.co/kyutai/pocket-tts",
    acceptanceKey: "pocket_tts:cc-by-4.0-aup-2026",
    requiresAcceptance: true,
    summary:
      "Kyutai Pocket TTS weights are CC-BY-4.0 (code is MIT). Voice cloning weights are gated on Hugging Face and subject to Kyutai's Acceptable Use Policy.",
    restrictions: [
      "Do not clone or impersonate any real person's voice without their explicit, lawful consent.",
      "Do not use generated audio for deception, fraud, misinformation, or disinformation.",
      "Do not use the model for unlawful, abusive, harassing, or harmful content.",
    ],
  },
  {
    engineId: "chatterbox",
    engineName: "Chatterbox",
    licenseName: "MIT License (weights and code) + PerTh Watermark",
    licenseUrl: "https://github.com/resemble-ai/chatterbox",
    acceptanceKey: "",
    requiresAcceptance: false,
    summary:
      "Chatterbox is MIT licensed for personal and commercial use, so no acceptance step is required. Generated audio embeds Resemble AI's PerTh perceptual neural watermark by default.",
    restrictions: [],
  },
  {
    engineId: "kitten_tts",
    engineName: "KittenTTS",
    licenseName: "Apache License 2.0",
    licenseUrl: "https://github.com/KittenML/KittenTTS",
    acceptanceKey: "kitten_tts:apache-2.0",
    requiresAcceptance: false,
    summary: "KittenTTS code and mini weights are licensed under Apache-2.0.",
    restrictions: [],
  },
  {
    engineId: "qwen3_tts",
    engineName: "Qwen3-TTS",
    licenseName: "Apache License 2.0",
    licenseUrl: "https://github.com/QwenLM/Qwen3-TTS",
    acceptanceKey: "qwen3_tts:apache-2.0",
    requiresAcceptance: false,
    summary: "Qwen3-TTS 1.7B weights and code are licensed under Apache-2.0.",
    restrictions: [],
  },
  {
    engineId: "voxcpm",
    engineName: "VoxCPM 2",
    licenseName: "Apache License 2.0",
    licenseUrl: "https://github.com/OpenBMB/VoxCPM",
    acceptanceKey: "voxcpm:apache-2.0",
    requiresAcceptance: false,
    summary:
      "VoxCPM 2 weights and code are licensed under Apache-2.0: commercial use, modification and redistribution are allowed with attribution and retention of the license notice. No acceptance step is required.",
    restrictions: [],
  },
  {
    engineId: "audio8_tts",
    engineName: "Audio8 TTS",
    licenseName: "Apache License 2.0",
    licenseUrl: "https://github.com/Edge0-AI/Audio8_TTS",
    acceptanceKey: "audio8_tts:apache-2.0",
    requiresAcceptance: false,
    summary: "Audio8 TTS 0.6B weights and code are licensed under Apache-2.0.",
    restrictions: [],
  },
  {
    engineId: "dots_tts",
    engineName: "Dot.TTS",
    licenseName: "Apache License 2.0",
    licenseUrl: "https://github.com/studio-dots-ai/dots.tts",
    acceptanceKey: "dots_tts:apache-2.0",
    requiresAcceptance: false,
    summary: "Dot.TTS weights and code are licensed under Apache-2.0.",
    restrictions: [],
  },
  {
    engineId: "index_tts",
    engineName: "IndexTTS",
    licenseName: "Bilibili Model Use License Agreement",
    licenseUrl: "https://github.com/index-tts/index-tts/blob/main/LICENSE",
    acceptanceKey: "index_tts:bilibili-model-use-license",
    requiresAcceptance: true,
    summary:
      "IndexTTS 2.5 weights and code are released under the Bilibili Model Use License Agreement. Review the agreement before using the engine; commercial use and redistribution follow the terms in that agreement.",
    restrictions: [
      "Use is limited to the rights granted in the Bilibili Model Use License Agreement.",
      "Do not clone or impersonate any person's voice without their explicit, lawful consent.",
      "Review the current agreement before commercial use or redistribution of generated content.",
    ],
  },
  {
    engineId: "cosyvoice",
    engineName: "CosyVoice 3",
    licenseName: "Apache License 2.0",
    licenseUrl: "https://github.com/FunAudioLLM/CosyVoice",
    acceptanceKey: "cosyvoice:apache-2.0",
    requiresAcceptance: false,
    summary:
      "CosyVoice 3 code and weights are licensed under Apache-2.0: commercial use, modification and redistribution are allowed with attribution and retention of the license notice. No acceptance step is required.",
    restrictions: [],
  },
  {
    engineId: "moss_tts_nano",
    engineName: "MOSS-TTS-Nano",
    licenseName: "Apache License 2.0",
    licenseUrl: "https://github.com/OpenMOSS/MOSS-TTS-Nano",
    acceptanceKey: "moss_tts_nano:apache-2.0",
    requiresAcceptance: false,
    summary:
      "MOSS-TTS-Nano code and weights are licensed under Apache-2.0: commercial use, modification and redistribution are allowed with attribution and retention of the license notice. No acceptance step is required.",
    restrictions: [],
  },
  {
    engineId: "breeze_tts_2",
    engineName: "Breeze-TTS-2 Local",
    licenseName: "BreezeBlue Research and Non-Commercial License v1.1",
    licenseUrl: "https://huggingface.co/BreezeBlue/Breeze-TTS-2",
    acceptanceKey: "breeze_tts_2:non-commercial-v1.1",
    requiresAcceptance: true,
    summary:
      "Breeze-TTS-2 code is Apache-2.0, while the pre-trained model weights and local self-hosted outputs are restricted to personal, research, and non-commercial use only.",
    restrictions: [
      "Personal, research, and non-commercial use only (commercial products, paid audiobooks, or commercial services are prohibited under the local weight license).",
      "Converting weights to GGUF does not grant commercial rights; commercial projects require a commercial license from BreezeBlue or the hosted BreezeBlue API with an active paid subscription.",
      "Do not clone or impersonate any voice without the speaker's explicit permission.",
    ],
  },
  {
    engineId: "omnivoice",
    engineName: "OmniVoice Local",
    licenseName: "Apache-2.0 (code) / CC-BY-NC-4.0 (weights)",
    licenseUrl: "https://huggingface.co/k2-fsa/OmniVoice",
    acceptanceKey: "omnivoice:cc-by-nc-4.0-2026",
    requiresAcceptance: true,
    summary:
      "OmniVoice source code is Apache-2.0, while its pre-trained model weights carry a CC-BY-NC-4.0 Non-Commercial restriction.",
    restrictions: [
      "Personal, research, and non-commercial use only with attribution; commercial use of the pre-trained weights is not allowed.",
      "For commercial audiobooks, choose Kokoro, Pocket TTS, Qwen3-TTS, Chatterbox, or KittenTTS instead.",
      "Only clone voices you own or have explicit legal permission to use.",
    ],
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
  { name: "LocalAI", terms: "MIT server (self-hosted model licenses vary)", url: "https://github.com/mudler/LocalAI" },
  { name: "Replicate", terms: "Replicate Terms of Service & Acceptable Use Policy", url: "https://replicate.com/terms" },
  { name: "BreezeBlue API", terms: "BreezeBlue Terms of Service (paid subscription required for commercial outputs)", url: "https://breezeblue.ai" },
];

export function licenseInfoForEngine(
  providerId: string,
  fallback?: {
    engine_id?: string;
    engine_name?: string;
    license_name?: string;
    license_url?: string;
    acceptance_key?: string;
    requires_acceptance?: boolean;
    summary?: string;
    restrictions?: string[];
  } | null,
): EngineLicenseInfo | undefined {
  const known = ENGINE_LICENSES.find((info) => info.engineId === providerId);
  if (known) return known;
  if (!fallback) return undefined;
  const licenseName = String(fallback.license_name || "");
  const requiresAcceptance = Boolean(fallback.requires_acceptance);
  if (!licenseName && !requiresAcceptance) return undefined;
  return {
    engineId: providerId,
    engineName: String(fallback.engine_name || providerId),
    licenseName,
    licenseUrl: String(fallback.license_url || ""),
    acceptanceKey: String(fallback.acceptance_key || ""),
    requiresAcceptance,
    summary: String(fallback.summary || licenseName),
    restrictions: Array.isArray(fallback.restrictions)
      ? fallback.restrictions.filter((item): item is string => typeof item === "string")
      : [],
  };
}

export function licenseFallbackForVariant(
  engineInfo?: {
    engine_id?: string;
    engine_name?: string;
    license_name?: string;
    license_url?: string;
    acceptance_key?: string;
    requires_acceptance?: boolean;
    summary?: string;
    restrictions?: string[];
  } | null,
  variant?: {
    engine_id?: string;
    name?: string;
    description?: string;
    quality_notes?: string;
    license_name?: string;
    license_url?: string;
    acceptance_key?: string;
  } | null,
  engineName?: string,
) {
  return {
    engine_id: variant?.engine_id || engineInfo?.engine_id || "",
    engine_name:
      engineName || engineInfo?.engine_name || variant?.name || "",
    license_name: variant?.license_name || engineInfo?.license_name || "",
    license_url: variant?.license_url || engineInfo?.license_url || "",
    acceptance_key:
      variant?.acceptance_key || engineInfo?.acceptance_key || "",
    requires_acceptance: true,
    summary:
      engineInfo?.summary ||
      variant?.description ||
      variant?.quality_notes ||
      variant?.license_name ||
      "",
    restrictions: Array.isArray(engineInfo?.restrictions)
      ? engineInfo.restrictions
      : [],
  };
}

/** Accepted acceptance keys from the shared settings store value. */
export function acceptedLicenseKeys(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

/** True when selecting this engine must stop for first-use acceptance. */
export function requiresLicenseAcceptance(
  providerId: string,
  acceptedValue: unknown,
  fallback?: {
    engine_id?: string;
    engine_name?: string;
    license_name?: string;
    license_url?: string;
    acceptance_key?: string;
    requires_acceptance?: boolean;
    summary?: string;
    restrictions?: string[];
  } | null,
): EngineLicenseInfo | null {
  const info = licenseInfoForEngine(providerId, fallback);
  if (!info || !info.requiresAcceptance) return null;
  return acceptedLicenseKeys(acceptedValue).includes(info.acceptanceKey) ? null : info;
}
