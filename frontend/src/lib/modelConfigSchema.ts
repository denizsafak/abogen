import type {
  ModelConfigSchema,
  ModelOptionDescriptor,
  ProviderDescriptor,
} from "../api/types";

export type ConfigTabId = "generation" | "session_advanced";

export interface ConfigTab {
  id: ConfigTabId;
  label: string;
  description: string;
  options: ModelOptionDescriptor[];
}

export const CONFIG_TAB_META: Record<
  ConfigTabId,
  { label: string; description: string }
> = {
  generation: {
    label: "Generation & Quality",
    description:
      "Model-specific sampling, guidance, token limits, timestamps and quality options.",
  },
  session_advanced: {
    label: "Session & Advanced",
    description:
      "Model session and load options, adapters and advanced execution settings. Session changes reload the active model.",
  },
};

// Keep in sync with ABOGEN_HOST_MANAGED_OPTIONS in
// abogen/domain/model_config_schema.py. The backend already filters model
// config schemas; this client-side guard keeps older or cached responses from
// reintroducing options that Abogen configures separately.
export const HOST_MANAGED_OPTION_KEYS = new Set([
  "emo_text",
  "emotion",
  "emotion_text",
  "espeak_data_path",
  "espeak_library_path",
  "instruct",
  "instruction",
  "language",
  "prompt_text",
  "reference_text",
  "speaker",
  "speaker_id",
  "speed",
  "text",
  "text_input",
  "voice",
  "voice_id",
]);

export function isAbogenCompatibleOption(
  option: ModelOptionDescriptor,
  scope?: string,
): boolean {
  void scope;
  const key = String(option.key || option.name || "").trim().toLowerCase();
  if (!key) return false;
  return !HOST_MANAGED_OPTION_KEYS.has(key);
}

export function filterModelConfigSchema(schema: ModelConfigSchema): ModelConfigSchema {
  const filterScope = (
    options: ModelOptionDescriptor[] | undefined,
    scope: "request" | "session" | "load",
  ): ModelOptionDescriptor[] =>
    (options ?? [])
      .filter((option) => isAbogenCompatibleOption(option, scope))
      .map((option) =>
        scope === "request" && option.category === "voice_style"
          ? { ...option, category: "generation" }
          : option,
      );
  const request_options = filterScope(schema.request_options, "request");
  const session_options = filterScope(schema.session_options, "session");
  const load_options = filterScope(schema.load_options, "load");
  return {
    ...schema,
    request_options,
    session_options,
    load_options,
  };
}

const ADVANCED_REQUEST_KEYS = new Set([
  "phoneme_rules",
  "pronunciations",
  "exec_plan",
  "lora",
  "lora_scale",
  "lora_id",
  "lora_max_rank",
  "lora_root",
]);

export function optionCategory(option: ModelOptionDescriptor): ConfigTabId {
  if (option.category === "session_advanced") return "session_advanced";
  if (option.scope === "session" || option.scope === "load") {
    return "session_advanced";
  }
  if (option.category === "generation") return "generation";
  if (ADVANCED_REQUEST_KEYS.has(option.key)) return "session_advanced";
  return "generation";
}

export function groupModelOptions(schema: ModelConfigSchema): ConfigTab[] {
  const tabs: Record<ConfigTabId, ModelOptionDescriptor[]> = {
    generation: [],
    session_advanced: [],
  };
  const compatible = filterModelConfigSchema(schema);
  const all = [
    ...compatible.request_options,
    ...compatible.session_options,
    ...compatible.load_options,
  ];
  for (const option of all) {
    if (!option?.key) continue;
    tabs[optionCategory(option)].push(option);
  }
  return (Object.keys(CONFIG_TAB_META) as ConfigTabId[])
    .map((id) => ({
      id,
      ...CONFIG_TAB_META[id],
      options: tabs[id],
    }))
    .filter((tab) => tab.options.length > 0);
}

export type ModelOptionControlKind =
  | "toggle"
  | "slider"
  | "number"
  | "dropdown"
  | "textarea"
  | "text"
  | "json"
  | "path"
  | "audio_path";

export function controlKindForOption(
  option: ModelOptionDescriptor,
): ModelOptionControlKind {
  const type = String(option.type || "string").toLowerCase();
  if (type === "bool" || type === "boolean") return "toggle";
  if (type === "enum") return "dropdown";
  if (type === "int" || type === "float") {
    if (
      option.min !== null &&
      option.min !== undefined &&
      option.max !== null &&
      option.max !== undefined
    ) {
      return "slider";
    }
    return "number";
  }
  if (type === "json" || option.json || option.raw_type?.endsWith("_list")) {
    return "json";
  }
  if (type === "audio_path") return "audio_path";
  if (type === "path") return "path";
  if (
    option.multiline ||
    [
      "instruct",
      "instruction",
      "reference_text",
      "prompt_text",
      "emotion_text",
      "system_prompt",
      "negative_prompt",
    ].includes(option.key)
  ) {
    return "textarea";
  }
  return "text";
}

export function optionStep(option: ModelOptionDescriptor): number {
  if (typeof option.step === "number" && Number.isFinite(option.step) && option.step > 0) {
    return option.step;
  }
  if (option.type === "int") return 1;
  if (
    typeof option.min === "number" &&
    typeof option.max === "number" &&
    option.max - option.min > 2
  ) {
    return 0.05;
  }
  return 0.01;
}

