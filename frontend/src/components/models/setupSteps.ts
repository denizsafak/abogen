import type {
  ActivityItem,
  EngineCatalogEntry,
  EngineVariantEntry,
  SetupStepRecord,
} from "../../api/types";

/**
 * Engine setup helpers.
 *
 * Pure, side-effect free logic shared by the engine dialog, the Models page
 * and the tests: the pop-up lists variants directly and this module picks a
 * sensible starting variant, derives live activity progress and keeps the
 * download/disk estimates in one place.
 *
 * The Models page shows install progress inline, so an install started from
 * the pop-up never leaves a dialog open with a checklist to watch.
 */

export type SetupStepId = "license" | "runtime" | "weights" | "verify";

export type SetupStepStatus = "waiting" | "running" | "done" | "failed";

export interface SetupStep {
  id: SetupStepId;
  label: string;
  detail: string;
  status: SetupStepStatus;
  progress?: number;
  error?: string;
}

export interface SetupPlan {
  selectedVariant: EngineVariantEntry | null;
  hasChoice: boolean;
  steps: SetupStep[];
  downloadBytes: number;
  diskNeededBytes: number;
  estimatedTimeLabel: string;
  primaryAction: "install" | "continue" | "retry" | "running" | "none";
  primaryLabel: string;
  primaryDisabled: boolean;
  isResume: boolean;
}

/** Rough shared audio.cpp native runtime download estimate (about 90 MB). */
export const RUNTIME_ESTIMATE_BYTES = Math.round(90 * 1024 ** 2);

/** Extra disk headroom while a download is extracted into place. */
export const DISK_HEADROOM = 1.15;

const RUNTIME_ACTIVITY_KINDS = [
  "runtime_install",
  "runtime_repair",
  "runtime_update",
];
const MODEL_ACTIVITY_KINDS = ["model_download", "huggingface"];

/** Kinds that describe an install in flight, in either stage. */
export const INSTALL_ACTIVITY_KINDS = [
  ...RUNTIME_ACTIVITY_KINDS,
  ...MODEL_ACTIVITY_KINDS,
];

function activityVariantId(item: ActivityItem): string {
  const raw = item.metadata?.variant_id ?? item.metadata?.model_id;
  return raw === undefined || raw === null ? "" : String(raw);
}

function activityMatchesEngine(
  engine: EngineCatalogEntry,
  item: ActivityItem,
): boolean {
  const rawEngine = item.metadata?.engine_id;
  if (
    rawEngine !== undefined &&
    rawEngine !== null &&
    String(rawEngine) === engine.id
  ) {
    return true;
  }
  // Older or custom activities may omit engine_id; their variant id still
  // identifies the engine unambiguously.
  const variantId = activityVariantId(item);
  if (variantId) {
    return engine.variants.some((variant) => variant.id === variantId);
  }
  const suffix = item.id.includes(":")
    ? item.id.slice(item.id.indexOf(":") + 1)
    : item.id;
  return (
    suffix === engine.id ||
    engine.variants.some((variant) => variant.id === suffix)
  );
}

function engineActivities(
  engine: EngineCatalogEntry,
  items: ActivityItem[] | undefined,
): ActivityItem[] {
  return (items ?? []).filter((item) => activityMatchesEngine(engine, item));
}

function latestActivity(
  items: ActivityItem[],
  kinds: string[],
  variantId?: string,
): ActivityItem | null {
  const matches = items.filter(
    (item) =>
      kinds.includes(item.kind) &&
      (variantId === undefined || activityVariantId(item) === variantId),
  );
  const sorted = [...matches].sort((a, b) => {
    // A running item is always the live one, even if a queued or finished
    // record was touched more recently by an unrelated update.
    if (a.active !== b.active) return a.active ? -1 : 1;
    return b.updated_at - a.updated_at;
  });
  return sorted[0] ?? null;
}

