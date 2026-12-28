import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import type {
  ActivityItem,
  EngineCatalogEntry,
  EngineRuntimeStatus,
  EngineVariantEntry,
} from "../api/types.ts";
import {
  computeSetupPlan,
  estimatedTimeLabelForBytes,
  extractBackendSetupSteps,
  extractInstallFailure,
  findAudioCppRuntimeActivityProgress,
  findEngineActivityProgress,
  findSpacyActivityProgress,
  findVariantActivityProgress,
  pickDefaultSetupVariant,
  RUNTIME_ESTIMATE_BYTES,
} from "../components/models/setupSteps.ts";
import {
  licenseFallbackForVariant,
  licenseInfoForEngine,
} from "../lib/engineLicenses.ts";

function readSrc(rel: string): string {
  return readFileSync(new URL(rel, import.meta.url), "utf8");
}

const MB = 1024 ** 2;
const GB = 1024 ** 3;

function variant(
  overrides: Partial<EngineVariantEntry> = {},
): EngineVariantEntry {
  return {
    id: "demo-small",
    engine_id: "demo",
    name: "Demo Small",
    repo_id: "demo/small",
    size_bytes: 400 * MB,
    size_label: "400 MB",
    languages: ["en"],
    license_name: "Apache License 2.0",
    license_url: "https://example.test/license",
    requires_license_acceptance: false,
    acceptance_key: "demo:apache-2.0",
    quality_notes: "Small and fast.",
    supports_cloning: false,
    installed: false,
    ready: false,
    is_default: true,
    capabilities: ["preset_voices"],
    capability_labels: ["Preset voices"],
    state: "not_installed",
    size_on_disk: 0,
    runtime_required: true,
    runtime_installed: false,
    runtime_state: "not_installed",
    compatible: true,
    ...overrides,
  };
}

const RUNTIME_IDLE: EngineRuntimeStatus = {
  engine_id: "demo",
  state: "not_installed",
  installed: false,
  source_dir: "",
  version: "",
  log_path: "",
  self_test: {},
  reason: "",
};

function engine(overrides: Partial<EngineCatalogEntry> = {}): EngineCatalogEntry {
  return {
    id: "demo",
    name: "Demo TTS",
    version: "1.0.0",
    description: "A demo engine.",
    help_text: "",
    author: "Demo",
    license_name: "Apache License 2.0",
    license_url: "https://example.test/license",
    languages: ["en"],
    capabilities: ["preset_voices"],
    capability_labels: ["Preset voices"],
    variants: [variant()],
    active_variant: "",
    installed_count: 0,
    ready_count: 0,
    runtime: RUNTIME_IDLE,
    runtime_required: true,
    compatibility: {
      engine_id: "demo",
      compatible: true,
      reasons: [],
      warnings: [],
      hardware: {},
    },
    installed_size_bytes: 0,
    installed_size_label: "0 MB",
    total_size_bytes: 400 * MB,
    total_size_label: "400 MB",
    enabled: true,
    unavailable_reason: "",
    ...overrides,
  };
}

function activity(overrides: Partial<ActivityItem> = {}): ActivityItem {
  return {
    id: "act-1",
    kind: "model_download",
    title: "Installing Demo Small",
    state: "running",
    subtitle: "Downloading Demo Small",
    progress: null,
    speed_bps: null,
    eta_seconds: null,
    started_at: 1,
    finished_at: null,
    updated_at: 2,
    result_summary: "",
    error: "",
    log_path: "",
    route: "",
    actions: [],
    metadata: { engine_id: "demo", variant_id: "demo-small" },
    active: true,
    needs_attention: false,
    finished: false,
    ...overrides,
  };
}

const RUNTIME_READY: EngineRuntimeStatus = {
  ...RUNTIME_IDLE,
  state: "installed",
  installed: true,
};

test("fresh state: Install, every step waiting, download estimate", () => {
  const plan = computeSetupPlan({ engine: engine() });

  assert.equal(plan.primaryAction, "install");
  assert.equal(plan.primaryLabel, "Install");
  assert.equal(plan.primaryDisabled, false);
  assert.equal(plan.isResume, false);
  assert.equal(plan.hasChoice, false);
  assert.deepEqual(
    plan.steps.map((step) => [step.id, step.status]),
    [
      ["runtime", "waiting"],
      ["weights", "waiting"],
      ["verify", "waiting"],
    ],
  );
  assert.equal(plan.downloadBytes, RUNTIME_ESTIMATE_BYTES + 400 * MB);
  assert.equal(plan.diskNeededBytes, Math.round(plan.downloadBytes * 1.15));
  assert.equal(plan.estimatedTimeLabel, "< 1 min");
});

test("fresh state: incompatible hardware disables Install", () => {
  const plan = computeSetupPlan({
    engine: engine({
      compatibility: {
        engine_id: "demo",
        compatible: false,
        reasons: ["No CUDA device."],
        warnings: [],
        hardware: {},
      },
    }),
  });
  assert.equal(plan.primaryAction, "install");
  assert.equal(plan.primaryDisabled, true);
});

