import assert from "node:assert/strict";
import test from "node:test";
import {
  controlKindForOption,
  defaultValueForOption,
  filterModelConfigSchema,
  groupModelOptions,
  hasSessionOptionChanges,
  isAbogenCompatibleOption,
  optionChoices,
  optionStep,
  providerSupportsVoiceMixer,
  validateConfigValues,
  validateOptionValue,
} from "../lib/modelConfigSchema.ts";
import type {
  ModelConfigSchema,
  ModelOptionDescriptor,
  ProviderDescriptor,
} from "../api/types";

function option(overrides: Partial<ModelOptionDescriptor>): ModelOptionDescriptor {
  return {
    key: "temperature",
    name: "temperature",
    scope: "request",
    label: "Temperature",
    type: "float",
    default: 0.8,
    description: "Sampling temperature",
    ...overrides,
  };
}

test("schema options map to the right dynamic controls and tabs", () => {
  const schema: ModelConfigSchema = {
    family: "demo_tts",
    model_id: "demo",
    display_name: "Demo",
    tasks: ["tts"],
    modes: ["offline", "streaming"],
    languages: ["en"],
    capabilities: {},
    builtin_voices: [],
    request_options: [
      option({ key: "negative_prompt", type: "string", multiline: true, category: "generation" }),
      option({ key: "temperature", type: "float", min: 0, max: 2, category: "generation" }),
      option({ key: "max_tokens", type: "int", category: "generation" }),
      option({ key: "do_sample", type: "bool", category: "generation" }),
      option({ key: "lora_id", type: "string" }),
    ],
    session_options: [
      option({
        key: "weight_type",
        type: "enum",
        scope: "session",
        choices: ["native", "q8_0"],
        category: "session_advanced",
      }),
      option({ key: "lora", type: "path", scope: "session", category: "session_advanced" }),
      option({ key: "exec_plan", type: "json", scope: "session", category: "session_advanced" }),
    ],
    load_options: [
      option({ key: "lora_scale", type: "float", scope: "load", category: "session_advanced" }),
    ],
    packages: [],
  };
  assert.equal(controlKindForOption(option({ key: "x", type: "bool" })), "toggle");
  assert.equal(controlKindForOption(option({ key: "x", type: "float", min: 0, max: 1 })), "slider");
  assert.equal(controlKindForOption(option({ key: "x", type: "int" })), "number");
  assert.equal(controlKindForOption(option({ key: "x", type: "enum" })), "dropdown");
  assert.equal(controlKindForOption(option({ key: "negative_prompt", type: "string", multiline: true })), "textarea");
  assert.equal(controlKindForOption(option({ key: "exec_plan", type: "json" })), "json");
  assert.equal(controlKindForOption(option({ key: "lora", type: "path" })), "path");
  assert.equal(controlKindForOption(option({ key: "audio_ref", type: "audio_path" })), "audio_path");

  const tabs = groupModelOptions(schema);
  assert.deepEqual(
    tabs.map((tab) => [tab.id, tab.options.map((item) => item.key)]),
    [
      ["generation", ["negative_prompt", "temperature", "max_tokens", "do_sample"]],
      ["session_advanced", ["lora_id", "weight_type", "lora", "exec_plan", "lora_scale"]],
    ],
  );
  assert.deepEqual(groupModelOptions({ ...schema, request_options: [] }).map((tab) => tab.id), [
    "session_advanced",
  ]);
  assert.equal(optionStep(option({ type: "int" })), 1);
  assert.equal(optionStep(option({ type: "float", min: 0, max: 1 })), 0.01);
  assert.equal(optionChoices(option({ type: "enum", choices: ["a", "b"] })).length, 2);
});