export interface EngineActivityProgress {
  activity: ActivityItem;
  /** Fraction between 0 and 1. */
  progress: number;
  /** Rounded percentage for labels. */
  percent: number;
  /** Current stage text reported by the backend. */
  label: string;
}

/**
 * Live install activity for one engine (optionally one variant), used by the
 * engine pop-up and the Models rows so both runtime_install and
 * model_download items show their percentage from the same source.
 */
export function findEngineActivityProgress(params: {
  engine: EngineCatalogEntry;
  activityItems?: ActivityItem[];
  variantId?: string;
}): EngineActivityProgress | null {
  const { engine, activityItems, variantId } = params;
  const activities = engineActivities(engine, activityItems);
  const live = latestActivity(activities, INSTALL_ACTIVITY_KINDS, variantId);
  if (!live || !live.active) return null;
  const progress = Math.max(0, Math.min(1, live.progress ?? 0));
  const label = (live.subtitle || live.title || "Installing").trim();
  return {
    activity: live,
    progress,
    percent: Math.round(progress * 100),
    label,
  };
}

export function findAudioCppRuntimeActivityProgress(
  activityItems?: ActivityItem[],
): EngineActivityProgress | null {
  const matches = (activityItems ?? []).filter((item) => {
    if (!RUNTIME_ACTIVITY_KINDS.includes(item.kind)) return false;
    if (item.kind === "runtime_update") return true;
    const meta = (item.metadata ?? {}) as Record<string, unknown>;
    return String(meta.engine_id ?? "") === "audio-cpp";
  });
  const live = [...matches].sort((a, b) => {
    if (a.active !== b.active) return a.active ? -1 : 1;
    return b.updated_at - a.updated_at;
  })[0];
  if (!live || !live.active) return null;
  const progress = Math.max(0, Math.min(1, live.progress ?? 0));
  const label = (live.subtitle || live.title || "Updating audio.cpp").trim();
  return {
    activity: live,
    progress,
    percent: Math.round(progress * 100),
    label,
  };
}

/**
 * Live install activity for one variant id (used by shared models such as the
 * forced aligner that are not listed as TTS engine rows).
 */
export function findVariantActivityProgress(params: {
  variantId: string;
  engineId?: string;
  activityItems?: ActivityItem[];
}): EngineActivityProgress | null {
  const { variantId, engineId, activityItems } = params;
  const target = variantId.trim();
  if (!target) return null;
  const matches = (activityItems ?? []).filter((item) => {
    if (!INSTALL_ACTIVITY_KINDS.includes(item.kind)) return false;
    const meta = (item.metadata ?? {}) as Record<string, unknown>;
    const rawVariant = meta.variant_id ?? meta.model_id;
    const variant = rawVariant === undefined || rawVariant === null ? "" : String(rawVariant);
    const itemEngine = String(meta.engine_id ?? "");
    const suffix = item.id.includes(":") ? item.id.slice(item.id.indexOf(":") + 1) : item.id;
    const idMatches =
      item.id === `model_download:${target}` ||
      item.id === `runtime_install:${target}` ||
      suffix === target;
    if (variant === target || idMatches) {
      return !engineId || !itemEngine || itemEngine === engineId;
    }
    return false;
  });
  const live = [...matches].sort((a, b) => {
    if (a.active !== b.active) return a.active ? -1 : 1;
    return b.updated_at - a.updated_at;
  })[0];
  if (!live || !live.active) return null;
  const progress = Math.max(0, Math.min(1, live.progress ?? 0));
  const label = (live.subtitle || live.title || "Installing").trim();
  return {
    activity: live,
    progress,
    percent: Math.round(progress * 100),
    label,
  };
}

/**
 * Live spaCy language-model install activity for one model id.
 *
 * spaCy downloads report through the shared activity registry with
 * ``engine_id: "spacy"`` and either ``model_id`` or the ``spacy:<name>``
 * variant/activity id.
 */
