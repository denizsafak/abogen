import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { register } from "node:module";
import type { ProviderDescriptor } from "../api/types.ts";
import {
  PLACEHOLDER_VOICE_NAME,
  groupAndFilterVoices,
  isPlaceholderVoice,
  providerSupportsCapability,
  providerVoiceNotice,
} from "../components/voices/voiceUtils.ts";

const NOTICE_PATH = path.join(
  import.meta.dirname,
  "..",
  "components",
  "voices",
  "NoPresetVoicesNotice.tsx",
);

const readSource = (file: string): string => fs.readFileSync(file, "utf8");

function makeProvider(
  id: string,
  voices: ProviderDescriptor["voices"],
): ProviderDescriptor {
  return {
    id,
    name: id,
    version: "1.0",
    description: "Test engine",
    author: "Abogen",
    source: "builtin",
    kind: "local",
    capabilities: ["voice_cloning"],
    parameters: [],
    default_model: `${id}-model`,
    voices,
    default_voice: voices[0]?.id ?? "",
  };
}

const realVoice = (id: string) => ({
  id,
  display_name: id,
  language: "en-US",
  language_label: "American English",
  gender: "Female",
});

test("voiceUtils treats the Reference Voice Required entry as a placeholder", () => {
  assert.equal(PLACEHOLDER_VOICE_NAME, "Reference Voice Required");
  assert.equal(
    isPlaceholderVoice({ id: "reference", display_name: "Reference Voice Required" }),
    true,
  );
  assert.equal(
    isPlaceholderVoice({ id: "Reference Voice Required", display_name: "" }),
    true,
  );
  assert.equal(
    isPlaceholderVoice({ id: "  reference voice required  ", display_name: "" }),
    true,
  );
  assert.equal(isPlaceholderVoice({ id: "af_heart", display_name: "Heart" }), false);
  assert.equal(isPlaceholderVoice(null), false);
});

test("groupAndFilterVoices never counts the placeholder voice", () => {
  const placeholder = {
    id: "reference_voice",
    display_name: "Reference Voice Required",
    language: "",
    language_label: "",
    gender: "Neutral",
  };

  // A clone-only engine with no created clones: zero voices, not one.
  const empty = groupAndFilterVoices(
    [makeProvider("dots_tts", [placeholder])],
    {},
    new Set(),
  );
  assert.equal(empty.length, 1);
  assert.equal(empty[0].voices.length, 0);
  assert.equal(empty[0].totalVoices, 0);

  // Created clones count exactly; the placeholder still does not.
  const cloned = groupAndFilterVoices(
    [
      makeProvider("dots_tts", [
        placeholder,
        realVoice("clone:one"),
        realVoice("clone:two"),
      ]),
    ],
    {},
    new Set(),
  );
  assert.equal(cloned.length, 1);
  assert.equal(cloned[0].voices.length, 2);
  assert.equal(cloned[0].totalVoices, 2);
  assert.deepEqual(
    cloned[0].voices.map((voice) => voice.id),
    ["clone:one", "clone:two"],
  );

  // Search fallback must not resurrect the placeholder either.
  const searched = groupAndFilterVoices(
    [makeProvider("dots_tts", [placeholder])],
    { search: "dots_tts" },
    new Set(),
  );
  assert.equal(searched.length, 0);
});