test("interrupted setup: runtime installed, weights missing -> Continue setup", () => {
  const plan = computeSetupPlan({
    engine: engine({
      runtime: RUNTIME_READY,
      variants: [
        variant({
          runtime_installed: true,
          runtime_state: "installed",
        }),
      ],
    }),
  });

  const byId = new Map(plan.steps.map((step) => [step.id, step]));
  assert.equal(byId.get("runtime")?.status, "done");
  assert.equal(byId.get("weights")?.status, "waiting");
  assert.equal(byId.get("verify")?.status, "waiting");
  assert.equal(plan.isResume, true);
  assert.equal(plan.primaryAction, "continue");
  assert.equal(plan.primaryLabel, "Continue setup");
  assert.equal(plan.primaryDisabled, false);
  // The runtime is already there, so only the weights count as download.
  assert.equal(plan.downloadBytes, 400 * MB);
  assert.equal(plan.estimatedTimeLabel, "< 1 min");
});

test("interrupted setup: busy weights download shows running progress", () => {
  const plan = computeSetupPlan({
    engine: engine({
      runtime: RUNTIME_READY,
      busy: true,
      busy_variant: "demo-small",
      variants: [variant({ runtime_installed: true })],
    }),
    activityItems: [
      activity({ kind: "model_download", state: "running", progress: 0.42 }),
    ],
  });

  const weights = plan.steps.find((step) => step.id === "weights");
  assert.equal(weights?.status, "running");
  assert.equal(weights?.progress, 0.42);
  assert.equal(plan.primaryAction, "running");
  assert.equal(plan.primaryLabel, "Installing...");
  assert.equal(plan.primaryDisabled, true);
});

test("failed setup: failed activity -> Retry setup with the failure reason", () => {
  const plan = computeSetupPlan({
    engine: engine({
      variants: [variant({ installed: false, ready: false })],
    }),
    activityItems: [
      activity({
        kind: "model_download",
        state: "failed",
        progress: 0.6,
        error: "Network connection dropped.",
      }),
    ],
  });

  const weights = plan.steps.find((step) => step.id === "weights");
  assert.equal(weights?.status, "failed");
  assert.equal(weights?.error, "Network connection dropped.");
  assert.match(weights?.detail ?? "", /Network connection dropped/);
  assert.equal(plan.primaryAction, "retry");
  assert.equal(plan.primaryLabel, "Retry setup");
  assert.equal(plan.primaryDisabled, false);
});

test("failed setup: broken weights -> Retry setup and a failed ready check", () => {
  const plan = computeSetupPlan({
    engine: engine({
      variants: [
        variant({
          installed: true,
          ready: false,
          state: "broken",
          broken_reason: "Weight files are incomplete.",
        }),
      ],
    }),
  });

  const weights = plan.steps.find((step) => step.id === "weights");
  const verify = plan.steps.find((step) => step.id === "verify");
  assert.equal(weights?.status, "failed");
  assert.equal(weights?.error, "Weight files are incomplete.");
  assert.equal(verify?.status, "failed");
  assert.equal(plan.primaryAction, "retry");
  assert.equal(plan.primaryLabel, "Retry setup");
});

test("failed setup: broken runtime alone -> Retry setup", () => {
  const plan = computeSetupPlan({
    engine: engine({
      runtime: {
        ...RUNTIME_IDLE,
        state: "broken",
        reason: "The isolated Python environment is damaged.",
      },
    }),
  });

  const runtime = plan.steps.find((step) => step.id === "runtime");
  assert.equal(runtime?.status, "failed");
  assert.equal(runtime?.error, "The isolated Python environment is damaged.");
  assert.equal(plan.primaryAction, "retry");
});

test("done setup: a ready variant is installed without a forced Use action", () => {
  const plan = computeSetupPlan({
    engine: engine({
      runtime: RUNTIME_READY,
      ready_count: 1,
      installed_count: 1,
      variants: [
        variant({
          installed: true,
          ready: true,
          state: "installed",
          active: false,
        }),
      ],
    }),
  });

  for (const step of plan.steps) assert.equal(step.status, "done");
  assert.equal(plan.primaryAction, "none");
  assert.equal(plan.primaryLabel, "Installed");
  assert.equal(plan.primaryDisabled, true);
  assert.equal(plan.downloadBytes, 0);
  assert.equal(plan.diskNeededBytes, 0);
  assert.equal(plan.estimatedTimeLabel, "< 1 min");
});

test("done setup: legacy active flag does not gate a ready variant", () => {
  const plan = computeSetupPlan({
    engine: engine({
      runtime: RUNTIME_READY,
      ready_count: 1,
      installed_count: 1,
      active_variant: "demo-small",
      variants: [
        variant({
          installed: true,
          ready: true,
          state: "installed",
          active: true,
        }),
      ],
    }),
  });

  assert.equal(plan.primaryAction, "none");
  assert.equal(plan.primaryLabel, "Installed");
  assert.equal(plan.primaryDisabled, true);
  assert.ok(plan.steps.every((step) => step.status === "done"));
});