export function findSpacyActivityProgress(params: {
  modelId: string;
  activityItems?: ActivityItem[];
}): EngineActivityProgress | null {
  const { modelId, activityItems } = params;
  const targetId = `spacy:${modelId}`;
  const matches = (activityItems ?? []).filter((item) => {
    if (!MODEL_ACTIVITY_KINDS.includes(item.kind)) return false;
    const meta = (item.metadata ?? {}) as Record<string, unknown>;
    const model = String(meta.model_id ?? "");
    const variant = String(meta.variant_id ?? "");
    const engine = String(meta.engine_id ?? "");
    return (
      (engine === "spacy" && (model === modelId || variant === targetId || !model)) ||
      variant === targetId ||
      item.id === targetId
    );
  });
  const live = [...matches].sort((a, b) => {
    if (a.active !== b.active) return a.active ? -1 : 1;
    return b.updated_at - a.updated_at;
  })[0];
  if (!live || !live.active) return null;
  const progress = Math.max(0, Math.min(1, live.progress ?? 0));
  const label = (live.subtitle || live.title || "Installing").trim();
  return {
    activity: live,
    progress,
    percent: Math.round(progress * 100),
    label,
  };
}

function formatActivityProgress(activity: ActivityItem | null): string {
  if (!activity || activity.progress === null || activity.progress === undefined) {
    return "";
  }
  return `${Math.round(Math.max(0, Math.min(1, activity.progress)) * 100)}%`;
}

function activityMetadata(item: ActivityItem): Record<string, unknown> {
  return (item.metadata ?? {}) as Record<string, unknown>;
}

function metadataText(item: ActivityItem, key: string): string {
  const value = activityMetadata(item)[key];
  if (value === undefined || value === null) return "";
  return String(value).trim();
}

/** The install activity that owns the latest failure or live step report. */
function latestInstallActivity(
  engine: EngineCatalogEntry,
  items: ActivityItem[] | undefined,
  variantId?: string,
): ActivityItem | null {
  const activities = engineActivities(engine, items);
  const scoped = latestActivity(activities, INSTALL_ACTIVITY_KINDS, variantId);
  if (scoped) return scoped;
  if (!variantId) return null;
  const engineWide = latestActivity(activities, INSTALL_ACTIVITY_KINDS);
  // Runtime activities carry no variant id and describe the whole engine, so
  // they may still explain a failure for the selected variant.
  return engineWide && !activityVariantId(engineWide) ? engineWide : null;
}

/** A structured reason the last install stopped, with a recovery action. */
export interface InstallFailureInfo {
  error: string;
  category: string;
  remediation: string;
  actionHint: string;
  variantId?: string;
}

interface FailureClassification {
  category: string;
  remediation: string;
  actionHint: string;
}

/** Plain fallback classifier for failures reported without metadata. */
function classifyInstallFailure(message: string): FailureClassification {
  const text = message.toLowerCase();
  if (
    /(hugging face|hf_token|gated|unauthori[sz]ed|forbidden|access token|\b401\b|\b403\b)/.test(
      text,
    )
  ) {
    return {
      category: "auth",
      remediation:
        "Add a Hugging Face access token for gated models, then retry the setup.",
      actionHint: "hf_token",
    };
  }
  if (
    /(runtime|audio\.cpp|audiocpp|binary|espeak|module not found|import error)/.test(
      text,
    )
  ) {
    return {
      category: "runtime",
      remediation:
        "Repair the audio.cpp runtime, then retry the setup.",
      actionHint: "repair",
    };
  }
  if (/(no space|disk|storage full|enospc|out of room)/.test(text)) {
    return {
      category: "disk",
      remediation:
        "Free space in the model storage folder, then retry the setup.",
      actionHint: "retry",
    };
  }
  if (
    /(network|connection|timed? ?out|timeout|dns|ssl|tls|offline|http|download)/.test(
      text,
    )
  ) {
    return {
      category: "network",
      remediation: "Check the connection, then retry the setup.",
      actionHint: "retry",
    };
  }
  return {
    category: "install",
    remediation: "Retry the setup. If it fails again, open the activity log.",
    actionHint: "retry",
  };
}

