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
  pickDefaultSetupVariant,
  RUNTIME_ESTIMATE_BYTES,
} from "../components/models/setupSteps.ts";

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
    dependency_installed: false,
    install_extra: "",
    pip_packages: [],
    is_core: true,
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
  python_path: "",
  source_dir: "",
  version: "",
  python_version: "",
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
      preferred_torch_index: "",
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
  python_version: "3.12.4",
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
  assert.equal(plan.estimatedTimeLabel, "2-4 min");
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
        preferred_torch_index: "cpu",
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

test("done setup: ready and inactive -> Use this model, all steps done", () => {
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
  assert.equal(plan.primaryAction, "use");
  assert.equal(plan.primaryLabel, "Use this model");
  assert.equal(plan.primaryDisabled, false);
  assert.equal(plan.downloadBytes, 0);
  assert.equal(plan.diskNeededBytes, 0);
  assert.equal(plan.estimatedTimeLabel, "< 1 min");
});

test("done setup: ready and active -> Ready and in use, disabled", () => {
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
  assert.equal(plan.primaryLabel, "Ready and in use");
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

test("pickDefaultSetupVariant: resumes broken and installed-without-runtime first", () => {
  const recommended = variant({ id: "recommended", is_default: true });
  const broken = variant({
    id: "broken",
    is_default: false,
    installed: true,
    ready: false,
    state: "broken",
  });
  const optional = variant({ id: "optional", is_default: false });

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

test("variant choice is offered only when several non-custom variants exist", () => {
  const single = computeSetupPlan({
    engine: engine({ variants: [variant({ id: "a" }), variant({ id: "custom", is_custom: true })] }),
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

test("estimated time bands stay plain", () => {
  assert.equal(estimatedTimeLabelForBytes(0), "< 1 min");
  assert.equal(estimatedTimeLabelForBytes(200 * MB), "< 1 min");
  assert.equal(estimatedTimeLabelForBytes(2 * GB), "2-4 min");
  assert.equal(estimatedTimeLabelForBytes(8 * GB), "5-10 min");
  assert.equal(estimatedTimeLabelForBytes(20 * GB), "15+ min");
});

test("no model-selection checkboxes remain in the engine dialog", () => {
  const dialog = readSrc("../components/models/EngineDialog.tsx");
  assert.equal(dialog.includes("Checkbox"), false);
  assert.equal(dialog.includes('type="checkbox"'), false);
  assert.equal(dialog.includes("type='checkbox'"), false);
  assert.ok(dialog.includes("RadioCardGroup"));
  assert.ok(dialog.includes("computeSetupPlan"));
});