test("license step comes before the download and repeats until accepted", () => {
  const engineWithLicense = engine({
    variants: [
      variant({
        requires_license_acceptance: true,
        acceptance_key: "demo:openrail-m",
        license_name: "OpenRAIL-M",
      }),
    ],
  });

  const pending = computeSetupPlan({ engine: engineWithLicense });
  assert.equal(pending.steps[0].id, "license");
  assert.equal(pending.steps[0].status, "waiting");
  assert.match(pending.steps[0].detail, /OpenRAIL-M/);
  assert.ok(
    pending.steps.findIndex((step) => step.id === "license") <
      pending.steps.findIndex((step) => step.id === "weights"),
  );
  assert.equal(pending.primaryAction, "install");

  const accepted = computeSetupPlan({
    engine: engineWithLicense,
    acceptedLicenses: ["demo:openrail-m"],
  });
  assert.equal(accepted.steps[0].id, "license");
  assert.equal(accepted.steps[0].status, "done");
});

test("license is skipped for variants without an acceptance requirement", () => {
  const plan = computeSetupPlan({
    engine: engine({
      variants: [variant({ requires_license_acceptance: false })],
    }),
  });
  assert.equal(
    plan.steps.some((step) => step.id === "license"),
    false,
  );
});

test("pickDefaultSetupVariant: resume, active, installed, default, first", () => {
  const recommended = variant({ id: "recommended", is_default: true });
  const broken = variant({
    id: "broken",
    is_default: false,
    installed: true,
    ready: false,
    state: "broken",
  });
  const optional = variant({ id: "optional", is_default: false });
  const installedOther = variant({
    id: "installed-other",
    is_default: false,
    installed: true,
    ready: true,
    state: "installed",
  });
  const active = variant({
    id: "active",
    is_default: false,
    installed: true,
    ready: true,
    state: "installed",
    active: true,
  });

  // 1. An interrupted or broken install always resumes first.
  assert.equal(
    pickDefaultSetupVariant(
      engine({ variants: [recommended, broken, optional] }),
    )?.id,
    "broken",
  );

  assert.equal(
    pickDefaultSetupVariant(
      engine({
        variants: [
          variant({ id: "installed-no-runtime", is_default: false, installed: true }),
          recommended,
        ],
      }),
    )?.id,
    "installed-no-runtime",
  );

  // 2. An active variant beats other installed variants and the default.
  assert.equal(
    pickDefaultSetupVariant(
      engine({ variants: [recommended, installedOther, active] }),
    )?.id,
    "active",
  );

  // 3. Installed/ready wins over an uninstalled default variant.
  assert.equal(
    pickDefaultSetupVariant(engine({ variants: [recommended, installedOther] }))?.id,
    "installed-other",
  );

  // 4. Nothing installed: the default variant, else the first one.
  assert.equal(
    pickDefaultSetupVariant(engine({ variants: [optional, recommended] }))?.id,
    "recommended",
  );

  assert.equal(
    pickDefaultSetupVariant(
      engine({ variants: [optional, variant({ id: "second", is_default: false })] }),
    )?.id,
    "optional",
  );

  assert.equal(pickDefaultSetupVariant(engine({ variants: [] })), null);
});

test("variant choice is offered only when several variants exist", () => {
  const single = computeSetupPlan({
    engine: engine({ variants: [variant({ id: "a" })] }),
  });
  assert.equal(single.hasChoice, false);

  const many = computeSetupPlan({
    engine: engine({
      variants: [variant({ id: "a" }), variant({ id: "b", is_default: false })],
    }),
  });
  assert.equal(many.hasChoice, true);

  const chosen = computeSetupPlan({
    engine: engine({
      variants: [variant({ id: "a" }), variant({ id: "b", is_default: false })],
    }),
    variantId: "b",
  });
  assert.equal(chosen.selectedVariant?.id, "b");
});

test("activity progress surfaces runtime and weight stages with percentages", () => {
  const demo = engine();

  const runtime = findEngineActivityProgress({
    engine: demo,
    activityItems: [
      activity({
        kind: "runtime_install",
        subtitle: "Creating the demo runtime",
        progress: 0.21,
      }),
    ],
    variantId: "demo-small",
  });
  assert.equal(runtime?.percent, 21);
  assert.equal(runtime?.label, "Creating the demo runtime");
  assert.equal(runtime?.progress, 0.21);

  const download = findEngineActivityProgress({
    engine: demo,
    activityItems: [
      activity({
        kind: "model_download",
        subtitle: "Downloading weights",
        progress: 0.45,
      }),
    ],
    variantId: "demo-small",
  });
  assert.equal(download?.percent, 45);
  assert.equal(download?.label, "Downloading weights");

  const finished = findEngineActivityProgress({
    engine: demo,
    activityItems: [
      activity({
        kind: "model_download",
        subtitle: "Downloading weights",
        progress: 1,
        state: "completed",
        active: false,
      }),
    ],
  });
  assert.equal(finished, null);
});