/**
 * Failure details for the latest install of an engine or one variant.
 *
 * Backend metadata (`error_category`, `remediation`, `action_hint`) wins; the
 * plain error text is classified only when those fields are absent. Returns
 * null when the latest install activity did not fail or the target is ready.
 */
export function extractInstallFailure(params: {
  engine: EngineCatalogEntry;
  activityItems?: ActivityItem[];
  variantId?: string;
}): InstallFailureInfo | null {
  const { engine, activityItems, variantId } = params;

  const target = variantId
    ? engine.variants.find((variant) => variant.id === variantId)
    : undefined;
  if (target?.ready) return null;

  const activity = latestInstallActivity(engine, activityItems, variantId);
  if (!activity || activity.state !== "failed") return null;

  const failedVariantId = activityVariantId(activity) || variantId || "";
  const failedTarget =
    target ||
    (failedVariantId
      ? engine.variants.find((variant) => variant.id === failedVariantId)
      : undefined);
  if (failedTarget?.ready) return null;

  const error = (
    activity.error ||
    activity.subtitle ||
    activity.title ||
    "The install did not finish."
  ).trim();
  const fallback = classifyInstallFailure(error);

  return {
    error,
    category: metadataText(activity, "error_category") || fallback.category,
    remediation: metadataText(activity, "remediation") || fallback.remediation,
    actionHint: metadataText(activity, "action_hint") || fallback.actionHint,
    ...(failedVariantId ? { variantId: failedVariantId } : {}),
  };
}

function normalizeSetupStep(value: unknown, index: number): SetupStepRecord | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  const id = String(record.id ?? record.step ?? `step-${index + 1}`).trim();
  if (!id) return null;
  const label = String(record.label ?? record.title ?? id).trim();
  const state = String(record.state ?? record.status ?? "pending").trim();
  const detail = record.detail === undefined || record.detail === null
    ? undefined
    : String(record.detail).trim();
  return {
    id,
    label: label || id,
    state: state || "pending",
    ...(detail ? { detail } : {}),
  };
}

function parseSetupSteps(value: unknown): SetupStepRecord[] | null {
  if (typeof value === "string") {
    const trimmed = value.trim();
    if (!trimmed) return null;
    try {
      return parseSetupSteps(JSON.parse(trimmed));
    } catch {
      return null;
    }
  }
  if (Array.isArray(value)) {
    const steps = value
      .map((entry, index) => normalizeSetupStep(entry, index))
      .filter((step): step is SetupStepRecord => step !== null);
    return steps.length > 0 ? steps : null;
  }
  if (value && typeof value === "object") {
    // Older payloads report the steps as an id -> {label, state} map.
    const steps = Object.entries(value as Record<string, unknown>)
      .map(([id, entry], index) =>
        entry && typeof entry === "object"
          ? normalizeSetupStep({ id, ...(entry as Record<string, unknown>) }, index)
          : null,
      )
      .filter((step): step is SetupStepRecord => step !== null);
    return steps.length > 0 ? steps : null;
  }
  return null;
}

/**
 * The structured backend step list (`metadata.setup_steps`) for the live or
 * failed install of an engine or variant. Returns null when the backend has
 * not reported steps for the latest activity.
 */