test("client filter removes only Abogen-managed model options", () => {
  const raw: ModelConfigSchema = {
    family: "kokoro_tts",
    model_id: "kokoro-82m",
    display_name: "Kokoro",
    tasks: ["tts"],
    modes: ["offline"],
    languages: ["en"],
    capabilities: {},
    builtin_voices: ["af_heart"],
    request_options: [
      option({ key: "voice_id", label: "Voice", type: "enum", choices: ["af_heart"] }),
      option({ key: "language", label: "Language", type: "string" }),
      option({ key: "speed", label: "Speed", type: "float" }),
      option({ key: "seed", label: "Seed", type: "int", category: "generation" }),
      option({ key: "instruct", label: "Instruct", type: "string", category: "voice_style" }),
      option({ key: "reference_text", type: "string" }),
      option({ key: "return_timestamps", type: "bool", category: "generation" }),
      option({ key: "phoneme_rules", type: "json", category: "session_advanced" }),
      option({ key: "text_chunk_size", type: "int", category: "generation" }),
      option({ key: "stream_chunk_policy", type: "enum", category: "generation" }),
      option({ key: "audio_ref", type: "audio_path", category: "generation" }),
      option({ key: "temperature", type: "float", category: "generation" }),
      option({ key: "top_k", type: "int", category: "generation" }),
    ],
    session_options: [
      option({ key: "weight_type", type: "enum", scope: "session" }),
      option({ key: "lora", type: "path", scope: "session" }),
      option({ key: "espeak_data_path", type: "path", scope: "session" }),
      option({ key: "model_gguf", type: "string", scope: "session" }),
      option({ key: "language", type: "string", scope: "session" }),
    ],
    load_options: [
      option({ key: "language", type: "string", scope: "load" }),
      option({ key: "whisper_model_path", type: "path", scope: "load" }),
      option({ key: "lora_scale", type: "float", scope: "load" }),
    ],
    packages: [],
  };
  const filtered = filterModelConfigSchema(raw);
  assert.deepEqual(filtered.request_options.map((item) => item.key), [
    "seed",
    "return_timestamps",
    "phoneme_rules",
    "text_chunk_size",
    "stream_chunk_policy",
    "audio_ref",
    "temperature",
    "top_k",
  ]);
  assert.deepEqual(filtered.session_options.map((item) => item.key), [
    "weight_type",
    "lora",
    "model_gguf",
  ]);
  assert.deepEqual(filtered.load_options.map((item) => item.key), [
    "whisper_model_path",
    "lora_scale",
  ]);
  assert.equal(isAbogenCompatibleOption(option({ key: "speed" }), "request"), false);
  assert.equal(isAbogenCompatibleOption(option({ key: "temperature" }), "request"), true);
  assert.equal(isAbogenCompatibleOption(option({ key: "return_timestamps" }), "request"), true);
  assert.equal(isAbogenCompatibleOption(option({ key: "lora", type: "path" }), "session"), true);
  assert.equal(isAbogenCompatibleOption(option({ key: "espeak_data_path" }), "session"), false);

  const tabs = groupModelOptions(raw);
  assert.deepEqual(
    tabs.map((tab) => [tab.id, tab.options.map((item) => item.key)]),
    [
      [
        "generation",
        [
          "seed",
          "return_timestamps",
          "text_chunk_size",
          "stream_chunk_policy",
          "audio_ref",
          "temperature",
          "top_k",
        ],
      ],
      [
        "session_advanced",
        [
          "phoneme_rules",
          "weight_type",
          "lora",
          "model_gguf",
          "whisper_model_path",
          "lora_scale",
        ],
      ],
    ],
  );
});

test("client validation checks min/max/enum/json/required and defaults", () => {
  const numeric = option({ type: "float", min: 0, max: 1, required: true });
  assert.equal(validateOptionValue(numeric, 0.5), "");
  assert.match(validateOptionValue(numeric, 2), /at most 1/);
  assert.match(validateOptionValue(numeric, -1), /at least 0/);
  assert.match(validateOptionValue(numeric, ""), /must be a number/);
  assert.match(validateOptionValue(numeric, null), /required/);

  const choice = option({ type: "enum", choices: ["native", "q8_0"], default: "native" });
  assert.equal(validateOptionValue(choice, "q8_0"), "");
  assert.match(validateOptionValue(choice, "bad"), /must be one of/);

  const json = option({ key: "phoneme_rules", type: "json", default: "[]" });
  assert.equal(validateOptionValue(json, '[{"pattern":"a","replacement":"b"}]'), "");
  assert.match(validateOptionValue(json, "[not json"), /valid JSON/);
  assert.deepEqual(validateConfigValues([choice], { temperature: "bad" }), {
    temperature: "Temperature must be one of: native, q8_0.",
  });

  assert.equal(defaultValueForOption(option({ type: "bool", default: true })), true);
  assert.equal(defaultValueForOption(option({ type: "float", default: null })), undefined);
});

test("session reload detection compares only changed overrides", () => {
  assert.equal(hasSessionOptionChanges({ weight_type: "native" }, { weight_type: "native" }), false);
  assert.equal(hasSessionOptionChanges({ weight_type: "native" }, { weight_type: "q8_0" }), true);
  assert.equal(hasSessionOptionChanges({}, { weight_type: "q8_0" }), true);
  assert.equal(hasSessionOptionChanges({ weight_type: "q8_0" }, {}), true);
});

test("voice mixer visibility follows schema summary capabilities", () => {
  const provider = {
    id: "some_family",
    source: "builtin",
    kind: "local",
    supports_voice_mixer: false,
    model_schema_summary: { capabilities: { supports_voice_mixer: true } },
  } as unknown as ProviderDescriptor;
  assert.equal(providerSupportsVoiceMixer(provider), true);
  assert.equal(
    providerSupportsVoiceMixer({
      ...provider,
      source: "api",
      kind: "openai-compatible",
    } as ProviderDescriptor),
    false,
  );
});