test("permissive MIT Chatterbox needs no acceptance, restrictive models still do", () => {
  assert.equal(licenseInfoForEngine("chatterbox")?.requiresAcceptance, false);
  assert.equal(licenseInfoForEngine("kokoro")?.requiresAcceptance, false);
  for (const gated of [
    "supertonic",
    "pocket_tts",
    "breeze_tts_2",
    "omnivoice",
  ]) {
    assert.equal(
      licenseInfoForEngine(gated)?.requiresAcceptance,
      true,
      `${gated} must keep its acceptance step`,
    );
  }
  const dynamic = licenseInfoForEngine("piper_tts", {
    engine_id: "piper_tts",
    engine_name: "Piper TTS",
    license_name: "MIT",
    license_url: "https://huggingface.co/rhasspy/piper-voices",
    acceptance_key: "piper_tts:mit-2026",
    requires_acceptance: true,
    summary: "Piper TTS voice dataset terms are unclear; review before use.",
    restrictions: ["Commercial use: Unclear."],
  });
  assert.equal(dynamic?.requiresAcceptance, true);
  assert.equal(dynamic?.acceptanceKey, "piper_tts:mit-2026");
  assert.deepEqual(dynamic?.restrictions, ["Commercial use: Unclear."]);
});

test("spaCy language install progress comes from the activity registry", () => {
  const live = findSpacyActivityProgress({
    modelId: "es_core_news_sm",
    activityItems: [
      activity({
        id: "spacy:es_core_news_sm",
        kind: "model_download",
        title: "Installing spaCy language model Spanish (es)",
        subtitle: "Downloading es_core_news_sm",
        progress: 0.42,
        metadata: {
          engine_id: "spacy",
          model_id: "es_core_news_sm",
          variant_id: "spacy:es_core_news_sm",
        },
      }),
    ],
  });
  assert.equal(live?.percent, 42);
  assert.equal(live?.progress, 0.42);
  assert.equal(live?.label, "Downloading es_core_news_sm");

  const otherModel = findSpacyActivityProgress({
    modelId: "fr_core_news_sm",
    activityItems: [
      activity({
        id: "spacy:es_core_news_sm",
        kind: "model_download",
        metadata: {
          engine_id: "spacy",
          model_id: "es_core_news_sm",
          variant_id: "spacy:es_core_news_sm",
        },
      }),
    ],
  });
  assert.equal(otherModel, null);

  const finished = findSpacyActivityProgress({
    modelId: "es_core_news_sm",
    activityItems: [
      activity({
        id: "spacy:es_core_news_sm",
        kind: "model_download",
        state: "completed",
        active: false,
        metadata: { engine_id: "spacy", model_id: "es_core_news_sm" },
      }),
    ],
  });
  assert.equal(finished, null);
});

test("spaCy rows use an Install action, inline activity progress and no Cancel button", () => {
  const page = readSrc("../pages/ModelsPage.tsx");
  const start = page.indexOf("title={`spaCy languages");
  const end = page.indexOf("</ListSection>", start);
  const section = page.slice(start, end);
  assert.ok(section.includes("findSpacyActivityProgress"), "spaCy progress reads the activity registry");
  assert.ok(section.includes("<ProgressBar"), "the loading bar renders inside the section row");
  assert.ok(section.includes("Installing"), "installing shows a loading indicator");
  assert.ok(section.includes("Removing ${entry.label}"), "removing shows a loading indicator");
  assert.ok(section.includes("Install"), "the available action is Install");
  assert.equal(section.includes("Cancel"), false, "no Cancel button appears in the spaCy section");
  assert.equal(/>\s*Download\s*</.test(section), false, "the old Download label is gone");
});

test("estimated time bands stay plain", () => {
  assert.equal(estimatedTimeLabelForBytes(0), "< 1 min");
  assert.equal(estimatedTimeLabelForBytes(200 * MB), "< 1 min");
  assert.equal(estimatedTimeLabelForBytes(2 * GB), "2-4 min");
  assert.equal(estimatedTimeLabelForBytes(8 * GB), "5-10 min");
  assert.equal(estimatedTimeLabelForBytes(20 * GB), "15+ min");
});