test("NoPresetVoicesNotice is plain prose with text-only actions", () => {
  const raw = readSource(NOTICE_PATH);
  const source = raw.replace(/\s+/g, " ");

  assert.ok(
    source.includes(
      "This model has no built in voices. Set it up, then clone a voice to use it.",
    ),
    "set-up copy is rendered verbatim",
  );
  assert.ok(
    source.includes("This model has no built in voices. Clone a voice to use it."),
    "ready copy is rendered verbatim",
  );
  assert.ok(
    source.includes("This model has no built in voices. Design a voice to use it."),
    "design-only copy exists",
  );
  assert.ok(
    source.includes("This model has no built in voices. Design or clone one to use it."),
    "design and clone copy exists",
  );
  assert.ok(
    source.includes("Built-in preset voices require"),
    "missing preset copy exists",
  );
  assert.match(source, />\s*Set up\s*<\/button>/, "the set-up action is a text button");
  assert.match(
    source,
    />\s*Clone a voice\s*<\/button>/,
    "the clone action is a text button",
  );
  assert.match(
    source,
    />\s*Design a voice\s*<\/button>/,
    "the design action is a text button",
  );
  assert.match(
    source,
    />\s*Install model\s*<\/button>/,
    "the install action is a text button",
  );

  // Plain text only: no card shell, fill, border, shadow or icon. Comments are
  // stripped first so the design note itself does not trip the check.
  const code = raw
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/\/\/[^\n]*/g, "");
  const forbidden = [
    "border",
    "bg-",
    "shadow",
    "rounded",
    "ring-",
    "<div",
    "<section",
    "lucide-react",
  ];
  for (const token of forbidden) {
    assert.ok(
      !code.includes(token),
      `NoPresetVoicesNotice must not use ${JSON.stringify(token)}`,
    );
  }

  // Every button is a bare text action with ds-focus and a mobile touch target.
  const buttons = raw.match(/<button[\s\S]*?>/g) ?? [];
  assert.ok(buttons.length >= 5, "all notice variants share the action style");
  for (const tag of buttons) {
    assert.ok(
      tag.includes("className={TEXT_ACTION}"),
      "buttons share the one plain text action style",
    );
  }
  const actionStyle = raw.match(/const TEXT_ACTION =[\s\S]*?;/)?.[0] ?? "";
  assert.ok(actionStyle.includes("ds-focus"), "text actions expose the shared focus ring");
  assert.ok(
    actionStyle.includes("min-h-11"),
    "text actions keep a 44px touch target on mobile",
  );
});

function makeVariantProvider(
  id: string,
  options: {
    variants: NonNullable<ProviderDescriptor["variants"]>;
    voices?: ProviderDescriptor["voices"];
    capabilities?: string[];
  },
): ProviderDescriptor {
  return {
    id,
    name: id,
    version: "1.0",
    description: "Test engine",
    author: "Abogen",
    source: "builtin",
    kind: "local",
    capabilities: options.capabilities ?? [],
    variants: options.variants,
    parameters: [],
    default_model: `${id}-model`,
    voices: options.voices ?? [],
    default_voice: "",
  };
}

function variant(
  id: string,
  capabilities: string[],
  ready = true,
): NonNullable<ProviderDescriptor["variants"]>[number] {
  return {
    id,
    name: id,
    capabilities,
    installed: ready,
    ready,
    state: ready ? "installed" : "not_installed",
    size_label: "1 GB",
    is_default: true,
  };
}

test("providerSupportsCapability reads every ready variant, not only the active one", () => {
  const provider = makeVariantProvider("qwen3_tts", {
    variants: [
      { ...variant("qwen3-tts-1.7b-customvoice", ["preset_voices"]), is_default: true },
      { ...variant("qwen3-tts-1.7b-base", ["voice_cloning"]), is_default: false },
    ],
  });
  provider.active_variant = "qwen3-tts-1.7b-customvoice";
  provider.capabilities = ["preset_voices", "voice_cloning"];
  assert.equal(providerSupportsCapability(provider, "preset_voices"), true);
  assert.equal(
    providerSupportsCapability(provider, "voice_cloning"),
    true,
    "a ready sibling clone checkpoint keeps cloning available",
  );
  assert.equal(providerSupportsCapability(provider, "voice_design"), false);
});

