import type {
  ActivityItem,
  EngineCatalogEntry,
  EngineVariantEntry,
} from "../../api/types";

/**
 * Guided engine setup plan (Task C4).
 *
 * Pure, side-effect free logic shared by the engine dialog and the tests:
 * the dialog renders exactly what this module computes, so the visible
 * steps, the primary action and the download/disk estimates can never
 * drift from the state the rest of the app already knows.
 *
 * One model is set up per guided flow. Optional extra variants are not
 * part of the pop-up; they stay available as simple row actions in the
 * engine details view.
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
  primaryAction: "install" | "continue" | "retry" | "use" | "running" | "none";
  primaryLabel: string;
  primaryDisabled: boolean;
  isResume: boolean;
}

/** Rough runtime (isolated Python environment) download estimate. */
export const RUNTIME_ESTIMATE_BYTES = Math.round(2.5 * 1024 ** 3);

/** Extra disk headroom while a download is extracted into place. */
export const DISK_HEADROOM = 1.15;

const RUNTIME_ACTIVITY_KINDS = ["runtime_install", "runtime_repair"];
const MODEL_ACTIVITY_KINDS = ["model_download", "huggingface"];

function engineActivities(
  engine: EngineCatalogEntry,
  items: ActivityItem[] | undefined,
): ActivityItem[] {
  return (items ?? []).filter(
    (item) => String(item.metadata?.engine_id ?? "") === engine.id,
  );
}

function latestActivity(
  items: ActivityItem[],
  kinds: string[],
  variantId?: string,
): ActivityItem | null {
  const matches = items.filter(
    (item) =>
      kinds.includes(item.kind) &&
      (variantId === undefined ||
        String(item.metadata?.variant_id ?? "") === variantId),
  );
  return (
    matches.sort((a, b) => b.updated_at - a.updated_at)[0] ?? null
  );
}

function formatActivityProgress(activity: ActivityItem | null): string {
  if (!activity || activity.progress === null || activity.progress === undefined) {
    return "";
  }
  return `${Math.round(Math.max(0, Math.min(1, activity.progress)) * 100)}%`;
}

/**
 * The variant a guided flow starts on: resume an interrupted or broken
 * installation first, otherwise the recommended variant, otherwise the
 * first variant the engine declares.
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
  return engine.variants.find((variant) => variant.is_default) ?? engine.variants[0];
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

  const nonCustomVariants = engine.variants.filter((variant) => !variant.is_custom);
  const hasChoice = nonCustomVariants.length > 1;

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

  // 2) Runtime (isolated Python environment), only when the engine needs one.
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
      runtimeDetail = engine.runtime.python_version
        ? `Isolated Python ${engine.runtime.python_version} is ready.`
        : "The isolated runtime is ready.";
    } else if (runtimeFailed) {
      runtimeDetail = runtimeError;
    } else if (runtimeRunning) {
      const percent = formatActivityProgress(runtimeActivity);
      runtimeDetail = `${runtimeActivity?.subtitle || "Setting up the isolated runtime."}${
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
    if (selectedVariant.active) {
      primaryAction = "none";
      primaryLabel = "Ready and in use";
      primaryDisabled = true;
    } else {
      primaryAction = "use";
      primaryLabel = "Use this model";
    }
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