test("engine dialog lists variants directly and closes right after Install", () => {
  const dialog = readSrc("../components/models/EngineDialog.tsx");

  assert.equal(dialog.includes("RadioCardGroup"), false);
  assert.equal(dialog.includes("SetupStepRow"), false);
  assert.equal(dialog.includes("Setup steps"), false);
  assert.equal(dialog.includes("Checkbox"), false);
  assert.ok(dialog.includes("installVariant"), "one shared install action");
  assert.ok(
    !dialog.slice(dialog.indexOf("const installVariant"), dialog.indexOf("const handleRemoveVariant")).includes("onClose()"),
    "Install keeps the Setup pop-up open to show live progress",
  );
  assert.ok(dialog.includes("onLicenseRequired"), "gated installs open the license pop-up");
  assert.ok(dialog.includes("findEngineActivityProgress"), "busy rows show live progress");
  assert.equal(dialog.includes("Add weights"), false, "custom weights are removed");
  assert.ok(
    dialog.includes("<DeviceChip routing={engine.routing} />"),
    "the summary strip shows the hardware DeviceChip",
  );
  assert.match(
    dialog,
    /variant="accent"[\s\S]{0,200}Install/,
    "Install is the accent primary action",
  );
  assert.equal(dialog.includes("Not installed"), false, "no redundant Not installed badge");
  assert.equal(dialog.includes("Installs with first model"), false, "no Installs with first model row");
  for (const label of ["Installed", "Installing", "Broken"]) {
    assert.ok(dialog.includes(label), `${label} status label exists`);
  }
  assert.equal(dialog.includes("onUse"), false, "installed variants never require a Use action");
  assert.equal(dialog.includes("In use"), false, "rows do not gate features on an active variant");
  assert.ok(
    dialog.includes("sharedCapabilities"),
    "capability preferences remain only for capabilities shared by several ready variants",
  );
  assert.ok(
    dialog.includes("Installed models unlock their features automatically"),
    "the dialog explains that installing variants unlocks features",
  );
});

test("Models page rows show inline install progress and a cancel action", () => {
  const page = readSrc("../pages/ModelsPage.tsx");

  assert.ok(page.includes("findEngineActivityProgress"), "rows reuse the shared matcher");
  assert.ok(page.includes("handleCancelEngine"), "rows cancel the running install");
  assert.ok(page.includes("onLicenseRequired"), "the dialog opens the license pop-up");
  assert.ok(page.includes("EngineLicenseAcceptanceModal"), "the separate license modal is wired");
});

test("model storage is one locked folder with no multi-folder controls", () => {
  const control = readSrc("../components/models/ModelFoldersControl.tsx");

  for (const removed of [
    "Add folder",
    "Default for new installs",
    "Remove from list",
  ]) {
    assert.equal(
      control.includes(removed),
      false,
      `${removed} is removed from the storage control`,
    );
  }
  assert.equal(control.includes("addModelStorageFolder"), false);
  assert.equal(control.includes("removeModelStorageFolder"), false);
  assert.equal(control.includes('type="radio"'), false, "no default-folder radio remains");

  assert.ok(control.includes("folder?.path"), "the active folder path is rendered");
  assert.ok(control.includes("folder?.free_label"), "the folder's free space is rendered");
  assert.ok(control.includes("installedCount"), "the installed model count is rendered");
  assert.ok(control.includes("Open folder"), "the folder can still be opened");
  assert.ok(control.includes("FileBrowserModal"), "choosing a folder uses the in-app browser");
  assert.ok(control.includes("api.setActiveModelStorageFolder"), "choosing saves the single folder");
  assert.ok(control.includes('queryKey: ["model-storage"]'), "the shared storage query is reused");
  assert.ok(control.includes('queryKey: ["models-catalog"]'), "installs refresh after a change");

  // One-time setup: choose before configuring, change only while unlocked.
  assert.ok(control.includes("Choose folder"));
  assert.ok(control.includes("Change folder"));
  assert.ok(control.includes("!locked"));
  assert.ok(
    control.includes(
      "Locked while models are installed. Remove all installed models to change this folder.",
    ),
    "the locked state explains how to unlock the folder",
  );
});

test("Models page prefers the active model folder's free space over the catalog", () => {
  const page = readSrc("../pages/ModelsPage.tsx");

  assert.ok(
    page.includes('queryKey: ["model-storage"]'),
    "the page shares the storage query",
  );
  assert.ok(
    page.includes(
      "storageData?.folder?.free_label ||",
    ),
    "the active folder free space is preferred",
  );
  assert.ok(
    page.indexOf("storageData?.folder?.free_label") <
      page.indexOf("catalogData?.disk_free_label"),
    "the catalog label is only the last fallback",
  );
  assert.ok(
    !page.includes("catalogData.disk_free_label"),
    "the header and Models disk row no longer read the catalog label directly",
  );
  assert.equal(page.includes("moveModelVariant"), false, "no move-between-folders action remains");
});

test("EngineDialog keeps one-time folder setup and no per-install override", () => {
  const dialog = readSrc("../components/models/EngineDialog.tsx");

  assert.equal(dialog.includes("targetFolder"), false, "no per-install folder override");
  assert.equal(dialog.includes("onMoveVariant"), false, "no move-between-folders action");
  assert.equal(dialog.includes("canMove"), false);
  assert.ok(dialog.includes("model_storage_configured"), "setup reads the configured flag");
  assert.ok(dialog.includes("storageData?.locked"), "setup stops once the folder is locked");
  assert.ok(dialog.includes("api.setActiveModelStorageFolder"), "setup saves the single folder");
  assert.ok(dialog.includes("Choose a Model Storage Folder"), "setup uses the folder browser");
});