test("providerVoiceNotice offers both design and clone for VoxCPM and Breeze", () => {
  for (const id of ["voxcpm", "breeze_tts_2"]) {
    const ready = providerVoiceNotice(
      makeVariantProvider(id, {
        variants: [variant(`${id}-q8`, ["voice_cloning", "voice_design"])],
        capabilities: ["voice_cloning", "voice_design"],
      }),
    );
    assert.equal(ready.kind, "no_preset", `${id} has no built-in preset voices`);
    assert.equal(ready.isSetUp, true, `${id} is ready once its variant is ready`);
    assert.equal(ready.canDesign, true, `${id} can design a voice`);
    assert.equal(ready.canClone, true, `${id} can clone a voice`);

    const unready = providerVoiceNotice(
      makeVariantProvider(id, {
        variants: [variant(`${id}-q8`, ["voice_cloning", "voice_design"], false)],
        capabilities: ["voice_cloning", "voice_design"],
      }),
    );
    assert.equal(unready.kind, "no_preset");
    assert.equal(unready.isSetUp, false, `${id} needs setup before creation`);
    assert.equal(unready.canDesign, false);
    assert.equal(unready.canClone, false);
  }
});

test("providerVoiceNotice handles clone-only, design-only, and existing rows", () => {
  const cloneOnly = providerVoiceNotice(
    makeVariantProvider("dots_tts", {
      variants: [variant("dots-tts-soar", ["voice_cloning"])],
      voices: [
        {
          id: "reference_voice",
          display_name: PLACEHOLDER_VOICE_NAME,
          language: "",
          language_label: "",
          gender: "Neutral",
        },
      ],
      capabilities: ["voice_list", "voice_cloning"],
    }),
  );
  assert.equal(cloneOnly.kind, "no_preset");
  assert.equal(cloneOnly.canClone, true);
  assert.equal(cloneOnly.canDesign, false);

  const designOnly = providerVoiceNotice(
    makeVariantProvider("design_only", {
      variants: [variant("design-variant", ["voice_design"])],
      capabilities: ["voice_design"],
    }),
  );
  assert.equal(designOnly.kind, "no_preset");
  assert.equal(designOnly.canDesign, true);
  assert.equal(designOnly.canClone, false);

  const withDesignedVoice = providerVoiceNotice(
    makeVariantProvider("voxcpm", {
      variants: [variant("voxcpm-2-q8", ["voice_cloning", "voice_design"])],
      voices: [realVoice("design:one")],
      capabilities: ["voice_cloning", "voice_design"],
    }),
  );
  assert.equal(
    withDesignedVoice.kind,
    "none",
    "the notice disappears once the user has a designed voice",
  );
  assert.equal(withDesignedVoice.hasDesignRows, true);
});

test("providerVoiceNotice explains Qwen3's separate preset checkpoint", () => {
  const qwenVoices = [realVoice("Vivian"), realVoice("Serena")];
  const designOnly = providerVoiceNotice(
    makeVariantProvider("qwen3_tts", {
      variants: [
        variant("qwen3-tts-1.7b-customvoice", ["preset_voices"], false),
        variant("qwen3-tts-1.7b-voicedesign", ["voice_design"]),
      ],
      voices: qwenVoices,
      capabilities: ["preset_voices", "voice_design"],
    }),
  );
  assert.equal(designOnly.kind, "missing_preset");
  assert.equal(designOnly.missingPresetName, "qwen3-tts-1.7b-customvoice");
  assert.equal(designOnly.hidePresetRows, true);
  assert.equal(designOnly.canDesign, true);
  assert.equal(designOnly.canClone, false);

  const presetReady = providerVoiceNotice(
    makeVariantProvider("qwen3_tts", {
      variants: [
        variant("qwen3-tts-1.7b-customvoice", ["preset_voices"]),
        variant("qwen3-tts-1.7b-base", ["voice_cloning"]),
      ],
      voices: [...qwenVoices, realVoice("clone:one")],
      capabilities: ["preset_voices", "voice_cloning"],
    }),
  );
  assert.equal(presetReady.kind, "none");
  assert.equal(presetReady.hasPresetRows, true);
  assert.equal(presetReady.canClone, true);
  assert.equal(presetReady.canDesign, false);
});

// The preview player imports React and extensionless local modules. Tests run
// without node_modules, so a tiny loader maps React to a hook stub and the
// local specifiers to their .ts files; the controller logic then runs for real.
const REACT_STUB_URL =
  "data:text/javascript," +
  encodeURIComponent(
    "export const useEffect = () => {};" +
      "export const useState = (initial) => [typeof initial === 'function' ? initial() : initial, () => {}];" +
      "export const useCallback = (fn) => fn;",
  );