export function optionChoices(option: ModelOptionDescriptor): string[] {
  const values = option.choices ?? option.enum_values ?? [];
  return Array.isArray(values) ? values.map((value) => String(value)) : [];
}

export function hasExplicitDefault(option: ModelOptionDescriptor): boolean {
  return option.has_default !== false && option.default !== undefined && option.default !== null;
}

export function defaultValueForOption(option: ModelOptionDescriptor): unknown {
  if (!hasExplicitDefault(option)) {
    if (option.type === "bool") return false;
    if (option.type === "int" || option.type === "float") return undefined;
    return "";
  }
  const value = option.default;
  if (option.type === "json" && typeof value !== "string") {
    return JSON.stringify(value);
  }
  return value;
}

export function formatOptionDefault(option: ModelOptionDescriptor): string {
  if (!hasExplicitDefault(option)) return "Model default";
  const value = option.default;
  if (typeof value === "boolean") return value ? "On" : "Off";
  if (typeof value === "string" && value === "") return "Empty";
  if (option.type === "json" && typeof value === "object") {
    return JSON.stringify(value);
  }
  return String(value);
}

export function optionRangeLabel(option: ModelOptionDescriptor): string {
  const min = option.min;
  const max = option.max;
  if (min !== null && min !== undefined && max !== null && max !== undefined) {
    return `${min} to ${max}`;
  }
  if (min !== null && min !== undefined) return `at least ${min}`;
  if (max !== null && max !== undefined) return `at most ${max}`;
  return "";
}

export function validateOptionValue(
  option: ModelOptionDescriptor,
  value: unknown,
): string {
  if (value === undefined || value === null) {
    if (option.required) return `${option.label || option.key} is required.`;
    return "";
  }
  const type = String(option.type || "string").toLowerCase();
  if (type === "bool") {
    if (typeof value !== "boolean") return `${option.label} must be on or off.`;
    return "";
  }
  if (type === "int" || type === "float") {
    if (typeof value === "string" && value.trim() === "") {
      return `${option.label} must be a number.`;
    }
    const num = typeof value === "number" ? value : Number(value);
    if (!Number.isFinite(num)) return `${option.label} must be a number.`;
    if (type === "int" && !Number.isInteger(num)) {
      return `${option.label} must be a whole number.`;
    }
    if (option.min !== null && option.min !== undefined && num < option.min) {
      return `${option.label} must be at least ${option.min}.`;
    }
    if (option.max !== null && option.max !== undefined && num > option.max) {
      return `${option.label} must be at most ${option.max}.`;
    }
    return "";
  }
  if (type === "enum") {
    const choices = optionChoices(option);
    if (choices.length > 0 && !choices.includes(String(value))) {
      return `${option.label} must be one of: ${choices.join(", ")}.`;
    }
    return "";
  }
  if (type === "json" || option.json || option.raw_type?.endsWith("_list")) {
    if (option.raw_type?.endsWith("_list") && Array.isArray(value)) return "";
    if (typeof value === "string") {
      try {
        JSON.parse(value);
      } catch {
        return `${option.label} must be valid JSON.`;
      }
      return "";
    }
    if (typeof value === "object") return "";
    return `${option.label} must be valid JSON.`;
  }
  if (type === "path" || type === "audio_path") {
    if (typeof value !== "string") return `${option.label} must be a file path.`;
    return "";
  }
  if (type === "string") {
    const text = String(value);
    if (option.required && !text.trim()) {
      return `${option.label} is required.`;
    }
  }
  return "";
}

export function validateConfigValues(
  options: ModelOptionDescriptor[],
  values: Record<string, unknown>,
): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const option of options) {
    if (!(option.key in values)) continue;
    const message = validateOptionValue(option, values[option.key]);
    if (message) errors[option.key] = message;
  }
  return errors;
}

export function explicitOverrides(
  options: ModelOptionDescriptor[],
  values: Record<string, unknown>,
): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const option of options) {
    if (!(option.key in values)) continue;
    const value = values[option.key];
    if (value === undefined) continue;
    if (value === null && !option.required) continue;
    result[option.key] = value;
  }
  return result;
}

export function hasSessionOptionChanges(
  previous: Record<string, unknown> | undefined | null,
  next: Record<string, unknown>,
): boolean {
  const before = previous ?? {};
  const beforeKeys = Object.keys(before).filter((key) => before[key] !== undefined);
  const nextKeys = Object.keys(next).filter((key) => next[key] !== undefined);
  if (beforeKeys.length !== nextKeys.length) return true;
  for (const key of nextKeys) {
    if (!(key in before)) return true;
    if (JSON.stringify(before[key]) !== JSON.stringify(next[key])) return true;
  }
  return false;
}

export function providerSchemaCapabilities(
  provider?: ProviderDescriptor | null,
): Record<string, unknown> {
  const caps = provider?.model_schema_summary?.capabilities;
  return caps && typeof caps === "object" ? caps : {};
}

export function providerSupportsVoiceMixer(
  provider?: ProviderDescriptor | null,
): boolean {
  if (!provider || provider.source === "api" || provider.kind === "openai-compatible") {
    return false;
  }
  const caps = providerSchemaCapabilities(provider);
  if (
    provider.supports_voice_mixer ||
    caps.supports_voice_mixer ||
    caps.supports_voice_blend
  ) {
    return true;
  }
  if (provider.capabilities?.includes("voice_blend")) return true;
  if (provider.id === "kokoro") return true;
  return false;
}