test("install failure prefers structured backend metadata", () => {
  const failure = extractInstallFailure({
    engine: engine(),
    activityItems: [
      activity({
        state: "failed",
        error: "Download failed.",
        metadata: {
          engine_id: "demo",
          variant_id: "demo-small",
          error_category: "auth",
          remediation: "Add a token and retry.",
          action_hint: "hf_token",
        },
      }),
    ],
  });

  assert.equal(failure?.error, "Download failed.");
  assert.equal(failure?.category, "auth");
  assert.equal(failure?.remediation, "Add a token and retry.");
  assert.equal(failure?.actionHint, "hf_token");
  assert.equal(failure?.variantId, "demo-small");
});

test("install failure falls back to a plain classifier", () => {
  const failure = extractInstallFailure({
    engine: engine(),
    activityItems: [
      activity({
        state: "failed",
        active: false,
        error: "Runtime setup failed: Python import error for torch.",
      }),
    ],
  });

  assert.equal(failure?.category, "runtime");
  assert.equal(failure?.actionHint, "repair");
  assert.match(failure?.remediation ?? "", /Repair the audio.cpp runtime/);
});

test("install failure is null when nothing failed or the model is ready", () => {
  assert.equal(
    extractInstallFailure({
      engine: engine(),
      activityItems: [activity({ state: "completed", active: false })],
    }),
    null,
  );

  assert.equal(
    extractInstallFailure({
      engine: engine({
        variants: [
          variant({ id: "demo-small", installed: true, ready: true, state: "installed" }),
        ],
      }),
      activityItems: [activity({ state: "failed", error: "Old failure." })],
      variantId: "demo-small",
    }),
    null,
  );
});

test("backend setup steps come from the live or failed activity", () => {
  const steps = [
    { id: "preflight", label: "Preflight", state: "done" },
    { id: "runtime", label: "Runtime", state: "running", detail: "Creating venv" },
    { id: "weights", label: "Model files", state: "pending" },
    { id: "verify", label: "Ready check", state: "pending" },
  ];

  const live = extractBackendSetupSteps({
    engine: engine(),
    activityItems: [
      activity({
        metadata: {
          engine_id: "demo",
          variant_id: "demo-small",
          setup_steps: JSON.stringify(steps),
        },
      }),
    ],
  });
  assert.deepEqual(
    live?.map((step) => [step.id, step.state]),
    [
      ["preflight", "done"],
      ["runtime", "running"],
      ["weights", "pending"],
      ["verify", "pending"],
    ],
  );
  assert.equal(live?.[1].detail, "Creating venv");

  const failed = extractBackendSetupSteps({
    engine: engine(),
    activityItems: [
      activity({
        state: "failed",
        active: false,
        error: "Download stopped.",
        metadata: {
          engine_id: "demo",
          variant_id: "demo-small",
          setup_steps: steps,
        } as unknown as ActivityItem["metadata"],
      }),
    ],
  });
  assert.equal(failed?.length, 4);

  assert.equal(
    extractBackendSetupSteps({
      engine: engine(),
      activityItems: [activity({ metadata: { engine_id: "demo", variant_id: "demo-small" } })],
    }),
    null,
  );
});

test("engine about pop-up shows long notes inline without a More details toggle", () => {
  const about = readSrc("../components/models/EngineAboutModal.tsx");

  assert.equal(about.includes("More details"), false, "no disclosure button remains");
  assert.equal(about.includes("Hide details"), false);
  assert.equal(about.includes("aria-expanded"), false, "nothing collapses");
  assert.equal(about.includes("useState"), false, "the pop-up holds no expand state");

  assert.ok(about.includes("engine.help_text"), "the engine help text renders inline");
  for (const note of ["qualityNotes", "watermarkNotes", "runtimeNotes"]) {
    assert.ok(about.includes(note), `${note} renders inline`);
  }
  assert.ok(
    about.includes("detailNotes.map"),
    "the long notes render as plain stacked paragraphs",
  );
  assert.ok(
    about.includes("text-[12px] leading-relaxed text-[var(--c-ink-3)]"),
    "the detail paragraphs stay calm and muted",
  );

  const detailsIndex = about.indexOf("{detailNotes.length > 0");
  const tableIndex = about.indexOf("<dl");
  assert.ok(detailsIndex > -1, "the detail block exists");
  assert.ok(
    detailsIndex < tableIndex,
    "the detail paragraphs sit before the metadata table",
  );
  assert.ok(
    about.includes("border-t border-[var(--c-border)]"),
    "the metadata table only draws its top hairline",
  );
  assert.equal(
    about.includes("border-y border-[var(--c-border)]"),
    false,
    "no bottom divider trails under the final Links row",
  );
});