export function extractBackendSetupSteps(params: {
  engine: EngineCatalogEntry;
  activityItems?: ActivityItem[];
  variantId?: string;
}): SetupStepRecord[] | null {
  const { engine, activityItems, variantId } = params;
  const activities = engineActivities(engine, activityItems).filter(
    (item) =>
      INSTALL_ACTIVITY_KINDS.includes(item.kind) &&
      (item.active || item.state === "failed") &&
      (variantId === undefined ||
        !activityVariantId(item) ||
        activityVariantId(item) === variantId),
  );
  const sorted = [...activities].sort((a, b) => {
    if (a.active !== b.active) return a.active ? -1 : 1;
    return b.updated_at - a.updated_at;
  });
  for (const activity of sorted) {
    const steps = parseSetupSteps(activityMetadata(activity).setup_steps);
    if (steps) return steps;
  }
  return null;
}

/**
 * The variant a guided flow starts on, in priority order:
 *
 * 1. Resume an interrupted or broken installation.
 * 2. The variant that is already active.
 * 3. Any installed or ready variant (never jump to an uninstalled default
 *    when the user already installed another variant).
 * 4. The variant the engine recommends.
 * 5. The first variant the engine declares.
 */
export function pickDefaultSetupVariant(
  engine: EngineCatalogEntry,
): EngineVariantEntry | null {
  if (engine.variants.length === 0) return null;
  const resumable = engine.variants.find(
    (variant) =>
      variant.state === "broken" ||
      variant.state === "update_available" ||
      (variant.installed && !variant.ready),
  );
  if (resumable) return resumable;
  const active = engine.variants.find((variant) => variant.active);
  if (active) return active;
  const installed = engine.variants.find(
    (variant) => variant.ready || variant.installed,
  );
  if (installed) return installed;
  return (
    engine.variants.find((variant) => variant.is_recommended) ??
    engine.variants.find((variant) => variant.is_default) ??
    engine.variants[0]
  );
}

/** Strip legacy raw "(recommended)" text from display names; the badge carries it. */
export function cleanVariantDisplayName(name: string): string {
  const cleaned = String(name || "")
    .replace(/\s*\(\s*recommended\s*\)\s*/gi, " ")
    .replace(/\s{2,}/g, " ")
    .trim();
  return cleaned || String(name || "");
}

/**
 * Variants shown in the Setup pop-up.
 *
 * A platform-specific variant that cannot run here (for example an Apple
 * Silicon MLX build on Linux or Windows) is hidden while the engine still
 * offers at least one compatible variant. When every variant is incompatible
 * they all stay visible with a disabled Install action and the plain reason,
 * so the pop-up never looks empty. Installed, ready or busy variants always
 * stay visible so the user can still manage them.
 */
export function visibleSetupVariants(
  engine: Pick<EngineCatalogEntry, "variants" | "busy_variant">,
): EngineVariantEntry[] {
  const variants = engine.variants;
  const hasCompatible = variants.some(
    (variant) => variant.compatible !== false,
  );
  if (!hasCompatible) return variants;
  return variants.filter(
    (variant) =>
      variant.compatible !== false ||
      variant.installed ||
      variant.ready ||
      engine.busy_variant === variant.id,
  );
}

/** Plain download-time band for the plan summary. */
export function estimatedTimeLabelForBytes(bytes: number): string {
  if (bytes <= 0) return "< 1 min";
  const gigabytes = bytes / 1024 ** 3;
  if (gigabytes < 1) return "< 1 min";
  if (gigabytes < 5) return "2-4 min";
  if (gigabytes < 12) return "5-10 min";
  return "15+ min";
}