register(
  "data:text/javascript," +
    encodeURIComponent(`
export async function resolve(specifier, context, next) {
  if (specifier === "react") {
    return { url: ${JSON.stringify(REACT_STUB_URL)}, shortCircuit: true };
  }
  if (specifier.startsWith(".") && !/\\.[a-z0-9]+$/i.test(specifier)) {
    try {
      return await next(specifier + ".ts", context);
    } catch {
      // Fall through to the default resolution.
    }
  }
  return next(specifier, context);
}
`),
);

const { voicePreviewController } = await import("../lib/voicePreviewPlayer.ts");
const { api, ApiError } = await import("../api/client.ts");

function installFailingPreview(detail: Record<string, unknown>): () => void {
  const original = api.previewVoice;
  api.previewVoice = async () => {
    throw new ApiError(503, "Preview failed", detail);
  };
  return () => {
    api.previewVoice = original;
  };
}

test("voicePreviewPlayer parses gpu_error and lets exactly one consumer claim it", async () => {
  voicePreviewController.consumeError();
  const restore = installFailingPreview({
    code: "gpu_busy",
    message: "The GPU is busy with another job",
    engine_id: "dots_tts",
    gpu_error: "CUDA error: initialization failed",
    action: { type: "repair_runtime", engine_id: "dots_tts" },
  });

  try {
    await voicePreviewController.toggle("dots_tts:clone:one", {
      text: "Hello",
      voice: "clone:one",
    });
  } finally {
    restore();
  }

  const failed = voicePreviewController.getSnapshot();
  assert.ok(failed.errorId >= 1, "a new failure takes the next error ticket");
  assert.equal(failed.error, "The GPU is busy with another job");
  assert.equal(failed.structuredError?.code, "gpu_busy");
  assert.equal(failed.structuredError?.engineId, "dots_tts");
  assert.equal(failed.structuredError?.action?.type, "repair_runtime");
  assert.equal(
    failed.structuredError?.gpuError,
    "CUDA error: initialization failed",
  );

  // First claim wins; duplicates (StrictMode, second panel) get false.
  assert.equal(voicePreviewController.consumeError(failed.errorId), true);
  assert.equal(voicePreviewController.consumeError(failed.errorId), false);
  assert.equal(voicePreviewController.consumeError(failed.errorId), false);
  const cleared = voicePreviewController.getSnapshot();
  assert.equal(cleared.error, null);
  assert.equal(cleared.structuredError, null);
  assert.equal(cleared.errorId, failed.errorId, "clearing keeps the ticket");

  // A stale ticket can never consume a newer failure.
  voicePreviewController.consumeError();
  const restoreOom = installFailingPreview({
    code: "out_of_memory",
    message: "Not enough memory",
    gpu_error: "CUDA out of memory",
  });
  try {
    await voicePreviewController.toggle("dots_tts:clone:two", {
      text: "Hello",
      voice: "clone:two",
    });
  } finally {
    restoreOom();
  }
  const next = voicePreviewController.getSnapshot();
  assert.equal(next.errorId, failed.errorId + 1);
  assert.equal(voicePreviewController.consumeError(failed.errorId), false);
  assert.equal(next.structuredError?.gpuError, "CUDA out of memory");
  assert.equal(voicePreviewController.consumeError(next.errorId), true);
  assert.equal(voicePreviewController.consumeError(next.errorId), false);
});

test("voicePreviewPlayer leaves gpuError null when the engine reported none", async () => {
  voicePreviewController.consumeError();
  const restore = installFailingPreview({
    code: "kernel_missing",
    message: "A required component is missing",
  });
  try {
    await voicePreviewController.toggle("kokoro:af_heart", {
      text: "Hello",
      voice: "af_heart",
    });
  } finally {
    restore();
  }

  const snap = voicePreviewController.getSnapshot();
  assert.equal(snap.structuredError?.gpuError, null);
  // consumeError without an id claims whatever error is current.
  assert.equal(voicePreviewController.consumeError(), true);
  assert.equal(voicePreviewController.consumeError(), false);
});