test("engine setup keeps one badge, one action per row and no step checklist", () => {
  const dialog = readSrc("../components/models/EngineDialog.tsx");

  assert.equal(dialog.includes("backendSteps"), false, "no 4-step checklist table");
  assert.equal(dialog.includes("SetupStepRecord"), false);
  assert.equal(dialog.includes("SETUP_STEP"), false);
  assert.ok(dialog.includes("variantBadge("), "one shared badge helper per row");
  assert.ok(dialog.includes("Use for:"), "the optional role selector is present");
  assert.ok(dialog.includes("Choose..."), "the one-time folder bar offers a picker");
  assert.ok(dialog.includes("Use this folder"), "the one-time folder bar confirms the choice");
  assert.ok(dialog.includes("audio.cpp runtime:"), "the utility row names the runtime");
  assert.ok(
    dialog.includes('runtime.state === "update_required"') &&
      dialog.includes('runtime.state === "broken"') &&
      dialog.includes("runtime.installed"),
    "the runtime bar renders when the runtime is installed, broken, updating or needs an update",
  );
  assert.ok(
    dialog.includes("border-t border-[var(--c-border)] pt-2.5"),
    "the runtime bar is a quiet hairline strip",
  );

  // Reading order: summary, folder, alert, model list (progress lives inside
  // the Available models rows), then the quiet runtime utility row.
  const folderIndex = dialog.indexOf("{needsStorageChoice &&");
  const alertIndex = dialog.indexOf("{installFailure ?");
  const listIndex = dialog.indexOf('<div className="w-full">');
  assert.ok(
    dialog.includes('<div className="w-full">'),
    "the model list spans the full width of its parent without a boxed container",
  );
  assert.equal(
    dialog.includes("divide-y divide-[var(--c-border)]"),
    false,
    "there are no dividers between model rows",
  );
  assert.equal(
    dialog.includes("px-3.5 py-3.5"),
    false,
    "model rows have no horizontal padding of their own",
  );
  assert.equal(
    dialog.includes("sm:px-4"),
    false,
    "model rows stay edge-to-edge with their parent at every width",
  );
  const progressIndex = dialog.indexOf("{engine.busy &&");
  const variantProgressIndex = dialog.indexOf(
    "label={`${variant.name} install progress`}",
  );
  const utilityIndex = dialog.indexOf("border-t border-[var(--c-border)] pt-2.5");
  assert.ok(folderIndex > -1 && folderIndex < alertIndex, "folder bar precedes the alert");
  assert.ok(alertIndex < listIndex, "the single alert precedes the model list");
  assert.ok(
    progressIndex > listIndex && variantProgressIndex > listIndex,
    "loading bars render inside the Available models container, not above it",
  );
  assert.ok(listIndex < utilityIndex, "the runtime utility row closes the body");

  // Every variant shows its Hugging Face repository as a minimal link.
  assert.ok(dialog.includes("https://huggingface.co/${variant.repo_id}"));
  assert.ok(dialog.includes("huggingface.co/{variant.repo_id}"));
  // All languages are listed without truncation.
  assert.ok(dialog.includes("<LanguageBadgeList"));
  assert.ok(!dialog.includes('<span className="truncate">{languages}</span>'));
  // The runtime row icon is plain, with no background or outline box.
  assert.ok(dialog.includes('<Wrench className="h-3.5 w-3.5 shrink-0"'));
  assert.ok(!dialog.includes("flex h-7 w-7 shrink-0 items-center justify-center"));

  // Removal keeps local state in sync while the caller refreshes the catalog.
  assert.ok(dialog.includes("removingId"), "a removal is tracked locally");
  assert.ok(dialog.includes("await onRemove(variant)"), "removal is awaited before resetting");
  assert.ok(dialog.includes("Removing ${variant.name}"), "the row shows a removal spinner");
});

test("removing a model checks the response and refreshes every model query", () => {
  const page = readSrc("../pages/ModelsPage.tsx");

  assert.ok(
    page.includes("const res = await api.removeVariant(entry.id)"),
    "the removal response is inspected",
  );
  assert.ok(
    page.includes("res?.removed === false"),
    "a refused removal does not toast success",
  );
  assert.ok(
    page.includes("toastError(`Could not remove ${entry.name}.`)"),
    "a refused removal reports the failure",
  );
  assert.ok(page.includes("onRemove={handleRemoveVariant}"), "the dialog uses the shared handler");
  for (const queryKey of [
    "models-catalog",
    "providers",
    "model-storage",
    "models-memory",
  ]) {
    assert.ok(
      page.includes(`queryKey: ["${queryKey}"]`),
      `${queryKey} is invalidated after removal`,
    );
  }
  assert.ok(
    page.includes("await refreshModels();"),
    "the page waits for the refresh before finishing",
  );
});