export function computeSetupPlan(params: {
  engine: EngineCatalogEntry;
  variantId?: string;
  acceptedLicenses?: string[];
  activityItems?: ActivityItem[];
}): SetupPlan {
  const { engine, variantId, acceptedLicenses, activityItems } = params;
  const accepted = acceptedLicenses ?? [];
  const activities = engineActivities(engine, activityItems);
  const busy = Boolean(engine.busy);

  const selectedVariant =
    (variantId
      ? engine.variants.find((variant) => variant.id === variantId)
      : undefined) ?? pickDefaultSetupVariant(engine);

  const hasChoice = engine.variants.length > 1;

  if (!selectedVariant) {
    return {
      selectedVariant: null,
      hasChoice,
      steps: [],
      downloadBytes: 0,
      diskNeededBytes: 0,
      estimatedTimeLabel: "< 1 min",
      primaryAction: "none",
      primaryLabel: "No models available",
      primaryDisabled: true,
      isResume: false,
    };
  }

  const steps: SetupStep[] = [];

  // 1) License acceptance, always before the download starts.
  const licenseRequired = Boolean(selectedVariant.requires_license_acceptance);
  const licenseAccepted = accepted.includes(selectedVariant.acceptance_key);
  if (licenseRequired) {
    steps.push({
      id: "license",
      label: "License",
      detail: licenseAccepted
        ? "Terms accepted."
        : `Accept the ${selectedVariant.license_name} terms before downloading.`,
      status: licenseAccepted ? "done" : "waiting",
    });
  }

  // 2) Shared audio.cpp runtime, only when the engine needs it.
  const runtimeActivity = latestActivity(activities, RUNTIME_ACTIVITY_KINDS);
  const runtimeInstalled = Boolean(engine.runtime.installed);
  const runtimeFailed = !runtimeInstalled
    ? runtimeActivity?.state === "failed" ||
      (!busy && engine.runtime.state === "broken")
    : false;
  // While the engine is busy and the runtime is still missing, the
  // operation in flight is the runtime step (plus the weights behind it).
  const runtimeRunning = !runtimeInstalled && !runtimeFailed && busy;

  if (engine.runtime_required) {
    const runtimeError =
      runtimeActivity?.error ||
      engine.runtime.reason ||
      "The runtime could not be prepared.";
    let runtimeDetail: string;
    let runtimeProgress: number | undefined;
    if (runtimeInstalled) {
      runtimeDetail = engine.runtime.version
        ? `audio.cpp ${engine.runtime.version} is ready.`
        : "The shared audio.cpp runtime is ready.";
    } else if (runtimeFailed) {
      runtimeDetail = runtimeError;
    } else if (runtimeRunning) {
      const percent = formatActivityProgress(runtimeActivity);
      runtimeDetail = `${runtimeActivity?.subtitle || "Setting up the shared audio.cpp runtime."}${
        percent ? ` ${percent}` : ""
      }`;
      runtimeProgress = runtimeActivity?.progress ?? undefined;
    } else {
      runtimeDetail = "Installs automatically before the model files.";
    }
    steps.push({
      id: "runtime",
      label: "Runtime",
      detail: runtimeDetail,
      status: runtimeInstalled
        ? "done"
        : runtimeFailed
          ? "failed"
          : runtimeRunning
            ? "running"
            : "waiting",
      ...(runtimeProgress !== undefined && runtimeProgress !== null
        ? { progress: runtimeProgress }
        : {}),
      ...(runtimeFailed ? { error: runtimeError } : {}),
    });
  }

  // 3) Model weights for the selected variant.
  const weightsActivity = latestActivity(
    activities,
    MODEL_ACTIVITY_KINDS,
    selectedVariant.id,
  );
  const weightsDownloaded =
    selectedVariant.installed && selectedVariant.state !== "broken";
  const weightsFailed = !weightsDownloaded
    ? weightsActivity?.state === "failed" ||
      (!busy && selectedVariant.state === "broken")
    : false;
  const runtimeReady = runtimeInstalled || !engine.runtime_required;
  const busyOnVariant =
    busy && engine.busy_variant === selectedVariant.id;
  const weightsRunning =
    !weightsDownloaded && !weightsFailed && busyOnVariant && runtimeReady;
  const weightsError =
    selectedVariant.broken_reason ||
    weightsActivity?.error ||
    "The download did not finish.";

  let weightsDetail: string;
  let weightsProgress: number | undefined;
  const weightsSize = selectedVariant.size_label || "Model files";
  if (weightsDownloaded) {
    weightsDetail = `${weightsSize} on disk.`;
  } else if (weightsFailed) {
    weightsDetail = weightsError;
  } else if (weightsRunning) {
    const percent = formatActivityProgress(weightsActivity);
    weightsDetail = `${weightsActivity?.subtitle || `Downloading ${selectedVariant.name}`}${
      percent ? ` ${percent}` : ""
    }`;
    weightsProgress = weightsActivity?.progress ?? undefined;
  } else {
    weightsDetail = `${weightsSize} to download.`;
  }

  steps.push({
    id: "weights",
    label: "Model files",
    detail: weightsDetail,
    status: weightsDownloaded
      ? "done"
      : weightsFailed
        ? "failed"
        : weightsRunning
          ? "running"
          : "waiting",
    ...(weightsProgress !== undefined && weightsProgress !== null
      ? { progress: weightsProgress }
      : {}),
    ...(weightsFailed ? { error: weightsError } : {}),
  });

  // 4) Ready check: the model loads with the engine.
  const weightsProgressValue =
    weightsProgress ?? weightsActivity?.progress ?? null;
  const verifyFailed = selectedVariant.state === "broken";
  const verifyRunning =
    !selectedVariant.ready &&
    !verifyFailed &&
    weightsProgressValue !== null &&
    weightsProgressValue >= 0.95;

  let verifyDetail: string;
  if (selectedVariant.ready) {
    verifyDetail = "Ready to use.";
  } else if (verifyFailed) {
    verifyDetail = selectedVariant.broken_reason || "The model did not load.";
  } else if (verifyRunning) {
    verifyDetail = "Checking that the model loads.";
  } else {
    verifyDetail = "Runs after the files download.";
  }

  steps.push({
    id: "verify",
    label: "Ready check",
    detail: verifyDetail,
    status: selectedVariant.ready
      ? "done"
      : verifyFailed
        ? "failed"
        : verifyRunning
          ? "running"
          : "waiting",
    ...(verifyRunning && weightsProgressValue !== null
      ? { progress: weightsProgressValue }
      : {}),
    ...(verifyFailed
      ? { error: selectedVariant.broken_reason || "The model did not load." }
      : {}),
  });

  // Download and disk estimates for the remaining work.
  const runtimeBytes =
    engine.runtime_required && !runtimeInstalled ? RUNTIME_ESTIMATE_BYTES : 0;
  const weightsBytes = selectedVariant.installed
    ? 0
    : selectedVariant.size_bytes;
  const downloadBytes = runtimeBytes + weightsBytes;
  const diskNeededBytes = Math.round(downloadBytes * DISK_HEADROOM);

  // Primary action: one clear next step.
  const failedStep = steps.find((step) => step.status === "failed");
  const workDone = steps.some(
    (step) => step.id !== "license" && step.status === "done",
  );
  const compatible = engine.compatibility.compatible;

  let primaryAction: SetupPlan["primaryAction"];
  let primaryLabel: string;
  let primaryDisabled = false;
  let isResume = false;

  if (busy) {
    primaryAction = "running";
    primaryLabel = "Installing...";
    primaryDisabled = true;
  } else if (failedStep) {
    primaryAction = "retry";
    primaryLabel = "Retry setup";
  } else if (selectedVariant.ready) {
    primaryAction = "none";
    primaryLabel = "Installed";
    primaryDisabled = true;
  } else if (workDone) {
    isResume = true;
    primaryAction = "continue";
    primaryLabel = "Continue setup";
    primaryDisabled = !compatible;
  } else {
    primaryAction = "install";
    primaryLabel = "Install";
    primaryDisabled = !compatible;
  }

  return {
    selectedVariant,
    hasChoice,
    steps,
    downloadBytes,
    diskNeededBytes,
    estimatedTimeLabel: estimatedTimeLabelForBytes(downloadBytes),
    primaryAction,
    primaryLabel,
    primaryDisabled,
    isResume,
  };
}