test("folder availability warns only when the backend says it is unavailable", () => {
  const control = readSrc("../components/models/ModelFoldersControl.tsx");

  assert.equal(
    control.includes("!folder.available"),
    false,
    "a missing available field never triggers the warning",
  );
  assert.ok(
    control.includes("folder?.available === false"),
    "the warning requires an explicit false",
  );
  assert.ok(control.includes("Drive unavailable"), "the warning still renders when false");
});


test("shared model download progress matches by variant id", () => {
  const alignerId = "qwen3-forced-aligner-0.6b";
  const live = findVariantActivityProgress({
    variantId: alignerId,
    engineId: "qwen3_forced_aligner",
    activityItems: [
      activity({
        id: `model_download:${alignerId}`,
        kind: "model_download",
        title: "Installing Qwen3 Forced Aligner 0.6B (Q8_0)",
        subtitle: "Downloading qwen3-forced-aligner-0.6b-q8_0.gguf (34%)",
        progress: 0.34,
        metadata: {
          engine_id: "qwen3_forced_aligner",
          variant_id: alignerId,
        },
      }),
    ],
  });
  assert.equal(live?.percent, 34);
  assert.equal(live?.progress, 0.34);
  assert.equal(live?.label, "Downloading qwen3-forced-aligner-0.6b-q8_0.gguf (34%)");

  assert.equal(
    findVariantActivityProgress({
      variantId: "another-model",
      activityItems: [activity({ metadata: { variant_id: alignerId } })],
    }),
    null,
  );
  assert.equal(
    findVariantActivityProgress({
      variantId: alignerId,
      activityItems: [
        activity({
          metadata: { engine_id: "qwen3_forced_aligner", variant_id: alignerId },
          state: "completed",
          active: false,
        }),
      ],
    }),
    null,
  );
});

test("aligner download surfaces inline progress in Models and Settings", () => {
  const page = readSrc("../pages/ModelsPage.tsx");
  const banners = readSrc("../components/models/AudioCppRuntimeBanners.tsx");
  const settings = readSrc("../pages/settings/SystemCategory.tsx");
  assert.ok(page.includes("findVariantActivityProgress"));
  assert.ok(page.includes("handleDownloadAligner"));
  assert.ok(page.includes("<AudioCppRuntimeBanners"));
  const alignerStart = banners.indexOf("Shared word-level aligner not downloaded yet");
  const alignerEnd = banners.indexOf("</Alert>", alignerStart);
  const section = banners.slice(alignerStart, alignerEnd);
  assert.ok(section.includes("<ProgressBar"), "Models aligner shows a progress bar");
  assert.ok(section.includes("Starting the aligner download..."));
  assert.ok(settings.includes('to="/models"'), "Settings links cleanly to Models for runtime and aligner setup");
});

test("dynamic license fallback uses the catalog license summary", () => {
  const fallback = licenseFallbackForVariant(
    {
      engine_id: "sanotts",
      engine_name: "sanoTTS Nano",
      license_name: "GPL-3.0",
      license_url: "https://huggingface.co/ampixa/sanoTTS",
      acceptance_key: "",
      requires_acceptance: false,
      summary: "sanoTTS Nano: GPL-3.0. Commercial use: Yes. Copyleft.",
      restrictions: ["Copyleft."],
    },
    {
      engine_id: "sanotts",
      name: "sanoTTS tr 1.56M FP32 GGUF (Turkish, piperlite)",
      license_name: "GPL-3.0",
      license_url: "https://huggingface.co/ampixa/sanoTTS",
      acceptance_key: "",
      quality_notes: "Community audio.cpp model. Copyleft.",
    },
    "sanoTTS Nano",
  );
  assert.equal(fallback.engine_id, "sanotts");
  assert.equal(fallback.engine_name, "sanoTTS Nano");
  assert.equal(fallback.summary, "sanoTTS Nano: GPL-3.0. Commercial use: Yes. Copyleft.");
  assert.deepEqual(fallback.restrictions, ["Copyleft."]);
});

test("shared audio.cpp runtime update activity matches active runtime_update items", () => {
  const live = findAudioCppRuntimeActivityProgress([
    activity({
      id: "runtime_update:audio-cpp",
      kind: "runtime_update",
      title: "Updating audio.cpp to v0.9.9",
      subtitle: "Updating from v0.9.8 to v0.9.9",
      progress: 0.62,
      metadata: { engine_id: "audio-cpp", release_tag: "v0.9.9" },
    }),
  ]);
  assert.equal(live?.percent, 62);
  assert.equal(live?.progress, 0.62);
  assert.equal(live?.label, "Updating from v0.9.8 to v0.9.9");

  assert.equal(
    findAudioCppRuntimeActivityProgress([
      activity({
        id: "runtime_update:audio-cpp",
        kind: "runtime_update",
        state: "completed",
        active: false,
      }),
    ]),
    null,
  );
  assert.equal(
    findAudioCppRuntimeActivityProgress([
      activity({
        id: "model_download:kokoro",
        kind: "model_download",
        metadata: { engine_id: "kokoro" },
      }),
    ]),
    null,
  );
});
